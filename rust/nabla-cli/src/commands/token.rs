//! `nabla token [--url | --path] [--web URL] [--rotate]` — 로컬 API 토큰(`<NABLA_ROOT>/config/api-token`, 없으면 `NABLA_API_TOKEN`).
//!
//! 토큰 값은 stdout 한 줄에만 나간다 — stderr · 오류 문장 · 기록에는 싣지 않는다. 이 판은 토큰을 **새로 만들지 않는다**: 첫 토큰과
//! 주인만 여는 `config/` 폴더(Windows 는 보호된 DACL)는 서버가 처음 뜰 때 만든다(`api_auth.ensure_token` · `private_paths`). 회전은
//! 그 폴더 안에서만 하므로 새 파일이 그 폴더의 좁은 권한을 상속한다. 서버와 같은 잠금(`config/auth.lock`)으로 로그인 · 회전과 겹치지 않고,
//! 회전하면 브라우저 세션을 모두 끊고(`sessions.json` = `{}`) 감사 기록 한 줄(`token_rotated`)을 남긴다 — 파이썬 판과 같은 세 걸음이다.

use std::path::Path;

use serde_json::{Value, json};

use super::{Ctx, err_line, out};
use crate::cli::TokenArgs;
use crate::env::{self, Secret, TOKEN_ENV};
use crate::exit::Exit;
use crate::{clock, fsx, private};

const ROTATE_ENV: &str = "Cannot rotate an environment token — change NABLA_API_TOKEN instead";

pub fn token(args: TokenArgs, ctx: &Ctx) -> Exit {
    if args.path {
        if args.rotate {
            err_line("Use --rotate without --path");
            return Exit::Usage;
        }
        let Ok(root) = ctx.require_root() else { return Exit::Usage };
        out(&env::token_path(root).display().to_string());
        return Exit::Ok;
    }
    let token = if args.rotate { rotate(ctx.root.as_deref()) } else { env::read_token(ctx.root.as_deref()).map(|(t, _)| t) };
    let token = match token {
        Ok(token) => token,
        Err(why) => {
            err_line(&why);
            return Exit::Usage;
        }
    };
    if args.url {
        let web = args.web.map(|w| w.trim_end_matches('/').to_string()).unwrap_or_else(env::web_url);
        out(&format!("{web}/#nabla-token={}", env::quote(token.expose())));
    } else {
        out(token.expose());
    }
    Exit::Ok
}

fn is_link(path: &Path) -> bool {
    std::fs::symlink_metadata(path).map(|m| m.file_type().is_symlink()).unwrap_or(false)
}

/// `secrets.token_urlsafe(32)` 와 같은 꼴 — 32 바이트 난수의 base64url(채움 없음, 43자).
fn new_token() -> Result<String, String> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|_| "Could not read random bytes from the operating system".to_string())?;
    Ok(base64url(&bytes))
}

fn base64url(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = (u32::from(chunk[0]) << 16) | (u32::from(*chunk.get(1).unwrap_or(&0)) << 8) | u32::from(*chunk.get(2).unwrap_or(&0));
        let digits = chunk.len() + 1;
        for i in 0..digits {
            out.push(ALPHABET[((n >> (18 - 6 * i)) & 63) as usize] as char);
        }
    }
    out
}

fn rotate(root: Option<&Path>) -> Result<Secret, String> {
    if std::env::var(TOKEN_ENV).is_ok_and(|v| !v.is_empty()) {
        return Err(ROTATE_ENV.to_string());
    }
    let root = root.ok_or_else(env::root_missing)?;
    let path = env::token_path(root);
    let config = path.parent().expect("the token path has a parent");
    if is_link(config) || is_link(&path) {
        return Err("Private storage cannot be a link or junction".to_string());
    }
    if !path.is_file() {
        return Err(env::NO_TOKEN.to_string());
    }
    // 쓰기 전에 폴더를 이 계정 전용으로 좁힌다(파이썬 `ensure_token` 의 `private_directory`) — 새 토큰 · 세션 파일이 그 보호를 물려받는다
    private::private_directory(config).map_err(|err| format!("{err} ({})", config.display()))?;
    let stored = |what: &'static str| move |_: std::io::Error| format!("Could not {what} in {}", config.display());
    let _guard = fsx::lock(&config.join("auth.lock"), None).map_err(stored("lock the token store"))?;
    let token = new_token()?;
    // 세션을 먼저 끊는다 — 그 뒤 토큰 쓰기가 실패해도 옛 브라우저 세션이 새 토큰 곁에 살아남지 않는다(옛 토큰은 그대로 쓸 수 있다)
    fsx::write_atomic(&config.join("sessions.json"), b"{}\n", true).map_err(stored("sign out browser sessions"))?;
    fsx::write_atomic(&path, format!("{token}\n").as_bytes(), true).map_err(|_| {
        format!("Could not write the new token in {} — browser sessions were signed out; the old token still works", config.display())
    })?;
    record_rotation(root);
    env::valid_token(token)
}

/// 감사 기록 한 줄 — 파이썬 `audit.record("token_rotated", …)` 와 같은 칸. 못 적어도 회전은 그대로다(감사는 본 동작을 깨지 않는다).
fn record_rotation(root: &Path) {
    let stamp = clock::now();
    let line = fsx::py_json_line(&json!({
        "ts": stamp.iso_ms,
        "kind": "token_rotated",
        "actor": {"type": "system", "id": "cli"},
        "summary": "API token rotated; browser sessions revoked",
        "policy_mode": approval_mode(root),
    }));
    if fsx::append_line(&root.join("audit").join(format!("{}.jsonl", stamp.date)), &line).is_err() {
        err_line("⚠ Could not record the token rotation in the audit log");
    }
}

/// 승인 정책의 모드(`config/approval.json`) — 파일이 없거나 꼴이 틀리면 `none`(파이썬 `approval_policy.load` 와 같은 판정).
pub fn approval_mode(root: &Path) -> &'static str {
    let Ok(bytes) = std::fs::read(root.join("config").join("approval.json")) else { return "none" };
    let Ok(doc) = serde_json::from_slice::<Value>(&bytes) else { return "none" };
    if !valid_policy(&doc) {
        return "none";
    }
    match doc.get("mode").and_then(Value::as_str) {
        Some("all") => "all",
        Some("auto") => "auto",
        _ => "none",
    }
}

fn valid_policy(doc: &Value) -> bool {
    const FIELDS: &[&str] = &["mode", "categories", "rules", "timeout_sec", "updated_at", "updated_by", "warning"];
    const CATEGORIES: &[&str] = &["delete", "external_send", "payment", "credential_use"];
    const RULE_FIELDS: &[&str] = &["id", "label", "enabled", "tools", "commands", "paths"];
    let Some(map) = doc.as_object() else { return false };
    if map.keys().any(|k| !FIELDS.contains(&k.as_str())) {
        return false;
    }
    if !matches!(map.get("mode").and_then(Value::as_str), Some("all" | "auto" | "none")) {
        return false;
    }
    let Some(cats) = map.get("categories").and_then(Value::as_object) else { return false };
    if cats.len() != CATEGORIES.len() || !CATEGORIES.iter().all(|c| cats.get(*c).is_some_and(Value::is_boolean)) {
        return false;
    }
    if !map.get("timeout_sec").and_then(Value::as_i64).is_some_and(|t| (1..=86_400).contains(&t)) {
        return false;
    }
    let Some(rules) = map.get("rules").and_then(Value::as_array) else { return false };
    if rules.len() > 100 {
        return false;
    }
    let mut ids: Vec<&str> = Vec::new();
    for rule in rules {
        let Some(rule) = rule.as_object() else { return false };
        if rule.len() != RULE_FIELDS.len() || !RULE_FIELDS.iter().all(|f| rule.contains_key(*f)) {
            return false;
        }
        let Some(id) = rule.get("id").and_then(Value::as_str) else { return false };
        let id_ok = (1..=80).contains(&id.chars().count()) && id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-');
        if !id_ok || ids.contains(&id) {
            return false;
        }
        ids.push(id);
        if !rule.get("label").and_then(Value::as_str).is_some_and(|l| l.chars().count() <= 200) || !rule["enabled"].is_boolean() {
            return false;
        }
        for field in ["tools", "commands", "paths"] {
            let Some(values) = rule.get(field).and_then(Value::as_array) else { return false };
            let ok =
                values.len() <= 100 && values.iter().all(|v| v.as_str().is_some_and(|s| !s.trim().is_empty() && s.chars().count() <= 1024));
            if !ok {
                return false;
            }
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64url_matches_known_vectors() {
        assert_eq!(base64url(b""), "");
        assert_eq!(base64url(b"f"), "Zg");
        assert_eq!(base64url(b"fo"), "Zm8");
        assert_eq!(base64url(b"foo"), "Zm9v");
        assert_eq!(base64url(&[0xfb, 0xff]), "-_8");
        assert_eq!(new_token().unwrap().len(), 43);
    }

    #[test]
    fn approval_mode_reads_only_valid_policies() {
        let root = std::env::temp_dir().join(format!("nabla-cli-policy-{}", std::process::id()));
        std::fs::create_dir_all(root.join("config")).unwrap();
        assert_eq!(approval_mode(&root), "none");
        let good = json!({"mode": "auto", "categories": {"delete": true, "external_send": true, "payment": false, "credential_use": true},
                          "rules": [{"id": "r-1", "label": "x", "enabled": true, "tools": ["rm"], "commands": [], "paths": []}], "timeout_sec": 900});
        std::fs::write(root.join("config").join("approval.json"), good.to_string()).unwrap();
        assert_eq!(approval_mode(&root), "auto");
        let mut bad = good.clone();
        bad["timeout_sec"] = json!(true);
        std::fs::write(root.join("config").join("approval.json"), bad.to_string()).unwrap();
        assert_eq!(approval_mode(&root), "none");
        std::fs::remove_dir_all(&root).unwrap();
    }
}
