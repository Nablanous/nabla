//! Nabla 데스크톱 셸(Tauri) — 백엔드 감독 · 창 · 업데이터 · Chat 의 웹 탭(D145 · D188). Electron 셸(`desktop/src`)과 같은 계약을 지킨다:
//! 화면은 `window.nabla.desktop` 하나만 보고, 그 브리지의 채널 이름 · 꼴 · 보낸 쪽 문(D148)이 같다.
use std::path::PathBuf;
use std::sync::Arc;

pub mod backend;
pub mod browser;
pub mod engine;
pub mod env;
pub mod http;
pub mod ipc;
pub mod job_object;
pub mod keep_awake;
pub mod keys;
pub mod layout;
pub mod logger;
pub mod main_window;
pub mod native_dialog;
pub mod navigation;
pub mod permissions;
pub mod port;
pub mod quit;
pub mod release_notes;
pub mod security;
pub mod shell;
pub mod text;
pub mod unsaved;
pub mod update_core;
pub mod updater;
pub mod window_theme;

/// 앱 문서를 싣는 주 웹뷰의 이름표 — IPC 권한(백엔드가 뜬 뒤 `Shell` 이 그 출처 하나에만 주는 런타임 권한)과 보낸 쪽 문(`security::is_app_sender`)이
/// 이 이름 하나를 본다.
pub const MAIN_WEBVIEW: &str = "main";
/// 앱 창의 이름표 — 웹 칸의 뷰는 이 창의 자식 웹뷰다.
pub const MAIN_WINDOW: &str = "nabla";

static STARTED: std::sync::OnceLock<std::time::Instant> = std::sync::OnceLock::new();

/// 프로세스가 셸 코드에 들어선 뒤 지난 밀리초 — 기동 측정(scripts/build.mjs --measure)이 로그에서 읽는다.
pub fn startup_ms() -> u64 {
    STARTED.get().map_or(0, |t| t.elapsed().as_millis() as u64)
}

/// 작업 표시줄 · 시작 메뉴 · 알림의 이름을 설치 프로그램이 바로가기에 적은 appId 와 맞춘다(D665). 창이 뜨기 전에 건다.
#[cfg(windows)]
fn set_app_user_model_id(aumid: &str) {
    use windows::core::HSTRING;
    use windows::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID;
    // SAFETY: 이 프로세스의 표시 이름 하나를 바꾼다.
    unsafe {
        let _ = SetCurrentProcessExplicitAppUserModelID(&HSTRING::from(aumid));
    }
}

/// 개발 실행의 레포 뿌리 — 빌드한 크레이트(`desktop-tauri/src-tauri`)의 두 칸 위다.
fn repo_root() -> PathBuf {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest.join("..").join("..");
    std::path::absolute(&root).unwrap_or(root)
}

pub fn run() {
    let _ = STARTED.set(std::time::Instant::now());
    let id = layout::Identity::compiled();
    #[cfg(windows)]
    if let Some(aumid) = layout::app_user_model_id(&id, true) {
        set_app_user_model_id(&aumid);
    }
    let exe_dir = std::env::current_exe().ok().and_then(|p| p.parent().map(PathBuf::from)).unwrap_or_default();
    let env = |key: &str| std::env::var(key).ok();
    let code = layout::code_layout(&id, &exe_dir, &repo_root(), &env);
    let scratch = layout::test_root(&code, &env);
    let paths = layout::Paths::resolve(&id, scratch, &env);

    let mut context = tauri::generate_context!();
    // 단일 인스턴스의 열쇠는 Tauri 식별자다 — 격리 인수 실행(스크래치 뿌리)은 설치본과 다른 열쇠를 쓴다(Electron 판의 userData 열쇠와 같은 결)
    let identifier = match &paths.scratch {
        Some(root) => {
            let digest = sha2::Sha256::digest(root.to_string_lossy().as_bytes());
            format!("{}.r{}", id.tauri_identifier(), &layout::hex(&digest)[..12])
        }
        None => id.tauri_identifier(),
    };
    context.config_mut().identifier = identifier;
    context.config_mut().product_name = Some(id.product_name.clone());
    let title = id.product_name.clone();
    let logs = paths.data_root.join("logs");

    let built = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            if let Some(shell) = tauri::Manager::try_state::<Arc<shell::Shell>>(app) {
                shell.second_instance();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![ipc::nabla_ipc])
        .setup(move |app| {
            let shell = shell::Shell::new(app.handle().clone(), id, code, paths);
            tauri::Manager::manage(app, shell.clone());
            // 백엔드 기동을 먼저 걸어 WebView2 창을 만드는 동안 겹친다. 창 만들기가 실패하면 걸어 둔 백엔드를 회수한 뒤 오류를 올린다.
            let launch = shell.start_launch();
            if let Err(err) = main_window::create(&shell) {
                shell.abort_launch(launch);
                return Err(err.into());
            }
            tauri::async_runtime::spawn(shell.boot(launch));
            Ok(())
        })
        .build(context);
    let app = match built {
        Ok(app) => app,
        Err(err) => {
            // GUI 실행 파일의 stderr 는 아무 데도 안 간다 — Electron 판의 `dialog.showErrorBox` 처럼 사유와 로그 자리를 보인다
            let detail = format!("{err}\n\nLogs: {}", logs.display());
            let spec = native_dialog::notice(unsaved::DialogKind::Error, "Nabla could not start", &detail);
            native_dialog::show_blocking(None, &native_dialog::MessageBox { title, spec, checkbox: None });
            std::process::exit(1);
        }
    };
    app.run(|handle, event| {
        if let tauri::RunEvent::ExitRequested { api, .. } = event {
            if let Some(shell) = tauri::Manager::try_state::<Arc<shell::Shell>>(handle) {
                shell.on_exit_requested(&api);
            }
        }
    });
}

use sha2::Digest as _;
