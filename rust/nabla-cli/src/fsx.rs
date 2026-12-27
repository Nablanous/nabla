//! 파일 쓰기의 세 규칙 — 파이썬 `backend/atomic_io.py` · `backend/filelock.py` 와 같은 약속이라 두 판이 같은 파일을 함께 써도 된다.
//!
//! 1. 원자적 쓰기: 같은 폴더의 작성자별 유일한 tmp(`<이름>.<pid>.<난수>.tmp`)에 다 쓴 뒤 이름을 바꾼다. Windows 에서 다른 핸들이
//!    대상을 열고 있으면 바꾸기가 잠깐 거절되므로 짧게 다시 시도한다. 실패하면 tmp 를 지운다.
//! 2. 배타 잠금: 잠금 파일 하나를 연 프로세스 하나만 들어간다. Windows 는 파이썬의 `msvcrt.locking`(0번 바이트)과 겹치는 범위를,
//!    POSIX 는 같은 `flock` 을 잡는다 — 그래서 파이썬 서버 · CLI 와 이 판이 서로를 막는다. 잠금 파일은 지우지 않는다.
//! 3. 줄 덧붙이기: 감사 기록 같은 JSONL 은 `<파일>.lock` 아래에서 한 줄씩 덧붙인다(기존 줄을 다시 쓰지 않는다).

use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

const LOCK_TIMEOUT: Duration = Duration::from_secs(60);
const LOCK_RETRY: Duration = Duration::from_millis(50);

/// 작성자마다 다른 tmp 이름의 꼬리 — 고정 이름이면 동시 쓰기가 서로의 tmp 를 가로챈다.
fn unique_suffix() -> String {
    let mut bytes = [0u8; 3];
    if getrandom::fill(&mut bytes).is_err() {
        let nanos = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().subsec_nanos();
        bytes = [(nanos >> 16) as u8, (nanos >> 8) as u8, nanos as u8];
    }
    format!("{}.{:02x}{:02x}{:02x}", std::process::id(), bytes[0], bytes[1], bytes[2])
}

fn tmp_path(path: &Path) -> PathBuf {
    let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    path.with_file_name(format!("{name}.{}.tmp", unique_suffix()))
}

/// Windows 의 짧은 공유 위반(바이러스 검사 · 색인 · 동시 읽기)을 흡수한다. 다른 OS 는 한 번이다.
fn retrying<T>(mut op: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    let mut delay = Duration::from_millis(10);
    let deadline = Instant::now() + Duration::from_secs(2);
    loop {
        match op() {
            Err(err) if cfg!(windows) && err.kind() == io::ErrorKind::PermissionDenied && Instant::now() < deadline => {
                std::thread::sleep(delay);
                delay = (delay * 2).min(Duration::from_millis(200));
            }
            other => return other,
        }
    }
}

/// 원자적 쓰기. `private` 면 POSIX 에서 tmp 를 0600 으로 만든다(Windows 는 폴더의 상속 ACL 을 받는다 —
/// 서버가 `config/` 를 주인만 여는 폴더로 만들어 둔다).
pub fn write_atomic(path: &Path, data: &[u8], private: bool) -> io::Result<()> {
    if let Some(parent) = path.parent()
        && !parent.as_os_str().is_empty()
    {
        std::fs::create_dir_all(parent)?;
    }
    let tmp = tmp_path(path);
    let result = (|| {
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(if private { 0o600 } else { 0o666 });
        }
        #[cfg(not(unix))]
        let _ = private;
        let mut file = options.open(&tmp)?;
        file.write_all(data)?;
        file.flush()?;
        drop(file);
        retrying(|| std::fs::rename(&tmp, path))
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    result
}

/// 잡은 배타 잠금 — 놓으면(drop) 풀린다.
pub struct LockGuard {
    file: File,
}

impl Drop for LockGuard {
    fn drop(&mut self) {
        let _ = self.file.unlock();
    }
}

/// `lock_path` 를 잠금 파일로 쓰는 배타 구역에 들어간다 — 상한(기본 60초) 안에 못 잡으면 `TimedOut`.
pub fn lock(lock_path: &Path, timeout: Option<Duration>) -> io::Result<LockGuard> {
    if let Some(parent) = lock_path.parent()
        && !parent.as_os_str().is_empty()
    {
        std::fs::create_dir_all(parent)?;
    }
    // 읽기 · 쓰기 권한으로 연다 — Windows 의 범위 잠금(LockFileEx)은 덧붙이기 전용 핸들을 거절한다
    let file = OpenOptions::new().read(true).write(true).create(true).truncate(false).open(lock_path)?;
    let deadline = Instant::now() + timeout.unwrap_or(LOCK_TIMEOUT);
    loop {
        match file.try_lock() {
            Ok(()) => return Ok(LockGuard { file }),
            Err(std::fs::TryLockError::WouldBlock) => {
                if Instant::now() >= deadline {
                    return Err(io::Error::new(io::ErrorKind::TimedOut, "another process holds the lock"));
                }
                std::thread::sleep(LOCK_RETRY);
            }
            Err(std::fs::TryLockError::Error(err)) => return Err(err),
        }
    }
}

/// JSON 한 줄을 덧붙인다 — `<파일>.lock` 아래에서, 기존 파일은 바꾸지 않는다.
pub fn append_line(path: &Path, line: &str) -> io::Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let mut lock_name = path.as_os_str().to_owned();
    lock_name.push(".lock");
    let _guard = lock(Path::new(&lock_name), None)?;
    retrying(|| {
        let mut file = OpenOptions::new().append(true).create(true).open(path)?;
        file.write_all(line.as_bytes())?;
        file.write_all(b"\n")?;
        file.flush()
    })
}

/// `json.dumps(obj, ensure_ascii=False, indent=n)` 와 같은 꼴의 글(키 순서는 넣은 순서 그대로).
pub fn pretty_json(value: &serde_json::Value, indent: usize) -> String {
    use serde::Serialize;
    let pad = " ".repeat(indent);
    let formatter = serde_json::ser::PrettyFormatter::with_indent(pad.as_bytes());
    let mut out = Vec::new();
    let mut ser = serde_json::Serializer::with_formatter(&mut out, formatter);
    value.serialize(&mut ser).expect("serializing a JSON value cannot fail");
    String::from_utf8(out).expect("serde_json writes UTF-8")
}

/// 파이썬 `json.dumps(obj, ensure_ascii=False)` 의 한 줄 꼴 — 구분자가 `", "` · `": "` 다(감사 기록 한 줄).
struct PyCompact;

impl serde_json::ser::Formatter for PyCompact {
    fn begin_array_value<W: ?Sized + Write>(&mut self, writer: &mut W, first: bool) -> io::Result<()> {
        if first { Ok(()) } else { writer.write_all(b", ") }
    }

    fn begin_object_key<W: ?Sized + Write>(&mut self, writer: &mut W, first: bool) -> io::Result<()> {
        if first { Ok(()) } else { writer.write_all(b", ") }
    }

    fn begin_object_value<W: ?Sized + Write>(&mut self, writer: &mut W) -> io::Result<()> {
        writer.write_all(b": ")
    }
}

pub fn py_json_line(value: &serde_json::Value) -> String {
    use serde::Serialize;
    let mut out = Vec::new();
    let mut ser = serde_json::Serializer::with_formatter(&mut out, PyCompact);
    value.serialize(&mut ser).expect("serializing a JSON value cannot fail");
    String::from_utf8(out).expect("serde_json writes UTF-8")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn py_json_line_uses_python_separators() {
        assert_eq!(py_json_line(&json!({"a": [1, 2], "b": {"c": null}})), r#"{"a": [1, 2], "b": {"c": null}}"#);
    }

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("nabla-cli-fsx-{name}-{}", unique_suffix()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn atomic_write_replaces_and_leaves_no_tmp() {
        let dir = scratch("atomic");
        let target = dir.join("doc.json");
        write_atomic(&target, b"one", false).unwrap();
        write_atomic(&target, b"two", true).unwrap();
        assert_eq!(std::fs::read_to_string(&target).unwrap(), "two");
        let leftovers: Vec<_> =
            std::fs::read_dir(&dir).unwrap().filter_map(|e| e.ok()).filter(|e| e.file_name().to_string_lossy().ends_with(".tmp")).collect();
        assert!(leftovers.is_empty());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn second_lock_waits_for_the_first() {
        let dir = scratch("lock");
        let path = dir.join("x.lock");
        let first = lock(&path, None).unwrap();
        let blocked = lock(&path, Some(Duration::from_millis(150)));
        assert_eq!(blocked.err().map(|e| e.kind()), Some(io::ErrorKind::TimedOut));
        drop(first);
        assert!(lock(&path, Some(Duration::from_millis(500))).is_ok());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn pretty_json_matches_python_indent_rules() {
        let value = json!({"schema": 1, "projects": [], "x": {"a": [1, 2]}, "e": {}});
        assert_eq!(
            pretty_json(&value, 2),
            "{\n  \"schema\": 1,\n  \"projects\": [],\n  \"x\": {\n    \"a\": [\n      1,\n      2\n    ]\n  },\n  \"e\": {}\n}"
        );
        assert_eq!(pretty_json(&json!({"k": "가"}), 1), "{\n \"k\": \"가\"\n}");
    }

    #[test]
    fn append_line_adds_lines() {
        let dir = scratch("append");
        let path = dir.join("audit").join("2026-01-01.jsonl");
        append_line(&path, "{\"a\": 1}").unwrap();
        append_line(&path, "{\"b\": 2}").unwrap();
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "{\"a\": 1}\n{\"b\": 2}\n");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
