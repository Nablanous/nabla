//! 셸이 쓰는 자리(D145) — 설치 폴더(코드)와 데이터 뿌리(사용자 것)를 가른다. `desktop/src/layout.js` 의 Rust 판이다.
//!
//! 설치 폴더는 업데이트마다 통째로 바뀌고, 데이터 뿌리는 그 밖(`%LOCALAPPDATA%\<데이터 폴더>\data`)에 둔다. 데이터 폴더 이름은 빌드가 구운
//! 정체성에서 온다(릴리스 `Nabla`, 시험 `Nabla Test`, 개발 `Nabla Dev`) — 시험 설치가 실제 사용자 데이터에 닿지 않는다. 설치본의 코드 자리는
//! Electron 설치본과 같은 꼴(`<실행 파일 폴더>\resources\{python,app,engine}`)이라 스테이징 스크립트의 산출물을 그대로 쓴다.
use std::path::{Path, PathBuf};

use serde::Deserialize;
use sha2::{Digest, Sha256};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Flavor {
    Release,
    Test,
    Dev,
}

impl Flavor {
    pub fn as_str(self) -> &'static str {
        match self {
            Flavor::Release => "release",
            Flavor::Test => "test",
            Flavor::Dev => "dev",
        }
    }
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct Publish {
    pub provider: String,
    pub owner: Option<String>,
    pub repo: Option<String>,
    pub url: Option<String>,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct EnginePin {
    pub manifest_sha256: Option<String>,
}

/// 빌드가 구운 정체성 — `build.rs` 의 `NABLA_IDENTITY` 한 줄.
#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct Identity {
    pub flavor: Flavor,
    pub product_name: String,
    pub app_id: Option<String>,
    pub data_folder: String,
    pub port: u16,
    pub engine_port: u16,
    pub publish: Option<Publish>,
    pub engine_layer: Option<EnginePin>,
}

impl Identity {
    pub fn compiled() -> Identity {
        Identity::parse(env!("NABLA_IDENTITY")).expect("the identity baked by build.rs parses")
    }

    pub fn parse(text: &str) -> Result<Identity, String> {
        let id: Identity = serde_json::from_str(text).map_err(|e| e.to_string())?;
        if id.data_folder.trim().is_empty() || id.port == 0 {
            return Err("the identity has no data folder or port".into());
        }
        Ok(id)
    }

    /// 설치본인가 — 개발 실행만 레포를 코드로 쓴다(Electron 의 `app.isPackaged`).
    pub fn packaged(&self) -> bool {
        self.flavor != Flavor::Dev
    }

    /// Tauri 의 식별자 — 단일 인스턴스 열쇠와 Tauri 자신의 자리가 이것으로 갈린다. 개발 실행은 appId 가 없어 고정 이름을 쓴다.
    pub fn tauri_identifier(&self) -> String {
        self.app_id.clone().unwrap_or_else(|| "local.nabla.desktop.dev".to_owned())
    }
}

/// 작업 표시줄 · 시작 메뉴 · 알림이 이 앱을 알아보는 이름(AppUserModelID, D665). Windows 의 제한(128자 이하, 공백 없음)과 appId 의 역도메인
/// 꼴을 함께 잰다. 개발 실행과 appId 가 없거나 꼴이 틀린 정체성은 None.
pub fn app_user_model_id(id: &Identity, windows: bool) -> Option<String> {
    let app_id = id.app_id.as_deref()?;
    if !windows || app_id.is_empty() || app_id.len() > 128 {
        return None;
    }
    let mut chars = app_id.chars();
    let first_ok = chars.next().is_some_and(|c| c.is_ascii_alphanumeric());
    let rest_ok = chars.all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-');
    (first_ok && rest_ok).then(|| app_id.to_owned())
}

/// 코드 자리 — 파이썬 · 앱 폴더 · 화면 묶음 · 씨앗 · 채팅 엔진 층과 그 층을 믿는 값 · 시험 스위치 · 네이티브 백엔드.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodeLayout {
    pub python: PathBuf,
    pub app_dir: PathBuf,
    pub dist: PathBuf,
    pub seed: PathBuf,
    pub engine: Option<PathBuf>,
    pub engine_digest: Option<String>,
    pub test_switch: bool,
    pub backend_bin: Option<PathBuf>,
}

const ENGINE_MANIFEST: &str = ".nabla-engine.json";
pub const TEST_ROOT_ENV: &str = "NABLA_DESKTOP_TEST_ROOT";
pub const BACKEND_BIN_ENV: &str = "NABLA_BACKEND_BIN";

fn is_hex64(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// 채팅 엔진 층(D659)은 매니페스트가 있을 때만 있는 것으로 본다.
pub fn engine_layer(dir: &Path) -> Option<PathBuf> {
    dir.join(ENGINE_MANIFEST).is_file().then(|| dir.to_path_buf())
}

/// 엔진 층과 그 층을 믿는 값(D659 의 층 묶기, R2 P2). 설치본은 빌드가 구운 값이고(없는 정체성은 엔진을 싣지 않는 판이다), 개발 실행은 스테이징한
/// 매니페스트를 그대로 잰다(개발자의 트리다).
pub fn engine_trust(packaged: bool, pin: Option<&EnginePin>, dir: &Path) -> (Option<PathBuf>, Option<String>) {
    if packaged {
        let Some(pin) = pin else { return (None, None) };
        let digest = pin.manifest_sha256.as_deref().filter(|d| is_hex64(d)).map(str::to_owned);
        return (engine_layer(dir), digest);
    }
    let Some(layer) = engine_layer(dir) else { return (None, None) };
    let digest = std::fs::read(layer.join(ENGINE_MANIFEST)).ok().map(|bytes| hex(&Sha256::digest(bytes)));
    (Some(layer), digest)
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// 코드 자리를 정한다. `exe_dir` 은 실행 파일의 폴더, `repo` 는 개발 실행의 레포 뿌리, `env` 는 셸이 받은 환경을 읽는 함수다.
pub fn code_layout(id: &Identity, exe_dir: &Path, repo: &Path, env: &dyn Fn(&str) -> Option<String>) -> CodeLayout {
    let mut code = if id.packaged() {
        let res = exe_dir.join("resources");
        let (engine, engine_digest) = engine_trust(true, id.engine_layer.as_ref(), &res.join("engine"));
        let staged_bin = res.join("nablad").join(if cfg!(windows) { "nablad.exe" } else { "nablad" });
        CodeLayout {
            python: res.join("python").join("python.exe"),
            app_dir: res.join("app"),
            dist: res.join("app").join("frontend").join("dist"),
            seed: res.join("app").join("seed"),
            engine,
            engine_digest,
            // 시험 손잡이의 문은 둘 다여야 열린다 — 스위치 자원과 빌드가 구운 정체성
            test_switch: res.join("test-switch.json").is_file() && id.flavor == Flavor::Test,
            backend_bin: staged_bin.is_file().then_some(staged_bin),
        }
    } else {
        let (engine, engine_digest) = engine_trust(false, None, &repo.join("desktop").join("staging").join("engine"));
        let python = if cfg!(windows) { repo.join(".venv").join("Scripts").join("python.exe") } else { repo.join(".venv").join("bin").join("python") };
        CodeLayout {
            python,
            app_dir: repo.to_path_buf(),
            dist: repo.join("frontend").join("dist"),
            seed: repo.join("desktop").join("staging").join("app").join("seed"),
            engine,
            engine_digest,
            test_switch: false,
            backend_bin: None,
        }
    };
    // 네이티브 백엔드(nablad)를 env 로 고르는 길은 개발 실행과 시험 스위치가 열린 설치본에만 있다 — 릴리스판에는 이 손잡이가 없다.
    if id.flavor == Flavor::Dev || code.test_switch {
        if let Some(bin) = env(BACKEND_BIN_ENV).map(PathBuf::from) {
            if bin.is_absolute() && bin.is_file() {
                code.backend_bin = Some(bin);
            }
        }
    }
    code
}

/// 격리 인수 실행의 손잡이(D659) — 시험 스위치가 있고 값이 절대 경로일 때만 받는다.
pub fn test_root(code: &CodeLayout, env: &dyn Fn(&str) -> Option<String>) -> Option<PathBuf> {
    if !code.test_switch {
        return None;
    }
    let dir = PathBuf::from(env(TEST_ROOT_ENV)?);
    if !dir.is_absolute() {
        return None;
    }
    Some(std::path::absolute(&dir).unwrap_or(dir))
}

/// 셸 상태와 사용자 데이터의 자리 — userData(셸의 작은 파일), 데이터 뿌리, 웹 탭 프로필, 엔진 홈, 앱 창의 WebView2 데이터, 받은 업데이트.
/// 앱 창의 WebView2 데이터는 Roaming 이 아니라 데이터 뿌리의 형제(…\shell)다 — 커지는 캐시를 로밍 프로필에 두지 않는다.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Paths {
    pub user_data: PathBuf,
    pub data_root: PathBuf,
    pub browser_profile: PathBuf,
    pub engine_home: PathBuf,
    pub shell_webview: PathBuf,
    pub updater_cache: PathBuf,
    pub scratch: Option<PathBuf>,
}

impl Paths {
    pub fn resolve(id: &Identity, scratch: Option<PathBuf>, env: &dyn Fn(&str) -> Option<String>) -> Paths {
        let home = env("USERPROFILE").or_else(|| env("HOME")).map(PathBuf::from).unwrap_or_default();
        let absolute = |key: &str| env(key).map(PathBuf::from).filter(|p| p.is_absolute());
        let (local_base, roaming_base) = match &scratch {
            Some(root) => (root.join("Local"), root.join("Roaming")),
            None => (
                absolute("LOCALAPPDATA").unwrap_or_else(|| home.join("AppData").join("Local")),
                absolute("APPDATA").unwrap_or_else(|| home.join("AppData").join("Roaming")),
            ),
        };
        let folder = local_base.join(&id.data_folder);
        Paths {
            user_data: roaming_base.join(&id.data_folder),
            data_root: folder.join("data"),
            browser_profile: folder.join("browser"),
            engine_home: folder.join("engine"),
            shell_webview: folder.join("shell"),
            updater_cache: folder.join("updater"),
            scratch,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn ident(flavor: &str, app_id: Option<&str>) -> Identity {
        let doc = serde_json::json!({
            "flavor": flavor, "productName": "Nabla Test", "appId": app_id, "dataFolder": "Nabla Test",
            "port": 47218, "enginePort": 47222, "publish": {"provider": "generic", "url": "http://127.0.0.1:47219/"},
        });
        Identity::parse(&doc.to_string()).unwrap()
    }

    fn env_of(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let map: HashMap<String, String> = pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        move |k: &str| map.get(k).cloned()
    }

    #[test]
    fn the_compiled_identity_is_the_dev_one_in_plain_builds() {
        let id = Identity::compiled();
        assert!(id.port > 0 && !id.data_folder.is_empty());
        if std::env::var("NABLA_DESKTOP_FLAVOR").is_err() {
            assert_eq!(id.flavor, Flavor::Dev);
            assert_eq!((id.port, id.engine_port, id.data_folder.as_str()), (47220, 47223, "Nabla Dev"));
            assert_eq!(id.tauri_identifier(), "local.nabla.desktop.dev");
        }
    }

    #[test]
    fn identity_rejects_a_missing_data_folder() {
        let bad = r#"{"flavor":"test","productName":"x","appId":null,"dataFolder":" ","port":1,"enginePort":2,"publish":null}"#;
        assert!(Identity::parse(bad).is_err());
    }

    #[test]
    fn aumid_follows_the_app_id_on_windows_only() {
        assert_eq!(app_user_model_id(&ident("test", Some("local.nabla.desktop.test")), true).as_deref(), Some("local.nabla.desktop.test"));
        assert_eq!(app_user_model_id(&ident("test", Some("local.nabla.desktop.test")), false), None);
        assert_eq!(app_user_model_id(&ident("dev", None), true), None);
        assert_eq!(app_user_model_id(&ident("test", Some("has space")), true), None);
        assert_eq!(app_user_model_id(&ident("test", Some(".leading")), true), None);
        assert_eq!(app_user_model_id(&ident("test", Some(&"a".repeat(129))), true), None);
    }

    #[test]
    fn paths_follow_the_data_folder_and_the_scratch_root() {
        let env = env_of(&[("LOCALAPPDATA", r"C:\Users\u\AppData\Local"), ("APPDATA", r"C:\Users\u\AppData\Roaming")]);
        let p = Paths::resolve(&ident("test", None), None, &env);
        if cfg!(windows) {
            assert_eq!(p.data_root, PathBuf::from(r"C:\Users\u\AppData\Local\Nabla Test\data"));
            assert_eq!(p.browser_profile, PathBuf::from(r"C:\Users\u\AppData\Local\Nabla Test\browser"));
            assert_eq!(p.engine_home, PathBuf::from(r"C:\Users\u\AppData\Local\Nabla Test\engine"));
            assert_eq!(p.user_data, PathBuf::from(r"C:\Users\u\AppData\Roaming\Nabla Test"));
        }
        let scratch = std::env::temp_dir().join("nabla-scratch");
        let s = Paths::resolve(&ident("test", None), Some(scratch.clone()), &env);
        assert_eq!(s.data_root, scratch.join("Local").join("Nabla Test").join("data"));
        assert_eq!(s.user_data, scratch.join("Roaming").join("Nabla Test"));
    }

    #[test]
    fn the_test_root_needs_the_switch_and_an_absolute_path() {
        let tmp = std::env::temp_dir();
        let mut code = code_layout(&ident("dev", None), &tmp, &tmp, &env_of(&[]));
        let abs = tmp.join("root").to_string_lossy().to_string();
        assert_eq!(test_root(&code, &env_of(&[(TEST_ROOT_ENV, &abs)])), None);
        code.test_switch = true;
        assert_eq!(test_root(&code, &env_of(&[(TEST_ROOT_ENV, "relative\\dir")])), None);
        assert_eq!(test_root(&code, &env_of(&[(TEST_ROOT_ENV, &abs)])), Some(tmp.join("root")));
    }

    #[test]
    fn engine_trust_needs_the_baked_value_when_packaged() {
        let dir = std::env::temp_dir().join(format!("nabla-engine-trust-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(engine_trust(true, None, &dir), (None, None));
        assert_eq!(engine_trust(false, None, &dir), (None, None));
        std::fs::write(dir.join(ENGINE_MANIFEST), b"{\"version\":\"1\"}").unwrap();
        let good = EnginePin { manifest_sha256: Some("a".repeat(64)) };
        assert_eq!(engine_trust(true, Some(&good), &dir), (Some(dir.clone()), Some("a".repeat(64))));
        let bad = EnginePin { manifest_sha256: Some("XYZ".into()) };
        assert_eq!(engine_trust(true, Some(&bad), &dir), (Some(dir.clone()), None));
        let (layer, digest) = engine_trust(false, None, &dir);
        assert_eq!(layer, Some(dir.clone()));
        assert_eq!(digest.unwrap(), hex(&Sha256::digest(b"{\"version\":\"1\"}")));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_backend_binary_switch_is_closed_on_packaged_builds_without_the_test_switch() {
        let tmp = std::env::temp_dir();
        let bin = std::env::current_exe().unwrap();
        let env = env_of(&[(BACKEND_BIN_ENV, bin.to_str().unwrap())]);
        assert_eq!(code_layout(&ident("dev", None), &tmp, &tmp, &env).backend_bin, Some(bin.clone()));
        assert_eq!(code_layout(&ident("release", None), &tmp, &tmp, &env).backend_bin, None);
        let relative = env_of(&[(BACKEND_BIN_ENV, "nablad.exe")]);
        assert_eq!(code_layout(&ident("dev", None), &tmp, &tmp, &relative).backend_bin, None);
    }

    #[test]
    fn packaged_layout_mirrors_the_electron_resources_tree() {
        let exe = PathBuf::from(if cfg!(windows) { r"C:\Program Files\Nabla" } else { "/opt/nabla" });
        let code = code_layout(&ident("release", None), &exe, &exe, &env_of(&[]));
        assert_eq!(code.python, exe.join("resources").join("python").join("python.exe"));
        assert_eq!(code.dist, exe.join("resources").join("app").join("frontend").join("dist"));
        assert!(!code.test_switch);
        assert_eq!(code.engine, None);
    }
}
