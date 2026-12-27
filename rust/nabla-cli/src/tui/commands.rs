//! 슬래시 명령의 표 — 이름 · 도움말 · 별칭 · 인자. 입력칸 위 명령 창과 `/help` 가 같은 표를 읽는다(파이썬 `model.COMMANDS` 의 같은 글).

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Cmd {
    Workflows,
    Agents,
    New,
    Folder,
    Approve,
    Reject,
    Stop,
    Web,
    Status,
    Clear,
    Help,
    Exit,
}

pub struct Command {
    pub cmd: Cmd,
    pub name: &'static str,
    pub help: &'static str,
    pub aliases: &'static [&'static str],
    pub args: &'static str,
}

pub const COMMANDS: &[Command] = &[
    // `squads`: 단계 전환 중에 지원하는 옛 별칭
    Command {
        cmd: Cmd::Workflows,
        name: "workflows",
        help: "run a team from Agent Teams — every prompt runs it",
        aliases: &["w", "teams", "squads"],
        args: "",
    },
    Command {
        cmd: Cmd::Agents,
        name: "agents",
        help: "talk to one agent in the chat engine (Del, a chat agent, Claude Code or Codex)",
        aliases: &["a"],
        args: "",
    },
    Command { cmd: Cmd::New, name: "new", help: "start a new conversation with the same agent", aliases: &["n"], args: "" },
    Command {
        cmd: Cmd::Folder,
        name: "folder",
        help: "set the working folder (a git repo) for chats and runs",
        aliases: &["cd"],
        args: "[path]",
    },
    Command { cmd: Cmd::Approve, name: "approve", help: "approve the waiting request, gate or plan", aliases: &["y"], args: "[note]" },
    Command { cmd: Cmd::Reject, name: "reject", help: "decline the waiting request, gate or plan", aliases: &[], args: "[note]" },
    Command { cmd: Cmd::Stop, name: "stop", help: "stop the running turn", aliases: &[], args: "" },
    Command { cmd: Cmd::Web, name: "web", help: "open the web app", aliases: &[], args: "" },
    Command { cmd: Cmd::Status, name: "status", help: "server, chat engine, agent, folder and conversation", aliases: &[], args: "" },
    Command { cmd: Cmd::Clear, name: "clear", help: "clear the screen (the conversation is kept)", aliases: &[], args: "" },
    Command { cmd: Cmd::Help, name: "help", help: "commands and keys", aliases: &["?"], args: "" },
    Command { cmd: Cmd::Exit, name: "exit", help: "quit", aliases: &["quit", "q"], args: "" },
];

fn by_name(name: &str) -> Option<&'static Command> {
    COMMANDS.iter().find(|c| c.name == name || c.aliases.contains(&name))
}

/// `/name arg…` → (명령, 인자). 명령이 아니거나 모르는 이름이면 None. `//…` 는 슬래시로 시작하는 보통 메시지다.
pub fn parse_command(text: &str) -> Option<(Cmd, String)> {
    let s = text.trim();
    if !s.starts_with('/') || s.starts_with("//") {
        return None;
    }
    let (head, arg) = s[1..].split_once(' ').unwrap_or((&s[1..], ""));
    by_name(&head.to_lowercase()).map(|c| (c.cmd, arg.trim().to_string()))
}

/// 입력 머리(`/wo`) → 맞는 명령들. 이름 · 별칭이 앞에서 맞는 것, 없으면(두 글자부터) 도움말 낱말의 머리.
pub fn match_commands(prefix: &str) -> Vec<&'static Command> {
    let p = prefix.trim().trim_start_matches('/').trim().to_lowercase();
    if p.contains(' ') {
        return Vec::new();
    }
    let head: Vec<&Command> = COMMANDS.iter().filter(|c| c.name.starts_with(&p) || c.aliases.iter().any(|a| a.starts_with(&p))).collect();
    if !head.is_empty() || p.chars().count() < 2 {
        return head;
    }
    COMMANDS.iter().filter(|c| c.help.to_lowercase().replace('—', " ").split_whitespace().any(|w| w.starts_with(&p))).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_names_aliases_and_args() {
        assert_eq!(parse_command("/agents"), Some((Cmd::Agents, String::new())));
        assert_eq!(parse_command("  /Y looks good "), Some((Cmd::Approve, "looks good".into())));
        assert_eq!(parse_command("/squads"), Some((Cmd::Workflows, String::new())));
        assert_eq!(parse_command("/quit"), Some((Cmd::Exit, String::new())));
        assert_eq!(parse_command("/nope"), None);
        assert_eq!(parse_command("//not a command"), None);
        assert_eq!(parse_command("hello"), None);
    }

    #[test]
    fn matches_prefixes_then_help_words() {
        let names = |p: &str| match_commands(p).iter().map(|c| c.name).collect::<Vec<_>>();
        assert_eq!(names("/wo"), vec!["workflows"]);
        assert_eq!(names("/"), COMMANDS.iter().map(|c| c.name).collect::<Vec<_>>());
        assert_eq!(names("/team"), vec!["workflows"]);
        assert_eq!(names("/a b"), Vec::<&str>::new());
        assert_eq!(names("/q"), vec!["exit"]);
    }
}
