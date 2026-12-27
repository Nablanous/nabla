//! 웹 칸 · 자식 창의 WebView2 사건 연결(D189 · D192) — 웹 칸은 Tauri 밖의 컨트롤러라(`host.rs`) 이동 문 · 새 창 · 제목 · 하위 프레임 이동 ·
//! 권한 묻기 · 페이지 대화상자 · 내려받기 · 기록 · 포커스 · 키 · 렌더러 무너짐을 모두 `webview2-com` 으로 직접 받는다. 사건은 주 스레드에서 오고,
//! 사람의 답을 기다리는 동안 쥐는 COM 객체(묻기 · 대화상자 · 저장 창의 deferral, 내려받기)는 주 스레드 전용 대장(`REGISTRY`)에 둔다 — 답은
//! `run_on_main_thread` 로 돌아와 닫는다.
use tauri::AppHandle;

#[cfg(windows)]
pub(crate) use imp::wire;

#[cfg(windows)]
mod imp {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::path::PathBuf;
    use std::sync::Arc;

    use serde_json::json;
    use tauri::{AppHandle, Manager};
    use tauri_plugin_dialog::DialogExt;
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use webview2_com::*;
    use windows::core::{Interface, BOOL, HSTRING, PWSTR};
    use windows::Win32::UI::Input::KeyboardAndMouse::{GetKeyState, VK_CONTROL, VK_LWIN, VK_MENU, VK_RWIN, VK_SHIFT};

    use crate::browser::policy::{
        self, page_key_action, permission_request_action, prompt_host, subframe_verdict, web_user_agent, KeyInput, PageKey, PermissionAction, Verdict,
        OUTSIDE_ONLY,
    };
    use crate::browser::tabs::{Owner, Tabs};
    use crate::native_dialog::{self, MessageBox};
    use crate::unsaved::{DialogKind, DialogSpec};

    const CHILD_KEYS: [PageKey; 9] = [
        PageKey::Close,
        PageKey::Reload,
        PageKey::ReloadHard,
        PageKey::Back,
        PageKey::Forward,
        PageKey::ZoomIn,
        PageKey::ZoomOut,
        PageKey::ZoomReset,
        PageKey::Devtools,
    ];

    #[derive(Default)]
    struct Registry {
        prompts: HashMap<String, (ICoreWebView2PermissionRequestedEventArgs, ICoreWebView2Deferral)>,
        dialogs: HashMap<String, (ICoreWebView2ScriptDialogOpeningEventArgs, ICoreWebView2Deferral)>,
        saves: HashMap<String, (ICoreWebView2DownloadStartingEventArgs, ICoreWebView2Deferral)>,
        downloads: HashMap<String, ICoreWebView2DownloadOperation>,
    }

    thread_local! {
        static REGISTRY: RefCell<Registry> = RefCell::new(Registry::default());
    }

    fn pwstr(read: impl FnOnce(&mut PWSTR) -> windows::core::Result<()>) -> String {
        let mut out = PWSTR::null();
        if read(&mut out).is_ok() {
            take_pwstr(out)
        } else {
            String::new()
        }
    }

    fn flag(read: impl FnOnce(&mut BOOL) -> windows::core::Result<()>) -> bool {
        let mut out = BOOL(0);
        read(&mut out).is_ok() && out.as_bool()
    }

    fn origin_of(url: &str) -> String {
        url::Url::parse(url).map(|u| u.origin().ascii_serialization()).unwrap_or_else(|_| "null".into())
    }

    fn key_down(vk: u16) -> bool {
        // SAFETY: 이 스레드의 키 상태를 읽을 뿐이다.
        unsafe { GetKeyState(i32::from(vk)) < 0 }
    }

    /// 가속기 키 사건 → 셸의 키 표가 보는 입력. 셸이 받지 않는 키는 None.
    pub(crate) fn key_input(args: &ICoreWebView2AcceleratorKeyPressedEventArgs) -> Option<KeyInput> {
        let mut kind = COREWEBVIEW2_KEY_EVENT_KIND::default();
        // SAFETY: 사건 인자의 읽기 전용 속성들이다.
        unsafe {
            args.KeyEventKind(&mut kind).ok()?;
            if kind != COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN && kind != COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN {
                return None;
            }
            let mut vk = 0u32;
            args.VirtualKey(&mut vk).ok()?;
            let mut status = COREWEBVIEW2_PHYSICAL_KEY_STATUS::default();
            let repeat = args.PhysicalKeyStatus(&mut status).is_ok() && status.WasKeyDown.as_bool();
            let shift = key_down(VK_SHIFT.0);
            let key = crate::keys::key_name(vk, shift)?;
            Some(KeyInput { key, control: key_down(VK_CONTROL.0), meta: key_down(VK_LWIN.0) || key_down(VK_RWIN.0), alt: key_down(VK_MENU.0), shift, repeat })
        }
    }

    fn permission_name(kind: COREWEBVIEW2_PERMISSION_KIND) -> &'static str {
        match kind {
            COREWEBVIEW2_PERMISSION_KIND_MICROPHONE | COREWEBVIEW2_PERMISSION_KIND_CAMERA => "media",
            COREWEBVIEW2_PERMISSION_KIND_GEOLOCATION => "geolocation",
            COREWEBVIEW2_PERMISSION_KIND_NOTIFICATIONS => "notifications",
            COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ => "clipboard-read",
            COREWEBVIEW2_PERMISSION_KIND_OTHER_SENSORS => "sensors",
            COREWEBVIEW2_PERMISSION_KIND_MULTIPLE_AUTOMATIC_DOWNLOADS => "automatic-downloads",
            COREWEBVIEW2_PERMISSION_KIND_FILE_READ_WRITE => "fileSystem",
            COREWEBVIEW2_PERMISSION_KIND_LOCAL_FONTS => "local-fonts",
            COREWEBVIEW2_PERMISSION_KIND_MIDI_SYSTEM_EXCLUSIVE_MESSAGES => "midiSysex",
            COREWEBVIEW2_PERMISSION_KIND_WINDOW_MANAGEMENT => "window-management",
            _ => "unknown",
        }
    }

    /// WebView2 의 실패 상태 → Chromium 의 넷 오류 꼴(`{code, name}`) — 화면은 "This site can't be reached" 와 그 코드를 보인다.
    fn net_error(status: COREWEBVIEW2_WEB_ERROR_STATUS) -> (i64, &'static str) {
        match status {
            COREWEBVIEW2_WEB_ERROR_STATUS_HOST_NAME_NOT_RESOLVED => (-105, "ERR_NAME_NOT_RESOLVED"),
            COREWEBVIEW2_WEB_ERROR_STATUS_CANNOT_CONNECT => (-102, "ERR_CONNECTION_REFUSED"),
            COREWEBVIEW2_WEB_ERROR_STATUS_TIMEOUT => (-7, "ERR_TIMED_OUT"),
            COREWEBVIEW2_WEB_ERROR_STATUS_CONNECTION_RESET => (-101, "ERR_CONNECTION_RESET"),
            COREWEBVIEW2_WEB_ERROR_STATUS_CONNECTION_ABORTED => (-103, "ERR_CONNECTION_ABORTED"),
            COREWEBVIEW2_WEB_ERROR_STATUS_DISCONNECTED => (-106, "ERR_INTERNET_DISCONNECTED"),
            COREWEBVIEW2_WEB_ERROR_STATUS_SERVER_UNREACHABLE => (-109, "ERR_ADDRESS_UNREACHABLE"),
            COREWEBVIEW2_WEB_ERROR_STATUS_REDIRECT_FAILED => (-310, "ERR_TOO_MANY_REDIRECTS"),
            COREWEBVIEW2_WEB_ERROR_STATUS_ERROR_HTTP_INVALID_SERVER_RESPONSE => (-320, "ERR_INVALID_RESPONSE"),
            COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_COMMON_NAME_IS_INCORRECT => (-200, "ERR_CERT_COMMON_NAME_INVALID"),
            COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_EXPIRED => (-201, "ERR_CERT_DATE_INVALID"),
            COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_REVOKED => (-206, "ERR_CERT_REVOKED"),
            COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_IS_INVALID | COREWEBVIEW2_WEB_ERROR_STATUS_CLIENT_CERTIFICATE_CONTAINS_ERRORS => {
                (-207, "ERR_CERT_INVALID")
            }
            COREWEBVIEW2_WEB_ERROR_STATUS_VALID_AUTHENTICATION_CREDENTIALS_REQUIRED => (-341, "ERR_INVALID_AUTH_CREDENTIALS"),
            COREWEBVIEW2_WEB_ERROR_STATUS_VALID_PROXY_AUTHENTICATION_REQUIRED => (-127, "ERR_PROXY_AUTH_REQUESTED"),
            _ => (-2, "ERR_FAILED"),
        }
    }

    fn main_hwnd(app: &AppHandle) -> Option<isize> {
        app.get_window(crate::MAIN_WINDOW).and_then(|w| w.hwnd().ok()).map(|h| h.0 as isize)
    }

    fn owner_hwnd(app: &AppHandle, owner: &Owner) -> Option<isize> {
        match owner {
            Owner::Popup { label, .. } => app.get_window(label).and_then(|w| w.hwnd().ok()).map(|h| h.0 as isize),
            Owner::View(_) => main_hwnd(app),
        }
    }

    /// 웹 칸 · 자식 창 하나의 새 컨트롤러에 사건을 모두 건다(주 스레드, 주소를 싣기 전). 하나라도 못 걸면 Err — 부르는 쪽이 닫는다.
    pub(crate) fn wire(tabs: &Arc<Tabs>, owner: &Owner, controller: &ICoreWebView2Controller) -> windows::core::Result<()> {
        let mut token = 0i64;
        // SAFETY: WebView2 의 COM 호출은 모두 이 웹뷰의 주 스레드에서 한다.
        unsafe {
            let core = controller.CoreWebView2()?;
            let settings = core.Settings()?;
            settings.SetAreDefaultScriptDialogsEnabled(false)?;
            settings.SetIsStatusBarEnabled(false)?;
            settings.SetIsZoomControlEnabled(false)?;
            settings.SetAreDevToolsEnabled(tabs.dev())?;
            if let Ok(s3) = settings.cast::<ICoreWebView2Settings3>() {
                s3.SetAreBrowserAcceleratorKeysEnabled(false)?;
            }
            if let Ok(s4) = settings.cast::<ICoreWebView2Settings4>() {
                s4.SetIsPasswordAutosaveEnabled(false)?;
                s4.SetIsGeneralAutofillEnabled(false)?;
            }
            if let Ok(s2) = settings.cast::<ICoreWebView2Settings2>() {
                let ua = pwstr(|p| s2.UserAgent(p));
                let web = web_user_agent(&ua);
                if !ua.is_empty() && web != ua {
                    s2.SetUserAgent(&HSTRING::from(web))?;
                }
            }

            // 주 프레임 이동(링크 · location 바꾸기 · 서버 리다이렉트 한 칸 한 칸 · 셸이 연 주소)의 문
            let (t, nav_owner) = (tabs.clone(), owner.clone());
            core.add_NavigationStarting(
                &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    if !t.allow_top_navigation(&nav_owner, &pwstr(|p| args.Uri(p))) {
                        args.SetCancel(true)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;

            // 페이지가 연 새 창(D189 6) — 판정은 칸 모듈이, 크기를 정한 팝업은 새 컨트롤러를 넘긴다(`host::attach_popup`)
            let (t, open_owner) = (tabs.clone(), owner.clone());
            core.add_NewWindowRequested(
                &NewWindowRequestedEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let uri = pwstr(|p| args.Uri(p));
                    let features = args.WindowFeatures()?;
                    let size = flag(|b| features.HasSize(b)).then(|| {
                        let (mut width, mut height) = (0u32, 0u32);
                        let _ = features.Width(&mut width);
                        let _ = features.Height(&mut height);
                        (f64::from(width), f64::from(height))
                    });
                    args.SetHandled(true)?;
                    if let Some(popup) = t.new_window(&open_owner, &uri, size) {
                        // 자식 창은 이 사건이 끝난 뒤 메시지 고리에서 만든다 — 사건 안에서 만들면 WebView2 가 다시 들어와 멈춘다
                        let deferral = args.GetDeferral()?;
                        let request = crate::browser::host::hold_new_window(args.clone(), deferral);
                        t.open_popup(popup, request);
                    }
                    Ok(())
                })),
                &mut token,
            )?;

            // 하위 프레임 — 앱 · 엔진 출처는 어느 프레임에서도 열지 않는다(D189 1)
            let t = tabs.clone();
            let tab = owner.tab().to_owned();
            core.add_FrameNavigationStarting(
                &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let uri = pwstr(|p| args.Uri(p));
                    let verdict = subframe_verdict(&uri, &t.nabla(), OUTSIDE_ONLY);
                    if verdict != Verdict::Allow {
                        args.SetCancel(true)?;
                        t.note("info", "blocked a frame", &[("tab", json!(tab)), ("reason", json!(verdict.as_str()))]);
                    }
                    Ok(())
                })),
                &mut token,
            )?;

            wire_permissions(tabs, owner, &core)?;
            wire_dialogs(tabs, owner, &core)?;
            wire_downloads(tabs, owner, &core)?;

            let t = tabs.clone();
            let key_owner = owner.clone();
            controller.add_AcceleratorKeyPressed(
                &AcceleratorKeyPressedEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let Some(input) = key_input(&args) else { return Ok(()) };
                    let Some(action) = page_key_action(&input, false, t.dev()) else { return Ok(()) };
                    if key_owner.is_popup() && !CHILD_KEYS.contains(&action) {
                        return Ok(());
                    }
                    args.SetHandled(true)?;
                    let t = t.clone();
                    let key_owner = key_owner.clone();
                    tauri::async_runtime::spawn(async move { t.on_key(&key_owner, action) });
                    Ok(())
                })),
                &mut token,
            )?;

            if let Ok(core18) = core.cast::<ICoreWebView2_18>() {
                let t = tabs.clone();
                let tab = owner.tab().to_owned();
                core18.add_LaunchingExternalUriScheme(
                    &LaunchingExternalUriSchemeEventHandler::create(Box::new(move |_, args| {
                        if let Some(args) = args {
                            args.SetCancel(true)?;
                            t.set_notice(&tab, json!({ "kind": "external" }));
                        }
                        Ok(())
                    })),
                    &mut token,
                )?;
            }
            if let Ok(core11) = core.cast::<ICoreWebView2_11>() {
                core11.add_ContextMenuRequested(&ContextMenuRequestedEventHandler::create(Box::new(|_, args| keep_edit_items(args))), &mut token)?;
            }

            match owner {
                Owner::View(id) => wire_view(tabs, id, controller, &core)?,
                Owner::Popup { label, .. } => wire_popup(tabs, label, &core)?,
            }
        }
        Ok(())
    }

    /// 우클릭 — 편집 항목(잘라내기 · 복사 · 붙여넣기 · 모두 선택)만 남긴다. 남은 것이 없으면 메뉴를 띄우지 않는다.
    pub(crate) fn keep_edit_items(args: Option<ICoreWebView2ContextMenuRequestedEventArgs>) -> windows::core::Result<()> {
        let Some(args) = args else { return Ok(()) };
        const KEEP: [&str; 4] = ["cut", "copy", "paste", "selectAll"];
        // SAFETY: 사건 인자의 메뉴 모음을 이 사건 안에서만 고친다.
        unsafe {
            let items = args.MenuItems()?;
            let mut count = 0u32;
            items.Count(&mut count)?;
            for i in (0..count).rev() {
                let item = items.GetValueAtIndex(i)?;
                let name = pwstr(|p| item.Name(p));
                if !KEEP.contains(&name.as_str()) {
                    items.RemoveValueAtIndex(i)?;
                }
            }
            items.Count(&mut count)?;
            if count == 0 {
                args.SetHandled(true)?;
            }
        }
        Ok(())
    }

    unsafe fn wire_view(tabs: &Arc<Tabs>, id: &str, controller: &ICoreWebView2Controller, core: &ICoreWebView2) -> windows::core::Result<()> {
        let mut token = 0i64;
        // SAFETY: 부르는 쪽(wire_inner)과 같은 주 스레드의 COM 호출이다.
        unsafe {
            let (t, tab) = (tabs.clone(), id.to_owned());
            controller.add_GotFocus(
                &FocusChangedEventHandler::create(Box::new(move |_, _| {
                    t.focus_changed(&tab, true);
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, tab) = (tabs.clone(), id.to_owned());
            controller.add_LostFocus(
                &FocusChangedEventHandler::create(Box::new(move |_, _| {
                    t.focus_changed(&tab, false);
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, tab) = (tabs.clone(), id.to_owned());
            core.add_DocumentTitleChanged(
                &DocumentTitleChangedEventHandler::create(Box::new(move |sender, _| {
                    if let Some(core) = sender {
                        t.title_changed(&tab, &pwstr(|p| core.DocumentTitle(p)));
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, tab) = (tabs.clone(), id.to_owned());
            core.add_HistoryChanged(
                &HistoryChangedEventHandler::create(Box::new(move |sender, _| {
                    let Some(core) = sender else { return Ok(()) };
                    t.history_changed(&tab, flag(|b| core.CanGoBack(b)), flag(|b| core.CanGoForward(b)));
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, tab) = (tabs.clone(), id.to_owned());
            core.add_ContentLoading(
                &ContentLoadingEventHandler::create(Box::new(move |sender, args| {
                    let (Some(core), Some(args)) = (sender, args) else { return Ok(()) };
                    if flag(|b| args.IsErrorPage(b)) {
                        return Ok(());
                    }
                    t.did_navigate(&tab, &pwstr(|p| core.Source(p)));
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, tab) = (tabs.clone(), id.to_owned());
            core.add_SourceChanged(
                &SourceChangedEventHandler::create(Box::new(move |sender, args| {
                    let (Some(core), Some(args)) = (sender, args) else { return Ok(()) };
                    if !flag(|b| args.IsNewDocument(b)) {
                        t.did_navigate_in_page(&tab, &pwstr(|p| core.Source(p)));
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, tab) = (tabs.clone(), id.to_owned());
            core.add_NavigationCompleted(
                &NavigationCompletedEventHandler::create(Box::new(move |sender, args| {
                    let (Some(core), Some(args)) = (sender, args) else { return Ok(()) };
                    let mut status = COREWEBVIEW2_WEB_ERROR_STATUS::default();
                    let _ = args.WebErrorStatus(&mut status);
                    if flag(|b| args.IsSuccess(b)) || status == COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED {
                        t.did_stop_loading(&tab, &pwstr(|p| core.Source(p)), &pwstr(|p| core.DocumentTitle(p)));
                    } else {
                        let (code, name) = net_error(status);
                        t.did_fail_load(&tab, code, name);
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, tab) = (tabs.clone(), id.to_owned());
            core.add_ProcessFailed(
                &ProcessFailedEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND::default();
                    args.ProcessFailedKind(&mut kind)?;
                    let code = match kind {
                        COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED => "crashed",
                        COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_UNRESPONSIVE => "unresponsive",
                        COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED => {
                            // 그 환경의 웹뷰는 모두 죽었다 — 다음 웹 칸은 환경부터 새로 만든다
                            crate::browser::host::forget_environment(t.app());
                            "browser-exited"
                        }
                        _ => return Ok(()),
                    };
                    t.crashed(&tab, code);
                    Ok(())
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    /// 자식 창 — 주소 칸이 없으니 제목에 페이지의 글 대신 출처의 호스트를 보인다(D214 — 로그인 창을 흉내 내는 페이지가 제목으로 속이지 못하게).
    unsafe fn wire_popup(tabs: &Arc<Tabs>, label: &str, core: &ICoreWebView2) -> windows::core::Result<()> {
        let mut token = 0i64;
        let app = tabs.app().clone();
        let closing = (app.clone(), label.to_owned());
        let label = label.to_owned();
        let show_host = move |core: &ICoreWebView2| {
            let host = prompt_host(&pwstr(|p| core.Source(p))).unwrap_or_default();
            if let Some(window) = app.get_window(&label) {
                let _ = window.set_title(&host);
            }
        };
        let on_title = show_host.clone();
        // SAFETY: 부르는 쪽과 같은 주 스레드의 COM 호출이다.
        unsafe {
            // 페이지의 window.close() — 로그인을 마친 팝업이 스스로 닫는다
            core.add_WindowCloseRequested(
                &WindowCloseRequestedEventHandler::create(Box::new(move |_, _| {
                    if let Some(window) = closing.0.get_window(&closing.1) {
                        let _ = window.close();
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            core.add_SourceChanged(
                &SourceChangedEventHandler::create(Box::new(move |sender, _| {
                    if let Some(core) = sender {
                        show_host(&core);
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            core.add_DocumentTitleChanged(
                &DocumentTitleChangedEventHandler::create(Box::new(move |sender, _| {
                    if let Some(core) = sender {
                        on_title(&core);
                    }
                    Ok(())
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    unsafe fn wire_permissions(tabs: &Arc<Tabs>, owner: &Owner, core: &ICoreWebView2) -> windows::core::Result<()> {
        let mut token = 0i64;
        let t = tabs.clone();
        let owner = owner.clone();
        // SAFETY: 주 스레드의 COM 호출 — 묻는 동안 deferral 과 인자는 대장에 둔다.
        unsafe {
            core.add_PermissionRequested(
                &PermissionRequestedEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut kind = COREWEBVIEW2_PERMISSION_KIND::default();
                    args.PermissionKind(&mut kind)?;
                    // 사람이 고른 허락은 그 요청 한 번뿐이다(Q5 (a)) — 프로필에 남기지 않는다
                    if let Ok(args3) = args.cast::<ICoreWebView2PermissionRequestedEventArgs3>() {
                        let _ = args3.SetSavesInProfile(false);
                    }
                    let name = permission_name(kind);
                    let action = permission_request_action(name, t.is_active(&owner), owner.is_popup());
                    let tab = owner.tab().to_owned();
                    if action == PermissionAction::Ask {
                        let device = if kind == COREWEBVIEW2_PERMISSION_KIND_CAMERA { "camera" } else { "microphone" };
                        let host = prompt_host(&pwstr(|p| args.Uri(p)));
                        if let Some(id) = t.open_prompt(&tab, host, vec![device]) {
                            let deferral = args.GetDeferral()?;
                            REGISTRY.with(|r| r.borrow_mut().prompts.insert(id, (args.clone(), deferral)));
                            return Ok(());
                        }
                    }
                    if action == PermissionAction::Allow {
                        args.SetState(COREWEBVIEW2_PERMISSION_STATE_ALLOW)?;
                        return Ok(());
                    }
                    args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY)?;
                    t.note("info", "permission refused", &[("tab", json!(tab)), ("kind", json!(name))]);
                    if name == "media" {
                        let device = if kind == COREWEBVIEW2_PERMISSION_KIND_CAMERA { "camera" } else { "microphone" };
                        t.set_notice(&tab, json!({ "kind": "media", "devices": [device] }));
                    }
                    Ok(())
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    unsafe fn wire_dialogs(tabs: &Arc<Tabs>, owner: &Owner, core: &ICoreWebView2) -> windows::core::Result<()> {
        let mut token = 0i64;
        let t = tabs.clone();
        let owner = owner.clone();
        // SAFETY: 주 스레드의 COM 호출 — 사람의 답을 기다리는 동안 deferral 과 인자는 대장에 둔다.
        unsafe {
            core.add_ScriptDialogOpening(
                &ScriptDialogOpeningEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut kind = COREWEBVIEW2_SCRIPT_DIALOG_KIND::default();
                    args.Kind(&mut kind)?;
                    let origin = origin_of(&pwstr(|p| args.Uri(p)));
                    let tab = owner.tab().to_owned();
                    let kind_name = match kind {
                        COREWEBVIEW2_SCRIPT_DIALOG_KIND_ALERT => "alert",
                        COREWEBVIEW2_SCRIPT_DIALOG_KIND_CONFIRM => "confirm",
                        COREWEBVIEW2_SCRIPT_DIALOG_KIND_PROMPT => "prompt",
                        COREWEBVIEW2_SCRIPT_DIALOG_KIND_BEFOREUNLOAD => return confirm_leave(&t, &owner, &args),
                        _ => return Ok(()),
                    };
                    t.note("info", "page dialog", &[("tab", json!(tab)), ("kind", json!(kind_name))]);
                    let message = pwstr(|p| args.Message(p));
                    if let Owner::Popup { .. } = owner {
                        if kind_name == "prompt" {
                            return Ok(());
                        }
                        let Some(blockable) = t.popup_dialog_gate(&tab, &origin) else { return Ok(()) };
                        let deferral = args.GetDeferral()?;
                        let host = prompt_host(&origin).unwrap_or_else(|| "This page".into());
                        let buttons = if kind_name == "confirm" { vec!["OK".to_owned(), "Cancel".to_owned()] } else { vec!["OK".to_owned()] };
                        let cancel_id = buttons.len() - 1;
                        let spec = DialogSpec {
                            kind: DialogKind::Question,
                            message: policy::dialog_text(&message, policy::MAX_DIALOG_TEXT),
                            detail: String::new(),
                            buttons,
                            default_id: 0,
                            cancel_id,
                        };
                        let checkbox = blockable.then(|| "Don't let this site show more dialogs".to_owned());
                        let parent = owner_hwnd(t.app(), &owner);
                        let (t2, args2) = (t.clone(), args.clone());
                        let app = t.app().clone();
                        let id = crate::backend::random_token("bg");
                        REGISTRY.with(|r| r.borrow_mut().dialogs.insert(id.clone(), (args2, deferral)));
                        tauri::async_runtime::spawn(async move {
                            let answer = native_dialog::show(parent, MessageBox { title: host, spec, checkbox }).await;
                            if answer.checked {
                                t2.block_origin(&tab, &origin);
                            }
                            super::complete_dialog(&app, &id, answer.button == 0, None);
                        });
                        return Ok(());
                    }
                    let default_text = pwstr(|p| args.DefaultText(p));
                    if let Some(id) = t.open_dialog(&tab, kind_name, &origin, &message, &default_text) {
                        let deferral = args.GetDeferral()?;
                        REGISTRY.with(|r| r.borrow_mut().dialogs.insert(id, (args.clone(), deferral)));
                    }
                    Ok(())
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    /// 페이지의 beforeunload 가 떠남을 막았다 — 셸이 묻는다(브라우저의 "Leave site?" 자리). 끝내는 중이면 묻지 않고 떠난다.
    fn confirm_leave(tabs: &Arc<Tabs>, owner: &Owner, args: &ICoreWebView2ScriptDialogOpeningEventArgs) -> windows::core::Result<()> {
        // SAFETY: 주 스레드에서 받은 사건 인자다.
        unsafe {
            if tabs.is_quitting() {
                return args.Accept();
            }
            let deferral = args.GetDeferral()?;
            let parent = owner_hwnd(tabs.app(), owner);
            let id = crate::backend::random_token("bg");
            REGISTRY.with(|r| r.borrow_mut().dialogs.insert(id.clone(), (args.clone(), deferral)));
            let app = tabs.app().clone();
            let spec = DialogSpec {
                kind: DialogKind::Question,
                message: "Leave this page?".into(),
                detail: "Changes you made may not be saved.".into(),
                buttons: vec!["Leave".into(), "Stay".into()],
                default_id: 1,
                cancel_id: 1,
            };
            tauri::async_runtime::spawn(async move {
                let answer = native_dialog::show(parent, MessageBox { title: "Nabla".into(), spec, checkbox: None }).await;
                super::complete_dialog(&app, &id, answer.button == 0, None);
            });
        }
        Ok(())
    }

    unsafe fn wire_downloads(tabs: &Arc<Tabs>, owner: &Owner, core: &ICoreWebView2) -> windows::core::Result<()> {
        let Ok(core4) = core.cast::<ICoreWebView2_4>() else { return Ok(()) };
        let mut token = 0i64;
        let t = tabs.clone();
        let owner = owner.clone();
        // SAFETY: 주 스레드의 COM 호출 — 저장 창이 떠 있는 동안 deferral 과 인자는 대장에 둔다.
        unsafe {
            core4.add_DownloadStarting(
                &DownloadStartingEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    if !t.download_allowed(&owner) {
                        args.SetCancel(true)?;
                        return Ok(());
                    }
                    let operation = args.DownloadOperation()?;
                    let suggested = PathBuf::from(pwstr(|p| args.ResultFilePath(p)));
                    let mut total = 0i64;
                    let _ = operation.TotalBytesToReceive(&mut total);
                    let name = suggested.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
                    let id = t.add_download(owner.tab(), &name, u64::try_from(total).unwrap_or(0));
                    args.SetHandled(true)?;
                    let deferral = args.GetDeferral()?;
                    REGISTRY.with(|r| {
                        let mut r = r.borrow_mut();
                        r.saves.insert(id.clone(), (args.clone(), deferral));
                        r.downloads.insert(id.clone(), operation.clone());
                    });
                    watch_download(&t, &id, &operation)?;
                    let app = t.app().clone();
                    let (t2, id2) = (t.clone(), id.clone());
                    let mut dialog = app.dialog().file().set_file_name(policy::download_name(&name));
                    if let Some(dir) = suggested.parent().filter(|d| d.is_dir()) {
                        dialog = dialog.set_directory(dir);
                    }
                    if let Some(main) = app.get_window(crate::MAIN_WINDOW) {
                        dialog = dialog.set_parent(&main);
                    }
                    let app2 = app.clone();
                    dialog.save_file(move |picked| {
                        let path = picked.and_then(|p| p.into_path().ok());
                        let _ = app2.run_on_main_thread(move || finish_save(&t2, &id2, path));
                    });
                    Ok(())
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    fn finish_save(tabs: &Arc<Tabs>, id: &str, path: Option<PathBuf>) {
        let Some((args, deferral)) = REGISTRY.with(|r| r.borrow_mut().saves.remove(id)) else { return };
        // SAFETY: 주 스레드에서 대장의 객체를 닫는다.
        unsafe {
            match &path {
                Some(path) => {
                    let _ = args.SetResultFilePath(&HSTRING::from(path.as_os_str()));
                }
                None => {
                    let _ = args.SetCancel(true);
                    REGISTRY.with(|r| r.borrow_mut().downloads.remove(id));
                }
            }
            let _ = deferral.Complete();
        }
        tabs.download_chosen(id, path);
    }

    unsafe fn watch_download(tabs: &Arc<Tabs>, id: &str, operation: &ICoreWebView2DownloadOperation) -> windows::core::Result<()> {
        let mut token = 0i64;
        // SAFETY: 주 스레드의 COM 호출이다.
        unsafe {
            let (t, row) = (tabs.clone(), id.to_owned());
            operation.add_BytesReceivedChanged(
                &BytesReceivedChangedEventHandler::create(Box::new(move |sender, _| {
                    let Some(op) = sender else { return Ok(()) };
                    let (mut received, mut total) = (0i64, 0i64);
                    let _ = op.BytesReceived(&mut received);
                    let _ = op.TotalBytesToReceive(&mut total);
                    t.download_progress(&row, u64::try_from(received).unwrap_or(0), u64::try_from(total).unwrap_or(0));
                    Ok(())
                })),
                &mut token,
            )?;
            let (t, row) = (tabs.clone(), id.to_owned());
            operation.add_StateChanged(
                &StateChangedEventHandler::create(Box::new(move |sender, _| {
                    let Some(op) = sender else { return Ok(()) };
                    let mut state = COREWEBVIEW2_DOWNLOAD_STATE::default();
                    op.State(&mut state)?;
                    let done = match state {
                        COREWEBVIEW2_DOWNLOAD_STATE_COMPLETED => "completed",
                        COREWEBVIEW2_DOWNLOAD_STATE_INTERRUPTED => {
                            let mut reason = COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON::default();
                            let _ = op.InterruptReason(&mut reason);
                            if reason == COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON_USER_CANCELED {
                                "cancelled"
                            } else {
                                "failed"
                            }
                        }
                        _ => return Ok(()),
                    };
                    REGISTRY.with(|r| r.borrow_mut().downloads.remove(&row));
                    t.download_done(&row, done);
                    Ok(())
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    pub(super) fn complete_prompt_now(id: &str, allow: bool) {
        let Some((args, deferral)) = REGISTRY.with(|r| r.borrow_mut().prompts.remove(id)) else { return };
        // SAFETY: 주 스레드에서 대장의 객체를 닫는다.
        unsafe {
            let _ = args.SetState(if allow { COREWEBVIEW2_PERMISSION_STATE_ALLOW } else { COREWEBVIEW2_PERMISSION_STATE_DENY });
            let _ = deferral.Complete();
        }
    }

    /// 사람의 답을 기다리는 페이지 대화상자를 대장에 둔다 — 답은 `complete_dialog` 가 같은 id 로 닫는다.
    pub(crate) fn hold_dialog(args: ICoreWebView2ScriptDialogOpeningEventArgs, deferral: ICoreWebView2Deferral) -> String {
        let id = crate::backend::random_token("bg");
        REGISTRY.with(|r| r.borrow_mut().dialogs.insert(id.clone(), (args, deferral)));
        id
    }

    pub(super) fn complete_dialog_now(id: &str, accepted: bool, text: Option<String>) {
        let Some((args, deferral)) = REGISTRY.with(|r| r.borrow_mut().dialogs.remove(id)) else { return };
        // SAFETY: 주 스레드에서 대장의 객체를 닫는다.
        unsafe {
            if accepted {
                if let Some(text) = text {
                    let _ = args.SetResultText(&HSTRING::from(text));
                }
                let _ = args.Accept();
            }
            let _ = deferral.Complete();
        }
    }

    pub(super) fn cancel_download_now(id: &str) {
        if let Some(op) = REGISTRY.with(|r| r.borrow().downloads.get(id).cloned()) {
            // SAFETY: 주 스레드의 COM 호출이다.
            unsafe {
                let _ = op.Cancel();
            }
        }
    }
}

fn on_main(app: &AppHandle, job: impl FnOnce() + Send + 'static) {
    let _ = app.run_on_main_thread(job);
}

pub fn complete_prompt(app: &AppHandle, id: &str, allow: bool) {
    let id = id.to_owned();
    #[cfg(windows)]
    on_main(app, move || imp::complete_prompt_now(&id, allow));
    #[cfg(not(windows))]
    on_main(app, move || drop((id, allow)));
}

pub fn complete_dialog(app: &AppHandle, id: &str, accepted: bool, text: Option<String>) {
    let id = id.to_owned();
    #[cfg(windows)]
    on_main(app, move || imp::complete_dialog_now(&id, accepted, text));
    #[cfg(not(windows))]
    on_main(app, move || drop((id, accepted, text)));
}

pub fn cancel_download(app: &AppHandle, id: &str) {
    let id = id.to_owned();
    #[cfg(windows)]
    on_main(app, move || imp::cancel_download_now(&id));
    #[cfg(not(windows))]
    on_main(app, move || drop(id));
}

#[cfg(windows)]
pub(crate) use imp::{hold_dialog, keep_edit_items, key_input};
