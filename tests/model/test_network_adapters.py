"""조사 모드(D400)와 노드의 네트워크 요청(D402)이 벤더 CLI 에 닿는 모양 — 어댑터마다 플래그 매핑(D403).

값은 전부 이 기계에서 잰 것이다(2026-10-19 — codex-cli 0.163.0 · claude 2.1.302 · grok 1.0.13 · agy 1.3.4 · kimi): 받아들여지는지는 `--help` · `--strict-config` ·
`codex debug prompt-input`(모델에게 보이는 샌드박스 문장)으로, 먹는지는 실제 호출로 쟀다(codex 읽기 전용 + 호스팅 웹 열람이 example.com 을 열고 파일 쓰기는 정책에
막혔다; `web_search=disabled` 면 열람이 막혔다; claude 는 `--tools` 에 없는 도구가 모델에 안 보여 파일을 지우고 만들라는 말에 도구가 없다고 답했다).
실 서브프로세스·네트워크는 없다 — 각 어댑터 네임스페이스의 `run_cli` 를 갈아끼워 argv·env·에이전트 파일만 뜬다.

잠그는 것:
  ① claude — 조사 모드는 plan 모드가 아니라 `dontAsk` + `--tools` 허용 목록이고 웹 도구는 요청이 허용일 때만 목록에 든다; plan·edits·full 의 허용/차단은 허락/제거
  ② codex — 읽기 전용 + 네트워크는 `--sandbox read-only` 를 지키면서 권한 프로필(`network.enabled`)과 `web_search=live`; 차단은 `web_search=disabled`; 재개 경로도 같다
  ③ kimi · grok — plan 의 도구 허용 목록에서 웹 도구를 넣고 뺀다(셸이 없다); edits·full 의 차단은 웹 도구만 뺀다(partial)
  ④ agy · external — 스위치가 없다: 읽기 전용은 `--mode plan` 으로 지키고 네트워크는 prompt-only; API 는 n/a
  ⑤ ACP — 에이전트가 물을 때만 `fetch` 를 거절한다(부분 강제)
  ⑥ 모르는 값은 넓히지 않는다: 표지가 없으면 plan 그대로, `_research` 는 plan 이 아니면 무시, 조사 모드는 네트워크 키가 없어도 웹 도구가 목록에 없다
"""
from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path

import pytest

from backend.executor.adapters import antigravity_cli, claude_cli, codex_cli, grok_cli, kimi_cli, network_enforcement
from backend.executor.adapters.acp_cli import decide
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter
from backend.executor.adapters.base import NETWORK_KEY, RESEARCH_KEY, AdapterResult, network_of, research_of
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.kimi_cli import KimiCLIAdapter

CLAUDE = {"id": "claude-code", "interface": "cli", "command": "claude", "cli_model": "claude-sonnet-5"}
CODEX = {"id": "codex", "interface": "cli", "command": "codex", "cli_model": "gpt-5.6-terra"}
GROK = {"id": "grok-cli", "interface": "cli", "command": "grok", "cli_model": "grok-4.7"}
KIMI = {"id": "kimi", "interface": "cli", "command": "kimi", "cli_model": "kimi-code/k3"}
AGY = {"id": "antigravity", "interface": "cli", "command": "agy"}

_CLAUDE_JSON = json.dumps({"result": "x", "usage": {}, "session_id": "s-1"})
_GROK_JSON = json.dumps({"text": "x", "usage": {}})
_KIMI_STREAM = json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})
_RESEARCH = {RESEARCH_KEY: True}


@pytest.fixture(autouse=True)
def _fake_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".kimi-code").mkdir(parents=True)
    (home / ".kimi-code" / "config.toml").write_text('default_model = "kimi-code/k3"\n', encoding="utf-8")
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


def _sub(seq, want):
    return any(seq[i:i + len(want)] == want for i in range(len(seq)))


def _claude(monkeypatch, ws, node, permission):
    return _call(monkeypatch, claude_cli, ClaudeCLIAdapter(CLAUDE), _CLAUDE_JSON, node, ws, permission=permission)["args"]


# ── 표지 읽기 ────────────────────────────────────────────────────────
def test_markers_are_read_only_when_they_are_the_right_type():
    assert network_of({NETWORK_KEY: True}) is True and network_of({NETWORK_KEY: False}) is False
    assert network_of({}) is None and network_of({NETWORK_KEY: "true"}) is None and network_of({NETWORK_KEY: 1}) is None
    assert research_of(_RESEARCH) is True and research_of({RESEARCH_KEY: "yes"}) is False and research_of({}) is False


# ── ① claude ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("network, tools", [
    (True, "Read,Glob,Grep,WebSearch,WebFetch"),
    (False, "Read,Glob,Grep"),
    (None, "Read,Glob,Grep"),                 # 요청이 없어도 — 조사 모드의 기본은 차단이라 웹 도구가 목록에 없다
])
def test_claude_research_is_a_tool_allowlist_not_plan_mode(monkeypatch, ws, network, tools):
    node = {**_RESEARCH, **({NETWORK_KEY: network} if network is not None else {})}
    args = _claude(monkeypatch, ws, node, "plan")
    assert _sub(args, ["--permission-mode", "dontAsk"]) and "plan" not in _values(args, "--permission-mode")
    assert _values(args, "--tools") == [tools]
    assert "--dangerously-skip-permissions" not in args
    if network:
        assert _values(args, "--allowedTools") == ["WebSearch,WebFetch"]
    else:
        assert "--allowedTools" not in args and "--disallowedTools" not in args
    # 격리 모드의 차단 셋(불변식 7)은 조사 모드에서도 그대로다
    assert "--strict-mcp-config" in args and "--disable-slash-commands" in args
    assert _sub(args, ["--setting-sources", "user"])


def test_claude_research_drops_the_plan_only_setting(monkeypatch, ws):
    """`useAutoModeDuringPlan` 은 plan 모드의 셸 심사를 끄는 설정이다 — plan 모드가 아닌 조사 모드에는 뜻이 없다."""
    research = _claude(monkeypatch, ws, _RESEARCH, "plan")
    plan = _claude(monkeypatch, ws, {}, "plan")
    assert "--settings" not in research
    assert json.loads(_values(plan, "--settings")[0]) == {"useAutoModeDuringPlan": False}


@pytest.mark.parametrize("network", [True, False, None])
def test_claude_plan_without_the_marker_stays_plan_mode(monkeypatch, ws, network):
    node = {NETWORK_KEY: network} if network is not None else {}
    args = _claude(monkeypatch, ws, node, "plan")
    assert _sub(args, ["--permission-mode", "plan"]) and "--tools" not in args
    if network is True:
        assert _values(args, "--allowedTools") == ["WebSearch,WebFetch"] and "--disallowedTools" not in args
    elif network is False:
        assert _values(args, "--disallowedTools") == ["WebSearch,WebFetch"] and "--allowedTools" not in args
    else:
        assert "--allowedTools" not in args and "--disallowedTools" not in args


@pytest.mark.parametrize("permission", ["edits", "full"])
def test_a_stray_research_marker_never_changes_a_wider_permission(monkeypatch, ws, permission):
    """표지는 plan 에만 뜻이 있다 — 어댑터에 edits·full 이 내려온 호출은 표지가 붙어도 종전 플래그다(좁히지도 넓히지도 않는다)."""
    plain = _claude(monkeypatch, ws, {}, permission)
    marked = _claude(monkeypatch, ws, _RESEARCH, permission)
    assert marked == plain and "--tools" not in marked


@pytest.mark.parametrize("permission, network, allowed, disallowed", [
    ("edits", True, "WebSearch,WebFetch", None),      # acceptEdits 는 웹 도구 승인을 물어야 하는데 `-p` 에는 사람이 없다 — 이름을 허락한다
    ("edits", False, None, "WebSearch,WebFetch"),
    ("edits", None, None, None),
    ("full", True, None, None),                       # full 은 이미 돈다
    ("full", False, None, "WebSearch,WebFetch"),      # 셸의 curl 은 못 막는다(partial) — 웹 도구만 목록에서 뺀다
    ("full", None, None, None),
])
def test_claude_network_on_the_wider_permissions(monkeypatch, ws, permission, network, allowed, disallowed):
    node = {NETWORK_KEY: network} if network is not None else {}
    args = _claude(monkeypatch, ws, node, permission)
    assert (_values(args, "--allowedTools") or [None])[0] == allowed
    assert (_values(args, "--disallowedTools") or [None])[0] == disallowed


def test_claude_fanout_off_and_network_deny_share_one_disallow_flag(monkeypatch, ws):
    args = _claude(monkeypatch, ws, {"dynamic_workflow": "off", NETWORK_KEY: False}, "edits")
    flags = _values(args, "--disallowedTools")
    assert len(flags) == 1 and set(flags[0].split(",")) == {"Agent", "Workflow", "WebSearch", "WebFetch"}   # 한 플래그 — 순서는 뜻이 없다
    # 요청이 없으면 종전 그대로 — 기존 시험이 잠근 값이다
    assert _values(_claude(monkeypatch, ws, {"dynamic_workflow": "off"}, "edits"), "--disallowedTools") == ["Agent,Workflow"]


def test_claude_network_allow_keeps_the_memory_tools_allowed_too(monkeypatch, ws):
    memory = {"name": "nabla-memory", "command": "python", "args": [], "env": {"NABLA_MEMORY_ACCESS": "read"}}
    args = _claude(monkeypatch, ws, {**_RESEARCH, NETWORK_KEY: True, "_memory_mcp": memory}, "plan")
    allowed = _values(args, "--allowedTools")[0].split(",")
    assert "WebSearch" in allowed and "WebFetch" in allowed and any(t.startswith("mcp__nabla-memory__") for t in allowed)


# ── ② codex ──────────────────────────────────────────────────────────
PROFILE = ["default_permissions=nabla_net", "permissions.nabla_net.extends=:read-only",
           "permissions.nabla_net.network.enabled=true"]


def _codex(monkeypatch, ws, node, permission, **kw):
    return _call(monkeypatch, codex_cli, CodexCLIAdapter(CODEX), "", node, ws, lastmsg=True, permission=permission, **kw)["args"]


def test_codex_read_only_network_allow_keeps_the_sandbox_and_adds_the_profile(monkeypatch, ws):
    args = _codex(monkeypatch, ws, {NETWORK_KEY: True}, "plan")
    assert _sub(args, ["--sandbox", "read-only"]) and "--dangerously-bypass-approvals-and-sandbox" not in args
    sent = _values(args, "-c")
    assert "web_search=live" in sent and all(p in sent for p in PROFILE) and sent.count("approval_policy=never") == 1
    assert "danger-full-access" not in args and "workspace-write" not in args       # 넓히지 않는다


def test_codex_read_only_network_deny_turns_the_hosted_search_off(monkeypatch, ws):
    args = _codex(monkeypatch, ws, {NETWORK_KEY: False}, "plan")
    sent = _values(args, "-c")
    assert _sub(args, ["--sandbox", "read-only"]) and "web_search=disabled" in sent and sent.count("approval_policy=never") == 1
    assert not any(p in sent for p in PROFILE) and "web_search=live" not in sent


def test_codex_without_a_request_adds_nothing(monkeypatch, ws):
    sent = _values(_codex(monkeypatch, ws, {}, "plan"), "-c")
    assert not any(v.startswith(("web_search", "default_permissions", "permissions.")) for v in sent)
    assert not any(v.startswith("sandbox_workspace_write") for v in sent)


def test_codex_flags_carry_no_quotes_for_the_windows_cmd_shim():
    """따옴표 든 인자는 못 펴는 Windows cmd shim 이 거부한다(D117) — 값은 따옴표 없이 쓰고 codex 가 글 그대로 읽는다(`-c` 설명)."""
    for permission, network in ((p, n) for p in ("plan", "edits", "full") for n in (True, False)):
        assert not any('"' in a or "'" in a for a in codex_cli._network_flags(permission, network)), (permission, network)


def test_codex_resume_path_gets_the_same_overrides_and_no_sandbox_flag(monkeypatch, ws):
    """`codex exec resume` 는 `--sandbox` 를 안 받는다 — 설정 덮어쓰기(`-c sandbox_mode=…`)로 같은 뜻을 보낸다. 네트워크도 `-c` 라 같은 길이다."""
    node = {NETWORK_KEY: True, "memory": "session"}
    args = _call(monkeypatch, codex_cli, CodexCLIAdapter({**CODEX, "supports_session": True}), "", node, ws, lastmsg=True,
                 permission="plan", resume_token="thread-1")["args"]
    assert args[1:3] == ["exec", "resume"] and "--sandbox" not in args
    sent = _values(args, "-c")
    assert "sandbox_mode=read-only" in sent and "web_search=live" in sent and all(p in sent for p in PROFILE) and sent.count("approval_policy=never") == 1


@pytest.mark.parametrize("platform, permission, network, want, absent", [
    ("linux", "edits", True, ["web_search=live", "sandbox_workspace_write.network_access=true"], []),
    ("linux", "edits", False, ["web_search=disabled", "sandbox_workspace_write.network_access=false"], []),
    # Windows 의 edits 는 danger-full-access 라 샌드박스 설정이 뜻이 없다(셸이 막혀서, 어댑터의 `_perm_args`)
    ("win32", "edits", True, ["web_search=live"], ["sandbox_workspace_write.network_access=true"]),
    ("win32", "edits", False, ["web_search=disabled"], ["sandbox_workspace_write.network_access=false"]),
    ("linux", "full", True, ["web_search=live"], ["sandbox_workspace_write.network_access=true"]),
    ("linux", "full", False, ["web_search=disabled"], ["sandbox_workspace_write.network_access=false"]),
])
def test_codex_network_on_the_wider_permissions(monkeypatch, platform, permission, network, want, absent):
    import types

    monkeypatch.setattr(codex_cli, "sys", types.SimpleNamespace(platform=platform))
    flags = codex_cli._network_flags(permission, network)
    sent = [flags[i + 1] for i, a in enumerate(flags) if a == "-c"]
    assert all(w in sent for w in want) and not any(a in sent for a in absent)
    assert not any(p in sent for p in PROFILE)          # 권한 프로필은 읽기 전용에서만


# ── ③ kimi · grok ────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", ["isolated", "inherit"])
def test_kimi_default_selection(monkeypatch, ws, mode):
    from backend import default_model
    from _models import load_models

    catalog = {m["id"]: m for m in load_models()}
    node = {"model": {"id": "kimi"}, "harness_mode": mode}
    default_model.fill(node, {"engine": {"model_id": "kimi"}}, catalog)
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(catalog["kimi"]), _KIMI_STREAM, node, ws)
    expected = "kimi-code/k3" if mode == "inherit" else "kimi-code/k3.2-flash"
    assert _values(cap["args"], "-m") == [expected]
    assert cap["env"].get("KIMI_MODEL_THINKING_EFFORT") == ("high" if mode == "inherit" else None)


@pytest.mark.parametrize("permission, restrictions, key, tool", [
    ("plan", {}, "enabled", "Read"),
    ("edits", {NETWORK_KEY: False}, "disabled", "WebSearch"),
    ("full", {"dynamic_workflow": "off"}, "disabled", "AgentSwarm"),
])
def test_kimi_tool_config_keeps_flash(monkeypatch, ws, _fake_home, permission, restrictions, key, tool):
    from _models import load_models

    entry = next(m for m in load_models() if m["id"] == "kimi")
    src = _fake_home / ".kimi-code" / "config.toml"
    original = b'[providers."managed:kimi-code"]\n[tools]\nenabled = ["Shell"]\n'
    src.write_bytes(original)
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(entry), _KIMI_STREAM, restrictions, ws, permission=permission)
    config = cap["kimi_config"]
    assert tool in config["tools"][key]
    assert config["models"]["kimi-code/k3.2-flash"]["model"] == "k3.2-flash"
    assert src.read_bytes() == original


def test_kimi_plan_allowlist_keeps_or_drops_the_web_tools(monkeypatch, ws):
    for network, has_web in ((True, True), (None, True), (False, False)):
        node = {NETWORK_KEY: network} if network is not None else {}
        cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, node, ws, permission="plan")
        enabled = cap["kimi_config"]["tools"]["enabled"]
        assert ("WebSearch" in enabled and "FetchURL" in enabled) is has_web, (network, enabled)
        assert {"Read", "Grep", "Glob"} <= set(enabled)
        assert not {"Write", "Edit", "Bash", "Agent", "AgentSwarm"} & set(enabled)      # 읽기 전용은 그대로다


def test_kimi_deny_on_the_wider_permissions_only_removes_the_web_tools(monkeypatch, ws):
    for permission in ("edits", "full"):
        cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, {NETWORK_KEY: False}, ws, permission=permission)
        assert cap["kimi_config"]["tools"] == {"disabled": ["WebSearch", "FetchURL"]}, permission
        plain = _call(monkeypatch, kimi_cli, KimiCLIAdapter(KIMI), _KIMI_STREAM, {NETWORK_KEY: True}, ws, permission=permission)
        assert "tools" not in plain["kimi_config"]                                      # 허용은 이미 열려 있다


def test_kimi_deny_joins_the_fanout_off_tools(monkeypatch, ws):
    cap = _call(monkeypatch, kimi_cli, KimiCLIAdapter({**KIMI, "dynamic_workflow": {"effort": "swarm", "axis": "toggle"}}),
                _KIMI_STREAM, {"dynamic_workflow": "off", NETWORK_KEY: False}, ws, permission="edits")
    assert cap["kimi_config"]["tools"]["disabled"] == ["Agent", "AgentSwarm", "WebSearch", "FetchURL"]


def test_grok_plan_allowlist_and_the_vendor_switch(monkeypatch, ws):
    for network, has_web in ((True, True), (None, True), (False, False)):
        node = {NETWORK_KEY: network} if network is not None else {}
        args = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, node, ws, permission="plan")["args"]
        tools = _values(args, "--tools")[0].split(",")
        assert ("web_search" in tools and "web_fetch" in tools) is has_web, (network, tools)
        assert set(tools) >= {"read_file", "grep", "list_dir"} and "run_terminal_command" not in tools
        assert ("--disable-web-search" in args) is (network is False)
        assert _values(args, "--permission-mode") == ["plan"]


def test_grok_deny_on_the_wider_permissions_uses_the_vendor_switch_only(monkeypatch, ws):
    for permission, mode in (("edits", "acceptEdits"), ("full", "bypassPermissions")):
        args = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, {NETWORK_KEY: False}, ws, permission=permission)["args"]
        assert "--disable-web-search" in args and "--tools" not in args and _values(args, "--permission-mode") == [mode]
        args = _call(monkeypatch, grok_cli, GrokCLIAdapter(GROK), _GROK_JSON, {NETWORK_KEY: True}, ws, permission=permission)["args"]
        assert "--disable-web-search" not in args


# ── ④ agy · external · API ───────────────────────────────────────────
@pytest.mark.parametrize("network", [True, False, None])
def test_agy_has_no_network_switch_and_stays_read_only(monkeypatch, ws, network):
    node = {**_RESEARCH, **({NETWORK_KEY: network} if network is not None else {})}
    args = _call(monkeypatch, antigravity_cli, AntigravityCLIAdapter(AGY), "PONG", node, ws, permission="plan")["args"]
    assert _values(args, "--mode") == ["plan"]                                          # 읽기 전용은 지킨다
    assert not any("search" in a.lower() or "network" in a.lower() or "browser" in a.lower() for a in args if a.startswith("--"))


# ── ⑤ ACP — 물을 때만 ────────────────────────────────────────────────
@pytest.mark.parametrize("permission", ["plan", "edits", "full"])
def test_acp_denies_fetch_only_when_the_network_is_off(permission, tmp_path):
    fetch = {"kind": "fetch", "title": "Fetch https://example.com"}
    assert decide(permission, fetch, [tmp_path], network=False) == (False, "network access is not allowed for this node")
    assert decide(permission, fetch, [tmp_path], network=True)[0] is True                              # 읽기 종류라 plan 도 허용
    assert decide(permission, fetch, [tmp_path])[0] is True                                           # 요청이 없으면 종전 그대로
    read = {"kind": "read", "title": "Read a.txt"}
    assert decide(permission, read, [tmp_path], network=False)[0] is True                              # 다른 읽기는 막지 않는다


# ── ⑥ 수준 표 — 어댑터가 자기 말을 지킨다 ────────────────────────────
@pytest.mark.parametrize("entry, permission, network, level", [
    (CLAUDE, "plan", True, "enforced"), (CLAUDE, "plan", False, "enforced"),
    (CLAUDE, "edits", True, "enforced"), (CLAUDE, "edits", False, "partial"), (CLAUDE, "full", False, "partial"),
    (CODEX, "plan", True, "enforced"), (CODEX, "plan", False, "enforced"),
    (CODEX, "full", True, "enforced"), (CODEX, "full", False, "partial"),
    (KIMI, "plan", True, "enforced"), (KIMI, "plan", False, "enforced"), (KIMI, "edits", False, "partial"),
    (GROK, "plan", True, "enforced"), (GROK, "plan", False, "enforced"), (GROK, "full", False, "partial"),
    (AGY, "plan", True, "prompt-only"), (AGY, "plan", False, "prompt-only"), (AGY, "full", False, "prompt-only"),
    ({"id": "hermes", "adapter": "external", "command": "hermes", "cli": {"args": ["-z", "{prompt}"]}}, "plan", True, "prompt-only"),
    # ACP — 차단은 에이전트가 모든 도구를 묻는다고 잰 단(`asks_all_tools`)에서만 부분 강제다(D406). 묻지 않는 에이전트는 거절이 일어나지 않으니 프롬프트뿐이다
    ({"id": "kimi-acp", "adapter": "acp", "command": "kimi", "acp": {}}, "plan", False, "prompt-only"),
    ({"id": "kimi-acp", "adapter": "acp", "command": "kimi", "acp": {"asks_all_tools": {"plan": True}}}, "plan", False, "partial"),
    ({"id": "kimi-acp", "adapter": "acp", "command": "kimi", "acp": {"asks_all_tools": {"plan": True}}}, "edits", False, "prompt-only"),   # 잰 단만 믿는다
    ({"id": "kimi-acp", "adapter": "acp", "command": "kimi", "acp": {"asks_all_tools": {"plan": False}}}, "plan", False, "prompt-only"),
    ({"id": "kimi-acp", "adapter": "acp", "command": "kimi", "acp": {}}, "edits", True, "partial"),                  # 허용은 에이전트 자기 도구에 달렸다
    ({"id": "deepseek-api", "interface": "api", "api": {"format": "openai_compat"}}, "plan", True, "n/a"),
    ({"id": "claude-api", "interface": "api", "api": {"format": "anthropic"}}, "plan", False, "n/a"),
    # 조사 작업(Deep Research) — 웹 검색이 본체라 허용은 켤 것이 없고(n/a) 차단은 걸 스위치가 없다(prompt-only, D406)
    ({"id": "gemini-deep-research", "interface": "api", "api": {"format": "gemini_interactions"}}, "plan", True, "n/a"),
    ({"id": "gemini-deep-research", "interface": "api", "api": {"format": "gemini_interactions"}}, "plan", False, "prompt-only"),
    ({"id": "openai-deep-research", "interface": "api", "api": {"format": "openai_responses"}}, "plan", False, "prompt-only"),
    ({"id": "openai-deep-research", "interface": "api", "api": {"format": "openai_responses"}}, "edits", False, "prompt-only"),
])
def test_network_enforcement_table(entry, permission, network, level):
    assert network_enforcement(entry, permission, network) == level


def test_codex_edits_deny_is_enforced_on_posix_and_partial_on_windows(monkeypatch):
    import types

    monkeypatch.setattr(codex_cli, "sys", types.SimpleNamespace(platform="linux"))
    assert network_enforcement(CODEX, "edits", False) == "enforced"
    monkeypatch.setattr(codex_cli, "sys", types.SimpleNamespace(platform="win32"))
    assert network_enforcement(CODEX, "edits", False) == "partial"           # danger-full-access 의 셸은 못 막는다
    assert network_enforcement(CODEX, "edits", True) == "enforced"


def test_an_unknown_entry_has_no_level():
    assert network_enforcement({"id": "x", "command": "no-such-cli"}, "plan", True) is None


# ── 심은 세션을 잇는 호출(D406) ───────────────────────────────────────
def test_a_resumed_kimi_session_in_the_inherit_mode_is_recorded_as_prompt_only():
    """상속 모드의 kimi 는 `--agent-file` 이 `-S` 와 같이 안 되어 재개한 세션에 도구 제한을 못 건다(Codex 4라운드). 이 run 밖에서 심은 세션을 잇는 호출을 `partial`("웹 도구를 껐다")이라고
    적으면 거짓이다 - `prompt-only` 로 적고 까닭을 말한다. 격리 모드(호출별 홈의 전역 스위치)와 호출마다 플래그로 거는 어댑터는 그대로다."""
    from backend import permissions

    inherit = {"harness_mode": "inherit"}
    fresh = permissions.network_decision(inherit, None, "plan", "plan", KIMI, run_network=False)
    assert (fresh.enforcement, fresh.note) == ("partial", permissions.network_note("partial", False, "inherit"))
    resumed = permissions.network_decision(inherit, None, "plan", "plan", KIMI, run_network=False, resumed=True)
    assert resumed.enforcement == "prompt-only" and "the resumed session keeps the tools it started with" in resumed.note
    # 허용도 같다 - 웹 도구를 여는 스위치도 재개한 세션에 닿지 않는다. 읽기 전용이 아닌 단(edits)의 차단도 마찬가지다
    assert permissions.network_decision(inherit, None, "plan", "plan", KIMI, run_network=True, resumed=True).enforcement == "prompt-only"
    assert permissions.network_decision(inherit, None, "edits", "edits", KIMI, run_network=False, resumed=True).enforcement == "prompt-only"
    # 격리 모드는 재개한 세션에도 닿는다 · 호출마다 플래그를 싣는 어댑터는 그대로다
    assert permissions.network_decision({}, None, "plan", "plan", KIMI, run_network=False, resumed=True).enforcement == "enforced"
    assert permissions.network_decision(inherit, None, "plan", "plan", CLAUDE, run_network=False, resumed=True).enforcement == "partial"
    assert permissions.network_decision(inherit, None, "plan", "plan", CODEX, run_network=False, resumed=True).enforcement == "partial"


def test_a_resumed_kimi_session_in_the_inherit_mode_has_no_enforced_read_only_either():
    from backend import permissions

    inherit = {"harness_mode": "inherit"}
    assert permissions.permission_level("enforced", inherit, "plan", KIMI) == ("partial", "inherit")
    assert permissions.permission_level("enforced", inherit, "plan", KIMI, resumed=True) == ("prompt-only", "resume")
    assert permissions.permission_level("enforced", {}, "plan", KIMI, resumed=True) == ("enforced", None)         # 격리 모드
    assert permissions.permission_level("enforced", inherit, "plan", CLAUDE, resumed=True) == ("partial", "inherit")
    assert permissions.permission_level("enforced", inherit, "edits", KIMI, resumed=True) == ("enforced", None)   # 읽기 전용이 아닌 단은 건드리지 않는다
    assert "the resumed session keeps the tools it started with" in permissions.permission_note("prompt-only", "resume")


class _KeyRecorder:
    """호출이 받은 재개 열쇠를 적는 어댑터 - 러너가 낯선 계보라고 예측한 호출에 실제 `HeadlessSession.send` 가 그 열쇠를 주는지 본다."""

    def __init__(self, supports_session):
        self.supports_session = supports_session
        self.received: list = []

    async def call(self, prompt, spec, ws, *, resume_token=None, **kw):
        self.received.append(resume_token)
        return AdapterResult(text="ok", duration=0.0, ok=True, session_token="tok-after-the-call")


def _foreign_runner(tmp_path, **node_extra):
    """채팅의 앞 턴 열쇠(`session_tokens`)를 받은 상속 모드 kimi 노드 하나의 조사 run."""
    from backend.executor.team_runner import TeamRunner

    node = {"id": "a", "model": {"id": "kimi"}, "role_prompt": "r", "memory": "session", "harness_mode": "inherit", **node_extra}
    team = {"meta": {"id": "t", "name": "t", "status": "testing"}, "graph": {"nodes": [node], "final_output": "a"}, "policy": {}}
    return TeamRunner(team, "q", registry_dir=Path(__file__).resolve().parents[2] / "registry", runs_root=tmp_path / "runs",
                      adapter_factory=lambda e: None, models=[KIMI], mode="cli", permission="research",
                      session_tokens={"a": "tok-from-chat"})


@pytest.mark.parametrize("resumable, manifest, memory, expected", [
    (True, False, "session", True),
    (False, False, "session", False),          # 재개하지 못하는 세션 - 심은 열쇠는 버려지고 새 대화가 이번 호출의 도구 정책으로 열린다(Codex 5라운드)
    (False, True, "session", True),            # 프로브가 재개를 실측한 에이전트(manifest) - 어댑터의 선언이 없어도 열쇠를 넘긴다
    (True, False, "stateless", False),         # 재개할 수 있어도 세션을 안 쓰는 노드는 열쇠를 쓰지 않는다
])
def test_a_planted_session_counts_as_resumed_exactly_when_the_adapter_receives_the_key(tmp_path, resumable, manifest, memory, expected):
    """판정(`_resumes_foreign_session`)은 열쇠가 심겼다는 사실이 아니라 **호출이 실제로 그 세션을 잇는가**다 - 실제 `HeadlessSession.send` 로 어댑터가 받은 열쇠와 맞대어 본다."""
    from backend.executor.sessions import HeadlessSession

    runner = _foreign_runner(tmp_path, memory=memory)
    node = runner.nodes["a"]
    adapter = _KeyRecorder(resumable)
    session = HeadlessSession(adapter, manifest={"engine": {"resume": {"args": ["--resume", "{token}"]}}} if manifest else None)
    session.token = session.planted_token = "tok-from-chat"
    predicted = runner._resumes_foreign_session(node, session)
    asyncio.run(session.send("q", node, tmp_path, use_session=runner._session_enabled(node)))
    assert predicted is expected
    assert (adapter.received == ["tok-from-chat"]) is expected                      # 예측은 실제로 어댑터에 간 열쇠와 같다
    if expected:                                                                    # 회차를 건너도 계보는 낯선 세션에서 이어진다
        assert session.token == "tok-after-the-call" and runner._resumes_foreign_session(node, session) is True
    else:
        assert runner._resumes_foreign_session(node, session) is False


def test_a_session_made_in_this_run_is_not_a_foreign_lineage(tmp_path):
    """표지(`planted_token`)가 없는 세션 - run 안에서 만들어 회차마다 잇는 것은 이 run 의 도구 정책으로 묶였다. 모호한 옛 표식은 재개하지 않는다(send 가 오류로 거절한다)."""
    from backend.executor.sessions import HeadlessSession

    runner = _foreign_runner(tmp_path)
    node = runner.nodes["a"]
    assert runner._resumes_foreign_session(node, None) is False
    own = HeadlessSession(_KeyRecorder(True))
    own.token = "tok-made-in-this-run"
    assert runner._resumes_foreign_session(node, own) is False
    last = HeadlessSession(_KeyRecorder(True))
    last.token = last.planted_token = "__last__"
    assert runner._resumes_foreign_session(node, last) is False


def test_the_planted_key_is_marked_only_when_the_session_adopts_it(tmp_path):
    """`_session_for` 가 열쇠를 채택했을 때만 표지가 선다 - 근거로 고른 담당을 끈 채 연 세션은 모르는 열쇠를 옮겨 심지 않고(D194), 폴백 · `fresh_context` 는 열쇠와 세션을 같이 버린다."""
    runner = _foreign_runner(tmp_path)
    node = runner.nodes["a"]
    adopted = runner._session_for("a", node, KIMI, _KeyRecorder(True))
    assert (adopted.token, adopted.planted_token) == ("tok-from-chat", "tok-from-chat")
    assert runner._resumes_foreign_session(node, adopted) is True
    runner.session_tokens.pop("a")
    runner._sessions.clear()
    fresh = runner._session_for("a", node, KIMI, _KeyRecorder(True))
    assert (fresh.token, fresh.planted_token) == (None, None) and runner._resumes_foreign_session(node, fresh) is False
    other = _foreign_runner(tmp_path)
    other._auto_off.add("a")                                                       # 끈 채 연 담당 - 이 열쇠의 세션이 어떻게 열렸는지 모른다
    dropped = other._session_for("a", other.nodes["a"], KIMI, _KeyRecorder(True))
    assert (dropped.token, dropped.planted_token) == (None, None)
    dropped.token = "tok-made-in-this-run"                                         # 첫 호출이 새 열쇠를 낸 뒤에도 낯선 계보가 아니다
    assert other._resumes_foreign_session(other.nodes["a"], dropped) is False
