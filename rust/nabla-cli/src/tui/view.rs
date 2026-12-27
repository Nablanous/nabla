//! 그리기 — 상태(`App`)를 한 화면으로. 모양은 D124(사용자가 준 CLI 화면): 거의 검은 바탕, 흰 제목, 하늘색 억양 하나, 푸른 회색 보조 글,
//! 선택은 `❯`. 위에서부터 대화 칸(빈 대화면 첫 화면), 명령 창, 입력칸, 상태줄 한 줄이다. 골라 보기 · 도움말은 그 위에 뜬다.

use std::time::Instant;

use ratatui::Frame;
use ratatui::layout::{Constraint, Layout, Position, Rect};
use ratatui::style::{Modifier, Style};
use ratatui::text::{Line, Span};
use ratatui::widgets::{Block, BorderType, Clear, Paragraph};
use serde_json::Value;

use super::app::{App, Body, Ink, Modal, NoteKind, Picker, RunCard, RunRow, Spans};
use super::commands::COMMANDS;
use super::logo::{self, LogoScene};
use super::model::{Kind, Tone, harness_lines, listed, plan_target};
use super::text::{bold, fg, markdown, plain, rgb, width_of, wrap};
use crate::pystr::{get, head, py_str, squash, truthy};
use crate::style::{ACCENT, BG, DIM, ERR, FAINT, INK, LINE2, MOTTO, MUTED, OK, TAGLINE, TEXT, WARN};

const SPINNER: [char; 10] = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'];
const TEXT_COLS: u16 = 44;
const TEXT_ROWS: u16 = 13;
const HIGHLIGHT: (u8, u8, u8) = (0x1b, 0x1b, 0x1f);

pub fn spinner(seconds: f64) -> char {
    SPINNER[((seconds * 10.0) as usize) % SPINNER.len()]
}

pub fn ink(i: Ink) -> Style {
    match i {
        Ink::Accent => fg(ACCENT),
        Ink::AccentBold => bold(ACCENT),
        Ink::Ok => fg(OK),
        Ink::Err => fg(ERR),
        Ink::Warn => fg(WARN),
        Ink::Muted => fg(MUTED),
        Ink::Dim => fg(DIM),
        Ink::Text => fg(TEXT),
        Ink::TextBold => bold(TEXT),
        Ink::White => bold(INK),
    }
}

fn tone(t: Tone) -> Style {
    ink(Ink::from(t))
}

fn styled(parts: &Spans) -> Vec<(String, Style)> {
    parts.iter().map(|(t, i)| (t.clone(), ink(*i))).collect()
}

fn line(parts: Vec<(String, Style)>) -> Line<'static> {
    Line::from(parts.into_iter().map(|(t, s)| Span::styled(t, s)).collect::<Vec<_>>())
}

fn indent(lines: Vec<Line<'static>>, n: usize) -> Vec<Line<'static>> {
    lines
        .into_iter()
        .map(|mut l| {
            l.spans.insert(0, Span::raw(" ".repeat(n)));
            l
        })
        .collect()
}

/// 테두리 상자 — 안쪽 줄들을 `width` 칸 상자에 담는다(둥근 모서리, 안쪽 여백 한 칸).
fn boxed(inner: Vec<Line<'static>>, width: usize, border: Style) -> Vec<Line<'static>> {
    let inner_w = width.saturating_sub(4);
    let mut out = vec![Line::from(Span::styled(format!("╭{}╮", "─".repeat(width.saturating_sub(2))), border))];
    for mut l in inner {
        let used: usize = l.spans.iter().map(|s| width_of(&s.content)).sum();
        let mut spans = vec![Span::styled("│ ", border)];
        spans.append(&mut l.spans);
        spans.push(Span::raw(" ".repeat(inner_w.saturating_sub(used))));
        spans.push(Span::styled(" │", border));
        out.push(Line::from(spans));
    }
    out.push(Line::from(Span::styled(format!("╰{}╯", "─".repeat(width.saturating_sub(2))), border)));
    out
}

fn assistant_lines(msg: &super::app::Assistant, width: usize, now: Instant) -> Vec<Line<'static>> {
    let mut out = Vec::new();
    let mut head_line = vec![(format!("{} ", msg.glyph), fg(ACCENT)), (msg.name.clone(), bold(INK))];
    if !msg.model.is_empty() {
        head_line.push((format!("  {}", msg.model), fg(MUTED)));
    }
    out.extend(wrap(&head_line, width, 2));
    let inner = width.saturating_sub(2);
    if !msg.done {
        let secs = now.duration_since(msg.started).as_secs_f64();
        let mut act = vec![(format!("{} ", spinner(secs)), fg(ACCENT)), (format!("{secs:.0}s"), fg(DIM))];
        if !msg.activity.is_empty() {
            act.push((format!("  {}", msg.activity), fg(DIM)));
        } else if !msg.streamed {
            act.push(("  working".into(), fg(DIM)));
        }
        out.extend(indent(wrap(&act, inner, 0), 2));
    } else if !msg.ok {
        let error = if msg.error.is_empty() { "failed" } else { &msg.error };
        out.extend(indent(plain(&format!("✗ {error}"), fg(ERR), inner), 2));
    }
    if !msg.text.is_empty() {
        out.extend(indent(markdown(&msg.text, inner), 2));
    }
    if msg.done && !msg.meta.is_empty() {
        out.extend(indent(plain(&msg.meta, fg(FAINT), inner), 2));
    }
    out
}

fn run_lines(card: &RunCard, width: usize, now: Instant) -> Vec<Line<'static>> {
    let inner = width.saturating_sub(4);
    let mut lines = Vec::new();
    let mut head_line = vec![("⧉ ".to_string(), fg(ACCENT)), (card.name.clone(), bold(INK))];
    if !card.detail.is_empty() {
        head_line.push((format!("  {}", card.detail), fg(MUTED)));
    }
    lines.extend(wrap(&head_line, inner, 2));
    let name_of = |r: &RunRow| match r {
        RunRow::Node { node, iter, .. } => format!("{node}{}", iter.map(|i| format!(" #{i}")).unwrap_or_default()),
        RunRow::Line { .. } => String::new(),
    };
    let name_w = card.rows.iter().filter(|r| matches!(r, RunRow::Node { .. })).map(|r| width_of(&name_of(r))).max().unwrap_or(0).min(24);
    let who_w = card
        .rows
        .iter()
        .filter_map(|r| match r {
            RunRow::Node { who, .. } => Some(width_of(who)),
            RunRow::Line { .. } => None,
        })
        .max()
        .unwrap_or(0)
        .min(28);
    for row in &card.rows {
        let parts: Vec<(String, Style)> = match row {
            RunRow::Line { glyph, text, tone: t, .. } => vec![(format!("{glyph} "), tone(*t)), (text.clone(), tone(*t))],
            RunRow::Node { open, t0, glyph, tone: t, who, tail, .. } => {
                let name = name_of(row);
                let mark =
                    if *open { format!("{} ", spinner(now.duration_since(card.started).as_secs_f64())) } else { format!("{glyph} ") };
                let mut parts = vec![
                    (mark, if *open { fg(ACCENT) } else { tone(*t) }),
                    (name.clone(), bold(TEXT)),
                    (" ".repeat((name_w + 2).saturating_sub(width_of(&name)).max(2)), Style::default()),
                    (who.clone(), fg(MUTED)),
                ];
                let tail = if *open { format!("{:.0}s", now.duration_since(*t0).as_secs_f64()) } else { tail.clone() };
                if !tail.is_empty() {
                    parts.push((" ".repeat((who_w + 2).saturating_sub(width_of(who)).max(2)), Style::default()));
                    parts.push((tail, if *t == Tone::Err { fg(ERR) } else { fg(DIM) }));
                }
                parts
            }
        };
        lines.extend(indent(wrap(&parts, inner.saturating_sub(2), 2), 2));
    }
    if !card.output.trim().is_empty() {
        lines.push(Line::from(""));
        lines.extend(markdown(&card.output, inner));
        lines.push(Line::from(""));
    } else {
        lines.push(Line::from(""));
    }
    if card.done {
        lines.extend(plain(&card.meta, if card.ok { fg(FAINT) } else { fg(ERR) }, inner));
    } else {
        let secs = now.duration_since(card.started).as_secs_f64();
        lines.extend(wrap(&[(format!("{} ", spinner(secs)), fg(ACCENT)), (format!("{secs:.0}s  running"), fg(DIM))], inner, 0));
    }
    boxed(lines, width, if card.done && !card.ok { fg(ERR) } else { fg(LINE2) })
}

fn preview_lines(text: &str, more: bool, style: Style, width: usize) -> Vec<Line<'static>> {
    let lines: Vec<&str> = text.lines().collect();
    let mut shown = lines.iter().take(14).copied().collect::<Vec<_>>().join("\n");
    if lines.len() > 14 || more {
        shown.push_str("\n…");
    }
    plain(&shown, style, width)
}

fn hint_yes_no(no_word: &str) -> Vec<(String, Style)> {
    vec![
        ("y".into(), bold(ACCENT)),
        (" approve · ".into(), fg(DIM)),
        ("n".into(), bold(ACCENT)),
        (format!(" {no_word} · "), fg(DIM)),
        ("/approve".into(), fg(ACCENT)),
        (" or ".into(), fg(DIM)),
        ("/reject".into(), fg(ACCENT)),
        (" with a note".into(), fg(DIM)),
    ]
}

fn gate_lines(card: &super::app::GateCard, width: usize) -> Vec<Line<'static>> {
    let inner = width.saturating_sub(4);
    let e = &card.event;
    let mut lines = Vec::new();
    let mut head_line = vec![("⚠ ".to_string(), fg(WARN)), (format!("{} is waiting for you", card.node), bold(INK))];
    if truthy(get(e, "edge")) {
        head_line.push((format!("  edge {}", py_str(get(e, "edge"))), fg(DIM)));
    }
    lines.extend(wrap(&head_line, inner, 2));
    let prompt = squash_keep_lines(get(e, "prompt"));
    if !prompt.is_empty() {
        lines.extend(plain(&prompt, fg(TEXT), inner));
    }
    let preview = squash_keep_lines(get(e, "context_preview"));
    if !preview.is_empty() {
        let more = get(e, "context_chars").as_u64().unwrap_or(0) as usize > preview.chars().count();
        lines.push(Line::from(""));
        lines.extend(preview_lines(&preview, more, fg(MUTED), inner));
    }
    lines.push(Line::from(""));
    match &card.status {
        Some(status) => lines.extend(plain(status, fg(DIM), inner)),
        None => lines.extend(wrap(&hint_yes_no("reject"), inner, 0)),
    }
    boxed(lines, width, if card.status.is_some() { fg(LINE2) } else { fg(WARN) })
}

fn squash_keep_lines(value: &Value) -> String {
    if value.is_null() { String::new() } else { py_str(value).trim().to_string() }
}

fn request_lines(card: &super::app::RequestCard, width: usize) -> Vec<Line<'static>> {
    let inner = width.saturating_sub(4);
    let r = &card.request;
    let title = [get(r, "title"), get(r, "kind")].into_iter().find(|v| truthy(v)).map(py_str).unwrap_or_else(|| "A request".to_string());
    let mut head_line = vec![("⚠ ".to_string(), fg(WARN)), (squash(&title), bold(INK))];
    if !card.who.is_empty() {
        head_line.push((format!("  {} is waiting for you", card.who), fg(DIM)));
    }
    let mut lines = wrap(&head_line, inner, 2);
    let detail = squash_keep_lines(get(r, "detail"));
    if !detail.is_empty() {
        lines.extend(preview_lines(&detail, false, fg(MUTED), inner));
    }
    lines.push(Line::from(""));
    match &card.status {
        Some(status) => lines.extend(plain(status, fg(DIM), inner)),
        None if card.answerable() => lines.extend(wrap(
            &[
                ("y".into(), bold(ACCENT)),
                (" approve · ".into(), fg(DIM)),
                ("n".into(), bold(ACCENT)),
                (" decline · ".into(), fg(DIM)),
                ("/reject".into(), fg(ACCENT)),
                (" with a note".into(), fg(DIM)),
            ],
            inner,
            0,
        )),
        None => lines.extend(plain("Answer it in the Chat tab of the web app (/web).", fg(DIM), inner)),
    }
    boxed(lines, width, if card.status.is_some() { fg(LINE2) } else { fg(WARN) })
}

fn plan_lines(card: &super::app::PlanCard, width: usize) -> Vec<Line<'static>> {
    let inner = width.saturating_sub(4);
    let plan = get(&card.row, "plan");
    let title = get(plan, "title");
    let mut lines =
        wrap(&[("∇ plan  ".into(), fg(ACCENT)), (if truthy(title) { py_str(title) } else { "plan".into() }, bold(INK))], inner, 2);
    let goal = squash_keep_lines(get(plan, "goal"));
    if !goal.is_empty() {
        lines.extend(plain(&goal, fg(MUTED), inner));
    }
    for line in harness_lines(plan) {
        lines.extend(plain(line, fg(DIM), inner));
    }
    let (update, id) = plan_target(plan);
    if update {
        lines.extend(wrap(
            &[
                ("updates ".into(), fg(WARN)),
                (id.unwrap_or_else(|| "?".into()), bold(INK)),
                (" — approving overwrites it; a copy is kept".into(), fg(MUTED)),
            ],
            inner,
            2,
        ));
    }
    let steps: Vec<&Value> = get(plan, "steps").as_array().map(|s| s.iter().filter(|x| x.is_object()).collect()).unwrap_or_default();
    if !steps.is_empty() {
        lines.push(Line::from(""));
        let id_w = steps.iter().map(|s| width_of(&py_str(get(s, "id")))).max().unwrap_or(0).min(20);
        for (i, step) in steps.iter().enumerate() {
            let sid = get(step, "id");
            let sid = if truthy(sid) { py_str(sid) } else { "?".into() };
            let model: Vec<String> =
                [get(step, "agent_id"), if truthy(get(step, "submodel")) { get(step, "submodel") } else { get(step, "model_id") }]
                    .into_iter()
                    .filter(|v| truthy(v))
                    .map(py_str)
                    .collect();
            let parts = vec![
                (format!("{}  ", i + 1), fg(DIM)),
                (format!("{sid}{}  ", " ".repeat(id_w.saturating_sub(width_of(&sid)))), bold(TEXT)),
                (format!("{}  ", model.join(" · ")), fg(ACCENT)),
                (squash(&squash_keep_lines(get(step, "purpose"))), fg(MUTED)),
            ];
            lines.extend(wrap(&parts, inner, 3));
        }
    }
    let budget = get(plan, "budget");
    if budget.as_object().is_some_and(|b| !b.is_empty()) {
        let value = |k: &str| if get(budget, k).is_null() { "?".to_string() } else { py_str(get(budget, k)) };
        lines.extend(plain(&format!("budget  {} calls · {} parallel", value("max_calls"), value("max_parallel")), fg(DIM), inner));
    }
    for q in listed(get(plan, "open_questions")) {
        lines.extend(plain(&format!("? {q}"), fg(WARN), inner));
    }
    let ask = squash_keep_lines(get(plan, "approval_question"));
    if !ask.is_empty() {
        lines.push(Line::from(""));
        lines.extend(plain(&ask, fg(TEXT), inner));
    }
    lines.push(Line::from(""));
    match &card.status {
        Some(status) => lines.extend(plain(status, fg(DIM), inner)),
        None if card.approvable => {
            let does = if update { " overwrites the saved one · " } else { " builds it · " };
            lines.extend(wrap(
                &[
                    ("y".into(), bold(ACCENT)),
                    (" or ".into(), fg(DIM)),
                    ("/approve".into(), fg(ACCENT)),
                    (does.into(), fg(DIM)),
                    ("/reject".into(), fg(ACCENT)),
                    (" sends it back · reply to change the plan".into(), fg(DIM)),
                ],
                inner,
                0,
            ));
        }
        None => lines.extend(plain("answer the open questions to continue", fg(DIM), inner)),
    }
    boxed(lines, width, if card.status.is_some() { fg(LINE2) } else { fg(ACCENT) })
}

/// 대화 칸의 줄 전부(맨 위부터).
pub fn log_lines(app: &App, width: usize, now: Instant) -> Vec<Line<'static>> {
    let mut out: Vec<Line<'static>> = Vec::new();
    for entry in app.visible() {
        out.push(Line::from(""));
        match &entry.body {
            Body::User { text, note } => {
                let bar = Span::styled("▎ ", fg(ACCENT));
                for mut l in plain(text, fg(TEXT), width.saturating_sub(2)) {
                    l.spans.insert(0, bar.clone());
                    out.push(l);
                }
                if !note.is_empty() {
                    for mut l in plain(note, fg(DIM), width.saturating_sub(2)) {
                        l.spans.insert(0, bar.clone());
                        out.push(l);
                    }
                }
            }
            Body::Assistant(msg) => out.extend(indent(assistant_lines(msg, width.saturating_sub(2), now), 2)),
            Body::Note { kind, spans } => {
                let base = match kind {
                    NoteKind::Info => fg(DIM),
                    NoteKind::Err => fg(ERR),
                    NoteKind::Warn => fg(WARN),
                };
                let parts: Vec<(String, Style)> = styled(spans).into_iter().map(|(t, s)| (t, base.patch(s))).collect();
                out.extend(indent(wrap(&parts, width.saturating_sub(4), 0), 2));
            }
            Body::Run(card) => out.extend(run_lines(card, width, now)),
            Body::Gate(card) => out.extend(gate_lines(card, width)),
            Body::Request(card) => out.extend(request_lines(card, width)),
            Body::Plan(card) => out.extend(plan_lines(card, width)),
        }
    }
    out
}

fn tips() -> Vec<Line<'static>> {
    [
        ("/workflows", "run a team from Agent Teams"),
        ("/agents", "talk to one agent"),
        ("/folder", "pick the git repo to work in"),
        ("/help", "commands and keys"),
    ]
    .iter()
    .map(|(name, what)| line(vec![(format!("{name:<12}"), fg(ACCENT)), ((*what).to_string(), fg(MUTED))]))
    .collect()
}

fn welcome_text(app: &App) -> Vec<Line<'static>> {
    let mut lines = vec![Line::from(Span::styled("N A B L A", bold(INK))), Line::from(Span::styled(TAGLINE, fg(ACCENT))), Line::from("")];
    lines.extend(tips());
    lines.push(Line::from(""));
    lines.extend(wrap(&styled(&app.target_line()), TEXT_COLS as usize, 2));
    lines.push(Line::from(""));
    lines.push(Line::from(Span::styled(format!("v{}", app.version), fg(DIM))).right_aligned());
    lines.push(Line::from(Span::styled(MOTTO, fg(DIM))).right_aligned());
    lines
}

fn draw_welcome(frame: &mut Frame, area: Rect, app: &App, now: Instant) {
    let avail_rows = area.height.saturating_sub(2);
    let t = now.duration_since(app.started).as_secs_f64();
    let intro = if app.intro_skipped || !app.motion { 1.0 } else { (t / logo::INTRO_SECONDS).min(1.0) };
    let at = if app.motion { t } else { logo::STILL_T };
    let wide = LogoScene::fit(area.width.saturating_sub(6 + 4 + TEXT_COLS) as usize, avail_rows.min(20) as usize);
    let text = welcome_text(app);
    let text_h = text.len() as u16;
    if let Some(scene) = wide {
        let (cols, rows) = (scene.cols as u16, scene.rows as u16);
        let block_w = cols + 4 + TEXT_COLS;
        let block_h = rows.max(text_h);
        let x = area.x + area.width.saturating_sub(block_w) / 2;
        let y = area.y + area.height.saturating_sub(block_h) / 2;
        frame.render_widget(Paragraph::new(scene.frame(at, intro)), Rect::new(x, y + (block_h - rows) / 2, cols, rows));
        let text_area = Rect::new(x + cols + 4, y + (block_h.saturating_sub(text_h)) / 2, TEXT_COLS, text_h.min(area.height));
        frame.render_widget(Paragraph::new(text), text_area);
        return;
    }
    let stacked = LogoScene::fit(area.width.saturating_sub(6) as usize, avail_rows.saturating_sub(TEXT_ROWS + 1).min(14) as usize);
    let logo_h = stacked.as_ref().map_or(0, |s| s.rows as u16 + 1);
    let block_h = logo_h + text_h;
    let y = area.y + area.height.saturating_sub(block_h) / 2;
    if let Some(scene) = stacked {
        let x = area.x + area.width.saturating_sub(scene.cols as u16) / 2;
        frame.render_widget(Paragraph::new(scene.frame(at, intro)), Rect::new(x, y, scene.cols as u16, scene.rows as u16));
    }
    let w = TEXT_COLS.min(area.width);
    let x = area.x + area.width.saturating_sub(w) / 2;
    let h = text_h.min(area.height.saturating_sub(logo_h));
    frame.render_widget(Paragraph::new(text), Rect::new(x, y + logo_h, w, h));
}

fn status_spans(app: &App, now: Instant, width: usize) -> Line<'static> {
    let mut left: Vec<(String, Style)> = Vec::new();
    match &app.target {
        Some(t) => {
            left.push((format!("{} ", t.glyph()), fg(ACCENT)));
            left.push((t.name.clone(), bold(TEXT)));
            let tail = if t.kind == Kind::Workflow { t.detail.clone() } else { app.model_label() };
            if !tail.is_empty() {
                left.push((format!(" · {tail}"), fg(MUTED)));
            }
        }
        None => left.push(("no target".into(), fg(DIM))),
    }
    if let Some(folder) = &app.folder {
        let name = folder.replace('\\', "/").trim_end_matches('/').rsplit('/').next().unwrap_or(folder).to_string();
        left.push((format!("   ⌂ {}", if name.is_empty() { folder.clone() } else { name }), fg(DIM)));
    }
    if let Some(thread) = &app.thread {
        left.push((format!("   ◷ {}", head(&thread.id, 13)), fg(FAINT)));
    }
    match app.online {
        None => left.push(("   ○ connecting".into(), fg(FAINT))),
        Some(true) => left.push(("   ● server".into(), fg(OK))),
        Some(false) => left.push(("   ● offline".into(), fg(ERR))),
    }
    if app.online == Some(true) && app.engine == Some(false) {
        left.push(("   ○ chat engine off".into(), fg(WARN)));
    }
    let right: Vec<(String, Style)> = match &app.busy {
        Some(busy) => {
            let secs = now.duration_since(busy.since).as_secs_f64();
            let text = if busy.stop.requested() {
                format!("{} stopping…", spinner(secs))
            } else {
                let label =
                    if !app.pending_gates.is_empty() || !app.waiting_requests().is_empty() { "waiting for you" } else { busy.label };
                format!("{} {label} {secs:.0}s · esc to stop", spinner(secs))
            };
            vec![(text, fg(ACCENT))]
        }
        None => vec![
            ("/ ".into(), fg(ACCENT)),
            ("commands  ".into(), fg(DIM)),
            ("? ".into(), fg(ACCENT)),
            ("help  ".into(), fg(DIM)),
            ("esc ".into(), fg(ACCENT)),
            ("stop".into(), fg(DIM)),
        ],
    };
    let used: usize = left.iter().chain(&right).map(|(t, _)| width_of(t)).sum();
    let gap = width.saturating_sub(4 + used).max(2);
    let mut parts = vec![("  ".to_string(), Style::default())];
    parts.extend(left);
    parts.push((" ".repeat(gap), Style::default()));
    parts.extend(right);
    line(parts)
}

fn popup_lines(app: &App) -> Vec<Line<'static>> {
    app.popup
        .names
        .iter()
        .enumerate()
        .filter_map(|(i, name)| COMMANDS.iter().find(|c| c.name == *name).map(|c| (i, c)))
        .map(|(i, c)| {
            let on = i == app.popup.index;
            let mut parts = vec![(if on { "❯ " } else { "  " }.to_string(), bold(ACCENT)), (format!("/{}", c.name), bold(ACCENT))];
            if !c.args.is_empty() {
                parts.push((format!(" {}", c.args), fg(DIM)));
            }
            let used: usize = parts.iter().skip(1).map(|(t, _)| width_of(t)).sum();
            parts.push((" ".repeat(18usize.saturating_sub(used).max(1)), Style::default()));
            parts.push((c.help.to_string(), fg(MUTED)));
            if !c.aliases.is_empty() {
                parts.push((format!("  {}", c.aliases.iter().map(|a| format!("/{a}")).collect::<Vec<_>>().join(" ")), fg(FAINT)));
            }
            let mut l = line(parts);
            if on {
                l = l.style(Style::default().bg(rgb(HIGHLIGHT)));
            }
            l
        })
        .collect()
}

fn centered(area: Rect, width: u16, height: u16) -> Rect {
    let w = width.min(area.width.saturating_sub(2));
    let h = height.min(area.height.saturating_sub(2));
    Rect::new(area.x + (area.width - w) / 2, area.y + (area.height - h) / 2, w, h)
}

fn pick_row(item: &super::app::PickItem, on: bool) -> Line<'static> {
    let name_style = if item.disabled { fg(FAINT) } else { bold(TEXT) };
    let mut parts = vec![(if on { "❯ " } else { "  " }.to_string(), bold(ACCENT))];
    if !item.glyph.is_empty() {
        parts.push((format!("{} ", item.glyph), fg(ACCENT)));
    }
    parts.push((item.name.clone(), name_style));
    let used: usize = parts.iter().skip(1).map(|(t, _)| width_of(t)).sum();
    parts.push((" ".repeat(30usize.saturating_sub(used).max(2)), Style::default()));
    parts.push((item.detail.clone(), fg(MUTED)));
    if !item.tail.is_empty() {
        parts.push((format!("   {}", item.tail), ink(item.tail_ink)));
    }
    let l = line(parts);
    if on { l.style(Style::default().bg(rgb(HIGHLIGHT))) } else { l }
}

fn draw_picker(frame: &mut Frame, area: Rect, picker: &Picker) {
    let shown = picker.shown();
    let list_h = shown.len().clamp(1, 22) as u16;
    let width = 92.min(area.width * 96 / 100);
    let hint_lines = if picker.hint.is_empty() { 0 } else { plain(&picker.hint, fg(DIM), width.saturating_sub(6) as usize).len() as u16 };
    // 테두리 둘 + 안쪽 여백 둘 + 제목 · (안내) · 빈 줄 · 거르는 줄 · 빈 줄 + 목록
    let height = 4 + 1 + hint_lines + 3 + list_h;
    let rect = centered(area, width, height.min(area.height * 86 / 100));
    frame.render_widget(Clear, rect);
    let block = Block::bordered().border_type(BorderType::Rounded).border_style(fg(LINE2)).style(Style::default().bg(rgb(BG)));
    let inner = block.inner(rect);
    frame.render_widget(block, rect);
    let inner = Rect::new(inner.x + 2, inner.y + 1, inner.width.saturating_sub(4), inner.height.saturating_sub(2));
    let mut lines = vec![Line::from(Span::styled(picker.title.clone(), bold(INK)))];
    if !picker.hint.is_empty() {
        lines.extend(plain(&picker.hint, fg(DIM), inner.width as usize));
    }
    lines.push(Line::from(""));
    lines.push(if picker.query.is_empty() {
        line(vec![("› ".into(), fg(ACCENT)), ("type to filter".into(), fg(FAINT))])
    } else {
        line(vec![("› ".into(), fg(ACCENT)), (picker.query.clone(), fg(TEXT))])
    });
    lines.push(Line::from(""));
    let head_h = lines.len();
    let room = (inner.height as usize).saturating_sub(head_h).max(1);
    if shown.is_empty() {
        lines.push(Line::from(Span::styled("nothing here yet", fg(DIM))));
    } else {
        let start = picker.highlighted.saturating_sub(room.saturating_sub(1));
        for (row, index) in shown.iter().enumerate().skip(start).take(room) {
            lines.push(pick_row(&picker.items[*index], row == picker.highlighted));
        }
    }
    frame.render_widget(Paragraph::new(lines), inner);
}

/// 도움말의 줄들 — 명령 표 · 키 · 기본 대상의 한 마디.
pub fn help_lines() -> Vec<Line<'static>> {
    let mut lines = vec![
        line(vec![("N A B L A   ".into(), bold(INK)), ("one chat — a single agent, or a whole team".into(), fg(ACCENT))]),
        Line::from(""),
    ];
    for c in COMMANDS {
        let name = format!("/{}{}", c.name, if c.args.is_empty() { String::new() } else { format!(" {}", c.args) });
        let mut parts = vec![(format!("{name:<18}"), bold(ACCENT)), (c.help.to_string(), fg(TEXT))];
        if !c.aliases.is_empty() {
            parts.push((format!("   {}", c.aliases.iter().map(|a| format!("/{a}")).collect::<Vec<_>>().join(" ")), fg(FAINT)));
        }
        lines.push(line(parts));
    }
    lines.push(Line::from(""));
    for (key, what) in [
        ("enter", "send"),
        ("shift+enter", "new line (also alt+enter · ctrl+j)"),
        ("↑ ↓", "earlier prompts (when the box is empty)"),
        ("/", "commands — tab or enter completes"),
        ("esc", "close a list · stop the running turn"),
        ("ctrl+c", "stop the running turn · twice to quit"),
        ("ctrl+n", "new conversation"),
        ("ctrl+l", "clear the screen"),
        ("pgup pgdn", "scroll"),
    ] {
        lines.push(line(vec![(format!("{key:<18}"), fg(ACCENT)), (what.to_string(), fg(MUTED))]));
    }
    lines.push(Line::from(""));
    lines.push(line(vec![
        (format!("{:<18}", "default"), fg(DIM)),
        ("without /workflows you talk to one agent; after /workflows every prompt runs that team".into(), fg(MUTED)),
    ]));
    lines
}

fn draw_help(frame: &mut Frame, area: Rect, scroll: u16) {
    let lines = help_lines();
    let rect = centered(area, 96.min(area.width * 96 / 100), (lines.len() as u16 + 4).min(area.height * 9 / 10));
    frame.render_widget(Clear, rect);
    let block = Block::bordered().border_type(BorderType::Rounded).border_style(fg(LINE2)).style(Style::default().bg(rgb(BG)));
    let inner = block.inner(rect);
    frame.render_widget(block, rect);
    let inner = Rect::new(inner.x + 2, inner.y + 1, inner.width.saturating_sub(4), inner.height.saturating_sub(2));
    let max = (lines.len() as u16).saturating_sub(inner.height);
    frame.render_widget(Paragraph::new(lines).scroll((scroll.min(max), 0)), inner);
}

/// 한 화면을 그린다 — 대화 칸의 높이(쪽 넘김의 폭)와 스크롤 상한을 `App` 에 적는다.
pub fn draw(frame: &mut Frame, app: &mut App, now: Instant) {
    let area = frame.area();
    frame.render_widget(Block::default().style(Style::default().bg(rgb(BG))), area);
    let composer_inner = area.width.saturating_sub(6).max(1) as usize;
    let (composer_rows, cursor) = app.composer.layout(composer_inner);
    let composer_h = composer_rows.len().clamp(1, 8) as u16 + 2;
    let popup_h = if app.popup_active() && app.modal.is_none() { app.popup.names.len().min(10) as u16 + 2 } else { 0 };
    let [log_area, popup_area, composer_area, status_area] =
        Layout::vertical([Constraint::Min(1), Constraint::Length(popup_h), Constraint::Length(composer_h), Constraint::Length(1)])
            .areas(area);
    let log_inner = Rect::new(log_area.x + 2, log_area.y, log_area.width.saturating_sub(4), log_area.height.saturating_sub(1));
    if app.welcome() {
        draw_welcome(frame, log_inner, app, now);
    } else {
        let lines = log_lines(app, log_inner.width as usize, now);
        let height = log_inner.height as usize;
        let max_scroll = lines.len().saturating_sub(height);
        app.scroll = app.scroll.min(max_scroll);
        let end = lines.len() - app.scroll;
        let start = end.saturating_sub(height);
        frame.render_widget(Paragraph::new(lines[start..end].to_vec()), log_inner);
    }
    app.page = log_inner.height as usize;
    if popup_h > 0 {
        let rect = Rect::new(popup_area.x + 2, popup_area.y, popup_area.width.saturating_sub(4), popup_area.height);
        let block = Block::bordered().border_type(BorderType::Rounded).border_style(fg(LINE2));
        frame.render_widget(Paragraph::new(popup_lines(app)).block(block), rect);
    }
    let composer_rect = Rect::new(composer_area.x + 2, composer_area.y, composer_area.width.saturating_sub(4), composer_area.height);
    let mut block = Block::bordered().border_type(BorderType::Rounded).border_style(fg(ACCENT).add_modifier(Modifier::DIM));
    if let Some(t) = &app.target {
        block = block.title(Line::from(Span::styled(format!(" {} {} ", t.glyph(), t.name), bold(ACCENT))));
        let subtitle = if t.kind == Kind::Workflow {
            "every prompt runs this team".to_string()
        } else {
            app.thread.as_ref().filter(|th| th.agent == t.id).map(|th| head(&th.title, 60).to_string()).unwrap_or_default()
        };
        if !subtitle.is_empty() {
            block = block.title_bottom(Line::from(Span::styled(format!(" {subtitle} "), fg(FAINT))).right_aligned());
        }
    }
    let inner = block.inner(composer_rect);
    frame.render_widget(block, composer_rect);
    let text_area = Rect::new(inner.x + 1, inner.y, inner.width.saturating_sub(2), inner.height);
    let visible_rows = text_area.height as usize;
    let first = cursor.0.saturating_sub(visible_rows.saturating_sub(1));
    if app.composer.is_empty() {
        let placeholder = "Ask anything  ·  / for commands  ·  shift+enter new line";
        frame.render_widget(Paragraph::new(Line::from(Span::styled(placeholder, fg(FAINT)))), text_area);
    } else {
        let rows: Vec<Line<'static>> =
            composer_rows.iter().skip(first).take(visible_rows).map(|r| Line::from(Span::styled(r.clone(), fg(TEXT)))).collect();
        frame.render_widget(Paragraph::new(rows), text_area);
    }
    if app.modal.is_none() {
        let x = text_area.x + (cursor.1 as u16).min(text_area.width.saturating_sub(1));
        let y = text_area.y + (cursor.0 - first) as u16;
        frame.set_cursor_position(Position::new(x, y));
    }
    frame.render_widget(Paragraph::new(status_spans(app, now, status_area.width as usize)), status_area);
    match &app.modal {
        Some(Modal::Picker(picker)) => draw_picker(frame, area, picker),
        Some(Modal::Help { scroll }) => draw_help(frame, area, *scroll),
        None => {}
    }
}

/// 박자마다 다시 그릴 것이 있는가 — 움직이는 첫 화면이거나 도는 차례가 있다.
pub fn animating(app: &App) -> bool {
    app.busy.is_some() || (app.motion && app.welcome() && app.modal.is_none())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spinner_cycles() {
        assert_eq!(spinner(0.0), '⠋');
        assert_eq!(spinner(0.95), '⠏');
        assert_eq!(spinner(1.0), '⠋');
    }

    #[test]
    fn boxed_pads_to_width() {
        let lines = boxed(vec![Line::from("hi")], 10, Style::default());
        let text: Vec<String> = lines.iter().map(super::super::text::line_text).collect();
        assert_eq!(text, vec!["╭────────╮", "│ hi     │", "╰────────╯"]);
    }

    #[test]
    fn help_lists_every_command() {
        let text: Vec<String> = help_lines().iter().map(super::super::text::line_text).collect();
        for c in COMMANDS {
            assert!(text.iter().any(|l| l.starts_with(&format!("/{}", c.name))), "{}", c.name);
        }
    }
}

#[cfg(test)]
#[path = "view_tests.rs"]
mod render_tests;
