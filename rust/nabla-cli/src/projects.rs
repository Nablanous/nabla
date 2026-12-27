//! 호스트의 프로젝트 등록부(`<NABLA_ROOT>/config/projects.json`) — 파이썬 `backend/projects.py` 를 칸 · 순서 · 문장까지 옮겼다.
//!
//! 두 판이 같은 파일을 쓴다. 그래서 같은 잠금(`config/projects.lock`), 같은 원자적 쓰기, 같은 정규화(원격 주소 → 프로젝트 키,
//! git common dir → 클론 id), 같은 기본값과 **같은 칸 순서**(파이썬 사전은 넣은 순서를 지킨다 — `preserve_order` 로 맞춘다)를 쓴다.
//! 이 모듈은 등록된 설정을 보존할 뿐 setup 실행 · 원격 접근 · worktree 생성을 하지 않는다.

use std::ffi::OsString;
use std::path::{Component, Path, PathBuf};

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};

use crate::fsx;
use crate::gitcmd::{self, GitError};

pub const BRIEF_MAX: usize = 2000;
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProjectError(pub String);

impl std::fmt::Display for ProjectError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

type Result<T> = std::result::Result<T, ProjectError>;

fn fail<T>(message: impl Into<String>) -> Result<T> {
    Err(ProjectError(message.into()))
}

fn control(c: char) -> bool {
    (c as u32) < 32 || c as u32 == 127
}

/// 글 칸 하나 — 비지 않고, 상한 안이고, 제어 문자가 없다. 다듬은 값을 돌려준다.
fn text(value: Option<&Value>, field: &str, limit: usize) -> Result<String> {
    match value.and_then(Value::as_str) {
        Some(s) if !s.trim().is_empty() && s.chars().count() <= limit && !s.chars().any(control) => Ok(s.trim().to_string()),
        _ => fail(format!("{field} must be a nonempty string without control characters")),
    }
}

/// UNC · WSL 경로는 resolve 하기 전에 막는다 — 경로 해석만으로도 SMB 인증이 나갈 수 있다.
fn reject_network(raw: &str) -> Result<()> {
    let head: String = raw.chars().take(2).collect();
    if matches!(head.as_str(), "\\\\" | "//" | "\\/" | "/\\") {
        return fail("Network (UNC) and WSL paths are not supported; choose a local folder");
    }
    Ok(())
}

fn path_text(path: &Path) -> String {
    path.as_os_str().to_string_lossy().into_owned()
}

/// `\\?\C:\x` → `C:\x`, `\\?\UNC\s\x` → `\\s\x` — 같은 위치가 늘 같은 모양이 되게(`safepath._resolved`).
fn strip_verbatim(path: PathBuf) -> PathBuf {
    let text = path_text(&path);
    if let Some(rest) = text.strip_prefix("\\\\?\\UNC\\") {
        return PathBuf::from(format!("\\\\{rest}"));
    }
    if let Some(rest) = text.strip_prefix("\\\\?\\")
        && rest.chars().nth(1) == Some(':')
    {
        return PathBuf::from(rest);
    }
    path
}

/// `Path.resolve()`(엄격하지 않게) — 있는 앞부분은 링크까지 풀고, 없는 뒷부분은 글자로 잇는다.
pub fn resolve(path: &Path) -> std::io::Result<PathBuf> {
    let absolute = std::path::absolute(path)?;
    let mut existing = absolute.clone();
    let mut rest: Vec<OsString> = Vec::new();
    loop {
        if let Ok(real) = std::fs::canonicalize(&existing) {
            let mut out = strip_verbatim(real);
            for part in rest.iter().rev() {
                match Path::new(part).components().next() {
                    Some(Component::ParentDir) => {
                        out.pop();
                    }
                    Some(Component::CurDir) | None => {}
                    _ => out.push(part),
                }
            }
            return Ok(out);
        }
        match (existing.parent().map(Path::to_path_buf), existing.file_name().map(|n| n.to_os_string())) {
            (Some(parent), Some(name)) => {
                rest.push(name);
                existing = parent;
            }
            _ => return Ok(absolute),
        }
    }
}

fn local_path(raw: Option<&Value>, absolute: bool) -> Result<PathBuf> {
    match raw {
        Some(Value::String(text)) => local_path_text(text, absolute),
        _ => fail("Path must be a nonempty local path"),
    }
}

fn local_path_text(text_value: &str, absolute: bool) -> Result<PathBuf> {
    let text = text(Some(&Value::String(text_value.to_string())), "Path", 32767)?;
    reject_network(&text)?;
    let path = crate::env::expand_user(&text);
    reject_network(&path_text(&path))?;
    if absolute && !path.is_absolute() {
        return fail("Path must be absolute");
    }
    let resolved = resolve(&path).map_err(|_| ProjectError("Could not resolve this local path".into()))?;
    reject_network(&path_text(&resolved))?;
    Ok(resolved)
}

/// `os.path.normcase` — Windows 는 소문자 · 역슬래시, 그 밖은 그대로.
fn normcase(text: &str) -> String {
    if cfg!(windows) { text.replace('/', "\\").to_lowercase() } else { text.to_string() }
}

fn path_key(raw: &str) -> Result<String> {
    Ok(normcase(&path_text(&local_path_text(raw, false)?)))
}

fn sha16(text: &str) -> String {
    let digest = Sha256::digest(text.as_bytes());
    digest.iter().take(8).map(|b| format!("{b:02x}")).collect()
}

pub fn project_id(project_key: &str) -> Result<String> {
    Ok(sha16(&text(Some(&Value::String(project_key.to_string())), "Project key", 32767)?))
}

pub fn repo_id(common_dir: &str) -> Result<String> {
    Ok(sha16(&path_key(common_dir)?))
}

/// 파이썬 `urlsplit` 가운데 원격 키에 쓰는 몫 — (scheme, netloc, path). 질의 · 조각은 path 에서 뗀다.
fn split_url(text: &str) -> (String, String, String) {
    let (scheme, rest) = match text.split_once(':') {
        Some((scheme, rest))
            if !scheme.is_empty()
                && scheme.chars().next().is_some_and(|c| c.is_ascii_alphabetic())
                && scheme.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '-' | '.')) =>
        {
            (scheme.to_ascii_lowercase(), rest)
        }
        _ => (String::new(), text),
    };
    let (netloc, path) = match rest.strip_prefix("//") {
        Some(after) => {
            let end = after.find(['/', '?', '#']).unwrap_or(after.len());
            (after[..end].to_string(), &after[end..])
        }
        None => (String::new(), rest),
    };
    let path = path.split(['?', '#']).next().unwrap_or_default().to_string();
    (scheme, netloc, path)
}

/// netloc → (hostname 소문자, port). 꼴이 틀린 포트는 `urlsplit` 처럼 오류다.
fn host_port(netloc: &str) -> Result<(Option<String>, Option<u32>)> {
    let invalid = || ProjectError("Remote URL is invalid".into());
    let hostinfo = netloc.rsplit_once('@').map_or(netloc, |(_, host)| host);
    let (host, port) = if let Some(inner) = hostinfo.strip_prefix('[') {
        let (host, tail) = inner.split_once(']').ok_or_else(invalid)?;
        (host.to_string(), tail.strip_prefix(':').map(str::to_string))
    } else if hostinfo.contains('[') || hostinfo.contains(']') {
        return Err(invalid());
    } else {
        match hostinfo.split_once(':') {
            Some((host, port)) => (host.to_string(), Some(port.to_string())),
            None => (hostinfo.to_string(), None),
        }
    };
    let port = match port.filter(|p| !p.is_empty()) {
        Some(p) => {
            let n: u32 = p.parse().map_err(|_| invalid())?;
            if !p.chars().all(|c| c.is_ascii_digit()) || n > 65535 {
                return Err(invalid());
            }
            Some(n)
        }
        None => None,
    };
    Ok(((!host.is_empty()).then(|| host.to_lowercase()), port))
}

/// `urllib.parse.unquote` — `%XX` 를 바이트로 풀고 UTF-8 로 읽는다(틀린 꼴은 그대로 둔다).
fn percent_decode(text: &str) -> String {
    let hex = |b: u8| (b as char).to_digit(16).map(|d| d as u8);
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%'
            && i + 2 < bytes.len()
            && let (Some(hi), Some(lo)) = (hex(bytes[i + 1]), hex(bytes[i + 2]))
        {
            out.push(hi * 16 + lo);
            i += 3;
            continue;
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn drive_path(text: &str) -> bool {
    let mut chars = text.chars();
    matches!((chars.next(), chars.next(), chars.next()), (Some(d), Some(':'), Some('/' | '\\')) if d.is_ascii_alphabetic())
}

/// scp 꼴(`[user@]host:path`) — `(?:[^/@:\\]+@)?([^/@:\\]+):(.+)` 의 전체 일치.
fn scp(text: &str) -> Option<(String, String)> {
    let plain = |s: &str| !s.is_empty() && !s.contains(['/', '@', ':', '\\']);
    let (user_host, path) = text.split_once(':')?;
    let host = match user_host.split_once('@') {
        Some((user, host)) if plain(user) => host,
        Some(_) => return None,
        None => user_host,
    };
    (plain(host) && !path.is_empty()).then(|| (host.to_string(), path.to_string()))
}

/// `host:port/` 로 시작하는가 — `^[^/:]+:[0-9]+/`.
fn host_port_prefix(text: &str) -> bool {
    let Some((host, rest)) = text.split_once(':') else { return false };
    if host.is_empty() || host.contains('/') {
        return false;
    }
    let digits: String = rest.chars().take_while(char::is_ascii_digit).collect();
    !digits.is_empty() && rest[digits.len()..].starts_with('/')
}

/// https · ssh · scp 주소를 자격 · 질의 없는 키로 만든다. GitHub 경로는 대소문자를 접는다. 로컬 원격은 경로 키다.
pub fn normalize_remote(raw: &str) -> Result<String> {
    let text = text(Some(&Value::String(raw.to_string())), "Remote URL", 32767)?;
    if drive_path(&text) || text.starts_with('/') || text.starts_with('\\') || text.starts_with("./") || text.starts_with("../") {
        return path_key(&text);
    }
    let mut default_port: Option<u32> = None;
    let (host, path, port) = if text.contains("://") {
        let (scheme, netloc, path) = split_url(&text);
        if scheme == "file" {
            let (host, _) = host_port(&netloc)?;
            if !matches!(host.as_deref(), None | Some("localhost")) {
                return fail("Network file remotes are not supported");
            }
            let mut local = percent_decode(&path);
            if cfg!(windows) && local.len() > 3 && local.starts_with('/') && drive_path(&local[1..]) {
                local.remove(0);
            }
            return path_key(&local);
        }
        default_port = Some(match scheme.as_str() {
            "http" => 80,
            "https" => 443,
            "ssh" | "git+ssh" => 22,
            "git" => 9418,
            _ => return fail("Unsupported remote URL scheme"),
        });
        let (host, port) = host_port(&netloc)?;
        (host, path, port)
    } else if !text.contains('@') && host_port_prefix(&text) {
        let (_, netloc, path) = split_url(&format!("//{text}"));
        let (host, port) = host_port(&netloc)?;
        (host, path, port)
    } else if let Some((host, path)) = scp(&text) {
        let path = path.split('?').next().unwrap_or_default().split('#').next().unwrap_or_default().to_string();
        (Some(host.to_lowercase()), path, None)
    } else if text.contains('/') && !text.starts_with('~') {
        let (_, netloc, path) = split_url(&format!("//{text}"));
        let (host, port) = host_port(&netloc)?;
        (host, path, port)
    } else {
        return path_key(&text);
    };
    let Some(host) = host else {
        return fail("Remote URL must contain a host and repository path");
    };
    if host.is_empty()
        || !host.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '.' || c == '-')
        || path.contains('@')
        || path.contains(':')
    {
        return fail("Remote URL must contain a valid host and repository path");
    }
    let mut path = path.trim_matches('/').to_string();
    if path.to_lowercase().ends_with(".git") {
        path.truncate(path.len() - 4);
    }
    if path.is_empty() || path.split('/').any(|p| p.is_empty() || p == "." || p == "..") {
        return fail("Remote URL must contain a repository path");
    }
    let suffix = match port {
        Some(port) if Some(port) != default_port => format!(":{port}"),
        _ => String::new(),
    };
    if host == "github.com" {
        if path.split('/').count() != 2 {
            return fail("GitHub remotes must name an owner and repository");
        }
        return Ok(format!("{host}{suffix}/{}", path.to_lowercase()));
    }
    Ok(format!("{host}{suffix}/{path}"))
}

fn git(path: &Path, args: &[&str]) -> Result<gitcmd::GitOutput> {
    gitcmd::git(path, args).map_err(|err| match err {
        GitError::Missing => ProjectError(gitcmd::GIT_MISSING_REFUSAL.into()),
        GitError::Failed => ProjectError("Could not inspect this repository with git".into()),
    })
}

fn git_path(path: &Path, flag: &str) -> Result<PathBuf> {
    let result = git(path, &["rev-parse", flag])?;
    let raw = result.stdout.trim();
    if !result.ok || raw.is_empty() {
        return fail("Could not identify this repository");
    }
    reject_network(raw)?;
    let candidate = PathBuf::from(raw);
    let joined = if candidate.is_absolute() { candidate } else { path.join(candidate) };
    local_path_text(&path_text(&joined), false)
}

fn same_place(a: &Path, b: &Path) -> bool {
    normcase(&path_text(a)) == normcase(&path_text(b))
}

fn anchor(path: &Path) -> PathBuf {
    path.components().take_while(|c| matches!(c, Component::Prefix(_) | Component::RootDir)).collect()
}

/// 작업 폴더로 쓸 수 있는가 — 있는 폴더 · 집 폴더나 파일 시스템 뿌리가 아님 · git 작업 트리(`workspace.validate_workspace_path`).
fn validate_workspace(raw: &Path) -> Result<PathBuf> {
    let p = resolve(&crate::env::expand_user(&path_text(raw))).map_err(|_| ProjectError("Could not resolve this local path".into()))?;
    if !p.is_dir() {
        return fail(format!("Workspace path is not a directory: {}", p.display()));
    }
    let home = crate::env::home_dir().and_then(|h| resolve(&h).ok());
    if home.is_some_and(|h| same_place(&h, &p)) || same_place(&p, &anchor(&p)) {
        return fail("Home root / filesystem root cannot be used as a workspace");
    }
    let inside = git(&p, &["rev-parse", "--is-inside-work-tree"])?;
    if !inside.ok || inside.stdout.trim() != "true" {
        return fail(format!("Workspace must be a git repo (recovery safeguard): {} — run `git init` and retry", p.display()));
    }
    Ok(p)
}

/// 메인 체크아웃 하나 → `{path, common_dir, repo_id}`. linked worktree 는 거절한다.
fn inspect_clone(raw: &str) -> Result<Map<String, Value>> {
    let path = local_path_text(raw, false)?;
    validate_workspace(&path)?;
    let top = git_path(&path, "--show-toplevel")?;
    let git_dir = git_path(&path, "--git-dir")?;
    let common = git_path(&path, "--git-common-dir")?;
    if normcase(&path_text(&git_dir)) != normcase(&path_text(&common)) {
        return fail("Register the main checkout, not a linked worktree");
    }
    let mut clone = Map::new();
    clone.insert("path".into(), Value::String(path_text(&top)));
    clone.insert("common_dir".into(), Value::String(path_text(&common)));
    clone.insert("repo_id".into(), Value::String(repo_id(&path_text(&common))?));
    Ok(clone)
}

fn remote_name(value: Option<&Value>) -> Result<String> {
    let name = text(value, "Remote", 200)?;
    let mut chars = name.chars();
    let first_ok = chars.next().is_some_and(|c| c.is_ascii_alphanumeric());
    let rest_ok = chars.all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '/' | '-'));
    if !first_ok || !rest_ok || name.contains("..") || name.ends_with('/') {
        return fail("Remote must be a valid git remote name");
    }
    Ok(name)
}

fn git_ref(value: Option<&Value>) -> Result<String> {
    let r = text(value, "Base ref", 1024)?;
    let bad = r.starts_with(['-', '/', '.'])
        || r.ends_with(['/', '.'])
        || r.contains("..")
        || r.contains("@{")
        || r.contains("//")
        || r.chars().any(|c| c.is_whitespace() || "~^:?*[\\".contains(c))
        || r.split('/').any(|p| p.starts_with('.') || p.ends_with(".lock"));
    if bad {
        return fail("Base ref must be a valid git ref");
    }
    Ok(r)
}

fn is_link(path: &Path) -> bool {
    std::fs::symlink_metadata(path).map(|m| m.file_type().is_symlink()).unwrap_or(false)
}

fn ancestors_are_links(path: &Path) -> bool {
    path.ancestors().any(is_link)
}

fn worktree_root(raw: &Value) -> Result<String> {
    let text = text(Some(raw), "Worktree root", 32767).map_err(|_| ProjectError("Worktree root must be an absolute local path".into()))?;
    reject_network(&text)?;
    let path = crate::env::expand_user(&text);
    reject_network(&path_text(&path))?;
    if !path.is_absolute() {
        return fail("Worktree root must be absolute");
    }
    if ancestors_are_links(&path) {
        return fail("Worktree root and its parents must not be links");
    }
    Ok(path_text(&local_path_text(&path_text(&path), true)?))
}

fn entry<'a>(row: &'a mut Map<String, Value>, key: &str, default: Value) -> &'a mut Value {
    row.entry(key.to_string()).or_insert(default)
}

fn int_value(value: &Value) -> Option<i64> {
    match value {
        Value::Number(n) if !n.is_f64() => n.as_i64(),
        _ => None,
    }
}

/// 설정 칸의 검증과 기본값 — 파이썬 `_settings` 와 같은 차례로 `setdefault` 해 칸 순서가 같다.
fn settings(row: &mut Map<String, Value>) -> Result<()> {
    let name = text(row.get("name"), "Project name", 200)?;
    row.insert("name".into(), Value::String(name));
    let remote = remote_name(Some(row.get("remote").unwrap_or(&Value::String("origin".into()))))?;
    row.insert("remote".into(), Value::String(remote));
    let base = entry(row, "default_branch", Value::Null).clone();
    if !base.is_null() {
        let checked = git_ref(Some(&base))?;
        row.insert("default_branch".into(), Value::String(checked));
    }
    for (key, choices, default) in [
        ("fetch", &["before_create", "never"][..], "before_create"),
        ("setup_on", &["writable", "always", "never"][..], "writable"),
        ("pull_requests", &["all", "linked"][..], "all"),
    ] {
        let value = entry(row, key, Value::String(default.into()));
        if !value.as_str().is_some_and(|v| choices.contains(&v)) {
            let mut sorted = choices.to_vec();
            sorted.sort_unstable();
            return fail(format!("{key} must be one of: {}", sorted.join(", ")));
        }
    }
    for key in ["hidden", "github_status"] {
        if !entry(row, key, Value::Bool(false)).is_boolean() {
            return fail(format!("{key} must be a boolean"));
        }
    }
    let setup = entry(row, "setup", json!([]));
    let Some(commands) = setup.as_array_mut().filter(|list| list.len() <= 5) else {
        return fail("setup must be a list of at most five commands");
    };
    for command in commands.iter_mut() {
        let Some(command) = command.as_object_mut().filter(|c| c.keys().all(|k| k == "argv" || k == "timeout_s")) else {
            return fail("Each setup command must contain argv and an optional timeout_s");
        };
        let Some(argv) = command.get("argv").and_then(Value::as_array).filter(|a| !a.is_empty()) else {
            return fail("Setup argv must be a nonempty list of strings");
        };
        if argv.iter().any(|a| !a.as_str().is_some_and(|s| !s.is_empty() && !s.contains('\0'))) {
            return fail("Setup argv must contain nonempty strings without NUL characters");
        }
        let timeout = entry(command, "timeout_s", json!(600));
        if !int_value(timeout).is_some_and(|t| (1..=1800).contains(&t)) {
            return fail("Setup timeout_s must be an integer from 1 to 1800");
        }
    }
    let limits = entry(row, "limits", json!({}));
    let Some(limits) = limits.as_object_mut() else {
        return fail("limits must be an object");
    };
    for (key, default) in [("max_worktrees", 20), ("min_free_gb", 10)] {
        let value = entry(limits, key, json!(default));
        let number = match value {
            Value::Number(n) => n.as_f64(),
            _ => None,
        };
        if !number.is_some_and(|n| n.is_finite() && n >= 0.0) {
            return fail(format!("limits.{key} must be a nonnegative number"));
        }
        if key == "max_worktrees" && !int_value(value).is_some_and(|n| n >= 1) {
            return fail("limits.max_worktrees must be a positive integer");
        }
    }
    let autonomy = entry(row, "autonomy", json!({}));
    let Some(autonomy) = autonomy.as_object_mut() else {
        return fail("autonomy must be an object");
    };
    if !entry(autonomy, "stage", json!("N1")).as_str().is_some_and(|s| ["N0", "N1", "N2", "N3", "N4"].contains(&s)) {
        return fail("autonomy.stage must be N0, N1, N2, N3 or N4");
    }
    if !entry(autonomy, "paused", Value::Bool(false)).is_boolean() {
        return fail("autonomy.paused must be a boolean");
    }
    let include = entry(row, "worktree_include", json!({}));
    let Some(include) = include.as_object_mut() else {
        return fail("worktree_include must be an object");
    };
    if !entry(include, "enabled", Value::Bool(false)).is_boolean() {
        return fail("worktree_include.enabled must be a boolean");
    }
    let patterns = entry(include, "patterns", json!([]));
    let patterns_ok =
        patterns.as_array().is_some_and(|list| list.iter().all(|p| p.as_str().is_some_and(|s| !s.is_empty() && !s.contains('\0'))));
    if !patterns_ok {
        return fail("worktree_include.patterns must be a list of nonempty strings");
    }
    let root = entry(row, "worktree_root", Value::Null).clone();
    if !root.is_null() {
        let checked = worktree_root(&root)?;
        row.insert("worktree_root".into(), Value::String(checked));
    }
    let brief = entry(row, "brief", Value::String(String::new())).clone();
    let brief_ok = brief
        .as_str()
        .is_some_and(|b| b.chars().count() <= BRIEF_MAX && !b.chars().any(|c| (control(c) && c != '\n' && c != '\t') || c as u32 == 127));
    if !brief_ok {
        return fail(format!("brief must be text of at most {BRIEF_MAX} characters"));
    }
    row.insert("brief".into(), Value::String(brief.as_str().unwrap_or_default().trim().to_string()));
    Ok(())
}

pub fn registry_path(root: &Path) -> PathBuf {
    root.join("config").join("projects.json")
}

fn is_hex16(value: &str) -> bool {
    value.len() == 16 && value.chars().all(|c| c.is_ascii_digit() || ('a'..='f').contains(&c))
}

/// 등록부를 읽고 검증한다 — 없으면 빈 등록부. 꼴이 틀리면 고치기 전에 바꾸지 않는다.
pub fn read(path: &Path) -> Result<Value> {
    let bytes = match std::fs::read(path) {
        Ok(bytes) => bytes,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(json!({"schema": 1, "projects": []})),
        Err(_) => return fail("Project registry is unreadable; repair config/projects.json before changing it"),
    };
    let mut doc: Value = String::from_utf8(bytes)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .ok_or_else(|| ProjectError("Project registry is unreadable; repair config/projects.json before changing it".into()))?;
    let schema_ok = doc.get("schema").and_then(int_value) == Some(1) && doc.get("projects").is_some_and(Value::is_array);
    if !doc.is_object() || !schema_ok {
        return fail("Project registry must use schema 1 with a projects list");
    }
    let mut keys: Vec<String> = Vec::new();
    for row in doc["projects"].as_array_mut().expect("checked above") {
        let Some(row) = row.as_object_mut() else {
            return fail("Project registry contains an invalid project");
        };
        let key = text(row.get("project_key"), "Project key", 32767)?;
        if keys.contains(&key) || normalize_remote(&key)? != key {
            return fail("Project registry contains a duplicate or noncanonical project key");
        }
        keys.push(key);
        settings(row)?;
        let Some(clones) = row.get_mut("clones").and_then(Value::as_array_mut).filter(|c| !c.is_empty()) else {
            return fail("Each project must contain at least one clone");
        };
        let mut ids: Vec<String> = Vec::new();
        for clone in clones.iter_mut() {
            let Some(clone) = clone.as_object_mut() else {
                return fail("Project registry contains an invalid clone");
            };
            let path = local_path(clone.get("path"), true)?;
            clone.insert("path".into(), Value::String(path_text(&path)));
            let common = match clone.get("common_dir") {
                None | Some(Value::Null) => None,
                Some(value) => Some(path_text(&local_path(Some(value), true)?)),
            };
            if let Some(common) = &common {
                clone.insert("common_dir".into(), Value::String(common.clone()));
            }
            if !clone.contains_key("repo_id") {
                let source = common.clone().unwrap_or_else(|| path_text(&path.join(".git")));
                clone.insert("repo_id".into(), Value::String(repo_id(&source)?));
            }
            let rid = clone.get("repo_id").and_then(Value::as_str).map(str::to_string).filter(|r| is_hex16(r));
            let Some(rid) = rid.filter(|r| !ids.contains(r)) else {
                return fail("Project registry contains an invalid or duplicate clone id");
            };
            if let Some(common) = &common
                && rid != repo_id(common)?
            {
                return fail("Project registry contains an inconsistent clone id");
            }
            ids.push(rid);
        }
    }
    Ok(doc)
}

fn view(row: &Value) -> Result<Value> {
    let mut out = row.clone();
    let key = row.get("project_key").and_then(Value::as_str).unwrap_or_default().to_string();
    out.as_object_mut().expect("a project row is an object").insert("project_id".into(), Value::String(project_id(&key)?));
    Ok(out)
}

/// 조각 병합 — 생략한 중첩 칸을 기본값으로 되돌리지 않는다.
fn merge(target: &mut Map<String, Value>, changes: &Map<String, Value>) {
    for (key, value) in changes {
        match (target.get_mut(key), value) {
            (Some(Value::Object(inner)), Value::Object(change)) => merge(inner, change),
            _ => {
                target.insert(key.clone(), value.clone());
            }
        }
    }
}

fn find<'a>(doc: &'a Value, reference: &str) -> Result<&'a Value> {
    let reference = text(Some(&Value::String(reference.to_string())), "Project reference", 200)?;
    let projects = doc["projects"].as_array().expect("validated registry");
    let key_of = |p: &Value| p.get("project_key").and_then(Value::as_str).unwrap_or_default().to_string();
    let by_id: Vec<&Value> = projects.iter().filter(|p| project_id(&key_of(p)).is_ok_and(|id| id == reference)).collect();
    let matches = if by_id.is_empty() {
        projects.iter().filter(|p| p.get("name").and_then(Value::as_str) == Some(reference.as_str())).collect()
    } else {
        by_id
    };
    match matches.as_slice() {
        [] => fail("Project not found; use nabla projects list"),
        [one] => Ok(one),
        _ => fail("Project name is ambiguous; use its project_id"),
    }
}

pub fn list_projects(root: &Path, include_hidden: bool) -> Result<Vec<Value>> {
    let doc = read(&registry_path(root))?;
    doc["projects"]
        .as_array()
        .expect("validated registry")
        .iter()
        .filter(|p| include_hidden || p.get("hidden") != Some(&Value::Bool(true)))
        .map(view)
        .collect()
}

pub fn get_project(root: &Path, reference: &str) -> Result<Value> {
    let doc = read(&registry_path(root))?;
    view(find(&doc, reference)?)
}

/// worktree 뿌리는 파일 시스템 뿌리 · 집 폴더 · Nabla 데이터 · 등록된 클론 안이 아니어야 한다.
fn check_root(row: &Value, doc: &Value, nabla_root: &Path) -> Result<()> {
    let Some(root) = row.get("worktree_root").and_then(Value::as_str) else {
        return Ok(());
    };
    let root = PathBuf::from(root);
    let home_key = crate::env::home_dir().map(|h| path_key(&path_text(&h))).transpose()?;
    if same_place(&root, &anchor(&root)) || home_key.is_some_and(|h| h == path_key(&path_text(&root)).unwrap_or_default()) {
        return fail("Worktree root cannot be a filesystem root or home folder");
    }
    if ancestors_are_links(&root) {
        return fail("Worktree root and its parents must not be links");
    }
    let clones = |p: &Value| p.get("clones").and_then(Value::as_array).cloned().unwrap_or_default();
    let mut forbidden = vec![path_text(nabla_root)];
    for project in doc["projects"].as_array().into_iter().flatten() {
        forbidden.extend(clones(project).iter().filter_map(|c| c.get("path").and_then(Value::as_str).map(str::to_string)));
    }
    forbidden.extend(clones(row).iter().filter_map(|c| c.get("path").and_then(Value::as_str).map(str::to_string)));
    let candidate = resolve(&root).ok();
    for raw in forbidden {
        let parent = local_path_text(&raw, false)?;
        if candidate.as_ref().is_some_and(|c| inside(&parent, c)) {
            return fail("Worktree root must be outside Nabla data and registered clones");
        }
    }
    Ok(())
}

/// `candidate` 가 `base` 안(또는 그 자체)인가 — 둘 다 해석한 경로로 잰다.
fn inside(base: &Path, candidate: &Path) -> bool {
    let base = normcase(&path_text(base));
    let candidate = normcase(&path_text(candidate));
    let sep = if cfg!(windows) { '\\' } else { '/' };
    candidate == base || candidate.starts_with(&format!("{}{sep}", base.trim_end_matches(sep)))
}

pub struct AddOptions {
    pub name: Option<String>,
    pub default_branch: Option<String>,
    pub worktree_root: Option<String>,
    pub setup: Option<Value>,
}

/// 메인 체크아웃을 더한다 — 같은 원격은 한 프로젝트로 모으고 기존 설정은 보존한다.
pub fn add_project(nabla_root: &Path, path: &str, options: AddOptions) -> Result<Value> {
    let remote = remote_name(Some(&Value::String("origin".into())))?;
    let clone = inspect_clone(path)?;
    let top = PathBuf::from(clone["path"].as_str().unwrap_or_default());
    let remotes = git(&top, &["remote"])?;
    if !remotes.ok {
        return fail("Could not read repository remotes");
    }
    let key = if remotes.stdout.split_whitespace().next().is_some() {
        let url = git(&top, &["config", "--get", &format!("remote.{remote}.url")])?;
        let raw_url = url.stdout.trim().to_string();
        if !url.ok || raw_url.is_empty() {
            return fail("Selected remote is not configured; choose an existing remote");
        }
        // git 은 URL/SCP 가 아닌 원격 문자열을 체크아웃 상대 경로로 해석한다
        let is_scp = {
            let after_user = match raw_url.split_once('@') {
                Some((user, rest)) if !user.is_empty() && !user.contains(['/', ':', '\\']) => rest,
                _ => raw_url.as_str(),
            };
            after_user.split_once(':').is_some_and(|(host, _)| !host.is_empty() && !host.contains(['/', '\\']))
        };
        let raw_url = if !raw_url.contains("://") && !is_scp && !Path::new(&raw_url).is_absolute() {
            path_text(&top.join(&raw_url))
        } else {
            raw_url
        };
        normalize_remote(&raw_url)?
    } else {
        path_key(&path_text(&top))?
    };
    let mut patch = Map::new();
    if let Some(name) = &options.name {
        patch.insert("name".into(), Value::String(name.clone()));
    }
    if let Some(branch) = &options.default_branch {
        patch.insert("default_branch".into(), Value::String(branch.clone()));
    }
    if let Some(root) = &options.worktree_root {
        patch.insert("worktree_root".into(), Value::String(root.clone()));
    }
    if let Some(setup) = &options.setup {
        patch.insert("setup".into(), setup.clone());
    }
    let registry = registry_path(nabla_root);
    let _guard = fsx::lock(&registry.with_extension("lock"), None)
        .map_err(|_| ProjectError("Could not lock the project registry; another Nabla process is changing it".into()))?;
    let mut doc = read(&registry)?;
    let clone_id = clone["repo_id"].as_str().unwrap_or_default().to_string();
    let same_clone = |p: &Value| {
        p.get("clones")
            .and_then(Value::as_array)
            .is_some_and(|cs| cs.iter().any(|c| c.get("repo_id").and_then(Value::as_str) == Some(&clone_id)))
    };
    let projects = doc["projects"].as_array_mut().expect("validated registry");
    if projects.iter().any(|p| p.get("project_key").and_then(Value::as_str) != Some(&key) && same_clone(p)) {
        return fail("This clone is already registered with a different project key");
    }
    let index = match projects.iter().position(|p| p.get("project_key").and_then(Value::as_str) == Some(&key)) {
        None => {
            let default_name = top.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
            let mut row = Map::new();
            row.insert("project_key".into(), Value::String(key.clone()));
            row.insert("name".into(), Value::String(options.name.clone().filter(|n| !n.is_empty()).unwrap_or(default_name)));
            row.insert("remote".into(), Value::String(remote));
            row.insert("clones".into(), Value::Array(vec![Value::Object(clone.clone())]));
            merge(&mut row, &patch);
            settings(&mut row)?;
            projects.push(Value::Object(row));
            projects.len() - 1
        }
        Some(index) => {
            let row = projects[index].as_object_mut().expect("validated registry");
            merge(row, &patch);
            settings(row)?;
            let known =
                row.get("clones").and_then(Value::as_array).is_some_and(|cs| cs.iter().any(|c| c.get("repo_id") == clone.get("repo_id")));
            if !known && let Some(Value::Array(clones)) = row.get_mut("clones") {
                clones.push(Value::Object(clone.clone()));
            }
            index
        }
    };
    for project in doc["projects"].as_array().expect("validated registry") {
        check_root(project, &doc, nabla_root)?;
    }
    let text = format!("{}\n", fsx::pretty_json(&doc, 2));
    fsx::write_atomic(&registry, text.as_bytes(), false).map_err(|_| ProjectError("Could not write config/projects.json".into()))?;
    view(&doc["projects"][index])
}

/// `--setup-json` 파일 — 사람이 지정한 준비 명령 목록만 읽는다. 자격 파일과 그쪽을 가리키는 링크는 열지 않고, 내용은 오류에 싣지 않는다.
pub fn read_setup_file(raw: &str) -> std::result::Result<Value, String> {
    let network = |text: &str| matches!(text.trim().chars().take(2).collect::<String>().as_str(), "\\\\" | "//" | "\\/" | "/\\");
    if network(raw) {
        return Err("the setup file must be a local JSON file".into());
    }
    let check = |candidate: &Path| -> std::result::Result<(), String> {
        if network(&path_text(candidate)) {
            return Err("the setup file must be a local JSON file".into());
        }
        let parts: Vec<String> = candidate.components().map(|c| c.as_os_str().to_string_lossy().to_lowercase()).collect();
        let prefixes = [".env", ".claude", ".codex", ".ssh", ".aws", ".azure", ".gemini", ".grok"];
        let mut sensitive = parts.iter().any(|p| prefixes.iter().any(|pre| p.starts_with(pre)));
        sensitive |= parts.windows(2).any(|w| w[0] == ".config" && w[1] == "gcloud");
        let stem = candidate.file_stem().map(|s| s.to_string_lossy().to_lowercase()).unwrap_or_default();
        sensitive |= ["auth", "credential", "token", "secret"].iter().any(|pre| stem.starts_with(pre));
        let json = candidate.extension().is_some_and(|e| e.to_string_lossy().eq_ignore_ascii_case("json"));
        if sensitive || !json {
            return Err("the setup file must be a JSON file outside credential locations".into());
        }
        Ok(())
    };
    let source = crate::env::expand_user(raw);
    check(&source)?;
    let resolved = resolve(&source).map_err(|_| "the setup file could not be read".to_string())?;
    check(&resolved)?;
    let bytes = std::fs::read(&resolved).map_err(|_| "the setup file could not be read".to_string())?;
    let bytes = bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes);
    let data: Value = std::str::from_utf8(bytes)
        .ok()
        .and_then(|text| serde_json::from_str(text).ok())
        .ok_or_else(|| "the setup file is not valid UTF-8 JSON".to_string())?;
    if !data.is_array() {
        return Err("the setup file must hold a list of setup steps".into());
    }
    Ok(data)
}

/// 목록 · 보기의 줄 — `<project_id>  <이름>[ (hidden)]\n  <project_key>[\n  <클론 경로>…]`.
pub fn project_line(doc: &Value) -> String {
    let hidden = if doc.get("hidden") == Some(&Value::Bool(true)) { " (hidden)" } else { "" };
    let paths: Vec<String> = doc
        .get("clones")
        .and_then(Value::as_array)
        .map(|cs| cs.iter().map(|c| crate::pystr::py_str(c.get("path").unwrap_or(&Value::Null))).collect())
        .unwrap_or_default();
    let mut line = format!(
        "{}  {}{hidden}\n  {}",
        crate::pystr::py_str(&doc["project_id"]),
        crate::pystr::py_str(&doc["name"]),
        crate::pystr::py_str(&doc["project_key"])
    );
    if !paths.is_empty() {
        line.push_str(&format!("\n  {}", paths.join("\n  ")));
    }
    line
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn remotes_normalize_like_python() {
        assert_eq!(normalize_remote("https://github.com/Owner/Repo.git").unwrap(), "github.com/owner/repo");
        assert_eq!(normalize_remote("git@github.com:Owner/Repo.git").unwrap(), "github.com/owner/repo");
        assert_eq!(normalize_remote("ssh://git@example.com:2222/team/app.git").unwrap(), "example.com:2222/team/app");
        assert_eq!(normalize_remote("ssh://git@example.com:22/team/app").unwrap(), "example.com/team/app");
        assert_eq!(
            normalize_remote("https://user:pw@GitLab.example.com/Group/Sub/App.git?x=1#y").unwrap(),
            "gitlab.example.com/Group/Sub/App"
        );
        assert_eq!(normalize_remote("example.com:8080/a/b").unwrap(), "example.com:8080/a/b");
        assert_eq!(normalize_remote("example.com/a/b").unwrap(), "example.com/a/b");
        assert_eq!(normalize_remote("ftp://x/y").unwrap_err().0, "Unsupported remote URL scheme");
        assert_eq!(normalize_remote("https://github.com/only").unwrap_err().0, "GitHub remotes must name an owner and repository");
        assert_eq!(normalize_remote("https://example.com:99999/a").unwrap_err().0, "Remote URL is invalid");
        assert_eq!(normalize_remote("https:///a").unwrap_err().0, "Remote URL must contain a host and repository path");
        assert_eq!(normalize_remote("https://example.com/a/../b").unwrap_err().0, "Remote URL must contain a repository path");
        assert_eq!(normalize_remote("file://server/share/x").unwrap_err().0, "Network file remotes are not supported");
    }

    #[test]
    fn ids_are_sha256_prefixes() {
        // sha256("github.com/owner/repo") 의 앞 16자
        assert_eq!(project_id("github.com/owner/repo").unwrap(), sha16("github.com/owner/repo"));
        assert_eq!(sha16("abc"), "ba7816bf8f01cfea");
    }

    #[test]
    fn refs_and_remote_names_are_validated() {
        let ok = |s: &str| git_ref(Some(&Value::String(s.into()))).is_ok();
        assert!(ok("main") && ok("release/v1.2") && ok("feat/x-y"));
        assert!(!ok("-x") && !ok("a..b") && !ok("a b") && !ok("x.lock") && !ok("a/.b") && !ok("x@{1}") && !ok("a:b"));
        let remote = |s: &str| remote_name(Some(&Value::String(s.into()))).is_ok();
        assert!(remote("origin") && remote("up/stream"));
        assert!(!remote("-bad") && !remote("a..b") && !remote("x/"));
    }

    #[test]
    fn settings_fill_defaults_in_python_order() {
        let mut row = Map::new();
        row.insert("project_key".into(), json!("k"));
        row.insert("name".into(), json!(" Demo "));
        row.insert("remote".into(), json!("origin"));
        row.insert("clones".into(), json!([]));
        settings(&mut row).unwrap();
        let keys: Vec<&str> = row.keys().map(String::as_str).collect();
        assert_eq!(
            keys,
            vec![
                "project_key",
                "name",
                "remote",
                "clones",
                "default_branch",
                "fetch",
                "setup_on",
                "pull_requests",
                "hidden",
                "github_status",
                "setup",
                "limits",
                "autonomy",
                "worktree_include",
                "worktree_root",
                "brief"
            ]
        );
        assert_eq!(row["name"], "Demo");
        assert_eq!(row["limits"], json!({"max_worktrees": 20, "min_free_gb": 10}));
        assert_eq!(row["autonomy"], json!({"stage": "N1", "paused": false}));
        assert_eq!(row["worktree_include"], json!({"enabled": false, "patterns": []}));
    }

    #[test]
    fn settings_reject_bad_values_with_python_messages() {
        let base = || {
            let mut row = Map::new();
            row.insert("name".into(), json!("x"));
            row
        };
        let mut row = base();
        row.insert("fetch".into(), json!("sometimes"));
        assert_eq!(settings(&mut row).unwrap_err().0, "fetch must be one of: before_create, never");
        let mut row = base();
        row.insert("setup".into(), json!([{"argv": ["npm", "ci"], "timeout_s": 0}]));
        assert_eq!(settings(&mut row).unwrap_err().0, "Setup timeout_s must be an integer from 1 to 1800");
        let mut row = base();
        row.insert("limits".into(), json!({"max_worktrees": 1.5}));
        assert_eq!(settings(&mut row).unwrap_err().0, "limits.max_worktrees must be a positive integer");
        let mut row = base();
        row.insert("hidden".into(), json!(1));
        assert_eq!(settings(&mut row).unwrap_err().0, "hidden must be a boolean");
    }

    #[test]
    fn resolve_keeps_missing_tails() {
        let base = std::env::temp_dir();
        let resolved = resolve(&base.join("nabla-cli-missing").join("x").join("..").join("y")).unwrap();
        assert!(resolved.ends_with(Path::new("nabla-cli-missing").join("y")), "{}", resolved.display());
        assert!(!path_text(&resolved).starts_with("\\\\?\\"));
    }

    #[test]
    fn setup_files_refuse_credential_places() {
        let err = |p: &str| read_setup_file(p).unwrap_err();
        assert_eq!(err("//server/share/setup.json"), "the setup file must be a local JSON file");
        assert_eq!(err("C:/Users/x/.ssh/setup.json"), "the setup file must be a JSON file outside credential locations");
        assert_eq!(err("tokens.json"), "the setup file must be a JSON file outside credential locations");
        assert_eq!(err("setup.yaml"), "the setup file must be a JSON file outside credential locations");
    }

    #[test]
    fn project_line_matches_python() {
        let doc =
            json!({"project_id": "abcd", "name": "Demo", "hidden": true, "project_key": "github.com/o/r", "clones": [{"path": "/src/r"}]});
        assert_eq!(project_line(&doc), "abcd  Demo (hidden)\n  github.com/o/r\n  /src/r");
    }
}
