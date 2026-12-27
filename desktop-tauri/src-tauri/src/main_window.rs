//! 앱 창 — 운영체제의 제목 줄을 단 창 하나와 그 안의 주 웹뷰(`main`) 하나. 주 웹뷰에만 브리지(`preload_bridge.js`)를 주 프레임 전용으로 싣고,
//! 이동 문(`navigation.rs` — 주 프레임은 앱 문서와 셸의 상태 줄에 머문다)과 권한(`permissions.rs`)을 건다.
//! 새로고침(Ctrl+R) · 닫기(Ctrl+W) · DevTools 가속기는 없다(그 키는 터미널 TUI 에 먼저 닿아야 한다) — 셸이 받는 키는 확대 · 축소 · 전체 화면과
//! 개발 실행의 F12 뿐이다(`keys.rs`). 웹 칸의 뷰는 이 창의 자식 웹뷰로 그 위에 놓인다(`browser/tabs.rs`).
use std::sync::atomic::Ordering;
use std::sync::Arc;

use serde_json::{json, Value};
use tauri::webview::{NewWindowResponse, PageLoadEvent, WebviewBuilder};
use tauri::window::WindowBuilder;
use tauri::{LogicalPosition, Webview, WebviewUrl, WindowEvent};

use crate::navigation::{main_frame_action, MainAction};
use crate::shell::{status_page, Shell};
use crate::unsaved::Reason;

const BRIDGE: &str = include_str!("preload_bridge.js");

fn platform() -> &'static str {
    if cfg!(windows) {
        "win32"
    } else if cfg!(target_os = "macos") {
        "darwin"
    } else {
        "linux"
    }
}

/// 브리지 글 — 판 정보(앱 · 엔진의 판, 플랫폼)와 이번 실행의 브리지 열쇠를 구워 넣는다. 백엔드의 판은 문서가 뜬 뒤 `desktop:info` 로 묻는다.
pub fn bridge_script(version: &str, engine_version: Option<&str>, key: &str) -> String {
    let info = json!({ "version": version, "engineVersion": engine_version, "platform": platform() });
    BRIDGE.replace("__NABLA_INFO__", &info.to_string()).replace("__NABLA_KEY__", &Value::String(key.to_owned()).to_string())
}

pub fn create(shell: &Arc<Shell>) -> tauri::Result<()> {
    let app = shell.app.clone();
    // 첫 화면은 흰 바탕의 마크다 - 창 · 웹뷰 · 제목 줄도 라이트로 열고, 앱 문서가 뜨면 고른 테마를 `window:theme` 로 보낸다
    let first = status_page("");
    shell.set_initial_status(&first);
    let window = WindowBuilder::new(&app, crate::MAIN_WINDOW)
        .title(&shell.id.product_name)
        .inner_size(1440.0, 900.0)
        .min_inner_size(960.0, 600.0)
        .background_color(crate::window_theme::LIGHT_BG)
        .build()?;
    #[cfg(windows)]
    if let Ok(hwnd) = window.hwnd() {
        crate::window_theme::set_dark_title_bar(hwnd.0 as isize, false);
    }
    let nav = shell.clone();
    let open = shell.clone();
    let load = shell.clone();
    let version = app.package_info().version.to_string();
    let engine_version = crate::engine::layer_version(shell.code.engine.as_deref());
    // 첫 주소는 빈 문서다 — Tauri 는 data: 주소로 웹뷰를 만들지 않는다. 만든 뒤 상태 줄(data:)로 옮긴다(WebView2 의 이동은 data: 를 받는다).
    let builder = WebviewBuilder::new(crate::MAIN_WEBVIEW, WebviewUrl::External("about:blank".parse().expect("about:blank parses")))
        .initialization_script(bridge_script(&version, engine_version.as_deref(), &shell.bridge_key))
        .on_navigation(move |url| {
            let action = main_frame_action(url.as_str(), nav.origins.app().as_deref(), nav.status_page().as_deref());
            if action == MainAction::Allow {
                return true;
            }
            nav.open_in_tab(url.as_str());
            false
        })
        .on_new_window(move |url, _features| {
            open.open_in_tab(url.as_str());
            NewWindowResponse::Deny
        })
        .on_page_load(move |_webview, payload| match payload.event() {
            PageLoadEvent::Started => load.main_document_changed(),
            PageLoadEvent::Finished => load.main_document_loaded(payload.url().as_str()),
        })
        .data_directory(shell.paths.shell_webview.clone())
        .disable_drag_drop_handler()
        .zoom_hotkeys_enabled(false)
        .devtools(!shell.id.packaged())
        .background_color(crate::window_theme::LIGHT_BG)
        .auto_resize();
    let size = window.inner_size()?.to_logical::<f64>(window.scale_factor()?);
    let webview = window.add_child(builder, LogicalPosition::new(0.0, 0.0), size)?;
    if let Ok(url) = first.parse() {
        let _ = webview.navigate(url);
    }
    let _ = webview.set_focus();
    shell.log.info("window shown", &json!({ "ms": crate::startup_ms() }));
    #[cfg(windows)]
    {
        let hooks = shell.clone();
        let _ = webview.with_webview(move |pw| imp::wire(hooks, pw));
    }
    let events = shell.clone();
    window.on_window_event(move |event| match event {
        WindowEvent::CloseRequested { api, .. } => {
            if !events.quit_confirmed() {
                api.prevent_close();
                events.request_quit(Reason::Close);
            }
        }
        WindowEvent::Focused(focused) => {
            events.window_focused.store(*focused, Ordering::SeqCst);
            if *focused {
                events.updater.on_focus();
            }
        }
        WindowEvent::Destroyed => events.keep_awake_reset(),
        // 웹 칸의 자리는 물리 픽셀이다 — 배율이 바뀌면 다시 놓고, 창이 움직이면 드롭다운 · IME 창이 따라오게 알린다
        WindowEvent::ScaleFactorChanged { .. } => events.tabs.layout(),
        WindowEvent::Moved(_) => events.tabs.parent_moved(),
        _ => {}
    });
    Ok(())
}

/// 판이 바뀐 첫 실행의 HTTP 캐시 비우기 — 끝날 때까지 기다린다.
pub async fn clear_http_cache(webview: &Webview) -> bool {
    #[cfg(windows)]
    {
        let (tx, rx) = tokio::sync::oneshot::channel();
        if webview.with_webview(move |pw| imp::clear_cache(pw, tx)).is_err() {
            return false;
        }
        matches!(tokio::time::timeout(std::time::Duration::from_secs(10), rx).await, Ok(Ok(true)))
    }
    #[cfg(not(windows))]
    {
        webview.clear_all_browsing_data().is_ok()
    }
}

#[cfg(windows)]
mod imp {
    use std::sync::atomic::Ordering;
    use std::sync::Arc;

    use serde_json::json;
    use tauri::webview::PlatformWebview;
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use webview2_com::*;
    use windows::core::{Interface, HSTRING, PWSTR};

    use crate::keys::{key_action, next_zoom, zoom_factor, zoom_level, AppKey};
    use crate::permissions::permitted;
    use crate::shell::Shell;

    fn pwstr(read: impl FnOnce(&mut PWSTR) -> windows::core::Result<()>) -> String {
        let mut out = PWSTR::null();
        if read(&mut out).is_ok() {
            take_pwstr(out)
        } else {
            String::new()
        }
    }

    fn permission_name(kind: COREWEBVIEW2_PERMISSION_KIND) -> &'static str {
        match kind {
            COREWEBVIEW2_PERMISSION_KIND_NOTIFICATIONS => "notifications",
            COREWEBVIEW2_PERMISSION_KIND_MICROPHONE | COREWEBVIEW2_PERMISSION_KIND_CAMERA => "media",
            COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ => "clipboard-read",
            COREWEBVIEW2_PERMISSION_KIND_GEOLOCATION => "geolocation",
            _ => "unknown",
        }
    }

    pub(super) fn wire(shell: Arc<Shell>, pw: PlatformWebview) {
        if let Err(err) = wire_inner(&shell, &pw) {
            shell.log.warn("main webview events not wired", &json!({ "code": err.code().0 }));
        }
    }

    fn wire_inner(shell: &Arc<Shell>, pw: &PlatformWebview) -> windows::core::Result<()> {
        let controller = pw.controller();
        let mut token = 0i64;
        let dev = !shell.id.packaged();
        // SAFETY: WebView2 의 COM 호출은 모두 이 웹뷰의 주 스레드에서 한다.
        unsafe {
            let core = controller.CoreWebView2()?;
            let settings = core.Settings()?;
            settings.SetIsStatusBarEnabled(false)?;
            // 페이지 대화상자는 셸이 띄운다 — beforeunload 를 셸의 저장하지 않은 작업 물음(D492)으로 받으려면 WebView2 의 기본 창을 꺼야 한다
            settings.SetAreDefaultScriptDialogsEnabled(false)?;
            if let Ok(s3) = settings.cast::<ICoreWebView2Settings3>() {
                s3.SetAreBrowserAcceleratorKeysEnabled(false)?;
            }
            if let Ok(s4) = settings.cast::<ICoreWebView2Settings4>() {
                s4.SetIsPasswordAutosaveEnabled(false)?;
                s4.SetIsGeneralAutofillEnabled(false)?;
            }

            let s = shell.clone();
            core.add_ScriptDialogOpening(
                &ScriptDialogOpeningEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut kind = COREWEBVIEW2_SCRIPT_DIALOG_KIND::default();
                    args.Kind(&mut kind)?;
                    match kind {
                        COREWEBVIEW2_SCRIPT_DIALOG_KIND_BEFOREUNLOAD => {
                            // 받아들이지 않고 돌아가면 막음이 선다(머문다)
                            if s.on_prevent_unload() {
                                args.Accept()?;
                            }
                            Ok(())
                        }
                        COREWEBVIEW2_SCRIPT_DIALOG_KIND_ALERT => page_dialog(&s, &args, false),
                        COREWEBVIEW2_SCRIPT_DIALOG_KIND_CONFIRM => page_dialog(&s, &args, true),
                        // prompt 는 앱도 엔진도 쓰지 않는다 — 띄우지 않고 null 로 돌려준다
                        _ => Ok(()),
                    }
                })),
                &mut token,
            )?;

            // 셸이 받는 키 — 확대 · 축소 · 전체 화면, 개발 실행의 F12. 나머지는 페이지로 간다.
            let s = shell.clone();
            controller.add_AcceleratorKeyPressed(
                &AcceleratorKeyPressedEventHandler::create(Box::new(move |sender, args| {
                    let (Some(controller), Some(args)) = (sender, args) else { return Ok(()) };
                    let Some(input) = crate::browser::webview2::key_input(&args) else { return Ok(()) };
                    let Some(action) = key_action(&input, false, dev) else { return Ok(()) };
                    args.SetHandled(true)?;
                    match action {
                        AppKey::Fullscreen => crate::ipc::toggle_fullscreen(&s.app),
                        AppKey::Devtools => {
                            if let Ok(core) = controller.CoreWebView2() {
                                let _ = core.OpenDevToolsWindow();
                            }
                        }
                        zoom => {
                            let mut factor = 1.0f64;
                            let _ = controller.ZoomFactor(&mut factor);
                            let _ = controller.SetZoomFactor(zoom_factor(next_zoom(zoom_level(factor), zoom)));
                        }
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            let s = shell.clone();
            controller.add_ZoomFactorChanged(
                &ZoomFactorChangedEventHandler::create(Box::new(move |sender, _| {
                    if let Some(controller) = sender {
                        let mut factor = 1.0f64;
                        if controller.ZoomFactor(&mut factor).is_ok() {
                            s.app_zoom.store(factor.to_bits(), Ordering::SeqCst);
                        }
                    }
                    Ok(())
                })),
                &mut token,
            )?;

            // 창의 권한(S18) — 앱 문서의 알림만. 그 밖은 모두 거절하고, 사람이 정한 것처럼 프로필에 남기지 않는다.
            let s = shell.clone();
            core.add_PermissionRequested(
                &PermissionRequestedEventHandler::create(Box::new(move |_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut kind = COREWEBVIEW2_PERMISSION_KIND::default();
                    args.PermissionKind(&mut kind)?;
                    let uri = pwstr(|p| args.Uri(p));
                    let allow = permitted(permission_name(kind), &uri, s.origins.app().as_deref());
                    if let Ok(args3) = args.cast::<ICoreWebView2PermissionRequestedEventArgs3>() {
                        let _ = args3.SetSavesInProfile(false);
                    }
                    args.SetState(if allow { COREWEBVIEW2_PERMISSION_STATE_ALLOW } else { COREWEBVIEW2_PERMISSION_STATE_DENY })?;
                    Ok(())
                })),
                &mut token,
            )?;

            // 앱 문서가 무너졌다 — 웹 칸의 뷰를 숨기고 절전 방지를 놓는다
            let s = shell.clone();
            core.add_ProcessFailed(
                &ProcessFailedEventHandler::create(Box::new(move |_, _| {
                    s.tabs.hide_all();
                    s.keep_awake_reset();
                    Ok(())
                })),
                &mut token,
            )?;

            if let Ok(core11) = core.cast::<ICoreWebView2_11>() {
                core11.add_ContextMenuRequested(
                    &ContextMenuRequestedEventHandler::create(Box::new(|_, args| crate::browser::webview2::keep_edit_items(args))),
                    &mut token,
                )?;
            }
        }
        Ok(())
    }

    /// 앱 창의 alert · confirm(채팅 엔진의 설정 화면이 confirm 을 쓴다) — 창을 주인으로 한 네이티브 창으로 묻고, 답은 주 스레드에서 닫는다.
    fn page_dialog(shell: &Arc<Shell>, args: &ICoreWebView2ScriptDialogOpeningEventArgs, confirm: bool) -> windows::core::Result<()> {
        use crate::browser::policy::{dialog_text, MAX_DIALOG_TEXT};
        use crate::native_dialog::{self, MessageBox};
        use crate::unsaved::{DialogKind, DialogSpec};
        use tauri::Manager;
        // SAFETY: 주 스레드에서 받은 사건 인자다.
        let (message, deferral) = unsafe { (pwstr(|p| args.Message(p)), args.GetDeferral()?) };
        let id = crate::browser::webview2::hold_dialog(args.clone(), deferral);
        let buttons: Vec<String> = if confirm { vec!["OK".into(), "Cancel".into()] } else { vec!["OK".into()] };
        let spec = DialogSpec {
            kind: if confirm { DialogKind::Question } else { DialogKind::Info },
            message: dialog_text(&message, MAX_DIALOG_TEXT),
            detail: String::new(),
            cancel_id: buttons.len() - 1,
            buttons,
            default_id: 0,
        };
        let owner = shell.app.get_window(crate::MAIN_WINDOW).and_then(|w| w.hwnd().ok()).map(|h| h.0 as isize);
        let (app, title) = (shell.app.clone(), shell.id.product_name.clone());
        tauri::async_runtime::spawn(async move {
            let answer = native_dialog::show(owner, MessageBox { title, spec, checkbox: None }).await;
            crate::browser::webview2::complete_dialog(&app, &id, answer.button == 0, None);
        });
        Ok(())
    }

    pub(super) fn clear_cache(pw: PlatformWebview, tx: tokio::sync::oneshot::Sender<bool>) {
        let tx = std::sync::Mutex::new(Some(tx));
        // SAFETY: 주 스레드의 COM 호출 — 끝을 알리는 손잡이에 결과를 보낸다.
        unsafe {
            let Ok(core) = pw.controller().CoreWebView2() else { return };
            let handler = CallDevToolsProtocolMethodCompletedHandler::create(Box::new(move |hr, _| {
                if let Some(tx) = tx.lock().ok().and_then(|mut t| t.take()) {
                    let _ = tx.send(hr.is_ok());
                }
                Ok(())
            }));
            let _ = core.CallDevToolsProtocolMethod(&HSTRING::from("Network.clearBrowserCache"), &HSTRING::from("{}"), &handler);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_bridge_carries_the_baked_versions_and_no_placeholder() {
        let script = bridge_script("0.4.2", Some("0.1.10-nabla.fd9806e5"), "k-1");
        assert!(!script.contains("__NABLA_INFO__") && !script.contains("__NABLA_KEY__"));
        assert!(script.contains(r#""version":"0.4.2""#));
        assert!(script.contains(r#""engineVersion":"0.1.10-nabla.fd9806e5""#));
        assert!(script.contains("location.pathname !== '/'"), "the bridge only arms on the top-level app document");
        assert!(script.contains("window.top !== window.self"));
        let without = bridge_script("0.4.2", None, "k-1");
        assert!(without.contains(r#""engineVersion":null"#));
    }

    #[test]
    fn the_key_is_used_only_after_the_top_frame_check() {
        let script = bridge_script("0.4.2", None, "k\"1");
        assert!(script.contains(r#"const KEY = "k\"1""#), "the key is a JSON string literal");
        let top = script.find("window.top !== window.self").unwrap();
        assert!(script.find("const KEY").unwrap() > top && script.find("'Nabla-Bridge-Key': KEY").unwrap() > top);
        assert_eq!(script.matches("KEY").count(), 2, "the key is declared once and only sent in the IPC header");
    }

    #[test]
    fn the_bridge_exposes_every_electron_preload_channel() {
        let script = bridge_script("0.4.2", None, "k-1");
        for channel in [
            "updater:getStatus",
            "updater:check",
            "updater:download",
            "updater:updateAndRestart",
            "updater:quitAndInstall",
            "updater:dismissJustUpdated",
            "updater:status",
            "keep-awake:get",
            "keep-awake:enabled",
            "keep-awake:working",
            "keep-awake:state",
            "unsaved:request",
            "unsaved:answer",
            "signin:openBrowser",
            "plan:openSignIn",
            "plan:openUpgrade",
            "agent-login:openPage",
            "window:theme",
            "desktop:info",
            "browser:list",
            "browser:create",
            "browser:close",
            "browser:navigate",
            "browser:back",
            "browser:forward",
            "browser:reload",
            "browser:stop",
            "browser:move",
            "browser:views",
            "browser:overlay",
            "browser:openOutside",
            "browser:permission",
            "browser:dialog",
            "browser:download",
            "browser:clearData",
            "browser:settings",
            "browser:state",
            "browser:focusAddress",
            "browser:reveal",
        ] {
            assert!(script.contains(&format!("'{channel}'")), "{channel}");
        }
        let electron = include_str!("../../../desktop/src/preload.js");
        for method in [
            "setTitleBarTheme",
            "getStatus",
            "onStatus",
            "check:",
            "download:",
            "updateAndRestart",
            "quitAndInstall",
            "dismissJustUpdated",
            "getState",
            "setEnabled",
            "setWorking",
            "onState",
            "respond",
            "openBrowser",
            "openSignIn",
            "open:",
            "openPage",
            "list:",
            "create:",
            "close:",
            "navigate:",
            "back:",
            "forward:",
            "reload:",
            "stop:",
            "move:",
            "views:",
            "overlay:",
            "openOutside",
            "permission:",
            "dialog:",
            "clearData",
            "settings:",
            "onFocusAddress",
            "onReveal",
        ] {
            assert!(electron.contains(method) && script.contains(method), "{method}");
        }
    }
}
