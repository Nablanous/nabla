//! 백엔드 포트 결정(D146). `desktop/src/port.js` 의 Rust 판이다.
//!
//! 셸은 저장해 둔 대체 포트(없으면 정체성의 고정 포트)로 serve 를 띄운다. serve 가 준비 전에 끝나면 종료 코드가 아니라 로그의 표지
//! (`NABLA_SERVE_EXIT {json}`)로 까닭을 읽는다. 대체 포트는 OS 임시 포트가 아니라 사다리(고정 + 10 · 20 · … · 200)에서 고른다 — 포트가 바뀌면
//! 출처가 바뀌어 localStorage 가 빈다.
use std::net::TcpListener;
use std::path::Path;

use serde_json::Value;

pub const MARKER: &str = "NABLA_SERVE_EXIT ";
/// 사용 중이 아니라 "이 포트는 못 쓴다" 인 것 — Windows 의 제외 범위와 권한.
const PORT_FORBIDDEN: [i64; 2] = [10013, 13];
const LADDER_STEP: u32 = 10;
const LADDER_SIZE: u32 = 20;

/// 로그 끝에서 마지막 표지 하나. 없거나 깨졌으면 None.
pub fn parse_serve_exit(text: &str) -> Option<Value> {
    let mut found = None;
    for line in text.split('\n') {
        let line = line.strip_suffix('\r').unwrap_or(line);
        if let Some(rest) = line.strip_prefix(MARKER) {
            if let Ok(doc) = serde_json::from_str::<Value>(rest) {
                found = Some(doc);
            }
        }
    }
    found
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ServeExit {
    /// 그 포트는 못 쓴다 — 사다리로
    Fallback,
    /// 그 포트를 누가 쓴다 — /health 를 보고 자기 옛 백엔드면 정리, 아니면 사다리
    ProbePort(u16),
    /// 같은 뿌리를 누가 쓴다 — server.json 의 소유자가 자기 옛 백엔드면 정리, 아니면 오류
    ProbeOwner,
    /// 새 판이 쓴 데이터 뿌리(D147) — 업데이트하라는 오류
    RootNewer { root_version: String, app_version: String },
    /// 그 밖(기동 실패 · 표지 없음)
    Fail,
}

pub fn on_serve_exit(mark: Option<&Value>) -> ServeExit {
    let Some(mark) = mark.filter(|m| m.is_object()) else { return ServeExit::Fail };
    let code = mark.get("code").and_then(Value::as_i64);
    let reason = mark.get("reason").and_then(Value::as_str);
    match (code, reason) {
        (Some(3), Some("port_unavailable")) => {
            let errno = mark.get("errno").and_then(Value::as_i64);
            if errno.is_some_and(|e| PORT_FORBIDDEN.contains(&e)) {
                ServeExit::Fallback
            } else {
                let port = mark.get("port").and_then(Value::as_u64).and_then(|p| u16::try_from(p).ok()).unwrap_or(0);
                ServeExit::ProbePort(port)
            }
        }
        (Some(4), Some("root_in_use")) => ServeExit::ProbeOwner,
        (Some(5), Some("root_newer")) => {
            let text = |key: &str| mark.get(key).and_then(Value::as_str).filter(|s| !s.is_empty()).unwrap_or("?").to_owned();
            ServeExit::RootNewer { root_version: text("root_version"), app_version: text("app_version") }
        }
        _ => ServeExit::Fail,
    }
}

/// 두 경로가 같은 자리인가 — 절대 경로로 맞추고 Windows 는 대소문자를 무시한다.
pub fn same_path(a: Option<&str>, b: Option<&str>, windows: bool) -> bool {
    let (Some(a), Some(b)) = (a.filter(|s| !s.is_empty()), b.filter(|s| !s.is_empty())) else { return false };
    let norm = |p: &str| {
        let resolved = std::path::absolute(p).map(|r| r.to_string_lossy().into_owned()).unwrap_or_else(|_| p.to_owned());
        if windows {
            resolved.to_lowercase()
        } else {
            resolved
        }
    };
    norm(a) == norm(b)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Holder {
    None,
    Own,
    Foreign,
}

/// 프로세스 하나의 사실 — 부모 PID · 실행 파일 이름 · 만든 시각(FILETIME, 모르면 0).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ProcFacts {
    pub parent: u32,
    pub name: String,
    pub created: u64,
}

/// 백엔드와 셸 사이에 끼는 감싸개 — 시험 묶음의 `backend.cmd` · venv 의 파이썬 런처 · 콘솔 호스트.
const WRAPPERS: [&str; 5] = ["cmd.exe", "python.exe", "pythonw.exe", "conhost.exe", "uv.exe"];
const OWNER_DEPTH: usize = 8;

/// 그 백엔드를 띄운 쪽이 아직 살아 있는가 — 백엔드에서 부모 쪽으로 올라가며 감싸개는 건너뛰고, 처음 만나는 다른 프로세스가 살아 있고 자식보다
/// 먼저 만들어졌으면(PID 는 재사용된다) 주인이 있는 백엔드다. 그 전에 사슬이 끊기면 주인을 잃은 백엔드다. 나란히 도는 Electron 셸 · 터미널에서
/// 띄운 백엔드처럼 주인이 있는 것은 셸이 끝내지 않는다.
pub fn has_live_owner(pid: u32, facts: &dyn Fn(u32) -> Option<ProcFacts>) -> bool {
    let Some(mut child) = facts(pid) else { return false };
    for _ in 0..OWNER_DEPTH {
        let Some(parent) = facts(child.parent) else { return false };
        if parent.created > child.created && child.created != 0 {
            return false;
        }
        if !WRAPPERS.iter().any(|w| parent.name.eq_ignore_ascii_case(w)) {
            return true;
        }
        child = parent;
    }
    false
}

/// 그 포트에서 답한 `/health` 와 데이터 뿌리의 `server.json` 으로 "자기 옛 백엔드" 인지 가린다. 셋이 다 맞아야 자기 것이다 — pid · root 가
/// server.json 과 같고, root 가 이 셸의 데이터 뿌리이며, server.json 의 exe 가 이 셸의 파이썬이다. 셋이 맞아도 그 백엔드를 띄운 쪽이 살아
/// 있으면(`owner_alive`, 예: 같은 데이터 뿌리를 쓰는 Electron 셸) 남의 것이다.
pub fn classify_holder(health: Option<&Value>, server: Option<&Value>, root: &Path, python: &Path, windows: bool, owner_alive: bool) -> Holder {
    let Some(health) = health.filter(|h| h.is_object()) else { return Holder::None };
    let Some(server) = server.filter(|s| s.is_object()) else { return Holder::Foreign };
    let health_pid = health.get("pid").and_then(Value::as_i64);
    let server_pid = server.get("pid").and_then(Value::as_i64);
    let text = |doc: &Value, key: &str| doc.get(key).and_then(Value::as_str).map(str::to_owned);
    let health_root = text(health, "root");
    let own = health_pid.is_some()
        && health_pid == server_pid
        && same_path(health_root.as_deref(), text(server, "root").as_deref(), windows)
        && same_path(health_root.as_deref(), root.to_str(), windows)
        && same_path(text(server, "exe").as_deref(), python.to_str(), windows);
    if own && !owner_alive {
        Holder::Own
    } else {
        Holder::Foreign
    }
}

pub fn fallback_ladder(fixed: u16) -> Vec<u16> {
    (1..=LADDER_SIZE).filter_map(|k| u16::try_from(u32::from(fixed) + LADDER_STEP * k).ok()).collect()
}

/// 다음 후보 — 고정 포트가 먼저다(저장한 대체 포트가 막혔을 때 고정 포트의 출처로 돌아가게), 그다음 사다리.
pub fn pick_fallback_port(fixed: u16, is_free: &dyn Fn(u16) -> bool, avoid: &[u16]) -> Option<u16> {
    std::iter::once(fixed).chain(fallback_ladder(fixed)).filter(|p| !avoid.contains(p)).find(|&p| is_free(p))
}

/// 루프백에 잠깐 묶어 본다. serve 가 묶기 전에 남이 잡을 수 있지만 그러면 serve 가 3 을 내고 다음 칸으로 간다.
pub fn is_port_free(port: u16) -> bool {
    TcpListener::bind(("127.0.0.1", port)).is_ok()
}

pub fn read_saved_port(file: &Path) -> Option<u16> {
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(file).ok()?).ok()?;
    let port = doc.get("port")?.as_u64()?;
    u16::try_from(port).ok().filter(|p| *p > 0)
}

/// 저장을 못 하면 다음 기동이 사다리를 다시 오른다 — 기동을 막지 않는다.
pub fn save_port(file: &Path, port: u16) {
    if let Some(dir) = file.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(file, format!("{}\n", serde_json::json!({ "port": port })));
}

pub fn clear_saved_port(file: &Path) {
    let _ = std::fs::remove_file(file);
}

pub fn read_server_json(root: &Path) -> Option<Value> {
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(root.join("server.json")).ok()?).ok()?;
    doc.is_object().then_some(doc)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::path::PathBuf;

    #[test]
    fn the_last_well_formed_marker_wins() {
        let text = "noise\nNABLA_SERVE_EXIT {\"code\":3}\r\nNABLA_SERVE_EXIT {broken\nNABLA_SERVE_EXIT {\"code\":4}\n";
        assert_eq!(parse_serve_exit(text), Some(json!({"code": 4})));
        assert_eq!(parse_serve_exit("nothing here"), None);
    }

    #[test]
    fn serve_exit_marks_map_to_actions() {
        let forbidden = json!({"code": 3, "reason": "port_unavailable", "errno": 10013, "port": 47217});
        assert_eq!(on_serve_exit(Some(&forbidden)), ServeExit::Fallback);
        let busy = json!({"code": 3, "reason": "port_unavailable", "errno": 10048, "port": 47217});
        assert_eq!(on_serve_exit(Some(&busy)), ServeExit::ProbePort(47217));
        assert_eq!(on_serve_exit(Some(&json!({"code": 4, "reason": "root_in_use"}))), ServeExit::ProbeOwner);
        assert_eq!(
            on_serve_exit(Some(&json!({"code": 5, "reason": "root_newer", "root_version": "0.5.0"}))),
            ServeExit::RootNewer { root_version: "0.5.0".into(), app_version: "?".into() }
        );
        assert_eq!(on_serve_exit(Some(&json!({"code": 1}))), ServeExit::Fail);
        assert_eq!(on_serve_exit(None), ServeExit::Fail);
        assert_eq!(on_serve_exit(Some(&json!("string"))), ServeExit::Fail);
    }

    #[test]
    fn the_ladder_climbs_in_tens_and_stops_at_the_port_range() {
        let ladder = fallback_ladder(47217);
        assert_eq!(ladder.len(), 20);
        assert_eq!((ladder[0], ladder[19]), (47227, 47417));
        assert_eq!(fallback_ladder(65530), Vec::<u16>::new());
        assert_eq!(fallback_ladder(65500).len(), 3);
    }

    #[test]
    fn the_fixed_port_comes_first_and_tried_ports_are_skipped() {
        let all_free = |_p: u16| true;
        assert_eq!(pick_fallback_port(47217, &all_free, &[]), Some(47217));
        assert_eq!(pick_fallback_port(47217, &all_free, &[47217]), Some(47227));
        let none_free = |_p: u16| false;
        assert_eq!(pick_fallback_port(47217, &none_free, &[]), None);
    }

    #[test]
    fn only_a_backend_matching_all_three_facts_is_ours() {
        let root = std::env::temp_dir().join("nabla-root");
        let python = std::env::temp_dir().join("python.exe");
        let r = root.to_string_lossy().to_string();
        let py = python.to_string_lossy().to_string();
        let health = json!({"pid": 10, "root": r});
        let server = json!({"pid": 10, "root": r, "exe": py});
        let w = cfg!(windows);
        assert_eq!(classify_holder(Some(&health), Some(&server), &root, &python, w, false), Holder::Own);
        assert_eq!(classify_holder(None, Some(&server), &root, &python, w, false), Holder::None);
        assert_eq!(classify_holder(Some(&health), None, &root, &python, w, false), Holder::Foreign);
        let other_pid = json!({"pid": 11, "root": r, "exe": py});
        assert_eq!(classify_holder(Some(&health), Some(&other_pid), &root, &python, w, false), Holder::Foreign);
        let other_exe = json!({"pid": 10, "root": r, "exe": "C:/other/python.exe"});
        assert_eq!(classify_holder(Some(&health), Some(&other_exe), &root, &python, w, false), Holder::Foreign);
        if cfg!(windows) {
            let shouting = json!({"pid": 10, "root": r.to_uppercase()});
            assert_eq!(classify_holder(Some(&shouting), Some(&server), &root, &python, true, false), Holder::Own);
        }
        assert_eq!(classify_holder(Some(&health), Some(&server), &root, &python, w, true), Holder::Foreign, "a running shell owns it");
    }

    fn table(rows: &[(u32, u32, &str, u64)]) -> impl Fn(u32) -> Option<ProcFacts> {
        let rows: Vec<(u32, ProcFacts)> =
            rows.iter().map(|(pid, parent, name, created)| (*pid, ProcFacts { parent: *parent, name: (*name).into(), created: *created })).collect();
        move |pid| rows.iter().find(|(p, _)| *p == pid).map(|(_, f)| f.clone())
    }

    #[test]
    fn a_backend_whose_shell_still_runs_has_a_live_owner() {
        let electron = table(&[(100, 50, "Nabla.exe", 10), (200, 100, "python.exe", 20)]);
        assert!(has_live_owner(200, &electron), "the Electron shell that started it is running");
        let wrapped = table(&[(100, 50, "nabla-desktop.exe", 10), (110, 100, "cmd.exe", 11), (120, 110, "python.exe", 12), (130, 120, "python.exe", 13)]);
        assert!(has_live_owner(130, &wrapped), "cmd and the venv launcher are skipped on the way up");
        let terminal = table(&[(100, 50, "pwsh.exe", 10), (200, 100, "python.exe", 20)]);
        assert!(has_live_owner(200, &terminal), "a backend someone started from a terminal is theirs");
    }

    #[test]
    fn a_backend_whose_shell_is_gone_has_no_owner() {
        let orphan = table(&[(110, 100, "cmd.exe", 11), (120, 110, "python.exe", 12)]);
        assert!(!has_live_owner(120, &orphan), "the chain breaks above the wrappers");
        let reused = table(&[(100, 50, "chrome.exe", 99), (200, 100, "python.exe", 20)]);
        assert!(!has_live_owner(200, &reused), "a newer process took the dead parent's PID");
        let unknown_times = table(&[(100, 50, "Nabla.exe", 0), (200, 100, "python.exe", 0)]);
        assert!(has_live_owner(200, &unknown_times), "without creation times the owner is assumed alive (it is not ended)");
        assert!(!has_live_owner(999, &orphan), "a missing backend has no owner");
        let deep: Vec<(u32, u32, &str, u64)> = (1..=20).map(|i| (i, i - 1, "cmd.exe", u64::from(i))).collect();
        assert!(!has_live_owner(20, &table(&deep)), "an endless wrapper chain is not an owner");
    }

    #[test]
    fn saved_ports_round_trip_and_bad_files_read_as_none() {
        let dir = std::env::temp_dir().join(format!("nabla-port-{}", std::process::id()));
        let file = dir.join("backend-port.json");
        assert_eq!(read_saved_port(&file), None);
        save_port(&file, 47227);
        assert_eq!(read_saved_port(&file), Some(47227));
        std::fs::write(&file, "{\"port\": 70000}").unwrap();
        assert_eq!(read_saved_port(&file), None);
        clear_saved_port(&file);
        assert_eq!(read_saved_port(&file), None);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn a_bound_port_is_not_free() {
        let held = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = held.local_addr().unwrap().port();
        assert!(!is_port_free(port));
        drop(held);
        let _ = PathBuf::new();
    }
}
