//! 창의 키(D148) — 확대 · 축소 · 전체 화면과 개발 실행의 DevTools 를 셸이 직접 받는다. 그 밖의 키는 그대로 페이지(터미널 포함)로 간다 —
//! 새로고침(Ctrl+R) · 닫기(Ctrl+W) 가속기는 없다. `desktop/src/keys.js` 의 Rust 판이고, WebView2 의 가속기 키 사건을 Electron 의 키 이름으로
//! 옮기는 표(`key_name`)를 더했다.
use crate::browser::policy::KeyInput;

pub const ZOOM_STEP: f64 = 0.5;
pub const ZOOM_MIN: f64 = -4.0;
pub const ZOOM_MAX: f64 = 5.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AppKey {
    ZoomIn,
    ZoomOut,
    ZoomReset,
    Fullscreen,
    Devtools,
}

pub fn key_action(input: &KeyInput, mac: bool, dev: bool) -> Option<AppKey> {
    let modifier = if mac { input.meta } else { input.control };
    let key = input.key.as_str();
    if key == "F11" && !modifier && !input.alt && !mac {
        return Some(AppKey::Fullscreen);
    }
    if dev && key == "F12" && !modifier && !input.alt {
        return Some(AppKey::Devtools);
    }
    if !modifier || input.alt {
        return None;
    }
    match key {
        "=" | "+" => Some(AppKey::ZoomIn),
        "-" | "_" => Some(AppKey::ZoomOut),
        "0" => Some(AppKey::ZoomReset),
        _ => None,
    }
}

/// 확대 단계(Electron 의 zoomLevel — 한 단계가 1.2 배)의 다음 값.
pub fn next_zoom(level: f64, action: AppKey) -> f64 {
    let now = if level.is_finite() { level } else { 0.0 };
    match action {
        AppKey::ZoomReset => 0.0,
        AppKey::ZoomIn => (now + ZOOM_STEP).min(ZOOM_MAX),
        AppKey::ZoomOut => (now - ZOOM_STEP).max(ZOOM_MIN),
        _ => now,
    }
}

/// WebView2 는 배율(factor)로 확대를 쥔다 — 단계와 배율을 서로 옮긴다.
pub fn zoom_factor(level: f64) -> f64 {
    1.2f64.powf(level)
}

pub fn zoom_level(factor: f64) -> f64 {
    if factor.is_finite() && factor > 0.0 {
        factor.ln() / 1.2f64.ln()
    } else {
        0.0
    }
}

/// Windows 의 가상 키 코드 → Electron 의 키 이름(셸의 키 표가 보는 것만).
pub fn key_name(vk: u32, shift: bool) -> Option<String> {
    let name = match vk {
        0x30..=0x39 => char::from_u32(vk)?.to_string(),
        0x41..=0x5a => {
            let c = char::from_u32(vk)?;
            if shift {
                c.to_string()
            } else {
                c.to_ascii_lowercase().to_string()
            }
        }
        0x60 => "0".into(),
        0x6b => "+".into(),
        0x6d => "-".into(),
        0xbb => (if shift { "+" } else { "=" }).into(),
        0xbd => (if shift { "_" } else { "-" }).into(),
        0x25 => "ArrowLeft".into(),
        0x27 => "ArrowRight".into(),
        0x70..=0x7b => format!("F{}", vk - 0x6f),
        _ => return None,
    };
    Some(name)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ctrl(k: &str) -> KeyInput {
        KeyInput { key: k.into(), control: true, ..KeyInput::default() }
    }

    #[test]
    fn the_shell_takes_zoom_fullscreen_and_dev_tools_only() {
        assert_eq!(key_action(&ctrl("="), false, false), Some(AppKey::ZoomIn));
        assert_eq!(key_action(&ctrl("+"), false, false), Some(AppKey::ZoomIn));
        assert_eq!(key_action(&ctrl("-"), false, false), Some(AppKey::ZoomOut));
        assert_eq!(key_action(&ctrl("0"), false, false), Some(AppKey::ZoomReset));
        assert_eq!(key_action(&ctrl("r"), false, false), None, "reload stays with the page (terminal TUI)");
        assert_eq!(key_action(&ctrl("w"), false, false), None);
        let plain = |k: &str| KeyInput { key: k.into(), ..KeyInput::default() };
        assert_eq!(key_action(&plain("F11"), false, false), Some(AppKey::Fullscreen));
        assert_eq!(key_action(&plain("F12"), false, false), None);
        assert_eq!(key_action(&plain("F12"), false, true), Some(AppKey::Devtools));
        assert_eq!(key_action(&KeyInput { alt: true, ..ctrl("=") }, false, false), None);
    }

    #[test]
    fn zoom_steps_are_clamped_and_round_trip_through_the_factor() {
        assert_eq!(next_zoom(0.0, AppKey::ZoomIn), 0.5);
        assert_eq!(next_zoom(5.0, AppKey::ZoomIn), 5.0);
        assert_eq!(next_zoom(-4.0, AppKey::ZoomOut), -4.0);
        assert_eq!(next_zoom(f64::NAN, AppKey::ZoomOut), -0.5);
        assert_eq!(next_zoom(3.0, AppKey::ZoomReset), 0.0);
        assert!((zoom_factor(1.0) - 1.2).abs() < 1e-9);
        assert!((zoom_level(zoom_factor(2.5)) - 2.5).abs() < 1e-9);
        assert_eq!(zoom_level(0.0), 0.0);
    }

    #[test]
    fn virtual_keys_map_to_electron_key_names() {
        assert_eq!(key_name(0x4c, false).as_deref(), Some("l"));
        assert_eq!(key_name(0x52, true).as_deref(), Some("R"));
        assert_eq!(key_name(0xbb, false).as_deref(), Some("="));
        assert_eq!(key_name(0xbb, true).as_deref(), Some("+"));
        assert_eq!(key_name(0xbd, true).as_deref(), Some("_"));
        assert_eq!(key_name(0x74, false).as_deref(), Some("F5"));
        assert_eq!(key_name(0x7b, false).as_deref(), Some("F12"));
        assert_eq!(key_name(0x25, false).as_deref(), Some("ArrowLeft"));
        assert_eq!(key_name(0x10, false), None);
    }
}
