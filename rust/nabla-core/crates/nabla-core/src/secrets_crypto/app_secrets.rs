//! 앱 비밀의 OS 키링 칸(D500) — `backend/app_secrets.py` 와 **같은 칸을 같은 꼴로** 읽고 쓴다.
//!
//! 열쇠는 `nabla:<root_id>:<agent>:<app>:<field>`, 사용자 칸은 늘 `nabla` 다. 값 하나는 UTF-16 1,000 단위 조각(`<열쇠>:1` … 많아야 64)에
//! 나눠 담고 머리(`{"v":1,"n":조각 수,"fp":sha256 앞 32자}`)를 마지막에 쓴다 — 쓰다 끊긴 값은 지문이 맞지 않아 "없음" 으로 읽힌다.
//! 쓰기는 지우고 쓴다(Windows 백엔드가 덮어쓴 옛 값을 다른 이름으로 남기지 않게).
//!
//! 저장소는 끼울 수 있다 — 실제 OS 키링(`OsKeyring`)과 시험용 메모리(`MemoryKeyring`). 시험은 사용자의 키링에 닿지 않는다.
//!
//! **이 판은 실제 OS 키링에 쓰지 못한다 — 타입으로 막았다.** 파이썬은 앱 비밀을 `app_secrets.lock` 안에서 `app_connections.commit_secret` 으로만
//! 세대를 대조한 뒤 쓰고 칸 이름 색인(`_index.a` · `_index.b`)을 함께 고친다(D500, `tests/governance/test_app_bridge_boundaries.py`). 그 잠금과 색인을
//! 옮기지 않은 판이 같은 칸에 쓰면 세대 대조를 건너뛰고 색인에 없는 값을 남긴다. 그래서 쓰기 · 지우기(`put` · `delete`)는 `WritableBackend`
//! 에만 있고, 그 표지는 시험용 `MemoryKeyring` 만 단다. `OsKeyring` 은 읽기(`SecretBackend`)만 한다.

use std::collections::HashMap;
use std::path::Path;
use std::sync::Mutex;

use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

pub const PREFIX: &str = "nabla";
pub const USER: &str = "nabla";
pub const UNAVAILABLE_MESSAGE: &str = "Secure storage is not available on this computer";
const CHUNK_UNITS: usize = 1000;
const MAX_VALUE_BYTES: usize = 32 * 1024;
const MAX_CHUNKS: usize = 64;
const HEAD_VERSION: i64 = 1;
const FP_HEX: usize = 32;
const RESERVED_AGENTS: [&str; 3] = ["_client", "_provider", "_platform"];
const RESERVED_APPS: [&str; 1] = ["_identity"];

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum SecretError {
    #[error("Secure storage is not available on this computer")]
    Unavailable,
    #[error("{0}")]
    Invalid(&'static str),
}

/// 키링 한 칸의 읽기. 값은 부르는 쪽에 돌려줄 때만 꺼낸다.
pub trait SecretBackend: Send + Sync {
    fn get(&self, target: &str) -> Result<Option<String>, SecretError>;
}

/// 쓰기 · 지우기까지 허락된 저장소 — 시험용 `MemoryKeyring` 만이다(모듈 머리의 까닭). 실제 OS 키링에 이 표지를 달지 않는다.
pub trait WritableBackend: SecretBackend {
    fn set(&self, target: &str, value: &str) -> Result<(), SecretError>;
    /// 지웠으면 true, 원래 없었으면 false.
    fn delete(&self, target: &str) -> Result<bool, SecretError>;
}

/// 이 OS 의 키링 — Windows 자격 증명 관리자 · macOS 키체인. 대상 이름을 파이썬 keyring 과 같게(대상 = 열쇠, 사용자 = `nabla`) 둔다.
#[derive(Debug, Default, Clone, Copy)]
pub struct OsKeyring;

impl OsKeyring {
    pub fn available() -> bool {
        cfg!(any(windows, target_os = "macos"))
    }

    fn entry(target: &str) -> Result<keyring::Entry, SecretError> {
        if !Self::available() {
            return Err(SecretError::Unavailable);
        }
        keyring::Entry::new_with_target(target, target, USER).map_err(|_| SecretError::Unavailable)
    }
}

impl SecretBackend for OsKeyring {
    fn get(&self, target: &str) -> Result<Option<String>, SecretError> {
        match Self::entry(target)?.get_password() {
            Ok(v) => Ok(Some(v)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(_) => Err(SecretError::Unavailable),
        }
    }
}

/// 시험용 메모리 키링 — 떨어뜨리면 값이 지워진다.
#[derive(Default)]
pub struct MemoryKeyring {
    items: Mutex<HashMap<String, Zeroizing<String>>>,
}

impl MemoryKeyring {
    pub fn targets(&self) -> Vec<String> {
        let mut out: Vec<String> = self.items.lock().unwrap_or_else(|e| e.into_inner()).keys().cloned().collect();
        out.sort();
        out
    }
}

impl SecretBackend for MemoryKeyring {
    fn get(&self, target: &str) -> Result<Option<String>, SecretError> {
        Ok(self.items.lock().unwrap_or_else(|e| e.into_inner()).get(target).map(|v| v.as_str().to_owned()))
    }
}

impl WritableBackend for MemoryKeyring {
    fn set(&self, target: &str, value: &str) -> Result<(), SecretError> {
        self.items.lock().unwrap_or_else(|e| e.into_inner()).insert(target.to_owned(), Zeroizing::new(value.to_owned()));
        Ok(())
    }

    fn delete(&self, target: &str) -> Result<bool, SecretError> {
        Ok(self.items.lock().unwrap_or_else(|e| e.into_inner()).remove(target).is_some())
    }
}

fn id_ok(value: &str, max_rest: usize, extra: &str) -> bool {
    let b = value.as_bytes();
    !b.is_empty()
        && b.len() <= max_rest + 1
        && b[0].is_ascii_lowercase()
        && b[1..].iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || extra.as_bytes().contains(c))
}

fn check_ids(agent: &str, app: &str, field: &str) -> Result<(), SecretError> {
    if !(id_ok(agent, 63, "_-") || RESERVED_AGENTS.contains(&agent)) {
        return Err(SecretError::Invalid("agent id is not valid"));
    }
    if !(id_ok(app, 63, "_-") || RESERVED_APPS.contains(&app)) {
        return Err(SecretError::Invalid("app id is not valid"));
    }
    if !id_ok(field, 79, "._-") {
        return Err(SecretError::Invalid("field name is not valid"));
    }
    Ok(())
}

/// 데이터 뿌리 경로의 해시(16진 16자) — 열쇠의 둘째 조각. 경로를 풀고(Windows 는 `\\?\` 를 걷고 대소문자를 접는다) 잰다.
pub fn root_id(root: &Path) -> String {
    let resolved = crate::safepath::resolve_lenient(root).unwrap_or_else(|_| root.to_path_buf());
    let mut text = resolved.to_string_lossy().into_owned();
    if cfg!(windows) {
        text = text.replace('/', "\\").to_lowercase();
    }
    let mut hasher = Sha256::new();
    hasher.update(b"nabla-app-secrets-root\0");
    hasher.update(text.as_bytes());
    hex::encode(hasher.finalize())[..16].to_owned()
}

pub fn head_key(root_id: &str, agent: &str, app: &str, field: &str) -> String {
    format!("{PREFIX}:{root_id}:{agent}:{app}:{field}")
}

fn fingerprint(value: &str) -> String {
    hex::encode(Sha256::digest(value.as_bytes()))[..FP_HEX].to_owned()
}

/// UTF-16 으로 1,000 단위를 넘지 않는 연속 조각 — 글자 경계에서만 자른다.
fn split(value: &str) -> Vec<&str> {
    let mut chunks = Vec::new();
    let (mut start, mut units) = (0usize, 0usize);
    for (i, ch) in value.char_indices() {
        let width = ch.len_utf16();
        if units + width > CHUNK_UNITS {
            chunks.push(&value[start..i]);
            start = i;
            units = 0;
        }
        units += width;
    }
    chunks.push(&value[start..]);
    chunks
}

fn parse_head(text: &str) -> Option<(usize, String)> {
    let doc: serde_json::Value = serde_json::from_str(text).ok()?;
    let obj = doc.as_object()?;
    if obj.get("v").and_then(|v| v.as_i64()) != Some(HEAD_VERSION) || obj.get("v").is_some_and(|v| v.is_f64()) {
        return None;
    }
    let n = obj.get("n").filter(|n| n.is_i64() || n.is_u64())?.as_u64()? as usize;
    let fp = obj.get("fp")?.as_str()?;
    if !(1..=MAX_CHUNKS).contains(&n) || fp.len() != FP_HEX || !fp.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
        return None;
    }
    Some((n, fp.to_owned()))
}

/// 한 데이터 뿌리의 앱 비밀. `B` 가 저장소다.
pub struct AppSecrets<B: SecretBackend> {
    backend: B,
    root_id: String,
}

impl<B: SecretBackend> AppSecrets<B> {
    pub fn new(backend: B, root: &Path) -> Self {
        AppSecrets { backend, root_id: root_id(root) }
    }

    pub fn with_root_id(backend: B, root_id: &str) -> Self {
        AppSecrets { backend, root_id: root_id.to_owned() }
    }

    pub fn backend(&self) -> &B {
        &self.backend
    }

    fn chunks_present(&self, head: &str, start: usize) -> Result<Vec<usize>, SecretError> {
        let mut out = Vec::new();
        for i in start..=MAX_CHUNKS {
            if self.backend.get(&format!("{head}:{i}"))?.is_some() {
                out.push(i);
            }
        }
        Ok(out)
    }

    /// 값을 읽는다 — 없거나, 조각이 빠졌거나, 지문이 맞지 않으면(쓰다 끊긴 값) None.
    pub fn get(&self, agent: &str, app: &str, field: &str) -> Result<Option<Zeroizing<String>>, SecretError> {
        check_ids(agent, app, field)?;
        let head = head_key(&self.root_id, agent, app, field);
        let Some(raw) = self.backend.get(&head)? else { return Ok(None) };
        let Some((count, fp)) = parse_head(&raw) else { return Ok(None) };
        let mut value = Zeroizing::new(String::new());
        for i in 1..=count {
            match self.backend.get(&format!("{head}:{i}"))? {
                Some(part) => value.push_str(&Zeroizing::new(part)),
                None => return Ok(None),
            }
        }
        Ok((fingerprint(&value) == fp).then_some(value))
    }
}

/// 쓰기 · 지우기 — 시험용 저장소(`WritableBackend`)에서만 있다.
impl<B: WritableBackend> AppSecrets<B> {
    fn raw_set(&self, target: &str, text: &str) -> Result<(), SecretError> {
        self.backend.delete(target)?;
        self.backend.set(target, text)
    }

    /// 값 하나를 쓴다 — 조각을 앞에서부터, 넘치는 옛 조각을 위에서부터 지우고, 머리를 마지막에.
    pub fn put(&self, agent: &str, app: &str, field: &str, value: &str) -> Result<(), SecretError> {
        check_ids(agent, app, field)?;
        if value.is_empty() || value.contains('\0') {
            return Err(SecretError::Invalid("an app secret must be a non-empty string"));
        }
        if value.len() > MAX_VALUE_BYTES {
            return Err(SecretError::Invalid("an app secret is too large"));
        }
        let head = head_key(&self.root_id, agent, app, field);
        let chunks = split(value);
        if chunks.len() > MAX_CHUNKS {
            return Err(SecretError::Invalid("an app secret is too large"));
        }
        for (i, part) in chunks.iter().enumerate() {
            self.raw_set(&format!("{head}:{}", i + 1), part)?;
        }
        for i in self.chunks_present(&head, chunks.len() + 1)?.into_iter().rev() {
            self.backend.delete(&format!("{head}:{i}"))?;
        }
        let head_text = format!("{{\"v\":{HEAD_VERSION},\"n\":{},\"fp\":\"{}\"}}", chunks.len(), fingerprint(value));
        self.raw_set(&head, &head_text)
    }

    /// 값을 지운다 — 머리를 먼저, 그다음 있는 조각을 모두 위에서부터.
    pub fn delete(&self, agent: &str, app: &str, field: &str) -> Result<bool, SecretError> {
        check_ids(agent, app, field)?;
        let head = head_key(&self.root_id, agent, app, field);
        let mut removed = self.backend.delete(&head)?;
        for i in self.chunks_present(&head, 1)?.into_iter().rev() {
            removed = self.backend.delete(&format!("{head}:{i}"))? || removed;
        }
        Ok(removed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn values_round_trip_in_python_chunk_layout() {
        let store = AppSecrets::with_root_id(MemoryKeyring::default(), "0123456789abcdef");
        let long: String = "가".repeat(1500) + "😀" + &"x".repeat(10);
        store.put("claude", "github", "bearer", &long).unwrap();
        let targets = store.backend().targets();
        let head = "nabla:0123456789abcdef:claude:github:bearer";
        assert_eq!(targets, [head.to_string(), format!("{head}:1"), format!("{head}:2")]);
        let head_text = store.backend().get(head).unwrap().unwrap();
        assert_eq!(head_text, format!("{{\"v\":1,\"n\":2,\"fp\":\"{}\"}}", fingerprint(&long)));
        assert_eq!(store.get("claude", "github", "bearer").unwrap().unwrap().as_str(), long);
        store.put("claude", "github", "bearer", "short").unwrap();
        assert_eq!(store.backend().targets().len(), 2, "the second chunk of the longer value is gone");
        assert!(store.delete("claude", "github", "bearer").unwrap());
        assert!(store.backend().targets().is_empty());
        assert_eq!(store.get("claude", "github", "bearer").unwrap(), None);
    }

    #[test]
    fn a_torn_value_reads_as_missing() {
        let store = AppSecrets::with_root_id(MemoryKeyring::default(), "0123456789abcdef");
        store.put("claude", "github", "bearer", "value").unwrap();
        store.backend().set("nabla:0123456789abcdef:claude:github:bearer:1", "changed").unwrap();
        assert_eq!(store.get("claude", "github", "bearer").unwrap(), None);
    }

    #[test]
    fn names_are_checked_before_any_keyring_call() {
        let store = AppSecrets::with_root_id(MemoryKeyring::default(), "0123456789abcdef");
        assert!(store.put("Bad", "github", "bearer", "v").is_err());
        assert!(store.put("claude", "github", "has:colon", "v").is_err());
        assert!(store.put("_client", "_identity", "bearer", "v").is_ok(), "reserved names are allowed");
        assert!(store.put("claude", "github", "bearer", "").is_err());
    }

    #[test]
    fn root_ids_match_the_python_hash_for_the_same_folder() {
        let dir = tempfile::tempdir().unwrap();
        let id = root_id(dir.path());
        assert_eq!(id.len(), 16);
        assert_eq!(root_id(&dir.path().join(".")), id);
        if cfg!(windows) {
            let upper = std::path::PathBuf::from(dir.path().to_string_lossy().to_uppercase());
            assert_eq!(root_id(&upper), id, "Windows folds case");
        }
    }
}
