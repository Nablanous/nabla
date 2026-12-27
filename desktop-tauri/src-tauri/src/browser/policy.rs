//! 웹 탭의 판정(D188 · D189 · D192 · D196 · D214) — 순수 모듈이다. `desktop/src/browser/policy.js` 의 Rust 판이다.
//!
//! 주소 해석 · 이동 판정 · 새 창 판정 · 권한 판정과 묻기 · 페이지의 키 표 · 사각형 변환과 보이는 칸들의 자리 · 탭 파일 검증 · 내려받기 표시 ·
//! 설정 파일 · 웹 내용의 UA 가 여기 하나에 있다 — 화면은 사람이 친 글을 그대로 보내고 판정은 셸의 이 모듈 한 곳이다.
//!
//! 판정 값은 다섯이다 — `Allow`(싣는다) · `App`(앱 · 엔진 출처 — 어느 프레임에서도 열지 않는다, D189 1) · `Outside`(바깥 전용 호스트) ·
//! `Scheme`(http(s) 밖의 웹 · 브라우저 내부 스킴) · `External`(연결 앱을 부르는 스킴 — 열지 않는다, D189 5).
use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;

use regex::Regex;
use serde::Serialize;
use serde_json::Value;
use url::Url;

use crate::text::{js_space, js_trim, slice_utf16, utf16_len};

pub const MAX_URL: usize = 2048;
pub const MAX_TITLE: usize = 200;
const MAX_TAB_FILE: usize = 4 * 1024 * 1024;

/// 바깥 전용 호스트 — Q1 이 (b) 로 답해져(D191) 비었다. 판정 · 덮개 · 화면의 길은 남겨 둔다(다시 막기로 정하면 이 목록 한 줄이다).
pub const OUTSIDE_ONLY: &[&str] = &[];

const INTERNAL_SCHEMES: [&str; 14] = [
    "file",
    "javascript",
    "data",
    "blob",
    "about",
    "chrome",
    "chrome-untrusted",
    "chrome-extension",
    "devtools",
    "view-source",
    "filesystem",
    "ws",
    "wss",
    "ftp",
];
const SUBFRAME_DOCUMENTS: [&str; 4] = ["about", "data", "blob", "javascript"];

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Verdict {
    Allow,
    App,
    Outside,
    Scheme,
    External,
}

impl Verdict {
    pub fn as_str(self) -> &'static str {
        match self {
            Verdict::Allow => "allow",
            Verdict::App => "app",
            Verdict::Outside => "outside",
            Verdict::Scheme => "scheme",
            Verdict::External => "external",
        }
    }
}

/// 판정이 받는 Nabla 의 출처 둘 — 앱 문서와 채팅 엔진(D659, 모르면 None).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Nabla {
    pub app_origin: Option<String>,
    pub engine_origin: Option<String>,
}

pub fn parse_url(text: &str) -> Option<Url> {
    Url::parse(text).ok()
}

/// 호스트의 비교 꼴 — URL 파서가 이미 소문자 · punycode 로 바꾼다. 끝의 점은 같은 이름이라 떼어 낸다.
pub fn bare_host(hostname: &str) -> String {
    hostname.to_lowercase().trim_end_matches('.').to_owned()
}

fn is_dotted_127(h: &str) -> bool {
    let parts: Vec<&str> = h.split('.').collect();
    parts.len() == 4 && parts[0] == "127" && parts[1..].iter().all(|p| !p.is_empty() && p.len() <= 3 && p.bytes().all(|b| b.is_ascii_digit()))
}

/// 이 PC 로 돌아오는 이름인가 — localhost 와 그 하위 이름, 127/8, 0.0.0.0, [::1] · [::] · IPv4 를 품은 IPv6.
pub fn is_loopback_host(hostname: &str) -> bool {
    let h = bare_host(hostname);
    if h == "localhost" || h.ends_with(".localhost") || h == "0.0.0.0" || is_dotted_127(&h) {
        return true;
    }
    let Some(v6) = h.strip_prefix('[').and_then(|r| r.strip_suffix(']')) else { return false };
    if v6 == "::1" || v6 == "::" {
        return true;
    }
    let tail = v6.strip_prefix("::ffff:").or_else(|| v6.strip_prefix("::"));
    let Some((high, low)) = tail.and_then(|t| t.split_once(':')) else { return false };
    let hex4 = |s: &str| (1..=4).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_hexdigit());
    if !hex4(high) || !hex4(low) {
        return false;
    }
    let (Ok(high), Ok(low)) = (u16::from_str_radix(high, 16), u16::from_str_radix(low, 16)) else { return false };
    high >> 8 == 127 || (high == 0 && low == 0)
}

fn effective_port(u: &Url) -> String {
    if let Some(port) = u.port() {
        return port.to_string();
    }
    match u.scheme() {
        "https" | "wss" => "443".into(),
        "http" | "ws" => "80".into(),
        _ => String::new(),
    }
}

/// 이 PC 의 그 서버인가 — `origin` 의 포트로 가는 루프백이면 이름의 꼴 · 대소문자 · 포트 표기 · 스킴 · 경로와 상관없이 그 서버다.
pub fn same_loopback_server(url: &str, origin: Option<&str>) -> bool {
    let (Some(server), Some(u)) = (origin.and_then(parse_url), parse_url(url)) else { return false };
    same_loopback_parsed(&u, &server)
}

fn same_loopback_parsed(u: &Url, server: &Url) -> bool {
    u.host_str().is_some_and(is_loopback_host) && effective_port(u) == effective_port(server)
}

fn is_nabla_url(u: &Url, nabla: &Nabla) -> bool {
    [&nabla.app_origin, &nabla.engine_origin].iter().any(|o| o.as_deref().and_then(parse_url).is_some_and(|server| same_loopback_parsed(u, &server)))
}

fn is_outside_only_host(hostname: &str, outside_only: &[&str]) -> bool {
    let h = bare_host(hostname);
    outside_only.iter().any(|d| h == *d || h.ends_with(&format!(".{d}")))
}

fn scheme_verdict(scheme: &str) -> Verdict {
    if INTERNAL_SCHEMES.contains(&scheme) {
        Verdict::Scheme
    } else {
        Verdict::External
    }
}

/// 최상위 이동(주 프레임 · 새 칸 · 자식 창 · 리다이렉트)의 판정. 최상위는 https: · http: 만이다(D189 5).
pub fn top_level_verdict(url: &str, nabla: &Nabla, outside_only: &[&str]) -> Verdict {
    let Some(u) = parse_url(url) else { return Verdict::Scheme };
    if u.scheme() != "https" && u.scheme() != "http" {
        return scheme_verdict(u.scheme());
    }
    if is_nabla_url(&u, nabla) {
        return Verdict::App;
    }
    if is_outside_only_host(u.host_str().unwrap_or(""), outside_only) {
        return Verdict::Outside;
    }
    Verdict::Allow
}

/// 하위 프레임의 판정 — 앱 출처와 엔진 출처는 어느 프레임에서도 열지 않는다. 페이지가 늘 쓰는 about: · data: · blob: · javascript: 는 둔다.
pub fn subframe_verdict(url: &str, nabla: &Nabla, outside_only: &[&str]) -> Verdict {
    let Some(u) = parse_url(url) else { return Verdict::Scheme };
    if u.scheme() == "https" || u.scheme() == "http" {
        if is_nabla_url(&u, nabla) {
            return Verdict::App;
        }
        if is_outside_only_host(u.host_str().unwrap_or(""), outside_only) {
            return Verdict::Outside;
        }
        return Verdict::Allow;
    }
    if SUBFRAME_DOCUMENTS.contains(&u.scheme()) {
        return Verdict::Allow;
    }
    scheme_verdict(u.scheme())
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AddressError {
    Empty,
    Address,
    Scheme,
}

static SCHEME_PREFIX: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)^([a-z][a-z0-9+.-]*):").unwrap());

/// 주소 칸의 글(PRD §4.2) → 주소 | 오류. 스킴이 있으면 https: · http: 만 받고, 없으면 띄어쓰기가 없고 호스트에 점이 있거나 localhost · IP 일 때만
/// https:// 를 붙인다(루프백은 http://). 검색은 없다(Q3).
pub fn parse_address(text: &str) -> Result<String, AddressError> {
    let t = js_trim(text);
    if t.is_empty() {
        return Err(AddressError::Empty);
    }
    if utf16_len(t) > MAX_URL {
        return Err(AddressError::Address);
    }
    let finish = |u: Option<Url>| match u {
        Some(u) if u.host_str().is_some_and(|h| !h.is_empty()) && u.as_str().len() <= MAX_URL => Ok(u.to_string()),
        _ => Err(AddressError::Address),
    };
    if let Some(m) = SCHEME_PREFIX.captures(t) {
        let rest = &t[m[0].len()..];
        if rest.starts_with("//") || !rest.starts_with(|c: char| c.is_ascii_digit()) {
            let scheme = m[1].to_lowercase();
            if scheme != "https" && scheme != "http" {
                return Err(AddressError::Scheme);
            }
            return finish(parse_url(t));
        }
    }
    if t.chars().any(js_space) {
        return Err(AddressError::Address);
    }
    let probe = parse_url(&format!("http://{t}")).ok_or(AddressError::Address)?;
    let Some(hostname) = probe.host_str().filter(|h| !h.is_empty()) else { return Err(AddressError::Address) };
    if !probe.username().is_empty() || probe.password().is_some() {
        return Err(AddressError::Address);
    }
    let host = bare_host(hostname);
    if !host.starts_with('[') && !(host.contains('.') || host == "localhost" || host.ends_with(".localhost")) {
        return Err(AddressError::Address);
    }
    if is_loopback_host(hostname) {
        return finish(Some(probe));
    }
    finish(parse_url(&format!("https://{t}")))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WindowOpen {
    Tab,
    Popup,
    Deny(DenyReason),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DenyReason {
    Popup,
    Verdict(Verdict),
}

/// 새 창의 판정(D189 6). 크기를 정한 window.open(로그인)은 작은 자식 창, 그 밖은 같은 세션의 새 웹 칸이다. 자식 창에서 연 것은 모두 새
/// 웹 칸이다. 보이고 포커스된 칸(또는 자식 창)에서 온 것만 받는다 — 그 밖은 `popup` 으로 거절한다.
pub fn window_open_verdict(url: &str, sized: bool, nabla: &Nabla, active: bool, from_popup: bool, outside_only: &[&str]) -> WindowOpen {
    let blank = url.is_empty() || url == "about:blank";
    let verdict = if blank { Verdict::Allow } else { top_level_verdict(url, nabla, outside_only) };
    if verdict != Verdict::Allow {
        return WindowOpen::Deny(DenyReason::Verdict(verdict));
    }
    if !active {
        return WindowOpen::Deny(DenyReason::Popup);
    }
    if sized && !from_popup {
        return WindowOpen::Popup;
    }
    WindowOpen::Tab
}

/// 앱 문서가 연 새 창 · 앱 문서를 떠나는 이동의 판정(D193) → 같은 세션의 새 웹 칸이면 true. 앱 출처 · 엔진 출처 · http(s) 밖 스킴 · 너무 긴
/// 주소는 열지 않는다.
pub fn app_link_opens_tab(url: &str, nabla: &Nabla, outside_only: &[&str]) -> bool {
    if url.len() > MAX_URL {
        return false;
    }
    matches!(top_level_verdict(url, nabla, outside_only), Verdict::Allow | Verdict::Outside)
}

pub const POPUP_MIN: (f64, f64) = (320.0, 240.0);
pub const POPUP_MAX: (f64, f64) = (1200.0, 900.0);
pub const POPUP_DEFAULT: (f64, f64) = (520.0, 640.0);

/// 자식 창의 크기 — window.open 이 정한 크기를 받되 작은 창 범위로 자른다. 위치는 받지 않고 부르는 쪽이 앱 창 가운데에 놓는다.
pub fn popup_size(width: Option<f64>, height: Option<f64>) -> (f64, f64) {
    let pick = |v: Option<f64>, default: f64, min: f64, max: f64| v.filter(|n| n.is_finite()).unwrap_or(default).clamp(min, max);
    (pick(width, POPUP_DEFAULT.0, POPUP_MIN.0, POPUP_MAX.0), pick(height, POPUP_DEFAULT.1, POPUP_MIN.1, POPUP_MAX.1))
}

/// 권한(D189 7) — 저절로 주는 허락은 보이고 포커스된 칸의 클립보드 쓰기 하나다. 사람이 고른 허락은 그 요청 한 번뿐이다(Q5 (a)).
pub fn permission_verdict(permission: &str, active: bool) -> bool {
    permission == "clipboard-sanitized-write" && active
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PermissionAction {
    Allow,
    Ask,
    Deny,
}

/// 요청 처리기의 판정(BT3) — `media` 는 보이고 포커스된 웹 칸에서 온 것만 사람에게 묻는다(자식 창에는 물을 자리가 없다).
pub fn permission_request_action(permission: &str, active: bool, child: bool) -> PermissionAction {
    if permission == "media" {
        return if active && !child { PermissionAction::Ask } else { PermissionAction::Deny };
    }
    if permission_verdict(permission, active) {
        PermissionAction::Allow
    } else {
        PermissionAction::Deny
    }
}

pub const PROMPT_TIMEOUT_MS: u64 = 60_000;
pub const MAX_PROMPTS_PER_TAB: usize = 3;

/// 묻기 띠에 보일 호스트 — http(s) 가 아니면 None(누가 묻는지 말할 수 없으면 묻지 않고 거절한다).
pub fn prompt_host(url: &str) -> Option<String> {
    let u = parse_url(url)?;
    if u.scheme() != "https" && u.scheme() != "http" {
        return None;
    }
    u.host_str().filter(|h| !h.is_empty()).map(bare_host)
}

pub const MAX_DIALOG_TEXT: usize = 4000;
pub const MAX_PROMPT_TEXT: usize = 2000;
pub const MAX_DIALOGS_PER_TAB: usize = 3;

/// 대화상자 · 입력 글을 상한에서 자른다(UTF-16 단위의 JavaScript `slice` 와 같은 길이로).
pub fn dialog_text(text: &str, max: usize) -> String {
    slice_utf16(text, max)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DialogGate {
    Hide,
    Show { blockable: bool },
}

/// 같은 출처에서 둘째 대화상자부터 "더 띄우지 않기" 를 준다. counts 의 값이 -1 이면 사람이 막았다.
pub fn dialog_gate(counts: &mut HashMap<String, i64>, origin: &str) -> DialogGate {
    let seen = counts.get(origin).copied().unwrap_or(0);
    if seen < 0 {
        return DialogGate::Hide;
    }
    counts.insert(origin.to_owned(), seen + 1);
    DialogGate::Show { blockable: seen + 1 > 1 }
}

pub const MAX_DOWNLOADS: usize = 20;
const MAX_NAME: usize = 200;

/// 내려받기를 받는가(D189 8 · D196) — 보이고 포커스된 칸 · 자식 창의 것, 또는 사람이 막 연 주소의 것(그 칸이 보이고 다른 페이지가 키를 쥐지
/// 않았을 때만).
pub fn download_verdict(active: bool, asked: bool, shown: bool, other_page_focused: bool) -> bool {
    active || (asked && shown && !other_page_focused)
}

/// 표시할 파일 이름 — 경로의 마지막 조각만, 제어 문자를 빼고, 상한에서 자른다. 비면 `download`.
pub fn download_name(name: &str) -> String {
    let last = name.rsplit(['\\', '/']).next().unwrap_or("");
    let clean: String = last.chars().filter(|c| !(c.is_control() && (*c as u32) <= 0x7f)).collect();
    let trimmed = js_trim(&clean);
    let base = if trimmed.is_empty() { "download" } else { trimmed };
    dialog_text(base, MAX_NAME)
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct BrowserSettings {
    pub restore_tabs: bool,
}

pub const DEFAULT_SETTINGS: BrowserSettings = BrowserSettings { restore_tabs: true };

/// 셸이 쥐는 웹 탭 설정(`settings.json`) — 없거나 깨졌으면 기본값이다(Q4 (a) — 되살린다).
pub fn parse_settings(text: &str) -> BrowserSettings {
    let Ok(doc) = serde_json::from_str::<Value>(text) else { return DEFAULT_SETTINGS };
    if !doc.is_object() || doc.get("schema").and_then(Value::as_i64) != Some(1) {
        return DEFAULT_SETTINGS;
    }
    BrowserSettings { restore_tabs: doc.get("restoreTabs").and_then(Value::as_bool).unwrap_or(DEFAULT_SETTINGS.restore_tabs) }
}

pub fn serialize_settings(settings: BrowserSettings) -> String {
    format!("{}\n", serde_json::json!({ "schema": 1, "restoreTabs": settings.restore_tabs }))
}

/// 페이지의 키 입력(셸이 받는 쪽의 사실만).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct KeyInput {
    pub key: String,
    pub control: bool,
    pub meta: bool,
    pub alt: bool,
    pub shift: bool,
    pub repeat: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PageKey {
    FocusAddress,
    Reload,
    ReloadHard,
    Back,
    Forward,
    Close,
    NewTab,
    ZoomIn,
    ZoomOut,
    ZoomReset,
    Fullscreen,
    Devtools,
}

/// 페이지에 포커스가 있을 때 셸이 보는 키(PRD §4.6) — 표 밖의 키는 페이지로 간다. 눌린 채 되풀이되는 닫기 · 새 칸은 받지 않는다.
pub fn page_key_action(input: &KeyInput, mac: bool, dev: bool) -> Option<PageKey> {
    let modifier = if mac { input.meta } else { input.control };
    if if mac { input.control } else { input.meta } {
        return None;
    }
    let key = input.key.as_str();
    let lower = if key.chars().count() == 1 { key.to_lowercase() } else { key.to_owned() };
    if !modifier && !input.alt {
        return match key {
            "F5" => Some(if input.shift { PageKey::ReloadHard } else { PageKey::Reload }),
            "F11" if !mac && !input.shift => Some(PageKey::Fullscreen),
            "F12" if dev && !input.shift => Some(PageKey::Devtools),
            _ => None,
        };
    }
    if input.alt && !modifier {
        if input.shift {
            return None;
        }
        return match key {
            "ArrowLeft" => Some(PageKey::Back),
            "ArrowRight" => Some(PageKey::Forward),
            _ => None,
        };
    }
    if input.alt {
        return None;
    }
    match key {
        "=" | "+" => return Some(PageKey::ZoomIn),
        "-" | "_" => return Some(PageKey::ZoomOut),
        "0" => return Some(PageKey::ZoomReset),
        "F5" => return Some(PageKey::ReloadHard),
        _ => {}
    }
    if lower == "r" {
        return Some(if input.shift { PageKey::ReloadHard } else { PageKey::Reload });
    }
    if input.shift {
        return None;
    }
    match lower.as_str() {
        "l" => Some(PageKey::FocusAddress),
        "w" if !input.repeat => Some(PageKey::Close),
        "t" if !input.repeat => Some(PageKey::NewTab),
        _ => None,
    }
}

const MAX_EDGE: f64 = 100_000.0;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

/// 화면이 보낸 사각형(CSS px)을 뷰의 자리(DIP)로 — 앱 문서의 확대 비율을 곱하고, 가장자리를 반올림해 이웃 요소와 틈이 생기지 않게 한다.
pub fn to_view_bounds(rect: &Value, zoom: f64) -> Option<Rect> {
    let z = if zoom.is_finite() && zoom > 0.0 { zoom } else { 1.0 };
    let num = |k: &str| rect.get(k).filter(|v| v.is_number()).and_then(Value::as_f64).filter(|n| n.is_finite());
    let (x, y, w, h) = (num("x")?, num("y")?, num("width")?, num("height")?);
    // JavaScript 의 Math.round 와 같은 반올림(.5 는 위로)
    let edge = |n: f64| (n * z + 0.5).floor().clamp(0.0, MAX_EDGE);
    let left = edge(x);
    let top = edge(y);
    Some(Rect { x: left, y: top, width: (edge(x + w.max(0.0)) - left).max(0.0), height: (edge(y + h.max(0.0)) - top).max(0.0) })
}

pub const MAX_VIEWS: usize = 16;

/// 화면이 보낸 보이는 칸들의 자리(D196) → 칸 id → 뷰의 자리. 하나라도 틀리면 통째로 None 이다 — 반쪽만 받아 일부 칸이 옛 자리에 남지 않게.
pub fn parse_views(rows: &Value, zoom: f64) -> Option<Vec<(String, Rect)>> {
    let rows = rows.as_array()?;
    if rows.len() > MAX_VIEWS {
        return None;
    }
    let mut out: Vec<(String, Rect)> = Vec::with_capacity(rows.len());
    for row in rows {
        if !row.is_object() {
            return None;
        }
        let id = row.get("id").and_then(Value::as_str).filter(|id| is_tab_id(id))?;
        if out.iter().any(|(seen, _)| seen == id) {
            return None;
        }
        out.push((id.to_owned(), to_view_bounds(row, zoom)?));
    }
    Some(out)
}

fn is_prefixed_hex16(id: &str, prefix: &str) -> bool {
    id.strip_prefix(prefix).is_some_and(|rest| rest.len() == 16 && rest.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)))
}

pub fn is_tab_id(id: &str) -> bool {
    is_prefixed_hex16(id, "bt_")
}

pub fn is_prompt_id(id: &str) -> bool {
    is_prefixed_hex16(id, "bp_")
}

pub fn is_dialog_id(id: &str) -> bool {
    is_prefixed_hex16(id, "bg_")
}

pub fn is_download_id(id: &str) -> bool {
    is_prefixed_hex16(id, "bd_")
}

pub fn cap_title(title: &str) -> String {
    dialog_text(title, MAX_TITLE)
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TabRow {
    pub id: String,
    pub url: String,
    pub title: String,
}

/// 탭 파일(PRD §5.5) — 주소 · 제목 · 순서만 싣는다(기록 스택 · 페이지 상태 · 파비콘은 싣지 않는다 — 기록 항목은 폼 값까지 품을 수 있다).
pub fn serialize_tab_file(tabs: &[TabRow]) -> String {
    let rows: Vec<Value> = tabs
        .iter()
        .filter(|t| is_tab_id(&t.id) && t.url.len() <= MAX_URL)
        .map(|t| serde_json::json!({ "id": t.id, "url": t.url, "title": cap_title(&t.title) }))
        .collect();
    format!("{}\n", serde_json::json!({ "schema": 1, "tabs": rows }))
}

/// 읽을 때 검증한다 → (칸들, 깨졌나). http(s) 가 아니거나 앱 · 엔진 · 바깥 전용 출처인 줄, 틀린 · 겹친 id, 너무 긴 주소의 줄은 버린다.
pub fn parse_tab_file(text: &str, nabla: &Nabla, outside_only: &[&str]) -> (Vec<TabRow>, bool) {
    let broken = (Vec::new(), true);
    if text.len() > MAX_TAB_FILE {
        return broken;
    }
    let Ok(doc) = serde_json::from_str::<Value>(text) else { return broken };
    let Some(rows) = doc.as_object().filter(|o| o.get("schema").and_then(Value::as_i64) == Some(1)).and_then(|o| o.get("tabs")).and_then(Value::as_array)
    else {
        return broken;
    };
    let mut seen = HashSet::new();
    let mut tabs = Vec::new();
    for row in rows {
        let Some(id) = row.get("id").and_then(Value::as_str).filter(|id| is_tab_id(id) && !seen.contains(*id)) else { continue };
        let Some(url) = row.get("url").and_then(Value::as_str).filter(|u| u.len() <= MAX_URL) else { continue };
        if top_level_verdict(url, nabla, outside_only) != Verdict::Allow {
            continue;
        }
        seen.insert(id.to_owned());
        tabs.push(TabRow { id: id.to_owned(), url: url.to_owned(), title: cap_title(row.get("title").and_then(Value::as_str).unwrap_or("")) });
    }
    (tabs, false)
}

static UA_SHAPE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^Mozilla/5\.0 \(([^()]+)\) AppleWebKit/([\d.]+) \(KHTML, like Gecko\) (\S+(?: \S+)*) Safari/([\d.]+)$").unwrap());
static UA_CHROME: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^Chrome/(\d+)(?:\.\d+)*$").unwrap());

/// 웹 내용의 UA(D214) — 가운데 토큰(앱 이름 따위)을 걷고 Chrome 판은 `<major>.0.0.0` 으로 맞춘다. 바깥 틀이 다르거나 Chrome 토큰이 하나가
/// 아니면 짐작하지 않고 그대로 돌려준다(WebView2 의 기본 UA 는 끝에 `Edg/` 가 붙어 그대로 남는다). 멱등이다.
pub fn web_user_agent(ua: &str) -> String {
    let Some(shape) = UA_SHAPE.captures(ua) else { return ua.to_owned() };
    let chrome: Vec<String> = shape[3].split(' ').filter_map(|t| UA_CHROME.captures(t).map(|c| c[1].to_owned())).collect();
    if chrome.len() != 1 {
        return ua.to_owned();
    }
    format!("Mozilla/5.0 ({}) AppleWebKit/{} (KHTML, like Gecko) Chrome/{}.0.0.0 Safari/{}", &shape[1], &shape[2], chrome[0], &shape[4])
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn nabla() -> Nabla {
        Nabla { app_origin: Some("http://127.0.0.1:47217".into()), engine_origin: Some("http://127.0.0.1:47221".into()) }
    }

    #[test]
    fn loopback_hosts_cover_every_spelling_of_this_pc() {
        for h in
            ["localhost", "LOCALHOST.", "app.localhost", "127.0.0.1", "127.9.9.9", "0.0.0.0", "[::1]", "[::]", "[::ffff:7f00:1]", "[::7f00:1]", "[::ffff:0:0]"]
        {
            assert!(is_loopback_host(h), "{h}");
        }
        for h in ["example.com", "128.0.0.1", "[::2]", "[::ffff:808:808]", "localhost.example", "127.0.0.1.nip.io"] {
            assert!(!is_loopback_host(h), "{h}");
        }
    }

    #[test]
    fn the_same_loopback_server_ignores_name_spelling_and_scheme() {
        let app = Some("http://127.0.0.1:47217");
        assert!(same_loopback_server("http://localhost:47217/x", app));
        assert!(same_loopback_server("https://[::1]:047217/", app));
        assert!(same_loopback_server("http://127.1:47217", app));
        assert!(same_loopback_server("http://0x7f.0.0.1:47217", app));
        assert!(same_loopback_server("http://2130706433:47217", app));
        assert!(!same_loopback_server("http://127.0.0.1:47218", app));
        assert!(!same_loopback_server("http://127.0.0.1:47217", None));
        assert!(!same_loopback_server("http://example.com:47217", app));
    }

    #[test]
    fn top_level_verdicts_keep_nabla_and_non_web_schemes_out() {
        let n = nabla();
        assert_eq!(top_level_verdict("https://example.com", &n, OUTSIDE_ONLY), Verdict::Allow);
        assert_eq!(top_level_verdict("http://localhost:47217/", &n, OUTSIDE_ONLY), Verdict::App);
        assert_eq!(top_level_verdict("http://127.0.0.1:47221/pair", &n, OUTSIDE_ONLY), Verdict::App);
        assert_eq!(top_level_verdict("file:///C:/x", &n, OUTSIDE_ONLY), Verdict::Scheme);
        assert_eq!(top_level_verdict("javascript:alert(1)", &n, OUTSIDE_ONLY), Verdict::Scheme);
        assert_eq!(top_level_verdict("mailto:a@b.c", &n, OUTSIDE_ONLY), Verdict::External);
        assert_eq!(top_level_verdict("zoommtg://x", &n, OUTSIDE_ONLY), Verdict::External);
        assert_eq!(top_level_verdict("not a url", &n, OUTSIDE_ONLY), Verdict::Scheme);
        assert_eq!(top_level_verdict("https://sub.claude.ai./x", &n, &["claude.ai"]), Verdict::Outside);
        assert_eq!(top_level_verdict("https://notclaude.ai/", &n, &["claude.ai"]), Verdict::Allow);
    }

    #[test]
    fn subframes_may_use_in_page_documents_but_never_nabla() {
        let n = nabla();
        for url in ["about:blank", "about:srcdoc", "data:text/html,x", "blob:https://example.com/1", "javascript:void(0)"] {
            assert_eq!(subframe_verdict(url, &n, OUTSIDE_ONLY), Verdict::Allow, "{url}");
        }
        assert_eq!(subframe_verdict("http://localhost:47217/", &n, OUTSIDE_ONLY), Verdict::App);
        assert_eq!(subframe_verdict("file:///etc/passwd", &n, OUTSIDE_ONLY), Verdict::Scheme);
        assert_eq!(subframe_verdict("ms-settings:", &n, OUTSIDE_ONLY), Verdict::External);
    }

    #[test]
    fn typed_addresses_become_https_unless_loopback() {
        assert_eq!(parse_address("  example.com  "), Ok("https://example.com/".into()));
        assert_eq!(parse_address("example.com:8080/x"), Ok("https://example.com:8080/x".into()));
        assert_eq!(parse_address("localhost:3000"), Ok("http://localhost:3000/".into()));
        assert_eq!(parse_address("127.0.0.1:8000/a"), Ok("http://127.0.0.1:8000/a".into()));
        assert_eq!(parse_address("[::1]:8080"), Ok("http://[::1]:8080/".into()));
        assert_eq!(parse_address("HTTP://Example.COM"), Ok("http://example.com/".into()));
        assert_eq!(parse_address(""), Err(AddressError::Empty));
        assert_eq!(parse_address("   "), Err(AddressError::Empty));
        assert_eq!(parse_address("ftp://example.com"), Err(AddressError::Scheme));
        assert_eq!(parse_address("javascript:alert(1)"), Err(AddressError::Scheme));
        assert_eq!(parse_address("hello world"), Err(AddressError::Address));
        assert_eq!(parse_address("intranet"), Err(AddressError::Address));
        assert_eq!(parse_address("user@example.com"), Err(AddressError::Address));
        assert_eq!(parse_address(&format!("example.com/{}", "a".repeat(MAX_URL))), Err(AddressError::Address));
    }

    #[test]
    fn new_windows_need_an_active_page_and_sized_ones_become_popups() {
        let n = nabla();
        assert_eq!(window_open_verdict("https://accounts.google.com/x", true, &n, true, false, OUTSIDE_ONLY), WindowOpen::Popup);
        assert_eq!(window_open_verdict("https://example.com", false, &n, true, false, OUTSIDE_ONLY), WindowOpen::Tab);
        assert_eq!(window_open_verdict("https://example.com", true, &n, true, true, OUTSIDE_ONLY), WindowOpen::Tab);
        assert_eq!(window_open_verdict("about:blank", true, &n, true, false, OUTSIDE_ONLY), WindowOpen::Popup);
        assert_eq!(window_open_verdict("https://example.com", false, &n, false, false, OUTSIDE_ONLY), WindowOpen::Deny(DenyReason::Popup));
        assert_eq!(window_open_verdict("http://127.0.0.1:47217/", false, &n, true, false, OUTSIDE_ONLY), WindowOpen::Deny(DenyReason::Verdict(Verdict::App)));
    }

    #[test]
    fn app_links_open_web_tabs_except_nabla_and_non_web() {
        let n = nabla();
        assert!(app_link_opens_tab("https://example.com/docs", &n, OUTSIDE_ONLY));
        assert!(!app_link_opens_tab("http://127.0.0.1:47217/other", &n, OUTSIDE_ONLY));
        assert!(!app_link_opens_tab("http://127.0.0.1:47221/", &n, OUTSIDE_ONLY));
        assert!(!app_link_opens_tab("mailto:x@y.z", &n, OUTSIDE_ONLY));
        assert!(!app_link_opens_tab(&format!("https://example.com/{}", "a".repeat(MAX_URL)), &n, OUTSIDE_ONLY));
    }

    #[test]
    fn popups_are_clamped_to_a_small_window() {
        assert_eq!(popup_size(None, None), POPUP_DEFAULT);
        assert_eq!(popup_size(Some(10.0), Some(5000.0)), (320.0, 900.0));
        assert_eq!(popup_size(Some(500.0), Some(600.0)), (500.0, 600.0));
        assert_eq!(popup_size(Some(f64::NAN), None), POPUP_DEFAULT);
    }

    #[test]
    fn permissions_grant_only_active_clipboard_writes_and_ask_for_media() {
        assert!(permission_verdict("clipboard-sanitized-write", true));
        assert!(!permission_verdict("clipboard-sanitized-write", false));
        assert!(!permission_verdict("notifications", true));
        assert_eq!(permission_request_action("media", true, false), PermissionAction::Ask);
        assert_eq!(permission_request_action("media", true, true), PermissionAction::Deny);
        assert_eq!(permission_request_action("media", false, false), PermissionAction::Deny);
        assert_eq!(permission_request_action("geolocation", true, false), PermissionAction::Deny);
        assert_eq!(permission_request_action("clipboard-sanitized-write", true, true), PermissionAction::Allow);
    }

    #[test]
    fn prompts_name_only_web_hosts() {
        assert_eq!(prompt_host("https://Meet.Google.com/abc").as_deref(), Some("meet.google.com"));
        assert_eq!(prompt_host("data:text/html,x"), None);
        assert_eq!(prompt_host(""), None);
    }

    #[test]
    fn dialogs_from_one_origin_become_blockable_after_the_first() {
        let mut counts = HashMap::new();
        assert_eq!(dialog_gate(&mut counts, "https://a"), DialogGate::Show { blockable: false });
        assert_eq!(dialog_gate(&mut counts, "https://a"), DialogGate::Show { blockable: true });
        counts.insert("https://a".into(), -1);
        assert_eq!(dialog_gate(&mut counts, "https://a"), DialogGate::Hide);
        assert_eq!(dialog_text(&"가".repeat(10), 4), "가가가가");
        assert_eq!(dialog_text("😀😀", 3), "😀", "a surrogate pair counts as two units");
    }

    #[test]
    fn downloads_need_an_active_page_or_a_fresh_request() {
        assert!(download_verdict(true, false, false, false));
        assert!(download_verdict(false, true, true, false));
        assert!(!download_verdict(false, true, true, true));
        assert!(!download_verdict(false, true, false, false));
        assert!(!download_verdict(false, false, true, false));
        assert_eq!(download_name("C:\\Users\\x\\report\u{7}.pdf"), "report.pdf");
        assert_eq!(download_name("a/b/"), "download");
        assert_eq!(download_name(&"n".repeat(300)).len(), 200);
    }

    #[test]
    fn settings_default_to_restoring_tabs() {
        assert_eq!(parse_settings("garbage"), DEFAULT_SETTINGS);
        assert_eq!(parse_settings(r#"{"schema": 2, "restoreTabs": false}"#), DEFAULT_SETTINGS);
        assert_eq!(parse_settings(r#"{"schema": 1, "restoreTabs": false}"#), BrowserSettings { restore_tabs: false });
        assert_eq!(serialize_settings(BrowserSettings { restore_tabs: false }), "{\"restoreTabs\":false,\"schema\":1}\n");
    }

    fn key(k: &str) -> KeyInput {
        KeyInput { key: k.into(), ..KeyInput::default() }
    }

    #[test]
    fn page_keys_follow_the_shell_table() {
        let ctrl = |k: &str| KeyInput { control: true, ..key(k) };
        assert_eq!(page_key_action(&ctrl("l"), false, false), Some(PageKey::FocusAddress));
        assert_eq!(page_key_action(&ctrl("L"), false, false), Some(PageKey::FocusAddress));
        assert_eq!(page_key_action(&ctrl("r"), false, false), Some(PageKey::Reload));
        assert_eq!(page_key_action(&KeyInput { shift: true, ..ctrl("R") }, false, false), Some(PageKey::ReloadHard));
        assert_eq!(page_key_action(&key("F5"), false, false), Some(PageKey::Reload));
        assert_eq!(page_key_action(&KeyInput { shift: true, ..key("F5") }, false, false), Some(PageKey::ReloadHard));
        assert_eq!(page_key_action(&KeyInput { alt: true, ..key("ArrowLeft") }, false, false), Some(PageKey::Back));
        assert_eq!(page_key_action(&KeyInput { alt: true, ..key("ArrowRight") }, false, false), Some(PageKey::Forward));
        assert_eq!(page_key_action(&ctrl("w"), false, false), Some(PageKey::Close));
        assert_eq!(page_key_action(&KeyInput { repeat: true, ..ctrl("w") }, false, false), None);
        assert_eq!(page_key_action(&ctrl("t"), false, false), Some(PageKey::NewTab));
        assert_eq!(page_key_action(&ctrl("+"), false, false), Some(PageKey::ZoomIn));
        assert_eq!(page_key_action(&ctrl("_"), false, false), Some(PageKey::ZoomOut));
        assert_eq!(page_key_action(&ctrl("0"), false, false), Some(PageKey::ZoomReset));
        assert_eq!(page_key_action(&key("F11"), false, false), Some(PageKey::Fullscreen));
        assert_eq!(page_key_action(&key("F12"), false, false), None);
        assert_eq!(page_key_action(&key("F12"), false, true), Some(PageKey::Devtools));
        assert_eq!(page_key_action(&key("a"), false, false), None);
        assert_eq!(page_key_action(&ctrl("c"), false, false), None);
        assert_eq!(page_key_action(&KeyInput { meta: true, ..ctrl("l") }, false, false), None);
        assert_eq!(page_key_action(&KeyInput { alt: true, ..ctrl("l") }, false, false), None);
        let cmd = |k: &str| KeyInput { meta: true, ..key(k) };
        assert_eq!(page_key_action(&cmd("l"), true, false), Some(PageKey::FocusAddress));
        assert_eq!(page_key_action(&key("F11"), true, false), None);
    }

    #[test]
    fn view_bounds_round_edges_and_scale_by_zoom() {
        let r = to_view_bounds(&json!({"x": 10.4, "y": 20.5, "width": 100.2, "height": -5}), 1.0).unwrap();
        assert_eq!(r, Rect { x: 10.0, y: 21.0, width: 101.0, height: 0.0 });
        let z = to_view_bounds(&json!({"x": 10, "y": 10, "width": 100, "height": 50}), 1.5).unwrap();
        assert_eq!(z, Rect { x: 15.0, y: 15.0, width: 150.0, height: 75.0 });
        assert_eq!(to_view_bounds(&json!({"x": "1", "y": 0, "width": 1, "height": 1}), 1.0), None);
        assert_eq!(to_view_bounds(&json!({"x": -50, "y": 0, "width": 10, "height": 1}), 1.0).unwrap().x, 0.0);
    }

    #[test]
    fn views_are_taken_whole_or_not_at_all() {
        let a = "bt_0123456789abcdef";
        let b = "bt_fedcba9876543210";
        let ok = json!([{"id": a, "x": 0, "y": 0, "width": 10, "height": 10}, {"id": b, "x": 10, "y": 0, "width": 10, "height": 10}]);
        assert_eq!(parse_views(&ok, 1.0).unwrap().len(), 2);
        assert_eq!(parse_views(&json!([]), 1.0), Some(vec![]));
        let dup = json!([{"id": a, "x": 0, "y": 0, "width": 1, "height": 1}, {"id": a, "x": 0, "y": 0, "width": 1, "height": 1}]);
        assert_eq!(parse_views(&dup, 1.0), None);
        assert_eq!(parse_views(&json!([{"id": "bt_x", "x": 0, "y": 0, "width": 1, "height": 1}]), 1.0), None);
        let many: Vec<Value> = (0..17).map(|i| json!({"id": format!("bt_{i:016x}"), "x": 0, "y": 0, "width": 1, "height": 1})).collect();
        assert_eq!(parse_views(&Value::Array(many), 1.0), None);
        assert_eq!(parse_views(&json!({"id": a}), 1.0), None);
    }

    #[test]
    fn tab_files_keep_only_safe_rows() {
        let n = nabla();
        let text = json!({"schema": 1, "tabs": [
            {"id": "bt_0123456789abcdef", "url": "https://example.com/", "title": "Example"},
            {"id": "bt_0123456789abcdef", "url": "https://dup.example/", "title": "dup"},
            {"id": "bt_1111111111111111", "url": "http://localhost:47217/", "title": "app"},
            {"id": "bt_2222222222222222", "url": "file:///C:/x", "title": "file"},
            {"id": "bad", "url": "https://x.example/", "title": "bad id"},
            {"id": "bt_3333333333333333", "url": "https://ok.example/", "title": "t".repeat(300)},
        ]})
        .to_string();
        let (tabs, corrupt) = parse_tab_file(&text, &n, OUTSIDE_ONLY);
        assert!(!corrupt);
        assert_eq!(tabs.iter().map(|t| t.id.as_str()).collect::<Vec<_>>(), vec!["bt_0123456789abcdef", "bt_3333333333333333"]);
        assert_eq!(tabs[1].title.len(), MAX_TITLE);
        assert_eq!(parse_tab_file("{", &n, OUTSIDE_ONLY), (vec![], true));
        assert_eq!(parse_tab_file(r#"{"schema": 2, "tabs": []}"#, &n, OUTSIDE_ONLY), (vec![], true));
        let round = serialize_tab_file(&tabs);
        assert_eq!(parse_tab_file(&round, &n, OUTSIDE_ONLY).0, tabs);
    }

    #[test]
    fn the_web_user_agent_drops_app_tokens_and_is_idempotent() {
        let electron =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) nabla/0.4.2 Chrome/146.0.7680.65 Electron/43.7.7 Safari/537.36";
        let web = web_user_agent(electron);
        assert_eq!(web, "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36");
        assert_eq!(web_user_agent(&web), web);
        let edge = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.4370.33";
        assert_eq!(web_user_agent(edge), edge);
        assert_eq!(web_user_agent("curl/8"), "curl/8");
    }

    #[test]
    fn ids_have_their_prefix_and_sixteen_hex_digits() {
        assert!(is_tab_id("bt_0123456789abcdef"));
        assert!(!is_tab_id("bt_0123456789ABCDEF"));
        assert!(!is_tab_id("bp_0123456789abcdef"));
        assert!(is_prompt_id("bp_0123456789abcdef"));
        assert!(is_dialog_id("bg_0123456789abcdef"));
        assert!(is_download_id("bd_0123456789abcdef"));
        assert!(!is_download_id("bd_0123"));
    }
}
