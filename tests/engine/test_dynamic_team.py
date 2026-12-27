"""동적 팀(D644) — 팀은 고정 워크플로가 아니라 에이전트 풀이다.

`policy.orchestration.mode: dynamic` 이면 평탄화가 지휘자 + 멤버의 감독자 루프(D137)로 컴파일하고, 지휘자가 회차마다 패턴과
부를 멤버를 고른다. 러너는 이 모드를 모른다 — 여기 시험은 원본 문서에서 평탄화 · 재검증 · 실행까지 사람이 쓰는 길 그대로 잰다.
"""
from __future__ import annotations

import json

import pytest

from backend import orchestration
from backend.composite import CompositeError, flatten_structure
from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import node, run, team
from _paths import REPO_ROOT as REPO
from _optional import needs_seed_roster


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


def _pool(*, conductor=None, budget=None, extra_policy=None, nodes=None, edges=None):
    o = {"mode": "dynamic"}
    if conductor:
        o["conductor"] = conductor
    if budget:
        o["member_budget"] = budget
    members = nodes or [node("planner", role={"title": "Planner", "scope": "breaks the task down"}, position={"x": 80, "y": 120}),
                        node("coder-1", role={"title": "Coder"}),
                        node("reviewer", role={"title": "Reviewer"})]
    s = team(members, edges or [], members[0]["id"], policy={"orchestration": o})
    s["policy"].pop("on_node_failure")
    s["policy"].update(extra_policy or {})
    return s


def _flat(s):
    assert validate_structure(s).errors == []
    flat, _ = flatten_structure(s, lambda ref: None)
    res = validate_structure(flat)
    assert res.valid, res.errors
    return flat


def _say(pattern, call=(), answer="", **brief):
    keys = ["planner", "coder_1", "reviewer"]
    return json.dumps({"pattern": pattern, "call": {k: k in call for k in keys},
                       "brief": {k: brief.get(k, "") for k in keys}, "reason": pattern, "answer": answer})


def _order(out):
    return [e["node"] for e in out["node_executions"]]


def test_the_pool_compiles_to_one_conductor_that_can_call_each_member():
    flat = _flat(_pool(conductor="planner", budget=2))
    g = flat["graph"]
    assert [n["id"] for n in g["nodes"]] == ["conductor", "planner", "coder-1", "reviewer"]
    c = g["nodes"][0]
    assert c["dispatch"] is True and c["transport"] == "headless" and c["display_field"] == "answer"
    assert "permission" not in c and c["raw"] is False
    assert c["model"] == {"id": "claude-code"}, "the conductor borrows the lead member's runner"
    assert c["role"]["title"] == "Conductor" and "planner" not in c["role"]["title"].lower()
    assert set(c["output_schema"]["call"]) == {"planner", "coder_1", "reviewer"}
    calls = {e["to"]: e["condition"] for e in g["edges"] if e["from"] == "conductor"}
    assert calls == {"planner": "output.call.planner == true", "coder-1": "output.call.coder_1 == true",
                     "reviewer": "output.call.reviewer == true"}
    returns = {e["from"]: e["max_iterations"] for e in g["edges"] if e["to"] == "conductor"}
    assert returns == {"planner": 2, "coder-1": 2, "reviewer": 2}
    assert g["final_output"] == "conductor" and g["parallel_groups"] == []
    assert not any("position" in n for n in g["nodes"]), "the run picture lays the conductor and members out afresh"
    assert "orchestration" not in flat["policy"]
    assert flat["policy"]["on_node_failure"] == "skip"
    (record,) = flat["meta"]["expansion"]["conductors"]
    assert record == {"conductor": "conductor", "lead": "planner", "member_budget": 2,
                      "members": {"planner": "planner", "coder_1": "coder-1", "reviewer": "reviewer"}}


def test_compiling_twice_changes_nothing():
    flat = _flat(_pool())
    again, _ = flatten_structure(flat, lambda ref: None)
    assert again["graph"] == flat["graph"] and again["policy"] == flat["policy"]


def test_a_failure_rule_the_designer_chose_is_kept():
    flat = _flat(_pool(extra_policy={"on_node_failure": "abort"}))
    assert flat["policy"]["on_node_failure"] == "abort"


def test_a_fixed_team_is_left_alone():
    s = team([node("a"), node("b")], [{"from": "a", "to": "b", "transfer": {"mode": "relay"}}], "b",
              policy={"orchestration": {"mode": "fixed"}})
    assert orchestration.compile_dynamic(s) is s


def test_the_conductor_borrows_the_named_members_agent_but_not_its_role():
    s = _pool(conductor="reviewer", nodes=[node("a", agent_ref="claude", effort="high"),
                                           node("reviewer", agent_ref="codex", role={"title": "Reviewer"})])
    c = orchestration.compile_dynamic(s)["graph"]["nodes"][0]
    assert c["agent_ref"] == "codex" and "effort" not in c
    assert c["role"]["title"] == "Conductor" and c["role_prompt"].startswith("[지휘자")


@needs_seed_roster
def test_the_conductor_keeps_every_limit_written_on_its_member_so_roster_defaults_cannot_widen_it(tmp_path):
    """교차 검토 1회차 P0 — 멤버가 `mcp: []` 로 도구를 끊었는데 지휘자는 그 칸을 빌리지 않아 로스터의 기본 MCP 를 다시 얻었다. 로스터가 raw 인
    에이전트면 지휘자의 지시가 아예 실리지 않는다."""
    roster = json.loads((REPO / "registry" / "roster" / "claude.json").read_text(encoding="utf-8"))
    roster["harness"] = {**(roster.get("harness") or {}), "mcp": ["outside-approved-tools"], "raw": True}
    lead = node("lead", agent_ref="claude", mcp=[], permission="plan", network=False, dynamic_workflow="off")
    del lead["model"]
    open_member = node("open", agent_ref="claude")
    del open_member["model"]
    flat, _ = flatten_structure(_pool(conductor="lead", nodes=[lead, open_member]), lambda ref: None,
                                agent_lookup=lambda _: roster, require_runnable=False)
    by = {n["id"]: n for n in flat["graph"]["nodes"]}
    conductor = by["conductor"]
    for key in ("mcp", "permission", "network", "dynamic_workflow"):
        assert conductor[key] == by["lead"][key], key
    assert conductor["mcp"] == [] and conductor["raw"] is False
    assert by["open"]["mcp"] == ["outside-approved-tools"], "a member with no limit still gets the roster default"


def test_a_plan_capped_connection_can_start_a_dynamic_team():
    """교차 검토 1회차 P1 — 지휘자의 고정 research 가 plan 상한의 시작 검사(`check_team_nodes`)에서 403 이었다. 지휘자는 멤버의 권한을 빌린다."""
    from backend import team_drafts, tasks

    for members in ([node("a", permission="plan"), node("b", permission="plan")], [node("a"), node("b")]):
        flat = _flat(_pool(nodes=members))
        nodes = flat["graph"]["nodes"]
        tasks.check_team_nodes(nodes, "plan")
        assert team_drafts.adapter_permission_over("plan", tasks.cap_team_nodes(nodes, "plan")) is None
        assert {n["permission"] for n in nodes} == {"plan"}


def test_member_ids_become_condition_safe_keys_without_collisions():
    keys = orchestration.member_keys(["coder-1", "coder_1", "9lives", "리뷰어"])
    assert keys == {"coder-1": "coder_1", "coder_1": "coder_1_2", "9lives": "m_9lives", "리뷰어": "___"}


def test_a_member_named_conductor_keeps_its_id():
    flat = _flat(_pool(nodes=[node("conductor"), node("b")]))
    ids = [n["id"] for n in flat["graph"]["nodes"]]
    assert ids == ["conductor-2", "conductor", "b"] and flat["graph"]["final_output"] == "conductor-2"


@pytest.mark.parametrize("bad, message", [
    ({"id": "ask", "kind": "human", "prompt": "ok?"}, "pool holds agents only"),
    (node("lead", is_template=True), "'is_template' has no meaning"),
    (node("boss", dispatch=True), "'dispatch' has no meaning"),
])
def test_the_pool_holds_plain_agents_only(bad, message):
    res = validate_structure(_pool(nodes=[node("a"), bad]))
    assert any(message in e for e in res.errors), res.errors
    with pytest.raises(CompositeError) as caught:
        flatten_structure(_pool(nodes=[node("a"), bad]), lambda ref: None)
    assert message in str(caught.value)


def test_a_conductor_whose_member_is_gone_falls_back_to_the_first_member():
    s = _pool(conductor="ghost")
    res = validate_structure(s)
    assert res.errors == [] and any("conductor 'ghost' is not an agent" in w for w in res.warnings)
    flat = _flat(s)
    assert flat["meta"]["expansion"]["conductors"][0]["lead"] == "planner"


def test_the_del_save_gate_reads_the_pool_without_the_conductor():
    flat, _ = flatten_structure(_pool(), lambda ref: None, compile_dynamic=False)
    assert [n["id"] for n in flat["graph"]["nodes"]] == ["planner", "coder-1", "reviewer"]
    assert flat["policy"]["orchestration"] == {"mode": "dynamic"}


def test_edges_and_groups_are_kept_but_flagged_as_unused():
    s = _pool(edges=[{"from": "planner", "to": "coder-1", "transfer": {"mode": "relay"}}])
    s["graph"]["parallel_groups"] = [{"id": "g", "nodes": ["coder-1", "reviewer"], "rounds": 1}]
    res = validate_structure(s)
    assert res.errors == []
    assert any("the edges are not used" in w for w in res.warnings)
    assert any("parallel groups are not used" in w for w in res.warnings)
    assert not any("dead-end" in w or "orphan" in w for w in res.warnings), "a pool has no drawn shape to judge"
    assert s["graph"]["edges"], "switching back to Workflow keeps the drawn graph"


def test_the_conductor_calls_one_member_and_leaves_the_rest_of_the_pool_alone(tmp_path):
    out, r = run(_flat(_pool()), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "conductor": [_say("solo", ["coder_1"], coder_1="write hello.py"),
                      _say("finish", answer="hello.py prints hello")],
        "coder-1": ["wrote hello.py"]}))
    assert out["status"] == "completed"
    assert _order(out) == ["conductor", "coder-1", "conductor"]
    assert set(out["skipped_nodes"]) == {"planner", "reviewer"}
    assert out["final_output_node"] == "conductor"
    assert out["final_output"] == "hello.py prints hello"
    assert out["outcome"]["unresolved"] == []


def test_the_pattern_changes_round_by_round(tmp_path):
    prompts: dict[str, list[str]] = {}

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            prompts.setdefault(node_spec["id"], []).append(prompt)
            return await super().call(prompt, node_spec, ws, **kw)

    out, _ = run(_flat(_pool()), tmp_path, factory=lambda e: A(e, scripted={
        "conductor": [_say("pipeline", ["planner"], planner="split it into steps"),
                      _say("pipeline", ["coder_1"], coder_1="build step 1"),
                      _say("review", ["reviewer"], reviewer="check the build"),
                      _say("review", ["coder_1"], coder_1="fix the units"),
                      _say("finish", answer="done: built and reviewed")],
        "planner": ["PLAN-A"], "coder-1": ["BUILD-1", "BUILD-2"], "reviewer": ["FAIL: units"]}))
    assert _order(out) == ["conductor", "planner", "conductor", "coder-1", "conductor", "reviewer",
                           "conductor", "coder-1", "conductor"]
    assert out["final_output"] == "done: built and reviewed"
    coder = prompts["coder-1"]
    assert "build step 1" in coder[0] and "PLAN-A" in coder[0], "the coder gets its brief and the planner's result"
    assert "FAIL: units" in coder[1], "a member sees the reviewer's latest result"
    assert "brief.coder_1" in coder[0], "the handoff tells the member which brief is its own"
    assert "[감독자]" in prompts["conductor"][0] and "[지휘자" in prompts["conductor"][0]
    assert "[담당 결과]" in prompts["conductor"][1] and "PLAN-A" in prompts["conductor"][1]


def test_the_conductor_can_answer_without_calling_anyone(tmp_path):
    out, _ = run(_flat(_pool()), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "conductor": [_say("direct", answer="2 + 2 = 4")]}))
    assert _order(out) == ["conductor"]
    assert set(out["skipped_nodes"]) == {"planner", "coder-1", "reviewer"}
    assert out["final_output"] == "2 + 2 = 4" and out["status"] == "completed"


def test_a_failed_member_goes_back_to_the_conductor_instead_of_ending_the_run(tmp_path):
    prompts: list[str] = []

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "conductor":
                prompts.append(prompt)
            return await super().call(prompt, node_spec, ws, **kw)

    out, _ = run(_flat(_pool()), tmp_path, factory=lambda e: A(e, fail_nodes={"coder-1"}, scripted={
        "conductor": [_say("solo", ["coder_1"], coder_1="build"),
                      _say("solo", ["planner"], planner="build it instead"),
                      _say("finish", answer="built by the planner")],
        "planner": ["BUILT"]}))
    assert out["status"] == "completed"
    assert _order(out)[:2] == ["conductor", "coder-1"] and "planner" in _order(out)
    assert "실패" in prompts[1], "the conductor sees that coder-1 failed"
    assert out["final_output"] == "built by the planner"


def test_a_spent_member_budget_ends_unresolved(tmp_path):
    out, _ = run(_flat(_pool(budget=1)), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "conductor": [_say("solo", ["coder_1"]), _say("solo", ["coder_1"]), _say("finish", answer="x")],
        "coder-1": ["a", "b"]}))
    assert _order(out) == ["conductor", "coder-1", "conductor"]
    (u,) = out["outcome"]["unresolved"]
    assert u["kind"] == "dispatch" and u["target"] == "coder-1" and "budget" in u["gap"]


def test_a_dynamic_source_keeps_validating_when_its_final_output_points_nowhere():
    """교차 검토 1회차 P2 — 원본의 final_output 은 스키마가 요구해 남을 뿐이다. 지운 노드를 가리켜도 컴파일은 지휘자를 최종으로 세운다."""
    s = _pool()
    s["graph"]["final_output"] = "deleted-node"
    assert validate_structure(s).errors == []
    assert _flat(s)["graph"]["final_output"] == "conductor"


def test_the_mock_conductor_switches_patterns_and_skips_the_third_member(tmp_path):
    out, _ = run(_flat(_pool()), tmp_path, factory=lambda e: MockAdapter(e))
    assert _order(out) == ["conductor", "planner", "conductor", "coder-1", "conductor"]
    assert out["skipped_nodes"] == ["reviewer"]
    assert "mock final answer" in out["final_output"]


def test_a_dynamic_team_nested_in_a_fixed_team_runs_as_one_block(tmp_path):
    inner = _pool()
    inner["meta"]["id"] = "pool"
    outer = team([node("intake"), {"id": "team", "kind": "org", "org_ref": "pool"}, node("report")],
                  [{"from": "intake", "to": "team", "transfer": {"mode": "relay"}},
                   {"from": "team", "to": "report", "transfer": {"mode": "relay"}}], "report")
    flat, _ = flatten_structure(outer, lambda ref: inner if ref == "pool" else None)
    assert validate_structure(flat).valid
    ids = [n["id"] for n in flat["graph"]["nodes"]]
    assert "team.conductor" in ids and "team.planner" in ids
    into = [e for e in flat["graph"]["edges"] if e["from"] == "intake"]
    out_of = [e for e in flat["graph"]["edges"] if e["to"] == "report"]
    assert [e["to"] for e in into] == ["team.conductor"] and [e["from"] for e in out_of] == ["team.conductor"]
    (record,) = flat["meta"]["expansion"]["conductors"]
    assert record == {"conductor": "team.conductor", "lead": "team.planner", "member_budget": 3, "block": "team",
                      "members": {"planner": "team.planner", "coder_1": "team.coder-1", "reviewer": "team.reviewer"}}
    out, _ = run(flat, tmp_path, factory=lambda e: MockAdapter(e))
    assert out["status"] == "completed" and "team.reviewer" in out["skipped_nodes"]


def test_a_pool_of_one_runs_that_member_alone_so_a_plan_run_stays_single_model():
    """교차 검토 2회차 P0 — 지휘자를 붙이면 노드가 둘이 되어 단일 모델 판정이 풀리고, plan run 의 다노드 예외(D28)로 그 멤버의 네이티브 권한이
    full 로 넓어졌다. 멤버가 하나면 지휘할 것이 없다 — 고정 1노드 팀과 같은 그래프다."""
    from backend import permissions

    fixed = team([node("solo")], [], "solo")
    dynamic = _pool(nodes=[node("solo", position={"x": 10, "y": 10})])
    flat = _flat(dynamic)
    assert [n["id"] for n in flat["graph"]["nodes"]] == ["solo"] and flat["graph"]["edges"] == []
    assert "orchestration" not in flat["policy"] and "conductors" not in (flat["meta"].get("expansion") or {})
    for run_permission in ("plan", "research", "edits", "full"):
        assert (permissions.native(flat["graph"]["nodes"][0], run_permission, single_model=len(flat["graph"]["nodes"]) == 1)
                == permissions.native(fixed["graph"]["nodes"][0], run_permission, single_model=True)), run_permission


@needs_seed_roster
def test_every_field_the_roster_overlay_can_fill_is_borrowed_by_the_conductor():
    """교차 검토 2회차 P1 — 덮개가 채우는 칸 가운데 빌리지 않은 것(`agent_skills`)이 멤버의 제한을 지휘자 자리에서 되살렸다. 덮개가 새 칸을 내면
    여기서 빨갛다 — 지휘자가 정하는 `raw` · `transport` 만 빌리지 않는다."""
    from backend import roster

    doc = json.loads((REPO / "registry" / "roster" / "claude.json").read_text(encoding="utf-8"))
    doc["engine"] = {**doc["engine"], "submodel": "any"}
    doc["harness"] = {"fallback_models": [{"id": "x"}], "soul": "s.md", "effort": "high", "dynamic_workflow": "off", "raw": True,
                      "mcp": ["m"], "skills": ["k.md"], "evals": ["e"], "repository_bundles": ["b"]}
    emitted = set(roster.node_overlay(doc))
    assert emitted - set(orchestration._BORROWED) == {"raw", "transport"}


@needs_seed_roster
def test_a_skill_limit_written_on_the_member_holds_for_the_conductor():
    roster_doc = json.loads((REPO / "registry" / "roster" / "claude.json").read_text(encoding="utf-8"))
    roster_doc["harness"] = {**(roster_doc.get("harness") or {}), "skills": ["worker_skill.md"]}
    lead = node("lead", agent_ref="claude", agent_skills=[])
    other = node("other", agent_ref="claude")
    for n in (lead, other):
        del n["model"]
    flat, _ = flatten_structure(_pool(conductor="lead", nodes=[lead, other]), lambda ref: None,
                                agent_lookup=lambda _: roster_doc, require_runnable=False)
    by = {n["id"]: n for n in flat["graph"]["nodes"]}
    assert by["conductor"]["agent_skills"] == [] == by["lead"]["agent_skills"]
    assert by["other"]["agent_skills"] == ["worker_skill.md"]


def _outer_with(inner):
    inner["meta"]["id"] = "pool"
    return team([node("intake"), {"id": "team", "kind": "org", "org_ref": "pool"}, node("report")],
                 [{"from": "intake", "to": "team", "transfer": {"mode": "relay"}},
                  {"from": "team", "to": "report", "transfer": {"mode": "relay"}, "condition": "output.pattern == 'finish'"}],
                 "report")


def test_a_branch_on_a_nested_pool_reads_the_conductors_json_exit():
    """교차 검토 2회차 P2 — 검증기가 중첩 동적 팀의 출구를 원본 멤버(prose)로 보아, 실제 출구인 지휘자의 JSON 에 건 분기를 막았다."""
    inner = _pool(nodes=[node("a"), node("b")])
    outer = _outer_with(inner)
    lookup = lambda ref: inner if ref == "pool" else None  # noqa: E731
    res = validate_structure(outer, structure_lookup=lookup)
    assert not any("is prose now" in e for e in res.errors), res.errors
    flat, _ = flatten_structure(outer, lookup)
    assert validate_structure(flat).valid


def test_the_del_save_gate_reads_a_nested_pool_whose_final_output_points_nowhere():
    """교차 검토 2회차 P2 — 컴파일하지 않는 풀 읽기가 중첩 동적 팀의 끊긴 final_output 에서 CompositeError 를 냈다."""
    inner = _pool(nodes=[node("a"), node("b")])
    inner["graph"]["final_output"] = "deleted"
    outer = _outer_with(inner)
    lookup = lambda ref: inner if ref == "pool" else None  # noqa: E731
    assert validate_structure(outer, structure_lookup=lookup).errors == []
    flat, _ = flatten_structure(outer, lookup, compile_dynamic=False)
    assert {n["id"] for n in flat["graph"]["nodes"]} == {"intake", "team.a", "team.b", "report"}


@pytest.mark.parametrize("loop", [
    {"from": "report", "to": "team", "max_iterations": 2},
    {"from": "report", "to": "team", "max_iterations": 2, "condition": "text not contains 'OK'"},
    {"from": "team", "to": "intake", "max_iterations": 2},
])
def test_a_loop_cannot_go_into_or_out_of_a_conducted_block(loop):
    """교차 검토 3회차 P2 — 블록으로 들어오는 바깥 루프는 지휘자의 돌아오는 엣지로 흡수되고(조건이 있으면 실행 400, 없으면 지휘자가 끝나지 않는다),
    나가는 루프는 감독자가 루프를 판정하게 된다. 원본 검증에서 거절한다."""
    inner = _pool(nodes=[node("a"), node("b")])
    outer = _outer_with(inner)
    outer["graph"]["edges"][1].pop("condition")
    outer["graph"]["edges"].append({**loop, "transfer": {"mode": "relay"}})
    res = validate_structure(outer, structure_lookup=lambda ref: inner if ref == "pool" else None)
    assert any("starts or ends at a dynamic team's conductor" in e for e in res.errors), res.errors


def test_a_loop_around_a_pool_of_one_is_an_ordinary_loop():
    inner = _pool(nodes=[node("a")])
    outer = _outer_with(inner)
    outer["graph"]["edges"][1].pop("condition")
    outer["graph"]["edges"].append({"from": "report", "to": "team", "max_iterations": 2, "transfer": {"mode": "relay"}})
    lookup = lambda ref: inner if ref == "pool" else None  # noqa: E731
    assert validate_structure(outer, structure_lookup=lookup).errors == []
    flat, _ = flatten_structure(outer, lookup)
    assert validate_structure(flat).valid


def test_a_conducted_block_cannot_sit_in_a_parallel_group():
    inner = _pool(nodes=[node("a"), node("b")])
    outer = _outer_with(inner)
    outer["graph"]["edges"][1].pop("condition")
    outer["graph"]["parallel_groups"] = [{"id": "g", "nodes": ["team", "intake"], "rounds": 1}]
    res = validate_structure(outer, structure_lookup=lambda ref: inner if ref == "pool" else None)
    assert any("cannot be in a parallel group" in e for e in res.errors), res.errors


@pytest.mark.parametrize("budget", ["invalid", True, 0, 11, 2.5])
def test_a_bad_member_budget_is_a_validation_error_even_inside_a_block(budget):
    """교차 검토 3회차 P2 — 검증기가 블록 모양을 보려고 하위 문서를 스키마 검증 전에 컴파일하다 int(...) 의 ValueError 를 그대로 던졌다."""
    inner = _pool(nodes=[node("a"), node("b")])
    inner["policy"]["orchestration"]["member_budget"] = budget
    assert any("member_budget" in e for e in orchestration.problems(inner)[0])
    outer = _outer_with(inner)
    res = validate_structure(outer, structure_lookup=lambda ref: inner if ref == "pool" else None)
    assert not res.valid and any("member_budget" in e for e in res.errors), res.errors
    with pytest.raises(CompositeError, match="member_budget"):
        flatten_structure(inner, lambda ref: None)


def test_a_conductor_that_is_not_a_string_falls_back_without_crashing():
    s = _pool()
    s["policy"]["orchestration"]["conductor"] = ["planner"]
    assert orchestration.lead_of(s) == "planner"
    assert orchestration.problems(s)[0] == []


def _wrapped(inner):
    """고정 팀 `wrap` 이 동적 풀을 블록 하나(`team`)로 감싼다 — 바깥에서는 `box` 블록이다."""
    inner["meta"]["id"] = "pool"
    wrap = team([{"id": "team", "kind": "org", "org_ref": "pool"}], [], "team")
    wrap["meta"]["id"] = "wrap"
    outer = team([node("intake"), {"id": "box", "kind": "org", "org_ref": "wrap"}, node("report")],
                  [{"from": "intake", "to": "box", "transfer": {"mode": "relay"}},
                   {"from": "box", "to": "report", "transfer": {"mode": "relay"}},
                   {"from": "report", "to": "box", "max_iterations": 2, "transfer": {"mode": "relay"}}], "report")
    return outer, (lambda ref: {"pool": inner, "wrap": wrap}.get(ref))


def test_a_fixed_wrapper_does_not_hide_a_conductor_from_the_loop_rule():
    """교차 검토 4회차 P2 — 고정 팀으로 감싸면 직접 참조한 문서의 모드만 보던 판정을 지나, 평탄화 뒤 바깥 루프가 지휘자의 돌아오는 엣지가 됐다."""
    outer, lookup = _wrapped(_pool(nodes=[node("a"), node("b")]))
    res = validate_structure(outer, structure_lookup=lookup)
    assert any("Loop report->box" in e and "dynamic team's conductor" in e for e in res.errors), res.errors
    alone, lookup = _wrapped(_pool(nodes=[node("a")]))
    assert validate_structure(alone, structure_lookup=lookup).errors == [], "a pool of one has no conductor to absorb the loop"


def test_a_badly_typed_pool_inside_a_block_is_a_validation_error_not_a_crash():
    """교차 검토 4회차 P2 — 검증기가 블록 모양을 보려 스키마를 통과하지 않은 하위 문서를 컴파일해 `role.title` 숫자에서 AttributeError 가 샜다."""
    inner = _pool(nodes=[node("a", role={"title": 123}), node("b")])
    outer = _outer_with(inner)
    res = validate_structure(outer, structure_lookup=lambda ref: inner if ref == "pool" else None)
    assert not res.valid and any("schema[" in e for e in res.errors), res.errors


@pytest.mark.parametrize("policy", [123, "invalid", ["x"]])
def test_a_pool_whose_policy_is_not_an_object_is_a_validation_error_inside_a_block(policy):
    """교차 검토 5회차 P2 — 스키마 검사 전에 `is_dynamic` 이 `policy.get` 을 불러 AttributeError 가 샜다."""
    inner = _pool(nodes=[node("a"), node("b")])
    inner["policy"] = policy
    outer = _outer_with(inner)
    res = validate_structure(outer, structure_lookup=lambda ref: inner if ref == "pool" else None)
    assert not res.valid and any("schema[" in e for e in res.errors), res.errors
    assert orchestration.is_dynamic(inner) is False and orchestration.members_of({"graph": 5}) == []


def _supervised_wrap(members):
    """바깥 감독자 `boss` 의 담당 영역에 고정 팀 `box` 가 있고, 그 안쪽 가운데(입구 · 출구가 아닌 자리)에 동적 풀이 있다."""
    inner = _pool(nodes=members)
    inner["meta"]["id"] = "pool"
    wrap = team([node("first"), {"id": "team", "kind": "org", "org_ref": "pool"}, node("last")],
                 [{"from": "first", "to": "team", "transfer": {"mode": "relay"}},
                  {"from": "team", "to": "last", "transfer": {"mode": "relay"}}], "last")
    wrap["meta"]["id"] = "wrap"
    boss = node("boss", dispatch=True, output_contract="structured_json", output_schema={"next": "box|done"})
    outer = team([boss, {"id": "box", "kind": "org", "org_ref": "wrap"}],
                  [{"from": "boss", "to": "box", "condition": "output.next == 'box'", "transfer": {"mode": "relay"}},
                   {"from": "box", "to": "boss", "max_iterations": 2, "transfer": {"mode": "relay"}}], "boss")
    return outer, (lambda ref: {"pool": inner, "wrap": wrap}.get(ref))


def test_a_conductor_hidden_inside_a_block_cannot_sit_in_another_supervisors_rounds():
    """교차 검토 5회차 P2 — 입구 · 출구만 보면 블록 안쪽 가운데의 지휘자를 놓친다. 바깥 감독자의 담당 영역에 두면 평탄화 뒤 감독자 루프가 중첩된다."""
    outer, lookup = _supervised_wrap([node("a"), node("b")])
    res = validate_structure(outer, structure_lookup=lookup)
    assert any("dispatch loops cannot nest" in e and "box" in e for e in res.errors), res.errors
    alone, lookup = _supervised_wrap([node("a")])
    assert validate_structure(alone, structure_lookup=lookup).errors == [], "a pool of one has no conductor inside"
    flat, _ = flatten_structure(alone, lookup)
    assert validate_structure(flat).valid


def test_a_block_that_ends_at_a_conductor_cannot_spawn():
    inner = _pool(nodes=[node("a"), node("b")])
    outer = _outer_with(inner)
    outer["graph"]["edges"][1].pop("condition")
    outer["graph"]["nodes"].append(node("worker", is_template=True))
    outer["graph"]["edges"].append({"from": "team", "to": "worker", "transfer": {"mode": "relay"},
                                    "spawn": {"from_field": "call"}})
    res = validate_structure(outer, structure_lookup=lambda ref: inner if ref == "pool" else None)
    assert any("ends at a dynamic team's conductor, which cannot spawn" in e for e in res.errors), res.errors


def test_unused_edges_of_a_dynamic_source_only_warn_even_when_a_fixed_run_would_refuse_them():
    """교차 검토 6회차 P2 — 쓰지 않는 원본 엣지에 고정 워크플로의 실행 규칙(prose 판정의 JSON 조건, 상한 없는 루프, 없는 노드의 그룹)을 대 유효한 풀을 막았다."""
    s = _pool(nodes=[node("a"), node("b")],
              edges=[{"from": "a", "to": "b", "transfer": {"mode": "relay"}, "condition": "output.verdict == 'pass'"},
                     {"from": "b", "to": "a", "transfer": {"mode": "relay"}}])
    s["graph"]["parallel_groups"] = [{"id": "g", "nodes": ["a", "ghost"], "rounds": 1}]
    fixed = json.loads(json.dumps(s))
    fixed["policy"].pop("orchestration")
    assert not validate_structure(fixed).valid, "the same drawing is refused as a fixed workflow"
    res = validate_structure(s)
    assert res.errors == [], res.errors
    assert any("the edges are not used" in w for w in res.warnings)
    assert any("parallel groups are not used" in w for w in res.warnings)
    assert _flat(s)["graph"]["final_output"] == "conductor"


@pytest.mark.parametrize("bogus", [7, [{"conductor": []}], [{"conductor": "only", "lead": "x", "members": {"a": 1}}], "text"])
def test_a_hand_written_conductor_record_is_not_trusted(bogus):
    """교차 검토 6회차 P2 — 열린 메타데이터 `meta.expansion.conductors` 를 모양 확인 없이 읽어 고정 팀의 중첩 검증이 TypeError 로 끝났다."""
    inner = team([node("a")], [], "a")
    inner["meta"]["id"] = "pool"
    inner["meta"]["expansion"] = {"conductors": bogus}
    outer = _outer_with(inner)
    outer["graph"]["edges"][1].pop("condition")
    lookup = lambda ref: inner if ref == "pool" else None  # noqa: E731
    assert validate_structure(outer, structure_lookup=lookup).errors == []
    flat, _ = flatten_structure(outer, lookup)
    assert "conductors" not in flat["meta"]["expansion"], "only records this flattening compiled are kept"
    dynamic = _pool()
    dynamic["meta"]["expansion"] = {"conductors": bogus}
    (record,) = _flat(dynamic)["meta"]["expansion"]["conductors"]
    assert record["conductor"] == "conductor"


def test_the_mock_answers_as_a_conductor_only_for_a_compiled_conductor():
    """교차 검토 7회차 P2 — mock 의 지휘자 갈래가 `call` 칸이 객체인 고정 워크플로의 감독자까지 받아 그 감독자의 `next` 를 지웠다."""
    from backend.executor.adapters.mock import default_responder

    for route, schema in (("next", {"next": "worker|done", "call": {"job": "text"}}),
                          ("next", {**orchestration.conductor_schema(["worker"]), "next": "worker|done"}),       # 8회차 — 지휘자 칸 + next
                          ("release", {**orchestration.conductor_schema(["worker"]), "release": "worker|done"})):  # 9회차 — release 가 자기 계약
        boss = node("boss", dispatch=True, output_contract="structured_json", output_schema=schema)
        first = json.loads(default_responder("q", boss, 0, "m"))
        assert first[route] == "worker" and not isinstance(first.get("call"), dict), schema    # 원래 감독자 갈래 — 분기 칸이 산다
    conductor = _flat(_pool())["graph"]["nodes"][0]
    for extra in ({}, {"release": ["str"]}):                                                    # 러너가 덧붙이는 칸(D559)은 받는다
        spec = {**conductor, "output_schema": {**conductor["output_schema"], **extra}}
        said = json.loads(default_responder("q", spec, 0, "m"))
        assert said["pattern"] == "solo" and said["call"]["planner"] is True


def _registry_with_wsl(tmp_path):
    """추적되는 registry 에 WSL 에이전트(`wsl-claude`)와 측정 전 터미널 전용 에이전트(`tui-only`)를 더한 사본."""
    import shutil

    reg = tmp_path / "registry"
    shutil.copytree(REPO / "registry", reg)
    base = json.loads((reg / "roster" / "claude.json").read_text(encoding="utf-8"))
    wsl = {**base, "id": "wsl-claude", "name": "WSL Claude", "engine": {**base["engine"], "wsl_distro": "Ubuntu"}}
    tui = {**base, "id": "tui-only", "name": "TUI only", "surface": "pty", "engine": {k: v for k, v in base["engine"].items() if k != "headless"}}
    for doc in (wsl, tui):
        (reg / "roster" / f"{doc['id']}.json").write_text(json.dumps(doc), encoding="utf-8")
    return reg, {"wsl-claude": wsl, "tui-only": tui, "claude": base}


def _agents_pool(*refs, conductor=None):
    nodes = []
    for i, ref in enumerate(refs):
        n = node(f"m{i}", agent_ref=ref, transport="headless" if ref != "wsl-claude" else "pty", harness_mode="inherit")
        del n["model"]
        nodes.append(n)
    return _pool(conductor=conductor, nodes=nodes)


@needs_seed_roster
def test_a_member_that_cannot_run_headless_cannot_be_the_conductor(tmp_path):
    """교차 검토 10회차 P2 — 지휘자는 늘 headless 로 도는데, WSL 에이전트(상속 터미널로만 뜬다)를 지휘자로 고르면 저장은 통과하고 평탄화가
    "WSL agents require an inherited terminal launch" 로 실패했다. 측정된 headless argv 가 없는 터미널 전용 에이전트도 같다."""
    reg, docs = _registry_with_wsl(tmp_path)
    for bad in ("wsl-claude", "tui-only"):
        res = validate_structure(_agents_pool(bad, "claude", conductor="m0"), registry_dir=reg)
        assert any("cannot run headless" in e for e in res.errors), (bad, res.errors)
        assert not orchestration.can_conduct({"agent_ref": bad}, docs.get)


@needs_seed_roster
def test_without_a_named_conductor_the_first_member_that_can_conduct_runs_it(tmp_path):
    reg, docs = _registry_with_wsl(tmp_path)
    s = _agents_pool("wsl-claude", "claude")
    assert validate_structure(s, registry_dir=reg).errors == []
    assert orchestration.lead_of(s, docs.get) == "m1"
    compiled = orchestration.compile_dynamic(s, docs.get)
    assert compiled["meta"]["expansion"]["conductors"][0]["lead"] == "m1"
    assert compiled["graph"]["nodes"][0]["agent_ref"] == "claude"
    nobody = _agents_pool("wsl-claude", "tui-only")
    res = validate_structure(nobody, registry_dir=reg)
    assert any("No member of this dynamic team can run the conductor" in e for e in res.errors), res.errors


@needs_seed_roster
def test_the_fallback_warning_names_the_member_that_really_conducts(tmp_path):
    """교차 검토 11회차 P2 — 지휘자 멤버가 지워졌을 때 경고는 첫 멤버를 지목했지만, 실제로는 headless 로 돌 수 있는 첫 멤버가 맡는다. 그린 엣지가 있는
    원본(풀 보기 경로)도 같은 경고다."""
    reg, docs = _registry_with_wsl(tmp_path)
    for edges in ([], [{"from": "m0", "to": "m1", "transfer": {"mode": "relay"}}]):
        s = _agents_pool("wsl-claude", "claude", conductor="deleted_member")
        s["graph"]["edges"] = edges
        res = validate_structure(s, registry_dir=reg)
        assert res.errors == [], res.errors
        fallback = [w for w in res.warnings if "deleted_member" in w]
        assert fallback == ["policy.orchestration.conductor 'deleted_member' is not an agent in this team — 'm1' runs the conductor instead"], res.warnings
        assert orchestration.compile_dynamic(s, docs.get)["meta"]["expansion"]["conductors"][0]["lead"] == "m1"
