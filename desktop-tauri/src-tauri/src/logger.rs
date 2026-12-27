//! 파일 로거(D145) — 창 앱의 표준 출력은 어디에도 남지 않는다. 쓰기 실패는 삼킨다(로그 때문에 셸이 멈추면 안 된다). 직전 실행분은
//! `<이름>.history.log` 로 한 벌만 남긴다(상주 스크립트의 log-append 와 같은 규칙).
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::Value;

const CAP: u64 = 5 * 1024 * 1024;

pub fn rotate(file: &Path) {
    if std::fs::metadata(file).is_ok_and(|m| m.len() > CAP) {
        let history = file.with_extension("history.log");
        let _ = std::fs::rename(file, history);
    }
}

/// UTC 의 ISO 8601(밀리초) — `new Date().toISOString()` 과 같은 꼴.
pub fn timestamp() -> String {
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default();
    let secs = now.as_secs() as i64;
    let (days, rem) = (secs.div_euclid(86_400), secs.rem_euclid(86_400));
    // 1970-01-01 부터의 날 수 → 그레고리력 날짜(Howard Hinnant 의 civil_from_days)
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!("{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{:03}Z", rem / 3600, rem % 3600 / 60, rem % 60, now.subsec_millis())
}

#[derive(Clone)]
pub struct Logger {
    file: Arc<Mutex<Option<File>>>,
    path: PathBuf,
}

impl Logger {
    pub fn open(path: &Path) -> Logger {
        if let Some(dir) = path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        rotate(path);
        let file = OpenOptions::new().create(true).append(true).open(path).ok();
        Logger { file: Arc::new(Mutex::new(file)), path: path.to_path_buf() }
    }

    /// 시험 · 락을 못 잡은 둘째 실행용 — 아무것도 쓰지 않는다.
    pub fn silent() -> Logger {
        Logger { file: Arc::new(Mutex::new(None)), path: PathBuf::new() }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    fn write(&self, level: &str, message: &str, fields: &Value) {
        let mut guard = self.file.lock().unwrap_or_else(|e| e.into_inner());
        let Some(file) = guard.as_mut() else { return };
        let extra = if fields.is_null() { String::new() } else { format!(" {fields}") };
        let _ = writeln!(file, "{} [{level}] {message}{extra}", timestamp());
    }

    pub fn info(&self, message: &str, fields: &Value) {
        self.write("info", message, fields);
    }

    pub fn warn(&self, message: &str, fields: &Value) {
        self.write("warn", message, fields);
    }

    pub fn error(&self, message: &str, fields: &Value) {
        self.write("error", message, fields);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timestamps_look_like_iso_strings() {
        let t = timestamp();
        assert_eq!(t.len(), 24);
        assert!(t.ends_with('Z') && &t[4..5] == "-" && &t[10..11] == "T");
        assert!(t.as_str() > "2026-01-01");
    }

    #[test]
    fn lines_are_appended_and_big_logs_rotate() {
        let dir = std::env::temp_dir().join(format!("nabla-log-{}", std::process::id()));
        let path = dir.join("desktop.log");
        let log = Logger::open(&path);
        log.info("shell start", &serde_json::json!({"flavor": "dev"}));
        log.warn("plain", &Value::Null);
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.contains("[info] shell start {\"flavor\":\"dev\"}"));
        assert!(text.contains("[warn] plain\n"));
        drop(log);
        std::fs::write(&path, vec![b'x'; (CAP + 1) as usize]).unwrap();
        rotate(&path);
        assert!(dir.join("desktop.history.log").exists() && !path.exists());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
