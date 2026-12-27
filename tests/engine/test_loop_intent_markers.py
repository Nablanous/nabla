"""루프 판정이 노드 선언 순서가 아니라 작성자의 루프 표지(`max_iterations`)를 따른다 — 2026-09-25 감사 R-8.

실모델 검증 팀(claude·codex·grok·agy 병렬 → 검증자 → 세 번째 풀이자로 재작업)을 저장하려 하자 검증기가
"검증자 → grok 은 병렬 그룹 멤버로 가는 조건 분기" 와 "grok → 검증자 루프에 조건·상한이 없다" 두 오류를 냈다.
DFS 를 노드 선언 순서로만 시작해서, 첫 풀이자에서 출발한 탐색이 검증자를 거쳐 grok 에 먼저 닿았기 때문이다.
"""
from __future__ import annotations

from backend import graph_util
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT


def _edges(pairs, marked=()):
    out = [{"from": f, "to": t} for f, t in pairs]
    for i in marked:
        out[i]["max_iterations"] = 1
    return out


def test_marked_rework_edge_is_the_loop_whatever_the_declaration_order():
    pairs = [("s1", "v"), ("s2", "v"), ("s3", "v"), ("v", "s3")]
    for order in (["s1", "s2", "s3", "v"], ["v", "s1", "s2", "s3"], ["s3", "v", "s1", "s2"]):
        assert graph_util.loop_edge_indices(order, _edges(pairs, marked=(3,))) == {3}, order


def test_unmarked_graphs_keep_the_old_declaration_order_rule():
    pairs = [("s1", "v"), ("s3", "v"), ("v", "s3")]
    # 표지가 없으면 예전 판정 그대로다 — 선언 순서 DFS 에서 먼저 닫히는 엣지가 루프다
    assert graph_util.loop_edge_indices(["s1", "s3", "v"], _edges(pairs)) == {1}
    assert graph_util.loop_edge_indices(["s3", "v", "s1"], _edges(pairs)) == {2}


def test_marked_edge_that_closes_no_cycle_stays_forward():
    assert graph_util.loop_edge_indices(["a", "b", "c"], _edges([("a", "b"), ("b", "c")], marked=(1,))) == set()


def test_two_marked_edges_in_one_cycle_leave_the_forward_graph_acyclic():
    loops = graph_util.loop_edge_indices(["a", "b"], _edges([("a", "b"), ("b", "a")], marked=(0, 1)))
    assert loops == {1}


def test_marked_self_loop_is_a_loop():
    assert graph_util.loop_edge_indices(["a", "b"], _edges([("a", "a"), ("a", "b")], marked=(0,))) == {0}


def test_entries_follow_the_marked_loop():
    edges = _edges([("s1", "v"), ("s2", "v"), ("s3", "v"), ("v", "s3")], marked=(3,))
    assert graph_util.entry_nodes(["s1", "s2", "s3", "v"], edges) == ["s1", "s2", "s3"]


def test_rework_loop_into_the_third_parallel_solver_validates():
    solvers = ["solver_claude", "solver_codex", "solver_grok", "solver_agy"]
    nodes = [{"id": s, "model": {"id": "claude-code"}, "role_prompt": "solve"} for s in solvers]
    nodes.append({"id": "verifier", "model": {"id": "claude-code"}, "role_prompt": "verify",
                  "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"}})
    relay = {"mode": "relay", "payload": "full"}
    edges = [{"from": s, "to": "verifier", "transfer": relay} for s in solvers]
    edges.append({"from": "verifier", "to": "solver_grok", "condition": "output.verdict == 'fail'", "max_iterations": 1,
                  "transfer": relay})
    team = {
        "meta": {"id": "rework_third", "name": "rework third", "version": 1, "status": "draft"},
        "graph": {"nodes": nodes, "edges": edges, "final_output": "verifier",
                  "parallel_groups": [{"id": "solvers", "nodes": solvers, "rounds": 1}]},
        "policy": {"max_parallel": 4, "on_node_failure": "skip", "retry_per_node": 0},
    }
    res = validate_structure(team, REPO_ROOT / "registry")
    assert res.valid, res.errors


# ── 조건만 있는 루프(D15) — 2차 감사 V2-E-17 ─────────────────────────────
def _cond(edges, idx):
    for i in idx:
        edges[i]["condition"] = "output.verdict != 'pass'"
    return edges


def test_a_condition_only_rework_edge_is_the_loop_whatever_the_declaration_order():
    """상한 없는 D15 루프(조건만)는 표지가 없어 옛 DFS 에 남아, 검증자를 먼저 선언하면 재작업 엣지가 정방향으로, 풀이자 →
    검증자가 루프로 뒤집혔다(평가자 v2_r5r8.py 의 marked=False). 조건만 있는 엣지도 사이클을 닫으면 루프다."""
    pairs = [("v", "s3"), ("s1", "v"), ("s2", "v"), ("s3", "v"), ("s4", "v")]
    for order in (["v", "s1", "s2", "s3", "s4"], ["s1", "s2", "s3", "s4", "v"], ["s3", "v", "s1", "s2", "s4"]):
        assert graph_util.loop_edge_indices(order, _cond(_edges(pairs), (0,))) == {0}, order


def test_in_a_cycle_with_a_condition_edge_the_marked_edge_is_the_loop():
    edges = _cond(_edges([("a", "b"), ("b", "a")], marked=(1,)), (0,))
    assert graph_util.loop_edge_indices(["a", "b"], edges) == {1}
    assert graph_util.loop_edge_indices(["b", "a"], edges) == {1}


def test_a_condition_only_rework_team_declared_checker_first_validates():
    nodes = [{"id": "verifier", "model": {"id": "claude-code"}, "role_prompt": "verify",
              "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail"}}]
    nodes += [{"id": s, "model": {"id": "claude-code"}, "role_prompt": "solve"} for s in ("s1", "s2", "s3")]
    relay = {"mode": "relay", "payload": "full"}
    edges = [{"from": "verifier", "to": "s3", "condition": "output.verdict != 'pass'", "transfer": relay}]
    edges += [{"from": s, "to": "verifier", "transfer": relay} for s in ("s1", "s2", "s3")]
    team = {"meta": {"id": "d15_first", "name": "d15", "version": 1, "status": "draft"},
            "graph": {"nodes": nodes, "edges": edges, "final_output": "verifier", "parallel_groups": []},
            "policy": {"max_parallel": 4, "on_node_failure": "skip", "retry_per_node": 0}}
    res = validate_structure(team, REPO_ROOT / "registry")
    assert res.valid, res.errors
