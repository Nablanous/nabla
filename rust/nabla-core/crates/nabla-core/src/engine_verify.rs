//! 채팅 엔진 층(`.nabla-engine.json`, 포크 계약 2a)을 셸이 믿는 값에 맞댄다 — `chat_engine_supervisor.read_layer` 와 같은 규칙이고
//! 파일 해시만 `rayon` 으로 나눠 잰다.
//!
//! 1. 매니페스트 바이트의 sha256 이 `digest` 다 — 매니페스트와 파일을 함께 바꾼 층은 여기서 걸린다.
//! 2. 층 아래 모든 파일이 매니페스트의 `files` 에 있고 sha256 이 맞다 — 빠진 · 더한 · 바뀐 파일, 링크가 없다. 진입점(`bin.mjs`)은 목록에 있어야 한다.
//! 3. 띄울 node 의 sha256 이 매니페스트의 `node.sha256` 이다.
//!
//! 실패는 둘뿐이다 — 읽지 못했거나 꼴이 틀리면 `Damaged`, 대조가 어긋나면 `Altered`. 문구는 파이썬 판과 같다.
//!
//! **여는 모든 것을 열기 전에 잰다**(파이썬 판보다 엄격하다). 층 뿌리는 링크 · 접합점이 아닌 폴더, 매니페스트 · 층의 파일 · 띄울 node 는 링크 ·
//! 재해석 지점이 아닌 보통 파일이어야 한다(FIFO · 장치는 열지 않는다 — 파이썬 판은 FIFO 를 열다 멈춘다). 층 안의 파일(매니페스트 포함)은
//! `safepath::open_regular_file_under` 로 연다 — 링크를 따라가지 않고, 이름을 잰 뒤 부모 폴더가 바꿔치기돼도 **연 핸들이 층 안**이어야 하며, 그 핸들에서
//! 해시를 읽는다(이름으로 다시 열지 않으므로 잰 것과 읽은 것이 같은 파일이다). 층 밖의 node 는 `safepath::open_regular_file` 로 연다. 링크 · 재해석
//! 지점 · 층 밖은 `Altered`, 보통 파일이 아닌 것은 `Damaged` 다. 잰 뒤 띄우기 전의 짧은 틈에 바뀌는 것은 파이썬 판처럼 막지 못한다.

use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::{self, Read};
use std::path::{Path, PathBuf};

use rayon::prelude::*;
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const MANIFEST: &str = ".nabla-engine.json";
pub const BIN_REL: &str = "server/apps/server/dist/bin.mjs";
/// 명시 판이 없는 층이 D684(`--lan`)를 지원하는지 가리는 표지 — 진입 폴더의 `*.mjs` 가 모두 품어야 한다.
const D684_MARKERS: [&[u8]; 7] = [
    b"connectProtocolVersion",
    b"NABLA_CONNECT_DIRECT_MODE",
    b"NABLA_CONNECT_TUNNEL_SECRET_FILE",
    b"connect_tunnel_invalid",
    b"connect_cookie_refused",
    b"connect_path_refused",
    b"--lan",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum LayerError {
    #[error("The chat engine files in this app are missing or damaged")]
    Damaged,
    #[error("The chat engine files don't match this version of Nabla, so Nabla did not start them")]
    Altered,
}

impl LayerError {
    /// 실패 코드 — 파이썬 판의 `_failed("engine_layer", …)` 와 같다.
    pub const CODE: &'static str = "engine_layer";
    pub const HINT: &'static str = "Reinstall Nabla.";
}

#[derive(Debug, Clone, Serialize)]
pub struct Layer {
    pub version: String,
    pub node_version: String,
    pub bin: PathBuf,
    pub supports_connect: bool,
    /// 띄울 node 가 층 안의 목록에 든 파일이라 층 대조가 그 해시까지 쟀다 — 감독은 그때 node 판 조회를 건너뛴다(`read_layer` 의 같은 칸).
    pub verified_layer_node: bool,
    pub files: usize,
    pub bytes: u64,
}

/// `node` 가 `layer` 안이면 그 `/` 상대 경로(파이썬 `is_relative_to` 처럼 글자로 잰다, Windows 는 대소문자를 가리지 않는다).
fn layer_relative(layer: &Path, node: &Path) -> Option<String> {
    let fold = |p: &Path| if cfg!(windows) { PathBuf::from(p.to_string_lossy().to_lowercase()) } else { p.to_path_buf() };
    if !fold(node).starts_with(fold(layer)) {
        return None;
    }
    let rel: Vec<String> =
        node.components().skip(layer.components().count()).map(|c| c.as_os_str().to_string_lossy().into_owned()).collect();
    (!rel.is_empty()).then(|| rel.join("/"))
}

fn is_digest(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// 매니페스트의 파일 이름 — 층 안의 `/` 상대 경로(빈 조각 · `.` · `..` · 역슬래시 · `:` · 제어 문자 없음, 1~1024자).
pub fn layer_rel_ok(rel: &str) -> bool {
    let count = rel.chars().count();
    (1..=1024).contains(&count)
        && !rel.chars().any(|c| c == '\\' || c == ':' || (c as u32) < 0x20)
        && rel.split('/').all(|seg| !matches!(seg, "" | "." | ".."))
}

fn is_version_text(text: &str) -> bool {
    (1..=64).contains(&text.len()) && text.bytes().all(|b| (0x21..=0x7e).contains(&b))
}

fn is_semver(text: &str) -> bool {
    let parts: Vec<&str> = text.split('.').collect();
    parts.len() == 3 && parts.iter().all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
}

/// 보통 파일만 연다(`safepath::open_regular_file`) — 링크 · 재해석 지점은 `Altered`, 보통 파일이 아니거나 열지 못하면 `Damaged` 다. 부르는 쪽은
/// 돌려받은 핸들에서만 읽는다.
fn open_verified(path: &Path) -> Result<File, LayerError> {
    crate::safepath::open_regular_file(path).map_err(open_failure)
}

/// 층 안의 파일 하나(`/` 상대 경로)를 연다 — 연 핸들이 층 안이어야 한다(`safepath::open_regular_file_under`).
fn open_in_layer(layer: &Path, rel: &str) -> Result<File, LayerError> {
    let segments: Vec<&str> = rel.split('/').collect();
    crate::safepath::open_regular_file_under(layer, &segments).map_err(open_failure)
}

fn open_failure(e: crate::safepath::OpenError) -> LayerError {
    match e {
        crate::safepath::OpenError::Link | crate::safepath::OpenError::Outside => LayerError::Altered,
        _ => LayerError::Damaged,
    }
}

/// 연 핸들에서 끝까지 읽은 sha256 과 크기.
fn digest_of(mut file: File) -> Result<(String, u64), LayerError> {
    sha256_of(&mut file).map_err(|_| LayerError::Damaged)
}

/// 연 핸들에서 끝까지 읽은 sha256 과 읽은 바이트 수.
fn sha256_of(file: &mut File) -> io::Result<(String, u64)> {
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    let mut total = 0u64;
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        total += n as u64;
    }
    Ok((hex::encode(hasher.finalize()), total))
}

/// 보통 파일 하나의 sha256 과 크기 — `open_verified` 로 열고 그 핸들에서 읽는다.
fn digest_verified(path: &Path) -> Result<(String, u64), LayerError> {
    digest_of(open_verified(path)?)
}

/// 보통 파일 하나의 sha256(16진) — 링크 · 재해석 지점 · 보통 파일이 아닌 것은 읽지 않고 오류다.
pub fn sha256_file(path: &Path) -> io::Result<String> {
    digest_verified(path).map(|(digest, _)| digest).map_err(|e| io::Error::other(e.to_string()))
}

struct Shape {
    version: String,
    node_version: String,
    node_sha256: String,
    files: BTreeMap<String, String>,
}

fn shape_of(doc: &Value) -> Option<Shape> {
    let obj = doc.as_object()?;
    // 파이썬의 `doc.get("schema") != 1` 은 `1.0` 과 `true` 도 1 로 본다 — 같은 판정을 쓴다.
    let schema_one = match obj.get("schema") {
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64() == Some(1.0),
        _ => false,
    };
    if !schema_one {
        return None;
    }
    if obj.get("dirty") != Some(&Value::Bool(false)) {
        return None;
    }
    let version = obj.get("version")?.as_str().filter(|v| is_version_text(v))?;
    let node = obj.get("node")?.as_object()?;
    let node_version = node.get("version")?.as_str().filter(|v| is_semver(v))?;
    let node_sha = node.get("sha256")?.as_str().filter(|v| is_digest(v))?;
    let listed = obj.get("files")?.as_object()?;
    if !listed.contains_key(BIN_REL) {
        return None;
    }
    let mut files = BTreeMap::new();
    for (rel, sha) in listed {
        let sha = sha.as_str().filter(|s| is_digest(s))?;
        if !layer_rel_ok(rel) {
            return None;
        }
        files.insert(rel.clone(), sha.to_owned());
    }
    Some(Shape { version: version.to_owned(), node_version: node_version.to_owned(), node_sha256: node_sha.to_owned(), files })
}

/// 층 아래 모든 파일(뿌리의 매니페스트만 빼고)의 `/` 상대 경로. 링크 · 접합점이 하나라도 있으면 손댄 층이다.
fn layer_files(layer: &Path) -> Result<BTreeMap<String, PathBuf>, LayerError> {
    let mut out = BTreeMap::new();
    let mut stack = vec![(layer.to_path_buf(), String::new())];
    while let Some((dir, prefix)) = stack.pop() {
        let entries = fs::read_dir(&dir).map_err(|_| LayerError::Damaged)?;
        for entry in entries {
            let entry = entry.map_err(|_| LayerError::Damaged)?;
            let meta = fs::symlink_metadata(entry.path()).map_err(|_| LayerError::Damaged)?;
            let name = entry.file_name().into_string().map_err(|_| LayerError::Altered)?;
            let rel = if prefix.is_empty() { name } else { format!("{prefix}/{name}") };
            if meta.file_type().is_symlink() {
                return Err(LayerError::Altered);
            }
            if meta.is_dir() {
                if is_reparse(&meta) {
                    return Err(LayerError::Altered);
                }
                stack.push((entry.path(), rel));
            } else if rel != MANIFEST {
                out.insert(rel, entry.path());
            }
        }
    }
    Ok(out)
}

fn is_reparse(meta: &fs::Metadata) -> bool {
    crate::safepath::is_reparse_point(meta)
}

fn supports_connect(layer: &Path, doc: &Value) -> bool {
    let explicit = doc
        .get("connectProtocolVersion")
        .filter(|v| !v.is_null())
        .or_else(|| doc.get("capabilities").and_then(|c| c.as_object()).and_then(|c| c.get("connectProtocolVersion")));
    if let Some(explicit) = explicit.filter(|v| !v.is_null()) {
        return explicit.as_i64().is_some_and(|n| n >= 1) && !explicit.is_f64();
    }
    let dist = layer.join("server/apps/server/dist");
    let Ok(entries) = fs::read_dir(&dist) else { return false };
    let mut scripts: Vec<PathBuf> =
        entries.filter_map(Result::ok).map(|e| e.path()).filter(|p| p.extension().is_some_and(|x| x == "mjs")).collect();
    scripts.sort();
    let mut remaining: BTreeSet<&[u8]> = D684_MARKERS.into_iter().collect();
    for script in scripts {
        let Ok(meta) = fs::symlink_metadata(&script) else { return false };
        if !meta.is_file() || meta.file_type().is_symlink() {
            continue;
        }
        let mut blob = Vec::new();
        let Some(name) = script.file_name().and_then(|n| n.to_str()) else { return false };
        let Ok(mut file) = open_in_layer(layer, &format!("server/apps/server/dist/{name}")) else { return false };
        if file.read_to_end(&mut blob).is_err() {
            return false;
        }
        remaining.retain(|marker| !blob.windows(marker.len()).any(|w| w == *marker));
        if remaining.is_empty() {
            return true;
        }
    }
    false
}

/// 엔진 층을 믿는 값 `digest` 에 맞대고 매니페스트를 읽는다. `node` 를 주면 그 실행 파일의 해시도 잰다.
pub fn read_layer(layer: &Path, digest: &str, node: Option<&Path>) -> Result<Layer, LayerError> {
    let root = fs::symlink_metadata(layer).map_err(|_| LayerError::Damaged)?;
    if root.file_type().is_symlink() || is_reparse(&root) {
        return Err(LayerError::Altered);
    }
    if !root.is_dir() {
        return Err(LayerError::Damaged);
    }
    let mut raw = Vec::new();
    open_in_layer(layer, MANIFEST)?.read_to_end(&mut raw).map_err(|_| LayerError::Damaged)?;
    if !is_digest(digest) || hex::encode(Sha256::digest(&raw)) != digest {
        return Err(LayerError::Altered);
    }
    let doc: Value = serde_json::from_slice(&raw).map_err(|_| LayerError::Damaged)?;
    let shape = shape_of(&doc).ok_or(LayerError::Damaged)?;
    let found = layer_files(layer)?;
    if found.len() != shape.files.len() || !found.keys().eq(shape.files.keys()) {
        return Err(LayerError::Altered);
    }
    let checks: Vec<Result<u64, LayerError>> = shape
        .files
        .par_iter()
        .map(|(rel, want)| {
            let (got, size) = digest_of(open_in_layer(layer, rel)?)?;
            if &got == want { Ok(size) } else { Err(LayerError::Altered) }
        })
        .collect();
    if checks.contains(&Err(LayerError::Altered)) {
        return Err(LayerError::Altered);
    }
    let bytes = checks.into_iter().sum::<Result<u64, LayerError>>()?;
    // 층 안의 목록에 든 node 는 위의 대조가 이미 그 해시를 쟀다 — 다시 읽지 않는다
    let listed_node = node.and_then(|n| layer_relative(layer, n)).and_then(|rel| shape.files.get(&rel).cloned());
    if let Some(node) = node {
        let actual = match &listed_node {
            Some(sha) => sha.clone(),
            None => digest_verified(node)?.0,
        };
        if actual != shape.node_sha256 {
            return Err(LayerError::Altered);
        }
    }
    Ok(Layer {
        version: shape.version,
        node_version: shape.node_version,
        bin: layer.join(BIN_REL),
        supports_connect: supports_connect(layer, &doc),
        verified_layer_node: listed_node.is_some(),
        files: shape.files.len(),
        bytes,
    })
}

/// 층 폴더의 파일로 매니페스트를 짓는다 — 시험 · 벤치마크의 도구다(빌드는 `runtime/` 의 굽기 스크립트가 짓는다).
pub fn build_manifest(layer: &Path, version: &str, node_version: &str, node_sha256: &str) -> io::Result<Vec<u8>> {
    let found = layer_files(layer).map_err(|e| io::Error::other(e.to_string()))?;
    let mut files = serde_json::Map::new();
    for (rel, path) in found {
        files.insert(rel, Value::String(sha256_file(&path)?));
    }
    let doc = serde_json::json!({
        "schema": 1,
        "dirty": false,
        "version": version,
        "node": {"version": node_version, "sha256": node_sha256},
        "files": files,
    });
    let mut raw = serde_json::to_vec_pretty(&doc).map_err(io::Error::other)?;
    raw.push(b'\n');
    Ok(raw)
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Fixture {
        dir: tempfile::TempDir,
        _node_dir: tempfile::TempDir,
        digest: String,
        node: PathBuf,
    }

    fn layer_with(extra: &[(&str, &[u8])]) -> Fixture {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let bin = root.join(BIN_REL);
        fs::create_dir_all(bin.parent().unwrap()).unwrap();
        fs::write(&bin, b"import './chunk.mjs';\n").unwrap();
        fs::write(root.join("server/apps/server/dist/chunk.mjs"), b"export const connectProtocolVersion = 1;\n").unwrap();
        for (rel, body) in extra {
            let path = root.join(rel);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, body).unwrap();
        }
        let node_dir = tempfile::tempdir().unwrap();
        let node = node_dir.path().join("node.exe");
        fs::write(&node, b"node binary").unwrap();
        let node_sha = sha256_file(&node).unwrap();
        let raw = build_manifest(root, "0.4.2", "26.13.1", &node_sha).unwrap();
        fs::write(root.join(MANIFEST), &raw).unwrap();
        Fixture {
            dir,
            _node_dir: node_dir,
            digest: hex::encode(Sha256::digest(&raw)),
            node,
        }
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_built_layer_verifies() {
        let f = layer_with(&[("web/index.html", b"<html>"), ("node_modules/a/b.js", b"x")]);
        let layer = read_layer(f.dir.path(), &f.digest, Some(&f.node)).unwrap();
        assert_eq!(layer.version, "0.4.2");
        assert_eq!(layer.node_version, "26.13.1");
        assert_eq!(layer.files, 4);
        assert!(layer.bin.ends_with("bin.mjs"));
        assert!(!layer.supports_connect, "markers are missing and no explicit version is set");
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_changed_added_or_missing_file_is_altered() {
        let f = layer_with(&[("web/a.js", b"one")]);
        fs::write(f.dir.path().join("web/a.js"), b"two").unwrap();
        assert_eq!(read_layer(f.dir.path(), &f.digest, None).unwrap_err(), LayerError::Altered);

        let f = layer_with(&[]);
        fs::write(f.dir.path().join("extra.js"), b"new").unwrap();
        assert_eq!(read_layer(f.dir.path(), &f.digest, None).unwrap_err(), LayerError::Altered);

        let f = layer_with(&[("web/a.js", b"one")]);
        fs::remove_file(f.dir.path().join("web/a.js")).unwrap();
        assert_eq!(read_layer(f.dir.path(), &f.digest, None).unwrap_err(), LayerError::Altered);
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn the_manifest_must_match_the_trusted_digest() {
        let f = layer_with(&[]);
        assert_eq!(read_layer(f.dir.path(), &"0".repeat(64), None).unwrap_err(), LayerError::Altered);
        assert_eq!(read_layer(f.dir.path(), "not-a-digest", None).unwrap_err(), LayerError::Altered);
        let empty = tempfile::tempdir().unwrap();
        assert_eq!(read_layer(empty.path(), &f.digest, None).unwrap_err(), LayerError::Damaged);
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_node_listed_inside_the_layer_is_verified_by_the_layer_pass() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let bin = root.join(BIN_REL);
        fs::create_dir_all(bin.parent().unwrap()).unwrap();
        fs::write(&bin, b"export {};\n").unwrap();
        let node = root.join("node").join("node.exe");
        fs::create_dir_all(node.parent().unwrap()).unwrap();
        fs::write(&node, b"bundled node").unwrap();
        let raw = build_manifest(root, "0.4.2", "26.13.1", &sha256_file(&node).unwrap()).unwrap();
        fs::write(root.join(MANIFEST), &raw).unwrap();
        let digest = hex::encode(Sha256::digest(&raw));
        assert!(read_layer(root, &digest, Some(&node)).unwrap().verified_layer_node);
        let outside = tempfile::tempdir().unwrap();
        let copy = outside.path().join("node.exe");
        fs::copy(&node, &copy).unwrap();
        assert!(!read_layer(root, &digest, Some(&copy)).unwrap().verified_layer_node, "a node outside the layer is hashed on its own");
        assert!(!read_layer(root, &digest, None).unwrap().verified_layer_node);
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_different_node_is_altered() {
        let f = layer_with(&[]);
        fs::write(&f.node, b"another node").unwrap();
        assert_eq!(read_layer(f.dir.path(), &f.digest, Some(&f.node)).unwrap_err(), LayerError::Altered);
    }

    #[cfg(any(windows, target_os = "linux"))]
    fn manifest_digest(root: &Path, doc: &Value) -> String {
        let raw = serde_json::to_vec(doc).unwrap();
        fs::write(root.join(MANIFEST), &raw).unwrap();
        hex::encode(Sha256::digest(&raw))
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn traversal_names_and_bad_shapes_are_damaged() {
        let f = layer_with(&[]);
        let root = f.dir.path();
        let good: Value = serde_json::from_slice(&fs::read(root.join(MANIFEST)).unwrap()).unwrap();
        let mut mutations: Vec<Value> = Vec::new();
        for bad_rel in ["../outside.js", "a/../b.js", "a//b.js", "./a.js", "C:/x.js", "a\\b.js", "a\u{1}b"] {
            let mut doc = good.clone();
            doc["files"][bad_rel] = Value::String("0".repeat(64));
            mutations.push(doc);
        }
        let mut doc = good.clone();
        doc["dirty"] = Value::Bool(true);
        mutations.push(doc);
        let mut doc = good.clone();
        doc["schema"] = Value::from(2);
        mutations.push(doc);
        let mut doc = good.clone();
        doc["files"].as_object_mut().unwrap().remove(BIN_REL);
        mutations.push(doc);
        let mut doc = good.clone();
        doc["node"]["version"] = Value::String("v26".into());
        mutations.push(doc);
        for doc in mutations {
            let digest = manifest_digest(root, &doc);
            assert_eq!(read_layer(root, &digest, None).unwrap_err(), LayerError::Damaged, "{doc}");
        }
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_linked_folder_inside_the_layer_is_altered() {
        let f = layer_with(&[]);
        let outside = tempfile::tempdir().unwrap();
        fs::write(outside.path().join("x.js"), b"x").unwrap();
        crate::test_support::dir_link(&f.dir.path().join("linked"), outside.path());
        assert_eq!(read_layer(f.dir.path(), &f.digest, None).unwrap_err(), LayerError::Altered);
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn the_layer_root_must_be_a_real_folder() {
        let f = layer_with(&[]);
        let holder = tempfile::tempdir().unwrap();
        let linked = holder.path().join("linked-layer");
        crate::test_support::dir_link(&linked, f.dir.path());
        assert_eq!(read_layer(&linked, &f.digest, None).unwrap_err(), LayerError::Altered, "a linked root is not opened");
        let file = holder.path().join("not-a-folder");
        fs::write(&file, b"x").unwrap();
        assert_eq!(read_layer(&file, &f.digest, None).unwrap_err(), LayerError::Damaged);
        assert!(read_layer(f.dir.path(), &f.digest, None).is_ok());
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn the_manifest_and_the_node_must_be_regular_files() {
        let f = layer_with(&[]);
        let node_dir = tempfile::tempdir().unwrap();
        assert_eq!(read_layer(f.dir.path(), &f.digest, Some(node_dir.path())).unwrap_err(), LayerError::Damaged, "a folder is not a node");
        let empty = tempfile::tempdir().unwrap();
        fs::create_dir(empty.path().join(MANIFEST)).unwrap();
        assert_eq!(read_layer(empty.path(), &f.digest, None).unwrap_err(), LayerError::Damaged, "a folder is not a manifest");
    }

    // POSIX 가운데 가두는 열기(`openat2`)가 있는 Linux 만 — 다른 POSIX 는 매니페스트부터 열지 못해 모두 `Damaged` 다
    #[cfg(target_os = "linux")]
    #[test]
    fn links_and_fifos_are_refused_before_they_are_opened() {
        use std::os::unix::ffi::OsStrExt;
        let f = layer_with(&[("web/a.js", b"one")]);
        let root = f.dir.path();
        // 목록에 든 파일을 FIFO 로 바꾼다 — 열면 쓰는 쪽을 기다리며 멈출 자리다
        let fifo = root.join("web/a.js");
        fs::remove_file(&fifo).unwrap();
        let name = std::ffi::CString::new(fifo.as_os_str().as_bytes()).unwrap();
        assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
        assert_eq!(read_layer(root, &f.digest, None).unwrap_err(), LayerError::Damaged);

        let f = layer_with(&[]);
        let linked_node = f.dir.path().parent().unwrap().join(format!("node-link-{}", uuid::Uuid::new_v4().simple()));
        std::os::unix::fs::symlink(&f.node, &linked_node).unwrap();
        assert_eq!(
            read_layer(f.dir.path(), &f.digest, Some(&linked_node)).unwrap_err(),
            LayerError::Altered,
            "a linked node is not hashed"
        );
        fs::remove_file(&linked_node).unwrap();

        let f = layer_with(&[]);
        let real = f.dir.path().parent().unwrap().join(format!("manifest-{}", uuid::Uuid::new_v4().simple()));
        fs::rename(f.dir.path().join(MANIFEST), &real).unwrap();
        std::os::unix::fs::symlink(&real, f.dir.path().join(MANIFEST)).unwrap();
        assert_eq!(read_layer(f.dir.path(), &f.digest, None).unwrap_err(), LayerError::Altered, "a linked manifest is not read");
        fs::remove_file(&real).unwrap();
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn connect_support_reads_the_explicit_version_or_every_marker() {
        let f = layer_with(&[]);
        let mut doc: Value = serde_json::from_slice(&fs::read(f.dir.path().join(MANIFEST)).unwrap()).unwrap();
        doc["connectProtocolVersion"] = Value::from(2);
        let digest = manifest_digest(f.dir.path(), &doc);
        assert!(read_layer(f.dir.path(), &digest, None).unwrap().supports_connect);

        let all: Vec<u8> = D684_MARKERS.join(&b' ');
        let f = layer_with(&[("server/apps/server/dist/zz.mjs", &all)]);
        assert!(read_layer(f.dir.path(), &f.digest, None).unwrap().supports_connect);
    }

    #[cfg(not(any(windows, target_os = "linux")))]
    #[test]
    fn a_layer_is_never_trusted_where_opens_cannot_be_confined() {
        // 가두는 열기가 없으면 매니페스트부터 열지 못한다 — 온전한 층도 믿지 않는다(닫힌 채로 실패)
        let f = layer_with(&[("web/index.html", b"<html>")]);
        assert_eq!(read_layer(f.dir.path(), &f.digest, Some(&f.node)).unwrap_err(), LayerError::Damaged);
        // 열기 전에 재는 뿌리 검사는 그대로다
        let holder = tempfile::tempdir().unwrap();
        let linked = holder.path().join("linked-layer");
        crate::test_support::dir_link(&linked, f.dir.path());
        assert_eq!(read_layer(&linked, &f.digest, None).unwrap_err(), LayerError::Altered, "a linked root is not opened");
        let file = holder.path().join("not-a-folder");
        fs::write(&file, b"x").unwrap();
        assert_eq!(read_layer(&file, &f.digest, None).unwrap_err(), LayerError::Damaged);
    }
}
