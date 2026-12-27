//! 브리지의 문(D148) — 화면의 `window.nabla.desktop` 이 부르는 채널은 모두 Tauri 명령 하나(`nabla_ipc`)로 들어와 여기서 갈린다. 채널 이름과
//! 답의 꼴은 Electron 셸과 같다. 문은 둘이다: Tauri 의 권한(백엔드가 뜬 뒤 `Shell` 이 `main` 웹뷰와 이번 앱 출처 하나에만 주는 런타임 권한)과,
//! 모든 요청에서 다시 재는 보낸 쪽 확인(`security::is_app_sender` — `main` 웹뷰 · 요청의 `Origin` · 브리지 열쇠 · 최상위 앱 문서). 화면이 넘긴 값은 preload 가
//! 하던 정규화를 여기서 다시 한다(화면이 브리지를
//! 거치지 않고 Tauri 를 바로 불러도 같은 판정이다). 셸이 미는 것은 `push` 가 주 웹뷰의 `__NABLA_DESKTOP_PUSH__` 로 보낸다.
use std::path::Path;
use std::sync::Arc;

use serde_json::{json, Value};
use tauri::ipc::{InvokeBody, Request};
use tauri::{AppHandle, Manager, State, Webview};

use crate::security::{connect_sign_in_target, is_app_sender, plan_sign_in_target, sign_in_page, sign_in_target, Sender, BRIDGE_KEY_HEADER, UPGRADE_URL};
use crate::shell::Shell;
use crate::update_core::{seen_list, CheckReason};

/// 셸이 화면에 미는 것 — 앱 문서가 아니면(상태 줄) 받는 쪽이 없어 그냥 사라진다.
pub fn push(app: &AppHandle, channel: &str, payload: &Value) {
    let Some(webview) = app.get_webview(crate::MAIN_WEBVIEW) else { return };
    let channel = serde_json::to_string(channel).unwrap_or_else(|_| "\"\"".into());
    let _ = webview.eval(format!("window.__NABLA_DESKTOP_PUSH__&&window.__NABLA_DESKTOP_PUSH__({channel},{payload})"));
}

/// 요청의 몸 `{channel, args}` — 브리지가 짓는 꼴이다. 다른 꼴은 받지 않는다.
fn parse_body(body: &InvokeBody) -> Result<(String, Vec<Value>), String> {
    let InvokeBody::Json(value) = body else { return Err("payload".into()) };
    let channel = value.get("channel").and_then(Value::as_str).ok_or("payload")?.to_owned();
    let args = match value.get("args") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(items)) => items.clone(),
        Some(_) => return Err("payload".into()),
    };
    Ok((channel, args))
}

#[tauri::command]
pub async fn nabla_ipc(webview: Webview, shell: State<'_, Arc<Shell>>, request: Request<'_>) -> Result<Value, String> {
    let shell = shell.inner().clone();
    // 요청을 보낸 문서의 출처와 브리지 열쇠 — 하위 프레임의 요청도 주 웹뷰에서 온 것처럼 보이므로 이 두 머리로 가른다(`security::is_app_sender`)
    let header = |name: &str| request.headers().get(name).and_then(|v| v.to_str().ok()).map(str::to_owned);
    let (origin, key) = (header("Origin"), header(BRIDGE_KEY_HEADER));
    let (channel, args) = parse_body(request.body())?;
    handle(&shell, &webview, origin.as_deref(), key.as_deref(), &channel, args).await
}

fn only_url(payload: Option<&Value>) -> Option<&str> {
    let obj = payload?.as_object()?;
    if obj.len() != 1 {
        return None;
    }
    obj.get("url")?.as_str().or(Some(""))
}

async fn open_checked(shell: &Shell, target: Option<String>, what: &str) -> Value {
    let Some(target) = target else { return json!({ "ok": false, "error": "address" }) };
    match open_external(&target) {
        Ok(()) => json!({ "ok": true }),
        Err(_) => {
            // 오류의 종류만 남긴다 — 문장에 주소가 섞이지 않는다고 장담할 수 없다
            shell.log.warn(&format!("could not open the {what} in the system browser"), &json!({ "error": "open" }));
            json!({ "ok": false, "error": "open" })
        }
    }
}

pub async fn handle(
    shell: &Arc<Shell>,
    webview: &Webview,
    request_origin: Option<&str>,
    key: Option<&str>,
    channel: &str,
    args: Vec<Value>,
) -> Result<Value, String> {
    let url = webview.url().map(|u| u.to_string()).unwrap_or_default();
    let app_origin = shell.origins.app();
    let sender = Sender { label: webview.label(), url: &url, origin: request_origin, key };
    let sender_ok = is_app_sender(&sender, app_origin.as_deref(), &shell.bridge_key);
    // 판 정보는 Electron 의 `desktop:info` 처럼 읽기만 한다 — 그래도 앱 문서의 요청만 받는다
    if channel == "desktop:info" {
        return if sender_ok { Ok(shell.desktop_info()) } else { Err("not allowed".into()) };
    }
    let payload = args.first();
    if channel == "window:theme" {
        let Some(dark) = crate::window_theme::parse(payload.and_then(|p| p.get("theme")).and_then(Value::as_str)).filter(|_| sender_ok) else {
            return Ok(Value::Bool(false));
        };
        let Some(window) = shell.app.get_window(crate::MAIN_WINDOW) else { return Ok(Value::Bool(false)) };
        crate::window_theme::apply(&window, dark);
        let _ = webview.set_background_color(Some(if dark { crate::window_theme::DARK_BG } else { crate::window_theme::LIGHT_BG }));
        return Ok(Value::Bool(true));
    }
    if !sender_ok {
        return Err("not allowed".into());
    }
    let updater = shell.updater.clone();
    match channel {
        "updater:getStatus" => Ok(updater.snapshot()),
        "updater:check" => Ok(updater.check(CheckReason::Manual).await),
        "updater:download" => Ok(updater.download(false).await),
        "updater:updateAndRestart" => Ok(updater.update_and_restart().await),
        "updater:quitAndInstall" => {
            let confirmed = seen_list(payload.and_then(|p| p.get("confirmed")).unwrap_or(&Value::Null));
            Ok(updater.install(confirmed).await)
        }
        "updater:dismissJustUpdated" => Ok(updater.dismiss_just_updated()),
        "keep-awake:get" => {
            if payload.is_some() {
                return Err("No payload is expected".into());
            }
            Ok(shell.keep_awake_state())
        }
        "keep-awake:enabled" => {
            let enabled = crate::keep_awake::boolean_field(payload.unwrap_or(&Value::Null), "enabled")?;
            shell.keep_awake_enabled(enabled)
        }
        "keep-awake:working" => {
            let working = crate::keep_awake::boolean_field(payload.unwrap_or(&Value::Null), "working")?;
            Ok(shell.keep_awake_working(working))
        }
        "unsaved:answer" => Ok(Value::Bool(payload.is_some_and(|p| shell.unsaved.deps().answer(p)))),
        "signin:openBrowser" => {
            let Some(raw) = only_url(payload) else { return Ok(json!({ "ok": false, "error": "payload" })) };
            let backend = shell.backend();
            let auth = match &backend {
                Some(b) => b.auth_origin().await,
                None => None,
            };
            let mut target = sign_in_target(raw, app_origin.as_deref(), auth.as_deref());
            if target.is_none() {
                if let Some(b) = &backend {
                    target = connect_sign_in_target(raw, b.connect_relay_origin().await.as_deref());
                }
            }
            Ok(open_checked(shell, target, "sign-in page").await)
        }
        "plan:openSignIn" => {
            let Some(raw) = only_url(payload) else { return Ok(json!({ "ok": false, "error": "payload" })) };
            let auth = match shell.backend() {
                Some(b) => b.plan_auth_origin().await,
                None => None,
            };
            Ok(open_checked(shell, plan_sign_in_target(raw, app_origin.as_deref(), auth.as_deref()), "Nabla account sign-in page").await)
        }
        "plan:openUpgrade" => {
            if !args.is_empty() {
                return Ok(json!({ "ok": false, "error": "payload" }));
            }
            Ok(open_checked(shell, Some(UPGRADE_URL.to_owned()), "upgrade page").await)
        }
        "agent-login:openPage" => {
            let Some(raw) = only_url(payload) else { return Ok(json!({ "ok": false, "error": "payload" })) };
            Ok(open_checked(shell, sign_in_page(raw).map(str::to_owned), "agent sign-in page").await)
        }
        other if other.starts_with("browser:") => shell.tabs.handle(other, payload.cloned().unwrap_or(Value::Null)).await,
        _ => Err(format!("unknown channel {channel}")),
    }
}

/// 시스템 브라우저로 연다 — 셸이 바깥을 여는 길은 로그인 출구들 · 업그레이드 · 웹 탭의 Open in system browser 뿐이다. http(s) 만 받는다.
pub fn open_external(url: &str) -> Result<(), String> {
    let lower = url.to_ascii_lowercase();
    if !(lower.starts_with("https://") || lower.starts_with("http://")) {
        return Err("not a web address".into());
    }
    shell_open(url)
}

/// 폴더를 탐색기로 연다(로그 폴더).
pub fn open_path(path: &Path) -> Result<(), String> {
    if !path.is_dir() {
        return Err("not a folder".into());
    }
    shell_open(&path.to_string_lossy())
}

#[cfg(windows)]
fn shell_open(target: &str) -> Result<(), String> {
    use windows::core::{HSTRING, PCWSTR};
    use windows::Win32::UI::Shell::ShellExecuteW;
    use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
    // SAFETY: 글자들은 이 호출이 끝날 때까지 산다.
    let result = unsafe { ShellExecuteW(None, &HSTRING::from("open"), &HSTRING::from(target), PCWSTR::null(), PCWSTR::null(), SW_SHOWNORMAL) };
    if result.0 as isize > 32 {
        Ok(())
    } else {
        Err(format!("ShellExecute failed ({})", result.0 as isize))
    }
}

#[cfg(not(windows))]
fn shell_open(target: &str) -> Result<(), String> {
    let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
    std::process::Command::new(opener).arg(target).spawn().map(|_| ()).map_err(|e| e.to_string())
}

/// 받은 파일을 폴더에서 보인다(열지 않는다).
pub fn show_in_folder(path: &Path) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
        let _ = std::process::Command::new(Path::new(&root).join("explorer.exe")).raw_arg(format!("/select,\"{}\"", path.display())).spawn();
    }
    #[cfg(not(windows))]
    {
        if let Some(dir) = path.parent() {
            let _ = shell_open(&dir.to_string_lossy());
        }
    }
}

/// 전체 화면 켜고 끄기(F11).
pub fn toggle_fullscreen(app: &AppHandle) {
    let Some(window) = app.get_window(crate::MAIN_WINDOW) else { return };
    tauri::async_runtime::spawn(async move {
        let full = window.is_fullscreen().unwrap_or(false);
        let _ = window.set_fullscreen(!full);
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sign_in_payloads_carry_exactly_one_url() {
        assert_eq!(only_url(Some(&json!({"url": "https://x"}))), Some("https://x"));
        assert_eq!(only_url(Some(&json!({"url": 5}))), Some(""), "a non-string url is refused later as an address");
        assert_eq!(only_url(Some(&json!({"url": "https://x", "extra": 1}))), None);
        assert_eq!(only_url(Some(&json!(["https://x"]))), None);
        assert_eq!(only_url(None), None);
    }

    #[test]
    fn bodies_carry_a_channel_and_an_argument_list() {
        assert_eq!(parse_body(&InvokeBody::Json(json!({"channel": "browser:list", "args": []}))), Ok(("browser:list".into(), vec![])));
        assert_eq!(parse_body(&InvokeBody::Json(json!({"channel": "x"}))), Ok(("x".into(), vec![])));
        assert!(parse_body(&InvokeBody::Json(json!({"channel": 3}))).is_err());
        assert!(parse_body(&InvokeBody::Json(json!({"channel": "x", "args": {}}))).is_err());
        assert!(parse_body(&InvokeBody::Raw(vec![1, 2])).is_err());
    }

    #[test]
    fn only_web_addresses_open_outside() {
        assert!(open_external("file:///C:/Windows/System32/calc.exe").is_err());
        assert!(open_external("javascript:alert(1)").is_err());
        assert!(open_path(Path::new("definitely-missing-folder-xyz")).is_err());
    }
}
