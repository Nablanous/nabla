//! 셸이 시스템 브라우저를 여는 좁은 출구들과 IPC 의 보낸 쪽 문(D148). `signin.js`(D506 · D507 · D684) · `plan-signin.js`(D664) ·
//! `agent-signin.js`(D640) · `upgrade-link.js` 의 판정을 옮겼다.
//!
//! 부를 수 있는 것은 앱 창의 최상위 앱 문서뿐이다(`is_app_sender`). 주소는 받은 글자가 아니라 검증한 값으로 다시 지은 것을 열고, 로그에 싣지
//! 않는다(로그인 요청의 값이 든다).
use std::sync::LazyLock;

use regex::Regex;
use url::Url;

pub const SIGNIN_CALLBACK_PATH: &str = "/api/auth/callback";
pub const PLAN_CALLBACK_PATH: &str = "/api/plan/callback";
const AUTHORIZE_PATH: &str = "/auth/v1/authorize";
const CONNECT_GO_PATH: &str = "/v1/auth/go";
const HANDOFF_PARAM: &str = "handoff";
const QUERY_NAMES: [&str; 4] = ["provider", "redirect_to", "code_challenge", "code_challenge_method"];
const LOOPBACK_HOSTS: [&str; 3] = ["127.0.0.1", "localhost", "[::1]"];
pub const UPGRADE_URL: &str = "https://nablanous.com/?upgrade=1";
const SIGN_IN_URL_MAX: usize = 4096;

/// (정확한 호스트, 정확한 경로) — 백엔드 `agent_installers.LOGIN_FLOWS`(D640)와 `AWAY_LOGINS`(D883)의 `pages` 를 모두 모은 것. 백엔드 · 화면과 같은 표다.
pub const SIGN_IN_PAGES: [(&str, &str); 11] = [
    ("claude.com", "/cai/oauth/authorize"),
    ("claude.ai", "/oauth/authorize"),
    ("auth.openai.com", "/oauth/authorize"),
    ("auth.openai.com", "/codex/device"),
    ("www.kimi.ai", "/code/authorize_device"),
    ("www.kimi.com", "/code/authorize_device"),
    ("github.com", "/login/device"),
    ("cursor.com", "/loginDeepControl"),
    ("accounts.x.ai", "/oauth2/device"),
    ("auth.x.ai", "/oauth2/authorize"),
    ("accounts.google.com", "/o/oauth2/auth"),
];

static AUTH_ORIGIN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*(?::[0-9]{1,5})?$").unwrap());
static TOKEN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9_-]{43}$").unwrap());
static CONNECT_GO_TOKEN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9_-]{16,128}$").unwrap());
static APP_ORIGIN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^http://127\.0\.0\.1:[0-9]{1,5}$").unwrap());

/// 창이 여는 앱의 출처 — 셸이 백엔드를 묶은 루프백 주소 하나(`http://127.0.0.1:<포트>`).
pub fn is_app_origin(origin: Option<&str>) -> bool {
    origin.is_some_and(|o| APP_ORIGIN.is_match(o))
}

fn empty(part: Option<&str>) -> bool {
    part.is_none_or(str::is_empty)
}

/// 이 창이 머물러도 되는 주소는 앱 문서 하나(`/` — 쿼리 · 해시만 다른 것 포함)뿐이다.
pub fn is_app_document(url: &str, app_origin: Option<&str>) -> bool {
    let Some(app_origin) = app_origin else { return false };
    Url::parse(url).is_ok_and(|u| u.origin().ascii_serialization() == app_origin && u.path() == "/")
}

/// 브리지 열쇠를 싣는 요청 머리.
pub const BRIDGE_KEY_HEADER: &str = "Nabla-Bridge-Key";

/// IPC 요청 하나를 보낸 쪽의 사실 — 웹뷰 이름표 · 그 웹뷰의 최상위 문서 주소 · 요청의 `Origin` 머리 · 브리지 열쇠 머리.
pub struct Sender<'a> {
    pub label: &'a str,
    pub url: &'a str,
    pub origin: Option<&'a str>,
    pub key: Option<&'a str>,
}

/// IPC 를 보낸 쪽이 이 창의 최상위 앱 문서인가(D148) — 주 웹뷰(`main`)이고, 그 최상위 문서가 앱 문서이며, 요청을 보낸 문서의 출처(`Origin`)가 앱
/// 출처이고, 브리지 열쇠가 맞아야 한다. 웹 칸 · 자식 창은 이름표가 달라 떨어진다. 출처는 엔진 iframe(D659)을 막는다 — Windows 의 WebView2 는
/// Tauri 의 IPC 글을 하위 프레임에도 싣기 때문에 엔진 iframe 의 요청도 주 웹뷰에서 온 것으로 보인다. 열쇠는 같은 출처의 하위 프레임을 막는다 —
/// Tauri 의 IPC 는 보낸 프레임을 알려 주지 않으므로, 셸이 실행마다 지은 열쇠를 브리지 글에만 굽고 브리지는 최상위 프레임에서만 깨어나 그 열쇠를
/// 머리에 싣는다. 하위 프레임이 자기 `__TAURI_INTERNALS__` 로 보낸 요청에는 열쇠가 없다(같은 출처의 하위 프레임이 부모의 `window.nabla` 를 부르는
/// 길은 Electron 판과 같이 남는다 — 같은 출처는 같은 문서로 친다).
pub fn is_app_sender(sender: &Sender, app_origin: Option<&str>, bridge_key: &str) -> bool {
    let same_origin = match (sender.origin, app_origin) {
        (Some(request), Some(app)) => Url::parse(request).is_ok_and(|u| u.origin().ascii_serialization() == app),
        _ => false,
    };
    let keyed = !bridge_key.is_empty() && sender.key.is_some_and(|key| same_bytes(key.as_bytes(), bridge_key.as_bytes()));
    sender.label == crate::MAIN_WEBVIEW && same_origin && keyed && is_app_document(sender.url, app_origin)
}

/// 내용에 따라 걸리는 시간이 달라지지 않게 끝까지 비교한다.
fn same_bytes(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// 정상 주소는 퍼센트 인코딩된 ASCII 한 줄이다 — 공백 · 제어 문자 · 비 ASCII · 조각(#) · 역슬래시를 거절한다.
fn plain_ascii_url(raw: &str) -> bool {
    raw.bytes().all(|b| b > 0x20 && b < 0x7f && b != b'#' && b != b'\\')
}

/// 백엔드가 준 인증 출처를 셸이 비교할 꼴로 — 모양이 맞으면 정규 출처(443 같은 기본 포트는 빠진다), 아니면 None.
pub fn auth_origin_of(value: Option<&str>) -> Option<String> {
    let value = value?;
    if value.len() > 300 || !AUTH_ORIGIN.is_match(value) {
        return None;
    }
    let url = Url::parse(value).ok()?;
    let clean =
        url.scheme() == "https" && url.username().is_empty() && url.password().is_none() && url.path() == "/" && empty(url.query()) && empty(url.fragment());
    clean.then(|| url.origin().ascii_serialization())
}

/// 넘겨받기 흐름의 되돌림 주소 — 앱 출처의 콜백에 `?handoff=<43자 표지>` 하나. 맞으면 표지를 준다.
fn handoff_ref(redirect: &str, app_origin: &str, callback: &str) -> Option<String> {
    if !is_app_origin(Some(app_origin)) || !redirect.starts_with(&format!("{app_origin}{callback}?")) {
        return None;
    }
    let url = Url::parse(redirect).ok()?;
    if url.origin().ascii_serialization() != app_origin
        || url.path() != callback
        || !empty(url.fragment())
        || !url.username().is_empty()
        || url.password().is_some()
    {
        return None;
    }
    let pairs: Vec<(String, String)> = url.query_pairs().into_owned().collect();
    match pairs.as_slice() {
        [(name, value)] if name == HANDOFF_PARAM && TOKEN.is_match(value) => Some(value.clone()),
        _ => None,
    }
}

/// Supabase authorize 주소(D506 · D664)의 검증과 다시 짓기. `callback` 이 두 흐름을 가른다(창의 Google 로그인 · Nabla 계정 로그인).
fn authorize_target(raw: &str, app_origin: Option<&str>, auth_origin: Option<&str>, callback: &str) -> Option<String> {
    let auth = auth_origin_of(auth_origin)?;
    let app_origin = app_origin.filter(|o| is_app_origin(Some(o)))?;
    if raw.len() > 4096 || !plain_ascii_url(raw) {
        return None;
    }
    let url = Url::parse(raw).ok()?;
    if url.scheme() != "https"
        || !url.username().is_empty()
        || url.password().is_some()
        || url.origin().ascii_serialization() != auth
        || url.path() != AUTHORIZE_PATH
    {
        return None;
    }
    let pairs: Vec<(String, String)> = url.query_pairs().into_owned().collect();
    // 쌍이 정확히 넷이고 필수 이름 넷이 다 있으면 중복 · 덧붙은 이름이 들어설 자리가 없다
    if pairs.len() != QUERY_NAMES.len() || !QUERY_NAMES.iter().all(|n| pairs.iter().any(|(k, _)| k == n)) {
        return None;
    }
    let get = |name: &str| pairs.iter().find(|(k, _)| k == name).map(|(_, v)| v.as_str()).unwrap_or("");
    if get("provider") != "google" {
        return None;
    }
    let reference = handoff_ref(get("redirect_to"), app_origin, callback)?;
    let challenge = get("code_challenge");
    if !TOKEN.is_match(challenge) || get("code_challenge_method").to_lowercase() != "s256" {
        return None;
    }
    let mut target = Url::parse(&format!("{auth}{AUTHORIZE_PATH}")).ok()?;
    target
        .query_pairs_mut()
        .clear()
        .append_pair("provider", "google")
        .append_pair("redirect_to", &format!("{app_origin}{callback}?{HANDOFF_PARAM}={reference}"))
        .append_pair("code_challenge", challenge)
        .append_pair("code_challenge_method", "s256");
    Some(target.to_string())
}

/// 창의 Google 로그인(D506) — 시스템 브라우저로 열어도 되는 주소면 다시 지은 주소. `auth_origin` 은 백엔드가 검증한 인증 출처다(D507).
pub fn sign_in_target(raw: &str, app_origin: Option<&str>, auth_origin: Option<&str>) -> Option<String> {
    authorize_target(raw, app_origin, auth_origin, SIGNIN_CALLBACK_PATH)
}

/// Nabla 계정 로그인(D664) — 출처는 백엔드가 준 계정 인증 출처(`/api/plan/account`), 콜백은 `/api/plan/callback` 이다.
pub fn plan_sign_in_target(raw: &str, app_origin: Option<&str>, auth_origin: Option<&str>) -> Option<String> {
    authorize_target(raw, app_origin, auth_origin, PLAN_CALLBACK_PATH)
}

#[derive(Debug, PartialEq, Eq)]
pub struct RelayOrigin {
    pub origin: String,
    pub base_path: String,
}

/// Nabla Connect Relay 출처(D684) — 백엔드가 검증한 relay_url(https 또는 루프백 http, 자격 · 쿼리 · 조각 없음).
pub fn connect_relay_origin_of(value: Option<&str>) -> Option<RelayOrigin> {
    let value = value?;
    if value.trim().is_empty() || value.len() > 300 {
        return None;
    }
    let trimmed = value.trim().trim_end_matches('/');
    if !plain_ascii_url(trimmed) {
        return None;
    }
    let url = Url::parse(trimmed).ok()?;
    if !url.username().is_empty() || url.password().is_some() || !empty(url.query()) || !empty(url.fragment()) {
        return None;
    }
    let https = url.scheme() == "https";
    let loopback_http = url.scheme() == "http" && url.host_str().is_some_and(|h| LOOPBACK_HOSTS.contains(&h.to_lowercase().as_str()));
    if !https && !loopback_http {
        return None;
    }
    Some(RelayOrigin { origin: url.origin().ascii_serialization(), base_path: url.path().trim_end_matches('/').to_owned() })
}

/// Nabla Connect PKCE 로그인 주소 — 백엔드가 구성한 Relay 의 `/v1/auth/go?s=<한 번 쓰는 표지>` 만 연다.
pub fn connect_sign_in_target(raw: &str, relay_origin: Option<&str>) -> Option<String> {
    let relay = connect_relay_origin_of(relay_origin)?;
    if raw.len() > 4096 || !plain_ascii_url(raw) {
        return None;
    }
    let url = Url::parse(raw).ok()?;
    if !url.username().is_empty() || url.password().is_some() || !empty(url.fragment()) || url.origin().ascii_serialization() != relay.origin {
        return None;
    }
    let expected = format!("{}{CONNECT_GO_PATH}", relay.base_path);
    if url.path() != expected {
        return None;
    }
    let pairs: Vec<(String, String)> = url.query_pairs().into_owned().collect();
    let [(name, token)] = pairs.as_slice() else { return None };
    if name != "s" || !CONNECT_GO_TOKEN.is_match(token) {
        return None;
    }
    let mut target = Url::parse(&format!("{}{expected}", relay.origin)).ok()?;
    target.query_pairs_mut().clear().append_pair("s", token);
    Some(target.to_string())
}

/// 앱 안 로그인 카드의 승인 페이지(D640) — 목록을 글자 그대로 지난 주소면 받은 그대로 돌려준다. URL 파서에 맡기지 않는다(파서는 인코딩된
/// 호스트 · 점 조각을 풀어 읽는다).
pub fn sign_in_page(url: &str) -> Option<&str> {
    if url.is_empty() || url.len() > SIGN_IN_URL_MAX || !url.bytes().all(|c| (0x21..=0x7e).contains(&c) && c != b'\\' && c != b'#') {
        return None;
    }
    if !url.get(..8).is_some_and(|s| s.eq_ignore_ascii_case("https://")) {
        return None;
    }
    let rest = &url[8..];
    let cut = rest.find(['/', '?']).unwrap_or(rest.len());
    let authority = rest[..cut].to_lowercase();
    let host = authority.strip_suffix(":443").unwrap_or(&authority);
    let path = rest[cut..].split('?').next().unwrap_or("");
    SIGN_IN_PAGES.iter().any(|(h, p)| *h == host && *p == path).then_some(url)
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: &str = "http://127.0.0.1:47217";
    const AUTH: &str = "https://abcd.supabase.co";
    const TOKEN43: &str = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_AbCdE";

    fn authorize(auth: &str, callback: &str, extra: &str) -> String {
        let redirect = form_urlencoded(&format!("{APP}{callback}?handoff={TOKEN43}"));
        format!("{auth}/auth/v1/authorize?provider=google&redirect_to={redirect}&code_challenge={TOKEN43}&code_challenge_method=S256{extra}")
    }

    fn form_urlencoded(s: &str) -> String {
        url::form_urlencoded::byte_serialize(s.as_bytes()).collect()
    }

    #[test]
    fn the_token_fixture_is_43_chars() {
        assert_eq!(TOKEN43.len(), 43);
    }

    #[test]
    fn app_documents_are_the_root_path_of_the_app_origin_only() {
        assert!(is_app_document("http://127.0.0.1:47217/#nabla-token=x", Some(APP)));
        assert!(is_app_document("http://127.0.0.1:47217/?a=1", Some(APP)));
        assert!(!is_app_document("http://127.0.0.1:47217/api/x", Some(APP)));
        assert!(!is_app_document("http://localhost:47217/", Some(APP)));
        assert!(!is_app_document("http://127.0.0.1:47218/", Some(APP)));
        assert!(!is_app_document("http://127.0.0.1:47217/", None));
        assert!(!is_app_document("data:text/html,hi", Some(APP)));
    }

    const KEY: &str = "9b1f4c1e-7a5d-4e8b-9f00-1c2d3e4f5a6b";

    fn sender<'a>(label: &'a str, url: &'a str, origin: Option<&'a str>, key: Option<&'a str>) -> Sender<'a> {
        Sender { label, url, origin, key }
    }

    #[test]
    fn only_the_main_webview_on_the_app_document_is_an_app_sender() {
        let from_app = Some("http://127.0.0.1:47217");
        assert!(is_app_sender(&sender("main", "http://127.0.0.1:47217/", from_app, Some(KEY)), Some(APP), KEY));
        assert!(!is_app_sender(&sender("bt_0123456789abcdef", "http://127.0.0.1:47217/", from_app, Some(KEY)), Some(APP), KEY));
        assert!(!is_app_sender(&sender("main", "https://example.com/", from_app, Some(KEY)), Some(APP), KEY));
        assert!(!is_app_sender(&sender("main", "http://127.0.0.1:47217/", from_app, Some(KEY)), None, KEY));
    }

    #[test]
    fn the_engine_iframe_is_refused_by_its_request_origin() {
        // 엔진 iframe 의 요청 — 웹뷰 이름표와 주 프레임은 앱의 것이지만 요청을 보낸 문서의 출처가 엔진이다(D659)
        let app_doc = "http://127.0.0.1:47217/";
        assert!(!is_app_sender(&sender("main", app_doc, Some("http://127.0.0.1:47221"), Some(KEY)), Some(APP), KEY));
        assert!(!is_app_sender(&sender("main", app_doc, Some("http://localhost:47217"), Some(KEY)), Some(APP), KEY));
        assert!(!is_app_sender(&sender("main", app_doc, Some("null"), Some(KEY)), Some(APP), KEY));
        assert!(!is_app_sender(&sender("main", app_doc, None, Some(KEY)), Some(APP), KEY), "a request without an Origin header fails closed");
    }

    #[test]
    fn a_same_origin_frame_without_the_bridge_key_is_refused() {
        // 같은 출처의 하위 프레임 — 이름표 · 주 프레임 · 출처는 앱의 것이지만 브리지 열쇠를 모른다
        let (app_doc, from_app) = ("http://127.0.0.1:47217/", Some("http://127.0.0.1:47217"));
        assert!(!is_app_sender(&sender("main", app_doc, from_app, None), Some(APP), KEY));
        assert!(!is_app_sender(&sender("main", app_doc, from_app, Some("9b1f4c1e-7a5d-4e8b-9f00-1c2d3e4f5a6c")), Some(APP), KEY));
        assert!(!is_app_sender(&sender("main", app_doc, from_app, Some("")), Some(APP), ""), "an empty key never matches");
        assert!(!is_app_sender(&sender("main", app_doc, from_app, Some(&KEY[..10])), Some(APP), KEY));
    }

    #[test]
    fn the_google_sign_in_url_is_rebuilt_from_validated_parts() {
        let raw = authorize(AUTH, SIGNIN_CALLBACK_PATH, "");
        let target = sign_in_target(&raw, Some(APP), Some(AUTH)).unwrap();
        assert!(target.starts_with(
            "https://abcd.supabase.co/auth/v1/authorize?provider=google&redirect_to=http%3A%2F%2F127.0.0.1%3A47217%2Fapi%2Fauth%2Fcallback%3Fhandoff%3D"
        ));
        assert!(target.ends_with("&code_challenge_method=s256"));
        assert_eq!(sign_in_target(&raw, Some(APP), Some("https://abcd.supabase.co:443")), Some(target));
    }

    #[test]
    fn sign_in_urls_with_extra_or_wrong_parts_are_refused() {
        let ok = authorize(AUTH, SIGNIN_CALLBACK_PATH, "");
        assert_eq!(sign_in_target(&ok, Some(APP), None), None, "no verified auth origin");
        assert_eq!(sign_in_target(&ok, Some(APP), Some("https://other.supabase.co")), None);
        assert_eq!(sign_in_target(&ok, None, Some(AUTH)), None);
        assert_eq!(sign_in_target(&ok, Some("http://localhost:47217"), Some(AUTH)), None);
        assert_eq!(sign_in_target(&authorize(AUTH, SIGNIN_CALLBACK_PATH, "&x=1"), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&authorize(AUTH, SIGNIN_CALLBACK_PATH, "&provider=google"), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&authorize(AUTH, PLAN_CALLBACK_PATH, ""), Some(APP), Some(AUTH)), None, "the plan callback is not this flow's");
        assert_eq!(sign_in_target(&format!("{ok}#frag"), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&ok.replace("https://", "https:\\\\"), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&ok.replace("provider=google", "provider=github"), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&ok.replace("S256", "plain"), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&ok.replace("https://abcd", "https://user@abcd"), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&format!("{ok} "), Some(APP), Some(AUTH)), None);
        assert_eq!(sign_in_target(&"a".repeat(4097), Some(APP), Some(AUTH)), None);
    }

    #[test]
    fn the_plan_sign_in_uses_its_own_callback() {
        let raw = authorize(AUTH, PLAN_CALLBACK_PATH, "");
        let target = plan_sign_in_target(&raw, Some(APP), Some(AUTH)).unwrap();
        assert!(target.contains("%2Fapi%2Fplan%2Fcallback%3Fhandoff%3D"));
        assert_eq!(plan_sign_in_target(&authorize(AUTH, SIGNIN_CALLBACK_PATH, ""), Some(APP), Some(AUTH)), None);
    }

    #[test]
    fn auth_origins_must_be_bare_lowercase_https_names() {
        assert_eq!(auth_origin_of(Some("https://abcd.supabase.co")).as_deref(), Some("https://abcd.supabase.co"));
        assert_eq!(auth_origin_of(Some("https://auth.example.com:8443")).as_deref(), Some("https://auth.example.com:8443"));
        assert_eq!(auth_origin_of(Some("https://ABCD.supabase.co")), None);
        assert_eq!(auth_origin_of(Some("http://abcd.supabase.co")), None);
        assert_eq!(auth_origin_of(Some("https://abcd.supabase.co/")), None);
        assert_eq!(auth_origin_of(None), None);
    }

    #[test]
    fn the_connect_relay_go_url_is_bound_to_the_configured_relay() {
        let relay = Some("https://relay.nablanous.com/base/");
        let ok = "https://relay.nablanous.com/base/v1/auth/go?s=abcdefghijklmnop";
        assert_eq!(connect_sign_in_target(ok, relay).as_deref(), Some(ok));
        assert_eq!(connect_sign_in_target("https://relay.nablanous.com/v1/auth/go?s=abcdefghijklmnop", relay), None);
        assert_eq!(connect_sign_in_target("https://evil.example/base/v1/auth/go?s=abcdefghijklmnop", relay), None);
        assert_eq!(connect_sign_in_target("https://relay.nablanous.com/base/v1/auth/go?s=short", relay), None);
        assert_eq!(connect_sign_in_target("https://relay.nablanous.com/base/v1/auth/go?s=abcdefghijklmnop&x=1", relay), None);
        assert_eq!(connect_relay_origin_of(Some("http://localhost:8787")).unwrap().origin, "http://localhost:8787");
        assert_eq!(connect_relay_origin_of(Some("http://relay.example")), None);
        assert_eq!(connect_relay_origin_of(Some("https://relay.example/?q=1")), None);
    }

    #[test]
    fn agent_sign_in_pages_pass_the_list_letter_for_letter() {
        let ok = "https://claude.ai/oauth/authorize?code=true&state=abc";
        assert_eq!(sign_in_page(ok), Some(ok));
        assert_eq!(sign_in_page("HTTPS://GitHub.com:443/login/device"), Some("HTTPS://GitHub.com:443/login/device"));
        assert_eq!(sign_in_page("https://claude.ai/oauth/authorize/../x"), None);
        assert_eq!(sign_in_page("https://claude.ai.evil.com/oauth/authorize"), None);
        assert_eq!(sign_in_page("https://claude.ai/oauth/authorize#x"), None);
        assert_eq!(sign_in_page("http://claude.ai/oauth/authorize"), None);
        assert_eq!(sign_in_page("https://claude%2eai/oauth/authorize"), None);
        assert_eq!(sign_in_page("https://claude.ai/oauth/authorize x"), None);
        assert_eq!(sign_in_page(""), None);
    }
}
