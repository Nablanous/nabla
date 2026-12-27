"""네이티브 팬아웃의 세 단과 상한(D130) — 벤더 CLI 가 자기 안에서 띄우는 자식 에이전트.

예전 다이얼은 "켠다" 와 "안 켠다" 둘이었고, 안 켠 상태는 꺼진 것이 아니라 **벤더 기본**이었다 — grok 과 claude 는 기본이
켜짐이다. 세 단: `off`(벤더 스위치로 끈다) · `default`(아무것도 안 보낸다) · `on`(켠다). 스위치 이름은 2026-09-28 에 이
기계에서 잰 것이다(claude 2.1.283 · codex 0.155.1 · grok 1.0.13 · kimi 2.1.1 — 끄면 자식 도구가 도구 목록에서 빠졌다).
실 서브프로세스는 안 띄운다 — 각 어댑터 네임스페이스의 `run_cli` 를 갈아끼워 argv·env 만 뜬다.
"""
from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path

import pytest

from backend import storage
from backend.availability import enrich_models
from backend.executor.adapters import claude_cli, codex_cli, fanout_controls, grok_cli, kimi_cli
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.kimi_cli import KimiCLIAdapter
from backend.schema.validator import validate_structure
from backend.single import dynamic_workflow_on, fanout_limits, native_fanout

from _paths import REPO_ROOT

CLAUDE = {"id": "claude-code", "interface": "cli", "command": "claude", "cli_model": "claude-sonnet-5",
          "efforts": ["low", "high", "xhigh"], "dynamic_workflow": {"effort": "ultracode", "requires_effort": "xhigh"}}
CODEX = {"id": "codex", "interface": "cli", "command": "codex", "cli_model": "gpt-5.6-terra",
         "dynamic_workflow": {"effort": "ultra", "native": True}}
GROK = {"id": "grok-cli", "interface": "cli", "command": "grok", "cli_model": "grok-4.7",
        "dynamic_workflow": {"effort": "workflow", "axis": "toggle"}}
KIMI = {"id": "kimi", "interface": "cli", "command": "kimi", "cli_model": "kimi-code/k3",
        "dynamic_workflow": {"effort": "swarm", "axis": "toggle"}}

_CLAUDE_JSON = json.dumps({"result": "x", "usage": {}, "session_id": "s-1"})
_GROK_JSON = json.dumps({"text": "x", "usage": {}})
_KIMI_STREAM = json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})


@pytest.fixture(autouse=True)
def _fake_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".kimi-code").mkdir(parents=True)
    (home / ".kimi-code" / "config.toml").write_text('default_model = "kimi-code/k3"\n', encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    for k in ("CODEX_HOME", "KIMI_CODE_HOME", "GROK_HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_DISABLE_WORKFLOWS",
              "GROK_SUBAGENTS", "GROK_WORKFLOWS", "GROK_SUBAGENT_SAMPLING_LIMIT", "KIMI_CODE_AGENT_SWARM_MAX_CONCURRENCY",
              "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS", "CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS",
              "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"):
        monkeypatch.delenv(k, raising=False)
    return home


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "ws"
    d.mkdir()
    return d


def _call(monkeypatch, mod, adapter, stdout, node, ws, *, lastmsg=False, **kw):
    cap: dict = {}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"], cap["env"] = list(args), dict(env)
        if lastmsg and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text("OK", encoding="utf-8")
        if "--agent-file" in args:
            cap["agent"] = Path(args[args.index("--agent-file") + 1]).read_text(encoding="utf-8")
        home = env.get("KIMI_CODE_HOME")
        if home and (Path(home) / "config.toml").is_file():
            cap["kimi_config"] = tomllib.loads((Path(home) / "config.toml").read_text(encoding="utf-8"))
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setattr(mod, "run_cli", _run)
    asyncio.run(adapter.call("PROMPT", {"id": "n", **node}, ws, **kw))
    return cap


def _values(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


# ── 판정 한 곳 ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("entry,node,mode", [
    (GROK, {}, "default"), (GROK, {"dynamic_workflow": False}, "default"), (GROK, {"dynamic_workflow": "default"}, "default"),
    (GROK, {"dynamic_workflow": True}, "on"), (GROK, {"dynamic_workflow": "on"}, "on"),
    (GROK, {"dynamic_workflow": "off"}, "off"),
    (CLAUDE, {"effort": "ultracode"}, "on"), (CLAUDE, {"effort": "high"}, "default"),
    (CLAUDE, {"dynamic_workflow": True}, "default"),                       # 강도 축 — 켜는 값은 effort 다
    (CLAUDE, {"effort": "ultracode", "dynamic_workflow": "off"}, "off"),    # 끄라는 말이 이긴다
    ({"id": "plain"}, {"dynamic_workflow": True}, "default"),               # 선언이 없는 모델
    ({"id": "plain"}, {"dynamic_workflow": "off"}, "off"),
])
def test_one_place_decides_the_level(entry, node, mode):
    assert native_fanout(entry, node) == mode
    assert dynamic_workflow_on(entry, node) is (mode == "on")


def test_the_string_off_is_not_read_as_a_truthy_toggle():
    """예전 판정은 `bool(value)` 였다 — 그대로면 "off" 가 켬으로 읽힌다."""
    assert dynamic_workflow_on(KIMI, {"dynamic_workflow": "off"}) is False


@pytest.mark.parametrize("raw,clean", [
    ({"max_concurrent": 4, "max_depth": 2}, {"max_concurrent": 4, "max_depth": 2}),
    ({"max_concurrent": 0, "max_depth": -1}, {}), ({"max_concurrent": True}, {}), ({"max_concurrent": "4"}, {}),
    ({"max_concurrent": 3, "extra": 9}, {"max_concurrent": 3}), (None, {}), ("4", {}),
])
def test_limits_are_positive_integers_or_nothing(raw, clean):
    assert fanout_limits({"fanout_limits": raw}) == clean


# ── claude ─────────────────────────────────────────────────────────────
def test_claude_off_removes_the_sub_agent_and_workflow_tools(monkeypatch, ws):
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON, {"dynamic_workflow": "off"}, ws)
    assert _values(cap["args"], "--disallowedTools") == ["Agent,Workflow"]
    assert cap["env"]["CLAUDE_CODE_DISABLE_WORKFLOWS"] == "1"
    assert "--settings" not in cap["args"]


def test_claude_off_keeps_the_effort_but_not_the_workflow_name(monkeypatch, ws):
    """강도 칸의 `ultracode` 는 그 이름이 곧 스위치다(v2.1.203+) — 끄라고 했으면 강도(xhigh)만 남긴다."""
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON,
                {"effort": "ultracode", "dynamic_workflow": "off"}, ws)
    assert _values(cap["args"], "--effort") == ["xhigh"] and "--settings" not in cap["args"]


def test_claude_default_sends_nothing(monkeypatch, ws):
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON, {"effort": "high"}, ws)
    assert "--disallowedTools" not in cap["args"] and "--allowedTools" not in cap["args"]
    assert not any(k.startswith("CLAUDE_CODE_") for k in cap["env"] if "SUBAGENT" in k or "WORKFLOW" in k)


@pytest.mark.parametrize("perm,allowed", [("full", False), ("edits", True), ("plan", False)])
def test_claude_on_allows_the_workflow_tool_only_where_it_would_be_denied(monkeypatch, ws, perm, allowed):
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON, {"effort": "ultracode"}, ws,
                permission=perm)
    assert (_values(cap["args"], "--allowedTools") == ["Workflow"]) is allowed
    assert json.loads(_values(cap["args"], "--settings")[0])["ultracode"] is True


def test_claude_limits_are_env(monkeypatch, ws):
    cap = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON,
                {"fanout_limits": {"max_concurrent": 4, "max_depth": 1}}, ws)
    env = cap["env"]
    assert env["CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"] == "4" and env["CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS"] == "4"
    assert env["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] == "1"
    off = _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON,
                {"dynamic_workflow": "off", "fanout_limits": {"max_concurrent": 4}}, ws)
    assert "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS" not in off["env"]     # 꺼진 것에 상한을 걸지 않는다


# ── codex ──────────────────────────────────────────────────────────────
def test_codex_off_and_limits_are_config_overrides(monkeypatch, ws):
    off = _call(monkeypatch, codex_cli, CodexCLIAdapter(CODEX), "", {"dynamic_workflow": "off"}, ws, lastmsg=True)
    assert "agents.enabled=false" in _values(off["args"], "-c")
    capped = _call(monkeypatch, codex_cli, CodexCLIAdapter(CODEX), "",
                   {"fanout_limits": {"max_concurrent": 3, "max_depth": 2}}, ws, lastmsg=True)
    sent = _values(capped["args"], "-c")
    assert "agents.max_concurrent_threads_per_session=3" in sent and "agents.max_depth=2" in sent
    plain = _call(monkeypatch, codex_cli, CodexCLIAdapter(CODEX), "", {}, ws, lastmsg=True)
    assert not any(v.startswith("agents.") for v in _values(plain["args"], "-c"))


# ── grok ───────────────────────────────────────────────────────────────
def test_grok_off_uses_every_switch(monkeypatch, ws):
    cap = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, {"dynamic_workflow": "off"}, ws)
    assert cap["args"].count("--no-subagents") == 1 and "--rules" not in cap["args"]
    assert cap["env"]["GROK_SUBAGENTS"] == "0" and cap["env"]["GROK_WORKFLOWS"] == "0"


def test_grok_off_in_plan_does_not_repeat_the_flag(monkeypatch, ws):
    cap = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, {"dynamic_workflow": "off"}, ws,
                permission="plan")
    assert cap["args"].count("--no-subagents") == 1


def test_grok_default_leaves_the_vendor_default(monkeypatch, ws):
    cap = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, {}, ws)
    assert "--no-subagents" not in cap["args"] and "--rules" not in cap["args"]
    assert "GROK_SUBAGENTS" not in cap["env"] and "GROK_WORKFLOWS" not in cap["env"]


def test_grok_on_with_a_cap(monkeypatch, ws):
    cap = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON,
                {"dynamic_workflow": True, "fanout_limits": {"max_concurrent": 6, "max_depth": 2}}, ws)
    assert "--rules" in cap["args"] and cap["env"]["GROK_SUBAGENT_SAMPLING_LIMIT"] == "6"


# ── kimi ───────────────────────────────────────────────────────────────
def test_kimi_off_removes_the_two_spawning_tools(monkeypatch, ws):
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, {"dynamic_workflow": "off"}, ws)
    assert cap["kimi_config"]["tools"] == {"disabled": ["Agent", "AgentSwarm"]}
    assert "disallowedTools:\n  - Agent\n  - AgentSwarm\n" in cap["agent"] and "\ntools:" not in cap["agent"]
    assert "${base_prompt}" in cap["agent"]
    assert "Swarm Mode" not in _values(cap["args"], "-p")[0]


def test_kimi_on_injects_the_swarm_reminder_and_the_cap(monkeypatch, ws):
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM,
                {"dynamic_workflow": "on", "fanout_limits": {"max_concurrent": 8}}, ws)
    assert _values(cap["args"], "-p")[0].startswith("## Swarm Mode")
    assert cap["env"]["KIMI_CODE_AGENT_SWARM_MAX_CONCURRENCY"] == "8"
    assert "--agent-file" not in cap["args"] and "tools" not in cap["kimi_config"]


def test_kimi_plan_never_swarms(monkeypatch, ws):
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, {"dynamic_workflow": True}, ws,
                permission="plan")
    assert "Swarm Mode" not in _values(cap["args"], "-p")[0]
    assert "Agent" not in cap["kimi_config"]["tools"]["enabled"]


# ── 선언 · 카탈로그 · 검증기 ───────────────────────────────────────────
@pytest.mark.parametrize("entry,controls", [
    (CLAUDE, ("off", "max_concurrent", "max_depth")), (CODEX, ("off", "max_concurrent", "max_depth")),
    (GROK, ("off", "max_concurrent")), (KIMI, ("off", "max_concurrent")),
    ({"id": "antigravity", "command": "agy"}, ()),
    ({"id": "hermes", "adapter": "external", "command": "hermes", "cli": {"args": ["-z", "{prompt}"]}}, ()),
    ({"id": "deepseek-api", "interface": "api", "api": {"format": "openai_compat"}}, ()),
    ({"id": "x", "command": "no-such-cli"}, ()),
])
def test_each_adapter_says_what_it_can_enforce(entry, controls):
    assert fanout_controls(entry) == controls


def test_the_catalog_carries_the_controls_but_never_saves_them():
    rows = {m["id"]: m for m in enrich_models(json.loads(
        (REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8")))}
    assert rows["grok-cli"]["fanout_controls"] == ["off", "max_concurrent"]
    assert rows["deepseek-api"]["fanout_controls"] == []
    saved = storage._model_defaults({**rows["grok-cli"], "id": "mine"})
    assert "fanout_controls" not in saved


def _struct(model_id, **node):
    return {"meta": {"id": "t", "name": "t", "status": "draft"},
            "graph": {"nodes": [{"id": "a", "model": {"id": model_id}, "role_prompt": "x", **node}],
                      "final_output": "a"},
            "policy": {}}


def _check(model_id, **node):
    return validate_structure(_struct(model_id, **node), registry_dir=REPO_ROOT / "registry")


@pytest.mark.parametrize("value", [True, False, "on", "default", "off"])
def test_the_schema_accepts_the_three_levels_and_the_old_booleans(value):
    assert _check("grok-cli", dynamic_workflow=value).valid


@pytest.mark.parametrize("node", [
    {"dynamic_workflow": "bogus"}, {"dynamic_workflow": 1}, {"fanout_limits": {"max_concurrent": 0}},
    {"fanout_limits": {"max_concurrent": 257}}, {"fanout_limits": {"max_depth": 9}},
    {"fanout_limits": {"max_agents": 3}}, {"fanout_limits": 4},
])
def test_the_schema_rejects_values_the_adapters_would_drop(node):
    assert not _check("grok-cli", **node).valid


@pytest.mark.parametrize("model_id,node,needle", [
    ("antigravity", {"dynamic_workflow": "off"}, "cannot be switched off"),
    ("hermes", {"dynamic_workflow": "off"}, "cannot be switched off"),
    ("grok-cli", {"fanout_limits": {"max_concurrent": 2, "max_depth": 2}}, "fan-out limit max_depth is not enforced"),
    ("claude-code", {"dynamic_workflow": True}, "pick reasoning effort 'ultracode' instead"),
    ("deepseek-api", {"dynamic_workflow": "on"}, "this model has no such mode"),
])
def test_the_validator_says_when_a_setting_has_nowhere_to_go(model_id, node, needle):
    res = _check(model_id, **node)
    assert res.valid and any(needle in w for w in res.warnings), res.warnings


@pytest.mark.parametrize("model_id,node", [
    ("grok-cli", {"dynamic_workflow": "off"}), ("grok-cli", {"dynamic_workflow": True}),
    ("claude-code", {"dynamic_workflow": "off", "fanout_limits": {"max_depth": 2}}),      # 꺼진 것의 상한은 말하지 않는다
    ("codex", {"fanout_limits": {"max_concurrent": 2, "max_depth": 1}}), ("kimi", {"fanout_limits": {"max_concurrent": 2}}),
    # API 모델에는 자식을 띄울 CLI 가 없다 — 끄라는 말은 이미 참이고 상한은 걸 대상이 없다(거짓 경보를 내지 않는다)
    ("deepseek-api", {"dynamic_workflow": "off"}), ("claude-api", {"fanout_limits": {"max_concurrent": 2}}),
])
def test_the_validator_is_quiet_when_the_adapter_can_do_it(model_id, node):
    res = _check(model_id, **node)
    assert res.valid and not [w for w in res.warnings if "fan-out" in w or "dynamic workflow" in w], res.warnings


def test_a_block_cannot_carry_limits():
    """조직·패턴 블록에는 돌릴 CLI 가 없다 — 에이전트 노드의 칸이다."""
    from backend.schema.validator import _AGENT_ONLY_FIELDS

    assert "fanout_limits" in _AGENT_ONLY_FIELDS
