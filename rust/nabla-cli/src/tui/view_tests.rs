//! 그린 화면의 시험 — `ratatui::backend::TestBackend` 의 버퍼를 줄 글로 읽어 첫 화면 · 대화 · 카드 · 상태줄 · 골라 보기 · 도움말을 본다.

use super::*;
use crate::tui::app::{App, Msg};
use crate::tui::model::{CliState, targets_from, workflows_from};
use ratatui::Terminal;
use ratatui::backend::TestBackend;
use serde_json::json;

fn app() -> App {
    let mut app = App::new("9.9.9", false, "http://127.0.0.1:8000", "http://localhost:5173", CliState::default(), false);
    let agents = targets_from(&json!([{"id": "del", "name": "Del", "kind": "assistant"}]));
    let workflows = workflows_from(&json!([{"meta": {"id": "review", "name": "Review"}, "graph": {"nodes": [{}]}}]));
    app.handle(Msg::Loaded { online: true, settings: json!({}), engine: Some(true), problem: None, agents, workflows });
    app
}

fn render(app: &mut App, width: u16, height: u16) -> (Vec<String>, Terminal<TestBackend>) {
    let mut terminal = Terminal::new(TestBackend::new(width, height)).expect("test terminal");
    terminal.draw(|frame| draw(frame, app, Instant::now())).expect("draw");
    let buffer = terminal.backend().buffer().clone();
    let lines = (0..height)
        .map(|y| {
            let mut row = String::new();
            let mut x = 0;
            while x < width {
                let cell = &buffer[(x, y)];
                row.push_str(cell.symbol());
                x += 1;
            }
            row
        })
        .collect();
    (lines, terminal)
}

fn screen(lines: &[String]) -> String {
    lines.join("\n")
}

#[test]
fn welcome_shows_logo_title_tips_and_target() {
    let mut app = app();
    let (lines, terminal) = render(&mut app, 120, 36);
    let text = screen(&lines);
    assert!(text.contains("N A B L A"), "{text}");
    assert!(text.contains("Your AI workspace, redefined."));
    assert!(text.contains("/workflows"));
    assert!(text.contains("talking to  ∇ Del"));
    assert!(text.contains("v9.9.9"));
    let buffer = terminal.backend().buffer();
    let tiles = buffer.content().iter().filter(|c| c.bg == ratatui::style::Color::Rgb(0xf2, 0xf2, 0xf2)).count();
    assert!(tiles > 50, "the ∇ tiles are drawn: {tiles}");
}

#[test]
fn narrow_terminals_drop_the_logo_but_keep_the_text() {
    let mut app = app();
    let (lines, _) = render(&mut app, 46, 16);
    let text = screen(&lines);
    assert!(text.contains("N A B L A"));
    assert!(lines.iter().all(|l| l.chars().count() == 46));
}

#[test]
fn status_bar_and_composer_frame_the_screen() {
    let mut app = app();
    let (lines, _) = render(&mut app, 100, 30);
    let status = lines.last().unwrap();
    assert!(status.contains("∇ Del") && status.contains("● server") && status.contains("/ commands"), "{status}");
    let composer = &lines[lines.len() - 4];
    assert!(composer.contains("╭") && composer.contains("∇ Del"), "{composer}");
    assert!(lines[lines.len() - 3].contains("Ask anything"));
}

#[test]
fn a_conversation_replaces_the_welcome() {
    let mut app = app();
    let effects = app.handle_input("hello there");
    let turn = match effects.as_slice() {
        [crate::tui::app::Effect::StartAgentTurn { turn, .. }] => *turn,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::ThreadStarted { turn, target: "del".into(), res: json!({"threadId": "t1", "runId": "r1"}) });
    let view = json!({"thread": {"model": "luna"}, "runs": [{"runId": "r1", "status": "completed"}], "items": [
        {"position": 0, "type": "assistant_message", "status": "completed", "runId": "r1", "text": "# Plan\n- step one\n- step two"},
    ]});
    app.handle(Msg::TurnDone { turn, thread_id: "t1".into(), run_id: Some("r1".into()), view, seconds: 1.25 });
    let (lines, _) = render(&mut app, 80, 24);
    let text = screen(&lines);
    assert!(!text.contains("N A B L A"));
    assert!(text.contains("▎ hello there"));
    assert!(text.contains("∇ Del  luna"));
    assert!(text.contains("Plan") && text.contains("• step one"));
    assert!(text.contains("completed · 1.2s · luna"), "{text}");
    assert!(lines.last().unwrap().contains("◷ t1"));
}

#[test]
fn busy_turns_show_a_spinner_in_the_status_bar() {
    let mut app = app();
    app.handle_input("think");
    let (lines, _) = render(&mut app, 90, 20);
    let status = lines.last().unwrap();
    assert!(status.contains("thinking") && status.contains("esc to stop"), "{status}");
    assert!(screen(&lines).contains("working"));
}

#[test]
fn gate_and_run_cards_render_inside_boxes() {
    let mut app = app();
    let mut team = app.workflows[0].clone();
    team.workspace_policy = None;
    app.target = Some(team);
    let turn = match app.handle_input("ship it").as_slice() {
        [crate::tui::app::Effect::StartWorkflow { turn, .. }] => *turn,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::RunEvent { turn, run_id: "r".into(), event: json!({"event": "node_start", "node": "writer", "model": "m1"}) });
    app.handle(Msg::RunEvent {
        turn,
        run_id: "r".into(),
        event: json!({"event": "approval_required", "node": "gate", "edge": "writer->gate", "prompt": "Ship?"}),
    });
    let (lines, _) = render(&mut app, 90, 40);
    let text = screen(&lines);
    assert!(text.contains("⧉ Review"), "{text}");
    assert!(text.contains("writer") && text.contains("m1"));
    assert!(text.contains("⚠ gate is waiting for you  edge writer->gate"));
    assert!(text.contains("y approve · n reject"));
    assert!(text.contains("╭") && text.contains("╰"));
}

fn plan_card(plan: serde_json::Value) -> String {
    let mut app = app();
    let effects = app.handle_input("plan it");
    let turn = match effects.as_slice() {
        [crate::tui::app::Effect::StartAgentTurn { turn, .. }] => *turn,
        other => panic!("{other:?}"),
    };
    app.handle(Msg::ThreadStarted { turn, target: "del".into(), res: json!({"threadId": "t1", "runId": "r1"}) });
    app.handle(Msg::TurnDone {
        turn,
        thread_id: "t1".into(),
        run_id: Some("r1".into()),
        view: json!({"thread": {}, "runs": [{"runId": "r1", "status": "completed"}]}),
        seconds: 1.0,
    });
    app.handle(Msg::PlanFound { thread_id: "t1".into(), row: json!({"threadId": "t1", "revision": 1, "planHash": "h", "plan": plan}) });
    let (lines, _) = render(&mut app, 120, 40);
    screen(&lines)
}

#[test]
fn plan_cards_show_steps_and_how_to_answer() {
    let text = plan_card(json!({"title": "Research team", "goal": "Find sources", "kind": "team",
                      "steps": [{"id": "search", "agent_id": "claude", "model_id": "sonnet", "purpose": "find"}],
                      "budget": {"max_calls": 6, "max_parallel": 2}, "open_questions": ["Which topic?"]}));
    assert!(text.contains("∇ plan  Research team"), "{text}");
    assert!(text.contains("search") && text.contains("claude · sonnet"));
    assert!(text.contains("budget  6 calls · 2 parallel"));
    assert!(text.contains("? Which topic?"));
    assert!(text.contains("/approve builds it"));
}

#[test]
fn a_claude_code_agent_plan_says_what_chat_leaves_out_before_the_approval() {
    let text = plan_card(json!({"title": "PR reviewer", "kind": "agent", "steps": [{"id": "s1", "model_id": "claude-code"}]}));
    let leaves_out = "In Chat it runs without your user-level Claude Code settings, hooks, plugins and MCP servers.";
    let (card, answer) = text.split_once("/approve builds it").expect("an approvable plan");
    assert!(card.contains("Uses your CLI settings, except in Chat") && card.contains(leaves_out), "{card}{answer}");
    assert!(!plan_card(json!({"title": "x", "kind": "agent", "steps": [{"id": "s1", "model_id": "codex"}]})).contains("In Chat"));
}

#[test]
fn the_picker_and_help_draw_over_the_chat() {
    let mut app = app();
    app.handle(Msg::Workflows(app.workflows.clone()));
    let (lines, _) = render(&mut app, 100, 30);
    let text = screen(&lines);
    assert!(text.contains("Workflows") && text.contains("❯ ⧉ Review") && text.contains("type to filter"), "{text}");
    app.handle(Msg::Key(crossterm::event::KeyEvent::new(crossterm::event::KeyCode::Esc, crossterm::event::KeyModifiers::NONE)));
    app.handle_input("/help");
    let (lines, _) = render(&mut app, 110, 40);
    let text = screen(&lines);
    assert!(
        text.contains("one chat — a single agent, or a whole team") && text.contains("/workflows") && text.contains("ctrl+c"),
        "{text}"
    );
}

#[test]
fn the_command_popup_lists_matches_above_the_composer() {
    let mut app = app();
    for c in "/a".chars() {
        app.handle(Msg::Key(crossterm::event::KeyEvent::new(crossterm::event::KeyCode::Char(c), crossterm::event::KeyModifiers::NONE)));
    }
    let (lines, _) = render(&mut app, 100, 30);
    let text = screen(&lines);
    assert!(text.contains("❯ /agents"), "{text}");
    assert!(text.contains("/approve [note]"));
}

#[test]
fn scrolling_reveals_earlier_lines() {
    let mut app = app();
    for i in 0..40 {
        app.handle_input(&format!("/nope{i}"));
    }
    let (lines, _) = render(&mut app, 80, 20);
    assert!(screen(&lines).contains("/nope39"));
    app.scroll = 1000;
    let (lines, _) = render(&mut app, 80, 20);
    assert!(screen(&lines).contains("/nope0 "), "scroll is clamped to the top");
    assert!(app.scroll < 1000);
}
