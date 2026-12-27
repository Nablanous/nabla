//! `Net` 의 요청 차례 시험 — 루프백의 작은 가짜 서버에 엔진 스레드 · 엔진 요청 · 시작 읽기를 대 보고 돌아온 `Msg` 와 받은 요청을 본다.

use std::sync::{Arc, Mutex};

use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;
use tokio::sync::mpsc;

use super::*;
use crate::api::{Api, Base};

#[derive(Clone, Debug)]
struct Seen {
    method: String,
    path: String,
    body: Value,
}

type Router = Arc<dyn Fn(&str, &str, &Value, &[Seen]) -> (u16, Value) + Send + Sync>;

/// 받은 요청을 쌓고 `router` 의 답을 돌려주는 HTTP/1.1 서버(연결마다 한 요청).
async fn serve(router: Router) -> (String, Arc<Mutex<Vec<Seen>>>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let seen: Arc<Mutex<Vec<Seen>>> = Arc::new(Mutex::new(Vec::new()));
    let log = seen.clone();
    tokio::spawn(async move {
        loop {
            let Ok((mut stream, _)) = listener.accept().await else { return };
            let router = router.clone();
            let log = log.clone();
            tokio::spawn(async move {
                let mut buf = Vec::new();
                let mut chunk = [0u8; 4096];
                let end = loop {
                    let n = stream.read(&mut chunk).await.unwrap_or(0);
                    if n == 0 {
                        return;
                    }
                    buf.extend_from_slice(&chunk[..n]);
                    if let Some(at) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                        break at + 4;
                    }
                };
                let head = String::from_utf8_lossy(&buf[..end]).to_string();
                let length = head
                    .lines()
                    .find_map(|l| l.to_ascii_lowercase().strip_prefix("content-length:").map(|v| v.trim().parse::<usize>().unwrap_or(0)))
                    .unwrap_or(0);
                while buf.len() < end + length {
                    let n = stream.read(&mut chunk).await.unwrap_or(0);
                    if n == 0 {
                        break;
                    }
                    buf.extend_from_slice(&chunk[..n]);
                }
                let mut first = head.lines().next().unwrap_or_default().split(' ');
                let method = first.next().unwrap_or_default().to_string();
                let path = first.next().unwrap_or_default().to_string();
                let body = serde_json::from_slice(&buf[end..(end + length).min(buf.len())]).unwrap_or(Value::Null);
                let (status, answer) = {
                    let mut log = log.lock().unwrap();
                    let before = log.clone();
                    log.push(Seen { method: method.clone(), path: path.clone(), body: body.clone() });
                    router(&method, &path, &body, &before)
                };
                let text = answer.to_string();
                let reply = format!(
                    "HTTP/1.1 {status} X\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{text}",
                    text.len()
                );
                let _ = stream.write_all(reply.as_bytes()).await;
            });
        }
    });
    (format!("http://{addr}"), seen)
}

/// 시험 토큰이 든 데이터 뿌리 — 놓으면 지운다.
struct Root(std::path::PathBuf);

impl Drop for Root {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn net_with(url: &str, capacity: usize) -> (Net, mpsc::Receiver<Msg>, Root) {
    let root = std::env::temp_dir().join(format!("nabla-cli-net-{}-{}", std::process::id(), url.rsplit(':').next().unwrap_or("0")));
    std::fs::create_dir_all(root.join("config")).unwrap();
    std::fs::write(root.join("config").join("api-token"), "net-test-token-not-a-secret-03\n").unwrap();
    let (tx, rx) = mpsc::channel(capacity);
    let net = Net::new(Api::new(Base::parse(url).unwrap(), Some(root.clone())), None, tx, Duration::from_millis(5));
    (net, rx, Root(root))
}

fn net(url: &str) -> (Net, mpsc::Receiver<Msg>, Root) {
    net_with(url, 256)
}

fn view(status: &str, text: &str, item_status: &str) -> Value {
    json!({"thread": {"model": "m1", "status": "running"}, "runs": [{"runId": "r1", "status": status}], "items": [
        {"position": 0, "type": "user_message", "status": "completed", "runId": "r1", "text": "hi"},
        {"position": 1, "type": "assistant_message", "status": item_status, "runId": "r1", "text": text},
    ]})
}

#[tokio::test]
async fn an_agent_turn_starts_a_thread_and_reads_until_the_run_ends() {
    let router: Router = Arc::new(|method, path, _body, before| match (method, path.split('?').next().unwrap_or_default()) {
        ("POST", "/api/engine/threads") => (201, json!({"threadId": "t1", "runId": "r1", "thread": {"title": "Hi"}, "model": "m1"})),
        ("GET", "/api/engine/threads/t1") => {
            let reads = before.iter().filter(|s| s.method == "GET").count();
            if reads == 0 { (200, view("running", "Hel", "running")) } else { (200, view("completed", "Hello", "completed")) }
        }
        _ => (404, json!({"detail": "Not Found"})),
    });
    let (url, seen) = serve(router).await;
    let (net, mut rx, _root) = net(&url);
    let body = json!({"agent": "del", "workspace": {"scratch": true}, "text": "hi"});
    net.clone()
        .task(Effect::StartAgentTurn {
            turn: 7,
            body: Some(body.clone()),
            thread_id: None,
            text: "hi".into(),
            cursor: -1,
            stop: StopFlag::default(),
        })
        .await;
    let mut kinds = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        match msg {
            Msg::ThreadStarted { turn: 7, target, res } => {
                assert_eq!(target, "del");
                assert_eq!(res["threadId"], "t1");
                kinds.push("started");
            }
            Msg::ThreadView { turn: 7, run_id, .. } => {
                assert_eq!(run_id.as_deref(), Some("r1"));
                kinds.push("view");
            }
            Msg::TurnDone { turn: 7, thread_id, view, .. } => {
                assert_eq!(thread_id, "t1");
                assert_eq!(view["runs"][0]["status"], "completed");
                kinds.push("done");
            }
            other => panic!("unexpected {other:?}"),
        }
    }
    assert_eq!(kinds, vec!["started", "view", "done"]);
    let seen = seen.lock().unwrap().clone();
    assert_eq!(seen[0].method, "POST");
    assert_eq!(seen[0].body, body);
    assert_eq!(seen[1].path, "/api/engine/threads/t1?afterPosition=-1&limit=100&maxCharsPerItem=20000");
    assert_eq!(
        seen[2].path, "/api/engine/threads/t1?afterPosition=0&limit=100&maxCharsPerItem=20000",
        "the cursor moves past finished items"
    );
}

#[tokio::test]
async fn stopping_a_turn_sends_the_run_id_and_ends_when_the_engine_does() {
    let router: Router = Arc::new(|method, path, _body, before| {
        let stopped = before.iter().any(|s| s.path.ends_with("/stop"));
        match (method, path.split('?').next().unwrap_or_default()) {
            ("POST", "/api/engine/threads/t1/messages") => (200, json!({"messageId": "m", "runId": "r1", "status": "queued"})),
            ("POST", "/api/engine/threads/t1/stop") => (200, json!({"stopped": true})),
            ("GET", "/api/engine/threads/t1") => (200, view(if stopped { "interrupted" } else { "running" }, "partial", "running")),
            _ => (404, json!({"detail": "Not Found"})),
        }
    });
    let (url, seen) = serve(router).await;
    let (net, mut rx, _root) = net(&url);
    let stop = StopFlag::default();
    let task = tokio::spawn(net.clone().task(Effect::StartAgentTurn {
        turn: 1,
        body: None,
        thread_id: Some("t1".into()),
        text: "go on".into(),
        cursor: 4,
        stop: stop.clone(),
    }));
    let mut done = None;
    while let Some(msg) = rx.recv().await {
        match msg {
            Msg::ThreadView { .. } => stop.request(),
            Msg::TurnDone { view, .. } => {
                done = Some(view);
                break;
            }
            other => panic!("unexpected {other:?}"),
        }
    }
    task.await.unwrap();
    assert_eq!(done.unwrap()["runs"][0]["status"], "interrupted");
    let seen = seen.lock().unwrap().clone();
    assert_eq!(seen[0].body, json!({"text": "go on"}));
    assert_eq!(
        seen[1].path, "/api/engine/threads/t1?afterPosition=4&limit=100&maxCharsPerItem=20000",
        "a continued thread reads after its cursor"
    );
    let stop_call = seen.iter().find(|s| s.path == "/api/engine/threads/t1/stop").expect("a stop request");
    assert_eq!(stop_call.body, json!({"runId": "r1"}));
}

#[tokio::test]
async fn a_stop_before_the_turn_starts_sends_nothing() {
    let router: Router = Arc::new(|_, _, _, _| (500, json!({"detail": "should not be called"})));
    let (url, seen) = serve(router).await;
    let (net, mut rx, _root) = net(&url);
    let stop = StopFlag::default();
    stop.request();
    net.clone().task(Effect::StartAgentTurn { turn: 2, body: None, thread_id: Some("t1".into()), text: "x".into(), cursor: 0, stop }).await;
    assert!(matches!(rx.try_recv(), Ok(Msg::TurnFailed { turn: 2, error }) if error == "stopped before starting"));
    assert!(seen.lock().unwrap().is_empty());
}

#[tokio::test]
async fn a_declined_request_retries_without_a_note_the_engine_refuses() {
    let router: Router =
        Arc::new(
            |_, _, body, _| if body.get("feedback").is_some() { (400, json!({"detail": "no feedback here"})) } else { (200, json!({})) },
        );
    let (url, seen) = serve(router).await;
    let (net, _rx, _root) = net(&url);
    assert_eq!(net.answer_request("t1", "q1", false, " too risky ").await, Answer::Done { noted: false });
    let seen = seen.lock().unwrap().clone();
    assert_eq!(seen[0].body, json!({"decision": "decline", "feedback": "too risky"}));
    assert_eq!(seen[1].body, json!({"decision": "decline"}));
    assert_eq!(seen[1].path, "/api/engine/threads/t1/requests/q1");
}

#[tokio::test]
async fn approvals_the_policy_reserves_for_the_browser_point_at_the_web_app() {
    let router: Router =
        Arc::new(
            |_, path, _, _| if path.ends_with("/q2") { (409, json!({"detail": "gone"})) } else { (403, json!({"detail": "session"})) },
        );
    let (url, _) = serve(router).await;
    let (net, _rx, _root) = net(&url);
    let Answer::Failed(why) = net.answer_request("t1", "q1", true, "").await else { panic!("a 403 is a failure") };
    assert!(why.starts_with("403: Approve this in the web app: ") && why.ends_with("(Inbox › Agents waiting for you)"), "{why}");
    assert_eq!(net.answer_request("t1", "q2", true, "").await, Answer::Gone);
}

fn item(position: i64, kind: &str, text: &str) -> Value {
    json!({"position": position, "type": kind, "status": "completed", "runId": "r1", "text": text})
}

#[tokio::test]
async fn a_long_turn_reads_every_page_before_it_ends() {
    let router: Router = Arc::new(|method, path, _body, _before| {
        let after = path.split("afterPosition=").nth(1).and_then(|s| s.split('&').next()).and_then(|s| s.parse::<i64>().ok());
        match (method, path.split('?').next().unwrap_or_default(), after) {
            ("POST", "/api/engine/threads/t1/messages", _) => (200, json!({"runId": "r1"})),
            ("GET", "/api/engine/threads/t1", Some(4)) => {
                let items: Vec<Value> = (5..105).map(|p| item(p, "tool_call", "ls")).collect();
                (
                    200,
                    json!({"thread": {"status": "idle"}, "runs": [{"runId": "r1", "status": "completed"}], "items": items,
                             "hasMore": true, "nextPosition": 104}),
                )
            }
            ("GET", "/api/engine/threads/t1", Some(104)) => (
                200,
                json!({"thread": {"status": "idle"}, "runs": [{"runId": "r1", "status": "completed"}],
                       "items": [item(105, "assistant_message", "the final answer")], "hasMore": false}),
            ),
            _ => (404, json!({"detail": "Not Found"})),
        }
    });
    let (url, seen) = serve(router).await;
    let (net, mut rx, _root) = net(&url);
    let effect = Effect::StartAgentTurn {
        turn: 3,
        body: None,
        thread_id: Some("t1".into()),
        text: "go".into(),
        cursor: 4,
        stop: StopFlag::default(),
    };
    net.clone().task(effect).await;
    let Ok(Msg::TurnDone { view, .. }) = rx.try_recv() else { panic!("the turn ends in one read") };
    let items = view["items"].as_array().unwrap();
    assert_eq!(items.len(), 101, "both pages are in the view");
    assert_eq!(items.last().unwrap()["text"], "the final answer");
    let mut reader = ThreadReader::new(4);
    reader.apply(&view["items"]);
    assert_eq!(reader.answer(Some("r1")), "the final answer", "the answer past the first page is read");
    let paths: Vec<String> = seen.lock().unwrap().iter().filter(|s| s.method == "GET").map(|s| s.path.clone()).collect();
    assert_eq!(paths.len(), 2, "{paths:?}");
    assert!(paths[1].contains("afterPosition=104"), "{paths:?}");
}

#[tokio::test]
async fn a_turn_that_hits_the_page_cap_keeps_reading_before_it_ends() {
    let router: Router = Arc::new(|_, path, _, _| {
        let after = path.split("afterPosition=").nth(1).and_then(|s| s.split('&').next()).and_then(|s| s.parse::<i64>().ok());
        let page = |items: Vec<Value>, next: Option<i64>| {
            json!({"thread": {"status": "idle"}, "runs": [{"runId": "r1", "status": "completed"}], "items": items,
                   "hasMore": next.is_some(), "nextPosition": next})
        };
        match after {
            Some(4) => (200, page((5..10).map(|p| item(p, "tool_call", "ls")).collect(), Some(9))),
            Some(9) => (200, page((10..15).map(|p| item(p, "tool_call", "ls")).collect(), Some(14))),
            Some(14) => (200, page(vec![item(15, "assistant_message", "past the cap")], None)),
            _ => (404, json!({"detail": "Not Found"})),
        }
    });
    let (url, seen) = serve(router).await;
    let (mut net, mut rx, _root) = net(&url);
    net.pages = 2;
    net.follow_thread(4, "t1", Some("r1".into()), 4, StopFlag::default(), Instant::now()).await;
    let first = rx.try_recv().expect("a view while the cap was hit");
    assert!(matches!(first, Msg::ThreadView { .. }), "no TurnDone before the last page: {first:?}");
    let Ok(Msg::TurnDone { view, .. }) = rx.try_recv() else { panic!("the turn ends after the last page") };
    assert_eq!(view["items"][0]["text"], "past the cap");
    let afters: Vec<String> = seen
        .lock()
        .unwrap()
        .iter()
        .filter_map(|s| s.path.split("afterPosition=").nth(1).map(|a| a[..a.find('&').unwrap()].to_string()))
        .collect();
    assert_eq!(afters, vec!["4", "9", "14"], "the second read picks up where the cap stopped");
}

#[tokio::test]
async fn gate_answers_carry_the_ask_id_and_stale_questions_are_gone() {
    let router: Router = Arc::new(|_, path, body, _| match (path, body.get("ask_id").and_then(Value::as_str)) {
        ("/api/runs/r9/nodes/gate/approve", Some("a2")) => (200, json!({"ok": true})),
        ("/api/runs/r9/nodes/gate/approve", _) => (409, json!({"detail": "That question to 'gate' was already answered"})),
        ("/api/runs/r9/nodes/gate/reject", _) => (404, json!({"detail": "Run not found (already finished, or the server restarted)"})),
        _ => (403, json!({"detail": "browser session required"})),
    });
    let (url, seen) = serve(router).await;
    let (net, _rx, _root) = net(&url);
    assert_eq!(net.answer_gate("r9", "gate", Some("a2"), true, "ship it").await, Answer::Done { noted: true });
    assert_eq!(net.answer_gate("r9", "gate", Some("a1"), true, "").await, Answer::Gone, "a stale question is a 409");
    assert_eq!(net.answer_gate("r9", "gate", Some("a2"), false, "no").await, Answer::Gone, "a finished run is a 404");
    let Answer::Failed(why) = net.answer_gate("r9", "other", None, true, "").await else { panic!("a 403 is a failure") };
    assert!(why.starts_with("403: Approve this in the web app: "), "{why}");
    let seen = seen.lock().unwrap().clone();
    assert_eq!(seen[0].body, json!({"text": "ship it", "ask_id": "a2"}));
    assert_eq!(seen[3].body, json!({"text": ""}), "no question id, no ask_id field");
}

#[tokio::test]
async fn a_full_channel_slows_the_workflow_instead_of_dropping_events() {
    let events: Vec<Value> = (0..40).map(|i| json!({"event": "node_start", "node": format!("n{i}"), "ts": format!("t{i}")})).collect();
    let log = events.clone();
    let router: Router = Arc::new(move |method, path, _, before| {
        let polls = before.iter().filter(|s| s.path.starts_with("/api/runs/r1?")).count();
        match (method, path.split('?').next().unwrap_or_default()) {
            ("POST", "/api/runs") => (200, json!({"run_id": "r1"})),
            ("GET", "/api/runs/r1") if polls == 0 => (200, json!({"status": "running", "events": log.clone(), "next": log.len()})),
            ("GET", "/api/runs/r1") => (200, json!({"run_id": "r1", "status": "completed", "final_output": "ok"})),
            ("GET", "/api/runs/r1/events") => {
                let since =
                    path.split("since=").nth(1).and_then(|s| s.split('&').next()).and_then(|s| s.parse::<usize>().ok()).unwrap_or(0);
                (200, json!({"events": log.iter().skip(since).cloned().collect::<Vec<_>>(), "next": log.len(), "done": true}))
            }
            _ => (404, json!({"detail": "Not Found"})),
        }
    });
    let (url, _) = serve(router).await;
    let (net, mut rx, _root) = net_with(&url, 1);
    let task = tokio::spawn(net.clone().task(Effect::StartWorkflow {
        turn: 5,
        team: "s".into(),
        query: "q".into(),
        workspace: None,
        stop: StopFlag::default(),
    }));
    let mut nodes = Vec::new();
    loop {
        match tokio::time::timeout(Duration::from_secs(10), rx.recv()).await.expect("the workflow keeps sending") {
            Some(Msg::RunEvent { event, .. }) => nodes.push(event["node"].as_str().unwrap().to_string()),
            Some(Msg::RunDone { run, .. }) => {
                assert_eq!(run["status"], "completed");
                break;
            }
            other => panic!("unexpected {other:?}"),
        }
        tokio::time::sleep(Duration::from_millis(1)).await;
    }
    task.await.unwrap();
    let expected: Vec<String> = events.iter().map(|e| e["node"].as_str().unwrap().to_string()).collect();
    assert_eq!(nodes, expected, "every event once, in order — the drained log adds no copies");
}

#[tokio::test]
async fn loading_reads_server_engine_targets_and_teams() {
    let router: Router = Arc::new(|_, path, _, _| match path {
        "/health" => (200, json!({"ok": true})),
        "/api/settings" => (200, json!({"chat_defaults": {"agent": "claude"}})),
        "/api/engine/status" => (200, json!({"configured": true, "reachable": true})),
        "/api/engine/targets" => (200, json!({"targets": [{"id": "claude", "name": "Claude Code", "kind": "basic"}]})),
        "/api/structures" => (200, json!([{"meta": {"id": "s1", "name": "Team"}}])),
        _ => (404, json!({})),
    });
    let (url, _) = serve(router).await;
    let (net, mut rx, _root) = net(&url);
    net.clone().task(Effect::Load).await;
    let Ok(Msg::Loaded { online, settings, engine, problem, agents, workflows }) = rx.try_recv() else { panic!("loaded") };
    assert!(online);
    assert_eq!(settings["chat_defaults"]["agent"], "claude");
    assert_eq!((engine, problem), (Some(true), None));
    assert_eq!(agents.iter().map(|t| t.id.as_str()).collect::<Vec<_>>(), vec!["claude"]);
    assert_eq!(workflows[0].id, "s1");
}

#[tokio::test]
async fn an_engine_that_cannot_list_agents_is_reported_with_its_reason() {
    let router: Router = Arc::new(|_, path, _, _| match path {
        "/health" => (200, json!({"ok": true})),
        "/api/engine/status" => (200, json!({})),
        "/api/engine/targets" => (503, json!({"detail": "engine   down\nnow"})),
        _ => (404, json!({})),
    });
    let (url, _) = serve(router).await;
    let (net, mut rx, _root) = net(&url);
    net.clone().task(Effect::ListAgents).await;
    let Ok(Msg::Agents { online: true, engine: Some(false), problem: Some((why, _)), agents }) = rx.try_recv() else { panic!("agents") };
    assert_eq!(why, "The chat engine could not list agents: engine down now");
    assert!(agents.is_empty());
}
