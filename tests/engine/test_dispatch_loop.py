"""감독자 루프(D137) — 회차마다 감독자의 답으로 다음 담당을 다시 고른다.

예전엔 감독자 모양(관리자 → 담당들 → 관리자)을 그려도 분기가 한 번만 판정됐다. 재시도 루프의 본문은 위상에서 나온 고정
목록이고, 처음에 안 고른 담당은 스킵 집합에 남아 다시 돌지 않았다 — 같은 담당만 되풀이하다 completed 가 됐다(2026-09-29 실측).
`dispatch: true` 인 노드는 담당이 돌아올 때마다 다시 불려 조건을 새로 평가한다. 담당은 캔버스에 그린 엣지로만 고른다.
"""
from __future__ import annotations

import json

import pytest

from backend.executor.adapters.mock import MockAdapter
from backend.schema.validator import validate_structure

from _m2_helpers import edge, events_of, node, run, team

@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    """안전망 — 이 파일의 어떤 테스트도 실제 TUI 를 띄우지 않는다(pty 전송로로 새면 여기서 멈춘다)."""
    import backend.executor.team_runner as tr

    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(tr, "PtySession", _refuse)


M = {"next": "builder|checker|finish", "note": "str"}


def _m(nxt: str, note: str = "") -> str:
    return json.dumps({"next": nxt, "note": note})


def _j(nid, schema, **extra):
    return node(nid, output_contract="structured_json", output_schema=dict(schema), **extra)


def _supervisor(cap: int = 3) -> dict:
    s = team(
        [_j("manager", M, dispatch=True), node("builder"), node("checker"), node("finish")],
        [edge("manager", "builder", condition="output.next == 'builder'"),
         edge("manager", "checker", condition="output.next == 'checker'"),
         edge("manager", "finish", condition="output.next == 'finish'"),
         edge("builder", "manager", max_iterations=cap),
         edge("checker", "manager", max_iterations=cap)],
        "finish")
    s["graph"]["final_outputs"] = ["finish", "manager"]
    return s


def _order(out) -> list[str]:
    return [e["node"] for e in out["node_executions"]]


def test_the_manager_switches_workers_round_by_round(tmp_path):
    s = _supervisor()
    assert validate_structure(s).errors == []
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("builder"), _m("checker"), _m("builder"), _m("checker"), _m("finish")],
        "builder": ["draft v1", "draft v2"], "checker": ["FAIL: units", "PASS"], "finish": ["done"]}))
    assert out["status"] == "completed"
    assert _order(out) == ["manager", "builder", "manager", "checker", "manager", "builder", "manager",
                           "checker", "manager", "finish"]
    assert out["loop_counts"] == {"builder->manager": 2, "checker->manager": 2}
    assert out["outcome"]["unresolved"] == []
    assert out["final_output_node"] == "finish"


def test_workers_see_each_others_latest_output(tmp_path):
    """담당끼리는 엣지가 없다 — 공유 칠판이 없으면 검증 담당이 작성본을 못 보고 감독자의 한 줄 지시만 받는다."""
    out, _ = run(_supervisor(), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("builder"), _m("checker"), _m("builder"), _m("finish")],
        "builder": ["DRAFT-ONE", "DRAFT-TWO"], "checker": ["FAIL: add units"]}))
    by = {}
    for e in out["node_executions"]:
        by.setdefault(e["node"], []).append(e["prompt_composed"])
    assert "[동료의 직전 결과]" not in by["builder"][0], "처음엔 볼 동료가 없다"
    assert "DRAFT-ONE" in by["checker"][0], "검증 담당은 최신 작성본을 본다"
    assert "FAIL: add units" in by["builder"][1], "작성 담당은 검증 결과를 본다"
    assert "DRAFT-ONE" in by["builder"][1], "앞 시도는 [너의 직전 시도]로 온다"


def test_each_return_brings_the_worker_result_back_to_the_manager(tmp_path):
    prompts: dict[str, list[str]] = {}

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            prompts.setdefault(node_spec["id"], []).append(prompt)
            return await super().call(prompt, node_spec, ws, **kw)

    run(_supervisor(), tmp_path, factory=lambda e: A(e, scripted={
        "manager": [_m("builder", "write it"), _m("finish")], "builder": ["BUILT-7"]}))
    first, second = prompts["manager"]
    assert "[감독자]" in first and "남은 예산: builder 3회, checker 3회" in first
    assert "[담당 결과]" in second and "BUILT-7" in second
    assert "남은 예산: builder 2회, checker 3회" in second
    assert "write it" in prompts["builder"][0], "담당은 감독자의 지시를 엣지로 받는다"


def test_a_worker_that_was_never_picked_is_skipped(tmp_path):
    out, r = run(_supervisor(), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("builder"), _m("finish")], "builder": ["x"]}))
    assert out["status"] == "completed"
    assert "checker" in out["skipped_nodes"]
    assert r.node_states["checker"]["state"] == "skipped"
    assert r.node_states["builder"]["state"] == "done"


def test_picking_a_worker_whose_budget_is_spent_ends_unresolved_without_running_it(tmp_path):
    out, r = run(_supervisor(cap=1), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("builder"), _m("builder"), _m("finish")], "builder": ["a", "b"]}))
    assert _order(out) == ["manager", "builder", "manager"]
    (u,) = out["outcome"]["unresolved"]
    assert u["kind"] == "dispatch" and u["checker"] == "manager" and u["target"] == "builder"
    assert "budget" in u["gap"]
    assert any(ev["event"] == "loop_exhausted" for ev in events_of(r))
    assert out["outcome"]["verifier_verdict"] == "fail"
    # 감독자 루프의 미해결은 검증이 아니라 일이 안 끝난 것이다(D410) — verification_failed 가 아니고 종전대로 completed(종료 코드 1)다
    assert out["status"] == "completed"


def test_the_same_state_and_the_same_pick_is_a_stall(tmp_path):
    out, r = run(_supervisor(cap=6), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("builder")], "builder": ["same output"]}))
    assert _order(out) == ["manager", "builder", "manager", "builder", "manager"]
    (u,) = out["outcome"]["unresolved"]
    assert u["kind"] == "dispatch" and u.get("stalled") is True
    assert any(ev["event"] == "loop_stalled" for ev in events_of(r))


def test_a_new_pick_on_the_same_outputs_is_not_a_stall(tmp_path):
    """checker 가 같은 글을 두 번 내도 감독자의 다음 선택이 다르면 진전이다 — 담당들의 출력만 보면 오판한다."""
    out, _ = run(_supervisor(), tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("checker"), _m("builder"), _m("checker"), _m("finish")],
        "builder": ["fix"], "checker": ["FAIL"]}))
    assert out["outcome"]["unresolved"] == []
    assert _order(out)[-1] == "finish"


def test_an_unreadable_decision_ends_the_loop_as_an_untaken_branch(tmp_path):
    """판정을 못 읽으면 어느 담당도 안 고른 것이 아니라 **못 읽은 것**이다 — 분기 미해결로 남고 run 은 답 없이 실패한다."""
    s = _supervisor()
    s["policy"]["on_node_failure"] = "skip"
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("builder"), "not json at all"], "builder": ["x"]}))
    assert [u.get("kind") for u in out["outcome"]["unresolved"]] == ["branch"]
    assert _order(out) == ["manager", "builder", "manager"]
    assert out["status"] == "failed"


def test_an_outer_loop_redispatches_through_the_manager(tmp_path):
    s = _supervisor()
    g = s["graph"]
    g["nodes"] = [node("planner")] + g["nodes"] + [_j("reviewer", {"verdict": "pass|fail"})]
    g["edges"] += [edge("planner", "manager"), edge("finish", "reviewer"),
                   edge("reviewer", "planner", condition="output.verdict != 'pass'", max_iterations=1)]
    g["final_output"], g["final_outputs"] = "reviewer", ["reviewer"]
    res = validate_structure(s)
    assert res.errors == [], res.errors
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [_m("builder"), _m("finish"), _m("checker"), _m("finish")],
        "builder": ["b1"], "checker": ["c1"],
        "reviewer": [json.dumps({"verdict": "fail"}), json.dumps({"verdict": "pass"})]}))
    assert out["status"] == "completed"
    assert _order(out) == ["planner", "manager", "builder", "manager", "finish", "reviewer",
                           "planner", "manager", "checker", "manager", "finish", "reviewer"]
    assert out["outcome"]["unresolved"] == []


def test_a_worker_that_spawns_respawns_each_time_it_is_picked(tmp_path):
    s = team(
        [_j("manager", {"next": "lead|finish"}, dispatch=True),
         _j("lead", {"subtasks": "list", "final_answer": "str"}),
         _j("worker", {"result": "str"}, is_template=True), node("finish")],
        [edge("manager", "lead", condition="output.next == 'lead'"),
         edge("manager", "finish", condition="output.next == 'finish'"),
         edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
         edge("worker", "lead", max_iterations=1),
         edge("lead", "manager", max_iterations=2)],
        "finish")
    s["graph"]["final_outputs"] = ["finish", "manager"]
    assert validate_structure(s).errors == []
    split = json.dumps({"subtasks": ["a", "b"], "final_answer": ""})
    merged = json.dumps({"subtasks": [], "final_answer": "merged"})
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "manager": [json.dumps({"next": "lead"}), json.dumps({"next": "lead"}), json.dumps({"next": "finish"})],
        "lead": [split, merged, split, merged]}))
    workers = [n for n in _order(out) if n.startswith("worker#")]
    assert workers == ["worker#0", "worker#1"] * 2, workers
    assert out["loop_counts"]["lead->manager"] == 2


def test_resume_restores_the_workers_and_does_not_rerun_a_finished_loop(tmp_path):
    scripted = {"manager": [_m("builder"), _m("finish")], "builder": ["B"], "finish": ["F"]}
    out, _ = run(_supervisor(), tmp_path / "a", factory=lambda e: MockAdapter(e, scripted=scripted))
    calls: list[str] = []

    class A(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            calls.append(node_spec["id"])
            return await super().call(prompt, node_spec, ws, **kw)

    again, r = run(_supervisor(), tmp_path / "b", factory=lambda e: A(e, scripted=scripted), resume_from=out)
    assert calls == [], calls
    assert again["status"] == "completed"
    assert r.outputs["builder"].text == "B"
    assert "builder" not in again["skipped_nodes"] or r.node_states["builder"]["reason"] == "resume"


def test_a_worker_that_ran_is_not_skipped_when_a_later_worker_aborts_the_run(tmp_path):
    """담당의 실패가 run 을 멈춰도(on_node_failure abort) 앞 회차에 돈 담당은 스킵이 아니다.

    회차 머리가 영역 전체를 스킵으로 되돌려 두는데, 돈 담당을 다시 빼는 줄이 루프 뒤에 있어 예외가 그 줄을 건너뛰었다 —
    실 run 15cd146ebcc2(2026-09-29)에서 checker 가 시간 초과로 run 을 멈추자 돌고 끝난(done) builder 가 skipped_nodes 에 실렸다.
    """
    out, r = run(_supervisor(), tmp_path, factory=lambda e: MockAdapter(
        e, scripted={"manager": [_m("builder"), _m("checker")], "builder": ["draft"]}, fail_nodes={"checker"}))
    assert out["status"] == "failed"
    assert [(e["node"], e["status"]) for e in out["node_executions"]] == [
        ("manager", "ok"), ("builder", "ok"), ("manager", "ok"), ("checker", "failed")]
    assert r.node_states["builder"]["state"] == "done"
    assert out["skipped_nodes"] == []


# ── validator ──────────────────────────────────────────────────────────
def _errs(s) -> list[str]:
    return validate_structure(s).errors


def test_a_return_edge_needs_a_cap_and_takes_no_condition():
    s = _supervisor()
    s["graph"]["edges"][3].pop("max_iterations")
    s["graph"]["edges"][3]["condition"] = "text contains 'x'"
    errs = " | ".join(_errs(s))
    assert "needs max_iterations" in errs and "takes no condition" in errs


def test_dispatch_needs_a_conditional_pick_and_a_return():
    s = _supervisor()
    for e in s["graph"]["edges"]:
        e.pop("condition", None)
    assert any("needs a condition on its edge" in x for x in _errs(s))
    s2 = _supervisor()
    s2["graph"]["edges"] = s2["graph"]["edges"][:3]
    assert any("needs a loop edge back" in x for x in _errs(s2))


def test_dispatch_region_rules():
    s = _supervisor()
    s["graph"]["parallel_groups"] = [{"id": "g", "nodes": ["builder", "checker"]}]
    assert any("cannot be in a parallel group" in x for x in _errs(s))
    s2 = _supervisor()
    s2["graph"]["nodes"].append(node("spec"))
    s2["graph"]["edges"].append(edge("spec", "builder"))
    assert any("does not wait for it" in x for x in _errs(s2))
    s3 = _supervisor()
    s3["graph"]["nodes"][1] = {**s3["graph"]["nodes"][1], "dispatch": True}
    assert any("cannot nest" in x or "needs a loop edge back" in x for x in _errs(s3))


def test_only_an_agent_node_can_dispatch():
    s = _supervisor()
    s["graph"]["nodes"][0] = {"id": "manager", "kind": "human", "dispatch": True}
    assert any("only an agent node" in x for x in _errs(s))


def test_a_skipped_manager_skips_its_workers_even_with_other_live_inputs(tmp_path):
    """감독자가 분기로 건너뛰어지면 담당도 건너뛴다 — 감독자의 상류(router)가 담당에게 직접 주는 입력이 살아 있어도.
    그 규칙이 없으면 스케줄러가 builder 를 감독자 없이 한 번 돌렸다."""
    s = _supervisor()
    g = s["graph"]
    g["nodes"] = [_j("router", {"route": "team|none"}), node("solo")] + g["nodes"]
    g["edges"] += [edge("router", "solo", condition="output.route == 'none'"),
                   edge("router", "manager", condition="output.route == 'team'"),
                   edge("router", "builder")]
    g["final_output"], g["final_outputs"] = "solo", ["solo", "finish", "manager"]
    assert validate_structure(s).errors == []
    out, _ = run(s, tmp_path, factory=lambda e: MockAdapter(e, scripted={
        "router": [json.dumps({"route": "none"})], "solo": ["alone"]}))
    assert out["status"] == "completed"
    assert "builder" not in _order(out) and "manager" not in _order(out)
    assert {"manager", "builder", "checker"} <= set(out["skipped_nodes"])
