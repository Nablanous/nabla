//! 이 프로그램이 띄우는 자식(git · 브라우저 열기)에게 넘기지 않는 환경 — 파이썬 `cli_common.clean_env` 의 비밀 규칙과 같은 갈래다.
//!
//! 키 · 토큰 · 비밀 · 암호 꼴의 이름(`*_KEY` · `*_TOKEN` · `*_SECRET` · `*_PASSWORD`), 기능이 소유한 비밀의 접두(`backend/env.py` 의
//! `OWNED_PREFIXES` — 알림의 `NOTIFY_*`(D182), 개인 에이전트 깨우기의 서명 비밀 `WAKE_<ID>_SECRET` · 회전 중의 `WAKE_<ID>_PREVIOUS`(D499)), 데이터베이스 주소,
//! 이 프로그램을 띄운 Claude Code 세션 · Orca 창의 표지와 자격(`_PARENT_SESSION_ENV` · `_PARENT_PANE_ENV`), git 의 실행 중 설정
//! (`http.extraHeader` 같은 인증 머리를 싣는다)을 벗긴다. 이름은 대소문자 없이 잰다(Windows 의 환경 이름이 그렇다).
//! 파이썬 판이 따로 벗기는 `.env` 에서 올린 이름은 이 프로그램이 `.env` 를 읽지 않으므로 해당이 없다. 자식은 로컬 git 명령과 브라우저라
//! 모델 제어 변수는 다루지 않는다.

use std::process::Command;

const SECRET_SUFFIXES: &[&str] = &["_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_PASSWD", "_CREDENTIALS"];
const SECRET_PREFIXES: &[&str] = &["NOTIFY_", "WAKE_", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"];
const EXACT: &[&str] = &[
    "NABLA_DATABASE_URL",
    "NABLA_TEST_DATABASE_URL",
    "DATABASE_URL",
    "PGPASSWORD",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "CLAUDECODE",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_SANDBOXED",
    "CLAUDE_PID",
    "AI_AGENT",
    "ORCA_AGENT_HOOK_ENDPOINT",
    "ORCA_AGENT_HOOK_ENV",
    "ORCA_AGENT_HOOK_PORT",
    "ORCA_AGENT_HOOK_TRANSPORT",
    "ORCA_AGENT_HOOK_VERSION",
    "ORCA_PANE_KEY",
    "ORCA_TAB_ID",
    "ORCA_TERMINAL_HANDLE",
    "ORCA_WORKSPACE_ID",
    "ORCA_WORKTREE_ID",
];

/// 자식에게 넘기지 않는 이름인가.
pub fn private(name: &str) -> bool {
    let upper = name.to_ascii_uppercase();
    EXACT.contains(&upper.as_str())
        || SECRET_SUFFIXES.iter().any(|suffix| upper.ends_with(suffix))
        || SECRET_PREFIXES.iter().any(|prefix| upper.starts_with(prefix))
}

/// 그 명령의 환경에서 비밀 이름을 지운다 — 나머지(PATH · 집 폴더 · 화면 · 로캘)는 물려받는다.
pub fn scrub(command: &mut Command) {
    for (name, _) in std::env::vars_os() {
        if private(&name.to_string_lossy()) {
            command.env_remove(&name);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secrets_sessions_and_runtime_git_config_are_stripped() {
        for name in [
            "OPENAI_API_KEY",
            "nabla_api_token",
            "GITHUB_TOKEN",
            "GH_TOKEN",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN",
            "NOTIFY_OPS_URL",
            "NOTIFY_OPS_SECRET",
            "WAKE_HOME_SECRET",
            "WAKE_HOME_PREVIOUS",
            "wake_laptop_previous",
            "NABLA_DATABASE_URL",
            "PGPASSWORD",
            "CLAUDE_CODE_MESSAGING_TOKEN",
            "CLAUDE_CODE_SESSION_ID",
            "ORCA_AGENT_HOOK_TOKEN",
            "ORCA_TERMINAL_HANDLE",
            "GIT_CONFIG_KEY_0",
            "GIT_CONFIG_PARAMETERS",
            "ANTHROPIC_AUTH_TOKEN",
            "NABLA_SUPABASE_SERVICE_ROLE_KEY",
        ] {
            assert!(private(name), "{name}");
        }
        for name in ["PATH", "HOME", "USERPROFILE", "GIT_CONFIG_GLOBAL", "DISPLAY", "WAYLAND_DISPLAY", "SSH_AUTH_SOCK", "LANG", "TERM"] {
            assert!(!private(name), "{name}");
        }
    }

    #[test]
    fn scrubbed_commands_drop_private_names_only() {
        let mut command = Command::new("git");
        scrub(&mut command);
        let removed: Vec<String> =
            command.get_envs().filter(|(_, value)| value.is_none()).map(|(name, _)| name.to_string_lossy().into_owned()).collect();
        assert!(removed.iter().all(|name| private(name)), "{removed:?}");
        let present: Vec<String> =
            std::env::vars_os().map(|(name, _)| name.to_string_lossy().into_owned()).filter(|name| private(name)).collect();
        assert_eq!(removed.len(), present.len(), "every private name in this environment is removed");
    }
}
