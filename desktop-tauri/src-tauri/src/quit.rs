//! 끝내기 앞의 물음(D146 · D659 7) — `desktop/src/main.js` 의 `quitCovers` · `askQuit` · `backendStopped` 의 글과 판정을 옮겼다. 순수 함수라 시험이
//! 잰다. 셈이 답하지 않으면(일부든 전부든) 아무것도 돌지 않는다고 보지 않고 그 사실을 말하며 묻는다.
use crate::backend::Work;
use crate::unsaved::{DialogKind, DialogSpec};

fn plural(n: usize, word: &str) -> String {
    if n == 1 {
        return format!("{n} {word}");
    }
    match word.strip_suffix('y') {
        Some(stem) if !stem.ends_with(['a', 'e', 'o', 'u']) => format!("{n} {stem}ies"),
        _ => format!("{n} {word}s"),
    }
}

fn unknown_part(part: &str) -> &str {
    match part {
        "engine" => "the chat engine",
        other => other,
    }
}

/// 사람이 본 목록이 지금 센 일을 다 덮는가 — 본 적이 없으면 아무것도 돌지 않고 모르는 쪽도 없을 때만 참이다. 엔진이 확인하지 못한 차례는 본
/// 목록이 그만큼 이상을 말했거나 엔진을 통째로 몰랐을 때만 덮인다.
pub fn quit_covers(work: &Work, seen: Option<&Work>) -> bool {
    let Some(seen) = seen else {
        return work.server_runs.is_empty()
            && work.terminal_ids.is_empty()
            && work.engine_turns.is_empty()
            && work.engine_unchecked == 0
            && work.unknown.is_empty();
    };
    work.unknown.iter().all(|p| seen.unknown.contains(p))
        && work.server_runs.iter().all(|id| seen.server_runs.contains(id))
        && work.terminal_ids.iter().all(|id| seen.terminal_ids.contains(id))
        && work.engine_turns.iter().all(|k| seen.engine_turns.contains(k))
        && (work.engine_unchecked == 0 || work.engine_unchecked <= seen.engine_unchecked || seen.unknown.iter().any(|p| p == "engine"))
}

/// 셈이 통째로 실패했다 — 모르는 쪽을 "아무것도 돌지 않는다" 로 읽지 않는다.
pub fn uncounted() -> Work {
    Work { unknown: vec!["runs".into(), "terminals".into(), "engine".into()], ..Work::default() }
}

/// 끝내기 물음 하나. `already_stopped` 는 이 끝내기에서 사람이 고른 뒤 이미 멈춘 서버 run 의 수다.
pub fn quit_question(work: &Work, already_stopped: usize) -> DialogSpec {
    let mut parts = Vec::new();
    let mut effects = Vec::new();
    if !work.server_runs.is_empty() {
        parts.push(format!("{} in progress", plural(work.server_runs.len(), "run")));
        effects.push("stops the runs (you can resume them later)");
    }
    if !work.terminal_ids.is_empty() {
        parts.push(format!("{} open", plural(work.terminal_ids.len(), "terminal")));
        effects.push("closes the terminals");
    }
    if !work.engine_turns.is_empty() {
        parts.push(format!("{} in progress", plural(work.engine_turns.len(), "chat reply")));
        effects.push("interrupts the chat replies");
    }
    let mut lines = Vec::new();
    if !parts.is_empty() {
        lines.push(format!("{}. Quitting {}.", parts.join(" and "), effects.join(" and ")));
    }
    if !work.unknown.is_empty() {
        let what: Vec<&str> = work.unknown.iter().map(|p| unknown_part(p)).collect();
        lines.push(format!("Nabla could not check {}, so work there may still be running and quitting would interrupt it.", what.join(" and ")));
    }
    if work.engine_unchecked > 0 && !work.unknown.iter().any(|p| p == "engine") {
        let n = usize::try_from(work.engine_unchecked).unwrap_or(usize::MAX);
        lines.push(format!(
            "Nabla cannot check {} in the chat engine, such as one started in the Chat tab. The chat engine cannot yet tell Nabla whether {} finished, so a reply may still be in progress there and quitting would interrupt it.",
            plural(n, "chat conversation"),
            if n == 1 { "it has" } else { "they have" }
        ));
    }
    if work.cli_runs > 0 {
        lines.push(format!("{} started from the CLI will keep running.", plural(work.cli_runs, "run")));
    }
    if already_stopped > 0 {
        let (head, pronoun) = if already_stopped == 1 {
            ("The run you chose to stop was".to_owned(), "it")
        } else {
            (format!("The {already_stopped} runs you chose to stop were"), "them")
        };
        lines.push(format!("{head} already stopped, even if you cancel. You can resume {pronoun} later."));
    }
    let known = !parts.is_empty();
    DialogSpec {
        kind: DialogKind::Warning,
        message: if known { "Nabla is still working" } else { "Nabla could not check what is running" }.into(),
        detail: lines.join(" "),
        buttons: vec![if known { "Stop and quit" } else { "Quit anyway" }.into(), "Cancel".into()],
        default_id: 1,
        cancel_id: 1,
    }
}

/// 강제로 끝난 프로세스의 코드(NTSTATUS)는 16진수가 관례다.
pub fn exit_how(code: Option<i64>) -> String {
    match code {
        Some(c) if !(0..=0xffff).contains(&c) => format!("with code 0x{:X}", c as u32),
        Some(c) => format!("with code {c}"),
        None => "unexpectedly".into(),
    }
}

pub fn backend_stopped_dialog(code: Option<i64>, logs: &str) -> DialogSpec {
    DialogSpec {
        kind: DialogKind::Error,
        message: "Nabla's backend stopped".into(),
        detail: format!(
            "It exited {}. Restart Nabla to continue; runs that were in progress can be resumed after the restart.\n\nLogs: {logs}",
            exit_how(code)
        ),
        buttons: vec!["Restart Nabla".into(), "Open logs".into(), "Quit".into()],
        default_id: 0,
        cancel_id: 2,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn work() -> Work {
        Work {
            server_runs: vec!["r1".into(), "r2".into()],
            terminal_ids: vec!["t1".into()],
            engine_turns: vec!["th#run".into()],
            cli_runs: 1,
            ..Work::default()
        }
    }

    #[test]
    fn nothing_running_needs_no_question_and_unknown_parts_always_do() {
        assert!(quit_covers(&Work::default(), None));
        assert!(!quit_covers(&uncounted(), None));
        assert!(!quit_covers(&Work { engine_unchecked: 1, ..Work::default() }, None));
    }

    #[test]
    fn a_seen_list_covers_only_what_it_saw() {
        let seen = work();
        assert!(quit_covers(&work(), Some(&seen)));
        let more = Work { server_runs: vec!["r1".into(), "r3".into()], ..work() };
        assert!(!quit_covers(&more, Some(&seen)));
        let unchecked = Work { engine_unchecked: 2, ..work() };
        assert!(!quit_covers(&unchecked, Some(&Work { engine_unchecked: 1, ..work() })));
        assert!(quit_covers(&unchecked, Some(&Work { unknown: vec!["engine".into()], ..work() })));
    }

    #[test]
    fn the_question_names_what_quitting_interrupts() {
        let q = quit_question(&work(), 0);
        assert_eq!(q.message, "Nabla is still working");
        assert_eq!(q.buttons, vec!["Stop and quit", "Cancel"]);
        assert_eq!((q.default_id, q.cancel_id), (1, 1), "Enter keeps Nabla open");
        assert!(q.detail.starts_with("2 runs in progress and 1 terminal open and 1 chat reply in progress. Quitting stops the runs"));
        assert!(q.detail.contains("1 run started from the CLI will keep running."));
        let two_replies = quit_question(&Work { engine_turns: vec!["a#1".into(), "b#2".into()], ..Work::default() }, 0);
        assert!(two_replies.detail.starts_with("2 chat replies in progress"));
    }

    #[test]
    fn unknown_work_and_stopped_runs_are_explained() {
        let q = quit_question(&uncounted(), 2);
        assert_eq!(q.message, "Nabla could not check what is running");
        assert_eq!(q.buttons[0], "Quit anyway");
        assert!(q.detail.contains("could not check runs and terminals and the chat engine"));
        assert!(q.detail.contains("The 2 runs you chose to stop were already stopped"));
        let unchecked = quit_question(&Work { engine_unchecked: 1, ..Work::default() }, 1);
        assert!(unchecked.detail.contains("cannot check 1 chat conversation in the chat engine"));
        assert!(unchecked.detail.contains("whether it has finished"));
        assert!(unchecked.detail.contains("The run you chose to stop was already stopped"));
    }

    #[test]
    fn exit_codes_read_like_windows_status_codes() {
        assert_eq!(exit_how(Some(1)), "with code 1");
        assert_eq!(exit_how(Some(-1073741819)), "with code 0xC0000005");
        assert_eq!(exit_how(Some(4294967295)), "with code 0xFFFFFFFF");
        assert_eq!(exit_how(None), "unexpectedly");
        let d = backend_stopped_dialog(Some(1), "C:\\logs");
        assert!(d.detail.ends_with("Logs: C:\\logs"));
        assert_eq!(d.buttons, vec!["Restart Nabla", "Open logs", "Quit"]);
    }
}
