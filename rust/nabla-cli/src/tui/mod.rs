//! 채팅 TUI — 인자 없는 `nabla`(터미널) · `nabla chat` 이 여는 한 개의 채팅 화면(파이썬 `backend/tui/` 의 Rust 판).
//!
//! 기본은 에이전트 하나와의 대화이고 그 대화는 채팅 엔진 스레드다. `/workflows` 로 팀을 고르면 그 뒤의 프롬프트마다 그 팀이 돈다.
//! 세 갈래가 한 통로로 모인다: 키 입력(따로 선 스레드가 막혀 읽는다), 네트워크 결과(tokio 작업), 박자(12fps — 로고와 스피너).
//! 화면은 결과를 기다리지 않는다 — 통로의 것을 모두 상태에 반영하고 한 번 그린다. 통로는 `CHANNEL` 칸으로 막혀 있어, 화면이 늦으면
//! 보내는 쪽(네트워크 작업 · 키 스레드)이 기다린다.
//! 바깥 신호(SIGINT · SIGTERM · SIGHUP, Windows 의 Ctrl-Break · 창 닫기)와 키 스레드의 읽기 실패도 이 고리에서 받아, 끝나는 길이 어느
//! 것이든 터미널(raw 모드 · 대체 화면)을 되돌리고 나간다.

pub mod app;
pub mod commands;
pub mod composer;
pub mod logo;
pub mod model;
pub mod net;
pub mod text;
pub mod view;

use std::io::{self, Write};
use std::time::{Duration, Instant};

use crossterm::event::{
    DisableBracketedPaste, DisableMouseCapture, EnableBracketedPaste, EnableMouseCapture, Event, KeyboardEnhancementFlags,
    PopKeyboardEnhancementFlags, PushKeyboardEnhancementFlags,
};
use crossterm::execute;
use crossterm::terminal::{EnterAlternateScreen, LeaveAlternateScreen, disable_raw_mode, enable_raw_mode};
use ratatui::Terminal;
use ratatui::backend::CrosstermBackend;
use tokio::sync::mpsc;

use self::app::{App, Effect, Msg};
use self::model::CliState;
use self::net::Net;
use crate::commands::signals::Signals;
use crate::commands::{Ctx, err_line};
use crate::exit::Exit;

const POLL: Duration = Duration::from_millis(500);
/// 통로의 칸 수 — 키 · 네트워크 결과가 화면보다 빨리 와도 메모리가 끝없이 차지 않는다
const CHANNEL: usize = 1024;

/// 고리가 끝난 까닭.
enum Ending {
    Quit,
    Drawing(io::Error),
    Input(String),
    Signal,
}

/// 터미널을 채팅 화면으로 바꾸고, 놓을 때(끝 · 오류 · 패닉) 그대로 되돌린다.
struct TerminalGuard {
    enhanced: bool,
}

fn restore(enhanced: bool) {
    let mut out = io::stdout();
    if enhanced {
        let _ = execute!(out, PopKeyboardEnhancementFlags);
    }
    let _ = execute!(out, DisableMouseCapture, DisableBracketedPaste, LeaveAlternateScreen, crossterm::cursor::Show);
    let _ = disable_raw_mode();
}

impl TerminalGuard {
    fn enter() -> io::Result<TerminalGuard> {
        enable_raw_mode()?;
        let mut out = io::stdout();
        execute!(out, EnterAlternateScreen, EnableBracketedPaste, EnableMouseCapture)?;
        // Shift+Enter 를 Enter 와 가르는 키보드 확장(kitty 규약) — 받는 터미널에서만 켠다. Windows 콘솔은 키 기록에 Shift 가 이미 실린다
        let enhanced = !cfg!(windows) && crossterm::terminal::supports_keyboard_enhancement().unwrap_or(false);
        if enhanced {
            let _ = execute!(out, PushKeyboardEnhancementFlags(KeyboardEnhancementFlags::DISAMBIGUATE_ESCAPE_CODES));
        }
        let hook = std::panic::take_hook();
        std::panic::set_hook(Box::new(move |info| {
            restore(enhanced);
            hook(info);
        }));
        Ok(TerminalGuard { enhanced })
    }
}

impl Drop for TerminalGuard {
    fn drop(&mut self) {
        restore(self.enhanced);
    }
}

/// 키 · 붙여 넣기 · 마우스 · 크기를 막혀 읽어 통로로 보낸다(화면 스레드는 막히지 않는다). 읽기가 실패하면 그 까닭을 보내고 멈춘다 —
/// 조용히 멈추면 화면은 입력 없는 raw 모드에 남는다.
fn spawn_input(tx: mpsc::Sender<Msg>) {
    std::thread::spawn(move || {
        loop {
            let msg = match crossterm::event::read() {
                Ok(Event::Key(key)) => Msg::Key(key),
                Ok(Event::Paste(text)) => Msg::Paste(text),
                Ok(Event::Mouse(mouse)) => Msg::Mouse(mouse),
                Ok(Event::Resize(_, _)) => Msg::Tick,
                Ok(_) => continue,
                Err(err) => {
                    let _ = tx.blocking_send(Msg::InputClosed(err.to_string()));
                    break;
                }
            };
            if tx.blocking_send(msg).is_err() {
                break;
            }
        }
    });
}

async fn next_signal(signals: &mut Option<Signals>) {
    match signals {
        Some(signals) => {
            signals.next().await;
        }
        None => std::future::pending().await,
    }
}

fn apply(effects: Vec<Effect>, net: &Net) {
    for effect in effects {
        match effect {
            Effect::Bell => {
                let mut out = io::stdout();
                let _ = out.write_all(b"\x07");
                let _ = out.flush();
            }
            other => net.run(other),
        }
    }
}

pub async fn run(ctx: &Ctx, motion: bool) -> Exit {
    let api = match ctx.api() {
        Ok(api) => api,
        Err(exit) => return exit,
    };
    let state_path = ctx.root.as_ref().map(|root| CliState::path(root));
    let state = state_path.as_deref().map(CliState::load).unwrap_or_default();
    let mut app = App::new(env!("NABLA_APP_VERSION"), motion, api.base().display(), &crate::env::web_url(), state, state_path.is_some());
    let (tx, mut rx) = mpsc::channel::<Msg>(CHANNEL);
    let net = Net::new(api, ctx.root.clone(), tx.clone(), POLL);
    // 터미널을 바꾸기 전에 건다 — 바꾼 뒤 온 신호가 기본 처리(곧바로 종료)로 raw 모드를 남기지 않게
    let mut signals = Signals::install().ok();
    let guard = match TerminalGuard::enter() {
        Ok(guard) => guard,
        Err(err) => {
            restore(false);
            err_line(&format!("✗ could not open the chat in this terminal: {err}"));
            return Exit::Failed;
        }
    };
    let mut terminal = match Terminal::new(CrosstermBackend::new(io::stdout())) {
        Ok(terminal) => terminal,
        Err(err) => {
            drop(guard);
            err_line(&format!("✗ could not open the chat in this terminal: {err}"));
            return Exit::Failed;
        }
    };
    spawn_input(tx);
    apply(app.start(), &net);
    let mut tick = tokio::time::interval(Duration::from_millis(1000 / logo::FPS));
    tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut dirty = true;
    let ending = loop {
        if dirty && let Err(err) = terminal.draw(|frame| view::draw(frame, &mut app, Instant::now())) {
            break Ending::Drawing(err);
        }
        let mut closed = None;
        tokio::select! {
            msg = rx.recv() => {
                let Some(mut msg) = msg else { break Ending::Quit };
                loop {
                    if let Msg::InputClosed(why) = msg {
                        closed = Some(why);
                        break;
                    }
                    apply(app.handle(msg), &net);
                    match rx.try_recv() {
                        Ok(more) => msg = more,
                        Err(_) => break,
                    }
                }
                dirty = true;
            }
            _ = tick.tick() => {
                dirty = view::animating(&app);
            }
            _ = next_signal(&mut signals) => break Ending::Signal,
        }
        if let Some(why) = closed {
            break Ending::Input(why);
        }
        if app.quit {
            break Ending::Quit;
        }
    };
    drop(terminal);
    drop(guard);
    match ending {
        Ending::Quit => Exit::Ok,
        Ending::Signal => Exit::Interrupted,
        Ending::Drawing(err) => {
            err_line(&format!("✗ the chat stopped drawing: {err}"));
            Exit::Failed
        }
        Ending::Input(why) => {
            err_line(&format!("✗ the chat lost its terminal input: {why}"));
            Exit::Failed
        }
    }
}
