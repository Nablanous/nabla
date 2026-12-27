//! 연결 터미널의 PTY 세션(D107) — `backend/terminal/session.py` 의 네이티브 판. Windows 는 ConPTY, POSIX 는 표준 pty 이고 둘 다
//! `portable-pty` 하나로 다룬다. 출력은 읽기 스레드가 `vt100` 화면에 먹이고 구독자에게 broadcast 로 흘린다.
//!
//! 자식의 환경은 걷은 사본이다(`clean_env`) — Nabla 가 올린 이름(`NABLA_*` · 한 기능이 소유한 `NOTIFY_*` · `WAKE_*` · 띄운 쪽이 넘긴 `.env` ·
//! 키링의 이름)과 자격 꼴(`*_API_KEY` · `*_TOKEN` · `*_SECRET` · 사용자 정보가 든 `*_URL` …), 띄운 세션 · 창의 표지(`CLAUDE_CODE_*` · `ORCA_*`),
//! 모델 제어 변수를 뺀다. 규칙은 `cli_common.clean_env()` 과 엔진 감독의 `STRIPPED_*` 를 합친 것이다. 파이썬은 자기가 올린 이름을 기억하지만
//! (`env.nabla_env_names`) 이 데몬은 `.env` 를 읽지 않으므로 띄운 쪽이 그 이름을 넘긴다 — `PtyManager` 가 쥔 목록이 세션마다 빠짐없이 붙는다.
//!
//! 덧붙이는 환경(`SpawnSpec::env_extra`)도 같은 규칙을 지난다 — 걷은 이름을 덧붙이는 길로 다시 싣지 못한다.
//!
//! 세션마다 자기 Job Object 가 있다. 닫으면(또는 떨어뜨리면) 그 job 을 끝내 셸이 띄운 손주까지 함께 끝내고 자식을 거둔다. 띄운 뒤 job 에 넣기
//! 전의 아주 짧은 틈에 셸이 먼저 띄운 손주는 이 job 밖이다 — 그런 손주는 데몬의 job(Windows, `nablad` 가 자기를 넣는다)이 데몬과 함께 끝낸다.
//!
//! **POSIX 의 한계.** 셸은 portable-pty 가 `setsid` 로 띄워 새 세션 · 프로세스 그룹의 우두머리이고(그룹 번호 = pid), 닫을 때는 그 그룹 전체에
//! `SIGKILL` 을 보낸다(`kill(-pgid)`, `job_object`). 그 그룹을 떠난 손주는 이 신호에 걸리지 않는다 — 대화형 셸의 작업 제어가 `&` 작업에 주는
//! 새 그룹, `setsid` · 데몬화로 떨어져 나간 프로세스다. 커널은 터미널이 끊길 때 앞쪽 그룹에만 `SIGHUP` 을 보내므로, 그 신호를 무시하거나 뒤쪽
//! 그룹에 있던 프로세스는 남는다(터미널 입출력은 `EIO` 가 된다). 세션 번호로 모두 찾아 끝내는 정리(Linux 의 `/proc` 훑기)는 옮기지 않았다.
//!
//! **잠금은 칸마다 따로다.** 쓰기 끝(`writer`)은 자기 잠금만 쥐고, 끝내기(`kill` · `close`)는 그 잠금 없이 job · 자식을 끝낸다. 그래서 입력을 읽지
//! 않는 자식 때문에 쓰기가 기다리고 있어도 닫기 · 데몬의 종료가 그 쓰기를 기다리지 않는다. 닫기는 먼저 닫힘을 표시하고 기다리는 쓰기를 끊는다
//! (`Closing` — POSIX 의 쓰기는 `poll` 사이마다 그 표시를 보고, Windows 는 그 스레드의 막힌 파이프 쓰기를 `CancelSynchronousIo` 로 취소한다).
//! POSIX 의 막힌 pty 쓰기는 자식이 끝나도 커널이 풀어 주지 않는다(`terminal_ends`). 닫힌 뒤의 쓰기는 거절된다. 세션은 바깥 잠금 없이
//! `Arc<PtySession>` 으로 나눠 쓴다.
//!
//! **읽기 스레드는 쓰지 않는다.** 커서 위치 질의(`ESC[6n`)의 답은 답 일꾼(`answer_queries`)이 쓴다. 읽기 스레드가 입력 쪽을 기다리면 출력이
//! 쌓이고, 출력이 막힌 conhost 는 입력도 읽지 않는다(실측: 출력을 비우지 않는 동안 3 초 동안 입력 0 바이트) — 그 답은 영원히 들어가지 못하고,
//! 24H2 전의 Windows 에서는 `ClosePseudoConsole` 도 출력이 비워질 때까지 돌아오지 않는다.

use std::collections::HashMap;
use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, TryLockError, mpsc};
use std::time::{Duration, Instant};

use portable_pty::{Child, CommandBuilder, MasterPty, PtySize, native_pty_system};
use tokio::sync::broadcast;

use crate::job_object::JobObject;

pub const DEFAULT_COLS: u16 = 120;
pub const DEFAULT_ROWS: u16 = 32;
pub const MAX_COLS: u16 = 1000;
pub const MAX_ROWS: u16 = 500;
/// 구독자가 늦어도 이만큼은 쌓아 둔다 — 넘치면 늦은 구독자가 조각을 잃고(`Lagged`) 화면 스냅샷으로 다시 맞춘다.
const STREAM_CAPACITY: usize = 1024;
const SCROLLBACK_LINES: usize = 2000;
/// 끝내라고 한 자식을 기다리는 상한 — `session.REAP_GRACE` 와 같다.
pub const REAP_GRACE: Duration = Duration::from_secs(3);
/// POSIX 의 터미널 끝이 한 번에 기다리는 시간(밀리초) — 기다리는 쓰기 · 읽기는 이만큼마다 닫힘을 다시 본다.
#[cfg(unix)]
const POLL_SLICE_MS: libc::c_int = 50;
/// Windows 의 쓰기 한 조각 — 조각마다 닫힘을 먼저 보고, 쓰는 동안은 닫기가 그 쓰기를 취소할 수 있게 자기 스레드를 적는다.
#[cfg(windows)]
const WRITE_SLICE: usize = 4096;
/// 답 일꾼에게 밀려 있을 수 있는 커서 질의의 답 — 넘치면 읽기 스레드는 그 답을 버린다(기다리지 않는다).
const REPLY_QUEUE: usize = 16;

const MODEL_CONTROL: [&str; 13] = [
    "CLAUDE_EFFORT",
    "CLAUDE_CODE_EFFORT_LEVEL",
    "CLAUDE_MODEL",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "KIMI_MODEL",
    "KIMI_MODEL_THINKING_EFFORT",
    "CODEX_MODEL",
    "OPENAI_MODEL",
    "OPENAI_REASONING_EFFORT",
    "GROK_MODEL",
    "XAI_MODEL",
    "GEMINI_MODEL",
];
const PARENT_SESSION: [&str; 11] = [
    "CLAUDECODE",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_PID",
    "AI_AGENT",
    "CLAUDE_CODE_SANDBOXED",
];
const PARENT_PANE: [&str; 12] = [
    "ORCA_AGENT_HOOK_ENDPOINT",
    "ORCA_AGENT_HOOK_ENV",
    "ORCA_AGENT_HOOK_PORT",
    "ORCA_AGENT_HOOK_TOKEN",
    "ORCA_AGENT_HOOK_TRANSPORT",
    "ORCA_AGENT_HOOK_VERSION",
    "ORCA_AGENT_LAUNCH_TOKEN",
    "ORCA_PANE_KEY",
    "ORCA_TAB_ID",
    "ORCA_TERMINAL_HANDLE",
    "ORCA_WORKSPACE_ID",
    "ORCA_WORKTREE_ID",
];
const STRIPPED_NAMES: [&str; 11] = [
    "PWD",
    "OLDPWD",
    "ANTHROPIC_AUTH_TOKEN",
    "DATABASE_URL",
    "BW_SESSION",
    "SSH_AUTH_SOCK",
    "GPG_AGENT_INFO",
    "DOCKER_AUTH_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "ELECTRON_RUN_AS_NODE",
];
/// `NOTIFY_` · `WAKE_` 은 한 기능이 소유한 비밀 이름의 접두다(`env.OWNED_PREFIXES`, D182 · D499). `NABLAD_` 는 이 데몬의 설정이다.
const STRIPPED_PREFIXES: [&str; 7] = ["NABLA_", "NABLAD_", "NOTIFY_", "WAKE_", "OP_SESSION_", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"];
const STRIPPED_SUFFIXES: [&str; 12] = [
    "_API_KEY",
    "_KEY",
    "_TOKEN",
    "_SECRET",
    "PASSWORD",
    "_CREDENTIALS",
    "_PWD",
    "_PAT",
    "_AUTHTOKEN",
    "_AUTH",
    "_DSN",
    "_CONNECTION_STRING",
];
/// 꼴에 걸려도 두는 이름 — Windows 의 claude 가 Git Bash 를 찾는 경로(자격이 아니다).
const KEPT: [&str; 1] = ["CLAUDE_CODE_GIT_BASH_PATH"];
/// 누가 올렸든 언제나 Nabla 의 비밀인 이름(`env.ALWAYS_PRIVATE` · `env.OWNED_NAMES`) — `PtyManager` 의 목록은 늘 이것으로 시작한다.
pub const ALWAYS_PRIVATE: [&str; 7] = [
    "NABLA_DATABASE_URL",
    "NABLA_TEST_DATABASE_URL",
    "NABLA_API_TOKEN",
    "NABLA_TERMINAL_HOOK_KEY",
    "NABLA_APPROVAL_KEY",
    "NABLA_SUPABASE_SERVICE_ROLE_KEY",
    "NABLA_OWNER_EMAIL",
];

/// 이름이 `scheme://user:pass@host` 꼴의 값을 실은 `*_URL` · `*_URI` 인가(따옴표 · 공백은 벗기고 잰다).
fn url_with_userinfo(value: &str) -> bool {
    let v = value.trim().trim_matches(['"', '\'']);
    let Some((scheme, rest)) = v.split_once("://") else { return false };
    let scheme_ok = scheme.chars().next().is_some_and(|c| c.is_ascii_alphabetic())
        && scheme.chars().all(|c| c.is_ascii_alphanumeric() || "+.-".contains(c));
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    scheme_ok && authority.contains('@') && !authority.chars().any(char::is_whitespace)
}

/// 이 이름 · 값을 자식에게 넘기면 안 되는가. 이름 비교는 대소문자를 가리지 않는다(Windows 의 환경 이름이 그렇다).
pub fn stripped(name: &str, value: &str, extra: &[String]) -> bool {
    let upper = name.to_ascii_uppercase();
    if KEPT.contains(&upper.as_str()) {
        return false;
    }
    let listed = |set: &[&str]| set.contains(&upper.as_str());
    listed(&MODEL_CONTROL)
        || listed(&PARENT_SESSION)
        || listed(&PARENT_PANE)
        || listed(&STRIPPED_NAMES)
        || STRIPPED_PREFIXES.iter().any(|p| upper.starts_with(p))
        || STRIPPED_SUFFIXES.iter().any(|s| upper.ends_with(s))
        || ((upper.ends_with("_URL") || upper.ends_with("_URI")) && url_with_userinfo(value))
        || extra.iter().any(|e| e.eq_ignore_ascii_case(name))
}

/// 걷은 환경 — `base` 에서 `stripped` 에 걸린 이름을 뺀 사본. `extra` 는 부르는 쪽이 아는 비밀 이름(`.env` 가 올린 이름 따위)이다.
pub fn clean_env(base: impl IntoIterator<Item = (String, String)>, extra: &[String]) -> Vec<(String, String)> {
    base.into_iter().filter(|(k, v)| !stripped(k, v, extra)).collect()
}

fn clamp(cols: u16, rows: u16) -> (u16, u16) {
    (cols.clamp(20, MAX_COLS), rows.clamp(5, MAX_ROWS))
}

/// 세션을 띄우는 선언. `argv` 가 비면 이 OS 의 기본 셸이다(Windows 는 `%COMSPEC%`, POSIX 는 `$SHELL`).
#[derive(Debug, Clone, Default)]
pub struct SpawnSpec {
    pub argv: Vec<String>,
    pub cwd: Option<PathBuf>,
    pub cols: Option<u16>,
    pub rows: Option<u16>,
    /// 걷기 전의 환경 — 없으면 이 프로세스의 환경이다(시험이 바꿔 끼운다).
    pub env_base: Option<Vec<(String, String)>>,
    /// 걷은 환경 위에 덧붙이는 값 — 이것도 `stripped` 를 지나고, 걸린 이름은 싣지 않는다.
    pub env_extra: Vec<(String, String)>,
    pub strip_names: Vec<String>,
}

/// 화면 한 장 — vt100 이 재구성한 보이는 글과 커서.
#[derive(Debug, Clone, serde::Serialize)]
pub struct ScreenSnapshot {
    pub id: String,
    /// 직접 자식(셸)의 프로세스 id — 운영체제가 알려 주지 않으면 없다.
    pub pid: Option<u32>,
    pub cols: u16,
    pub rows: u16,
    pub text: String,
    pub cursor: (u16, u16),
    pub alternate: bool,
    pub exited: Option<u32>,
    pub bytes: u64,
}

struct Inner {
    child: Mutex<Box<dyn Child + Send + Sync>>,
    master: Mutex<Option<Box<dyn MasterPty + Send>>>,
    writer: Mutex<Option<Box<dyn Write + Send>>>,
    parser: Mutex<vt100::Parser>,
    size: Mutex<(u16, u16)>,
    stream: broadcast::Sender<Arc<[u8]>>,
    bytes: AtomicU64,
    exit: Mutex<Option<u32>>,
    /// 닫기가 맨 먼저 세운다 — 기다리던 쓰기 · 읽기가 이것을 보고 돌아오고(`terminal_ends`), 그 뒤의 쓰기는 거절된다.
    closing: Arc<Closing>,
}

/// 닫기와 두 끝이 나눠 쥐는 것 — 닫힘 표시와(Windows) 지금 입력 파이프에 쓰고 있는 스레드.
#[derive(Default)]
struct Closing {
    closed: AtomicBool,
    #[cfg(windows)]
    writing: Mutex<Option<ThreadRef>>,
}

impl Closing {
    fn is_closed(&self) -> bool {
        self.closed.load(Ordering::Acquire)
    }

    fn mark(&self) {
        self.closed.store(true, Ordering::Release);
    }

    /// 기다리는 쓰기를 끊는다 — 몇 번을 불러도 된다. POSIX 는 할 일이 없다(기다리는 쓰기가 `poll` 사이마다 닫힘을 본다). Windows 는 지금 쓰는
    /// 스레드의 동기 파이프 쓰기를 취소한다. 그 스레드가 파이프에 들어가기 직전이면 취소가 빗나가므로 닫기는 쓰기 끝을 잡을 때까지 이것을
    /// 되풀이한다(`drop_writer_by`).
    fn cancel_write(&self) {
        #[cfg(windows)]
        {
            let writing = self.writing.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(thread) = *writing {
                // SAFETY: 쓰는 스레드는 이 잠금을 지나야 자기 칸을 비우고 쓰기를 떠난다 — 잠금을 쥔 동안 그 핸들은 살아 있고, 그 스레드가 다른
                // 입출력을 시작하지도 않는다
                unsafe { windows_sys::Win32::System::IO::CancelSynchronousIo(thread.0) };
            }
        }
    }
}

/// 지금 스레드의 진짜 핸들(Windows) — `GetCurrentThread` 의 가짜 핸들은 다른 스레드가 쓸 수 없어 스레드마다 하나씩 복제해 둔다. 스레드가 끝나면 닫힌다.
#[cfg(windows)]
struct OwnThread(windows_sys::Win32::Foundation::HANDLE);

#[cfg(windows)]
impl Drop for OwnThread {
    fn drop(&mut self) {
        // SAFETY: 이 스레드가 복제해 혼자 쥔 핸들이다
        unsafe { windows_sys::Win32::Foundation::CloseHandle(self.0) };
    }
}

#[cfg(windows)]
thread_local! {
    static THIS_THREAD: Option<OwnThread> = {
        use windows_sys::Win32::Foundation::{DUPLICATE_SAME_ACCESS, DuplicateHandle};
        use windows_sys::Win32::System::Threading::{GetCurrentProcess, GetCurrentThread};
        let mut real = std::ptr::null_mut();
        // SAFETY: 이 프로세스 안에서 지금 스레드의 가짜 핸들을 진짜 핸들로 복제한다
        let ok = unsafe { DuplicateHandle(GetCurrentProcess(), GetCurrentThread(), GetCurrentProcess(), &mut real, 0, 0, DUPLICATE_SAME_ACCESS) };
        (ok != 0).then_some(OwnThread(real))
    };
}

/// 다른 스레드가 잠깐 빌려 쓰는 스레드 핸들 값(Windows) — 그 스레드가 `Closing::writing` 에 적어 둔 동안만 쓴다.
#[cfg(windows)]
#[derive(Clone, Copy)]
struct ThreadRef(windows_sys::Win32::Foundation::HANDLE);

// SAFETY: 커널 객체의 핸들 값이다 — 쓰는 동안 그 스레드가 살아 있음은 `Closing::cancel_write` 의 잠금이 보장한다
#[cfg(windows)]
unsafe impl Send for ThreadRef {}

/// PTY 세션 하나 — 여러 곳이 `Arc` 로 나눠 쓰고 메서드는 모두 `&self` 다. 마지막 손잡이를 떨어뜨리면 자식과 그 job 을 끝내고 거둔다.
pub struct PtySession {
    pub id: String,
    pub argv: Vec<String>,
    pub pid: Option<u32>,
    inner: Arc<Inner>,
    reader: Mutex<Option<std::thread::JoinHandle<()>>>,
    /// 커서 질의의 답을 쓰는 일꾼 — 읽기 스레드가 끝나면 함께 끝난다.
    answerer: Mutex<Option<std::thread::JoinHandle<()>>>,
    /// 이 세션의 프로세스 나무 — 만들지 못했으면(오래된 Windows 의 겹친 job 따위) 없고, 그때는 직접 자식만 끝낸다.
    job: Option<JobObject>,
}

/// 띄운 직후부터 세션이 자식을 넘겨받을 때까지 자식을 쥔다 — 그 사이의 준비가 실패해 떨어지면 자식을 끝내고 거둔다.
struct ChildGuard(Option<Box<dyn Child + Send + Sync>>);

impl ChildGuard {
    fn child(&self) -> &(dyn Child + Send + Sync) {
        self.0.as_deref().expect("the guard holds the child until it is handed over")
    }

    fn hand_over(mut self) -> Box<dyn Child + Send + Sync> {
        self.0.take().expect("the guard holds the child until it is handed over")
    }
}

impl Drop for ChildGuard {
    fn drop(&mut self) {
        if let Some(mut child) = self.0.take() {
            let _ = child.kill();
            reap(child.as_mut(), Instant::now() + REAP_GRACE);
        }
    }
}

/// `deadline` 까지 자식을 거둔다 — 거뒀으면 종료 코드.
fn reap(child: &mut (dyn Child + Send + Sync), deadline: Instant) -> Option<u32> {
    loop {
        if let Ok(Some(status)) = child.try_wait() {
            return Some(status.exit_code());
        }
        if Instant::now() >= deadline {
            return None;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// 나눠 쓰는 자식을 `deadline` 까지 거둔다 — 잠금은 한 번 재는 동안만 쥔다(그 사이 화면 읽기가 멈추지 않게).
fn reap_shared(child: &Mutex<Box<dyn Child + Send + Sync>>, deadline: Instant) -> Option<u32> {
    loop {
        if let Ok(Some(status)) = child.lock().unwrap_or_else(|e| e.into_inner()).try_wait() {
            return Some(status.exit_code());
        }
        if Instant::now() >= deadline {
            return None;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

#[derive(Debug, thiserror::Error)]
pub enum PtyError {
    #[error("the terminal could not start: {0}")]
    Spawn(String),
    #[error("the terminal has closed")]
    Closed,
    #[error("the terminal could not be written: {0}")]
    Io(#[from] std::io::Error),
}

fn default_shell() -> Vec<String> {
    if cfg!(windows) {
        vec![std::env::var("COMSPEC").unwrap_or_else(|_| "cmd.exe".into())]
    } else {
        vec![std::env::var("SHELL").unwrap_or_else(|_| "/bin/sh".into())]
    }
}

impl PtySession {
    /// 세션 하나를 띄운다. 자식이 뜬 뒤의 준비(읽기 · 쓰기 끝, 읽기 스레드)가 실패하면 자식과 그 job 을 끝내고 거둔 뒤 오류를 돌려준다.
    pub fn spawn(spec: SpawnSpec) -> Result<PtySession, PtyError> {
        let (cols, rows) = clamp(spec.cols.unwrap_or(DEFAULT_COLS), spec.rows.unwrap_or(DEFAULT_ROWS));
        let argv = if spec.argv.is_empty() { default_shell() } else { spec.argv.clone() };
        let pty = native_pty_system();
        let pair = pty.openpty(PtySize { rows, cols, pixel_width: 0, pixel_height: 0 }).map_err(|e| PtyError::Spawn(e.to_string()))?;
        let mut cmd = CommandBuilder::new(&argv[0]);
        cmd.args(&argv[1..]);
        cmd.env_clear();
        let base = spec.env_base.clone().unwrap_or_else(|| std::env::vars().collect());
        for (k, v) in clean_env(base, &spec.strip_names) {
            cmd.env(k, v);
        }
        // 덧붙이는 값도 같은 규칙을 지난다 — 걷은 이름(자격 꼴 · Nabla 의 비공개 이름 · 세션 표지 …)을 이 길로 다시 싣지 못한다
        for (k, v) in clean_env(spec.env_extra.iter().cloned(), &spec.strip_names) {
            cmd.env(k, v);
        }
        if let Some(cwd) = &spec.cwd {
            cmd.cwd(cwd);
        }
        let guard = ChildGuard(Some(pair.slave.spawn_command(cmd).map_err(|e| PtyError::Spawn(e.to_string()))?));
        drop(pair.slave);
        let pid = guard.child().process_id();
        // job 을 만들지 못하거나 넣지 못해도(이미 끝난 자식 따위) 세션은 선다 — 닫기 · 떨어뜨리기가 직접 자식을 끝낸다
        let job = JobObject::new_kill_on_close().ok().filter(|job| pid.is_some_and(|pid| job.assign_pid(pid).is_ok()));
        let closing = Arc::new(Closing::default());
        let (reader, writer) = terminal_ends(pair.master.as_ref(), &closing)?;
        let (stream, _) = broadcast::channel(STREAM_CAPACITY);
        let inner = Arc::new(Inner {
            child: Mutex::new(guard.hand_over()),
            master: Mutex::new(Some(pair.master)),
            writer: Mutex::new(Some(writer)),
            parser: Mutex::new(vt100::Parser::new(rows, cols, SCROLLBACK_LINES)),
            size: Mutex::new((cols, rows)),
            stream,
            bytes: AtomicU64::new(0),
            exit: Mutex::new(None),
            closing,
        });
        // 여기부터는 세션이 자식을 쥔다 — 일꾼 · 읽기 스레드를 못 띄우고 돌아가면 세션의 `Drop` 이 닫는다
        let session = PtySession {
            id: format!("pty_{}", uuid::Uuid::new_v4().simple()),
            argv,
            pid,
            inner,
            reader: Mutex::new(None),
            answerer: Mutex::new(None),
            job,
        };
        let (replies, queries) = mpsc::sync_channel(REPLY_QUEUE);
        let answer = session.inner.clone();
        let answerer = std::thread::Builder::new()
            .name("nabla-pty-answers".into())
            .spawn(move || answer_queries(queries, answer))
            .map_err(|e| PtyError::Spawn(e.to_string()))?;
        *session.answerer.lock().unwrap_or_else(|e| e.into_inner()) = Some(answerer);
        let pump = session.inner.clone();
        let reader = std::thread::Builder::new()
            .name("nabla-pty-reader".into())
            .spawn(move || pump_output(reader, pump, replies))
            .map_err(|e| PtyError::Spawn(e.to_string()))?;
        *session.reader.lock().unwrap_or_else(|e| e.into_inner()) = Some(reader);
        Ok(session)
    }

    /// 입력을 쓴다 — 자식이 읽지 않아 터미널의 입력 버퍼가 차면 기다린다(쓰기 잠금만 쥔다). 비동기 쪽은 이벤트 루프 밖(`spawn_blocking`)에서
    /// 부른다. 닫기는 이 잠금 없이 닫힘을 표시하고 자식을 끝내며, 기다리던 쓰기는 그 표시를 보고 곧 `Closed` 로 돌아온다. 닫힌 뒤의 쓰기는
    /// 언제나 거절된다 — 닫기가 쓰기 끝을 떨어뜨리기 전이어도 그렇다.
    pub fn write(&self, data: &[u8]) -> Result<(), PtyError> {
        let mut writer = self.inner.writer.lock().unwrap_or_else(|e| e.into_inner());
        if self.is_closed() {
            // 닫기가 이 잠금을 못 잡고 지나갔으면(그동안 쓰기가 쥐고 있었다) 쓰기 끝은 여기서 떨어뜨린다
            writer.take();
            return Err(PtyError::Closed);
        }
        let w = writer.as_mut().ok_or(PtyError::Closed)?;
        match w.write_all(data).and_then(|()| w.flush()) {
            Ok(()) => Ok(()),
            Err(_) if self.is_closed() => {
                writer.take();
                Err(PtyError::Closed)
            }
            Err(e) => Err(e.into()),
        }
    }

    fn is_closed(&self) -> bool {
        self.inner.closing.is_closed()
    }

    pub fn resize(&self, cols: u16, rows: u16) -> Result<(u16, u16), PtyError> {
        let (cols, rows) = clamp(cols, rows);
        let master = self.inner.master.lock().unwrap_or_else(|e| e.into_inner());
        let m = master.as_ref().ok_or(PtyError::Closed)?;
        m.resize(PtySize { rows, cols, pixel_width: 0, pixel_height: 0 }).map_err(|e| PtyError::Spawn(e.to_string()))?;
        self.inner.parser.lock().unwrap_or_else(|e| e.into_inner()).set_size(rows, cols);
        *self.inner.size.lock().unwrap_or_else(|e| e.into_inner()) = (cols, rows);
        Ok((cols, rows))
    }

    /// 출력 구독 — 이 뒤에 오는 바이트 조각을 받는다. 앞의 화면은 `snapshot` 으로 맞춘다.
    pub fn subscribe(&self) -> broadcast::Receiver<Arc<[u8]>> {
        self.inner.stream.subscribe()
    }

    pub fn exit_code(&self) -> Option<u32> {
        if let Some(code) = *self.inner.exit.lock().unwrap_or_else(|e| e.into_inner()) {
            return Some(code);
        }
        let status = self.inner.child.lock().unwrap_or_else(|e| e.into_inner()).try_wait().ok().flatten()?;
        let code = status.exit_code();
        *self.inner.exit.lock().unwrap_or_else(|e| e.into_inner()) = Some(code);
        Some(code)
    }

    pub fn snapshot(&self) -> ScreenSnapshot {
        let exited = self.exit_code();
        let parser = self.inner.parser.lock().unwrap_or_else(|e| e.into_inner());
        let screen = parser.screen();
        let (cols, rows) = *self.inner.size.lock().unwrap_or_else(|e| e.into_inner());
        ScreenSnapshot {
            id: self.id.clone(),
            pid: self.pid,
            cols,
            rows,
            text: screen.contents(),
            cursor: screen.cursor_position(),
            alternate: screen.alternate_screen(),
            exited,
            bytes: self.inner.bytes.load(Ordering::Relaxed),
        }
    }

    /// 화면에 `needle` 이 나타날 때까지 기다린다 — 시험과 대기 라우트의 자리다.
    pub fn wait_for_text(&self, needle: &str, within: Duration) -> bool {
        let deadline = Instant::now() + within;
        while Instant::now() < deadline {
            if self.snapshot().text.contains(needle) {
                return true;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        false
    }

    /// 끝내라고만 한다(기다리지 않는다) — 이 세션의 job 을 끝내 손주까지 보내고, 직접 자식도 끝낸다. 쓰기 잠금은 쥐지 않는다.
    pub fn kill(&self) {
        // job 을 먼저 끝낸다 — 자식을 거두기 전이라 POSIX 의 그룹 번호가 아직 이 세션의 것이다
        if let Some(job) = &self.job {
            let _ = job.terminate();
        }
        let mut child = self.inner.child.lock().unwrap_or_else(|e| e.into_inner());
        if child.try_wait().ok().flatten().is_none() {
            let _ = child.kill();
        }
    }

    /// 자식을 끝내고 거둔다 — 이미 끝났으면 종료 코드만 읽는다. ConPTY 를 닫아 읽기 스레드가 EOF 로 끝나게 한다. 두 번 불러도 된다.
    pub fn close(&self) -> Option<u32> {
        self.close_by(Instant::now() + REAP_GRACE)
    }

    /// 닫기의 앞 절반 — 닫힘을 세우고, 기다리는 쓰기를 끊고, job · 자식을 끝내라고만 한다(기다리지 않는다). 여러 세션을 한 번에 닫을 때
    /// 먼저 모두에게 부르고 그다음에 거두면(`close_by`) 기다림이 세션 수만큼 늘지 않는다. 몇 번을 불러도 된다.
    fn start_closing(&self) {
        self.inner.closing.mark();
        self.inner.closing.cancel_write();
        self.kill();
    }

    /// `close` 와 같되 무엇도 `deadline` 너머로 기다리지 않는다 — 자식 거두기, 막힌 쓰기가 쥔 쓰기 끝, 읽기 스레드와 답 일꾼 모두.
    pub fn close_by(&self, deadline: Instant) -> Option<u32> {
        self.start_closing();
        let code = reap_shared(&self.inner.child, deadline);
        if code.is_some() {
            *self.inner.exit.lock().unwrap_or_else(|e| e.into_inner()) = code;
        }
        // 쓰기 끝을 먼저 떨어뜨린다 — 기다리던 쓰기는 닫힘 표시 · 취소로 곧 돌아온다. 그다음 터미널을 닫아 읽기 스레드가 EOF 를 받게 한다
        self.drop_writer_by(deadline);
        self.inner.master.lock().unwrap_or_else(|e| e.into_inner()).take();
        join_by(&self.reader, deadline);
        join_by(&self.answerer, deadline);
        code
    }

    /// 쓰기 끝을 떨어뜨린다 — 쓰기가 그 잠금을 쥐고 있으면 그 쓰기를 거듭 끊으며 `deadline` 까지만 기다리고, 넘기면 그대로 둔다(그 쓰기는
    /// 닫힘을 보고 돌아오며 쓰기 끝을 스스로 떨어뜨린다, `write`). 닫기가 쓰기를 기다리지 않는 것이 이 자리의 뜻이다.
    fn drop_writer_by(&self, deadline: Instant) {
        loop {
            match self.inner.writer.try_lock() {
                Ok(mut writer) => {
                    writer.take();
                    return;
                }
                Err(TryLockError::Poisoned(poisoned)) => {
                    poisoned.into_inner().take();
                    return;
                }
                Err(TryLockError::WouldBlock) if Instant::now() < deadline => {
                    // 첫 취소는 쓰기가 파이프에 들어가기 직전이라 빗나갔을 수 있다
                    self.inner.closing.cancel_write();
                    std::thread::sleep(Duration::from_millis(10));
                }
                Err(TryLockError::WouldBlock) => return,
            }
        }
    }

    pub fn is_reader_done(&self) -> bool {
        self.reader.lock().unwrap_or_else(|e| e.into_inner()).as_ref().is_none_or(|r| r.is_finished())
    }
}

impl Drop for PtySession {
    fn drop(&mut self) {
        self.close();
    }
}

/// 터미널의 읽기 끝과 쓰기 끝.
type Ends = (Box<dyn Read + Send>, Box<dyn Write + Send>);

fn closed_error() -> io::Error {
    io::Error::new(io::ErrorKind::BrokenPipe, "the terminal has closed")
}

/// 읽기 · 쓰기 끝을 만든다 — 닫기가 닫힘을 표시하면 기다리던 쓰기가 곧 돌아오는 꼴로 감싼다.
///
/// POSIX 는 커널에 맡길 수 없다. pty 의 master 는 slave 의 열림 하나를 쥐고 있어 자식이 모두 끝나도 master 쓰기가 `EIO` 를 받지 않고, 진행 중인
/// 쓰기가 그 열린 파일 설명을 붙들어 master 도 풀리지 않는다 — 막힌 쓰기는 영원히 돌아오지 않는다. 그래서 master 를 복제한 두 끝을 비차단으로
/// 두고(`O_NONBLOCK` 은 열린 파일 설명 하나에 걸려 master 와 두 복제가 함께 바뀐다) 준비될 때까지 짧게 `poll` 하며 닫힘을 다시 본다(`PollEnd`).
#[cfg(unix)]
fn terminal_ends(master: &(dyn MasterPty + Send), closing: &Arc<Closing>) -> Result<Ends, PtyError> {
    use std::os::fd::{AsRawFd, BorrowedFd};
    let failed = |e: io::Error| PtyError::Spawn(e.to_string());
    let raw = master.as_raw_fd().ok_or_else(|| PtyError::Spawn("the terminal has no descriptor".into()))?;
    // SAFETY: `master` 가 살아 있는 동안만 빌리고 곧바로 복제해 제 것으로 쥔다(복제는 `FD_CLOEXEC` 다)
    let borrowed = unsafe { BorrowedFd::borrow_raw(raw) };
    let read = std::fs::File::from(borrowed.try_clone_to_owned().map_err(failed)?);
    let write = std::fs::File::from(borrowed.try_clone_to_owned().map_err(failed)?);
    // SAFETY: 우리가 쥔 설명자의 상태 표지만 바꾼다
    let flags = unsafe { libc::fcntl(read.as_raw_fd(), libc::F_GETFL) };
    if flags < 0 || unsafe { libc::fcntl(read.as_raw_fd(), libc::F_SETFL, flags | libc::O_NONBLOCK) } < 0 {
        return Err(failed(io::Error::last_os_error()));
    }
    Ok((Box::new(PollEnd { file: read, closing: closing.clone() }), Box::new(PollEnd { file: write, closing: closing.clone() })))
}

/// Windows 의 입력 파이프 쓰기는 동기 `WriteFile` 이라 한 번 막히면 조각을 나눠도 끊기지 않는다 — conhost 가 입력을 읽지 않으면(출력이 비워지지
/// 않는 동안이 그렇다) 막힌다. 그래서 쓰는 동안 자기 스레드를 적어 두고 닫기가 그 쓰기를 취소한다(`SliceEnd`, `Closing::cancel_write`). 읽기 끝은
/// 그대로 둔다 — ConPTY 를 닫는 동안에도 출력을 비워야 닫기가 막히지 않는다.
#[cfg(windows)]
fn terminal_ends(master: &(dyn MasterPty + Send), closing: &Arc<Closing>) -> Result<Ends, PtyError> {
    let reader = master.try_clone_reader().map_err(|e| PtyError::Spawn(e.to_string()))?;
    let writer = master.take_writer().map_err(|e| PtyError::Spawn(e.to_string()))?;
    Ok((reader, Box::new(SliceEnd { end: writer, closing: closing.clone() })))
}

/// POSIX 의 터미널 끝 하나 — 비차단 설명자를 준비될 때까지 `POLL_SLICE_MS` 씩 `poll` 하며 기다리고, 그 사이마다 닫힘을 본다.
#[cfg(unix)]
struct PollEnd {
    file: std::fs::File,
    closing: Arc<Closing>,
}

#[cfg(unix)]
impl PollEnd {
    /// 준비되거나 잠깐이 지날 때까지 기다린다 — 상대 끝이 끊겼으면(`POLLHUP` 따위) 참이다.
    fn wait(&self, events: libc::c_short) -> bool {
        use std::os::fd::AsRawFd;
        let mut fd = libc::pollfd { fd: self.file.as_raw_fd(), events, revents: 0 };
        // SAFETY: 우리가 쥔 설명자 하나를 잰다
        let ready = unsafe { libc::poll(&mut fd, 1, POLL_SLICE_MS) };
        ready > 0 && fd.revents & (libc::POLLHUP | libc::POLLERR | libc::POLLNVAL) != 0
    }
}

#[cfg(unix)]
impl Read for PollEnd {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let mut hung = false;
        loop {
            if self.closing.is_closed() {
                return Ok(0);
            }
            match self.file.read(buf) {
                // 끊겼다고 들은 뒤에도 읽을 것이 없으면 끝이다 — 남은 출력은 그 사이의 읽기가 다 가져갔다
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                    if hung {
                        return Ok(0);
                    }
                    hung = self.wait(libc::POLLIN);
                }
                Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
                other => return other,
            }
        }
    }
}

#[cfg(unix)]
impl Write for PollEnd {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        loop {
            if self.closing.is_closed() {
                return Err(closed_error());
            }
            match self.file.write(buf) {
                // 상대 끝이 끊겼으면 이 입력을 읽을 쪽이 없다 — 기다리지 않는다(기다리면 `poll` 이 곧바로 돌아와 헛돈다)
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                    if self.wait(libc::POLLOUT) {
                        return Err(io::Error::new(io::ErrorKind::BrokenPipe, "the terminal has hung up"));
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
                other => return other,
            }
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Windows 의 쓰기 끝 — ConPTY 의 입력 파이프에 `WRITE_SLICE` 씩 쓴다. 조각마다 닫힘을 먼저 보고, 쓰는 동안은 자기 스레드를 적어 둔다.
#[cfg(windows)]
struct SliceEnd {
    end: Box<dyn Write + Send>,
    closing: Arc<Closing>,
}

#[cfg(windows)]
impl Write for SliceEnd {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let slice = &buf[..buf.len().min(WRITE_SLICE)];
        let me = THIS_THREAD.try_with(|t| t.as_ref().map(|t| ThreadRef(t.0))).ok().flatten();
        {
            let mut writing = self.closing.writing.lock().unwrap_or_else(|e| e.into_inner());
            // 닫힘은 이 잠금 안에서 본다 — 닫기가 표시한 뒤로는 새 쓰기가 시작되지 않고, 이미 적힌 쓰기는 닫기가 취소한다
            if self.closing.is_closed() {
                return Err(closed_error());
            }
            *writing = me;
        }
        let result = self.end.write(slice);
        *self.closing.writing.lock().unwrap_or_else(|e| e.into_inner()) = None;
        match result {
            // 닫기가 취소한 쓰기(`ERROR_OPERATION_ABORTED`)든 conhost 가 끝나 깨진 파이프든, 닫힌 뒤라면 닫힌 터미널이다
            Err(_) if self.closing.is_closed() => Err(closed_error()),
            other => other,
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        self.end.flush()
    }
}

/// 스레드를 `deadline` 까지 기다려 거둔다 — 넘기면 그대로 둔다(그 스레드는 제 끝을 만나면 스스로 끝난다).
fn join_by(slot: &Mutex<Option<std::thread::JoinHandle<()>>>, deadline: Instant) {
    let Some(thread) = slot.lock().unwrap_or_else(|e| e.into_inner()).take() else { return };
    while !thread.is_finished() && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(10));
    }
    if thread.is_finished() {
        let _ = thread.join();
    }
}

/// 커서 위치 질의의 답을 쓰는 일꾼 — 읽기 스레드 대신 입력 쪽을 기다린다. 읽기 스레드가 끝나면(보내는 쪽이 떨어지면) 함께 끝나고, 닫힌 뒤에는
/// 쓰지 않는다. 입력 쪽이 막혀 있으면 이 일꾼만 기다리고 출력은 계속 흐른다.
fn answer_queries(queries: mpsc::Receiver<Vec<u8>>, inner: Arc<Inner>) {
    for reply in queries {
        let mut writer = inner.writer.lock().unwrap_or_else(|e| e.into_inner());
        if inner.closing.is_closed() {
            return;
        }
        if let Some(w) = writer.as_mut() {
            let _ = w.write_all(&reply).and_then(|()| w.flush());
        }
    }
}

fn pump_output(mut reader: Box<dyn Read + Send>, inner: Arc<Inner>, replies: mpsc::SyncSender<Vec<u8>>) {
    let mut buf = vec![0u8; 16 * 1024];
    loop {
        match reader.read(&mut buf) {
            Ok(0) | Err(_) => break,
            Ok(n) => {
                let chunk: Arc<[u8]> = Arc::from(&buf[..n]);
                let cursor = {
                    let mut parser = inner.parser.lock().unwrap_or_else(|e| e.into_inner());
                    parser.process(&chunk);
                    parser.screen().cursor_position()
                };
                // 커서 위치 질의(DSR, `ESC[6n`)에는 터미널처럼 답한다 — ConPTY 는 `PSEUDOCONSOLE_INHERIT_CURSOR` 로 띄우면 시작할 때 묻고 답을 기다린다.
                // 답은 일꾼에게 넘기기만 하고 쓰지 않는다(모듈 머리의 「읽기 스레드는 쓰지 않는다」). 일꾼이 밀려 있으면 이 답은 버린다
                if chunk.windows(4).any(|w| w == b"\x1b[6n") {
                    let _ = replies.try_send(format!("\x1b[{};{}R", cursor.0 + 1, cursor.1 + 1).into_bytes());
                }
                inner.bytes.fetch_add(n as u64, Ordering::Relaxed);
                let _ = inner.stream.send(chunk);
            }
        }
    }
}

/// 세션 묶음 — 데몬이 하나를 두고 id 로 찾는다. 떨어뜨리면 모든 세션을 닫는다. 세션은 바깥 잠금 없이 나눠 준다(모듈 머리의 까닭).
#[derive(Default)]
pub struct PtyManager {
    sessions: Mutex<HashMap<String, Arc<PtySession>>>,
    /// 자식에게 넘기지 않을 이름 — 언제나 비밀인 이름(`ALWAYS_PRIVATE`)에 띄운 쪽이 넘긴 이름(`.env` · 키링이 올린 이름)을 더한 것이다. 세션마다
    /// `strip_names` 에 붙는다. 부르는 쪽이 빠뜨릴 수 없게 여기 두고, 비는 일이 없다(파이썬 `env.nabla_env_names` 와 같은 모양).
    private_env: Vec<String>,
}

impl PtyManager {
    pub fn new(private_env: Vec<String>) -> Self {
        let mut names: Vec<String> = ALWAYS_PRIVATE.iter().map(|n| (*n).to_owned()).collect();
        for name in private_env {
            if !names.iter().any(|n| n.eq_ignore_ascii_case(&name)) {
                names.push(name);
            }
        }
        PtyManager { sessions: Mutex::new(HashMap::new()), private_env: names }
    }

    pub fn private_env(&self) -> &[String] {
        &self.private_env
    }

    pub fn spawn(&self, mut spec: SpawnSpec) -> Result<Arc<PtySession>, PtyError> {
        spec.strip_names.extend(self.private_env.iter().cloned());
        let session = Arc::new(PtySession::spawn(spec)?);
        self.sessions.lock().unwrap_or_else(|e| e.into_inner()).insert(session.id.clone(), session.clone());
        Ok(session)
    }

    pub fn get(&self, id: &str) -> Option<Arc<PtySession>> {
        self.sessions.lock().unwrap_or_else(|e| e.into_inner()).get(id).cloned()
    }

    pub fn list(&self) -> Vec<ScreenSnapshot> {
        let handles: Vec<_> = self.sessions.lock().unwrap_or_else(|e| e.into_inner()).values().cloned().collect();
        handles.iter().map(|h| h.snapshot()).collect()
    }

    pub fn close(&self, id: &str) -> Option<Option<u32>> {
        let handle = self.sessions.lock().unwrap_or_else(|e| e.into_inner()).remove(id)?;
        Some(handle.close())
    }

    /// 모두 닫는다 — 먼저 모두에게 끝내라고 하고(`kill`) 그다음 한 기한(`REAP_GRACE`) 안에서 거둔다. 세션이 많아도, 막힌 쓰기가 있어도 기다림은
    /// 그 한 번을 넘지 않는다.
    pub fn close_all(&self) {
        let all: Vec<_> = self.sessions.lock().unwrap_or_else(|e| e.into_inner()).drain().map(|(_, h)| h).collect();
        for handle in &all {
            handle.start_closing();
        }
        let deadline = Instant::now() + REAP_GRACE;
        for handle in all {
            handle.close_by(deadline);
        }
    }
}

impl Drop for PtyManager {
    fn drop(&mut self) {
        self.close_all();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::{process_alive, stopped_growing};

    fn shell_echo(text: &str) -> Vec<String> {
        if cfg!(windows) {
            vec!["cmd.exe".into(), "/C".into(), format!("echo {text}")]
        } else {
            vec!["/bin/sh".into(), "-c".into(), format!("echo {text}")]
        }
    }

    #[test]
    fn secrets_and_session_markers_are_stripped() {
        let base = vec![
            ("PATH".to_string(), "/usr/bin".to_string()),
            ("OPENAI_API_KEY".into(), "x".into()),
            ("GITHUB_TOKEN".into(), "x".into()),
            ("NABLA_API_TOKEN".into(), "x".into()),
            ("nabla_database_url".into(), "x".into()),
            ("PGPASSWORD".into(), "x".into()),
            ("REDIS_URL".into(), "redis://user:pass@host:6379".into()),
            ("HOMEPAGE_URL".into(), "https://example.com/a@b".into()),
            ("CLAUDE_CODE_SESSION_ID".into(), "x".into()),
            ("CLAUDE_CODE_GIT_BASH_PATH".into(), "C:/git/bash.exe".into()),
            ("GIT_CONFIG_KEY_0".into(), "http.extraHeader".into()),
            ("FROM_DOTENV".into(), "x".into()),
            ("NOTIFY_OPS_URL".into(), "https://hooks.example/abc".into()),
            ("wake_pa_previous".into(), "x".into()),
            ("NABLAD_STRIP_ENV".into(), "FROM_DOTENV".into()),
            ("HTTPS_PROXY".into(), "http://proxy:8080".into()),
        ];
        let kept: Vec<String> = clean_env(base, &["FROM_DOTENV".into()]).into_iter().map(|(k, _)| k).collect();
        assert_eq!(kept, ["PATH", "HOMEPAGE_URL", "CLAUDE_CODE_GIT_BASH_PATH", "HTTPS_PROXY"]);
    }

    #[test]
    fn a_command_runs_and_its_output_reaches_the_screen() {
        let session = PtySession::spawn(SpawnSpec { argv: shell_echo("hello-from-pty"), ..Default::default() }).unwrap();
        assert!(session.wait_for_text("hello-from-pty", Duration::from_secs(15)), "{}", session.snapshot().text);
        session.close();
        assert!(session.is_reader_done(), "the reader thread ends with the session");
    }

    #[test]
    fn the_child_never_sees_a_stripped_variable() {
        let mut base: Vec<(String, String)> = std::env::vars().collect();
        base.push(("LEAKY_API_KEY".into(), "do-not-leak".into()));
        base.push(("VISIBLE_SETTING".into(), "shown".into()));
        let argv = if cfg!(windows) {
            vec!["cmd.exe".into(), "/C".into(), "echo [%LEAKY_API_KEY%][%VISIBLE_SETTING%]".into()]
        } else {
            vec!["/bin/sh".into(), "-c".into(), "echo \"[${LEAKY_API_KEY}][${VISIBLE_SETTING}]\"".into()]
        };
        let session = PtySession::spawn(SpawnSpec { argv, env_base: Some(base), ..Default::default() }).unwrap();
        assert!(session.wait_for_text("shown]", Duration::from_secs(15)), "{}", session.snapshot().text);
        let text = session.snapshot().text;
        assert!(!text.contains("do-not-leak"), "{text}");
    }

    #[test]
    fn an_interactive_shell_takes_input_resizes_and_streams() {
        let manager = PtyManager::new(Vec::new());
        let handle = manager.spawn(SpawnSpec { cols: Some(90), rows: Some(20), ..Default::default() }).unwrap();
        let mut stream = handle.subscribe();
        let id = handle.id.clone();
        handle.write(b"echo marker-42\r").unwrap();
        assert!(handle.wait_for_text("marker-42", Duration::from_secs(15)));
        let mut seen = Vec::new();
        while let Ok(chunk) = stream.try_recv() {
            seen.extend_from_slice(&chunk);
        }
        assert!(!seen.is_empty(), "subscribers receive the raw output");
        assert_eq!(handle.resize(2000, 2).unwrap(), (MAX_COLS, 5), "sizes are clamped");
        let snap = handle.snapshot();
        assert_eq!((snap.cols, snap.rows), (MAX_COLS, 5));
        assert_eq!(manager.list().len(), 1);
        assert!(manager.close(&id).is_some());
        assert!(manager.get(&id).is_none());
        assert!(handle.write(b"late").is_err(), "a closed session refuses input");
    }

    #[test]
    fn dropping_the_manager_reaps_every_shell() {
        let manager = PtyManager::new(Vec::new());
        let pids: Vec<u32> = (0..3).map(|_| manager.spawn(SpawnSpec::default()).unwrap().pid.unwrap()).collect();
        assert!(pids.iter().all(|pid| process_alive(*pid)));
        let started = Instant::now();
        drop(manager);
        assert!(pids.iter().all(|pid| !process_alive(*pid)), "no shell survives the manager");
        assert!(started.elapsed() < REAP_GRACE * 2, "closing many sessions waits once, not once per session");
    }

    #[test]
    fn closing_a_session_ends_the_processes_its_shell_started() {
        let dir = tempfile::tempdir().unwrap();
        let beat = dir.path().join("beat.txt");
        // 셸이 띄운 손주가 1초 남짓마다 한 줄을 쓴다. 손주는 터미널에서 떨어져 있다(Windows 는 숨은 새 콘솔, POSIX 는 SIGHUP 을 무시) — 그래서
        // ConPTY 를 닫거나 셸을 끝내는 것만으로는 끝나지 않고, 세션의 job 이 끝내야 파일이 자라기를 멈춘다
        let argv: Vec<String> = if cfg!(windows) {
            let start =
                "Start-Process -WindowStyle Hidden -FilePath ping -ArgumentList '-n','60','127.0.0.1' -RedirectStandardOutput beat.txt";
            vec![
                "powershell.exe".into(),
                "-NoProfile".into(),
                "-NonInteractive".into(),
                "-Command".into(),
                format!("{start}; Start-Sleep 60"),
            ]
        } else {
            vec![
                "/bin/sh".into(),
                "-c".into(),
                "nohup sh -c 'while :; do echo x >> beat.txt; sleep 0.2; done' >/dev/null 2>&1 & wait".into(),
            ]
        };
        let manager = PtyManager::new(Vec::new());
        let id = manager.spawn(SpawnSpec { argv, cwd: Some(dir.path().to_path_buf()), ..Default::default() }).unwrap().id.clone();
        let deadline = Instant::now() + Duration::from_secs(15);
        while std::fs::metadata(&beat).map(|m| m.len()).unwrap_or(0) == 0 && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(50));
        }
        assert!(std::fs::metadata(&beat).map(|m| m.len()).unwrap_or(0) > 0, "the grandchild started writing");
        assert!(manager.close(&id).is_some());
        std::thread::sleep(Duration::from_millis(300));
        assert!(stopped_growing(&beat, Duration::from_millis(2500)), "the grandchild ended with its session");
    }

    #[test]
    fn an_abandoned_start_kills_and_reaps_the_child_it_spawned() {
        let pair = native_pty_system().openpty(PtySize { rows: 24, cols: 80, pixel_width: 0, pixel_height: 0 }).unwrap();
        let mut cmd = if cfg!(windows) { CommandBuilder::new("ping") } else { CommandBuilder::new("sleep") };
        if cfg!(windows) {
            cmd.args(["-n", "60", "127.0.0.1"]);
        } else {
            cmd.arg("60");
        }
        let guard = ChildGuard(Some(pair.slave.spawn_command(cmd).unwrap()));
        let pid = guard.child().process_id().unwrap();
        assert!(process_alive(pid));
        drop(guard);
        assert!(!process_alive(pid), "the guard ended the child when the start was abandoned");
    }

    #[test]
    fn the_launchers_private_names_reach_every_session() {
        let mut base: Vec<(String, String)> = std::env::vars().collect();
        base.push(("FROM_DOTENV".into(), "do-not-leak".into()));
        base.push(("NOTIFY_OPS_URL".into(), "https://hooks.example/abc".into()));
        base.push(("VISIBLE_SETTING".into(), "shown".into()));
        let argv: Vec<String> = if cfg!(windows) {
            vec!["cmd.exe".into(), "/C".into(), "echo [%FROM_DOTENV%][%NOTIFY_OPS_URL%][%VISIBLE_SETTING%]".into()]
        } else {
            vec!["/bin/sh".into(), "-c".into(), "echo \"[${FROM_DOTENV}][${NOTIFY_OPS_URL}][${VISIBLE_SETTING}]\"".into()]
        };
        assert!(PtyManager::new(Vec::new()).private_env().iter().any(|n| n == "NABLA_API_TOKEN"), "the list is never empty");
        let manager = PtyManager::new(vec!["FROM_DOTENV".into(), "nabla_api_token".into()]);
        assert_eq!(manager.private_env().len(), ALWAYS_PRIVATE.len() + 1, "names are kept once, without case");
        let session = manager.spawn(SpawnSpec { argv, env_base: Some(base), ..Default::default() }).unwrap();
        assert!(session.wait_for_text("shown]", Duration::from_secs(15)), "{}", session.snapshot().text);
        let text = session.snapshot().text;
        assert!(!text.contains("do-not-leak"), "a name the launcher listed is stripped even though the request named none: {text}");
        assert!(!text.contains("hooks.example"), "notification channel secrets are stripped by their prefix: {text}");
    }

    #[test]
    fn extra_environment_cannot_bring_a_stripped_name_back() {
        let argv: Vec<String> = if cfg!(windows) {
            vec!["cmd.exe".into(), "/C".into(), "echo [%SNEAKY_TOKEN%][%NABLA_API_TOKEN%][%FROM_DOTENV%][%VISIBLE_EXTRA%]".into()]
        } else {
            vec!["/bin/sh".into(), "-c".into(), "echo \"[${SNEAKY_TOKEN}][${NABLA_API_TOKEN}][${FROM_DOTENV}][${VISIBLE_EXTRA}]\"".into()]
        };
        let env_extra = vec![
            ("SNEAKY_TOKEN".to_string(), "leak-one".to_string()),
            ("NABLA_API_TOKEN".into(), "leak-two".into()),
            ("FROM_DOTENV".into(), "leak-three".into()),
            ("VISIBLE_EXTRA".into(), "shown".into()),
        ];
        let manager = PtyManager::new(vec!["FROM_DOTENV".into()]);
        let session = manager.spawn(SpawnSpec { argv, env_extra, ..Default::default() }).unwrap();
        assert!(session.wait_for_text("shown]", Duration::from_secs(15)), "{}", session.snapshot().text);
        let text = session.snapshot().text;
        assert!(!text.contains("leak-"), "the extra environment goes through the same rules: {text}");
    }

    #[test]
    fn closing_never_waits_for_a_stalled_write() {
        // 입력이 정말 막히게 한다. POSIX: raw 모드에서 입력을 읽지 않는 자식 — 읽기 버퍼와 tty 버퍼가 차면 쓰기가 막힌다(정규 모드는 넘치는 입력을
        // 버려 막히지 않는다). Windows: conhost 는 자식이 읽지 않는 입력도 제 버퍼로 계속 읽어 가지만(실측 초당 1 MB 안팎) 출력이 비워지지 않으면
        // 입력 읽기를 멈춘다(실측 3 초 동안 0 바이트) — 출력을 쏟는 자식을 두고 시험이 화면 해석기 잠금을 쥐어 읽기 스레드를 세운다
        let argv: Vec<String> = if cfg!(windows) {
            vec!["cmd".into(), "/c".into(), "for /L %i in (1,1,1000000) do @echo 0123456789012345678901234567890123456789".into()]
        } else {
            vec!["/bin/sh".into(), "-c".into(), "stty raw -echo; printf raw-ready; exec sleep 60".into()]
        };
        let manager = Arc::new(PtyManager::new(Vec::new()));
        let session = manager.spawn(SpawnSpec { argv, ..Default::default() }).unwrap();
        let pid = session.pid.unwrap();
        let ready = if cfg!(windows) { "0123456789" } else { "raw-ready" };
        assert!(session.wait_for_text(ready, Duration::from_secs(10)), "{}", session.snapshot().text);
        let stalled_output = cfg!(windows).then(|| session.inner.parser.lock().unwrap_or_else(|e| e.into_inner()));
        let writing = {
            let session = session.clone();
            std::thread::spawn(move || session.write(&vec![b'x'; 4 << 20]))
        };
        std::thread::sleep(Duration::from_millis(1000));
        assert!(!writing.is_finished(), "the write is really blocked before closing (otherwise this test proves nothing)");
        let started = Instant::now();
        let closing = {
            let manager = manager.clone();
            std::thread::spawn(move || manager.close_all())
        };
        // 막힌 쓰기는 닫기가 풀어야 한다 — Windows 에서는 출력이 아직 막혀 conhost 가 입력을 읽지 않는 동안에 풀려야 한다(닫기가 그 쓰기를 취소했다)
        while !writing.is_finished() && started.elapsed() < Duration::from_secs(2) {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(writing.is_finished(), "the close released the blocked write while the terminal was still stalled");
        drop(stalled_output);
        let bound = REAP_GRACE + Duration::from_secs(3);
        while !closing.is_finished() && started.elapsed() < bound {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(closing.is_finished(), "close_all returned within its bound while a write was blocked");
        assert!(!process_alive(pid), "the child ended without waiting for the write");
        assert!(matches!(writing.join().unwrap(), Err(PtyError::Closed)), "the released write reports a closed terminal");
        assert!(session.write(b"late").is_err(), "a closed session refuses input");
    }

    #[cfg(unix)]
    #[test]
    fn a_cursor_query_is_answered_even_when_the_input_side_is_busy_at_that_moment() {
        // 자식은 raw 로 바꾸고 잠깐 뒤 커서 위치를 묻고(시험이 그 사이 입력 쪽을 쥔다), 받은 답 여섯 바이트를 보이는 글로 찍는다
        let script = r#"stty raw -echo; sleep 0.5; printf 'Q\033[6n'; reply=$(dd bs=1 count=6 2>/dev/null); printf 'GOT[%s]' "$(printf %s "$reply" | tr '\033' E)"; exec sleep 30"#;
        let session =
            PtySession::spawn(SpawnSpec { argv: vec!["/bin/sh".into(), "-c".into(), script.into()], ..Default::default() }).unwrap();
        // 입력 쪽을 쥐고 있는다 — 질의가 오는 순간 다른 쓰기가 입력 쪽을 잡고 있는 것과 같다
        let busy = session.inner.writer.lock().unwrap();
        assert!(session.wait_for_text("Q", Duration::from_secs(10)), "the output kept flowing while the input side was busy");
        std::thread::sleep(Duration::from_millis(300));
        drop(busy);
        assert!(
            session.wait_for_text("GOT[E[1;2R]", Duration::from_secs(10)),
            "the reply waited for the input side instead of being dropped: {}",
            session.snapshot().text
        );
        session.close();
    }

    #[cfg(unix)]
    #[test]
    fn closing_releases_a_stalled_write_while_an_escaped_process_still_holds_the_terminal() {
        // `set -m` 은 `&` 작업에 새 그룹을 준다 — 그 손주는 닫기의 그룹 신호에 걸리지 않고 slave 를 쥔 채 남으므로 master 에 끊김이 오지 않고,
        // 커널은 막힌 쓰기를 끝내 풀어 주지 않는다. 그 쓰기를 푸는 것은 닫힘 표시뿐이다(손주는 제 `sleep` 이 끝나면 사라진다)
        let script = "set -m; stty raw -echo; sleep 15 & printf raw-ready; exec sleep 60";
        let session = Arc::new(
            PtySession::spawn(SpawnSpec { argv: vec!["/bin/sh".into(), "-c".into(), script.into()], ..Default::default() }).unwrap(),
        );
        assert!(session.wait_for_text("raw-ready", Duration::from_secs(10)), "{}", session.snapshot().text);
        let writing = {
            let session = session.clone();
            std::thread::spawn(move || session.write(&vec![b'x'; 4 << 20]))
        };
        std::thread::sleep(Duration::from_millis(500));
        assert!(!writing.is_finished(), "the write is really stalled before closing");
        let started = Instant::now();
        let closing = {
            let session = session.clone();
            std::thread::spawn(move || session.close())
        };
        let bound = REAP_GRACE + Duration::from_secs(3);
        while !(closing.is_finished() && writing.is_finished()) && started.elapsed() < bound {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(closing.is_finished(), "close returned within its bound");
        assert!(writing.is_finished(), "the stalled write was released by the close, not by the kernel");
        assert!(matches!(writing.join().unwrap(), Err(PtyError::Closed)), "the released write reports a closed terminal");
    }

    #[cfg(unix)]
    #[test]
    fn writing_to_a_terminal_nobody_holds_fails_instead_of_waiting() {
        // raw 로 바꾸고 곧 끝나는 자식 — 그 뒤로는 아무도 slave 를 쥐지 않아, 입력 버퍼가 차면 비워질 일이 없다
        let argv: Vec<String> = vec!["/bin/sh".into(), "-c".into(), "stty raw -echo; exit 0".into()];
        let session = Arc::new(PtySession::spawn(SpawnSpec { argv, ..Default::default() }).unwrap());
        let gone = Instant::now() + Duration::from_secs(10);
        while session.exit_code().is_none() && Instant::now() < gone {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(session.exit_code().is_some(), "the child ended");
        let writing = {
            let session = session.clone();
            std::thread::spawn(move || session.write(&vec![b'x'; 4 << 20]))
        };
        let bound = Instant::now() + Duration::from_secs(5);
        while !writing.is_finished() && Instant::now() < bound {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(writing.is_finished(), "a write to a terminal nobody holds returns instead of waiting forever");
        assert!(writing.join().unwrap().is_err(), "and it fails: nobody will ever read that input");
    }
}
