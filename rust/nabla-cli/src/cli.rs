//! 명령줄 — 파이썬 `backend/cli.py` 의 같은 하위 명령 · 같은 플래그 · 같은 도움말 글(사람이 보는 글이라 영어다).

use std::ffi::OsString;

use clap::{Args, Parser, Subcommand};

use crate::contract::deprecated_line;

#[derive(Parser, Debug)]
#[command(
    name = "nabla",
    bin_name = "nabla",
    version = env!("NABLA_APP_VERSION"),
    about = "Nabla — design and run teams of AI agents. With no command, opens the chat in a terminal."
)]
pub struct Cli {
    /// print this help instead of opening the chat (no subcommand)
    #[arg(long)]
    pub plain: bool,
    /// keep the logo still in the chat (same as NABLA_NO_MOTION=1)
    #[arg(long = "no-motion")]
    pub no_motion: bool,
    #[command(subcommand)]
    pub command: Option<Command>,
}

#[derive(Subcommand, Debug)]
pub enum Command {
    /// run a saved team on a task
    Run(RunArgs),
    /// saved teams
    List,
    /// run history
    Runs(RunsArgs),
    /// rate a run (1-5)
    Rate(RateArgs),
    /// resume a stopped or failed run from its checkpoint
    Resume(ResumeArgs),
    /// show the local API access token
    Token(TokenArgs),
    /// registered local projects: list · add · show (no server needed)
    Projects {
        #[command(subcommand)]
        command: ProjectsCommand,
    },
    /// the local server, the chat engine and the API token at a glance
    Status(StatusArgs),
    /// chat — one agent, or a team from Agent Teams with /workflows (needs a terminal)
    Chat(ChatArgs),
    /// same as chat
    Home(ChatArgs),
}

#[derive(Args, Debug)]
pub struct RunArgs {
    /// the team id (or the path to a team JSON file), then what the team should do
    #[arg(value_names = ["TEAM", "TASK"], num_args = 1..=2, required = true)]
    pub items: Vec<String>,
    /// the team, when it is not the first argument
    #[arg(long, value_name = "ID")]
    pub team: Option<String>,
    /// git repository the team works in
    #[arg(long, value_name = "PATH")]
    pub workspace: Option<String>,
    /// work on the current branch instead of creating a run branch
    #[arg(long = "no-branch")]
    pub no_branch: bool,
    /// plan only: no edits and no execution (same as --permission plan)
    #[arg(long)]
    pub plan: bool,
    /// full (default; or the team's policy.permission) · edits: file edits only, sandbox kept · plan: read-only, plans only · research: read-only, investigates and delivers findings
    #[arg(long, value_parser = ["full", "edits", "plan", "research"])]
    pub permission: Option<String>,
    /// allow web search and page reads for every node that does not set its own `network`
    #[arg(long, overrides_with = "no_network")]
    pub network: bool,
    /// deny web search and page reads for every node that does not set its own `network`
    #[arg(long = "no-network", overrides_with = "network")]
    pub no_network: bool,
    /// print the full run record (JSON) to stdout
    #[arg(long)]
    pub json: bool,
    /// not available here: the server chooses real or mock agents (start it with NABLA_MOCK=1)
    #[arg(long)]
    pub mock: bool,
}

impl RunArgs {
    /// (팀, 작업) — `--team` 를 주면 남는 칸 하나가 작업이다.
    pub fn team_and_task(&self) -> Result<(String, String), String> {
        match (&self.team, self.items.as_slice()) {
            (Some(team), [task]) => Ok((team.clone(), task.clone())),
            (None, [team, task]) => Ok((team.clone(), task.clone())),
            (Some(_), _) => Err("with --team, give only the task: nabla run --team <team> <task>".to_string()),
            (None, _) => Err("give the team and the task: nabla run <team> <task>".to_string()),
        }
    }

    pub fn network_choice(&self) -> Option<bool> {
        if self.network {
            Some(true)
        } else if self.no_network {
            Some(false)
        } else {
            None
        }
    }
}

#[derive(Args, Debug)]
pub struct RunsArgs {
    /// how many recent runs to show (default 15)
    #[arg(long, default_value_t = 15, value_name = "N", allow_negative_numbers = true)]
    pub last: i64,
    /// total calls, tokens and cost across all runs
    #[arg(long)]
    pub total: bool,
    /// print the run rows (JSON) to stdout
    #[arg(long)]
    pub json: bool,
}

#[derive(Args, Debug)]
pub struct RateArgs {
    pub run_id: String,
    #[arg(value_parser = clap::value_parser!(u8).range(1..=5))]
    pub rating: u8,
    /// optional note
    pub comment: Option<String>,
}

#[derive(Args, Debug)]
pub struct ResumeArgs {
    pub run_id: String,
    /// print the full run record (JSON) to stdout
    #[arg(long)]
    pub json: bool,
    /// not available here: the server chooses real or mock agents (start it with NABLA_MOCK=1)
    #[arg(long)]
    pub mock: bool,
}

#[derive(Args, Debug)]
pub struct TokenArgs {
    /// print a browser sign-in link
    #[arg(long, conflicts_with = "path")]
    pub url: bool,
    /// print the token file path
    #[arg(long)]
    pub path: bool,
    /// web origin for --url (default NABLA_WEB_URL or localhost:5173)
    #[arg(long, value_name = "URL")]
    pub web: Option<String>,
    /// replace the file token and sign out all browser sessions
    #[arg(long)]
    pub rotate: bool,
}

#[derive(Subcommand, Debug)]
pub enum ProjectsCommand {
    /// show registered projects
    List {
        /// include hidden projects
        #[arg(long)]
        all: bool,
        /// print the project records (JSON) to stdout
        #[arg(long)]
        json: bool,
    },
    /// register a local repository without running setup
    Add {
        /// path to a repository's main checkout
        path: String,
        /// a name to show in Nabla
        #[arg(long)]
        name: Option<String>,
        /// default branch for future worktrees
        #[arg(long = "default-branch", value_name = "BRANCH")]
        default_branch: Option<String>,
        /// local folder for future worktrees
        #[arg(long = "worktree-root", value_name = "DIR")]
        worktree_root: Option<String>,
        /// UTF-8 JSON list of {argv, timeout_s} setup steps; stores without running them
        #[arg(long = "setup-json", value_name = "FILE")]
        setup_json: Option<String>,
        /// print the saved project record (JSON) to stdout
        #[arg(long)]
        json: bool,
    },
    /// show one project by id or name
    Show {
        #[arg(value_name = "id|name")]
        project: String,
        /// print the project record (JSON) to stdout
        #[arg(long)]
        json: bool,
    },
}

#[derive(Args, Debug)]
pub struct StatusArgs {
    /// print the status (JSON) to stdout
    #[arg(long)]
    pub json: bool,
}

#[derive(Args, Debug)]
pub struct ChatArgs {
    /// keep the logo still (same as NABLA_NO_MOTION=1)
    #[arg(long = "no-motion")]
    pub no_motion: bool,
}

/// 옛 이름의 플래그(D501) → 새 이름. `--help` 에는 보이지 않고, 받으면 `deprecated:` 한 줄을 stderr 에 낸다.
const LEGACY_FLAGS: &[(&str, &str)] = &[("--squad", "--team"), ("--squad-drafts", "--team-drafts")];

/// 옛 플래그를 새 이름으로 바꾼 인자 목록과 stderr 에 낼 줄들. `--` 뒤는 옵션이 아니라 건드리지 않는다.
pub fn rewrite_legacy(args: impl IntoIterator<Item = OsString>) -> (Vec<OsString>, Vec<String>) {
    let mut out = Vec::new();
    let mut notes = Vec::new();
    let mut options_done = false;
    for arg in args {
        if options_done {
            out.push(arg);
            continue;
        }
        let Some(text) = arg.to_str() else {
            out.push(arg);
            continue;
        };
        if text == "--" {
            options_done = true;
            out.push(arg);
            continue;
        }
        let (flag, value) = match text.split_once('=') {
            Some((flag, value)) => (flag, Some(value)),
            None => (text, None),
        };
        match LEGACY_FLAGS.iter().find(|(old, _)| *old == flag) {
            Some((old, new)) => {
                notes.push(deprecated_line(old, new));
                out.push(OsString::from(match value {
                    Some(value) => format!("{new}={value}"),
                    None => (*new).to_string(),
                }));
            }
            None => out.push(arg),
        }
    }
    (out, notes)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn os(args: &[&str]) -> Vec<OsString> {
        args.iter().map(OsString::from).collect()
    }

    #[test]
    fn legacy_squad_flag_becomes_team_with_a_note() {
        let (args, notes) = rewrite_legacy(os(&["nabla", "run", "--squad", "alpha", "do it"]));
        assert_eq!(args, os(&["nabla", "run", "--team", "alpha", "do it"]));
        assert_eq!(notes, vec!["deprecated: --squad is now --team"]);
        let (args, _) = rewrite_legacy(os(&["nabla", "run", "--squad=alpha", "x"]));
        assert_eq!(args, os(&["nabla", "run", "--team=alpha", "x"]));
        let (args, notes) = rewrite_legacy(os(&["nabla", "run", "a", "--", "--squad"]));
        assert_eq!(args, os(&["nabla", "run", "a", "--", "--squad"]));
        assert!(notes.is_empty());
    }

    #[test]
    fn squad_drafts_maps_to_team_drafts() {
        let (args, notes) = rewrite_legacy(os(&["nabla", "x", "--squad-drafts"]));
        assert_eq!(args, os(&["nabla", "x", "--team-drafts"]));
        assert_eq!(notes, vec!["deprecated: --squad-drafts is now --team-drafts"]);
    }

    #[test]
    fn run_accepts_positional_or_flag_team() {
        let cli = Cli::try_parse_from(["nabla", "run", "alpha", "do it", "--no-branch"]).unwrap();
        let Some(Command::Run(run)) = cli.command else { panic!("run") };
        assert_eq!(run.team_and_task().unwrap(), ("alpha".to_string(), "do it".to_string()));
        assert!(run.no_branch);
        let cli = Cli::try_parse_from(["nabla", "run", "--team", "alpha", "do it"]).unwrap();
        let Some(Command::Run(run)) = cli.command else { panic!("run") };
        assert_eq!(run.team_and_task().unwrap().0, "alpha");
        let cli = Cli::try_parse_from(["nabla", "run", "only-one"]).unwrap();
        let Some(Command::Run(run)) = cli.command else { panic!("run") };
        assert!(run.team_and_task().is_err());
    }

    #[test]
    fn usage_errors_exit_2() {
        let err = Cli::try_parse_from(["nabla", "rate", "abc", "9"]).unwrap_err();
        assert_eq!(err.exit_code(), 2);
        let err = Cli::try_parse_from(["nabla", "run", "a", "b", "--permission", "root"]).unwrap_err();
        assert_eq!(err.exit_code(), 2);
        let err = Cli::try_parse_from(["nabla", "token", "--url", "--path"]).unwrap_err();
        assert_eq!(err.exit_code(), 2);
    }

    #[test]
    fn network_flags_choose_tristate() {
        let parse = |extra: &[&str]| {
            let mut argv = vec!["nabla", "run", "a", "b"];
            argv.extend_from_slice(extra);
            match Cli::try_parse_from(argv).unwrap().command {
                Some(Command::Run(run)) => run.network_choice(),
                _ => panic!("run"),
            }
        };
        assert_eq!(parse(&[]), None);
        assert_eq!(parse(&["--network"]), Some(true));
        assert_eq!(parse(&["--no-network"]), Some(false));
        assert_eq!(parse(&["--network", "--no-network"]), Some(false));
    }
}
