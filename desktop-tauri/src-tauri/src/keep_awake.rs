//! 절전 방지(WP49) — 설치본이 일하는 동안에만 시스템 절전을 막는다. 화면은 Running · Waiting 세션의 합성값 하나를 보내고, 차단기의 소유권과
//! 수명은 셸에 둔다. 화면을 끄는 일은 막지 않는다. `desktop/src/keep-awake.js` 의 Rust 판이다.
//!
//! Windows 의 `SetThreadExecutionState` 는 부른 스레드에 묶인다(스레드가 끝나면 풀린다). 그래서 차단기는 앱 수명 동안 사는 전용 스레드 하나가
//! 쥐고, 컨트롤러는 그 스레드에 켜고 끄기만 보낸다.
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

pub const CHANNEL_STATE: &str = "keep-awake:state";

/// 네이티브 차단기 — 켜면 id 를 주고 그 id 로 끈다.
pub trait Blocker: Send {
    fn start(&mut self) -> u32;
    fn stop(&mut self, id: u32);
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct State {
    pub supported: bool,
    pub enabled: bool,
    pub active: bool,
}

impl State {
    pub fn to_json(self) -> Value {
        json!({ "supported": self.supported, "enabled": self.enabled, "active": self.active })
    }
}

pub struct KeepAwake {
    blocker: Box<dyn Blocker>,
    available: bool,
    enabled: bool,
    working: bool,
    blocker_id: Option<u32>,
    disposed: bool,
}

impl KeepAwake {
    pub fn new(blocker: Box<dyn Blocker>, supported: bool, enabled: bool) -> KeepAwake {
        KeepAwake { blocker, available: supported, enabled: if supported { enabled } else { true }, working: false, blocker_id: None, disposed: false }
    }

    pub fn state(&self) -> State {
        State { supported: self.available, enabled: self.enabled, active: self.blocker_id.is_some() }
    }

    fn reconcile(&mut self) {
        let needed = self.available && self.enabled && self.working && !self.disposed;
        match (needed, self.blocker_id) {
            (true, None) => self.blocker_id = Some(self.blocker.start()),
            (false, Some(id)) => {
                self.blocker.stop(id);
                self.blocker_id = None;
            }
            _ => {}
        }
    }

    /// 바뀐 뒤의 상태와, 화면에 밀어야 하는가(켬 · 잡음이 바뀌었다).
    fn changed(&mut self, before: State) -> (State, bool) {
        self.reconcile();
        let state = self.state();
        (state, before.enabled != state.enabled || before.active != state.active)
    }

    /// `write` 가 실패하면 화면에도 바뀐 것으로 보이지 않는다.
    pub fn set_enabled(&mut self, value: bool, write: &dyn Fn(bool) -> Result<(), String>) -> Result<(State, bool), String> {
        let before = self.state();
        if self.available && !self.disposed && value != self.enabled {
            write(value)?;
            self.enabled = value;
        }
        Ok(self.changed(before))
    }

    pub fn set_working(&mut self, value: bool) -> (State, bool) {
        let before = self.state();
        self.working = !self.disposed && value;
        self.changed(before)
    }

    pub fn reset(&mut self) -> (State, bool) {
        self.set_working(false)
    }

    pub fn dispose(&mut self) -> (State, bool) {
        self.disposed = true;
        self.reset()
    }
}

/// IPC 의 칸 하나 — 정확히 그 이름 하나만 든 객체여야 한다(Electron 판의 `booleanField`).
pub fn boolean_field(payload: &Value, field: &str) -> Result<bool, String> {
    let obj = payload.as_object().filter(|o| o.len() == 1 && o.contains_key(field)).ok_or_else(|| format!("Expected only {field}"))?;
    obj[field].as_bool().ok_or_else(|| format!("{field} must be a boolean"))
}

pub fn settings_file(user_data: &Path) -> PathBuf {
    user_data.join("keep-awake.json")
}

/// 설치본의 선택은 출처가 바뀌어도 남는다. 없거나 깨졌으면 기본(켬)이다.
pub fn read_enabled(file: &Path) -> bool {
    read_settings(file).get("enabled") != Some(&Value::Bool(false))
}

fn read_settings(file: &Path) -> Map<String, Value> {
    std::fs::read_to_string(file).ok().and_then(|t| serde_json::from_str::<Value>(&t).ok()).and_then(|v| v.as_object().cloned()).unwrap_or_default()
}

/// 같은 파일의 다른 칸은 보존하고 임시 파일을 바꿔 끼워 쓴다.
pub fn write_enabled(file: &Path, enabled: bool) -> Result<(), String> {
    let mut next = read_settings(file);
    next.insert("enabled".into(), Value::Bool(enabled));
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let tmp = file.with_extension("json.tmp");
    let result = std::fs::write(&tmp, format!("{}\n", Value::Object(next))).and_then(|()| std::fs::rename(&tmp, file));
    let _ = std::fs::remove_file(&tmp);
    result.map_err(|e| e.to_string())
}

/// `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` 를 쥐는 전용 스레드.
#[cfg(windows)]
pub struct ExecutionStateBlocker {
    tx: std::sync::mpsc::Sender<bool>,
    next: u32,
}

#[cfg(windows)]
impl ExecutionStateBlocker {
    pub fn spawn() -> ExecutionStateBlocker {
        use windows::Win32::System::Power::{SetThreadExecutionState, ES_CONTINUOUS, ES_SYSTEM_REQUIRED};
        let (tx, rx) = std::sync::mpsc::channel::<bool>();
        std::thread::Builder::new()
            .name("nabla-keep-awake".into())
            .spawn(move || {
                for on in rx {
                    // SAFETY: 스레드의 실행 상태만 바꾼다.
                    unsafe {
                        SetThreadExecutionState(if on { ES_CONTINUOUS | ES_SYSTEM_REQUIRED } else { ES_CONTINUOUS });
                    }
                }
            })
            .expect("the keep-awake thread starts");
        ExecutionStateBlocker { tx, next: 0 }
    }
}

#[cfg(windows)]
impl Blocker for ExecutionStateBlocker {
    fn start(&mut self) -> u32 {
        let _ = self.tx.send(true);
        self.next += 1;
        self.next
    }

    fn stop(&mut self, _id: u32) {
        let _ = self.tx.send(false);
    }
}

/// 차단기가 없는 플랫폼 — 켜도 아무것도 막지 않는다(그런 판은 `supported: false` 로 띄운다).
pub struct NoBlocker;

impl Blocker for NoBlocker {
    fn start(&mut self) -> u32 {
        1
    }

    fn stop(&mut self, _id: u32) {}
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Arc, Mutex};

    #[derive(Clone, Default)]
    struct Spy(Arc<Mutex<Vec<String>>>);

    impl Blocker for Spy {
        fn start(&mut self) -> u32 {
            self.0.lock().unwrap().push("start".into());
            7
        }
        fn stop(&mut self, id: u32) {
            self.0.lock().unwrap().push(format!("stop {id}"));
        }
    }

    fn ok(_: bool) -> Result<(), String> {
        Ok(())
    }

    #[test]
    fn the_blocker_runs_only_while_enabled_and_working() {
        let spy = Spy::default();
        let mut k = KeepAwake::new(Box::new(spy.clone()), true, true);
        assert_eq!(k.set_working(true), (State { supported: true, enabled: true, active: true }, true));
        assert!(!k.set_working(true).1, "no change, no push");
        let (state, pushed) = k.set_enabled(false, &ok).unwrap();
        assert!(!state.active && pushed);
        assert_eq!(*spy.0.lock().unwrap(), vec!["start", "stop 7"]);
    }

    #[test]
    fn unsupported_builds_never_block_and_report_enabled() {
        let spy = Spy::default();
        let mut k = KeepAwake::new(Box::new(spy.clone()), false, false);
        assert_eq!(k.set_working(true).0, State { supported: false, enabled: true, active: false });
        assert!(k.set_enabled(false, &ok).unwrap().0.enabled);
        assert!(spy.0.lock().unwrap().is_empty());
    }

    #[test]
    fn a_failed_write_does_not_flip_the_setting_and_dispose_releases() {
        let spy = Spy::default();
        let mut k = KeepAwake::new(Box::new(spy.clone()), true, true);
        k.set_working(true);
        assert!(k.set_enabled(false, &|_| Err("disk".into())).is_err());
        assert!(k.state().enabled && k.state().active);
        assert!(!k.dispose().0.active);
        assert!(!k.set_working(true).0.active, "disposed controllers stay off");
    }

    #[test]
    fn payloads_carry_exactly_one_boolean() {
        assert_eq!(boolean_field(&json!({"working": true}), "working"), Ok(true));
        assert!(boolean_field(&json!({"working": "yes"}), "working").is_err());
        assert!(boolean_field(&json!({"working": true, "x": 1}), "working").is_err());
        assert!(boolean_field(&json!([true]), "working").is_err());
    }

    #[test]
    fn the_setting_file_keeps_other_fields() {
        let dir = std::env::temp_dir().join(format!("nabla-keep-awake-{}", std::process::id()));
        let file = settings_file(&dir);
        assert!(read_enabled(&file));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(&file, r#"{"other": 1}"#).unwrap();
        write_enabled(&file, false).unwrap();
        assert!(!read_enabled(&file));
        let doc: Value = serde_json::from_str(&std::fs::read_to_string(&file).unwrap()).unwrap();
        assert_eq!(doc["other"], 1);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
