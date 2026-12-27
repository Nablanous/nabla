"""검증기가 병렬 + 집계의 배선을 저장 시점에 잰다(D563). 돌 수 없으면 ERROR, 돌지만 병렬이나 집계가 되지 않으면 WARNING 이다."""
from __future__ import annotations

import pytest

from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, edge, node, team

CRITERIA = {"criteria": [{"id": "accuracy", "weight": 2}]}


def judge(**aggregate) -> dict:
    n = node("judge", aggregate={**CRITERIA, **aggregate})
    del n["output_contract"]
    return n


def wired(*, groups=True, loops=(), judge_node=None, **policy) -> dict:
    nodes = [node("plan"), node("a"), node("b"), judge_node or judge(), node("next")]
    edges = [edge("plan", "a"), edge("plan", "b"), edge("a", "judge"), edge("b", "judge"), edge("judge", "next", condition="output.decision == 'advance'"), *loops]
    return team(nodes, edges, "next", policy=policy, groups=[{"id": "g", "nodes": ["a", "b"]}] if groups else [])


def check(struct: dict):
    return validate_structure(struct, registry_dir=REGISTRY)


def test_a_fan_out_with_an_aggregate_is_valid_and_quiet():
    v = check(wired())
    assert v.valid, v.errors
    assert not [w for w in v.warnings if "judge" in w or "one after another" in w]


def test_a_condition_on_the_aggregate_reads_its_fixed_fields():
    v = check(wired(loops=[edge("judge", "plan", condition="output.decision == 'retry'", max_iterations=2)]))
    assert v.valid, v.errors
    assert not [w for w in v.warnings if "outputs JSON" in w or "decision" in w]


@pytest.mark.parametrize("change,message", [
    ({"aggregate": {"criteria": []}}, "criteria"),
    ({"aggregate": {"criteria": [{"id": "x"}, {"id": "x"}]}}, "different ids"),
    ({"aggregate": {**CRITERIA, "candidates": ["a", "ghost"]}}, "no edge into this node"),
    ({"aggregate": {**CRITERIA, "min_candidates": 3}}, "only 2 candidates"),
    ({"output_schema": {"verdict": "pass|fail"}}, "sets the output itself"),
    ({"output_contract": "prose"}, "sets the output itself"),
])
def test_a_declaration_that_cannot_run_is_an_error(change, message):
    v = check(wired(judge_node={**judge(), **change}))
    assert not v.valid and any(message in e for e in v.errors), v.errors


def test_one_candidate_is_not_a_comparison():
    s = team([node("a"), judge()], [edge("a", "judge")], "judge")
    v = check(s)
    assert not v.valid and any("at least two candidates" in e for e in v.errors)


def test_one_template_counts_as_many_candidates():
    plan = node("plan", output_contract="structured_json", output_schema={"subtasks": "list", "final_answer": "str"})
    s = team([plan, node("worker", is_template=True), judge(min_candidates=2)],
              [edge("plan", "worker", spawn={"from_field": "subtasks", "max_instances": 3}), edge("worker", "judge")], "judge")
    v = check(s)
    assert v.valid, v.errors


def test_a_template_and_a_context_edge_can_declare_the_candidates():
    plan = node("plan", output_contract="structured_json", output_schema={"subtasks": "list", "final_answer": "str"})
    s = team([plan, node("worker", is_template=True), judge(candidates=["worker"])],
              [edge("plan", "worker", spawn={"from_field": "subtasks", "max_instances": 3}), edge("worker", "judge"), edge("plan", "judge")], "judge")
    v = check(s)
    assert v.valid, v.errors


def child_with_aggregate() -> dict:
    child = team([node("a"), node("b"), judge()], [edge("a", "judge"), edge("b", "judge")], "judge", groups=[{"id": "g", "nodes": ["a", "b"]}])
    child["meta"]["id"] = "child"
    return child


def test_a_block_that_ends_in_an_aggregate_can_branch_on_its_decision():
    child = child_with_aggregate()
    parent = team([{"id": "box", "kind": "org", "org_ref": "child"}, node("after")],
                   [edge("box", "after", condition="output.decision == 'advance'")], "after")
    v = validate_structure(parent, registry_dir=REGISTRY, structure_lookup=lambda ref: child if ref == "child" else None)
    assert v.valid, v.errors


def test_aggregate_on_a_block_is_refused():
    child = child_with_aggregate()
    box = {"id": "box", "kind": "org", "org_ref": "child", "aggregate": {**CRITERIA}}
    parent = team([node("a"), node("b"), box, node("after")], [edge("a", "box"), edge("b", "box"), edge("box", "after")], "after")
    v = validate_structure(parent, registry_dir=REGISTRY, structure_lookup=lambda ref: child if ref == "child" else None)
    assert not v.valid and any("belongs on an agent node" in e for e in v.errors)


def test_candidates_outside_a_group_are_warned():
    v = check(wired(groups=False))
    assert v.valid and any("its candidates run one after another" in w for w in v.warnings)


def test_pass_score_without_a_loop_is_warned():
    v = check(wired(judge_node=judge(pass_score=7)))
    assert any("pass_score can decide retry" in w for w in v.warnings)


def test_a_loop_into_one_worker_is_warned():
    v = check(wired(loops=[edge("judge", "a", condition="output.decision == 'retry'", max_iterations=2)]))
    assert any("does not run b again" in w for w in v.warnings)


def test_a_loop_to_the_node_before_the_workers_is_quiet():
    v = check(wired(loops=[edge("judge", "plan", condition="output.decision == 'retry'", max_iterations=2)]))
    assert not [w for w in v.warnings if "does not run" in w]


def test_two_loops_with_the_same_condition_and_shared_nodes_are_warned():
    retry = {"condition": "output.verdict != 'pass'", "max_iterations": 2}
    s = team([node("x"), node("y"), node("z"), node("check", output_contract="structured_json", output_schema={"verdict": "pass|fail"})],
              [edge("x", "z"), edge("y", "z"), edge("z", "check"), edge("check", "x", **retry), edge("check", "y", **retry)], "check")
    v = check(s)
    assert any("repeats the condition of the loop" in w for w in v.warnings)


def test_different_conditions_on_shared_nodes_are_a_real_branch():
    s = team([node("x"), node("z"), node("check", output_contract="structured_json", output_schema={"verdict": "fix|replan|pass"})],
              [edge("x", "z"), edge("z", "check"), edge("check", "z", condition="output.verdict == 'fix'", max_iterations=2),
               edge("check", "x", condition="output.verdict == 'replan'", max_iterations=1)], "check")
    assert not [w for w in check(s).warnings if "repeats the condition" in w]


def test_workers_that_branch_and_meet_outside_a_group_are_warned():
    s = team([node("x"), node("a"), node("b"), node("out")], [edge("x", "a"), edge("x", "b"), edge("a", "out"), edge("b", "out")], "out")
    v = check(s)
    assert any("branch from 'x' and meet at 'out'" in w for w in v.warnings)


def test_a_chain_between_the_branches_is_not_a_fan_out():
    """a 뒤의 x 가 b 로 들어간다 — b 는 a 를 기다리므로 묶을 수 없다. 묶으라고 하면 그룹 순환 ERROR 로 간다."""
    nodes = [node(n) for n in ("s", "a", "x", "b", "c")]
    edges = [edge("s", "a"), edge("s", "b"), edge("a", "x"), edge("x", "b"), edge("a", "c"), edge("b", "c")]
    assert not [w for w in check(team(nodes, edges, "c")).warnings if "branch from" in w]


def test_a_group_and_a_single_slot_stay_quiet():
    edges = [edge("x", "a"), edge("x", "b"), edge("a", "out"), edge("b", "out")]
    nodes = [node("x"), node("a"), node("b"), node("out")]
    grouped = check(team(nodes, edges, "out", groups=[{"id": "g", "nodes": ["a", "b"]}]))
    single = check(team(nodes, edges, "out", policy={"max_parallel": 1}))
    assert not [w for w in grouped.warnings + single.warnings if "branch from" in w]
