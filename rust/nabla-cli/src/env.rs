//! 실행 환경 — 데이터 뿌리(`NABLA_ROOT`), 서버 주소(`NABLA_API_URL`), 웹 주소(`NABLA_WEB_URL`), API 토큰.
//!
//! 토큰 값은 이 모듈 밖으로 `Secret` 으로만 나가고 어떤 오류 문장에도 싣지 않는다(AGENTS.md 보안 HARD RULE).

use std::fmt;
use std::path::{Path, PathBuf};

pub const DEFAULT_API: &str = "http://127.0.0.1:8000";
pub const DEFAULT_WEB: &str = "http://localhost:5173";
pub const TOKEN_ENV: &str = "NABLA_API_TOKEN";
/// 파이썬 `api_auth.NO_TOKEN` 과 같은 글
pub const NO_TOKEN: &str = "No Nabla API token — start the Nabla server once (it writes config/api-token) or set NABLA_API_TOKEN";

fn env_text(name: &str) -> Option<String> {
    std::env::var(name).ok().filter(|v| !v.trim().is_empty())
}

pub fn api_url() -> String {
    env_text("NABLA_API_URL").unwrap_or_else(|| DEFAULT_API.to_string()).trim_end_matches('/').to_string()
}

pub fn web_url() -> String {
    env_text("NABLA_WEB_URL").unwrap_or_else(|| DEFAULT_WEB.to_string()).trim_end_matches('/').to_string()
}

/// 데이터 뿌리 — `NABLA_ROOT`, 없으면 지금 폴더에서 위로, 그다음 실행 파일 자리에서 위로 `registry/` 가 있는 첫 폴더.
/// 체크아웃 안에서 부르거나 `rust/nabla-cli/target/release/nabla` 를 그대로 부를 때 둘 다 레포 뿌리에 닿는다.
pub fn data_root() -> Option<PathBuf> {
    if let Some(root) = env_text("NABLA_ROOT") {
        return Some(PathBuf::from(root));
    }
    let from_cwd = std::env::current_dir().ok().and_then(|dir| root_above(&dir));
    from_cwd.or_else(|| std::env::current_exe().ok().and_then(|exe| exe.parent().and_then(root_above)))
}

fn root_above(start: &Path) -> Option<PathBuf> {
    start.ancestors().find(|dir| dir.join("registry").is_dir()).map(Path::to_path_buf)
}

/// 뿌리를 모를 때의 안내 — 파이썬 CLI 의 첫 줄과 같은 꼴.
pub fn root_missing() -> String {
    let probe = std::env::current_dir().unwrap_or_default().join("registry");
    format!("✗ registry not found: {}\n  If this is not the Nabla root, set NABLA_ROOT=<nabla path>.", probe.display())
}

pub fn token_path(root: &Path) -> PathBuf {
    root.join("config").join("api-token")
}

/// 토큰 — `Debug` 는 값을 가리고 `Display` 는 없다. 꺼내는 길은 `expose` 하나다.
#[derive(Clone)]
pub struct Secret(String);

impl Secret {
    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Secret(<redacted>)")
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TokenSource {
    Env,
    File,
}

/// 길이 · 꼴만 잰다(값은 싣지 않는다) — 파이썬 `api_auth._valid` 와 같은 하한 24자.
pub fn valid_token(raw: String) -> Result<Secret, String> {
    if raw.chars().count() < 24 {
        return Err("Nabla API token must contain at least 24 characters".to_string());
    }
    Ok(Secret(raw))
}

/// 환경 → 뿌리 파일. 클라이언트는 토큰을 만들지 않는다.
pub fn read_token(root: Option<&Path>) -> Result<(Secret, TokenSource), String> {
    if let Ok(raw) = std::env::var(TOKEN_ENV)
        && !raw.is_empty()
    {
        return valid_token(raw).map(|t| (t, TokenSource::Env));
    }
    let root = root.ok_or_else(|| NO_TOKEN.to_string())?;
    let text = std::fs::read(token_path(root)).map_err(|_| NO_TOKEN.to_string())?;
    let text = String::from_utf8(text).map_err(|_| NO_TOKEN.to_string())?;
    valid_token(text.trim().to_string()).map(|t| (t, TokenSource::File))
}

/// 터미널인가 — 입출력이 둘 다 터미널이고 TERM 이 dumb 가 아니다(파이썬 `tui.app.interactive`).
pub fn interactive() -> bool {
    use std::io::IsTerminal;
    std::io::stdin().is_terminal() && std::io::stdout().is_terminal() && std::env::var("TERM").ok().as_deref() != Some("dumb")
}

/// 로고를 움직이는가 — `--no-motion` 이나 `NABLA_NO_MOTION=1|true|yes` 면 멈춘다.
pub fn motion_enabled(flag_off: bool) -> bool {
    let env = std::env::var("NABLA_NO_MOTION").unwrap_or_default();
    !flag_off && !matches!(env.trim(), "1" | "true" | "yes")
}

/// 이 계정의 집 폴더 — Windows 는 `USERPROFILE`, 그 밖은 `HOME`(파이썬 `Path.home()` 과 같은 순서).
pub fn home_dir() -> Option<PathBuf> {
    let primary = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
    if let Some(home) = env_text(primary) {
        return Some(PathBuf::from(home));
    }
    if cfg!(windows)
        && let (Some(drive), Some(path)) = (env_text("HOMEDRIVE"), env_text("HOMEPATH"))
    {
        return Some(PathBuf::from(format!("{drive}{path}")));
    }
    None
}

/// `Path(raw).expanduser()` — 맨 앞의 `~` 하나(`~` · `~/…` · `~\…`)만 집 폴더로 바꾼다.
pub fn expand_user(raw: &str) -> PathBuf {
    let rest = raw.strip_prefix('~').filter(|r| r.is_empty() || r.starts_with('/') || r.starts_with('\\'));
    match (rest, home_dir()) {
        (Some(rest), Some(home)) => {
            let rest = rest.trim_start_matches(['/', '\\']);
            if rest.is_empty() { home } else { home.join(rest) }
        }
        _ => PathBuf::from(raw),
    }
}

/// 퍼센트 인코딩(`urllib.parse.quote(value, safe="")`) — 영숫자와 `_.-~` 만 그대로 둔다.
pub fn quote(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for byte in value.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'.' | b'-' | b'~') {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secret_debug_never_prints_the_value() {
        let secret = valid_token("x".repeat(30)).unwrap();
        assert_eq!(format!("{secret:?}"), "Secret(<redacted>)");
        assert!(valid_token("short".into()).unwrap_err().contains("24 characters"));
    }

    #[test]
    fn quote_matches_python_with_empty_safe() {
        assert_eq!(quote("a-b_c.d~e"), "a-b_c.d~e");
        assert_eq!(quote("a/b c=d+"), "a%2Fb%20c%3Dd%2B");
        assert_eq!(quote("가"), "%EA%B0%80");
    }
}
