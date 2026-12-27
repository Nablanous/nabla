//! 백엔드 감독(D145 · D146) — 동봉 파이썬의 `python -m backend.serve`(또는 스테이징한 네이티브 `nablad`)를 띄우고, 자기가 준 인스턴스 표지가
//! `/health` 로 되돌아올 때만 준비로 본다. `desktop/src/backend.js` 의 Rust 판이다.
//!
//! 수명 계약(D146): 셸은 serve 의 표준 입력 파이프를 쥐고 있다. 끝낼 때는 그것을 닫는다 — serve 가 도는 run 을 `stopped` 로 닫고 터미널을 거둔
//! 뒤 끝난다. 상한(20초)을 넘으면 죽인다. 백엔드는 처음부터 셸의 kill-on-close Job(`job_object.rs`) 안에서 뜬다 — 셸이 어떻게 끝나든(충돌 ·
//! 작업 관리자) 그 Job 의 핸들이 닫히며 백엔드와 그 자식 전부가 같이 끝난다. 백엔드가 자기 자식에 거는 Job(D117)은 그 안에 겹쳐 선다.
use std::ffi::OsString;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;
use tokio::sync::watch;

use crate::env::{backend_env, backend_extra, nabla_names, Extra};
use crate::http::{Loopback, Reply};
use crate::layout::CodeLayout;
use crate::logger::{rotate, Logger};
use crate::port::parse_serve_exit;

pub const READY_TIMEOUT: Duration = Duration::from_secs(120);
const READY_DELAYS_MS: [u64; 5] = [25, 50, 100, 150, 250];
pub const STOP_GRACE: Duration = Duration::from_secs(20);
pub const RUNS_STOP_WAIT: Duration = Duration::from_secs(15);
/// 엔진 조회는 백엔드가 열린 엔진 스레드를 50 개씩 엔진에 묻는다(한 번 5초 상한) — 다른 두 조회보다 길게 기다린다.
const ENGINE_TURNS_TIMEOUT: Duration = Duration::from_millis(8000);

/// 도는 일(창 닫기 · 업데이트 앞의 셈). 모르는 쪽은 `unknown` 에 적는다.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Work {
    pub server_runs: Vec<String>,
    pub cli_runs: usize,
    pub terminals: usize,
    pub terminal_ids: Vec<String>,
    pub engine_turns: Vec<String>,
    pub engine_unchecked: u64,
    pub unknown: Vec<String>,
}

/// 엔진에서 도는 차례 하나의 열쇠 — 스레드와 그 차례의 run. 화면(`UpdateDialog.jsx` 의 engineTurnKey)이 같은 식으로 짓는다.
pub fn engine_turn_key(row: &Value) -> String {
    let thread = match row.get("threadId") {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) | None => "undefined".to_owned(),
        Some(other) => other.to_string(),
    };
    let engine = row.get("engine");
    let run = engine
        .and_then(|e| e.get("activeRunId").filter(|v| truthy(v)).or_else(|| e.get("latestRunId").filter(|v| truthy(v))))
        .map(|v| v.as_str().map(str::to_owned).unwrap_or_else(|| v.to_string()))
        .unwrap_or_default();
    format!("{thread}#{run}")
}

fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::String(s) => !s.is_empty(),
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        _ => true,
    }
}

fn listed<'a>(reply: &'a Result<Reply, String>, key: &str) -> Option<&'a Vec<Value>> {
    match reply {
        Ok(Reply { status: 200, json: Some(json) }) => json.get(key).and_then(Value::as_array),
        _ => None,
    }
}

/// 세 조회(run · 터미널 · 엔진의 차례)의 결과 → 도는 일. 200 과 그 목록이 온 쪽만 센다. 모두 실패하면 오류다. 감독하지 않는 엔진(`unowned`)은
/// 끊길 차례가 없고, 켜진 엔진이 확인하지 못한 수를 말하지 않으면 하나로 본다.
pub fn count_work(runs: &Result<Reply, String>, terms: &Result<Reply, String>, engine: &Result<Reply, String>) -> Result<Work, String> {
    if let (Err(first), Err(_), Err(_)) = (runs, terms, engine) {
        return Err(first.clone());
    }
    let mut unknown = Vec::new();
    let all = listed(runs, "runs");
    let terminals = listed(terms, "terminals");
    let threads = listed(engine, "threads");
    if all.is_none() {
        unknown.push("runs".to_owned());
    }
    if terminals.is_none() {
        unknown.push("terminals".to_owned());
    }
    if threads.is_none() {
        unknown.push("engine".to_owned());
    }
    let said = threads.and_then(|_| engine.as_ref().ok()).and_then(|r| r.json.as_ref());
    let engine_mode = said.and_then(|s| s.get("engine")).and_then(Value::as_str);
    let unowned = engine_mode == Some("unowned");
    let turns: Vec<String> = if unowned { Vec::new() } else { threads.map(|t| t.iter().map(engine_turn_key).collect()).unwrap_or_default() };
    let unchecked = match said {
        None => 0,
        Some(_) if unowned || engine_mode == Some("off") => 0,
        Some(s) => s.get("unchecked").and_then(Value::as_u64).unwrap_or(1),
    };
    let runs = all.cloned().unwrap_or_default();
    let is_cli = |r: &Value| r.get("source").and_then(Value::as_str) == Some("cli");
    let id_of = |v: Option<&Value>| v.map(|v| v.as_str().map(str::to_owned).unwrap_or_else(|| v.to_string())).unwrap_or_default();
    let terminals = terminals.cloned().unwrap_or_default();
    Ok(Work {
        server_runs: runs.iter().filter(|r| !is_cli(r)).map(|r| id_of(r.get("run_id"))).collect(),
        cli_runs: runs.iter().filter(|r| is_cli(r)).count(),
        terminals: terminals.len(),
        terminal_ids: terminals.iter().map(|t| id_of(t.get("id"))).collect(),
        engine_turns: turns,
        engine_unchecked: unchecked,
        unknown,
    })
}

/// 멈춘 run 의 확인(R7-A F7) — 고른 run 가운데 아직 목록에 있는 수. 200 이고 `runs` 가 진짜 목록일 때만 답한다(그 밖은 확인하지 못했다).
pub fn runs_left(reply: &Reply, ids: &[String]) -> Option<usize> {
    if reply.status != 200 {
        return None;
    }
    let runs = reply.json.as_ref()?.get("runs")?.as_array()?;
    Some(runs.iter().filter(|r| r.get("run_id").and_then(Value::as_str).is_some_and(|id| ids.iter().any(|x| x == id))).count())
}

/// 씨앗(D147) — 매니페스트가 있는 씨앗 폴더만 백엔드에 넘긴다.
pub fn seed_dir(seed: &Path) -> Option<PathBuf> {
    seed.join("seed-manifest.json").is_file().then(|| seed.to_path_buf())
}

/// 이번 실행이 쓴 로그만 — 기동 직전 오프셋 뒤의 바이트(지난 세션의 접근 로그가 끼지 않게).
pub fn tail_since(file: &Path, offset: u64, bytes: u64) -> String {
    let Ok(mut f) = std::fs::File::open(file) else { return String::new() };
    let Ok(end) = f.metadata().map(|m| m.len()) else { return String::new() };
    let start = offset.max(end.saturating_sub(bytes));
    if start >= end || f.seek(SeekFrom::Start(start)).is_err() {
        return String::new();
    }
    let mut buf = Vec::new();
    let _ = f.take(end - start).read_to_end(&mut buf);
    String::from_utf8_lossy(&buf).into_owned()
}

fn size_of(file: &Path) -> u64 {
    std::fs::metadata(file).map(|m| m.len()).unwrap_or(0)
}

/// 백엔드의 끝 — 코드(있으면)와 스폰 오류.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Exit {
    pub code: Option<i64>,
    pub error: Option<String>,
}

/// 준비 전에 끝났다 — 로그 끝의 표지와 함께.
#[derive(Debug)]
pub struct StartError {
    pub message: String,
    pub exited: Option<Exit>,
    pub mark: Option<Value>,
}

impl std::fmt::Display for StartError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

pub struct Backend {
    pub instance: String,
    pub port: u16,
    pub origin: String,
    pub log_file: PathBuf,
    program: String,
    root: PathBuf,
    child: Arc<Mutex<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    #[cfg(windows)]
    job: crate::job_object::Job,
    exit_rx: watch::Receiver<Option<Exit>>,
    started: Instant,
    log_offset: u64,
    http: Loopback,
    log: Logger,
}

impl Backend {
    /// 띄운다. 셸이 싣는 `NABLA_*` 는 env.rs 가 짓고, 판마다 다른 것은 `extra_env` 로 들어온다(S19).
    pub fn start(code: &CodeLayout, root: &Path, port: u16, log: &Logger, extra_env: &Extra) -> Result<Backend, StartError> {
        let fail = |message: String| StartError { message, exited: None, mark: None };
        std::fs::create_dir_all(root.join("logs")).map_err(|e| fail(format!("could not create the logs folder: {e}")))?;
        let seed = seed_dir(&code.seed);
        if seed.is_none() {
            log.warn("no seed folder; the data root starts empty", &serde_json::json!({ "seed": code.seed }));
        }
        let log_file = root.join("logs").join("backend.log");
        rotate(&log_file);
        let instance = random_uuid();
        let origin = format!("http://127.0.0.1:{port}");
        let extra = backend_extra(root, &code.dist, seed.as_deref(), extra_env);
        let env = backend_env(std::env::vars_os(), &extra);
        let names = nabla_names(&extra).join(",");
        let (program, mut args): (PathBuf, Vec<String>) = match &code.backend_bin {
            Some(bin) => (bin.clone(), Vec::new()),
            None => (code.python.clone(), ["-X", "utf8", "-B", "-m", "backend.serve"].map(str::to_owned).to_vec()),
        };
        args.extend(["--port".into(), port.to_string(), "--instance".into(), instance.clone(), "--exit-on-stdin-eof".into(), "--nabla-names".into(), names]);
        let log_offset = size_of(&log_file);
        // 기록 실패가 기동을 막지 않는다 — 로그를 못 열면 출력을 버리고 띄운다.
        let sink = std::fs::OpenOptions::new().create(true).append(true).open(&log_file).ok().and_then(|mut f| {
            let stamp = crate::logger::timestamp();
            let _ = write!(f, "\n----- {stamp} backend start port={port} instance={instance} -----\n");
            f.try_clone().ok().map(|dup| (f, dup))
        });
        let (out, err) = match sink {
            Some((a, b)) => (Stdio::from(a), Stdio::from(b)),
            None => {
                log.warn("backend log is not writable", &Value::Null);
                (Stdio::null(), Stdio::null())
            }
        };
        let mut cmd = Command::new(&program);
        cmd.args(&args)
            .current_dir(&code.app_dir)
            .env_clear()
            .envs(env.iter().map(|(k, v)| (k as &OsString, v as &OsString)))
            .stdin(Stdio::piped())
            .stdout(out)
            .stderr(err);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            // 처음부터 Job 안에서 돌게 멈춘 채 만들고, Job 에 넣은 뒤 깨운다 — 그 사이에 손자가 Job 밖으로 새지 않는다.
            cmd.creation_flags(crate::job_object::CREATE_NO_WINDOW | crate::job_object::CREATE_SUSPENDED);
        }
        let started = Instant::now();
        let (exit_tx, exit_rx) = watch::channel(None);
        let program_text = program.to_string_lossy().into_owned();
        let mut child = match cmd.spawn() {
            Ok(child) => child,
            Err(e) => {
                log.error("backend spawn error", &serde_json::json!({ "error": e.to_string() }));
                let exit = Exit { code: None, error: Some(e.to_string()) };
                return Err(StartError { message: format!("could not start {program_text}: {e}"), exited: Some(exit), mark: None });
            }
        };
        // Job 에 못 넣으면 깨우지 않고 끝낸다 — Job 밖의 백엔드는 셸이 죽어도 자손과 함께 남는다
        #[cfg(windows)]
        let job = match crate::job_object::adopt_suspended(&mut child, crate::job_object::Job::kill_on_close()) {
            Ok(job) => job,
            Err(e) => {
                log.error("the backend could not enter its job; it was ended before it ran", &serde_json::json!({ "error": e }));
                let exit = Exit { code: None, error: Some(e.clone()) };
                return Err(StartError { message: format!("could not start {program_text} inside its job: {e}"), exited: Some(exit), mark: None });
            }
        };
        let stdin = child.stdin.take();
        log.info("backend spawned", &serde_json::json!({ "pid": child.id(), "port": port, "program": program_text }));
        let child = Arc::new(Mutex::new(child));
        spawn_exit_watch(child.clone(), exit_tx, log.clone());
        Ok(Backend {
            instance,
            port,
            origin,
            log_file,
            program: program_text,
            root: root.to_path_buf(),
            child,
            stdin: Mutex::new(stdin),
            #[cfg(windows)]
            job,
            exit_rx,
            started,
            log_offset,
            http: Loopback::new(),
            log: log.clone(),
        })
    }

    pub fn pid(&self) -> u32 {
        self.child.lock().unwrap_or_else(|e| e.into_inner()).id()
    }

    pub fn exited(&self) -> Option<Exit> {
        self.exit_rx.borrow().clone()
    }

    pub fn is_alive(&self) -> bool {
        self.exited().is_none()
    }

    /// 끝날 때까지 기다린다(상한). 시간 안에 끝나지 않으면 None.
    pub async fn wait_exit(&self, within: Duration) -> Option<Exit> {
        let mut rx = self.exit_rx.clone();
        tokio::time::timeout(within, async {
            loop {
                if let Some(exit) = rx.borrow_and_update().clone() {
                    return exit;
                }
                if rx.changed().await.is_err() {
                    return Exit { code: None, error: Some("the exit watch ended".into()) };
                }
            }
        })
        .await
        .ok()
    }

    /// 출처의 토큰 파일 — 준비 뒤에 읽는다. 값은 로그에 싣지 않는다.
    pub fn access_token(&self) -> Result<String, String> {
        let token = std::fs::read_to_string(self.root.join("config").join("api-token")).map_err(|e| e.to_string())?.trim().to_owned();
        if token.len() < 24 {
            return Err("Nabla API token must contain at least 24 characters".into());
        }
        Ok(token)
    }

    pub async fn wait_ready(&self) -> Result<Value, StartError> {
        let deadline = self.started + READY_TIMEOUT;
        let mut probe = 0usize;
        while Instant::now() < deadline {
            if let Some(exit) = self.exited() {
                let tail = tail_since(&self.log_file, self.log_offset, 4000);
                let why = match &exit.error {
                    Some(e) => format!("could not start {}: {e}", self.program),
                    None => format!("backend exited ({}) before it was ready", exit.code.map_or("signal".into(), |c| c.to_string())),
                };
                return Err(StartError { message: format!("{why}\n{tail}"), mark: parse_serve_exit(&tail), exited: Some(exit) });
            }
            if let Ok(Reply { status: 200, json: Some(json) }) = self.http.get(self.port, "/health", Duration::from_secs(2), None).await {
                if json.get("instance").and_then(Value::as_str) == Some(self.instance.as_str()) {
                    self.access_token().map_err(|e| StartError { message: e, exited: None, mark: None })?;
                    self.log.info(
                        "backend ready",
                        &serde_json::json!({ "ms": self.started.elapsed().as_millis() as u64, "version": json.get("version"), "pid": json.get("pid") }),
                    );
                    return Ok(json);
                }
                self.log.warn("another server answers on this port", &serde_json::json!({ "instance": json.get("instance") }));
            }
            let next = READY_DELAYS_MS[probe.min(READY_DELAYS_MS.len() - 1)];
            probe += 1;
            let left = deadline.saturating_duration_since(Instant::now());
            tokio::time::sleep(Duration::from_millis(next).min(left)).await;
        }
        Err(StartError {
            message: format!("backend did not answer /health within {}s:\n{}", READY_TIMEOUT.as_secs(), tail_since(&self.log_file, self.log_offset, 4000)),
            exited: None,
            mark: None,
        })
    }

    /// Job 에 남은 것을 끝낸다 — 백엔드가 이미 끝났어도 그것이 띄운 엔진 · 에이전트는 Job 안에 남아 있을 수 있다.
    fn end_job(&self) {
        #[cfg(windows)]
        self.job.terminate();
    }

    /// 정상 종료 — 수명 신호를 닫고 기다린다. 상한을 넘으면 트리째 죽인다(`kill: false` 면 죽이지 않고 None — 업데이트 설치는 트리째 끝낸다).
    /// 백엔드가 끝난 뒤에 Job 에 남은 자손도 거둔다.
    pub async fn stop(&self, grace: Duration, kill: bool) -> Option<Exit> {
        if let Some(exit) = self.exited() {
            self.end_job();
            return Some(exit);
        }
        drop(self.stdin.lock().unwrap_or_else(|e| e.into_inner()).take());
        if let Some(exit) = self.wait_exit(grace).await {
            self.end_job();
            return Some(exit);
        }
        if !kill {
            return None;
        }
        self.log.warn("backend did not stop within the grace period; killing it", &serde_json::json!({ "graceMs": grace.as_millis() as u64 }));
        self.end_job();
        let _ = self.child.lock().unwrap_or_else(|e| e.into_inner()).kill();
        self.wait_exit(Duration::from_secs(5)).await
    }

    /// 프로세스 트리째 끝낸다(업데이트 설치의 되돌리지 않는 단계) — 백엔드가 이미 끝났든 아니든 Job 전체를 끝낸다(부모 PID 로 고르는 taskkill 과
    /// 달리 PID 가 재사용된 남의 고아를 고를 일이 없고, 먼저 끝난 백엔드의 손자도 남지 않는다).
    pub async fn kill_tree(&self) -> Option<Exit> {
        if self.is_alive() {
            self.log.warn("ending the backend process tree", &serde_json::json!({ "pid": self.pid() }));
        }
        self.end_job();
        if let Some(exit) = self.exited() {
            return Some(exit);
        }
        let _ = self.child.lock().unwrap_or_else(|e| e.into_inner()).kill();
        self.wait_exit(Duration::from_secs(5)).await
    }

    async fn api(&self, route: &str, timeout: Duration) -> Result<Reply, String> {
        let token = self.access_token()?;
        self.http.get(self.port, route, timeout, Some(&token)).await
    }

    /// 창을 닫기 전 · 업데이트 전에 셀 도는 일 — 하나가 실패해도 다른 쪽은 센다. 모두 실패해야 오류다.
    pub async fn busy_work(&self) -> Result<Work, String> {
        let (runs, terms, engine) = tokio::join!(
            self.api("/api/runs/active", Duration::from_secs(3)),
            self.api("/api/terminals", Duration::from_secs(3)),
            self.api("/api/engine/threads?active=1", ENGINE_TURNS_TIMEOUT),
        );
        count_work(&runs, &terms, &engine)
    }

    /// 서버 run 마다 정지를 보내고, 목록에서 빠질 때까지 기다린다(상한).
    pub async fn stop_runs(&self, ids: &[String], wait: Duration) -> bool {
        let Ok(token) = self.access_token() else { return false };
        let stops = ids.iter().map(|id| {
            let route = format!("/api/runs/{}/stop", url::form_urlencoded::byte_serialize(id.as_bytes()).collect::<String>());
            let token = token.clone();
            async move {
                if let Err(e) = self.http.post(self.port, &route, Duration::from_secs(5), Some(&token)).await {
                    self.log.warn("stop request failed", &serde_json::json!({ "id": id, "error": e }));
                }
            }
        });
        futures_util::future::join_all(stops).await;
        let deadline = Instant::now() + wait;
        while Instant::now() < deadline {
            match self.api("/api/runs/active", Duration::from_secs(3)).await {
                Ok(reply) => match runs_left(&reply, ids) {
                    None => return false,
                    Some(0) => return true,
                    Some(_) => {}
                },
                Err(_) => return false,
            }
            tokio::time::sleep(Duration::from_millis(300)).await;
        }
        self.log.warn("runs still active after stop requests", &serde_json::json!({ "ids": ids }));
        false
    }

    async fn status_field(&self, route: &str, field: &str, needs_available: bool) -> Option<String> {
        let reply = self.api(route, Duration::from_secs(3)).await.ok()?;
        let json = reply.json.filter(|_| reply.status == 200)?;
        if needs_available && json.get("available") != Some(&Value::Bool(true)) {
            return None;
        }
        json.get(field).and_then(Value::as_str).map(str::to_owned)
    }

    /// 서버가 검증한 Supabase 인증 출처(D507).
    pub async fn auth_origin(&self) -> Option<String> {
        self.status_field("/api/auth/status", "auth_origin", false).await
    }

    /// Nabla 계정 프로젝트의 인증 출처(D664).
    pub async fn plan_auth_origin(&self) -> Option<String> {
        self.status_field("/api/plan/account", "auth_origin", true).await
    }

    /// Nabla Connect Relay 출처(D684).
    pub async fn connect_relay_origin(&self) -> Option<String> {
        self.status_field("/api/connect/status", "relay_url", false).await
    }
}

/// 끝을 지켜본다 — 막는 `wait` 대신 짧은 간격으로 묻는다(정지 · 강제 종료가 같은 손잡이를 쓰게).
fn spawn_exit_watch(child: Arc<Mutex<Child>>, tx: watch::Sender<Option<Exit>>, log: Logger) {
    std::thread::Builder::new()
        .name("nabla-backend-exit".into())
        .spawn(move || loop {
            let status = child.lock().unwrap_or_else(|e| e.into_inner()).try_wait();
            match status {
                Ok(Some(status)) => {
                    let code = status.code().map(i64::from);
                    log.info("backend exited", &serde_json::json!({ "code": code }));
                    let _ = tx.send(Some(Exit { code, error: None }));
                    return;
                }
                Ok(None) => std::thread::sleep(Duration::from_millis(100)),
                Err(e) => {
                    let _ = tx.send(Some(Exit { code: None, error: Some(e.to_string()) }));
                    return;
                }
            }
        })
        .expect("the backend exit watch starts");
}

/// 셸이 띄우지 않은 프로세스(앞 셸이 남긴 자기 옛 백엔드)를 끝내고 사라질 때까지 기다린다. 판정(자기 것인가)은 부르는 쪽이 port.rs 로 한다.
pub async fn end_process(pid: u32, timeout: Duration) -> bool {
    if !crate::job_object::terminate_pid(pid) {
        return true;
    }
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if !crate::engine::pid_alive(pid) {
            return true;
        }
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    false
}

/// RFC 4122 v4 꼴의 무작위 표지.
pub fn random_uuid() -> String {
    let mut b = [0u8; 16];
    getrandom::fill(&mut b).expect("the OS random source works");
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    let h = crate::layout::hex(&b);
    format!("{}-{}-{}-{}-{}", &h[0..8], &h[8..12], &h[12..16], &h[16..20], &h[20..32])
}

/// `prefix_` + 16진 16자 — 칸 · 묻기 · 대화상자 · 내려받기의 표지.
pub fn random_token(prefix: &str) -> String {
    let mut b = [0u8; 8];
    getrandom::fill(&mut b).expect("the OS random source works");
    format!("{prefix}_{}", crate::layout::hex(&b))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn ok(json: Value) -> Result<Reply, String> {
        Ok(Reply { status: 200, json: Some(json) })
    }

    #[test]
    fn work_is_counted_from_the_answers_that_came_back() {
        let runs = ok(json!({"runs": [{"run_id": "r1", "source": "ui"}, {"run_id": "r2", "source": "cli"}]}));
        let terms = ok(json!({"terminals": [{"id": "t1"}]}));
        let engine = ok(json!({"engine": "on", "threads": [{"threadId": "th", "engine": {"activeRunId": "run9"}}], "unchecked": 2}));
        let work = count_work(&runs, &terms, &engine).unwrap();
        assert_eq!(work.server_runs, vec!["r1"]);
        assert_eq!(work.cli_runs, 1);
        assert_eq!(work.terminal_ids, vec!["t1"]);
        assert_eq!(work.engine_turns, vec!["th#run9"]);
        assert_eq!(work.engine_unchecked, 2);
        assert!(work.unknown.is_empty());
    }

    #[test]
    fn unanswered_parts_are_unknown_and_all_failing_is_an_error() {
        let failed = Err("ECONNREFUSED".to_owned());
        let error_reply = Ok(Reply { status: 503, json: Some(json!({"detail": "engine down"})) });
        let work = count_work(&ok(json!({"runs": []})), &failed, &error_reply).unwrap();
        assert_eq!(work.unknown, vec!["terminals", "engine"]);
        assert_eq!(work.engine_unchecked, 0);
        assert_eq!(count_work(&failed, &failed, &failed), Err("ECONNREFUSED".to_owned()));
    }

    #[test]
    fn engines_the_backend_does_not_own_have_nothing_to_interrupt() {
        let unowned = ok(json!({"engine": "unowned", "threads": [{"threadId": "x", "engine": {}}], "unchecked": 4}));
        let work = count_work(&ok(json!({"runs": []})), &ok(json!({"terminals": []})), &unowned).unwrap();
        assert!(work.engine_turns.is_empty());
        assert_eq!(work.engine_unchecked, 0);
        let silent = ok(json!({"engine": "on", "threads": []}));
        assert_eq!(count_work(&ok(json!({"runs": []})), &ok(json!({"terminals": []})), &silent).unwrap().engine_unchecked, 1);
        let off = ok(json!({"engine": "off", "threads": []}));
        assert_eq!(count_work(&ok(json!({"runs": []})), &ok(json!({"terminals": []})), &off).unwrap().engine_unchecked, 0);
    }

    #[test]
    fn turn_keys_prefer_the_active_run() {
        assert_eq!(engine_turn_key(&json!({"threadId": "t", "engine": {"activeRunId": "a", "latestRunId": "l"}})), "t#a");
        assert_eq!(engine_turn_key(&json!({"threadId": "t", "engine": {"activeRunId": "", "latestRunId": "l"}})), "t#l");
        assert_eq!(engine_turn_key(&json!({"threadId": "t"})), "t#");
    }

    #[test]
    fn runs_left_needs_a_real_list() {
        let ids = vec!["a".to_owned(), "b".to_owned()];
        assert_eq!(runs_left(&Reply { status: 200, json: Some(json!({"runs": [{"run_id": "a"}, {"run_id": "z"}]})) }, &ids), Some(1));
        assert_eq!(runs_left(&Reply { status: 200, json: Some(json!({"runs": []})) }, &ids), Some(0));
        assert_eq!(runs_left(&Reply { status: 500, json: Some(json!({"runs": []})) }, &ids), None);
        assert_eq!(runs_left(&Reply { status: 200, json: Some(json!({"detail": "x"})) }, &ids), None);
    }

    #[test]
    fn the_log_tail_reads_only_this_run() {
        let dir = std::env::temp_dir().join(format!("nabla-tail-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("backend.log");
        std::fs::write(&file, "old session\n").unwrap();
        let offset = size_of(&file);
        std::fs::OpenOptions::new().append(true).open(&file).unwrap().write_all(b"NABLA_SERVE_EXIT {\"code\":4}\n").unwrap();
        assert_eq!(tail_since(&file, offset, 4000), "NABLA_SERVE_EXIT {\"code\":4}\n");
        assert_eq!(tail_since(&file, 0, 5), "\":4}\n", "the byte cap keeps the end of the log");
        assert_eq!(tail_since(&dir.join("missing.log"), 0, 10), "");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn seeds_need_a_manifest() {
        let dir = std::env::temp_dir().join(format!("nabla-seed-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(seed_dir(&dir), None);
        std::fs::write(dir.join("seed-manifest.json"), "{}").unwrap();
        assert_eq!(seed_dir(&dir), Some(dir.clone()));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn random_ids_have_their_shapes() {
        let id = random_uuid();
        assert_eq!(id.len(), 36);
        assert_eq!(&id[14..15], "4");
        assert!(crate::browser::policy::is_tab_id(&random_token("bt")));
    }
}
