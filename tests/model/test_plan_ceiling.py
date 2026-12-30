"""plan 의 천장(D130) — 읽기 전용으로 시킨 노드가 벤더의 빈틈으로 쓰지 못하게 어댑터가 거는 것.

벤더마다 plan 이 새는 자리가 달랐다(2026-09-28 조사·실측):
  - claude  plan 모드의 셸 명령을 auto 분류기가 통과시킬 수 있다(`useAutoModeDuringPlan`, 기본 켜짐)
  - grok    `--permission-mode plan` 은 호환용 값이고, plan 모드는 셸 리다이렉션과 자식의 편집을 안 본다
  - kimi    `-p` 가 `--plan` 을 거부해 프롬프트 꼬리뿐이었다(print 모드는 auto)
실 서브프로세스는 안 띄운다 — 각 어댑터 네임스페이스의 `run_cli` 를 갈아끼워 argv·env 만 뜬다.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tomllib
from pathlib import Path

import pytest

from backend.executor.adapters import claude_cli, grok_cli, kimi_cli, permission_enforcement
from backend.executor.adapters.base import PERMISSIONS
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.kimi_cli import KimiCLIAdapter
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT

CLAUDE = {"id": "claude-code", "interface": "cli", "command": "claude", "cli_model": "claude-sonnet-5",
          "efforts": ["low", "high", "xhigh"], "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh"}}
GROK = {"id": "grok-cli", "interface": "cli", "command": "grok", "cli_model": "grok-4.7",
        "dynamic_workflow": {"effort": "workflow", "axis": "toggle"}}
KIMI = {"id": "kimi", "interface": "cli", "command": "kimi", "cli_model": "kimi-code/k3"}

_CLAUDE_JSON = json.dumps({"result": "x", "usage": {}, "session_id": "s-1"})
_GROK_JSON = json.dumps({"text": "x", "usage": {}})
_KIMI_STREAM = json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})
_REAL_KIMI_CONFIG = 'default_model = "kimi-code/k3"\n\n[tools]\ndisabled = ["Read"]\n\n[models."kimi-code/k3"]\nprovider = "kimi"\n'


@pytest.fixture(autouse=True)
def _fake_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".kimi-code").mkdir(parents=True)
    (home / ".kimi-code" / "config.toml").write_text(_REAL_KIMI_CONFIG, encoding="utf-8")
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


def _call(monkeypatch, mod, adapter, stdout, node, ws, *, keep=(), **kw):
    """어댑터를 한 번 부르고 argv·env 와, 호출 **도중**에만 있는 파일의 내용을 돌려준다(kimi 의 호출별 홈은 끝나면 지워진다)."""
    cap: dict = {"files": {}}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"], cap["env"] = list(args), dict(env)
        for flag in keep:
            if flag in args:
                path = Path(args[args.index(flag) + 1])
                cap["files"][flag] = path.read_text(encoding="utf-8")
        home = env.get("KIMI_CODE_HOME")
        if home and (Path(home) / "config.toml").is_file():
            cap["kimi_config"] = (Path(home) / "config.toml").read_text(encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setattr(mod, "run_cli", _run)
    cap["result"] = asyncio.run(adapter.call("p", node, ws, **kw))
    return cap


def _value(args, flag):
    return args[args.index(flag) + 1]


# ── claude ─────────────────────────────────────────────────────────────
def test_claude_plan_turns_off_the_classifier_path(monkeypatch, ws):
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON, {"id": "n"}, ws, permission="plan")
    assert json.loads(_value(cap["args"], "--settings")) == {"useAutoModeDuringPlan": False}
    assert _value(cap["args"], "--permission-mode") == "plan"


@pytest.mark.parametrize("perm", ["full", "edits"])
def test_claude_sends_no_settings_outside_plan(monkeypatch, ws, perm):
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON, {"id": "n"}, ws, permission=perm)
    assert "--settings" not in cap["args"]


def test_claude_plan_and_ultracode_share_one_settings_flag(monkeypatch, ws):
    """`--settings` 를 두 번 보내면 뒤의 것이 앞의 것을 덮는지 합치는지 벤더가 정한다 — 한 JSON 으로 보낸다."""
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON,
                {"id": "n", "effort": "ultracode"}, ws, permission="plan")
    assert cap["args"].count("--settings") == 1
    assert json.loads(_value(cap["args"], "--settings")) == {"useAutoModeDuringPlan": False, "ultracode": True}


def test_claude_inherit_nodes_get_the_same_ceiling(monkeypatch, ws):
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON,
                {"id": "n", "harness_mode": "inherit"}, ws, permission="plan")
    assert json.loads(Path(_value(cap["args"], "--settings")).read_text(encoding="utf-8"))["useAutoModeDuringPlan"] is False


# ── grok ───────────────────────────────────────────────────────────────
def test_grok_plan_removes_every_tool_that_writes(monkeypatch, ws):
    cap = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, {"id": "n"}, ws, permission="plan")
    a = cap["args"]
    allowed = set(_value(a, "--tools").split(","))
    assert allowed == {"read_file", "grep", "list_dir", "web_search", "web_fetch"}
    # 셸·쓰기·자식·MCP 메타 도구는 허용 목록에 없다(2026-09-28 스트림 init 줄의 이름)
    assert not allowed & {"run_terminal_command", "write", "search_replace", "spawn_subagent", "workflow",
                          "use_tool", "search_tool"}
    assert set(_value(a, "--disallowed-tools").split(",")) == {"Agent", "use_tool", "search_tool"}
    assert "--no-subagents" in a
    assert _value(a, "--permission-mode") == "plan"


@pytest.mark.parametrize("perm", ["full", "edits"])
def test_grok_keeps_its_tools_outside_plan(monkeypatch, ws, perm):
    cap = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, {"id": "n"}, ws, permission=perm)
    for flag in ("--tools", "--disallowed-tools", "--no-subagents"):
        assert flag not in cap["args"], (perm, flag)


def test_grok_plan_does_not_ask_for_a_workflow(monkeypatch, ws):
    """워크플로의 자식은 파일을 고칠 수 있다 — plan 에서는 오케스트레이션 지시를 얹지 않는다."""
    node = {"id": "n", "dynamic_workflow": True}
    plan = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, node, ws, permission="plan")
    full = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, node, ws, permission="full")
    assert "--rules" not in plan["args"] and "--rules" in full["args"]


def test_grok_inherit_nodes_get_the_same_ceiling(monkeypatch, ws):
    cap = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON,
                {"id": "n", "harness_mode": "inherit"}, ws, permission="plan")
    assert "--tools" in cap["args"] and "use_tool" in _value(cap["args"], "--disallowed-tools")


# ── kimi ───────────────────────────────────────────────────────────────
def test_kimi_plan_binds_a_read_only_agent_and_a_global_allowlist(monkeypatch, ws):
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, {"id": "n"}, ws,
                permission="plan", keep=("--agent-file",))
    agent = cap["files"]["--agent-file"]
    head = agent.split("---")[1]
    tools = [ln.strip()[2:] for ln in head.splitlines() if ln.strip().startswith("- ")]
    assert tools == list(kimi_cli._PLAN_TOOLS)
    assert not set(tools) & {"Write", "Edit", "Bash", "Agent", "AgentSwarm", "Skill"}
    assert "${base_prompt}" in agent, "기본 시스템 프롬프트를 그대로 둔다 — 도구만 줄인다"
    # 격리 홈의 설정 — 사용자의 [tools] 는 걷고 허용 목록을 쓴다(같은 표가 둘이면 기동이 안 된다)
    conf = tomllib.loads(cap["kimi_config"])
    assert conf["tools"] == {"enabled": list(kimi_cli._PLAN_TOOLS)}
    assert conf["default_model"] == "kimi-code/k3"


@pytest.mark.parametrize("perm", ["full", "edits"])
def test_kimi_changes_nothing_outside_plan(monkeypatch, ws, perm):
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, {"id": "n"}, ws, permission=perm)
    assert "--agent-file" not in cap["args"]
    assert tomllib.loads(cap["kimi_config"])["tools"] == {"disabled": ["Read"]}    # 사용자의 것 그대로


def test_kimi_does_not_send_the_agent_file_with_a_resumed_session(monkeypatch, ws):
    """`--agent-file` 은 `-S` 와 같이 못 쓴다(기동 거부). 재개한 세션은 설정의 전역 허용 목록이 막는다."""
    entry = {**KIMI, "supports_session": True}
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(entry), _KIMI_STREAM, {"id": "n", "memory": "session"}, ws,
                permission="plan", resume_token="session_abc")
    assert "-S" in cap["args"] and "--agent-file" not in cap["args"]
    assert tomllib.loads(cap["kimi_config"])["tools"] == {"enabled": list(kimi_cli._PLAN_TOOLS)}


def test_kimi_inherit_plan_writes_nothing_the_user_owns(monkeypatch, ws, tmp_path, _fake_home):
    """상속 모드의 에이전트 파일은 임시 폴더에 있다가 호출과 함께 사라진다 — 실홈·작업 폴더·산출물 폴더에 남는 것이 없다
    (산출물 폴더에 두면 그 파일이 노드의 산출물로 잡힌다)."""
    art = tmp_path / "artifacts"
    art.mkdir()
    monkeypatch.setattr(kimi_cli.tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    before = (_fake_home / ".kimi-code" / "config.toml").read_text(encoding="utf-8")
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, {"id": "n", "harness_mode": "inherit"},
                ws, permission="plan", artifacts_dir=art, keep=("--agent-file",))
    agent = Path(_value(cap["args"], "--agent-file"))
    assert "${base_prompt}" in cap["files"]["--agent-file"], "호출 도중에는 파일이 있었다"
    assert agent.parent.parent == tmp_path / "tmp"
    assert not agent.parent.exists(), "호출이 끝나면 폴더째 없다"
    assert list(art.iterdir()) == [] and list(ws.iterdir()) == []
    assert (_fake_home / ".kimi-code" / "config.toml").read_text(encoding="utf-8") == before
    assert sorted(p.name for p in (_fake_home / ".kimi-code").iterdir()) == ["config.toml"]


# ── 단마다의 선언과 검증기의 경고 ─────────────────────────────────────
@pytest.mark.parametrize("entry,expected", [
    (CLAUDE, {"full": "enforced", "edits": "enforced", "plan": "enforced"}),
    (GROK, {"full": "enforced", "edits": "enforced", "plan": "enforced"}),
    (KIMI, {"full": "enforced", "edits": "prompt-only", "plan": "enforced"}),
    ({"id": "codex", "command": "codex"},
     {"full": "enforced", "edits": "partial" if sys.platform == "win32" else "enforced", "plan": "enforced"}),
    ({"id": "hermes", "adapter": "external", "command": "hermes", "cli": {"args": ["-z", "{prompt}"]}},
     {"full": "enforced", "edits": "prompt-only", "plan": "prompt-only"}),     # Full 은 카탈로그의 승인 우회 플래그(`external_cli.full_flags`)
    ({"id": "local-tool", "adapter": "external", "command": "local-tool", "cli": {"args": ["{prompt}"]}},
     {"full": "prompt-only", "edits": "prompt-only", "plan": "prompt-only"}),   # 카탈로그에 없는 명령은 넘길 플래그가 없다
    ({"id": "deepseek-api", "interface": "api", "api": {"format": "openai_compat"}},
     {"full": "n/a", "edits": "n/a", "plan": "n/a"}),
])
def test_each_permission_level_says_how_it_is_enforced(entry, expected):
    assert {p: permission_enforcement(entry, p) for p in PERMISSIONS} == expected


def test_an_entry_without_an_adapter_has_no_enforcement():
    assert permission_enforcement({"id": "x", "command": "no-such-cli"}, "plan") is None


def _struct(model_id, permission):
    return {"meta": {"id": "t", "name": "t", "status": "draft"},
            "graph": {"nodes": [{"id": "a", "model": {"id": model_id}, "role_prompt": "x",
                                 "permission": permission}], "final_output": "a"},
            "policy": {}}


@pytest.mark.parametrize("model_id,permission,warns", [
    ("kimi", "plan", False),        # 도구 허용 목록으로 건다
    ("kimi", "edits", True),        # 프롬프트 꼬리뿐이다
    ("claude-code", "plan", False),
    ("grok-cli", "plan", False),
])
def test_the_validator_warns_per_level(model_id, permission, warns):
    res = validate_structure(_struct(model_id, permission), registry_dir=REPO_ROOT / "registry")
    said = [w for w in res.warnings if "is only a request" in w]
    assert bool(said) is warns, res.warnings
