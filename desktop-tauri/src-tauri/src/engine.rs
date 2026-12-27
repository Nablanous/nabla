//! 셸이 보는 채팅 엔진(D659). `desktop/src/engine.js` 의 Rust 판이다.
//!
//! 엔진은 백엔드가 감독한다(관리 모드). 셸은 감독이 엔진이 준비될 때 쓰고 멈출 때 지우는 `<데이터 뿌리>\engine.json` 에서 엔진의 출처와 PID 만
//! 읽는다 — 출처는 웹 칸의 판정에(앱 출처처럼 웹 칸의 어느 프레임에서도 열지 않는다, D189), PID 는 업데이트 설치 앞의 기다림에 쓴다. 앱 창에는
//! 엔진 출처의 프레임이 없다 — Chat 은 앱 문서 안의 네이티브 런타임이고 앱 출처의 `/api/runtime` 으로 엔진에 닿는다(D685 M3). 엔진의 판은 엔진
//! 층의 매니페스트(`.nabla-engine.json`)에서 읽는다.
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::Value;

pub const STATE_FILE: &str = "engine.json";
pub const MANIFEST: &str = ".nabla-engine.json";
const MAX_STATE: usize = 64 * 1024;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EngineState {
    pub origin: String,
    pub port: u16,
    pub pid: Option<u32>,
}

/// 감독은 엔진을 127.0.0.1 하나에만 묶고 출처를 `http://127.0.0.1:<포트>` 꼴로 적는다 — 다른 꼴은 엔진이 아니다.
fn state_port(origin: &str) -> Option<u16> {
    let digits = origin.strip_prefix("http://127.0.0.1:")?;
    if digits.is_empty() || digits.len() > 5 || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    digits.parse::<u32>().ok().and_then(|p| u16::try_from(p).ok()).filter(|p| *p >= 1)
}

/// 상태 파일의 글 → 엔진의 출처 · 포트 · PID. 출처가 감독의 꼴이 아니거나 포트 칸과 어긋나면 엔진이 없는 것이다. PID 가 틀린 꼴이면 출처만 쓴다.
pub fn parse_state(text: &str) -> Option<EngineState> {
    if text.len() > MAX_STATE {
        return None;
    }
    let doc: Value = serde_json::from_str(text).ok()?;
    let obj = doc.as_object()?;
    let port = state_port(obj.get("origin")?.as_str()?)?;
    if let Some(declared) = obj.get("port") {
        if declared.as_u64() != Some(u64::from(port)) {
            return None;
        }
    }
    let pid = obj.get("pid").and_then(Value::as_u64).and_then(|p| u32::try_from(p).ok()).filter(|p| *p > 0);
    Some(EngineState { origin: format!("http://127.0.0.1:{port}"), port, pid })
}

/// 데이터 뿌리의 상태 파일을 읽어 둔다 — `origin(false)` 는 상한(ttl) 안에서 앞서 읽은 값을 주고, `origin(true)` 와 `pid()` 는 늘 새로 읽는다.
pub struct EngineWatch {
    file: PathBuf,
    ttl: Duration,
    cache: Mutex<Option<(Instant, Option<EngineState>)>>,
}

impl EngineWatch {
    pub fn new(root: &Path) -> EngineWatch {
        EngineWatch { file: root.join(STATE_FILE), ttl: Duration::from_millis(1000), cache: Mutex::new(None) }
    }

    fn load(&self, fresh: bool) -> Option<EngineState> {
        let mut cache = self.cache.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((at, doc)) = cache.as_ref() {
            if !fresh && at.elapsed() < self.ttl {
                return doc.clone();
            }
        }
        let doc = std::fs::read_to_string(&self.file).ok().and_then(|t| parse_state(&t));
        *cache = Some((Instant::now(), doc.clone()));
        doc
    }

    pub fn origin(&self, fresh: bool) -> Option<String> {
        self.load(fresh).map(|d| d.origin)
    }

    pub fn pid(&self) -> Option<u32> {
        self.load(true).and_then(|d| d.pid)
    }
}

fn version_ok(version: &str) -> bool {
    let mut bytes = version.bytes();
    let first = bytes.next().is_some_and(|b| b.is_ascii_alphanumeric());
    first && version.len() <= 200 && version.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'+' || b == b'-')
}

/// 엔진 층의 판 — 매니페스트의 `version`. 층이 없거나 매니페스트를 못 읽거나 꼴이 틀리면 None.
pub fn layer_version(layer: Option<&Path>) -> Option<String> {
    let text = std::fs::read_to_string(layer?.join(MANIFEST)).ok()?;
    let doc: Value = serde_json::from_str(&text).ok()?;
    let version = doc.get("version")?.as_str()?;
    version_ok(version).then(|| version.to_owned())
}

/// 엔진이 끝났는가 — 들고 있는 PID 가운데 산 것이 없다. 셸은 기다리기만 하고 끝내지 않는다(엔진은 백엔드의 Job 이 거둔다).
pub fn pids_gone(pids: &[Option<u32>], alive: &dyn Fn(u32) -> bool) -> bool {
    pids.iter().flatten().all(|pid| !alive(*pid))
}

/// 프로세스가 아직 있는가. 물을 권한이 없는 것은 있는 것이다(Electron 판의 EPERM 과 같은 판정).
#[cfg(windows)]
pub fn pid_alive(pid: u32) -> bool {
    use windows::Win32::Foundation::{CloseHandle, ERROR_ACCESS_DENIED, STILL_ACTIVE};
    use windows::Win32::System::Threading::{GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION};
    if pid == 0 {
        return false;
    }
    // SAFETY: 핸들은 이 함수 안에서만 쓰고 닫는다.
    unsafe {
        match OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
            Ok(handle) => {
                let mut code = 0u32;
                let alive = GetExitCodeProcess(handle, &mut code).is_ok() && code == STILL_ACTIVE.0 as u32;
                let _ = CloseHandle(handle);
                alive
            }
            Err(err) => err.code() == ERROR_ACCESS_DENIED.to_hresult(),
        }
    }
}

#[cfg(not(windows))]
pub fn pid_alive(pid: u32) -> bool {
    pid != 0 && Path::new(&format!("/proc/{pid}")).exists()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_supervisor_origin_shape_is_an_engine() {
        let ok = parse_state(r#"{"pid": 42, "port": 47221, "origin": "http://127.0.0.1:47221"}"#).unwrap();
        assert_eq!(ok, EngineState { origin: "http://127.0.0.1:47221".into(), port: 47221, pid: Some(42) });
        assert_eq!(parse_state(r#"{"origin": "http://localhost:47221"}"#), None);
        assert_eq!(parse_state(r#"{"origin": "http://127.0.0.1:47221", "port": 1}"#), None);
        assert_eq!(parse_state(r#"{"origin": "http://127.0.0.1:0"}"#), None);
        assert_eq!(parse_state(r#"{"origin": "http://127.0.0.1:70000"}"#), None);
        assert_eq!(parse_state(r#"{"origin": "https://127.0.0.1:47221"}"#), None);
        assert_eq!(parse_state("[]"), None);
        assert_eq!(parse_state("not json"), None);
        let no_pid = parse_state(r#"{"pid": -3, "origin": "http://127.0.0.1:47221"}"#).unwrap();
        assert_eq!(no_pid.pid, None);
        assert_eq!(parse_state(&" ".repeat(MAX_STATE + 1)), None);
    }

    #[test]
    fn the_watch_rereads_when_asked_fresh() {
        let dir = std::env::temp_dir().join(format!("nabla-engine-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let watch = EngineWatch::new(&dir);
        assert_eq!(watch.origin(false), None);
        std::fs::write(dir.join(STATE_FILE), r#"{"pid": 7, "origin": "http://127.0.0.1:47221"}"#).unwrap();
        assert_eq!(watch.origin(false), None, "within the ttl the cached miss stands");
        assert_eq!(watch.origin(true).as_deref(), Some("http://127.0.0.1:47221"));
        assert_eq!(watch.pid(), Some(7));
        std::fs::remove_file(dir.join(STATE_FILE)).unwrap();
        assert_eq!(watch.pid(), None);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn layer_versions_are_bounded() {
        let dir = std::env::temp_dir().join(format!("nabla-layer-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(layer_version(None), None);
        assert_eq!(layer_version(Some(&dir)), None);
        std::fs::write(dir.join(MANIFEST), r#"{"version": "0.1.10-nabla.fd9806e5"}"#).unwrap();
        assert_eq!(layer_version(Some(&dir)).as_deref(), Some("0.1.10-nabla.fd9806e5"));
        std::fs::write(dir.join(MANIFEST), r#"{"version": "<b>x</b>"}"#).unwrap();
        assert_eq!(layer_version(Some(&dir)), None);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn engine_gone_means_no_known_pid_is_alive() {
        assert!(pids_gone(&[None, None], &|_| true));
        assert!(!pids_gone(&[Some(1), None], &|p| p == 1));
        assert!(pids_gone(&[Some(1), Some(2)], &|_| false));
        assert!(pid_alive(std::process::id()));
    }
}
