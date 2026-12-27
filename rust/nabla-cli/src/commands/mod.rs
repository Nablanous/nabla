//! 하위 명령의 몸. 진행 · 안내 · 오류는 stderr, 답(또는 `--json` 의 JSON)만 stdout 이다 — 파이프 친화.

use std::io::Write;
use std::path::{Path, PathBuf};

use crate::api::Api;
use crate::cli::Command;
use crate::env;
use crate::exit::Exit;

pub mod list;
pub mod projects;
pub mod rate;
pub mod run;
pub mod signals;
pub mod status;
pub mod token;

/// 명령이 함께 쓰는 것 — 데이터 뿌리(모를 수 있다).
pub struct Ctx {
    pub root: Option<PathBuf>,
}

impl Ctx {
    pub fn from_env() -> Ctx {
        Ctx { root: env::data_root() }
    }

    pub fn api(&self) -> Result<Api, Exit> {
        Api::from_env(self.root.clone()).map_err(|why| {
            eprintln!("✗ {why}");
            Exit::Usage
        })
    }

    pub fn require_root(&self) -> Result<&Path, Exit> {
        self.root.as_deref().ok_or_else(|| {
            eprintln!("{}", env::root_missing());
            Exit::Usage
        })
    }
}

/// stdout 에 한 덩이를 쓰고 바로 비운다 — 파이프가 먼저 닫혀도(`| head`) 넘어지지 않는다.
pub fn out(text: &str) {
    let mut stdout = std::io::stdout().lock();
    let _ = stdout.write_all(text.as_bytes());
    let _ = stdout.write_all(b"\n");
    let _ = stdout.flush();
}

pub fn err_line(text: &str) {
    let mut stderr = std::io::stderr().lock();
    let _ = stderr.write_all(text.as_bytes());
    let _ = stderr.write_all(b"\n");
    let _ = stderr.flush();
}

pub async fn dispatch(command: Command, ctx: &Ctx, no_motion: bool) -> Exit {
    match command {
        Command::Run(args) => run::run(args, ctx).await,
        Command::Resume(args) => run::resume(args, ctx).await,
        Command::List => list::list(ctx).await,
        Command::Runs(args) => list::runs(args, ctx).await,
        Command::Rate(args) => rate::rate(args, ctx).await,
        Command::Token(args) => token::token(args, ctx),
        Command::Projects { command } => projects::projects(command, ctx),
        Command::Status(args) => status::status(args, ctx).await,
        Command::Chat(args) | Command::Home(args) => chat(ctx, no_motion || args.no_motion).await,
    }
}

/// 채팅 TUI — 터미널이 아니면 거절한다(파이프는 도움말을 받는다).
pub async fn chat(ctx: &Ctx, no_motion: bool) -> Exit {
    if !env::interactive() {
        err_line("✗ the chat needs a terminal — run `nabla` in one (pipes get the help instead)");
        return Exit::Usage;
    }
    crate::tui::run(ctx, env::motion_enabled(no_motion)).await
}
