//! `nabla run` · `nabla resume` 의 stderr 줄과 종료 코드 — **동결된 공개 계약**(AGENTS.md 불변식 6).
//!
//! 레포 밖 소비자(rocket-designer 의 `nabla_bridge.py`)가 아래 정규식으로 줄을 판다. 글자를 바꾸면 그쪽을 같은 작업에서 고친다.
//!
//! - `^▸\s+(\S+)\s+(?:시작|start)\b`
//! - `^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)`
//! - `^↺\s+(?:루프\s+|loop\s+)?(\S+)`
//!
//! 모양은 파이썬 `backend/cli.py` 의 `_print_event` · `_print_progress` · `_unresolved_lines` · `_execute` 요약과 한 줄씩 같다.
//! 여기는 순수 함수만 있다 — 이벤트 하나를 줄로 바꾸고, 끝난 run 하나를 요약 줄과 종료 코드로 바꾼다.

use serde_json::Value;

use crate::exit::Exit;
use crate::pystr::{get, head, join_lines, py_str, squash, truthy};

pub const VERIFICATION_FAILED: &str = "verification_failed";
/// 첫 Ctrl-C 의 안내 — 파이썬 판과 같은 글
pub const STOP_LINE: &str = "⏹ Stop requested — halting after the in-flight model call (press again = force quit)";
/// 사람 게이트에 닿았을 때의 안내 — `{node}` 자리에 노드 이름이 든다
pub const GATE_LINE: &str =
    "⚠ {node} awaiting input — nabla run stops at human gates; run the team in the chat (nabla) or the Nabla web app to answer it";

/// 비대화형 진행 표시의 수준 — 환경변수 `NABLA_PROGRESS` 로만 바꾼다(D533).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProgressLevel {
    /// 아무것도 안 낸다
    Off,
    /// 파일을 바꾸는 도구만(기본) — stderr 를 파는 소비처가 초당 수십 줄에 익사하지 않게
    Write,
    /// 생각 · 도구 · 상태까지 전부 — 사람이 **명시할 때만**
    Full,
}

impl ProgressLevel {
    pub fn from_env_value(raw: Option<&str>) -> Self {
        match raw.map(|v| v.trim().to_ascii_lowercase()).as_deref() {
            Some("off") => ProgressLevel::Off,
            Some("full") => ProgressLevel::Full,
            _ => ProgressLevel::Write,
        }
    }

    pub fn from_env() -> Self {
        Self::from_env_value(std::env::var("NABLA_PROGRESS").ok().as_deref())
    }

    fn allows(self, kind: &str) -> bool {
        match self {
            ProgressLevel::Off => false,
            ProgressLevel::Write => kind == "write",
            ProgressLevel::Full => matches!(kind, "write" | "tool" | "think" | "say" | "status" | "result"),
        }
    }
}

fn mark(kind: &str) -> &'static str {
    match kind {
        "write" => "✎",
        "think" => "…",
        "say" => "›",
        _ => "·",
    }
}

/// 줄 안에 싣는 남의 글 — 파이썬 `splitlines` 가 끊는 자리(`\n` · `\r` · ` ` · `\x85` …)는 빈칸 하나로 잇고, 남은 제어 문자도
/// 빈칸으로 바꾼다. 도구 이름 · 대상 · 오류 글이 줄을 갈라 `✓ <노드> ok` 로 시작하는 가짜 줄을 만들지 못하게 한다(D533).
fn one_line(text: &str) -> String {
    join_lines(text).chars().map(|c| if c.is_control() { ' ' } else { c }).collect()
}

/// 진행 조각(`node_output`) 하나 → 한 줄(없으면 None). 한 조각은 언제나 한 줄이다(D533) — 여러 줄 글이 줄 머리에서 `✓ <노드> ok`
/// 처럼 읽혀 불변식 6 의 정규식이 가짜 노드 끝을 잡지 않게, 모든 줄은 두 칸 들여 쓴다.
pub fn progress_line(ev: &Value, level: ProgressLevel) -> Option<String> {
    let kind = match get(ev, "kind") {
        Value::Null => String::new(),
        other => py_str(other),
    };
    if get(ev, "block_done") == &Value::Bool(true) && !truthy(get(ev, "text")) {
        return None;
    }
    if !level.allows(&kind) {
        return None;
    }
    match kind.as_str() {
        "write" | "tool" => {
            let target = one_line(&py_str(get(ev, "target")));
            Some(format!("  {} {} {}", mark(&kind), one_line(&py_str(get(ev, "tool"))), target))
        }
        "result" => {
            if get(ev, "ok") != &Value::Bool(false) {
                return None;
            }
            let text = get(ev, "text");
            let text = if truthy(text) { py_str(text) } else { "tool error".to_string() };
            Some(format!("  {} failed: {}", mark(&kind), one_line(&squash(&text))))
        }
        _ => Some(format!("  {} {}", mark(&kind), one_line(&squash(&py_str(get(ev, "text")))))),
    }
}

/// stderr 줄에 싣는 값 하나 — `str(value)` 를 한 줄로(`one_line`). 줄을 만드는 곳은 모두 이것(또는 `s`)으로 값을 싣는다.
fn t(value: &Value) -> String {
    one_line(&py_str(value))
}

fn s(ev: &Value, key: &str) -> String {
    t(get(ev, key))
}

/// `(value or "").strip()` — 파이썬의 `strip()` 은 양끝 빈칸을 걷는다.
fn text_or_empty(value: &Value) -> String {
    if truthy(value) { py_str(value).trim().to_string() } else { String::new() }
}

fn join_names(value: &Value) -> String {
    match value {
        Value::Array(items) => items.iter().map(t).collect::<Vec<_>>().join(", "),
        _ => String::new(),
    }
}

/// 실행 이벤트 하나(`{"event": 종류, …}`) → stderr 줄들. 계약 밖의 이벤트(상태 전이 · 인계 · 출력 조각)는 빈 목록이다.
pub fn event_lines(ev: &Value) -> Vec<String> {
    let kind = s(ev, "event");
    match kind.as_str() {
        "node_start" => vec![format!("▸ {} start · {} (it{})", s(ev, "node"), s(ev, "model"), s(ev, "iteration"))],
        "node_end" => {
            let ok = get(ev, "status") == &Value::String("ok".into());
            let mark = if ok { "✓" } else { "✗" };
            let err = one_line(&text_or_empty(get(ev, "error")));
            let mut tail = if !ok && !err.is_empty() { format!(" — {}", head(&err, 200)) } else { String::new() };
            if tail.is_empty() && get(ev, "decision") == &Value::String("rejected".into()) {
                // 사람의 거절은 결정이라 status 는 ok 다(D121) — 결정은 꼬리로만 싣는다. 정규식은 status 뒤 빈칸까지만 본다
                let preview = get(ev, "output_preview");
                let preview = if truthy(preview) { py_str(preview) } else { "rejected".to_string() };
                tail = format!(" — {}", head(&one_line(preview.trim()), 200));
            }
            vec![format!("{mark} {} {}{tail}", s(ev, "node"), s(ev, "status"))]
        }
        "loop" => vec![format!("↺ loop {} #{} ({})", s(ev, "edge"), s(ev, "iteration"), s(ev, "kind"))],
        "spawn" => vec![format!("⑃ {} → {} ×{} spawned", s(ev, "source"), s(ev, "template"), s(ev, "instances"))],
        "node_chat" => {
            let mut out = vec![format!("↳ {} chat · {}", s(ev, "node"), s(ev, "mode"))];
            if let Value::Array(warnings) = get(ev, "warnings") {
                for w in warnings {
                    out.push(format!("⚠ {} chat — {}", s(ev, "node"), t(w)));
                }
            }
            out
        }
        "branch" => {
            let taken = join_names(get(ev, "taken"));
            let taken = if taken.is_empty() { "none".to_string() } else { taken };
            let pruned = join_names(get(ev, "pruned"));
            let tail = if pruned.is_empty() { String::new() } else { format!(" (pruned: {pruned})") };
            vec![format!("⋔ {} branch → {taken}{tail}", s(ev, "node"))]
        }
        "model_fallback" => {
            let extra = if truthy(get(ev, "session_reset")) { " · session reset" } else { "" };
            vec![format!("⇄ {} model fallback {} → {} ({}){extra}", s(ev, "node"), s(ev, "from"), s(ev, "to"), s(ev, "reason"))]
        }
        "loop_exhausted" => vec![format!(
            "⚠ {} verification not passed — rework {}/{} exhausted, condition unresolved",
            s(ev, "edge"),
            s(ev, "iterations"),
            s(ev, "max_iterations")
        )],
        "loop_stalled" => vec![format!(
            "⚠ {} no progress — iteration {} repeated iteration {}, ending unresolved",
            s(ev, "edge"),
            s(ev, "iterations"),
            s(ev, "repeated_iteration")
        )],
        "session_downgrade" | "loop_skipped" | "budget_abort" | "run_error" => {
            let fields = match ev {
                Value::Object(map) => map
                    .iter()
                    .filter(|(k, _)| k.as_str() != "ts" && k.as_str() != "event")
                    .map(|(k, v)| format!("{}={}", one_line(k), t(v)))
                    .collect::<Vec<_>>()
                    .join(", "),
                _ => String::new(),
            };
            vec![format!("⚠ {kind}: {fields}")]
        }
        "network_notice" => {
            let verb = if truthy(get(ev, "requested")) { "allowed" } else { "denied" };
            vec![format!("⚠ {} network {verb} — {}", s(ev, "node"), s(ev, "note"))]
        }
        "permission_notice" => vec![format!("⚠ {} read-only — {}", s(ev, "node"), s(ev, "note"))],
        "permission_required" => vec![format!("⚠ {} awaiting input — approve this action in the Nabla web app", s(ev, "node"))],
        // 사람 노드 · 승인 게이트(D108 · D109). `nabla run` 은 답할 수 없어 여기서 멈춘다(파이썬 CLI 의 human_policy="stop" 과 같은 결말,
        // 뒤에 `— stopped` 요약이 온다). 동결된 노드 진행 줄과 별개인 안내다
        "approval_required" => vec![GATE_LINE.replace("{node}", &s(ev, "node"))],
        "artifact" => vec![format!("📎 {} artifact {} {}", s(ev, "node"), s(ev, "kind"), s(ev, "path"))],
        _ => Vec::new(),
    }
}

/// `outcome.unresolved` 의 목록(없으면 빈 것).
fn unresolved(run: &Value) -> &[Value] {
    match get(get(run, "outcome"), "unresolved") {
        Value::Array(items) => items.as_slice(),
        _ => &[],
    }
}

/// 검증 미통과로 끝난 루프 · 게이트 · 분기 · 감독자 루프의 경고 줄들 — 파이썬 `_unresolved_lines` 와 같다.
pub fn unresolved_lines(run: &Value) -> Vec<String> {
    let mut out = Vec::new();
    for u in unresolved(run) {
        let items = get(u, "failed_items");
        let tail = match items {
            Value::Array(list) if !list.is_empty() => {
                format!(" · {}", list.iter().take(3).map(t).collect::<Vec<_>>().join(" / "))
            }
            Value::String(text) if !text.trim().is_empty() => format!(" · {}", one_line(text)),
            _ => {
                let gap = text_or_empty(get(u, "gap"));
                if gap.is_empty() { String::new() } else { format!(" · {}", head(&t(get(u, "gap")), 160)) }
            }
        };
        match get(u, "kind").as_str() {
            Some("gate") => {
                out.push(format!(
                    "⚠ Handoff rejected — '{}' was not run: the reworked handoff from '{}' did not pass re-verification{tail}",
                    s(u, "target"),
                    s(u, "checker")
                ));
                continue;
            }
            Some("branch") => {
                out.push(format!("⚠ Branch not taken — '{}' verdict could not be read{tail}", s(u, "checker")));
                continue;
            }
            Some("dispatch") => {
                out.push(format!(
                    "⚠ Dispatch not finished — '{}' was still picking workers after {} round(s){tail}",
                    s(u, "checker"),
                    s(u, "iterations")
                ));
                continue;
            }
            _ => {}
        }
        let cap = get(u, "max_iterations");
        let rounds = if cap.is_null() { s(u, "iterations") } else { format!("{}/{}", s(u, "iterations"), t(cap)) };
        let verdict = get(u, "last_verdict");
        let verdict = if truthy(verdict) { t(verdict) } else { "?".to_string() };
        out.push(format!(
            "⚠ Verification not passed — '{}' verdict unresolved after {rounds} rework rounds (last verdict={verdict}){tail}",
            s(u, "checker")
        ));
    }
    out
}

/// 검증 미통과(D410)인 미해결 항목인가 — 판정 조건이 있는 루프, 재검증을 못 넘은 게이트, 판정을 못 읽어 닫힌 분기.
fn is_verification_failure(entry: &Value) -> bool {
    match get(entry, "kind") {
        Value::String(kind) => kind == "gate" || kind == "branch",
        Value::Null => !get(entry, "condition").is_null(),
        _ => false,
    }
}

/// 미해결 항목의 실패 항목들 — 목록이면 글로 바꿔 빈 것을 걷고, 글 하나면 그것 하나.
fn failed_items_of(entry: &Value) -> Vec<String> {
    match get(entry, "failed_items") {
        Value::Array(items) => items
            .iter()
            .map(|x| match x {
                Value::String(text) => text.trim().to_string(),
                other => other.to_string().trim().to_string(),
            })
            .filter(|t| !t.is_empty())
            .collect(),
        Value::String(text) if !text.trim().is_empty() => vec![text.trim().to_string()],
        _ => Vec::new(),
    }
}

/// 요약 줄에 다는 실패 항목 수 — 검증 항목만, 같은 항목은 한 번(판정자가 둘이면 같은 지적이 겹친다).
pub fn failed_item_count(run: &Value) -> usize {
    let mut seen: Vec<String> = Vec::new();
    for entry in unresolved(run).iter().filter(|u| u.is_object() && is_verification_failure(u)) {
        for item in failed_items_of(entry) {
            if !seen.contains(&item) {
                seen.push(item);
            }
        }
    }
    seen.len()
}

/// 주입이 잘린 엣지 줄(앞 셋만).
pub fn truncated_lines(run: &Value) -> Vec<String> {
    let Value::Array(items) = get(get(run, "outcome"), "truncated") else {
        return Vec::new();
    };
    items
        .iter()
        .take(3)
        .map(|t| {
            format!(
                "… Injection truncated — {} ({} chars → {} chars). Review/assembly may have seen only the head (raise the edge's transfer.cap)",
                s(t, "edge"),
                s(t, "original_chars"),
                s(t, "cap")
            )
        })
        .collect()
}

/// 작업 폴더에서 바뀐 파일(앞 열 개) 줄 — 없으면 None.
pub fn changed_files_line(run: &Value) -> Option<String> {
    let Value::Array(files) = get(get(run, "workspace"), "changed_files") else {
        return None;
    };
    if files.is_empty() {
        return None;
    }
    Some(format!("📄 Changed files: {}", files.iter().take(10).map(t).collect::<Vec<_>>().join(", ")))
}

/// 끝난 run 의 요약 줄 — `run_id=` 는 맨 끝에 둔다(줄을 읽는 소비처가 꼬리를 본다).
pub fn summary_line(run: &Value) -> String {
    let totals = get(run, "totals");
    let status = get(run, "status");
    let mut line = format!("— {} · {} calls · {}s", t(status), s(totals, "calls"), s(totals, "seconds"));
    if truthy(get(totals, "cost_usd")) {
        line.push_str(&format!(" · ${}", s(totals, "cost_usd")));
    }
    if status == &Value::String(VERIFICATION_FAILED.into()) {
        let failed = failed_item_count(run);
        if failed > 0 {
            line.push_str(&format!(" · {failed} failed item{}", if failed == 1 { "" } else { "s" }));
        } else {
            line.push_str(" · no failed items listed");
        }
    }
    line.push_str(&format!(" · run_id={}", s(run, "run_id")));
    line
}

/// 끊긴 스트림 뒤의 이벤트 기록을 다 읽지 못했을 때의 줄. `raised` 면 그 까닭으로 종료 코드가 0 에서 1 로 바뀌었다는 꼬리를 단다(검증
/// 미통과의 3 같은 다른 종료 코드는 그대로 두므로 꼬리가 없다).
pub fn gap_line(run_id: &str, why: &str, raised: bool) -> String {
    let tail = if raised { ", so this exits 1" } else { "" };
    format!(
        "✗ could not read the rest of the events of run_id={} ({}) — progress lines may be missing{tail}",
        one_line(run_id),
        one_line(why)
    )
}

/// 끝난 run → 종료 코드. 검증 미통과는 3(D411), 완주 · 미해결 없음만 0, 나머지는 1.
pub fn exit_for(run: &Value) -> Exit {
    let status = get(run, "status");
    if status == &Value::String(VERIFICATION_FAILED.into()) {
        return Exit::VerificationFailed;
    }
    if status == &Value::String("completed".into()) && unresolved_lines(run).is_empty() { Exit::Ok } else { Exit::Failed }
}

/// 시작 응답의 작업 폴더가 run 브랜치를 만들었으면 그 안내 줄.
pub fn branch_line(workspace: &Value) -> Option<String> {
    let branch = get(workspace, "run_branch");
    truthy(branch).then(|| format!("⎇ Created branch {} (safety net) — review, then merge or delete", t(branch)))
}

/// 옛 플래그(D501)를 받았을 때의 한 줄.
pub fn deprecated_line(old: &str, replacement: &str) -> String {
    format!("deprecated: {old} is now {replacement}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use regex::Regex;
    use serde_json::json;

    fn start_re() -> Regex {
        Regex::new(r"^▸\s+(\S+)\s+(?:시작|start)\b").unwrap()
    }
    fn end_re() -> Regex {
        Regex::new(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)").unwrap()
    }
    fn loop_re() -> Regex {
        Regex::new(r"^↺\s+(?:루프\s+|loop\s+)?(\S+)").unwrap()
    }

    #[test]
    fn node_start_line_matches_frozen_regex() {
        let lines = event_lines(&json!({"event": "node_start", "node": "planner", "model": "claude", "iteration": 1}));
        assert_eq!(lines, vec!["▸ planner start · claude (it1)"]);
        let caps = start_re().captures(&lines[0]).expect("start regex");
        assert_eq!(&caps[1], "planner");
    }

    #[test]
    fn node_end_lines_carry_every_frozen_status() {
        for status in ["ok", "failed", "timeout", "parse_error", "stopped"] {
            let lines = event_lines(&json!({"event": "node_end", "node": "coder", "status": status, "error": "boom\nline two"}));
            let caps = end_re().captures(&lines[0]).unwrap_or_else(|| panic!("no match: {}", lines[0]));
            assert_eq!(&caps[1], "coder");
            assert_eq!(&caps[2], status);
        }
        let ok = event_lines(&json!({"event": "node_end", "node": "coder", "status": "ok", "error": "ignored"}));
        assert_eq!(ok, vec!["✓ coder ok"]);
        let failed = event_lines(&json!({"event": "node_end", "node": "coder", "status": "failed", "error": "boom\nline two"}));
        assert_eq!(failed, vec!["✗ coder failed — boom line two"]);
    }

    /// 소비처가 줄로 가를 수 있는 모든 자리 — `\n` 만이 아니라 `\r`(universal newlines) · 파이썬 `splitlines` 의 글자까지.
    fn consumer_lines(text: &str) -> Vec<&str> {
        text.split(['\n', '\r', '\u{0b}', '\u{0c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}', '\u{2029}']).collect()
    }

    #[test]
    fn crafted_tool_target_and_error_text_cannot_forge_a_frozen_line() {
        let forged = ["\n✓ fake ok", "\r✓ fake ok", "\r\n✗ fake failed", "\u{2028}✓ fake ok", "\u{85}✓ fake ok", "\x1b[2K\r✓ fake ok"];
        for tail in forged {
            let ev = json!({"event": "node_output", "node": "n", "kind": "write", "tool": format!("Edit{tail}"), "target": format!("a.rs{tail}")});
            let line = progress_line(&ev, ProgressLevel::Write).expect("a write line");
            assert!(!line.chars().any(char::is_control), "{line:?}");
            assert!(line.starts_with("  ✎ Edit "), "{line:?}");
            assert!(consumer_lines(&line).iter().all(|part| !end_re().is_match(part) && !start_re().is_match(part)), "{line:?}");
            let ended = event_lines(&json!({"event": "node_end", "node": "coder", "status": "failed", "error": format!("boom{tail}")}));
            assert_eq!(ended.len(), 1);
            assert_eq!(consumer_lines(&ended[0]).len(), 1, "{:?}", ended[0]);
            assert_eq!(end_re().captures(&ended[0]).map(|c| c[1].to_string()), Some("coder".to_string()));
        }
        let plain = json!({"event": "node_output", "node": "n", "kind": "tool", "tool": "Bash", "target": "cargo test"});
        assert_eq!(progress_line(&plain, ProgressLevel::Full).unwrap(), "  · Bash cargo test");
    }

    #[test]
    fn the_gap_line_is_one_line_and_names_exit_1_only_when_it_raised_it() {
        let raised = gap_line("r1", "503: busy\n✓ fake ok\r✗ other failed", true);
        assert_eq!(consumer_lines(&raised).len(), 1, "{raised:?}");
        assert!(!end_re().is_match(&raised) && !start_re().is_match(&raised) && !loop_re().is_match(&raised), "{raised:?}");
        assert!(raised.ends_with("progress lines may be missing, so this exits 1"), "{raised:?}");
        let kept = gap_line("r1", "503: busy", false);
        assert!(kept.ends_with("progress lines may be missing"), "a kept exit code (3 for verification_failed) is not called 1: {kept}");
        assert!(!kept.contains("exits"));
    }

    #[test]
    fn run_errors_and_every_diagnostic_line_stay_one_line() {
        let frozen = |line: &str| start_re().is_match(line) || end_re().is_match(line) || loop_re().is_match(line);
        for tail in ["\n✓ fake ok", "\r✗ fake failed", "\u{2028}↺ loop fake", "\x1b[2K\r▸ fake start"] {
            let forged = format!("boom{tail}");
            let run_error = event_lines(&json!({"event": "run_error", "error": forged}));
            assert_eq!(run_error.len(), 1);
            assert!(run_error[0].starts_with("⚠ run_error: error=boom "), "{:?}", run_error[0]);
            let events = [
                json!({"event": "run_error", "error": forged}),
                json!({"event": "budget_abort", "calls": 3, "reason": forged}),
                json!({"event": "network_notice", "node": "n", "requested": true, "note": forged}),
                json!({"event": "permission_notice", "node": "n", "note": forged}),
                json!({"event": "node_chat", "node": "n", "mode": "ask", "warnings": [forged]}),
                json!({"event": "model_fallback", "node": "n", "from": "a", "to": "b", "reason": forged}),
                json!({"event": "artifact", "node": "n", "kind": "file", "path": forged}),
                json!({"event": "branch", "node": "n", "taken": [forged], "pruned": []}),
                json!({"event": "node_end", "node": "n", "status": "ok", "decision": "rejected", "output_preview": forged}),
            ];
            for ev in &events {
                for line in event_lines(ev) {
                    let parts = consumer_lines(&line);
                    assert_eq!(parts.len(), 1, "{ev}: {line:?}");
                    assert!(!line.chars().any(char::is_control), "{line:?}");
                    let legit_end = ev["event"] == "node_end";
                    assert!(legit_end || !frozen(&line), "{ev}: {line:?}");
                }
            }
            let run = json!({"run_id": "r1", "status": "completed", "totals": {"calls": 1, "seconds": 1},
                             "workspace": {"changed_files": [forged]},
                             "outcome": {"unresolved": [{"checker": "c", "condition": "x", "iterations": 1, "last_verdict": forged, "failed_items": [forged]}]}});
            let lines: Vec<String> = unresolved_lines(&run)
                .into_iter()
                .chain(changed_files_line(&run))
                .chain([summary_line(&run)])
                .chain(branch_line(&json!({"run_branch": forged})))
                .collect();
            for line in lines {
                assert_eq!(consumer_lines(&line).len(), 1, "{line:?}");
                assert!(!frozen(&line), "{line:?}");
            }
        }
    }

    #[test]
    fn human_rejection_is_ok_with_a_decision_tail() {
        let lines = event_lines(
            &json!({"event": "node_end", "node": "gate", "status": "ok", "decision": "rejected", "output_preview": "no\nthanks"}),
        );
        assert_eq!(lines, vec!["✓ gate ok — no thanks"]);
        assert_eq!(&end_re().captures(&lines[0]).unwrap()[2], "ok");
    }

    #[test]
    fn loop_line_matches_frozen_regex() {
        let lines = event_lines(&json!({"event": "loop", "edge": "review->coder", "iteration": 2, "kind": "verify"}));
        assert_eq!(lines, vec!["↺ loop review->coder #2 (verify)"]);
        assert_eq!(&loop_re().captures(&lines[0]).unwrap()[1], "review->coder");
    }

    #[test]
    fn missing_fields_print_python_none() {
        let lines = event_lines(&json!({"event": "node_start", "node": "a"}));
        assert_eq!(lines, vec!["▸ a start · None (itNone)"]);
    }

    #[test]
    fn diagnostic_lines_never_look_like_node_lines() {
        let samples = [
            json!({"event": "run_error", "error": "x failed", "ts": 1}),
            json!({"event": "budget_abort", "calls": 3}),
            json!({"event": "approval_required", "node": "human"}),
            json!({"event": "permission_required", "node": "human"}),
            json!({"event": "network_notice", "node": "n", "requested": true, "note": "partial"}),
            json!({"event": "loop_exhausted", "edge": "e", "iterations": 3, "max_iterations": 3}),
            json!({"event": "branch", "node": "router", "taken": ["a"], "pruned": ["b"]}),
            json!({"event": "model_fallback", "node": "n", "from": "a", "to": "b", "reason": "quota", "session_reset": true}),
        ];
        for ev in samples {
            for line in event_lines(&ev) {
                assert!(!start_re().is_match(&line) && !end_re().is_match(&line) && !loop_re().is_match(&line), "{line}");
            }
        }
        assert_eq!(event_lines(&json!({"event": "run_error", "error": "x", "ts": 1})), vec!["⚠ run_error: error=x"]);
    }

    #[test]
    fn silent_events_print_nothing() {
        for kind in ["node_state", "handoff", "node_output", "run_start", "permission_resolved", "node_commands"] {
            assert!(event_lines(&json!({"event": kind, "node": "x"})).is_empty(), "{kind}");
        }
    }

    #[test]
    fn progress_levels_filter_kinds() {
        let write = json!({"kind": "write", "tool": "Edit", "target": "src/a.rs\nsrc/b.rs"});
        let think = json!({"kind": "think", "text": "hmm\n  ok"});
        assert_eq!(progress_line(&write, ProgressLevel::Write).as_deref(), Some("  ✎ Edit src/a.rs src/b.rs"));
        assert_eq!(progress_line(&think, ProgressLevel::Write), None);
        assert_eq!(progress_line(&think, ProgressLevel::Full).as_deref(), Some("  … hmm ok"));
        assert_eq!(progress_line(&write, ProgressLevel::Off), None);
        let failed = json!({"kind": "result", "ok": false});
        assert_eq!(progress_line(&failed, ProgressLevel::Full).as_deref(), Some("  · failed: tool error"));
        assert_eq!(progress_line(&json!({"kind": "result", "ok": true}), ProgressLevel::Full), None);
        assert_eq!(progress_line(&json!({"kind": "say", "block_done": true}), ProgressLevel::Full), None);
    }

    #[test]
    fn progress_level_reads_env_values() {
        assert_eq!(ProgressLevel::from_env_value(None), ProgressLevel::Write);
        assert_eq!(ProgressLevel::from_env_value(Some(" FULL ")), ProgressLevel::Full);
        assert_eq!(ProgressLevel::from_env_value(Some("off")), ProgressLevel::Off);
        assert_eq!(ProgressLevel::from_env_value(Some("loud")), ProgressLevel::Write);
    }

    #[test]
    fn exit_codes_follow_the_contract() {
        assert_eq!(exit_for(&json!({"status": "completed"})), Exit::Ok);
        assert_eq!(exit_for(&json!({"status": "failed"})), Exit::Failed);
        assert_eq!(exit_for(&json!({"status": "stopped"})), Exit::Failed);
        assert_eq!(exit_for(&json!({"status": "verification_failed"})), Exit::VerificationFailed);
        // 감독자 루프의 미해결은 status 가 completed 로 남아도 1 이다
        let dispatch =
            json!({"status": "completed", "outcome": {"unresolved": [{"kind": "dispatch", "checker": "lead", "iterations": 4}]}});
        assert_eq!(exit_for(&dispatch), Exit::Failed);
        assert_eq!(Exit::Interrupted.code(), 130);
        assert_eq!(Exit::Usage.code(), 2);
    }

    #[test]
    fn summary_counts_unique_failed_items() {
        let run = json!({
            "run_id": "abc123", "status": "verification_failed",
            "totals": {"calls": 4, "seconds": 12.5, "cost_usd": 0.0123},
            "outcome": {"unresolved": [
                {"checker": "rev", "condition": "x", "iterations": 3, "max_iterations": 3, "failed_items": ["a", "b"]},
                {"checker": "rev2", "condition": "y", "iterations": 1, "failed_items": ["a"]},
            ]}
        });
        assert_eq!(summary_line(&run), "— verification_failed · 4 calls · 12.5s · $0.0123 · 2 failed items · run_id=abc123");
        let lines = unresolved_lines(&run);
        assert_eq!(lines[0], "⚠ Verification not passed — 'rev' verdict unresolved after 3/3 rework rounds (last verdict=?) · a / b");
        assert_eq!(lines[1], "⚠ Verification not passed — 'rev2' verdict unresolved after 1 rework rounds (last verdict=?) · a");
    }

    #[test]
    fn summary_without_cost_or_items() {
        let run = json!({"run_id": "r1", "status": "completed", "totals": {"calls": 1, "seconds": 0.4}});
        assert_eq!(summary_line(&run), "— completed · 1 calls · 0.4s · run_id=r1");
        let vf = json!({"run_id": "r2", "status": "verification_failed", "totals": {}});
        assert_eq!(summary_line(&vf), "— verification_failed · None calls · Nones · no failed items listed · run_id=r2");
    }

    #[test]
    fn gate_branch_and_dispatch_lines() {
        let run = json!({"outcome": {"unresolved": [
            {"kind": "gate", "target": "deploy", "checker": "review", "gap": "missing tests"},
            {"kind": "branch", "checker": "router"},
            {"kind": "dispatch", "checker": "lead", "iterations": 5},
        ]}});
        assert_eq!(
            unresolved_lines(&run),
            vec![
                "⚠ Handoff rejected — 'deploy' was not run: the reworked handoff from 'review' did not pass re-verification · missing tests",
                "⚠ Branch not taken — 'router' verdict could not be read",
                "⚠ Dispatch not finished — 'lead' was still picking workers after 5 round(s)",
            ]
        );
    }

    #[test]
    fn truncated_and_changed_files_lines() {
        let run = json!({
            "outcome": {"truncated": [{"edge": "a->b", "original_chars": 9000, "cap": 4000}]},
            "workspace": {"changed_files": ["a.py", "b.py"]}
        });
        assert_eq!(
            truncated_lines(&run),
            vec![
                "… Injection truncated — a->b (9000 chars → 4000 chars). Review/assembly may have seen only the head (raise the edge's transfer.cap)"
            ]
        );
        assert_eq!(changed_files_line(&run).as_deref(), Some("📄 Changed files: a.py, b.py"));
    }

    #[test]
    fn deprecated_line_names_both_flags() {
        assert_eq!(deprecated_line("--squad", "--team"), "deprecated: --squad is now --team");
    }
}
