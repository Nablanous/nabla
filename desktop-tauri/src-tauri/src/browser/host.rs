//! 웹 칸 · 자식 창의 웹뷰를 Tauri 밖에서 띄운다(D189) — Tauri 가 만드는 웹뷰에는 `window.isTauri` · `__TAURI_INTERNALS__` 와 IPC 길이 실리고
//! 웹뷰마다 끌 방법이 없다. 그래서 웹 칸은 웹 칸 프로필 하나의 WebView2 환경과 컨트롤러를 `webview2-com` 으로 직접 만들어 셸 창(자식 창은 그
//! 창)의 HWND 에 붙인다. 새 컨트롤러에는 사건(`webview2::wire` — 이동 문 · 권한 · 대화상자 · 내려받기 · 새 창 · 키 · 포커스 · 무너짐)을 모두 건
//! 뒤에야 주소를 싣고, 하나라도 걸지 못하면 닫고 실패로 돌려준다. 페이지가 연 크기를 정한 팝업은 아직 아무 데도 가지 않은 새 컨트롤러를
//! `SetNewWindow` 에 넘긴다(`opener` 가 이어진다).
//!
//! COM 객체는 주 스레드 전용이라 주 스레드의 대장(`VIEWS`)에 두고, 밖에서는 이름(`View` — 칸 id 또는 자식 창의 이름표)으로만 다룬다. 움직임은
//! 모두 `run_on_main_thread` 로 보낸다. 만드는 중인 웹뷰가 그 일(주소 싣기 · 기록 지우기)을 시작할지 멈출지는 `Launch` 한 번의 전이로 가른다.
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::Arc;
use std::time::Duration;

use tauri::AppHandle;

use super::tabs::{Owner, PopupRequest, Tabs};

/// 기록 지우기의 숨은 컨트롤러가 와서 지우기를 시작하기까지의 상한, 시작한 지우기가 끝나기까지의 상한.
const CLEAR_START: Duration = Duration::from_secs(30);
const CLEAR_RUN: Duration = Duration::from_secs(30);

/// 만드는 중인 웹뷰 하나의 갈림 — 기다림에서 꼭 한 번만 움직인다. 주 스레드가 그 웹뷰로 일(주소 싣기 · 기록 지우기)을 시작하려면 `start` 가,
/// 닫는 쪽(칸 닫기 · 이름으로 닫기 · 시간 초과)이 멈추려면 `cancel` 이 이겨야 하고, 먼저 닿은 쪽만 이긴다. 멈춤이 이기면 그 일은 결코 시작하지
/// 않고, 시작이 이기면 닫는 쪽은 이미 시작한 웹뷰를 이름으로 닫는다. 어느 스레드에서든 부른다.
#[derive(Debug, Default)]
pub struct Launch(AtomicU8);

const WAITING: u8 = 0;
const STARTED: u8 = 1;
const CANCELLED: u8 = 2;

impl Launch {
    /// 일을 시작한다 — 아직 아무도 멈추지 않았을 때만 참이다.
    pub fn start(&self) -> bool {
        self.0.compare_exchange(WAITING, STARTED, Ordering::SeqCst, Ordering::SeqCst).is_ok()
    }

    /// 멈춘다 — 일이 시작하지 않았으면(이미 멈췄어도) 참, 이미 시작했으면 거짓이다.
    pub fn cancel(&self) -> bool {
        match self.0.compare_exchange(WAITING, CANCELLED, Ordering::SeqCst, Ordering::SeqCst) {
            Ok(_) => true,
            Err(now) => now == CANCELLED,
        }
    }

    pub fn cancelled(&self) -> bool {
        self.0.load(Ordering::SeqCst) == CANCELLED
    }
}

/// 셸 창 위의 자리(물리 픽셀, 창의 클라이언트 영역 기준).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Bounds {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
}

/// 웹뷰 하나의 이름 — 대장의 컨트롤러를 가리킨다. 이미 닫혔으면 움직임은 아무 일도 하지 않는다.
#[derive(Clone)]
pub struct View {
    key: String,
    app: AppHandle,
}

impl View {
    /// 보이고 자리를 잡거나(Some) 숨긴다(None).
    pub fn place(&self, bounds: Option<Bounds>) {
        self.on_main(move |key| imp::place(key, bounds));
    }

    pub fn focus(&self) {
        self.on_main(imp::focus);
    }

    pub fn navigate(&self, url: &str) {
        let url = url.to_owned();
        self.on_main(move |key| imp::navigate(key, &url));
    }

    pub fn close(&self) {
        self.on_main(imp::close);
    }

    pub fn go(&self, back: bool) {
        self.on_main(move |key| imp::go(key, back));
    }

    pub fn reload(&self, hard: bool) {
        self.on_main(move |key| imp::reload(key, hard));
    }

    pub fn stop(&self) {
        self.on_main(imp::stop);
    }

    pub fn zoom(&self, action: crate::keys::AppKey) {
        self.on_main(move |key| imp::zoom(key, action));
    }

    pub fn devtools(&self) {
        self.on_main(imp::devtools);
    }

    /// 부모 창이 움직였다 — 드롭다운 · IME 창의 자리를 맞춘다.
    pub fn parent_moved(&self) {
        self.on_main(imp::parent_moved);
    }

    fn on_main(&self, job: impl FnOnce(&str) + Send + 'static) {
        let key = self.key.clone();
        let _ = self.app.run_on_main_thread(move || job(&key));
    }
}

/// 이름으로 다루기 — 자식 창(이름표가 곧 이름)처럼 `View` 를 쥐지 않은 쪽이 쓴다.
pub fn view(app: &AppHandle, key: &str) -> View {
    View { key: key.to_owned(), app: app.clone() }
}

/// 칸의 웹뷰를 셸 창에 만든다 — 환경(없으면 만든다) → 컨트롤러 → 사건 걸기 → 주소 싣기. 어느 단계든 실패하면 닫고 Err 다. `launch` 는
/// 부르는 쪽이 칸에 먼저 단 갈림이라, 주 스레드가 아직 이 만들기를 시작하지 않았어도 칸 닫기가 그것을 멈출 수 있다(멈췄으면 `cancelled`).
pub async fn open_tab(tabs: &Arc<Tabs>, id: &str, url: &str, launch: Arc<Launch>) -> Result<View, &'static str> {
    use tauri::Manager;
    let app = tabs.app().clone();
    let window = app.get_window(crate::MAIN_WINDOW).ok_or("view")?;
    let parent = window.hwnd().map_err(|_| "view")?.0 as isize;
    let (tx, rx) = tokio::sync::oneshot::channel();
    let (t, owner, url) = (tabs.clone(), Owner::View(id.to_owned()), url.to_owned());
    app.run_on_main_thread(move || {
        imp::open(
            t,
            owner,
            parent,
            url,
            launch,
            Box::new(move |done| {
                let _ = tx.send(done);
            }),
        )
    })
    .map_err(|_| "view")?;
    rx.await.map_err(|_| "view")??;
    Ok(view(&app, id))
}

/// 페이지가 연 크기를 정한 팝업 — 새 창 요청(`hold_new_window` 로 맡긴 것)에 자식 창 `label`(HWND `parent`)의 새 컨트롤러를 넘긴다.
/// `launch` 는 연 칸의 자리에 먼저 단 갈림이라, 컨트롤러가 오는 사이 연 칸이 닫히면 `SetNewWindow` 를 부르지 않고 요청을 거절로 닫는다.
/// 실패하면 그 요청은 거절로 끝나고(`window.open` 이 null) 연 칸에 그 주소의 한 줄이 남는다. UI 스레드에서 부른다.
pub fn attach_popup(tabs: Arc<Tabs>, request: &str, popup: &PopupRequest, label: String, parent: isize, launch: Arc<Launch>) {
    imp::attach_popup(tabs, request, Popup { tab: popup.tab.clone(), url: popup.url.clone(), label }, parent, launch);
}

/// 붙이는 중인 자식 창 하나.
struct Popup {
    tab: String,
    url: String,
    label: String,
}

/// 새 창 요청(`hold_new_window` 로 맡긴 것)을 새 창 사건이 끝난 뒤 이 UI 스레드의 메시지 고리에서 `open` 에 넘긴다 — 사건 안에서 창 ·
/// 컨트롤러를 만들면 WebView2 가 다시 들어와 멈춘다. 미루지 못하면 그 자리에서 거절로 닫는다(SetHandled · deferral 완료). 요청과 deferral 은
/// 이 스레드의 COM 객체라, 미루기도 거절도 이 스레드를 떠나지 않는다. UI 스레드(새 창 사건 안)에서 부른다.
pub fn open_new_window_later(request: String, open: Box<dyn FnOnce(String)>) {
    open_later_with(imp::later, request, open);
}

type Later = Box<dyn FnOnce()>;

/// `open_new_window_later` 의 몸 — 미루는 길(`defer`)만 바꿔 끼울 수 있어, 시험이 미루지 못한 경우를 잰다.
fn open_later_with(defer: impl FnOnce(Later) -> Result<(), Later>, request: String, open: Box<dyn FnOnce(String)>) {
    let declined = request.clone();
    if defer(Box::new(move || open(request))).is_err() {
        decline_new_window(&declined);
    }
}

/// 새 창 요청을 거절로 닫는다(`window.open` 이 null). UI 스레드에서 부른다.
pub fn decline_new_window(request: &str) {
    let _ = imp::finish_new_window(request, None);
}

/// 웹 칸 프로필의 쿠키 · 저장소 · 캐시를 지운다 — 그 프로필의 숨은 컨트롤러 하나를 잠깐 만들어 WebView2 에 시킨다. 끝나든 시간이 다 되든 그
/// 컨트롤러는 닫는다. 지우기를 시작할지는 숨은 컨트롤러(주 스레드)와 이 기다림이 `Launch` 로 한 번 겨뤄 정한다 — 상한 안에 시작하지 않았으면
/// 멈추고 실패를 알리며 그 뒤로는 지우기가 시작하지 않는다. 멈추기에 졌으면(지우기가 막 시작했다) 실패를 알리지 않고 그 끝을 기다린다.
pub async fn clear_profile(tabs: &Arc<Tabs>) -> Result<(), String> {
    use tauri::Manager;
    let app = tabs.app().clone();
    let window = app.get_window(crate::MAIN_WINDOW).ok_or("no window")?;
    let parent = window.hwnd().map_err(|e| e.to_string())?.0 as isize;
    let key = crate::backend::random_token("bc");
    let closer = CloseOnDrop { view: view(&app, &key), launch: Arc::new(Launch::default()) };
    let (tx, mut rx) = tokio::sync::oneshot::channel();
    let (profile, probe, launch) = (tabs.profile_dir().to_path_buf(), key.clone(), closer.launch.clone());
    app.run_on_main_thread(move || {
        imp::clear(
            profile,
            parent,
            probe,
            launch,
            Box::new(move |done| {
                let _ = tx.send(done);
            }),
        )
    })
    .map_err(|e| e.to_string())?;
    match tokio::time::timeout(CLEAR_START, &mut rx).await {
        Ok(done) => return done.unwrap_or_else(|_| Err("dropped".into())),
        Err(_) if closer.launch.cancel() => return Err("timeout".into()),
        Err(_) => {}
    }
    match tokio::time::timeout(CLEAR_RUN, rx).await {
        Ok(done) => done.unwrap_or_else(|_| Err("dropped".into())),
        Err(_) => Err("timeout".into()),
    }
}

/// 떨어질 때(끝 · 시간 초과 · 끊김) 아직 시작하지 않은 지우기를 이 자리(어느 스레드든)에서 바로 멈추고 숨은 웹뷰를 이름으로 닫는다 — 늦게 온
/// 컨트롤러는 지우기를 시작하지 않고 닫힌다.
struct CloseOnDrop {
    view: View,
    launch: Arc<Launch>,
}

impl Drop for CloseOnDrop {
    fn drop(&mut self) {
        self.launch.cancel();
        self.view.close();
    }
}

/// 브라우저 프로세스가 끝났다 — 다음 웹 칸은 환경부터 새로 만든다.
pub fn forget_environment(app: &AppHandle) {
    let _ = app.run_on_main_thread(imp::forget_environment);
}

#[cfg(windows)]
pub(crate) use imp::hold_new_window;

#[cfg(windows)]
mod imp {
    use std::cell::{Cell, RefCell};
    use std::collections::{HashMap, HashSet};
    use std::path::PathBuf;
    use std::rc::Rc;
    use std::sync::Arc;

    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use webview2_com::{
        CallDevToolsProtocolMethodCompletedHandler, ClearBrowsingDataCompletedHandler, CoreWebView2EnvironmentOptions,
        CreateCoreWebView2ControllerCompletedHandler, CreateCoreWebView2EnvironmentCompletedHandler,
    };
    use windows::core::{w, Interface, HSTRING, PCWSTR};
    use windows::Win32::Foundation::{HINSTANCE, HWND, LPARAM, LRESULT, RECT, WPARAM};
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::Input::KeyboardAndMouse::SetFocus;
    use windows::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DefWindowProcW, DestroyWindow, GetWindow, GetWindowLongPtrW, KillTimer, RegisterClassExW, SetTimer, SetWindowLongPtrW, SetWindowPos,
        ShowWindow, CS_HREDRAW, CS_VREDRAW, GWLP_USERDATA, GW_CHILD, HWND_TOP, SWP_NOACTIVATE, SWP_SHOWWINDOW, SW_HIDE, WINDOW_EX_STYLE, WM_NCDESTROY,
        WM_SETFOCUS, WNDCLASSEXW, WS_CHILD, WS_CLIPCHILDREN, WS_CLIPSIBLINGS,
    };

    use super::{Bounds, Launch};
    use crate::browser::tabs::{Owner, Tabs};

    /// wry 가 쓰는 것과 같은 브라우저 인자 — 창 밖 UI(자동 완성 · PDF)가 셸 창 밖 최상위 창으로 뜨지 않게 하고, 앞 판(Tauri 웹뷰)과 같은 동작을 둔다.
    const BROWSER_ARGS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection";
    const CONTAINER_CLASS: PCWSTR = w!("NABLA_WEB_TAB");

    type Done<T> = Box<dyn FnOnce(T) + Send>;
    type EnvWaiter = Box<dyn FnOnce(Option<ICoreWebView2Environment>)>;

    /// 웹뷰 하나 — 담는 창(`container`) 안의 컨트롤러. 담는 창이 셸 창의 자식들 맨 위에 서야 주 웹뷰(wry 의 담는 창) 위에 보인다.
    struct Hosted {
        container: Container,
        controller: ICoreWebView2Controller,
        core: ICoreWebView2,
    }

    /// 담는 창 하나 — HWND 와 이 실행에서 하나뿐인 번호. 번호는 창(GWLP_USERDATA)에도 적고, 창이 없어지면(WM_NCDESTROY — 부모 창과 함께 없어질
    /// 때도) 산 목록에서 빠진다. HWND 값은 창이 없어진 뒤 다른 창에 다시 쓰일 수 있으므로, 담는 창을 만지기 전에는 번호가 아직 살았는지부터 본다.
    #[derive(Clone, Copy)]
    pub(super) struct Container {
        hwnd: HWND,
        id: isize,
    }

    impl Container {
        /// wry 의 `WRY_WEBVIEW` 와 같이 키를 웹뷰 문서로 넘기고, 형제의 자리를 건드리지 않게 자른다. 만들 때 형제들의 맨 위에 둔다.
        pub(super) fn new(parent: isize) -> windows::core::Result<Container> {
            unsafe extern "system" fn procedure(hwnd: HWND, msg: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
                // SAFETY: 이 창의 메시지 처리 — 키가 담는 창으로 오면 첫 자식(웹뷰 문서)으로 넘기고, 없어질 때 번호를 산 목록에서 뺀다.
                unsafe {
                    if msg == WM_SETFOCUS {
                        if let Ok(child) = GetWindow(hwnd, GW_CHILD) {
                            let _ = SetFocus(Some(child));
                        }
                    }
                    if msg == WM_NCDESTROY {
                        let id = GetWindowLongPtrW(hwnd, GWLP_USERDATA);
                        let _ = LIVE.try_with(|live| live.borrow_mut().remove(&id));
                    }
                    DefWindowProcW(hwnd, msg, wparam, lparam)
                }
            }
            static REGISTER: std::sync::Once = std::sync::Once::new();
            let id = NEXT_CONTAINER.with(|next| {
                next.set(next.get() + 1);
                next.get()
            });
            // SAFETY: 이 실행 파일의 모듈 핸들로 창 종류 하나를 한 번 올리고, 주 스레드에서 부모 창의 자식을 만든다.
            unsafe {
                let instance = HINSTANCE(GetModuleHandleW(None)?.0);
                REGISTER.call_once(|| {
                    let class = WNDCLASSEXW {
                        cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
                        style: CS_HREDRAW | CS_VREDRAW,
                        lpfnWndProc: Some(procedure),
                        hInstance: instance,
                        lpszClassName: CONTAINER_CLASS,
                        ..Default::default()
                    };
                    RegisterClassExW(&class);
                });
                let hwnd = CreateWindowExW(
                    WINDOW_EX_STYLE::default(),
                    CONTAINER_CLASS,
                    PCWSTR::null(),
                    WS_CHILD | WS_CLIPCHILDREN | WS_CLIPSIBLINGS,
                    0,
                    0,
                    0,
                    0,
                    Some(HWND(parent as *mut std::ffi::c_void)),
                    None,
                    Some(instance),
                    None,
                )?;
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, id);
                LIVE.with(|live| live.borrow_mut().insert(id));
                let _ = SetWindowPos(hwnd, Some(HWND_TOP), 0, 0, 0, 0, SWP_NOACTIVATE);
                Ok(Container { hwnd, id })
            }
        }

        pub(super) fn alive(self) -> bool {
            LIVE.with(|live| live.borrow().contains(&self.id))
        }

        /// 아직 우리 창일 때만 없앤다 — 이미 없어졌으면(부모와 함께) 그 HWND 값은 남의 것일 수 있다.
        pub(super) fn destroy(self) {
            if self.alive() {
                // SAFETY: 산 목록에 있는 동안 이 HWND 는 우리가 만든 담는 창이다.
                unsafe {
                    let _ = DestroyWindow(self.hwnd);
                }
            }
        }
    }

    /// 만드는 중인 웹뷰 하나의 표 — 이름과 그 만들기의 갈림. `close(이름)` 이 주 스레드에서 갈림을 멈추고, 칸 닫기 · 기록 지우기의 시간 초과는
    /// 같은 갈림을 바깥 스레드에서 멈춘다. 표가 떨어지면 대기 목록에서 빠진다(같은 이름의 새 표는 건드리지 않는다).
    pub(super) struct Ticket {
        key: String,
        launch: Arc<Launch>,
    }

    impl Ticket {
        pub(super) fn new(key: &str, launch: Arc<Launch>) -> Ticket {
            PENDING.with(|pending| pending.borrow_mut().insert(key.to_owned(), launch.clone()));
            Ticket { key: key.to_owned(), launch }
        }

        pub(super) fn cancelled(&self) -> bool {
            self.launch.cancelled()
        }
    }

    impl Drop for Ticket {
        fn drop(&mut self) {
            let _ = PENDING.try_with(|pending| {
                let mut pending = pending.borrow_mut();
                if pending.get(&self.key).is_some_and(|launch| Arc::ptr_eq(launch, &self.launch)) {
                    pending.remove(&self.key);
                }
            });
        }
    }

    /// 그 이름으로 만드는 중인 웹뷰를 멈춘다 — 컨트롤러가 늦게 와도 담는 창을 만지지 않고 닫힌다.
    fn cancel_pending(key: &str) {
        if let Some(launch) = PENDING.with(|pending| pending.borrow_mut().remove(key)) {
            launch.cancel();
        }
    }

    enum EnvSlot {
        Empty,
        Pending(Vec<EnvWaiter>),
        Ready(ICoreWebView2Environment),
    }

    thread_local! {
        static VIEWS: RefCell<HashMap<String, Hosted>> = RefCell::new(HashMap::new());
        static ENV: RefCell<EnvSlot> = const { RefCell::new(EnvSlot::Empty) };
        static NEW_WINDOWS: RefCell<HashMap<String, (ICoreWebView2NewWindowRequestedEventArgs, ICoreWebView2Deferral)>> = RefCell::new(HashMap::new());
        static LIVE: RefCell<HashSet<isize>> = RefCell::new(HashSet::new());
        static NEXT_CONTAINER: Cell<isize> = const { Cell::new(0) };
        static PENDING: RefCell<HashMap<String, Arc<Launch>>> = RefCell::new(HashMap::new());
    }

    /// 대장의 COM 포인터를 꺼내 빌림을 놓은 뒤에 쓴다 — 부르는 동안 COM 이 사건을 바로 올려 대장을 다시 만져도 겹쳐 빌리지 않게.
    fn hosted(key: &str) -> Option<(Container, ICoreWebView2Controller, ICoreWebView2)> {
        VIEWS.with(|v| v.borrow().get(key).map(|h| (h.container, h.controller.clone(), h.core.clone())))
    }

    /// 웹 칸 프로필의 환경 하나 — 처음 부를 때 만들고, 만드는 동안 온 요청은 줄을 세워 같은 환경을 받는다.
    fn with_environment(profile: &std::path::Path, waiter: EnvWaiter) {
        let mut waiter = Some(waiter);
        let (ready, start) = ENV.with(|slot| {
            let mut slot = slot.borrow_mut();
            match &mut *slot {
                EnvSlot::Ready(env) => (Some(env.clone()), false),
                EnvSlot::Pending(waiters) => {
                    waiters.extend(waiter.take());
                    (None, false)
                }
                EnvSlot::Empty => {
                    *slot = EnvSlot::Pending(waiter.take().into_iter().collect());
                    (None, true)
                }
            }
        });
        if let (Some(env), Some(waiter)) = (ready, waiter.take()) {
            return waiter(Some(env));
        }
        if !start {
            return;
        }
        let settle = |env: Option<ICoreWebView2Environment>| {
            let waiters = ENV.with(|slot| {
                let next = env.clone().map_or(EnvSlot::Empty, EnvSlot::Ready);
                match std::mem::replace(&mut *slot.borrow_mut(), next) {
                    EnvSlot::Pending(waiters) => waiters,
                    _ => Vec::new(),
                }
            });
            for waiter in waiters {
                waiter(env.clone());
            }
        };
        let handler = CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(move |result, env| {
            settle(result.ok().and(env));
            Ok(())
        }));
        let options = CoreWebView2EnvironmentOptions::default();
        // SAFETY: 주 스레드에서 환경을 만든다 — 끝은 같은 스레드의 메시지 고리로 온다.
        let started = unsafe {
            options.set_additional_browser_arguments(BROWSER_ARGS.to_owned());
            CreateCoreWebView2EnvironmentWithOptions(
                PCWSTR::null(),
                &HSTRING::from(profile.as_os_str()),
                &ICoreWebView2EnvironmentOptions::from(options),
                &handler,
            )
        };
        if started.is_err() {
            let waiters = ENV.with(|slot| match std::mem::replace(&mut *slot.borrow_mut(), EnvSlot::Empty) {
                EnvSlot::Pending(waiters) => waiters,
                _ => Vec::new(),
            });
            for waiter in waiters {
                waiter(None);
            }
        }
    }

    pub(super) fn forget_environment() {
        ENV.with(|slot| {
            let mut slot = slot.borrow_mut();
            if matches!(*slot, EnvSlot::Ready(_)) {
                *slot = EnvSlot::Empty;
            }
        });
    }

    type Then<T> = Box<dyn FnOnce(T)>;

    /// 한 번만 부르는 끝 — 완료 손잡이와 동기 실패의 길이 나눠 쥐고, 먼저 닿은 쪽이 부른다(꺼낸 뒤 빌림을 놓고 부른다).
    struct Once<T>(Rc<RefCell<Option<Then<T>>>>);

    impl<T> Clone for Once<T> {
        fn clone(&self) -> Self {
            Once(self.0.clone())
        }
    }

    impl<T> Once<T> {
        fn new(then: Box<dyn FnOnce(T)>) -> Self {
            Once(Rc::new(RefCell::new(Some(then))))
        }

        fn call(&self, value: T) {
            let then = self.0.borrow_mut().take();
            if let Some(then) = then {
                then(value);
            }
        }
    }

    /// 새로 만든 담는 창과 그 안의 컨트롤러.
    struct Made {
        container: Container,
        controller: ICoreWebView2Controller,
    }

    /// 새 담는 창 하나와 그 안의 새 컨트롤러를 만든다 — 끝나면 `then` 이 꼭 한 번 받는다. 주 스레드에 닿기 전에 표가 이미 멈췄으면 환경도 담는
    /// 창도 만들지 않는다. 컨트롤러가 왔을 때 그 사이 표가 멈췄거나 담는 창이 (부모 창과 함께) 없어졌으면 담는 창을 만지지도 대장에 두지도 않고
    /// 컨트롤러만 닫는다. 둘 다 `cancelled` 이고, 그 밖의 실패는 `view` 다.
    fn create_controller(profile: &std::path::Path, parent: isize, ticket: Ticket, then: Then<Result<Made, &'static str>>) {
        if ticket.cancelled() {
            return then(Err("cancelled"));
        }
        with_environment(
            profile,
            Box::new(move |env| {
                if ticket.cancelled() {
                    return then(Err("cancelled"));
                }
                let Some(env) = env else { return then(Err("view")) };
                let Ok(container) = Container::new(parent) else { return then(Err("view")) };
                // 완료와 동기 실패 가운데 먼저 닿은 쪽만 — 담는 창을 두 번 없애지 않는다
                let finish = Once::new(Box::new(move |controller: Option<ICoreWebView2Controller>| {
                    let gone = ticket.cancelled() || !container.alive();
                    drop(ticket);
                    match controller {
                        Some(controller) if !gone => then(Ok(Made { container, controller })),
                        other => {
                            if let Some(late) = other {
                                // SAFETY: 막 받은 컨트롤러를 아무 데도 두지 않고 닫는다.
                                unsafe {
                                    let _ = late.Close();
                                }
                            }
                            container.destroy();
                            then(Err(if gone { "cancelled" } else { "view" }));
                        }
                    }
                }));
                let in_handler = finish.clone();
                let handler = CreateCoreWebView2ControllerCompletedHandler::create(Box::new(move |result, controller| {
                    in_handler.call(result.ok().and(controller));
                    Ok(())
                }));
                // SAFETY: 주 스레드에서 방금 만든 담는 창의 HWND 에 붙인다.
                if unsafe { env.CreateCoreWebView2Controller(container.hwnd, &handler) }.is_err() {
                    finish.call(None);
                }
            }),
        );
    }

    /// 새 컨트롤러를 숨긴 채 사건을 모두 걸고 대장에 둔다. 하나라도 못 걸면 닫고(담는 창도 없앤다) Err.
    fn adopt(tabs: &Arc<Tabs>, owner: &Owner, made: Made) -> Result<ICoreWebView2, &'static str> {
        let Made { container, controller } = made;
        let discard = |controller: &ICoreWebView2Controller| {
            // SAFETY: 같은 컨트롤러를 닫는다 — 사건 없는 웹뷰는 주소를 싣지 않는다.
            unsafe {
                let _ = controller.Close();
            }
            container.destroy();
        };
        // SAFETY: 주 스레드에서 막 받은 컨트롤러다.
        let Ok(core) = (unsafe { controller.CoreWebView2() }) else {
            discard(&controller);
            return Err("view");
        };
        // SAFETY: 같은 컨트롤러 — 사건을 걸기 전에는 보이지 않는다.
        unsafe {
            let _ = controller.SetIsVisible(false);
            let _ = controller.SetBounds(RECT::default());
        }
        if let Err(err) = crate::browser::webview2::wire(tabs, owner, &controller) {
            tabs.note("warn", "webview events not wired", &[("tab", serde_json::json!(owner.tab())), ("code", serde_json::json!(err.code().0))]);
            discard(&controller);
            return Err("events");
        }
        VIEWS.with(|v| v.borrow_mut().insert(owner.key().to_owned(), Hosted { container, controller, core: core.clone() }));
        Ok(core)
    }

    pub(super) fn open(tabs: Arc<Tabs>, owner: Owner, parent: isize, url: String, launch: Arc<Launch>, done: Done<Result<(), &'static str>>) {
        let profile = tabs.profile_dir().to_path_buf();
        let ticket = Ticket::new(owner.key(), launch.clone());
        create_controller(
            &profile,
            parent,
            ticket,
            Box::new(move |made| {
                let core = match made.and_then(|made| adopt(&tabs, &owner, made)) {
                    Ok(core) => core,
                    Err(code) => return done(Err(code)),
                };
                // 칸 닫기와 겨뤄 이긴 쪽만 주소를 싣는다 — 싣기 바로 앞이다. 졌으면 닫힌 칸의 컨트롤러를 대장에서 빼고 닫는다
                if !launch.start() {
                    close(owner.key());
                    return done(Err("cancelled"));
                }
                // SAFETY: 사건을 모두 건 뒤에야 주소를 싣는다.
                if unsafe { core.Navigate(&HSTRING::from(url)) }.is_err() {
                    close(owner.key());
                    return done(Err("address"));
                }
                done(Ok(()));
            }),
        );
    }

    /// 새 창 요청을 대장에 둔다 — 셸이 자식 창을 만든 뒤 같은 이름으로 마저 닫는다(`attach_popup` · `decline_new_window`).
    pub(crate) fn hold_new_window(args: ICoreWebView2NewWindowRequestedEventArgs, deferral: ICoreWebView2Deferral) -> String {
        let id = crate::backend::random_token("bn");
        NEW_WINDOWS.with(|n| n.borrow_mut().insert(id.clone(), (args, deferral)));
        id
    }

    thread_local! {
        static LATER: RefCell<HashMap<usize, super::Later>> = RefCell::new(HashMap::new());
    }

    /// 이 UI 스레드의 메시지 고리가 다음에 돌 때 `job` 을 부른다 — 창 없는 스레드 타이머라, 지금 부르는 사건이 끝난 뒤다. 타이머를 만들지
    /// 못하면 부르지 않고 돌려준다.
    pub(super) fn later(job: super::Later) -> Result<(), super::Later> {
        unsafe extern "system" fn fire(_: HWND, _: u32, id: usize, _: u32) {
            // SAFETY: 이 스레드가 만든 타이머 하나를 끈다.
            unsafe {
                let _ = KillTimer(None, id);
            }
            if let Some(job) = LATER.with(|later| later.borrow_mut().remove(&id)) {
                job();
            }
        }
        // SAFETY: 이 스레드의 타이머 — 끝은 같은 스레드의 메시지 고리가 부른다(그 전에는 부르지 않으므로 아래에서 일을 맡겨도 늦지 않다).
        let id = unsafe { SetTimer(None, 0, 0, Some(fire)) };
        if id == 0 {
            return Err(job);
        }
        LATER.with(|later| later.borrow_mut().insert(id, job));
        Ok(())
    }

    /// 새 웹뷰를 새 창 요청에 넘긴다 — 연 칸 닫기와 겨뤄(`Launch::start`) 이겼을 때만 `SetNewWindow` 다. 졌으면 넘기지 않고 거절로 닫으며
    /// `Ok(false)` 다.
    fn hand_over(request: &str, launch: &Launch, core: &ICoreWebView2) -> windows::core::Result<bool> {
        if !launch.start() {
            let _ = finish_new_window(request, None);
            return Ok(false);
        }
        finish_new_window(request, Some(core)).map(|()| true)
    }

    /// 새 창 요청을 닫는다 — `core` 가 있으면 그 웹뷰가 새 창이 되고(SetNewWindow), 없으면 거절이다. 넘기지 못했으면 거절로 끝내고 Err.
    pub(super) fn finish_new_window(request: &str, core: Option<&ICoreWebView2>) -> Result<(), windows::core::Error> {
        let Some((args, deferral)) = NEW_WINDOWS.with(|n| n.borrow_mut().remove(request)) else { return Ok(()) };
        // SAFETY: 주 스레드에서 대장의 요청을 닫는다.
        unsafe {
            let _ = args.SetHandled(true);
            let handed = match core {
                Some(core) => args.SetNewWindow(core),
                None => Ok(()),
            };
            let _ = deferral.Complete();
            handed
        }
    }

    pub(super) fn attach_popup(tabs: Arc<Tabs>, request: &str, popup: super::Popup, parent: isize, launch: Arc<Launch>) {
        let profile = tabs.profile_dir().to_path_buf();
        let request = request.to_owned();
        // 연 칸이 닫히거나(칸의 잠금 안에서 `launch` 를 멈춘다) 자식 창이 닫히면(`close(이름표)` · 담는 창의 WM_NCDESTROY) 늦게 온 컨트롤러는
        // 그 창을 만지지 않는다
        let ticket = Ticket::new(&popup.label, launch.clone());
        create_controller(
            &profile,
            parent,
            ticket,
            Box::new(move |made| {
                let super::Popup { tab, url, label } = popup;
                let owner = Owner::Popup { tab: tab.clone(), label: label.clone() };
                let core = match made.and_then(|made| adopt(&tabs, &owner, made)) {
                    Ok(core) => core,
                    Err(code) => {
                        let _ = finish_new_window(&request, None);
                        // 사람이 먼저 닫은 창이면 알릴 것이 없다
                        if code != "cancelled" {
                            tabs.popup_failed(&tab, &url, Some(&label), code);
                        }
                        return;
                    }
                };
                if let Some(bounds) = popup_bounds(&tabs, &label) {
                    place(&label, Some(bounds));
                }
                // 아직 아무 데도 가지 않은 새 웹뷰를 넘긴다 — 페이지가 그 창으로 이동하고 `opener` 가 이어진다
                match hand_over(&request, &launch, &core) {
                    Ok(true) => focus(&label),
                    // 그사이 연 칸이 닫혔다 — 요청은 거절로 닫혔고, 자식 창은 닫는 쪽이 닫는다
                    Ok(false) => close(&label),
                    Err(err) => {
                        close(&label);
                        tabs.note("warn", "pop-up not attached", &[("tab", serde_json::json!(tab)), ("code", serde_json::json!(err.code().0))]);
                        tabs.popup_failed(&tab, &url, Some(&label), "attach");
                    }
                }
            }),
        );
    }

    /// 자식 창의 클라이언트 영역 전체.
    fn popup_bounds(tabs: &Tabs, label: &str) -> Option<Bounds> {
        use tauri::Manager;
        let size = tabs.app().get_window(label)?.inner_size().ok()?;
        Some(Bounds { x: 0, y: 0, width: i32::try_from(size.width).ok()?, height: i32::try_from(size.height).ok()? })
    }

    /// 기록 지우기의 숨은 컨트롤러 — 부르는 쪽이 기다림을 그만두면(시간 초과 · 끊김) `launch` 를 멈춘다. 컨트롤러가 오면 그 멈춤과 한 번 겨뤄
    /// (`Launch::start`) 이겼을 때만 대장에 두고 지우기를 시작한다. 졌으면 대장에 두지도 지우기를 시작하지도 않고 닫는다(실패를 이미 알린 뒤에
    /// 지우기가 일어나지 않게).
    pub(super) fn clear(profile: PathBuf, parent: isize, key: String, launch: Arc<Launch>, done: Done<Result<(), String>>) {
        let ticket = Ticket::new(&key, launch.clone());
        create_controller(
            &profile,
            parent,
            ticket,
            Box::new(move |made| {
                let Made { container, controller } = match made {
                    Ok(made) => made,
                    Err(code) => return done(Err(code.into())),
                };
                if !launch.start() {
                    // SAFETY: 주 스레드에서 막 받은 컨트롤러를 아무 데도 두지 않고 닫는다.
                    unsafe {
                        let _ = controller.Close();
                    }
                    container.destroy();
                    return done(Err("cancelled".into()));
                }
                // SAFETY: 주 스레드에서 막 받은 컨트롤러 — 숨긴 채 대장에 두어 부르는 쪽이 어떤 길로 끝나든 이름으로 닫게 한다.
                let core = unsafe {
                    let _ = controller.SetIsVisible(false);
                    controller.CoreWebView2()
                };
                let Ok(core) = core else {
                    // SAFETY: 같은 컨트롤러를 닫는다.
                    unsafe {
                        let _ = controller.Close();
                    }
                    container.destroy();
                    return done(Err("no webview".into()));
                };
                VIEWS.with(|v| v.borrow_mut().insert(key.clone(), Hosted { container, controller, core: core.clone() }));
                // 끝나면(어느 길이든) 그 숨은 컨트롤러를 닫고 알린다 — 부르는 쪽의 기다림이 먼저 끝났어도 남지 않는다
                let finish = Once::new(Box::new(move |result: Result<(), String>| {
                    close(&key);
                    done(result);
                }));
                // SAFETY: 주 스레드의 COM 호출 — 끝은 같은 스레드의 메시지 고리로 온다.
                let profile = unsafe { core.cast::<ICoreWebView2_13>().and_then(|c| c.Profile()).and_then(|p| p.cast::<ICoreWebView2Profile2>()) };
                let Ok(profile) = profile else { return finish.call(Err("no profile".into())) };
                let in_handler = finish.clone();
                let handler = ClearBrowsingDataCompletedHandler::create(Box::new(move |result| {
                    in_handler.call(result.map_err(|e| e.to_string()));
                    Ok(())
                }));
                // SAFETY: 같은 스레드의 COM 호출이다.
                if let Err(err) = unsafe { profile.ClearBrowsingDataAll(&handler) } {
                    finish.call(Err(err.to_string()));
                }
            }),
        );
    }

    /// 보일 때는 담는 창을 그 자리로 옮기며 형제들의 맨 위로 올리고, 컨트롤러는 담는 창을 꽉 채운다.
    pub(super) fn place(key: &str, bounds: Option<Bounds>) {
        let Some((container, controller, _)) = hosted(key) else { return };
        if !container.alive() {
            return;
        }
        // SAFETY: 주 스레드의 Win32 · COM 호출 — 산 목록에 있는 우리 담는 창과 그 컨트롤러다.
        unsafe {
            if let Some(b) = bounds {
                let (width, height) = (b.width.max(0), b.height.max(0));
                let _ = SetWindowPos(container.hwnd, Some(HWND_TOP), b.x, b.y, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW);
                let _ = controller.SetBounds(RECT { left: 0, top: 0, right: width, bottom: height });
                let _ = controller.SetIsVisible(true);
            } else {
                let _ = controller.SetIsVisible(false);
                let _ = ShowWindow(container.hwnd, SW_HIDE);
            }
        }
    }

    pub(super) fn focus(key: &str) {
        if let Some((_, controller, _)) = hosted(key) {
            // SAFETY: 주 스레드의 COM 호출이다.
            unsafe {
                let _ = controller.MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
            }
        }
    }

    pub(super) fn navigate(key: &str, url: &str) {
        if let Some((_, _, core)) = hosted(key) {
            // SAFETY: 주 스레드의 COM 호출이다.
            unsafe {
                let _ = core.Navigate(&HSTRING::from(url));
            }
        }
    }

    /// 그 이름의 웹뷰를 닫는다 — 아직 만드는 중이면 그 표를 취소한다(늦게 온 컨트롤러는 스스로 닫힌다).
    pub(super) fn close(key: &str) {
        cancel_pending(key);
        let Some(hosted) = VIEWS.with(|v| v.borrow_mut().remove(key)) else { return };
        // SAFETY: 대장에서 뺀 뒤에 닫는다 — 닫는 동안 오는 사건이 대장을 다시 빌려도 겹치지 않는다. 담는 창은 컨트롤러 뒤에 없앤다.
        unsafe {
            let _ = hosted.controller.Close();
        }
        hosted.container.destroy();
    }

    pub(super) fn go(key: &str, back: bool) {
        if let Some((_, _, core)) = hosted(key) {
            // SAFETY: 주 스레드의 COM 호출이다.
            unsafe {
                let _ = if back { core.GoBack() } else { core.GoForward() };
            }
        }
    }

    pub(super) fn reload(key: &str, hard: bool) {
        let Some((_, _, core)) = hosted(key) else { return };
        // SAFETY: 주 스레드의 COM 호출이다.
        unsafe {
            if hard {
                let handler = CallDevToolsProtocolMethodCompletedHandler::create(Box::new(|_, _| Ok(())));
                let _ = core.CallDevToolsProtocolMethod(&HSTRING::from("Page.reload"), &HSTRING::from(r#"{"ignoreCache":true}"#), &handler);
            } else {
                let _ = core.Reload();
            }
        }
    }

    pub(super) fn stop(key: &str) {
        if let Some((_, _, core)) = hosted(key) {
            // SAFETY: 주 스레드의 COM 호출이다.
            unsafe {
                let _ = core.Stop();
            }
        }
    }

    pub(super) fn zoom(key: &str, action: crate::keys::AppKey) {
        let Some((_, controller, _)) = hosted(key) else { return };
        let mut factor = 1.0f64;
        // SAFETY: 주 스레드의 COM 호출이다.
        unsafe {
            let _ = controller.ZoomFactor(&mut factor);
            let _ = controller.SetZoomFactor(crate::keys::zoom_factor(crate::keys::next_zoom(crate::keys::zoom_level(factor), action)));
        }
    }

    pub(super) fn devtools(key: &str) {
        if let Some((_, _, core)) = hosted(key) {
            // SAFETY: 주 스레드의 COM 호출이다.
            unsafe {
                let _ = core.OpenDevToolsWindow();
            }
        }
    }

    pub(super) fn parent_moved(key: &str) {
        if let Some((_, controller, _)) = hosted(key) {
            // SAFETY: 주 스레드의 COM 호출이다.
            unsafe {
                let _ = controller.NotifyParentWindowPositionChanged();
            }
        }
    }

    #[cfg(test)]
    mod tests {
        use super::*;
        use std::sync::atomic::AtomicBool;
        use std::sync::atomic::Ordering::SeqCst;
        use windows::Win32::Foundation::E_NOTIMPL;
        use windows::Win32::UI::WindowsAndMessaging::{IsWindow, WS_OVERLAPPED};

        fn parent_window() -> HWND {
            // SAFETY: 이 시험 스레드가 쥐는 숨은 최상위 창 하나다.
            unsafe { CreateWindowExW(WINDOW_EX_STYLE::default(), w!("STATIC"), PCWSTR::null(), WS_OVERLAPPED, 0, 0, 10, 10, None, None, None, None) }
                .expect("a parent window")
        }

        #[test]
        fn a_container_destroyed_with_its_parent_is_never_touched_again() {
            let parent = parent_window();
            let first = Container::new(parent.0 as isize).unwrap();
            assert!(first.alive());
            // SAFETY: 위에서 만든 시험용 창이다.
            unsafe { DestroyWindow(parent).unwrap() };
            assert!(!first.alive(), "the container went with its parent window");
            let other_parent = parent_window();
            let second = Container::new(other_parent.0 as isize).unwrap();
            first.destroy();
            // SAFETY: 읽기만 한다.
            assert!(second.alive() && unsafe { IsWindow(Some(second.hwnd)) }.as_bool(), "a stale container handle never destroys another window");
            second.destroy();
            assert!(!second.alive());
            // SAFETY: 위에서 만든 시험용 창이다.
            unsafe {
                let _ = DestroyWindow(other_parent);
            }
        }

        #[test]
        fn closing_a_view_cancels_its_pending_creation_and_only_that_one() {
            let first = Ticket::new("bw_1", Arc::new(Launch::default()));
            close("bw_1");
            assert!(first.cancelled(), "closing by name cancels the creation in flight");
            let second = Ticket::new("bw_1", Arc::new(Launch::default()));
            drop(first);
            close("bw_1");
            assert!(second.cancelled(), "an old ticket going away does not unregister a newer one");
            drop(second);
            assert!(PENDING.with(|pending| pending.borrow().is_empty()));
        }

        /// 주 스레드가 만들기를 받기 전에 멈춘 갈림(닫힌 칸 · 시간이 다 된 기록 지우기) — 환경도 담는 창도 컨트롤러도 만들지 않고 멈췄다고 답한다.
        #[test]
        fn a_creation_stopped_before_the_ui_thread_runs_makes_nothing() {
            // 멈춘 만들기가 환경을 만들기 시작하면 그 완료는 동기로 오지 않는다 — 실제 WebView2 가 받을 수 있는 스레드에서 잰다
            sta();
            let unused = scratch_profile("unused-profile");
            let launch = Arc::new(Launch::default());
            std::thread::spawn({
                let launch = launch.clone();
                move || assert!(launch.cancel())
            })
            .join()
            .unwrap();
            let answer = Rc::new(RefCell::new(None));
            let got = answer.clone();
            create_controller(&unused, 0, Ticket::new("bt_0123456789abcdef", launch.clone()), Box::new(move |made| *got.borrow_mut() = Some(made.map(|_| ()))));
            assert_eq!(answer.borrow_mut().take(), Some(Err("cancelled")), "answered at once, without the message loop");
            assert!(ENV.with(|slot| matches!(*slot.borrow(), EnvSlot::Empty)), "no browser environment was started");
            assert!(LIVE.with(|live| live.borrow().is_empty()), "no container window was made");
            assert!(PENDING.with(|pending| pending.borrow().is_empty()));
            assert!(!launch.start(), "the stopped creation can never load its address");

            let probe = Arc::new(Launch::default());
            assert!(probe.cancel(), "the clear probe timed out before its controller came");
            let (tx, rx) = std::sync::mpsc::channel();
            clear(
                unused.clone(),
                0,
                "bc_0123456789abcdef".into(),
                probe,
                Box::new(move |done| {
                    let _ = tx.send(done);
                }),
            );
            assert_eq!(rx.try_recv().ok(), Some(Err("cancelled".to_owned())), "a timed-out clear never starts");
            assert!(VIEWS.with(|views| views.borrow().is_empty()), "and never registers its probe");
        }

        /// 답이 오거나 상한이 다할 때까지 이 스레드의 메시지를 돌린다 — WebView2 의 완료는 이 스레드의 메시지 고리로 온다.
        fn pump_until<T>(rx: &std::sync::mpsc::Receiver<T>, limit: std::time::Duration) -> Option<T> {
            use windows::Win32::UI::WindowsAndMessaging::{DispatchMessageW, PeekMessageW, TranslateMessage, MSG, PM_REMOVE};
            let end = std::time::Instant::now() + limit;
            let mut msg = MSG::default();
            while std::time::Instant::now() < end {
                if let Ok(value) = rx.try_recv() {
                    return Some(value);
                }
                // SAFETY: 이 시험 스레드의 메시지 큐다.
                unsafe {
                    while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                        let _ = TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                }
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            rx.try_recv().ok()
        }

        /// 이 시험 스레드를 STA 로 연다 — WebView2 는 STA 의 UI 스레드에서만 돈다.
        fn sta() {
            use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};
            // SAFETY: 이 시험 스레드만의 STA 다.
            unsafe { CoInitializeEx(None, COINIT_APARTMENTTHREADED).ok().expect("a single-threaded apartment") };
        }

        /// 실제 WebView2 시험의 프로필 — 이 프로세스만 쓰는 임시 폴더다.
        fn scratch_profile(name: &str) -> PathBuf {
            std::env::temp_dir().join(format!("nabla-{name}-{}-{}", std::process::id(), crate::backend::random_token("p")))
        }

        /// 환경을 놓고 시험용 창을 없앤 뒤 프로필을 지운다(브라우저 프로세스가 파일을 놓을 때까지 조금 기다린다).
        fn finish_profile(parent: HWND, profile: &std::path::Path) {
            forget_environment();
            // SAFETY: 위에서 만든 시험용 창이다.
            unsafe {
                let _ = DestroyWindow(parent);
            }
            for _ in 0..40 {
                if std::fs::remove_dir_all(profile).is_ok() || !profile.exists() {
                    break;
                }
                std::thread::sleep(std::time::Duration::from_millis(250));
            }
        }

        /// 새 창 요청의 가짜가 본 것 — 셸이 거절했나(`SetHandled`), 새 웹뷰를 넘겼나(`SetNewWindow`), deferral 을 끝냈나.
        #[derive(Default)]
        struct Seen {
            handled: AtomicBool,
            handed: AtomicBool,
            completed: AtomicBool,
        }

        #[windows_core::implement(ICoreWebView2NewWindowRequestedEventArgs)]
        struct FakeRequest(Arc<Seen>);

        impl ICoreWebView2NewWindowRequestedEventArgs_Impl for FakeRequest_Impl {
            fn Uri(&self, _: *mut windows_core::PWSTR) -> windows_core::Result<()> {
                Err(E_NOTIMPL.into())
            }
            fn SetNewWindow(&self, _: windows_core::Ref<ICoreWebView2>) -> windows_core::Result<()> {
                self.0.handed.store(true, SeqCst);
                Ok(())
            }
            fn NewWindow(&self) -> windows_core::Result<ICoreWebView2> {
                Err(E_NOTIMPL.into())
            }
            fn SetHandled(&self, handled: windows_core::BOOL) -> windows_core::Result<()> {
                self.0.handled.store(handled.as_bool(), SeqCst);
                Ok(())
            }
            fn Handled(&self, _: *mut windows_core::BOOL) -> windows_core::Result<()> {
                Err(E_NOTIMPL.into())
            }
            fn IsUserInitiated(&self, _: *mut windows_core::BOOL) -> windows_core::Result<()> {
                Err(E_NOTIMPL.into())
            }
            fn GetDeferral(&self) -> windows_core::Result<ICoreWebView2Deferral> {
                Err(E_NOTIMPL.into())
            }
            fn WindowFeatures(&self) -> windows_core::Result<ICoreWebView2WindowFeatures> {
                Err(E_NOTIMPL.into())
            }
        }

        #[windows_core::implement(ICoreWebView2Deferral)]
        struct FakeDeferral(Arc<Seen>);

        impl ICoreWebView2Deferral_Impl for FakeDeferral_Impl {
            fn Complete(&self) -> windows_core::Result<()> {
                self.0.completed.store(true, SeqCst);
                Ok(())
            }
        }

        /// 페이지가 연 새 창 요청 하나를 사건 안에서처럼 대장에 맡긴다.
        fn held_request() -> (String, Arc<Seen>) {
            let seen = Arc::new(Seen::default());
            let args: ICoreWebView2NewWindowRequestedEventArgs = FakeRequest(seen.clone()).into();
            let deferral: ICoreWebView2Deferral = FakeDeferral(seen.clone()).into();
            (hold_new_window(args, deferral), seen)
        }

        /// 새 창 사건 안에서 미룬 요청은 그 사건이 끝난 뒤 메시지 고리에서 같은 이름으로 돌아오고, 그때까지 대장에 남는다. 미룬 쪽이 거절하면
        /// deferral 이 끝나고 새 창은 넘겨지지 않는다(미루지 못했을 때 그 자리에서 하는 일도 같은 거절이다).
        #[test]
        fn a_new_window_request_waits_for_the_message_loop_and_is_always_closed() {
            let (request, seen) = held_request();
            let (tx, rx) = std::sync::mpsc::channel();
            super::super::open_new_window_later(
                request.clone(),
                Box::new(move |held| {
                    super::super::decline_new_window(&held);
                    let _ = tx.send(held);
                }),
            );
            assert!(!seen.completed.load(SeqCst), "nothing runs inside the new-window event");
            assert!(NEW_WINDOWS.with(|held| held.borrow().contains_key(&request)), "the request stays held until the loop runs");
            assert_eq!(pump_until(&rx, std::time::Duration::from_secs(5)), Some(request), "the same request comes back from the message loop");
            assert!(seen.handled.load(SeqCst) && seen.completed.load(SeqCst), "declined: handled, and the deferral completed");
            assert!(!seen.handed.load(SeqCst), "no new window was handed over");
            assert!(NEW_WINDOWS.with(|held| held.borrow().is_empty()) && LATER.with(|later| later.borrow().is_empty()));
        }

        /// 미루지 못한 새 창 요청(메시지 고리에 일을 맡기지 못했다) — 팝업을 열지 않고 그 자리에서 거절로 닫아 deferral 을 끝낸다.
        #[test]
        fn a_new_window_request_that_cannot_wait_is_declined_at_once() {
            let (request, seen) = held_request();
            let opened = Rc::new(Cell::new(false));
            let flag = opened.clone();
            super::super::open_later_with(Err, request, Box::new(move |_| flag.set(true)));
            assert!(seen.handled.load(SeqCst) && seen.completed.load(SeqCst), "declined on the spot: handled, and the deferral completed");
            assert!(!seen.handed.load(SeqCst) && !opened.get(), "no pop-up is opened");
            assert!(NEW_WINDOWS.with(|held| held.borrow().is_empty()), "nothing is left held");
        }

        /// 실제 WebView2 로 — 팝업의 새 컨트롤러가 온 뒤 넘기기 바로 앞에서 연 칸 닫기와 겨룬다. 진 팝업은 `SetNewWindow` 를 부르지 않고 요청을
        /// 거절로 닫으며 deferral 을 끝내고, 이긴 팝업은 새 창이 된다.
        #[test]
        fn a_pop_up_stopped_before_its_hand_over_never_becomes_the_new_window() {
            sta();
            let parent = parent_window();
            let profile = scratch_profile("popup-probe");
            let (tx, rx) = std::sync::mpsc::channel();
            create_controller(
                &profile,
                parent.0 as isize,
                Ticket::new("bw_0123456789abcdef", Arc::new(Launch::default())),
                Box::new(move |made| {
                    let _ = tx.send(made);
                }),
            );
            let Some(Ok(Made { container, controller })) = pump_until(&rx, std::time::Duration::from_secs(60)) else { panic!("a pop-up controller") };
            // SAFETY: 이 스레드에서 막 받은 컨트롤러다.
            let core = unsafe { controller.CoreWebView2() }.expect("its web view");

            let closed = Launch::default();
            assert!(closed.cancel(), "the opening tab closed while the controller was being made");
            let (request, seen) = held_request();
            assert_eq!(hand_over(&request, &closed, &core).ok(), Some(false));
            assert!(!seen.handed.load(SeqCst), "SetNewWindow is never called for a closed tab's pop-up");
            assert!(seen.handled.load(SeqCst) && seen.completed.load(SeqCst), "the request is declined and its deferral completed");

            let (request, seen) = held_request();
            assert_eq!(hand_over(&request, &Launch::default(), &core).ok(), Some(true));
            assert!(seen.handed.load(SeqCst) && seen.completed.load(SeqCst), "a pop-up whose tab stayed becomes the new window");
            assert!(NEW_WINDOWS.with(|held| held.borrow().is_empty()));

            // SAFETY: 이 시험이 만든 컨트롤러를 닫는다.
            unsafe {
                let _ = controller.Close();
            }
            container.destroy();
            finish_profile(parent, &profile);
        }

        /// 실제 WebView2 로 — 기다림이 이어진 지우기는 끝까지 가고, 숨은 컨트롤러를 만드는 사이 부르는 쪽이 기다림을 그만둔 지우기는 늦게 온
        /// 컨트롤러를 대장에 두지도 지우기를 시작하지도 않고 닫는다. 프로필은 시험용 임시 폴더다.
        #[test]
        fn a_clear_probe_its_caller_gave_up_on_is_closed_without_clearing() {
            sta();
            let parent = parent_window();
            let profile = scratch_profile("clear-probe");
            let limit = std::time::Duration::from_secs(60);
            let send = |tx: std::sync::mpsc::Sender<Result<(), String>>| -> Done<Result<(), String>> {
                Box::new(move |done| {
                    let _ = tx.send(done);
                })
            };

            let kept = Arc::new(Launch::default());
            let (tx, rx) = std::sync::mpsc::channel();
            clear(profile.clone(), parent.0 as isize, "bc_kept".into(), kept.clone(), send(tx));
            assert_eq!(pump_until(&rx, limit), Some(Ok(())), "a clear nobody gave up on runs to its end");
            assert!(!kept.cancel(), "it had started");
            assert!(hosted("bc_kept").is_none() && LIVE.with(|live| live.borrow().is_empty()), "its probe closes when the clear ends");

            // 환경이 이미 있어 컨트롤러 만들기가 곧바로 시작된다 — 그 완료가 오기 전에 부르는 쪽의 상한이 다했다
            let gave_up = Arc::new(Launch::default());
            let (tx, rx) = std::sync::mpsc::channel();
            clear(profile.clone(), parent.0 as isize, "bc_gave_up".into(), gave_up.clone(), send(tx));
            assert_eq!(LIVE.with(|live| live.borrow().len()), 1, "the probe's controller is being made");
            assert!(gave_up.cancel(), "the clear had not started");
            assert_eq!(pump_until(&rx, limit), Some(Err("cancelled".to_owned())), "the late probe never starts clearing");
            assert!(hosted("bc_gave_up").is_none(), "it is never registered");
            assert!(LIVE.with(|live| live.borrow().is_empty()), "its container is gone");
            finish_profile(parent, &profile);
        }
    }
}

#[cfg(not(windows))]
mod imp {
    use std::path::PathBuf;
    use std::sync::Arc;

    use super::{Bounds, Launch};
    use crate::browser::tabs::{Owner, Tabs};

    pub(super) fn open(
        _tabs: Arc<Tabs>,
        _owner: Owner,
        _parent: isize,
        _url: String,
        _launch: Arc<Launch>,
        done: Box<dyn FnOnce(Result<(), &'static str>) + Send>,
    ) {
        done(Err("view"));
    }
    pub(super) fn attach_popup(tabs: Arc<Tabs>, _request: &str, popup: super::Popup, _parent: isize, _launch: Arc<Launch>) {
        tabs.popup_failed(&popup.tab, &popup.url, Some(&popup.label), "view");
    }
    pub(super) fn finish_new_window(_request: &str, _core: Option<&()>) -> Result<(), ()> {
        Ok(())
    }
    pub(super) fn later(job: super::Later) -> Result<(), super::Later> {
        job();
        Ok(())
    }
    pub(super) fn clear(_profile: PathBuf, _parent: isize, _key: String, _launch: Arc<Launch>, done: Box<dyn FnOnce(Result<(), String>) + Send>) {
        done(Ok(()));
    }
    pub(super) fn forget_environment() {}
    pub(super) fn place(_key: &str, _bounds: Option<Bounds>) {}
    pub(super) fn focus(_key: &str) {}
    pub(super) fn navigate(_key: &str, _url: &str) {}
    pub(super) fn close(_key: &str) {}
    pub(super) fn go(_key: &str, _back: bool) {}
    pub(super) fn reload(_key: &str, _hard: bool) {}
    pub(super) fn stop(_key: &str) {}
    pub(super) fn zoom(_key: &str, _action: crate::keys::AppKey) {}
    pub(super) fn devtools(_key: &str) {}
    pub(super) fn parent_moved(_key: &str) {}
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_launch_is_started_or_stopped_once_and_never_both() {
        let stopped = Launch::default();
        assert!(stopped.cancel() && stopped.cancel(), "stopping again still reports the work never started");
        assert!(!stopped.start(), "a stopped launch never starts");
        let started = Launch::default();
        assert!(started.start());
        assert!(!started.cancel(), "a started launch is closed by name instead");
        assert!(!started.cancelled() && !started.start(), "it starts once");

        // 기록 지우기의 시간 초과(바깥 스레드)와 숨은 컨트롤러의 시작(주 스레드)이 겨루는 자리 — 어느 쪽이 먼저 닿든 이기는 쪽은 꼭 하나다
        for _ in 0..500 {
            let launch = Arc::new(Launch::default());
            let barrier = Arc::new(std::sync::Barrier::new(2));
            let timeout = std::thread::spawn({
                let (launch, barrier) = (launch.clone(), barrier.clone());
                move || {
                    barrier.wait();
                    launch.cancel()
                }
            });
            barrier.wait();
            let began = launch.start();
            let stopped = timeout.join().unwrap();
            assert_ne!(began, stopped, "exactly one side wins: the clear starts, or the caller reports failure and it never starts");
            assert_eq!(launch.cancelled(), stopped);
        }
    }
}
