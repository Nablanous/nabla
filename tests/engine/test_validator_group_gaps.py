"""validator 가 그룹이 만드는 두 함정을 저장 시점에 알린다 (E-27).

  - 그룹 내부 엣지(m1→m2)는 같은 라운드에 동시에 돌아 조용히 버려졌다(무경고) → WARNING.
  - DAG 인데 그룹 묶음 때문에 생기는 교착(그룹 {a,b} + a→c→b)은 저장이 되고 실행에서 교착으로 failed 였다 → ERROR.
"""
from __future__ import annotations

from backend import graph_util
from backend.schema.validator import validate_structure

from _m2_helpers import REGISTRY, edge, node, team


def test_an_edge_inside_a_group_is_warned():
    s = team([node("m1"), node("m2"), node("out")],
             [edge("m1", "m2"), edge("m1", "out"), edge("m2", "out")], "out",
             groups=[{"id": "g", "nodes": ["m1", "m2"], "rounds": 1}])
    v = validate_structure(s, registry_dir=REGISTRY)
    assert v.valid and any("both ends are in parallel group 'g'" in w for w in v.warnings)


def test_a_group_induced_deadlock_is_an_error():
    s = team([node("x"), node("y"), node("a"), node("b"), node("c")],
             [edge("x", "y"), edge("a", "c"), edge("c", "b"), edge("b", "y")], "y",
             groups=[{"id": "g", "nodes": ["a", "b"], "rounds": 1}])
    v = validate_structure(s, registry_dir=REGISTRY)
    assert not v.valid and any("parallel group dependency cycle" in e for e in v.errors), v.errors
    ids = [n["id"] for n in s["graph"]["nodes"]]
    assert graph_util.group_dependency_cycle(ids, s["graph"]["edges"], s["graph"]["parallel_groups"]) == [
        "c", "group:g", "c"]


def test_ordinary_groups_have_no_cycle():
    s = team([node("a"), node("b"), node("syn")], [edge("a", "syn"), edge("b", "syn")], "syn",
             groups=[{"id": "g", "nodes": ["a", "b"], "rounds": 2}])
    ids = [n["id"] for n in s["graph"]["nodes"]]
    assert graph_util.group_dependency_cycle(ids, s["graph"]["edges"], s["graph"]["parallel_groups"]) is None
    assert validate_structure(s, registry_dir=REGISTRY).valid
