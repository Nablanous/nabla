"""조사 모드(research, D400)와 네트워크 요청(D402)의 권한 파생 — `backend/permissions.py` 한 곳.

2026-10-19 첫 개인 에이전트 조사 run 이 낳았다. `--plan` 으로 돌린 조사 팀(run 29c072f5c632)은 모든 노드가 `[계획 모드] … 계획만` 꼬리를 받아 조사 대신 조사
계획서를 냈고, 검증자의 `pass` 는 계획서에 대한 판정이었다. 편집 모드로 돌린 같은 팀(run e7cf4cbc8373)의 검증자는 `[편집 모드]` 꼬리의 "네트워크 접근 … 하지 마라"
때문에 원문을 열지 못해 실패했다. 여기서 잠그는 것:
  ① 넓이 순서는 plan < research < edits < full 이고 `within` 이 그 순서를 쓴다(D119 · D195 의 천장과 같은 함수)
  ② research run 은 plan run 처럼 천장이다 — 노드의 edits·full(상속 노드의 기본 edits 포함)은 research 로 돈다. plan run 은 research 도 plan 으로 누른다
  ③ 어댑터에는 plan 이 내려간다(조사 모드를 모르는 어댑터는 넓어질 길이 없다) — 다노드 plan 의 "명시 없는 노드는 full" 예외를 research 는 받지 않는다
  ④ 네트워크 요청의 우선순위: 노드 > policy.network > (조사 모드면 차단) > 정해지지 않음
"""
from __future__ import annotations

import itertools

import pytest

from backend import permissions
from backend.executor.adapters.base import PERMISSIONS

ORDER = ["plan", "research", "edits", "full"]


# ── ① 넓이 순서 ──────────────────────────────────────────────────────
def test_breadth_order_is_written_in_one_place():
    assert [permissions.breadth(p) for p in ORDER] == [0, 1, 2, 3]
    assert permissions.breadth("bogus") is None and permissions.breadth(None) is None
    # 어댑터가 아는 단은 여전히 셋이다 — research 는 그 위의 단이다
    assert tuple(PERMISSIONS) == ("full", "edits", "plan")
    assert permissions.LEVELS == ("full", "edits", "plan", "research")
    assert permissions.READ_ONLY == ("plan", "research")


@pytest.mark.parametrize("permission, ceiling", list(itertools.product(ORDER, ORDER)))
def test_within_caps_every_pair_by_the_breadth_order(permission, ceiling):
    expect = permission if ORDER.index(permission) <= ORDER.index(ceiling) else ceiling
    assert permissions.within(permission, ceiling) == expect


def test_within_ignores_a_missing_ceiling_and_caps_unknown_permissions():
    for p in ORDER:
        assert permissions.within(p, None) == p
        assert permissions.within(p, "bogus") == p            # 모르는 상한은 상한이 아니다
    assert permissions.within("bogus", "research") == "research"   # 모르는 권한은 상한으로 친다 — 넓히는 쪽으로 틀리지 않는다


# ── 요청·run·정책에서 읽기 ───────────────────────────────────────────
@pytest.mark.parametrize("permission, plan, default, want", [
    ("research", False, None, "research"),
    ("research", True, None, "research"),                     # permission 이 plan 불린을 이긴다
    (None, False, "research", "research"),                    # 호출자가 안 골랐으면 팀의 기본(D401)
    (None, True, "research", "plan"),                         # --plan 은 호출자가 명시한 쪽이다
    ("edits", False, "research", "edits"),                    # 호출자가 고르면 팀의 기본을 이긴다
    (None, False, "bogus", "full"),                           # 모르는 기본은 없는 것이다
    (None, False, None, "full"),
])
def test_from_request(permission, plan, default, want):
    assert permissions.from_request(permission, plan, default=default) == want


def test_from_request_refuses_unknown_values_and_names_research():
    with pytest.raises(permissions.UnknownPermission) as e:
        permissions.from_request("bypass")
    assert "research" in str(e.value)


@pytest.mark.parametrize("structure, want", [
    ({"policy": {"permission": "research"}}, "research"),
    ({"policy": {"permission": "plan"}}, "plan"),
    ({"policy": {"permission": "bogus"}}, None),
    ({"policy": {}}, None), ({}, None), (None, None), ({"policy": "x"}, None),
])
def test_of_policy(structure, want):
    assert permissions.of_policy(structure) == want


@pytest.mark.parametrize("run, want", [
    ({"permission": "research", "plan_mode": False}, "research"),     # 재개가 조사 모드를 이어 간다
    ({"permission": "research", "plan_mode": True}, "research"),      # permission 이 정본이다
    ({"plan_mode": True}, "plan"), ({"plan_mode": False}, "full"), ({}, "full"),
])
def test_of_run_keeps_research(run, want):
    assert permissions.of_run(run) == want


def test_adapter_level_lowers_research_to_plan_only():
    assert permissions.adapter_level("research") == "plan"
    for p in PERMISSIONS:
        assert permissions.adapter_level(p) == p
    assert permissions.adapter_level("bogus") == "full" and permissions.adapter_level(None) == "full"
    assert permissions.normalize("research") == "research" and permissions.normalize("bogus") == "full"


# ── ② ③ 노드 권한 파생 — 행렬 ─────────────────────────────────────────
NODES = {
    "unset": {},
    "plan": {"permission": "plan"},
    "research": {"permission": "research"},
    "edits": {"permission": "edits"},
    "full": {"permission": "full"},
    "inherit": {"harness_mode": "inherit"},
    "inherit+full": {"harness_mode": "inherit", "permission": "full"},
}


def _granted(node, run, ceiling=None):
    return permissions.granted(NODES[node], run, ceiling=ceiling)


@pytest.mark.parametrize("node, run, want", [
    # research run 은 천장이다 — 노드의 edits·full, 상속 노드의 기본 edits 도 research 가 된다. plan 을 명시한 노드는 더 좁다
    ("unset", "research", "research"), ("plan", "research", "plan"), ("research", "research", "research"),
    ("edits", "research", "research"), ("full", "research", "research"),
    ("inherit", "research", "research"), ("inherit+full", "research", "research"),
    # plan run 도 천장이다(D119) — research 를 명시해도 plan
    ("unset", "plan", "plan"), ("research", "plan", "plan"), ("full", "plan", "plan"), ("inherit", "plan", "plan"),
    # edits·full run 안의 research 노드는 그 노드만 읽기 전용 조사다
    ("research", "edits", "research"), ("research", "full", "research"),
    ("unset", "edits", "edits"), ("unset", "full", "full"), ("plan", "full", "plan"), ("full", "edits", "full"),
    ("inherit", "full", "edits"), ("inherit+full", "edits", "full"),   # D111 — 상속 노드의 기본 edits, 명시한 full 은 그대로
])
def test_granted_matrix(node, run, want):
    assert _granted(node, run) == want


@pytest.mark.parametrize("node, run", list(itertools.product(NODES, ORDER)))
def test_a_read_only_run_never_grants_more_than_it_is(node, run):
    got = _granted(node, run)
    if run in permissions.READ_ONLY:
        assert permissions.breadth(got) <= permissions.breadth(run), (node, run, got)


@pytest.mark.parametrize("node, run, ceiling", list(itertools.product(NODES, ORDER, ["plan", "research", "edits"])))
def test_the_agent_ceiling_is_applied_last(node, run, ceiling):
    assert permissions.breadth(_granted(node, run, ceiling)) <= permissions.breadth(ceiling)


def test_a_plan_ceiling_agent_cannot_run_research():
    """research 는 plan 보다 넓다 — plan 상한의 에이전트(D195)는 research run 에서도 plan 이다."""
    assert _granted("unset", "research", "plan") == "plan"
    assert _granted("research", "edits", "plan") == "plan"
    assert _granted("unset", "research", "edits") == "research"


@pytest.mark.parametrize("node", list(NODES))
@pytest.mark.parametrize("single", [True, False])
def test_research_run_is_native_plan_for_every_node_and_never_widened(node, single):
    """다노드 plan 의 '명시 없는 노드는 full' 예외(D28 · D80)를 research 는 받지 않는다 — 어댑터에는 언제나 plan 이다."""
    assert permissions.native(NODES[node], "research", single_model=single) == "plan"


def test_the_multi_node_plan_exception_is_untouched():
    """plan 의 동작은 이 변경이 바꾸지 않는다(D404 가 기록으로 보이게 할 뿐) — 시험이 잠근다."""
    assert permissions.native({}, "plan", single_model=False) == "full"                       # 명시 없는 격리 노드
    assert permissions.native({"harness_mode": "inherit"}, "plan", single_model=False) == "edits"
    assert permissions.native({"permission": "full"}, "plan", single_model=False) == "plan"   # 명시한 노드는 네이티브 plan
    assert permissions.native({"permission": "research"}, "plan", single_model=False) == "plan"   # 명시한 research 도 plan 천장
    assert permissions.native({}, "plan", single_model=True) == "plan"


@pytest.mark.parametrize("run, node, want", [
    ("edits", "research", "plan"), ("full", "research", "plan"),          # edits·full run 의 research 노드는 어댑터에 plan
    ("edits", "unset", "edits"), ("full", "unset", "full"),
])
def test_native_for_research_nodes_inside_wider_runs(run, node, want):
    assert permissions.native(NODES[node], run, single_model=False) == want


def test_native_applies_the_agent_ceiling_after_the_exception():
    assert permissions.native({}, "plan", single_model=False, ceiling="plan") == "plan"
    assert permissions.native({}, "full", single_model=False, ceiling="research") == "plan"   # research 상한 → 어댑터엔 plan
    assert permissions.native({}, "research", single_model=False, ceiling="edits") == "plan"


def test_for_node_chat_hands_the_adapter_level():
    run = {"permission": "research"}
    assert permissions.for_node_chat({}, run) == "plan"
    assert permissions.for_node_chat({"permission": "full"}, run) == "plan"       # research run 은 천장
    assert permissions.for_node_chat({"permission": "research"}, {"permission": "edits"}) == "plan"
    assert permissions.for_node_chat({}, {"permission": "edits"}) == "edits"


# ── ④ 네트워크 요청의 우선순위 ───────────────────────────────────────
@pytest.mark.parametrize("spec, policy, granted, want", [
    ({"network": True}, {"network": False}, "research", (True, "node")),        # 노드가 정책을 이긴다
    ({"network": False}, {"network": True}, "plan", (False, "node")),
    ({}, {"network": True}, "research", (True, "policy")),
    ({}, {"network": False}, "edits", (False, "policy")),
    ({}, {}, "research", (False, "default")),                                    # 조사 모드의 기본은 차단
    ({}, None, "research", (False, "default")),
    ({}, {}, "plan", (None, None)),                                              # 그 밖의 권한은 정해지지 않음 — 종전 동작
    ({}, {}, "edits", (None, None)), ({}, {}, "full", (None, None)),
    ({"network": "true"}, {"network": 1}, "research", (False, "default")),       # 불린이 아니면 요청이 아니다 — 조용히 넓히지 않는다
    ({"network": None}, {"network": "yes"}, "edits", (None, None)),
])
def test_network_request_precedence(spec, policy, granted, want):
    assert permissions.network_request(spec, policy, granted) == want


@pytest.mark.parametrize("spec, policy, run_net, granted, want", [
    ({"network": False}, {"network": False}, True, "research", (False, "node")),     # 노드 > run 의 선택
    ({"network": True}, {}, False, "plan", (True, "node")),
    ({}, {"network": False}, True, "research", (True, "run")),                       # run 의 선택 > 팀의 정책(호출자가 팀 파일의 기본을 이긴다)
    ({}, {"network": True}, False, "plan", (False, "run")),
    ({}, {}, True, "edits", (True, "run")), ({}, {}, True, "full", (True, "run")),
    ({}, {}, False, "research", (False, "run")),                                     # 명시한 차단은 기본 차단(default)과 출처가 다르다
    ({}, {}, "yes", "research", (False, "default")),                                  # 불린이 아니면 선택이 아니다
    ({}, {}, 1, "edits", (None, None)),
    ({}, {}, None, "full", (None, None)),
])
def test_network_request_run_level_choice(spec, policy, run_net, granted, want):
    assert permissions.network_request(spec, policy, granted, run_net) == want


@pytest.mark.parametrize("run, want", [
    ({"network": True}, True), ({"network": False}, False), ({"network": None}, None), ({}, None),
    ({"network": "true"}, None), ({"network": 1}, None),                              # 옛 run(키 없음)과 망가진 값은 선택하지 않은 것이다
])
def test_run_network_of(run, want):
    assert permissions.run_network_of(run) is want


def test_call_flags_follow_the_run_level_choice():
    assert permissions.call_flags({}, "edits", {}, run_network=True) == {"_network": True}
    assert permissions.call_flags({"network": False}, "edits", {}, run_network=True) == {"_network": False}
    assert permissions.call_flags({}, "research", {}, run_network=True) == {"_research": True, "_network": True}


def test_call_flags_carry_the_research_marker_and_the_request_only_when_they_exist():
    assert permissions.call_flags({}, "full", {}) == {}
    assert permissions.call_flags({}, "edits", {}) == {}
    assert permissions.call_flags({}, "research", {}) == {"_research": True, "_network": False}
    assert permissions.call_flags({"network": True}, "research", {}) == {"_research": True, "_network": True}
    assert permissions.call_flags({"network": True}, "plan", {}) == {"_network": True}
    assert permissions.call_flags({"permission": "research"}, "full", {"network": True}) == {"_research": True, "_network": True}


def test_a_plan_ceiling_agent_in_a_research_run_is_no_longer_research_but_keeps_the_network_default():
    """상한이 plan 으로 낮춘 노드는 plan 이라 조사 표지(`_research`)가 없다 — 그러나 **조사 run 의 기본 차단은 풀리지 않는다**(D406: 더 좁은 노드가 더 열려 있으면 안 된다.
    예전에는 이 노드가 벤더의 종전 네트워크로 돌았다 — kimi·grok 의 plan 도구 목록과 codex 의 호스팅 웹 도구가 열려 있다)."""
    assert permissions.call_flags({}, "research", {}, ceiling="plan") == {"_network": False}
    assert permissions.call_flags({"permission": "plan"}, "research", {}) == {"_network": False}       # plan 을 명시한 노드도 같다
    # 노드 · 호출자 · 정책이 말한 값은 그대로 기본 차단을 이긴다
    assert permissions.call_flags({"network": True}, "research", {}, ceiling="plan") == {"_network": True}
    assert permissions.call_flags({}, "research", {"network": True}, ceiling="plan") == {"_network": True}
    assert permissions.call_flags({}, "research", {}, ceiling="plan", run_network=True) == {"_network": True}
    # plan run 의 기본은 종전 그대로 — 요청이 없고 표지도 없다(이 PR 이 plan 의 동작을 바꾸지 않는다)
    assert permissions.call_flags({}, "plan", {}) == {}
    assert permissions.call_flags({"permission": "plan"}, "plan", {}) == {}
    # research 를 **청한** 노드는 plan run 의 천장이 plan 으로 눌러도 기본 차단을 지닌다(D406) — 청한 쪽이 더 열려 있으면 안 된다
    assert permissions.call_flags({"permission": "research"}, "plan", {}) == {"_network": False}
    assert permissions.call_flags({"permission": "research"}, "edits", {}, ceiling="plan") == {"_network": False}
    assert permissions.call_flags({"permission": "research", "network": True}, "plan", {}) == {"_network": True}


@pytest.mark.parametrize("spec, policy, run_net, granted, run_perm, want", [
    ({}, {}, None, "plan", "research", (False, "default")),         # 조사 run 안에서 plan 으로 좁혀진 노드도 기본 차단(D406)
    ({}, {}, None, "edits", "research", (False, "default")),        # granted 가 무엇이든 run 이 조사 모드면 같다(방어)
    ({}, {}, None, "plan", "plan", (None, None)),                    # plan run 은 종전 그대로
    ({}, {}, None, "edits", "edits", (None, None)),
    ({}, {}, None, "research", "edits", (False, "default")),         # edits run 의 research 노드는 노드 단 기본 차단
    ({"network": True}, {}, None, "plan", "research", (True, "node")),
    ({}, {"network": True}, None, "plan", "research", (True, "policy")),
    ({}, {}, True, "plan", "research", (True, "run")),
    ({}, {}, None, "plan", None, (None, None)),                      # run 권한을 모르면(옛 호출) 종전 그대로
    ({"permission": "research"}, {}, None, "plan", "edits", (False, "default")),     # research 를 청했는데 상한이 plan 으로 눌렀다 — 기본 차단은 그대로
    ({"permission": "research"}, {}, None, "plan", "plan", (False, "default")),
    ({"permission": "plan"}, {}, None, "plan", "edits", (None, None)),                # plan 을 청한 노드는 종전 그대로
    ({"permission": "research", "network": True}, {}, None, "plan", "plan", (True, "node")),
])
def test_network_request_in_a_research_run(spec, policy, run_net, granted, run_perm, want):
    assert permissions.network_request(spec, policy, granted, run_net, run_perm) == want


def test_needs_headless_is_a_research_promise_only():
    """터미널(PTY)을 거절해야 하는 노드 — 허락받은 권한이 research 이거나 run 이 조사 모드다. plan·edits·full 은 종전 그대로다(D406)."""
    assert permissions.needs_headless("research", "edits") and permissions.needs_headless("plan", "research")
    assert permissions.needs_headless("research", None) and permissions.needs_headless("edits", "research")
    assert not permissions.needs_headless("plan", "plan") and not permissions.needs_headless("plan", "edits")
    assert not permissions.needs_headless("edits", "full") and not permissions.needs_headless("full", None)


# ── NetworkDecision — 요청 + 벤더가 건 수준 ──────────────────────────
CLAUDE = {"id": "claude-code", "command": "claude", "interface": "cli"}
CODEX = {"id": "codex", "command": "codex", "interface": "cli"}
AGY = {"id": "antigravity", "command": "agy", "interface": "cli"}
API = {"id": "deepseek-api", "interface": "api", "api": {"format": "openai_compat"}}


def test_decision_without_a_request_records_nothing():
    d = permissions.network_decision({}, {}, "plan", "plan", CLAUDE)
    assert d.requested is None and d.enforcement is None and d.note is None and d.effective is None and not d.degraded
    assert d.record() == {"requested": None, "source": None, "effective": None, "enforcement": None, "note": None}


def test_a_vendor_that_holds_the_request_leaves_no_note():
    d = permissions.network_decision({"network": True}, {}, "research", "plan", CLAUDE)
    assert (d.requested, d.source, d.enforcement, d.effective, d.note) == (True, "node", "enforced", True, None)
    d = permissions.network_decision({}, {}, "research", "plan", CODEX)
    assert (d.requested, d.source, d.enforcement, d.effective, d.note) == (False, "default", "enforced", False, None)


def test_a_vendor_without_a_switch_says_so_instead_of_pretending():
    d = permissions.network_decision({"network": True}, {}, "research", "plan", AGY)
    assert d.enforcement == "prompt-only" and d.effective is None and d.degraded
    assert "allowed only in the prompt" in d.note
    d = permissions.network_decision({}, {}, "research", "plan", AGY, run_network=True)   # run 의 선택이 기본 차단을 이긴다
    assert (d.requested, d.source, d.enforcement) == (True, "run", "prompt-only")
    d = permissions.network_decision({}, {}, "research", "plan", AGY)           # 기본 차단도 걸 수 없다
    assert d.requested is False and d.source == "default" and d.enforcement == "prompt-only" and "denied only in the prompt" in d.note


def test_partial_holds_are_noted_but_still_effective():
    d = permissions.network_decision({"network": False}, {}, "full", "full", CLAUDE)   # full 의 셸은 못 막는다
    assert d.enforcement == "partial" and d.effective is False and "commands the agent runs" in d.note


def test_no_tool_adapters_have_nothing_to_hold():
    d = permissions.network_decision({"network": True}, {}, "research", "plan", API)
    assert d.enforcement == "n/a" and d.note is None and d.effective is None


def test_a_terminal_session_or_an_unknown_entry_is_prompt_only():
    assert permissions.network_decision({"network": True}, {}, "plan", "plan", CLAUDE, prompt_only=True).enforcement == "prompt-only"
    assert permissions.network_decision({"network": True}, {}, "plan", "plan", None).enforcement == "prompt-only"
    assert permissions.network_decision({"network": True}, {}, "plan", "plan", {"id": "x", "command": "nope"}).enforcement == "prompt-only"


def test_a_terminal_session_says_why_it_cannot_hold_the_request():
    d = permissions.network_decision({"network": True}, {}, "plan", "plan", CLAUDE, prompt_only=True)
    assert d.enforcement == "prompt-only" and d.effective is None and "terminal session cannot carry" in d.note
    d = permissions.network_decision({"network": False}, {}, "plan", "plan", None)           # 엔트리를 모르면 이유 없이 프롬프트뿐
    assert d.enforcement == "prompt-only" and "no switch for it" in d.note


def test_inherit_mode_lowers_an_enforced_level_to_partial():
    """상속 모드는 사용자의 설정(허용 규칙 · MCP 서버)이 같이 돈다 — 어댑터의 스위치가 `enforced` 라고 해도 그 위에서만 걸린다(D406). 격리 모드는 그것을 뗀다."""
    inherit = {"harness_mode": "inherit"}
    d = permissions.network_decision({**inherit, "network": False}, {}, "research", "plan", CLAUDE)
    assert (d.enforcement, d.effective) == ("partial", False) and "your own settings" in d.note and d.degraded
    d = permissions.network_decision({**inherit, "network": True}, {}, "research", "plan", CODEX)
    assert d.enforcement == "partial" and "your own settings" in d.note
    assert permissions.network_decision({"network": False, "harness_mode": "isolated"}, {}, "research", "plan", CLAUDE).enforcement == "enforced"
    assert permissions.network_decision({"network": False}, {}, "research", "plan", CLAUDE).enforcement == "enforced"          # 기본은 격리
    # 이미 낮은 수준은 더 낮추지 않고, 걸 것이 없는 어댑터는 상속이어도 n/a 다
    assert permissions.network_decision({**inherit, "network": True}, {}, "research", "plan", AGY).enforcement == "prompt-only"
    assert permissions.network_decision({**inherit, "network": True}, {}, "research", "plan", API).enforcement == "n/a"


def test_node_mcp_servers_lower_a_deny_the_switch_cannot_hold():
    """차단하려는 상대는 웹 도구 이름이 아니라 서버가 하는 일이다 — 노드가 MCP 서버를 골랐고 그 어댑터가 MCP 를 쓰면 차단은 낮춰 적는다(D406)."""
    deny = {"mcp": ["fetch"], "network": False}
    d = permissions.network_decision(deny, {}, "research", "plan", CLAUDE)                   # claude: 웹 도구는 끄지만 서버는 못 막는다
    assert (d.enforcement, d.effective) == ("partial", False) and "MCP servers" in d.note
    d = permissions.network_decision(deny, {}, "research", "plan", API)                      # openai_compat: 자기 웹 도구가 없어 MCP 뿐 — 스위치가 없다
    assert d.enforcement == "prompt-only" and d.effective is None and "MCP servers" in d.note
    # 허용 요청 · MCP 없음 · MCP 를 안 쓰는 어댑터 · MCP 를 안 쓰는 API 는 그대로다
    assert permissions.network_decision({"mcp": ["fetch"], "network": True}, {}, "research", "plan", CLAUDE).enforcement == "enforced"
    assert permissions.network_decision({"mcp": [], "network": False}, {}, "research", "plan", CLAUDE).enforcement == "enforced"
    assert permissions.network_decision(deny, {}, "research", "plan", CODEX).enforcement == "enforced"
    assert permissions.network_decision(deny, {}, "research", "plan", {"id": "claude-api", "interface": "api", "api": {"format": "anthropic"}}).enforcement == "n/a"


def test_a_research_job_cannot_be_denied_the_web():
    """조사 작업(Deep Research)은 웹 검색이 본체다 — 조사 모드의 기본 차단이 걸 수 없다는 것을 숨기지 않는다(D406: 예전에는 n/a 라 안내가 없었다)."""
    job = {"id": "openai-deep-research", "interface": "api", "api": {"format": "openai_responses"}}
    d = permissions.network_decision({}, {}, "research", "plan", job)
    assert (d.requested, d.source, d.enforcement, d.effective) == (False, "default", "prompt-only", None)
    assert d.degraded and "denied only in the prompt" in d.note
    d = permissions.network_decision({"network": True}, {}, "research", "plan", job)         # 허용은 켤 것이 없다
    assert d.enforcement == "n/a" and not d.degraded


@pytest.mark.parametrize("level, expect", [
    ("enforced", None), ("n/a", None), (None, None),                                   # 걸렸거나 걸 것이 없거나 모르면 알릴 것이 없다
    ("partial", "partly enforced"), ("prompt-only", "only a request in the prompt"),
])
def test_permission_note_names_what_read_only_research_cannot_hold(level, expect):
    note = permissions.permission_note(level)
    assert (note is None) if expect is None else (expect in note and "read-only research" in note)


def test_permission_level_lowers_an_inherited_harness_and_nothing_else():
    """상속 모드의 읽기 전용은 사용자의 설정 · MCP 가 같이 돌아 `enforced` 가 아니다(D406) — 그 밖의 수준과 격리 모드는 그대로다. 읽기 전용이 아닌 단은 건드리지 않는다."""
    inherit, isolated = {"harness_mode": "inherit"}, {"harness_mode": "isolated"}
    assert permissions.permission_level("enforced", inherit) == ("partial", "inherit")
    assert permissions.permission_level("enforced", inherit, "plan") == ("partial", "inherit")
    assert permissions.permission_level("enforced", isolated) == ("enforced", None)
    assert permissions.permission_level("enforced", {}) == ("enforced", None)                 # 기본은 격리
    for level in ("partial", "prompt-only", "n/a", None):
        assert permissions.permission_level(level, inherit) == (level, None)
    for native in ("edits", "full"):                                                          # 쓰기 단의 enforced 는 "읽기 전용" 의 말이 아니다 — 그대로
        assert permissions.permission_level("enforced", inherit, native) == ("enforced", None)
    assert "your own settings" in permissions.permission_note("partial", "inherit")
    assert "your own settings" not in permissions.permission_note("partial")
    assert permissions.permission_note("prompt-only", "inherit") == permissions.permission_note("prompt-only")


def test_node_mcp_servers_on_an_api_chat_model_are_not_a_read_only_n_a():
    """openai_compat 은 노드가 고른 MCP 서버를 호스트하고 그 서버의 모든 도구(쓰기 도구 포함)를 읽기 전용 가림 없이 부른다 — 파일을 못 만진다는 `n/a` 가 아니라
    프롬프트의 부탁뿐이다(D406 두 번째 델타 검토). MCP 를 안 쓰는 어댑터 · MCP 서버가 없는 노드 · claude 의 격리 모드(노드 MCP 도구는 허용 규칙이 없어 거절된다)는 그대로다."""
    compat = {"id": "deepseek-api", "interface": "api", "api": {"format": "openai_compat"}}
    anthropic = {"id": "claude-api", "interface": "api", "api": {"format": "anthropic"}}
    node = {"mcp": ["github"]}
    assert permissions.permission_level("n/a", node, "plan", compat) == ("prompt-only", "mcp")
    assert permissions.permission_level("n/a", {}, "plan", compat) == ("n/a", None)
    assert permissions.permission_level("n/a", {"mcp": []}, "plan", compat) == ("n/a", None)
    assert permissions.permission_level("n/a", node, "plan", anthropic) == ("n/a", None)          # 툴 루프가 없다 — MCP 를 쓰지 않는다
    assert permissions.permission_level("n/a", node, "full", compat) == ("n/a", None)             # 읽기 전용 단만 낮춘다
    assert permissions.permission_level("n/a", node, "plan", None) == ("n/a", None)               # 엔트리를 모르면 판단 못 한다
    assert permissions.permission_level("enforced", node, "plan", CLAUDE) == ("enforced", None)   # claude 격리: plan · dontAsk 가 노드 MCP 도구를 거절한다
    assert "MCP servers" in permissions.permission_note("prompt-only", "mcp")


def test_a_research_node_gets_read_only_memory_like_a_plan_node():
    """읽기 전용 단은 기억도 읽기만 한다(2026-10-13 제품 결정을 조사 모드까지 잇는다, D400) — 기억 열쇠는 허락받은 권한(research 가 보이는 단)을 본다."""
    from backend.memory.keys import access_for_permission

    assert [access_for_permission(p) for p in ("plan", "research")] == ["read", "read"]
    assert [access_for_permission(p) for p in ("edits", "full")] == ["write", "write"]
    spec = {"permission": "full"}
    assert access_for_permission(permissions.granted(spec, "research")) == "read"      # research run 은 천장이다 — 기억도 읽기 전용
    assert access_for_permission(permissions.granted(spec, "edits")) == "write"
