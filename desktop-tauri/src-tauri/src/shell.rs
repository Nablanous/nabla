//! 셸의 수명(D146 · D148 · D492 · D659) — `desktop/src/main.js` 의 Tauri 판이다. 셸 하나에 창 하나 · 백엔드 하나다(둘째 실행은 첫 창을 앞으로).
//!
//! 창은 백엔드가 내주는 `http://127.0.0.1:<포트>/` 를 연다 — 화면과 API 가 같은 출처여야 상대 경로 요청 · WebSocket · 쓰기 가드가 그대로 돈다.
//! 포트는 정체성마다 고정이고, 막혔을 때만 사다리의 대체 포트로 옮겨 userData 에 저장한다. 창을 닫으면 저장하지 않은 작업을 묻고(D492 — 되돌릴
//! 수 있는 쪽부터), 도는 일을 세어 물은 뒤 백엔드도 끝낸다. 업데이트 설치는 두 단계다(`update_core::install_update`).
use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, RwLock};
use std::time::Duration;

use serde_json::{json, Value};
use tauri::{AppHandle, Manager, Url};

use crate::backend::{end_process, Backend, Exit, StartError, Work, RUNS_STOP_WAIT};
use crate::browser::policy::Nabla;
use crate::browser::tabs::{Tabs, TabsConfig};
use crate::engine::{layer_version, pid_alive, pids_gone, EngineWatch};
use crate::env::{engine_env, flavor_env, TestMock};
use crate::http::Loopback;
use crate::keep_awake::{self, KeepAwake};
use crate::layout::{CodeLayout, Identity, Paths};
use crate::logger::Logger;
use crate::native_dialog::{self, MessageBox, Response};
use crate::port::{self, classify_holder, on_serve_exit, pick_fallback_port, read_server_json, Holder, ServeExit};
use crate::quit::{backend_stopped_dialog, quit_covers, quit_question, uncounted};
use crate::unsaved::{Answer, DialogKind, DialogSpec, Kind, LeaveGate, LeaveVerdict, Pending, Reason, UnsavedDeps, UnsavedGuard, Verdict};
use crate::update_core::{Confirmed, InstallDeps, UnsavedAnswer};
use crate::updater::{Feed, Pending as UpdatePending, Updater, UpdaterConfig};

/// 뜨는 중에 끝내면 이만큼만 기다려 막 뜬 백엔드도 정상 종료로 끝낸다.
const LAUNCH_WAIT_ON_QUIT: Duration = Duration::from_secs(10);
const STATUS_PREFIX: &str = "data:text/html;charset=utf-8,";

/// 창을 만드는 것과 겹쳐 도는 백엔드 기동 - `Shell::start_launch` 가 내고 `Shell::boot` 가 받는다.
pub type Launch = tauri::async_runtime::JoinHandle<Result<(Arc<Backend>, Value), String>>;

/// 판정이 받는 Nabla 의 출처 둘 — 앱 문서(백엔드가 뜬 뒤)와 채팅 엔진(감독의 `engine.json`).
pub struct Origins {
    pub app: RwLock<Option<String>>,
    pub engine: EngineWatch,
}

impl Origins {
    pub fn app(&self) -> Option<String> {
        self.app.read().unwrap_or_else(|e| e.into_inner()).clone()
    }

    pub fn nabla(&self) -> Nabla {
        Nabla { app_origin: self.app(), engine_origin: self.engine.origin(false) }
    }
}

#[derive(Default)]
struct Flags {
    /// 도는 일을 물었고(또는 없었고) 끝내기로 했다 — 창 닫기와 끝내기 요청이 다시 묻지 않는다
    quit_confirmed: bool,
    /// 업데이트 설치가 되돌리지 않는 단계에 들어섰다 — 재실행은 설치 프로그램이 띄운다
    updating: bool,
    /// 묻는 창이 떠 있다
    asking: bool,
    /// 끝내기를 골랐지만 마지막 셈이 아직이다(run 을 멈추는 중) — 새 일이 보이면 거둘 수 있다
    quit_tentative: bool,
    /// 그 사이에 다시 실행했다 — 끝내기가 정해질 때 재실행을 건다
    relaunch_wanted: bool,
    relaunch_armed: bool,
    /// 백엔드 정상 종료와 탭 파일 쓰기가 끝났다 — 이제 프로세스가 끝나도 된다
    exit_ready: bool,
}

#[derive(Default)]
struct BackendSlot {
    ready: Option<Arc<Backend>>,
    starting: Option<Arc<Backend>>,
}

pub struct Shell {
    pub app: AppHandle,
    pub id: Identity,
    pub code: CodeLayout,
    pub paths: Paths,
    pub log: Logger,
    pub origins: Arc<Origins>,
    flags: Mutex<Flags>,
    backend: RwLock<BackendSlot>,
    launching: AtomicBool,
    health: RwLock<Option<Value>>,
    status_page: RwLock<Option<String>>,
    pub unsaved: UnsavedGuard<WindowAsk>,
    keep_awake: Mutex<KeepAwake>,
    pub updater: Arc<Updater>,
    pub tabs: Arc<Tabs>,
    shutdown: tokio::sync::OnceCell<bool>,
    shutdown_started: AtomicBool,
    app_loaded: AtomicBool,
    test_mock: Option<TestMock>,
    shipped_engine: Option<String>,
    pub app_zoom: Arc<AtomicU64>,
    pub window_focused: Arc<AtomicBool>,
    /// 브리지 열쇠 — 실행마다 짓고 브리지 글에만 굽는다. 최상위 앱 문서의 브리지만 IPC 머리에 싣는다(`security::is_app_sender`).
    pub bridge_key: String,
    leave_gate: Mutex<LeaveGate>,
}

/// 화면에 묻는 손(D492) — 앱 문서에만 묻고 그 문서의 답만 받는다. 대화상자는 최소화된 창을 먼저 되살린 뒤 띄운다.
pub struct WindowAsk {
    app: AppHandle,
    origins: Arc<Origins>,
    pending: Pending,
    log: Logger,
    title: String,
}

impl WindowAsk {
    pub fn answer(&self, payload: &Value) -> bool {
        self.pending.answer(payload)
    }
}

impl UnsavedDeps for WindowAsk {
    async fn ask(&self, kind: Kind) -> Result<Answer, String> {
        let Some(webview) = self.app.get_webview(crate::MAIN_WEBVIEW) else { return Ok(Answer::NoPage) };
        let url = webview.url().map(|u| u.to_string()).unwrap_or_default();
        if !crate::security::is_app_document(&url, self.origins.app().as_deref()) {
            return Ok(Answer::NoPage);
        }
        let waiter = self.pending.open(crate::backend::random_uuid(), kind);
        crate::ipc::push(&self.app, "unsaved:request", &waiter.request(kind));
        waiter.answer().await.map(Answer::Page)
    }

    async fn choose(&self, spec: &DialogSpec) -> Result<usize, String> {
        let owner = surface(&self.app);
        Ok(native_dialog::show(owner, MessageBox { title: self.title.clone(), spec: spec.clone(), checkbox: None }).await.button)
    }

    async fn alert(&self, spec: &DialogSpec) {
        let owner = surface(&self.app);
        native_dialog::show(owner, MessageBox { title: self.title.clone(), spec: spec.clone(), checkbox: None }).await;
    }

    fn log(&self, level: &str, message: &str) {
        match level {
            "warn" => self.log.warn(message, &Value::Null),
            "error" => self.log.error(message, &Value::Null),
            _ => self.log.info(message, &Value::Null),
        }
    }
}

/// 최소화된 창 위의 확인 창은 보이지 않아 묻는 채로 걸린다 — 먼저 되살려 보인 뒤 그 창을 주인으로 준다.
fn surface(app: &AppHandle) -> Option<isize> {
    let window = app.get_window(crate::MAIN_WINDOW)?;
    if window.is_minimized().unwrap_or(false) {
        let _ = window.unminimize();
    }
    let _ = window.show();
    owner_of(app)
}

fn owner_of(app: &AppHandle) -> Option<isize> {
    #[cfg(windows)]
    {
        app.get_window(crate::MAIN_WINDOW).and_then(|w| w.hwnd().ok()).map(|h| h.0 as isize)
    }
    #[cfg(not(windows))]
    {
        let _ = app;
        None
    }
}

/// 공식 마크(D197) - 생성물 `frontend/src/assets/brand/nabla-mark.json` 의 글자 그대로인 사본이다(시험이 맞댄다). Electron 판은 `desktop/src/splash.js` 다.
const MARK_VIEWBOX: &str = "0 0 752.06 627.21";
const MARK_PATH: &str = "M352.16 234.34C346.76 232.81 339.84 230.07 336.39 228.08L279.78 195.34L225.02 163.41L123.31 103.86L74.93 75.73C72.19 74.14 69.15 72.34 68.26 71.62C65.43 69.36 63.01 65.82 61.84 62.35C61.22 60.51 60.92 60.01 60.92 56.34C60.91 52.61 61.2 52.24 61.79 50.84C62.38 49.45 66.48 42.33 72.71 31.96C81.2 17.84 82.71 15.46 83.81 14.07C85.62 11.79 89.22 8.44 91.57 6.87C96.13 3.84 102.28 1.41 107.32 0.56C109.77 0.15 124.32 0 376.03 0C627.74 0 642.29 0.15 644.74 0.56C649.78 1.41 655.93 3.84 660.49 6.87C662.84 8.44 666.44 11.79 668.25 14.07C669.35 15.46 670.87 17.84 679.35 31.96C685.58 42.33 689.68 49.45 690.27 50.84C690.86 52.24 691.15 52.61 691.14 56.34C691.14 60.01 690.84 60.51 690.22 62.35C689.05 65.82 686.63 69.36 683.8 71.62C682.91 72.34 679.87 74.14 677.13 75.73L628.75 103.86L527.04 163.41L472.28 195.34L415.67 228.08C412.22 230.07 405.3 232.81 399.9 234.34C389.6 237.26 377.76 238.32 367.53 237.22C361.91 236.62 356.75 235.64 352.16 234.34Z M291.28 626.96C283.17 625.84 276.26 622.67 270.29 617.24C266.75 614.03 264.41 611.07 261.64 606.42C260.31 604.18 257.53 599.61 255.48 596.27C253.42 592.92 251.02 588.92 250.11 587.39L212.18 523.46L129.99 386.52C129.76 386.15 127.95 382.83 125.81 379.21L103.92 342.21L78.42 300.24L58.32 266.58L40.85 238.22L6.32 181.41C3.61 176.94 2.11 173.43 0.79 167.46C0.29 165.16 0.01 164.16 0 159.35C-0.01 154.45 0.26 153.59 0.78 151.36C1.98 146.23 2.98 143.87 5.48 139.6L22.37 110.84C24.88 106.56 27.43 104.59 33.14 102.54C34.93 101.9 42.46 101.88 44.72 102.5C47.88 103.37 50.48 104.53 53.46 106.57L114.11 148.02L201.15 208.07L304.39 278.98C311.12 283.6 314.7 286.31 318.78 290.5C326.63 298.59 332.21 307.13 336.88 317.96C338.69 322.16 339.88 325.84 341.41 331.72C341.75 333 342.74 337.23 342.88 339.22L350.39 451.1L353.85 500.09L356.92 546.84C357.18 550.69 357.31 554.3 357.38 554.85C357.61 556.63 358.37 569.02 358.37 571.6C358.37 579.16 355.77 585.93 350.52 592.39C348.81 594.5 347.16 595.94 343.99 598.38C342.69 599.38 340.41 601.23 338.9 602.47C337.38 603.71 333.82 606.64 330.93 608.94C328.05 611.23 323.16 615.07 320.11 617.51C317.05 619.95 314.08 622.23 313.49 622.57C310.71 624.19 305.82 625.9 301.91 626.63C299.47 627.08 293.5 627.26 291.28 626.96Z M450.77 626.73C447.13 626.21 441.5 624.28 438.58 622.57C437.99 622.23 435.01 619.95 431.96 617.51C428.9 615.07 424.01 611.23 421.13 608.94C418.24 606.64 414.68 603.71 413.16 602.47C411.65 601.23 409.37 599.38 408.07 598.38C404.9 595.94 403.25 594.5 401.54 592.39C396.29 585.93 393.69 579.16 393.69 571.6C393.69 569.02 394.45 556.63 394.68 554.85C394.75 554.3 394.88 550.69 395.14 546.84L398.21 500.09L401.68 451.1L409.18 339.22C409.44 335.37 410.39 332.51 411.65 327.96C415.4 314.39 423.09 301 433.28 290.5C437.36 286.31 440.94 283.6 447.67 278.98L550.92 208.07L637.95 148.02L698.6 106.57C701.58 104.53 704.18 103.37 707.34 102.5C709.61 101.88 717.13 101.9 718.92 102.54C724.63 104.59 727.18 106.56 729.69 110.84L746.58 139.6C749.08 143.87 750.08 146.23 751.28 151.36C751.8 153.59 752.07 154.45 752.06 159.35C752.06 164.16 751.78 165.16 751.27 167.46C749.95 173.43 748.45 176.94 745.74 181.41L711.21 238.22L693.74 266.58L673.64 300.24L648.14 342.21L626.25 379.21C624.11 382.83 622.3 386.15 622.08 386.52L539.88 523.46L501.95 587.39C501.05 588.92 498.64 592.92 496.58 596.27C494.53 599.61 491.75 604.18 490.42 606.42C487.65 611.07 485.31 614.03 481.77 617.24C474.83 623.55 466.72 626.94 457.53 627.19C455.54 627.25 453.63 627.13 453.28 627.07C452.94 627.01 451.81 626.88 450.77 626.73Z";
const SPLASH_STYLE: &str = concat!(
    "body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px;",
    "-webkit-app-region:drag;user-select:none;background:#ffffff;color:#48484e;font:13px system-ui,-apple-system,\"Segoe UI\",sans-serif}",
    "svg{color:#111113;animation:nabla-pulse 2s ease-in-out infinite}",
    "@keyframes nabla-pulse{0%,100%{opacity:1}50%{opacity:.48}}",
    "@media (prefers-reduced-motion:reduce){svg{animation:none}}",
    "p{margin:0;padding:0 32px;text-align:center}",
);

fn escape_html(text: &str) -> String {
    text.chars()
        .map(|c| match c {
            '&' | '<' | '>' | '"' | '\'' => format!("&#{};", c as u32),
            other => other.to_string(),
        })
        .collect()
}

/// 앱 문서가 뜨기 전 · 못 뜬 동안 창에 보이는 기동 화면 - 흰 바탕 가운데 공식 마크이고, 진행 · 실패 글이 있을 때만 그 아래 한 줄을 둔다.
pub fn status_page(text: &str) -> String {
    let text = text.trim();
    let caption = if text.is_empty() { String::new() } else { format!("<p>{}</p>", escape_html(text)) };
    let html = format!(
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>Nabla</title><style>{SPLASH_STYLE}</style></head><body>\
         <svg viewBox=\"{MARK_VIEWBOX}\" width=\"52.76\" height=\"44\" fill=\"currentColor\" role=\"img\" aria-label=\"Nabla\">\
         <path d=\"{MARK_PATH}\"/></svg>{caption}</body></html>"
    );
    format!("{STATUS_PREFIX}{}", encode_component(&html))
}

/// `encodeURIComponent` 와 같은 꼴 — 영숫자와 `-_.!~*'()` 밖은 퍼센트로.
pub fn encode_component(text: &str) -> String {
    let mut out = String::with_capacity(text.len() * 3);
    for b in text.bytes() {
        if b.is_ascii_alphanumeric() || b"-_.!~*'()".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

fn read_test_mock(code: &CodeLayout, user_data: &std::path::Path) -> Option<TestMock> {
    if !code.test_switch {
        return None;
    }
    let delay = |raw: Option<f64>| {
        let n = raw.filter(|n| n.is_finite() && *n != 0.0).unwrap_or(20.0);
        if n.fract() == 0.0 {
            format!("{}", n as i64)
        } else {
            format!("{n}")
        }
    };
    match std::env::var("NABLA_DESKTOP_TEST_MOCK").ok().as_deref() {
        Some("1") => {
            return Some(TestMock { delay: delay(std::env::var("NABLA_DESKTOP_TEST_MOCK_DELAY").ok().and_then(|v| v.parse().ok())), from_env: true });
        }
        Some("0") => return None,
        _ => {}
    }
    let saved: Value = serde_json::from_str(&std::fs::read_to_string(user_data.join("test-mock.json")).ok()?).ok()?;
    (saved.get("mock") == Some(&Value::Bool(true))).then(|| TestMock { delay: delay(saved.get("delay").and_then(Value::as_f64)), from_env: false })
}

impl Shell {
    pub fn new(app: AppHandle, id: Identity, code: CodeLayout, paths: Paths) -> Arc<Shell> {
        let log = Logger::open(&paths.data_root.join("logs").join("desktop.log"));
        let origins = Arc::new(Origins { app: RwLock::new(None), engine: EngineWatch::new(&paths.data_root) });
        let app_zoom = Arc::new(AtomicU64::new(1.0f64.to_bits()));
        let window_focused = Arc::new(AtomicBool::new(true));
        let version = app.package_info().version.to_string();
        let unattended = code.test_switch && std::env::var("NABLA_DESKTOP_TEST_AUTO_UPDATE").ok().as_deref() == Some("1");
        let updater = Arc::new(Updater::new(
            crate::updater::window_notify(app.clone()),
            log.clone(),
            UpdaterConfig {
                version,
                packaged: id.packaged(),
                feed: Feed::from_publish(id.publish.as_ref()),
                unattended,
                pending_file: paths.user_data.join("update-pending.json"),
                cache_dir: paths.updater_cache.clone(),
            },
        ));
        let tabs = Tabs::new(
            app.clone(),
            log.clone(),
            TabsConfig {
                profile_dir: paths.browser_profile.clone(),
                dev: !id.packaged(),
                origins: origins.clone(),
                app_zoom: app_zoom.clone(),
                window_focused: window_focused.clone(),
            },
        );
        let keep_file = keep_awake::settings_file(&paths.user_data);
        #[cfg(windows)]
        let blocker: Box<dyn keep_awake::Blocker> = Box::new(keep_awake::ExecutionStateBlocker::spawn());
        #[cfg(not(windows))]
        let blocker: Box<dyn keep_awake::Blocker> = Box::new(keep_awake::NoBlocker);
        let keep = KeepAwake::new(blocker, id.packaged(), keep_awake::read_enabled(&keep_file));
        let unsaved = UnsavedGuard::new(WindowAsk {
            app: app.clone(),
            origins: origins.clone(),
            pending: Pending::default(),
            log: log.clone(),
            title: id.product_name.clone(),
        });
        let test_mock = read_test_mock(&code, &paths.user_data);
        let shipped_engine = layer_version(code.engine.as_deref());
        let shell = Arc::new(Shell {
            app,
            id,
            code,
            paths,
            log,
            origins,
            flags: Mutex::new(Flags::default()),
            backend: RwLock::new(BackendSlot::default()),
            launching: AtomicBool::new(false),
            health: RwLock::new(None),
            status_page: RwLock::new(None),
            unsaved,
            keep_awake: Mutex::new(keep),
            updater,
            tabs,
            shutdown: tokio::sync::OnceCell::new(),
            shutdown_started: AtomicBool::new(false),
            app_loaded: AtomicBool::new(false),
            test_mock,
            shipped_engine,
            app_zoom,
            window_focused,
            bridge_key: crate::backend::random_uuid(),
            leave_gate: Mutex::new(LeaveGate::default()),
        });
        shell.updater.attach(&shell);
        shell.persist_test_mock();
        shell
    }

    fn flags(&self) -> MutexGuard<'_, Flags> {
        self.flags.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn backend(&self) -> Option<Arc<Backend>> {
        self.backend.read().unwrap_or_else(|e| e.into_inner()).ready.clone()
    }

    /// 준비된 백엔드와 스폰 직후 준비 중인 백엔드를 같은 잠금 안에서 원자적으로 읽는다(상태 전환 사이의 누락 방지).
    fn any_backend(&self) -> Option<Arc<Backend>> {
        let slot = self.backend.read().unwrap_or_else(|e| e.into_inner());
        slot.ready.clone().or_else(|| slot.starting.clone())
    }

    pub fn status_page(&self) -> Option<String> {
        self.status_page.read().unwrap_or_else(|e| e.into_inner()).clone()
    }

    pub fn quit_confirmed(&self) -> bool {
        self.flags().quit_confirmed
    }

    pub fn logs_dir(&self) -> PathBuf {
        self.paths.data_root.join("logs")
    }

    /// env 로 고른 시험 mock 손잡이를 userData 에 적는다(`=0` 이면 지운다) — 업데이트 설치 프로그램이 띄운 새 판은 env 를 물려받지 않는다.
    fn persist_test_mock(&self) {
        if !self.code.test_switch {
            return;
        }
        let file = self.paths.user_data.join("test-mock.json");
        match std::env::var("NABLA_DESKTOP_TEST_MOCK").ok().as_deref() {
            Some("1") => {
                let delay = self.test_mock.as_ref().and_then(|m| m.delay.parse::<f64>().ok()).unwrap_or(20.0);
                let _ = std::fs::create_dir_all(&self.paths.user_data);
                let _ = std::fs::write(&file, format!("{}\n", json!({ "mock": true, "delay": delay })));
            }
            Some("0") => {
                let _ = std::fs::remove_file(&file);
            }
            _ => {}
        }
    }

    // ---- 창

    pub fn show_status(&self, text: &str) {
        let page = status_page(text);
        *self.status_page.write().unwrap_or_else(|e| e.into_inner()) = Some(page.clone());
        if let (Some(webview), Ok(url)) = (self.app.get_webview(crate::MAIN_WEBVIEW), Url::parse(&page)) {
            let _ = webview.navigate(url);
        }
    }

    pub fn set_initial_status(&self, page: &str) {
        *self.status_page.write().unwrap_or_else(|e| e.into_inner()) = Some(page.to_owned());
    }

    fn hide_window(&self) {
        if let Some(window) = self.app.get_window(crate::MAIN_WINDOW) {
            let _ = window.hide();
        }
    }

    fn show_window(&self) {
        surface(&self.app);
    }

    async fn dialog(&self, spec: DialogSpec) -> Response {
        native_dialog::show(owner_of(&self.app), MessageBox { title: self.id.product_name.clone(), spec, checkbox: None }).await
    }

    async fn tell(&self, kind: DialogKind, message: &str, detail: &str) {
        self.dialog(native_dialog::notice(kind, message, detail)).await;
    }

    pub fn open_logs(&self) {
        if let Err(problem) = crate::ipc::open_path(&self.logs_dir()) {
            self.log.warn("could not open the logs folder", &json!({ "error": problem }));
        }
    }

    /// 앱 문서의 링크 · 새 창은 시스템 브라우저가 아니라 Chat 의 웹 탭으로 연다(D193).
    pub fn open_in_tab(&self, url: &str) {
        self.tabs.open_from_app(url);
    }

    /// 앱 문서가 바뀌었다(상태 줄 · 다시 띄운 앱) — 웹 칸의 뷰를 숨기고, 이전 문서의 활동을 버리고, 엔진 출처를 새로 읽는다.
    pub fn main_document_changed(&self) {
        self.tabs.hide_all();
        self.keep_awake_reset();
        let _ = self.origins.engine.origin(true);
    }

    /// 앱 문서가 다 실렸다 — 쓰지 않은 새로고침 허락을 닫고, 처음이면 기동 측정이 읽는 한 줄을 남긴다.
    pub fn main_document_loaded(&self, url: &str) {
        self.leave_gate.lock().unwrap_or_else(|e| e.into_inner()).navigated();
        if crate::security::is_app_document(url, self.origins.app().as_deref()) && !self.app_loaded.swap(true, Ordering::SeqCst) {
            self.log.info("app document loaded", &json!({ "ms": crate::startup_ms() }));
        }
    }

    /// 앱 문서의 beforeunload 가 떠남을 막았다(D492) — 참이면 떠나게 둔다. 끝내기 · 업데이트로 이미 떠나기로 했거나 방금 허락한 새로고침이 아니면
    /// 막은 채로 두고 저장하지 않은 작업을 묻는다(Save / Discard / Cancel). 떠나기로 하면 다시 새로고침한다(그 한 번은 막음 없이 지나간다).
    pub fn on_prevent_unload(self: &Arc<Self>) -> bool {
        let leaving = {
            let flags = self.flags();
            flags.quit_confirmed || flags.updating
        };
        let verdict = self.leave_gate.lock().unwrap_or_else(|e| e.into_inner()).on_prevent_unload(leaving, std::time::Instant::now());
        match verdict {
            LeaveVerdict::Leave => true,
            LeaveVerdict::Stay => false,
            LeaveVerdict::Ask => {
                let me = self.clone();
                tauri::async_runtime::spawn(async move {
                    let verdict = me.unsaved.check(Reason::Reload).await;
                    if verdict.proceed {
                        me.unsaved.finish(&verdict).await;
                    }
                    me.leave_gate.lock().unwrap_or_else(|e| e.into_inner()).asked(verdict.proceed, std::time::Instant::now());
                    if verdict.proceed {
                        if let Some(webview) = me.app.get_webview(crate::MAIN_WEBVIEW) {
                            let _ = webview.reload();
                        }
                    }
                });
                false
            }
        }
    }

    // ---- 절전 방지(WP49)

    fn keep_awake(&self) -> MutexGuard<'_, KeepAwake> {
        self.keep_awake.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn push_keep_awake(&self, (state, changed): (keep_awake::State, bool)) -> keep_awake::State {
        if changed {
            crate::ipc::push(&self.app, keep_awake::CHANNEL_STATE, &state.to_json());
        }
        state
    }

    pub fn keep_awake_reset(&self) {
        let out = self.keep_awake().reset();
        self.push_keep_awake(out);
    }

    fn keep_awake_dispose(&self) {
        let out = self.keep_awake().dispose();
        self.push_keep_awake(out);
    }

    pub fn keep_awake_state(&self) -> Value {
        self.keep_awake().state().to_json()
    }

    pub fn keep_awake_enabled(&self, enabled: bool) -> Result<Value, String> {
        let file = keep_awake::settings_file(&self.paths.user_data);
        let out = self.keep_awake().set_enabled(enabled, &|value| keep_awake::write_enabled(&file, value))?;
        Ok(self.push_keep_awake(out).to_json())
    }

    pub fn keep_awake_working(&self, working: bool) -> Value {
        // 백엔드가 끝났거나 끝내기가 확정됐으면 화면에 남은 예전 활동 신호로 차단기를 다시 잡지 않는다
        let can_work = {
            let flags = self.flags();
            !flags.quit_confirmed && !flags.updating
        } && !self.shutdown_started.load(Ordering::SeqCst)
            && self.backend().is_some_and(|b| b.is_alive());
        let out = self.keep_awake().set_working(working && can_work);
        self.push_keep_awake(out).to_json()
    }

    pub fn desktop_info(&self) -> Value {
        let backend_version = self.health.read().unwrap_or_else(|e| e.into_inner()).as_ref().and_then(|h| h.get("version").cloned());
        json!({ "version": self.app.package_info().version.to_string(), "backendVersion": backend_version, "engineVersion": self.shipped_engine })
    }

    // ---- 기동

    /// 백엔드 기동을 시작한다 - 창에 기대지 않는 일이라 창을 만들기 전에 불러 겹친다. 창에 닿는 일은 모두 결과를 받는 `boot` 의 것이다.
    /// 뜬 백엔드는 적고 나서 `launching` 을 내린다 - 그 사이의 끝내기는 `shutdown_backend` 가 기다려 정상 종료한다.
    pub fn start_launch(self: &Arc<Self>) -> Launch {
        self.log.info(
            "shell start",
            &json!({
                "version": self.app.package_info().version.to_string(), "flavor": self.id.flavor.as_str(), "packaged": self.id.packaged(),
                "root": self.paths.data_root, "port": self.id.port, "testMock": self.test_mock.as_ref().map(|m| if m.from_env { "env" } else { "file" }),
                "testRoot": self.paths.scratch.is_some(), "backend": if self.code.backend_bin.is_some() { "nablad" } else { "python" },
            }),
        );
        if self.code.test_switch {
            let mut names: Vec<String> = std::env::vars_os().map(|(k, _)| k.to_string_lossy().into_owned()).collect();
            names.sort();
            self.log.info("env names", &json!(names));
        }
        self.launching.store(true, Ordering::SeqCst);
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            let launched = me.launch_backend().await;
            {
                let mut slot = me.backend.write().unwrap_or_else(|e| e.into_inner());
                if let Ok((backend, _)) = &launched {
                    slot.ready = Some(backend.clone());
                }
                slot.starting = None;
            }
            me.launching.store(false, Ordering::SeqCst);
            launched
        })
    }

    /// 창을 만들지 못한 채 기동이 중단됐다 - 준비 확인 완료를 기다리지 않고 스폰된 백엔드를 곧바로 회수한 뒤 기동 태스크 완료까지 기다린다(오류 창이 뜬 동안 백엔드가 남지 않게).
    pub fn abort_launch(self: &Arc<Self>, mut launch: Launch) {
        self.flags().quit_confirmed = true;
        self.keep_awake_dispose();
        let me = self.clone();
        tauri::async_runtime::block_on(async move {
            let mut waited = Duration::ZERO;
            let mut running = me.any_backend();
            while running.is_none() && me.launching.load(Ordering::SeqCst) && waited < LAUNCH_WAIT_ON_QUIT {
                tokio::time::sleep(Duration::from_millis(25)).await;
                waited += Duration::from_millis(25);
                running = me.any_backend();
            }
            if let Some(running) = running.or_else(|| me.any_backend()) {
                let exited = running.stop(crate::backend::STOP_GRACE, true).await;
                me.log.info("backend stopped", &json!(exited));
            }
            if tokio::time::timeout(LAUNCH_WAIT_ON_QUIT, &mut launch).await.is_err() {
                launch.abort();
                let _ = launch.await;
            }
            if let Some(running) = me.any_backend() {
                if running.is_alive() {
                    let exited = running.stop(crate::backend::STOP_GRACE, true).await;
                    me.log.info("backend stopped", &json!(exited));
                }
            }
        });
    }

    /// 앱 창이 선 뒤에 부른다 - 기동의 결과를 받아 앱 문서를 싣거나 기동 실패 창을 띄운다.
    pub async fn boot(self: Arc<Self>, launch: Launch) {
        let launched = launch.await.unwrap_or_else(|err| {
            self.launching.store(false, Ordering::SeqCst);
            Err(format!("The backend could not start: {err}"))
        });
        match launched {
            Ok((backend, health)) => {
                if self.quit_confirmed() || self.app.get_window(crate::MAIN_WINDOW).is_none() {
                    return;
                }
                *self.health.write().unwrap_or_else(|e| e.into_inner()) = Some(health);
                *self.origins.app.write().unwrap_or_else(|e| e.into_inner()) = Some(backend.origin.clone());
                if let Err(err) = self.grant_bridge(&backend.origin) {
                    self.log.error("could not grant the app document its bridge", &json!({ "error": err.to_string() }));
                }
                let me = self.clone();
                let watched = backend.clone();
                tauri::async_runtime::spawn(async move {
                    let exit = loop {
                        if let Some(exit) = watched.wait_exit(Duration::from_secs(3600)).await {
                            break exit;
                        }
                    };
                    me.backend_stopped(exit).await;
                });
                self.clear_cache_on_new_version().await;
                let token = match backend.access_token() {
                    Ok(token) => token,
                    Err(err) => return self.fail_boot(err).await,
                };
                let target = format!("{}/#nabla-token={}", backend.origin, encode_component(&token));
                if let (Some(webview), Ok(url)) = (self.app.get_webview(crate::MAIN_WEBVIEW), Url::parse(&target)) {
                    let _ = webview.navigate(url);
                }
                self.updater.start();
                match self.updater.take_pending() {
                    Some(pending) if pending.installed => self.updater.record_just_updated(&pending),
                    other => self.report_pending_update(other),
                }
            }
            Err(err) => self.fail_boot(err).await,
        }
    }

    async fn fail_boot(self: &Arc<Self>, err: String) {
        self.log.error("backend start failed", &json!({ "error": err }));
        let _ = self.updater.take_pending();
        if !self.quit_confirmed() {
            self.startup_failed(&err).await;
        }
        if self.flags().updating {
            return;
        }
        self.flags().quit_confirmed = true;
        self.exit().await;
    }

    /// 브리지의 IPC 권한 — 정해진 앱 출처 하나(`http://127.0.0.1:<이번 포트>`)의 주 웹뷰에만 준다. 빌드 때 고정한 권한이 없는 까닭: 포트를 미리
    /// 모르고, `127.0.0.1:*` 로 넓히면 같은 루프백의 엔진 iframe(D659)도 권한 검사를 지난다(Windows 의 WebView2 는 IPC 글을 하위 프레임에도 싣는다).
    fn grant_bridge(&self, origin: &str) -> tauri::Result<()> {
        let capability =
            tauri::ipc::CapabilityBuilder::new("main-app").remote(origin.to_owned()).local(false).webview(crate::MAIN_WEBVIEW).permission("allow-nabla-ipc");
        self.app.add_capability(capability)
    }

    fn root_busy_error(&self, server: Option<&Value>) -> String {
        let pid = server.and_then(|s| s.get("pid")).and_then(Value::as_i64);
        let port = server.and_then(|s| s.get("port")).and_then(Value::as_i64);
        let who = match (pid, port) {
            (Some(pid), Some(port)) => format!(" (process {pid}, port {port})"),
            (Some(pid), None) => format!(" (process {pid})"),
            _ => String::new(),
        };
        format!("Another Nabla backend is already using {}{who}. Close it and start Nabla again.", self.paths.data_root.display())
    }

    /// 고정 포트(또는 저장된 대체 포트)로 띄우고, serve 의 표지에 따라 자기 옛 백엔드를 정리하거나 다른 포트로 옮긴다(D146). 대체 포트는 뜬 뒤에만
    /// 기억하고, 고정 포트로 돌아오면 지운다. 다음 후보는 고정 포트부터다.
    async fn launch_backend(&self) -> Result<(Arc<Backend>, Value), String> {
        let port_file = self.paths.user_data.join("backend-port.json");
        let saved = port::read_saved_port(&port_file);
        let mut port = saved.unwrap_or(self.id.port);
        let mut tried: Vec<u16> = Vec::new();
        let mut cleaned = false;
        let mut extra = flavor_env(self.id.flavor, self.test_mock.as_ref());
        extra.extend(engine_env(self.code.engine.as_deref(), self.code.engine_digest.as_deref(), &self.paths.engine_home, self.id.engine_port, cfg!(windows)));
        let program = self.code.backend_bin.clone().unwrap_or_else(|| self.code.python.clone());
        for _ in 0..5 {
            if self.quit_confirmed() {
                return Err("Startup was cancelled.".into());
            }
            tried.push(port);
            let started = Backend::start(&self.code, &self.paths.data_root, port, &self.log, &extra);
            let failure: StartError = match started {
                Ok(backend) => {
                    let backend = Arc::new(backend);
                    self.backend.write().unwrap_or_else(|e| e.into_inner()).starting = Some(backend.clone());
                    if self.quit_confirmed() {
                        let _ = backend.stop(crate::backend::STOP_GRACE, true).await;
                        self.backend.write().unwrap_or_else(|e| e.into_inner()).starting = None;
                        return Err("Startup was cancelled.".into());
                    }
                    match backend.wait_ready().await {
                        Ok(health) => {
                            if port == self.id.port {
                                if saved.is_some() {
                                    port::clear_saved_port(&port_file);
                                }
                            } else if Some(port) != saved {
                                port::save_port(&port_file, port);
                            }
                            return Ok((backend, health));
                        }
                        Err(err) => {
                            // 끝나지 않고 시간만 넘긴 백엔드는 여기서 끝낸다 — 붙잡지 않으면 기동 실패 창의 업데이트가 설치 폴더의 파이썬을 산 채로 넘긴다
                            if err.exited.is_none() {
                                self.log.warn("the backend did not become ready; ending it", &json!({ "port": port }));
                                backend.kill_tree().await;
                            }
                            self.backend.write().unwrap_or_else(|e| e.into_inner()).starting = None;
                            if self.quit_confirmed() {
                                return Err("Startup was cancelled.".into());
                            }
                            err
                        }
                    }
                }
                Err(err) => err,
            };
            let step = on_serve_exit(failure.mark.as_ref());
            self.log.warn("backend start failed", &json!({ "port": port, "action": format!("{step:?}"), "mark": failure.mark }));
            match step {
                ServeExit::RootNewer { root_version, app_version } => {
                    return Err(format!(
                        "Nabla {root_version} last used this data folder ({}); this is Nabla {app_version}. Update Nabla to open it.",
                        self.paths.data_root.display()
                    ))
                }
                ServeExit::Fail => return Err(failure.message),
                ServeExit::ProbePort(_) | ServeExit::ProbeOwner => {
                    let server = read_server_json(&self.paths.data_root);
                    let target = match step {
                        ServeExit::ProbePort(p) => Some(p),
                        _ => server.as_ref().and_then(|s| s.get("port")).and_then(Value::as_u64).and_then(|p| u16::try_from(p).ok()),
                    };
                    let health = match target {
                        Some(t) => Loopback::new().get(t, "/health", Duration::from_secs(2), None).await.ok().and_then(|r| r.json),
                        None => None,
                    };
                    let pid = server.as_ref().and_then(|s| s.get("pid")).and_then(Value::as_u64).and_then(|p| u32::try_from(p).ok()).unwrap_or(0);
                    // 같은 데이터 뿌리 · 같은 파이썬이어도 띄운 쪽(나란히 도는 Electron 셸 · 터미널)이 살아 있으면 남의 백엔드다
                    let owner_alive = pid != 0 && port::has_live_owner(pid, &crate::job_object::process_facts());
                    let holder = classify_holder(health.as_ref(), server.as_ref(), &self.paths.data_root, &program, cfg!(windows), owner_alive);
                    if owner_alive {
                        self.log.info("a running program owns the backend on this data root; leaving it alone", &json!({ "pid": pid }));
                    }
                    if holder == Holder::Own && !cleaned {
                        cleaned = true;
                        self.log.warn("ending a backend an earlier shell left behind", &json!({ "pid": pid, "port": target }));
                        if !end_process(pid, Duration::from_secs(10)).await {
                            return Err(format!("Could not end the earlier Nabla backend (process {pid})."));
                        }
                        continue;
                    }
                    if step == ServeExit::ProbeOwner {
                        return Err(self.root_busy_error(server.as_ref()));
                    }
                }
                ServeExit::Fallback => {}
            }
            let Some(next) = pick_fallback_port(self.id.port, &port::is_port_free, &tried) else {
                return Err(format!("No free port for the backend (tried {}).", join_ports(&tried)));
            };
            self.log.warn("port unavailable; trying another port", &json!({ "from": port, "to": next }));
            port = next;
        }
        Err(format!("The backend could not start (ports tried: {}).", join_ports(&tried)))
    }

    /// 판이 바뀐 첫 실행은 HTTP 캐시를 비운다(D148) — 같은 주소의 옛 `index.html` 이 캐시에서 나오면 새 판의 화면이 옛 번들을 부른다.
    async fn clear_cache_on_new_version(&self) {
        let file = self.paths.user_data.join("last-version.json");
        let version = self.app.package_info().version.to_string();
        let last = std::fs::read_to_string(&file)
            .ok()
            .and_then(|t| serde_json::from_str::<Value>(&t).ok())
            .and_then(|v| v.get("version").and_then(Value::as_str).map(str::to_owned));
        if last.as_deref() == Some(version.as_str()) {
            return;
        }
        let Some(webview) = self.app.get_webview(crate::MAIN_WEBVIEW) else { return };
        if !crate::main_window::clear_http_cache(&webview).await {
            self.log.warn("could not clear the http cache", &Value::Null);
            return;
        }
        self.log.info("http cache cleared for a new version", &json!({ "from": last, "to": version }));
        let _ = std::fs::create_dir_all(&self.paths.user_data);
        if let Err(e) = std::fs::write(&file, format!("{}\n", json!({ "version": version }))) {
            self.log.warn("could not record the version", &json!({ "error": e.to_string() }));
        }
    }

    /// 세션 중에 백엔드가 끝났다(끝내는 중이 아니다) — 창은 그대로 두고 다시 띄울지 묻는다.
    async fn backend_stopped(self: &Arc<Self>, exit: Exit) {
        self.keep_awake_reset();
        if self.quit_confirmed() || self.shutdown_started.load(Ordering::SeqCst) {
            return;
        }
        self.log.error("backend stopped during the session", &json!(exit));
        loop {
            let logs = self.logs_dir().display().to_string();
            let answer = self.dialog(backend_stopped_dialog(exit.code, &logs)).await;
            if self.quit_confirmed() {
                return;
            }
            if answer.button == 1 {
                self.open_logs();
                continue;
            }
            {
                let mut flags = self.flags();
                flags.quit_confirmed = true;
                if answer.button == 0 {
                    flags.relaunch_armed = true;
                }
            }
            self.exit().await;
            return;
        }
    }

    /// 백엔드 없이 셸만으로 피드를 읽는다 — 있으면 받아서 묻고 설치한다(멈출 백엔드가 없다). 설치를 넘겼으면 true.
    async fn update_without_backend(self: &Arc<Self>) -> bool {
        let version = self.app.package_info().version.to_string();
        if !self.id.packaged() {
            self.tell(DialogKind::Info, "Updates are off in development builds", "Run an installed Nabla to check for updates.").await;
            return false;
        }
        self.show_status("Checking for updates\u{2026}");
        let mut s = self.updater.check(crate::update_core::CheckReason::Manual).await;
        let state = |s: &Value| s["status"].as_str().unwrap_or("").to_owned();
        let offered = |s: &Value| s["offered"].as_str().map(str::to_owned);
        if state(&s) == "available" || (state(&s) == "error" && offered(&s).is_some()) {
            let v = offered(&s).unwrap_or_default();
            let spec = DialogSpec {
                kind: DialogKind::Info,
                message: format!("Nabla {v} is available"),
                detail: format!("You have {version}. Nabla downloads the update, closes, installs it and opens again."),
                buttons: vec!["Download and install".into(), "Cancel".into()],
                default_id: 0,
                cancel_id: 1,
            };
            if self.dialog(spec).await.button != 0 {
                return false;
            }
            self.show_status(&format!("Downloading Nabla {v}\u{2026}"));
            s = self.updater.download(false).await;
        }
        if state(&s) == "downloaded" {
            self.show_status(&format!("Installing Nabla {}\u{2026}", offered(&s).unwrap_or_default()));
            let out = self.updater.install(Confirmed::All).await;
            if out["ok"] == true {
                return true;
            }
            self.tell(DialogKind::Error, "The update could not be installed", out["reason"].as_str().unwrap_or("Try again.")).await;
            return false;
        }
        let error = s["error"].as_str().map(str::to_owned);
        match state(&s).as_str() {
            "not-available" => self.tell(DialogKind::Info, "No update is available", &format!("Nabla {version} is the latest version.")).await,
            "error" if offered(&s).is_some() => self.tell(DialogKind::Error, "The download failed", error.as_deref().unwrap_or("Try again.")).await,
            _ => self.tell(DialogKind::Error, "Could not check for updates", error.as_deref().unwrap_or("Nabla could not reach the update server.")).await,
        }
        false
    }

    /// 앞 실행이 설치 프로그램에 넘긴 업데이트가 설치되지 않았으면 알린다 — 막지 않는 창이다.
    fn report_pending_update(self: &Arc<Self>, pending: Option<UpdatePending>) {
        let Some(pending) = pending.filter(|p| !p.installed) else { return };
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            let version = me.app.package_info().version.to_string();
            let to = if pending.to.is_empty() { "update".to_owned() } else { pending.to.clone() };
            let detail = format!(
                "The installer did not run or did not finish, so this is still Nabla {version}. Nabla offers the update again; if it keeps failing, check whether antivirus software removed the installer.\n\nLogs: {}",
                me.logs_dir().display()
            );
            me.tell(DialogKind::Warning, &format!("Nabla {to} was not installed"), &detail).await;
        });
    }

    /// 기동 실패 창(D148) — 사유 한 줄과 `Check for updates` · `Open logs` · `Quit`. 업데이트를 넘겼으면 그쪽이 끝낸다.
    async fn startup_failed(self: &Arc<Self>, err: &str) {
        let tail: String = {
            let chars: Vec<char> = err.chars().collect();
            chars[chars.len().saturating_sub(1500)..].iter().collect()
        };
        let detail = format!("{tail}\n\nLogs: {}", self.logs_dir().display());
        self.updater.start();
        loop {
            self.show_status("Nabla could not start its backend.");
            let spec = DialogSpec {
                kind: DialogKind::Error,
                message: "Nabla could not start its backend".into(),
                detail: detail.clone(),
                buttons: vec!["Check for updates".into(), "Open logs".into(), "Quit".into()],
                default_id: 0,
                cancel_id: 2,
            };
            let answer = self.dialog(spec).await;
            if self.quit_confirmed() {
                return;
            }
            match answer.button {
                1 => self.open_logs(),
                0 => {
                    if self.update_without_backend().await {
                        return;
                    }
                }
                _ => return,
            }
        }
    }

    // ---- 끝내기

    /// 창 닫기 · 끝내기 요청. 업데이트가 도는 run 을 멈추는 동안의 창 닫기는 받지 않는다.
    pub fn request_quit(self: &Arc<Self>, reason: Reason) {
        {
            let mut flags = self.flags();
            if flags.asking || flags.quit_confirmed {
                return;
            }
            if self.updater.is_installing() {
                self.log.info("quit ignored while an update is being installed", &Value::Null);
                return;
            }
            flags.asking = true;
        }
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            let ok = me.confirm_quit(reason).await;
            me.flags().asking = false;
            if ok {
                me.flags().quit_confirmed = true;
                me.exit().await;
            }
        });
    }

    /// 끝내도 되는가 — 먼저 화면의 저장하지 않은 작업을 묻고(D492), 그다음에 도는 일을 묻는다. 뒤에서 취소하면 아무것도 버려지지 않는다.
    async fn confirm_quit(self: &Arc<Self>, reason: Reason) -> bool {
        let verdict = self.unsaved.check(reason).await;
        if !verdict.proceed {
            return false;
        }
        self.confirm_running(&verdict).await
    }

    async fn count_for_quit(&self, running: &Backend) -> Work {
        match running.busy_work().await {
            Ok(work) => work,
            Err(err) => {
                self.log.warn("could not count running work before quitting", &json!({ "error": err }));
                uncounted()
            }
        }
    }

    /// 도는 일이 있으면 묻는다. 서버 run 은 여기서 멈추고(다음에 재개된다), 터미널 · 엔진의 차례는 백엔드가 끝나며 닫힌다. 사람이 고른 뒤 한 번 더
    /// 센다 — 묻는 사이에 새로 시작된 일이 본 목록 밖이면 그 목록으로 다시 묻는다. Discard 의 정리는 마지막 셈이 목록을 덮은 뒤에만 부른다.
    async fn confirm_running(self: &Arc<Self>, verdict: &Verdict) -> bool {
        let running = self.backend();
        let Some(running) = running.filter(|b| b.is_alive()) else {
            self.unsaved.finish(verdict).await;
            return true;
        };
        let mut seen: Option<Work> = None;
        let mut stopped = false;
        let mut stopped_runs: HashSet<String> = HashSet::new();
        let result = loop {
            let work = self.count_for_quit(&running).await;
            if !quit_covers(&work, seen.as_ref()) {
                let was_quitting = {
                    let mut flags = self.flags();
                    let was = flags.quit_confirmed;
                    if was {
                        flags.quit_confirmed = false;
                        flags.quit_tentative = false;
                        flags.relaunch_wanted = false;
                    }
                    was
                };
                if was_quitting {
                    self.log.info("work started while quitting; asking again", &json!(work));
                }
                self.show_window();
                let answer = self.dialog(quit_question(&work, stopped_runs.len())).await;
                if answer.button != 0 {
                    break false;
                }
                self.log.info("quit confirmed while busy", &json!(work));
                seen = Some(work);
                stopped = false;
                continue;
            }
            if seen.is_some() && !stopped {
                {
                    let mut flags = self.flags();
                    flags.quit_confirmed = true;
                    flags.quit_tentative = true;
                }
                self.hide_window();
                stopped = true;
                if !work.server_runs.is_empty() {
                    if running.stop_runs(&work.server_runs, RUNS_STOP_WAIT).await {
                        stopped_runs.extend(work.server_runs.iter().cloned());
                    }
                    continue;
                }
            }
            break true;
        };
        if result {
            self.unsaved.finish(verdict).await;
            let mut flags = self.flags();
            if flags.relaunch_wanted && !flags.relaunch_armed {
                flags.relaunch_armed = true;
                self.log.info("relaunch armed: launched again while quitting", &Value::Null);
            }
        }
        let mut flags = self.flags();
        flags.quit_tentative = false;
        flags.relaunch_wanted = false;
        result
    }

    /// 백엔드 정상 종료(수명 신호)를 한 번만 시작한다 — 끝내기와 업데이터가 같은 결과를 기다린다. 시간 안에 끝났으면 true.
    pub async fn shutdown_backend(&self, grace: Duration, kill: bool) -> bool {
        *self
            .shutdown
            .get_or_init(|| async {
                self.shutdown_started.store(true, Ordering::SeqCst);
                self.keep_awake_reset();
                let mut running = self.backend();
                let mut waited = Duration::ZERO;
                while running.is_none() && self.launching.load(Ordering::SeqCst) && waited < LAUNCH_WAIT_ON_QUIT {
                    tokio::time::sleep(Duration::from_millis(100)).await;
                    waited += Duration::from_millis(100);
                    running = self.backend();
                }
                // 백엔드는 `launching` 이 내려가기 전에 적힌다 - 고리를 막 나온 사이에 뜬 것이나 아직 준비 중인 자식도 같은 잠금으로 잡는다
                let Some(running) = running.or_else(|| self.any_backend()) else { return true };
                let exited = running.stop(grace, kill).await;
                self.log.info("backend stopped", &json!(exited));
                exited.is_some()
            })
            .await
    }

    /// 끝낸다 — 창을 숨기고, 백엔드 정상 종료와 탭 파일 쓰기를 같이 돌린 뒤 프로세스를 끝낸다(재실행을 걸었으면 다시 띄운다).
    pub async fn exit(self: &Arc<Self>) {
        self.flags().quit_confirmed = true;
        self.keep_awake_dispose();
        self.hide_window();
        tokio::join!(self.shutdown_backend(crate::backend::STOP_GRACE, true), self.tabs.flush());
        let relaunch = {
            let mut flags = self.flags();
            flags.exit_ready = true;
            flags.relaunch_armed
        };
        if relaunch {
            self.app.restart();
        }
        self.app.exit(0);
    }

    /// 프로세스를 끝내자는 요청(창 밖의 끝내기 · 마지막 창 닫힘) — 확정 전이면 창 닫기와 같은 물음을 지나고, 끝내는 중이면 그 끝을 기다린다.
    pub fn on_exit_requested(self: &Arc<Self>, api: &tauri::ExitRequestApi) {
        let (ready, confirmed, tentative) = {
            let flags = self.flags();
            (flags.exit_ready, flags.quit_confirmed, flags.quit_tentative)
        };
        if ready {
            return;
        }
        api.prevent_exit();
        if !confirmed {
            self.request_quit(Reason::Quit);
        } else if tentative {
            self.log.info("quit requested while the last count is pending; the running quit decides", &Value::Null);
        } else {
            let me = self.clone();
            tauri::async_runtime::spawn(async move { me.exit().await });
        }
    }

    /// 둘째 실행 — 첫 셸이 창을 앞으로 가져온다. 끝내는 중이면 끝난 뒤 다시 띄운다.
    pub fn second_instance(self: &Arc<Self>) {
        let mut flags = self.flags();
        if flags.updating {
            self.log.info("launched again while an update is being installed; the installer opens Nabla", &Value::Null);
            return;
        }
        if flags.quit_tentative {
            flags.relaunch_wanted = true;
            self.log.info("launched again while the quit can still be withdrawn", &Value::Null);
            return;
        }
        if flags.quit_confirmed {
            if !flags.relaunch_armed {
                flags.relaunch_armed = true;
                self.log.info("relaunch armed: launched again while quitting", &Value::Null);
            }
            return;
        }
        drop(flags);
        if let Some(window) = self.app.get_window(crate::MAIN_WINDOW) {
            let _ = window.unminimize();
            let _ = window.show();
            let _ = window.set_focus();
        }
    }

    /// 설치 프로그램을 띄우지 못했다 — 백엔드는 이미 멈췄고 창은 숨었다. 같은 판으로 다시 띄워 되돌린다.
    pub fn install_failed(&self, reason: &str) {
        self.log.error("the update installer did not start; restarting Nabla", &json!({ "error": reason }));
        self.flags().relaunch_armed = true;
        self.app.restart();
    }

    fn begin_update_quit(&self) {
        {
            let mut flags = self.flags();
            flags.quit_confirmed = true;
            flags.updating = true;
        }
        self.keep_awake_dispose();
        self.hide_window();
    }

    /// 설치 프로그램에 넘긴 뒤 — 백엔드는 이미 끝났다. 프로세스를 끝낸다(설치 프로그램이 새 판을 띄운다).
    fn exit_for_update(&self) {
        self.flags().exit_ready = true;
        let app = self.app.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(Duration::from_millis(100)).await;
            app.exit(0);
        });
    }
}

fn join_ports(ports: &[u16]) -> String {
    ports.iter().map(u16::to_string).collect::<Vec<_>>().join(", ")
}

/// 두 단계 설치(D148)가 쓰는 셸의 손 — 설치를 시작한 순간의 백엔드와 채팅 엔진의 PID(D659)를 잡아 둔다.
pub struct InstallHands {
    shell: Arc<Shell>,
    updater: Arc<Updater>,
    target: Option<Arc<Backend>>,
    engine_pid: Option<u32>,
}

impl InstallHands {
    pub fn new(shell: Arc<Shell>, updater: Arc<Updater>) -> InstallHands {
        let target = shell.backend();
        let engine_pid = shell.origins.engine.pid();
        InstallHands { shell, updater, target, engine_pid }
    }
}

impl InstallDeps for InstallHands {
    fn backend_alive(&self) -> bool {
        self.target.as_ref().is_some_and(|b| b.is_alive())
    }

    async fn busy_work(&self) -> Result<Work, String> {
        match &self.target {
            Some(b) => b.busy_work().await,
            None => Err("no backend".into()),
        }
    }

    fn installer_ready(&self) -> bool {
        self.updater.installer_ready()
    }

    async fn stop_runs(&self, ids: &[String], wait: Duration) -> bool {
        match &self.target {
            Some(b) => b.stop_runs(ids, wait).await,
            None => true,
        }
    }

    /// 사람이 멈출 일을 확인한 뒤, 무엇이든 멈추기 전에 — 화면에 저장하지 않은 작업이 있으면 Save / Discard / Cancel 로 묻는다(D492).
    async fn confirm_unsaved(&self) -> Result<UnsavedAnswer, String> {
        let verdict = self.shell.unsaved.check(Reason::Update).await;
        Ok(UnsavedAnswer { proceed: verdict.proceed, reason: verdict.reason.clone(), discard: verdict.discards() })
    }

    async fn finish_discard(&self) {
        let verdict = Verdict { proceed: true, outcome: crate::unsaved::Outcome::Discarded, reason: None };
        self.shell.unsaved.finish(&verdict).await;
    }

    async fn flush_state(&self) {
        self.shell.tabs.flush().await;
    }

    fn begin_quit(&self) {
        self.shell.begin_update_quit();
    }

    async fn stop_backend(&self, grace: Duration) -> bool {
        self.shell.shutdown_backend(grace, false).await
    }

    async fn kill_tree(&self) {
        if let Some(b) = &self.target {
            b.kill_tree().await;
        }
    }

    fn port_free(&self) -> bool {
        self.target.as_ref().is_none_or(|b| port::is_port_free(b.port))
    }

    /// 채팅 엔진은 백엔드의 Job 이 같이 거둔다 — 잡아 둔 PID 와 지금 engine.json 의 PID 가 다 사라졌는지 본다(셸은 기다리기만 한다).
    fn engine_gone(&self) -> bool {
        pids_gone(&[self.engine_pid, self.shell.origins.engine.pid()], &pid_alive)
    }

    fn quit_and_install(&self) -> Result<(), String> {
        self.updater.launch_installer()?;
        self.shell.exit_for_update();
        Ok(())
    }

    async fn sleep(&self, d: Duration) {
        tokio::time::sleep(d).await;
    }

    fn warn(&self, message: &str) {
        self.shell.log.warn(message, &Value::Null);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn status_pages_escape_the_text() {
        let page = status_page("Starting <Nabla> & co\u{2026}");
        assert!(page.starts_with(STATUS_PREFIX));
        let html = page.trim_start_matches(STATUS_PREFIX);
        assert!(!html.contains('<') && !html.contains(' '));
        assert!(html.contains("%26%2360%3BNabla%26%2362%3B"), "the text is HTML-escaped before it is percent-encoded");
    }

    fn decoded(page: &str) -> String {
        let encoded = page.strip_prefix(STATUS_PREFIX).expect("a status page").as_bytes();
        let mut out = Vec::new();
        let mut i = 0;
        while i < encoded.len() {
            if encoded[i] == b'%' {
                out.push(u8::from_str_radix(std::str::from_utf8(&encoded[i + 1..i + 3]).unwrap(), 16).unwrap());
                i += 3;
            } else {
                out.push(encoded[i]);
                i += 1;
            }
        }
        String::from_utf8(out).unwrap()
    }

    #[test]
    fn an_empty_status_page_is_the_official_mark_on_white_with_no_words() {
        let mark: Value = serde_json::from_str(include_str!("../../../frontend/src/assets/brand/nabla-mark.json")).unwrap();
        let view_box = mark["viewBox"].as_array().unwrap().iter().map(Value::to_string).collect::<Vec<_>>().join(" ");
        let svg = format!(
            "<svg viewBox=\"{view_box}\" width=\"52.76\" height=\"44\" fill=\"currentColor\" role=\"img\" aria-label=\"Nabla\"><path d=\"{}\"/></svg>",
            mark["d"].as_str().unwrap()
        );
        for page in [status_page(""), status_page("  \n ")] {
            let html = decoded(&page);
            assert!(html.contains(&svg), "the mark is the generated one, verbatim");
            for rule in ["background:#ffffff", "color:#111113", "-webkit-app-region:drag", "@media (prefers-reduced-motion:reduce){svg{animation:none}}"] {
                assert!(html.contains(rule), "{rule}");
            }
            assert!(!html.contains("<p>") && html.ends_with("</svg></body></html>"), "nothing follows the mark");
        }
        assert!(decoded(&status_page("Nabla could not start its backend.")).ends_with("</svg><p>Nabla could not start its backend.</p></body></html>"));
    }

    #[test]
    fn components_are_encoded_like_encode_uri_component() {
        assert_eq!(encode_component("a b/c?d=é"), "a%20b%2Fc%3Fd%3D%C3%A9");
        assert_eq!(encode_component("-_.!~*'()"), "-_.!~*'()");
    }
}
