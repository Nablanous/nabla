//! 웹 탭(D188 · D189 · D192 · D196) — Chat 탭의 웹 칸 하나가 셸 창 위의 WebView2 컨트롤러 하나다(`host.rs`). `desktop/src/browser/tabs.js` 의
//! Tauri 판이다. 판정(주소 · 이동 · 새 창 · 권한 · 키 · 사각형 · 탭 파일)은 전부 `policy.rs` 이고, WebView2 의 사건 연결은 `webview2.rs` 다.
//!
//! 구획(D196): 화면이 보이는 칸들의 자리를 `browser:views` 로 통째로 보내면 그 칸들이 한꺼번에 보이고, 키가 든 칸은 웹뷰의 포커스 사건으로 알아
//! 상태(`focused`)에 싣는다. 경계(D189): 웹 칸과 그 자식 창은 Tauri 밖에서 만든 웹뷰라 preload · 브리지가 없고 Tauri 의 IPC(`window.isTauri` ·
//! `__TAURI_INTERNALS__` · IPC 프로토콜)도 없다. 셸 로그에는 탭 id · 사건 · 오류 코드만 적는다(`LOG_FIELDS`) — 주소 · 제목 · 쿠키는 쓰지
//! 않는다. 세션(프로필)은 처음 웹 칸이 실릴 때 만든다 — 웹 칸을 싣지 않은 실행은 프로필 폴더를 만들지도 고치지도 않는다.
//!
//! 잠금 규칙: 상태(`TabsState`)의 잠금을 쥔 채로 Tauri 를 부르지 않는다. 주 스레드의 WebView2 사건도 이 잠금을 잡기 때문이다 — 잠금 안에서는
//! 할 일을 모으고, 놓은 뒤에 웹뷰를 움직인다.
use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use serde_json::{json, Map, Value};
use tauri::{AppHandle, Manager};

use super::host::{self, Bounds, Launch, View};
use super::policy::{
    self, app_link_opens_tab, cap_title, download_verdict, is_dialog_id, is_download_id, is_prompt_id, is_tab_id, parse_address, parse_settings,
    parse_tab_file, parse_views, prompt_host, serialize_settings, serialize_tab_file, top_level_verdict, window_open_verdict, AddressError, BrowserSettings,
    DenyReason, Nabla, PageKey, Rect, TabRow, Verdict, WindowOpen, DEFAULT_SETTINGS, OUTSIDE_ONLY,
};
use super::profile::{ensure_private_dir, plain_profile};
use super::webview2 as wv2;
use crate::backend::random_token;
use crate::logger::Logger;
use crate::shell::Origins;

pub const CHANNEL_STATE: &str = "browser:state";
pub const CHANNEL_FOCUS_ADDRESS: &str = "browser:focusAddress";
pub const CHANNEL_REVEAL: &str = "browser:reveal";
const TAB_FILE: &str = "tabs.json";
const SETTINGS_FILE: &str = "settings.json";
const PERSIST_DELAY: Duration = Duration::from_millis(1000);
const PROGRESS_PUSH: Duration = Duration::from_millis(250);
pub const FLUSH_CAP: Duration = Duration::from_millis(2000);
const MAX_TEXT: usize = 8192;
pub const LOG_FIELDS: [&str; 5] = ["tab", "code", "reason", "kind", "count"];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TabState {
    Empty,
    Restored,
    Live,
    Failed,
    Crashed,
}

impl TabState {
    fn as_str(self) -> &'static str {
        match self {
            TabState::Empty => "empty",
            TabState::Restored => "restored",
            TabState::Live => "live",
            TabState::Failed => "failed",
            TabState::Crashed => "crashed",
        }
    }
}

/// 페이지 대신 한 줄을 보이는 덮개 — 바깥 전용(Open in system browser) · 막힘. 덮인 동안 숨은 페이지가 스스로 움직여도 덮개의 주소는 그대로다.
#[derive(Clone, Debug)]
pub struct Cover {
    state: &'static str,
    url: String,
    reason: Option<&'static str>,
}

#[derive(Clone)]
pub struct Tab {
    pub id: String,
    url: String,
    title: String,
    state: TabState,
    loading: bool,
    error: Option<Value>,
    notice: Option<Value>,
    cover: Option<Cover>,
    view: Option<View>,
    /// 만드는 중인 뷰의 갈림 — 칸을 닫는 잠금 안에서 멈춘다(`TabsState::take_tab`)
    creating: Option<Arc<Launch>>,
    page_url: String,
    can_back: bool,
    can_forward: bool,
    popup: Option<PopupSlot>,
    opener: Option<String>,
    asked: bool,
    dialog_counts: HashMap<String, i64>,
}

impl Tab {
    fn new(id: String, url: String, title: String, state: TabState, opener: Option<String>) -> Tab {
        Tab {
            id,
            url,
            title,
            state,
            loading: false,
            error: None,
            notice: None,
            cover: None,
            view: None,
            creating: None,
            page_url: String::new(),
            can_back: false,
            can_forward: false,
            popup: None,
            opener,
            asked: false,
            dialog_counts: HashMap::new(),
        }
    }

    fn live(&self) -> bool {
        self.view.is_some()
    }

    fn has_page(&self) -> bool {
        self.live() && is_web(&self.page_url)
    }
}

fn is_web(url: &str) -> bool {
    let lower = url.get(..8).unwrap_or(url).to_ascii_lowercase();
    lower.starts_with("https:") || lower.starts_with("http:")
}

/// 칸이 연 자식 창(크기를 정한 팝업)의 자리 — 창의 이름표와, 그 창의 새 컨트롤러를 새 창 요청에 넘길지 가르는 갈림. 칸을 닫는 잠금 안에서
/// 갈림이 멈추므로, 컨트롤러가 늦게 와도 닫힌 칸의 팝업은 `SetNewWindow` 를 받지 않는다.
#[derive(Clone)]
struct PopupSlot {
    label: String,
    launch: Arc<Launch>,
}

#[derive(Clone, Debug)]
pub struct Prompt {
    pub id: String,
    pub tab: String,
    pub host: String,
    pub devices: Vec<&'static str>,
}

#[derive(Clone, Debug)]
pub struct Dialog {
    pub id: String,
    pub tab: String,
    pub origin: String,
    pub host: Option<String>,
    pub page: Option<String>,
    pub kind: &'static str,
    pub message: String,
    pub default_text: String,
    pub blockable: bool,
}

#[derive(Clone, Debug)]
pub struct Download {
    pub id: String,
    pub tab: String,
    pub chosen: bool,
    pub state: &'static str,
    pub received: u64,
    pub total: u64,
    pub name: String,
    pub path: Option<PathBuf>,
}

/// 사건이 어느 칸의 어느 웹뷰에서 왔나 — 칸의 뷰이거나 그 칸이 연 자식 창(로그인 팝업).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Owner {
    View(String),
    Popup { tab: String, label: String },
}

impl Owner {
    pub fn tab(&self) -> &str {
        match self {
            Owner::View(tab) | Owner::Popup { tab, .. } => tab,
        }
    }

    pub fn is_popup(&self) -> bool {
        matches!(self, Owner::Popup { .. })
    }

    /// 그 웹뷰의 이름 — 칸의 뷰는 칸 id, 자식 창은 창의 이름표.
    pub fn key(&self) -> &str {
        match self {
            Owner::View(tab) => tab,
            Owner::Popup { label, .. } => label,
        }
    }
}

/// 크기를 정한 팝업을 열 자리 — 연 칸 · 페이지가 연 주소(열지 못했을 때의 한 줄에 쓴다) · 창의 크기(DIP).
#[derive(Clone, Debug)]
pub struct PopupRequest {
    pub tab: String,
    pub url: String,
    pub width: f64,
    pub height: f64,
}

#[derive(Default)]
pub struct TabsState {
    tabs: Vec<Tab>,
    placements: Vec<(String, Rect)>,
    opening: HashSet<String>,
    focused: Option<String>,
    overlay: bool,
    restored: bool,
    settings: BrowserSettings,
    settings_read: bool,
    dirty: bool,
    quitting: bool,
    prompts: Vec<Prompt>,
    dialogs: Vec<Dialog>,
    downloads: Vec<Download>,
    popup_focus: HashMap<String, bool>,
}

impl TabsState {
    fn find(&self, id: &str) -> Option<&Tab> {
        is_tab_id(id).then(|| self.tabs.iter().find(|t| t.id == id)).flatten()
    }

    fn find_mut(&mut self, id: &str) -> Option<&mut Tab> {
        if !is_tab_id(id) {
            return None;
        }
        self.tabs.iter_mut().find(|t| t.id == id)
    }

    fn placed(&self, id: &str) -> Option<Rect> {
        self.placements.iter().find(|(p, _)| p == id).map(|(_, r)| *r)
    }

    fn shown(&self, tab: &Tab) -> bool {
        self.placed(&tab.id).is_some() && tab.cover.is_none() && !self.overlay && tab.state == TabState::Live && tab.live()
    }

    /// 칸의 뷰 만들기를 건다 — 칸이 있고 뷰도 다른 만들기도 없을 때만 새 갈림을 칸에 단다.
    fn begin_view(&mut self, id: &str) -> Begin {
        let Some(tab) = self.find_mut(id) else { return Begin::Skip };
        if let Some(view) = &tab.view {
            return Begin::Have(view.clone());
        }
        if tab.creating.is_some() {
            return Begin::Skip;
        }
        let launch = Arc::new(Launch::default());
        tab.creating = Some(launch.clone());
        Begin::Make(launch)
    }

    /// 만들기가 끝났다 — 그 갈림을 단 칸이 아직 있으면 갈림을 떼고 그 칸을 돌려준다. 그사이 닫혔으면 None.
    fn end_view(&mut self, id: &str, launch: &Arc<Launch>) -> Option<&mut Tab> {
        let tab = self.find_mut(id).filter(|t| t.creating.as_ref().is_some_and(|c| Arc::ptr_eq(c, launch)))?;
        tab.creating = None;
        Some(tab)
    }

    /// 칸을 목록에서 뺀다 — 그 칸의 자리 · 키를 거두고, 만드는 중인 뷰와 자식 창이 있으면 그 갈림을 같은 잠금 안에서 멈춘다. 주 스레드가 아직
    /// 그 만들기를 받지 않았어도 닫힌 칸의 주소는 실리지 않고 그 팝업은 새 창이 되지 않는다(이미 실은 뷰 · 창은 부르는 쪽이 이름으로 닫는다).
    fn take_tab(&mut self, id: &str) -> Option<Tab> {
        let at = self.tabs.iter().position(|t| t.id == id)?;
        let tab = self.tabs.remove(at);
        if let Some(launch) = &tab.creating {
            launch.cancel();
        }
        if let Some(slot) = &tab.popup {
            slot.launch.cancel();
        }
        self.placements.retain(|(p, _)| p != id);
        self.opening.remove(id);
        if self.focused.as_deref() == Some(id) {
            self.focused = None;
        }
        Some(tab)
    }

    /// 크기를 정한 팝업의 자리를 연 칸에 맡긴다 — 그 칸이 아직 목록에 있고 페이지가 살아 있으며(`Live`) 자식 창이 없을 때만이고, 그 창의 새
    /// 컨트롤러를 넘길지 가를 갈림을 돌려준다. 칸이 닫히면 갈림은 같은 잠금 안에서 멈추고, 이름표는 칸과 함께 `remove_tab` 에 넘어가 그 창이
    /// 닫힌다.
    fn reserve_popup(&mut self, tab: &str, label: &str) -> Option<Arc<Launch>> {
        let t = self.find_mut(tab).filter(|t| t.state == TabState::Live && t.popup.is_none())?;
        let launch = Arc::new(Launch::default());
        t.popup = Some(PopupSlot { label: label.to_owned(), launch: launch.clone() });
        self.popup_focus.insert(label.to_owned(), true);
        Some(launch)
    }

    /// 맡긴 자리가 아직 그 칸의 것인가 — 창을 만드는 사이 칸이 닫혔으면 거짓.
    fn holds_popup(&self, tab: &str, label: &str) -> bool {
        self.find(tab).and_then(|t| t.popup.as_ref()).is_some_and(|slot| slot.label == label)
    }

    /// 맡긴 자리를 푼다(자식 창을 만들지 못했거나 그 창이 없어졌다) — 아직 넘기지 않은 컨트롤러는 새 창이 되지 않는다.
    fn release_popup(&mut self, tab: &str, label: &str) {
        self.popup_focus.remove(label);
        if let Some(t) = self.find_mut(tab).filter(|t| t.popup.as_ref().is_some_and(|slot| slot.label == label)) {
            if let Some(slot) = t.popup.take() {
                slot.launch.cancel();
            }
        }
    }
}

/// 칸의 뷰 만들기를 걸어 본 결과.
enum Begin {
    /// 칸이 없거나 다른 만들기가 이미 돈다
    Skip,
    /// 칸에 뷰가 이미 있다
    Have(View),
    /// 새 만들기 — 그 갈림이 칸에 달렸다
    Make(Arc<Launch>),
}

pub struct Tabs {
    app: AppHandle,
    log: Logger,
    profile_dir: PathBuf,
    dev: bool,
    origins: Arc<Origins>,
    app_zoom: Arc<AtomicU64>,
    window_focused: Arc<AtomicBool>,
    state: Mutex<TabsState>,
    push_queued: AtomicBool,
    progress_queued: AtomicBool,
    persist_seq: AtomicU64,
    profile_ready: tokio::sync::Mutex<bool>,
    writing: tokio::sync::Mutex<()>,
}

pub struct TabsConfig {
    pub profile_dir: PathBuf,
    pub dev: bool,
    pub origins: Arc<Origins>,
    pub app_zoom: Arc<AtomicU64>,
    pub window_focused: Arc<AtomicBool>,
}

/// 셸 로그(데이터 뿌리 아래 — 사람이 공유하기도 한다)에 웹 칸은 이것으로만 적는다. 실리는 칸은 LOG_FIELDS 뿐이다(D189 4).
fn note_fields(fields: &[(&str, Value)]) -> Value {
    let mut out = Map::new();
    for (key, value) in fields {
        if LOG_FIELDS.contains(key) && !value.is_null() {
            out.insert((*key).to_owned(), value.clone());
        }
    }
    Value::Object(out)
}

impl Tabs {
    pub fn new(app: AppHandle, log: Logger, config: TabsConfig) -> Arc<Tabs> {
        Arc::new(Tabs {
            app,
            log,
            profile_dir: config.profile_dir,
            dev: config.dev,
            origins: config.origins,
            app_zoom: config.app_zoom,
            window_focused: config.window_focused,
            state: Mutex::new(TabsState { settings: DEFAULT_SETTINGS, ..TabsState::default() }),
            push_queued: AtomicBool::new(false),
            progress_queued: AtomicBool::new(false),
            persist_seq: AtomicU64::new(0),
            profile_ready: tokio::sync::Mutex::new(false),
            writing: tokio::sync::Mutex::new(()),
        })
    }

    pub(crate) fn lock(&self) -> MutexGuard<'_, TabsState> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub(crate) fn note(&self, level: &str, event: &str, fields: &[(&str, Value)]) {
        let message = format!("web tab {event}");
        let fields = note_fields(fields);
        match level {
            "warn" => self.log.warn(&message, &fields),
            "error" => self.log.error(&message, &fields),
            _ => self.log.info(&message, &fields),
        }
    }

    pub(crate) fn nabla(&self) -> Nabla {
        self.origins.nabla()
    }

    pub(crate) fn dev(&self) -> bool {
        self.dev
    }

    pub(crate) fn app(&self) -> &AppHandle {
        &self.app
    }

    pub(crate) fn profile_dir(&self) -> &std::path::Path {
        &self.profile_dir
    }

    // ---- 상태 밀기 · 탭 파일

    fn public_tab(tab: &Tab) -> Value {
        let cover = tab.cover.as_ref();
        let page = cover.is_none() && tab.state != TabState::Empty;
        let secure = if page && tab.url.to_ascii_lowercase().starts_with("https:") {
            Value::Bool(true)
        } else if page && tab.url.to_ascii_lowercase().starts_with("http:") {
            Value::Bool(false)
        } else {
            Value::Null
        };
        json!({
            "id": tab.id,
            "url": cover.map_or(tab.url.as_str(), |c| c.url.as_str()),
            "title": if cover.is_some() { "" } else { tab.title.as_str() },
            "state": cover.map_or(tab.state.as_str(), |c| c.state),
            "loading": cover.is_none() && tab.state == TabState::Live && tab.loading,
            "canGoBack": if cover.is_some() { tab.has_page() } else { tab.live() && tab.can_back },
            "canGoForward": cover.is_none() && tab.live() && tab.can_forward,
            "secure": secure,
            "blocked": cover.filter(|c| c.state == "blocked").and_then(|c| c.reason),
            "error": if cover.is_some() { Value::Null } else { tab.error.clone().unwrap_or(Value::Null) },
            "notice": tab.notice.clone().unwrap_or(Value::Null),
            "opener": tab.opener,
        })
    }

    /// 화면으로 가는 것 — 메타데이터와, 페이지가 사람에게 띄운 대화상자의 글뿐이다(D189 4).
    pub fn snapshot(&self) -> Value {
        let st = self.lock();
        let page_host = |tab: &str| st.find(tab).and_then(|t| prompt_host(&t.url));
        json!({
            "tabs": st.tabs.iter().map(Tabs::public_tab).collect::<Vec<_>>(),
            "focused": st.focused,
            "prompts": st.prompts.iter().map(|p| json!({ "id": p.id, "tab": p.tab, "host": p.host, "page": page_host(&p.tab), "devices": p.devices })).collect::<Vec<_>>(),
            "dialogs": st.dialogs.iter().map(|d| json!({
                "id": d.id, "tab": d.tab, "host": d.host, "page": d.page, "type": d.kind, "message": d.message, "defaultText": d.default_text, "blockable": d.blockable,
            })).collect::<Vec<_>>(),
            "downloads": st.downloads.iter().filter(|d| d.chosen || d.state != "progressing").map(|d| json!({
                "id": d.id, "name": d.name, "state": d.state, "received": d.received, "total": d.total,
            })).collect::<Vec<_>>(),
            "settings": { "restoreTabs": st.settings.restore_tabs },
        })
    }

    /// 바뀔 때마다 통째로 민다 — 한 틱의 여러 사건은 한 번으로.
    pub(crate) fn push(self: &Arc<Self>) {
        if self.push_queued.swap(true, Ordering::SeqCst) {
            return;
        }
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            tokio::task::yield_now().await;
            me.push_queued.store(false, Ordering::SeqCst);
            let snapshot = me.snapshot();
            crate::ipc::push(&me.app, CHANNEL_STATE, &snapshot);
        });
    }

    /// 내려받기 진행은 모아서 민다.
    pub(crate) fn progressed(self: &Arc<Self>) {
        if self.progress_queued.swap(true, Ordering::SeqCst) {
            return;
        }
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(PROGRESS_PUSH).await;
            me.progress_queued.store(false, Ordering::SeqCst);
            me.push();
        });
    }

    pub(crate) fn changed(self: &Arc<Self>, persist: bool) {
        self.push();
        if persist {
            self.schedule_persist();
        }
    }

    pub(crate) fn set_notice(self: &Arc<Self>, tab: &str, notice: Value) {
        if let Some(t) = self.lock().find_mut(tab) {
            t.notice = Some(notice);
        }
        self.push();
    }

    fn persist_rows(st: &TabsState) -> Vec<TabRow> {
        st.tabs
            .iter()
            .filter(|t| t.state != TabState::Empty && is_web(&t.url))
            .map(|t| TabRow { id: t.id.clone(), url: t.url.clone(), title: t.title.clone() })
            .collect()
    }

    pub(crate) fn schedule_persist(self: &Arc<Self>) {
        {
            let mut st = self.lock();
            st.dirty = true;
            if st.quitting {
                return;
            }
        }
        let seq = self.persist_seq.fetch_add(1, Ordering::SeqCst) + 1;
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(PERSIST_DELAY).await;
            if me.persist_seq.load(Ordering::SeqCst) == seq {
                me.write_tabs().await;
            }
        });
    }

    async fn write_tabs(self: &Arc<Self>) {
        let _turn = self.writing.lock().await;
        let rows = {
            let mut st = self.lock();
            if !st.dirty {
                return;
            }
            st.dirty = false;
            if !st.settings.restore_tabs {
                return;
            }
            Tabs::persist_rows(&st)
        };
        let file = self.profile_dir.join(TAB_FILE);
        if rows.is_empty() && !file.exists() {
            return;
        }
        let written = match self.ensure_profile().await {
            Ok(()) => write_atomic(file, serialize_tab_file(&rows)).await,
            Err(code) => Err(code.to_owned()),
        };
        if let Err(code) = written {
            self.note("warn", "tab file not written", &[("code", json!(code))]);
        }
    }

    /// 탭 파일과 옆에 남긴 사본을 지운다 — 되살리기를 끄거나 사람이 지우기를 골랐을 때. 지우지 못한 것이 있으면 그 오류의 종류를 돌려준다.
    async fn drop_tab_file(&self) -> Result<(), String> {
        self.lock().dirty = false;
        self.persist_seq.fetch_add(1, Ordering::SeqCst);
        let _turn = self.writing.lock().await;
        if !plain_profile(&self.profile_dir) {
            return Ok(());
        }
        let file = self.profile_dir.join(TAB_FILE);
        let mut failed = None;
        for name in [file.clone(), file.with_extension("json.corrupt"), file.with_extension("json.tmp")] {
            if let Err(e) = std::fs::remove_file(&name) {
                if e.kind() != std::io::ErrorKind::NotFound {
                    let code = format!("{:?}", e.kind());
                    self.note("warn", "tab file not removed", &[("code", json!(code))]);
                    failed.get_or_insert(code);
                }
            }
        }
        failed.map_or(Ok(()), Err)
    }

    fn read_settings(&self, st: &mut TabsState) {
        if st.settings_read {
            return;
        }
        st.settings_read = true;
        if !plain_profile(&self.profile_dir) {
            return;
        }
        if let Ok(text) = std::fs::read_to_string(self.profile_dir.join(SETTINGS_FILE)) {
            st.settings = parse_settings(&text);
        }
    }

    /// 탭 파일을 읽어 칸을 되살린다(Q4 — 주소 · 제목 · 순서만, 보일 때 싣는다). 첫 IPC 때 한 번.
    pub fn restore(&self) {
        let nabla = self.nabla();
        let mut st = self.lock();
        if st.restored {
            return;
        }
        st.restored = true;
        self.read_settings(&mut st);
        if !st.settings.restore_tabs {
            return;
        }
        let Ok(meta) = std::fs::symlink_metadata(&self.profile_dir) else { return };
        if !meta.is_dir() || !plain_profile(&self.profile_dir) {
            self.note("warn", "profile is not a plain folder; tabs not restored", &[]);
            return;
        }
        let file = self.profile_dir.join(TAB_FILE);
        let Ok(text) = std::fs::read_to_string(&file) else { return };
        let (rows, corrupt) = parse_tab_file(&text, &nabla, OUTSIDE_ONLY);
        if corrupt {
            let _ = std::fs::rename(&file, file.with_extension("json.corrupt"));
            self.note("warn", "tab file was unreadable; kept aside", &[]);
        }
        let count = rows.len();
        for row in rows {
            if st.find(&row.id).is_none() {
                st.tabs.push(Tab::new(row.id, row.url, row.title, TabState::Restored, None));
            }
        }
        if count > 0 {
            self.note("info", "restored", &[("count", json!(count))]);
        }
    }

    // ---- 세션(프로필)

    pub(crate) async fn ensure_profile(&self) -> Result<(), &'static str> {
        let mut ready = self.profile_ready.lock().await;
        if *ready {
            return Ok(());
        }
        let dir = self.profile_dir.clone();
        let made = tauri::async_runtime::spawn_blocking(move || ensure_private_dir(&dir)).await.map_err(|_| "profile-acl")?;
        match made {
            Ok(_) => {
                *ready = true;
                self.note("info", "profile ready", &[]);
                Ok(())
            }
            Err(err) => Err(err.code()),
        }
    }

    // ---- 뷰

    /// 칸의 웹뷰 — 없으면 만든다(사건을 모두 건 뒤에 주소를 싣는다, `host::open_tab`). 만들기의 갈림은 주 스레드에 보내기 전에 칸에 달아,
    /// 기다리는 사이 칸이 닫히면 그 만들기가 멈춘다. 닫혔으면 None.
    async fn open_view(self: &Arc<Self>, id: &str, url: &str) -> Result<Option<View>, &'static str> {
        {
            let st = self.lock();
            match st.find(id) {
                None => return Ok(None),
                Some(tab) if tab.view.is_some() => return Ok(tab.view.clone()),
                Some(_) => {}
            }
        }
        self.ensure_profile().await?;
        let launch = match self.lock().begin_view(id) {
            Begin::Skip => return Ok(None),
            Begin::Have(view) => return Ok(Some(view)),
            Begin::Make(launch) => launch,
        };
        let made = host::open_tab(self, id, url, launch.clone()).await;
        let (out, orphan) = {
            let mut st = self.lock();
            match (st.end_view(id, &launch), made) {
                (Some(tab), Ok(view)) => {
                    tab.view = Some(view.clone());
                    (Ok(Some(view)), None)
                }
                (Some(_), Err(code)) => (Err(code), None),
                // 그사이 칸이 닫혔다 — 시작 전이면 멈췄고, 막 주소를 실었으면 그 뷰를 여기서도 닫는다
                (None, made) => (Ok(None), made.ok()),
            }
        };
        if let Some(view) = orphan {
            view.close();
        }
        if matches!(out, Ok(Some(_))) {
            self.note("info", "view created", &[("tab", json!(id))]);
        }
        out
    }

    /// 뷰를 보이거나 숨기고 제자리에 놓는다 — 화면이 자리를 보낸 칸은 모두 보인다. 키가 든 뷰를 숨기면 앱 문서로 포커스를 돌린다. 자리(DIP)는
    /// 창의 배율을 곱해 물리 픽셀로 놓는다(컨트롤러의 자리는 물리 픽셀이다).
    pub(crate) fn layout(&self) {
        let scale = self.app.get_window(crate::MAIN_WINDOW).and_then(|w| w.scale_factor().ok()).unwrap_or(1.0);
        let moves: Vec<(View, Option<Rect>, bool)> = {
            let st = self.lock();
            st.tabs
                .iter()
                .filter_map(|tab| {
                    let view = tab.view.clone()?;
                    let place = st.shown(tab).then(|| st.placed(&tab.id)).flatten();
                    let refocus = place.is_none() && st.focused.as_deref() == Some(tab.id.as_str());
                    Some((view, place, refocus))
                })
                .collect()
        };
        for (view, place, refocus) in moves {
            match place {
                Some(r) => view.place(Some(physical(r, scale))),
                None => {
                    view.place(None);
                    if refocus {
                        self.focus_app();
                    }
                }
            }
        }
    }

    /// 셸 창이 움직였다 — 웹 칸 · 자식 창의 드롭다운 · IME 창이 따라오게 알린다.
    pub(crate) fn parent_moved(&self) {
        let views: Vec<View> = self.lock().tabs.iter().filter_map(|t| t.view.clone()).collect();
        for view in views {
            view.parent_moved();
        }
    }

    pub(crate) fn focus_app(&self) {
        if let Some(main) = self.app.get_webview(crate::MAIN_WEBVIEW) {
            let _ = main.set_focus();
        }
    }

    fn cover_with(self: &Arc<Self>, id: &str, state: &'static str, url: &str, reason: Option<&'static str>) -> &'static str {
        if let Some(tab) = self.lock().find_mut(id) {
            tab.cover = Some(Cover { state, url: url.to_owned(), reason });
            tab.asked = false;
        }
        self.layout();
        self.push();
        if state == "outside" {
            "outside"
        } else {
            reason.unwrap_or("blocked")
        }
    }

    /// 주소를 칸에 싣는다 — 부르는 쪽이 판정했어도 여기서 한 번 더 본다.
    async fn load(self: &Arc<Self>, id: &str, url: &str) -> Result<&'static str, &'static str> {
        match top_level_verdict(url, &self.nabla(), OUTSIDE_ONLY) {
            Verdict::Outside => return Ok(self.cover_with(id, "outside", url, None)),
            Verdict::Allow => {}
            other => return Ok(self.cover_with(id, "blocked", url, Some(other.as_str()))),
        }
        let existed = self.lock().find(id).is_some_and(Tab::live);
        let Some(view) = self.open_view(id, url).await? else { return Ok("closed") };
        {
            let mut st = self.lock();
            let Some(tab) = st.find_mut(id) else { return Ok("closed") };
            if tab.url != url {
                tab.title.clear();
            }
            tab.state = TabState::Live;
            tab.url = url.to_owned();
            tab.cover = None;
            tab.error = None;
            tab.notice = None;
            tab.loading = true;
        }
        self.layout();
        self.changed(true);
        if existed {
            view.navigate(url);
        }
        Ok("allow")
    }

    /// 칸을 목록에서 거둔다. 그 칸의 묻기는 거절로 닫는다. 닫은 뒤 그 구획에서 어느 칸이 보일지는 화면이 정한다(D196).
    pub(crate) fn remove_tab(self: &Arc<Self>, id: &str, force: bool) {
        let Some(tab) = self.lock().take_tab(id) else { return };
        self.settle_tab(id, "closed");
        self.drop_dialogs(id);
        if let Some(slot) = tab.popup {
            self.close_popup(&slot.label, force);
        }
        // 만들기는 위의 잠금 안에서 멈췄다. 이미 주소를 실은 뷰(`view` 가 아직 비었을 수 있다)는 이름으로 닫는다
        tab.view.unwrap_or_else(|| host::view(&self.app, id)).close();
        self.note("info", "closed", &[("tab", json!(id))]);
        self.layout();
        self.changed(true);
    }

    /// 페이지가 연 이동을 막았다(D189 1 · 5). 연결 앱 스킴은 한 줄 알림, 바깥 전용은 덮개, 앱 출처 · 금지 스킴은 페이지가 이미 있으면 한 줄
    /// 알림이고 아직 없으면 막힘 덮개다. 자식 창에서 막힌 것은 연 칸의 한 줄이다.
    fn refused(self: &Arc<Self>, owner: &Owner, verdict: Verdict, url: &str) {
        let tab = owner.tab().to_owned();
        self.note("info", "blocked navigation", &[("tab", json!(tab)), ("reason", json!(verdict.as_str()))]);
        if verdict == Verdict::External {
            return self.set_notice(&tab, json!({ "kind": "external" }));
        }
        if owner.is_popup() {
            let notice =
                if verdict == Verdict::Outside { json!({ "kind": "outside", "url": url }) } else { json!({ "kind": "blocked", "reason": verdict.as_str() }) };
            return self.set_notice(&tab, notice);
        }
        if verdict == Verdict::Outside {
            self.cover_with(&tab, "outside", url, None);
            return;
        }
        let has_page = self.lock().find(&tab).is_some_and(Tab::has_page);
        if !has_page {
            self.cover_with(&tab, "blocked", url, Some(verdict.as_str()));
            return;
        }
        self.set_notice(&tab, json!({ "kind": "blocked", "reason": verdict.as_str() }));
    }

    /// 주 프레임 이동(링크 · location 바꾸기 · 서버 리다이렉트 · 셸이 연 주소)의 문.
    pub(crate) fn allow_top_navigation(self: &Arc<Self>, owner: &Owner, url: &str) -> bool {
        let verdict = top_level_verdict(url, &self.nabla(), OUTSIDE_ONLY);
        if verdict == Verdict::Allow {
            if let Owner::View(id) = owner {
                if let Some(tab) = self.lock().find_mut(id) {
                    tab.loading = true;
                }
                self.push();
            }
            return true;
        }
        let me = self.clone();
        let owner = owner.clone();
        let url = url.to_owned();
        tauri::async_runtime::spawn(async move { me.refused(&owner, verdict, &url) });
        false
    }

    pub(crate) fn title_changed(self: &Arc<Self>, id: &str, title: &str) {
        if let Some(tab) = self.lock().find_mut(id) {
            tab.title = cap_title(title);
        }
        self.changed(true);
    }

    // ---- 새 창(D189 6)

    pub(crate) fn is_active(&self, owner: &Owner) -> bool {
        let st = self.lock();
        match owner {
            Owner::Popup { label, .. } => st.popup_focus.get(label).copied().unwrap_or(false),
            Owner::View(id) => {
                st.find(id).is_some_and(|t| st.shown(t)) && self.window_focused.load(Ordering::SeqCst) && st.focused.as_deref() == Some(id.as_str())
            }
        }
    }

    /// 페이지가 연 새 창의 판정 — 막을 것은 한 줄 알림으로, 새 칸은 연 칸 뒤에 두고, 크기를 정한 팝업이면 그 자리를 돌려준다(부르는 쪽이 새 창
    /// 요청을 쥔 채 `open_popup` 으로 자식 창을 연다). `size` 는 페이지가 정한 창의 크기(DIP)다.
    pub(crate) fn new_window(self: &Arc<Self>, owner: &Owner, url: &str, size: Option<(f64, f64)>) -> Option<PopupRequest> {
        let tab = owner.tab().to_owned();
        let verdict = window_open_verdict(url, size.is_some(), &self.nabla(), self.is_active(owner), owner.is_popup(), OUTSIDE_ONLY);
        match verdict {
            WindowOpen::Deny(reason) => {
                let code = match reason {
                    DenyReason::Popup => "popup",
                    DenyReason::Verdict(v) => v.as_str(),
                };
                self.note("info", "blocked a new window", &[("tab", json!(tab)), ("reason", json!(code))]);
                match reason {
                    DenyReason::Popup => self.set_notice(&tab, json!({ "kind": "popup", "url": url })),
                    DenyReason::Verdict(Verdict::Outside) => self.set_notice(&tab, json!({ "kind": "outside", "url": url })),
                    DenyReason::Verdict(Verdict::External) => self.set_notice(&tab, json!({ "kind": "external" })),
                    DenyReason::Verdict(_) => {}
                }
                None
            }
            WindowOpen::Popup => {
                let existing = self.lock().find(&tab).and_then(|t| t.popup.as_ref().map(|slot| slot.label.clone()));
                if let Some(window) = existing.and_then(|l| self.app.get_window(&l)) {
                    let _ = window.set_focus();
                    return None;
                }
                let (width, height) = policy::popup_size(size.map(|s| s.0), size.map(|s| s.1));
                Some(PopupRequest { tab, url: url.to_owned(), width, height })
            }
            WindowOpen::Tab => {
                self.adopt_tab(&tab, url);
                None
            }
        }
    }

    /// 페이지가 연 새 칸 — 연 칸 바로 뒤에 두고 연 칸을 `opener` 로 알린다(D196). 칸은 되살린 칸처럼 주소만 쥐고, 화면이 놓으면 싣는다.
    fn adopt_tab(self: &Arc<Self>, opener: &str, url: &str) {
        let id = self.new_id();
        {
            let mut st = self.lock();
            let mut tab = Tab::new(
                id.clone(),
                if url == "about:blank" { String::new() } else { url.to_owned() },
                String::new(),
                TabState::Restored,
                Some(opener.to_owned()),
            );
            tab.asked = true;
            if tab.url.is_empty() {
                tab.state = TabState::Empty;
            }
            let at = st.tabs.iter().position(|t| t.id == opener).map_or(st.tabs.len(), |i| i + 1);
            st.tabs.insert(at, tab);
        }
        self.note("info", "opened by a page", &[("tab", json!(id)), ("reason", json!("foreground"))]);
        self.changed(true);
        self.reveal_later(&id, false);
    }

    /// 크기를 정한 팝업(로그인)의 자식 창 — 같은 세션(연 칸의 환경), preload · Tauri IPC 없음, 같은 이동 규칙. 그 안에서 연 것은 새 웹 칸이다.
    /// 새 창 사건 안(UI 스레드)에서 부른다. 창은 그 사건이 끝난 뒤 같은 스레드의 메시지 고리에서 만들고, 그 창에 붙인 새 컨트롤러를 쥐어 둔 새
    /// 창 요청(`request`)에 넘긴다(`host::attach_popup`). 미루지 못하면 요청은 그 자리에서 거절로 닫힌다(`host::open_new_window_later`).
    pub(crate) fn open_popup(self: &Arc<Self>, popup: PopupRequest, request: String) {
        let me = self.clone();
        host::open_new_window_later(request, Box::new(move |request| me.open_popup_now(popup, request)));
    }

    /// UI 스레드에서 자식 창을 연다 — 요청이 메시지 고리에서 기다리는 사이 연 칸이 닫혔거나(또는 페이지가 멈췄거나 이미 자식 창이 있으면) 창을
    /// 만들지 않고 새 창 요청을 거절로 닫는다(`window.open` 이 null). 자리와 그 갈림은 창을 만들기 전에 칸의 잠금 안에서 맡긴다.
    fn open_popup_now(self: &Arc<Self>, popup: PopupRequest, request: String) {
        let label = random_token("bw");
        let Some(launch) = self.lock().reserve_popup(&popup.tab, &label) else {
            self.note("info", "pop-up not opened", &[("tab", json!(popup.tab)), ("reason", json!("closed"))]);
            return host::decline_new_window(&request);
        };
        match self.popup_window(&popup, &label) {
            Ok(parent) => host::attach_popup(self.clone(), &request, &popup, label, parent, launch),
            Err(code) => {
                self.lock().release_popup(&popup.tab, &label);
                host::decline_new_window(&request);
                if code == "closed" {
                    self.note("info", "pop-up not opened", &[("tab", json!(popup.tab)), ("reason", json!(code))]);
                } else {
                    self.popup_failed(&popup.tab, &popup.url, None, code);
                }
            }
        }
    }

    /// 자식 창 하나(웹뷰 없음) — 셸 창의 가운데, 셸 창이 주인. `label` 은 연 칸에 이미 맡긴 이름표다. 창을 만드는 사이 칸이 닫혔으면 그 창을
    /// 없애고 `closed` 다. 창의 사건(포커스 · 크기 · 닫기)을 그 창의 웹뷰와 칸의 장부에 잇는다.
    fn popup_window(self: &Arc<Self>, popup: &PopupRequest, label: &str) -> Result<isize, &'static str> {
        let mut builder = tauri::window::WindowBuilder::new(&self.app, label).title("").inner_size(popup.width, popup.height).minimizable(false);
        if let Some(main) = self.app.get_window(crate::MAIN_WINDOW) {
            if let (Ok(pos), Ok(size), Ok(scale)) = (main.outer_position(), main.outer_size(), main.scale_factor()) {
                let pos = pos.to_logical::<f64>(scale);
                let size = size.to_logical::<f64>(scale);
                builder = builder.position((pos.x + (size.width - popup.width) / 2.0).round(), (pos.y + (size.height - popup.height) / 2.0).round());
            }
            #[cfg(windows)]
            if let Ok(hwnd) = main.hwnd() {
                builder = builder.owner_raw(hwnd);
            }
        }
        let window = builder.build().map_err(|_| "window")?;
        #[cfg(windows)]
        let parent = window.hwnd().map(|h| h.0 as isize).ok();
        #[cfg(not(windows))]
        let parent = Some(0isize);
        // 창이 생기기 전에 칸이 닫혔으면 `remove_tab` 은 이 창을 찾지 못했다 — 여기서 없앤다. 이 뒤로 닫히는 칸은 이 창을 이름표로 찾아 닫는다
        let held = self.lock().holds_popup(&popup.tab, label);
        let Some(parent) = parent.filter(|_| held) else {
            let _ = window.destroy();
            return Err(if held { "window" } else { "closed" });
        };
        let me = self.clone();
        let (key, tab_id) = (label.to_owned(), popup.tab.clone());
        window.on_window_event(move |event| match event {
            tauri::WindowEvent::Focused(focused) => {
                me.lock().popup_focus.insert(key.clone(), *focused);
            }
            tauri::WindowEvent::Resized(size) => {
                let bounds = Bounds { x: 0, y: 0, width: i32::try_from(size.width).unwrap_or(0), height: i32::try_from(size.height).unwrap_or(0) };
                host::view(me.app(), &key).place(Some(bounds));
            }
            // 웹뷰를 창보다 먼저 닫는다 — 닫기를 누르거나 페이지가 window.close() 를 불렀다
            tauri::WindowEvent::CloseRequested { .. } => host::view(me.app(), &key).close(),
            tauri::WindowEvent::Destroyed => {
                host::view(me.app(), &key).close();
                me.lock().release_popup(&tab_id, &key);
            }
            _ => {}
        });
        self.note("info", "pop-up window", &[("tab", json!(popup.tab))]);
        Ok(parent)
    }

    /// 자식 창을 열지 못했다 — 만든 창은 없애고, 연 칸에 막힌 팝업의 한 줄(그 주소를 칸으로 열 수 있다)을 남긴다.
    pub(crate) fn popup_failed(self: &Arc<Self>, tab: &str, url: &str, label: Option<&str>, code: &str) {
        self.note("warn", "pop-up not opened", &[("tab", json!(tab)), ("code", json!(code))]);
        if let Some(window) = label.and_then(|l| self.app.get_window(l)) {
            let _ = window.destroy();
        }
        self.set_notice(tab, json!({ "kind": "popup", "url": url }));
    }

    /// 칸의 자식 창을 닫는다 — `force`(지우기)면 묻지 않고 없앤다.
    fn close_popup(&self, label: &str, force: bool) {
        let Some(window) = self.app.get_window(label) else { return host::view(&self.app, label).close() };
        if force {
            host::view(&self.app, label).close();
            let _ = window.destroy();
        } else {
            let _ = window.close();
        }
    }

    // ---- 마이크 · 카메라 묻기(PRD §6.6 · Q5 (a))

    /// 사람에게 묻는다 — 누가 · 무엇을 말할 수 없거나 그 칸에 쌓인 묻기가 상한이면 묻지 않는다(None — 부르는 쪽이 거절한다).
    pub(crate) fn open_prompt(self: &Arc<Self>, tab: &str, host: Option<String>, devices: Vec<&'static str>) -> Option<String> {
        let host = host?;
        if devices.is_empty() {
            return None;
        }
        let id = {
            let mut st = self.lock();
            if st.prompts.iter().filter(|p| p.tab == tab).count() >= policy::MAX_PROMPTS_PER_TAB {
                return None;
            }
            let id = loop {
                let id = random_token("bp");
                if !st.prompts.iter().any(|p| p.id == id) {
                    break id;
                }
            };
            st.prompts.push(Prompt { id: id.clone(), tab: tab.to_owned(), host, devices });
            id
        };
        self.note("info", "permission asked", &[("tab", json!(tab)), ("kind", json!("media"))]);
        let me = self.clone();
        let timer_id = id.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(Duration::from_millis(policy::PROMPT_TIMEOUT_MS)).await;
            me.settle(&timer_id, false, "timeout");
        });
        self.push();
        Some(id)
    }

    /// 묻기를 닫는다 — 답은 한 번만 간다. 사람이 답했으면 페이지로 포커스를 돌려준다. 시간이 다 돼 거절됐으면 칸에 한 줄을 남긴다.
    pub(crate) fn settle(self: &Arc<Self>, id: &str, allow: bool, reason: &str) -> bool {
        let (prompt, focus_view) = {
            let mut st = self.lock();
            let Some(at) = st.prompts.iter().position(|p| p.id == id) else { return false };
            let prompt = st.prompts.remove(at);
            let focus_view = (reason == "person").then(|| st.find(&prompt.tab).filter(|t| st.shown(t)).and_then(|t| t.view.clone())).flatten();
            (prompt, focus_view)
        };
        if allow {
            self.note("info", "permission allowed", &[("tab", json!(prompt.tab)), ("kind", json!("media"))]);
        } else {
            self.note("info", "permission refused", &[("tab", json!(prompt.tab)), ("kind", json!("media")), ("reason", json!(reason))]);
        }
        if let Some(view) = focus_view {
            view.focus();
        }
        if reason == "timeout" {
            self.set_notice(&prompt.tab, json!({ "kind": "media", "devices": prompt.devices }));
        }
        wv2::complete_prompt(&self.app, id, allow);
        self.push();
        true
    }

    pub(crate) fn settle_tab(self: &Arc<Self>, tab: &str, reason: &str) {
        let ids: Vec<String> = self.lock().prompts.iter().filter(|p| p.tab == tab).map(|p| p.id.clone()).collect();
        for id in ids {
            self.settle(&id, false, reason);
        }
    }

    // ---- 페이지의 alert · confirm · prompt(D192)

    /// 칸의 대화상자 — 도구 줄 아래 띠에 출처를 붙여 그린다. 같은 출처의 둘째부터 "더 띄우지 않기" 를 준다. None 이면 바로 아니오로 닫는다.
    pub(crate) fn open_dialog(self: &Arc<Self>, tab: &str, kind: &'static str, origin: &str, message: &str, default_text: &str) -> Option<String> {
        let id = {
            let mut st = self.lock();
            let page = st.find(tab).and_then(|t| prompt_host(&t.page_url));
            let gate = {
                let t = st.find_mut(tab)?;
                policy::dialog_gate(&mut t.dialog_counts, origin)
            };
            let policy::DialogGate::Show { blockable } = gate else { return None };
            if st.dialogs.iter().filter(|d| d.tab == tab).count() >= policy::MAX_DIALOGS_PER_TAB {
                return None;
            }
            let id = loop {
                let id = random_token("bg");
                if !st.dialogs.iter().any(|d| d.id == id) {
                    break id;
                }
            };
            st.dialogs.push(Dialog {
                id: id.clone(),
                tab: tab.to_owned(),
                origin: origin.to_owned(),
                host: prompt_host(origin),
                page,
                kind,
                message: policy::dialog_text(message, policy::MAX_DIALOG_TEXT),
                default_text: if kind == "prompt" { policy::dialog_text(default_text, policy::MAX_PROMPT_TEXT) } else { String::new() },
                blockable,
            });
            id
        };
        self.note("info", "page dialog", &[("tab", json!(tab)), ("kind", json!(kind))]);
        // 보이고 키도 든 칸일 때만 앱 문서로 키를 옮긴다 — 보이기만 하는 칸의 것은 띠만 그리고 키를 두고 간다(쓰던 글이 그 사이트로 가지 않게)
        if self.is_active(&Owner::View(tab.to_owned())) {
            self.focus_app();
        }
        self.push();
        Some(id)
    }

    /// 자식 창의 대화상자를 띄울지 — 같은 출처 규칙만 잰다.
    pub(crate) fn popup_dialog_gate(&self, tab: &str, origin: &str) -> Option<bool> {
        let mut st = self.lock();
        let t = st.find_mut(tab)?;
        match policy::dialog_gate(&mut t.dialog_counts, origin) {
            policy::DialogGate::Show { blockable } => Some(blockable),
            policy::DialogGate::Hide => None,
        }
    }

    pub(crate) fn block_origin(&self, tab: &str, origin: &str) {
        if let Some(t) = self.lock().find_mut(tab) {
            t.dialog_counts.insert(origin.to_owned(), -1);
        }
    }

    /// 칸의 띠에서 누른 답 — ok · text(prompt 의 글) · block("더 띄우지 않기"). 답한 뒤 페이지로 포커스를 돌려준다.
    fn answer_dialog(self: &Arc<Self>, payload: &Value) -> Value {
        let id = payload.get("dialogId").and_then(Value::as_str).filter(|id| is_dialog_id(id)).unwrap_or("");
        let (entry, view) = {
            let mut st = self.lock();
            let Some(at) = st.dialogs.iter().position(|d| d.id == id) else { return json!({ "error": "dialog" }) };
            let entry = st.dialogs.remove(at);
            let view = st.find(&entry.tab).filter(|t| st.shown(t)).and_then(|t| t.view.clone());
            (entry, view)
        };
        if payload.get("block") == Some(&Value::Bool(true)) && entry.blockable {
            self.block_origin(&entry.tab, &entry.origin);
        }
        if let Some(view) = view {
            view.focus();
        }
        let accepted = entry.kind == "alert" || payload.get("ok") == Some(&Value::Bool(true));
        let text = if entry.kind == "prompt" && accepted {
            Some(policy::dialog_text(payload.get("text").and_then(Value::as_str).unwrap_or(""), policy::MAX_PROMPT_TEXT))
        } else {
            None
        };
        wv2::complete_dialog(&self.app, &entry.id, accepted, text);
        self.push();
        json!({ "ok": true })
    }

    /// 칸이 닫히거나 다른 문서로 가거나 무너졌다 — 기다리던 대화상자를 거절로 끝내고 띠에서 걷는다.
    pub(crate) fn drop_dialogs(self: &Arc<Self>, tab: &str) {
        let ids: Vec<String> = {
            let mut st = self.lock();
            let ids = st.dialogs.iter().filter(|d| d.tab == tab).map(|d| d.id.clone()).collect();
            st.dialogs.retain(|d| d.tab != tab);
            ids
        };
        for id in &ids {
            wv2::complete_dialog(&self.app, id, false, None);
        }
        if !ids.is_empty() {
            self.push();
        }
    }

    // ---- 내려받기(D189 8)

    /// 받는가 — 보이고 포커스된 칸 · 자식 창의 것과 사람이 막 연 주소의 것뿐이다(D196).
    pub(crate) fn download_allowed(self: &Arc<Self>, owner: &Owner) -> bool {
        let active = self.is_active(owner);
        let mut st = self.lock();
        let tab_id = owner.tab().to_owned();
        let focused = st.focused.clone();
        let Some(tab) = st.find(&tab_id) else { return false };
        let asked = !owner.is_popup() && tab.asked;
        let shown = st.shown(tab);
        let opener = tab.opener.clone();
        if asked {
            if let Some(t) = st.find_mut(&tab_id) {
                t.asked = false;
            }
        }
        let other_focused = focused.as_ref().is_some_and(|f| *f != tab_id && Some(f) != opener.as_ref());
        let accept = download_verdict(active, asked, shown, other_focused);
        drop(st);
        if !accept {
            self.set_notice(&tab_id, json!({ "kind": "download" }));
            self.note("info", "download cancelled", &[("tab", json!(tab_id)), ("reason", json!("inactive"))]);
        }
        accept
    }

    pub(crate) fn add_download(self: &Arc<Self>, tab: &str, name: &str, total: u64) -> String {
        let id = {
            let mut st = self.lock();
            let id = loop {
                let id = random_token("bd");
                if !st.downloads.iter().any(|d| d.id == id) {
                    break id;
                }
            };
            st.downloads.insert(
                0,
                Download {
                    id: id.clone(),
                    tab: tab.to_owned(),
                    chosen: false,
                    state: "progressing",
                    received: 0,
                    total,
                    name: policy::download_name(name),
                    path: None,
                },
            );
            cap_downloads(&mut st.downloads);
            id
        };
        self.note("info", "download", &[("tab", json!(tab))]);
        id
    }

    pub(crate) fn download_chosen(self: &Arc<Self>, id: &str, path: Option<PathBuf>) {
        {
            let mut st = self.lock();
            match path {
                Some(path) => {
                    if let Some(d) = st.downloads.iter_mut().find(|d| d.id == id) {
                        d.chosen = true;
                        d.name = policy::download_name(&path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default());
                        d.path = Some(path);
                    }
                }
                None => st.downloads.retain(|d| d.id != id),
            }
        }
        self.push();
    }

    pub(crate) fn download_progress(self: &Arc<Self>, id: &str, received: u64, total: u64) {
        if let Some(d) = self.lock().downloads.iter_mut().find(|d| d.id == id) {
            d.received = received;
            if total > 0 {
                d.total = total;
            }
        }
        self.progressed();
    }

    pub(crate) fn download_done(self: &Arc<Self>, id: &str, state: &'static str) {
        let tab = {
            let mut st = self.lock();
            let tab = st.downloads.iter().find(|d| d.id == id).map(|d| d.tab.clone());
            if let Some(d) = st.downloads.iter_mut().find(|d| d.id == id) {
                d.state = state;
            }
            if state == "cancelled" {
                st.downloads.retain(|d| d.id != id || d.chosen);
            }
            tab
        };
        self.note("info", "download ended", &[("tab", json!(tab)), ("kind", json!(state))]);
        self.push();
    }

    /// 화면의 표시에서 누른 것 — cancel(받는 중) · show(끝난 것을 폴더에서 — 열지 않는다) · dismiss(끝난 것을 목록에서 뺀다).
    fn download_action(self: &Arc<Self>, payload: &Value) -> Value {
        let id = payload.get("downloadId").and_then(Value::as_str).filter(|id| is_download_id(id)).unwrap_or("");
        let action = payload.get("action").and_then(Value::as_str).unwrap_or("");
        let row = self.lock().downloads.iter().find(|d| d.id == id).cloned();
        let Some(row) = row else { return json!({ "error": "download" }) };
        match action {
            "cancel" if row.state == "progressing" => {
                wv2::cancel_download(&self.app, id);
                json!({ "ok": true })
            }
            "show" if row.state == "completed" => {
                if let Some(path) = &row.path {
                    crate::ipc::show_in_folder(path);
                }
                self.note("info", "download shown", &[("tab", json!(row.tab))]);
                json!({ "ok": true })
            }
            "dismiss" if row.state != "progressing" => {
                self.lock().downloads.retain(|d| d.id != id);
                self.push();
                json!({ "ok": true })
            }
            _ => json!({ "error": "download" }),
        }
    }

    // ---- 페이지 사건(webview2.rs 가 부른다)

    pub(crate) fn focus_changed(self: &Arc<Self>, tab: &str, focused: bool) {
        let mut st = self.lock();
        if focused {
            st.focused = Some(tab.to_owned());
        } else if st.focused.as_deref() == Some(tab) {
            st.focused = None;
        } else {
            return;
        }
        drop(st);
        self.push();
    }

    pub(crate) fn history_changed(self: &Arc<Self>, tab: &str, back: bool, forward: bool) {
        if let Some(t) = self.lock().find_mut(tab) {
            t.can_back = back;
            t.can_forward = forward;
        }
        self.push();
    }

    /// 다른 문서로 갔다 — 앞 페이지의 묻기 · 대화상자는 닫고, 사람이 연 주소의 몫(`asked`)을 거둔다.
    pub(crate) fn did_navigate(self: &Arc<Self>, tab: &str, url: &str) {
        {
            let mut st = self.lock();
            let Some(t) = st.find_mut(tab) else { return };
            if is_web(url) {
                t.asked = false;
            }
            if url != t.url {
                t.title.clear();
            }
            t.url = url.to_owned();
            t.page_url = url.to_owned();
            t.state = TabState::Live;
            t.error = None;
            t.notice = None;
        }
        self.settle_tab(tab, "navigated");
        self.drop_dialogs(tab);
        self.layout();
        self.changed(true);
    }

    pub(crate) fn did_navigate_in_page(self: &Arc<Self>, tab: &str, url: &str) {
        if let Some(t) = self.lock().find_mut(tab) {
            t.url = url.to_owned();
            t.page_url = url.to_owned();
        }
        self.changed(true);
    }

    /// 문서를 바꾸지 않고 끝난 이동(내려받기 · 204 · 멈춤)은 칸의 주소를 지금 문서의 것으로 되돌린다.
    pub(crate) fn did_stop_loading(self: &Arc<Self>, tab: &str, committed: &str, title: &str) {
        let persist = {
            let mut st = self.lock();
            let Some(t) = st.find_mut(tab) else { return };
            t.loading = false;
            if t.state == TabState::Live && t.cover.is_none() && is_web(committed) && committed != t.url {
                t.url = committed.to_owned();
                t.title = cap_title(title);
                true
            } else {
                false
            }
        };
        self.changed(persist);
    }

    pub(crate) fn did_fail_load(self: &Arc<Self>, tab: &str, code: i64, name: &str) {
        {
            let mut st = self.lock();
            let Some(t) = st.find_mut(tab) else { return };
            t.state = TabState::Failed;
            t.loading = false;
            t.error = Some(json!({ "code": code, "name": name }));
            t.asked = false;
        }
        self.layout();
        self.push();
        self.note("info", "load failed", &[("tab", json!(tab)), ("code", json!(code))]);
    }

    /// 페이지가 멈췄다. 브라우저 프로세스가 끝났으면(`browser-exited`) 그 웹뷰는 다시 쓸 수 없다 — 내려놓아 다시 불러오기가 새로 만들게 한다.
    pub(crate) fn crashed(self: &Arc<Self>, tab: &str, code: &str) {
        self.note("warn", "page stopped", &[("tab", json!(tab)), ("code", json!(code))]);
        self.drop_dialogs(tab);
        self.settle_tab(tab, "crashed");
        let dead = {
            let mut st = self.lock();
            let Some(t) = st.find_mut(tab) else { return };
            t.state = TabState::Crashed;
            t.loading = false;
            if code == "browser-exited" {
                t.view.take()
            } else {
                None
            }
        };
        if let Some(view) = dead {
            view.close();
        }
        self.layout();
        self.push();
    }

    pub(crate) fn is_quitting(&self) -> bool {
        self.lock().quitting
    }

    // ---- 키(PRD §4.6) — 페이지에 포커스가 있을 때만 온다

    pub(crate) fn on_key(self: &Arc<Self>, owner: &Owner, action: PageKey) {
        let tab = owner.tab().to_owned();
        match (owner, action) {
            (Owner::Popup { label, .. }, PageKey::Close) => {
                if let Some(window) = self.app.get_window(label) {
                    let _ = window.close();
                }
            }
            (Owner::Popup { label, .. }, other) => page_key(&host::view(&self.app, label), other),
            (Owner::View(_), PageKey::FocusAddress) => {
                self.focus_app();
                crate::ipc::push(&self.app, CHANNEL_FOCUS_ADDRESS, &json!({ "id": tab }));
            }
            (Owner::View(_), PageKey::Reload | PageKey::ReloadHard) => {
                let me = self.clone();
                tauri::async_runtime::spawn(async move {
                    me.reload(&tab, action == PageKey::ReloadHard).await;
                });
            }
            (Owner::View(_), PageKey::Back) => self.back(&tab),
            (Owner::View(_), PageKey::Forward) => self.forward(&tab),
            (Owner::View(_), PageKey::Close) => self.remove_tab(&tab, false),
            (Owner::View(_), PageKey::NewTab) => self.new_tab_from_key(&tab),
            (Owner::View(_), PageKey::Fullscreen) => crate::ipc::toggle_fullscreen(&self.app),
            (Owner::View(_), other) => {
                if let Some(view) = self.lock().find(&tab).and_then(|t| t.view.clone()) {
                    page_key(&view, other);
                }
            }
        }
    }

    /// 페이지에서 누른 Ctrl+T — 빈 칸을 누른 칸 바로 뒤에 만들고, 화면이 그 칸을 놓고 고르고 주소 칸에 포커스를 두게 한다(D196).
    fn new_tab_from_key(self: &Arc<Self>, opener: &str) {
        let id = self.new_id();
        {
            let mut st = self.lock();
            let at = st.tabs.iter().position(|t| t.id == opener).map_or(st.tabs.len(), |i| i + 1);
            st.tabs.insert(at, Tab::new(id.clone(), String::new(), String::new(), TabState::Empty, Some(opener.to_owned())));
        }
        self.note("info", "created", &[("tab", json!(id))]);
        self.push();
        self.focus_app();
        self.reveal_later(&id, true);
    }

    fn reveal_later(self: &Arc<Self>, id: &str, focus_address: bool) {
        let app = self.app.clone();
        let id = id.to_owned();
        tauri::async_runtime::spawn(async move {
            // 상태 밀기 뒤에 — 화면이 새 칸을 안 다음에 고르게
            tokio::time::sleep(Duration::from_millis(16)).await;
            crate::ipc::push(&app, CHANNEL_REVEAL, &json!({ "id": id }));
            if focus_address {
                crate::ipc::push(&app, CHANNEL_FOCUS_ADDRESS, &json!({ "id": id }));
            }
        });
    }

    fn new_id(&self) -> String {
        loop {
            let id = random_token("bt");
            if self.lock().find(&id).is_none() {
                return id;
            }
        }
    }

    // ---- 칸 동작(IPC 와 키가 같이 쓴다)

    fn back(self: &Arc<Self>, id: &str) {
        let view = {
            let mut st = self.lock();
            let Some(tab) = st.find_mut(id) else { return };
            if tab.cover.is_some() {
                if !tab.has_page() {
                    return;
                }
                tab.cover = None;
                None
            } else {
                tab.view.clone().filter(|_| tab.can_back)
            }
        };
        match view {
            Some(view) => view.go(true),
            None => {
                self.layout();
                self.push();
            }
        }
    }

    fn forward(self: &Arc<Self>, id: &str) {
        let view = self.lock().find(id).filter(|t| t.cover.is_none() && t.can_forward).and_then(|t| t.view.clone());
        if let Some(view) = view {
            view.go(false);
        }
    }

    async fn reload(self: &Arc<Self>, id: &str, hard: bool) -> Value {
        let (view, url, live) = {
            let mut st = self.lock();
            let Some(tab) = st.find_mut(id) else { return json!({ "error": "tab" }) };
            if tab.cover.is_some() || tab.state == TabState::Empty {
                return json!({ "ok": true });
            }
            if tab.live() && matches!(tab.state, TabState::Failed | TabState::Crashed) {
                tab.state = TabState::Live;
                tab.error = None;
            }
            (tab.view.clone(), tab.url.clone(), tab.live())
        };
        if !live {
            if !url.is_empty() {
                if let Err(code) = self.load(id, &url).await {
                    self.note("warn", "could not open", &[("tab", json!(id)), ("code", json!(code))]);
                    self.set_notice(id, json!({ "kind": "profile" }));
                    return json!({ "error": "profile" });
                }
            }
            return json!({ "ok": true });
        }
        self.layout();
        self.push();
        if let Some(view) = view {
            view.reload(hard);
        }
        json!({ "ok": true })
    }

    /// 사람이 친 글을 판정한다 — 앱 출처 · 엔진 출처면 `app`(화면이 Nabla 칸을 고른다), 웹이 아닌 스킴이면 `scheme`.
    fn judge_typed(&self, text: Option<&str>) -> Result<String, &'static str> {
        let text = text.filter(|t| t.len() <= MAX_TEXT).ok_or("address")?;
        let url = parse_address(text).map_err(|e| match e {
            AddressError::Empty | AddressError::Address => "address",
            AddressError::Scheme => "scheme",
        })?;
        match top_level_verdict(&url, &self.nabla(), OUTSIDE_ONLY) {
            Verdict::App => Err("app"),
            Verdict::Scheme | Verdict::External => Err("scheme"),
            _ => Ok(url),
        }
    }

    /// 프로필을 준비하지 못해 뷰를 만들지 못했다 — 사람이 연 주소를 칸에 남겨 다시 시도하거나 시스템 브라우저로 열 수 있게 한다.
    async fn load_or_report(self: &Arc<Self>, id: &str, url: &str) -> Option<Value> {
        match self.load(id, url).await {
            Ok(_) => None,
            Err(code) => {
                self.note("warn", "could not open", &[("tab", json!(id)), ("code", json!(code))]);
                if let Some(t) = self.lock().find_mut(id) {
                    if t.url != url {
                        t.title.clear();
                    }
                    t.url = url.to_owned();
                    t.state = TabState::Restored;
                    t.loading = false;
                    t.asked = false;
                }
                self.set_notice(id, json!({ "kind": "profile" }));
                self.schedule_persist();
                Some(json!({ "error": "profile" }))
            }
        }
    }

    async fn create(self: &Arc<Self>, payload: &Value) -> Value {
        let typed = payload.get("text").and_then(Value::as_str).unwrap_or("");
        let url = if !crate::text::js_trim(typed).is_empty() {
            match self.judge_typed(Some(typed)) {
                Ok(url) => Some(url),
                Err(error) => return json!({ "error": error }),
            }
        } else {
            None
        };
        let id = self.new_id();
        {
            let mut tab = Tab::new(id.clone(), String::new(), String::new(), TabState::Empty, None);
            tab.asked = url.is_some();
            self.lock().tabs.push(tab);
        }
        self.note("info", "created", &[("tab", json!(id))]);
        self.push();
        let failed = match &url {
            Some(url) => self.load_or_report(&id, url).await,
            None => None,
        };
        match failed {
            Some(mut out) => {
                out["id"] = json!(id);
                out
            }
            None => json!({ "id": id }),
        }
    }

    /// 앱 문서(Nabla 화면)의 링크 · 새 창(D193) — 같은 세션의 새 웹 칸으로 연다. 칸은 주소만 쥐고 만들고 화면에 그 칸을 보이라고 민다.
    pub fn open_from_app(self: &Arc<Self>, url: &str) -> Option<String> {
        self.restore();
        if !app_link_opens_tab(url, &self.nabla(), OUTSIDE_ONLY) {
            return None;
        }
        let id = self.new_id();
        {
            let mut tab = Tab::new(id.clone(), url.to_owned(), String::new(), TabState::Restored, None);
            tab.asked = true;
            self.lock().tabs.push(tab);
        }
        self.note("info", "opened from the app", &[("tab", json!(id))]);
        self.changed(true);
        self.reveal_later(&id, false);
        Some(id)
    }

    async fn navigate(self: &Arc<Self>, payload: &Value) -> Value {
        let id = payload.get("id").and_then(Value::as_str).unwrap_or("").to_owned();
        if self.lock().find(&id).is_none() {
            return json!({ "error": "tab" });
        }
        let url = match self.judge_typed(payload.get("text").and_then(Value::as_str)) {
            Ok(url) => url,
            Err(error) => return json!({ "error": error }),
        };
        if let Some(t) = self.lock().find_mut(&id) {
            t.asked = true;
        }
        self.load_or_report(&id, &url).await.unwrap_or_else(|| json!({ "ok": true }))
    }

    fn move_tab(self: &Arc<Self>, payload: &Value) -> Value {
        let id = payload.get("id").and_then(Value::as_str).unwrap_or("");
        let Some(index) = payload.get("index").and_then(Value::as_i64) else { return json!({ "error": "tab" }) };
        {
            let mut st = self.lock();
            let Some(at) = st.tabs.iter().position(|t| t.id == id && is_tab_id(id)) else { return json!({ "error": "tab" }) };
            let tab = st.tabs.remove(at);
            let to = usize::try_from(index.max(0)).unwrap_or(0).min(st.tabs.len());
            st.tabs.insert(to, tab);
        }
        self.changed(true);
        json!({ "ok": true })
    }

    /// 화면이 보낸 보이는 칸들의 자리(D196) — 자리(CSS px)는 앱 창의 확대 비율을 곱해 DIP 로 바꾼다. 되살린 칸이 처음 보이게 되면 이때 싣는다.
    fn set_views(self: &Arc<Self>, payload: &Value) -> Value {
        let zoom = f64::from_bits(self.app_zoom.load(Ordering::SeqCst));
        let Some(next) = parse_views(payload.get("views").unwrap_or(&Value::Null), zoom) else { return json!({ "error": "bounds" }) };
        let to_load: Vec<(String, String)> = {
            let mut st = self.lock();
            st.placements = next;
            let placed: HashSet<String> = st.placements.iter().map(|(id, _)| id.clone()).collect();
            st.opening.retain(|id| placed.contains(id));
            let mut out = Vec::new();
            for id in &placed {
                let Some(tab) = st.find(id) else { continue };
                if tab.state != TabState::Restored || tab.cover.is_some() || st.opening.contains(id) {
                    continue;
                }
                out.push((id.clone(), tab.url.clone()));
            }
            for (id, _) in &out {
                st.opening.insert(id.clone());
            }
            out
        };
        for (id, url) in to_load {
            let me = self.clone();
            tauri::async_runtime::spawn(async move {
                if let Err(code) = me.load(&id, &url).await {
                    me.note("warn", "could not open", &[("tab", json!(id)), ("code", json!(code))]);
                    me.set_notice(&id, json!({ "kind": "profile" }));
                }
            });
        }
        self.layout();
        json!({ "ok": true })
    }

    fn set_overlay(&self, payload: &Value) -> Value {
        self.lock().overlay = payload.get("open") == Some(&Value::Bool(true));
        self.layout();
        json!({ "ok": true })
    }

    /// 사람이 도구 줄 메뉴에서 고른 Open in system browser(D193) — 보이는 주소(덮개 · 지금 페이지)를 기본 브라우저로, http(s) 만.
    fn open_outside(&self, id: &str) -> Value {
        let url = {
            let st = self.lock();
            let Some(tab) = st.find(id) else { return json!({ "error": "tab" }) };
            match &tab.cover {
                Some(cover) => cover.url.clone(),
                None if tab.has_page() => tab.page_url.clone(),
                None => tab.url.clone(),
            }
        };
        let lower = url.to_ascii_lowercase();
        if !(lower.starts_with("https://") || lower.starts_with("http://")) {
            return json!({ "error": "scheme" });
        }
        let _ = crate::ipc::open_external(&url);
        self.note("info", "opened outside", &[("tab", json!(id))]);
        json!({ "ok": true })
    }

    /// Settings › Browser 의 Clear browsing data — 묻기를 거절로 닫고, 칸 · 자식 창을 거두고, 그 프로필의 쿠키 · 저장소 · 캐시를 지우고, 탭 파일을
    /// 지운다. 받는 중인 내려받기는 그대로 둔다. 프로필이 아직 없으면(웹 칸을 연 적이 없다) 지울 것이 없다.
    async fn clear_browsing_data(self: &Arc<Self>) -> Value {
        let prompts: Vec<String> = self.lock().prompts.iter().map(|p| p.id.clone()).collect();
        for id in prompts {
            self.settle(&id, false, "cleared");
        }
        let ids: Vec<String> = self.lock().tabs.iter().map(|t| t.id.clone()).collect();
        for id in ids {
            self.remove_tab(&id, true);
        }
        {
            let mut st = self.lock();
            st.placements.clear();
            st.downloads.retain(|d| d.state == "progressing");
        }
        self.layout();
        self.push();
        let mut failed = false;
        if *self.profile_ready.lock().await || plain_profile(&self.profile_dir) {
            let cleared = match self.ensure_profile().await {
                Ok(()) => host::clear_profile(self).await,
                Err(code) => Err(code.to_owned()),
            };
            if let Err(code) = cleared {
                failed = true;
                self.note("warn", "browsing data not cleared", &[("code", json!(code))]);
            }
        }
        // 탭 파일이 남으면 다음 실행이 지운 칸을 되살린다 — 지우지 못했으면 지우기는 실패다
        if self.drop_tab_file().await.is_err() {
            failed = true;
        }
        if !failed {
            self.note("info", "browsing data cleared", &[]);
        }
        self.push();
        if failed {
            json!({ "error": "profile" })
        } else {
            json!({ "ok": true })
        }
    }

    /// Settings › Browser 의 설정 — 지금은 되살리기 하나(Q4). 끄면 탭 파일을 지우고 다시 쓰지 않으며, 켜면 지금의 칸을 적는다.
    async fn change_settings(self: &Arc<Self>, payload: &Value) -> Value {
        let Some(restore) = payload.get("restoreTabs").and_then(Value::as_bool) else { return json!({ "error": "settings" }) };
        let next = BrowserSettings { restore_tabs: restore };
        let written = match self.ensure_profile().await {
            Ok(()) => write_atomic(self.profile_dir.join(SETTINGS_FILE), serialize_settings(next)).await,
            Err(code) => Err(code.to_owned()),
        };
        if let Err(code) = written {
            self.note("warn", "settings not written", &[("code", json!(code))]);
            return json!({ "error": "profile" });
        }
        self.lock().settings = next;
        self.note("info", "settings changed", &[("kind", json!(if restore { "restore-on" } else { "restore-off" }))]);
        if restore {
            self.schedule_persist();
        } else {
            // 끈 설정은 이미 적혔다 — 남은 탭 파일은 되살리기가 읽지 않는다(지우지 못한 까닭은 셸 로그에 남는다)
            let _ = self.drop_tab_file().await;
        }
        self.push();
        json!({ "ok": true })
    }

    /// `browser:*` IPC 하나 — 보낸 쪽 문은 부르는 쪽(ipc.rs)이 이미 지났다. 꼴이 객체가 아니면 빈 객체로 읽는다.
    pub async fn handle(self: &Arc<Self>, channel: &str, payload: Value) -> Result<Value, String> {
        self.restore();
        let payload = if payload.is_object() { payload } else { json!({}) };
        let id = payload.get("id").and_then(Value::as_str).unwrap_or("").to_owned();
        let known = self.lock().find(&id).is_some();
        let out = match channel {
            "browser:list" => self.snapshot(),
            "browser:create" => self.create(&payload).await,
            "browser:navigate" => self.navigate(&payload).await,
            "browser:move" => self.move_tab(&payload),
            "browser:views" => self.set_views(&payload),
            "browser:overlay" => self.set_overlay(&payload),
            "browser:permission" => {
                let request = payload.get("requestId").and_then(Value::as_str).filter(|id| is_prompt_id(id)).unwrap_or("");
                if self.settle(request, payload.get("allow") == Some(&Value::Bool(true)), "person") {
                    json!({ "ok": true })
                } else {
                    json!({ "error": "prompt" })
                }
            }
            "browser:dialog" => self.answer_dialog(&payload),
            "browser:download" => self.download_action(&payload),
            "browser:clearData" => self.clear_browsing_data().await,
            "browser:settings" => self.change_settings(&payload).await,
            "browser:close" | "browser:back" | "browser:forward" | "browser:reload" | "browser:stop" | "browser:openOutside" if !known => {
                json!({ "error": "tab" })
            }
            "browser:close" => {
                self.remove_tab(&id, false);
                json!({ "ok": true })
            }
            "browser:back" => {
                self.back(&id);
                json!({ "ok": true })
            }
            "browser:forward" => {
                self.forward(&id);
                json!({ "ok": true })
            }
            "browser:reload" => self.reload(&id, false).await,
            "browser:stop" => {
                let view = {
                    let mut st = self.lock();
                    st.find_mut(&id).and_then(|t| {
                        t.asked = false;
                        t.view.clone()
                    })
                };
                if let Some(view) = view {
                    view.stop();
                }
                json!({ "ok": true })
            }
            "browser:openOutside" => self.open_outside(&id),
            _ => return Err(format!("unknown channel {channel}")),
        };
        Ok(out)
    }

    /// 앱 문서가 바뀌거나 무너졌다 — 뷰의 자리는 앱 문서가 정하므로 모두 숨긴다(페이지는 산 채로 둔다).
    pub fn hide_all(self: &Arc<Self>) {
        {
            let mut st = self.lock();
            if !st.restored {
                return;
            }
            st.placements.clear();
            st.opening.clear();
            st.overlay = false;
        }
        self.layout();
        self.push();
    }

    /// 끝낼 때 — 미뤄 둔 탭 파일을 쓴다(짧은 상한). 이 뒤로는 칸이 거둬져도 탭 파일을 다시 쓰지 않는다. WebView2 는 쿠키를 스스로 디스크에 적는다.
    pub async fn flush(self: &Arc<Self>) {
        self.lock().quitting = true;
        self.persist_seq.fetch_add(1, Ordering::SeqCst);
        let _ = tokio::time::timeout(FLUSH_CAP, self.write_tabs()).await;
    }
}

/// 웹뷰가 받는 키 — 새로고침 · 뒤로/앞으로 · 확대 · DevTools(칸의 닫기 · 새 칸 · 주소 칸은 부르는 쪽이 한다).
fn page_key(view: &View, action: PageKey) {
    use crate::keys::AppKey;
    match action {
        PageKey::Reload => view.reload(false),
        PageKey::ReloadHard => view.reload(true),
        PageKey::Back => view.go(true),
        PageKey::Forward => view.go(false),
        PageKey::ZoomIn => view.zoom(AppKey::ZoomIn),
        PageKey::ZoomOut => view.zoom(AppKey::ZoomOut),
        PageKey::ZoomReset => view.zoom(AppKey::ZoomReset),
        PageKey::Devtools => view.devtools(),
        _ => {}
    }
}

/// DIP 의 자리 → 창의 배율을 곱한 물리 픽셀(끝은 반올림 — 이웃한 두 구획의 경계가 한 픽셀씩 벌어지지 않게 너비가 아니라 오른쪽 끝을 반올림한다).
fn physical(r: Rect, scale: f64) -> Bounds {
    let px = |v: f64| (v * scale).round() as i32;
    let (x, y) = (px(r.x), px(r.y));
    Bounds { x, y, width: px(r.x + r.width) - x, height: px(r.y + r.height) - y }
}

fn cap_downloads(rows: &mut Vec<Download>) {
    let mut i = rows.len();
    while rows.len() > policy::MAX_DOWNLOADS && i > 0 {
        i -= 1;
        if rows[i].state != "progressing" {
            rows.remove(i);
        }
    }
}

/// 임시 파일 + 이름 바꾸기(LF) — 백신 · 색인기가 잠깐 쥐면 몇 번 다시 한다.
async fn write_atomic(file: PathBuf, text: String) -> Result<(), String> {
    let tmp = file.with_extension("json.tmp");
    tokio::fs::write(&tmp, text).await.map_err(|e| format!("{:?}", e.kind()))?;
    for attempt in 0..5u64 {
        match tokio::fs::rename(&tmp, &file).await {
            Ok(()) => return Ok(()),
            Err(e) if attempt < 4 && matches!(e.kind(), std::io::ErrorKind::PermissionDenied | std::io::ErrorKind::ResourceBusy) => {
                tokio::time::sleep(Duration::from_millis(50 * (attempt + 1))).await;
            }
            Err(e) => {
                let _ = tokio::fs::remove_file(&tmp).await;
                return Err(format!("{:?}", e.kind()));
            }
        }
    }
    Err("rename".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn logs_keep_only_the_safe_fields() {
        let out = note_fields(&[
            ("tab", json!("bt_0123456789abcdef")),
            ("url", json!("https://secret.example/?token=x")),
            ("title", json!("Inbox")),
            ("code", json!(-105)),
        ]);
        assert_eq!(out, json!({ "tab": "bt_0123456789abcdef", "code": -105 }));
    }

    #[test]
    fn public_tabs_show_the_cover_instead_of_the_page() {
        let mut tab =
            Tab::new("bt_0123456789abcdef".into(), "https://example.com/".into(), "Example".into(), TabState::Live, Some("bt_1111111111111111".into()));
        let shown = Tabs::public_tab(&tab);
        assert_eq!(shown["url"], "https://example.com/");
        assert_eq!(shown["secure"], true);
        assert_eq!(shown["opener"], "bt_1111111111111111");
        tab.cover = Some(Cover { state: "blocked", url: "file:///C:/x".into(), reason: Some("scheme") });
        let covered = Tabs::public_tab(&tab);
        assert_eq!((covered["url"].as_str(), covered["title"].as_str(), covered["state"].as_str()), (Some("file:///C:/x"), Some(""), Some("blocked")));
        assert_eq!(covered["blocked"], "scheme");
        assert_eq!(covered["canGoBack"], false, "no live page under the cover");
        let empty = Tabs::public_tab(&Tab::new("bt_2222222222222222".into(), String::new(), String::new(), TabState::Empty, None));
        assert_eq!(empty["secure"], Value::Null);
        assert_eq!(empty["loading"], false);
    }

    #[test]
    fn finished_downloads_are_dropped_first_when_the_list_is_full() {
        let row = |i: usize, state: &'static str| Download {
            id: format!("bd_{i:016x}"),
            tab: "bt_0123456789abcdef".into(),
            chosen: true,
            state,
            received: 0,
            total: 0,
            name: "x".into(),
            path: None,
        };
        let mut rows: Vec<Download> = (0..policy::MAX_DOWNLOADS).map(|i| row(i, "progressing")).collect();
        rows.push(row(99, "completed"));
        rows.insert(0, row(98, "completed"));
        cap_downloads(&mut rows);
        assert_eq!(rows.len(), policy::MAX_DOWNLOADS);
        assert!(rows.iter().all(|r| r.state == "progressing"));
    }

    #[test]
    fn web_urls_are_http_or_https_only() {
        assert!(is_web("HTTPS://example.com"));
        assert!(is_web("http://x"));
        assert!(!is_web("about:blank"));
        assert!(!is_web("data:text/html,x"));
    }

    #[test]
    fn pane_rects_become_physical_pixels_without_gaps() {
        let rect = |x, width| Rect { x, y: 10.0, width, height: 300.0 };
        assert_eq!(physical(rect(0.0, 400.0), 1.0), Bounds { x: 0, y: 10, width: 400, height: 300 });
        let (left, right) = (physical(rect(0.0, 333.3), 1.5), physical(rect(333.3, 333.3), 1.5));
        assert_eq!(left.x + left.width, right.x, "two neighbouring panes meet at the same pixel");
        assert_eq!(physical(rect(10.25, 100.0), 1.25), Bounds { x: 13, y: 13, width: 125, height: 375 });
    }

    #[test]
    fn web_view_names_are_the_tab_id_or_the_window_label() {
        assert_eq!(Owner::View("bt_1".into()).key(), "bt_1");
        assert_eq!(Owner::Popup { tab: "bt_1".into(), label: "bw_2".into() }.key(), "bw_2");
    }

    fn listed(id: &str, state: TabState) -> Tab {
        Tab::new(id.into(), "https://example.com/".into(), String::new(), state, None)
    }

    #[test]
    fn closing_a_tab_stops_the_view_it_is_still_making() {
        let id = "bt_0123456789abcdef";
        let mut st = TabsState::default();
        st.tabs.push(listed(id, TabState::Restored));
        let Begin::Make(launch) = st.begin_view(id) else { panic!("a tab without a view starts making one") };
        assert!(matches!(st.begin_view(id), Begin::Skip), "one view at a time");
        // 칸을 닫는 잠금이 주 스레드가 그 만들기를 받기 전에 왔다
        let closed = st.take_tab(id).expect("the tab was listed");
        assert!(closed.creating.is_some());
        assert!(!launch.start(), "the UI thread can no longer load the closed tab's address");
        assert!(st.end_view(id, &launch).is_none(), "the finished creation finds no tab to keep its view");
        assert!(matches!(st.begin_view(id), Begin::Skip), "a closed tab makes no view");

        st.tabs.push(listed(id, TabState::Restored));
        let Begin::Make(kept) = st.begin_view(id) else { panic!("a reopened tab starts again") };
        assert!(kept.start(), "a tab that stays open loads its address");
        assert!(st.end_view(id, &kept).is_some_and(|t| t.creating.is_none()));
        assert!(!kept.cancel(), "a view that already loaded is closed by name, not stopped");
    }

    #[test]
    fn a_pop_up_window_needs_its_tab_alive_and_goes_with_it() {
        let (id, label) = ("bt_0123456789abcdef", "bw_0123456789abcdef");
        let mut st = TabsState::default();
        assert!(st.reserve_popup(id, label).is_none(), "no tab, no pop-up window");
        st.tabs.push(listed(id, TabState::Crashed));
        assert!(st.reserve_popup(id, label).is_none(), "a stopped page opens no pop-up window");
        st.tabs[0].state = TabState::Live;
        let launch = st.reserve_popup(id, label).expect("a live tab takes one pop-up window");
        assert!(st.reserve_popup(id, "bw_1111111111111111").is_none(), "one pop-up window per tab");
        assert!(st.holds_popup(id, label));
        // 창과 그 컨트롤러를 만드는 사이 칸이 닫혔다 — 이름표는 닫힌 칸과 함께 넘어가고, 막 만든 창은 자리를 잃어 없어지며, 늦게 온 컨트롤러는
        // 새 창 요청에 넘겨지지 않는다
        let closed = st.take_tab(id).expect("the tab was listed");
        assert_eq!(closed.popup.map(|slot| slot.label).as_deref(), Some(label), "closing the tab hands its pop-up window over to be closed");
        assert!(!st.holds_popup(id, label), "the window made meanwhile is destroyed instead of kept");
        assert!(!launch.start(), "the late controller of a closed tab never reaches SetNewWindow");
        st.release_popup(id, label);
        assert!(st.popup_focus.is_empty());
    }

    #[test]
    fn a_pop_up_whose_window_went_away_is_never_handed_over() {
        let (id, label, next) = ("bt_0123456789abcdef", "bw_0123456789abcdef", "bw_2222222222222222");
        let mut st = TabsState::default();
        st.tabs.push(listed(id, TabState::Live));
        let gone = st.reserve_popup(id, label).expect("a live tab takes one pop-up window");
        // 창을 만들지 못했거나 그 창이 없어졌다(`Destroyed`) — 자리가 풀리며 아직 넘기지 않은 컨트롤러도 멈춘다
        st.release_popup(id, label);
        assert!(!gone.start(), "a controller that comes after its window went away is not handed over");
        let kept = st.reserve_popup(id, next).expect("the freed slot takes the next pop-up window");
        assert!(kept.start(), "a pop-up whose tab and window stay is handed over");
        st.release_popup(id, next);
        assert!(!kept.cancel(), "closing a pop-up after its hand-over leaves the hand-over as it was");
        assert!(st.reserve_popup(id, label).is_some(), "after the window closed the tab can open another");
    }
}
