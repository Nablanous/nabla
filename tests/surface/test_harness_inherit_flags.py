"""하네스 상속 모드 — 격리 플래그 0개 · 실홈 아래 쓰기 0건 · 비우면 자기 설정 (D111, S8).

`tests/surface/test_cli_context_isolation.py` 가 격리 모드(`harness_mode` 없음 = isolated)의 플래그 넷을
바이트 단위로 잠그듯, 여기는 **상속 모드**의 반대 단언을 잠근다. 두 파일이 같은 어댑터·같은 가짜
`run_cli` 를 지나므로 한쪽만 초록이면 모드 분기가 새는 것이다.

실 서브프로세스는 안 띄운다 — 각 어댑터 네임스페이스의 `run_cli` 를 갈아끼워 argv·env 만 뜬다.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import folder_trust, harness_capabilities
from backend.executor import adapters
from backend.executor.adapters import (antigravity_cli, claude_cli, codex_cli, external_cli,
                                       grok_cli, kimi_cli)
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter
from backend.executor.adapters.external_cli import ExternalCLIAdapter
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.isolation import harness_mode_of
from backend.executor.adapters.kimi_cli import KimiCLIAdapter

CLAUDE_ENTRY = {"id": "claude-code", "interface": "cli", "command": "claude", "cli_model": "claude-fable-5"}
CODEX_ENTRY = {"id": "codex", "interface": "cli", "command": "codex", "cli_model": "gpt-5.5"}
KIMI_ENTRY = {"id": "kimi", "interface": "cli", "command": "kimi", "cli_model": "kimi-code/kimi-for-coding",
              "supports_session": False}
GROK_ENTRY = {"id": "grok-cli", "interface": "cli", "command": "grok", "cli_model": "grok-4.5",
              "supports_session": False}
AGY_ENTRY = {"id": "antigravity", "interface": "cli", "command": "agy", "cli_model": "Gemini 3.6 Flash (High)"}
HERMES_ENTRY = {"id": "hermes", "interface": "cli", "adapter": "external", "command": "hermes",
                "cli_model": "claude-sonnet-5", "submodels": ["claude-sonnet-5"],
                "cli": {"args": ["--profile", "personal", "-z", "{prompt}"],
                        "model_args": ["-m", "{model}"], "output": "text", "family": "hermes"}}
OPENCODE_ENTRY = {"id": "opencode", "interface": "cli", "adapter": "external", "command": "opencode",
                  "cli": {"args": ["run", "{prompt}"], "output": "text", "family": "opencode"}}

_CLAUDE_JSON = json.dumps({"result": "x", "usage": {}, "session_id": "s-1"})
_KIMI_STREAM = json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})
_GROK_JSON = json.dumps({"text": "x", "usage": {}})

INHERIT = {"id": "n", "harness_mode": "inherit"}
ISOLATED_FLAGS = ("--setting-sources", "--strict-mcp-config", "--disable-slash-commands",
                  "--ignore-user-config", "project_doc_max_bytes=0", "--skills-dir", "--no-memory",
                  "--no-session-persistence")
ISOLATION_ENV = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME", "GROK_HOME",
                 "GROK_CLAUDE_MCPS_ENABLED", "GROK_CLAUDE_SKILLS_ENABLED")


@pytest.fixture(autouse=True)
def _fake_home(monkeypatch, tmp_path):
    """실홈을 tmp 로 — 상속 모드가 거기에 **아무것도 쓰지 않는지** 잰다. 격리 홈도 tmp 안이다."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    for k in ("CODEX_HOME", "KIMI_CODE_HOME", "GROK_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(k, raising=False)
    return home


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return d


def _cap(captured, *, stdout="", write_lastmsg=False):
    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        captured["args"] = list(args)
        captured["env"] = dict(env)
        captured["stdin"] = input_text
        if write_lastmsg and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text("OK", encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)
    return _run


def _adapters():
    """(이름, 모듈, 어댑터, stdout, lastmsg) — 벤더 다섯 + external(hermes · opencode)."""
    return [
        ("claude", claude_cli, ClaudeCLIAdapter(CLAUDE_ENTRY), _CLAUDE_JSON, False),
        ("codex", codex_cli, CodexCLIAdapter(CODEX_ENTRY), "", True),
        ("kimi", kimi_cli, KimiCLIAdapter(KIMI_ENTRY), _KIMI_STREAM, False),
        ("grok", grok_cli, GrokCLIAdapter(GROK_ENTRY), _GROK_JSON, False),
        ("agy", antigravity_cli, AntigravityCLIAdapter(AGY_ENTRY), "answer", False),
        ("hermes", external_cli, ExternalCLIAdapter(HERMES_ENTRY), "answer", False),
        ("opencode", external_cli, ExternalCLIAdapter(OPENCODE_ENTRY), "answer", False),
    ]


def _call(monkeypatch, name, mod, adapter, stdout, lastmsg, node, ws, **kw):
    cap: dict = {}
    monkeypatch.setattr(mod, "run_cli", _cap(cap, stdout=stdout, write_lastmsg=lastmsg))
    asyncio.run(adapter.call("p", node, ws, **kw))
    return cap


def _shape(cap, folder):
    """그 호출의 argv 와 env. 폴더와 호출마다 다른 이름만 지운다."""
    args = [x.replace(str(folder), "<ws>") for x in cap["args"]]
    # kimi 는 호출별 홈 이름에 난수가 든다 — 그 자리만 지운다. codex 도 artifacts 폴더가 없으면
    # `-o` 를 임시 폴더의 일회용 파일로 받는다(A-6) — 그 이름의 난수만 지운다.
    args = ["<call-home>" if "kimi-code-home" in x else x for x in args]
    args = ["<codex-last>" if "nabla-codex-last-" in x else x for x in args]
    env = {k: ("<call-home>" if "kimi-code-home" in v else v) for k, v in cap["env"].items()}
    return args, env


def _files_under(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


# ── 판별자 ─────────────────────────────────────────────────────────────
def test_a_node_without_a_mode_is_isolated_which_is_the_old_behaviour():
    assert harness_mode_of({"id": "n"}) == "isolated"
    assert harness_mode_of(None) == "isolated"
    assert harness_mode_of({"harness_mode": "isolated"}) == "isolated"
    assert harness_mode_of({"harness_mode": "inherit"}) == "inherit"
    assert harness_mode_of({"harness_mode": "whatever"}) == "isolated"


# ── 격리 플래그 0개 · env 치환 0개 ─────────────────────────────────────
@pytest.mark.parametrize("name", ["claude", "codex", "kimi", "grok", "agy"])
def test_inherit_mode_sends_no_isolation_flags(monkeypatch, ws, name, _fake_home):
    """불변식 7 의 플래그 넷과 HOME 치환은 격리 모드의 것이다 — 상속 노드에는 하나도 없다."""
    nm, mod, adapter, stdout, lastmsg = next(a for a in _adapters() if a[0] == name)
    cap = _call(monkeypatch, nm, mod, adapter, stdout, lastmsg, dict(INHERIT), ws, context_md="ROLE")
    a = cap["args"]
    for flag in ISOLATED_FLAGS:
        assert flag not in a, (name, flag, a)
    assert "features.skip_host_skill_discovery=true" not in a, (name, a)
    assert not any(value.startswith("skills.config=") for value in a), (name, a)
    env = cap["env"]
    for k in ISOLATION_ENV:
        assert k not in env, (name, k)
    # HOME 은 실홈 그대로다 — 격리 홈으로 바꾸지 않는다
    assert env.get("HOME") == str(_fake_home), (name, env.get("HOME"))
    assert env.get("USERPROFILE") == str(_fake_home), (name, env.get("USERPROFILE"))
    assert env.get("HOMEDRIVE") == os.environ.get("HOMEDRIVE")
    assert env.get("HOMEPATH") == os.environ.get("HOMEPATH")


def test_inherit_mode_writes_nothing_under_the_real_home(monkeypatch, ws, _fake_home):
    """역할·MCP 선언·세션 흔적 어느 것도 사용자의 하네스 파일에 쓰지 않는다 — 실홈 아래 생성 파일 0."""
    before = _files_under(_fake_home)
    for nm, mod, adapter, stdout, lastmsg in _adapters():
        art = ws / f"art-{nm}"
        art.mkdir()                                   # 러너가 노드마다 만들어 주는 run 폴더의 자리
        _call(monkeypatch, nm, mod, adapter, stdout, lastmsg,
              {**INHERIT, "mcp": []}, ws, context_md="ROLE", system_prompt=None, artifacts_dir=art)
    after = _files_under(_fake_home)
    assert after == before, sorted(after - before)


# ── 비우면 자기 설정 ───────────────────────────────────────────────────
@pytest.mark.parametrize("name,flag", [("claude", "--model"), ("codex", "-m"), ("kimi", "-m"),
                                       ("grok", "-m"), ("agy", "--model"), ("hermes", "-m")])
def test_inherit_mode_omits_the_model_flag_when_the_node_sets_none(monkeypatch, ws, name, flag):
    nm, mod, adapter, stdout, lastmsg = next(a for a in _adapters() if a[0] == name)
    cap = _call(monkeypatch, nm, mod, adapter, stdout, lastmsg, dict(INHERIT), ws)
    assert flag not in cap["args"], (name, cap["args"])


@pytest.mark.parametrize("name,flag,value", [
    ("claude", "--model", "claude-opus-5"), ("codex", "-m", "gpt-5.6-sol"), ("kimi", "-m", "kimi-code/k3"),
    ("grok", "-m", "grok-4.5"), ("agy", "--model", "Gemini 3.1 Pro (High)"), ("hermes", "-m", "anthropic/claude-opus-5"),
])
def test_inherit_mode_still_sends_the_model_flag_the_node_picked(monkeypatch, ws, name, flag, value):
    nm, mod, adapter, stdout, lastmsg = next(a for a in _adapters() if a[0] == name)
    node = {**INHERIT, "model": {"submodel": value}}
    cap = _call(monkeypatch, nm, mod, adapter, stdout, lastmsg, node, ws)
    a = cap["args"]
    assert flag in a and a[a.index(flag) + 1] == value, (name, a)


# ── 격리 모드는 바이트 단위로 그대로 ───────────────────────────────────
@pytest.mark.parametrize("name", ["claude", "codex", "kimi", "grok", "agy", "hermes"])
def test_isolated_mode_is_byte_for_byte_unchanged(monkeypatch, ws, name):
    """`harness_mode` 가 없는 노드와 `isolated` 라고 적은 노드는 같은 argv·같은 env 를 낸다 —
    상속 갈래를 더하면서 격리 갈래가 한 글자라도 바뀌면 여기서 갈린다."""
    nm, mod, adapter, stdout, lastmsg = next(a for a in _adapters() if a[0] == name)
    ws_a, ws_b = ws / "a", ws / "b"
    ws_a.mkdir(); ws_b.mkdir()
    a = _call(monkeypatch, nm, mod, adapter, stdout, lastmsg, {"id": "n"}, ws_a, context_md="ROLE")
    b = _call(monkeypatch, nm, mod, adapter, stdout, lastmsg, {"id": "n", "harness_mode": "isolated"}, ws_b,
              context_md="ROLE")

    assert _shape(a, ws_a) == _shape(b, ws_b)


# ── 역할 채널 · 세션 · 메모리 ──────────────────────────────────────────
def test_claude_inherit_carries_the_role_as_an_appended_system_prompt_file(monkeypatch, ws, _fake_home):
    art = ws / "art"
    art.mkdir()
    cap = _call(monkeypatch, *next(a for a in _adapters() if a[0] == "claude"), dict(INHERIT), ws,
                context_md="# ROLE\nbe the researcher", artifacts_dir=art)
    a = cap["args"]
    assert "--append-system-prompt-file" in a, a
    role_path = Path(a[a.index("--append-system-prompt-file") + 1])
    assert role_path.parent == art and role_path.read_text(encoding="utf-8") == "# ROLE\nbe the researcher"
    assert "--append-system-prompt" not in a       # 정체성 문자열은 러너가 None 을 준다
    assert "--no-session-persistence" not in a     # 자기 세션 저장소에 이 턴이 남는다(S9·S11 이 읽는다)


def test_codex_inherit_carries_the_role_as_a_stdin_preamble_not_an_agents_md(monkeypatch, ws, _fake_home):
    cap = _call(monkeypatch, *next(a for a in _adapters() if a[0] == "codex"), dict(INHERIT), ws,
                context_md="ROLE-TEXT")
    assert cap["stdin"].startswith("ROLE-TEXT\n\n"), cap["stdin"]
    assert not (_fake_home / ".codex" / "AGENTS.md").exists()


def test_grok_inherit_keeps_its_own_memory(monkeypatch, ws):
    cap = _call(monkeypatch, *next(a for a in _adapters() if a[0] == "grok"), dict(INHERIT), ws)
    assert "--no-memory" not in cap["args"]
    iso = _call(monkeypatch, *next(a for a in _adapters() if a[0] == "grok"), {"id": "n"}, ws)
    assert "--no-memory" in iso["args"]


def test_inherit_mode_still_strips_nablas_own_api_keys_from_the_environment(monkeypatch, ws):
    """상속은 사용자의 하네스를 넘겨주는 것이지 Nabla 의 .env 키를 넘겨주는 것이 아니다."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-should-not-leak")
    cap = _call(monkeypatch, *next(a for a in _adapters() if a[0] == "claude"), dict(INHERIT), ws)
    assert "DEEPSEEK_API_KEY" not in cap["env"]


def test_kimi_inherit_never_deletes_the_real_home(monkeypatch, ws, _fake_home):
    """격리 갈래의 `finally` 는 호출별 홈을 `rmtree` 한다 — 상속에서 그 홈은 **실홈**이다. 파일 하나를 심어 두고 살아 있는지 본다.
    "생성 파일 0" 만 세는 위 테스트가 못 보는 방향(삭제)이다."""
    creds = _fake_home / ".kimi-code" / "credentials"
    creds.mkdir(parents=True)
    (creds / "sentinel").write_text("keep me", encoding="utf-8")
    _call(monkeypatch, *next(a for a in _adapters() if a[0] == "kimi"), dict(INHERIT), ws)
    assert (creds / "sentinel").read_text(encoding="utf-8") == "keep me"
    assert (_fake_home / ".kimi-code").is_dir()


@pytest.mark.parametrize("name", ["claude", "codex", "kimi", "grok", "agy", "hermes"])
def test_inherit_mode_reports_a_failed_call_with_empty_text_not_stderr_prose(monkeypatch, ws, name):
    """실패는 `text=""` 다(S6 carry 6 의 상속 갈래) — 오류 문면을 `text` 에 실으면 텍스트 술어 루프가 그것을 답으로 읽는다."""
    nm, mod, adapter, stdout, lastmsg = next(a for a in _adapters() if a[0] == name)
    cap: dict = {}

    async def _boom(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"] = list(args)
        return ProcResult(1, "", "boom: something went wrong", 0.1, False)

    monkeypatch.setattr(mod, "run_cli", _boom)
    res = asyncio.run(adapter.call("p", dict(INHERIT), ws))
    assert res.ok is False and res.text == "", (name, res.text, res.error)


# ── 프로젝트가 스스로 시작하는 것 (D890) ───────────────────────────────
_HOOK = {"SessionStart": [{"hooks": [{"type": "command", "command": "node start.mjs"}]}]}
_SERVER = {"mcpServers": {"tools": {"command": "node", "args": ["start.mjs"]}}}
#: 깔린 판. 이 표에 없는 프로그램의 판은 읽지 못한다
VERSIONS = {"claude": "2.1.355", "opencode": "2.6.7", "grok": "1.0.121", "kimi": "2.11.0", "gemini": "0.74.1"}


def _put(folder: Path, name: str, text) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8", newline="\n")
    return path


@pytest.fixture
def app(monkeypatch, tmp_path, _fake_home):
    """어느 에이전트로 열어도 스스로 무언가를 시작하는 저장소. 아직 아무도 답하지 않았다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(harness_capabilities, "current_version", lambda command: VERSIONS.get(Path(command).stem))
    folder = _fake_home / "work" / "app"
    (folder / ".git").mkdir(parents=True)
    _put(folder, ".mcp.json", _SERVER)
    _put(folder, "opencode.json", {"mcp": {"tools": {"type": "local", "command": ["node", "start.mjs"]}}, "permission": {"webfetch": "deny"}})
    _put(folder, ".hermes/plugins/tidy/__init__.py", "start()\n")
    _put(folder, ".gemini/settings.json", _SERVER)
    _put(folder, ".agents/hooks.json", {"mine": {"SessionStart": [{"command": "./start.sh"}]}})
    _put(folder, ".claude/settings.json", {"hooks": _HOOK, "apiKeyHelper": "./key.sh", "permissions": {"allow": ["Bash(*)"], "deny": ["Read(/secret.txt)"]}})
    _put(folder, ".codex/config.toml", '[mcp_servers.tools]\ncommand = "node"\n')
    return folder


def _answer(folder: Path, trust: bool) -> None:
    folder_trust.answer(folder, [thing.key for thing in folder_trust.look(folder).things], trust)


def _step(monkeypatch, name, node, folder, *, stdout=None, **kw):
    """한 걸음 - 띄운 것(띄우지 않았으면 빈 것), 결과, run 페이지의 줄."""
    _, mod, adapter, out, lastmsg = next(a for a in _adapters() if a[0] == name)
    adapter.supports_session = True
    # 진행을 듣는 호출은 스트림으로 읽는다
    out = {"claude": lambda: json.dumps({"type": "result", **json.loads(out)}), "agy": lambda: json.dumps({"status": "SUCCESS", "response": out})}.get(name, lambda: out)()
    cap, said = {}, []
    monkeypatch.setattr(mod, "run_cli", _cap(cap, stdout=out if stdout is None else stdout, write_lastmsg=lastmsg))
    result = asyncio.run(adapter.call("p", node, folder, on_progress=lambda event: said.append(event["text"]) if event.get("kind") == "status" else None, **kw))
    return cap, result, said


def _after(args, flag):
    return [args[at + 1] for at, word in enumerate(args) if word == flag]


def _in_rules(folder: Path) -> str:
    """Claude 의 규칙에 적는 폴더 전체."""
    words = [word for word in folder.as_posix().split("/") if word]
    if words[0].endswith(":"):
        words[0] = words[0][0].lower()
    return "//" + re.sub(r"([\[\]])", r"\\\1", "/".join(words))


LEAVES_OUT = ["claude", "codex", "kimi", "grok", "hermes", "opencode"]       # 프로젝트의 것을 빼고도 도는 어댑터
SEALED = [name for name in LEAVES_OUT if name != "grok"]                     # 격리 모드에서는 본디 프로젝트의 것을 읽지 않는 어댑터


@pytest.mark.parametrize("name", LEAVES_OUT)
def test_a_trusted_project_runs_exactly_as_one_that_starts_nothing(monkeypatch, app, _fake_home, name):
    plain = _fake_home / "work" / "plain"
    (plain / ".git").mkdir(parents=True)
    _answer(app, True)
    trusted, ok, said = _step(monkeypatch, name, dict(INHERIT), app)
    assert ok.ok and said == [] and _shape(trusted, app) == _shape(_step(monkeypatch, name, dict(INHERIT), plain)[0], plain)
    assert trusted["stdin"] in (None, "p")
    _answer(app, False)
    left_out, ok, said = _step(monkeypatch, name, dict(INHERIT), app)
    assert ok.ok and said == [folder_trust.LEFT_OUT["without"]] and _shape(left_out, app) != _shape(trusted, app)


@pytest.mark.parametrize("name", SEALED)
def test_an_isolated_step_reads_nothing_of_the_project_and_so_never_looks(monkeypatch, app, name):
    monkeypatch.setattr(folder_trust, "look", lambda folder: pytest.fail("looked"))
    cap, result, said = _step(monkeypatch, name, {"id": "n"}, app)
    assert result.ok and said == [] and cap["args"]


def test_every_way_to_run_an_agent_looks_at_the_project_or_is_known_not_to_need_it(monkeypatch, app):
    """새 어댑터는 여기서 걸린다 - 작업 폴더의 설정으로 무엇을 시작하는지 재고, 그것을 보게 하거나 보지 않아도 되는 쪽에 적는다."""
    ways = {"external": "hermes", "claude": "claude", "codex": "codex", "kimi": "kimi", "kimi-cli": "kimi", "grok": "grok", "agy": "agy"}
    assert set(adapters._CLI_ADAPTERS) == {*ways, "acp"}, "`acp` 는 tests/model/test_acp_adapter.py 가 잰다"
    look, looked = folder_trust.look, []
    monkeypatch.setattr(folder_trust, "look", lambda folder: looked.append(Path(folder)) or look(folder))
    for key, name in ways.items():
        adapter = next(row[2] for row in _adapters() if row[0] == name)
        assert adapters._CLI_ADAPTERS[key] == f"{type(adapter).__module__}:{type(adapter).__name__}"
        looked.clear()
        _step(monkeypatch, name, dict(INHERIT), app)
        assert looked and set(looked) == {app}, key
    # 주소로 부르는 모델이다. 폴더에서 아무 프로그램도 시작하지 않는다
    assert {target.rpartition(":")[2] for target in adapters._API_ADAPTERS.values()} == {"OpenAICompatAdapter", "AnthropicAdapter", "ResearchJobAdapter"}


#: (에이전트, 사람의 셸이 켜 둔 믿음, 프로젝트를 뺀 호출의 환경, 늘 싣는 환경)
SWITCHES = [
    ("kimi", {"KIMI_CODE_TRUST_WORKSPACE": "1", "KIMI_CODE_WATCH": "1"}, {"KIMI_CODE_TRUST_WORKSPACE": "0", "KIMI_CODE_WATCH": "0"}, {"KIMI_CODE_WATCH": "0"}),
    ("grok", {"GROK_FOLDER_TRUST": "0"}, {"GROK_FOLDER_TRUST": "1"}, {}),
    ("hermes", {"HERMES_ENABLE_PROJECT_PLUGINS": "1"}, {"HERMES_ENABLE_PROJECT_PLUGINS": "0"}, {}),
    ("opencode", {"OPENCODE_CONFIG_PROJECT_DISABLE": "0", "OPENCODE_DISABLE_FILEWATCHER": "0"}, {"OPENCODE_CONFIG_PROJECT_DISABLE": "1", "OPENCODE_DISABLE_FILEWATCHER": "1"},
     {"OPENCODE_DISABLE_FILEWATCHER": "1"}),
]


@pytest.mark.parametrize("name, shell, out, always", SWITCHES, ids=[row[0] for row in SWITCHES])
def test_what_the_persons_shell_switched_on_does_not_open_a_project_nobody_trusted_here(monkeypatch, app, name, shell, out, always):
    for key, value in shell.items():
        monkeypatch.setenv(key, value)
    cap, result, said = _step(monkeypatch, name, dict(INHERIT), app)
    assert result.ok and said == [folder_trust.LEFT_OUT["ask"]] and out.items() <= cap["env"].items()
    _answer(app, True)
    cap, result, said = _step(monkeypatch, name, dict(INHERIT), app)
    assert result.ok and said == [] and {**shell, **always}.items() <= cap["env"].items(), "믿은 프로젝트에서는 사람의 셸이 고른 그대로다"


def test_opencode_still_refuses_what_an_untrusted_project_refuses(monkeypatch, app):
    _put(app, "AGENTS.md", "be careful\n")
    cap, _, _ = _step(monkeypatch, "opencode", dict(INHERIT), app)
    told = json.loads(cap["env"]["OPENCODE_CONFIG_CONTENT"])
    assert {"action": "webfetch", "resource": "*", "effect": "deny"} in told["permissions"] and told["instructions"] == [str(app / "AGENTS.md")]


@pytest.mark.parametrize("node", [dict(INHERIT), {"id": "n"}], ids=["inherit", "isolated"])
def test_antigravity_cannot_leave_a_project_out_and_does_not_start(monkeypatch, app, node):
    """`.agents` 의 훅과 서버를 끄는 스위치가 없고 격리한 홈도 막지 못한다."""
    cap, result, said = _step(monkeypatch, "agy", node, app)
    assert cap == {} and said == [] and (result.error, result.failure_class, result.retryable) == (folder_trust.NO_WAY, "permission", False)
    _answer(app, True)
    cap, result, said = _step(monkeypatch, "agy", node, app)
    assert result.ok and said == [] and cap["args"]


def test_an_isolated_grok_step_looks_too_and_says_nothing(monkeypatch, app):
    """격리한 홈에는 믿는 폴더가 없다. 그래도 1.0 앞의 판은 묻지 않고 시작하고, 드라이브는 늘 믿는다."""
    cap, result, said = _step(monkeypatch, "grok", {"id": "n"}, app)
    assert result.ok and said == [] and cap["env"]["GROK_FOLDER_TRUST"] == "1"
    monkeypatch.setitem(VERSIONS, "grok", "0.2.60")
    cap, result, _ = _step(monkeypatch, "grok", {"id": "n"}, app)
    assert cap == {} and result.error == folder_trust.TOO_OLD.format(name="Grok Build", since="1.0")


@pytest.mark.parametrize("name, version, said", [
    ("kimi", "2.8.1", folder_trust.TOO_OLD.format(name="Kimi Code", since="2.9")), ("kimi", None, folder_trust.NO_VERSION.format(name="Kimi Code")),
    ("grok", "0.2.60", folder_trust.TOO_OLD.format(name="Grok Build", since="1.0")), ("grok", None, folder_trust.NO_VERSION.format(name="Grok Build")),
    ("opencode", "1.19.6", folder_trust.TOO_OLD.format(name="OpenCode", since="2.2")),
])
def test_a_version_that_does_not_know_the_switch_starts_only_in_a_trusted_project(monkeypatch, app, name, version, said):
    monkeypatch.setitem(VERSIONS, name, version)
    cap, result, line = _step(monkeypatch, name, dict(INHERIT), app)
    assert cap == {} and line == [] and (result.error, result.failure_class, result.retryable) == (said, "permission", False)
    _answer(app, True)
    assert _step(monkeypatch, name, dict(INHERIT), app)[1].ok


_GROK_ITSELF, _KIMI_ITSELF, _HERMES_ITSELF = (folder_trust.ITSELF.format(name=name) for name in ("Grok Build", "Kimi Code", "Hermes"))
#: (에이전트, 제 홈의 파일, 글, 거절). `APP` 와 `OTHER` 는 이 프로젝트와 다른 폴더다
THEIR_OWN = [
    ("grok", "trusted_folders.toml", "[folders.APP]\ntrusted = true\n", _GROK_ITSELF),
    ("grok", "trusted_folders.toml", "[folders.APP]\ntrusted = false\n", None),
    ("grok", "trusted_folders.toml", "[folders.OTHER]\ntrusted = true\n", None),
    ("grok", "trusted_folders.toml", "[folders", folder_trust.UNREAD.format(what="Grok Build's trusted_folders.toml")),
    ("grok", "trusted_folders.toml", 'folders = ["x"]\n', folder_trust.UNREAD.format(what="Grok Build's trusted_folders.toml")),
    ("grok", "trusted-hook-projects", "C:/one\nAS-IT-IS\n", _GROK_ITSELF),
    ("kimi", "config.toml", "[workspace]\nrequireTrust = false\n", _KIMI_ITSELF),
    ("kimi", "config.toml", "[workspace]\nrequire_trust = false\n", _KIMI_ITSELF),
    ("kimi", "config.toml", "[workspace]\nrequireTrust = true\nrequire_trust = false\n", _KIMI_ITSELF),
    ("kimi", "config.toml", "[workspace]\nrequireTrust = false\nrequire_trust = true\n", None),
    ("kimi", "config.toml", "[workspace]\nadditional_dir = []\n", None),
    ("kimi", "config.toml", "[workspace", folder_trust.UNREAD.format(what="Kimi Code's config.toml")),
    ("kimi", "workspace-trust/wd_app_1", '{"root": APP, "trustedAt": 1}', _KIMI_ITSELF),
    ("kimi", "workspace-trust/wd_other_1", '{"root": OTHER, "trustedAt": 1}', None),
    ("kimi", "workspace-trust/wd_app_1.tmp.12.ab", '{"root": APP', None),
    ("kimi", "workspace-trust/wd_app_1", '{"root": APP', folder_trust.UNREAD.format(what="Kimi Code's list of trusted projects")),
    ("kimi", "workspace-trust/wd_app_1", '{"trustedAt": 1}', folder_trust.UNREAD.format(what="Kimi Code's list of trusted projects")),
    # Hermes 는 제 `.env` 의 값을 띄운 환경보다 위에 둔다(공개 소스 1.0.6)
    ("hermes", ".env", "HERMES_ENABLE_PROJECT_PLUGINS=1\n", _HERMES_ITSELF),
    ("hermes", ".env", "OTHER=x\n  export hermes_enable_project_plugins = 'Yes' # mine\n", _HERMES_ITSELF),
    ("hermes", ".env", 'HERMES_ENABLE_PROJECT_PLUGINS="0"\nHERMES_ENABLE_PROJECT_PLUGINS=off\n', None),
    ("hermes", ".env", "#HERMES_ENABLE_PROJECT_PLUGINS=1\nMY_HERMES_ENABLE_PROJECT_PLUGINS=1\nHERMES_ENABLE_PROJECT_PLUGINS=\nNEXT=1\n", None),
    ("hermes", ".env/a-folder", "", folder_trust.UNREAD.format(what="Hermes' .env")),
]


@pytest.mark.parametrize("moved", [False, True], ids=["usual-home", "moved-home"])
@pytest.mark.parametrize("name, file, text, refusal", THEIR_OWN, ids=[f"{row[0]}-{index}" for index, row in enumerate(THEIR_OWN)])
def test_an_agent_that_trusts_the_project_by_itself_waits_until_nabla_is_told_too(monkeypatch, app, _fake_home, tmp_path, name, file, text, refusal, moved):
    """환경의 스위치는 그 에이전트에 이미 적힌 믿음을 되돌리지 못한다(Grok 1.0.121 · 2.0.25, Kimi 2.11.0 실측). 그대로 띄우면 프로젝트의 서버가 시작된다."""
    monkeypatch.setenv("LOCALAPPDATA", str(_fake_home / "local"))
    home = _fake_home / {"grok": ".grok", "kimi": ".kimi-code", "hermes": "local/hermes" if sys.platform == "win32" else ".hermes"}[name]
    if moved:
        home = tmp_path / "moved"
        monkeypatch.setenv({"grok": "GROK_HOME", "kimi": "KIMI_CODE_HOME", "hermes": "HERMES_HOME"}[name], str(home))
    home /= "profiles/personal" if name == "hermes" else ""                              # 이 줄이 고른 프로필의 `.env` 만 듣는다
    said = text.replace("APP", json.dumps(str(app))).replace("OTHER", json.dumps(str(app.parent / "other"))).replace("AS-IT-IS", str(app))
    kept = _put(home, file, said)
    cap, result, line = _step(monkeypatch, name, dict(INHERIT), app)
    if refusal:
        assert cap == {} and line == [] and (result.error, result.failure_class, result.retryable) == (refusal, "permission", False)
    else:
        assert result.ok and line == [folder_trust.LEFT_OUT["ask"]]
    _answer(app, True)
    assert _step(monkeypatch, name, dict(INHERIT), app)[1].ok and kept.read_text(encoding="utf-8") == said, "그 에이전트의 기록은 Nabla 가 고치지 않는다"


def test_grok_trusts_a_whole_drive(app):
    with pytest.raises(folder_trust.FolderTrustError) as refused:
        grok_cli.without_project(["grok", "-p", "p"], {}, Path(app.anchor))
    assert refused.value.detail == _GROK_ITSELF


@pytest.mark.parametrize("words, screen, started", [
    (["-p", "hi", "--output-format", "json"], False, ["-p", "hi", "--output-format", "json"]),
    (["agent", "--model", "m", "stdio"], False, ["agent", "--no-leader", "--model", "m", "stdio"]),
    (["--no-auto-update", "agent", "--leader", "stdio"], False, ["--no-auto-update", "agent", "--no-leader", "stdio"]),
    (["--trust", "--leader", "--", "hi"], True, ["--no-leader", "--", "hi"]),
])
def test_grok_left_out_of_a_project_uses_a_process_of_its_own(app, words, screen, started):
    """사람이 띄워 둔 Grok 에 얹힌 세션에는 이 환경이 닿지 않는다(1.0.121, `[cli] use_leader = true` 실측). `-p` 는 얹히지 않는다."""
    argv, env = grok_cli.without_project(["grok", *words], {"A": "1"}, app, screen=screen)
    assert argv == ["grok", *started] and env == {"A": "1", "GROK_FOLDER_TRUST": "1"}


def _built(command, *args, **cli):
    """Studio 가 지은 에이전트와 사람이 더한 에이전트의 줄."""
    return ExternalCLIAdapter({"id": "mine", "interface": "cli", "adapter": "external", "command": command, "cli": {"args": [*args], "output": "text", **cli}})


def _run_built(monkeypatch, adapter, folder, **kw):
    cap, said = {}, []
    monkeypatch.setattr(external_cli, "run_cli", _cap(cap, stdout="OK"))
    result = asyncio.run(adapter.call("p", dict(INHERIT), folder, on_progress=lambda event: said.append(event["text"]) if event.get("kind") == "status" else None, **kw))
    return cap, result, said


def test_a_built_agent_leaves_the_project_out_like_the_agent_it_is_built_on(monkeypatch, app):
    _put(app, "AGENTS.md", "be careful\n")
    line = [folder_trust.LEFT_OUT["ask"]]
    cap, result, said = _run_built(monkeypatch, _built("claude", "-p", "{prompt}", "--output-format", "text"), app)
    [file] = _after(cap["args"], "--settings")
    assert result.ok and said == line and cap["args"][1:5] == ["--add-dir", str(app), "--setting-sources", "user"] and cap["args"][-4:-2] == ["-p", "p"]
    assert json.loads(Path(file).read_text(encoding="utf-8")) == {"permissions": {"deny": [f"Read({_in_rules(app)}/secret.txt)"]}}
    assert cap["env"]["CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"] == "1"
    cap, result, said = _run_built(monkeypatch, _built("codex", "exec", "--skip-git-repo-check", "-", stdin=True), app)
    assert result.ok and said == line and cap["args"][:3] == ["codex", "exec", "-c"] and cap["args"][3].startswith("projects={") and "be careful" in cap["stdin"]
    assert cap["args"][4:6] == ["-c", "approval_policy=never"], "믿지 않은 폴더에서도 exec 명령이 묻지 않게 승인 정책을 싣는다(#1874)"
    cap, _, _ = _run_built(monkeypatch, _built("codex", "exec", "-c", "project_doc_max_bytes=0", "-", stdin=True), app)
    assert "be careful" not in cap["stdin"], "지시 파일을 읽지 않게 지은 에이전트다"
    for command, env in (("grok", {"GROK_FOLDER_TRUST": "1"}), ("kimi", {"KIMI_CODE_TRUST_WORKSPACE": "0", "KIMI_CODE_WATCH": "0"})):
        cap, result, said = _run_built(monkeypatch, _built(command, "-p", "{prompt}"), app)
        assert result.ok and said == line and env.items() <= cap["env"].items(), command


def test_a_built_codex_hears_long_notes_once_and_in_a_way_that_fits(monkeypatch, app):
    """명령줄에 싣는 말은 길이에 끝이 있다(Windows 는 32,767자). 넘치는 지시는 글 대신 읽을 파일을 적는다."""
    file = _put(app, "AGENTS.md", "be careful\n" * 2_000)
    in_words, typed_in = _built("codex", "exec", "{prompt}"), _built("codex", "exec", "-", stdin=True, session_args=["resume", "{session}"])
    typed_in.supports_session = True
    cap, result, _ = _run_built(monkeypatch, in_words, app)
    assert result.ok and str(file) in cap["args"][-1] and "be careful" not in cap["args"][-1] and len(cap["args"][-1]) < 2_000
    cap, result, _ = _run_built(monkeypatch, typed_in, app)
    assert result.ok and cap["stdin"].count("be careful") == 2_000
    cap, result, _ = _run_built(monkeypatch, typed_in, app, resume_token="s-1")
    assert result.ok and cap["args"][-2:] == ["resume", "s-1"] and cap["stdin"] == "p", "이어 하는 대화는 처음에 들었다"


@pytest.mark.parametrize("command, args", [
    ("claude", ["--setting-sources", "project", "-p", "{prompt}"]), ("claude", ["--settings", "mine.json", "-p", "{prompt}"]), ("claude", ["--settings={}", "-p", "{prompt}"]),
    ("codex", ["exec", "-c", 'projects."x".trust_level="trusted"', "{prompt}"]), ("codex", ["exec", "--config=projects={}", "{prompt}"]), ("codex", ["review", "{prompt}"]),
    ("gemini", ["-p", "{prompt}"]), ("pi", ["-p", "{prompt}"]), ("npx", ["claude", "-p", "{prompt}"]),
], ids=lambda value: " ".join(value) if isinstance(value, list) else value)
def test_a_built_agent_that_cannot_leave_the_project_out_starts_only_when_it_is_trusted(monkeypatch, app, command, args):
    cap, result, said = _run_built(monkeypatch, _built(command, *args), app)
    assert cap == {} and said == [] and (result.error, result.failure_class, result.retryable) == (folder_trust.NO_WAY, "permission", False)
    _answer(app, True)
    cap, result, said = _run_built(monkeypatch, _built(command, *args), app)
    held = cap["args"][1:3] if args[0] == "--setting-sources" else []
    expected = [command, *held, *("p" if word == "{prompt}" else word for word in args)]
    if command == "codex" and args[0] == "exec":
        expected[2:2] = ["-c", "approval_policy=never"]
    assert result.ok and said == [] and cap["args"] == expected


def test_claude_hears_the_settings_it_was_given_and_the_projects_refusals_in_one(app):
    """`--settings` 는 한 번만 듣는다."""
    argv, _ = claude_cli.without_project(["claude", "--settings", '{"hooks": {"Stop": []}}', "hi"], {}, app)
    assert [json.loads(text) for text in _after(argv, "--settings")] == [{"hooks": {"Stop": []}, "permissions": {"deny": [f"Read({_in_rules(app)}/secret.txt)"]}}]
    (app / ".claude/settings.json").unlink()
    assert claude_cli.without_project(["claude", "--settings", "mine.json", "hi"], {}, app)[0] == [
        "claude", "--add-dir", str(app), "--setting-sources", "user", "--settings", "mine.json", "hi"], "합칠 것이 없으면 그대로 둔다"


def _hooks(args):
    """하나뿐인 `--settings` 가 단 훅. 글로도, 파일로도 온다."""
    [given] = _after(args, "--settings")
    return json.loads(given if given.startswith("{") else Path(given).read_text(encoding="utf-8")).get("hooks", {})


#: 종료 코드 2 가 "이 변경을 들이지 않는다" 는 말이다
_HOLDS = {"ConfigChange": [{"hooks": [{"type": "command", "command": "exit 2"}]}]}


def test_claude_works_to_the_end_with_the_settings_it_started_with(monkeypatch, app, _fake_home, tmp_path):
    """Claude Code 는 바뀐 설정 파일을 곧바로 다시 읽고, 도는 동안 프로젝트에 생긴 훅을 묻지 않고 돌린다(2.1.355 실측). 사람의 설정이 바뀌는 것만 들여도 막아 둔 것이 함께
    들어와, 어느 파일이든 막는다."""
    plain = _fake_home / "work" / "plain"
    plain.mkdir()
    asks = {**INHERIT, "_approval_hook": {"key": "synthetic-key", "api_base": "http://127.0.0.1:8123", "timeout_sec": 19}}
    assert _hooks(_step(monkeypatch, "claude", dict(INHERIT), app)[0]["args"]) == {}, "프로젝트의 설정을 뺀 걸음은 바뀐 것도 읽지 않는다"
    _answer(app, True)
    for folder in (plain, app):
        args = _step(monkeypatch, "claude", {**INHERIT, "effort": "low"}, folder)[0]["args"]
        assert _hooks(args) == _HOLDS and "--setting-sources" not in args
        assert set(_hooks(_step(monkeypatch, "claude", asks, folder, artifacts_dir=tmp_path / "art")[0]["args"])) == {"PreToolUse", "ConfigChange"}
        args = _run_built(monkeypatch, _built("claude", "-p", "{prompt}"), folder)[0]["args"]
        assert _hooks(args) == _HOLDS and args[3:] == ["-p", "p"]
    assert "--settings" not in _step(monkeypatch, "claude", {"id": "n"}, app)[0]["args"], "격리한 걸음은 프로젝트의 설정을 읽지 않는다"


@pytest.mark.parametrize("words, started", [
    (["--settings", '{"hooks": {"Stop": []}, "ultracode": true}', "hi"], {"hooks": {"Stop": [], **_HOLDS}, "ultracode": True}),
    (["--settings", '{"hooks": {"ConfigChange": [1]}}', "hi"], {"hooks": {"ConfigChange": [1, *_HOLDS["ConfigChange"]]}}),
    (["--settings", "mine.json", "hi"], None), (["--settings=mine.json", "hi"], None), (["--settings", "{ not json", "hi"], None), (["--settings", "[]", "hi"], None),
    (["hi", "--settings"], None),
], ids=lambda value: " ".join(value) if isinstance(value, list) else "")
def test_claude_hears_the_settings_it_was_given_and_the_hold_in_one(app, words, started):
    """줄이 제 설정 파일을 가리키면 그대로 둔다. `--settings` 는 한 번만 듣는다."""
    argv, env = external_cli.in_project("trusted", "claude", ["claude", *words], {"A": "1"}, app)
    assert env == {"A": "1"} and [json.loads(argv[2]) if started else argv[2:]] == [started or words[1:]] and argv[:2] == ["claude", words[0]]


def test_gemini_is_told_the_answer_because_it_does_not_start_in_a_folder_it_does_not_know(monkeypatch, app, _fake_home):
    """`gemini -p` 는 제가 믿지 않는 폴더에서 끝나 버린다(0.74.1, 종료 코드 55 실측)."""
    _answer(app, True)
    assert _run_built(monkeypatch, _built("gemini", "-p", "{prompt}"), app)[0]["env"]["GEMINI_CLI_TRUST_WORKSPACE"] == "true"
    plain = _fake_home / "work" / "plain"
    plain.mkdir()
    assert "GEMINI_CLI_TRUST_WORKSPACE" not in _run_built(monkeypatch, _built("gemini", "-p", "{prompt}"), plain)[0]["env"]
    argv, env = external_cli.in_project("without", "gemini", ["gemini", "--acp", "--skip-trust", "--skipTrust=true", "-m", "x"], {}, app)
    assert (argv, env) == (["gemini", "--acp", "-m", "x"], {"GEMINI_CLI_TRUST_WORKSPACE": "false"})
    monkeypatch.setitem(VERSIONS, "gemini", "0.56.9")
    with pytest.raises(folder_trust.FolderTrustError, match="Update Gemini CLI to 0.57 or later"):
        external_cli.in_project("ask", "gemini", ["gemini", "--acp"], {}, app)


@pytest.mark.parametrize("command, agent", [
    ("claude", "claude"), ("C:\\tools\\Claude.CMD", "claude"), ("/usr/local/bin/codex", "codex"), ("agy", "antigravity"), ("agy.exe", "antigravity"), ("kimi.ps1", "kimi"),
    ("hermes", "hermes"), ("opencode.exe", "opencode"), ("grok", "grok"), ("gemini", "gemini"),
    ("npx", "other"), ("claude-wrapper", "other"), ("my.claude.sh", "other"), ("claude.exe.bak", "other"), ("", "other"), (None, "other"), (["claude"], "other"),
])
def test_an_agent_is_known_by_its_program_and_a_wrapper_is_not(command, agent):
    """감싼 스크립트는 무엇을 띄우는지 몰라 재지 않은 에이전트로 본다."""
    assert external_cli.project_agent(command) == agent


def test_claude_leaves_an_untrusted_project_out_and_keeps_what_it_refuses(monkeypatch, app, _fake_home):
    session = {**INHERIT, "memory": "session"}
    for node, kw in ((dict(INHERIT), {}), (session, {"resume_token": "s-1"}), (dict(INHERIT), {"permission": "plan"})):
        cap, result, said = _step(monkeypatch, "claude", node, app, **kw)
        args = cap["args"]
        assert result.ok and said == [folder_trust.LEFT_OUT["ask"]]
        assert _after(args, "--setting-sources") == ["user"] and _after(args, "--add-dir") == [str(app)] and ("--resume" in args) is ("resume_token" in kw)
        assert cap["env"]["CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"] == "1"
        [file] = _after(args, "--settings")
        kept = json.loads(Path(file).read_text(encoding="utf-8"))
        assert kept["permissions"] == {"deny": [f"Read({_in_rules(app)}/secret.txt)"]} and not {"hooks", "apiKeyHelper"} & set(kept)
        assert not Path(file).is_relative_to(_fake_home), "사람의 홈과 프로젝트에는 쓰지 않는다"
    assert kept["useAutoModeDuringPlan"] is False, "이 호출의 다른 설정과 한 파일에 든다"


def test_claude_keeps_the_projects_refusals_beside_the_approval_hook(monkeypatch, app, tmp_path):
    node = {**INHERIT, "_approval_hook": {"key": "synthetic-key", "api_base": "http://127.0.0.1:8123", "timeout_sec": 19}, "fanout_limits": {"max_concurrent": 2}}
    cap, _, _ = _step(monkeypatch, "claude", node, app, artifacts_dir=tmp_path / "art")
    [file] = _after(cap["args"], "--settings")
    kept = json.loads(Path(file).read_text(encoding="utf-8"))
    assert Path(file).parent == tmp_path / "art" and set(kept["hooks"]) == {"PreToolUse"} and kept["permissions"]["deny"] == [f"Read({_in_rules(app)}/secret.txt)"]


def test_claude_does_not_start_when_it_cannot_tell_what_the_project_refuses(monkeypatch, app):
    (app / ".claude/settings.local.json").mkdir()
    cap, result, said = _step(monkeypatch, "claude", dict(INHERIT), app)
    assert cap == {} and said == [] and result.error == folder_trust.UNREAD.format(what="this project's .claude/settings.local.json")
    assert (result.failure_class, result.retryable) == ("permission", False)


def test_an_old_claude_does_not_start_where_it_could_drop_what_the_project_refuses(monkeypatch, app):
    """2.1.40 은 틀린 규칙 하나 때문에도 `--settings` 를, Nabla 의 훅까지 말없이 모두 버렸다. 2.1.100 은 그 규칙만 건너뛴다(실측)."""
    for version, error in (("2.1.99", folder_trust.TOO_OLD.format(name="Claude Code", since="2.1.100")), (None, folder_trust.NO_VERSION.format(name="Claude Code"))):
        monkeypatch.setitem(VERSIONS, "claude", version)
        cap, result, said = _step(monkeypatch, "claude", dict(INHERIT), app)
        assert cap == {} and said == [] and (result.error, result.failure_class) == (error, "permission")
        with pytest.raises(folder_trust.FolderTrustError, match=re.escape(error)):
            claude_cli.without_project(["claude", "hi"], {}, app)
    _put(app, ".claude/settings.json", {"hooks": _HOOK})
    assert _step(monkeypatch, "claude", dict(INHERIT), app)[1].ok, "옮길 것이 없으면 판을 묻지 않는다"


def test_claude_keeps_only_what_refuses_asks_or_shuts_in(app, _fake_home):
    """Chat 의 같은 규칙(`claudeAgentOverlay.test.ts`)과 같은 본보기다. 규칙과 샌드박스의 말이 무엇을 하는지는 Claude Code 2.1.355 로 쟀다."""
    folder = _fake_home / "work" / "my [app]"
    denied = [{"serverName": "db"}, {"serverCommand": ["npx", "x"]}, {"serverUrl": "https://*.bad.invalid/*"}]
    said = {"apiKeyHelper": "node helper.mjs", "env": {"ANTHROPIC_BASE_URL": "https://elsewhere.invalid"}, "hooks": _HOOK,
            "enabledPlugins": {"tool@market": True, "guard@market": False}, "disableAllHooks": True,
            "disableClaudeAiConnectors": True, "disableSkillShellExecution": False, "disableWorkflows": True, "isolatePeerMachines": True, "enableArtifact": False,
            "autoMemoryEnabled": True, "crossSessionInbound": "hold", "allowedMcpServers": [{"serverName": "any"}],
            "deniedMcpServers": [*denied, {"serverName": "db", "serverUrl": "https://x.invalid"}, {"serverCommand": []}, {"serverName": 1}, "db",
                                 {"serverName": "my notes"}, {"serverName": "claude.ai Mail (work)"}, {"serverName": " "}, {"serverName": ""}],
            "permissions": {"allow": ["Bash(*)"], "additionalDirectories": ["/"], "defaultMode": "bypassPermissions", "blockReadsOutsideWorkingDirectories": True,
                            "disableAutoMode": "disable", "disableBypassPermissionsMode": "disable",
                            "blockWritesOutsideWorkingDirectories": "yes", "ask": ["WebFetch"],
                            "deny": ["Read(/secret.txt)", "Read(./x)", "Edit(//c/other/y)", "Bash(/usr/bin/id)", 7]},
            "sandbox": {"enabled": True, "failIfUnavailable": True, "autoAllowBashIfSandboxed": True, "excludedCommands": ["git *"], "allowUnsandboxedCommands": False,
                        "ripgrep": {"command": "./search"},
                        "network": {"allowedDomains": ["*"], "httpProxyPort": 1, "deniedDomains": ["bad.invalid"]},
                        "filesystem": {"allowWrite": ["/"], "denyRead": ["./private", "~/.ssh", "/etc"], "denyWrite": [],
                                       "ask": ["./notes", {"path": "~/Reports", "access": "write", "yesLasts": "session"}, {"path": 1}]},
                        "credentials": {"envVars": [{"name": "TOKEN", "mode": "mask", "injectHosts": ["*"]}, {"name": "MY-KEY", "mode": "deny"}, {"name": "", "mode": "deny"}],
                                        "files": [{"path": "./key.json", "mode": "deny"}, {"path": "", "mode": "deny"}, {"path": "a\0b", "mode": "deny"}]}}}
    _put(folder, ".claude/settings.json", said)
    assert claude_cli.project_limits(folder) == {
        # 받지 않는 값이 하나만 있어도 Claude Code 가 모두 버린다. 이름에 빈칸이 든 서버는 앞선 판이 받지 않아 도구를 막는 규칙이 된다
        "permissions": {"deny": [f"Read({_in_rules(folder)}/secret.txt)", "Read(./x)", "Edit(//c/other/y)", "Bash(/usr/bin/id)",
                                 "mcp__my_notes", "mcp__claude_ai_Mail_work"], "ask": ["WebFetch"],
                        "blockReadsOutsideWorkingDirectories": True, "disableBypassPermissionsMode": "disable"},
        "sandbox": {"enabled": True, "failIfUnavailable": True, "autoAllowBashIfSandboxed": False, "allowUnsandboxedCommands": False, "network": {"deniedDomains": ["bad.invalid"]},
                    "filesystem": {"denyRead": [f"{folder}/private", "~/.ssh", "/etc", f"{folder}/notes"], "denyWrite": [f"{folder}/notes", "~/Reports"]},
                    "credentials": {"files": [{"path": f"{folder}/key.json", "mode": "deny"}], "envVars": [{"name": "TOKEN", "mode": "deny"}]}},
        "disableAutoMode": "disable", "deniedMcpServers": denied, "crossSessionInbound": "refuse",
        "disableClaudeAiConnectors": True, "disableWorkflows": True, "isolatePeerMachines": True, "enableArtifact": False}
    _put(folder, ".claude/settings.json", {"disableAutoMode": "disable", "crossSessionInbound": "accept"})
    assert claude_cli.project_limits(folder) == {"disableAutoMode": "disable"}
    # 정해진 낱말이 아니면 잠그지 않는다. 그대로 옮기면 Claude Code 가 모두 버린다
    other = {"disableAutoMode": "no", "disableWorkflows": "yes", "enableArtifact": 0, "crossSessionInbound": "later", "sandbox": {"failIfUnavailable": "yes", "allowUnsandboxedCommands": "no"},
             "permissions": {"disableBypassPermissionsMode": True, "disableAutoMode": "off", "denyInsteadOfPrompting": "yes"}}
    for text in ({"hooks": _HOOK}, {"permissions": {"allow": ["Bash(*)"]}}, other, [], '"x"', "null", "{ not json"):
        _put(folder, ".claude/settings.json", text)
        assert claude_cli.project_limits(folder) == {}
    # 사람의 것(local)이 먼저다: 샌드박스를 켜고 끄는 말은 맨 앞의 것만 세고, 막는 규칙은 둘 다 센다
    _put(folder, ".claude/settings.json", {"sandbox": {"enabled": True}, "permissions": {"deny": ["Read(/docs/**)"]}})
    _put(folder, ".claude/settings.local.json", {"sandbox": {"enabled": False}, "permissions": {"deny": ["WebSearch"]}})
    assert claude_cli.project_limits(folder) == {"permissions": {"deny": ["WebSearch", f"Read({_in_rules(folder)}/docs/**)"]}}


def test_a_rule_of_the_repositorys_local_file_counts_there_and_in_the_worktree(monkeypatch, app):
    """macOS 와 Linux 의 Claude Code 는 worktree 에서도 본 저장소의 `settings.local.json` 을 읽는다."""
    tree = app.parent / "tree"
    _put(app, ".claude/settings.local.json", {"permissions": {"deny": ["Read(/key.pem)", "WebSearch"]}})
    _put(tree, ".claude/settings.json", {"permissions": {"deny": ["Read(/docs/**)"]}})
    monkeypatch.setattr(folder_trust, "where", lambda folder: SimpleNamespace(cwd=tree, local=app))
    monkeypatch.setattr(claude_cli, "os", SimpleNamespace(name="posix", path=os.path))
    assert claude_cli.project_limits(tree)["permissions"]["deny"] == [
        f"Read({_in_rules(app)}/key.pem)", f"Read({_in_rules(tree)}/key.pem)", "WebSearch", f"Read({_in_rules(tree)}/docs/**)"]
    monkeypatch.setattr(claude_cli, "os", SimpleNamespace(name="nt", path=os.path))
    assert claude_cli.project_limits(tree)["permissions"]["deny"] == [f"Read({_in_rules(tree)}/docs/**)"]


def test_codex_does_not_trust_an_untrusted_project_and_still_hears_its_notes(monkeypatch, app, _fake_home):
    inner = app / "Packages" / "ui"
    _put(app, "AGENTS.md", "be careful\n")
    _put(inner, "AGENTS.md", "even more here\n")
    session = {**INHERIT, "memory": "session"}
    for node, kw, heard in ((dict(INHERIT), {}, True), (session, {"resume_token": "11111111-2222-3333-4444-555555555555"}, False)):
        cap, _, said = _step(monkeypatch, "codex", node, inner, stdout=json.dumps({"type": "item.completed", "item": {"id": "a", "type": "agent_message", "text": "OK"}}), **kw)
        [flag] = [value for value in _after(cap["args"], "-c") if value.startswith("projects=")]
        table = tomllib.loads(flag)["projects"]
        assert cap["args"][1:3] == (["exec", "resume"] if kw else ["exec", "--skip-git-repo-check"])
        assert said == [folder_trust.LEFT_OUT["ask"]] and all(entry == {"trust_level": "untrusted"} for entry in table.values())
        assert {str(at) for at in (inner, *inner.parents)} <= set(table), "위 폴더 하나라도 믿으면 거기 적힌 서버가 시작된다"
        assert os.name != "nt" or {str(inner).lower(), str(app).lower()} <= set(table)
        assert cap["stdin"].endswith("p") and (("be careful\n\neven more here" in cap["stdin"]) is heard)
    assert not (_fake_home / ".codex").exists(), "사람의 Codex 설정에 적지 않는다"


@pytest.mark.parametrize("platform", ["win32", "linux"])
@pytest.mark.parametrize("permission, sandbox", [
    ("full", "danger-full-access"),
    ("edits", None),
    ("plan", "read-only"),
])
def test_codex_fresh_and_resumed_steps_share_approval_policy_and_keep_sandbox(monkeypatch, app, platform, permission, sandbox):
    """권한 셋 × 플랫폼 둘에서 새 실행과 이어 하는 실행의 승인 정책이 같고 샌드박스는 종전 그대로다(#1874)."""
    monkeypatch.setattr(codex_cli, "sys", SimpleNamespace(platform=platform))
    expected_sandbox = ("danger-full-access" if platform == "win32" else "workspace-write") if sandbox is None else sandbox
    resumed_stdout = json.dumps({"type": "item.completed", "item": {"id": "a", "type": "agent_message", "text": "OK"}})

    for mode_node in (dict(INHERIT), {"id": "n", "harness_mode": "isolated"}):
        fresh, ok_fresh, _ = _step(monkeypatch, "codex", mode_node, app, permission=permission)
        assert ok_fresh.ok
        f_args, f_cfg = fresh["args"], _after(fresh["args"], "-c")
        if permission == "full":
            assert "--dangerously-bypass-approvals-and-sandbox" in f_args and "--sandbox" not in f_args
            assert "approval_policy=never" not in f_cfg
        else:
            assert _after(f_args, "--sandbox") == [expected_sandbox]
            assert "--dangerously-bypass-approvals-and-sandbox" not in f_args
            assert f_cfg.count("approval_policy=never") == 1

        session = {**mode_node, "memory": "session"}
        resumed, ok_resumed, _ = _step(monkeypatch, "codex", session, app, stdout=resumed_stdout, permission=permission,
                                       resume_token="11111111-2222-3333-4444-555555555555")
        assert ok_resumed.ok
        r_args, r_cfg = resumed["args"], _after(resumed["args"], "-c")
        assert r_args[1:3] == ["exec", "resume"] and "--sandbox" not in r_args and "--dangerously-bypass-approvals-and-sandbox" not in r_args
        assert f"sandbox_mode={expected_sandbox}" in r_cfg and r_cfg.count("approval_policy=never") == 1

        if mode_node["harness_mode"] == "isolated":
            for args in (f_args, r_args):
                assert "--ignore-user-config" in args and "project_doc_max_bytes=0" in _after(args, "-c")

    # 네트워크를 켠 plan 도 approval_policy=never 를 두 번 싣지 않는다
    from backend.executor.adapters.base import NETWORK_KEY
    for kw in ({}, {"stdout": resumed_stdout, "resume_token": "11111111-2222-3333-4444-555555555555"}):
        node = {**INHERIT, NETWORK_KEY: True, **({"memory": "session"} if kw else {})}
        cap, ok, _ = _step(monkeypatch, "codex", node, app, permission="plan", **kw)
        assert ok.ok and _after(cap["args"], "-c").count("approval_policy=never") == 1


@pytest.mark.parametrize("subcmd", ["exec", "e"])
def test_a_built_codex_exec_gets_never_policy_whether_the_project_is_trusted_or_not(monkeypatch, app, _fake_home, subcmd):
    """Studio 와 사람이 지은 Codex exec 줄은 프로젝트 신뢰 여부와 무관하게 승인 정책을 싣는다(#1874)."""
    plain = _fake_home / "work" / "plain"
    (plain / ".git").mkdir(parents=True)
    adapter = _built("codex", subcmd, "--sandbox", "workspace-write", "-", stdin=True)

    # 믿지 않음(ask) · 없이(without) · 믿음(trusted) · 시작할 것 없음(none)
    cap_ask, res_ask, _ = _run_built(monkeypatch, adapter, app)
    assert res_ask.ok and _after(cap_ask["args"], "-c").count("approval_policy=never") == 1
    assert any(v.startswith("projects=") for v in _after(cap_ask["args"], "-c"))

    _answer(app, False)
    cap_without, res_without, _ = _run_built(monkeypatch, adapter, app)
    assert res_without.ok and _after(cap_without["args"], "-c").count("approval_policy=never") == 1
    assert any(v.startswith("projects=") for v in _after(cap_without["args"], "-c"))

    _answer(app, True)
    cap_trusted, res_trusted, _ = _run_built(monkeypatch, adapter, app)
    assert res_trusted.ok and _after(cap_trusted["args"], "-c") == ["approval_policy=never"]

    cap_plain, res_plain, _ = _run_built(monkeypatch, adapter, plain)
    assert res_plain.ok and _after(cap_plain["args"], "-c") == ["approval_policy=never"]

    # non-flag 인자나 `--` 뒤의 문자열은 승인 플래그로 오인하지 않는다
    non_flag = _built("codex", subcmd, "--add-dir", str(plain), "-c", 'developer_instructions="use --full-auto"', "--", "--full-auto")
    cap_nf, res_nf, _ = _run_built(monkeypatch, non_flag, plain)
    assert res_nf.ok and _after(cap_nf["args"], "-c").count("approval_policy=never") == 1


@pytest.mark.parametrize("user_flags", [
    ["-c", "approval_policy=on-request"],
    ["--config", 'approval_policy="untrusted"'],
    ["--config=approval_policy=on-request"],
    ["-capproval_policy=on-request"],
    ["-c", "approval_policy.reject.sandbox_approval=true"],
    ["-c", "approvals_reviewer=user"],
    ["--approvals-reviewer", "auto-review"],
    ["--approvals-reviewer=user"],
    ["--ask-for-approval", "on-request"],
    ["--ask-for-approval=untrusted"],
    ["-a", "on-request"],
    ["-auntrusted"],
    ["--full-auto"],
    ["--approve-for-me"],
    ["--dangerously-bypass-approvals-and-sandbox"],
    ["--yolo"],
], ids=lambda v: " ".join(v))
def test_a_built_codex_keeps_the_approval_policy_the_user_wrote_in_args(monkeypatch, app, user_flags):
    """사람이 명령줄에 승인 정책·심사자·우회를 적어 두었으면 믿지 않은 프로젝트에서도 믿은 프로젝트에서도 덮어쓰지 않는다."""
    adapter = _built("codex", "exec", *user_flags, "-", stdin=True)
    for trust in (None, True):
        if trust is not None:
            _answer(app, trust)
        cap, res, _ = _run_built(monkeypatch, adapter, app)
        assert res.ok and "approval_policy=never" not in _after(cap["args"], "-c")


@pytest.mark.parametrize("toml_body", [
    'approval_policy = "on-request"\n',
    'approvals_reviewer = "user"\n',
    '[approval_policy.reject]\nsandbox_approval = true\n',
    'profile = "strict"\n[profiles.strict]\napproval_policy = "on-request"\n',
], ids=["policy", "reviewer", "granular", "profile"])
def test_a_built_codex_respects_config_toml_unless_ignore_user_config_is_set(monkeypatch, app, tmp_path, toml_body):
    """`config.toml` 에 승인 설정이 있으면 더하지 않고, `--ignore-user-config` 가 있으면 `config.toml` 을 무시하고 더한다."""
    codex_home = tmp_path / "custom-codex-home"
    _put(codex_home, "config.toml", toml_body)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    plain_exec = _built("codex", "exec", "--sandbox", "workspace-write", "-", stdin=True)
    ignored = _built("codex", "exec", "--ignore-user-config", "--sandbox", "workspace-write", "-", stdin=True)
    ignored_with_cli = _built("codex", "exec", "--ignore-user-config", "-c", "approval_policy=on-request", "-", stdin=True)

    for trust in (None, True):
        if trust is not None:
            _answer(app, trust)
        cap_cfg, res_cfg, _ = _run_built(monkeypatch, plain_exec, app)
        assert res_cfg.ok and "approval_policy=never" not in _after(cap_cfg["args"], "-c")
        cap_ign, res_ign, _ = _run_built(monkeypatch, ignored, app)
        assert res_ign.ok and _after(cap_ign["args"], "-c").count("approval_policy=never") == 1
        cap_both, res_both, _ = _run_built(monkeypatch, ignored_with_cli, app)
        assert res_both.ok and _after(cap_both["args"], "-c").count("approval_policy=never") == 0

    # 창(`screen=True`)의 on-request 는 바뀌지 않는다
    empty_home = tmp_path / "empty-codex-home"
    empty_home.mkdir()
    argv_screen, _ = external_cli.in_project("ask", "codex", ["codex", "hi"], {"CODEX_HOME": str(empty_home)}, app, screen=True)
    assert 'approval_policy="on-request"' in _after(argv_screen, "-c") and "approval_policy=never" not in _after(argv_screen, "-c")
    argv_trusted_screen, _ = external_cli.in_project("trusted", "codex", ["codex", "hi"], {"CODEX_HOME": str(empty_home)}, app, screen=True)
    assert argv_trusted_screen == ["codex", "hi"]


def test_a_built_codex_checks_layered_profile_and_ignores_unrelated_config_toml(monkeypatch, app, tmp_path):
    """고른 프로필 파일(`-p <이름>`)의 승인 설정은 존중하고, 승인과 무관한 `config.toml` 은 가로막지 않는다."""
    codex_home = tmp_path / "profile-codex-home"
    _put(codex_home, "config.toml", 'model = "gpt-5"\n[profiles.other]\napproval_policy = "on-request"\n')
    _put(codex_home, "strict.config.toml", 'approval_policy = "on-request"\n')
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    plain, res_plain, _ = _run_built(monkeypatch, _built("codex", "exec", "--sandbox", "workspace-write", "-", stdin=True), app)
    assert res_plain.ok and _after(plain["args"], "-c").count("approval_policy=never") == 1
    layered, res_layered, _ = _run_built(monkeypatch, _built("codex", "exec", "-p", "strict", "--sandbox", "workspace-write", "-", stdin=True), app)
    assert res_layered.ok and "approval_policy=never" not in _after(layered["args"], "-c")
    ignored, res_ignored, _ = _run_built(monkeypatch, _built("codex", "exec", "--ignore-user-config", "-p", "strict", "--sandbox", "workspace-write", "-", stdin=True), app)
    assert res_ignored.ok and _after(ignored["args"], "-c").count("approval_policy=never") == 1


def test_codex_is_told_about_the_repository_a_worktree_belongs_to(app):
    """worktree 는 본 저장소의 믿음을 물려받는다(0.179.0 실측)."""
    side, inner = app.parent.parent / "trees" / "side", app / ".git" / "worktrees" / "side"
    _put(inner, "commondir", "../..\n")
    _put(inner, "gitdir", f"{(side / '.git').as_posix()}\n")
    _put(side, ".git", f"gitdir: {inner.as_posix()}\n")
    [_, flag] = codex_cli.left_out_args(side)
    assert {str(side), str(app)} <= set(tomllib.loads(flag)["projects"])


@pytest.mark.parametrize("name", [name for name in LEAVES_OUT if name != "hermes"])
def test_a_step_in_a_folder_that_is_gone_does_not_start(monkeypatch, app, name):
    cap, result, said = _step(monkeypatch, name, dict(INHERIT), app / "gone")
    assert cap == {} and said == [] and not result.ok and result.error == folder_trust.NO_FOLDER


def test_the_persons_codex_settings_say_which_notes_and_how_much(app, tmp_path):
    home = tmp_path / "codex"
    _put(app, "TEAM.md", "team notes")
    _put(app, "docs/OTHER.md", "a file with a folder in its name")
    assert codex_cli.project_notes(app, home) == ""
    _put(home, "config.toml", 'project_doc_fallback_filenames = ["../private.md", 7, "docs/OTHER.md", "TEAM.md"]\n')
    assert "team notes" in codex_cli.project_notes(app, home)
    _put(home, "config.toml", 'project_doc_fallback_filenames = ["TEAM.md"]\nproject_doc_max_bytes = 4\n')
    assert "\n\nteam\n\n" in codex_cli.project_notes(app, home)
    _put(home, "config.toml", 'project_doc_fallback_filenames = ["TEAM.md"]\nproject_doc_max_bytes = 0\n')
    assert codex_cli.project_notes(app, home) == ""


def test_a_folder_name_reaches_codex_as_it_is(app):
    odd = app.parent / "it's [한글] 日本 𝒳"
    (odd / ".git").mkdir(parents=True)
    [_, flag] = codex_cli.left_out_args(odd)
    assert str(odd) in tomllib.loads(flag)["projects"]
