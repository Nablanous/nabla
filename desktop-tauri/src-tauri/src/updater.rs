//! 업데이터 접착층(D148 · D489) — 피드(`latest.yml`)를 읽고, 설치 파일을 받아 SHA-512 로 맞추고, 코어(`update_core.rs`)의 전이로 옮기고, 바뀔
//! 때마다 창에 알리고, 확인 주기를 돌린다. 판단(전이 · 분류 · backoff · 확인 시점 · 두 단계 설치 · 받은 뒤 이어서 설치할지)은 전부 코어가 한다.
//! 자동 다운로드와 종료 때 자동 설치는 없다 — 큰 파일을 모르게 받거나 Windows 종료와 겹쳐 앱을 반쯤 지우는 일을 막는다.
//!
//! 피드는 빌드가 구운 정체성의 `publish` 하나뿐이다(릴리스: GitHub `Nablanous/nabla-releases` 의 최신 릴리스, 시험: 로컬 피드). 피드 꼴은 Electron
//! 판이 쓰는 electron-builder 의 `latest.yml`(`version` · `files[{url, sha512, size}]` · `path` · `sha512`)과 같다.
//!
//! 받는 곳은 피드가 정한 출처뿐이다 — 피드 · 노트 · 설치 파일의 주소와 리다이렉트 한 칸 한 칸이 `Feed::origins` 안이어야 한다(평문 http 는 루프백의
//! 시험 피드 하나). 받은 설치 파일은 띄우기 직전에 남이 못 바꾸게 쥔 채로 SHA-512 를 다시 잰다.
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, OnceLock, Weak};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use base64::Engine as _;
use futures_util::future::{BoxFuture, FutureExt, Shared};
use futures_util::StreamExt;
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha512};
use tauri::{AppHandle, Manager};
use tokio::io::AsyncWriteExt;

use crate::layout::Publish;
use crate::logger::Logger;
use crate::shell::Shell;
use crate::update_core::{
    classify, due_check, initial_status, install_after_download, install_update, public_status, transition, CheckReason, Confirmed, Event, InstallOutcome,
    Kind, Phase, State, Status, UpdateError, CHECK_INTERVAL,
};

pub const CHANNEL_STATUS: &str = "updater:status";
const CHECK_TIMEOUT: Duration = Duration::from_secs(90);
const DOWNLOAD_STALL: Duration = Duration::from_secs(90);
const NOTES_TIMEOUT: Duration = Duration::from_secs(15);
const MAX_REDIRECTS: usize = 10;
const OFFLINE: &str = "Could not reach the update server. Nabla will try again later.";
/// GitHub 릴리스의 자산은 github.com 에서 릴리스 자산 CDN 으로 리다이렉트된다(2026-11 실측: `release-assets`, 옛 판은 `objects`).
const GITHUB_ORIGINS: [&str; 3] = ["https://github.com", "https://release-assets.githubusercontent.com", "https://objects.githubusercontent.com"];

/// 상태가 바뀔 때마다 창에 알리는 손 — 셸이 브리지로 밀고 작업 표시줄의 진행 막대를 고친다(시험은 아무것도 하지 않는다).
pub type Notify = Arc<dyn Fn(&Value) + Send + Sync>;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Feed {
    GitHub { owner: String, repo: String },
    Generic { url: String },
}

impl Feed {
    pub fn from_publish(publish: Option<&Publish>) -> Option<Feed> {
        let p = publish?;
        match p.provider.as_str() {
            "github" => Some(Feed::GitHub { owner: p.owner.clone()?, repo: p.repo.clone()? }),
            "generic" => Some(Feed::Generic { url: p.url.clone()? }),
            _ => None,
        }
    }

    pub fn latest_url(&self) -> String {
        match self {
            Feed::GitHub { owner, repo } => format!("https://github.com/{owner}/{repo}/releases/latest/download/latest.yml"),
            Feed::Generic { url } => format!("{}/latest.yml", url.trim_end_matches('/')),
        }
    }

    /// 설치 파일의 주소 — 피드의 `url` 이 절대 주소면 그대로, 아니면 피드 자리(GitHub 는 `v<판>` 태그의 자산) 아래.
    pub fn file_url(&self, version: &str, file: &str) -> String {
        if file.starts_with("https://") || file.starts_with("http://") {
            return file.to_owned();
        }
        let name: String = url::form_urlencoded::byte_serialize(file.as_bytes()).collect::<String>().replace('+', "%20");
        match self {
            Feed::GitHub { owner, repo } => format!("https://github.com/{owner}/{repo}/releases/download/v{version}/{name}"),
            Feed::Generic { url } => format!("{}/{name}", url.trim_end_matches('/')),
        }
    }

    /// 이 피드가 받을 수 있는 출처 — GitHub 은 github.com 과 릴리스 자산 CDN, 일반 피드는 그 출처 하나다. 평문 http 는 루프백 피드(시험)만
    /// 받고, 그 밖의 http 피드는 아무 출처도 받지 않는다.
    pub fn origins(&self) -> Vec<String> {
        match self {
            Feed::GitHub { .. } => GITHUB_ORIGINS.map(str::to_owned).to_vec(),
            Feed::Generic { url } => {
                let Ok(parsed) = url::Url::parse(url) else { return Vec::new() };
                let loopback = matches!(parsed.host(), Some(url::Host::Ipv4(ip)) if ip.is_loopback())
                    || matches!(parsed.host(), Some(url::Host::Ipv6(ip)) if ip.is_loopback())
                    || parsed.host_str() == Some("localhost");
                match parsed.scheme() {
                    "https" => vec![parsed.origin().ascii_serialization()],
                    "http" if loopback => vec![parsed.origin().ascii_serialization()],
                    _ => Vec::new(),
                }
            }
        }
    }
}

/// 주소가 받을 수 있는 출처 안인가 — 출처(스킴 · 호스트 · 포트)가 정확히 같아야 한다.
pub fn allowed_url(url: &str, origins: &[String]) -> bool {
    url::Url::parse(url).is_ok_and(|u| {
        let origin = u.origin();
        origin.is_tuple() && origins.iter().any(|o| *o == origin.ascii_serialization())
    })
}

/// 리다이렉트 한 칸마다 출처를 다시 잰다 — 피드가 정한 출처 밖으로 가는 칸이 하나라도 있으면 받기 전체가 실패한다.
fn redirect_policy(origins: Vec<String>) -> reqwest::redirect::Policy {
    reqwest::redirect::Policy::custom(move |attempt| {
        if attempt.previous().len() >= MAX_REDIRECTS {
            attempt.error("too many redirects")
        } else if allowed_url(attempt.url().as_str(), &origins) {
            attempt.follow()
        } else {
            let to = attempt.url().origin().ascii_serialization();
            attempt.error(format!("ERR_UPDATER_REDIRECT: the update server redirected to {to}, which is not an update origin"))
        }
    })
}

/// 받아 둔 설치 파일을 연다 — 읽기 공유만 허락해 이 핸들이 열린 동안 남이 쓰거나 지우거나 이름을 바꾸지 못하고, 연 내용의 SHA-512 가 피드의
/// 값과 같아야 한다. 부르는 쪽은 이 핸들을 쥔 채로 설치 프로그램을 띄운다.
pub fn open_verified(path: &Path, sha512: &str) -> Result<std::fs::File, String> {
    let mut options = std::fs::OpenOptions::new();
    options.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        const FILE_SHARE_READ: u32 = 0x1;
        options.share_mode(FILE_SHARE_READ);
    }
    let mut file = options.open(path).map_err(|e| format!("could not open the downloaded installer: {e}"))?;
    let mut hasher = Sha512::new();
    std::io::copy(&mut file, &mut hasher).map_err(|e| format!("could not read the downloaded installer: {e}"))?;
    let actual = base64::engine::general_purpose::STANDARD.encode(hasher.finalize());
    if actual != sha512 {
        return Err("The downloaded installer changed after it was checked. Download the update again.".into());
    }
    Ok(file)
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct FeedFile {
    pub url: String,
    pub sha512: String,
    pub size: Option<u64>,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FeedInfo {
    pub version: String,
    #[serde(default)]
    pub files: Vec<FeedFile>,
    pub path: Option<String>,
    pub sha512: Option<String>,
    #[serde(default)]
    pub release_notes: Option<Value>,
}

impl FeedInfo {
    /// 설치 파일 하나 — `files` 가운데 `.exe`, 없으면 옛 꼴의 `path` · `sha512`.
    pub fn installer(&self) -> Option<FeedFile> {
        self.files
            .iter()
            .find(|f| f.url.to_lowercase().ends_with(".exe"))
            .cloned()
            .or_else(|| Some(FeedFile { url: self.path.clone()?, sha512: self.sha512.clone()?, size: None }))
    }
}

pub fn parse_latest_yml(text: &str) -> Result<FeedInfo, UpdateError> {
    let info: FeedInfo = serde_yaml::from_str(text).map_err(|e| UpdateError::new(format!("ERR_UPDATER_INVALID_UPDATE_INFO: {e}")))?;
    if semver::Version::parse(&info.version).is_err() {
        return Err(UpdateError::new(format!("ERR_UPDATER_INVALID_UPDATE_INFO: bad version {:?}", info.version)));
    }
    if info.installer().is_none() {
        return Err(UpdateError::new("ERR_UPDATER_INVALID_UPDATE_INFO: the feed names no installer"));
    }
    Ok(info)
}

/// 새 판인가 — 낮은 판으로는 가지 않는다(allowDowngrade 꺼짐).
pub fn is_newer(offered: &str, current: &str) -> bool {
    match (semver::Version::parse(offered), semver::Version::parse(current)) {
        (Ok(o), Ok(c)) => o > c,
        _ => false,
    }
}

/// GitHub 릴리스 피드(atom)에서 그 판의 노트(HTML)를 꺼낸다 — 없으면 None. 노트는 화면에 가기 전에 평문으로 정리된다.
pub fn atom_release_notes(xml: &str, version: &str) -> Option<String> {
    let tags = [format!("/tag/v{version}\""), format!("/tag/{version}\"")];
    for entry in xml.split("<entry>").skip(1) {
        let entry = entry.split("</entry>").next().unwrap_or("");
        if !tags.iter().any(|t| entry.contains(t.as_str())) {
            continue;
        }
        let start = entry.find("<content")?;
        let body_start = start + entry[start..].find('>')? + 1;
        let body_end = body_start + entry[body_start..].find("</content>")?;
        let escaped = &entry[body_start..body_end];
        let html = escaped.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'").replace("&apos;", "'").replace("&amp;", "&");
        return Some(html);
    }
    None
}

fn now_ms() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as i64).unwrap_or(0)
}

fn reqwest_error(e: reqwest::Error) -> UpdateError {
    let timeout = e.is_timeout();
    let connect = e.is_connect();
    let redirect = e.is_redirect();
    let status = e.status().map(|s| s.as_u16());
    let text = crate::http::describe(e);
    if redirect {
        // 출처 밖으로의 리다이렉트는 다시 해도 같다 — 네트워크 꼴로 읽혀 조용한 재시도가 되지 않게 표지를 붙인다
        return UpdateError::new(if text.contains("ERR_UPDATER_REDIRECT") { text } else { format!("ERR_UPDATER_REDIRECT: {text}") });
    }
    let mut err = UpdateError::new(text.clone());
    if timeout {
        err = err.with_code("ETIMEDOUT");
    } else if connect {
        err = err.with_code("ECONNREFUSED");
    } else if text.to_lowercase().contains("certificate") || text.to_lowercase().contains("tls") {
        err = err.with_code("ERR_TLS_CERT");
    }
    if let Some(s) = status {
        err = err.with_status(s);
    }
    err
}

#[derive(Clone)]
struct Offer {
    version: String,
    file: FeedFile,
}

// 파일보다 먼저 선언해 오류나 취소 때 핸들을 닫은 뒤 지운다. 최종 이름으로 옮긴 뒤에만 해제한다.
struct PartialDownload<'a>(Option<&'a Path>);

impl Drop for PartialDownload<'_> {
    fn drop(&mut self) {
        if let Some(path) = self.0 {
            let _ = std::fs::remove_file(path);
        }
    }
}

/// 받아 둔 설치 파일 — 자리와, 띄우기 직전에 다시 잴 SHA-512(피드의 값).
#[derive(Clone)]
struct Staged {
    path: PathBuf,
    sha512: String,
}

struct UpState {
    status: Status,
    last_check_at: Option<i64>,
    attempt: u32,
    /// 재시도의 세대 — 새 확인이 시작되면 올라가 그 전에 잡아 둔 재시도가 깨어나도 아무것도 하지 않는다(손잡이를 끊지 않으니 재시도가 연 확인이
    /// 자기 자신을 끊을 길이 없다)
    retry_gen: u64,
    downloading: bool,
    installing: bool,
    offer: Option<Offer>,
    installer: Option<Staged>,
}

type CheckFuture = Shared<BoxFuture<'static, Value>>;

pub struct Updater {
    notify: Notify,
    log: Logger,
    feed: Option<Feed>,
    packaged: bool,
    unattended: bool,
    pending_file: PathBuf,
    cache_dir: PathBuf,
    http: reqwest::Client,
    state: Mutex<UpState>,
    /// 도는 확인 하나(번호와 함께) — 확인이 끝나며 스스로 비운다
    inflight: Mutex<Option<(u64, CheckFuture)>>,
    check_seq: AtomicU64,
    started: AtomicBool,
    shell: OnceLock<Weak<Shell>>,
}

pub struct UpdaterConfig {
    pub version: String,
    pub packaged: bool,
    pub feed: Option<Feed>,
    pub unattended: bool,
    pub pending_file: PathBuf,
    pub cache_dir: PathBuf,
}

impl Updater {
    pub fn new(notify: Notify, log: Logger, config: UpdaterConfig) -> Updater {
        let origins = config.feed.as_ref().map(Feed::origins).unwrap_or_default();
        let http = reqwest::Client::builder()
            .user_agent(format!("Nabla/{} updater", config.version))
            .redirect(redirect_policy(origins))
            .build()
            .expect("the update HTTP client builds");
        let disabled = !config.packaged || config.feed.is_none();
        Updater {
            notify,
            log,
            feed: config.feed,
            packaged: config.packaged,
            unattended: config.unattended,
            pending_file: config.pending_file,
            cache_dir: config.cache_dir,
            http,
            state: Mutex::new(UpState {
                status: initial_status(&config.version, disabled),
                last_check_at: None,
                attempt: 0,
                retry_gen: 0,
                downloading: false,
                installing: false,
                offer: None,
                installer: None,
            }),
            inflight: Mutex::new(None),
            check_seq: AtomicU64::new(0),
            started: AtomicBool::new(false),
            shell: OnceLock::new(),
        }
    }

    /// 피드가 정한 출처 밖의 주소는 보내지도 않는다(피드의 `files[].url` 은 절대 주소일 수 있다).
    fn origin_checked(&self, url: &str) -> Result<(), UpdateError> {
        let origins = self.feed.as_ref().map(Feed::origins).unwrap_or_default();
        if allowed_url(url, &origins) {
            Ok(())
        } else {
            let origin = url::Url::parse(url).map(|u| u.origin().ascii_serialization()).unwrap_or_else(|_| "an unreadable address".into());
            Err(UpdateError::new(format!("ERR_UPDATER_ORIGIN: {origin} is not an update origin")))
        }
    }

    pub fn attach(&self, shell: &Arc<Shell>) {
        let _ = self.shell.set(Arc::downgrade(shell));
    }

    fn shell(&self) -> Option<Arc<Shell>> {
        self.shell.get().and_then(Weak::upgrade)
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, UpState> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn snapshot(&self) -> Value {
        public_status(&self.lock().status)
    }

    pub fn status(&self) -> Status {
        self.lock().status.clone()
    }

    pub fn is_installing(&self) -> bool {
        self.lock().installing
    }

    fn active(&self) -> bool {
        self.packaged && self.feed.is_some() && self.started.load(Ordering::SeqCst)
    }

    fn apply(&self, ev: &Event) {
        let out = self.step(&mut self.lock(), ev);
        if let Some(out) = out {
            (self.notify)(&out);
        }
    }

    /// 전이 하나를 이미 쥔 잠금 안에서 한다 — 바뀐 상태를 돌려주고, 창에 알리기는 부르는 쪽이 잠금을 놓은 뒤에 한다.
    fn step(&self, st: &mut UpState, ev: &Event) -> Option<Value> {
        let next = transition(&st.status, ev)?;
        if next.status != st.status.status {
            self.log.info("update status", &json!({ "from": st.status.status, "to": next.status, "offered": next.offered }));
        }
        st.status = next;
        Some(public_status(&st.status))
    }

    fn schedule_retry(self: &Arc<Self>) {
        let wait = {
            let mut st = self.lock();
            let wait = crate::update_core::backoff_ms(st.attempt);
            st.attempt += 1;
            wait
        };
        self.log.info("update check will retry", &json!({ "inMs": wait }));
        self.retry_after(Duration::from_millis(wait));
    }

    fn retry_after(self: &Arc<Self>, wait: Duration) {
        let generation = {
            let mut st = self.lock();
            st.retry_gen += 1;
            st.retry_gen
        };
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(wait).await;
            let current = me.lock().retry_gen == generation;
            if current {
                me.check(CheckReason::Retry).await;
            }
        });
    }

    /// 확인 중이면 그 확인의 결과를 기다린다(기동 실패 창의 `Check for updates` 가 자동 확인과 겹칠 때 '확인 중' 을 결과로 읽지 않게). 확인을 여는
    /// 일과 자리에 두는 일은 한 잠금 안이라 겹쳐 부르면 확인은 하나다. 확인은 따로 된 작업으로 돈다 — 부른 쪽이 모두 기다림을 그만둬도 상한(90초)과
    /// 상태 정리가 끝까지 가고, 끝나며 스스로 자리를 비운다.
    pub async fn check(self: &Arc<Self>, reason: CheckReason) -> Value {
        if !self.active() {
            return self.snapshot();
        }
        let shared = {
            let mut inflight = self.inflight.lock().unwrap_or_else(|e| e.into_inner());
            match inflight.as_ref() {
                Some((_, running)) => Some(running.clone()),
                None => {
                    let (status, last) = {
                        let st = self.lock();
                        (st.status.status, st.last_check_at)
                    };
                    due_check(reason, now_ms(), last, status).then(|| {
                        let id = self.check_seq.fetch_add(1, Ordering::SeqCst);
                        let me = self.clone();
                        let task = tauri::async_runtime::spawn(async move {
                            let out = me.clone().run_check(reason).await;
                            let mut inflight = me.inflight.lock().unwrap_or_else(|e| e.into_inner());
                            if inflight.as_ref().is_some_and(|(running, _)| *running == id) {
                                *inflight = None;
                            }
                            out
                        });
                        let me = self.clone();
                        let fut: BoxFuture<'static, Value> = async move { task.await.unwrap_or_else(|_| me.snapshot()) }.boxed();
                        let shared = fut.shared();
                        *inflight = Some((id, shared.clone()));
                        shared
                    })
                }
            }
        };
        match shared {
            Some(shared) => shared.await,
            None => self.snapshot(),
        }
    }

    /// 확인을 연다 — `Checking` 으로의 전이가 받아들여졌을 때만 그 전이 · 마지막 확인 시각 · 재시도 세대를 한 잠금 안에서 바꾸고 지금 판을
    /// 돌려준다. 받기가 먼저 차지했거나(Downloading · Downloaded) 다른 확인이 돌아 거절되면 아무것도 바꾸지 않고 None 이다.
    fn begin_check(&self) -> Option<String> {
        let (out, current) = {
            let mut st = self.lock();
            let out = self.step(&mut st, &Event::Check)?;
            st.last_check_at = Some(now_ms());
            st.retry_gen += 1;
            (out, st.status.current.clone())
        };
        (self.notify)(&out);
        Some(current)
    }

    async fn run_check(self: Arc<Self>, reason: CheckReason) -> Value {
        let Some(feed) = self.feed.clone() else { return self.snapshot() };
        // 확인을 열지 못했으면 피드를 부르지 않는다 — 늦게 온 확인의 실패가 받기를 Error 로 덮고 `restart` 를 지우지 않게
        let Some(current) = self.begin_check() else { return self.snapshot() };
        let manual = reason == CheckReason::Manual;
        // 90초는 확인 전체의 상한이다 — 피드와 그 판의 노트를 함께 잰다
        let fetched = tokio::time::timeout(CHECK_TIMEOUT, async {
            let info = self.fetch_feed(&feed).await?;
            let notes = match (is_newer(&info.version, &current), info.release_notes.clone()) {
                (false, _) => Value::Null,
                (true, Some(notes)) => notes,
                (true, None) => self.fetch_atom_notes(&feed, &info.version).await,
            };
            Ok::<_, UpdateError>((info, notes))
        })
        .await;
        match fetched {
            Ok(Ok((info, notes))) => {
                self.lock().attempt = 0;
                if is_newer(&info.version, &current) {
                    let file = info.installer().expect("parse_latest_yml checked the installer");
                    self.lock().offer = Some(Offer { version: info.version.clone(), file });
                    self.apply(&Event::Available { version: Some(info.version), release_notes: notes, at: now_ms() });
                } else {
                    self.apply(&Event::NotAvailable { at: now_ms() });
                }
            }
            Ok(Err(err)) => {
                let (kind, why) = classify(&err);
                self.log.warn("update check failed", &json!({ "reason": format!("{reason:?}"), "kind": format!("{kind:?}"), "error": why }));
                let message = if kind == Kind::Benign { OFFLINE.to_owned() } else { why };
                self.apply(&Event::Failure { phase: Phase::Check, kind, message: Some(message), manual, at: Some(now_ms()) });
                if kind == Kind::Benign {
                    self.schedule_retry();
                }
            }
            Err(_) => {
                // 시간 초과 — 자동 확인은 조용히 비우고 수동 확인은 사유를 보인다(늦게 오는 결과는 이 확인이 이미 버렸다)
                let message = format!("the update server did not answer within {} s", CHECK_TIMEOUT.as_secs());
                self.log.warn("update check failed", &json!({ "reason": format!("{reason:?}"), "kind": "expired" }));
                self.apply(&Event::Failure { phase: Phase::Check, kind: Kind::Expired, message: Some(message), manual, at: Some(now_ms()) });
                self.schedule_retry();
            }
        }
        if self.unattended && self.lock().status.status == State::Available {
            let me = self.clone();
            tauri::async_runtime::spawn(async move {
                me.download(false).await;
            });
        }
        self.snapshot()
    }

    async fn fetch_feed(&self, feed: &Feed) -> Result<FeedInfo, UpdateError> {
        let url = feed.latest_url();
        self.origin_checked(&url)?;
        let res = self.http.get(url).send().await.map_err(reqwest_error)?;
        let status = res.status();
        if !status.is_success() {
            let mut err = UpdateError::new(format!("HttpError: {} {}", status.as_u16(), status.canonical_reason().unwrap_or(""))).with_status(status.as_u16());
            if status.as_u16() == 404 {
                err.message = "Cannot find latest.yml in the latest release".into();
            }
            return Err(err);
        }
        let text = res.text().await.map_err(reqwest_error)?;
        parse_latest_yml(&text)
    }

    async fn fetch_atom_notes(&self, feed: &Feed, version: &str) -> Value {
        let Feed::GitHub { owner, repo } = feed else { return Value::Null };
        let url = format!("https://github.com/{owner}/{repo}/releases.atom");
        let fetched = tokio::time::timeout(NOTES_TIMEOUT, async { self.http.get(url).send().await.ok()?.text().await.ok() }).await.ok().flatten();
        fetched.and_then(|xml| atom_release_notes(&xml, version)).map_or(Value::Null, Value::String)
    }

    /// 받기를 차지한다 — 받을 수 있는 상태인지 보는 일, 차지하는 일, `Downloading` 으로의 전이(사람의 `Update and restart` 표시 포함)가 한
    /// 잠금 안이다. 둘이 겹쳐 불러도 받기는 하나이고, 그 사이에 확인이 끼어들어 전이를 가로채거나 다시 설치할 표시를 잃는 일이 없다. 잠금을 쥔
    /// 채로 다른 잠금을 잡는 일(예: `snapshot`)은 하지 않는다 — 바뀐 상태는 돌려주고 알리기는 부르는 쪽이 한다.
    fn claim_download(&self, restart: bool) -> Option<(Offer, Value)> {
        let mut st = self.lock();
        if st.downloading {
            return None;
        }
        let offer = st.offer.clone()?;
        let out = self.step(&mut st, &Event::Download { restart })?;
        st.downloading = true;
        Some((offer, out))
    }

    /// `restart` — 받은 뒤 이어서 설치를 시도하라는 사람의 요청(`Update and restart`, D489).
    pub async fn download(self: &Arc<Self>, restart: bool) -> Value {
        if !self.active() {
            return self.snapshot();
        }
        let Some((offer, status)) = self.claim_download(restart) else { return self.snapshot() };
        (self.notify)(&status);
        let result = self.fetch_installer(&offer).await;
        match result {
            Ok(path) => {
                self.lock().installer = Some(Staged { path, sha512: offer.file.sha512.clone() });
                self.apply(&Event::Downloaded { version: Some(offer.version.clone()), release_notes: None });
            }
            Err((err, stalled)) => {
                let (kind, why) = classify(&err);
                self.log.warn("update download failed", &json!({ "kind": format!("{kind:?}"), "error": why, "stalled": stalled }));
                let message = if stalled {
                    "The download stalled. Try again.".to_owned()
                } else if kind == Kind::Benign {
                    "The download was interrupted. Try again.".to_owned()
                } else {
                    why
                };
                self.apply(&Event::Failure { phase: Phase::Download, kind, message: Some(message), manual: false, at: None });
            }
        }
        self.lock().downloading = false;
        // 받기가 설치로 이어지는 길은 이 한 줄뿐이다 — 사람의 요청이나 시험 손잡이가 아니면 받아 둔 판은 설치될 때까지 머문다
        let follow = install_after_download(&self.lock().status, self.unattended);
        if let Some(confirmed) = follow {
            let me = self.clone();
            tauri::async_runtime::spawn(async move {
                me.install(confirmed).await;
            });
        }
        self.snapshot()
    }

    async fn fetch_installer(&self, offer: &Offer) -> Result<PathBuf, (UpdateError, bool)> {
        let feed = self.feed.clone().ok_or((UpdateError::new("no update feed"), false))?;
        let name = Path::new(&offer.file.url).file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_else(|| "nabla-setup.exe".into());
        // 이 계정만 쓰는 폴더(링크 · 정션이면 거절)에 받는다 — 받은 뒤 띄우기까지 남이 파일을 바꿔 넣지 못하게
        let dir = self.cache_dir.join("pending");
        let made = tauri::async_runtime::spawn_blocking({
            let dir = dir.clone();
            move || crate::browser::profile::ensure_private_dir(&dir)
        })
        .await;
        match made {
            Ok(Ok(_)) => {}
            Ok(Err(e)) => return Err((UpdateError::new(format!("could not prepare the update folder ({})", e.code())), false)),
            Err(e) => return Err((UpdateError::new(format!("could not prepare the update folder ({e})")), false)),
        }
        let part = dir.join(format!("{name}.part"));
        let target = dir.join(&name);
        let url = feed.file_url(&offer.version, &offer.file.url);
        self.origin_checked(&url).map_err(|e| (e, false))?;
        // 응답 머리를 기다리는 동안도 정체 감시 안이다 — 연결만 받고 답하지 않는 서버에 받기가 영영 걸리지 않게
        let sent = tokio::time::timeout(DOWNLOAD_STALL, self.http.get(url).send()).await;
        let res = match sent {
            Ok(res) => res.map_err(|e| (reqwest_error(e), false))?,
            Err(_) => {
                self.log.warn("update download stalled; cancelling", &json!({ "stallMs": DOWNLOAD_STALL.as_millis() as u64, "phase": "headers" }));
                return Err((UpdateError::new("the download stalled"), true));
            }
        };
        if !res.status().is_success() {
            let code = res.status().as_u16();
            return Err((UpdateError::new(format!("HttpError: {code}")).with_status(code), false));
        }
        let total = res.content_length().or(offer.file.size).unwrap_or(0);
        let mut stream = res.bytes_stream();
        let io_error = |e: std::io::Error| (UpdateError::new(e.to_string()), false);
        let mut cleanup = PartialDownload(Some(&part));
        let mut file = tokio::fs::File::create(&part).await.map_err(io_error)?;
        let mut hasher = Sha512::new();
        let mut received = 0u64;
        let mut last_push = Instant::now();
        loop {
            let next = match tokio::time::timeout(DOWNLOAD_STALL, stream.next()).await {
                Ok(next) => next,
                Err(_) => {
                    self.log.warn("update download stalled; cancelling", &json!({ "stallMs": DOWNLOAD_STALL.as_millis() as u64 }));
                    return Err((UpdateError::new("the download stalled"), true));
                }
            };
            let Some(chunk) = next else { break };
            let chunk = chunk.map_err(|e| (reqwest_error(e), false))?;
            file.write_all(&chunk).await.map_err(io_error)?;
            hasher.update(&chunk);
            received += chunk.len() as u64;
            if total > 0 && last_push.elapsed() >= Duration::from_millis(250) {
                last_push = Instant::now();
                self.apply(&Event::Progress { percent: received as f64 * 100.0 / total as f64 });
            }
        }
        file.flush().await.map_err(io_error)?;
        drop(file);
        let actual = base64::engine::general_purpose::STANDARD.encode(hasher.finalize());
        if actual != offer.file.sha512 {
            return Err((UpdateError::new(format!("sha512 checksum mismatch, expected {}, got {actual}", offer.file.sha512)), false));
        }
        tokio::fs::rename(&part, &target).await.map_err(io_error)?;
        cleanup.0 = None;
        Ok(target)
    }

    /// `Update and restart`(D489) — 사람의 클릭 한 번으로 받고 이어서 설치한다. 확인이 도는 중이면 그 결과를 기다린 뒤 처리한다.
    pub async fn update_and_restart(self: &Arc<Self>) -> Value {
        if !self.active() {
            return self.snapshot();
        }
        let running = self.inflight.lock().unwrap_or_else(|e| e.into_inner()).as_ref().map(|(_, running)| running.clone());
        if let Some(running) = running {
            running.await;
        }
        let status = self.lock().status.clone();
        match status.status {
            State::Available => self.spawn_download(true),
            State::Error if status.offered.is_some() => self.spawn_download(true),
            State::Downloading => self.apply(&Event::Restart),
            State::Downloaded => {
                self.apply(&Event::Restart);
                let me = self.clone();
                tauri::async_runtime::spawn(async move {
                    me.install(Confirmed::Nothing).await;
                });
            }
            _ => {}
        }
        self.snapshot()
    }

    fn spawn_download(self: &Arc<Self>, restart: bool) {
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            me.download(restart).await;
        });
    }

    pub fn installer_ready(&self) -> bool {
        self.lock().installer.as_ref().is_some_and(|s| s.path.is_file())
    }

    pub async fn install(self: &Arc<Self>, confirmed: Confirmed) -> Value {
        {
            let mut st = self.lock();
            if !self.packaged || st.status.status != State::Downloaded {
                return json!({ "ok": false, "reason": "No update is ready to install." });
            }
            if st.installing {
                return json!({ "ok": false, "reason": "The update is already being installed." });
            }
            st.installing = true;
        }
        self.apply(&Event::Install);
        let Some(shell) = self.shell() else {
            self.lock().installing = false;
            return json!({ "ok": false, "reason": "The update could not be installed." });
        };
        let deps = crate::shell::InstallHands::new(shell.clone(), self.clone());
        let out = install_update(&deps, &confirmed).await;
        match out {
            InstallOutcome::Ok => json!({ "ok": true }),
            InstallOutcome::Held(work) => {
                self.lock().installing = false;
                self.apply(&Event::InstallHeld { work: work.clone() });
                json!({ "held": true, "work": work })
            }
            InstallOutcome::Cancelled { reason, work, deferred } => {
                self.lock().installing = false;
                self.apply(&Event::InstallCancelled { message: Some(reason.clone()) });
                let mut out = json!({ "ok": false, "reason": reason, "work": work });
                if deferred {
                    out["deferred"] = Value::Bool(true);
                }
                out
            }
            InstallOutcome::Missing { reason } => {
                self.lock().installing = false;
                self.apply(&Event::Lost { message: Some(reason.clone()) });
                json!({ "ok": false, "reason": reason, "missing": true })
            }
            InstallOutcome::Failed { reason, committed } => {
                self.log.error("update install failed", &json!({ "error": reason }));
                self.apply(&Event::Failure { phase: Phase::Install, kind: Kind::Fatal, message: Some(reason.clone()), manual: false, at: None });
                self.lock().installing = false;
                if committed {
                    shell.install_failed(&reason);
                }
                json!({ "ok": false, "reason": reason })
            }
        }
    }

    /// 설치 프로그램에 넘긴다 — 띄우기 직전에 파일을 쥐고 SHA-512 를 다시 재고(그 핸들을 쥔 채 띄우므로 잰 뒤에 바꿔 넣을 틈이 없다), 넘긴 판을
    /// 적어 두고(다음 기동이 "설치되지 않았다" 를 알게), 셸의 Job 밖에서 띄운다.
    pub fn launch_installer(&self) -> Result<(), String> {
        let staged = self.lock().installer.clone().ok_or("the downloaded installer is missing")?;
        let held = match open_verified(&staged.path, &staged.sha512) {
            Ok(held) => held,
            Err(reason) => {
                self.log.error("the downloaded installer failed its check before launch", &json!({ "error": reason }));
                return Err(reason);
            }
        };
        self.mark_pending();
        self.log.info("quitAndInstall", &json!({ "version": self.lock().status.offered }));
        let launched = spawn_detached(&staged.path, &["--updated", "--force-run"]);
        drop(held);
        launched
    }

    fn mark_pending(&self) {
        let st = self.lock();
        let doc = json!({ "from": st.status.current, "to": st.status.offered, "notes": st.status.release_notes, "at": now_ms() });
        if let Err(e) = std::fs::write(&self.pending_file, format!("{doc}\n")) {
            self.log.warn("could not record the pending update", &json!({ "error": e.to_string() }));
        }
    }

    /// 앞 실행이 넘긴 업데이트의 결과 — 읽고 지운다(한 번만 알린다).
    pub fn take_pending(&self) -> Option<Pending> {
        let text = std::fs::read_to_string(&self.pending_file).ok()?;
        let _ = std::fs::remove_file(&self.pending_file);
        let doc: Value = serde_json::from_str(&text).ok().filter(Value::is_object)?;
        let now = self.lock().status.current.clone();
        let from = doc.get("from").and_then(Value::as_str).unwrap_or("").to_owned();
        let installed = now != from;
        let to = doc.get("to").and_then(Value::as_str).unwrap_or("").trim().to_owned();
        let notes = crate::release_notes::sanitize_plain_notes(doc.get("notes").unwrap_or(&Value::Null));
        self.log.info(if installed { "update installed" } else { "the handed-over update did not install" }, &json!({ "from": from, "to": to, "now": now }));
        Some(Pending { from, to, notes, installed })
    }

    /// 넘겨 준 목표 판과 지금 실행된 판이 정확히 같을 때만 안내한다.
    pub fn record_just_updated(&self, pending: &Pending) {
        let now = self.lock().status.current.clone();
        if pending.installed && !pending.to.is_empty() && pending.to == now {
            self.apply(&Event::JustUpdated { from: pending.from.clone(), to: now, notes: json!(pending.notes) });
        }
    }

    pub fn dismiss_just_updated(&self) -> Value {
        self.apply(&Event::DismissJustUpdated);
        self.snapshot()
    }

    /// 확인 주기 — 시작 · 4시간 · 창 포커스(최소 간격) · 깨어남. 첫 화면 뒤에 부른다.
    pub fn start(self: &Arc<Self>) {
        if self.started.swap(true, Ordering::SeqCst) {
            return;
        }
        if !self.packaged || self.feed.is_none() {
            self.log.info("updater off: not packaged", &Value::Null);
            return;
        }
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            me.check(CheckReason::Startup).await;
            let mut interval = tokio::time::interval(CHECK_INTERVAL);
            interval.tick().await;
            loop {
                interval.tick().await;
                me.check(CheckReason::Interval).await;
            }
        });
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            // 깨어남 — 1분 간격의 벽시계가 크게 건너뛰면 절전에서 돌아온 것이다
            let mut last = SystemTime::now();
            loop {
                tokio::time::sleep(Duration::from_secs(60)).await;
                let now = SystemTime::now();
                if now.duration_since(last).is_ok_and(|gap| gap > Duration::from_secs(180)) {
                    me.check(CheckReason::Resume).await;
                }
                last = now;
            }
        });
    }

    pub fn on_focus(self: &Arc<Self>) {
        if !self.active() {
            return;
        }
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            me.check(CheckReason::Focus).await;
        });
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pending {
    pub from: String,
    pub to: String,
    pub notes: Vec<String>,
    pub installed: bool,
}

/// 셸의 알림 손 — 브리지로 상태를 밀고, 받는 동안 작업 표시줄에 진행 막대를 보인다.
pub fn window_notify(app: AppHandle) -> Notify {
    Arc::new(move |status: &Value| {
        crate::ipc::push(&app, CHANNEL_STATUS, status);
        let Some(window) = app.get_window(crate::MAIN_WINDOW) else { return };
        let downloading = status["status"] == "downloading";
        let progress = status["progress"].as_u64().unwrap_or(0).max(1);
        let state = tauri::window::ProgressBarState {
            status: Some(if downloading { tauri::window::ProgressBarStatus::Normal } else { tauri::window::ProgressBarStatus::None }),
            progress: downloading.then_some(progress),
        };
        let _ = window.set_progress_bar(state);
    })
}

/// 셸의 Job 밖에서 띄운다 — 부모 Job 이 벗어나기를 허락하지 않으면 그냥 띄운다.
#[cfg(windows)]
fn spawn_detached(exe: &Path, args: &[&str]) -> Result<(), String> {
    use crate::job_object::{CREATE_BREAKAWAY_FROM_JOB, DETACHED_PROCESS};
    use std::os::windows::process::CommandExt;
    let run = |flags: u32| std::process::Command::new(exe).args(args).creation_flags(flags).spawn();
    match run(DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB) {
        Ok(_) => Ok(()),
        Err(_) => run(DETACHED_PROCESS).map(|_| ()).map_err(|e| e.to_string()),
    }
}

#[cfg(not(windows))]
fn spawn_detached(exe: &Path, args: &[&str]) -> Result<(), String> {
    std::process::Command::new(exe).args(args).spawn().map(|_| ()).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    const YML: &str = "version: 0.4.3\nfiles:\n  - url: nabla-windows-setup.exe\n    sha512: c2hhNTEy\n    size: 123\npath: nabla-windows-setup.exe\nsha512: c2hhNTEy\nreleaseDate: '2026-11-20T10:00:00.000Z'\n";

    #[test]
    fn the_electron_builder_feed_parses() {
        let info = parse_latest_yml(YML).unwrap();
        assert_eq!(info.version, "0.4.3");
        assert_eq!(info.installer(), Some(FeedFile { url: "nabla-windows-setup.exe".into(), sha512: "c2hhNTEy".into(), size: Some(123) }));
        let old = "version: 0.4.3\npath: setup.exe\nsha512: abc\n";
        assert_eq!(parse_latest_yml(old).unwrap().installer().unwrap().url, "setup.exe");
    }

    #[test]
    fn malformed_feeds_are_fatal_update_info_errors() {
        let err = parse_latest_yml("version: not-semver\npath: a.exe\nsha512: x\n").unwrap_err();
        assert!(err.message.starts_with("ERR_UPDATER_INVALID_UPDATE_INFO"));
        assert_eq!(classify(&err).0, Kind::Fatal);
        assert!(parse_latest_yml("version: 1.0.0\n").is_err(), "no installer");
        assert!(parse_latest_yml(": :").is_err());
    }

    #[test]
    fn only_newer_versions_are_offered() {
        assert!(is_newer("0.4.3", "0.4.2"));
        assert!(!is_newer("0.4.2", "0.4.2"));
        assert!(!is_newer("0.4.1", "0.4.2"));
        assert!(is_newer("1.0.0", "1.0.0-rc.1"));
        assert!(!is_newer("garbage", "0.4.2"));
    }

    #[test]
    fn feeds_come_from_the_baked_publish_target() {
        let gh = Publish { provider: "github".into(), owner: Some("Nablanous".into()), repo: Some("nabla-releases".into()), url: None };
        let feed = Feed::from_publish(Some(&gh)).unwrap();
        assert_eq!(feed.latest_url(), "https://github.com/Nablanous/nabla-releases/releases/latest/download/latest.yml");
        assert_eq!(feed.file_url("0.4.3", "nabla setup.exe"), "https://github.com/Nablanous/nabla-releases/releases/download/v0.4.3/nabla%20setup.exe");
        let local = Publish { provider: "generic".into(), owner: None, repo: None, url: Some("http://127.0.0.1:47219/".into()) };
        let feed = Feed::from_publish(Some(&local)).unwrap();
        assert_eq!(feed.latest_url(), "http://127.0.0.1:47219/latest.yml");
        assert_eq!(feed.file_url("0.4.3", "https://cdn.example/x.exe"), "https://cdn.example/x.exe");
        assert_eq!(Feed::from_publish(None), None);
    }

    #[test]
    fn atom_notes_are_found_by_tag() {
        let xml = r#"<feed><entry><link href="https://github.com/o/r/releases/tag/v0.4.2"/><content type="html">&lt;p&gt;old&lt;/p&gt;</content></entry><entry><link href="https://github.com/o/r/releases/tag/v0.4.3"/><content type="html">&lt;ul&gt;&lt;li&gt;New &amp;amp; shiny&lt;/li&gt;&lt;/ul&gt;</content></entry></feed>"#;
        assert_eq!(atom_release_notes(xml, "0.4.3").as_deref(), Some("<ul><li>New &amp; shiny</li></ul>"));
        assert_eq!(atom_release_notes(xml, "9.9.9"), None);
        let notes = crate::release_notes::parse_release_notes(&Value::String(atom_release_notes(xml, "0.4.3").unwrap()));
        assert_eq!(notes, vec!["New & shiny"]);
    }

    #[test]
    fn the_sha512_check_uses_electron_builder_base64() {
        let digest = base64::engine::general_purpose::STANDARD.encode(Sha512::digest(b"installer"));
        assert_eq!(digest.len(), 88);
        assert!(digest.ends_with("=="));
    }

    use std::io::{BufRead, BufReader, Write};
    use std::net::TcpListener;
    use std::sync::atomic::AtomicUsize;

    struct Reply {
        status: u16,
        location: Option<String>,
        body: String,
        delay: Duration,
        declared_size: Option<usize>,
    }

    fn ok(body: &str) -> Reply {
        Reply { status: 200, location: None, body: body.to_owned(), delay: Duration::ZERO, declared_size: None }
    }

    /// 루프백의 작은 HTTP 서버 — 경로마다 답을 고르고, 받은 요청 수를 센다.
    fn serve(route: impl Fn(&str) -> Reply + Send + Sync + 'static) -> (u16, Arc<AtomicUsize>) {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let hits = Arc::new(AtomicUsize::new(0));
        let (route, counter) = (Arc::new(route), hits.clone());
        std::thread::spawn(move || {
            for stream in listener.incoming().flatten() {
                let (route, counter) = (route.clone(), counter.clone());
                std::thread::spawn(move || {
                    let mut reader = BufReader::new(stream.try_clone().unwrap());
                    let mut line = String::new();
                    let _ = reader.read_line(&mut line);
                    let path = line.split_whitespace().nth(1).unwrap_or("/").to_owned();
                    let mut header = String::new();
                    while reader.read_line(&mut header).is_ok_and(|n| n > 2) {
                        header.clear();
                    }
                    counter.fetch_add(1, Ordering::SeqCst);
                    let reply = route(&path);
                    std::thread::sleep(reply.delay);
                    let location = reply.location.map(|l| format!("Location: {l}\r\n")).unwrap_or_default();
                    let mut out = stream;
                    let size = reply.declared_size.unwrap_or(reply.body.len());
                    let _ = write!(out, "HTTP/1.1 {} X\r\n{location}Content-Length: {size}\r\nConnection: close\r\n\r\n{}", reply.status, reply.body);
                });
            }
        });
        (port, hits)
    }

    fn scratch(name: &str) -> PathBuf {
        let mut random = [0u8; 4];
        getrandom::fill(&mut random).unwrap();
        let dir = std::env::temp_dir().join(format!("nabla-updater-{name}-{}-{}", std::process::id(), crate::layout::hex(&random)));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn updater_on(port: u16, version: &str, dir: &Path) -> Arc<Updater> {
        let config = UpdaterConfig {
            version: version.into(),
            packaged: true,
            feed: Some(Feed::Generic { url: format!("http://127.0.0.1:{port}/") }),
            unattended: false,
            pending_file: dir.join("update-pending.json"),
            cache_dir: dir.join("updater"),
        };
        let updater = Arc::new(Updater::new(Arc::new(|_: &Value| {}), Logger::silent(), config));
        updater.started.store(true, Ordering::SeqCst);
        updater
    }

    /// 다른 스레드에서 돌리고 상한 안에 끝나는지 본다 — 잠금을 겹쳐 잡으면 영영 끝나지 않는다.
    fn within<T: Send + 'static>(limit: Duration, job: impl FnOnce() -> T + Send + 'static) -> T {
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let _ = tx.send(job());
        });
        rx.recv_timeout(limit).expect("finished within the limit")
    }

    fn wait_for(limit: Duration, mut done: impl FnMut() -> bool) -> bool {
        let end = Instant::now() + limit;
        while Instant::now() < end {
            if done() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        done()
    }

    /// 확인의 작업은 결과를 낸 뒤에 자리(`inflight`)를 비운다 - 결과가 보이는 순간에는 자리가 아직 찼을 수 있어 비기를 기다린다.
    fn inflight_clears(updater: &Arc<Updater>) -> bool {
        let me = updater.clone();
        wait_for(Duration::from_secs(5), move || me.inflight.lock().unwrap().is_none())
    }

    #[test]
    fn a_failed_async_write_drops_the_partial_download() {
        let dir = scratch("write");
        let path = dir.join("setup.exe.part");
        std::fs::write(&path, b"partial").unwrap();
        let result: std::io::Result<()> = tauri::async_runtime::block_on(async {
            let _cleanup = PartialDownload(Some(&path));
            // 읽기 전용 핸들로 쓰면 write_all 또는 지연된 쓰기를 마치는 flush 에서 실패한다.
            let mut file = tokio::fs::File::open(&path).await?;
            file.write_all(b"more").await?;
            file.flush().await
        });
        assert!(result.is_err());
        assert!(!path.exists());
        std::fs::remove_dir(dir).unwrap();
    }

    #[test]
    fn download_removes_partial_files_on_stream_hash_and_rename_errors() {
        let (port, _) = serve(|path| match path {
            "/short.exe" => Reply { declared_size: Some(100), ..ok("short") },
            _ => ok("installer"),
        });
        let dir = scratch("partial");
        let updater = updater_on(port, "0.4.2", &dir);
        let pending = updater.cache_dir.join("pending");
        let digest = base64::engine::general_purpose::STANDARD.encode(Sha512::digest(b"installer"));
        let fetch = |name: &str, sha512: &str| {
            let file = FeedFile { url: name.into(), sha512: sha512.into(), size: None };
            tauri::async_runtime::block_on(updater.fetch_installer(&Offer { version: "0.4.3".into(), file }))
        };
        assert!(fetch("short.exe", &digest).is_err());
        assert!(!pending.join("short.exe.part").exists());
        assert!(fetch("bad.exe", "wrong").unwrap_err().0.message.contains("checksum mismatch"));
        assert!(!pending.join("bad.exe.part").exists());
        std::fs::create_dir(pending.join("blocked.exe")).unwrap();
        assert!(fetch("blocked.exe", &digest).is_err());
        assert!(!pending.join("blocked.exe.part").exists());
        let installed = fetch("ok.exe", &digest).unwrap();
        assert_eq!(std::fs::read(installed).unwrap(), b"installer");
        assert!(!pending.join("ok.exe.part").exists());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_refused_download_and_snapshots_never_deadlock() {
        let dir = scratch("deadlock");
        let updater = updater_on(9, "0.4.2", &dir);
        let reader = updater.clone();
        let snapshots = std::thread::spawn(move || {
            let mut read = 0;
            for _ in 0..2000 {
                read += usize::from(reader.snapshot().is_object());
            }
            read
        });
        let downloader = updater.clone();
        let out = within(Duration::from_secs(10), move || {
            let mut out = Value::Null;
            for _ in 0..200 {
                out = tauri::async_runtime::block_on(downloader.download(false));
            }
            out
        });
        assert_eq!(out["status"], "idle", "nothing to download is refused, not hung");
        assert_eq!(snapshots.join().unwrap(), 2000);
        assert!(updater.claim_download(false).is_none());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn the_download_claim_and_its_state_change_are_one_step() {
        let dir = scratch("claim");
        let updater = updater_on(9, "0.4.2", &dir);
        updater.apply(&Event::Check);
        updater.apply(&Event::Available { version: Some("0.4.3".into()), release_notes: Value::Null, at: 1 });
        updater.lock().offer = Some(Offer { version: "0.4.3".into(), file: FeedFile { url: "setup.exe".into(), sha512: "x".into(), size: None } });
        let (offer, status) = updater.claim_download(true).expect("an offered update is claimed");
        assert_eq!(offer.version, "0.4.3");
        assert_eq!(status["status"], "downloading", "the claim moved the state in the same step");
        assert!(updater.status().restart, "the Update and restart request is recorded with the claim");
        let checked = tauri::async_runtime::block_on(updater.check(CheckReason::Manual));
        assert_eq!(checked["status"], "downloading", "a check cannot slip in between the claim and the transition");
        assert!(updater.claim_download(false).is_none(), "one download at a time");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_check_that_finds_a_download_running_never_fetches_or_touches_it() {
        let (port, hits) = serve(|_| Reply { status: 500, ..ok("broken") });
        let dir = scratch("lost-check");
        let updater = updater_on(port, "0.4.2", &dir);
        updater.apply(&Event::Check);
        updater.apply(&Event::Available { version: Some("0.4.3".into()), release_notes: Value::Null, at: 1 });
        updater.lock().offer = Some(Offer { version: "0.4.3".into(), file: FeedFile { url: "setup.exe".into(), sha512: "x".into(), size: None } });
        let generation = updater.lock().retry_gen;
        // 확인이 정해진 뒤(`check` 가 이미 자리를 잡았다) 그 확인이 열리기 전에 받기가 먼저 차지했다
        updater.claim_download(true).expect("the offer is claimed");
        let out = within(Duration::from_secs(10), {
            let updater = updater.clone();
            move || tauri::async_runtime::block_on(updater.run_check(CheckReason::Manual))
        });
        assert_eq!(out["status"], "downloading");
        assert_eq!(hits.load(Ordering::SeqCst), 0, "the feed is never fetched, so its failure cannot land on the download");
        let status = updater.status();
        assert!(status.restart && status.offered.as_deref() == Some("0.4.3") && status.error.is_none(), "the download, its offer and its restart request stay");
        let recorded = {
            let st = updater.lock();
            (st.last_check_at, st.retry_gen)
        };
        assert_eq!(recorded, (None, generation), "a check that never opened records nothing and cancels no retry");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_check_finishes_even_when_every_caller_gives_up() {
        let (port, hits) = serve(|_| Reply { delay: Duration::from_millis(400), ..ok("version: 0.4.2\npath: setup.exe\nsha512: x\n") });
        let dir = scratch("orphaned");
        let updater = updater_on(port, "0.4.2", &dir);
        let caller = updater.clone();
        let gave_up = tauri::async_runtime::spawn(async move { caller.check(CheckReason::Manual).await });
        let me = updater.clone();
        assert!(wait_for(Duration::from_secs(5), move || me.status().status == State::Checking));
        gave_up.abort();
        let me = updater.clone();
        assert!(wait_for(Duration::from_secs(10), move || me.status().status == State::NotAvailable), "nobody waits, and the check still ends");
        assert!(inflight_clears(&updater), "the finished check left no running check behind");
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn feeds_trust_only_their_own_origins() {
        let gh = Feed::GitHub { owner: "o".into(), repo: "r".into() };
        assert!(gh.origins().contains(&"https://release-assets.githubusercontent.com".to_owned()));
        assert!(allowed_url(&gh.latest_url(), &gh.origins()));
        assert!(!allowed_url("https://evil.example/x.exe", &gh.origins()));
        assert!(!allowed_url("http://github.com/o/r", &gh.origins()), "plain http is another origin");
        let local = Feed::Generic { url: "http://127.0.0.1:47219/".into() };
        assert_eq!(local.origins(), vec!["http://127.0.0.1:47219".to_owned()]);
        assert!(!allowed_url("http://127.0.0.1:47220/x.exe", &local.origins()), "another port is another origin");
        assert_eq!(Feed::Generic { url: "http://updates.example/".into() }.origins(), Vec::<String>::new(), "plain http only on loopback");
        assert_eq!(Feed::Generic { url: "https://updates.example/feed/".into() }.origins(), vec!["https://updates.example".to_owned()]);
    }

    #[test]
    fn a_redirect_outside_the_update_origins_is_refused() {
        let (other, other_hits) = serve(|_| ok(YML));
        let (port, _) = serve(move |path| match path {
            "/latest.yml" => Reply { status: 302, location: Some(format!("http://127.0.0.1:{other}/latest.yml")), ..ok("") },
            "/inside.yml" => ok(YML),
            _ => Reply { status: 302, location: Some("/inside.yml".into()), ..ok("") },
        });
        let dir = scratch("redirect");
        let updater = updater_on(port, "0.4.2", &dir);
        let feed = updater.feed.clone().unwrap();
        let err = tauri::async_runtime::block_on(updater.fetch_feed(&feed)).unwrap_err();
        assert!(err.message.contains("ERR_UPDATER_REDIRECT"), "{}", err.message);
        assert_eq!(classify(&err).0, Kind::Fatal, "a refused redirect is not retried quietly");
        assert_eq!(other_hits.load(Ordering::SeqCst), 0, "the other origin is never contacted");
        let res = tauri::async_runtime::block_on(updater.http.get(format!("http://127.0.0.1:{port}/hop")).send());
        assert_eq!(res.unwrap().status().as_u16(), 200, "a redirect inside the feed origin is followed");
        assert!(updater.origin_checked(&format!("http://127.0.0.1:{other}/x.exe")).is_err(), "an absolute installer address elsewhere is never sent");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn the_installer_is_checked_again_and_held_while_it_launches() {
        let dir = scratch("verify");
        let file = dir.join("setup.exe");
        std::fs::write(&file, b"installer bytes").unwrap();
        let sha = base64::engine::general_purpose::STANDARD.encode(Sha512::digest(b"installer bytes"));
        let held = open_verified(&file, &sha).expect("the checked installer opens");
        if cfg!(windows) {
            assert!(std::fs::write(&file, b"swapped").is_err(), "no one can write it while it is held");
            assert!(std::fs::remove_file(&file).is_err(), "no one can delete it while it is held");
            assert!(std::fs::rename(&file, dir.join("moved.exe")).is_err(), "no one can move it while it is held");
        }
        drop(held);
        std::fs::write(&file, b"tampered bytes").unwrap();
        let err = open_verified(&file, &sha).unwrap_err();
        assert!(err.contains("changed after it was checked"), "{err}");
        assert!(open_verified(&dir.join("missing.exe"), &sha).is_err());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_retry_runs_its_check_to_the_end() {
        let (port, hits) = serve(|_| Reply { delay: Duration::from_millis(300), ..ok("version: 0.4.2\npath: setup.exe\nsha512: x\n") });
        let dir = scratch("retry");
        let updater = updater_on(port, "0.4.2", &dir);
        updater.retry_after(Duration::from_millis(10));
        let me = updater.clone();
        assert!(wait_for(Duration::from_secs(10), move || me.status().status == State::NotAvailable), "the retried check finished");
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        assert!(inflight_clears(&updater), "the finished check left no running check behind");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_check_its_caller_gave_up_on_does_not_block_the_next() {
        let (port, hits) = serve(|_| Reply { delay: Duration::from_millis(400), ..ok("version: 0.4.2\npath: setup.exe\nsha512: x\n") });
        let dir = scratch("abandoned");
        let updater = updater_on(port, "0.4.2", &dir);
        let first = updater.clone();
        let abandoned = tauri::async_runtime::spawn(async move { first.check(CheckReason::Manual).await });
        let me = updater.clone();
        assert!(wait_for(Duration::from_secs(5), move || me.inflight.lock().unwrap().is_some()));
        abandoned.abort();
        let second = within(Duration::from_secs(10), {
            let updater = updater.clone();
            move || tauri::async_runtime::block_on(updater.check(CheckReason::Manual))
        });
        assert_eq!(second["status"], "not-available");
        assert!(updater.inflight.lock().unwrap().is_none());
        let third = within(Duration::from_secs(10), {
            let updater = updater.clone();
            move || tauri::async_runtime::block_on(updater.check(CheckReason::Manual))
        });
        assert_eq!(third["status"], "not-available");
        assert_eq!(hits.load(Ordering::SeqCst), 2, "the third check fetched again instead of replaying an old result");
        let _ = std::fs::remove_dir_all(dir);
    }
}
