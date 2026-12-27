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
from pathlib import Path

import pytest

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
                        "model_args": ["-m", "{model}"], "output": "text"}}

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
    """(이름, 모듈, 어댑터, stdout, lastmsg) — 벤더 다섯 + external(hermes)."""
    return [
        ("claude", claude_cli, ClaudeCLIAdapter(CLAUDE_ENTRY), _CLAUDE_JSON, False),
        ("codex", codex_cli, CodexCLIAdapter(CODEX_ENTRY), "", True),
        ("kimi", kimi_cli, KimiCLIAdapter(KIMI_ENTRY), _KIMI_STREAM, False),
        ("grok", grok_cli, GrokCLIAdapter(GROK_ENTRY), _GROK_JSON, False),
        ("agy", antigravity_cli, AntigravityCLIAdapter(AGY_ENTRY), "answer", False),
        ("hermes", external_cli, ExternalCLIAdapter(HERMES_ENTRY), "answer", False),
    ]


def _call(monkeypatch, name, mod, adapter, stdout, lastmsg, node, ws, **kw):
    cap: dict = {}
    monkeypatch.setattr(mod, "run_cli", _cap(cap, stdout=stdout, write_lastmsg=lastmsg))
    asyncio.run(adapter.call("p", node, ws, **kw))
    return cap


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

    def norm(cap, ws_):
        args = [x.replace(str(ws_), "<ws>") for x in cap["args"]]
        # kimi 는 호출별 홈 이름에 난수가 든다 — 그 자리만 지운다. codex 도 artifacts 폴더가 없으면
        # `-o` 를 임시 폴더의 일회용 파일로 받는다(A-6) — 그 이름의 난수만 지운다.
        args = ["<call-home>" if "kimi-code-home" in x else x for x in args]
        args = ["<codex-last>" if "nabla-codex-last-" in x else x for x in args]
        env = {k: ("<call-home>" if "kimi-code-home" in v else v) for k, v in cap["env"].items()}
        return args, env

    assert norm(a, ws_a) == norm(b, ws_b)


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
