//! `nabla run` · `nabla resume` — 서버에 팀 run 을 시작(또는 재개)하고 끝까지 따라가며 동결된 stderr 줄을 낸다(불변식 6).
//!
//! 파이썬 판은 러너를 제 프로세스에서 돌렸다. 이 판은 같은 서버 API(`POST /api/runs`, `POST /api/runs/{id}/resume`)로 시작하고
//! 이벤트를 받아 같은 줄 · 같은 종료 코드로 옮긴다 — 검증 · 평탄화 · 모델 프리플라이트 · 작업 폴더 판정은 서버의 것이다.
//!
//! 사람 게이트(`approval_required`)에서는 멈춘다 — 파이썬 CLI 의 기본 `human_policy="stop"` 과 같은 결말(`stopped`, 종료 코드 1)이다.
//! 서버의 run 은 승인을 기다리는 정책(`local_exec_host` 의 `wait`)이고 요청 본문으로 바꿀 칸이 없어, 이 클라이언트가 그 이벤트를 보고
//! 정지를 청한다. 답할 수 없는 클라이언트가 끝없이 기다리지 않게.

use std::collections::{HashSet, VecDeque};
use std::path::Path;
use std::time::Duration;

use serde_json::{Map, Value, json};

use super::signals::{Signal, Signals};
use super::{Ctx, err_line, out};
use crate::api::{Api, ApiError, seg};
use crate::cli::{ResumeArgs, RunArgs};
use crate::contract::{
    ProgressLevel, STOP_LINE, branch_line, changed_files_line, event_lines, exit_for, gap_line, progress_line, summary_line,
    truncated_lines, unresolved_lines,
};
use crate::env;
use crate::exit::Exit;
use crate::follow::{StopFlag, follow_run};
use crate::fsx::pretty_json;
use crate::pystr::{py_str, truthy};

const POLL: Duration = Duration::from_millis(400);
const TERMINATE_STOP_WAIT: Duration = Duration::from_millis(1500);
/// 서버가 에이전트를 고른다 — 이 클라이언트가 mock 을 강제할 길이 없어 토큰이 나가는 실행을 mock 으로 착각하지 않게 막는다
pub const MOCK_REFUSAL: &str = "✗ --mock is not available in this client: it runs the team on the Nabla server, and the server \
     chooses real or mock agents (start the server with NABLA_MOCK=1 for mock agents, then run without --mock)";

fn not_found(team: &str) -> String {
    format!("✗ Structure '{team}' not found — check with `nabla list`")
}

/// `.json` 으로 끝나는 있는 파일이면 그 구조(못 읽으면 까닭), 아니면 None(팀 id).
fn structure_file(reference: &str) -> Option<Result<Value, String>> {
    let path = Path::new(reference);
    if path.extension().and_then(|e| e.to_str()) != Some("json") || !path.is_file() {
        return None;
    }
    Some(
        std::fs::read(path).map_err(|e| e.to_string()).and_then(|bytes| serde_json::from_slice::<Value>(&bytes).map_err(|e| e.to_string())),
    )
}

/// 작업 폴더는 이 셸의 자리 기준이다 — 서버는 다른 폴더에서 돈다.
fn workspace_arg(raw: &str) -> Result<String, String> {
    let expanded = env::expand_user(raw);
    std::path::absolute(&expanded)
        .map_err(|e| format!("{raw}: {e}"))?
        .into_os_string()
        .into_string()
        .map_err(|_| format!("{raw}: the workspace path is not valid Unicode"))
}

fn start_error(err: &ApiError, team: Option<&str>) -> Exit {
    match err {
        ApiError::Unreachable(why) => {
            err_line(&format!("✗ {why} — start the Nabla server, then run again"));
            Exit::Usage
        }
        ApiError::Refused(why) => {
            err_line(&format!("✗ {why}"));
            Exit::Usage
        }
        ApiError::Status { status: 404, detail } if team.is_some() && detail.contains("Structure") => {
            err_line(&not_found(team.unwrap_or_default()));
            Exit::Usage
        }
        ApiError::Status { status, detail } => {
            // 서버의 까닭은 머리말 뒤에 싣는다 — `✗ <낱말> failed …` 꼴로 시작해 노드 끝 줄(불변식 6)로 읽히지 않게
            let mut lines = detail.lines().map(str::trim).filter(|l| !l.is_empty());
            let head = if *status >= 500 { "The Nabla server failed to start the run" } else { "The Nabla server refused the run" };
            err_line(&format!("✗ {head}: {}", lines.next().unwrap_or("no reason given")));
            for line in lines {
                err_line(&format!("  {line}"));
            }
            if *status >= 500 { Exit::Failed } else { Exit::Usage }
        }
    }
}

pub async fn run(args: RunArgs, ctx: &Ctx) -> Exit {
    if args.mock {
        err_line(MOCK_REFUSAL);
        return Exit::Usage;
    }
    let (team, task) = match args.team_and_task() {
        Ok(pair) => pair,
        Err(why) => {
            err_line(&format!("✗ {why}"));
            return Exit::Usage;
        }
    };
    let mut body = Map::new();
    body.insert("query".into(), Value::String(task));
    match structure_file(&team) {
        Some(Ok(structure)) => {
            body.insert("structure".into(), structure);
        }
        Some(Err(why)) => {
            err_line(&format!("✗ Cannot read structure file: {team} ({why})"));
            err_line(&not_found(&team));
            return Exit::Usage;
        }
        None => {
            body.insert("structure_id".into(), Value::String(team.clone()));
        }
    }
    body.insert("mode".into(), Value::String("cli".into()));
    if let Some(raw) = &args.workspace {
        match workspace_arg(raw) {
            Ok(path) => {
                body.insert("workspace".into(), Value::String(path));
            }
            Err(why) => {
                err_line(&format!("✗ {why}"));
                return Exit::Usage;
            }
        }
    }
    body.insert("workspace_branch".into(), Value::Bool(!args.no_branch));
    if args.plan {
        body.insert("plan".into(), Value::Bool(true));
    }
    if let Some(permission) = &args.permission {
        body.insert("permission".into(), Value::String(permission.clone()));
    }
    if let Some(network) = args.network_choice() {
        body.insert("network".into(), Value::Bool(network));
    }
    let api = match ctx.api() {
        Ok(api) => api,
        Err(exit) => return exit,
    };
    let mut interrupts = Interrupts::install();
    let started = match start(&api, "/api/runs", &Value::Object(body), &mut interrupts).await {
        Ok(doc) => doc,
        Err(err) => return start_error(&err, Some(&team)),
    };
    let Some(run_id) = started.get("run_id").and_then(Value::as_str).map(str::to_string) else {
        err_line(&format!("✗ the Nabla server answered without a run id: {}", crate::pystr::head(&started.to_string(), 200)));
        return Exit::Failed;
    };
    if let Some(line) = branch_line(started.get("workspace").unwrap_or(&Value::Null)) {
        err_line(&line);
    }
    if let Some(Value::Array(warnings)) = started.get("warnings") {
        for w in warnings {
            err_line(&format!("⚠ {}", py_str(w)));
        }
    }
    follow_and_report(&api, &run_id, args.json, interrupts).await
}

pub async fn resume(args: ResumeArgs, ctx: &Ctx) -> Exit {
    if args.mock {
        err_line(MOCK_REFUSAL);
        return Exit::Usage;
    }
    let run_id = args.run_id.strip_prefix("run_").unwrap_or(&args.run_id).to_string();
    let api = match ctx.api() {
        Ok(api) => api,
        Err(exit) => return exit,
    };
    let mut interrupts = Interrupts::install();
    let started = match start(&api, &format!("/api/runs/{}/resume", seg(&run_id)), &json!({}), &mut interrupts).await {
        Ok(doc) => doc,
        Err(ApiError::Status { status: 404, .. }) => {
            err_line(&format!("✗ run '{run_id}' not found"));
            return Exit::Usage;
        }
        Err(ApiError::Status { status: 400, detail }) if detail.starts_with("Run already completed") => {
            err_line("✗ Run already completed — nothing to resume");
            return Exit::Usage;
        }
        Err(err) => return start_error(&err, None),
    };
    let Some(new_id) = started.get("run_id").and_then(Value::as_str).map(str::to_string) else {
        err_line("✗ the Nabla server answered the resume without a run id");
        return Exit::Failed;
    };
    err_line(&format!("⏩ Resuming run_{run_id} — completed nodes skipped, loops continue"));
    follow_and_report(&api, &new_id, args.json, interrupts).await
}

/// 끼어들기(Ctrl-C · Ctrl-Break)를 받는 쪽 — 시작 요청을 기다릴 때와 run 을 따라갈 때가 같은 횟수를 센다. 첫 번째는 정지를 세우고(run id 가
/// 오면 곧 보낸다) 두 번째는 곧바로 130 으로 끝낸다.
struct Interrupts {
    signals: Option<Signals>,
    presses: u32,
    stop: StopFlag,
}

impl Interrupts {
    fn install() -> Interrupts {
        Interrupts { signals: Signals::install().ok(), presses: 0, stop: StopFlag::default() }
    }

    async fn next(&mut self) -> Signal {
        match &mut self.signals {
            Some(signals) => signals.next().await,
            None => std::future::pending().await,
        }
    }

    fn interrupt(&mut self) {
        self.presses += 1;
        if self.presses == 1 {
            err_line(STOP_LINE);
            self.stop.request();
        } else {
            std::process::exit(i32::from(Exit::Interrupted.code()));
        }
    }
}

fn stop_path(run_id: &str) -> String {
    format!("/api/runs/{}/stop", seg(run_id))
}

/// 시작(또는 재개) 요청을 보내되 끼어들기를 함께 기다린다 — 서버가 시작에서 멈춰 있어도 두 번째 Ctrl-C 는 바로 끝낸다.
async fn start(api: &Api, path: &str, body: &Value, interrupts: &mut Interrupts) -> Result<Value, ApiError> {
    let request = api.post(path, body);
    tokio::pin!(request);
    loop {
        tokio::select! {
            result = &mut request => return result,
            signal = interrupts.next() => match signal {
                Signal::Interrupt => interrupts.interrupt(),
                Signal::Terminate => {
                    // 창이 닫힌다 — 시작 답을 조금만 기다려, run 이 섰으면 정지를 청하고 끝낸다
                    if let Ok(Ok(doc)) = tokio::time::timeout(TERMINATE_STOP_WAIT, &mut request).await
                        && let Some(run_id) = doc.get("run_id").and_then(Value::as_str)
                    {
                        let _ = tokio::time::timeout(TERMINATE_STOP_WAIT, api.post(&stop_path(run_id), &json!({}))).await;
                    }
                    std::process::exit(i32::from(Exit::Interrupted.code()));
                }
            }
        }
    }
}

/// 진행 조각의 다시 그리기(같은 호출의 같은 줄)는 한 번만 낸다 — 파이썬 판은 다시 그리기를 진행 줄에 세지 않았다.
/// 다시 그리기를 가리려고 기억하는 최근 진행 줄의 수 — 같은 호출의 다시 그리기는 곧바로 뒤따르므로 최근 것만 기억한다(긴 run 에서 기억이
/// 늘지 않게).
const REPAINT_MEMORY: usize = 1024;

#[derive(Default)]
struct Repaints {
    order: VecDeque<String>,
    seen: HashSet<String>,
}

impl Repaints {
    /// 처음 보는 줄이면 기억하고 참.
    fn first(&mut self, key: String) -> bool {
        if !self.seen.insert(key.clone()) {
            return false;
        }
        self.order.push_back(key);
        if self.order.len() > REPAINT_MEMORY
            && let Some(old) = self.order.pop_front()
        {
            self.seen.remove(&old);
        }
        true
    }
}

fn print_event(ev: &Value, level: ProgressLevel, seen: &mut Repaints) {
    if ev.get("event").and_then(Value::as_str) == Some("node_output") {
        let Some(line) = progress_line(ev, level) else {
            return;
        };
        if let Some(call) = ev.get("call_id").and_then(Value::as_str) {
            let node = ev.get("node").map(py_str).unwrap_or_default();
            if !seen.first(format!("{node}\u{1f}{call}\u{1f}{line}")) {
                return;
            }
        }
        err_line(&line);
        return;
    }
    for line in event_lines(ev) {
        err_line(&line);
    }
}

async fn follow_and_report(api: &Api, run_id: &str, json_out: bool, mut interrupts: Interrupts) -> Exit {
    let level = ProgressLevel::from_env();
    let stop = interrupts.stop.clone();
    let gate_stop = stop.clone();
    let mut seen = Repaints::default();
    let printer = |ev: Value| {
        print_event(&ev, level, &mut seen);
        if ev.get("event").and_then(Value::as_str) == Some("approval_required") {
            gate_stop.request();
        }
        std::future::ready(())
    };
    let follow = follow_run(api, run_id, printer, &stop, None, POLL);
    tokio::pin!(follow);
    let result = loop {
        tokio::select! {
            result = &mut follow => break result,
            signal = interrupts.next() => match signal {
                Signal::Interrupt => interrupts.interrupt(),
                Signal::Terminate => {
                    // 창이 닫히거나 죽이라는 신호 — run 은 서버에서 계속 돌므로 멈춤을 한 번 청하고 끝낸다
                    let _ = tokio::time::timeout(TERMINATE_STOP_WAIT, api.post(&stop_path(run_id), &json!({}))).await;
                    std::process::exit(i32::from(Exit::Interrupted.code()));
                }
            }
        }
    };
    let (run, gap) = match result {
        Ok(followed) => (followed.run, followed.gap),
        Err(err) => {
            err_line(&format!(
                "✗ lost touch with the Nabla server while following run_id={run_id} ({err}) — it may still be running; check `nabla runs`"
            ));
            return Exit::Failed;
        }
    };
    let finished = exit_for(&run);
    // 진행 줄이 빠졌을 수 있는 결과를 0 으로 끝내지 않는다 — 줄을 파는 소비처는 0 이면 줄이 다 왔다고 믿는다
    let raised = gap.is_some() && finished == Exit::Ok;
    if let Some(gap) = &gap {
        err_line(&gap_line(run_id, gap, raised));
    }
    if let Some(line) = changed_files_line(&run) {
        err_line(&line);
    }
    for line in truncated_lines(&run) {
        err_line(&line);
    }
    for line in unresolved_lines(&run) {
        err_line(&line);
    }
    err_line(&summary_line(&run));
    if json_out {
        out(&pretty_json(&run, 2));
    } else {
        let answer = run.get("final_output").unwrap_or(&Value::Null);
        out(&if truthy(answer) { py_str(answer) } else { String::new() });
    }
    if raised { Exit::Failed } else { finished }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn structure_files_are_read_and_ids_pass_through() {
        assert!(structure_file("alpha-team").is_none());
        let dir = std::env::temp_dir().join(format!("nabla-cli-run-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let good = dir.join("team.json");
        std::fs::write(&good, r#"{"meta": {"id": "x"}}"#).unwrap();
        let bad = dir.join("broken.json");
        std::fs::write(&bad, "{nope").unwrap();
        assert_eq!(structure_file(good.to_str().unwrap()).unwrap().unwrap()["meta"]["id"], "x");
        assert!(structure_file(bad.to_str().unwrap()).unwrap().is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn repaint_memory_is_bounded_and_keeps_recent_lines() {
        let mut repaints = Repaints::default();
        assert!(repaints.first("a".into()));
        assert!(!repaints.first("a".into()), "a repaint right after prints once");
        for i in 0..REPAINT_MEMORY {
            repaints.first(format!("k{i}"));
        }
        assert_eq!(repaints.order.len(), REPAINT_MEMORY);
        assert_eq!(repaints.seen.len(), REPAINT_MEMORY);
        assert!(repaints.first("a".into()), "lines far behind are forgotten");
    }

    #[test]
    fn refusal_lines_never_parse_as_node_ends() {
        let end = regex::Regex::new(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)").unwrap();
        for line in [
            MOCK_REFUSAL.to_string(),
            not_found("x"),
            "✗ lost touch with the Nabla server while following run_id=a (b) — it may still be running; check `nabla runs`".to_string(),
            "✗ Run already completed — nothing to resume".to_string(),
            "✗ run 'abc' not found".to_string(),
            gap_line("r1", "503: Service Unavailable", true),
        ] {
            assert!(!end.is_match(&line), "{line}");
        }
    }
}
