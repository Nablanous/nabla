"""캔버스 엣지 라우팅 — `frontend/src/lib/edgeRouting.js` 가 낸 경로가 **남의 노드 상자를 지나지 않는다** 를 추적 코퍼스로 잰다.

옛 캔버스는 층을 건너뛰는 정방향 엣지를 2차 곡선 한 줄로 그려 가운데 노드를 지났다(출하 그래프 131엣지 중 15,
2026-10-02, ux05-canvas-edges design §2.2). 경로 계산을 import 없는 순수 모듈로 떼었으므로 node 로 그대로 부를 수 있다 —
`test_loop_classification_parity.py` 와 같은 방식이다. 파이썬이 코퍼스를 지어 JSON 으로 쓰고, node 러너가 `graph.js`
(→ `edgeRouting.js`)를 import 해 그래프마다 `buildLayout` 의 사각형과 엣지 경로, 그리고 `routeAll` 을 **잡지 않고** 두 번
부른 결과를 돌려준다. 기하 단언은 파이썬이 따로 한다 — 모듈의 `hitsRect` 를 믿지 않는다.

코퍼스는 추적 파일과 시드 고정 무작위뿐이다(저장 팀 `structures/*.json` 은 gitignore, 옛 run 은 불변식 5 — 넣지 않는다).
추적 파일은 그래프 시험 코퍼스 `tests/fixtures/graphs/`(지운 출하 프리셋의 모양과, 지운 예시 팀의 저장 좌표 `saved_layout.json`)다.
노드끼리 겹친 배치는 풀 수 없으므로 상자 단언에서만 면제한다(예외 · 직교 · 끝점 · 결정론은 그대로 잰다).
node 가 없으면 skip — CI 의 프런트 단계는 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 그것을 실패로 바꾼다.

캔버스는 라우터를 `graph.routeCanvas` 로 부른다(D570) — 루프의 둘레 길을 먼저 놓고 그 밖의 엣지만 라우터가 찾으며, 손잡이는 엣지마다 나뉘고(한 변을 여럿이
쓰면 변 위에 고르게) 레인도 엣지마다다. 러너도 그것을 그대로 부른다. 둘레 길로 그려지는 루프는 라우터 길이 없다(그 모양은 `tests/surface/test_canvas_paths_logic.py`).
노드는 232×64 가로 카드다(ui-overhaul §8.1 — UI2). 글 · 칩 · 상태 알약이 전부 카드 안이라 상자는 하나이고 출력이 생겨도 변하지 않는다 —
옛 112px 타일의 바깥 캡션 띠(칩 줄 · 출력 꼬리만큼 자랐다)와 그 상자 단언은 걷었고, 그 대신 "출력 · API 칩이 생겨도 경로가 그대로"(C7)와
"옛 좌표는 자동 배치로 그린다"(C2 · C5 의 legacy 사례)를 잰다. 그려지는 경로는 반경 16 의 둥근 꺾임과 짧은 Z 꼴의 S 곡선(edgeRouting.sJoin)이다.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import subprocess

import pytest

from _graph_gen import flow_graphs, iter_tracked_graphs, random_parity_graphs
from _paths import REPO_ROOT

GRAPH_JS = REPO_ROOT / "frontend" / "src" / "lib" / "graph.js"
ORG_JS = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "orgChart.js"
ROUTING_JS = REPO_ROOT / "frontend" / "src" / "lib" / "edgeRouting.js"

HANDLE_OUT = 4   # ROUTE_DEFAULTS.handleOut — 핸들 바깥 가장자리(8px 점의 반)
MIN_STUB = 6     # ROUTE_DEFAULTS.minStub
PORT_INSET = 8   # ROUTE_DEFAULTS.portInset — 나눈 손잡이가 카드의 위 · 아래 변에서 떨어지는 최소(D570)
MIN_PITCH = 3    # 한 변의 두 손잡이 사이 최소 — 48px 띠에 13개(fan-12 의 s · j)면 4px, 0.5px 격자로 3.5 까지 준다
STUB = 20        # ROUTE_DEFAULTS.stub — 손잡이 바깥끼리 스텁 둘(40px)보다 가깝고 위아래로 겹치는 이웃이 있는 변은 손잡이를 나누지 않는다(D570)
# 꺾은선이 렌더되는 카드를 이만큼 부풀려도 지나지 않아야 한다. 라우터의 벽은 4px, 핸들 앞이 좁은 엣지(옆 칸 이웃)에 한해 2px 이다.
# 카드는 라우터가 크기를 정확히 아는 상자라 CLEARANCE + 1(2px) 로 잰다 — 1px 로 풀면 좁은 벽 2 → 1 변이가 살아남는다(ux05 재확인).
CLEARANCE = 1
TILE_CLEARANCE = CLEARANCE + 1

# 렌더되는 카드 — 라우터의 nodeRect 와 별개로 여기서 적는다. 2026-10-22 격리 mock 의 DOM 에서 흐름 좌표로 잰 값(`.react-flow__node` 의
# 크기 — frontend/tests/canvas-card.spec.js 가 같은 값을 화면에서 다시 잰다): 에이전트 · API(기억 · 도구 수) · 함수 · 중첩 팀 · 실행 중(상태 알약 ·
# 출력 꼬리) 카드가 모두 232×64 다. nodeRect 가 이보다 작게 알면 경로가 카드를 지나 T4 가 빨개진다.
RENDERED_W = 232
RENDERED_H = 64
RADIUS = 16      # 그려지는 모서리 반경(graph.js EDGE_RADIUS) — 라우터가 곡선이 상자를 스치는 꼭짓점만 radii 로 줄이고, 스치는 S 곡선은 모서리 둘로 되돌린다
MIN_NODE_GAP = 8  # graph.js MIN_NODE_GAP — 이보다 붙거나 겹친 저장 좌표는 옛 좌표로 보고 자동 배치로 그린다

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
import { performance } from 'node:perf_hooks'
const [graphJs, routingJs, corpusPath] = process.argv.slice(2)
const { buildLayout, loopEdgeIndices, nodeRect, layerPositions, routeCanvas } = await import(pathToFileURL(graphJs).href)
// 캔버스가 부르는 그대로 — 둘레 길(lanes) · 라우터 길(routes) · 곡선으로 그릴 엣지(curves, Set)
const canvas = (rects, specs) => {
  const { lanes, routes, curves } = routeCanvas(rects, specs)
  return { lanes, routes, curves: [...curves].sort() }
}
const corpus = JSON.parse(readFileSync(corpusPath, 'utf8'))
const out = corpus.map((c) => {
  try {
    const g = { parallel_groups: [], ...c.graph }
    // 편집 캔버스(editor)는 옛 좌표 규칙을 끈다 — 사람이 겹쳐 놓은 배치도 그대로 그린다(ExecutionView 의 fitLegacy)
    const flow = buildLayout({ graph: g }, { fitLegacy: !c.editor })
    // 카드에 칩 · 출력이 생긴 화면 — ExecutionView 의 로스터(API 가족의 기억 · 도구 칩)와 applyLive 의 data.live.tail(실행 꼬리)을 흉내 낸다.
    // 카드는 늘 같은 크기라 경로가 그대로여야 한다(C7 — test_output_and_chips_do_not_move_the_route). 이 갈래의 경로는 routeCanvas 를 바로 부른 값이다
    const v = c.variant || null
    // 노드마다 다르게 줄 수도 있다(variant.nodes[id])
    const flag = (id) => (v && v.nodes ? (v.nodes[id] || {}) : v)
    const nodes = v ? flow.rfNodes.map((n) => ({ ...n, data: { ...n.data, apiPorts: !!flag(n.id).api, live: flag(n.id).tail ? { tail: 'output' } : {} } })) : flow.rfNodes
    const rects = nodes.map(nodeRect)
    const specs = flow.routeEdges
    // 잡지 않은 호출 둘 — 깊은 복사한 입력으로(같은 입력 같은 출력)
    const r1 = canvas(JSON.parse(JSON.stringify(rects)), JSON.parse(JSON.stringify(specs)))
    const r2 = canvas(JSON.parse(JSON.stringify(rects)), JSON.parse(JSON.stringify(specs)))
    const auto = layerPositions(g.nodes, g.edges || [])
    const res = {
      rects,
      auto: g.nodes.map((n) => ({ id: n.id, x: auto[n.id].x, y: auto[n.id].y })),
      loops: [...loopEdgeIndices(g.nodes, g.edges || [])],
      same: JSON.stringify(r1) === JSON.stringify(r2),
      edges: flow.rfEdges.map((e) => {
        const rt = r1.routes[e.id]
        return {
          id: e.id, source: e.source, target: e.target, kind: e.data.kind,
          points: v ? (rt ? rt.points : null) : e.data.points,
          labelAt: v ? (rt ? rt.label : null) : e.data.labelAt,
          radii: v ? (rt ? rt.radii || null : null) : e.data.radii,
          routed: v ? (rt ? rt.ok : false) : e.data.routed,
          direct: rt ? rt.points : null,
          lane: r1.lanes[e.id] ? r1.lanes[e.id].points : null,
        }
      }),
    }
    if (c.time) {
      for (let k = 0; k < 3; k++) routeCanvas(rects, specs)
      const ts = []
      for (let k = 0; k < 20; k++) { const t0 = performance.now(); routeCanvas(rects, specs); ts.push(performance.now() - t0) }
      ts.sort((a, b) => a - b)
      res.medianMs = ts[10]
    }
    return res
  } catch (e) { return { error: String((e && e.stack) || e) } }
})
process.stdout.write(JSON.stringify(out))
"""


# ── 코퍼스 ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _tracked() -> list[dict]:
    """C1 추적 팀 그래프(좌표를 벗긴 자동 배치) · C2 저장 좌표(좌표를 든 것 그대로).

    출하 프리셋과 예제(`examples/`)는 2026-10-11 에 없어졌다 — 그 그래프 모양은 시험 코퍼스 `tests/fixtures/graphs/`(위상마다 하나,
    9노드 22엣지 `gauntlet_loop.json` 포함)로 옮겼다. 좌표를 든 것은 예제의 저장 좌표를 옮긴 `saved_layout.json` 하나다."""
    out = []
    for path, graph in iter_tracked_graphs():
        name = path.relative_to(REPO_ROOT).as_posix()
        auto = {**graph, "nodes": [{k: v for k, v in n.items() if k != "position"} for n in graph.get("nodes", [])]}
        out.append({"name": name, "group": "C1", "graph": auto, "time": path.name == "gauntlet_loop.json"})
        # C7 카드에 칩 · 출력이 생긴 화면 — API 가족 노드의 기억 · 도구 칩 · 실행 출력 꼬리 · 둘 다(경로가 C1 과 같아야 한다)
        for tag, variant in (("api", {"api": True}), ("tail", {"tail": True}), ("api+tail", {"api": True, "tail": True})):
            out.append({"name": f"{name}#{tag}", "group": "C7", "graph": auto, "variant": variant})
        if any("position" in n for n in graph.get("nodes", [])):
            out.append({"name": name + "@saved", "group": "C2", "graph": graph})
    return out


_flow_graphs = flow_graphs


def _parity_graphs(count: int = 300, seed: int = 118) -> list[dict]:
    """C4 패리티형 무작위 — `_graph_gen.random_parity_graphs` 와 같은 생성 규칙."""
    return [
        {"name": g["name"], "group": "C4", "graph": {"nodes": g["nodes"], "edges": g["edges"]}}
        for g in random_parity_graphs(count=count, seed=seed, prefix="parity")
    ]


def _at(i: str, x: int, y: int) -> dict:
    return {"id": i, "position": {"x": x, "y": y}}


def _case(name: str, nodes: list[dict], pairs: list[tuple], group: str = "C5", **extra) -> dict:
    edges = []
    for p in pairs:
        e = {"from": p[0], "to": p[1]}
        if len(p) > 2:
            e.update(p[2])
        edges.append(e)
    return {"name": name, "group": group, "graph": {"nodes": nodes, "edges": edges}, **extra}


# 카드 하나와 그 오른쪽 · 아래 이웃까지의 걸음 — 틈 g 를 두고 붙인 자리
_STEP_X = RENDERED_W
_STEP_Y = RENDERED_H


def _degenerate() -> list[dict]:
    """C5 퇴화 · 풀 수 있음 — 경계 그래프와 사용자가 끌어 놓은 배치(232×64 카드의 좌표). C6 풀 수 없음 — 노드끼리 겹친다(상자 단언만 면제,
    편집 캔버스처럼 옛 좌표 규칙을 끄고 그린다 — 읽기 캔버스는 겹친 좌표를 자동 배치로 그리므로 라우터가 겹친 상자를 만나는 길은 편집뿐이다)."""
    ids = lambda *xs: [{"id": x} for x in xs]  # noqa: E731
    W, H = _STEP_X, _STEP_Y
    return [
        _case("empty", [], []),
        _case("single", ids("a"), []),
        _case("self-loop", ids("a", "b"), [("a", "a"), ("a", "b")]),
        _case("two-cycle", ids("a", "b"), [("a", "b"), ("b", "a")]),
        _case("duplicates", ids("a", "b"), [("a", "b"), ("a", "b"), ("b", "a"), ("b", "a")]),
        _case("dangling", ids("a", "b"), [("a", "ghost"), ("ghost", "b"), ("a", "b")]),
        # Object 속성 이름 — `{}` 로 사전을 만들면 상속 속성이 잡힌다
        _case("proto-names", ids("constructor", "__proto__", "toString"),
              [("constructor", "__proto__"), ("__proto__", "toString"), ("toString", "constructor"), ("constructor", "toString")]),
        _case("chain-20", ids(*[f"c{i}" for i in range(20)]),
              [(f"c{i}", f"c{i + 1}") for i in range(19)] + [("c0", "c19"), ("c3", "c12")]),
        # 접힌 줄(D641) — 자동 배치가 줄을 접는 긴 사슬. 앞 줄 끝에서 다음 줄 처음으로 돌아가는 엣지와 줄 안의 되돌림도 남의 카드를 지나지 않고 라우터가 길을 찾는다
        _case("pipeline-12-folded", ids(*[f"p{i}" for i in range(12)]),
              [(f"p{i}", f"p{i + 1}") for i in range(11)] + [("p4", "p3", {"max_iterations": 2}), ("p9", "p8", {"condition": "x", "max_iterations": 2})]),
        _case("chain-30-folded", ids(*[f"k{i}" for i in range(30)]), [(f"k{i}", f"k{i + 1}") for i in range(29)]),
        _case("fan-12", ids("s", *[f"w{i}" for i in range(12)], "j"),
              [("s", f"w{i}") for i in range(12)] + [(f"w{i}", "j") for i in range(12)] + [("s", "j")]),
        # 좌표 고정 — 사용자가 끌어 놓은 배치
        _case("vertical-stack", [_at("a", 40, 40), _at("b", 40, 260)], [("a", "b")]),
        _case("reversed", [_at("a", 480, 40), _at("b", 40, 40)], [("a", "b")]),
        _case("node-in-the-way", [_at("a", 40, 40), _at("b", 360, 40), _at("c", 680, 40)], [("a", "c")]),
        _case("tight-columns", [_at("a", 40, 40), _at("b", 40 + W + 20, 40), _at("c", 40 + 2 * (W + 20), 40)],
              [("a", "b"), ("b", "c"), ("a", "c")]),
        # 틈 8~11px — 격자 스냅 20 · 카드 폭 232 라 옆 칸에 붙이면(오프셋 240) 정확히 8px 이다(평가 경고 W2 — 옛 112px 타일도 같았다).
        # 핸들 바깥이 이웃의 벽에 닿아도 폴백하지 않는다: 둘(핸들끼리 맞닿음) · 셋(가운데를 건너뛰는 선과 되돌림) · 위아래 이웃 · 2×2 덩어리
        *[_case(f"gap-{g}-row", [_at("a", 40, 40), _at("b", 40 + W + g, 40), _at("c", 40 + 2 * (W + g), 40)],
                [("a", "b"), ("b", "c"), ("a", "c"), ("c", "a", {"max_iterations": 2})]) for g in (8, 9, 10, 11)],
        _case("gap-8-pair", [_at("a", 40, 40), _at("b", 40 + W + 8, 40)], [("a", "b"), ("b", "a", {"max_iterations": 2})]),
        _case("gap-8-stack", [_at("a", 40, 40), _at("b", 40, 40 + H + 8), _at("c", 40 + W + 8, 40)], [("a", "b"), ("b", "c"), ("a", "c")]),
        _case("gap-8-block", [_at("a", 40, 40), _at("b", 40 + W + 8, 40), _at("c", 40, 40 + H + 8), _at("d", 40 + W + 8, 40 + H + 8)],
              [("a", "d"), ("c", "b"), ("a", "b"), ("c", "d"), ("d", "a", {"max_iterations": 2})]),
        # 세로 틈 11px 의 위아래 이웃과 그 오른쪽(틈 30)의 합류 노드 — 둘에서 나온 선이 좁은 세로 통로 옆으로 모인다
        _case("gap-11-stack", [_at("a", 40, 40), _at("b", 40, 40 + H + 11), _at("c", 40 + W + 30, 77)],
              [("a", "c"), ("b", "c"), ("c", "a", {"max_iterations": 2})]),
        # 격자에 끌어 붙인 세로 이웃(한 칸 80 — 틈 16) — 새 카드로 촘촘하게 지은 배치는 옛 좌표 규칙에 걸리지 않고 저장 좌표 그대로 그려진다
        _case("snapped-column", [_at("a", 40, 40), _at("b", 40, 120), _at("c", 40, 200), _at("d", 360, 120)],
              [("a", "d"), ("b", "d"), ("c", "d"), ("d", "b", {"max_iterations": 2})]),
        _case("diagonal-wall", [_at("a", 40, 40), _at("w1", 360, 0), _at("w2", 360, 120), _at("w3", 360, 240), _at("b", 680, 120)],
              [("a", "b"), ("b", "a")]),
        _case("grid-4x4", [_at(f"g{r}{c}", 40 + c * 320, 40 + r * 100) for r in range(4) for c in range(4)],
              [(f"g{r}{c}", f"g{r2}{c + 1}") for r in range(4) for c in range(3) for r2 in range(4)]),
        # 불변식 4 — 종류는 좌표가 아니라 loopEdgeIndices 가 정한다: 왼쪽으로 놓은 정방향은 relay, 오른쪽으로 놓은 루프는 loop
        _case("swapped-two-cycle", [_at("a", 480, 40), _at("b", 40, 40)], [("a", "b"), ("b", "a", {"max_iterations": 2})]),
        # 반경 16 의 곡선이 상자를 스치던 배치 — 좁은 틈(8 ~ 16px)의 무작위 배치를 라우터로 돌려 찾았다(2026-10-22, mulberry32 시드 777 —
        # 6만 개에서 S, 40만 개에서 모서리). s16 둘은 짧은 Z 꼴의 S 곡선이 이웃 카드의 모서리를 스쳐 라우터가 그 두 꺾임에 반경을 적어 모서리로
        # 되돌린 자리, r16 은 줄이지 않은 모서리 곡선이 카드 안으로 파고드는 자리다(라우터가 반경을 줄인다) — T4b 가 그려지는 곡선으로 재고,
        # 라우터의 S 검사나 반경 줄이기를 빼면 빨개진다(2026-10-22 변이로 확인)
        _case("graze-s16-pair", [_at("f0", 248, 166), _at("f1", 484, 86), _at("f2", 8, 252)],
              [("f1", "f2", {"max_iterations": 2}), ("f2", "f1")]),
        _case("graze-s16-four", [_at("f0", 480, 86), _at("f1", 240, 154), _at("f2", 248, 12), _at("f3", 240, 234)],
              [("f3", "f3", {"max_iterations": 2}), ("f3", "f2"), ("f0", "f0"), ("f2", "f3"), ("f0", "f0")]),
        _case("graze-r16-corner",
              [_at("f0", 246, 298), _at("f1", 246, 225), _at("f2", 0, 85), _at("f3", 488, 219), _at("f4", 4, 231)],
              [("f0", "f2"), ("f2", "f2"), ("f0", "f3"), ("f0", "f1"), ("f3", "f4"), ("f1", "f0"), ("f4", "f3"), ("f1", "f0")]),
        # 옛 좌표(ui-overhaul §8.4) — 112px 타일 시절의 자동 배치 격자(220 × 180)로 저장된 팀. 232 폭 카드로는 이웃 층이 12px 겹치므로
        # 읽기 캔버스는 저장 좌표 대신 자동 배치로 그린다(test_old_coordinates_are_redrawn_with_the_auto_layout)
        _case("legacy-tile-grid", [_at("a", 40, 40), _at("b", 260, 40), _at("c", 260, 220), _at("d", 480, 130)],
              [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")], legacy=True),
        _case("overlap-same-spot", [_at("a", 40, 40), _at("b", 40, 40), _at("c", 40, 40)], [("a", "b"), ("b", "c"), ("c", "a")], "C6", editor=True),
        _case("overlap-partial", [_at("a", 40, 40), _at("b", 100, 60), _at("c", 300, 40)], [("a", "c"), ("b", "c")], "C6", editor=True),
    ]


# ── 기하(파이썬 쪽 — 모듈의 판정을 쓰지 않는다) ──────────────────────────────────────────────────────────────────


def _boxes(rect: dict, grow: float) -> list[tuple[float, float, float, float]]:
    """렌더되는 카드 상자 — 크기는 nodeRect 가 아니라 위의 실측 상수로 정한다. 카드 바깥에 붙는 것이 없어 상자는 하나다."""
    x, y = rect["x"], rect["y"]
    return [(x - grow, y - grow, x + RENDERED_W + grow, y + RENDERED_H + grow)]


def _crosses(a: list, b: list, box: tuple) -> bool:
    """축에 나란한 선분 a→b 가 상자의 열린 내부를 지나는가."""
    l, t, r, bt = box
    if abs(a[1] - b[1]) < 1e-6:
        lo, hi = min(a[0], b[0]), max(a[0], b[0])
        return t < a[1] < bt and max(lo, l) < min(hi, r) - 1e-9
    lo, hi = min(a[1], b[1]), max(a[1], b[1])
    return l < a[0] < r and max(lo, t) < min(hi, bt) - 1e-9


def _unit(a, b):
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    return ((b[0] - a[0]) / length, (b[1] - a[1]) / length, length) if length > 0 else None


def _s_join(pts: list, i: int) -> float:
    """edgeRouting.sJoin 의 거울 — 꼭짓점 i, i+1 이 Z 꼴(같은 방향으로 들고 나며 가운데가 직교)이고 가운데가 2r 보다 짧으면 S 곡선의 k, 아니면 0."""
    if i < 1 or i + 2 >= len(pts):
        return 0.0
    a, m, b = _unit(pts[i - 1], pts[i]), _unit(pts[i], pts[i + 1]), _unit(pts[i + 1], pts[i + 2])
    if not (a and m and b):
        return 0.0
    if abs(a[0] - b[0]) > 1e-9 or abs(a[1] - b[1]) > 1e-9 or abs(a[0] * m[0] + a[1] * m[1]) > 1e-9:
        return 0.0
    if not m[2] < 2 * RADIUS:
        return 0.0
    return min(RADIUS, a[2] / 2, b[2] / 2)


def _rounded_samples(pts: list, radii: list | None, step: float = 0.5) -> list[tuple[float, float]]:
    """그려지는 경로 — roundedPath 와 같은 기하를 0.5px 간격으로: 모서리마다 2차 곡선(반경은 앞뒤 선분 길이의 반 · radii 로 줄인 값),
    radii 가 비어 있는 Z 꼴 한 쌍은 3차 S 곡선 하나(조절점은 두 꺾임 자리 — 앞에서부터, S 가 쓴 꼭짓점은 건너뛴다)."""
    out: list[tuple[float, float]] = []

    def line(a, b):
        n = max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / step))
        out.extend((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1))

    cur = pts[0]
    i = 1
    while i < len(pts) - 1:
        free = not radii or (radii[i] is None and radii[i + 1] is None)
        k = _s_join(pts, i) if free else 0.0
        if k > 0:
            a, b = _unit(pts[i - 1], pts[i]), _unit(pts[i + 1], pts[i + 2])
            (x1, y1), (x2, y2) = pts[i], pts[i + 1]
            s = (x1 - a[0] * k, y1 - a[1] * k)
            e = (x2 + b[0] * k, y2 + b[1] * k)
            line(cur, s)
            n = max(4, math.ceil((math.hypot(e[0] - s[0], e[1] - s[1]) + 2 * k) / step))
            for j in range(1, n + 1):
                t = j / n
                u = 1 - t
                out.append((u ** 3 * s[0] + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * e[0],
                            u ** 3 * s[1] + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * e[1]))
            cur = e
            i += 2
            continue
        (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
        l1 = math.hypot(x1 - x0, y1 - y0) or 1
        l2 = math.hypot(x2 - x1, y2 - y1) or 1
        r = radii[i] if radii and radii[i] is not None else RADIUS
        rr = min(r, l1 / 2, l2 / 2)
        a = (x1 - (x1 - x0) / l1 * rr, y1 - (y1 - y0) / l1 * rr)
        b = (x1 + (x2 - x1) / l2 * rr, y1 + (y2 - y1) / l2 * rr)
        line(cur, a)
        n = max(2, math.ceil(rr * 2 / step))
        for k in range(1, n + 1):
            t = k / n
            u = 1 - t
            out.append((u * u * a[0] + 2 * u * t * x1 + t * t * b[0], u * u * a[1] + 2 * u * t * y1 + t * t * b[1]))
        cur = b
        i += 1
    line(cur, pts[-1])
    return out


def _on_path(pt: list, pts: list) -> bool:
    for a, b in zip(pts, pts[1:]):
        if abs(a[1] - b[1]) < 1e-6 and abs(pt[1] - a[1]) <= 0.5 and min(a[0], b[0]) - 0.5 <= pt[0] <= max(a[0], b[0]) + 0.5:
            return True
        if abs(a[0] - b[0]) < 1e-6 and abs(pt[0] - a[0]) <= 0.5 and min(a[1], b[1]) - 0.5 <= pt[1] <= max(a[1], b[1]) + 0.5:
            return True
    return False


# ── 실행 ──────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def routed(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 라우터는 node 로 부른다")
    corpus = _tracked() + _flow_graphs() + _parity_graphs() + _degenerate()
    tmp = tmp_path_factory.mktemp("edge-routing")
    corpus_path = tmp / "corpus.json"
    corpus_path.write_text(json.dumps(corpus), encoding="utf-8")
    runner = tmp / "edge-routing.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(GRAPH_JS), str(ROUTING_JS), str(corpus_path)],
                          capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert proc.returncode == 0, proc.stderr[-2000:]
    results = json.loads(proc.stdout)
    assert len(results) == len(corpus)
    return list(zip(corpus, results))


def _groups(routed, *names):
    return [(c, r) for c, r in routed if c["group"] in names]


def _routed_edges(r):
    """라우터가 길을 낸 엣지 — 둘레 길로 그려지는 루프는 라우터에 가지 않는다(test_only_lane_loops_skip_the_router 가 그것만 빠지는지 잰다)."""
    by = {x["id"]: x for x in r["rects"]}
    for e in r["edges"]:
        if e["source"] in by and e["target"] in by and not e["lane"]:
            yield e, by[e["source"]], by[e["target"]]


def test_corpus_has_every_branch(routed):
    counts: dict[str, int] = {}
    for c, _ in routed:
        counts[c["group"]] = counts.get(c["group"], 0) + 1
    assert counts.get("C1", 0) >= 10, "추적 그래프 코퍼스(tests/fixtures/graphs)가 비었다 — 경로가 틀렸나"
    assert counts.get("C2", 0) >= 1, "저장 좌표를 든 추적 그래프(tests/fixtures/graphs/saved_layout.json)가 없다"
    assert counts["C3"] == 200 and counts["C4"] == 300
    assert counts["C5"] >= 23 and counts["C6"] == 2
    assert counts["C7"] == 3 * counts["C1"]


def test_routing_never_throws(routed):
    """T1 — buildLayout 과 잡지 않은 routeAll 이 퇴화 그래프까지 예외 0."""
    errors = [f"{c['name']}: {r['error'][:300]}" for c, r in routed if r.get("error")]
    assert not errors, "\n".join(errors[:10])


def _stub_floor(rects: list[dict], at: list, forward: bool) -> float:
    """라우터의 cramp 와 같은 규칙 — 핸들에서 같은 높이의 다음 상자까지(소스는 오른쪽, 타깃은 왼쪽)가 스텁 최소 + 벽(10)보다
    짧으면 그 틈의 반이 최소다. 옆 칸에 붙인 이웃(틈 8px)에서는 2."""
    room = float("inf")
    for rect in rects:
        l, t, r, b = rect["x"], rect["y"], rect["x"] + rect["w"], rect["y"] + rect["h"]
        if not (t < at[1] < b):
            continue
        if forward and l >= at[0] - 0.5:
            room = min(room, l - at[0])
        if not forward and r <= at[0] + 0.5:
            room = min(room, at[0] - r)
    return MIN_STUB if room >= MIN_STUB + 4 else max(0.0, room / 2)


def test_only_lane_loops_skip_the_router(routed):
    """T1b — 라우터 길이 없는 엣지는 둘레 길로 그려지는 루프뿐이다(D570). 정방향은 늘 라우터 길이 있고(곡선으로 그려도 그 끝이 나눈 손잡이다), 둘레 길을 못
    놓은 루프도 라우터 길로 그린다."""
    bad = []
    for c, r in routed:
        if r.get("error"):
            continue
        by = {x["id"] for x in r["rects"]}
        for e in r["edges"]:
            if e["source"] not in by or e["target"] not in by:
                continue
            if e["lane"] and (e["kind"] != "loop" or e["direct"]):
                bad.append(f"{c['name']} {e['id']}: a lane on a {e['kind']} edge that also has a route")
            if not e["lane"] and not e["direct"]:
                bad.append(f"{c['name']} {e['id']}: {e['kind']} edge has neither a route nor a lane")
    assert not bad, "\n".join(bad[:20])


def test_paths_are_orthogonal_and_leave_from_the_handles(routed):
    """T2 · T3 — 모든 선분이 가로 · 세로, 첫 점 · 끝 점이 손잡이 바깥 가장자리(x 는 카드 변 ± 4, y 는 위 · 아래 변에서 portInset 안의 띠 — 한 변을 여럿이
    쓰면 엣지마다 다른 높이다, D570), 첫 · 끝 선분은 오른쪽으로 가는 가로 스텁. 스텁은 6 이상 — 손잡이 앞이 좁으면(옆 칸에 붙인 이웃) 그 틈의 반 이상.
    손잡이끼리 맞닿으면 길이 0 인 곧은 선."""
    bad = []
    for c, r in routed:
        if r.get("error"):
            continue
        for e, s, t in _routed_edges(r):
            p = e["points"]
            if not p or len(p) < 2:
                bad.append(f"{c['name']} {e['id']}: no points")
                continue
            if any(abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6 for a, b in zip(p, p[1:])):
                bad.append(f"{c['name']} {e['id']}: diagonal {p}")
            def band(n, y):
                return n["y"] + PORT_INSET - 1e-6 <= y <= n["y"] + n["h"] - PORT_INSET + 1e-6
            if abs(p[0][0] - (s["x"] + s["w"] + HANDLE_OUT)) > 1e-6 or abs(p[-1][0] - (t["x"] - HANDLE_OUT)) > 1e-6 \
                    or not band(s, p[0][1]) or not band(t, p[-1][1]):
                bad.append(f"{c['name']} {e['id']}: ends {p[0]} {p[-1]} are not on the handle bands of {s['id']} / {t['id']}")
            min_s, min_t = _stub_floor(r["rects"], p[0], True), _stub_floor(r["rects"], p[-1], False)
            first_ok = abs(p[1][1] - p[0][1]) < 1e-6 and p[1][0] - p[0][0] >= min_s - 0.5
            last_ok = abs(p[-1][1] - p[-2][1]) < 1e-6 and p[-1][0] - p[-2][0] >= min_t - 0.5
            if len(p) == 2 and abs(p[0][1] - p[1][1]) < 1e-6 and 0 <= p[1][0] - p[0][0]:
                first_ok = last_ok = True   # 곧은 선 — 핸들끼리 맞닿거나 가까운 이웃
            if not (first_ok and last_ok):
                bad.append(f"{c['name']} {e['id']}: stub {p[:2]} … {p[-2:]}")
    assert not bad, "\n".join(bad[:20])


def test_each_card_side_gives_every_edge_its_own_handle(routed):
    """T14 — 한 카드 변을 쓰는 엣지들(오른쪽 변에서 나가는 길 · 왼쪽 변으로 드는 길)은 손잡이 높이가 서로 MIN_PITCH 넘게 떨어진다(D570). 옛 캔버스는 변 가운데
    한 점에서 모두 나가고 들어가 화살촉이 한 점에 쌓이고 첫 · 끝 구간이 포개졌다(9노드 22엣지 gauntlet 의 assembler 에 일곱). 겹친 배치(C6)와, 좁은 이웃 —
    손잡이 바깥끼리 스텁 둘보다 가깝고 위아래로 겹치는 카드(옆 칸에 붙인 카드 — 틈에서 두 끝의 높이가 같아야 곧은 선이다), 또는 틈이 스텁 최소 둘보다 좁은 카드 —
    가 쓰는 변은 면제 — 그 변은 옛 규칙대로 가운데 하나다. 위아래로 떨어진 카드는 틈이 좁아도 면제가 아니다(Codex 1회차 P2 — 세로 300px 떨어진 카드가 변 전체를
    막던 자리)."""
    bad = []
    checked = 0
    for c, r in _groups(routed, "C1", "C2", "C3", "C4", "C5", "C7"):
        sides: dict[tuple, list] = {}
        tight: set[tuple] = set()
        for e, s, t in _routed_edges(r):
            p = e["points"]
            sides.setdefault((e["source"], "out"), []).append((p[0][1], e["id"]))
            sides.setdefault((e["target"], "in"), []).append((p[-1][1], e["id"]))
            d = p[-1][0] - p[0][0]
            if 0 <= d < 2 * STUB + 1 and (d < 2 * MIN_STUB or (s["y"] < t["y"] + t["h"] and t["y"] < s["y"] + s["h"])):
                tight |= {(e["source"], "out"), (e["target"], "in")}
        for (node, side), ys in sides.items():
            if (node, side) in tight:
                continue
            checked += len(ys) > 1
            ys.sort()
            for (y0, a), (y1, b) in zip(ys, ys[1:]):
                if y1 - y0 < MIN_PITCH:
                    bad.append(f"{c['name']} {node} {side}: {a} at {y0} and {b} at {y1}")
    assert checked > 500, checked
    assert not bad, f"{len(bad)} shared handles:\n" + "\n".join(bad[:20])


def test_no_edge_crosses_a_node_box(routed):
    """T4 · T5 — 남의 노드(렌더되는 카드 2px 부풀림)도, 자기 소스 · 타깃도 지나지 않는다. 겹친 배치(C6)만 면제.
    칩 · 출력이 생긴 화면(C7 — API 기억 · 도구 칩 · 실행 꼬리)도 같다."""
    bad = []
    for c, r in _groups(routed, "C1", "C2", "C3", "C4", "C5", "C7"):
        for e, _s, _t in _routed_edges(r):
            p = e["points"]
            for rect in r["rects"]:
                own = rect["id"] in (e["source"], e["target"])
                for box in _boxes(rect, TILE_CLEARANCE):
                    if any(_crosses(a, b, box) for a, b in zip(p, p[1:])):
                        bad.append(f"{c['name']} {e['id']} {e['source']}->{e['target']} crosses {'own ' if own else ''}{rect['id']}")
                        break
    assert not bad, f"{len(bad)} crossings:\n" + "\n".join(bad[:20])


def test_drawn_curves_stay_off_the_rendered_boxes(routed):
    """T4b — 그려지는 경로(반경 16 의 둥근 꺾임 · Z 꼴의 S 곡선, 0.5px 간격)가 렌더되는 카드 상자의 열린 내부에 들지 않는다. 꺾은선은 벽
    밖이어도 곡선은 꼭짓점에서 안쪽으로 질러 가 좁은 벽(2px) 위의 볼록한 모서리를 스칠 수 있다(ux05 재평가). 라우터가 그 꼭짓점만 반경을 줄이고,
    상자를 스치는 S 곡선은 모서리 둘로 되돌린다(graze-* 사례). 겹친 배치(C6)만 면제."""
    bad = []
    for c, r in _groups(routed, "C1", "C2", "C3", "C4", "C5", "C7"):
        rects = r["rects"]
        boxes = [(rect["id"], box) for rect in rects for box in _boxes(rect, 0)]
        for e, _s, _t in _routed_edges(r):
            p = e["points"]
            if len(p) < 3:
                continue   # 곧은 선은 T4 의 꺾은선 판정 그대로
            for x, y in _rounded_samples(p, e.get("radii")):
                hit = next((i for i, (l, t, rr, b) in boxes if l < x < rr and t < y < b), None)
                if hit is not None:
                    bad.append(f"{c['name']} {e['id']} {e['source']}->{e['target']} curve enters {hit} at {x:.2f},{y:.2f}")
                    break
    assert not bad, f"{len(bad)} curves:\n" + "\n".join(bad[:20])


def test_router_box_is_the_rendered_card(routed):
    """T4c — 라우터가 아는 노드 상자(nodeRect)가 렌더 실측 카드와 같다 — 폭 · 높이 모두, 칩 · 출력이 생긴 화면(C7)에서도. 상자를 작게 알면
    경로가 카드 가장자리를 지나고, 크게 알면 붙인 이웃(틈 8px) 사이의 통로가 닫혀 폴백이 돌아온다. 카드 바깥의 띠(옛 캡션 foot)는 없다."""
    bad = []
    for c, r in routed:
        for rect in r["rects"]:
            if (rect["w"], rect["h"]) != (RENDERED_W, RENDERED_H) or rect.get("foot") or rect.get("footW"):
                bad.append(f"{c['name']} {rect['id']}: router box {rect} != rendered {RENDERED_W}x{RENDERED_H}")
    assert not bad, "\n".join(bad[:20])


def test_output_and_chips_do_not_move_the_route(routed):
    """T12 — 카드에 API 기억 · 도구 칩이 붙거나 실행 출력이 생겨도(C7) 노드 상자와 경로가 칩 · 출력 없는 같은 그래프(C1)와 같다 —
    카드 높이가 늘 64 라 출력이 생겨도 경로를 다시 짓지 않는다(ui-overhaul §8.1, ux05 가 ux06 에 넘긴 acceptance)."""
    base = {c["name"]: r for c, r in _groups(routed, "C1")}
    bad = []
    checked = 0
    for c, r in _groups(routed, "C7"):
        b = base[c["name"].split("#")[0]]
        checked += 1
        if r["rects"] != b["rects"]:
            bad.append(f"{c['name']}: boxes moved")
        if [e["direct"] for e in r["edges"]] != [e["direct"] for e in b["edges"]]:
            bad.append(f"{c['name']}: routes moved")
    assert checked >= 30, checked
    assert not bad, "\n".join(bad[:20])


def _cramped(points: list[tuple[float, float]]) -> bool:
    """graph.js 의 cramped 와 같은 규칙을 이 시험이 따로 적는다 — 두 카드의 틈이 두 축 모두에서 MIN_NODE_GAP 보다 작다(겹침 포함)."""
    for i, (ax, ay) in enumerate(points):
        for bx, by in points[i + 1:]:
            gx = max(bx - (ax + RENDERED_W), ax - (bx + RENDERED_W))
            gy = max(by - (ay + RENDERED_H), ay - (by + RENDERED_H))
            if max(gx, gy) < MIN_NODE_GAP:
                return True
    return False


def test_old_coordinates_are_redrawn_with_the_auto_layout(routed):
    """T13 — 옛 좌표(ui-overhaul §8.4): 저장 좌표가 232×64 카드로 겹치거나 붙으면(112px 타일 시절의 좌표) 읽기 캔버스는 그 그래프 전체를
    자동 배치로 그리고, 그렇지 않은 저장 좌표는 그대로 그린다. 판정은 그릴 때만이다 — 시험의 입력(저장 좌표)은 고치지 않는다(불변식 5).
    legacy 표지를 단 사례는 반드시 다시 배치되고, 촘촘하지만 붙지 않은 새 배치(gap-8 · snapped-column)는 반드시 저장 좌표 그대로다. 겹침은 저장 좌표끼리만 잰다(D641 —
    좌표 없는 노드의 자리를 섞지 않는다, 일부만 좌표가 있는 그래프는 test_stored_positions_never_move_until_tidy_up)."""
    redrawn = kept = 0
    bad = []
    for c, r in routed:
        if r.get("error") or c.get("editor"):
            continue
        nodes = c["graph"].get("nodes", [])
        if not nodes or not any("position" in n for n in nodes):
            continue
        auto = {a["id"]: (a["x"], a["y"]) for a in r["auto"]}
        stored = {n["id"]: (n["position"]["x"], n["position"]["y"]) for n in nodes if "position" in n}
        drawn = {x["id"]: (x["x"], x["y"]) for x in r["rects"]}
        if _cramped(list(stored.values())):
            redrawn += 1
            if drawn != auto:
                bad.append(f"{c['name']}: cramped stored layout was drawn as stored")
        else:
            kept += 1
            if {k: drawn[k] for k in stored} != stored:
                bad.append(f"{c['name']}: a valid stored layout was redrawn")
        if c.get("legacy") and drawn != auto:
            bad.append(f"{c['name']}: the 112px-tile grid was not redrawn")
    names = {c["name"]: r for c, r in routed}
    for name in ("gap-8-pair", "gap-8-block", "snapped-column"):
        r = names[name]
        stored = {n["id"]: (n["position"]["x"], n["position"]["y"]) for n in next(c for c, _ in routed if c["name"] == name)["graph"]["nodes"]}
        if {x["id"]: (x["x"], x["y"]) for x in r["rects"]} != stored:
            bad.append(f"{name}: a compact layout made with the new cards was redrawn")
    assert redrawn >= 1 and kept >= 10, (redrawn, kept)
    assert not bad, "\n".join(bad[:20])


def test_no_fallback_outside_overlapping_layouts(routed):
    """T6 — 풀 수 있는 배치에서는 라우터가 길을 찾는다(routed = true)."""
    bad = [f"{c['name']} {e['id']}" for c, r in _groups(routed, "C1", "C2", "C3", "C4", "C5", "C7")
           for e, _s, _t in _routed_edges(r) if e["routed"] is not True]
    assert not bad, "\n".join(bad[:20])


def test_same_input_same_route(routed):
    """T7 — 깊은 복사한 입력으로 두 번 부르면 같은 JSON, buildLayout 이 실은 경로가 그 결과 그대로."""
    bad = []
    for c, r in routed:
        if r.get("error"):
            continue
        if not r["same"]:
            bad.append(f"{c['name']}: two calls differ")
        for e, _s, _t in _routed_edges(r):
            if e["points"] != e["direct"]:
                bad.append(f"{c['name']} {e['id']}: buildLayout points != routeAll")
    assert not bad, "\n".join(bad[:20])


def test_kind_follows_loop_classification_not_coordinates(routed):
    """T8 — data.kind === 'loop' ⟺ loopEdgeIndices(불변식 4). 좌표를 뒤집어 놓은 두 경우를 이름으로 한 번 더 본다.
    라우터 원문에는 import 가 없다(graph.js 와 테스트가 node 로 바로 부른다)."""
    bad = []
    for c, r in routed:
        if r.get("error"):
            continue
        loops = set(r["loops"])
        for e in r["edges"]:
            if (e["kind"] == "loop") != (int(e["id"][1:]) in loops):
                bad.append(f"{c['name']} {e['id']}: kind={e['kind']} loops={sorted(loops)}")
    assert not bad, "\n".join(bad[:20])
    swapped = next(r for c, r in routed if c["name"] == "swapped-two-cycle")
    assert [e["kind"] for e in swapped["edges"]] == ["relay", "loop"]
    reversed_ = next(r for c, r in routed if c["name"] == "reversed")
    assert [e["kind"] for e in reversed_["edges"]] == ["relay"]
    src = ROUTING_JS.read_text(encoding="utf-8")
    assert not re.search(r"^\s*import\b", src, re.M), "edgeRouting.js 는 import 가 없어야 한다"


def test_duplicate_edges_get_their_own_lanes(routed):
    """T9 — 같은 두 노드를 잇는 엣지 둘은 한 선으로 겹치지 않는다 — 정방향 둘은 손잡이부터 다르고(D570), 되돌림 둘은 둘레 길(또는 라우터 길)이 다르다."""
    r = next(r for c, r in routed if c["name"] == "duplicates")
    by = {e["id"]: e for e in r["edges"]}
    assert by["e0"]["points"] != by["e1"]["points"], by
    assert by["e0"]["points"][0] != by["e1"]["points"][0] and by["e0"]["points"][-1] != by["e1"]["points"][-1], by
    drawn = {i: by[i]["lane"] or by[i]["points"] for i in ("e2", "e3")}
    assert drawn["e2"] and drawn["e3"] and drawn["e2"] != drawn["e3"], by


def test_gate_label_sits_on_its_path(routed):
    """T10 — 게이트 글리프 자리(labelAt)가 그 경로의 선분 위."""
    bad = [f"{c['name']} {e['id']}: {e['labelAt']}" for c, r in _groups(routed, "C1", "C2", "C3", "C4", "C5", "C7")
           for e, _s, _t in _routed_edges(r) if not e["labelAt"] or not _on_path(e["labelAt"], e["points"])]
    assert not bad, "\n".join(bad[:20])


def test_routing_a_dense_team_is_fast_enough(routed):
    """T11 — 연기 검사: gauntlet_loop(9노드 22엣지) routeCanvas(둘레 길 + 라우터 두 판 — 가운데 손잡이로 한 번, 나눈 손잡이로 한 번, D570) 중앙값이 50ms
    아래. 프레임 예산(16.7ms)의 실측은 canvas-routing.spec.js 가 브라우저에서 잰다 — 여기 상한은 CI 러너까지 견디는 느슨한 값이다."""
    timed = [(c, r) for c, r in routed if c.get("time")]
    assert timed, "gauntlet_loop 가 코퍼스에 없다"
    c, r = timed[0]
    print(f"gauntlet_loop routeCanvas median {r['medianMs']:.2f}ms")
    assert r["medianMs"] < 50, r["medianMs"]


# ── 자동 배치(D641) — 층 배열 · 교차 수 · 접힌 줄 · 사람이 놓은 자리 ────────────────────────────────────────────────────

LAYOUT_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
import { performance } from 'node:perf_hooks'
const [graphJs, casesPath, orgJs] = process.argv.slice(2)
const g = await import(pathToFileURL(graphJs).href)
const oc = await import(pathToFileURL(orgJs).href)
const { computeLayers, rowStepFor, LAYER_STEP, LAYOUT_ORIGIN, buildLayout, layerLayout, layerPositions, shownPositions, adoptLayout, loopEdgeIndices,
  keepShownPositions, reloadExternal, settleNewNodes, spotForNew, clearNewCards, liveMoves, splitNodeChanges, dragEndChanges, liveDrags } = g
// JSON 에 없는 수(NaN · Infinity)는 글자로 실어 와 여기서 되살린다
const NONFINITE = { NaN: NaN, Infinity: Infinity, '-Infinity': -Infinity }
const revive = (doc) => { for (const n of doc?.graph?.nodes || doc?.nodes || []) if (n.position) for (const k of ['x', 'y']) if (n.position[k] in NONFINITE) n.position[k] = NONFINITE[n.position[k]] }
const at = (rfNodes) => Object.fromEntries(rfNodes.map((n) => [n.id, n.position]))

// D552 의 자동 배치(dev c7e7d285 의 layerPositions) 그대로 — 견줄 기준이다. 모듈에서 걷혔으므로 여기 적어 둔다
function d552(nodes, edges = []) {
  const { layer, fwd } = computeLayers(nodes, edges)
  const byLayer = new Map()
  nodes.forEach((n) => { const l = layer[n.id] || 0; if (!byLayer.has(l)) byLayer.set(l, []); byLayer.get(l).push(n.id) })
  const layersSorted = [...byLayer.keys()].sort((a, b) => a - b)
  const orderIdx = Object.create(null)
  layersSorted.forEach((l) => byLayer.get(l).forEach((id, i) => (orderIdx[id] = i)))
  const preds = Object.create(null), succs = Object.create(null)
  nodes.forEach((n) => { preds[n.id] = []; succs[n.id] = [] })
  fwd.forEach((e) => { if (succs[e.from] && preds[e.to]) { succs[e.from].push(e.to); preds[e.to].push(e.from) } })
  const sweep = (ls, refOf) => ls.forEach((l) => {
    const arr = byLayer.get(l)
    const score = (id) => { const refs = refOf(id); return refs.length ? refs.reduce((s, r) => s + orderIdx[r], 0) / refs.length : orderIdx[id] }
    arr.sort((a, b) => score(a) - score(b))
    arr.forEach((id, i) => (orderIdx[id] = i))
  })
  for (let i = 0; i < 2; i++) { sweep(layersSorted.slice(1), (id) => preds[id]); sweep([...layersSorted].reverse().slice(1), (id) => succs[id]) }
  const maxCount = Math.max(1, ...layersSorted.map((l) => byLayer.get(l).length))
  const rowStep = rowStepFor(maxCount)
  const pos = Object.create(null)
  layersSorted.forEach((l) => { const arr = byLayer.get(l); const off = (maxCount - arr.length) / 2
    arr.forEach((id, i) => { pos[id] = { x: l * LAYER_STEP + LAYOUT_ORIGIN, y: Math.round((i + off) * rowStep) + LAYOUT_ORIGIN } }) })
  return pos
}

// 그려지는 모양(edgeLayout 의 geom) — 곡선은 32 조각, 둘레 길 · 라우터 길은 꺾은선 그대로
const cubic = ([p0, c1, c2, p3], t) => { const u = 1 - t; return [u ** 3 * p0[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t ** 3 * p3[0], u ** 3 * p0[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t ** 3 * p3[1]] }
const polyline = (geom) => (geom.shape === 'curve' ? Array.from({ length: 33 }, (_, k) => cubic(geom.points, k / 32)) : geom.points)
function drawn(graph, pos) {
  const nodes = graph.nodes.map((n) => ({ ...n, position: pos[n.id] }))
  const flow = buildLayout({ graph: { parallel_groups: [], ...graph, nodes } }, { fitLegacy: false })
  return { rects: flow.rfNodes.map((n) => ({ id: n.id, x: n.position.x, y: n.position.y })), paths: flow.rfEdges.filter((e) => e.data.geom).map((e) => polyline(e.data.geom)) }
}
const time = (fn, n) => { for (let k = 0; k < 2; k++) fn(); const ts = []; for (let k = 0; k < n; k++) { const t0 = performance.now(); fn(); ts.push(performance.now() - t0) } ts.sort((a, b) => a - b); return ts[n >> 1] }

const cases = JSON.parse(readFileSync(casesPath, 'utf8'))
const out = cases.map((c) => {
  try {
    const nodes = c.graph?.nodes || [], edges = c.graph?.edges || []
    if (c.kind === 'compare') {
      const lay = layerLayout(nodes, edges)
      return { old: drawn(c.graph, d552(nodes, edges)), new: drawn(c.graph, lay.pos), bands: lay.bands, stats: lay.stats }
    }
    if (c.kind === 'order') {
      return { a: layerPositions(nodes, edges), b: layerPositions(nodes, c.shuffled), c: layerPositions(JSON.parse(JSON.stringify(nodes)), edges),
        loopsA: [...loopEdgeIndices(nodes, edges)].map((i) => `${edges[i].from}>${edges[i].to}`).sort(),
        loopsB: [...loopEdgeIndices(nodes, c.shuffled)].map((i) => `${c.shuffled[i].from}>${c.shuffled[i].to}`).sort() }
    }
    if (c.kind === 'time') {
      const lay = layerLayout(nodes, edges)
      return { ms: time(() => layerLayout(nodes, edges), c.repeat || 9), stats: lay.stats, pos: lay.pos }
    }
    if (c.kind === 'grow') {
      // 팀이 한 걸음씩 바뀐다 — 읽기 캔버스(ExecutionView 의 병합 규칙), 편집기의 바깥 변경 다시 읽기(Reload — reloadExternal), 조직도
      let prevNodes = [], base = {}, adopted = null
      return { steps: c.steps.map((graph) => {
        const flow = buildLayout({ graph: { parallel_groups: [], ...graph } })
        const shown = keepShownPositions(flow.rfNodes, prevNodes, { moved: {}, base })
        base = at(flow.rfNodes)
        prevNodes = flow.rfNodes.map((n) => ({ ...n, position: shown[n.id] }))
        const doc = { meta: { id: 's' }, graph: JSON.parse(JSON.stringify(graph)) }
        adopted = adopted ? reloadExternal(adopted, doc).loaded : adoptLayout(doc)
        const org = oc.orgChartLayout(graph)
        return { computed: base, shown, adopted: Object.fromEntries(adopted.graph.nodes.map((n) => [n.id, n.position])),
          org: org.nodes.map((b) => ({ id: b.id, x: b.x, y: b.y, w: b.w, h: b.h })) }
      }) }
    }
    if (c.kind === 'shown-time') {
      const placed = nodes.map((n, i) => ({ ...n, position: { x: 40 + 400 * i, y: 40 } }))
      return { ms: time(() => shownPositions(placed, edges, { fitLegacy: false }), 9), layoutMs: time(() => layerLayout(nodes, edges), 3) }
    }
    if (c.kind === 'keep') {
      return { out: keepShownPositions(c.computed, c.prev, { moved: c.moved, base: c.base }) }
    }
    if (c.kind === 'shown') {
      revive(c.doc); revive(c.graph); revive(c.prior)
      const before = JSON.stringify(c.doc)
      const shown = shownPositions(nodes, edges, { fitLegacy: c.fitLegacy !== false })
      const adopted = c.prior ? reloadExternal(c.prior, c.doc).loaded : adoptLayout(c.doc)
      return { shown, adopted, same: adopted === c.doc, untouched: JSON.stringify(c.doc) === before, auto: layerPositions(nodes, edges) }
    }
    if (c.kind === 'place') {
      // 편집 캔버스(fitLegacy 끔)가 좌표 없는 노드를 놓는다 — 사람이 놓은 카드끼리는 겹쳐 있어도 그대로다
      revive(c.graph)
      return { pos: shownPositions(nodes, edges, { fitLegacy: false }).pos }
    }
    if (c.kind === 'reconcile') {
      // 편집기의 바깥 변경 다시 읽기(StructureEditor.reconcileExternal) — 열고(adoptLayout) 저장하지 않고 끌거나(drag) 노드를 더한 뒤(add), 바깥에서 고친 판을 Merge · Reload
      const opened = adoptLayout(c.open)
      const local = JSON.parse(JSON.stringify(opened))
      for (const [id, p] of Object.entries(c.drag || {})) local.graph.nodes.find((n) => n.id === id).position = p
      for (const n of c.add || []) local.graph.nodes.push(n)
      const r = reloadExternal(opened, c.remote, c.merge === false ? null : local)
      const spots = (doc) => Object.fromEntries(doc.graph.nodes.map((n) => [n.id, n.position]))
      const canvas = buildLayout({ graph: { parallel_groups: [], ...r.document.graph } }, { fitLegacy: false })
      return { opened: spots(opened), loaded: spots(r.loaded), next: spots(r.document), drawn: at(canvas.rfNodes), conflicts: r.conflicts }
    }
    if (c.kind === 'keepdrag') {
      // 읽기 캔버스(ExecutionView)의 새로 읽기 — 걸음마다 그린 뒤 drags 의 카드를 끌어 놓고(posRef), 다음 걸음에서 그래프가 자란다
      let prevNodes = [], base = {}
      const moved = {}
      return { steps: c.steps.map((graph, i) => {
        const flow = buildLayout({ graph: { parallel_groups: [], ...graph } })
        const shown = keepShownPositions(flow.rfNodes, prevNodes, { moved, base })
        const used = { ...moved }
        base = at(flow.rfNodes)
        // `{onto: id}` — 다음 걸음이 그 노드에 계산할 자리로 끈다
        const next = c.steps[i + 1] && at(buildLayout({ graph: { parallel_groups: [], ...c.steps[i + 1] } }).rfNodes)
        for (const [id, p] of Object.entries((c.drags || [])[i] || {})) moved[id] = p.onto ? { ...next[p.onto] } : p
        prevNodes = flow.rfNodes.map((n) => ({ ...n, position: moved[n.id] || shown[n.id] }))
        return { shown: { ...shown }, moved: used }
      }) }
    }
    if (c.kind === 'editdrag') {
      // 편집기 캔버스(ExecutionView 의 노드 병합 effect) — 걸음마다 판(모든 노드에 자리가 있다)을 그리고, 그 뒤 drags 의 카드를 끌어 놓는다(posRef — 판에도 같은 자리가
      // 적혀 다음 걸음으로 온다). 노드를 지운 걸음에서 그 노드의 끌기 기억은 liveMoves 가 버린다
      let prevNodes = [], base = {}, moved = {}
      return { steps: c.steps.map((graph, i) => {
        const flow = buildLayout({ graph: { parallel_groups: [], ...graph } }, { fitLegacy: false })
        moved = liveMoves(moved, flow.rfNodes)
        const shown = keepShownPositions(flow.rfNodes, prevNodes, { moved, base })
        base = at(flow.rfNodes)
        for (const [id, p] of Object.entries((c.drags || [])[i] || {})) moved = { ...moved, [id]: p }
        prevNodes = flow.rfNodes.map((n) => ({ ...n, position: moved[n.id] || shown[n.id] }))
        return { shown: { ...shown }, doc: at(flow.rfNodes) }
      }) }
    }
    if (c.kind === 'split') {
      // 캔버스가 받은 노드 변경 가르기(ExecutionView takeNodeChanges → splitNodeChanges) — 호출마다 { changes, byKey } (onNodesChange) · { dragStop: nodes }
      // (onNodeDragStop → dragEndChanges) · { prune: 그릴 노드 id } (캔버스 effect 의 liveDrags) · { reset: true } (자리를 판으로 되돌림)를 차례로 넣는다.
      // 끌던 카드 표시(live)는 호출 사이에 이어진다(캔버스의 liveDragRef)
      let live = new Set()
      return { out: c.calls.map((gs) => {
        if (gs.prune || gs.reset) {
          live = gs.reset ? new Set() : liveDrags(live, gs.prune.map((id) => ({ id })))
          return { apply: [], moves: [], live: [...live].sort() }
        }
        const { apply, moves } = splitNodeChanges(gs.dragStop ? dragEndChanges(gs.dragStop) : gs.changes, live, { byKey: !!gs.byKey })
        return { apply, moves, live: [...live].sort() }
      }) }
    }
    if (c.kind === 'settle') {
      // 편집기 캔버스의 굳은 이동(ExecutionView onNodesChange → splitNodeChanges → posRef · StructureEditor.handleMove) — 판을 그린 뒤 xyflow 가 낸 변경(제스처마다
      // c.gestures)으로 캔버스가 옮긴 카드 전부를 옮겨 그리고, 받은 이동(written)을 끌기 기억과 판에 적어 다시 그린다. 그 뒤 adds 의 `+` 로 노드를 더한다(spotForNew).
      // old 는 옛 캔버스의 길 — 잡은 카드(grabbed, onNodeDragStop) 하나만 적거나 화살표 키(grabbed 없음)면 아무것도 적지 않는다
      const live = new Set()
      const moves = c.gestures.flatMap((gs) => splitNodeChanges(gs.changes, live, { byKey: !!gs.byKey }).moves)
      const run = (written) => {
        const graph = JSON.parse(JSON.stringify(c.graph))
        const first = buildLayout({ graph: { parallel_groups: [], ...graph } }, { fitLegacy: false })
        let base = at(first.rfNodes)
        const onCanvas = Object.fromEntries(moves)
        let prevNodes = first.rfNodes.map((n) => ({ ...n, position: onCanvas[n.id] || n.position }))
        const to = new Map(written)
        for (const n of graph.nodes) { const p = to.get(n.id); if (p) n.position = { x: Math.round(p.x), y: Math.round(p.y) } }
        let moved = { ...Object.fromEntries(written) }
        const steps = []
        const render = () => {
          const flow = buildLayout({ graph: { parallel_groups: [], ...graph } }, { fitLegacy: false })
          moved = liveMoves(moved, flow.rfNodes)
          const shown = keepShownPositions(flow.rfNodes, prevNodes, { moved, base })
          base = at(flow.rfNodes)
          prevNodes = flow.rfNodes.map((n) => ({ ...n, position: shown[n.id] }))
          steps.push({ shown: { ...shown }, doc: at(flow.rfNodes) })
        }
        render()
        for (const [k, from] of (c.adds || []).entries()) {
          const id = `new${k}`
          graph.nodes.push({ id, position: spotForNew(graph, from) })
          if (from) graph.edges.push({ from, to: id, transfer: { mode: 'relay', payload: 'full' } })
          render()
        }
        return steps
      }
      return { moves, now: run(moves), old: run(c.grabbed ? moves.filter(([id]) => id === c.grabbed) : []) }
    }
    if (c.kind === 'addnode') {
      // 편집기에서 노드를 하나씩 더한다(StructureEditor.placeNew → spotForNew) — from 이 있으면 `+` 로 누른 노드
      const graph = JSON.parse(JSON.stringify(c.graph)); revive(graph)
      const added = []
      for (const [k, from] of (c.adds || [null]).entries()) {
        const id = `new${k}`
        graph.nodes.push({ id, position: spotForNew(graph, from) })
        if (from) graph.edges.push({ from, to: id, transfer: { mode: 'relay', payload: 'full' } })
        added.push(id)
      }
      return { pos: Object.fromEntries(graph.nodes.map((n) => [n.id, n.position])), added }
    }
    if (c.kind === 'paste') {
      // 편집기의 붙여넣기 · 복제(StructureEditor.pasteClip → settleNewNodes, 조각째)
      const doc = { meta: { id: 's' }, graph: c.graph }
      const next = settleNewNodes(doc, c.ids, { together: true })
      return { pos: Object.fromEntries(next.graph.nodes.map((n) => [n.id, n.position])), same: next === doc }
    }
    if (c.kind === 'gate') {
      // 새 카드의 관문(clearNewCards)을 바로 부른다 — 좌표의 NaN · Infinity 는 글자로 온다
      const spots = Object.create(null)
      for (const [id, p] of Object.entries(c.spots)) spots[id] = { x: NONFINITE[p.x] ?? p.x, y: NONFINITE[p.y] ?? p.y }
      return { out: clearNewCards(spots, c.fresh, { together: !!c.together }) }
    }
    if (c.kind === 'place-time') {
      revive(c.graph)
      return { ms: time(() => shownPositions(nodes, edges, { fitLegacy: false }), 3), pos: shownPositions(nodes, edges, { fitLegacy: false }).pos }
    }
    return { pos: layerPositions(nodes, edges), lay: layerLayout(nodes, edges) }
  } catch (e) { return { error: String((e && e.stack) || e) } }
})
process.stdout.write(JSON.stringify(out))
"""


def _flow_edges(pairs: list) -> list[dict]:
    """(from, to[, 1 = 조건 + 상한 되돌림 | 0 = 조건만]) → 엣지."""
    out = []
    for p in pairs:
        e = {"from": p[0], "to": p[1]}
        if len(p) > 2:
            e["condition"] = "output.verdict != 'pass'" if p[2] else "output.verdict == 'pass'"
            if p[2]:
                e["max_iterations"] = 2
        out.append(e)
    return out


def _graph(ids: list[str], pairs: list) -> dict:
    return {"nodes": [{"id": i} for i in ids], "edges": _flow_edges(pairs)}


def _representatives() -> dict[str, dict]:
    """대표 그래프 — 사람 말로 "일자로 길다" · "허브와 갈래" · "엣지가 많다" 인 팀의 모양."""
    pipe = [f"p{i}" for i in range(12)]
    workers = [f"w{i}" for i in range(6)]
    sak = [f"s{i}" for i in range(12)]
    return {
        # 긴 파이프라인 — 계획에서 출하까지 열두 단계, 검증 둘이 앞 단계로 되돌린다(Del 이 짓는 흔한 꼴)
        "pipeline-12": _graph(pipe, [(pipe[i], pipe[i + 1]) for i in range(11)] + [("p4", "p3", 1), ("p9", "p8", 1)]),
        # 허브 · 갈래 — 감독자가 여섯 담당에게 조건 엣지로 맡기고 담당이 돌아온다(D137)
        "hub-6": {"nodes": [{"id": "hub", "dispatch": True}] + [{"id": w} for w in workers],
                  "edges": [{"from": "hub", "to": w, "condition": f"output.next == '{w}'"} for w in workers]
                  + [{"from": w, "to": "hub", "max_iterations": 2} for w in workers]},
        # 다이아몬드 — 셋으로 갈라졌다 모이고, 처음 노드의 원문을 마지막 노드가 다시 받는다
        "diamond-skip": _graph(["a", "b", "c", "d", "e"], [("a", "b"), ("a", "c"), ("a", "d"), ("b", "e"), ("c", "e"), ("d", "e"), ("a", "e")]),
        # 문맥 엣지가 든 조사 파이프라인 — 사이 노드를 건너 앞 노드의 원문을 다시 받는 엣지 넷과 검증 되돌림(Del 지침이 줄이려는 꼴)
        "research-context": _graph(["brief", "search", "read", "draft", "check", "final"],
                                   [("brief", "search"), ("search", "read"), ("read", "draft"), ("draft", "check"), ("check", "final"), ("brief", "draft"),
                                    ("brief", "check"), ("read", "check"), ("search", "final"), ("check", "draft", 1)]),
        # 문맥 엣지가 많은 팀 — 이 저장소 주인의 Del 이 지은 12노드 34엣지 팀의 위상(이름만 바꿨다)
        "context-edges": _graph(sak, [("s0", "s1"), ("s0", "s2"), ("s0", "s3"), ("s1", "s3"), ("s2", "s3"), ("s3", "s4"), ("s0", "s4"), ("s4", "s5"),
                                      ("s0", "s5"), ("s5", "s1", 1), ("s5", "s2", 1), ("s5", "s3", 1), ("s5", "s6", 0), ("s0", "s6"), ("s5", "s7", 0),
                                      ("s0", "s7"), ("s6", "s7"), ("s4", "s8"), ("s6", "s8"), ("s7", "s8"), ("s0", "s9"), ("s4", "s9"), ("s5", "s9", 0),
                                      ("s6", "s9"), ("s7", "s9"), ("s8", "s9"), ("s9", "s10"), ("s0", "s10"), ("s4", "s10"), ("s6", "s10"),
                                      ("s7", "s10"), ("s8", "s10"), ("s10", "s9", 1), ("s10", "s11", 0)]),
    }


def _big(n: int, m: int, seed: int) -> dict:
    """노드 n · 엣지 m 의 큰 팀(시드 고정) — 사슬 하나에 앞으로 가는 엣지와 되돌림(10%)을 섞는다."""
    rng = random.Random(seed)
    ids = [f"n{i}" for i in range(n)]
    pairs: list = [(ids[rng.randrange(i)], ids[i]) for i in range(1, n)]
    while len(pairs) < m:
        a, b = sorted(rng.sample(range(n), 2))
        pairs.append((ids[b], ids[a], 1) if rng.random() < 0.1 else (ids[a], ids[b]))
    return _graph(ids, pairs)


def _layout_cases() -> list[dict]:
    import random
    cases: list[dict] = []
    corpus = [(c["name"], c["graph"]) for c in _tracked() if c["group"] == "C1"] + [(c["name"], c["graph"]) for c in _flow_graphs()] \
        + [(c["name"], c["graph"]) for c in _parity_graphs()]
    for name, graph in corpus:
        cases.append({"name": name, "kind": "compare", "graph": graph})
    for name, graph in _representatives().items():
        cases.append({"name": name, "kind": "compare", "graph": graph, "rep": True})
    rng = random.Random(641)
    for c in _flow_graphs()[:60]:
        shuffled = list(c["graph"]["edges"])
        rng.shuffle(shuffled)
        cases.append({"name": c["name"] + "#order", "kind": "order", "graph": c["graph"], "shuffled": shuffled})
    # 경계 — 빈 그래프 · 하나 · 제자리 루프만 · 루프만 · 끊어진 조각 · 중첩 팀 · 엣지 없는 여럿 · 이름이 Object 속성 · 200 사슬
    edge = [
        ("empty", {"nodes": [], "edges": []}),
        ("one", {"nodes": [{"id": "a"}], "edges": []}),
        ("self-loop-only", {"nodes": [{"id": "a"}, {"id": "b"}], "edges": [{"from": "a", "to": "a", "max_iterations": 2}]}),
        ("loops-only", {"nodes": [{"id": "a"}, {"id": "b"}, {"id": "c"}],
                        "edges": [{"from": "a", "to": "b", "max_iterations": 2}, {"from": "b", "to": "a", "max_iterations": 2},
                                  {"from": "c", "to": "c", "max_iterations": 1}]}),
        ("islands", _graph(["a", "b", "c", "x", "y", "z", "lone1", "lone2", "lone3"], [("a", "b"), ("b", "c"), ("x", "y"), ("y", "z"), ("z", "x", 1)])),
        ("nested-org", {"nodes": [{"id": "plan"}, {"id": "blk", "kind": "org", "org_ref": "inner"}, {"id": "verify"}],
                        "edges": [{"from": "plan", "to": "blk"}, {"from": "blk", "to": "verify"},
                                  {"from": "verify", "to": "blk", "condition": "x", "max_iterations": 2}]}),
        ("no-edges-7", {"nodes": [{"id": f"u{i}"} for i in range(7)], "edges": []}),
        ("proto-names", _graph(["constructor", "__proto__", "toString", "valueOf"],
                               [("constructor", "__proto__"), ("__proto__", "toString"), ("toString", "valueOf")])),
        ("chain-200", _graph([f"c{i}" for i in range(200)], [(f"c{i}", f"c{i + 1}") for i in range(199)])),
    ]
    for name, graph in edge:
        cases.append({"name": name, "kind": "plain", "graph": graph})
    cases.append({"name": "big-200-600", "kind": "time", "graph": _big(200, 600, 641), "repeat": 7})
    gauntlet = next(c["graph"] for c in _tracked() if c["name"].endswith("gauntlet_loop.json"))
    cases.append({"name": "gauntlet-time", "kind": "time", "graph": gauntlet, "repeat": 21})
    for k in (1000, 2000):
        cases.append({"name": f"chain-{k}", "kind": "time", "graph": _chain(k), "repeat": 3})
    cases.append({"name": "chain-2000-placed", "kind": "shown-time", "graph": _chain(2000)})
    return cases


def _doc(nodes: list[dict], pairs: list) -> dict:
    return {"meta": {"id": "s", "name": "S"}, "graph": {"nodes": nodes, "edges": _flow_edges(pairs)}}


def _shown_cases() -> list[dict]:
    chain = [("a", "b"), ("b", "c"), ("c", "d")]
    cases = {
        # 좌표가 다 있다 — 그대로, 같은 문서
        "stored-all": _doc([_at("a", 40, 40), _at("b", 640, 300), _at("c", 40, 500), _at("d", 1240, 40)], chain),
        # 좌표가 하나도 없다 — 자동 배치를 저장 좌표 자리에 담는다
        "stored-none": _doc([{"id": x} for x in "abcd"], chain),
        # 일부만 — b 는 사람이 a 의 자동 자리(40, 40)에 놓았다. 옛 규칙은 자동 자리까지 섞어 재어 겹침으로 보고 그래프 전체를 다시 흘렸다(b 가 움직였다)
        "stored-mixed": _doc([{"id": "a"}, _at("b", 40, 40), {"id": "c"}, {"id": "d"}, {"id": "lone"}], chain),
        # 일부만 — m 의 자리(a 의 오른쪽 한 층)를 200 간격으로 엇갈려 선 카드 셋이 막는다. 카드 하나가 두 자리를 막아 여섯 자리가 연달아 찬다
        "stored-staggered": _doc([_at("a", 40, 40), {"id": "m"}, _at("b1", 440, 90), _at("b2", 440, 290), _at("b3", 440, 490)], [("a", "m")]),
        # 112px 타일 시절의 저장 좌표(220 간격) — 카드끼리 겹쳐 전체 자동 배치
        "stored-legacy": _doc([_at("a", 40, 40), _at("b", 260, 40), _at("c", 480, 40), _at("d", 700, 40)], chain),
    }
    out = [{"name": name, "kind": "shown", "graph": doc["graph"], "doc": doc} for name, doc in cases.items()]
    # 편집기는 옛 좌표 판정을 끈 채 그린다 — 사람이 겹쳐 놓은 배치도 그대로
    legacy = cases["stored-legacy"]
    out.append({"name": "stored-legacy-editor", "kind": "shown", "graph": legacy["graph"], "doc": legacy, "fitLegacy": False})
    # 바깥에서 고친 팀을 다시 읽기 — 앞 판(prior)에서 자리를 받은 a~d 는 그 자리 그대로, Del 이 더한 e(d → e)만 놓인다
    prior = _doc([_at("a", 40, 40), _at("b", 440, 140), _at("c", 840, 40), _at("d", 1240, 140)], chain)
    remote = _doc([{"id": x} for x in "abcde"], chain + [("d", "e")])
    out.append({"name": "reload-with-prior", "kind": "shown", "graph": remote["graph"], "doc": remote, "prior": prior})
    return out


@pytest.fixture(scope="module")
def laid(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 배치는 node 로 부른다")
    cases = _layout_cases() + _shown_cases() + _grow_cases() + _nonfinite_shown_cases() + _keep_cases() + _reconcile_cases() + _crowded_place_cases()
    cases += [{**c, "kind": "keepdrag"} for c in _keepdrag_cases()] + [{**c, "kind": "addnode"} for c in _addnode_cases()]
    cases += [{**c, "kind": "editdrag"} for c in _editdrag_cases()] + [{**c, "kind": "settle"} for c in _settle_cases()]
    cases += [{**c, "kind": "split"} for c in _split_cases()]
    cases += [{**c, "kind": "paste"} for c in _paste_cases()] + _limit_table_cases() + [{**c, "kind": "gate"} for c in _gate_cases()]
    tmp = tmp_path_factory.mktemp("auto-layout")
    path = tmp / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    runner = tmp / "auto-layout.mjs"
    runner.write_text(LAYOUT_RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(GRAPH_JS), str(path), str(ORG_JS)], capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert proc.returncode == 0, proc.stderr[-2000:]
    results = json.loads(proc.stdout)
    errors = [f"{c['name']}: {r['error'][:300]}" for c, r in zip(cases, results) if r.get("error")]
    assert not errors, "\n".join(errors[:10])
    return {c["name"]: (c, r) for c, r in zip(cases, results)}


def _seg_cross(a, b, c, d) -> tuple | None:
    """두 선분이 서로의 안쪽에서 건너는 점(끝이 닿거나 겹쳐 달리는 것은 건넘이 아니다)."""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2, d3, d4 = orient(c, d, a), orient(c, d, b), orient(a, b, c), orient(a, b, d)
    if ((d1 > 1e-9 and d2 < -1e-9) or (d1 < -1e-9 and d2 > 1e-9)) and ((d3 > 1e-9 and d4 < -1e-9) or (d3 < -1e-9 and d4 > 1e-9)):
        t = d1 / (d1 - d2)
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    return None


def _edge_crossings(paths: list) -> int:
    """그려진 엣지끼리 건너는 수 — 엣지 쌍마다 건너는 점을 다 센다. 끝점(카드 변) 6px 안의 만남은 같은 카드에 닿는 선이라 세지 않는다.
    모듈의 판정을 쓰지 않고 여기서 따로 잰다."""
    boxes = [(min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)) for pts in paths]
    total = 0
    for i, a in enumerate(paths):
        for j in range(i + 1, len(paths)):
            b, ba, bb = paths[j], boxes[i], boxes[j]
            if ba[0] > bb[2] or bb[0] > ba[2] or ba[1] > bb[3] or bb[1] > ba[3]:
                continue
            ends = (a[0], a[-1], b[0], b[-1])
            for s in range(len(a) - 1):
                lo_x, hi_x = min(a[s][0], a[s + 1][0]), max(a[s][0], a[s + 1][0])
                lo_y, hi_y = min(a[s][1], a[s + 1][1]), max(a[s][1], a[s + 1][1])
                if lo_x > bb[2] or bb[0] > hi_x or lo_y > bb[3] or bb[1] > hi_y:
                    continue
                for t in range(len(b) - 1):
                    hit = _seg_cross(a[s], a[s + 1], b[t], b[t + 1])
                    if hit and not any(math.hypot(hit[0] - e[0], hit[1] - e[1]) < 6 for e in ends):
                        total += 1
    return total


def _aspect(rects: list[dict]) -> float:
    xs, ys = [r["x"] for r in rects], [r["y"] for r in rects]
    return (max(xs) + RENDERED_W - min(xs)) / (max(ys) + RENDERED_H - min(ys))


def _rects_of(c: dict, r: dict) -> list[dict]:
    return r["new"]["rects"] if c["kind"] == "compare" else [{"id": k, **v} for k, v in r["pos"].items()]


def test_the_layout_crosses_fewer_edges_than_the_d552_layout(laid):
    """T15(D641) — 같은 라우터 · 같은 모양 고르기로 그렸을 때 엣지끼리 건너는 수가 D552 의 배치보다 적다. 말뭉치(추적 · 흐름형 · 패리티형, 좌표를 벗긴 자동 배치)
    전체의 합이 옛 합의 3/4 아래이고, 추적 그래프 묶음의 합은 늘지 않는다. 대표 그래프(긴 파이프라인 · 허브 · 다이아몬드 · 문맥 엣지 둘)는 늘지 않고, 층을 건너뛰는
    엣지가 든 셋(문맥 엣지 둘 · 추적 plan_build_verify)은 줄어든다. 파이프라인 · 허브 · 다이아몬드는 옛 배치에서도 건너지 않던 꼴이라 줄 것이 없다 — 접힌 줄과
    허브 자리는 아래 시험이 잰다. 숫자는 -s 로 본다."""
    rows = []
    for name, (c, r) in laid.items():
        if c["kind"] == "compare":
            rows.append((name, c.get("rep", False), _edge_crossings(r["old"]["paths"]), _edge_crossings(r["new"]["paths"])))
    corpus = [x for x in rows if not x[1]]
    old, new = sum(x[2] for x in corpus), sum(x[3] for x in corpus)
    tracked = [x for x in corpus if x[0].startswith("tests/fixtures/graphs/")]
    print(f"\ncrossings over {len(corpus)} graphs: D552 {old} -> D641 {new}; tracked {sum(x[2] for x in tracked)} -> {sum(x[3] for x in tracked)}")
    for name, rep, a, b in rows:
        if rep or name.endswith(("plan_build_verify.json", "gauntlet_loop.json")):
            print(f"  {name}: {a} -> {b}")
    assert len(corpus) >= 500, len(corpus)
    assert new * 4 < old * 3, (old, new)
    assert sum(x[3] for x in tracked) <= sum(x[2] for x in tracked), [(x[0], x[2], x[3]) for x in tracked if x[3] != x[2]]
    by = {x[0]: x for x in rows}
    for name in ("pipeline-12", "hub-6", "diamond-skip", "research-context", "context-edges"):
        assert by[name][3] <= by[name][2], by[name]
    for name in ("research-context", "context-edges", "tests/fixtures/graphs/plan_build_verify.json"):
        assert by[name][3] < by[name][2], by[name]


def test_a_long_pipeline_folds_into_bands_that_read_left_to_right(laid):
    """T16(D641) — 층이 FOLD_LAYERS(6) 보다 많은 사슬은 줄을 접어 노드 무리의 가로세로 비가 4 아래다(옛 배치는 열두 단계가 4632×64 로 72). 줄은 뒤집지 않는다 —
    같은 줄 안의 정방향 엣지는 늘 왼쪽 → 오른쪽이고, 줄을 넘는 정방향 엣지는 앞 줄 끝에서 바로 다음 줄 처음으로 간다(끊긴 자리마다 연결 하나). 여섯 층 이하는 한 줄이다."""
    for name in ("pipeline-12", "chain-200"):
        c, r = laid[name]
        rects = _rects_of(c, r)
        pos = {x["id"]: (x["x"], x["y"]) for x in rects}
        rows = sorted({y for _x, y in pos.values()})
        assert len(rows) > 1, name
        assert _aspect(rects) < 4, (name, _aspect(rects))
        wraps = 0
        for e in c["graph"]["edges"]:
            if "max_iterations" in e:
                continue
            (x0, y0), (x1, y1) = pos[e["from"]], pos[e["to"]]
            if y0 == y1:
                assert x1 > x0, (name, e)
            else:
                wraps += 1
                assert y1 == rows[rows.index(y0) + 1] and x1 == 40 and x0 == max(x for x, y in pos.values() if y == y0), (name, e)
        assert wraps == len(rows) - 1, (name, wraps)
    c, r = laid["tests/fixtures/graphs/pipeline.json"]
    assert len({x["y"] for x in r["new"]["rects"]}) == 1
    assert _aspect(laid["pipeline-12"][1]["old"]["rects"]) > 20


def test_a_hub_sits_in_the_middle_of_its_spokes(laid):
    """T17(D641) — 감독자 허브는 갈래(담당) 무리의 세로 가운데에 선다 — 갈래는 한 층에 고르게, 허브는 그 앞 층의 가운데 줄."""
    rects = {x["id"]: x for x in laid["hub-6"][1]["new"]["rects"]}
    ws = sorted(rects[f"w{i}"]["y"] for i in range(6))
    assert len({rects[f"w{i}"]["x"] for i in range(6)}) == 1 and rects["hub"]["x"] < rects["w0"]["x"]
    assert rects["hub"]["y"] == (ws[0] + ws[-1]) / 2


def test_auto_layout_cards_never_touch_and_every_node_gets_a_spot(laid):
    """T18(D641) — 자동 배치의 카드끼리 겹치거나 MIN_NODE_GAP 보다 붙지 않고(옛 좌표 규칙에 걸리지 않는다), 모든 노드가 자리를 받으며 x 는 층 걸음(400)의 격자다.
    경계 그래프(빈 그래프 · 하나 · 제자리 루프만 · 루프만 · 끊어진 조각 · 중첩 팀 · 엣지 없는 여럿 · Object 속성 이름 · 200 사슬 · 200/600)도 같다."""
    bad = []
    for name, (c, r) in laid.items():
        if c["kind"] not in ("compare", "plain", "time"):
            continue
        pos = {x["id"]: (x["x"], x["y"]) for x in _rects_of(c, r)}
        ids = [n["id"] for n in c["graph"]["nodes"]]
        if set(pos) != set(ids):
            bad.append(f"{name}: no spot for {sorted(set(ids) - set(pos))[:5]}")
            continue
        if _cramped(list(pos.values())):
            bad.append(f"{name}: two cards touch")
        if any((x - 40) % 400 for x, _y in pos.values()):
            bad.append(f"{name}: x off the layer grid")
    assert not bad, "\n".join(bad[:20])
    assert laid["empty"][1]["pos"] == {}
    assert laid["one"][1]["pos"] == {"a": {"x": 40, "y": 40}}
    # 엣지 없는 노드는 맨 아래 격자 줄에 적힌 순서로(왼쪽 → 오른쪽, 위 → 아래)
    loose = laid["no-edges-7"][1]["pos"]
    order = sorted(range(7), key=lambda i: (loose[f"u{i}"]["y"], loose[f"u{i}"]["x"]))
    assert order == list(range(7)), loose
    # 끊어진 조각 — 사슬 둘은 층 배열에, 엣지 없는 셋은 그 아래 줄에
    isl = laid["islands"][1]["pos"]
    assert min(isl[f"lone{i}"]["y"] for i in (1, 2, 3)) > max(isl[k]["y"] for k in ("a", "b", "c", "x", "y", "z"))


def test_the_layout_is_deterministic_and_ignores_edge_order(laid):
    """T19(D641) — 같은 그래프는 같은 좌표다(깊은 복사한 입력으로 두 번). 엣지의 적힌 순서를 섞어도 루프 판정(loopEdgeIndices)이 같으면 좌표가 같다 — 배치는 엣지
    순서에 기대지 않는다. 노드의 적힌 순서는 같은 점수의 갈래끼리 위 · 아래를 가르는 데만 쓴다(test_canvas_paths_logic 의 fanOrder)."""
    checked = 0
    bad = []
    for name, (c, r) in laid.items():
        if c["kind"] != "order":
            continue
        if r["a"] != r["c"]:
            bad.append(f"{name}: two calls differ")
        if r["loopsA"] == r["loopsB"]:
            checked += 1
            if r["a"] != r["b"]:
                bad.append(f"{name}: shuffled edges moved a card")
    assert checked >= 50, checked
    assert not bad, "\n".join(bad[:20])


def test_a_big_team_lays_out_within_the_iteration_limits(laid):
    """T20(D641) — 노드 200 · 엣지 600 에서 반복 상한(더미 수 · 맞바꿈의 일의 양)이 실제로 걸리고 배치가 끝난다. 시간은 기록하고 CI 러너까지 견디는 느슨한 상한으로
    잰다(2026-11-13 이 PC 의 node 24 에서 중앙값 30ms 남짓). 9노드 22엣지 gauntlet 은 상한에 걸리지 않고 수 ms 안이다. 숫자는 -s 로 본다."""
    _c, big = laid["big-200-600"]
    _c, small = laid["gauntlet-time"]
    print(f"\nlayerLayout 200/600 median {big['ms']:.1f}ms caps {big['stats']['capped']} · gauntlet median {small['ms']:.2f}ms")
    assert {"dummies", "work"} <= set(big["stats"]["capped"]), big["stats"]
    assert big["ms"] < 400, big["ms"]
    assert small["ms"] < 5, small["ms"]
    assert not small["stats"]["capped"], small["stats"]


def test_stored_positions_never_move_until_tidy_up(laid):
    """T21(D641) — 사람이 놓은 자리는 Tidy up 전에는 한 픽셀도 움직이지 않는다. 좌표가 다 있으면 shownPositions 는 그 좌표이고 adoptLayout 은 같은 문서를 돌려준다
    (편집기를 여는 것만으로 '저장 안 된 변경' 이 서지 않는다). 일부만 있으면 그 좌표는 그대로이고 없는 노드만 이웃 곁에 놓인다 — 옛 규칙은 없는 노드의 자동 자리까지
    섞어 겹침을 재어 사람이 놓은 b 까지 자동 배치로 옮겼다. 저장 좌표끼리 겹치는 옛 112px 좌표만 그래프 전체를 자동 배치로 그리고(읽기 캔버스), 편집 캔버스
    (fitLegacy=false)는 그대로 그린다. 바깥에서 고친 팀을 다시 읽으면 앞 판에서 자리를 받은 노드는 그대로이고 새 노드만 놓인다. 입력 문서는 고치지 않는다."""
    for name, (c, r) in laid.items():
        if c["kind"] == "shown":
            assert r["untouched"], name
    c, r = laid["stored-all"]
    assert r["shown"]["pos"] == {n["id"]: n["position"] for n in c["doc"]["graph"]["nodes"]} and r["shown"]["legacy"] is False
    assert r["same"] is True
    _c, r = laid["stored-none"]
    assert r["shown"]["pos"] == r["auto"]
    assert {n["id"]: n["position"] for n in r["adopted"]["graph"]["nodes"]} == r["auto"]
    _c, r = laid["stored-mixed"]
    pos = r["shown"]["pos"]
    assert r["auto"]["a"] == {"x": 40, "y": 40}, "the case needs the auto spot of a to sit on the stored b"
    assert pos["b"] == {"x": 40, "y": 40}, pos
    assert not _cramped([(p["x"], p["y"]) for p in pos.values()]), pos
    assert pos["a"]["x"] < pos["b"]["x"] < pos["c"]["x"] < pos["d"]["x"], pos
    adopted = {n["id"]: n for n in r["adopted"]["graph"]["nodes"]}
    assert adopted["b"] == {"id": "b", "position": {"x": 40, "y": 40}}
    assert all("position" in n for n in adopted.values()) and {k: v["position"] for k, v in adopted.items()} == pos
    _c, r = laid["stored-staggered"]
    pos = r["shown"]["pos"]
    assert {k: pos[k] for k in ("a", "b1", "b2", "b3")} == {"a": {"x": 40, "y": 40}, "b1": {"x": 440, "y": 90}, "b2": {"x": 440, "y": 290}, "b3": {"x": 440, "y": 490}}
    assert pos["m"]["x"] == 440 and not _cramped([(p["x"], p["y"]) for p in pos.values()]), pos
    _c, r = laid["stored-legacy"]
    assert r["shown"]["legacy"] is True and r["shown"]["pos"] == r["auto"]
    c, r = laid["stored-legacy-editor"]
    assert r["shown"]["legacy"] is False and r["shown"]["pos"] == {n["id"]: n["position"] for n in c["doc"]["graph"]["nodes"]}
    _c, r = laid["reload-with-prior"]
    got = {n["id"]: n["position"] for n in r["adopted"]["graph"]["nodes"]}
    assert {k: got[k] for k in "abcd"} == {"a": {"x": 40, "y": 40}, "b": {"x": 440, "y": 140}, "c": {"x": 840, "y": 40}, "d": {"x": 1240, "y": 140}}
    assert got["e"] == {"x": 1640, "y": 140}, got


# ── 교차 검토 1차(D641) — 자라는 그래프 · 쓸 수 없는 좌표 · 긴 사슬의 접기 비용 ──────────────────────────────────────────


def _chain(k: int, prefix: str = "n", loops: bool = False) -> dict:
    ids = [f"{prefix}{i}" for i in range(k)]
    pairs: list = [(ids[i], ids[i + 1]) for i in range(k - 1)]
    if loops:
        pairs += [(ids[i], ids[i - 1], 1) for i in range(2, k, 4)]
    return _graph(ids, pairs)


def _fan(k: int) -> dict:
    ws = [f"w{i}" for i in range(k)]
    return _graph(["lead", *ws, "merge"], [("lead", w) for w in ws] + [(w, "merge") for w in ws])


def _grow_cases() -> list[dict]:
    """한 걸음씩 바뀌는 팀 — 접힘 문턱(층 6)을 넘나든다. 교차 검토 1차의 재현(사슬 n0 → … → n6 에 n6 → n7 을 더함)이 첫 사례 안에 있다."""
    chain = [_chain(k) for k in range(1, 15)]
    return [
        {"name": "grow-chain", "kind": "grow", "steps": chain + chain[::-1][1:]},
        {"name": "grow-chain-loops", "kind": "grow", "steps": [_chain(k, "p", loops=True) for k in range(3, 16)]},
        {"name": "grow-fan", "kind": "grow", "steps": [_fan(k) for k in range(1, 9)]},
        # 사이 노드 하나를 지우고 앞뒤를 바로 잇는다 — 층이 줄어 접힘이 바뀐다
        {"name": "drop-middle", "kind": "grow", "steps": [_chain(8), _graph([f"n{i}" for i in range(8) if i != 3],
                                                                           [(f"n{i}", f"n{i + 1}") for i in range(7) if i not in (2, 3)] + [("n2", "n4")])]},
    ]


def _overlaps(boxes: list[tuple]) -> list[tuple]:
    """상자(id, x, y, w, h)끼리 MIN_NODE_GAP 보다 붙거나 겹친 쌍."""
    out = []
    for i, (a, ax, ay, aw, ah) in enumerate(boxes):
        for b, bx, by, bw, bh in boxes[i + 1:]:
            if max(bx - (ax + aw), ax - (bx + bw), by - (ay + ah), ay - (by + bh)) < MIN_NODE_GAP:
                out.append((a, b))
    return out


def _cards(pos: dict) -> list[tuple]:
    return [(k, v["x"], v["y"], RENDERED_W, RENDERED_H) for k, v in pos.items()]


def test_a_refreshed_canvas_never_stacks_cards(laid):
    """T22(D641, 교차 검토 1차 P1) — 팀이 바뀌어 다시 그릴 때 어느 두 카드도 겹치지 않는다.
    · 읽기 캔버스(ExecutionView 의 병합 — keepShownPositions): 계산한 자리가 바뀐 노드는 새 자리를 받는다. 옛 규칙은 지금 그린 자리를 그대로 두고 새 노드에만
      새 자리를 주어, 접힘이 바뀌면(사슬 n0 → … → n6 에 n7 을 더하면 둘째 줄이 생긴다) 남아 있던 n6 과 새 n7 이 같은 자리에 섰다. 끌어 놓은 자리가 없는 읽기
      캔버스는 늘 새 배치 그대로다.
    · 편집기의 바깥 변경 다시 읽기(adoptLayout + prior): 앞 판의 노드는 그 자리 그대로이고 새 노드만 빈 자리에 놓인다.
    · 조직도(orgChartLayout)."""
    bad = []
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "grow":
            continue
        before: dict = {}
        for k, step in enumerate(r["steps"]):
            checked += 1
            tag = f"{name} step {k} ({len(step['computed'])} nodes)"
            if step["shown"] != step["computed"]:
                bad.append(f"{tag}: the read-only canvas kept stale spots")
            for kind in ("shown", "adopted"):
                hit = _overlaps(_cards(step[kind]))
                if hit:
                    bad.append(f"{tag}: {kind} cards touch {hit[:3]}")
            moved = [n for n, p in before.items() if n in step["adopted"] and step["adopted"][n] != p]
            if moved:
                bad.append(f"{tag}: reloading moved known nodes {moved[:3]}")
            before = step["adopted"]
            hit = _overlaps([(b["id"], b["x"], b["y"], b["w"], b["h"]) for b in step["org"]])
            if hit:
                bad.append(f"{tag}: org chart boxes touch {hit[:3]}")
    assert checked >= 40, checked
    assert not bad, "\n".join(bad[:20])


def _nonfinite_shown_cases() -> list[dict]:
    huge = _doc([_at("a", 10 ** 20, 10 ** 20), {"id": "b"}], [("a", "b")])
    odd = _doc([{"id": "a", "position": {"x": "NaN", "y": "NaN"}}, {"id": "c", "position": {"x": "Infinity", "y": 40}}, _at("d", 40, 40),
                {"id": "b"}, {"id": "e"}], [("a", "b"), ("c", "b"), ("d", "e")])
    # 닻은 쓸 수 있지만 한 층 오른쪽이 한계(COORD_LIMIT 1e6)를 넘는다 — 한계 안에서 빈 자리를 찾는다
    edge = _doc([_at("a", 999_900, 40), {"id": "b"}], [("a", "b")])
    mixed = _doc([_at("a", 2_000_000, 40), _at("d", 40, 40), {"id": "b"}], [("a", "b"), ("d", "b")])
    return [{"name": "stored-huge", "kind": "shown", "graph": huge["graph"], "doc": huge},
            {"name": "stored-nonfinite", "kind": "shown", "graph": odd["graph"], "doc": odd},
            {"name": "stored-at-the-limit", "kind": "shown", "graph": edge["graph"], "doc": edge},
            # 앞 노드 둘 가운데 하나(a)만 쓸 수 없는 크기다 — 쓸 수 있는 앞 노드 d 의 오른쪽 한 층에 선다
            {"name": "stored-mixed-anchors", "kind": "shown", "graph": mixed["graph"], "doc": mixed}]


def test_missing_nodes_never_anchor_on_unusable_coordinates(laid):
    """T23(D641, 교차 검토 1차 P2) — 좌표 없는 노드는 쓸 수 없는 저장 좌표(유한하지 않거나 절댓값이 COORD_LIMIT 를 넘는 것)를 닻으로 쓰지 않는다. 옛 판은
    a 가 (1e20, 1e20) 이면 400 · 100 을 더해도 수가 나아가지 않아 b 가 a 와 같은 자리를 받았고, NaN · Infinity 닻은 좌표 없던 노드로 번졌다. 사람이 놓은
    a · c 의 좌표는 고쳐 쓰지 않는다(입력 문서 그대로)."""
    import math as _m
    for name in ("stored-huge", "stored-nonfinite", "stored-at-the-limit"):
        c, r = laid[name]
        assert r["untouched"], name
        pos = r["shown"]["pos"]
        new = [k for k in ("b", "e") if k in pos]
        for k in new:
            p = pos[k]
            assert p is not None and p["x"] is not None and p["y"] is not None, (name, k, p)
            assert _m.isfinite(p["x"]) and _m.isfinite(p["y"]) and abs(p["x"]) <= 1_000_000 and abs(p["y"]) <= 1_000_000, (name, k, p)
        usable = {k: v for k, v in pos.items() if v and all(isinstance(v[a], (int, float)) and _m.isfinite(v[a]) and abs(v[a]) <= 1_000_000 for a in ("x", "y"))}
        assert not _overlaps(_cards(usable)), (name, usable)
        adopted = {n["id"]: n.get("position") for n in r["adopted"]["graph"]["nodes"]}
        assert adopted["b"] == pos["b"], (name, adopted)
    c, r = laid["stored-huge"]
    assert {n["id"]: n.get("position") for n in r["adopted"]["graph"]["nodes"]}["a"] == {"x": 10 ** 20, "y": 10 ** 20}
    _c, r = laid["stored-mixed-anchors"]
    assert r["shown"]["pos"]["b"] == {"x": 440, "y": 40}, r["shown"]["pos"]


# ── 교차 검토 2차(D641) — 바깥 변경 합치기의 새 카드 · 좌표 한계의 새 카드 ─────────────────────────────────────────────


def _finite_cards(pos: dict) -> list[tuple]:
    """그릴 수 있는 카드(유한한 좌표) 전부 — 한계(1e6) 밖이어도 겹침은 잰다. NaN · Infinity 는 JSON 에서 null 로 온다."""
    return [(k, v["x"], v["y"], RENDERED_W, RENDERED_H) for k, v in pos.items()
            if v and all(isinstance(v[a], (int, float)) and math.isfinite(v[a]) for a in ("x", "y"))]


def _in_limit(p: dict | None) -> bool:
    return bool(p) and all(isinstance(p[a], (int, float)) and math.isfinite(p[a]) and abs(p[a]) <= 1_000_000 for a in ("x", "y"))


def _new_card_hits(pos: dict, new: list[str]) -> list[tuple]:
    """새로 놓인 카드가 다른 어느 카드(사람이 놓은 것 · 다른 새 카드)와 붙거나 겹친 쌍 — 사람이 놓은 카드끼리의 겹침은 세지 않는다."""
    return [pair for pair in _overlaps(_finite_cards(pos)) if pair[0] in new or pair[1] in new]


def _reconcile_cases() -> list[dict]:
    """편집기의 바깥 변경 다시 읽기 — open 을 열고(좌표 없는 노드는 그려질 자리를 받는다) 저장하지 않고 끌거나(drag) 노드를 더한 뒤(add), 바깥에서 고친 remote 를
    Merge(기본) 또는 Reload(merge False)."""
    a, b, c, d = ({"id": i} for i in "abcd")
    cases = [
        # 교차 검토 2차 P1 의 재현 그대로 — a 를 (40, 40) 에서 (440, 40) 으로 끌어 두고 바깥에서 b(a → b)를 더한다. 옛 판은 b 를 합치기 전의 a 옆 (440, 40) 에 놓아
        # 끌어 둔 a 와 같은 자리였다
        {"name": "merge-drag-onto-new", "open": _doc([a], []), "drag": {"a": {"x": 440, "y": 40}}, "remote": _doc([a, b], [("a", "b")])},
        # 끌어 둔 b 가 새 노드 c(a → c)가 합치기 전의 판에서 받던 자리(b 아래 한 줄)에 섰다
        {"name": "merge-drag-into-the-step", "open": _doc([a, b], [("a", "b")]), "drag": {"b": {"x": 440, "y": 140}},
         "remote": _doc([a, b, c], [("a", "b"), ("a", "c")])},
        # 내가 더한(저장하지 않은) 노드 x 가 바깥의 새 노드 c(b → c)가 합치기 전의 판에서 받던 자리에 있다
        {"name": "merge-my-new-node", "open": _doc([a, b], [("a", "b")]), "add": [{"id": "x", "position": {"x": 840, "y": 40}}],
         "remote": _doc([a, b, c], [("a", "b"), ("b", "c")])},
        # 끌어 둔 a 뒤로 새 노드가 사슬로 셋, 이웃 없는 노드 하나
        {"name": "merge-new-chain", "open": _doc([a], []), "drag": {"a": {"x": 440, "y": 40}},
         "remote": _doc([a, b, c, d, {"id": "lone"}], [("a", "b"), ("b", "c"), ("c", "d")])},
        # 바깥 판이 새 노드 b 에 저장 좌표를 주었는데 그 자리가 끌어 둔 a 의 자리다 — 그쪽 사람이 놓은 자리라 그대로 둔다(교차 검토 3차 P2: 2차 반영은 b 를 비키게
        # 해 협업자가 일부러 놓은 자리를 Merge 가 알림 없이 바꿨다)
        {"name": "merge-remote-stored-onto-drag", "open": _doc([a], []), "drag": {"a": {"x": 440, "y": 40}},
         "remote": _doc([a, _at("b", 440, 40)], [("a", "b")])},
        # 교차 검토 3차 P2 의 재현 그대로 — 바탕 a=(40, 40)(저장 좌표), 내 판은 a 를 (440, 40) 으로 끌고, 바깥은 a 그대로에 일부러 놓은 b=(440, 40) 과 a → b
        {"name": "merge-keeps-their-saved-spot", "open": _doc([_at("a", 40, 40)], []), "drag": {"a": {"x": 440, "y": 40}},
         "remote": _doc([_at("a", 40, 40), _at("b", 440, 40)], [("a", "b")])},
        # 바깥 판의 저장 좌표가 비어 있으면 그대로다
        {"name": "merge-remote-stored-clear", "open": _doc([a], []), "drag": {"a": {"x": 440, "y": 40}},
         "remote": _doc([a, _at("b", 1240, 40)], [("a", "b")])},
        # 바깥에서 좌표 없는 c 와 저장 좌표의 d 가 함께 온다 — d 는 끌어 둔 a 위라도 그대로, 좌표 없는 c 는 a · d 어느 쪽과도 붙지 않는다
        {"name": "merge-mixed-incoming", "open": _doc([a], []), "drag": {"a": {"x": 440, "y": 40}},
         "remote": _doc([a, c, _at("d", 440, 40)], [("a", "c"), ("a", "d")])},
        # Reload 는 저장 안 한 끌기를 버리고 서버 판 그대로다 — 아는 노드는 불러온 판의 자리, 새 노드는 그 판에서 빈 자리
        {"name": "reload-drops-my-drag", "merge": False, "open": _doc([a], []), "drag": {"a": {"x": 440, "y": 40}}, "remote": _doc([a, b], [("a", "b")])},
    ]
    return [{**case, "kind": "reconcile"} for case in cases]



def test_merging_an_outside_change_never_stacks_a_new_card_on_mine(laid):
    """T26(D641, 교차 검토 2차 P1 · 3차 P2) — 바깥 변경을 합치면(StructureEditor.reconcileExternal → reloadExternal) 좌표 없이 온 새 노드는 합친 판의 어느 카드와도
    겹치지 않는다. 옛 판은 새 노드의 자리를 합치기 **전의** 판(불러온 판의 자리)으로 정해, 저장하지 않고 끌어 둔 카드 · 내가 더한 카드가 그 자리에 있으면 합친 판에서
    둘이 겹쳤다(합치기 충돌도 없이). 끌어 둔 자리 · 내가 더한 노드는 그대로이고, 아는 노드는 불러온 판의 자리 그대로다.
    바깥 판이 **저장한 좌표**는 그쪽 사람이 놓은 자리라 내 카드 위여도 그대로다 — 사람이 놓은 카드끼리의 겹침만 남을 수 있다. 2차 반영은 그 노드를 비키게 해, 협업자가
    일부러 놓은 자리를 Merge 가 알림 없이 바꾸고 다음 Save 가 그 자리를 저장했다(3차 P2). 캔버스(buildLayout, 편집 캔버스라 fitLegacy 끔)는 넘긴 판의 자리를
    그대로 그린다. Reload 는 서버 판 그대로라 새 불러온 판과 같다(저장 안 된 변경이 서지 않는다)."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "reconcile":
            continue
        checked += 1
        assert r["conflicts"] == [], (name, r["conflicts"])
        opened, loaded, nxt = r["opened"], r["loaded"], r["next"]
        merge = c.get("merge", True)
        mine = {**c.get("drag", {}), **{n["id"]: n["position"] for n in c.get("add", [])}} if merge else {}
        theirs = {n["id"]: n["position"] for n in c["remote"]["graph"]["nodes"] if "position" in n and n["id"] not in opened}
        want_ids = {n["id"] for n in c["remote"]["graph"]["nodes"]} | set(mine)
        assert set(nxt) == want_ids, (name, nxt)
        for k, p in mine.items():
            assert nxt[k] == p, (name, k, nxt[k], p)
        for k, p in theirs.items():
            assert nxt[k] == p and loaded[k] == p, (name, "a spot saved outside was rewritten", k, nxt[k], loaded[k], p)
        for k in opened:
            assert loaded.get(k, opened[k]) == opened[k], (name, "the loaded copy moved a known node", k)
            if k not in mine and k in nxt:
                assert nxt[k] == opened[k], (name, "a known node moved", k)
        # 코드가 자리를 정한 카드(좌표 없이 온 노드)는 어느 카드와도 붙지 않는다. 사람이 놓은 카드끼리(내 끌기 · 바깥의 저장 좌표)만 겹칠 수 있다
        placed = [k for k in nxt if k not in opened and k not in mine and k not in theirs]
        assert not _new_card_hits(nxt, placed), (name, nxt)
        assert not _new_card_hits(loaded, [k for k in loaded if k not in opened and k not in theirs]), (name, loaded)
        human = set(mine) | set(theirs) | set(opened)
        assert all(a in human and b in human for a, b in _overlaps(_cards(nxt))), (name, nxt)
        assert r["drawn"] == nxt, (name, r["drawn"], nxt)
        if not merge:
            assert nxt == loaded, name
    assert checked == 9, checked
    # 2차 리뷰의 재현: b 는 끌어 둔 a 의 오른쪽 한 층에 선다(옛 판은 a 와 같은 (440, 40))
    assert laid["merge-drag-onto-new"][1]["next"]["b"] == {"x": 840, "y": 40}
    assert laid["merge-drag-into-the-step"][1]["next"]["c"] == {"x": 440, "y": 40}
    assert laid["merge-my-new-node"][1]["next"]["c"] == {"x": 840, "y": 140}
    # 3차 리뷰의 재현: 협업자가 저장한 b=(440, 40) 은 내 끌기 a=(440, 40) 위여도 그대로다(2차 반영은 (440, 140) 으로 옮겼다)
    for name in ("merge-remote-stored-onto-drag", "merge-keeps-their-saved-spot"):
        assert laid[name][1]["next"] == {"a": {"x": 440, "y": 40}, "b": {"x": 440, "y": 40}}, (name, laid[name][1]["next"])
    assert laid["merge-remote-stored-clear"][1]["next"]["b"] == {"x": 1240, "y": 40}
    mixed = laid["merge-mixed-incoming"][1]["next"]
    assert mixed["d"] == {"x": 440, "y": 40} and mixed["c"]["x"] == 840, mixed


def _limit_cases() -> list[dict]:
    """좌표 한계(1e6) 언저리의 좌표 없는 노드 — 이름 있는 재현."""
    lim = 1_000_000
    return [
        # 교차 검토 2차 P2 의 재현 그대로 — a 가 한계 끝 (1e6, 1e6) 이고 그 뒤로 좌표 없는 b → c. 옛 판은 둘 다 (1e6, 1000224)
        {"name": "limit-chain", "graph": {"nodes": [_at("a", lim, lim), {"id": "b"}, {"id": "c"}], "edges": _flow_edges([("a", "b"), ("b", "c")])}},
        # 같은 꼴로 다섯이 잇따른다
        {"name": "limit-chain-long", "graph": _with(_chain(6), {"n0": (lim, lim)})},
        # 한계 바로 밖(유한)의 카드 z 가 b 의 바라는 자리 아래를 막는다 — 겹침 검사는 한계 밖 카드도 잰다. 옛 판은 b 가 z 와 겹쳤다
        {"name": "limit-neighbour-outside",
         "graph": {"nodes": [_at("a", 40, 999_950), _at("z", 440, 1_000_020), {"id": "b"}], "edges": _flow_edges([("a", "b")])}},
        # 위아래 · 왼오른 한계 끝에 카드가 다 있다 — 무리 아래 · 위로 물러날 자리가 없다
        {"name": "limit-every-side",
         "graph": {"nodes": [_at("t", 0, -lim), _at("u", 0, lim), _at("l", -lim, 0), _at("r", lim, 0), _at("a", lim, lim), {"id": "b"}, {"id": "c"}, {"id": "lone"}],
                   "edges": _flow_edges([("a", "b"), ("b", "c")])}},
        # 닻 a 가 오른쪽 한계 끝 (1e6, 500) — 오른쪽 한 층이 한계 밖이라 열 검색이다. 한계 열에서 a 의 위아래 한 줄이 둘 다 비고 거리가 같으면 아래를 고른다
        # (4회차 검토가 짚은 시험 틈: 막는 카드 바로 아래 후보 q.y + ROW_STEP 를 빼는 변이가 살아남았다)
        {"name": "limit-right-edge", "graph": {"nodes": [_at("a", lim, 500), {"id": "b"}], "edges": _flow_edges([("a", "b")])}},
        # 같은 열의 두 닻(높이가 다르다) 뒤에 새 노드가 둘씩 — 저마다 제 닻의 오른쪽 한 층 · 그 아래 한 줄에 선다(바라는 자리마다의 걸음 표가 섞이지 않는다)
        {"name": "place-two-anchors-one-column",
         "graph": {"nodes": [_at("a", 40, 40), _at("b", 40, 440), {"id": "a1"}, {"id": "b1"}, {"id": "a2"}, {"id": "b2"}],
                   "edges": _flow_edges([("a", "a1"), ("b", "b1"), ("a", "a2"), ("b", "b2")])}},
    ]


def _with(graph: dict, spots: dict) -> dict:
    return {"nodes": [({**n, "position": {"x": spots[n["id"]][0], "y": spots[n["id"]][1]}} if n["id"] in spots else n) for n in graph["nodes"]],
            "edges": graph["edges"]}


def _crowded_place_cases(count: int = 240, seed: int = 553) -> list[dict]:
    """좌표 없는 노드를 사람이 놓은 카드 무리 곁에 놓는 무작위 사례 — 무리는 한계의 모서리 · 변(안팎으로 걸친다)이나 보통 캔버스에 몰려 있고, 사람이 놓은 카드끼리는
    겹쳐 있기도 하며 NaN · Infinity · 1e20 도 섞인다. 좌표 없는 노드는 사람이 놓은 카드나 앞서 놓일 노드에서 이어진다(사슬 · 갈래)."""
    rng = random.Random(seed)
    lim = 1_000_000
    hubs = [(lim, lim), (-lim, -lim), (lim, -lim), (-lim, lim), (lim, 0), (0, lim), (-lim, 0), (0, -lim), (400, 200)]
    out = [{**c, "kind": "place"} for c in _limit_cases()]
    for i in range(count):
        hx, hy = rng.choice(hubs)
        stored = []
        for k in range(rng.randint(1, 7)):
            roll = rng.random()
            if roll < 0.08:
                p = rng.choice([("NaN", "NaN"), ("Infinity", 40), (10 ** 20, -(10 ** 20))])
            else:
                p = (hx + rng.randrange(-640, 400, 20), hy + rng.randrange(-400, 300, 20))
            stored.append(_at(f"s{k}", *p) if not isinstance(p[0], str) else {"id": f"s{k}", "position": {"x": p[0], "y": p[1]}})
        missing = [{"id": f"m{k}"} for k in range(rng.randint(1, 6))]
        pairs = []
        for k, m in enumerate(missing):
            pool = [n["id"] for n in stored] + [x["id"] for x in missing[:k]]
            for src in rng.sample(pool, min(len(pool), rng.randint(0, 2))):
                pairs.append((src, m["id"]))
        out.append({"name": f"crowded-{i}", "kind": "place", "graph": {"nodes": stored + missing, "edges": _flow_edges(pairs)}})
    return out


def test_new_cards_never_stack_even_at_the_coordinate_limit(laid):
    """T27(D641, 교차 검토 2차 P2) — 좌표 없는 노드를 놓는 곳(placeMissing → freeSpot)은 하나이고, 새 카드는 늘 한계(1e6) 안에 서며 어떤 카드(사람이 놓은 것 ·
    앞서 놓인 새 카드 · 한계 밖의 유한한 카드)와도 붙거나 겹치지 않는다. 사람이 놓은 좌표는 그대로다(겹쳐 놓았어도). 옛 판은 한계에 막히면 무리 아래로 물러난
    자리를 한계 검사 없이 받아들이고, 다음 노드의 겹침 검사가 한계 밖 카드를 빼고 재어 a 뒤의 b · c 가 같은 자리를 받았다."""
    bad = []
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "place":
            continue
        checked += 1
        pos = r["pos"]
        given = {n["id"]: n.get("position") for n in c["graph"]["nodes"]}
        new = [k for k, p in given.items() if p is None]
        for k in new:
            if not _in_limit(pos.get(k)):
                bad.append(f"{name}: {k} at {pos.get(k)} is outside the limit")
        for k, p in given.items():
            if p is not None and all(isinstance(p[a], (int, float)) for a in ("x", "y")) and pos.get(k) != p:
                bad.append(f"{name}: a placed card {k} moved {p} -> {pos.get(k)}")
        hit = _new_card_hits(pos, new)
        if hit:
            bad.append(f"{name}: new cards touch {hit[:3]} ({ {k: pos[k] for pair in hit[:3] for k in pair} })")
    assert checked >= 200, checked
    assert not bad, "\n".join(bad[:20])
    # 리뷰의 재현: b · c 는 서로 다르고 a 와도 겹치지 않는 한계 안의 자리
    pos = laid["limit-chain"][1]["pos"]
    assert pos["b"] != pos["c"] and _in_limit(pos["b"]) and _in_limit(pos["c"]), pos
    assert laid["limit-right-edge"][1]["pos"]["b"] == {"x": 1_000_000, "y": 600}, laid["limit-right-edge"][1]["pos"]
    pos = laid["place-two-anchors-one-column"][1]["pos"]
    assert {k: pos[k] for k in ("a1", "a2", "b1", "b2")} == {"a1": {"x": 440, "y": 40}, "a2": {"x": 440, "y": 140}, "b1": {"x": 440, "y": 440},
                                                             "b2": {"x": 440, "y": 540}}, pos


def _keepdrag_cases() -> list[dict]:
    """읽기 캔버스(ExecutionView)의 새로 읽기 — 걸음마다 그린 뒤 drags 의 카드를 끌어 놓고 다음 걸음에서 그래프가 자란다. `{"onto": id}` 는 다음 걸음이 그 노드에
    계산할 자리다(끌어 둔 카드가 새 계산 자리 위에 선다)."""
    def chain(k: int) -> dict:
        return {"nodes": [{"id": f"n{i}"} for i in range(k)], "edges": _flow_edges([(f"n{i}", f"n{i + 1}") for i in range(k - 1)])}
    return [
        # n0 을 n2 가 생길 자리로 끌어 두고 n1 → n2 가 더해진다
        {"name": "keepdrag-next", "steps": [chain(2), chain(3)], "drags": [{"n0": {"onto": "n2"}}]},
        # 접힘이 생기는 걸음(n0 … n6 → n7) — 둘째 줄의 새 카드 자리로 끌어 둔다
        {"name": "keepdrag-fold", "steps": [chain(7), chain(8)], "drags": [{"n1": {"onto": "n7"}}]},
        # 두 번 끌고 두 번 자란다
        {"name": "keepdrag-twice", "steps": [chain(2), chain(3), chain(5)], "drags": [{"n0": {"onto": "n2"}}, {"n1": {"onto": "n4"}}]},
    ]


def test_a_refreshed_read_only_canvas_never_puts_a_new_card_under_a_dragged_one(laid):
    """T28(D641, 교차 검토 2차) — 읽기 캔버스에서 카드를 끌어 둔 채로 그래프가 자라면(keepShownPositions 의 첫 갈래), 새로 계산한 자리가 끌어 둔 카드 위에 서도
    새 카드만 비킨다(clearNewCards). 끌어 둔 카드는 그 자리 그대로이고, 끌지 않은 카드끼리 · 끌어 둔 카드와 새 카드가 붙거나 겹치는 일이 없다."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "keepdrag":
            continue
        checked += 1
        for i, step in enumerate(r["steps"]):
            shown, moved = step["shown"], step["moved"]
            for k, p in moved.items():
                if k in shown:
                    assert shown[k] == p, (name, i, k, shown[k], p)
            hits = [pair for pair in _overlaps(_cards(shown)) if not (pair[0] in moved and pair[1] in moved)]
            assert not hits, (name, i, hits, shown)
    assert checked == 3, checked


def _editdrag_cases() -> list[dict]:
    """편집기 캔버스에서 끌고 지우고 같은 id 로 다시 더한다 — 걸음마다 판(편집기의 판은 모든 노드에 자리가 있다)과 그 뒤에 끌 카드(drags, 판에도 그 자리가
    적혀 다음 걸음으로 온다). 노드를 더하는 길(spotForNew · 붙여넣기의 PASTE_OFFSET)이 정한 자리는 판에 그대로 적었다."""
    def g(spots: dict, pairs: list = ()) -> dict:
        return _doc([_at(k, *v) for k, v in spots.items()], list(pairs))["graph"]
    return [
        # 4회차 검토의 재현 그대로 — claude 를 (840, 240) 으로 끌고 지운 뒤 codex 를 그 자리로 끈다. Add 로 Claude 를 다시 더하면 freeId 가 같은 id 를 주고 spotForNew 는
        # (1240, 240) 이다. 옛 캔버스는 지운 claude 의 끌기 기억으로 새 claude 를 (840, 240) — codex 위 — 에 그렸다
        {"name": "editdrag-reused-id", "steps": [g({"claude": (40, 40), "codex": (440, 40)}), g({"claude": (840, 240), "codex": (440, 40)}),
                                                 g({"codex": (440, 40)}), g({"codex": (840, 240)}), g({"codex": (840, 240), "claude": (1240, 240)})],
         "drags": [{"claude": {"x": 840, "y": 240}}, {}, {"codex": {"x": 840, "y": 240}}, {}, {}], "readded": {"claude": (1240, 240)}},
        # 붙인 사본을 끌고 지운 뒤 원본을 그 자리로 끌고 다시 붙인다 — 같은 a_copy id 가 원본 + (40, 80) 에 선다
        {"name": "editdrag-repasted", "steps": [g({"a": (40, 40)}), g({"a": (40, 40), "a_copy": (80, 120)}), g({"a": (40, 40), "a_copy": (840, 40)}),
                                                g({"a": (40, 40)}), g({"a": (840, 40)}), g({"a": (840, 40), "a_copy": (880, 120)})],
         "drags": [{}, {"a_copy": {"x": 840, "y": 40}}, {}, {"a": {"x": 840, "y": 40}}, {}, {}], "readded": {"a_copy": (880, 120)}},
    ]


def test_a_node_added_back_under_a_deleted_nodes_id_is_drawn_where_the_team_puts_it(laid):
    """T34(D641, 교차 검토 4차 P2) — 편집기 캔버스의 끌기 기억(ExecutionView 의 posRef)은 노드가 판에서 사라지면 함께 사라진다(lib/graph.js liveMoves). 옛 캔버스는
    지운 노드의 기억을 남겨, 같은 id 로 다시 더한 노드(freeId · 붙여넣기의 `<id>_copy` 가 같은 id 를 준다)를 낡은 자리에 그렸고 그 카드는 끌어 둔 카드로 처리돼 관문도
    건너뛰었다 — 그 자리에 다른 카드가 있으면 겹쳤다. 걸음마다 캔버스는 판의 자리 그대로다(편집기는 끌기를 바로 판에 적는다)."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "editdrag":
            continue
        checked += 1
        for i, step in enumerate(r["steps"]):
            assert step["shown"] == step["doc"], (name, i, step["shown"], step["doc"])
            assert not _overlaps(_cards(step["shown"])), (name, i, step["shown"])
        last = r["steps"][-1]["shown"]
        for k, (x, y) in c["readded"].items():
            assert last[k] == {"x": x, "y": y}, (name, k, last[k])
    assert checked == 2, checked


def _xy_change(i: str, x: int, y: int, dragging: bool) -> dict:
    """xyflow 의 position 변경 하나."""
    return {"id": i, "type": "position", "position": {"x": x, "y": y}, "dragging": dragging}


def _settle_cases() -> list[dict]:
    """끌기를 놓거나 화살표 키로 밀 때 xyflow(12.11)가 onNodesChange 로 내는 변경 — 끌기는 자리가 바뀔 때마다 끄는 카드 전부를 dragging: true 로, 놓을 때 dragging:
    false 로 알린다(XYDrag). 화살표 키는 누를 때마다 고른 카드를 dragging: false 로 알린다(moveSelectedNodes — 캔버스는 그 키 사건을 처리하는 동안 byKey). gestures 는
    onNodesChange 호출 차례, moves 는 판에 적힐 이동의 차례 그대로, want 는 판의 마지막 자리, grabbed 는 옛 캔버스가 onNodeDragStop 으로 받던 잡은 카드다."""
    pos = _xy_change
    noise = [{"id": "a", "type": "dimensions", "dimensions": {"width": 320, "height": 120}}, {"id": "a", "type": "select", "selected": True},
             {"id": "b", "type": "position", "dragging": False}]
    two = _doc([_at("a", 40, 40), _at("b", 440, 40)], [])["graph"]
    return [
        # 독립 검토 5차 P2 의 재현 — a · b 를 함께 고르고 a 를 잡아 200 아래로 끈 뒤 a 의 `+`. 옛 판은 b 를 캔버스에서만 옮겨 새 카드를 b 위 (440, 240) 에 세웠다
        {"name": "settle-multidrag", "graph": two, "grabbed": "a", "adds": ["a"],
         "gestures": [{"changes": noise + [pos("a", 40, 140, True), pos("b", 440, 140, True)]}, {"changes": [pos("a", 40, 240, True), pos("b", 440, 240, True)]},
                      {"changes": [pos("a", 40, 240, False), pos("b", 440, 240, False)] + noise}],
         "moves": [("a", 40, 240), ("b", 440, 240)], "want": {"a": (40, 240), "b": (440, 240)}},
        # 화살표 키 — b 하나를 Shift + ↑ 세 번(한 번에 격자 넷, 80)으로 a 의 오른쪽 한 층에 올린다. 옛 판은 아무것도 적지 않아 새 카드가 b 위에 섰다
        {"name": "settle-arrow", "graph": _doc([_at("a", 40, 40), _at("b", 440, 280)], [])["graph"], "grabbed": None, "adds": ["a"],
         "gestures": [{"changes": [pos("b", 440, y, False)], "byKey": True} for y in (200, 120, 40)],
         "moves": [("b", 440, 200), ("b", 440, 120), ("b", 440, 40)], "want": {"b": (440, 40)}},
        # Object 의 이름인 id — 끌던 카드 표시 · 끌기 기억(posRef) · 판 쓰기가 prototype 을 건드리지 않는다
        {"name": "settle-proto-ids", "graph": _doc([_at("__proto__", 40, 40), _at("constructor", 440, 40)], [])["graph"], "grabbed": "__proto__",
         "adds": ["__proto__"],
         "gestures": [{"changes": [pos("__proto__", 40, 240, True), pos("constructor", 440, 240, True)]},
                      {"changes": [pos("__proto__", 40, 240, False), pos("constructor", 440, 240, False)]}],
         "moves": [("__proto__", 40, 240), ("constructor", 440, 240)], "want": {"__proto__": (40, 240), "constructor": (440, 240)}},
    ]


def test_every_card_a_drag_or_an_arrow_key_moves_is_written_to_the_team(laid):
    """T35(D641, 독립 검토 5차 P2) — 캔버스가 옮긴 카드는 모두 판(StructureEditor 의 working)에 적힌다(lib/graph.js splitNodeChanges). 옛 캔버스는 onNodeDragStop 이
    넘기는 잡은 카드 하나만 적어, 여럿을 고른 채 끈 나머지 카드와 화살표 키로 민 카드는 캔버스에서만 옮겨졌다 — 관문(spotForNew)이 판의 옛 자리를 보고 새 카드를
    그 카드 위에 세웠고 Save 는 그 이동을 버렸다(dev 에도 있던 결함). 판에 적히는 이동은 굳은 변경뿐이고(끄는 도중 · 치수 · 선택 · 자리 없는 변경은 아니다) 걸음마다
    캔버스는 판의 자리 그대로며 어떤 카드도 겹치지 않는다. 같은 사례를 옛 길로 돌리면 판과 화면이 갈라지고 새 카드가 옮긴 카드 위에 선다 — 사례가 결함을 실제로
    밟는다는 확인이다."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "settle":
            continue
        checked += 1
        assert r["moves"] == [[k, {"x": x, "y": y}] for k, x, y in c["moves"]], (name, r["moves"])
        for i, step in enumerate(r["now"]):
            assert step["shown"] == step["doc"], (name, i, step["shown"], step["doc"])
            assert not _overlaps(_cards(step["shown"])), (name, i, step["shown"])
        for k, (x, y) in c["want"].items():
            assert r["now"][-1]["doc"][k] == {"x": x, "y": y}, (name, k)
        old = r["old"]
        assert old[0]["shown"] != old[0]["doc"], (name, old[0])
        assert _overlaps(_cards(old[-1]["shown"])), (name, old[-1]["shown"])
    assert checked == 3, checked


def _split_cases() -> list[dict]:
    """캔버스가 받은 노드 변경 가르기(splitNodeChanges) — calls 는 onNodesChange 호출 차례(끌던 카드 표시는 호출 사이에 이어진다), want 는 호출마다
    (판에 적을 이동, 캔버스에 적용할 변경 수). xyflow 12.11 의 XYDrag 는 끌던 카드 목록(dragItems)을 제스처마다 비우지 않고, 끌기가 시작되기 전에 중단되면(두 손가락
    터치 · 누르고 있던 카드를 지움) 지난 끌기의 자리를 dragging: false 로 다시 낸다 — 그 앞에는 이번 제스처의 dragging: true 가 없다."""
    pos = _xy_change
    drag_ab = [{"changes": [pos("a", 40, 140, True), pos("b", 440, 140, True)]}, {"changes": [pos("a", 40, 240, True), pos("b", 440, 240, True)]},
               {"changes": [pos("a", 40, 240, False), pos("b", 440, 240, False)]}]
    drag_ab_want = [([], 2), ([], 2), ([("a", 40, 240), ("b", 440, 240)], 2)]
    stale_ab = {"changes": [pos("a", 40, 240, False), pos("b", 440, 240, False)]}
    return [
        # 독립 검토 6차 P2 의 재현 — a · b 를 함께 끈 뒤(되돌리기 · Reload · 따로 끌기로 판이 바뀐다) 그 카드에서 시작한 제스처가 끌기 전에 중단된다. 지난 자리는
        # 판에도 캔버스에도 가지 않는다
        {"name": "split-stale-after-drag", "calls": drag_ab + [stale_ab], "want": drag_ab_want + [([], 0)]},
        # 마우스의 길 — a · b 를 함께 끌고, b 만 따로 (840, 240) 으로 끈 뒤, a 를 누른 채 지우고 움직이면 a 의 XYDrag 가 지난 {a, b} 를 낸다(b 가 (440, 240) 으로 돌아갔다)
        {"name": "split-stale-after-another-drag",
         "calls": drag_ab + [{"changes": [pos("b", 840, 240, True)]}, {"changes": [pos("b", 840, 240, False)]}, stale_ab],
         "want": drag_ab_want + [([], 1), ([("b", 840, 240)], 1), ([], 0)]},
        # 끌다가 중단된 제스처(끌기가 시작된 뒤 두 손가락) — 캔버스가 그린 마지막 자리 그대로라 적는다
        {"name": "split-abort-after-start", "calls": [{"changes": [pos("a", 60, 40, True)]}, {"changes": [pos("a", 60, 40, False)]}],
         "want": [([], 1), ([("a", 60, 40)], 1)]},
        # 화살표 키 — 그 키 사건을 처리하는 동안 온 굳은 변경만 받는다. 키 사건 밖의 같은 꼴은 낡은 변경이다
        {"name": "split-arrow-key", "calls": [{"changes": [pos("b", 460, 40, False)], "byKey": True}, {"changes": [pos("b", 460, 40, False)]}],
         "want": [([("b", 460, 40)], 1), ([], 0)]},
        # 끌기와 무관한 변경(치수 · 선택 · 자리 없는 position · dragging 이 없는 position)은 그대로 캔버스에 간다
        {"name": "split-other-changes",
         "calls": [{"changes": [{"id": "a", "type": "dimensions", "dimensions": {"width": 320, "height": 120}}, {"id": "a", "type": "select", "selected": True},
                                {"id": "b", "type": "position", "dragging": False}, {"id": "c", "type": "position", "position": {"x": 1, "y": 2}}]}],
         "want": [([], 4)]},
        # Object 의 이름인 id
        {"name": "split-proto-ids", "calls": [{"changes": [pos("__proto__", 40, 240, True)]}, {"changes": [pos("__proto__", 40, 240, False)]},
                                              {"changes": [pos("__proto__", 40, 240, False), pos("constructor", 40, 40, False)]}],
         "want": [([], 1), ([("__proto__", 40, 240)], 1), ([], 0)]},
        # 독립 검토 7차 P2 의 재현 — 손가락 하나로 a 를 (80, 80) 까지 끄는 도중 둘째 손가락이 a 를 짧게 친다. 그 제스처의 시작이 XYDrag 의 nodePositionsChanged 를
        # 되돌려, 끝은 굳은 변경 없이 onNodeDragStop 만 부른다 — 그 끝이 a 를 판에 적고 표시를 비운다. 뒤의 낡은 변경(되돌린 뒤 끌기 전에 중단된 핀치)은 받지 않는다
        {"name": "split-second-finger", "calls": [{"changes": [pos("a", 80, 80, True)]}, {"dragStop": [{"id": "a", "position": {"x": 80, "y": 80}}]},
                                                  {"reset": True}, {"changes": [pos("a", 80, 80, False)]}],
         "want": [([], 1), ([("a", 80, 80)], 1), ([], 0), ([], 0)]},
        # 보통의 끝 — 굳은 변경이 먼저 와 표시가 비었으므로 onNodeDragStop 은 아무것도 다시 적지 않는다
        {"name": "split-drag-stop-after-settle", "calls": drag_ab + [{"dragStop": [{"id": "a", "position": {"x": 40, "y": 240}}, {"id": "b", "position": {"x": 440, "y": 240}}]}],
         "want": drag_ab_want + [([], 0)]},
        # 끄는 도중 지운 카드 — XYDrag 가 그 노드의 수신기를 걷어 끝이 오지 않는다. 그리는 노드에서 빠지면 표시도 빠져, 되돌려 다시 나타난 뒤의 낡은 변경을 받지 않는다
        {"name": "split-deleted-while-dragged", "calls": [{"changes": [pos("a", 100, 400, True)]}, {"prune": ["b"]}, {"prune": ["a", "b"]},
                                                          {"changes": [pos("a", 100, 100, False), pos("b", 400, 100, False)]}],
         "want": [([], 1), ([], 0), ([], 0), ([], 0)]},
        # 끄는 도중 캔버스가 자리를 판으로 되돌림(되돌리기 · Reload · Merge) — 이어 끌면 다시 dragging: true 가 와 끝을 받고, 곧바로 놓으면 그 끌기는 버린다
        {"name": "split-reset-while-dragging",
         "calls": [{"changes": [pos("a", 60, 40, True)]}, {"reset": True}, {"changes": [pos("a", 80, 40, True)]}, {"changes": [pos("a", 80, 40, False)]},
                   {"changes": [pos("a", 100, 40, True)]}, {"reset": True}, {"changes": [pos("a", 100, 40, False)]}],
         "want": [([], 1), ([], 0), ([], 1), ([("a", 80, 40)], 1), ([], 1), ([], 0), ([], 0)]},
    ]


def test_a_drag_cancelled_before_it_starts_never_brings_back_an_old_spot(laid):
    """T36(D641, 독립 검토 6차 P2) — 캔버스는 굳은 변경 가운데 이번 끌기에서 dragging: true 를 받은 카드와 화살표 키 사건 안에서 온 것만 받는다(lib/graph.js
    splitNodeChanges). 5차의 첫 수정은 dragging: false 이기만 하면 받아, xyflow 가 끌기 전에 중단된 제스처에서 다시 내는 지난 끌기의 자리(되돌린 이동 · Reload 가
    버린 자리 · 따로 끌기 전의 자리)를 판에 적었다 — 사람의 끌기 없이 카드가 그 자리로 돌아가 저장 안 된 변경이 되고 다시 하기 갈래가 지워졌다. 낡은 변경은 캔버스에도
    적용하지 않는다(dev 는 화면만 튀었다). 호출이 끝나면 끌던 카드 표시는 비어 있다.
    7차 P2 — 터치 끌기에 둘째 손가락이 닿았다 떨어지면 xyflow 는 굳은 변경 없이 onNodeDragStop 만 부른다. 그 끝(dragEndChanges)도 같은 가르기를 지나 판에 적히고
    표시를 비운다(그러지 않으면 화면의 이동이 판에 없고, 남은 표시가 뒤의 낡은 변경을 받았다). 끄는 도중 지운 카드의 표시는 그리는 노드에서 빠질 때(liveDrags),
    캔버스가 자리를 판으로 되돌릴 때 버린다."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "split":
            continue
        checked += 1
        assert len(r["out"]) == len(c["want"]), name
        for i, (got, (moves, applied)) in enumerate(zip(r["out"], c["want"])):
            assert got["moves"] == [[k, {"x": x, "y": y}] for k, x, y in moves], (name, i, got["moves"])
            assert len(got["apply"]) == applied, (name, i, got["apply"])
        assert r["out"][-1]["live"] == [], (name, r["out"][-1]["live"])
    assert checked == 10, checked


def _addnode_cases() -> list[dict]:
    """편집기에서 노드를 더한다(spotForNew) — 편집기의 판은 모든 노드에 자리가 있다(열 때 채운다 · 끌면 바로 적힌다). adds 는 차례로 더할 노드의 `+` 노드(None 이면
    메뉴로 더하기)."""
    lim = 1_000_000
    return [
        {"name": "add-right-of", "graph": _doc([_at("a", 40, 40)], [])["graph"], "adds": ["a"]},
        # 누른 노드의 오른쪽이 끌어 둔(저장 안 한) b 와 붙는다 — 모든 카드의 오른쪽 새 열
        {"name": "add-beside-a-drag", "graph": _doc([_at("a", 40, 40), _at("b", 450, 50)], [("a", "b")])["graph"], "adds": ["a"]},
        # `+` 를 한 노드에서 여러 번
        {"name": "add-many-from-one", "graph": _doc([_at("a", 40, 40), _at("b", 440, 40)], [("a", "b")])["graph"], "adds": ["a", "a", "b", None, None]},
        # NaN 카드 · 1e20 카드가 있다 — 옛 freeSlot 은 가장 오른쪽을 NaN · 1e20 + 400 으로 잡았다
        {"name": "add-with-odd-cards", "graph": {"nodes": [_at("a", 40, 40), {"id": "z", "position": {"x": "NaN", "y": "NaN"}}, _at("h", 10 ** 20, 40)],
                                                  "edges": []}, "adds": [None, "a", "h", "z"]},
        # 한계 끝의 카드에서 `+` — 오른쪽 한 층이 한계 밖이다
        {"name": "add-at-the-limit", "graph": _doc([_at("a", lim, lim), _at("b", lim, lim - 100)], [])["graph"], "adds": ["a", "a", None, "b"]},
        {"name": "add-to-empty", "graph": {"nodes": [], "edges": []}, "adds": [None]},
    ]


def test_a_node_added_in_the_editor_never_lands_on_a_card(laid):
    """T29(D641, 교차 검토 2차) — 편집기에서 더하는 노드(StructureEditor.placeNew → spotForNew)는 누른 노드의 오른쪽 한 층(비었으면) · 모든 카드의 오른쪽 새 열이고,
    clearNewCards 를 지나 어떤 카드(끌어 둔 저장 전 카드 · 앞서 더한 카드)와도 붙거나 겹치지 않는 한계 안의 자리다."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "addnode":
            continue
        checked += 1
        pos, added = r["pos"], r["added"]
        for k in added:
            assert _in_limit(pos[k]), (name, k, pos[k])
        assert not _new_card_hits(pos, added), (name, _new_card_hits(pos, added), pos)
        for n in c["graph"]["nodes"]:
            if all(isinstance(n["position"][a], (int, float)) for a in ("x", "y")):
                assert pos[n["id"]] == n["position"], (name, n["id"])
    assert checked == 6, checked
    assert laid["add-right-of"][1]["pos"]["new0"] == {"x": 440, "y": 40}
    assert laid["add-beside-a-drag"][1]["pos"]["new0"] == {"x": 850, "y": 40}
    assert laid["add-to-empty"][1]["pos"]["new0"] == {"x": 40, "y": 40}


def _paste_cases() -> list[dict]:
    """편집기의 붙여넣기(settleNewNodes, 조각째) — ids 는 붙인 노드(원본에서 PASTE_OFFSET (40, 80) 비켜 선 사본)."""
    lim = 1_000_000
    return [
        # 사본이 비어 있는 자리 — 그대로(같은 문서)
        {"name": "paste-clear", "graph": _doc([_at("a", 40, 40), _at("a_copy", 80, 120)], [])["graph"], "ids": ["a_copy"]},
        # 한 열(100 간격)의 위 둘을 붙였다 — 사본이 아래 카드와 붙어 조각째 내려간다
        {"name": "paste-into-a-column", "graph": _doc([_at("a", 40, 40), _at("b", 40, 140), _at("c", 40, 240), _at("a_copy", 80, 120), _at("b_copy", 80, 220)],
                                                       [("a", "b"), ("b", "c"), ("a_copy", "b_copy")])["graph"], "ids": ["a_copy", "b_copy"]},
        # 사람이 겹쳐 놓은 두 카드를 함께 붙였다 — 조각 안의 겹침은 원본 그대로다
        {"name": "paste-a-stacked-pair", "graph": _doc([_at("a", 40, 40), _at("b", 60, 50), _at("x", 80, 200), _at("a_copy", 80, 120), _at("b_copy", 100, 130)],
                                                        [])["graph"], "ids": ["a_copy", "b_copy"]},
        # 한계 끝 — 조각째 내릴 자리가 한계 밖이라 한 장씩 옮긴다
        {"name": "paste-at-the-limit", "graph": _doc([_at("a", lim - 40, lim - 80), _at("b", lim - 40, lim - 180), _at("a_copy", lim, lim), _at("b_copy", lim, lim - 100)],
                                                      [])["graph"], "ids": ["a_copy", "b_copy"]},
        # 교차 검토 3차 P2 의 재현 그대로 — 있던 e=(80, 420) 하나가 사슬 A → B → C → D(x 80, y 120 ~ 420)를 한 걸음씩 차례로 네 번 막는다. 옛 판은 걸음 수를 다른 카드
        # 수(하나)로 끊어 k = 0 ~ 3 에서 멈추고 D 만 y 520 으로 옮겼다
        {"name": "paste-past-one-card", "graph": _doc([_at("e", 80, 420), _at("A", 80, 120), _at("B", 80, 220), _at("C", 80, 320), _at("D", 80, 420)],
                                                       [("A", "B"), ("B", "C"), ("C", "D")])["graph"], "ids": ["A", "B", "C", "D"]},
        # 긴 조각(열 장)을 카드 둘이 사이를 두고 막는다 — 조각째 내릴 첫 빈 걸음까지 찾는다
        {"name": "paste-long-piece", "graph": _doc([_at("e", 80, 700), _at("f", 80, 1500)] + [_at(f"p{i}", 80, 100 + 100 * i) for i in range(10)],
                                                    [(f"p{i}", f"p{i + 1}") for i in range(9)])["graph"], "ids": [f"p{i}" for i in range(10)]},
    ]


def test_a_pasted_piece_never_lands_on_a_card(laid):
    """T30(D641, 교차 검토 2차) — 붙여넣기 · 복제(StructureEditor.pasteClip → settleNewNodes)는 사본을 원본에서 PASTE_OFFSET 만큼 비켜 세우고, 그 자리가 다른 카드와
    붙으면 조각째 한 줄 걸음씩 내려 모양을 지킨다(한계에 막히면 한 장씩). 사본은 붙인 조각 밖의 어느 카드와도 붙거나 겹치지 않는 한계 안의 자리다."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "paste":
            continue
        checked += 1
        pos, ids = r["pos"], c["ids"]
        for k in ids:
            assert _in_limit(pos[k]), (name, k, pos[k])
        hits = [pair for pair in _new_card_hits(pos, ids) if not (pair[0] in ids and pair[1] in ids)]
        assert not hits, (name, hits, pos)
        for n in c["graph"]["nodes"]:
            if n["id"] not in ids:
                assert pos[n["id"]] == n["position"], (name, n["id"])
    assert checked == 6, checked
    assert laid["paste-clear"][1]["same"] is True
    col = laid["paste-into-a-column"][1]["pos"]
    assert col["a_copy"] == {"x": 80, "y": 320} and col["b_copy"] == {"x": 80, "y": 420}, col
    pair = laid["paste-a-stacked-pair"][1]["pos"]
    assert (pair["b_copy"]["x"] - pair["a_copy"]["x"], pair["b_copy"]["y"] - pair["a_copy"]["y"]) == (20, 10), pair
    # 3차 리뷰의 재현: 조각째 400 내려 모양(100 간격의 한 열)을 지킨다
    one = laid["paste-past-one-card"][1]["pos"]
    assert {k: one[k] for k in "ABCD"} == {"A": {"x": 80, "y": 520}, "B": {"x": 80, "y": 620}, "C": {"x": 80, "y": 720}, "D": {"x": 80, "y": 820}}, one
    # 열 장(y 100 ~ 1000)을 e(700) · f(1500)가 막는다 — e 는 걸음 0 ~ 6, f 는 걸음 5 ~ 14 를 막아 첫 빈 걸음이 15(1500 아래)다
    long = laid["paste-long-piece"][1]["pos"]
    assert [long[f"p{i}"]["y"] for i in range(10)] == [1600 + 100 * i for i in range(10)], long


def _limit_table_cases() -> list[dict]:
    """좌표 한계(COORD_LIMIT 1e6) 경계 표 — 닻 a 가 정확히 ±1e6 · 오른쪽 한 층이 꼭 한계(한 칸 안쪽) · 한계 바로 밖 · 한 층 밖에 있고, 그 뒤로 사슬(b → c) · 한 닻의
    새 노드 여럿(d · e · f) · 이웃 없는 노드. 닻이 전부 못 쓰는 경우와 새 노드 수백 개(사슬 · 부채)도 둔다."""
    lim = 1_000_000
    spots = {"exact": (lim, lim), "exact-neg": (-lim, -lim), "exact-mixed": (lim, -lim), "one-in": (lim - 400, lim - 100),
             "just-out": (lim + 1, lim), "one-out": (lim + 400, -lim - 100)}
    out = []
    for tag, (x, y) in spots.items():
        out.append({"name": f"table-{tag}", "kind": "place",
                    "graph": {"nodes": [_at("a", x, y), {"id": "b"}, {"id": "c"}, {"id": "d"}, {"id": "e"}, {"id": "f"}, {"id": "lone"}],
                              "edges": _flow_edges([("a", "b"), ("b", "c"), ("a", "d"), ("a", "e"), ("a", "f")])}})
    out.append({"name": "table-no-usable-anchor", "kind": "place",
                "graph": {"nodes": [_at("a", lim + 1, 0), {"id": "z", "position": {"x": "NaN", "y": 40}}, _at("h", 10 ** 20, 10 ** 20), {"id": "b"}, {"id": "c"}],
                          "edges": _flow_edges([("a", "b"), ("z", "b"), ("h", "b"), ("b", "c")])}})
    chain = _chain(301)
    out.append({"name": "table-hundreds-chain", "kind": "place-time", "graph": _with(chain, {"n0": (lim, lim)})})
    out.append({"name": "table-hundreds-fan", "kind": "place-time",
                "graph": {"nodes": [_at("a", -lim, -lim)] + [{"id": f"k{i}"} for i in range(200)], "edges": _flow_edges([("a", f"k{i}") for i in range(200)])}})
    # 교차 검토 3차 P2 의 꼴 — 보통 캔버스의 닻 하나에서 좌표 없는 노드 2,000 개가 갈라진다. 모두 같은 자리를 바라 한 열에 쌓인다(옛 판은 이 PC 에서 1.9 초 —
    # 노드마다 빈 칸 찾기를 처음부터 하고 후보마다 모든 카드를 다시 훑었다. 5,000 개면 33.8 초)
    out.append({"name": "table-thousands-fan", "kind": "place-time",
                "graph": {"nodes": [_at("a", 40, 40)] + [{"id": f"w{i}"} for i in range(2000)], "edges": _flow_edges([("a", f"w{i}") for i in range(2000)])}})
    return out


def _gate_cases() -> list[dict]:
    """새 카드의 관문(clearNewCards)을 바로 부르는 사례 — spots 는 노드 id → 좌표, fresh 는 이번에 코드가 자리를 정한 카드."""
    lim = 1_000_000
    pt = lambda x, y: {"x": x, "y": y}  # noqa: E731
    return [
        # 새 카드 넷이 사람이 놓은 h 와 같은 자리다 — 앞서 비킨 새 카드도 다음 새 카드의 장애물이다(교차 검토 3차가 살아남았다고 짚은 변이: cards.push(spot) 빼기)
        {"name": "gate-stacked-fresh", "spots": {"h": pt(40, 40), **{f"n{i}": pt(40, 40) for i in range(4)}}, "fresh": [f"n{i}" for i in range(4)]},
        # 한계 바로 밖의 유한한 사람 카드 h 가 한계 안의 새 카드 n 과 붙는다 — 한계 밖이어도 장애물이다(살아남았던 둘째 변이: 한계 밖 장애물 빼기)
        {"name": "gate-outside-obstacle", "spots": {"h": pt(lim + 100, 40), "n": pt(lim - 100, 40)}, "fresh": ["n"]},
        # NaN · Infinity 카드는 어디에도 겹치지 않는다 — 비어 있는 새 카드는 그대로다
        {"name": "gate-nonfinite-neighbours", "spots": {"z": pt("NaN", "NaN"), "i": pt("Infinity", 40), "n": pt(40, 40)}, "fresh": ["n"]},
        # 새 카드 쉰 장이 모두 같은 자리를 바란다(부채꼴)
        {"name": "gate-fan", "spots": {"a": pt(40, 40), **{f"w{i}": pt(440, 40) for i in range(50)}}, "fresh": [f"w{i}" for i in range(50)]},
        # 사람이 겹쳐 놓은 두 카드는 관문이 건드리지 않는다
        {"name": "gate-person-overlap", "spots": {"a": pt(40, 40), "b": pt(60, 50), "n": pt(840, 40)}, "fresh": ["n"]},
    ]


def test_the_coordinate_limit_table(laid):
    """T31(D641, 교차 검토 2차 P2) — 경계 표의 모든 칸에서 새로 놓인 노드는 서로 · 사람이 놓은 카드와 붙거나 겹치지 않고, 모두 유한하며 한계 안이다. 새 노드 수백 개도
    겹침이 없고 한 번의 배치가 1초 안이다(일의 양은 새 노드 수의 세제곱을 넘지 않는다 — 한 줄씩 찾는 열 검색)."""
    checked = 0
    for name, (c, r) in laid.items():
        if not name.startswith("table-"):
            continue
        checked += 1
        pos = r["pos"]
        new = [n["id"] for n in c["graph"]["nodes"] if "position" not in n]
        outside = [k for k in new if not _in_limit(pos.get(k))]
        assert not outside, (name, outside[:5])
        assert not _new_card_hits(pos, new), (name, _new_card_hits(pos, new)[:5])
        if c["kind"] == "place-time":
            print(f"\n{name}: shownPositions median {r['ms']:.1f}ms ({len(new)} new cards)")
            assert r["ms"] < 1000, (name, r["ms"])
    assert checked == 10, checked


def test_the_new_card_gate_moves_only_new_cards_and_counts_every_card(laid):
    """T33(D641, 교차 검토 3차) — 관문(clearNewCards)을 바로 잰다. 새 카드는 한계 안이고 다른 어느 카드(사람이 놓은 것 · 한계 밖의 유한한 것 · 앞서 비킨 새 카드)와도
    붙지 않으며, 새 카드가 아닌 카드는 그대로다(사람이 겹쳐 놓았어도). 비어 있는 새 카드는 옮기지 않는다. 3차 검토자의 변이 둘(앞서 비킨 새 카드를 장애물에 더하지 않음 ·
    한계 밖의 유한한 카드를 장애물에서 뺌)이 다른 시험에서 살아남아 따로 둔다."""
    checked = 0
    for name, (c, r) in laid.items():
        if c["kind"] != "gate":
            continue
        checked += 1
        out, fresh = r["out"], c["fresh"]
        for k, p in c["spots"].items():
            if k not in fresh and all(isinstance(p[a], (int, float)) for a in ("x", "y")):
                assert out[k] == p, (name, k, out[k], p)
        for k in fresh:
            assert _in_limit(out[k]), (name, k, out[k])
        assert not _new_card_hits(out, fresh), (name, _new_card_hits(out, fresh)[:5], out)
    assert checked == 5, checked
    assert laid["gate-nonfinite-neighbours"][1]["out"]["n"] == {"x": 40, "y": 40}
    assert laid["gate-person-overlap"][1]["out"]["n"] == {"x": 840, "y": 40}
    assert laid["gate-outside-obstacle"][1]["out"]["n"] != {"x": 999_900, "y": 40}


def _function_body(src: str, name: str) -> str:
    """`export function <name>(` 의 본문 — 다음 최상위 선언 앞까지."""
    m = re.search(rf"^export function {name}\(.*?(?=^(?:export |function |const |// |/\*\*))", src, re.S | re.M)
    assert m, name
    return m.group(0)


def _component_function(src: str, name: str) -> str:
    """컴포넌트 안의 `  const <name> = ` 함수 — 다음 같은 들여쓰기의 선언 앞까지."""
    m = re.search(rf"^  const {name} = .*?(?=^  (?:const |// |useEffect))", src, re.S | re.M)
    assert m, name
    return m.group(0)


def test_every_path_that_places_a_new_card_goes_through_one_gate():
    """T32(D641, 교차 검토 2차) — 새 카드의 자리를 정하는 길은 모두 clearNewCards 한 곳을 지난다. 옛 판은 길마다 따로 막아 회차마다 다른 길에서 새 카드가 기존 카드
    위에 섰다. 이 시험은 소스의 연결을 잠근다(동작은 T26 ~ T31 이 잰다):
    · graph.js — 좌표 없는 노드(shownPositions), 읽기 캔버스의 새로 읽기(keepShownPositions), 편집기의 더하기(spotForNew) · 붙여넣기(settleNewNodes)가
      clearNewCards 를 부르고, 편집기의 열기(adoptLayout) · 바깥 변경(reloadExternal)은 fillPositions → shownPositions 를 지난다. 바깥 변경은 그 밖의 관문을 지나지
      않는다 — 바깥 판이 저장한 좌표는 사람이 놓은 자리다(교차 검토 3차 P2).
    · StructureEditor.jsx — 노드에 자리를 쓰는 곳은 표의 것뿐이고, 새 카드의 자리는 관문의 결과가 **마지막 쓰기**다: 더하기 함수의 자리 쓰기는 모두
      `position: placeNew(`(= spotForNew) 한 줄, 붙여넣기는 사본의 자리를 쓴 뒤 `setWorking(settleNewNodes(` 로 판을 넘기고 그 뒤에 자리를 쓰지 않는다(교차 검토
      3차가 짚은 구멍 — placeNew 뒤에 자리를 덮어써도 옛 시험이 통과했다). 열기는 adoptLayout, 바깥 변경은 reloadExternal. 정렬 · 균등 배치 · 끌기는 사람이 고른
      자리, Tidy up 은 모두를 자동 배치로 다시 놓는다(새로 놓이는 카드가 따로 없다). 새 문서가 캔버스에 들어오면(resetHist) 캔버스의 끌기 자리 기억도 버린다
      (posNonce — 교차 검토 3차 P1: Reload 가 버린 끌기가 남아 새 판의 자리를 이겼다).
    · ExecutionView.jsx — 그릴 자리는 keepShownPositions 의 결과다. 캔버스가 옮긴 카드(끌기를 놓음 · 화살표 키)는 onNodesChange 의 굳은 변경으로 모두 판에
      적는다(독립 검토 5차 P2 — 판의 자리가 화면과 같아야 관문이 옳은 자리를 본다). 그 변경은 splitNodeChanges 가 가르고, 지난 끌기의 낡은 변경은 캔버스에도 판에도
      가지 않는다(6차 P2) — 화살표 키 표시는 래퍼의 keydown 캡처에서 세우고 버블에서 내린다."""
    graph = GRAPH_JS.read_text(encoding="utf-8")
    for name in ("shownPositions", "keepShownPositions", "spotForNew", "settleNewNodes"):
        assert "clearNewCards(" in _function_body(graph, name), name
    assert "fillPositions(" in _function_body(graph, "adoptLayout")
    assert "shownPositions(" in _function_body(graph, "fillPositions")
    reload = _function_body(graph, "reloadExternal")
    assert "fillPositions(" in reload and "settleNewNodes(" not in reload and "clearNewCards(" not in reload

    editor = (GRAPH_JS.parent.parent / "components" / "StructureEditor.jsx").read_text(encoding="utf-8")
    allowed = {
        "pasteClip": "settleNewNodes(", "addOrgBlock": "placeNew(", "addAgentNode": "placeNew(", "addFunctionNode": "placeNew(", "addBlock": "placeNew(",
        "alignNodes": None, "distributeNodes": None, "tidyUp": "layerPositions(", "handleMove": None,
    }
    lines = editor.splitlines()
    writers = set()
    for i, line in enumerate(lines):
        # 객체의 `position: …` 칸 · `….position = …` 대입(삼항의 `n.position : …` 은 읽기다)
        if not re.search(r"\bposition: |\.position\s*=[^=>]", line):
            continue
        owner = next((m.group(1) for j in range(i, -1, -1) if (m := re.match(r"^  const (\w+) = ", lines[j]))), None)
        writers.add(owner)
    assert writers == set(allowed), sorted(map(str, writers))
    for name, gate in allowed.items():
        if gate:
            assert gate in _component_function(editor, name), (name, gate)
    write = re.compile(r"\bposition: |\.position\s*=[^=>]")
    for name in ("addOrgBlock", "addAgentNode", "addFunctionNode", "addBlock"):
        writes = [ln.strip() for ln in _component_function(editor, name).splitlines() if write.search(ln)]
        assert len(writes) == 1 and "position: placeNew(" in writes[0], (name, writes)
    paste = _component_function(editor, "pasteClip").splitlines()
    gate_at = [i for i, ln in enumerate(paste) if "settleNewNodes(" in ln]
    assert len(gate_at) == 1 and "setWorking(settleNewNodes(" in paste[gate_at[0]], gate_at
    assert all(i < gate_at[0] for i, ln in enumerate(paste) if write.search(ln)), "pasteClip writes a position after the gate"
    assert len([ln for ln in paste if "setWorking(" in ln]) == 1
    assert "spotForNew(" in _component_function(editor, "placeNew")
    assert "adoptLayout(" in _component_function(editor, "fetchTeam")
    recon = _component_function(editor, "reconcileExternal")
    assert "reloadExternal(" in recon and "mergeDocuments(" not in recon
    assert "resetHist(next); setWorking(next)" in recon
    assert "setPosNonce(" in _component_function(editor, "resetHist")

    view = (GRAPH_JS.parent.parent / "components" / "ExecutionView.jsx").read_text(encoding="utf-8")
    assert re.search(r"const shown = keepShownPositions\(", view)
    assert re.findall(r"position: (\w+)\[n\.id\]", view) == ["shown"]
    # 끌기 기억은 판에서 사라진 노드의 것을 버리고(교차 검토 4차 P2), 상태 갱신 함수는 ref 를 쓰지 않는다 — StrictMode 가 갱신 함수를 두 번 부르면 첫 호출이 고친
    # ref 를 둘째 호출이 읽어 모든 노드를 steady 로 봤다(4차 P3)
    assert "posRef.current = liveMoves(posRef.current, computed.rfNodes)" in view
    updater = re.search(r"setRfNodes\(\(prev\) => \{(.*?)\n    \}\)\n", view, re.S)
    assert updater and "keepShownPositions(" in updater.group(1), "the canvas merge updater moved"
    assert not re.search(r"\w+Ref\.current\s*=[^=]", updater.group(1)), "the canvas merge updater writes a ref"
    # 끌기 · 화살표 키로 옮긴 카드는 모두 판에 적는다(독립 검토 5차 P2) — 이동을 받는 길은 takeNodeChanges 하나다. 변경은 splitNodeChanges 가 가르고 캔버스에는
    # 그 apply 만 간다(6차 P2 — 낡은 변경은 어디에도). 그 길로 오는 것은 onNodesChange 와 끌기의 끝(onNodeDragStop 의 nodes — 7차 P2: 터치 끌기에 둘째 손가락이
    # 닿으면 끝이 굳은 변경 없이 이것만 온다)이다. 끌던 카드 표시는 자리를 판으로 되돌릴 때 비우고 그리는 노드의 것만 남긴다. 편집기는 받은 목록을 한 번의
    # setWorking 으로 적는다
    body = _component_function(view, "takeNodeChanges")
    assert "const { apply, moves } = splitNodeChanges(changes, liveDragRef.current, { byKey })" in body
    assert "applyNodeChanges(apply, nds)" in body and "applyNodeChanges(changes" not in view and "onMove(moves)" in body
    assert "posRef.current = { ...posRef.current, ...Object.fromEntries(moves) }" in body
    assert "onNodesChange={(changes) => takeNodeChanges(changes, keyMoveRef.current)}" in view
    assert "onNodeDragStop={(_, __, nodes) => takeNodeChanges(dragEndChanges(nodes), false)}" in view
    assert "if (reset) liveDragRef.current = new Set()" in view
    assert "liveDragRef.current = liveDrags(liveDragRef.current, computed.rfNodes)" in view
    # 화살표 키 표시 — 캡처에서 세우고(노드의 keydown 보다 먼저) 버블의 첫 줄에서 내린다(노드의 keydown 다음)
    assert "onKeyDownCapture={onWrapKeyCapture} onKeyDown={onWrapKeyDown}" in view
    assert "keyMoveRef.current = ARROW_KEYS.has(e.key)" in _component_function(view, "onWrapKeyCapture")
    assert "  const onWrapKeyDown = (e) => {\n    keyMoveRef.current = false\n" in view
    # 선택 상자를 끈 끝도 onNodeDragStop 이 받는다(xyflow 는 둘 다 부른다) — 따로 받으면 같은 끝을 두 번 적는다
    assert view.count("onNodeDragStop=") == 1 and "onSelectionDragStop=" not in view
    assert len(re.findall(r"\bonMove\(", view)) == 1
    move = _component_function(editor, "handleMove")
    assert "new Map(moves)" in move and move.count("setWorking(") == 1


def test_folding_a_long_chain_stays_within_its_work_budget(laid):
    """T24(D641, 교차 검토 1차 P2) — 접을 자리 찾기는 일의 양이 층 수에 거의 비례한다. 옛 판은 줄 수마다 끊을 후보 둘씩을 다 견줘(후보 수의 제곱 × 줄 수)
    1,000 단계 사슬이 이 PC 에서 170ms 남짓, 2,000 단계가 700ms 남짓이었고 상한에 걸렸다는 표지도 없었다. 일의 양(stats.foldWork)을 층 수의 40 배 아래로
    잠근다. 시간은 기계 · 부하에 따라 흔들려(교차 검토 2차가 400ms 상한을 부하에 민감하다고 짚었다) 큰 사고만 잡는 2초 상한으로 둔다 — 실제 보호는 일의 양이다.
    숫자는 -s 로 본다."""
    for name, depth in (("chain-1000", 1000), ("chain-2000", 2000)):
        _c, r = laid[name]
        print(f"\n{name}: layerLayout median {r['ms']:.1f}ms foldWork {r['stats']['foldWork']} bands {len({p['y'] for p in r['pos'].values()})}")
        assert r["stats"]["foldWork"] <= 40 * depth, r["stats"]
        assert r["ms"] < 2000, r["ms"]
    # 좌표가 다 저장된 팀 — 편집기의 노드 더하기 · 정렬(StructureEditor 의 drawnSpots)과 캔버스가 부르는 shownPositions 는 자동 배치를 계산하지 않는다
    _c, r = laid["chain-2000-placed"]
    print(f"shownPositions with every position stored: {r['ms']:.2f}ms (layerLayout {r['layoutMs']:.1f}ms)")
    assert r["ms"] < 5 and r["ms"] * 10 < r["layoutMs"], r


def _keep_cases() -> list[dict]:
    pt = lambda x, y: {"x": x, "y": y}  # noqa: E731
    node = lambda i, x, y: {"id": i, "position": pt(x, y)}  # noqa: E731
    return [
        # 드래그 도중(손에 든 a 는 지금 그린 자리가 계산 자리와 다르다)에 라이브 사건이 다시 계산했다 — 계산 자리가 그대로면 손에 든 자리를 둔다
        {"name": "keep-in-hand", "kind": "keep", "computed": [node("a", 40, 40), node("b", 440, 40)], "prev": [node("a", 77, 133), node("b", 440, 40)],
         "moved": {}, "base": {"a": pt(40, 40), "b": pt(440, 40)}},
        # 계산 자리가 바뀐 노드는 새 자리 — 지금 그린 자리를 남기지 않는다. 새 노드도 새 자리
        {"name": "keep-relaid", "kind": "keep", "computed": [node("a", 40, 280), node("b", 440, 280), node("c", 40, 520)], "prev": [node("a", 40, 40), node("b", 440, 40)],
         "moved": {}, "base": {"a": pt(40, 40), "b": pt(440, 40)}},
        # 끌어 놓은 자리(드래그가 끝난 노드)는 무엇보다 먼저다. 노드 id 가 Object 의 이름이어도 상속 속성을 집지 않는다
        {"name": "keep-moved", "kind": "keep", "computed": [node("a", 40, 40), node("constructor", 440, 40)], "prev": [node("a", 40, 40), node("constructor", 440, 40)],
         "moved": {"a": pt(600, 600)}, "base": {"a": pt(40, 40), "constructor": pt(440, 40)}},
        # 사람이 겹쳐 놓은 두 카드(저장 좌표 그대로 그린다 — 편집 캔버스의 모든 카드)는 처음 그릴 때도 새 카드가 아니다 — 옮기지 않는다(교차 검토 2차)
        {"name": "keep-person-overlap", "kind": "keep", "prev": [], "moved": {}, "base": {},
         "computed": [{**node(i, x, y), "data": {"spec": node(i, x, y)}} for i, x, y in (("a", 40, 40), ("b", 60, 50))]},
    ]


def test_the_canvas_keeps_a_card_in_hand_but_takes_a_changed_layout(laid):
    """T25(D641, 교차 검토 1차 P1) — keepShownPositions 의 세 갈래: 끌어 놓은 자리가 먼저, 계산 자리가 그대로인 노드는 지금 그린 자리(드래그 도중 라이브 사건에도
    손에 든 카드가 튀지 않는다), 계산 자리가 바뀌었거나 새 노드면 새 자리. 저장 좌표를 그대로 그리는 카드는 사람이 겹쳐 놓았어도 새 카드가 아니라 그대로다."""
    assert laid["keep-in-hand"][1]["out"] == {"a": {"x": 77, "y": 133}, "b": {"x": 440, "y": 40}}
    assert laid["keep-relaid"][1]["out"] == {"a": {"x": 40, "y": 280}, "b": {"x": 440, "y": 280}, "c": {"x": 40, "y": 520}}
    assert laid["keep-moved"][1]["out"] == {"a": {"x": 600, "y": 600}, "constructor": {"x": 440, "y": 40}}
    assert laid["keep-person-overlap"][1]["out"] == {"a": {"x": 40, "y": 40}, "b": {"x": 60, "y": 50}}
