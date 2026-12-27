"""실제 CLI 홈을 열지 않고 D695 고정 경로, 허용 목록과 읽기 경계를 잰다."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from backend import harness_settings, roster
from backend.accounts import store as accounts


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CONFIG_HOME", "PI_CODING_AGENT_DIR",
                 "PRIME_AGENT_CODING_AGENT_DIR", "GEMINI_CLI_HOME", "FACTORY_HOME_OVERRIDE", "GROK_HOME",
                 "KIMI_CODE_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / ".hermes"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    monkeypatch.setattr(roster, "harness_row", lambda doc: None)
    monkeypatch.setattr(roster, "get_agent", lambda aid: {
        "id": aid, "name": f"Test {aid}", "runtime": "cli", "engine": {"command": aid},
    })
    return tmp_path


def _write(home, path, content):
    target = home / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(content) if isinstance(content, dict) else content, encoding="utf-8", newline="\n")
    return target


def _values(body):
    return {item["key"]: item["value"] for item in body["items"]}


CASES = [
    ("claude", ".claude/settings.json", {
        "model": "claude-example",
        "permissions": {"defaultMode": "acceptEdits", "allow": ["Bash(permission-canary)"], "ask": [], "deny": ["Read(private-canary)"]},
        "hooks": {"PreToolUse": [{"hooks": [{"command": "hook-canary"}]}, {}], "PostToolUse": [{}]},
        "env": {"Z_VAR": "env-z-canary", "A_VAR": "env-a-canary"},
        "statusLine": {"command": "status-canary"}, "apiKeyHelper": "helper-canary",
        "outputStyle": {"option": "style-canary"},
    }, {
        "model": "claude-example", "permissions.defaultMode": "acceptEdits", "permissions": "1 allow · 0 ask · 1 deny",
        "hooks": "PostToolUse (1), PreToolUse (2)", "env": "A_VAR, Z_VAR", "statusLine": "Set",
        "apiKeyHelper": "Set", "outputStyle": "Set",
    }),
    ("codex", ".codex/config.toml", """
model = "gpt-example"
model_reasoning_effort = "high"
approval_policy = "on-request"
sandbox_mode = "workspace-write"
profile = "work"
model_provider = "custom"
[profiles.work]
model = "profile-model-canary"
[profiles.personal]
[model_providers.other]
bearer_token_env_var = "bearer-variable-canary"
[model_providers.custom]
base_url = "https://user:url-canary@example.invalid/?q=query-canary"
http_headers = { Authorization = "header-canary" }
env_key = "CUSTOM_API_KEY"
env_http_headers = { Authorization = "env-header-canary" }
""", {
        "model": "gpt-example", "model_reasoning_effort": "high", "approval_policy": "on-request",
        "sandbox_mode": "workspace-write", "profile": "work", "model_provider": "custom", "profiles": "personal, work",
        "model_providers": "custom, other", "model_providers.env_key": "CUSTOM_API_KEY",
    }),
    ("hermes", ".hermes/profiles/work/config.yaml", """
model:
  default: provider/example
  provider: custom
  api_key: hermes-key-canary
  base_url: https://url-canary@example.invalid/
toolsets: [web, terminal, web]
token: hermes-token-canary
env: {MY_TOKEN: hermes-env-canary}
""", {"profile": "work", "model": "provider/example", "provider": "custom", "toolsets": "terminal, web"}),
    ("opencode", ".config/opencode/opencode.json", {
        "model": "openai/example", "small_model": "openai/small",
        "agent": {"review": {"prompt": "agent-canary"}, "build": {}},
        "permission": {"read": "allow", "bash": {"permission-pattern-canary": "ask"}, "edit": "action-canary"},
        "instructions": ["https://example.invalid/?secret=instructions-canary", "AGENTS.md"],
        "provider": {"openai": {"options": {"apiKey": "openai-key-canary", "headers": {"X": "header-canary"}}}},
        "environment": {"PRIVATE": "opencode-env-canary"},
    }, {"model": "openai/example", "small_model": "openai/small", "agent": "build, review",
        "permission": "bash: 1 ask, read: allow", "instructions": "2"}),
    ("pi", ".pi/agent/settings.json", {"defaultProvider": "openai", "defaultModel": "latest", "thinking": "medium",
                                      "token": "pi-token-canary"},
     {"defaultProvider": "openai", "defaultModel": "latest", "thinkingLevel": "medium"}),
    ("prime-agent", ".prime/agent/settings.json", {"defaultProvider": "openai", "defaultModel": "latest", "model": "other"},
     {"defaultProvider": "openai", "defaultModel": "latest", "model": "other"}),
    ("gemini", ".gemini/settings.json", {"model": {"name": "gemini-example"},
                                       "security": {"auth": {"selectedType": "oauth-personal", "token": "gemini-token-canary"}},
                                       "context": {"fileName": ["GEMINI.md", "AGENTS.md"]}},
     {"model": "gemini-example", "security.auth.selectedType": "oauth-personal", "context.fileName": "AGENTS.md, GEMINI.md"}),
    ("droid", ".factory/settings.json", {"model": "custom:example", "autonomyLevel": "high", "apiKey": "droid-key-canary"},
     {"model": "custom:example", "autonomy": "high"}),
    ("grok", ".grok/config.toml", """
[models]
default = "grok-example"
default_reasoning_effort = "high"
[model.mine]
api_key = "grok-key-canary"
[ui]
permission_mode = "ask"
[permission]
allow = ["Bash(allow-canary)"]
rules = [{ action = "deny", tool = "bash", pattern = "deny-canary" }, { action = "allow", tool = "read" }, "odd"]
[mcp_servers.docs]
url = "https://user:url-canary@example.com/mcp"
""", {"models.default": "grok-example", "models.default_reasoning_effort": "high", "ui.permission_mode": "ask",
      "permission.rules": "2 allow · 0 ask · 1 deny", "mcp_servers": "docs"}),
    ("kimi", ".kimi-code/config.toml", 'default_model = "kimi-example"\napi_key = "kimi-key-canary"\n',
     {"default_model": "kimi-example"}),
    ("cursor", ".cursor/cli-config.json", {"model": "cursor-example", "permissions": {"allow": ["Shell(allow-canary)"],
                                            "deny": ["Shell(deny-canary)"]}},
     {"model": "cursor-example", "permissions": "1 allow · 1 deny"}),
    ("cursor-agent", ".cursor/cli-config.json", {"model": "cursor-example"}, {"model": "cursor-example"}),
    ("agy", ".gemini/config/config.json", {"model": "gemini-example", "api_key": "agy-key-canary"}, {"model": "gemini-example"}),
]


@pytest.mark.parametrize("family,path,content,expected", CASES, ids=[case[0] for case in CASES])
def test_settings_allowlist(home, family, path, content, expected):
    _write(home, path, content)
    if family == "hermes":
        _write(home, ".hermes/active_profile", "work\n")
    result = harness_settings.view(family)
    assert (result["agent_id"], result["name"], result["family"]) == (family, f"Test {family}", family)
    assert (result["supported"], result["source"], result["exists"]) == (True, f"~/{path}", True)
    assert result["error"] is None and result["note"] is None
    assert _values(result) == expected
    assert all(isinstance(item["label"], str) and isinstance(item["mono"], bool) for item in result["items"])
    assert "canary" not in json.dumps(result)


def test_opencode_2_settings_fill_the_same_lines(home):
    """2.x 의 열쇠(`agents` · `permissions` · 강도를 붙인 모델과 객체로 적은 모델)도 같은 줄에 보인다. 한 파일에 섞여 있으면 2.x 의 것이 이긴다(공식 문서의 Migrate from V1)."""
    _write(home, ".config/opencode/opencode.json", {
        "model": "openai/example#high", "small_model": "openai/old",
        "agents": {"review": {"system": "agent-canary"}, "title": {"model": {"providerID": "openai", "model": "small"}}},
        "permission": {"read": "deny"},
        "permissions": [{"action": "read", "resource": "*", "effect": "allow"}, {"action": "shell", "resource": "permission-pattern-canary", "effect": "ask"}, "odd"],
        "providers": {"openai": {"settings": {"apiKey": "openai-key-canary"}}},
    })
    result = harness_settings.view("opencode")
    assert _values(result) == {"model": "openai/example", "small_model": "openai/small", "agent": "review, title", "permission": "read: allow, shell: 1 ask"}
    assert "canary" not in json.dumps(result)
    _write(home, ".config/opencode/opencode.json", {"model": {"providerID": "openai"}, "agents": {}})
    assert _values(harness_settings.view("opencode")) == {}


def test_only_known_filenames_are_opened_and_home_is_unchanged(home, monkeypatch):
    allowed = {
        _write(home, ".claude/settings.json", {"model": "claude-example", "env": {"SECRET": "value-canary"}}),
        _write(home, ".codex/config.toml", 'model = "gpt-example"'),
        _write(home, ".grok/config.toml", '[models]\ndefault = "grok-example"\n'),
        _write(home, ".config/opencode/config.json", {"model": "fallback-example", "permission": "ask"}),
    }
    for name in (".claude/.credentials.json", ".claude/.claude.json", ".claude.json", ".codex/auth.json",
                 ".grok/auth.json", ".config/opencode/opencode.db"):
        _write(home, name, {"token": f"{name}-credential-canary"})
    before = {p: p.stat().st_mtime_ns for p in home.rglob("*")}
    real_open = Path.open
    opened = set()

    def watch(path, mode, *args, **kwargs):
        assert path in allowed and mode == "rb"
        opened.add(path)
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", watch)
    for family in ("claude", "codex", "grok", "opencode"):
        result = harness_settings.view(family)
        assert result["error"] is None
        assert "canary" not in json.dumps(result)
    assert opened == allowed
    assert {p: p.stat().st_mtime_ns for p in home.rglob("*")} == before


@pytest.mark.parametrize(("family", "path"), [
    ("claude", ".claude/settings.json"),
    ("hermes", ".hermes"),
    ("hermes", ".hermes/active_profile"),
    ("hermes", ".hermes/profiles/work/config.yaml"),
])
def test_network_paths_are_ignored_before_open(home, monkeypatch, family, path):
    _write(home, ".claude/settings.json", {"model": "present"})
    pointer = _write(home, ".hermes/active_profile", "work\n")
    _write(home, ".hermes/profiles/work/config.yaml", "model: present")
    monkeypatch.setattr(accounts, "leads_to_network", lambda value: Path(value) == home / path)
    real_open = Path.open

    def refuse(file, *args, **kwargs):
        if path.endswith("config.yaml") and file == pointer:
            return real_open(file, *args, **kwargs)
        pytest.fail("A network path reached Path.open")

    monkeypatch.setattr(Path, "open", refuse)
    result = harness_settings.view(family)
    assert result["supported"] and result["exists"] is None and result["items"] == []
    assert "network folder" in result["note"] and result["error"] is None


def test_hardlinked_settings_are_ignored(home):
    source = _write(home, ".claude/.credentials.json", {"model": "hardlink-canary"})
    os.link(source, source.with_name("settings.json"))
    result = harness_settings.view("claude")
    assert result["items"] == [] and result["exists"] is None
    assert "linked settings file" in result["note"]


def test_opencode_settings_with_comments_and_end_commas_are_read(home):
    """2.x 의 공식 문서가 권하는 꼴이다. `opencode.json` 에도 주석이 들 수 있다."""
    text = '{\n  // comment, with "quotes"\n  "model": "local/a", /* one\n  more */ "instructions": ["https://example.test/rules.md",],\n}\n'
    for name in ("opencode.jsonc", "opencode.json"):
        written = _write(home, f".config/opencode/{name}", text)
        result = harness_settings.view("opencode")
        assert result["source"] == f"~/.config/opencode/{name}" and result["note"] is None and result["error"] is None
        assert _values(result) == {"model": "local/a", "instructions": "1"}
        written.unlink()


@pytest.mark.parametrize(("family", "path", "content", "error"), [
    ("claude", ".claude/settings.json", '{"apiKey": "bad-json-canary"', "not valid JSON"),
    ("codex", ".codex/config.toml", 'token = ["bad-toml-canary"', "not valid TOML"),
    ("hermes", ".hermes/config.yaml", "token: [bad-yaml-canary", "not valid YAML"),
    ("hermes", ".hermes/config.yaml", "token: &key alias-canary\nmodel: *key\n", "YAML aliases"),
    ("claude", ".claude/settings.json", " " * (harness_settings.MAX_BYTES + 1), "too large"),
    ("claude", ".claude/settings.json", '["shape-canary"]', "no top-level settings object"),
], ids=["malformed-json", "malformed-toml", "malformed-yaml", "yaml-alias", "oversized", "no-settings-object"])
def test_bad_files_return_safe_errors(home, family, path, content, error):
    _write(home, path, content)
    result = harness_settings.view(family)
    assert result["exists"] is True and result["items"] == []
    assert error in result["error"]
    assert "canary" not in json.dumps(result)


def test_summary_bounds_and_value_sanitizing(home):
    _write(home, ".claude/settings.json", {
        "model": f"\nmodel-{'x' * 150}\t",
        "outputStyle": "Very\x00 concise",
        "permissions": {"defaultMode": "https://url-canary@example.invalid/?q=query-canary"},
        "env": {**{f"VAR_{n:02}": "value-canary" for n in range(80)}, "X=bad-key-canary": "ignored"},
    })
    values = _values(harness_settings.view("claude"))
    assert len(values["model"]) == 120 and values["model"].startswith("model-")
    assert values["outputStyle"] == "Very concise"
    assert values["env"].startswith("VAR_00, VAR_01") and values["env"].endswith("…")
    assert len(values["env"]) <= 120 and "canary" not in json.dumps(values)
    assert "permissions.defaultMode" not in values
    assert values["apiKeyHelper"] == values["statusLine"] == "Not set"


def test_named_account_home_and_no_default_fallback(home, monkeypatch):
    target = _write(home, "other/settings.json", {"model": "account-example"})
    _write(home, ".claude/settings.json", {"model": "default-example"})
    account = {
        "vendor": "claude", "label": "Other", "config_dir": str(target.parent),
        "credentials_ref": str(target.with_name(".credentials.json")),
    }
    monkeypatch.setattr(roster, "get_agent", lambda aid: {
        "id": aid, "runtime": "cli", "engine": {"command": "claude"}, "account": account,
    })
    isolated = home / "isolated"
    monkeypatch.setenv("NABLA_CLI_HOME", str(isolated))
    before = {p: p.stat().st_mtime_ns for p in home.rglob("*")}
    result = harness_settings.view("claude")
    assert result["source"] == "~/other/settings.json" and _values(result)["model"] == "account-example"
    assert {p: p.stat().st_mtime_ns for p in home.rglob("*")} == before
    assert not isolated.exists()
    target.unlink()
    result = harness_settings.view("claude")
    assert result["exists"] is False and result["items"] == [] and result["note"]


@pytest.mark.parametrize(("runtime", "command", "wsl", "note"), [
    ("openai_compat", "claude", None, "model endpoint"),
    ("http", "claude", None, "model endpoint"),
    ("cli", "claude", "Ubuntu", "inside WSL"),
    ("dsh", None, None, "built-in profile"),
    ("cli", "unknown-cli", None, "this CLI"),
])
def test_unsupported_agents_do_not_access_homes(home, monkeypatch, runtime, command, wsl, note):
    monkeypatch.setattr(roster, "get_agent", lambda aid: {
        "id": aid, "runtime": runtime, "engine": {"command": command, "wsl_distro": wsl},
    })
    monkeypatch.setattr(harness_settings.harness_inventory, "_ctx", lambda *a: pytest.fail("Home was resolved"))
    result = harness_settings.view("agent")
    assert result["supported"] is False and result["exists"] is None and result["source"] is None
    assert result["items"] == [] and result["error"] is None and note in result["note"]


def test_missing_roster_agent(home, monkeypatch):
    monkeypatch.setattr(roster, "get_agent", lambda aid: None)
    with pytest.raises(KeyError):
        harness_settings.view("absent")
