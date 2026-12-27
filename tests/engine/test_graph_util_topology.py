"""루프 본문·순서의 정의가 graph_util 한 곳에 있다 (E-33, 불변식 4).

러너의 `_loop_body`·`_topo_order` 와 validator §6d 가 각자 역방향 탐색을 들고 있었다 — 한쪽만 고치면 "경고한 본문" 과
"다시 도는 본문" 이 갈린다. 이제 셋 다 `graph_util.loop_body`·`topo_order` 를 부른다.
"""
from __future__ import annotations

import ast
import inspect

from backend import graph_util
from backend.executor import team_runner
from backend.schema import validator

from _m2_helpers import edge, make_runner, node, team


def _diamond():
    # entry → (left, right) → join → checker, checker → entry 루프. side 는 본문 밖 가지.
    return team([node("entry"), node("right"), node("left"), node("join"), node("checker"), node("side")],
                [edge("entry", "left"), edge("entry", "right"), edge("left", "join"), edge("right", "join"),
                 edge("join", "checker"), edge("entry", "side"),
                 edge("checker", "entry", condition="output.verdict != 'pass'", max_iterations=2)],
                "checker")


def test_topo_order_follows_forward_edges_in_declaration_order():
    s = _diamond()
    ids = [n["id"] for n in s["graph"]["nodes"]]
    edges = s["graph"]["edges"]
    body = graph_util.loop_body(ids, edges, "entry", "checker")
    assert body == {"entry", "left", "right", "join", "checker"}
    order = graph_util.topo_order(ids, edges, [n for n in ids if n in body])
    # 처음 준비된 노드는 subset 순서, 그 뒤로 풀리는 노드는 엣지 선언 순서(entry→left 가 entry→right 보다 앞) —
    # 노드 선언은 right 가 앞이어도 그렇다. 루프 엣지(checker→entry)는 순서에 안 들어간다.
    assert order == ["entry", "left", "right", "join", "checker"]


def test_topo_order_ignores_the_loop_edge():
    edges = [edge("a", "b"), edge("b", "a")]
    # a→b 가 정방향, b→a 가 루프 엣지 — 정방향만 보므로 사이클 잔여가 없다
    assert graph_util.topo_order(["a", "b"], edges, ["b", "a"]) == ["a", "b"]


def test_the_runner_reruns_the_body_graph_util_defines(tmp_path):
    s = _diamond()
    r = make_runner(s, tmp_path)
    assert r._loop_body("entry", "checker") == ["entry", "left", "right", "join", "checker"]


def test_no_private_graph_walk_is_left_in_the_runner_or_validator_6d():
    for mod in (team_runner, validator):
        src = inspect.getsource(mod)
        names = {n.id for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Name)}
        assert "radj" not in names and "reach_u" not in names, mod.__name__
    assert not hasattr(team_runner.TeamRunner, "_topo_order")
