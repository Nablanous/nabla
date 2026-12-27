// 창 앱이다 — 설치본은 콘솔 창을 띄우지 않는다(개발 실행은 로그를 보려고 둔다).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    nabla_desktop::run();
}
