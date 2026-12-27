//! `nabla` — Nabla 의 명령줄과 터미널 채팅(Rust 판). 파이썬 `backend/cli.py` 와 나란히 서는 같은 표면이다.
//!
//! 인자를 먼저 읽고(`--help` · `--version` 은 비동기 실행기를 띄우지 않는다), 하위 명령이 없으면 터미널에서는 채팅 TUI, 아니면 도움말이다.

mod api;
mod childenv;
mod cli;
mod clock;
mod commands;
mod contract;
mod env;
mod exit;
mod follow;
mod fsx;
mod gitcmd;
mod private;
mod projects;
mod pystr;
mod style;
mod tui;

use std::process::ExitCode;

use clap::{CommandFactory, Parser};

use crate::cli::Cli;
use crate::commands::Ctx;
use crate::exit::Exit;

fn main() -> ExitCode {
    let (args, notes) = cli::rewrite_legacy(std::env::args_os());
    for note in &notes {
        commands::err_line(note);
    }
    let cli = match Cli::try_parse_from(args) {
        Ok(cli) => cli,
        Err(err) => {
            let _ = err.print();
            return ExitCode::from(err.exit_code().clamp(0, 255) as u8);
        }
    };
    if cli.command.is_none() && (cli.plain || !env::interactive()) {
        let _ = Cli::command().print_help();
        println!();
        return Exit::Ok.into();
    }
    let runtime = match tokio::runtime::Builder::new_current_thread().enable_all().build() {
        Ok(runtime) => runtime,
        Err(err) => {
            commands::err_line(&format!("✗ could not start the async runtime: {err}"));
            return Exit::Failed.into();
        }
    };
    let ctx = Ctx::from_env();
    let exit = runtime.block_on(async {
        match cli.command {
            Some(command) => commands::dispatch(command, &ctx, cli.no_motion).await,
            None => commands::chat(&ctx, cli.no_motion).await,
        }
    });
    exit.into()
}
