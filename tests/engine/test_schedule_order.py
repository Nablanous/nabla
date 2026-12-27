"""준비된 독립 노드는 **선언 순서**로 돈다 (E-7 일부).

예전엔 스케줄러가 pending 을 set 으로 돌아 실행 순서가 str 해시(PYTHONHASHSEED)에 따라 프로세스마다 달랐다 —
`_seq` 번호, tier 라운드로빈 배정, 공유 세션의 턴 순서, 루프 본문 밖 소비자가 반려된 중간 판을 먹는지까지.
"""
from __future__ import annotations

from _m2_helpers import edge, node, run, team

# 알파벳·해시 어느 쪽과도 우연히 맞기 어려운 순서
ORDER = ["kilo", "alpha", "tango", "bravo", "zulu", "echo", "mike", "delta", "yankee", "charlie", "oscar", "golf"]


def test_independent_nodes_run_in_declaration_order(tmp_path):
    nodes = [node(n) for n in ORDER] + [node("join")]
    edges = [edge(n, "join") for n in ORDER]
    out, _ = run(team(nodes, edges, "join"), tmp_path)
    assert [e["node"] for e in out["node_executions"]] == ORDER + ["join"]
    # 기록 폴더 번호도 같은 순서다(`_seq`)
    slugs = sorted(p.name for p in (tmp_path.glob("*/run_*/nodes/*")))
    assert [s.split("_", 1)[1] for s in slugs] == ORDER + ["join"]
