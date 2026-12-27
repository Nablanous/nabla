"""graph_util — validator·runner 공유 위상 정의 검증."""
from __future__ import annotations

from backend import graph_util as g


def test_no_edges_all_entries():
    assert set(g.entry_nodes(["a", "b"], [])) == {"a", "b"}
    assert g.loop_edge_indices(["a", "b"], []) == set()


def test_two_cycle_forward_edge_not_loop():
    # a->b (정방향), b->a (루프). 루프 엣지는 정확히 index 1 하나.
    nid = ["a", "b"]
    edges = [
        {"from": "a", "to": "b"},
        {"from": "b", "to": "a"},
    ]
    loops = g.loop_edge_indices(nid, edges)
    assert loops == {1}
    # entry = 정방향 in-degree 0. b->a 는 루프라 a 의 in-degree 에 안 들어감 → a 가 entry.
    assert g.entry_nodes(nid, edges) == ["a"]


def test_pipeline_topology():
    nid = ["thinker", "worker", "verifier"]
    edges = [
        {"from": "thinker", "to": "worker"},
        {"from": "worker", "to": "verifier"},
        {"from": "verifier", "to": "worker"},  # 루프
    ]
    assert g.loop_edge_indices(nid, edges) == {2}
    assert g.entry_nodes(nid, edges) == ["thinker"]
    # verifier 는 루프로 worker(최종)에 기여 → contributor 에 포함
    contrib = g.contributors_to(nid, edges, "worker")
    assert contrib == {"thinker", "worker", "verifier"}


def test_hierarchy_leader_is_entry_despite_back_edge():
    # leader->worker (정방향), worker->leader (루프). leader 는 back edge 로 in-degree>0
    # 이지만 정방향만 세면 in-degree 0 → entry.
    nid = ["leader", "worker"]
    edges = [
        {"from": "leader", "to": "worker"},
        {"from": "worker", "to": "leader"},
    ]
    assert g.loop_edge_indices(nid, edges) == {1}
    assert g.entry_nodes(nid, edges) == ["leader"]
    assert g.forward_reachable(nid, edges, ["leader"]) == {"leader", "worker"}


def test_forward_reachable_excludes_loops():
    nid = ["a", "b", "c"]
    edges = [
        {"from": "a", "to": "b"},
        {"from": "b", "to": "c"},
        {"from": "c", "to": "a"},  # 루프
    ]
    # 진입점 없음(전부 사이클) → entry_nodes 빈 리스트지만 forward_reachable(from a)
    reach = g.forward_reachable(nid, edges, ["a"])
    assert reach == {"a", "b", "c"}
