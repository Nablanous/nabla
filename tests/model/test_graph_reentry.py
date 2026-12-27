"""일찍 닫을 수 없는 노드의 위상 닫힘(WL1) - 저장 그래프와 세 반례."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend import composite, graph_util

from _m2_helpers import edge, node, team


CORPUS = {
    "camel": {"assistant", "instructor"},
    "cascade": set(),
    "critic_panel": {"critic_accuracy", "critic_completeness", "critic_risk", "gatekeeper", "writer"},
    "debate": {"debater_a", "debater_b", "debater_c"},
    "gauntlet_loop": {"assembler", "builder_a", "builder_b", "builder_c", "critic_a", "critic_b", "critic_c", "final_critic"},
    "guardrail": {"out_guard", "worker"},
    "hierarchy": {"leader", "worker"},
    "llm_blender": set(),
    "majority_vote": set(),
    "map_reduce": set(),
    "pipeline": {"verifier", "worker"},
    "plan_build_verify": {"builder", "planner", "reviewer", "verifier"},
    "reflexion": {"actor", "evaluator", "reflector"},
    "research_design": {"planner", "verifier"},
    "research_verify": {"verifier", "writer"},
    "round_table": {"chair", "drafter", "reviewer_a", "reviewer_b"},
    "router": set(),
    "saved_layout": {"planner", "verifier"},
    "solo": set(),
    "supervisor": {"builder", "checker", "manager"},
}


def _reentry(struct):
    graph = struct["graph"]
    return graph_util.reentrant_nodes(graph["nodes"], graph["edges"], graph.get("parallel_groups"))


@pytest.mark.parametrize("name,expected", CORPUS.items())
def test_graph_fixture_reentry_set(name, expected):
    path = Path(__file__).parents[1] / "fixtures" / "graphs" / f"{name}.json"
    assert _reentry(json.loads(path.read_text(encoding="utf-8"))) == expected


@pytest.mark.parametrize("dispatch", [False, True])
def test_a_repeating_producer_keeps_spawn_targets_outside_its_return_path(dispatch):
    """집계 되돌림이 없는데도 생산자가 다시 펼치는 tmpl#i는 같은 세션을 쓴다."""
    struct = team([node("manager", dispatch=dispatch), node("lead"), node("worker", is_template=True),
                   node("leaf", is_template=True), node("finish")],
                  [edge("manager", "lead", condition="output.next == 'lead'"),
                   edge("lead", "manager", max_iterations=2),
                   edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
                   edge("worker", "leaf", spawn={"from_field": "subtasks", "max_instances": 2}),
                   edge("manager", "finish", condition="output.next == 'finish'")], "finish")
    assert graph_util.loop_body([n["id"] for n in struct["graph"]["nodes"]], struct["graph"]["edges"],
                                "manager", "lead") == {"manager", "lead"}
    assert _reentry(struct) == {"manager", "lead", "worker", "leaf"}


def test_only_repeated_parallel_groups_seed_reentry_even_without_edges():
    struct = team([node("fast"), node("slow"), node("once")], [], "fast",
                  groups=[{"id": "repeated", "nodes": ["fast", "slow"], "rounds": 2},
                          {"id": "single", "nodes": ["once"], "rounds": 1}])
    assert _reentry(struct) == {"fast", "slow"}


def test_flattened_nested_round_group_keeps_its_namespaced_members():
    inner = team([node("fast"), node("slow")], [], "fast",
                 groups=[{"id": "g", "nodes": ["fast", "slow"], "rounds": 2}])
    inner["meta"]["id"] = "inner"
    outer = team([{"id": "block", "kind": "org", "org_ref": "inner"}, node("once")], [], "block")
    flat, warnings = composite.flatten_structure(outer, lambda sid: inner if sid == "inner" else None)
    assert not warnings
    assert _reentry(flat) == {"block.fast", "block.slow"}


def test_a_one_shot_spawn_and_unrelated_forward_branch_are_not_reentrant():
    struct = team([node("lead"), node("worker", is_template=True), node("report")],
                  [edge("lead", "worker", spawn={"from_field": "subtasks", "max_instances": 2}),
                   edge("worker", "report")], "report")
    assert _reentry(struct) == set()
