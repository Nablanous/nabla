//! 시험용 가짜 Nabla 서버 — 루프백 포트 하나에서 `nabla` 가 부르는 라우트만 답한다. HTTP/1.1 은 손으로 읽고, run 스트림
//! (`/api/runs/{id}/stream`)은 진짜 WebSocket 으로 답한다(손으로 한 핸드셰이크 뒤 tokio-tungstenite 의 서버 쪽 흐름).
//! 받은 요청은 `requests` 에 쌓여 시험이 본문까지 대 본다. 토큰 · 자격은 쓰지 않는다 — 시험이 준 가짜 토큰이 머리에 실렸는지만 센다.

use std::net::SocketAddr;
use std::path::PathBuf;
use std::process::{Child, Command, Output, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, OnceLock, mpsc};
use std::time::{Duration, Instant};

use futures_util::SinkExt;
use serde_json::{Value, json};
use sha1::{Digest, Sha1};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpSocket, TcpStream};
use tokio_tungstenite::WebSocketStream;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::tungstenite::protocol::Role;

/// 시험용 가짜 토큰 — 길이(24자 이상)만 맞춘 글자다
pub const TEST_TOKEN: &str = "test-only-token-not-a-secret-0001";

#[derive(Clone, Debug)]
pub struct Request {
    pub method: String,
    pub path: String,
    pub body: Value,
    pub bearer: bool,
    pub websocket: bool,
}

/// 가짜 서버가 연기할 run 하나.
#[derive(Clone)]
pub struct Scenario {
    pub events: Vec<Value>,
    pub final_run: Value,
    /// WebSocket 스트림으로 보낸다(아니면 스트림을 404 로 닫아 폴링으로 잇게 한다)
    pub websocket: bool,
    /// 정지를 받을 때까지 끝나지 않는다
    pub hold_until_stop: bool,
    /// 정지를 받아도 끝나지 않는다 — 도는 모델 호출을 기다리는 서버처럼(Ctrl-C 두 번 시험)
    pub hold_forever: bool,
    /// `POST /api/runs` 의 거절(상태, 몸)
    pub start_error: Option<(u16, Value)>,
    pub start_answer: Value,
    /// 스트림이 앞의 N 개만 보내고 결과 없이 끊긴다
    pub ws_drop_after: Option<usize>,
    /// run 이 이미 끝났다 — 폴링이 이벤트 없이 끝난 기록을 곧바로 돌려준다(진짜 서버가 끝난 run 에 그렇게 답한다)
    pub finished: bool,
    /// 시작 · 재개의 답을 그만큼 늦춘다
    pub start_delay: Option<Duration>,
    /// 폴링(`GET /api/runs/{id}?…`)이 답하지 않는다
    pub stall_polls: bool,
    /// 처음 N 번의 `POST /stop` 을 503 으로 돌려준다(정지는 받지 않는다)
    pub stop_failures: usize,
    /// 처음 N 번의 `GET /api/runs/{id}/events` 를 503 으로 돌려준다
    pub events_failures: usize,
    /// 처음 N 번의 폴링(`GET /api/runs/{id}?…`)을 503 으로 돌려준다
    pub poll_failures: usize,
}

impl Default for Scenario {
    fn default() -> Self {
        Scenario {
            events: Vec::new(),
            final_run: json!({"run_id": "r1", "status": "completed", "final_output": "", "totals": {"calls": 0, "seconds": 0.1}}),
            websocket: true,
            hold_until_stop: false,
            hold_forever: false,
            start_error: None,
            start_answer: json!({"run_id": "r1", "workspace": null, "warnings": []}),
            ws_drop_after: None,
            finished: false,
            start_delay: None,
            stall_polls: false,
            stop_failures: 0,
            events_failures: 0,
            poll_failures: 0,
        }
    }
}

pub struct Mock {
    pub addr: SocketAddr,
    requests: Arc<Mutex<Vec<Request>>>,
    stopped: Arc<AtomicBool>,
}

struct Shared {
    scenario: Scenario,
    requests: Arc<Mutex<Vec<Request>>>,
    stopped: Arc<AtomicBool>,
    polled: AtomicBool,
    stop_calls: AtomicUsize,
    events_calls: AtomicUsize,
    poll_calls: AtomicUsize,
}

impl Mock {
    pub fn start(scenario: Scenario) -> Mock {
        let requests = Arc::new(Mutex::new(Vec::new()));
        let stopped = Arc::new(AtomicBool::new(false));
        let shared = Arc::new(Shared {
            scenario,
            requests: requests.clone(),
            stopped: stopped.clone(),
            polled: AtomicBool::new(false),
            stop_calls: AtomicUsize::new(0),
            events_calls: AtomicUsize::new(0),
            poll_calls: AtomicUsize::new(0),
        });
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let runtime = tokio::runtime::Builder::new_current_thread().enable_all().build().expect("runtime");
            runtime.block_on(async move {
                let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
                tx.send(listener.local_addr().expect("addr")).expect("send addr");
                loop {
                    let Ok((stream, _)) = listener.accept().await else { break };
                    let shared = shared.clone();
                    tokio::spawn(async move {
                        let _ = handle(stream, shared).await;
                    });
                }
            });
        });
        let addr = rx.recv_timeout(Duration::from_secs(5)).expect("mock server address");
        Mock { addr, requests, stopped }
    }

    pub fn url(&self) -> String {
        format!("http://{}", self.addr)
    }

    pub fn requests(&self) -> Vec<Request> {
        self.requests.lock().unwrap().clone()
    }

    pub fn find(&self, method: &str, path_prefix: &str) -> Option<Request> {
        self.requests().into_iter().find(|r| r.method == method && r.path.starts_with(path_prefix))
    }

    pub fn stopped(&self) -> bool {
        self.stopped.load(Ordering::SeqCst)
    }
}

fn accept_key(key: &str) -> String {
    let mut hasher = Sha1::new();
    hasher.update(key.as_bytes());
    hasher.update(b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
    base64(&hasher.finalize())
}

fn base64(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for chunk in bytes.chunks(3) {
        let n = (u32::from(chunk[0]) << 16) | (u32::from(*chunk.get(1).unwrap_or(&0)) << 8) | u32::from(*chunk.get(2).unwrap_or(&0));
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(ALPHABET[((n >> (18 - 6 * i)) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

async fn respond(stream: &mut TcpStream, status: u16, body: &Value) -> std::io::Result<()> {
    let text = body.to_string();
    let head =
        format!("HTTP/1.1 {status} X\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n", text.len());
    stream.write_all(head.as_bytes()).await?;
    stream.write_all(text.as_bytes()).await?;
    stream.flush().await
}

async fn handle(mut stream: TcpStream, shared: Arc<Shared>) -> std::io::Result<()> {
    let mut buf = Vec::new();
    let mut chunk = [0u8; 4096];
    let head_end = loop {
        let n = stream.read(&mut chunk).await?;
        if n == 0 {
            return Ok(());
        }
        buf.extend_from_slice(&chunk[..n]);
        if let Some(at) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break at + 4;
        }
    };
    let head = String::from_utf8_lossy(&buf[..head_end]).to_string();
    let mut lines = head.split("\r\n");
    let mut first = lines.next().unwrap_or_default().split(' ');
    let method = first.next().unwrap_or_default().to_string();
    let path = first.next().unwrap_or_default().to_string();
    let headers: Vec<(String, String)> =
        lines.filter_map(|l| l.split_once(':').map(|(k, v)| (k.trim().to_ascii_lowercase(), v.trim().to_string()))).collect();
    let header = |name: &str| headers.iter().find(|(k, _)| k == name).map(|(_, v)| v.clone());
    let length: usize = header("content-length").and_then(|v| v.parse().ok()).unwrap_or(0);
    while buf.len() < head_end + length {
        let n = stream.read(&mut chunk).await?;
        if n == 0 {
            break;
        }
        buf.extend_from_slice(&chunk[..n]);
    }
    let body: Value = serde_json::from_slice(&buf[head_end..(head_end + length).min(buf.len())]).unwrap_or(Value::Null);
    let bearer = header("authorization").as_deref() == Some(&format!("Bearer {TEST_TOKEN}"));
    let websocket = header("upgrade").is_some_and(|u| u.eq_ignore_ascii_case("websocket"));
    shared.requests.lock().unwrap().push(Request { method: method.clone(), path: path.clone(), body: body.clone(), bearer, websocket });
    let scenario = &shared.scenario;
    let route = path.split('?').next().unwrap_or_default().to_string();
    if websocket && route.ends_with("/stream") {
        if !scenario.websocket {
            return respond(&mut stream, 404, &json!({"detail": "Not Found"})).await;
        }
        let key = header("sec-websocket-key").unwrap_or_default();
        let reply = format!(
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {}\r\n\r\n",
            accept_key(&key)
        );
        stream.write_all(reply.as_bytes()).await?;
        let mut ws = WebSocketStream::from_raw_socket(stream, Role::Server, None).await;
        for event in scenario.events.iter().take(scenario.ws_drop_after.unwrap_or(usize::MAX)) {
            ws.send(Message::text(event.to_string())).await.map_err(std::io::Error::other)?;
        }
        if scenario.ws_drop_after.is_some() {
            // 닫는 틀 없이 연결을 놓는다 — 서버가 죽거나 길이 끊긴 것처럼
            drop(ws);
            return Ok(());
        }
        while scenario.hold_forever || (scenario.hold_until_stop && !shared.stopped.load(Ordering::SeqCst)) {
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
        let run = final_run(&shared);
        ws.send(Message::text(json!({"event": "result", "run": run}).to_string())).await.map_err(std::io::Error::other)?;
        let _ = ws.close(None).await;
        return Ok(());
    }
    let starting = method == "POST" && (route == "/api/runs" || route.ends_with("/resume"));
    if let (true, Some(delay)) = (starting, scenario.start_delay) {
        tokio::time::sleep(delay).await;
    }
    let polling = method == "GET" && route.starts_with("/api/runs/") && !route.ends_with("/events") && route.matches('/').count() == 3;
    if polling && scenario.stall_polls {
        tokio::time::sleep(Duration::from_secs(3600)).await;
    }
    let (status, answer) = route_answer(&shared, &method, &route, &path, &body);
    respond(&mut stream, status, &answer).await
}

/// `?since=N` 같은 질의 값 하나.
fn query_number(path: &str, name: &str) -> Option<usize> {
    path.split(['?', '&']).find_map(|part| part.strip_prefix(&format!("{name}="))).and_then(|v| v.parse().ok())
}

fn final_run(shared: &Shared) -> Value {
    let mut run = shared.scenario.final_run.clone();
    if shared.scenario.hold_until_stop && shared.stopped.load(Ordering::SeqCst) {
        run["status"] = json!("stopped");
    }
    run
}

fn route_answer(shared: &Shared, method: &str, route: &str, path: &str, body: &Value) -> (u16, Value) {
    let scenario = &shared.scenario;
    match (method, route) {
        ("GET", "/health") => (200, json!({"ok": true, "version": "test", "commit": "abc12345", "root": "/srv/nabla"})),
        ("GET", "/api/engine/status") => (200, json!({"configured": true, "reachable": true})),
        ("GET", "/api/structures") => (
            200,
            json!([
                {"meta": {"id": "alpha", "name": "Alpha", "status": "verified", "task_tags": ["code"], "stats": {"runs": 2}}, "source": "saved"},
                {"meta": {"id": "beta", "name": "Beta"}, "source": "saved"},
            ]),
        ),
        ("GET", "/api/runs") => (
            200,
            json!({"total": 2, "runs": [
                {"run_id": "r2", "timestamp": "2026-11-27T10:00:00Z", "mode": "cli", "structure_id": "alpha", "status": "completed", "calls": 3, "tokens": 1200, "cost_usd": 0.01, "rating": 4},
                {"run_id": "r1", "timestamp": "2026-11-26T09:00:00Z", "mode": "manual", "structure_id": "beta", "status": "failed", "calls": 1, "tokens": 50},
            ]}),
        ),
        ("POST", "/api/runs") => match &scenario.start_error {
            Some((status, doc)) => (*status, doc.clone()),
            None => (200, scenario.start_answer.clone()),
        },
        ("POST", r) if r.ends_with("/resume") => {
            if r == "/api/runs/r1/resume" {
                (200, json!({"run_id": "r2", "resumed_from": "r1"}))
            } else {
                (404, json!({"detail": "Run not found"}))
            }
        }
        ("POST", r) if r.ends_with("/stop") => {
            if shared.stop_calls.fetch_add(1, Ordering::SeqCst) < scenario.stop_failures {
                return (503, json!({"detail": "Service Unavailable"}));
            }
            shared.stopped.store(true, Ordering::SeqCst);
            (200, json!({"ok": true}))
        }
        ("POST", r) if r.ends_with("/rating") => {
            if r == "/api/runs/r1/rating" && body.get("rating").is_some() {
                (200, json!({"run_id": "r1", "rating": body["rating"]}))
            } else {
                (404, json!({"detail": "Run not found"}))
            }
        }
        ("GET", r) if r.starts_with("/api/runs/") && r.ends_with("/events") => {
            if shared.events_calls.fetch_add(1, Ordering::SeqCst) < scenario.events_failures {
                return (503, json!({"detail": "Service Unavailable"}));
            }
            let since = query_number(path, "since").unwrap_or(0);
            let limit = query_number(path, "limit").unwrap_or(2000);
            let events: Vec<Value> = scenario.events.iter().skip(since).take(limit).cloned().collect();
            let next = (since + events.len()).max(since);
            (200, json!({"run_id": "r1", "events": events, "next": next, "done": true}))
        }
        ("GET", r) if r.starts_with("/api/runs/") => {
            if shared.poll_calls.fetch_add(1, Ordering::SeqCst) < scenario.poll_failures {
                return (503, json!({"detail": "Service Unavailable"}));
            }
            let since = query_number(path, "since").unwrap_or(0);
            let holding = scenario.hold_forever || (scenario.hold_until_stop && !shared.stopped.load(Ordering::SeqCst));
            if scenario.finished && !holding {
                return (200, final_run(shared));
            }
            if holding || !shared.polled.swap(true, Ordering::SeqCst) {
                let events: Vec<Value> = scenario.events.iter().skip(since).cloned().collect();
                (200, json!({"run_id": "r1", "status": "running", "events": events, "next": scenario.events.len()}))
            } else {
                (200, final_run(shared))
            }
        }
        _ => (404, json!({"detail": "Not Found"})),
    }
}

/// 빈 데이터 뿌리(시험마다 하나) — 놓으면 지운다.
pub struct TempRoot(PathBuf);

impl std::ops::Deref for TempRoot {
    type Target = std::path::Path;

    fn deref(&self) -> &std::path::Path {
        &self.0
    }
}

impl Drop for TempRoot {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

pub fn temp_root(name: &str) -> TempRoot {
    let dir = std::env::temp_dir().join(format!("nabla-cli-it-{name}-{}-{}", std::process::id(), unique()));
    std::fs::create_dir_all(dir.join("registry")).expect("temp root");
    TempRoot(dir)
}

fn unique() -> u64 {
    use std::sync::atomic::AtomicU64;
    static NEXT: AtomicU64 = AtomicU64::new(0);
    NEXT.fetch_add(1, Ordering::SeqCst)
}

/// `nabla` 를 부를 준비 — 서버 주소 · 시험 토큰 · 빈 뿌리를 싣고, 집의 `NABLA_*` 는 물려주지 않는다.
pub fn nabla(root: &std::path::Path, server: &str) -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_nabla"));
    for (name, _) in std::env::vars() {
        if name.starts_with("NABLA_") {
            command.env_remove(name);
        }
    }
    command
        .env("NABLA_ROOT", root)
        .env("NABLA_API_URL", server)
        .env("NABLA_API_TOKEN", TEST_TOKEN)
        .env("NABLA_WEB_URL", "http://localhost:5173")
        .stdin(Stdio::null());
    command
}

/// 끝나야 할 `nabla` 를 기다리는 가장 긴 시간 — 넘기면 시험이 실패한다. 제한이 없으면 시험을 돌리는 작업까지 함께 멈춘다.
const RUN_LIMIT: Duration = Duration::from_secs(50);

#[track_caller]
pub fn run(command: &mut Command) -> Output {
    wait_child(command.stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().expect("run nabla"), RUN_LIMIT)
}

/// 자식이 `limit` 안에 끝나지 않으면 부른 시험의 그 줄에서 실패한다.
#[track_caller]
pub fn wait_child(child: Child, limit: Duration) -> Output {
    match finish(child, limit) {
        Ok(out) => out,
        Err(late) => panic!("{late}"),
    }
}

/// 자식이 끝나기를 `limit` 까지 기다린다. 넘기면 자식을 거두고, 그때까지 stderr 에 적은 것을 돌려준다.
pub fn finish(mut child: Child, limit: Duration) -> Result<Output, String> {
    let deadline = Instant::now() + limit;
    let stdout = read_all(child.stdout.take().expect("piped stdout"));
    let stderr = read_all(child.stderr.take().expect("piped stderr"));
    let status = loop {
        if let Some(status) = child.try_wait().expect("wait for nabla") {
            break status;
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            let said = stderr.recv_timeout(Duration::from_secs(5)).unwrap_or_default();
            return Err(format!("nabla did not exit within {limit:?}; stderr so far:\n{}", text(&said)));
        }
        std::thread::sleep(Duration::from_millis(10));
    };
    let rest = |pipe: mpsc::Receiver<Vec<u8>>| {
        let left = deadline.saturating_duration_since(Instant::now()).max(Duration::from_secs(1));
        pipe.recv_timeout(left).map_err(|_| "nabla exited but something it started still holds its output".to_string())
    };
    Ok(Output { status, stdout: rest(stdout)?, stderr: rest(stderr)? })
}

/// 파이프를 제 스레드에서 끝까지 읽는다 — 아무도 읽지 않으면 많이 적는 자식이 끝나지 못한다.
fn read_all(mut pipe: impl std::io::Read + Send + 'static) -> mpsc::Receiver<Vec<u8>> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let mut bytes = Vec::new();
        let _ = pipe.read_to_end(&mut bytes);
        let _ = tx.send(bytes);
    });
    rx
}

pub fn text(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).replace("\r\n", "\n")
}

/// 아무도 듣지 않는 루프백 주소. 포트를 붙들되 듣지 않아서 연결은 거절되고, 시험 프로그램이 끝날 때까지 아무도 그 포트를 받지 못한다.
/// 붙들지 않고 놓아 주면 함께 도는 시험의 가짜 서버가 그 포트를 받아 엉뚱한 답을 한다.
pub fn closed_url() -> String {
    static HELD: OnceLock<TcpSocket> = OnceLock::new();
    let held = HELD.get_or_init(|| {
        let socket = TcpSocket::new_v4().expect("socket");
        socket.bind(SocketAddr::from(([127, 0, 0, 1], 0))).expect("bind");
        socket
    });
    format!("http://{}", held.local_addr().expect("addr"))
}
