//! 앱 창의 권한 요청(S18) — 앱 문서의 알림과 클립보드 쓰기만 허락한다. `desktop/src/permissions.js` 의 Rust 판이다.
//!
//! WebView2 에는 클립보드 쓰기 권한이 따로 없다(포커스된 문서의 쓰기는 묻지 않고 된다). 그래서 앱 창이 실제로 받는 요청 가운데 허락하는 것은
//! 앱 출처의 알림(D156) 하나이고, 나머지(카메라 · 마이크 · 위치 · 클립보드 읽기 · 장치 …)는 모두 거절한다. 판정 자체는 Electron 판과
//! 같은 이름표로 남겨 두어 두 셸의 표가 갈라지지 않게 한다. Chat 은 앱 문서 안의 네이티브 런타임이라(D685 M3) 엔진 출처 프레임의 예외가 없다.
use url::Url;

pub const ALLOWED: [&str; 2] = ["clipboard-sanitized-write", "notifications"];

fn origin_of(url: &str) -> Option<String> {
    let origin = Url::parse(url).ok()?.origin();
    origin.is_tuple().then(|| origin.ascii_serialization())
}

pub fn permitted(permission: &str, requesting_url: &str, app_origin: Option<&str>) -> bool {
    let Some(app_origin) = app_origin else { return false };
    let Some(origin) = origin_of(requesting_url) else { return false };
    ALLOWED.contains(&permission) && origin == app_origin
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP: &str = "http://127.0.0.1:47217";

    #[test]
    fn the_app_document_gets_notifications_and_clipboard_writes_only() {
        assert!(permitted("notifications", "http://127.0.0.1:47217/", Some(APP)));
        assert!(permitted("clipboard-sanitized-write", "http://127.0.0.1:47217/x", Some(APP)));
        assert!(!permitted("media", "http://127.0.0.1:47217/", Some(APP)));
        assert!(!permitted("notifications", "http://localhost:47217/", Some(APP)));
        assert!(!permitted("notifications", "data:text/html,x", Some(APP)));
        assert!(!permitted("notifications", "http://127.0.0.1:47217/", None));
    }

    #[test]
    fn the_engine_origin_gets_nothing() {
        for permission in ALLOWED {
            assert!(!permitted(permission, "http://127.0.0.1:47221/c", Some(APP)), "{permission}");
        }
    }
}
