//! 할 일(`Effect`)의 실행 — 요청은 전부 tokio 작업에서 돌고 결과는 `Msg` 로 화면 쪽 통로에 돌아간다(화면은 기다리지 않는다).
//! 부르는 API 는 웹 화면과 같은 것이고 같은 순서다(파이썬 `backend/tui/service.py`): 엔진 스레드(`/api/engine/threads*`), 엔진 대상 ·
//! 상태, Del 의 계획 길(`/api/engine/design/plans*`), 팀 run(`/api/runs`) · 게이트, 작업 폴더 판정(`/api/folders`).

use std::path::PathBuf;
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tokio::sync::mpsc::Sender;

use super::app::{Answer, Effect, Msg};
use super::model::{
    CliState, READ_CHARS, READ_LIMIT, RUN_DONE, Target, ThreadReader, engine_problem, pending_requests, plan_row_for, run_of, start_hint,
    targets_from, workflows_from,
};
use crate::api::{Api, ApiError, seg};
use crate::follow::{StopFlag, follow_run, until_stop};
use crate::pystr::{head, squash, truthy};

/// 멈춤을 보낸 뒤 그 차례가 끝나기를 기다리는 상한 — 넘으면 화면이 놓는다(엔진 · 서버는 그 차례를 스스로 끝낸다)
const STOP_WAIT: Duration = Duration::from_secs(30);
/// 대화 한 번 읽기의 쪽 수 상한(쪽마다 `READ_LIMIT` 항목) — 서버가 `nextPosition` 을 잘못 돌려줘도 끝없이 돌지 않게
const THREAD_PAGES_MAX: usize = 200;

#[derive(Clone)]
pub struct Net {
    api: Api,
    root: Option<PathBuf>,
    tx: Sender<Msg>,
    poll: Duration,
    /// 대화 한 번 읽기의 쪽 수 상한
    pages: usize,
}

impl Net {
    pub fn new(api: Api, root: Option<PathBuf>, tx: Sender<Msg>, poll: Duration) -> Net {
        Net { api, root, tx, poll, pages: THREAD_PAGES_MAX }
    }

    /// 화면 쪽 통로로 보낸다 — 통로가 차 있으면 화면이 비울 때까지 기다린다(화면이 닫혔으면 버린다).
    async fn send(&self, msg: Msg) {
        let _ = self.tx.send(msg).await;
    }

    /// 할 일 하나를 띄운다 — 바로 돌아온다.
    pub fn run(&self, effect: Effect) {
        let net = self.clone();
        match effect {
            Effect::Save(state) => {
                if let Some(root) = &self.root {
                    let _ = state.save(&CliState::path(root));
                }
            }
            Effect::OpenUrl(url) => open_url(&url),
            Effect::Bell => {}
            other => {
                tokio::spawn(async move { net.task(other).await });
            }
        }
    }

    async fn task(self, effect: Effect) {
        match effect {
            Effect::Load => {
                let online = self.api.online().await;
                let settings = if online { self.api.get("/api/settings").await.unwrap_or(Value::Null) } else { Value::Null };
                let (engine, problem, agents) = if online { self.read_engine().await } else { (None, None, Vec::new()) };
                let workflows = self.workflows().await;
                self.send(Msg::Loaded { online, settings, engine, problem, agents, workflows }).await;
            }
            Effect::ListAgents => {
                let online = self.api.online().await;
                let (engine, problem, agents) = if online { self.read_engine().await } else { (None, None, Vec::new()) };
                self.send(Msg::Agents { online, engine, problem, agents }).await;
            }
            Effect::ListWorkflows => {
                let workflows = self.workflows().await;
                self.send(Msg::Workflows(workflows)).await;
            }
            Effect::ListFolders => {
                let folders = self.folder_choices().await;
                self.send(Msg::Folders(folders)).await;
            }
            Effect::CheckFolder { path } => {
                let result = self.check_folder(&path).await;
                self.send(Msg::FolderChecked { result }).await;
            }
            Effect::StartAgentTurn { turn, body, thread_id, text, cursor, stop } => {
                self.agent_turn(turn, body, thread_id, &text, cursor, stop).await
            }
            Effect::StartWorkflow { turn, team, query, workspace, stop } => self.workflow(turn, &team, &query, workspace, stop).await,
            Effect::AnswerRequest { card, thread_id, request_id, approve, note } => {
                let result = self.answer_request(&thread_id, &request_id, approve, &note).await;
                self.send(Msg::RequestAnswered { card, approve, note, result }).await;
            }
            Effect::AnswerGate { card, run_id, node, ask_id, approve, note } => {
                let result = self.answer_gate(&run_id, &node, ask_id.as_deref(), approve, &note).await;
                self.send(Msg::GateAnswered { card, ask_id, approve, note, result }).await;
            }
            Effect::LoadPlan { thread_id } => {
                if let Ok(rows) = self.api.get("/api/engine/design/plans").await
                    && let Some(row) = plan_row_for(&rows, &thread_id)
                {
                    self.send(Msg::PlanFound { thread_id, row }).await;
                }
            }
            Effect::DecidePlan { card, approve, said, thread_id, revision, plan_hash } => {
                let verb = if approve { "approve" } else { "reject" };
                let path = format!("/api/engine/design/plans/{}/{verb}", seg(&thread_id));
                let result = match self.api.post(&path, &json!({"revision": revision, "planHash": plan_hash})).await {
                    Ok(_) => Ok(()),
                    Err(ApiError::Status { status: 403, .. }) => Err(web_approval(&crate::env::web_url(), "Inbox › Design plans")),
                    Err(err) => Err(err.to_string()),
                };
                self.send(Msg::PlanDecided { card, approve, said, result }).await;
            }
            Effect::Save(_) | Effect::OpenUrl(_) | Effect::Bell => {}
        }
    }

    /// 채팅 엔진의 준비와 상대 목록 — (준비됐나, 까닭과 고치는 법, 상대들).
    async fn read_engine(&self) -> (Option<bool>, Option<(String, String)>, Vec<Target>) {
        let status = self.api.get("/api/engine/status").await.unwrap_or(Value::Null);
        if let Some(problem) = engine_problem(&status) {
            return (Some(false), Some(problem), Vec::new());
        }
        match self.api.get("/api/engine/targets").await {
            Ok(doc) => (Some(true), None, targets_from(doc.get("targets").unwrap_or(&Value::Null))),
            Err(err) => {
                let why = format!("The chat engine could not list agents: {}", head(&squash(err.detail()), 200));
                (Some(false), Some((why, start_hint())), Vec::new())
            }
        }
    }

    /// Agent Teams 와 같은 팀 목록 — 서버가 없으면 데이터 뿌리의 저장본(실행은 `nabla run` 으로).
    async fn workflows(&self) -> Vec<Target> {
        match self.api.get("/api/structures").await {
            Ok(rows) => workflows_from(&rows),
            Err(_) => match &self.root {
                Some(root) => workflows_from(&Value::Array(crate::commands::list::local_structures(root))),
                None => Vec::new(),
            },
        }
    }

    /// 최근 폴더 + 등록한 프로젝트(중복 없이, 없거나 git 이 아닌 것은 뺀다).
    async fn folder_choices(&self) -> Vec<String> {
        let mut out: Vec<String> = Vec::new();
        for (path, key) in [("/api/folders/recent", "recent"), ("/api/folders/projects", "projects")] {
            let Ok(doc) = self.api.get(path).await else { continue };
            for row in doc.get(key).and_then(Value::as_array).into_iter().flatten() {
                let skip = row.get("exists") == Some(&Value::Bool(false))
                    || row.get("wsl").is_some_and(crate::pystr::truthy)
                    || row.get("is_git") == Some(&Value::Bool(false));
                let path = row.get("path").and_then(Value::as_str).or_else(|| row.as_str());
                if let Some(path) = path.filter(|p| !p.is_empty() && !skip)
                    && !out.iter().any(|known| known == path)
                {
                    out.push(path.to_string());
                }
            }
        }
        out
    }

    /// 웹 폴더 피커와 같은 판정 — 있고, 고를 수 있고, git 레포여야 한다(팀 run 이 같은 폴더를 쓴다).
    async fn check_folder(&self, path: &str) -> Result<String, (String, String)> {
        let doc = match self.api.get(&format!("/api/folders?path={}", seg(path))).await {
            Ok(doc) => doc,
            Err(err) => return Err((path.to_string(), err.detail().to_string())),
        };
        let real = doc.get("path").and_then(Value::as_str).unwrap_or(path).to_string();
        if !doc.is_object() || doc.get("selectable") == Some(&Value::Bool(false)) {
            return Err((real, "this folder can't be used as a workspace".into()));
        }
        if !doc.get("is_git").is_some_and(crate::pystr::truthy) {
            return Err((real, "not a git repository — teams work on a branch, so the folder must be a git repo".into()));
        }
        Ok(real)
    }

    async fn agent_turn(&self, turn: u64, body: Option<Value>, thread_id: Option<String>, text: &str, cursor: i64, stop: StopFlag) {
        let started = Instant::now();
        let failed = |error: String| Msg::TurnFailed { turn, error };
        if stop.requested() {
            self.send(failed("stopped before starting".into())).await;
            return;
        }
        let (thread_id, run_id) = match (body, thread_id) {
            (Some(body), _) => match self.api.post("/api/engine/threads", &body).await {
                Ok(res) => {
                    let Some(tid) = res.get("threadId").and_then(Value::as_str).map(str::to_string) else {
                        self.send(failed(format!("502: unexpected response: {}", head(&res.to_string(), 200)))).await;
                        return;
                    };
                    let run_id = res.get("runId").and_then(Value::as_str).map(str::to_string);
                    let target = body.get("agent").and_then(Value::as_str).unwrap_or_default().to_string();
                    self.send(Msg::ThreadStarted { turn, target, res }).await;
                    (tid, run_id)
                }
                Err(err) => {
                    self.send(failed(err.to_string())).await;
                    return;
                }
            },
            (None, Some(tid)) => {
                match self.api.post(&format!("/api/engine/threads/{}/messages", seg(&tid)), &json!({"text": text})).await {
                    Ok(res) => {
                        let run_id = res.get("runId").and_then(Value::as_str).map(str::to_string);
                        (tid, run_id)
                    }
                    Err(err) => {
                        self.send(failed(err.to_string())).await;
                        return;
                    }
                }
            }
            (None, None) => {
                self.send(failed("no conversation to continue".into())).await;
                return;
            }
        };
        self.follow_thread(turn, &thread_id, run_id, cursor, stop, started).await;
    }

    /// 대화 한 쪽 — `afterPosition` 뒤의 항목 `READ_LIMIT` 개까지.
    async fn read_page(&self, thread_id: &str, after: i64) -> Result<Value, String> {
        let path = format!("/api/engine/threads/{}?afterPosition={after}&limit={READ_LIMIT}&maxCharsPerItem={READ_CHARS}", seg(thread_id));
        match self.api.get(&path).await {
            Ok(view) if view.get("thread").is_some_and(Value::is_object) => Ok(view),
            Ok(other) => Err(format!("502: unexpected response: {}", head(&other.to_string(), 200))),
            Err(err) => Err(err.to_string()),
        }
    }

    /// 그 자리 뒤의 대화를 `self.pages` 쪽까지 읽는다 — 쪽마다 `nextPosition` 으로 이어(`hasMore`), 한 차례의 항목이 한 쪽을 넘어도 마지막 답을
    /// 놓치지 않는다. 항목은 한 목록으로 잇고, 나머지 칸(스레드 · run · 기다리는 요청)은 가장 늦게 읽은 쪽의 것이다. 쪽 상한에 닿았는데 뒤가
    /// 남았으면 이어 읽을 자리를 함께 돌려준다.
    async fn read_thread(&self, thread_id: &str, after: i64) -> Result<(Value, Option<i64>), String> {
        let mut view = self.read_page(thread_id, after).await?;
        let mut items = view.get("items").and_then(Value::as_array).cloned().unwrap_or_default();
        let mut position = after;
        let mut pages = 1;
        let more = loop {
            if !view.get("hasMore").is_some_and(truthy) {
                break None;
            }
            let Some(next) = view.get("nextPosition").and_then(Value::as_i64).filter(|next| *next > position) else { break None };
            if pages >= self.pages {
                break Some(next);
            }
            position = next;
            view = self.read_page(thread_id, next).await?;
            items.extend(view.get("items").and_then(Value::as_array).cloned().unwrap_or_default());
            pages += 1;
        };
        view["items"] = Value::Array(items);
        Ok((view, more))
    }

    /// 그 차례(`run_id`)가 끝날 때까지 대화를 읽어 흘린다(설계 §4.11 — 묻기). 사람의 답을 기다리는 동안은 더 느리게 묻는다.
    /// 멈춤을 아직 보내지 않았으면 읽기 · 쉬기를 기다리는 동안에도 멈춤을 본다 — 걸린 읽기가 멈춤을 늦추지 않게.
    async fn follow_thread(&self, turn: u64, thread_id: &str, run_id: Option<String>, cursor: i64, stop: StopFlag, started: Instant) {
        let mut reader = ThreadReader::new(cursor);
        let mut stop_at: Option<Instant> = None;
        // 앞 읽기가 쪽 상한에 닿아 남긴 자리 — 거기부터 잇는다
        let mut resume: Option<i64> = None;
        loop {
            if stop.requested() && stop_at.is_none() {
                stop_at = Some(Instant::now());
                let body = run_id.as_ref().map_or_else(|| json!({}), |r| json!({"runId": r}));
                let _ = self.api.post(&format!("/api/engine/threads/{}/stop", seg(thread_id)), &body).await;
            }
            let read = self.read_thread(thread_id, resume.unwrap_or(reader.cursor));
            let view = if stop_at.is_none() {
                match until_stop(&stop, read).await {
                    Some(view) => view,
                    None => continue,
                }
            } else {
                read.await
            };
            let (view, more) = match view {
                Ok(read) => read,
                Err(error) => {
                    self.send(Msg::TurnFailed { turn, error }).await;
                    return;
                }
            };
            reader.apply(view.get("items").unwrap_or(&Value::Null));
            resume = more;
            if more.is_some() {
                // 뒤가 남았다 — 끝을 판정하지 않고(마지막 답이 그 뒤에 있을 수 있다) 읽은 만큼 보이고 곧바로 잇는다
                self.send(Msg::ThreadView { turn, thread_id: thread_id.to_string(), run_id: run_id.clone(), view }).await;
                continue;
            }
            let run = run_of(&view, run_id.as_deref());
            let run_done = run.and_then(|r| r.get("status").and_then(Value::as_str)).is_some_and(|s| RUN_DONE.contains(&s));
            let thread = &view["thread"];
            let idle = run.is_none()
                && !thread.get("activeRunId").is_some_and(crate::pystr::truthy)
                && thread.get("status").and_then(Value::as_str).is_some_and(|s| RUN_DONE.contains(&s) || s == "idle");
            let seconds = started.elapsed().as_secs_f64();
            if run_id.is_none() || run_done || idle {
                self.send(Msg::TurnDone { turn, thread_id: thread_id.to_string(), run_id, view, seconds }).await;
                return;
            }
            if stop_at.is_some_and(|at| at.elapsed() > STOP_WAIT) {
                let mut view = view;
                view["gaveUp"] = Value::Bool(true);
                self.send(Msg::TurnDone { turn, thread_id: thread_id.to_string(), run_id, view, seconds }).await;
                return;
            }
            let wait = if pending_requests(&view).is_empty() { self.poll } else { self.poll * 4 };
            self.send(Msg::ThreadView { turn, thread_id: thread_id.to_string(), run_id: run_id.clone(), view }).await;
            if stop_at.is_none() {
                until_stop(&stop, tokio::time::sleep(wait)).await;
            } else {
                tokio::time::sleep(wait).await;
            }
        }
    }

    async fn workflow(&self, turn: u64, team: &str, query: &str, workspace: Option<String>, stop: StopFlag) {
        let mut body = json!({"structure_id": team, "query": query});
        if let Some(workspace) = workspace {
            body["workspace"] = Value::String(workspace);
        }
        let started = match self.api.post("/api/runs", &body).await {
            Ok(doc) => doc,
            Err(err) => {
                self.send(Msg::RunFailed { turn, error: err.to_string() }).await;
                return;
            }
        };
        let Some(run_id) = started.get("run_id").and_then(Value::as_str).map(str::to_string) else {
            self.send(Msg::RunFailed { turn, error: format!("500: unexpected response: {}", head(&started.to_string(), 200)) }).await;
            return;
        };
        let tx = self.tx.clone();
        let id = run_id.clone();
        let on_event = move |event: Value| {
            let (tx, run_id) = (tx.clone(), id.clone());
            async move {
                let _ = tx.send(Msg::RunEvent { turn, run_id, event }).await;
            }
        };
        let result = follow_run(&self.api, &run_id, on_event, &stop, Some(STOP_WAIT), self.poll).await;
        match result {
            // 기록을 다 읽지 못했어도(`gap`) 끝난 run 의 `node_executions` 가 카드의 흐름을 맞춘다(`reconcile`)
            Ok(followed) => self.send(Msg::RunDone { turn, run: followed.run }).await,
            Err(err) => self.send(Msg::RunFailed { turn, error: err.to_string() }).await,
        }
    }

    /// 게이트 하나에 답한다 — 그 질문의 `ask_id` 를 싣는다(D575, 지난 질문의 답이 새 질문을 풀지 않게). 이미 답을 받았거나 지난 질문이면
    /// (409), run 이 끝났거나 서버가 다시 떴으면(404) `Gone` 이다.
    async fn answer_gate(&self, run_id: &str, node: &str, ask_id: Option<&str>, approve: bool, note: &str) -> Answer {
        let verb = if approve { "approve" } else { "reject" };
        let path = format!("/api/runs/{}/nodes/{}/{verb}", seg(run_id), seg(node));
        let mut body = json!({"text": note});
        if let Some(ask_id) = ask_id {
            body["ask_id"] = Value::String(ask_id.to_string());
        }
        match self.api.post(&path, &body).await {
            Ok(_) => Answer::Done { noted: !note.is_empty() },
            Err(ApiError::Status { status: 404 | 409, .. }) => Answer::Gone,
            Err(ApiError::Status { status: 403, .. }) if approve => Answer::Failed(web_approval(&crate::env::web_url(), "")),
            Err(err) => Answer::Failed(err.to_string()),
        }
    }

    /// 엔진 요청 하나에 답한다 — 한마디는 거절에만 싣고, 그 요청이 한마디를 받지 않으면(400) 한마디 없이 다시 보낸다.
    async fn answer_request(&self, thread_id: &str, request_id: &str, approve: bool, note: &str) -> Answer {
        let path = format!("/api/engine/threads/{}/requests/{}", seg(thread_id), seg(request_id));
        let decision = if approve { "accept" } else { "decline" };
        let note = if approve { "" } else { note.trim() };
        let body = if note.is_empty() { json!({"decision": decision}) } else { json!({"decision": decision, "feedback": note}) };
        let first = self.api.post(&path, &body).await;
        let outcome = match first {
            Ok(_) => return Answer::Done { noted: !note.is_empty() },
            Err(ApiError::Status { status: 400, .. }) if !note.is_empty() => {
                self.api.post(&path, &json!({"decision": decision})).await.map(|_| false)
            }
            Err(err) => Err(err),
        };
        match outcome {
            Ok(noted) => Answer::Done { noted },
            Err(ApiError::Status { status: 404 | 409, .. }) => Answer::Gone,
            Err(ApiError::Status { status: 403, .. }) if approve => {
                Answer::Failed(web_approval(&crate::env::web_url(), "Inbox › Agents waiting for you"))
            }
            Err(err) => Answer::Failed(err.to_string()),
        }
    }
}

/// 승인 정책이 켜져 사람 확인 문이 브라우저 세션을 요구할 때(403)의 안내 — 웹 앱의 그 자리에서 답한다.
fn web_approval(web: &str, place: &str) -> String {
    let mut text = format!("403: Approve this in the web app: {web}");
    if !place.is_empty() {
        text.push_str(&format!(" ({place})"));
    }
    text
}

/// 브라우저로 연다 — http(s) 주소만, 못 열어도 주소는 화면에 보인다.
pub fn open_url(url: &str) {
    if !(url.starts_with("http://") || url.starts_with("https://")) {
        return;
    }
    let mut command = if cfg!(windows) {
        let mut c = std::process::Command::new("rundll32");
        c.args(["url.dll,FileProtocolHandler", url]);
        c
    } else if cfg!(target_os = "macos") {
        let mut c = std::process::Command::new("open");
        c.arg(url);
        c
    } else {
        let mut c = std::process::Command::new("xdg-open");
        c.arg(url);
        c
    };
    command.stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null());
    // 브라우저는 이 셸의 키 · 토큰 · 세션 자격을 쓸 일이 없다
    crate::childenv::scrub(&mut command);
    let _ = command.spawn();
}

#[cfg(test)]
#[path = "net_tests.rs"]
mod tests;
