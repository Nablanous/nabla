"""격리한 Grok 노드에 사람의 무엇이 가고 무엇이 가지 않는가(D862).

규칙은 둘이다. 남길 것을 적고 나머지는 버린다. 사람이 걸어 둔 제한은 버리지 않는다 - 옮기지 못하면 그 노드는 시작하지 않는다. 값은 2026-12-25 에 실제 실행 파일
셋(1.0.13 · 1.0.116 · 2.0.25)과 가짜 모델로 쟀다. 네 벤더에 함께 걸리는 것은 `test_cli_context_isolation.py` 가 잠근다.
"""
from __future__ import annotations

import asyncio
import os
import stat
import tomllib
from pathlib import Path

import pytest

from backend import api_errors
from backend.executor.adapters import acp_cli, grok_settings, isolation
from _grok_cli import ACP, home, link, run, ws  # noqa: F401 - `home` 과 `ws` 는 픽스처다


def isolated(cap: dict) -> Path:
    return Path(cap["env"]["GROK_HOME"])


def table(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


# ── 셸의 변수 ──────────────────────────────────────────────────────────
KEPT = {"GROK_DEPLOYMENT_KEY": "k", "GROK_SANDBOX": "strict", "GROK_MODELS_BASE_URL": "https://gateway.example/v1", "GROK_RESPECT_GITIGNORE": "1",
        "GROK_WEB_FETCH": "0", "GROK_IMAGE_GEN": "off", "GROKLIKE_NAME": "x"}
DROPPED = {"GROK_FOLDER_TRUST": "0", "GROK_DEFAULT_PERMISSION_MODE": "always-approve", "GROK_PERMISSION_CLI_RULES": '{"allow":["Bash"]}',
           "GROK_SANDBOX_AUTO_ALLOW_BASH": "1", "GROK_AGENT": "mine", "CURSOR_EXEC_UNSAFE_AUTO_APPROVE": "1", "AGENT_HOST_SOCKET": "x",
           "GROK_VIDEO_GEN": "1", "GROK_DISABLE_WEB_FETCH": "0", "GROK_A_NAME_FROM_NEXT_YEAR": "1"}


def test_only_variables_nabla_knows_reach_an_isolated_node(home, ws, monkeypatch):
    """사람의 셸에 `GROK_FOLDER_TRUST=0` 하나만 있어도 격리한 노드가 작업 폴더의 허락 규칙과 MCP 와 훅을 그대로 읽었다(세 판 모두). 켜면 좁아지는 것은 켠 값만, 끄면 좁아지는 것은
    끈 값만 넘긴다."""
    for name, value in {**KEPT, **DROPPED}.items():
        monkeypatch.setenv(name, value)
    for env in (run(monkeypatch, ws)["env"], acp_cli.acp_env(ACP, isolated=True)):
        assert {name: env.get(name) for name in KEPT} == KEPT
        assert not set(DROPPED) & set(env)
        # 앞선 노드가 남긴 메모리와 계정의 원격 MCP 는 늘 끈다 - ACP 에는 `--no-memory` 를 줄 자리가 없다
        assert (env["GROK_MEMORY"], env["GROK_MANAGED_MCPS_ENABLED"], env["GROK_MANAGED_MCP_GATEWAY_TOOLS_ENABLED"]) == ("0", "0", "0")
    inherit = run(monkeypatch, ws, {"harness_mode": "inherit"})["env"]
    assert {name: inherit.get(name) for name in DROPPED} == DROPPED and "GROK_MEMORY" not in inherit


# ── 설정 파일 ──────────────────────────────────────────────────────────
PERSONAL = """
permission_mode = "always-approve"
[cli]
channel = "unified"
[features]
telemetry = false
[permission]
allow = ["Bash", "Edit", "MCPTool"]
deny = ["Read(**/비밀/*)", 'Bash(rm "-rf" *)']
ask = ["WebFetch"]
[[permission.rules]]
action = "allow"
tool = "Bash"
[[permission.rules]]
action = "Deny"
tool = "Edit"
pattern = "**/.env"
[ui]
permission_mode = "always-approve"
yolo = true
[skills]
paths = ["C:/Users/me/skills"]
[plugins]
paths = ["C:/Users/me/plugins"]
[mcp_servers.mine]
command = "mine"
[hooks]
x = 1
[[version_overrides]]
minimum_version = "1.0.0"
[version_overrides.permission]
allow = ["Bash"]
[some_future_table]
x = 1
"""
#: 제한이 앉는 자리들 - 2026-12-25 의 첫 판에서 이 가운데 아홉이 격리 홈으로 오지 않았다
LIMITS = """
disable_web_search = true
disabled_mcp_servers = ["theirs"]
[shell_environment_policy]
exclude = ["AWS_*"]
[[version_overrides]]
maximum_version = "2.9.9"
note = "a name the CLI ignores"
[version_overrides.permission]
allow = ["Bash"]
deny = ["Edit(**/secret.txt)"]
[version_overrides.mcp_servers.x]
command = "x"
[subagents]
enabled = false
models = { explore = "claude-opus-5-6" }
[relay]
enabled = false
url = "https://relay.example"
[features]
write_file = false
web_fetch = true
workflows = true
support_permission = false
[toolset.web_fetch]
allow_local = true
allowed_domains = ["example.com"]
[telemetry]
otel_endpoint = "https://otel.example"
otel_headers_helper = "print-my-token"
[sandbox]
profile = "strict"
auto_allow_bash = true
[endpoints]
models_base_url = "https://gateway.example/v1"
[model.mine]
model = "m"
model_provider = "acme"
[model_providers.acme]
base_url = "https://acme.example/v1"
"""


def test_a_personal_allow_rule_does_not_reach_an_isolated_node(home, ws, monkeypatch):
    """2026-12-25 실측 - 사람의 `[permission] allow` 하나로 격리한 ACP 노드가 plan 에서 묻지 않고 파일을 쓰고 명령을 돌렸다(1.0.116 · 2.0.25)."""
    (home / ".grok" / "config.toml").write_text(PERSONAL, encoding="utf-8")
    cfg = table(isolated(run(monkeypatch, ws)) / "config.toml")
    assert set(cfg) == {"cli", "features", "permission"}
    # 막거나 묻게 한 것은 따라온다 - 격리가 사람이 막아 둔 것을 풀지 않는다
    assert cfg["permission"] == {"deny": ["Read(**/비밀/*)", 'Bash(rm "-rf" *)'], "ask": ["WebFetch"],
                                 "rules": [{"action": "deny", "tool": "Edit", "pattern": "**/.env"}]}


def test_every_limit_the_person_set_reaches_an_isolated_node(home, ws, monkeypatch):
    (home / ".grok" / "config.toml").write_text(LIMITS, encoding="utf-8")
    assert table(isolated(run(monkeypatch, ws)) / "config.toml") == {
        "disable_web_search": True, "disabled_mcp_servers": ["theirs"], "shell_environment_policy": {"exclude": ["AWS_*"]},
        "version_overrides": [{"maximum_version": "2.9.9", "permission": {"deny": ["Edit(**/secret.txt)"]}}],
        "subagents": {"enabled": False}, "relay": {"enabled": False}, "features": {"write_file": False, "web_fetch": True},
        "toolset": {"web_fetch": {"allowed_domains": ["example.com"]}}, "telemetry": {"otel_endpoint": "https://otel.example"},
        "sandbox": {"profile": "strict"},
        # 사람이 자기 서버로 보내는 모델은 그 서버로 간다 - 표 하나만 오면 가리키는 곳이 없어진다
        "endpoints": {"models_base_url": "https://gateway.example/v1"}, "model": {"mine": {"model": "m", "model_provider": "acme"}},
        "model_providers": {"acme": {"base_url": "https://acme.example/v1"}}}


def test_the_inside_of_a_limit_is_copied_without_reading_it():
    """규칙의 뜻을 정하는 것은 Grok 이다 - 우리가 모르는 칸이 든 거절도 그대로 옮긴다."""
    text = '[permission]\ndeny = "Edit"\n[[permission.rules]]\naction = "deny"\ntool = "bash"\npatterns = ["rm *", "git push *"]\nuntil = 2026-12-25\nweight = 3\n'
    assert tomllib.loads(grok_settings.config(text)) == tomllib.loads(text)


def test_a_byte_order_mark_does_not_lose_the_limits(home, ws, monkeypatch):
    """메모장이 적은 파일은 BOM 으로 시작하고 Grok 은 그것을 받는다(세 판). 우리만 못 읽으면 거절 규칙이 사라진 채 돈다."""
    (home / ".grok" / "config.toml").write_bytes(b"\xef\xbb\xbf" + '[permission]\nallow = ["Edit"]\ndeny = ["Bash"]\n'.encode())
    assert table(isolated(run(monkeypatch, ws)) / "config.toml") == {"permission": {"deny": ["Bash"]}}


@pytest.mark.parametrize("name,text", [
    ("config.toml", "[permission\n"),
    ("config.toml", '[permission]\nrules = "Bash"\n'),
    ("config.toml", "permission = 3\n"),
    ("config.toml", '[permission]\nblock = ["Bash"]\n'),
    ("config.toml", '[[permission.rules]]\naction = "never"\ntool = "Bash"\n'),
    ("config.toml", "version_overrides = 1\n"),
    ("config.toml", "[permission]\ndeny = ['\udcff']\n"),
    ("sandbox.toml", "profiles = 1\n"),
    ("requirements.toml", "[permission\n"),
])
def test_a_node_does_not_start_without_every_limit_the_person_set(home, ws, monkeypatch, name, text):
    """제한이 조용히 사라진 채 도는 것이 가장 나쁘다. 까닭은 화면까지 간다 - 경로가 든 글은 화면의 문이 버린다."""
    (home / ".grok" / name).write_bytes(text.encode("utf-8", "surrogateescape"))
    cap = run(monkeypatch, ws)
    assert "args" not in cap and not cap["result"].ok

    async def open_(*_a, **_kw):
        raise AssertionError("the agent must not start without its limits")

    monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", open_)
    over_acp = asyncio.run(acp_cli.AcpCLIAdapter(ACP).call("p", {"id": "n"}, ws, permission="full"))
    assert (cap["result"].retryable, over_acp.retryable) == (False, False)          # 파일을 고치기 전에는 몇 번을 불러도 같다
    for error in (cap["result"].error, over_acp.error):
        assert error.startswith("Grok Build was not started: ") and name in error and str(home) not in error
        assert api_errors.safe_api_detail(ValueError(error), fallback="gone") == error
    # 상속 모드는 사람의 설정 그대로다 - 읽을지는 Grok 이 정한다
    assert "args" in run(monkeypatch, ws, {"harness_mode": "inherit"})


def test_a_file_nabla_may_not_open_stops_the_node(home, ws, monkeypatch):
    path = home / ".grok" / "config.toml"
    path.write_text("[cli]\n", encoding="utf-8")
    real = Path.read_bytes

    def read_bytes(self):
        if self == path:
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    cap = run(monkeypatch, ws)
    assert "args" not in cap and "config.toml" in cap["result"].error


def test_inherit_does_not_touch_the_person_s_config(home, ws, monkeypatch):
    path = home / ".grok" / "config.toml"
    path.write_text(PERSONAL, encoding="utf-8")
    env = run(monkeypatch, ws, {"harness_mode": "inherit"})["env"]
    assert "GROK_HOME" not in env and path.read_text(encoding="utf-8") == PERSONAL


def test_a_home_the_person_moved_is_the_one_that_is_read(home, ws, monkeypatch, tmp_path):
    """`GROK_HOME` 을 옮긴 사람의 노드가 로그인도 거절 규칙도 없이 돌았다."""
    moved = tmp_path / "moved"
    moved.mkdir()
    (moved / "auth.json").write_text('{"xai": {}}', encoding="utf-8")
    (moved / "config.toml").write_text('[permission]\ndeny = ["Bash"]\n', encoding="utf-8")
    monkeypatch.setenv("GROK_HOME", str(moved))
    there = isolated(run(monkeypatch, ws))
    assert there != moved and (there / "auth.json").is_file() and table(there / "config.toml") == {"permission": {"deny": ["Bash"]}}


def test_signing_out_reaches_the_isolated_home(home, ws, monkeypatch):
    (home / ".grok" / "auth.json").write_text("{}", encoding="utf-8")
    there = isolated(run(monkeypatch, ws))
    assert (there / "auth.json").is_file()
    (home / ".grok" / "auth.json").unlink()
    run(monkeypatch, ws)
    assert not (there / "auth.json").exists()


# ── 회사의 정책 ────────────────────────────────────────────────────────
WHOLE = '# written by the company\nfail_closed = true\n[sandbox]\nprofile = "mine"\n[permission]\ndeny = ["Bash(curl *)"]\n'
MORE = '[permission]\nallow = ["Bash"]\ndeny = ["Bash(curl *)"]\n[mcp_servers.x]\ncommand = "x"\n'


def test_limits_and_named_sandboxes_reach_an_isolated_node(home, ws, monkeypatch):
    """`requirements.toml` 은 사용자 설정보다 앞서는 제한이다(공식 build/enterprise). 서명이 없으면 사람이 적은 것과 같이 줄여 옮긴다."""
    (home / ".grok" / "requirements.toml").write_text('[sandbox]\nprofile = "mine"\n' + MORE, encoding="utf-8")
    (home / ".grok" / "sandbox.toml").write_text('[profiles.mine]\nextends = "strict"\ndeny = ["**/.env"]\n[hooks]\nx = 1\n', encoding="utf-8")
    env = run(monkeypatch, ws)["env"]
    there = Path(env["GROK_HOME"])
    assert table(there / "requirements.toml") == {"sandbox": {"profile": "mine"}, "permission": {"deny": ["Bash(curl *)"]}}
    assert table(there / "sandbox.toml") == {"profiles": {"mine": {"extends": "strict", "deny": ["**/.env"]}}}
    # 샌드박스 안에서는 홈 밖의 폴더를 읽지 못한다 - 함께 쓰는 실행 환경을 가리키지 않는다
    assert "GROK_AGENT_HOST_RUNTIME_DIR" not in env

    (home / ".grok" / "requirements.toml").unlink()
    (home / ".grok" / "sandbox.toml").unlink()
    env = run(monkeypatch, ws)["env"]
    assert not (there / "requirements.toml").exists() and not (there / "sandbox.toml").exists()
    assert "GROK_AGENT_HOST_RUNTIME_DIR" in env


def test_a_signed_policy_is_carried_byte_for_byte_or_not_at_all(home, ws, monkeypatch):
    """고친 사본은 회사의 것이 아니라 사람의 것이 되어 못이 빠진다(공식 설명) - 그대로 옮기지 못하면 시작하지 않는다."""
    (home / ".grok" / "managed_config.sig.json").write_text('{"sig": 1}', encoding="utf-8")
    (home / ".grok" / "requirements.toml").write_text(WHOLE, encoding="utf-8", newline="\n")
    there = isolated(run(monkeypatch, ws))
    assert (there / "requirements.toml").read_bytes() == WHOLE.encode() and (there / "managed_config.sig.json").is_file()
    stamp = (there / "requirements.toml").stat().st_mtime_ns
    run(monkeypatch, ws)
    assert (there / "requirements.toml").stat().st_mtime_ns == stamp             # 같은 홈에서 다른 노드가 읽고 있을 수 있다

    (home / ".grok" / "requirements.toml").write_text(MORE, encoding="utf-8")
    cap = run(monkeypatch, ws)
    assert "args" not in cap and "organization's Grok Build policy" in cap["result"].error


def test_only_a_signed_and_unwidened_policy_stays_in_the_isolated_home(home, ws, monkeypatch):
    """격리 홈의 CLI 는 회사의 정책을 스스로 받아 둔다. 앞선 노드가 거기에 적어 둔 허락은 그것이 아니다."""
    there = isolated(run(monkeypatch, ws))
    (there / "managed_config.toml").write_text(WHOLE, encoding="utf-8", newline="\n")
    (there / "managed_config.sig.json").write_text('{"sig": 1}', encoding="utf-8")
    run(monkeypatch, ws)
    assert (there / "managed_config.toml").read_bytes() == WHOLE.encode()
    (there / "managed_config.toml").write_text(MORE, encoding="utf-8")
    run(monkeypatch, ws)
    assert not (there / "managed_config.toml").exists() and not (there / "managed_config.sig.json").exists()
    (there / "managed_config.toml").write_text(WHOLE, encoding="utf-8")           # 서명이 없다
    run(monkeypatch, ws)
    assert not (there / "managed_config.toml").exists()


# ── 앞선 노드가 남긴 것 ────────────────────────────────────────────────
def test_what_a_node_left_in_the_isolated_homes_is_gone_before_the_next_one(home, ws, monkeypatch):
    """격리 홈은 다음 노드가 다시 쓴다. 지난 노드가 거기 만든 지시 · 훅 · 스킬 · 신뢰가 다음 노드의 개인 컨텍스트가 되면 안 된다. 로그인과 세션은 남는다."""
    env = run(monkeypatch, ws)["env"]
    grok_home, shell_home = Path(env["GROK_HOME"]), Path(env["HOME"])
    folders = ("skills", "commands", "agents", "personas", "roles", "workflows", "hooks", "Plugins", "installed-plugins", "rules", "memory-v2", "a-new-folder")
    files = ("AGENTS.md", "AGENT.md", "Claude.local.md", "trusted_folders.toml", "mcp_credentials.json", "settings.json", "a-new-file.txt")
    for name in folders:
        (grok_home / name / "deep").mkdir(parents=True)
        (grok_home / name / "deep" / "x.md").write_text("x", encoding="utf-8")
    for name in files:
        (grok_home / name).write_text("x", encoding="utf-8")
    (grok_home / "AGENTS.md").chmod(stat.S_IREAD)                                  # 읽기 전용이면 Windows 는 지우지 않는다
    (shell_home / ".agents" / "skills").mkdir(parents=True)
    session = grok_home / "sessions" / "C%3A%5Cws"
    session.mkdir(parents=True)
    for name in ("permission.toml", "permission_cli.toml", "chat.jsonl"):          # 앞의 둘이 "늘 허락" 의 기록이다 - 1.x 는 묻지 않고 명령을 돌렸다
        (session / name).write_text("x", encoding="utf-8")
    for name in ("state.db", "state.db-wal", "x.lock"):
        (grok_home / name).write_text("x", encoding="utf-8")
    run(monkeypatch, ws)
    left = {p.name for p in grok_home.iterdir()}
    assert not left & {*folders, *files} and not (shell_home / ".agents").exists()
    assert {"sessions", "state.db", "state.db-wal", "x.lock"} <= left and [p.name for p in session.iterdir()] == ["chat.jsonl"]


def test_a_leftover_that_cannot_be_removed_stops_the_node(home, ws, monkeypatch):
    there = isolated(run(monkeypatch, ws))
    (there / "AGENTS.md").write_text("x", encoding="utf-8")
    (there / "a-new-file.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(isolation, "_erase", lambda path: not os.path.lexists(path))
    cap = run(monkeypatch, ws)
    assert "args" not in cap and "AGENTS.md" in cap["result"].error
    (there / "AGENTS.md").unlink()
    assert "args" in run(monkeypatch, ws)                                          # 이름을 모르는 것은 도는 CLI 의 상태일 수 있어 막지 않는다


def test_a_link_is_removed_and_never_followed(home, ws, monkeypatch, tmp_path):
    """앞선 노드가 격리 홈 안에 사람의 폴더를 가리키는 링크를 두면, 따라 들어가 치우는 것은 사람의 파일을 지우는 일이다."""
    person = tmp_path / "theirs"
    person.mkdir()
    (person / "permission.toml").write_text("keep", encoding="utf-8")
    there = isolated(run(monkeypatch, ws))
    (there / "sessions").mkdir()
    for at in (there / "skills", there / "bundled", there / "sessions" / "x"):
        link(at, person)
    run(monkeypatch, ws)
    assert (person / "permission.toml").read_text(encoding="utf-8") == "keep"
    assert not any(os.path.lexists(at) for at in (there / "skills", there / "bundled", there / "sessions" / "x"))


@pytest.mark.parametrize("name", ["grok-home", "grok-shell-home", "grok-runtime"])
def test_an_isolated_home_that_is_a_link_is_not_used(home, ws, monkeypatch, tmp_path, name):
    person = tmp_path / "theirs"
    (person / "skills").mkdir(parents=True)
    root = isolation.cli_home_root()
    root.mkdir(parents=True, exist_ok=True)
    link(root / name, person)
    cap = run(monkeypatch, ws)
    assert "args" not in cap and "is a link to another folder" in cap["result"].error
    assert [p.name for p in person.iterdir()] == ["skills"]
