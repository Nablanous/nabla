//! 빌드한 `nabla` 를 가짜 서버(`support::Mock`)에 대 보는 바깥 시험 — 불변식 6 의 stderr 줄과 종료 코드, `--json` 의 stdout,
//! `NABLA_PROGRESS`, 옛 플래그, Ctrl-C 두 번, 목록 · 평가 · 토큰 · 프로젝트. 실제 서버 · 실제 토큰 · 실제 뿌리는 쓰지 않는다.

mod support;

use std::time::{Duration, Instant};

use regex::Regex;
use serde_json::{Value, json};
use support::{Mock, Scenario, TEST_TOKEN, closed_url, finish, nabla, run, temp_root, text, wait_child};

fn start_re() -> Regex {
    Regex::new(r"^▸\s+(\S+)\s+(?:시작|start)\b").unwrap()
}
fn end_re() -> Regex {
    Regex::new(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)").unwrap()
}
fn loop_re() -> Regex {
    Regex::new(r"^↺\s+(?:루프\s+|loop\s+)?(\S+)").unwrap()
}

fn events() -> Vec<Value> {
    vec![
        json!({"event": "run_start", "run_id": "r1"}),
        json!({"event": "node_start", "node": "planner", "model": "claude", "iteration": 1}),
        json!({"event": "node_output", "node": "planner", "kind": "write", "tool": "Edit", "target": "src/a.rs", "call_id": "1:c1"}),
        json!({"event": "node_output", "node": "planner", "kind": "write", "tool": "Edit", "target": "src/a.rs", "call_id": "1:c1"}),
        json!({"event": "node_output", "node": "planner", "kind": "think", "text": "considering\nthe plan"}),
        json!({"event": "node_end", "node": "planner", "status": "ok", "model": "claude"}),
        json!({"event": "loop", "edge": "review->planner", "iteration": 2, "kind": "verify"}),
        json!({"event": "node_start", "node": "coder", "model": "codex", "iteration": 2}),
        json!({"event": "node_end", "node": "coder", "status": "failed", "error": "tests\nfailed"}),
    ]
}

fn completed() -> Value {
    json!({"run_id": "r1", "status": "completed", "final_output": "DONE: the team answered",
           "totals": {"calls": 2, "seconds": 1.5, "cost_usd": 0.0123}, "workspace": {"changed_files": ["src/a.rs"]}})
}

fn scenario(websocket: bool, final_run: Value) -> Scenario {
    Scenario { events: events(), final_run, websocket, ..Scenario::default() }
}

#[test]
fn run_streams_the_frozen_lines_and_prints_only_the_answer() {
    let mock = Mock::start(scenario(true, completed()));
    let root = temp_root("run");
    let out = run(nabla(&root, &mock.url()).args(["run", "alpha", "fix the bug", "--no-branch"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(0), "{stderr}");
    assert_eq!(text(&out.stdout), "DONE: the team answered\n");
    let lines: Vec<&str> = stderr.lines().collect();
    assert!(lines.contains(&"▸ planner start · claude (it1)"), "{stderr}");
    assert!(lines.contains(&"✓ planner ok"));
    assert!(lines.contains(&"↺ loop review->planner #2 (verify)"));
    assert!(lines.contains(&"✗ coder failed — tests failed"));
    assert_eq!(lines.iter().filter(|l| **l == "  ✎ Edit src/a.rs").count(), 1, "a repainted write prints once");
    assert!(!stderr.contains("considering"), "think is not shown at the default level");
    assert!(lines.contains(&"📄 Changed files: src/a.rs"));
    assert_eq!(*lines.last().unwrap(), "— completed · 2 calls · 1.5s · $0.0123 · run_id=r1");
    let starts: Vec<String> = lines.iter().filter_map(|l| start_re().captures(l).map(|c| c[1].to_string())).collect();
    let ends: Vec<(String, String)> =
        lines.iter().filter_map(|l| end_re().captures(l).map(|c| (c[1].to_string(), c[2].to_string()))).collect();
    let loops: Vec<String> = lines.iter().filter_map(|l| loop_re().captures(l).map(|c| c[1].to_string())).collect();
    assert_eq!(starts, vec!["planner", "coder"]);
    assert_eq!(ends, vec![("planner".into(), "ok".into()), ("coder".into(), "failed".into())]);
    assert_eq!(loops, vec!["review->planner"]);
    let start = mock.find("POST", "/api/runs").expect("a run was started");
    assert!(start.bearer, "the API token rides on /api requests");
    assert_eq!(start.body["structure_id"], "alpha");
    assert_eq!(start.body["query"], "fix the bug");
    assert_eq!(start.body["workspace_branch"], false);
    assert_eq!(start.body["mode"], "cli");
    assert!(mock.find("GET", "/api/runs/r1/stream").is_some_and(|r| r.websocket));
    assert!(!mock.find("GET", "/health").is_some_and(|r| r.bearer), "no token on /health");
}

#[test]
fn json_output_is_the_run_record_alone() {
    let mock = Mock::start(scenario(false, completed()));
    let root = temp_root("json");
    let out = run(nabla(&root, &mock.url()).args(["run", "alpha", "task", "--json"]));
    assert_eq!(out.status.code(), Some(0), "{}", text(&out.stderr));
    let doc: Value = serde_json::from_slice(&out.stdout).expect("stdout is one JSON document");
    assert_eq!(doc, completed());
    assert!(text(&out.stderr).contains("▸ planner start · claude (it1)"), "polling replays the same events");
    assert!(mock.find("GET", "/api/runs/r1?since=0").is_some(), "the stream fell back to the cursor poll");
}

#[test]
fn verification_failed_exits_3_with_counted_items() {
    let run_doc = json!({"run_id": "r1", "status": "verification_failed", "final_output": "partial", "totals": {"calls": 3, "seconds": 2.0},
                         "outcome": {"unresolved": [{"checker": "review", "condition": "x", "iterations": 2, "max_iterations": 2, "failed_items": ["a", "b"]}]}});
    let mock = Mock::start(scenario(true, run_doc));
    let out = run(nabla(&temp_root("vf"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(3), "{stderr}");
    assert!(stderr.contains("⚠ Verification not passed — 'review' verdict unresolved after 2/2 rework rounds (last verdict=?) · a / b"));
    assert!(stderr.trim_end().ends_with("— verification_failed · 3 calls · 2.0s · 2 failed items · run_id=r1"));
    assert_eq!(text(&out.stdout), "partial\n");
}

#[test]
fn failed_and_stopped_runs_exit_1() {
    for status in ["failed", "stopped", "timeout"] {
        let mock = Mock::start(scenario(true, json!({"run_id": "r1", "status": status, "totals": {"calls": 1, "seconds": 0.5}})));
        let out = run(nabla(&temp_root("fail"), &mock.url()).args(["run", "alpha", "task"]));
        assert_eq!(out.status.code(), Some(1), "{status}: {}", text(&out.stderr));
        assert_eq!(text(&out.stdout), "\n", "no answer, still one line");
    }
}

#[test]
fn refused_starts_exit_2_without_stdout() {
    let refused =
        Scenario { start_error: Some((400, json!({"detail": "Validation error: node 'x' has no model"}))), ..Scenario::default() };
    let mock = Mock::start(refused);
    let out = run(nabla(&temp_root("refused"), &mock.url()).args(["run", "alpha", "task", "--json"]));
    assert_eq!(out.status.code(), Some(2));
    assert!(out.stdout.is_empty());
    assert_eq!(text(&out.stderr).trim_end(), "✗ The Nabla server refused the run: Validation error: node 'x' has no model");
    let missing = Scenario { start_error: Some((404, json!({"detail": "Structure not found"}))), ..Scenario::default() };
    let mock = Mock::start(missing);
    let out = run(nabla(&temp_root("missing"), &mock.url()).args(["run", "nope", "task"]));
    assert_eq!(out.status.code(), Some(2));
    assert_eq!(text(&out.stderr).trim_end(), "✗ Structure 'nope' not found — check with `nabla list`");
}

#[test]
fn an_unreachable_server_exits_2() {
    let out = run(nabla(&temp_root("down"), &closed_url()).args(["run", "alpha", "task"]));
    assert_eq!(out.status.code(), Some(2));
    let stderr = text(&out.stderr);
    assert!(stderr.starts_with("✗ Nabla server is not reachable at http://127.0.0.1:"), "{stderr}");
    assert!(!end_re().is_match(stderr.lines().next().unwrap()));
}

#[test]
fn the_closed_address_stays_closed_while_other_servers_start() {
    let url = closed_url();
    let addr: std::net::SocketAddr = url.trim_start_matches("http://").parse().unwrap();
    assert_eq!(closed_url(), url, "every test shares the one held address");
    assert!(std::net::TcpListener::bind(addr).is_err(), "nobody else can listen there");
    let others: Vec<_> = (0..200).map(|_| std::net::TcpListener::bind("127.0.0.1:0").unwrap()).collect();
    assert!(others.iter().all(|other| other.local_addr().unwrap() != addr));
    assert_eq!(std::net::TcpStream::connect(addr).unwrap_err().kind(), std::io::ErrorKind::ConnectionRefused);
}

#[test]
fn a_program_that_never_ends_is_given_up() {
    let mock = Mock::start(Scenario { hold_forever: true, ..scenario(true, completed()) });
    let child = spawn_interruptible(nabla(&temp_root("forever"), &mock.url()).args(["run", "alpha", "task"]));
    assert!(wait_for(Duration::from_secs(10), || mock.find("GET", "/api/runs/r1/stream").is_some()), "the run is being followed");
    let late = finish(child, Duration::from_millis(500)).unwrap_err();
    assert!(late.starts_with("nabla did not exit within 500ms"), "{late}");
}

#[test]
fn mock_runs_are_refused_before_any_request() {
    let mock = Mock::start(Scenario::default());
    let out = run(nabla(&temp_root("mock"), &mock.url()).args(["run", "alpha", "task", "--mock"]));
    assert_eq!(out.status.code(), Some(2));
    assert!(text(&out.stderr).starts_with("✗ --mock is not available in this client"));
    assert!(mock.requests().is_empty(), "nothing reached the server");
}

#[test]
fn progress_levels_follow_nabla_progress() {
    let mock = Mock::start(scenario(true, completed()));
    let off = run(nabla(&temp_root("off"), &mock.url()).env("NABLA_PROGRESS", "off").args(["run", "alpha", "task"]));
    assert!(!text(&off.stderr).contains("  ✎"));
    assert!(text(&off.stderr).contains("✓ planner ok"), "node lines do not depend on the level");
    let mock = Mock::start(scenario(true, completed()));
    let full = run(nabla(&temp_root("full"), &mock.url()).env("NABLA_PROGRESS", "full").args(["run", "alpha", "task"]));
    let stderr = text(&full.stderr);
    assert!(stderr.contains("  … considering the plan"), "{stderr}");
    assert!(stderr.contains("  ✎ Edit src/a.rs"));
}

#[test]
fn the_legacy_squad_flag_warns_and_forwards_to_team() {
    let mock = Mock::start(scenario(true, completed()));
    let out = run(nabla(&temp_root("squad"), &mock.url()).args(["run", "--squad", "alpha", "task"]));
    assert_eq!(out.status.code(), Some(0), "{}", text(&out.stderr));
    assert_eq!(text(&out.stderr).lines().next(), Some("deprecated: --squad is now --team"));
    assert_eq!(mock.find("POST", "/api/runs").unwrap().body["structure_id"], "alpha");
}

#[test]
fn team_files_are_sent_as_structures_and_broken_ones_exit_2() {
    let root = temp_root("file");
    let team = root.join("team.json");
    std::fs::write(&team, r#"{"meta": {"id": "local", "name": "Local"}, "graph": {"nodes": []}}"#).unwrap();
    let mock = Mock::start(scenario(true, completed()));
    let out = run(nabla(&root, &mock.url()).args(["run", team.to_str().unwrap(), "task"]));
    assert_eq!(out.status.code(), Some(0), "{}", text(&out.stderr));
    let start = mock.find("POST", "/api/runs").unwrap();
    assert_eq!(start.body["structure"]["meta"]["id"], "local");
    assert!(start.body.get("structure_id").is_none());
    let broken = root.join("broken.json");
    std::fs::write(&broken, "{not json").unwrap();
    let out = run(nabla(&root, &mock.url()).args(["run", broken.to_str().unwrap(), "task"]));
    assert_eq!(out.status.code(), Some(2));
    let stderr = text(&out.stderr);
    assert!(stderr.starts_with("✗ Cannot read structure file: "), "{stderr}");
    assert!(stderr.contains("not found — check with `nabla list`"));
}

#[test]
fn resume_follows_the_new_run() {
    let mock = Mock::start(Scenario {
        final_run: json!({"run_id": "r2", "status": "completed", "final_output": "resumed", "totals": {"calls": 1, "seconds": 0.2}}),
        ..Scenario::default()
    });
    let out = run(nabla(&temp_root("resume"), &mock.url()).args(["resume", "run_r1"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(0), "{stderr}");
    assert!(stderr.starts_with("⏩ Resuming run_r1 — completed nodes skipped, loops continue"));
    assert!(stderr.trim_end().ends_with("run_id=r2"));
    assert_eq!(text(&out.stdout), "resumed\n");
    assert!(mock.find("GET", "/api/runs/r2/stream").is_some());
    let out = run(nabla(&temp_root("resume404"), &mock.url()).args(["resume", "zzz"]));
    assert_eq!(out.status.code(), Some(2));
    assert_eq!(text(&out.stderr).trim_end(), "✗ run 'zzz' not found");
}

#[cfg(windows)]
fn interrupt(child: &std::process::Child) -> bool {
    unsafe extern "system" {
        fn GenerateConsoleCtrlEvent(event: u32, group: u32) -> i32;
    }
    const CTRL_BREAK_EVENT: u32 = 1;
    unsafe { GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, child.id()) != 0 }
}

#[cfg(unix)]
fn interrupt(child: &std::process::Child) -> bool {
    std::process::Command::new("kill").args(["-INT", &child.id().to_string()]).status().is_ok_and(|s| s.success())
}

fn wait_for(deadline: Duration, mut ready: impl FnMut() -> bool) -> bool {
    let start = Instant::now();
    while start.elapsed() < deadline {
        if ready() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    false
}

/// 콘솔이 없는 시험 프로세스(서비스 · 일부 CI)는 Ctrl-Break 를 보낼 수 없다 — 자식을 거두고 건너뛴다.
fn skip(mut child: std::process::Child) {
    let _ = child.kill();
    let _ = child.wait();
    eprintln!("skipped: this test process has no console to send Ctrl-Break through");
}

/// 끼어들기를 받을 수 있게 띄운다 — Windows 는 새 프로세스 묶음이어야 Ctrl-Break 를 그 자식에게만 보낸다.
fn spawn_interruptible(command: &mut std::process::Command) -> std::process::Child {
    command.stdout(std::process::Stdio::piped()).stderr(std::process::Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        command.creation_flags(CREATE_NEW_PROCESS_GROUP);
    }
    command.spawn().expect("spawn nabla")
}

#[test]
fn ctrl_c_once_stops_the_run_and_twice_exits_130() {
    // 서버는 정지를 받고도 도는 모델 호출을 기다린다 — 두 번째 끼어들기가 결과보다 먼저 닿는다
    let mock = Mock::start(Scenario { hold_forever: true, ..scenario(true, completed()) });
    let child = spawn_interruptible(nabla(&temp_root("sigint"), &mock.url()).args(["run", "alpha", "task"]));
    assert!(wait_for(Duration::from_secs(10), || mock.find("GET", "/api/runs/r1/stream").is_some()), "the run is being followed");
    if !interrupt(&child) {
        skip(child);
        return;
    }
    assert!(wait_for(Duration::from_secs(10), || mock.stopped()), "the first interrupt asks the server to stop");
    assert!(interrupt(&child));
    let out = wait_child(child, Duration::from_secs(15));
    let stderr = text(&out.stderr);
    assert!(stderr.contains("⏹ Stop requested — halting after the in-flight model call (press again = force quit)"), "{stderr}");
    assert_eq!(out.status.code(), Some(130), "{stderr}");
    assert!(out.stdout.is_empty());
}

#[test]
fn one_interrupt_waits_for_the_stopped_result() {
    let mock = Mock::start(Scenario { hold_until_stop: true, ..scenario(true, completed()) });
    let child = spawn_interruptible(nabla(&temp_root("sigint1"), &mock.url()).args(["run", "alpha", "task"]));
    assert!(wait_for(Duration::from_secs(10), || mock.find("GET", "/api/runs/r1/stream").is_some()));
    if !interrupt(&child) {
        skip(child);
        return;
    }
    let out = wait_child(child, Duration::from_secs(15));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(1), "a stopped run exits 1: {stderr}");
    assert!(stderr.trim_end().ends_with("— stopped · 2 calls · 1.5s · $0.0123 · run_id=r1"), "{stderr}");
}

#[test]
fn two_interrupts_during_a_stalled_start_exit_130_at_once() {
    let mock = Mock::start(Scenario { start_delay: Some(Duration::from_secs(120)), ..scenario(true, completed()) });
    let child = spawn_interruptible(nabla(&temp_root("stall2"), &mock.url()).args(["run", "alpha", "task"]));
    assert!(wait_for(Duration::from_secs(10), || mock.find("POST", "/api/runs").is_some()), "the start request is out");
    if !interrupt(&child) {
        skip(child);
        return;
    }
    std::thread::sleep(Duration::from_millis(300));
    assert!(interrupt(&child));
    let pressed = Instant::now();
    let out = wait_child(child, Duration::from_secs(15));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(130), "{stderr}");
    assert!(pressed.elapsed() < Duration::from_secs(5), "the second interrupt does not wait for the start ({:?})", pressed.elapsed());
    assert!(stderr.contains("⏹ Stop requested — halting after the in-flight model call (press again = force quit)"), "{stderr}");
    assert!(out.stdout.is_empty());
}

#[test]
fn one_interrupt_during_a_slow_start_stops_the_run_as_soon_as_it_exists() {
    let mock =
        Mock::start(Scenario { start_delay: Some(Duration::from_millis(1500)), hold_until_stop: true, ..scenario(true, completed()) });
    let child = spawn_interruptible(nabla(&temp_root("stall1"), &mock.url()).args(["run", "alpha", "task"]));
    assert!(wait_for(Duration::from_secs(10), || mock.find("POST", "/api/runs").is_some()));
    if !interrupt(&child) {
        skip(child);
        return;
    }
    let out = wait_child(child, Duration::from_secs(20));
    let stderr = text(&out.stderr);
    assert!(mock.stopped(), "the stop went out once the run id arrived: {stderr}");
    assert_eq!(out.status.code(), Some(1), "{stderr}");
    assert!(stderr.trim_end().ends_with("— stopped · 2 calls · 1.5s · $0.0123 · run_id=r1"), "{stderr}");
}

#[test]
fn a_stop_goes_out_while_a_poll_still_hangs() {
    let mock = Mock::start(Scenario { stall_polls: true, ..scenario(false, completed()) });
    let child = spawn_interruptible(nabla(&temp_root("hung"), &mock.url()).args(["run", "alpha", "task"]));
    assert!(wait_for(Duration::from_secs(10), || mock.find("GET", "/api/runs/r1?since=0").is_some()), "the poll is out and hangs");
    if !interrupt(&child) {
        skip(child);
        return;
    }
    let pressed = Instant::now();
    assert!(wait_for(Duration::from_secs(5), || mock.stopped()), "the stop does not wait for the hung poll");
    assert!(pressed.elapsed() < Duration::from_secs(5));
    assert!(interrupt(&child));
    let out = wait_child(child, Duration::from_secs(15));
    assert_eq!(out.status.code(), Some(130), "{}", text(&out.stderr));
}

#[test]
fn a_dropped_stream_still_prints_every_frozen_line_once() {
    let mock = Mock::start(Scenario { ws_drop_after: Some(3), finished: true, ..scenario(true, completed()) });
    let out = run(nabla(&temp_root("drop"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(0), "{stderr}");
    let lines: Vec<&str> = stderr.lines().collect();
    let starts: Vec<String> = lines.iter().filter_map(|l| start_re().captures(l).map(|c| c[1].to_string())).collect();
    let ends: Vec<(String, String)> =
        lines.iter().filter_map(|l| end_re().captures(l).map(|c| (c[1].to_string(), c[2].to_string()))).collect();
    let loops: Vec<String> = lines.iter().filter_map(|l| loop_re().captures(l).map(|c| c[1].to_string())).collect();
    assert_eq!(starts, vec!["planner", "coder"], "{stderr}");
    assert_eq!(ends, vec![("planner".into(), "ok".into()), ("coder".into(), "failed".into())], "{stderr}");
    assert_eq!(loops, vec!["review->planner"], "{stderr}");
    assert_eq!(lines.iter().filter(|l| **l == "  ✎ Edit src/a.rs").count(), 1, "{stderr}");
    assert!(mock.find("GET", "/api/runs/r1?since=3").is_some(), "the poll picks up after the three streamed events");
    assert!(mock.find("GET", "/api/runs/r1/events?since=0").is_some(), "the event log fills what the stream missed");
    assert_eq!(*lines.last().unwrap(), "— completed · 2 calls · 1.5s · $0.0123 · run_id=r1");
}

fn gate_scenario() -> Scenario {
    let gate = vec![
        json!({"event": "run_start", "run_id": "r1"}),
        json!({"event": "node_start", "node": "review", "model": "human", "iteration": 1}),
        json!({"event": "approval_required", "node": "review", "iteration": 1, "prompt": "Ship it?", "ask_id": "a1b2c3"}),
    ];
    let final_run = json!({"run_id": "r1", "status": "completed", "totals": {"calls": 1, "seconds": 0.4}});
    Scenario { events: gate, final_run, hold_until_stop: true, ..Scenario::default() }
}

fn frozen_lines(stderr: &str) -> (Vec<String>, Vec<(String, String)>, Vec<String>) {
    let lines: Vec<&str> = stderr.lines().collect();
    let starts = lines.iter().filter_map(|l| start_re().captures(l).map(|c| c[1].to_string())).collect();
    let ends = lines.iter().filter_map(|l| end_re().captures(l).map(|c| (c[1].to_string(), c[2].to_string()))).collect();
    let loops = lines.iter().filter_map(|l| loop_re().captures(l).map(|c| c[1].to_string())).collect();
    (starts, ends, loops)
}

#[test]
fn a_failed_stop_at_a_gate_is_sent_again() {
    let mock = Mock::start(Scenario { stop_failures: 1, ..gate_scenario() });
    let started = Instant::now();
    let out = run(nabla(&temp_root("gate503"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(1), "{stderr}");
    assert!(started.elapsed() < Duration::from_secs(15), "the gate does not hang on one failed stop");
    let stops = mock.requests().iter().filter(|r| r.method == "POST" && r.path.ends_with("/stop")).count();
    assert!(stops >= 2, "the 503 was sent again ({stops} stop requests)");
    assert!(mock.stopped());
    assert!(stderr.trim_end().ends_with("— stopped · 1 calls · 0.4s · run_id=r1"), "{stderr}");
}

#[test]
fn a_failed_poll_after_a_dropped_stream_keeps_sending_the_stop() {
    let mock = Mock::start(Scenario { ws_drop_after: Some(3), stop_failures: 1, poll_failures: 1, ..gate_scenario() });
    let started = Instant::now();
    let out = run(nabla(&temp_root("gate-poll503"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(1), "{stderr}");
    assert!(started.elapsed() < Duration::from_secs(20), "one failed poll neither ends nor hangs the run");
    let requests = mock.requests();
    let stops = requests.iter().filter(|r| r.method == "POST" && r.path.ends_with("/stop")).count();
    let polls = requests.iter().filter(|r| r.method == "GET" && r.path.starts_with("/api/runs/r1?since=")).count();
    assert!(stops >= 2, "the 503 stop was sent again ({stops})");
    assert!(polls >= 2, "the 503 poll was read again ({polls})");
    assert!(mock.stopped());
    assert!(!stderr.contains("lost touch"), "{stderr}");
    assert!(stderr.trim_end().ends_with("— stopped · 1 calls · 0.4s · run_id=r1"), "{stderr}");
}

#[test]
fn a_lost_event_log_keeps_exit_3_and_does_not_claim_exit_1() {
    let run_doc = json!({"run_id": "r1", "status": "verification_failed", "final_output": "partial", "totals": {"calls": 3, "seconds": 2.0},
                         "outcome": {"unresolved": [{"checker": "review", "condition": "x", "iterations": 2, "max_iterations": 2, "failed_items": ["a"]}]}});
    let mock = Mock::start(Scenario { ws_drop_after: Some(3), finished: true, events_failures: 1000, ..scenario(true, run_doc) });
    let out = run(nabla(&temp_root("vf-gap"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(3), "{stderr}");
    let gap = stderr.lines().find(|l| l.starts_with("✗ could not read the rest of the events")).expect("a gap line");
    assert!(gap.ends_with("progress lines may be missing"), "{gap}");
    assert!(!stderr.contains("this exits 1"), "{stderr}");
}

#[test]
fn a_failed_event_page_is_read_again_before_the_summary() {
    let mock = Mock::start(Scenario { ws_drop_after: Some(3), finished: true, events_failures: 1, ..scenario(true, completed()) });
    let out = run(nabla(&temp_root("page503"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(0), "{stderr}");
    let (starts, ends, loops) = frozen_lines(&stderr);
    assert_eq!(starts, vec!["planner", "coder"], "{stderr}");
    assert_eq!(ends, vec![("planner".into(), "ok".into()), ("coder".into(), "failed".into())], "{stderr}");
    assert_eq!(loops, vec!["review->planner"], "{stderr}");
    let pages = mock.requests().iter().filter(|r| r.path.contains("/events?")).count();
    assert!(pages >= 2, "the 503 page was read again ({pages} page requests)");
}

#[test]
fn an_event_log_that_stays_down_exits_1_instead_of_0() {
    let mock = Mock::start(Scenario { ws_drop_after: Some(3), finished: true, events_failures: 1000, ..scenario(true, completed()) });
    let out = run(nabla(&temp_root("page-down"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(1), "missing frozen lines never exit 0: {stderr}");
    let gap = stderr.lines().find(|l| l.contains("could not read")).expect("a gap line");
    assert!(gap.starts_with("✗ could not read the rest of the events of run_id=r1 (503: Service Unavailable)"), "{gap}");
    assert!(gap.ends_with("progress lines may be missing, so this exits 1"), "{gap}");
    assert!(!end_re().is_match(gap));
    assert!(stderr.trim_end().ends_with("— completed · 2 calls · 1.5s · $0.0123 · run_id=r1"), "the summary is still last: {stderr}");
    assert_eq!(text(&out.stdout), "DONE: the team answered\n");
}

#[test]
fn a_human_gate_stops_the_run_instead_of_waiting() {
    let mock = Mock::start(gate_scenario());
    let started = Instant::now();
    let out = run(nabla(&temp_root("gate"), &mock.url()).args(["run", "alpha", "task"]));
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(1), "{stderr}");
    assert!(started.elapsed() < Duration::from_secs(15), "it does not wait for an answer");
    assert!(mock.stopped(), "the client asked the server to stop at the gate");
    assert!(stderr.contains("⚠ review awaiting input — nabla run stops at human gates"), "{stderr}");
    assert!(stderr.trim_end().ends_with("— stopped · 1 calls · 0.4s · run_id=r1"), "{stderr}");
    assert!(!stderr.contains("⏹ Stop requested"), "a gate is not a user interrupt: {stderr}");
}

#[test]
fn the_token_never_goes_to_a_remote_address() {
    for args in [&["rate", "r1", "4"][..], &["run", "alpha", "task"][..], &["runs"][..]] {
        let started = Instant::now();
        let out = run(nabla(&temp_root("remote"), "http://192.0.2.10:8000").args(args));
        let stderr = text(&out.stderr);
        assert_eq!(out.status.code(), Some(2), "{args:?}: {stderr}");
        assert!(stderr.starts_with("✗ refusing to send the Nabla API token to http://192.0.2.10:8000"), "{args:?}: {stderr}");
        assert!(!stderr.contains(TEST_TOKEN), "{stderr}");
        // 종료 후 느림 감지용 상한이다(진짜 무한 행을 중단하지 않으며, 디버그 바이너리 기동 · 병렬 cargo test 부하 변동을 허용하고 무연결 증명이 아니다).
        // 실제 TCP 연결 시도가 0회라는 증명은 `api::tests` 의 훅 단위 시험이 맡는다.
        assert!(started.elapsed() < Duration::from_secs(20), "{args:?}: slow while refusing remote address ({:?})", started.elapsed());
    }
}

#[cfg(windows)]
#[test]
fn rotation_signs_out_sessions_before_it_replaces_the_token() {
    use std::os::windows::fs::OpenOptionsExt;
    let root = temp_root("rotate-order");
    let config = root.join("config");
    std::fs::create_dir_all(&config).unwrap();
    let token_file = config.join("api-token");
    std::fs::write(&token_file, "old-token-for-tests-only-0004\n").unwrap();
    std::fs::write(config.join("sessions.json"), "{\"s\": {}}\n").unwrap();
    // 토큰 파일을 지우기 몫 없이 열어 둔다 — 새 토큰의 이름 바꾸기만 실패한다
    const FILE_SHARE_READ: u32 = 1;
    let holder = std::fs::OpenOptions::new().read(true).share_mode(FILE_SHARE_READ).open(&token_file).unwrap();
    let mut command = nabla(&root, &closed_url());
    command.env_remove("NABLA_API_TOKEN").args(["token", "--rotate"]);
    let out = run(&mut command);
    drop(holder);
    let stderr = text(&out.stderr);
    assert_eq!(out.status.code(), Some(2), "{stderr}");
    assert!(stderr.contains("browser sessions were signed out; the old token still works"), "{stderr}");
    assert!(out.stdout.is_empty(), "no token is printed");
    assert_eq!(std::fs::read_to_string(config.join("sessions.json")).unwrap(), "{}\n", "sessions are gone first");
    assert_eq!(std::fs::read_to_string(&token_file).unwrap(), "old-token-for-tests-only-0004\n");
}

#[test]
fn list_prints_python_shaped_lines_when_piped() {
    let mock = Mock::start(Scenario::default());
    let out = run(nabla(&temp_root("list"), &mock.url()).arg("list"));
    assert_eq!(out.status.code(), Some(0));
    let stdout = text(&out.stdout);
    let lines: Vec<&str> = stdout.lines().collect();
    assert_eq!(lines[0], format!("{:24} {:9} {:7} runs={:<4} Alpha  [code]", "alpha", "verified", "saved", 2));
    assert_eq!(lines[1], format!("{:24} {:9} {:7} runs={:<4} Beta  []", "beta", "", "saved", 0));
}

#[test]
fn list_falls_back_to_local_files_when_offline() {
    let root = temp_root("offline");
    std::fs::create_dir_all(root.join("structures")).unwrap();
    std::fs::write(root.join("structures").join("s.json"), r#"{"meta": {"id": "solo", "name": "Solo"}}"#).unwrap();
    let out = run(nabla(&root, &closed_url()).arg("list"));
    assert_eq!(out.status.code(), Some(0));
    assert!(text(&out.stdout).starts_with("solo "));
    assert!(text(&out.stderr).starts_with("⚠ Nabla server is not reachable at"));
}

#[test]
fn runs_prints_rows_and_json() {
    let mock = Mock::start(Scenario::default());
    let out = run(nabla(&temp_root("runs"), &mock.url()).args(["runs", "--last", "1"]));
    assert_eq!(out.status.code(), Some(0));
    assert_eq!(
        text(&out.stdout),
        format!("r2 2026-11-27T10:00 {:6} {:20} {:19} {:>3} calls {:>8}tok $0.01 ★4\n", "cli", "alpha", "completed", 3, 1200)
    );
    assert!(mock.find("GET", "/api/runs?limit=1").is_some());
    let out = run(nabla(&temp_root("runsj"), &mock.url()).args(["runs", "--json"]));
    let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(doc.as_array().map(Vec::len), Some(2));
    let out = run(nabla(&temp_root("total"), &mock.url()).args(["runs", "--total"]));
    assert_eq!(text(&out.stdout), format!("2 runs total · 4 calls · 1,250tok · $0.01\n  {:24} 1 runs\n  {:24} 1 runs\n", "alpha", "beta"));
}

#[test]
fn rate_posts_the_rating() {
    let mock = Mock::start(Scenario::default());
    let out = run(nabla(&temp_root("rate"), &mock.url()).args(["rate", "run_r1", "5", "nice work"]));
    assert_eq!(out.status.code(), Some(0), "{}", text(&out.stderr));
    assert_eq!(text(&out.stdout), "saved\n");
    assert_eq!(mock.find("POST", "/api/runs/r1/rating").unwrap().body, json!({"rating": 5, "comment": "nice work"}));
    let out = run(nabla(&temp_root("rate404"), &mock.url()).args(["rate", "zz", "3"]));
    assert_eq!(out.status.code(), Some(2));
    assert_eq!(text(&out.stderr).trim_end(), "✗ run 'zz' not found");
    let out = run(nabla(&temp_root("rate9"), &mock.url()).args(["rate", "r1", "9"]));
    assert_eq!(out.status.code(), Some(2), "out-of-range ratings are usage errors");
}

#[test]
fn status_reports_server_engine_and_token_source() {
    let mock = Mock::start(Scenario::default());
    let out = run(nabla(&temp_root("status"), &mock.url()).arg("status"));
    assert_eq!(out.status.code(), Some(0));
    let stdout = text(&out.stdout);
    assert!(stdout.contains("  online · ") && stdout.contains(" ms · vtest · commit abc12345"), "{stdout}");
    assert!(stdout.contains("engine   ready"));
    assert!(stdout.contains("token    NABLA_API_TOKEN"));
    assert!(!stdout.contains(TEST_TOKEN), "the token value never prints");
    let out = run(nabla(&temp_root("status-down"), &closed_url()).args(["status", "--json"]));
    assert_eq!(out.status.code(), Some(1));
    let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(doc["server"]["online"], false);
}

#[test]
fn token_reads_prints_links_and_rotates_safely() {
    let root = temp_root("token");
    std::fs::create_dir_all(root.join("config")).unwrap();
    let file_token = "file-token-for-tests-only-0002";
    std::fs::write(root.join("config").join("api-token"), format!("{file_token}\n")).unwrap();
    std::fs::write(root.join("config").join("sessions.json"), "{\"s\": {}}\n").unwrap();
    let base = |args: &[&str]| {
        let mut command = nabla(&root, &closed_url());
        command.env_remove("NABLA_API_TOKEN").args(args);
        run(&mut command)
    };
    let out = base(&["token"]);
    assert_eq!(text(&out.stdout), format!("{file_token}\n"));
    assert!(out.stderr.is_empty());
    let out = base(&["token", "--path"]);
    assert_eq!(text(&out.stdout).trim_end(), root.join("config").join("api-token").display().to_string());
    let out = base(&["token", "--url", "--web", "http://localhost:9999/"]);
    assert_eq!(text(&out.stdout), format!("http://localhost:9999/#nabla-token={file_token}\n"));
    assert_eq!(base(&["token", "--path", "--rotate"]).status.code(), Some(2));
    let out = base(&["token", "--rotate"]);
    assert_eq!(out.status.code(), Some(0), "{}", text(&out.stderr));
    let fresh = text(&out.stdout).trim_end().to_string();
    assert_eq!(fresh.len(), 43);
    assert_ne!(fresh, file_token);
    assert_eq!(std::fs::read_to_string(root.join("config").join("api-token")).unwrap(), format!("{fresh}\n"));
    assert_eq!(std::fs::read_to_string(root.join("config").join("sessions.json")).unwrap(), "{}\n");
    let audit: Vec<_> = std::fs::read_dir(root.join("audit")).unwrap().filter_map(Result::ok).collect();
    let line = std::fs::read_to_string(audit[0].path()).unwrap();
    assert!(line.contains("\"kind\": \"token_rotated\"") && line.contains("\"actor\": {\"type\": \"system\", \"id\": \"cli\"}"), "{line}");
    assert!(!line.contains(&fresh), "the audit line never carries the token");
    let mut env_rotate = nabla(&root, &closed_url());
    env_rotate.args(["token", "--rotate"]);
    let out = run(&mut env_rotate);
    assert_eq!(out.status.code(), Some(2));
    assert_eq!(text(&out.stderr).trim_end(), "Cannot rotate an environment token — change NABLA_API_TOKEN instead");
    let empty = temp_root("token-missing");
    let mut missing = nabla(&empty, &closed_url());
    missing.env_remove("NABLA_API_TOKEN").arg("token");
    let out = run(&mut missing);
    assert_eq!(out.status.code(), Some(2));
    assert!(text(&out.stderr).starts_with("No Nabla API token"));
}

fn git(dir: &std::path::Path, args: &[&str]) {
    let status = std::process::Command::new("git").arg("-C").arg(dir).args(args).status().expect("git");
    assert!(status.success(), "git {args:?}");
}

#[test]
fn projects_add_list_and_show_keep_the_python_schema() {
    let root = temp_root("projects");
    let repo = root.join("work").join("Demo-Repo");
    std::fs::create_dir_all(&repo).unwrap();
    git(&repo, &["init", "-q"]);
    git(&repo, &["remote", "add", "origin", "git@github.com:Owner/Demo-Repo.git"]);
    let empty = run(nabla(&root, &closed_url()).args(["projects", "list"]));
    assert_eq!(text(&empty.stdout), "No projects. Register one with `nabla projects add <path>`.\n");
    let out = run(nabla(&root, &closed_url()).args(["projects", "add", repo.to_str().unwrap(), "--default-branch", "main", "--json"]));
    assert_eq!(out.status.code(), Some(0), "{}", text(&out.stderr));
    let doc: Value = serde_json::from_slice(&out.stdout).unwrap();
    let keys: Vec<&str> = doc.as_object().unwrap().keys().map(String::as_str).collect();
    assert_eq!(
        keys,
        vec![
            "project_key",
            "name",
            "remote",
            "clones",
            "default_branch",
            "fetch",
            "setup_on",
            "pull_requests",
            "hidden",
            "github_status",
            "setup",
            "limits",
            "autonomy",
            "worktree_include",
            "worktree_root",
            "brief",
            "project_id"
        ]
    );
    assert_eq!(doc["project_key"], "github.com/owner/demo-repo");
    assert_eq!(doc["name"], "Demo-Repo");
    assert_eq!(doc["default_branch"], "main");
    assert_eq!(doc["project_id"].as_str().unwrap().len(), 16);
    assert_eq!(doc["clones"][0].as_object().unwrap().keys().map(String::as_str).collect::<Vec<_>>(), vec!["path", "common_dir", "repo_id"]);
    let stored = std::fs::read_to_string(root.join("config").join("projects.json")).unwrap();
    assert!(
        stored.starts_with("{\n  \"schema\": 1,\n  \"projects\": [\n    {\n      \"project_key\": \"github.com/owner/demo-repo\""),
        "{stored}"
    );
    assert!(stored.ends_with("}\n") && !stored.contains('\r'));
    assert!(!stored.contains("project_id"), "the id is derived, not stored");
    let again = run(nabla(&root, &closed_url()).args(["projects", "add", repo.to_str().unwrap()]));
    assert_eq!(again.status.code(), Some(0));
    let reread: Value = serde_json::from_str(&std::fs::read_to_string(root.join("config").join("projects.json")).unwrap()).unwrap();
    assert_eq!(reread["projects"].as_array().unwrap().len(), 1, "the same clone is not added twice");
    let list = run(nabla(&root, &closed_url()).args(["projects", "list"]));
    let listed = text(&list.stdout);
    assert!(
        listed.starts_with(&format!("{}  Demo-Repo\n  github.com/owner/demo-repo\n  ", doc["project_id"].as_str().unwrap())),
        "{listed}"
    );
    let show = run(nabla(&root, &closed_url()).args(["projects", "show", "Demo-Repo"]));
    let shown = text(&show.stdout);
    assert!(shown.contains("  Default branch: main\n  Worktree root: next to each clone\n  Setup steps: 0"), "{shown}");
    let missing = run(nabla(&root, &closed_url()).args(["projects", "show", "nope"]));
    assert_eq!(missing.status.code(), Some(2));
    assert_eq!(text(&missing.stderr).trim_end(), "✗ Could not show project: Project not found; use nabla projects list");
    let bad = run(nabla(&root, &closed_url()).args(["projects", "add", root.to_str().unwrap()]));
    assert_eq!(bad.status.code(), Some(2));
    assert!(text(&bad.stderr).starts_with("✗ Could not add project: Workspace must be a git repo"), "{}", text(&bad.stderr));
}

#[test]
fn version_help_and_pipes() {
    let root = temp_root("help");
    let version = run(nabla(&root, &closed_url()).arg("--version"));
    let pyproject = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../../pyproject.toml")).unwrap();
    let want = pyproject.lines().find_map(|l| l.strip_prefix("version = \"")).map(|v| v.trim_end_matches('"').to_string()).unwrap();
    assert_eq!(text(&version.stdout), format!("nabla {want}\n"), "the app version comes from pyproject.toml (D145)");
    let help = run(&mut nabla(&root, &closed_url()));
    assert_eq!(help.status.code(), Some(0), "no subcommand on a pipe prints the help");
    let help = text(&help.stdout);
    assert!(help.contains("Usage: nabla") && help.contains("run") && help.contains("projects"), "{help}");
    let chat = run(nabla(&root, &closed_url()).arg("chat"));
    assert_eq!(chat.status.code(), Some(2));
    assert_eq!(text(&chat.stderr).trim_end(), "✗ the chat needs a terminal — run `nabla` in one (pipes get the help instead)");
    let unknown = run(nabla(&root, &closed_url()).arg("frobnicate"));
    assert_eq!(unknown.status.code(), Some(2));
}
