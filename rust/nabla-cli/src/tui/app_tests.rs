//! `App::handle` 의 흐름 시험 — 슬래시 명령 · 에이전트 차례 · 엔진 요청 · 계획 · 워크플로 · 게이트 · 키. 네트워크 없이 `Msg` 를 넣고
//! 상태와 할 일(`Effect`)을 본다.

use super::*;
use crate::tui::model::{targets_from, workflows_from};
use serde_json::json;

fn key(code: KeyCode) -> Msg {
    Msg::Key(KeyEvent::new(code, KeyModifiers::NONE))
}

fn ctrl(c: char) -> Msg {
    Msg::Key(KeyEvent::new(KeyCode::Char(c), KeyModifiers::CONTROL))
}

fn typed(app: &mut App, text: &str) {
    for c in text.chars() {
        app.handle(key(KeyCode::Char(c)));
    }
}

fn app() -> App {
    let mut app = App::new("9.9.9", false, "http://127.0.0.1:8000", "http://localhost:5173", CliState::default(), true);
    let agents = targets_from(&json!([
        {"id": "del", "name": "Del", "kind": "assistant"},
        {"id": "claude", "name": "Claude Code", "kind": "basic", "driver": "claudeAgent", "model": "sonnet", "effort": "high"},
    ]));
    let workflows = workflows_from(&json!([{"meta": {"id": "review", "name": "Review"}, "graph": {"nodes": [{}, {}]}}]));
    app.handle(Msg::Loaded { online: true, settings: json!({}), engine: Some(true), problem: None, agents, workflows });
    app
}

fn notes(app: &App) -> Vec<String> {
    app.log
        .iter()
        .filter_map(|e| match &e.body {
            Body::Note { spans, .. } => Some(spans.iter().map(|(t, _)| t.as_str()).collect::<String>()),
            _ => None,
        })
        .collect()
}

fn assistant(app: &App) -> &Assistant {
    app.log.iter().rev().find_map(|e| if let Body::Assistant(a) = &e.body { Some(a) } else { None }).expect("an assistant message")
}

fn start_turn(app: &mut App, text: &str) -> (u64, Option<Value>, StopFlag) {
    let effects = app.handle_input(text);
    match effects.as_slice() {
        [Effect::StartAgentTurn { turn, body, stop, .. }] => (*turn, body.clone(), stop.clone()),
        other => panic!("expected one agent turn, got {other:?}"),
    }
}

fn started(app: &mut App, turn: u64) {
    app.handle(Msg::ThreadStarted {
        turn,
        target: "del".into(),
        res: json!({"threadId": "t1", "runId": "r1", "thread": {"title": "Team"}}),
    });
}

#[test]
fn default_target_is_del_and_the_welcome_shows() {
    let app = app();
    assert_eq!(app.target.as_ref().map(|t| t.id.as_str()), Some("del"));
    assert_eq!(app.online, Some(true));
    assert!(app.welcome());
}

#[test]
fn slash_commands_route_and_unknown_ones_warn() {
    let mut app = app();
    assert!(app.handle_input("/help").is_empty());
    assert!(matches!(app.modal, Some(Modal::Help { .. })));
    app.handle(key(KeyCode::Esc));
    assert!(app.modal.is_none());
    assert!(matches!(app.handle_input("/agents").as_slice(), [Effect::ListAgents]));
    assert!(matches!(app.handle_input("/w").as_slice(), [Effect::ListWorkflows]));
    assert!(matches!(app.handle_input("/folder C:/repo").as_slice(), [Effect::CheckFolder { path }] if path == "C:/repo"));
    assert!(matches!(app.handle_input("/web").as_slice(), [Effect::OpenUrl(url)] if url == "http://localhost:5173"));
    app.handle_input("/nope now");
    assert_eq!(notes(&app).last().map(String::as_str), Some("unknown command /nope — /help lists them"));
    app.handle_input("/stop");
    assert_eq!(notes(&app).last().map(String::as_str), Some("nothing is running"));
    app.handle_input("/approve");
    assert_eq!(notes(&app).last().map(String::as_str), Some("nothing is waiting for approval"));
    app.handle_input("/quit");
    assert!(app.quit);
}

#[test]
fn double_slash_sends_a_message_starting_with_a_slash() {
    let mut app = app();
    let (_, body, _) = start_turn(&mut app, "//etc/hosts?");
    assert_eq!(body.unwrap()["text"], "/etc/hosts?");
}

#[test]
fn an_agent_turn_streams_and_finishes() {
    let mut app = app();
    let (turn, body, _) = start_turn(&mut app, "design a team");
    assert_eq!(body, Some(json!({"agent": "del", "workspace": {"scratch": true}, "text": "design a team"})));
    assert!(app.busy.is_some());
    let effects = app.handle(Msg::ThreadStarted {
        turn,
        target: "del".into(),
        res: json!({"threadId": "t1", "runId": "run1", "thread": {"title": "Team"}}),
    });
    assert!(matches!(effects.as_slice(), [Effect::Save(state)] if state.target == Some((Kind::Agent, "del".into()))));
    assert_eq!(app.thread.as_ref().map(|t| t.title.as_str()), Some("Team"));
    let view = json!({"thread": {"model": "gpt-x"}, "runs": [{"runId": "run1", "status": "running"}], "items": [
        {"position": 0, "type": "user_message", "status": "completed", "runId": "run1", "text": "design a team"},
        {"position": 1, "type": "assistant_message", "status": "running", "runId": "run1", "text": "Working on"},
    ]});
    app.handle(Msg::ThreadView { turn, thread_id: "t1".into(), run_id: Some("run1".into()), view });
    assert_eq!(assistant(&app).text, "Working on");
    let done = json!({"thread": {"model": "gpt-x"}, "runs": [{"runId": "run1", "status": "completed", "ordinal": 1}], "items": [
        {"position": 1, "type": "assistant_message", "status": "completed", "runId": "run1", "text": "Here is the plan."},
    ]});
    let effects = app.handle(Msg::TurnDone { turn, thread_id: "t1".into(), run_id: Some("run1".into()), view: done, seconds: 2.0 });
    assert!(matches!(effects.as_slice(), [Effect::LoadPlan { thread_id }] if thread_id == "t1"), "Del asks for its plan: {effects:?}");
    let msg = assistant(&app);
    assert!(msg.done && msg.ok);
    assert_eq!(msg.text, "Here is the plan.");
    assert_eq!(msg.meta, "completed · 2.0s · gpt-x · turn 1");
    assert!(app.busy.is_none());
    assert_eq!(app.last_answer, "Here is the plan.");
}

#[test]
fn a_second_message_continues_the_thread() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "hi");
    started(&mut app, turn);
    let done = json!({"thread": {}, "runs": [{"runId": "r1", "status": "completed"}]});
    app.handle(Msg::TurnDone { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view: done, seconds: 1.0 });
    let effects = app.handle_input("more");
    assert!(
        matches!(effects.as_slice(), [Effect::StartAgentTurn { body: None, thread_id: Some(t), text, .. }] if t == "t1" && text == "more")
    );
}

#[test]
fn stopped_and_failed_turns_say_why() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "hi");
    started(&mut app, turn);
    let failed = json!({"thread": {}, "runs": [{"runId": "r1", "status": "failed"}]});
    app.handle(Msg::TurnDone { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view: failed, seconds: 1.0 });
    assert_eq!(assistant(&app).error, "failed — open the conversation in the Chat tab to see why");
    let (turn, _, _) = start_turn(&mut app, "again");
    let gave_up = json!({"thread": {}, "runs": [{"runId": "r1", "status": "running"}], "gaveUp": true});
    app.handle(Msg::TurnDone { turn, thread_id: "t1".into(), run_id: Some("r2".into()), view: gave_up, seconds: 31.0 });
    assert_eq!(assistant(&app).error, "stopped");
    assert!(assistant(&app).meta.starts_with("stopped · 31.0s"));
}

#[test]
fn busy_turns_refuse_new_input_and_stop_on_escape() {
    let mut app = app();
    let (_, _, stop) = start_turn(&mut app, "hi");
    app.handle_input("again");
    assert_eq!(notes(&app).last().map(String::as_str), Some("a turn is still running — wait, or press esc to stop it"));
    app.handle(key(KeyCode::Esc));
    assert!(stop.requested());
}

#[test]
fn request_cards_answer_with_y_and_settle() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "run tests");
    started(&mut app, turn);
    let view = json!({"thread": {}, "runs": [{"runId": "r1", "status": "waiting"}], "items": [],
                      "pendingRequests": [{"requestId": "q1", "runId": "r1", "title": "Run npm test", "answer": "approve", "detail": "npm test"}]});
    let effects = app.handle(Msg::ThreadView { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view: view.clone() });
    assert!(matches!(effects.as_slice(), [Effect::Bell]));
    assert!(
        app.handle(Msg::ThreadView { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view }).is_empty(),
        "the same request rings once"
    );
    assert_eq!(app.waiting_requests().len(), 1);
    let effects = app.handle_input("y");
    let card = match effects.as_slice() {
        [Effect::AnswerRequest { card, request_id, approve: true, thread_id, .. }] if request_id == "q1" && thread_id == "t1" => *card,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::RequestAnswered { card, approve: true, note: String::new(), result: Answer::Done { noted: false } });
    assert!(matches!(app.entry(card), Some(Body::Request(r)) if r.status.as_deref() == Some("approved")));
    assert!(app.waiting_requests().is_empty());
}

#[test]
fn requests_answered_elsewhere_settle_on_the_next_read() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "x");
    started(&mut app, turn);
    let waiting = json!({"thread": {}, "pendingRequests": [{"requestId": "q1", "runId": "r1", "answer": "approve"}]});
    app.handle(Msg::ThreadView { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view: waiting });
    let card = app.waiting_requests()[0];
    app.handle(Msg::ThreadView { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view: json!({"thread": {}}) });
    assert!(matches!(app.entry(card), Some(Body::Request(r)) if r.status.as_deref() == Some("answered elsewhere")));
}

#[test]
fn failed_answers_reopen_the_card() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "x");
    started(&mut app, turn);
    let view = json!({"thread": {}, "pendingRequests": [{"requestId": "q1", "runId": "r1", "answer": "approve"}]});
    app.handle(Msg::ThreadView { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view });
    let card = match app.run_command(Cmd::Reject, "too risky").as_slice() {
        [Effect::AnswerRequest { card, approve: false, note, .. }] if note == "too risky" => *card,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::RequestAnswered { card, approve: false, note: "too risky".into(), result: Answer::Failed("502: gateway".into()) });
    assert_eq!(app.waiting_requests(), vec![card]);
    assert!(notes(&app).last().unwrap().contains("could not answer the request — 502: gateway"));
}

#[test]
fn approving_a_plan_asks_del_to_build_it_in_the_same_thread() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "make an agent");
    started(&mut app, turn);
    let done = json!({"thread": {}, "runs": [{"runId": "r1", "status": "completed"}]});
    app.handle(Msg::TurnDone { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view: done, seconds: 1.0 });
    let row = json!({"threadId": "t1", "revision": 3, "planHash": "h1", "plan": {"title": "Agent", "kind": "agent"}});
    app.handle(Msg::PlanFound { thread_id: "t1".into(), row: row.clone() });
    app.handle(Msg::PlanFound { thread_id: "t1".into(), row });
    assert_eq!(app.log.iter().filter(|e| matches!(e.body, Body::Plan(_))).count(), 1, "the same plan shows once");
    let effects = app.handle_input("yes");
    let card = match effects.as_slice() {
        [Effect::DecidePlan { card, approve: true, revision: 3, plan_hash, thread_id, said: Some(s) }]
            if plan_hash == "h1" && thread_id == "t1" && s == "yes" =>
        {
            *card
        }
        other => panic!("{other:?}"),
    };
    let effects = app.handle(Msg::PlanDecided { card, approve: true, said: Some("yes".into()), result: Ok(()) });
    assert!(
        matches!(effects.as_slice(), [Effect::StartAgentTurn { body: None, thread_id: Some(t), text, .. }] if t == "t1" && text == BUILD_REQUEST)
    );
    assert!(matches!(app.entry(card), Some(Body::Plan(p)) if p.status.as_deref() == Some("approved — building it now")));
}

#[test]
fn rejecting_a_plan_sends_it_back() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "x");
    started(&mut app, turn);
    app.handle(Msg::TurnDone {
        turn,
        thread_id: "t1".into(),
        run_id: Some("r1".into()),
        view: json!({"thread": {}, "runs": [{"runId": "r1", "status": "completed"}]}),
        seconds: 1.0,
    });
    app.handle(Msg::PlanFound { thread_id: "t1".into(), row: json!({"threadId": "t1", "revision": 1, "planHash": "h", "plan": {}}) });
    let card = match app.handle_input("/reject").as_slice() {
        [Effect::DecidePlan { card, approve: false, .. }] => *card,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::PlanDecided { card, approve: false, said: None, result: Ok(()) });
    assert!(matches!(app.entry(card), Some(Body::Plan(p)) if p.status.as_deref() == Some("not built — reply to change the plan")));
    assert!(app.pending_plan.is_none());
}

#[test]
fn workflow_runs_show_nodes_gates_and_finish() {
    let mut app = app();
    app.handle(Msg::Workflows(app.workflows.clone()));
    assert!(matches!(app.modal, Some(Modal::Picker(_))));
    let effects = app.handle(key(KeyCode::Enter));
    assert!(matches!(effects.as_slice(), [Effect::Save(_)]));
    assert_eq!(app.target.as_ref().map(|t| t.id.as_str()), Some("review"));
    assert!(notes(&app).last().unwrap().starts_with("now running  ⧉ Review"));
    let effects = app.handle_input("check the diff");
    let (turn, stop) = match effects.as_slice() {
        [Effect::StartWorkflow { turn, team, query, workspace: None, stop }] if team == "review" && query == "check the diff" => {
            (*turn, stop.clone())
        }
        other => panic!("{other:?}"),
    };
    app.handle(Msg::RunEvent { turn, run_id: "run9".into(), event: json!({"event": "node_start", "node": "reader", "model": "m"}) });
    app.handle(Msg::RunEvent {
        turn,
        run_id: "run9".into(),
        event: json!({"event": "node_end", "node": "reader", "status": "ok", "seconds": 1.5}),
    });
    let effects = app.handle(Msg::RunEvent {
        turn,
        run_id: "run9".into(),
        event: json!({"event": "approval_required", "node": "gate", "prompt": "Ship it?"}),
    });
    assert!(matches!(effects.as_slice(), [Effect::Bell]));
    let effects = app.handle_input("n");
    let card = match effects.as_slice() {
        [Effect::AnswerGate { card, run_id, node, approve: false, .. }] if run_id == "run9" && node == "gate" => *card,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::GateAnswered { card, ask_id: None, approve: false, note: String::new(), result: Answer::Done { noted: false } });
    assert!(app.entry(card).is_none(), "the answered gate card goes away");
    app.handle(Msg::RunDone {
        turn,
        run: json!({"run_id": "run9", "status": "completed", "final_output": "LGTM", "totals": {"calls": 2, "seconds": 3.0},
                    "node_executions": [{"node": "reader", "status": "ok", "seconds": 1.5}, {"node": "writer", "status": "ok", "seconds": 1.0}]}),
    });
    assert!(app.busy.is_none() && !stop.requested());
    let card = app.log.iter().find_map(|e| if let Body::Run(c) = &e.body { Some(c) } else { None }).unwrap();
    assert!(card.done && card.ok);
    assert_eq!(card.output, "LGTM");
    assert!(card.meta.starts_with("completed · 2 calls · 3.0s · run run9"));
    let texts: Vec<String> = card
        .rows
        .iter()
        .map(|r| match r {
            RunRow::Node { node, glyph, tail, .. } => format!("{glyph} {node} {tail}"),
            RunRow::Line { glyph, text, .. } => format!("{glyph} {text}"),
        })
        .collect();
    assert_eq!(texts, vec!["✓ reader 1.5s", "✗ gate rejected", "✓ writer 1.0s"]);
}

#[test]
fn gates_answered_on_the_web_leave_the_card() {
    let mut app = app();
    let mut team = app.workflows[0].clone();
    team.workspace_policy = None;
    app.target = Some(team);
    let turn = match app.handle_input("go").as_slice() {
        [Effect::StartWorkflow { turn, .. }] => *turn,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::RunEvent { turn, run_id: "r".into(), event: json!({"event": "approval_required", "node": "gate"}) });
    let gate = app.pending_gates[0];
    app.handle(Msg::RunEvent { turn, run_id: "r".into(), event: json!({"event": "node_state", "node": "gate", "state": "running"}) });
    assert!(app.entry(gate).is_none() && app.pending_gates.is_empty());
}

fn workflow_turn(app: &mut App) -> u64 {
    let mut team = app.workflows[0].clone();
    team.workspace_policy = None;
    app.target = Some(team);
    match app.handle_input("go").as_slice() {
        [Effect::StartWorkflow { turn, .. }] => *turn,
        other => panic!("{other:?}"),
    }
}

fn ask(app: &mut App, turn: u64, node: &str, ask_id: &str) {
    app.handle(Msg::RunEvent {
        turn,
        run_id: "r".into(),
        event: json!({"event": "approval_required", "node": node, "ask_id": ask_id, "prompt": format!("{node}?")}),
    });
}

fn run_rows(app: &App) -> Vec<String> {
    let card = app.log.iter().find_map(|e| if let Body::Run(c) = &e.body { Some(c) } else { None }).expect("a run card");
    card.rows
        .iter()
        .map(|r| match r {
            RunRow::Node { node, glyph, .. } => format!("{glyph} {node}"),
            RunRow::Line { glyph, text, .. } => format!("{glyph} {text}"),
        })
        .collect()
}

#[test]
fn gate_answers_carry_the_question_id() {
    let mut app = app();
    let turn = workflow_turn(&mut app);
    ask(&mut app, turn, "gate", "a1");
    let effects = app.handle_input("y");
    assert!(
        matches!(effects.as_slice(), [Effect::AnswerGate { node, ask_id: Some(id), approve: true, .. }] if node == "gate" && id == "a1"),
        "{effects:?}"
    );
}

#[test]
fn a_second_question_to_the_same_node_replaces_the_stale_card() {
    let mut app = app();
    let turn = workflow_turn(&mut app);
    ask(&mut app, turn, "gate", "a1");
    let first = app.pending_gates[0];
    ask(&mut app, turn, "gate", "a2");
    assert_eq!(app.pending_gates.len(), 1, "only the newest question waits");
    assert!(app.entry(first).is_none(), "the stale card is gone");
    let effects = app.handle_input("n");
    assert!(matches!(effects.as_slice(), [Effect::AnswerGate { ask_id: Some(id), approve: false, .. }] if id == "a2"), "{effects:?}");
    assert!(run_rows(&app).contains(&"· gate asked again".to_string()), "{:?}", run_rows(&app));
}

#[test]
fn several_open_gates_ask_which_one_to_answer() {
    let mut app = app();
    let turn = workflow_turn(&mut app);
    ask(&mut app, turn, "first", "a1");
    ask(&mut app, turn, "second", "b2");
    let effects = app.handle_input("/approve looks good");
    assert!(effects.is_empty(), "nothing is answered without a choice: {effects:?}");
    let Some(Modal::Picker(picker)) = &app.modal else { panic!("a picker opens") };
    assert_eq!(picker.purpose, PickPurpose::Gate { approve: true, note: "looks good".into() });
    assert_eq!(picker.items.iter().map(|i| i.name.as_str()).collect::<Vec<_>>(), vec!["first", "second"]);
    app.handle(key(KeyCode::Down));
    let effects = app.handle(key(KeyCode::Enter));
    assert!(
        matches!(effects.as_slice(), [Effect::AnswerGate { node, ask_id: Some(id), approve: true, note, .. }]
            if node == "second" && id == "b2" && note == "looks good"),
        "{effects:?}"
    );
    assert_eq!(app.pending_gates.len(), 1, "the other gate still waits");
}

#[test]
fn a_stale_answer_closes_the_card_instead_of_reopening_it() {
    let mut app = app();
    let turn = workflow_turn(&mut app);
    ask(&mut app, turn, "gate", "a1");
    let card = match app.handle_input("y").as_slice() {
        [Effect::AnswerGate { card, .. }] => *card,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::GateAnswered { card, ask_id: Some("a1".into()), approve: true, note: String::new(), result: Answer::Gone });
    assert!(app.entry(card).is_none() && app.pending_gates.is_empty());
    assert!(run_rows(&app).iter().any(|r| r.ends_with("was answered elsewhere or is no longer waiting")), "{:?}", run_rows(&app));
    assert!(app.handle_input("y").is_empty(), "nothing is left to answer");
}

#[test]
fn a_late_answer_to_a_superseded_question_changes_nothing() {
    let mut app = app();
    let turn = workflow_turn(&mut app);
    ask(&mut app, turn, "gate", "a1");
    let old = match app.handle_input("y").as_slice() {
        [Effect::AnswerGate { card, ask_id: Some(id), .. }] if id == "a1" => *card,
        other => panic!("{other:?}"),
    };
    ask(&mut app, turn, "gate", "a2");
    assert!(app.entry(old).is_none(), "the in-flight card for the old question is gone");
    let new = app.pending_gates[0];
    for result in [Answer::Done { noted: false }, Answer::Failed("503: busy".into()), Answer::Gone] {
        app.handle(Msg::GateAnswered { card: old, ask_id: Some("a1".into()), approve: true, note: String::new(), result });
    }
    app.handle(Msg::GateAnswered { card: new, ask_id: Some("a1".into()), approve: true, note: String::new(), result: Answer::Gone });
    assert_eq!(app.pending_gates, vec![new], "the new question still waits");
    assert!(app.entry(old).is_none(), "the superseded card is not reopened");
    let rows = run_rows(&app);
    assert!(rows.contains(&"· gate asked again".to_string()), "{rows:?}");
    assert_eq!(rows.last().map(String::as_str), Some("⚠ gate is waiting for you"), "the new question's row is untouched: {rows:?}");
    let effects = app.handle_input("y");
    assert!(matches!(effects.as_slice(), [Effect::AnswerGate { card, ask_id: Some(id), .. }] if *card == new && id == "a2"), "{effects:?}");
}

#[test]
fn a_trimmed_skipped_row_does_not_hide_a_later_run_of_the_same_node() {
    let mut app = app();
    let turn = workflow_turn(&mut app);
    let event = |e: Value| Msg::RunEvent { turn, run_id: "r".into(), event: e };
    app.handle(event(json!({"event": "node_skipped", "node": "x"})));
    for i in 0..RUN_ROWS_MAX {
        app.handle(event(json!({"event": "node_start", "node": format!("n{i}"), "model": "m"})));
        app.handle(event(json!({"event": "node_end", "node": format!("n{i}"), "status": "ok"})));
    }
    app.handle(event(json!({"event": "node_start", "node": "x", "model": "m"})));
    let mut executions: Vec<Value> = (0..RUN_ROWS_MAX).map(|i| json!({"node": format!("n{i}"), "status": "ok"})).collect();
    executions.push(json!({"node": "x", "status": "ok", "seconds": 2.0}));
    app.handle(Msg::RunDone { turn, run: json!({"run_id": "r", "status": "completed", "node_executions": executions}) });
    let rows = run_rows(&app);
    assert_eq!(rows.len(), RUN_ROWS_MAX);
    assert_eq!(rows.last().map(String::as_str), Some("✓ x"), "x's real run is closed from node_executions, not left stopped");
}

#[test]
fn reconcile_keeps_the_run_card_within_its_row_cap() {
    for looping in [false, true] {
        let mut app = app();
        let turn = workflow_turn(&mut app);
        let total = RUN_ROWS_MAX + 500;
        let name = |i: usize| if looping { "loop".to_string() } else { format!("n{i}") };
        for i in 0..total {
            app.handle(Msg::RunEvent { turn, run_id: "r".into(), event: json!({"event": "node_start", "node": name(i), "model": "m"}) });
            app.handle(Msg::RunEvent { turn, run_id: "r".into(), event: json!({"event": "node_end", "node": name(i), "status": "ok"}) });
        }
        let executions: Vec<Value> = (0..total).map(|i| json!({"node": name(i), "status": "ok", "seconds": 1.0})).collect();
        app.handle(Msg::RunDone { turn, run: json!({"run_id": "r", "status": "completed", "node_executions": executions}) });
        let card = app.log.iter().find_map(|e| if let Body::Run(c) = &e.body { Some(c) } else { None }).unwrap();
        assert_eq!(card.rows.len(), RUN_ROWS_MAX, "looping={looping}: trimmed rows are not re-added");
        let last = run_rows(&app).last().cloned().unwrap();
        assert_eq!(last, format!("✓ {}", name(total - 1)), "looping={looping}: the newest rows stay");
    }
}

#[test]
fn a_closed_terminal_input_quits_the_chat() {
    let mut app = app();
    app.handle(Msg::InputClosed("the console went away".into()));
    assert!(app.quit);
}

#[test]
fn the_log_drops_old_entries_but_keeps_cards_that_wait() {
    let mut app = app();
    let turn = workflow_turn(&mut app);
    ask(&mut app, turn, "gate", "a1");
    let gate = app.pending_gates[0];
    for i in 0..(LOG_MAX + 50) {
        app.say(NoteKind::Info, &format!("note {i}"));
    }
    assert!(app.log.len() <= LOG_MAX, "{}", app.log.len());
    assert!(app.entry(gate).is_some(), "the waiting gate survives the trim");
    assert!(app.busy.as_ref().is_some_and(|b| app.entry(b.live).is_some()), "the running card survives the trim");
    assert_eq!(notes(&app).last().map(String::as_str), Some(format!("note {}", LOG_MAX + 49).as_str()));
}

#[test]
fn required_folders_and_offline_servers_block_workflows() {
    let mut app = app();
    let mut team = app.workflows[0].clone();
    team.workspace_policy = Some("required".into());
    app.target = Some(team);
    assert!(app.handle_input("go").is_empty());
    assert_eq!(notes(&app).last().map(String::as_str), Some("Review works in a git repo — pick one with /folder first"));
    app.online = Some(false);
    assert!(app.handle_input("go").is_empty());
    assert!(notes(&app).last().unwrap().contains("nabla run review \"go\""));
}

#[test]
fn folder_picker_sets_and_clears_the_folder() {
    let mut app = app();
    app.handle(Msg::Folders(vec!["C:/work/repo".into()]));
    assert!(matches!(app.modal, Some(Modal::Picker(_))));
    app.handle(key(KeyCode::Down));
    let effects = app.handle(key(KeyCode::Enter));
    assert!(matches!(effects.as_slice(), [Effect::CheckFolder { path }] if path == "C:/work/repo"));
    let effects = app.handle(Msg::FolderChecked { result: Ok("C:\\work\\repo".into()) });
    assert!(matches!(effects.as_slice(), [Effect::Save(state)] if state.folder.as_deref() == Some("C:\\work\\repo")));
    app.handle(Msg::FolderChecked { result: Err(("C:/x".into(), "not a git repository".into())) });
    assert_eq!(notes(&app).last().map(String::as_str), Some("✗ C:/x: not a git repository"));
    app.handle(Msg::Folders(Vec::new()));
    app.handle(key(KeyCode::Up));
    app.handle(key(KeyCode::Enter));
    assert_eq!(app.folder, None);
}

#[test]
fn picker_filters_and_skips_disabled_rows() {
    let mut app = app();
    let agents = targets_from(&json!([
        {"id": "off", "name": "Off agent", "kind": "specialized", "refusal": {"message": "turned off"}},
        {"id": "del", "name": "Del", "kind": "assistant"},
    ]));
    app.target = None;
    app.handle(Msg::Agents { online: true, engine: Some(true), problem: None, agents });
    let Some(Modal::Picker(picker)) = &app.modal else { panic!("picker") };
    assert_eq!(picker.items[picker.shown()[picker.highlighted]].id, "agent:del", "starts on the usable row");
    typed(&mut app, "off");
    app.handle(key(KeyCode::Enter));
    assert!(app.modal.is_some(), "a disabled row cannot be chosen");
    app.handle(key(KeyCode::Esc));
    assert!(app.modal.is_none());
}

#[test]
fn popup_completes_and_runs_commands() {
    let mut app = app();
    typed(&mut app, "/wo");
    assert_eq!(app.popup.names, vec!["workflows"]);
    app.handle(key(KeyCode::Tab));
    assert_eq!(app.composer.text(), "/workflows ");
    assert!(!app.popup_active());
    app.composer.set("");
    typed(&mut app, "/help");
    let effects = app.handle(key(KeyCode::Enter));
    assert!(effects.is_empty());
    assert!(matches!(app.modal, Some(Modal::Help { .. })));
    app.handle(key(KeyCode::Esc));
    typed(&mut app, "/a");
    assert!(app.popup_active());
    app.handle(key(KeyCode::Esc));
    assert!(!app.popup_active(), "esc closes the popup");
    typed(&mut app, "g");
    assert!(app.popup_active(), "typing more reopens it");
}

#[test]
fn ctrl_c_twice_quits_when_idle() {
    let mut app = app();
    app.handle(ctrl('c'));
    assert!(!app.quit);
    assert_eq!(notes(&app).last().map(String::as_str), Some("press ctrl+c again to quit"));
    app.handle(ctrl('c'));
    assert!(app.quit);
}

#[test]
fn ctrl_n_starts_over_and_ctrl_l_clears() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "x");
    app.handle(ctrl('n'));
    assert_eq!(notes(&app).last().map(String::as_str), Some("stop the running turn first (esc)"));
    app.handle(Msg::TurnFailed { turn, error: "boom".into() });
    app.handle(ctrl('n'));
    assert!(app.welcome() && app.thread.is_none());
}

#[test]
fn shift_enter_adds_a_line_and_history_walks_back() {
    let mut app = app();
    typed(&mut app, "one");
    app.handle(Msg::Key(KeyEvent::new(KeyCode::Enter, KeyModifiers::SHIFT)));
    typed(&mut app, "two");
    assert_eq!(app.composer.text(), "one\ntwo");
    let effects = app.handle(key(KeyCode::Enter));
    assert!(matches!(effects.as_slice(), [Effect::StartAgentTurn { text, .. }] if text == "one\ntwo"));
    app.handle(key(KeyCode::Up));
    assert_eq!(app.composer.text(), "one\ntwo");
}

#[test]
fn paste_goes_into_the_composer() {
    let mut app = app();
    app.handle(Msg::Paste("line one\r\nline two".into()));
    assert_eq!(app.composer.text(), "line one\nline two");
}

#[test]
fn page_keys_scroll_the_log() {
    let mut app = app();
    app.page = 10;
    app.handle(key(KeyCode::PageUp));
    assert_eq!(app.scroll, 9);
    app.handle(key(KeyCode::PageDown));
    assert_eq!(app.scroll, 0);
}

#[test]
fn engine_off_explains_and_keeps_the_text() {
    let mut app = App::new("1", false, "http://x", "http://w", CliState::default(), false);
    app.handle(Msg::Loaded {
        online: true,
        settings: json!({}),
        engine: Some(false),
        problem: Some(("The chat engine isn't running, and agent chats run in it.".into(), "Start it.".into())),
        agents: Vec::new(),
        workflows: Vec::new(),
    });
    assert!(notes(&app)[0].contains("The chat engine isn't running"));
    app.handle_input("hello");
    assert!(notes(&app).last().unwrap().contains("isn't running"));
}

#[test]
fn clear_hides_history_but_keeps_waiting_cards() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "x");
    started(&mut app, turn);
    let waiting = json!({"thread": {}, "pendingRequests": [{"requestId": "q1", "answer": "approve"}]});
    app.handle(Msg::ThreadView { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view: waiting });
    app.handle(ctrl('l'));
    let visible: Vec<&Body> = app.visible().map(|e| &e.body).collect();
    assert!(visible.iter().any(|b| matches!(b, Body::Request(_))), "the waiting card stays");
    assert!(visible.iter().any(|b| matches!(b, Body::Assistant(_))), "the live answer stays");
    assert!(!visible.iter().any(|b| matches!(b, Body::User { .. })));
    assert!(matches!(app.handle_input("y").as_slice(), [Effect::AnswerRequest { .. }]));
}

#[test]
fn stale_turn_messages_are_ignored() {
    let mut app = app();
    let (turn, _, _) = start_turn(&mut app, "x");
    app.handle(Msg::TurnFailed { turn, error: "boom".into() });
    assert!(app.busy.is_none());
    assert_eq!(assistant(&app).error, "boom");
    app.handle(Msg::TurnFailed { turn, error: "late".into() });
    assert_eq!(assistant(&app).error, "boom");
}

#[test]
fn an_agent_on_a_local_model_is_shown_by_the_models_name() {
    let mut app = App::new("1", false, "http://x", "http://w", CliState::default(), false);
    let agents = targets_from(&json!([{"id": "sorter", "name": "Ticket helper", "kind": "specialized", "driver": "localModel",
                                       "model": "ep_0123456789abcdef", "modelLabel": "Ticket sorter"}]));
    app.handle(Msg::Loaded { online: true, settings: json!({}), engine: Some(true), problem: None, agents, workflows: Vec::new() });
    assert_eq!(app.model_label(), "Ticket sorter");
    let (turn, body, _) = start_turn(&mut app, "hi");
    assert_eq!(body.unwrap(), json!({"agent": "sorter", "workspace": {"scratch": true}, "text": "hi"}), "the bound model is not sent");
    app.handle(Msg::ThreadStarted {
        turn,
        target: "sorter".into(),
        res: json!({"threadId": "t1", "runId": "r1", "model": "ep_0123456789abcdef", "thread": {"title": "Tickets"}}),
    });
    assert_eq!((app.model_label().as_str(), app.open_model().as_str()), ("Ticket sorter", "Ticket sorter"));
    assert_eq!(assistant(&app).model, "Ticket sorter");
}

#[test]
fn basic_targets_send_the_remembered_pick() {
    let mut state = CliState::default();
    state.models.insert("claude".into(), json!({"model": {"id": "claude", "submodel": "opus"}}));
    let mut app = App::new("1", false, "http://x", "http://w", state, false);
    let agents = targets_from(&json!([{"id": "claude", "name": "Claude Code", "kind": "basic", "model": "sonnet", "effort": "high"}]));
    app.handle(Msg::Loaded { online: true, settings: json!({}), engine: Some(true), problem: None, agents, workflows: Vec::new() });
    assert_eq!(app.model_label(), "opus");
    let (_, body, _) = start_turn(&mut app, "hi");
    assert_eq!(body.unwrap(), json!({"agent": "claude", "workspace": {"scratch": true}, "text": "hi", "model": "opus"}));
}
