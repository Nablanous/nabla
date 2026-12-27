//! 앱 창의 이동 문(D148 · D193) — `desktop/src/navigation.js` 의 판정을 옮겼다.
//!
//! 주 프레임은 앱 문서 하나에 머문다. 링크 · location 바꾸기 · 서버 리다이렉트가 앱 문서 밖으로 가면 막고 웹 칸으로 연다(D193). 셸이 띄운
//! 상태 줄(`data:` 문서)만 따로 받는다 — Chromium 은 페이지가 연 최상위 `data:` 이동을 스스로 막으므로 그 주소는 셸만 연다.
//!
//! 하위 프레임은 판정하지 않는다. Chat 은 앱 문서 안의 네이티브 런타임이라(D685 M3) 엔진 출처에 묶어 둘 프레임이 없다.
use crate::security::is_app_document;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MainAction {
    Allow,
    /// 막고 웹 칸으로(판정은 웹 칸 모듈의 `app_link_opens_tab` 이 한 번 더 한다)
    Tab,
}

/// 주 프레임 이동의 판정 — 앱 문서이거나 셸이 지금 띄운 상태 줄이면 둔다. 창을 막 만든 때(앱 출처를 알기 전)의 빈 문서도 둔다 — 셸이 곧
/// 상태 줄로 바꾼다. 앱이 뜬 뒤의 `about:blank` 이동은 다른 주소처럼 막는다.
pub fn main_frame_action(url: &str, app_origin: Option<&str>, status_page: Option<&str>) -> MainAction {
    let blank_before_app = app_origin.is_none() && url == "about:blank";
    if blank_before_app || is_app_document(url, app_origin) || status_page.is_some_and(|page| page == url) {
        MainAction::Allow
    } else {
        MainAction::Tab
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: Option<&str> = Some("http://127.0.0.1:47217");

    #[test]
    fn the_main_frame_stays_on_the_app_document_or_the_shell_status_page() {
        let status = "data:text/html;charset=utf-8,%3C!doctype%20html%3E";
        assert_eq!(main_frame_action("http://127.0.0.1:47217/#nabla-token=x", APP, None), MainAction::Allow);
        assert_eq!(main_frame_action(status, APP, Some(status)), MainAction::Allow);
        assert_eq!(main_frame_action("data:text/html,other", APP, Some(status)), MainAction::Tab);
        assert_eq!(main_frame_action("http://127.0.0.1:47217/docs", APP, None), MainAction::Tab);
        assert_eq!(main_frame_action("https://example.com/", APP, None), MainAction::Tab);
        assert_eq!(main_frame_action("http://127.0.0.1:47217/", None, None), MainAction::Tab, "before the backend there is no app document");
        assert_eq!(main_frame_action("about:blank", None, None), MainAction::Allow, "the fresh window's blank document");
        assert_eq!(main_frame_action("about:blank", APP, None), MainAction::Tab, "after the app loads a blank page is refused");
    }
}
