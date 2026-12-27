//! Chat 의 웹 탭(D188 · D189 · D192 · D196) — 판정은 `policy`, 프로필 폴더는 `profile`, 칸은 `tabs`, Tauri 밖의 웹뷰(환경 · 컨트롤러)는 `host`,
//! WebView2 의 사건은 `webview2` 다.
pub mod host;
pub mod policy;
pub mod profile;
pub mod tabs;
pub mod webview2;
