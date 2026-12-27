"""루프(back) 엣지·진입 노드 판정 — 프런트 `frontend/src/lib/graph.js`(loopEdgeIndices · buildLayout 의 isEntry)와
백엔드 `backend/graph_util`(loop_edge_indices · entries_of)가 **같은 그래프에 같은 답** 을 내야 한다(D118).
스웜의 일꾼(D765 — swarmWorkers · swarm_workers)도 같이 맞춰 본다: 엣지가 없는 노드라, 한쪽만 알면 다른 쪽에는 질문을 처음 받는 자리로 보인다.

두 구현은 같은 DFS 정의를 옮겨 적은 두 벌이다. 판정이 갈리면 캔버스가 루프로 그린 엣지를 러너는 정방향으로 돌리거나
(max_iterations 없이 한 번만), 그 반대가 된다 — 에러 없이 조용히 틀린다. 진입 노드(재생 표시)도 같다: 캔버스가 진입으로
그린 노드와 러너가 질문을 넣는 노드가 다르면 사용자는 엉뚱한 곳을 고친다. `test_condition_grammar_parity.py` 가 조건
문법을 맞춰 보듯 여기서는 두 판정을 같은 코퍼스로 맞춰 본다: 추적 그래프 코퍼스(`tests/fixtures/graphs/` — 지운 출하 프리셋과
예시 스쿼드의 모양) 전부, 손으로 고른 경계(2-사이클·자기
루프·끊긴 엣지·중복 엣지·`constructor` 같은 Object 속성 이름의 id), 그리고 시드를 고정한 무작위 그래프.

프런트 판정은 `node` 로 모듈을 그대로 import 해서 부른다(graph.js 는 npm import 가 없는 순수 ESM — 상대 import 는 `./edgeRouting.js` 하나). node 가 없으면 skip.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _graph_gen import iter_tracked_graphs, make_parity_graph, random_parity_graphs
from _paths import REPO_ROOT
from backend.graph_util import entries_of, loop_edge_indices, swarm_workers

GRAPH_JS = REPO_ROOT / "frontend" / "src" / "lib" / "graph.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [graphJs, corpusPath] = process.argv.slice(2)
const { loopEdgeIndices, buildLayout, swarmWorkers } = await import(pathToFileURL(graphJs).href)
const corpus = JSON.parse(readFileSync(corpusPath, 'utf8'))
const out = corpus.map((g) => {
  try {
    const loops = [...loopEdgeIndices(g.nodes, g.edges)].sort((a, b) => a - b)
    const flow = buildLayout({ graph: { nodes: g.nodes, edges: g.edges, parallel_groups: [] } })
    const entries = flow.rfNodes.filter((n) => n.data.isEntry).map((n) => n.id)
    return { loops, entries, workers: Object.fromEntries(swarmWorkers(g.nodes)) }
  } catch (e) { return { error: String(e && e.message || e) } }
})
process.stdout.write(JSON.stringify(out))
"""

_graph = make_parity_graph
_random_graphs = random_parity_graphs


def _tracked_graphs() -> list[dict]:
    """추적 스쿼드 그래프 — 출하 프리셋과 예시 스쿼드가 없어진 뒤(2026-10-11) 그 모양을 옮긴 시험 코퍼스."""
    out = []
    for path, graph in iter_tracked_graphs():
        # `max_iterations` 는 판정 입력이다(루프 의도 표지, R-8) — 버리면 새 규칙을 비교하지 못한다
        out.append({"name": path.name, "nodes": [{"id": n["id"]} for n in graph.get("nodes", [])],
                    "edges": [{k: e[k] for k in ("from", "to", "max_iterations", "condition") if k in e}
                              for e in graph.get("edges", [])]})
    return out


def _edge_cases() -> list[dict]:
    return [
        _graph("chain", ["a", "b", "c"], [("a", "b"), ("b", "c")]),
        _graph("two-cycle", ["a", "b"], [("a", "b"), ("b", "a")]),
        _graph("self-loop", ["a", "b"], [("a", "a"), ("a", "b")]),
        _graph("rework-loop", ["plan", "do", "check"], [("plan", "do"), ("do", "check"), ("check", "do")]),
        _graph("diamond-with-back", ["s", "l", "r", "j"], [("s", "l"), ("s", "r"), ("l", "j"), ("r", "j"), ("j", "s")]),
        _graph("duplicate-edges", ["a", "b"], [("a", "b"), ("a", "b"), ("b", "a"), ("b", "a")]),
        _graph("dangling", ["a", "b"], [("a", "ghost"), ("ghost", "b"), ("a", "b")]),
        _graph("disconnected", ["a", "b", "c", "d"], [("c", "d"), ("d", "c"), ("a", "b")]),
        _graph("order-matters", ["z", "y", "x"], [("x", "y"), ("y", "z"), ("z", "x")]),
        # Object 속성 이름 — `{}` 로 사전을 만들면 상속 속성이 잡혀 JS 만 터지거나 셈이 달라진다
        _graph("proto-names", ["constructor", "a"], [("a", "constructor"), ("constructor", "a")]),
        _graph("proto-dangling", ["a", "b"], [("constructor", "a"), ("a", "toString"), ("a", "b"), ("__proto__", "b")]),
        _graph("empty", [], []),
        # 루프 의도 표지(`max_iterations`, R-8) — 표지 엣지가 사이클을 닫으면 선언 순서와 무관하게 그 엣지가 루프다
        _graph("marked-rework-to-third-solver", ["s1", "s2", "s3", "v"],
               [("s1", "v"), ("s2", "v"), ("s3", "v"), ("v", "s3")], marked=(3,)),
        _graph("marked-rework-declared-first", ["v", "s"], [("s", "v"), ("v", "s")], marked=(1,)),
        _graph("marked-two-cycle-both", ["a", "b"], [("a", "b"), ("b", "a")], marked=(0, 1)),
        _graph("marked-self-loop", ["a", "b"], [("a", "a"), ("a", "b")], marked=(0,)),
        _graph("marked-but-forward", ["a", "b", "c"], [("a", "b"), ("b", "c")], marked=(1,)),
        _graph("marked-and-unmarked-cycles", ["p", "c", "t", "r"],
               [("p", "c"), ("c", "t"), ("t", "c"), ("t", "r"), ("r", "p")], marked=(4,)),
        # 조건만 있는 루프(D15, V2-E-17) — 검증자를 먼저 선언해도 재작업 엣지가 루프다
        _graph("cond-rework-declared-first", ["v", "s1", "s2", "s3"],
               [("v", "s3"), ("s1", "v"), ("s2", "v"), ("s3", "v")], cond=(0,)),
        _graph("cond-and-marked-in-one-cycle", ["a", "b"], [("a", "b"), ("b", "a")], marked=(1,), cond=(0,)),
        _graph("two-cond-edges-one-cycle", ["a", "b"], [("a", "b"), ("b", "a")], cond=(0, 1)),
        _graph("cond-self-loop", ["a"], [("a", "a")], cond=(0,)),
        *_swarm_cases(),
    ]


def _swarm_cases() -> list[dict]:
    worker = {"is_template": True}
    return [
        {"name": "swarm-in-a-flow", "nodes": [{"id": "plan"}, {"id": "c", "swarm": {"workers": ["a", "b"]}}, {"id": "a", **worker}, {"id": "b", **worker}, {"id": "end"}],
         "edges": [{"from": "plan", "to": "c"}, {"from": "c", "to": "end"}]},
        {"name": "swarm-alone", "nodes": [{"id": "c", "swarm": {"workers": ["a"]}}, {"id": "a", **worker}], "edges": []},
        # 초안에만 있는 모양 — 자기 자신 · 없는 노드 · 두 스웜이 부른 일꾼 · 목록이 아닌 값 · 엣지를 가진 일꾼
        {"name": "swarm-odd-names", "nodes": [{"id": "c", "swarm": {"workers": ["c", "ghost", "a", 3, None]}}, {"id": "d", "swarm": {"workers": ["a", "b"]}}, {"id": "a"}, {"id": "b"}], "edges": []},
        {"name": "swarm-not-a-list", "nodes": [{"id": "c", "swarm": {"workers": "ab"}}, {"id": "d", "swarm": []}, {"id": "a"}, {"id": "b"}], "edges": []},
        {"name": "swarm-worker-with-edges", "nodes": [{"id": "c", "swarm": {"workers": ["a"]}}, {"id": "a"}, {"id": "b"}],
         "edges": [{"from": "a", "to": "c"}, {"from": "c", "to": "a"}, {"from": "a", "to": "b"}]},
        {"name": "swarm-proto-names", "nodes": [{"id": "constructor", "swarm": {"workers": ["toString"]}}, {"id": "toString"}], "edges": []},
    ]


def test_inspector_check_limit_matches_validator_escalation_warnings(tmp_path):
    """같은 초안을 양쪽에서 읽는다. 임계값 생략·경계·무제한·재진입에서 경고가 갈리면 안 된다."""
    from _m2_helpers import edge, node, team
    from backend.schema.validator import validate_structure

    executable = shutil.which("node")
    if not executable:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다")
    docs = []
    for cap, threshold in [(1, None), (2, None), (2, 4), (3, 4), (None, 4)]:
        settings = {"enabled": True}
        if threshold is not None:
            settings["max_consecutive_failures"] = threshold
        back = edge("check", "work", condition="text contains 'retry'", escalation=settings)
        if cap is not None:
            back["max_iterations"] = cap
        docs.append(team([node("work"), node("check")], [edge("work", "check"), back], "work"))
    nested = json.loads(json.dumps(docs[0]))
    nested["graph"]["nodes"].append(node("outer"))
    nested["graph"]["edges"].extend([edge("check", "outer"), edge("outer", "work", max_iterations=2)])
    docs.append(nested)
    script = """
        import { readFileSync } from 'node:fs'
        import { loopEdgeIndices } from './graph.js'
        import { DEFAULT_FAILURES, reviewCheckLimit } from './edgeSettings.js'
        const docs = JSON.parse(readFileSync(0, 'utf8'))
        console.log(JSON.stringify(docs.map(doc => {
          const { nodes, edges } = doc.graph
          const checks = reviewCheckLimit(doc, 1, loopEdgeIndices(nodes, edges))
          const threshold = edges[1].escalation.max_consecutive_failures ?? DEFAULT_FAILURES
          return checks != null && threshold > checks
        })))
    """
    front = subprocess.run([executable, "--input-type=module", "-e", script], cwd=GRAPH_JS.parent,
                           input=json.dumps(docs), text=True, capture_output=True, check=True, timeout=30)
    results = [validate_structure(doc, registry_dir=tmp_path) for doc in docs]
    assert all(result.valid for result in results), [result.errors for result in results]
    assert json.loads(front.stdout) == [any("Inbox escalation" in w for w in result.warnings) for result in results]


def test_frontend_and_backend_classify_loop_edges_and_entries_identically(tmp_path):
    node = shutil.which("node")
    if not node:
        # CI 의 프런트 단계는 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 돌린다 — 거기서 node 가 없으면 실패다
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    tracked = _tracked_graphs()
    assert len(tracked) >= 10, "추적 그래프 코퍼스(tests/fixtures/graphs)가 비었다 — 경로가 틀렸나"
    corpus = tracked + _edge_cases() + _random_graphs()
    corpus_path = tmp_path / "corpus.json"
    corpus_path.write_text(json.dumps(corpus), encoding="utf-8")
    runner = tmp_path / "loop-parity.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(GRAPH_JS), str(corpus_path)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    front = json.loads(proc.stdout)
    assert len(front) == len(corpus)
    mismatches = []
    for g, f in zip(corpus, front):
        ids = [n["id"] for n in g["nodes"]]
        back = {"loops": sorted(loop_edge_indices(ids, g["edges"])), "entries": entries_of(g["nodes"], g["edges"]), "workers": swarm_workers(g["nodes"])}
        if f.get("error") or f != back:
            mismatches.append(f"{g['name']}: front={f} back={back}")
    assert not mismatches, "루프·진입 판정이 갈렸다:\n" + "\n".join(mismatches[:20])


# ── orchestrator 노드 판정(D194) — graph_util.orchestrator_roles ↔ lib/graph.js orchestratorRoles ─────────────
# 캔버스의 `Orchestrator` 표지 · 검증기의 자격 경고 · 러너의 과제 절 보강이 같은 노드를 orchestrator 로 봐야 한다 — 갈리면 표지가 붙은
# 노드와 경고 · 보강을 받는 노드가 달라진다. 표지(dispatch · is_template · pool · spawn)를 지키는 코퍼스로 맞춘다.
ROLES_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [graphJs, corpusPath] = process.argv.slice(2)
const { orchestratorRoles } = await import(pathToFileURL(graphJs).href)
const corpus = JSON.parse(readFileSync(corpusPath, 'utf8'))
process.stdout.write(JSON.stringify(corpus.map((g) => {
  try { return Object.fromEntries(orchestratorRoles(g.nodes, g.edges)) } catch (e) { return { error: String(e && e.message || e) } }
})))
"""


def _role_cases() -> list[dict]:
    spawn = {"from_field": "subtasks"}
    pooled = {"is_template": True, "pool": ["a"]}
    return [
        {"name": "supervisor", "nodes": [{"id": "m", "dispatch": True}, {"id": "w"}],
         "edges": [{"from": "m", "to": "w", "condition": "output.x == 'w'"}, {"from": "w", "to": "m", "max_iterations": 2}]},
        {"name": "pool-leader", "nodes": [{"id": "lead"}, {"id": "t", **pooled}],
         "edges": [{"from": "lead", "to": "t", "spawn": spawn}, {"from": "t", "to": "lead", "max_iterations": 1}]},
        {"name": "spawn-without-pool", "nodes": [{"id": "lead"}, {"id": "t", "is_template": True}],
         "edges": [{"from": "lead", "to": "t", "spawn": spawn}]},
        {"name": "empty-pool", "nodes": [{"id": "lead"}, {"id": "t", "is_template": True, "pool": []}],
         "edges": [{"from": "lead", "to": "t", "spawn": spawn}]},
        {"name": "both-is-supervisor", "nodes": [{"id": "m", "dispatch": True}, {"id": "t", **pooled}],
         "edges": [{"from": "m", "to": "t", "spawn": spawn}]},
        {"name": "template-with-dispatch-flag", "nodes": [{"id": "t", "dispatch": True, **pooled}], "edges": []},
        {"name": "dangling-spawn", "nodes": [{"id": "t", **pooled}], "edges": [{"from": "ghost", "to": "t", "spawn": spawn}]},
        {"name": "pool-on-a-non-template", "nodes": [{"id": "lead"}, {"id": "w", "pool": ["a"]}],
         "edges": [{"from": "lead", "to": "w", "spawn": spawn}]},
        {"name": "two-leaders", "nodes": [{"id": "l1"}, {"id": "l2"}, {"id": "t", **pooled}],
         "edges": [{"from": "l1", "to": "t", "spawn": spawn}, {"from": "l2", "to": "t", "spawn": spawn}]},
        {"name": "proto-names", "nodes": [{"id": "constructor"}, {"id": "toString", **pooled}, {"id": "__proto__", "dispatch": True}],
         "edges": [{"from": "constructor", "to": "toString", "spawn": spawn}]},
        {"name": "relay-only", "nodes": [{"id": "a"}, {"id": "b", **pooled}], "edges": [{"from": "a", "to": "b"}]},
    ]


def test_frontend_and_backend_find_the_same_orchestrator_nodes(tmp_path):
    from backend.graph_util import orchestrator_roles

    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    tracked = [{"name": p.name, "nodes": g.get("nodes", []), "edges": g.get("edges", [])} for p, g in iter_tracked_graphs()]
    corpus = tracked + _role_cases()
    corpus_path = tmp_path / "roles.json"
    corpus_path.write_text(json.dumps(corpus), encoding="utf-8")
    runner = tmp_path / "roles-parity.mjs"
    runner.write_text(ROLES_RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(GRAPH_JS), str(corpus_path)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    front = json.loads(proc.stdout)
    mismatches = [f"{g['name']}: front={f} back={orchestrator_roles(g['nodes'], g['edges'])}"
                  for g, f in zip(corpus, front) if f != orchestrator_roles(g["nodes"], g["edges"])]
    assert not mismatches, "orchestrator 판정이 갈렸다:\n" + "\n".join(mismatches[:20])
    by_name = {g["name"]: f for g, f in zip(corpus, front)}
    assert by_name["supervisor"] == {"m": "supervisor"} and by_name["pool-leader"] == {"lead": "pool_leader"}
    assert by_name["both-is-supervisor"] == {"m": "supervisor"} and by_name["spawn-without-pool"] == {}
    assert by_name["two-leaders"] == {"l1": "pool_leader", "l2": "pool_leader"}
