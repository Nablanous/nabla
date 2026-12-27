//! 창의 제목 줄 · 바탕 색을 화면 테마(light · dark)에 맞춘다(`window:theme`). 이 셸은 운영체제의 제목 줄을 그대로 쓰므로 Windows 에서는
//! DWM 의 어두운 제목 줄(`DWMWA_USE_IMMERSIVE_DARK_MODE`)을 켜고 끈다. `desktop/src/window-theme.js` 의 판정(값은 `light` · `dark` 둘)과 같다.
use tauri::window::Color;
use tauri::{Runtime, Window};

pub const LIGHT_BG: Color = Color(0xff, 0xff, 0xff, 0xff);
pub const DARK_BG: Color = Color(0x09, 0x09, 0x09, 0xff);

/// 받는 값은 `light` · `dark` 둘이다 — 그 밖이면 false.
pub fn parse(theme: Option<&str>) -> Option<bool> {
    match theme {
        Some("dark") => Some(true),
        Some("light") => Some(false),
        _ => None,
    }
}

pub fn apply<R: Runtime>(window: &Window<R>, dark: bool) {
    let _ = window.set_background_color(Some(if dark { DARK_BG } else { LIGHT_BG }));
    #[cfg(windows)]
    if let Ok(hwnd) = window.hwnd() {
        set_dark_title_bar(hwnd.0 as isize, dark);
    }
}

#[cfg(windows)]
pub fn set_dark_title_bar(hwnd: isize, dark: bool) {
    use windows::core::BOOL;
    use windows::Win32::Foundation::HWND;
    use windows::Win32::Graphics::Dwm::{DwmSetWindowAttribute, DWMWA_USE_IMMERSIVE_DARK_MODE};
    let value = BOOL::from(dark);
    // SAFETY: 값의 주소와 크기를 맞춰 넘긴다.
    unsafe {
        let _ = DwmSetWindowAttribute(
            HWND(hwnd as *mut std::ffi::c_void),
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            std::ptr::from_ref(&value).cast(),
            std::mem::size_of::<BOOL>() as u32,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_light_and_dark_are_themes() {
        assert_eq!(parse(Some("dark")), Some(true));
        assert_eq!(parse(Some("light")), Some(false));
        assert_eq!(parse(Some("Dark")), None);
        assert_eq!(parse(None), None);
    }
}
