//! 업데이트 코어(D148 · D489) — `desktop/src/update-core.js` 의 Rust 판이다. 상태 일곱의 전이 · 실패 분류 · backoff · 확인 시점 · 두 단계 설치의
//! 지휘를 맡고, 접착층(`updater.rs`)이 피드 · 내려받기 · 설치 프로그램의 일을 사건으로 옮긴다. 시험은 가짜 의존성으로 잰다.
use std::future::Future;
use std::sync::LazyLock;
use std::time::Duration;

use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::backend::Work;
use crate::release_notes::{parse_release_notes, sanitize_plain_notes};
use crate::text::{slice_utf16, utf16_len};

pub const CHECK_INTERVAL: Duration = Duration::from_secs(4 * 60 * 60);
pub const MIN_FOCUS_INTERVAL_MS: i64 = 15 * 60 * 1000;
const BACKOFF_BASE_MS: u64 = 60 * 1000;
const BACKOFF_CAP_MS: u64 = 30 * 60 * 1000;
pub const STOP_RUNS_WAIT: Duration = Duration::from_millis(15_000);
pub const BACKEND_GRACE: Duration = Duration::from_millis(20_000);
const PORT_FREE_WAIT: Duration = Duration::from_millis(5_000);
const ENGINE_GONE_WAIT: Duration = Duration::from_millis(5_000);
pub const FLUSH_STATE_WAIT: Duration = Duration::from_millis(3_000);

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum State {
    Idle,
    Checking,
    Available,
    NotAvailable,
    Downloading,
    Downloaded,
    Error,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Held {
    pub runs: usize,
    pub terminals: usize,
    pub engine: usize,
    pub unchecked: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct JustUpdated {
    pub from: String,
    pub to: String,
    pub notes: Vec<String>,
}

/// 업데이터의 스냅숏. `before` · `before_error` 는 확인 전의 상태와 사유(조용한 실패가 되돌릴 자리)라 창에는 보내지 않는다.
#[derive(Clone, Debug, PartialEq)]
pub struct Status {
    pub status: State,
    pub current: String,
    pub offered: Option<String>,
    pub progress: Option<u8>,
    pub error: Option<String>,
    pub checked_at: Option<i64>,
    pub failed_at: Option<i64>,
    pub disabled: bool,
    pub restart: bool,
    pub held: Option<Held>,
    pub release_notes: Vec<String>,
    pub just_updated: Option<JustUpdated>,
    pub before: Option<State>,
    pub before_error: Option<String>,
}

pub fn initial_status(current: &str, disabled: bool) -> Status {
    Status {
        status: State::Idle,
        current: current.to_owned(),
        offered: None,
        progress: None,
        error: None,
        checked_at: None,
        failed_at: None,
        disabled,
        restart: false,
        held: None,
        release_notes: Vec::new(),
        just_updated: None,
        before: None,
        before_error: None,
    }
}

/// 창에 보내는 꼴 — 화면(`lib/desktopBridge.js`)이 읽는 열두 칸.
pub fn public_status(s: &Status) -> Value {
    json!({
        "status": s.status,
        "current": s.current,
        "offered": s.offered,
        "progress": s.progress,
        "error": s.error,
        "checkedAt": s.checked_at,
        "failedAt": s.failed_at,
        "disabled": s.disabled,
        "restart": s.restart,
        "held": s.held,
        "releaseNotes": s.release_notes,
        "justUpdated": s.just_updated,
    })
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    Check,
    Download,
    Install,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Benign,
    Fatal,
    Expired,
}

#[derive(Clone, Debug)]
pub enum Event {
    Check,
    Available { version: Option<String>, release_notes: Value, at: i64 },
    NotAvailable { at: i64 },
    Download { restart: bool },
    Restart,
    Progress { percent: f64 },
    Downloaded { version: Option<String>, release_notes: Option<Value> },
    Failure { phase: Phase, kind: Kind, message: Option<String>, manual: bool, at: Option<i64> },
    Lost { message: Option<String> },
    Install,
    InstallHeld { work: Work },
    InstallCancelled { message: Option<String> },
    JustUpdated { from: String, to: String, notes: Value },
    DismissJustUpdated,
}

fn clamp_percent(p: f64) -> u8 {
    if !p.is_finite() {
        return 0;
    }
    (p.round().clamp(0.0, 100.0)) as u8
}

fn busy_or_ready(state: State) -> bool {
    matches!(state, State::Downloading | State::Downloaded)
}

/// 사건 하나로 다음 스냅숏을 만든다. 받지 않는 사건이면 None(바뀌지 않았다). 불변식: `restart` 는 downloading · downloaded 에서만 참이고,
/// `held` 는 downloaded 에서만 있으며 `restart` 와 함께 있지 않다.
pub fn transition(s: &Status, ev: &Event) -> Option<Status> {
    let mut n = s.clone();
    match ev {
        Event::Check => {
            if matches!(s.status, State::Checking | State::Downloading | State::Downloaded) {
                return None;
            }
            n.status = State::Checking;
            n.before = Some(s.status);
            n.before_error = s.error.clone();
            n.error = None;
        }
        Event::Available { version, release_notes, at } => {
            if busy_or_ready(s.status) {
                return None;
            }
            n.status = State::Available;
            n.offered = version.clone();
            n.release_notes = parse_release_notes(release_notes);
            n.checked_at = Some(*at);
            n.failed_at = None;
            n.error = None;
            n.restart = false;
            n.held = None;
            n.before = None;
            n.before_error = None;
        }
        Event::NotAvailable { at } => {
            if busy_or_ready(s.status) {
                return None;
            }
            n.status = State::NotAvailable;
            n.offered = None;
            n.release_notes = Vec::new();
            n.checked_at = Some(*at);
            n.failed_at = None;
            n.error = None;
            n.restart = false;
            n.held = None;
            n.before = None;
            n.before_error = None;
        }
        Event::Download { restart } => {
            if !(s.status == State::Available || (s.status == State::Error && s.offered.is_some())) {
                return None;
            }
            n.status = State::Downloading;
            n.progress = Some(0);
            n.error = None;
            n.restart = *restart;
            n.held = None;
        }
        Event::Restart => {
            if !busy_or_ready(s.status) || (s.restart && s.held.is_none()) {
                return None;
            }
            n.restart = true;
            n.held = None;
        }
        Event::Progress { percent } => {
            let progress = clamp_percent(*percent);
            if s.status != State::Downloading || s.progress == Some(progress) {
                return None;
            }
            n.progress = Some(progress);
        }
        Event::Downloaded { version, release_notes } => {
            let notes = release_notes.as_ref().map(parse_release_notes).filter(|n| !n.is_empty());
            n.status = State::Downloaded;
            n.offered = version.clone().or_else(|| s.offered.clone());
            if let Some(notes) = notes {
                n.release_notes = notes;
            }
            n.progress = Some(100);
            n.error = None;
            n.held = None;
            n.before = None;
        }
        Event::Failure { phase, kind, message, manual, at } => {
            // 확인의 실패는 그 확인이 연 `Checking` 에서만 받는다 — 무엇으로 분류됐든 받는 중 · 받아 둔 판을 덮지 않는다. Electron 판은 확인의 치명
            // 실패를 어느 상태에서나 받지만, 그쪽 접착층은 확인 판정과 전이가 한 틱 안이라 받는 중에 확인이 열리지 않는다
            if *phase == Phase::Check && s.status != State::Checking {
                return None;
            }
            if *phase == Phase::Check && *kind == Kind::Expired {
                n.status = if *manual { State::Error } else { State::Idle };
                n.error = if *manual { message.clone() } else { None };
                n.offered = None;
                n.release_notes = Vec::new();
                n.progress = None;
                n.restart = false;
                n.held = None;
                n.before = None;
                n.before_error = None;
                n.failed_at = at.or(s.failed_at);
                return Some(n);
            }
            if *phase == Phase::Check && *kind == Kind::Benign {
                n.status = s.before.unwrap_or(State::Idle);
                n.before = None;
                n.before_error = None;
                n.failed_at = at.or(s.failed_at);
                n.error = if *manual { Some(message.clone().unwrap_or_else(|| "Could not check for updates.".into())) } else { s.before_error.clone() };
                return Some(n);
            }
            if s.status == State::Downloaded {
                // 받아 둔 판은 설치될 때까지 머문다
                if *phase == Phase::Install {
                    n.error = Some(message.clone().unwrap_or_else(|| "The update could not be installed.".into()));
                    n.restart = false;
                    n.held = None;
                    return Some(n);
                }
                if *phase == Phase::Download {
                    return None;
                }
            }
            n.status = State::Error;
            n.error = Some(message.clone().unwrap_or_else(|| "The update failed.".into()));
            n.progress = None;
            n.before = None;
            n.before_error = None;
            n.restart = false;
            n.held = None;
            if *phase == Phase::Check {
                n.offered = None;
                n.release_notes = Vec::new();
            }
        }
        Event::Lost { message } => {
            if s.status != State::Downloaded {
                return None;
            }
            n.status = State::Error;
            n.error = Some(message.clone().unwrap_or_else(|| "The downloaded update is missing. Download it again.".into()));
            n.progress = None;
            n.restart = false;
            n.held = None;
        }
        Event::Install => {
            if s.status != State::Downloaded || (s.error.is_none() && s.held.is_none()) {
                return None;
            }
            n.error = None;
            n.held = None;
        }
        Event::InstallHeld { work } => {
            if s.status != State::Downloaded {
                return None;
            }
            n.error = None;
            n.restart = false;
            n.held = Some(Held {
                runs: work.server_runs.len(),
                terminals: work.terminal_ids.len(),
                engine: work.engine_turns.len(),
                unchecked: work.engine_unchecked,
            });
        }
        Event::InstallCancelled { message } => {
            if s.status != State::Downloaded {
                return None;
            }
            n.error = Some(message.clone().unwrap_or_else(|| "The update was cancelled.".into()));
            n.restart = false;
            n.held = None;
        }
        Event::JustUpdated { from, to, notes } => {
            let to = slice_utf16(to.trim(), 40);
            if to.is_empty() {
                return None;
            }
            n.just_updated = Some(JustUpdated { from: slice_utf16(from.trim(), 40), to, notes: sanitize_plain_notes(notes) });
        }
        Event::DismissJustUpdated => {
            s.just_updated.as_ref()?;
            n.just_updated = None;
        }
    }
    (n != *s).then_some(n)
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Confirmed {
    /// 셸 안의 호출만 쓴다(무인 시험 손잡이 · 멈출 백엔드가 없는 설치)
    All,
    Seen(SeenList),
    Nothing,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SeenList {
    pub runs: Vec<String>,
    pub terminals: Vec<String>,
    pub engine: Vec<String>,
    pub unchecked: u64,
}

/// 받기가 끝난 직후 이어서 설치할지 — 시험 손잡이는 끝까지, 사람이 `Update and restart` 를 눌렀으면 본 적 없는 사람으로 시도한다.
pub fn install_after_download(s: &Status, unattended: bool) -> Option<Confirmed> {
    if s.status != State::Downloaded {
        return None;
    }
    if unattended {
        return Some(Confirmed::All);
    }
    s.restart.then_some(Confirmed::Nothing)
}

const BENIGN_STATUS: [u16; 4] = [404, 502, 503, 504];
static NETWORK: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\b(ENOTFOUND|ECONNREFUSED|ECONNRESET|ETIMEDOUT|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH|ENETDOWN|ESOCKETTIMEDOUT)\b|net::ERR_").unwrap()
});
static MISSING_ASSET: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)Cannot find latest\.yml|Cannot find [^\s]+\.yml in the latest release|No published versions|Unable to find latest version").unwrap()
});
static HTTP_STATUS: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r#"\bHttpError:\s*(\d{3})\b|\bstatus(?:Code)?[ =:]+(\d{3})\b|"(\d{3}) [A-Z][a-z]+(?: [A-Z][a-z]+)*""#).unwrap());
static FATAL: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)sha512 checksum mismatch|ERR_UPDATER_INVALID_SIGNATURE|not signed by the application owner|ERR_UPDATER_INVALID_UPDATE_INFO").unwrap()
});
static TLS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"net::ERR_CERT_|net::ERR_SSL_|ERR_TLS_|CERT_HAS_EXPIRED|CERT_NOT_YET_VALID|UNABLE_TO_VERIFY_LEAF_SIGNATURE|SELF_SIGNED_CERT|DEPTH_ZERO_SELF_SIGNED_CERT|UNABLE_TO_GET_ISSUER_CERT").unwrap()
});

/// 업데이트 실패 하나 — 접착층이 HTTP · 입출력 오류를 이 꼴로 옮긴다(Electron 판의 오류 객체와 같은 칸).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UpdateError {
    pub message: String,
    pub code: Option<String>,
    pub status: Option<u16>,
    pub check_expired: bool,
}

impl UpdateError {
    pub fn new(message: impl Into<String>) -> UpdateError {
        UpdateError { message: message.into(), code: None, status: None, check_expired: false }
    }

    pub fn with_code(mut self, code: &str) -> UpdateError {
        self.code = Some(code.to_owned());
        self
    }

    pub fn with_status(mut self, status: u16) -> UpdateError {
        self.status = Some(status);
        self
    }
}

fn first_line(text: &str) -> String {
    text.split('\n').map(str::trim).find(|l| !l.is_empty()).unwrap_or("unknown error").to_owned()
}

/// 실패 분류 — 조용히 다시 시도할 것(benign)과 사람에게 보일 것(fatal). 모르는 실패는 보인다. 인증서 · TLS 실패는 오프라인이 아니다.
pub fn classify(err: &UpdateError) -> (Kind, String) {
    let text = [err.code.clone(), Some(err.message.clone())].into_iter().flatten().filter(|s| !s.is_empty()).collect::<Vec<_>>().join(" ");
    let reason = slice_utf16(&first_line(if err.message.is_empty() { &text } else { &err.message }), 200);
    if FATAL.is_match(&text) || TLS.is_match(&text) {
        return (Kind::Fatal, reason);
    }
    let status = err.status.or_else(|| HTTP_STATUS.captures(&text).and_then(|c| (1..=3).find_map(|i| c.get(i)).and_then(|m| m.as_str().parse::<u16>().ok())));
    if status.is_some_and(|st| BENIGN_STATUS.contains(&st)) || NETWORK.is_match(&text) || MISSING_ASSET.is_match(&text) {
        return (Kind::Benign, reason);
    }
    (Kind::Fatal, reason)
}

pub fn backoff_ms(attempt: u32) -> u64 {
    BACKOFF_BASE_MS.saturating_mul(1u64 << attempt.min(20)).min(BACKOFF_CAP_MS)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CheckReason {
    Startup,
    Interval,
    Focus,
    Resume,
    Manual,
    Retry,
}

/// 지금 확인할까. 창 포커스 · resume 은 앞 확인에서 최소 간격이 지났을 때만. 확인 · 다운로드 중이거나 받아 둔 판이 있으면 건너뛴다.
pub fn due_check(reason: CheckReason, now: i64, last_check_at: Option<i64>, status: State) -> bool {
    if matches!(status, State::Checking | State::Downloading | State::Downloaded) {
        return false;
    }
    if matches!(reason, CheckReason::Focus | CheckReason::Resume) {
        return last_check_at.is_none_or(|last| now - last >= MIN_FOCUS_INTERVAL_MS);
    }
    true
}

fn work_is_busy(work: &Work) -> bool {
    !work.server_runs.is_empty() || !work.terminal_ids.is_empty() || !work.engine_turns.is_empty() || work.engine_unchecked > 0
}

/// 사람이 본 목록이 지금 도는 일을 다 덮는가.
pub fn approves(confirmed: &Confirmed, work: &Work) -> bool {
    match confirmed {
        Confirmed::All => true,
        Confirmed::Nothing => false,
        Confirmed::Seen(seen) => {
            work.server_runs.iter().all(|id| seen.runs.contains(id))
                && work.terminal_ids.iter().all(|id| seen.terminals.contains(id))
                && work.engine_turns.iter().all(|key| seen.engine.contains(key))
                && work.engine_unchecked <= seen.unchecked
        }
    }
}

/// 창에서 온 확인 — 사람이 본 목록만 받는다. 셸 안의 호출만 쓰는 "모두"(`true`)는 창에서 받지 않는다. 엔진의 차례 열쇠는 그 칸만 상한이 길다.
pub fn seen_list(raw: &Value) -> Confirmed {
    if !(raw.is_object() || raw.is_array()) {
        return Confirmed::Nothing;
    }
    let ids = |key: &str, most: usize| -> Vec<String> {
        raw.get(key)
            .and_then(Value::as_array)
            .map(|v| v.iter().filter_map(Value::as_str).filter(|s| utf16_len(s) <= most).take(500).map(str::to_owned).collect())
            .unwrap_or_default()
    };
    let unchecked = raw.get("unchecked").and_then(Value::as_u64).filter(|n| *n > 0).map_or(0, |n| n.min(10_000));
    Confirmed::Seen(SeenList { runs: ids("runs", 200), terminals: ids("terminals", 200), engine: ids("engine", 600), unchecked })
}

pub const COUNT_FAILED: &str = "Nabla could not check what is running, so the update was not installed. Try again.";
pub const INSTALLER_MISSING: &str = "The downloaded update is missing, so it was not installed. Download it again.";
pub const UNSAVED_UNKNOWN: &str = "Nabla could not check for unsaved work, so the update was not installed. Try again.";

/// 저장하지 않은 작업의 답(D492) — 설치 앞의 물음.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UnsavedAnswer {
    pub proceed: bool,
    pub reason: Option<String>,
    /// Discard 였다 — 되돌리지 않는 단계 앞에서 정리를 시킨다
    pub discard: bool,
}

/// 두 단계 설치의 손 — 접착층이 주입한다(시험은 가짜로).
pub trait InstallDeps: Sync {
    fn backend_alive(&self) -> bool;
    fn busy_work(&self) -> impl Future<Output = Result<Work, String>> + Send;
    fn installer_ready(&self) -> bool;
    fn stop_runs(&self, ids: &[String], wait: Duration) -> impl Future<Output = bool> + Send;
    fn confirm_unsaved(&self) -> impl Future<Output = Result<UnsavedAnswer, String>> + Send;
    fn finish_discard(&self) -> impl Future<Output = ()> + Send;
    fn flush_state(&self) -> impl Future<Output = ()> + Send;
    fn begin_quit(&self);
    fn stop_backend(&self, grace: Duration) -> impl Future<Output = bool> + Send;
    fn kill_tree(&self) -> impl Future<Output = ()> + Send;
    fn port_free(&self) -> bool;
    fn engine_gone(&self) -> bool;
    fn quit_and_install(&self) -> Result<(), String>;
    fn sleep(&self, d: Duration) -> impl Future<Output = ()> + Send;
    fn warn(&self, message: &str);
}

#[derive(Clone, Debug, PartialEq)]
pub enum InstallOutcome {
    Ok,
    Held(Work),
    Cancelled { reason: String, work: Option<Work>, deferred: bool },
    Missing { reason: String },
    Failed { reason: String, committed: bool },
}

/// 두 단계 설치(D148). 되돌릴 수 있는 단계(셈 · 확인 · 저장 물음 · run 정지 · 다시 세기)에서 멈추면 창 · 백엔드는 그대로이고, 되돌리지 않는
/// 단계(백엔드를 끝내고 설치 프로그램에 넘기기)에 들어서면 돌아갈 길은 셸을 다시 띄우는 것뿐이다.
pub async fn install_update<D: InstallDeps>(deps: &D, confirmed: &Confirmed) -> InstallOutcome {
    let alive = deps.backend_alive();
    let mut work = Work::default();
    if alive {
        match deps.busy_work().await {
            Ok(counted) if counted.unknown.is_empty() => work = counted,
            Ok(counted) => return InstallOutcome::Cancelled { reason: COUNT_FAILED.into(), work: Some(counted), deferred: false },
            Err(err) => {
                deps.warn(&format!("could not count running work before the update: {err}"));
                return InstallOutcome::Cancelled { reason: COUNT_FAILED.into(), work: None, deferred: false };
            }
        }
    }
    if !deps.installer_ready() {
        deps.warn("the downloaded installer is missing; not installing");
        return InstallOutcome::Missing { reason: INSTALLER_MISSING.into() };
    }
    if work_is_busy(&work) && !approves(confirmed, &work) {
        return InstallOutcome::Held(work);
    }
    let unsaved = match deps.confirm_unsaved().await {
        Ok(answer) if answer.proceed => answer,
        Ok(answer) => return InstallOutcome::Cancelled { reason: answer.reason.unwrap_or_else(|| UNSAVED_UNKNOWN.into()), work: Some(work), deferred: true },
        Err(err) => {
            deps.warn(&format!("could not check for unsaved work before the update: {err}"));
            return InstallOutcome::Cancelled { reason: UNSAVED_UNKNOWN.into(), work: Some(work), deferred: true };
        }
    };
    if !work.server_runs.is_empty() && !deps.stop_runs(&work.server_runs, STOP_RUNS_WAIT).await {
        deps.warn("runs did not stop in time; update cancelled");
        return InstallOutcome::Cancelled {
            reason: format!("The running work did not stop within {} seconds, so the update was cancelled. Try again.", STOP_RUNS_WAIT.as_secs()),
            work: Some(work),
            deferred: false,
        };
    }
    let _ = tokio::time::timeout(FLUSH_STATE_WAIT, deps.flush_state()).await;
    // 다시 세기 — 정리와 되돌리지 않는 단계 바로 앞이다. 본 목록 밖의 일이 보이면 아무것도 끝내지 않고 보류한다
    if alive {
        match deps.busy_work().await {
            Ok(again) if again.unknown.is_empty() => {
                if work_is_busy(&again) && !approves(confirmed, &again) {
                    return InstallOutcome::Held(again);
                }
            }
            Ok(again) => return InstallOutcome::Cancelled { reason: COUNT_FAILED.into(), work: Some(again), deferred: false },
            Err(err) => {
                deps.warn(&format!("could not count running work again before the update: {err}"));
                return InstallOutcome::Cancelled { reason: COUNT_FAILED.into(), work: None, deferred: false };
            }
        }
    }
    if unsaved.discard {
        let _ = tokio::time::timeout(FLUSH_STATE_WAIT, deps.finish_discard()).await;
    }
    // 되돌리지 않는 단계
    deps.begin_quit();
    if !deps.stop_backend(BACKEND_GRACE).await {
        deps.warn("backend did not stop in time; ending its process tree");
        deps.kill_tree().await;
    }
    let mut waited = Duration::ZERO;
    while !deps.port_free() {
        if waited >= PORT_FREE_WAIT {
            deps.warn("the backend port is still in use; installing anyway");
            break;
        }
        deps.sleep(Duration::from_millis(200)).await;
        waited += Duration::from_millis(200);
    }
    let mut waited = Duration::ZERO;
    while !deps.engine_gone() {
        if waited >= ENGINE_GONE_WAIT {
            deps.warn("the chat engine is still running; installing anyway");
            break;
        }
        deps.sleep(Duration::from_millis(200)).await;
        waited += Duration::from_millis(200);
    }
    match deps.quit_and_install() {
        Ok(()) => InstallOutcome::Ok,
        Err(reason) => InstallOutcome::Failed { reason, committed: true },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Mutex;

    fn s() -> Status {
        initial_status("0.4.2", false)
    }

    fn apply(s: &Status, ev: Event) -> Status {
        transition(s, &ev).unwrap_or_else(|| s.clone())
    }

    fn available() -> Status {
        let checking = apply(&s(), Event::Check);
        apply(&checking, Event::Available { version: Some("0.4.3".into()), release_notes: json!("<li>New</li>"), at: 5 })
    }

    #[test]
    fn a_check_finds_an_update_and_keeps_its_notes() {
        let st = available();
        assert_eq!(st.status, State::Available);
        assert_eq!(st.offered.as_deref(), Some("0.4.3"));
        assert_eq!(st.release_notes, vec!["New"]);
        assert_eq!(st.checked_at, Some(5));
        assert!(transition(&st, &Event::Restart).is_none(), "nothing to restart into yet");
    }

    #[test]
    fn quiet_check_failures_return_to_the_earlier_state() {
        let failed = apply(&available(), Event::Check);
        let back = apply(&failed, Event::Failure { phase: Phase::Check, kind: Kind::Benign, message: Some("offline".into()), manual: false, at: Some(9) });
        assert_eq!(back.status, State::Available);
        assert_eq!(back.error, None);
        assert_eq!(back.failed_at, Some(9));
        let manual = apply(&failed, Event::Failure { phase: Phase::Check, kind: Kind::Benign, message: Some("offline".into()), manual: true, at: None });
        assert_eq!(manual.error.as_deref(), Some("offline"));
    }

    #[test]
    fn an_expired_check_is_quiet_when_automatic_and_an_error_when_manual() {
        let checking = apply(&available(), Event::Check);
        let auto = apply(&checking, Event::Failure { phase: Phase::Check, kind: Kind::Expired, message: Some("slow".into()), manual: false, at: Some(1) });
        assert_eq!((auto.status, auto.offered.clone(), auto.error.clone()), (State::Idle, None, None));
        let manual = apply(&checking, Event::Failure { phase: Phase::Check, kind: Kind::Expired, message: Some("slow".into()), manual: true, at: Some(1) });
        assert_eq!((manual.status, manual.error.as_deref()), (State::Error, Some("slow")));
    }

    #[test]
    fn a_check_failure_never_overwrites_a_download() {
        let downloading = apply(&available(), Event::Download { restart: true });
        let downloaded = apply(&downloading, Event::Downloaded { version: None, release_notes: None });
        for (state, kind) in [Kind::Fatal, Kind::Benign, Kind::Expired].into_iter().flat_map(|k| [(&downloading, k), (&downloaded, k)]) {
            let failure = Event::Failure { phase: Phase::Check, kind, message: Some("late".into()), manual: true, at: Some(7) };
            assert!(transition(state, &failure).is_none(), "a {kind:?} check failure leaves {:?} alone", state.status);
        }
        assert!(transition(&downloading, &Event::Check).is_none(), "no check opens while downloading");
        let checking = apply(&available(), Event::Check);
        let fatal = apply(&checking, Event::Failure { phase: Phase::Check, kind: Kind::Fatal, message: Some("bad feed".into()), manual: true, at: None });
        assert_eq!((fatal.status, fatal.error.as_deref(), fatal.offered.as_deref()), (State::Error, Some("bad feed"), None), "the check it opened still fails");
    }

    #[test]
    fn update_and_restart_rides_on_the_download() {
        let downloading = apply(&available(), Event::Download { restart: true });
        assert!(downloading.restart);
        let progressed = apply(&downloading, Event::Progress { percent: 42.6 });
        assert_eq!(progressed.progress, Some(43));
        assert!(transition(&progressed, &Event::Progress { percent: 43.2 }).is_none(), "same percent does not push");
        let done = apply(&progressed, Event::Downloaded { version: None, release_notes: None });
        assert_eq!((done.status, done.progress, done.offered.as_deref()), (State::Downloaded, Some(100), Some("0.4.3")));
        assert_eq!(install_after_download(&done, false), Some(Confirmed::Nothing));
        let plain = apply(&apply(&available(), Event::Download { restart: false }), Event::Downloaded { version: None, release_notes: None });
        assert_eq!(install_after_download(&plain, false), None);
        assert_eq!(install_after_download(&plain, true), Some(Confirmed::All));
    }

    #[test]
    fn a_held_install_counts_what_runs_and_drops_the_request() {
        let done = apply(&apply(&available(), Event::Download { restart: true }), Event::Downloaded { version: None, release_notes: None });
        let work = Work { server_runs: vec!["r1".into()], terminal_ids: vec!["t1".into(), "t2".into()], engine_unchecked: 1, ..Work::default() };
        let held = apply(&done, Event::InstallHeld { work });
        assert_eq!(held.held, Some(Held { runs: 1, terminals: 2, engine: 0, unchecked: 1 }));
        assert!(!held.restart);
        let again = apply(&held, Event::Restart);
        assert!(again.restart && again.held.is_none());
        let failed = apply(&held, Event::Failure { phase: Phase::Download, kind: Kind::Benign, message: None, manual: false, at: None });
        assert_eq!(failed, held, "the downloaded update stays");
        let lost = apply(&held, Event::Lost { message: None });
        assert_eq!(lost.status, State::Error);
        assert_eq!(lost.offered.as_deref(), Some("0.4.3"), "the offer survives so it can be downloaded again");
    }

    #[test]
    fn just_updated_is_shown_once_and_dismissed() {
        let st = apply(&s(), Event::JustUpdated { from: "0.4.1".into(), to: "0.4.2".into(), notes: json!(["a", "a", "<b>b</b>"]) });
        assert_eq!(st.just_updated, Some(JustUpdated { from: "0.4.1".into(), to: "0.4.2".into(), notes: vec!["a".into(), "<b>b</b>".into()] }));
        assert!(transition(&s(), &Event::JustUpdated { from: "x".into(), to: "  ".into(), notes: json!([]) }).is_none());
        assert_eq!(apply(&st, Event::DismissJustUpdated).just_updated, None);
        assert!(transition(&s(), &Event::DismissJustUpdated).is_none());
    }

    #[test]
    fn the_public_status_hides_the_internal_fields() {
        let out = public_status(&apply(&s(), Event::Check));
        assert_eq!(out["status"], "checking");
        assert!(out.get("before").is_none() && out.get("beforeError").is_none());
        assert_eq!(out.as_object().unwrap().len(), 12);
        assert_eq!(public_status(&s())["status"], "idle");
        let na = apply(&apply(&s(), Event::Check), Event::NotAvailable { at: 1 });
        assert_eq!(public_status(&na)["status"], "not-available");
    }

    #[test]
    fn failures_are_classified_like_the_electron_updater() {
        assert_eq!(classify(&UpdateError::new("connect failed").with_code("ECONNREFUSED")).0, Kind::Benign);
        assert_eq!(classify(&UpdateError::new("HttpError: 404 Not Found")).0, Kind::Benign);
        assert_eq!(classify(&UpdateError::new("gone").with_status(503)).0, Kind::Benign);
        assert_eq!(classify(&UpdateError::new("Cannot find latest.yml in the latest release")).0, Kind::Benign);
        assert_eq!(classify(&UpdateError::new("sha512 checksum mismatch, expected x")).0, Kind::Fatal);
        assert_eq!(classify(&UpdateError::new("bad cert").with_code("ERR_TLS_CERT_ALTNAME_INVALID")).0, Kind::Fatal);
        assert_eq!(classify(&UpdateError::new("HttpError: 500 Internal Server Error")).0, Kind::Fatal);
        let (_, reason) = classify(&UpdateError::new("\n  first line\nsecond"));
        assert_eq!(reason, "first line");
    }

    #[test]
    fn backoff_doubles_up_to_thirty_minutes() {
        assert_eq!(backoff_ms(0), 60_000);
        assert_eq!(backoff_ms(1), 120_000);
        assert_eq!(backoff_ms(5), 30 * 60_000);
        assert_eq!(backoff_ms(40), 30 * 60_000);
    }

    #[test]
    fn focus_checks_wait_fifteen_minutes() {
        assert!(due_check(CheckReason::Startup, 0, Some(0), State::Idle));
        assert!(!due_check(CheckReason::Focus, 1000, Some(0), State::Idle));
        assert!(due_check(CheckReason::Focus, MIN_FOCUS_INTERVAL_MS, Some(0), State::Idle));
        assert!(due_check(CheckReason::Resume, 5, None, State::NotAvailable));
        assert!(!due_check(CheckReason::Manual, 0, None, State::Downloaded));
    }

    #[test]
    fn the_window_may_confirm_only_lists_it_has_seen() {
        assert_eq!(seen_list(&json!(true)), Confirmed::Nothing);
        assert_eq!(seen_list(&json!(null)), Confirmed::Nothing);
        let Confirmed::Seen(seen) = seen_list(&json!({"runs": ["a", 3, "b"], "engine": ["t#r"], "unchecked": 99_999})) else { panic!() };
        assert_eq!(seen.runs, vec!["a", "b"]);
        assert_eq!(seen.unchecked, 10_000);
        assert_eq!(seen_list(&json!([])), Confirmed::Seen(SeenList::default()));
        let work = Work { server_runs: vec!["a".into()], engine_unchecked: 2, ..Work::default() };
        assert!(!approves(&Confirmed::Seen(SeenList { runs: vec!["a".into()], unchecked: 1, ..SeenList::default() }), &work));
        assert!(approves(&Confirmed::Seen(SeenList { runs: vec!["a".into()], unchecked: 2, ..SeenList::default() }), &work));
        assert!(approves(&Confirmed::All, &work));
        assert!(!approves(&Confirmed::Nothing, &work));
    }

    struct Fake {
        counts: Mutex<Vec<Result<Work, String>>>,
        unsaved: UnsavedAnswer,
        runs_stop: bool,
        steps: Mutex<Vec<&'static str>>,
        stops: AtomicUsize,
    }

    impl Fake {
        fn new(counts: Vec<Result<Work, String>>) -> Fake {
            Fake {
                counts: Mutex::new(counts),
                unsaved: UnsavedAnswer { proceed: true, reason: None, discard: false },
                runs_stop: true,
                steps: Mutex::new(Vec::new()),
                stops: AtomicUsize::new(0),
            }
        }
        fn step(&self, name: &'static str) {
            self.steps.lock().unwrap().push(name);
        }
        fn steps(&self) -> Vec<&'static str> {
            self.steps.lock().unwrap().clone()
        }
    }

    impl InstallDeps for Fake {
        fn backend_alive(&self) -> bool {
            true
        }
        async fn busy_work(&self) -> Result<Work, String> {
            self.step("count");
            self.counts.lock().unwrap().remove(0)
        }
        fn installer_ready(&self) -> bool {
            true
        }
        async fn stop_runs(&self, _ids: &[String], _wait: Duration) -> bool {
            self.stops.fetch_add(1, Ordering::SeqCst);
            self.step("stop-runs");
            self.runs_stop
        }
        async fn confirm_unsaved(&self) -> Result<UnsavedAnswer, String> {
            self.step("unsaved");
            Ok(self.unsaved.clone())
        }
        async fn finish_discard(&self) {
            self.step("discard");
        }
        async fn flush_state(&self) {
            self.step("flush");
        }
        fn begin_quit(&self) {
            self.step("begin-quit");
        }
        async fn stop_backend(&self, _grace: Duration) -> bool {
            self.step("stop-backend");
            true
        }
        async fn kill_tree(&self) {
            self.step("kill-tree");
        }
        fn port_free(&self) -> bool {
            true
        }
        fn engine_gone(&self) -> bool {
            true
        }
        fn quit_and_install(&self) -> Result<(), String> {
            self.step("install");
            Ok(())
        }
        async fn sleep(&self, _d: Duration) {}
        fn warn(&self, _message: &str) {}
    }

    fn busy() -> Work {
        Work { server_runs: vec!["r1".into()], ..Work::default() }
    }

    #[tokio::test]
    async fn a_first_attempt_with_running_work_is_held() {
        let fake = Fake::new(vec![Ok(busy())]);
        assert_eq!(install_update(&fake, &Confirmed::Nothing).await, InstallOutcome::Held(busy()));
        assert_eq!(fake.steps(), vec!["count"]);
    }

    #[tokio::test]
    async fn a_confirmed_install_asks_stops_flushes_recounts_and_hands_over() {
        let mut fake = Fake::new(vec![Ok(busy()), Ok(Work::default())]);
        fake.unsaved.discard = true;
        let seen = Confirmed::Seen(SeenList { runs: vec!["r1".into()], ..SeenList::default() });
        assert_eq!(install_update(&fake, &seen).await, InstallOutcome::Ok);
        assert_eq!(fake.steps(), vec!["count", "unsaved", "stop-runs", "flush", "count", "discard", "begin-quit", "stop-backend", "install"]);
    }

    #[tokio::test]
    async fn work_that_starts_after_the_question_holds_the_install_without_discarding() {
        let mut fake = Fake::new(vec![Ok(Work::default()), Ok(busy())]);
        fake.unsaved.discard = true;
        assert_eq!(install_update(&fake, &Confirmed::Nothing).await, InstallOutcome::Held(busy()));
        assert!(!fake.steps().contains(&"discard") && !fake.steps().contains(&"begin-quit"));
    }

    #[tokio::test]
    async fn uncountable_work_and_kept_unsaved_work_cancel_before_anything_stops() {
        let unknown = Work { unknown: vec!["engine".into()], ..Work::default() };
        let fake = Fake::new(vec![Ok(unknown)]);
        assert!(matches!(install_update(&fake, &Confirmed::Nothing).await, InstallOutcome::Cancelled { deferred: false, .. }));
        let mut kept = Fake::new(vec![Ok(Work::default())]);
        kept.unsaved = UnsavedAnswer { proceed: false, reason: Some("kept".into()), discard: false };
        assert_eq!(
            install_update(&kept, &Confirmed::Nothing).await,
            InstallOutcome::Cancelled { reason: "kept".into(), work: Some(Work::default()), deferred: true }
        );
        assert_eq!(kept.stops.load(Ordering::SeqCst), 0);
    }

    #[tokio::test]
    async fn runs_that_do_not_stop_cancel_the_install() {
        let mut fake = Fake::new(vec![Ok(busy())]);
        fake.runs_stop = false;
        let seen = Confirmed::Seen(SeenList { runs: vec!["r1".into()], ..SeenList::default() });
        let out = install_update(&fake, &seen).await;
        assert!(matches!(out, InstallOutcome::Cancelled { ref reason, .. } if reason.contains("15 seconds")));
        assert!(!fake.steps().contains(&"begin-quit"));
    }
}
