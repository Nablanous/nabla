"""워크플로 캔버스의 그림(D552) — `frontend/src/lib/edgePaths.js` · `graph.js` · `canvasHeader.js` 를 node 로 불러 잰다.

캔버스는 정방향 엣지를 카드 변에서 변으로 가는 베지어로, 루프를 카드 위 · 아래 변에서 가로 길을 도는 둘레 길로 그린다. 곡선이 사이 카드를
지나거나 그려질 직각 길을 건너면 라우터(`edgeRouting.routeAll`)의 직각 길로 물러난다. 한 카드 변을 여럿이 쓰면 끝점은 엣지마다 변 위에 나뉘고, 둘레 길의
다리도 한 변에서 나뉘며, 루프 알약 · 승인 알약 · 병렬 표지는 서로 · 카드를 피해 자리를 고른다(D570). 이 파일은 두 갈래를 잰다.

- 참조 팀(Plan → 병렬 그룹(Build UI · Build API) → Verify → Review, 검증 실패면 Build API 로 `retry`, Review 에서 Plan 으로 되돌림)의 배치 · 모양 · 표지,
  run 사건에서 '지금 일감이 흐르는 엣지' 를 고르는 규칙(`activeEdges`), 머리의 얼굴 · 상태 글.
- 추적 · 흐름형 · 패리티형 그래프 코퍼스 전체에서 곡선과 둘레 길이 남의 카드를 지나지 않고, 끝점이 카드 변에 서며, 겹치는 둘레 길이 한 줄에 겹치지 않는다.
  기하 단언은 파이썬이 따로 한다 — 모듈의 `hitsRect` 를 믿지 않는다.

node 가 없으면 skip 이고 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 이면 실패다 - node 만 쓰므로 CI 에서는 `Run tests` 가 그 값으로 돌린다.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess

import pytest

from _graph_gen import flow_graphs, iter_tracked_graphs, random_parity_graphs
from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
CLEAR = 2          # 곡선 · 다리가 남의 카드와 둘 최소 간격(모듈은 4 로 재고 조각 근사의 오차를 2 안에 둔다)
LANE_STEP = 16     # PATH_DEFAULTS.laneStep
LOOP_SPREAD = 12   # PATH_DEFAULTS.loopSpread
HANDLE_OUT = 4     # PATH_DEFAULTS.handleOut
PORT_PITCH = 12    # ROUTE_DEFAULTS.portPitch — 한 변을 쓰는 엣지 사이(넉넉할 때, D570)
PORT_INSET = 8     # ROUTE_DEFAULTS.portInset — 나눈 끝점이 카드 위 · 아래 변에서 떨어지는 최소
LEG_INSET = 24     # PATH_DEFAULTS.legInset — 둘레 길의 다리가 카드 왼쪽 · 오른쪽 변에서 떨어지는 최소
LANE_CLEAR = 8     # PATH_DEFAULTS.laneClear — 통로를 도는 가로 길이 그 폭의 카드와 둘 간격
MIN_PITCH = 3      # test_edge_routing.MIN_PITCH 와 같다 — 한 변의 두 끝점 사이 최소
STUB = 20          # ROUTE_DEFAULTS.stub — 손잡이 바깥끼리 스텁 둘보다 가깝고 위아래로 겹치는 이웃이 쓰는 변은 끝점을 나누지 않는다
MIN_STUB = 6       # ROUTE_DEFAULTS.minStub — 틈이 이 둘보다 좁으면 위아래로 떨어진 카드도 좁은 이웃이다
# 배지 크기(edgePaths.BADGE) — [폭, 높이]. 루프 알약은 고정폭 글자의 폭으로 길이를 정한다
BADGES = {"approval": (22, 16), "parallel": (12, 16)}
LOOP_H, MONO_CHAR, LOOP_PAD = 18, 6.7, 16

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [lib, corpusPath] = process.argv.slice(2)
const load = (f) => import(pathToFileURL(`${lib}/${f}`).href)
const g = await load('graph.js')
const p = await load('edgePaths.js')
const h = await load('canvasHeader.js')
const T = { mode: 'relay', payload: 'full' }

const node = (id, agent, title, extra = {}) => ({ id, agent_ref: agent, role: { title }, ...extra })
const reference = (groups = [{ id: 'build', nodes: ['build_ui', 'build_api'] }], policy = { max_parallel: 4 }) => ({
  meta: { id: 'feature_delivery', name: 'feature-delivery' }, policy,
  graph: {
    nodes: [node('plan', 'claude', 'Plan'), node('build_ui', 'cursor', 'Build UI'), node('build_api', 'codex', 'Build API'),
      node('verify', 'opencode', 'Verify'), node('review', 'agy', 'Review')],
    edges: [
      { from: 'plan', to: 'build_ui', transfer: T }, { from: 'plan', to: 'build_api', transfer: T },
      { from: 'build_ui', to: 'verify', transfer: T }, { from: 'build_api', to: 'verify', transfer: T },
      { from: 'verify', to: 'review', transfer: T },
      { from: 'verify', to: 'build_api', condition: "output.verdict != 'pass'", max_iterations: 2, transfer: T },
      { from: 'review', to: 'plan', max_iterations: 1, transfer: T },
    ],
    parallel_groups: groups, final_output: 'review',
  },
})
const summary = (flow) => ({
  rects: flow.rfNodes.map(g.nodeRect),
  edges: flow.rfEdges.map((e) => ({ id: e.id, source: e.source, target: e.target, kind: e.data.kind, parallel: e.data.parallel,
    approval: e.data.approval, label: e.data.label, geom: e.data.geom })),
  routes: flow.routes,
})
const out = {}
out.reference = summary(g.buildLayout(reference()))
out.noGroup = summary(g.buildLayout(reference([])))
out.serial = summary(g.buildLayout(reference(undefined, { max_parallel: 1 })))
out.d = Object.fromEntries(Object.entries(out.reference.edges.reduce((m, e) => ({ ...m, [e.id]: e.geom }), {}))
  .map(([id, geom]) => [id, geom ? p.geometryPath(geom, g.EDGE_RADIUS) : null]))

// 사이 카드를 건너뛰는 정방향(Research → Synthesis 가 Verification 을 지난다) — 세 카드를 한 줄에 놓은 저장 좌표(사람이 그렇게 놓았다). 자동 배치는 건너뛰는 엣지에
// 빈 줄을 남겨 이 꼴을 만들지 않는다(D641 — skipAuto)
const skipNodes = [node('research', 'claude', 'Research'), node('verification', 'claude', 'Verification'), node('synthesis', 'claude', 'Synthesis')]
const skipEdges = [{ from: 'research', to: 'verification', transfer: T }, { from: 'research', to: 'synthesis', transfer: T },
  { from: 'verification', to: 'synthesis', transfer: T }]
const skip = { graph: { nodes: skipNodes.map((n, i) => ({ ...n, position: { x: 40 + 400 * i, y: 40 } })), edges: skipEdges } }
out.skip = summary(g.buildLayout(skip))
out.skipAuto = summary(g.buildLayout({ graph: { nodes: skipNodes, edges: skipEdges } }))

// 같은 쪽의 겹치는 루프 둘 · 제자리 루프 · 두 쪽 다 막힌 루프(타깃이 소스 바로 위 · 아래에 서서 다리가 서로를 지난다)
const at = (id, x, y) => ({ id, agent_ref: 'claude', role: { title: id }, position: { x, y } })
const nest = { graph: { nodes: [at('a', 40, 40), at('b', 440, 40), at('c', 840, 40)],
  edges: [{ from: 'a', to: 'b', transfer: T }, { from: 'b', to: 'c', transfer: T },
    { from: 'c', to: 'b', condition: 'x', max_iterations: 2, transfer: T }, { from: 'c', to: 'a', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'b', to: 'a', condition: 'x', max_iterations: 2, transfer: T }] } }
out.nest = summary(g.buildLayout(nest))
const self = { graph: { nodes: [at('a', 40, 40), at('b', 440, 40)],
  edges: [{ from: 'a', to: 'b', transfer: T }, { from: 'b', to: 'b', max_iterations: 2, transfer: T }] } }
out.self = summary(g.buildLayout(self))
const column = { graph: { nodes: [at('a', 40, 40), at('b', 40, 240), at('c', 440, 140)],
  edges: [{ from: 'a', to: 'c', transfer: T }, { from: 'c', to: 'b', transfer: T }, { from: 'b', to: 'a', max_iterations: 2, transfer: T }] } }
out.column = summary(g.buildLayout(column, { fitLegacy: false }))
// 같은 틈의 통로 길과 무리 밖 길 — 넓은 루프 s→t 는 위 · 아래 카드에 다리가 막혀 카드 줄 사이 통로를 돌고, 좁은 루프 n1→n2 는 폭 안에 다음 줄 카드가
// 없어 같은 틈을 무리 밖으로 쓴다. 통로 길만 밀어내던 판에서는 두 가로 길이 같은 높이에 400px 포개졌다(Bugbot, #374 병합 뒤)
out.corridorShare = summary(g.buildLayout({ graph: { nodes: [at('s', 0, 300), at('t', 1600, 300), at('n1', 400, 300), at('n2', 800, 300),
  at('a1', 0, 0), at('a2', 1600, 0), at('b1', 0, 600), at('b2', 1600, 600)],
  edges: [{ from: 't', to: 's', transfer: T }, { from: 's', to: 't', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'n2', to: 'n1', transfer: T }, { from: 'n1', to: 'n2', condition: 'x', max_iterations: 2, transfer: T }] } }, { fitLegacy: false }))
// 두 카드 줄 사이 한 틈의 맞은편 길 — 위 줄 루프 u0→u2 는 진입 노드가 아닌 u2(a2 → u2)로 돌아가 아래를, 아래 줄 루프 l0→l2 는 진입 노드 l2 로 돌아가 위를
// 먼저 보고, 무리 밖으로는 둘 다 다리가 남의 카드를 지나 그 틈의 통로를 돈다. 쪽마다 따로 밀어내던 판은 둘을 y=392 에 1600px 포갰다(#384 의 Codex 리뷰)
out.facingLanes = summary(g.buildLayout({ graph: { nodes: [at('u0', 0, 300), at('u1', 800, 300), at('u2', 1600, 300), at('l0', 0, 420), at('l1', 800, 420),
  at('l2', 1600, 420), at('a0', 0, 0), at('a2', 1600, 0), at('b0', 0, 700), at('b2', 1600, 700)],
  edges: [{ from: 'a2', to: 'u2', transfer: T }, { from: 'u2', to: 'u0', transfer: T }, { from: 'u0', to: 'u2', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'l2', to: 'l0', transfer: T }, { from: 'l0', to: 'l2', condition: 'x', max_iterations: 2, transfer: T }] } }, { fitLegacy: false }))
// 맞은편 줄의 무리 밖 길이 통로의 앞 끝에 선다 — 틈 36px(자동 배치의 가장 좁은 줄 걸음), 좁은 루프 l1→l2 는 폭 안에 위 줄 카드가 없어 그 틈을 무리
// 밖으로 써서 위 줄 변에서 8px 아래에 서고, 넓은 루프 s→t 의 아래 통로는 같은 줄의 m 때문에 그 높이에서 시작한다. 맞은편 길을 통로 안에서만 보면 넓은 길이
// 좁은 길 너머 10px 에 서서(쪽마다 따로 보던 판) 겹치거나 라우터 길로 떨어졌다
out.facingOutside = summary(g.buildLayout({ graph: { nodes: [at('s', 0, 300), at('m', 400, 300), at('t', 1600, 300), at('l1', 800, 400), at('l2', 1200, 400),
  at('a0', 0, 0), at('a2', 1600, 0), at('b0', 0, 600), at('b2', 1600, 600)],
  edges: [{ from: 'a2', to: 't', transfer: T }, { from: 't', to: 's', transfer: T }, { from: 's', to: 't', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'l2', to: 'l1', transfer: T }, { from: 'l1', to: 'l2', condition: 'x', max_iterations: 2, transfer: T }] } }, { fitLegacy: false }))
// #384 Codex 2회차 P2 둘 — firstGap: 같은 줄 이웃이 없는 첫 틈(60px)에서 맞은편 무리 밖 길이 변에서 32px 에 서면 통로는 그 알약 간격 안쪽 12px 까지로
// 줄고, 그 가운데(6px)가 최소 높이 12px 보다 가까워 넓은 루프가 라우터 길로 떨어졌다(12px 는 맞은편 길과 20px 이 되는 자리다). labels: 알약 단 두 길이
// 맞은편으로 18px 떨어져 섰다
out.facingFirstGap = summary(g.buildLayout({ graph: { nodes: [at('s', 0, 300), at('t', 1600, 300), at('l1', 800, 424), at('l2', 1200, 424),
  at('a0', 0, 220), at('a2', 1600, 220), at('b0', 0, 424), at('b2', 1600, 424)],
  edges: [{ from: 'a2', to: 't', transfer: T }, { from: 't', to: 's', transfer: T }, { from: 's', to: 't', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'l2', to: 'l1', transfer: T }, { from: 'l1', to: 'l2', condition: 'x', max_iterations: 2, transfer: T }] } }, { fitLegacy: false }))
out.facingLabels = summary(g.buildLayout({ graph: { nodes: [at('target', 326, 81), at('upperBlock', 1227, 1), at('source', 1273, 123), at('self', 424, 208),
  at('lowerBlock', 521, 765), at('middle', 840, 125)],
  edges: [{ from: 'target', to: 'source', transfer: T }, { from: 'source', to: 'target', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'self', to: 'self', condition: 'x', max_iterations: 2, transfer: T }] } }, { fitLegacy: false }))
// #384 Codex 3회차 P2 — 같은 쪽 좁은 루프 n1→n2 의 무리 밖 길(y=420)이 넓은 루프 s→t 통로의 시작점(카드 middle 의 띠 + laneClear, y=426) 바로 앞에 선다.
// 통로 안의 길만 밀던 판은 넓은 길을 그 18px 아래(y=438)에 세웠고, 알약 간격 20px 로 재는 마지막 검사가 그것을 라우터 길로 보냈다
out.laneBeforeGap = summary(g.buildLayout({ graph: { nodes: [at('s', 0, 236), at('t', 1600, 236), at('n1', 800, 328), at('n2', 1200, 328),
  at('middle', 400, 354), at('a0', 0, 156), at('a2', 1600, 156), at('b0', 0, 458), at('b2', 1600, 458)],
  edges: [{ from: 'a2', to: 't', transfer: T }, { from: 't', to: 's', transfer: T }, { from: 's', to: 't', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'middle', to: 'n2', transfer: T }, { from: 'n2', to: 'n1', transfer: T }, { from: 'n1', to: 'n2', condition: 'x', max_iterations: 2, transfer: T }] } },
  { fitLegacy: false }))
// #384 Codex 4회차 P2 둘 — laneAfterGap: 같은 쪽 좁은 루프의 무리 밖 길(y=410)이 넓은 루프 통로(390..392) 끝의 바로 뒤에 선다. facingBehindGap: 맞은편
// 좁은 루프의 위 길(y=420)이 넓은 루프 통로(434..440)의 앞 카드 띠보다 앞에 선다. 통로가 그 길을 안 보면 후보(391 · 437)가 19 · 17px 떨어져 알약 간격
// 검사에 걸렸고 넓은 루프가 라우터 길이 됐다(390 · 440 은 20px 이다). 좁은 루프의 다리는 넓은 길을 건너므로, 반대쪽으로 옮길 수 있으면 옮긴다(flipAfterGap ·
// flipFacing). 여기서는 좁은 루프 카드의 반대쪽 28px 에 막는 카드(u1 · u2, v1 · v2)를 두어 못 옮기게 한다 — 그 틈에는 통로가 서지 않고(32px 부터) 무리
// 밖으로 가는 다리는 그 카드를 지난다. 막는 카드는 넓은 루프의 통로 밖이다
const afterGap = (blocked) => ({ graph: { nodes: [at('s', 0, 236), at('t', 1600, 236), at('n1', 800, 318), at('n2', 1200, 318),
  at('middle', 400, 318), at('a0', 0, 156), at('a2', 1600, 156), at('b0', 0, 400), at('b2', 1600, 400), ...(blocked ? [at('u1', 800, 226), at('u2', 1200, 226)] : [])],
  edges: [{ from: 'a2', to: 't', transfer: T }, { from: 't', to: 's', transfer: T }, { from: 's', to: 't', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'middle', to: 'n2', transfer: T }, { from: 'n2', to: 'n1', transfer: T }, { from: 'n1', to: 'n2', condition: 'x', max_iterations: 2, transfer: T }] } })
const behindGap = (blocked) => ({ graph: { nodes: [at('s', 0, 236), at('m', 400, 300), at('t', 1600, 236), at('l1', 800, 448), at('l2', 1200, 448),
  at('a0', 0, 156), at('a2', 1600, 156), at('b0', 0, 528), at('b2', 1600, 528), at('m1', 650, 362), ...(blocked ? [at('v1', 800, 540), at('v2', 1200, 540)] : [])],
  edges: [{ from: 'a2', to: 't', transfer: T }, { from: 't', to: 's', transfer: T }, { from: 's', to: 't', condition: 'x', max_iterations: 2, transfer: T },
    { from: 'l2', to: 'l1', transfer: T }, { from: 'l1', to: 'l2', condition: 'x', max_iterations: 2, transfer: T }] } })
out.laneAfterGap = summary(g.buildLayout(afterGap(true), { fitLegacy: false }))
out.facingBehindGap = summary(g.buildLayout(behindGap(true), { fitLegacy: false }))
out.flipAfterGap = summary(g.buildLayout(afterGap(false), { fitLegacy: false }))
out.flipFacing = summary(g.buildLayout(behindGap(false), { fitLegacy: false }))
// 무리 밖 높이도 맞은편 길을 본다 — 작은 카드 C → D 의 루프 F 는 위 통로밖에 못 쓰고(A 와 막는 카드 E), 그 길이 A → B 루프 N 의 아래 무리 밖 자리(띠에서
// laneGap, y=92) 너머에 서며 N 의 가로 구간과 15px 안으로 붙는다(laneStep 16 안). 같은 쪽 길만 보던 판은 N 을 y=92 에 세워 F(y=106 · 91)와 한 칸 안에 두었다.
// F 를 넘어서면 N 의 두 다리가 그 길을 건너므로 끝을 F 의 한 칸 안쪽으로 줄이고, 자리가 모자라면(C · D 가 y=110) 무리 밖 아래는 없다. 캔버스의 카드는
// 크기가 같아 이런 F 는 N 보다 넓어 나중에 놓이므로, 크기가 다른 상자를 loopLanes 에 바로 준다
const facingRects = (y) => [{ id: 'A', x: 0, y: 0, w: 232, h: 64 }, { id: 'B', x: 600, y: 0, w: 232, h: 64 }, { id: 'C', x: -409, y, w: 20, h: 20 },
  { id: 'D', x: 91, y, w: 20, h: 20 }, { id: 'E', x: -420, y: y + 36, w: 525, h: 64 }]
out.outsideFacing = [134, 110].map((y) => p.loopLanes(facingRects(y), [{ id: 'N', source: 'A', target: 'B', loop: true },
  { id: 'F', source: 'C', target: 'D', loop: true, toEntry: true }]))
// 같은 카드를 쓰는 같은 쪽 길이 통로 끝 바로 너머에 선다 — n1_1 의 제자리 루프(위, y=75)가 n1_0 → n1_1 위 통로의 끝(y=77) 2px 너머다. 첫 배치는 다리를
// 카드 가운데에 세워 둘이 겹쳐 보이고, 그 길로 통로 끝을 줄이면 그 루프가 아래로 갔다가 라우터 길이 됐다(줄 사이가 좁은 무작위 배치에서 찾은 꼴)
const loopX = (from, to) => ({ from, to, condition: 'x', max_iterations: 2, transfer: T })
out.sharedCardBeyondGap = summary(g.buildLayout({ graph: { nodes: [at('n0_0', 9, 5), at('n1_0', 15, 108), at('n1_1', 319, 103), at('n2_1', 344, 206)],
  edges: [{ from: 'n1_0', to: 'n0_0', transfer: T }, { from: 'n1_1', to: 'n1_0', transfer: T }, { from: 'n2_1', to: 'n1_1', transfer: T },
    loopX('n1_1', 'n1_1'), loopX('n1_0', 'n1_1'), loopX('n1_1', 'n1_0'), loopX('n0_0', 'n0_0'), loopX('n1_0', 'n1_1')] } }, { fitLegacy: false }))
// 같은 카드(n1_0)를 쓰는 두 루프가 맞은편에 서면 건넌다 — n1_0 → n2_1 의 위 길은 다리가 아래 줄에서 길게 올라오므로, n1_0 → n1_2 가 아래 길이면 그 다리가
// 이 길의 가로 구간을 지난다. 길의 값이 먼저 놓인 맞은편 길과 그 다리까지 세야 첫 배치가 n1_0 → n1_2 를 위에 둔다. 같은 쪽 길의 제 다리만 세던 값은 아래에
// 두었고, 옮기기가 대신 n1_0 → n2_1 을 아래로 보내면 둘레 길 둘을 잃어 옮기지 않은 판(교차 하나)이 남는다(흩은 배치 시험기에서 찾은 꼴)
out.sharedCardFacing = summary(g.buildLayout({ graph: { nodes: [at('n0_0', -29, -27), at('n0_1', 327, -14), at('n1_0', 54, 209), at('n1_2', 619, 228),
  at('n2_1', 249, 415), at('n2_2', 567, 373), at('n3_0', 62, 577), at('n3_1', 339, 602), at('n3_2', 669, 616)],
  edges: [{ from: 'n0_1', to: 'n0_0', transfer: T }, { from: 'n1_0', to: 'n0_0', transfer: T }, { from: 'n1_2', to: 'n1_0', transfer: T }, { from: 'n2_1', to: 'n1_0', transfer: T },
    { from: 'n2_2', to: 'n1_2', transfer: T }, { from: 'n3_0', to: 'n1_0', transfer: T }, { from: 'n3_1', to: 'n1_2', transfer: T }, { from: 'n3_2', to: 'n1_0', transfer: T },
    loopX('n1_0', 'n2_2'), loopX('n1_0', 'n2_2'), loopX('n1_0', 'n0_1'), loopX('n1_0', 'n3_2'), loopX('n1_0', 'n1_2'), loopX('n1_0', 'n2_1'), loopX('n1_0', 'n0_0')] } },
  { fitLegacy: false }))
// 옮기면 같은 카드의 맞은편 길과 건너게 된다(#392 Codex 1회차 P2) — a → b 를 아래 통로(y=238)로 옮기면 c → d 의 다리와는 안 건너지만 a → z(위 길)의 긴 다리
// (x=366)를 건넌다. 카드를 함께 쓰지 않는 길만 세던 옮기기는 그렇게 옮겼다. 오른쪽 멀리 flipAfterGap 의 배치를 두어, 옮겨야 하는 루프(n1 → n2)도 함께
// 있게 한다 — 마지막 배치를 옮기지 않은 판과 견주는 것은 옮김 전부를 쓰거나 버리므로, 그 루프가 덜 건너게 되면 a → b 의 나쁜 옮김도 따라 쓰였다
const flipFar = afterGap(false).graph
out.moveSharedCard = summary(g.buildLayout({ graph: { nodes: [at('a', 0, 0), at('b', 800, 0), at('z', 250, 500), at('m', 400, 80), at('c', 650, 160),
  at('d', 1600, 160), at('bc', 650, 252), at('bd', 1600, 252), ...flipFar.nodes.map((n) => ({ ...n, position: { x: n.position.x + 2400, y: n.position.y } }))],
  edges: [{ from: 'z', to: 'a', transfer: T }, { from: 'b', to: 'a', transfer: T }, { from: 'd', to: 'c', transfer: T }, loopX('a', 'z'), loopX('a', 'b'), loopX('c', 'd'),
    ...flipFar.edges] } }, { fitLegacy: false }))
// 옮김은 첫 배치의 모양으로 잰 것이라 마지막 배치에서 어긋날 수 있다 — 여기서 n1_0 → n1_3 을 위로 옮기면 덜 건너지만 n1_0 → n2_3 이 라우터 길로 떨어진다
// (둘레 길 5 → 4). 그런 판은 쓰지 않는다(루프가 촘촘한 흩은 배치 시험기에서 찾은 꼴)
out.moveKeepsLanes = summary(g.buildLayout({ graph: { nodes: [at('n0_1', 235, -21), at('n0_3', 913, -10), at('n1_0', -4, 160), at('n1_1', 372, 173), at('n1_2', 523, 228),
  at('n1_3', 834, 235), at('n2_1', 262, 400), at('n2_2', 676, 369), at('n2_3', 960, 413), at('n3_1', 247, 567), at('n3_2', 645, 635), at('n3_3', 970, 627)],
  edges: [{ from: 'n0_3', to: 'n0_1', transfer: T }, { from: 'n1_0', to: 'n0_3', transfer: T }, { from: 'n1_1', to: 'n0_3', transfer: T }, { from: 'n1_2', to: 'n1_0', transfer: T },
    { from: 'n1_3', to: 'n0_3', transfer: T }, { from: 'n2_1', to: 'n1_2', transfer: T }, { from: 'n2_2', to: 'n1_1', transfer: T }, { from: 'n2_3', to: 'n1_2', transfer: T },
    { from: 'n3_1', to: 'n1_2', transfer: T }, { from: 'n3_2', to: 'n2_3', transfer: T }, { from: 'n3_3', to: 'n1_0', transfer: T }, loopX('n3_3', 'n0_3'), loopX('n3_3', 'n0_3'),
    loopX('n3_3', 'n3_1'), loopX('n1_3', 'n1_0'), loopX('n3_3', 'n3_2'), loopX('n3_3', 'n3_3'), loopX('n3_3', 'n0_1'), loopX('n3_3', 'n1_3'), loopX('n1_2', 'n1_2'),
    loopX('n1_0', 'n1_3'), loopX('n1_2', 'n3_3'), loopX('n3_3', 'n1_3'), loopX('n3_2', 'n2_1'), loopX('n1_0', 'n2_3'), loopX('n3_3', 'n1_0')] } }, { fitLegacy: false }))

// 자동 배치의 세로 걸음과 같은 자리 갈래의 순서
out.rowSteps = [1, 2, 3, 4, 6].map((n) => g.rowStepFor(n))
const fan = { graph: { nodes: [node('s', 'claude', 'S'), node('zeta', 'claude', 'Z'), node('alpha', 'claude', 'A')],
  edges: [{ from: 's', to: 'zeta', transfer: T }, { from: 's', to: 'alpha', transfer: T }] } }
out.fanOrder = g.layerPositions(fan.graph.nodes, fan.graph.edges)

// 지금 일감이 흐르는 엣지
const ref = reference().graph
const run = (events, running) => [...g.activeEdges(ref, events, new Set(running))].sort()
const ev = (event, node, extra = {}) => ({ event, node, ...extra })
const start = [ev('node_start', 'plan'), ev('node_end', 'plan'), ev('node_start', 'build_ui'), ev('node_start', 'build_api')]
out.active = {
  fanout: run(start, ['build_ui', 'build_api']),
  oneDone: run([...start, ev('node_end', 'build_ui')], ['build_api']),
  join: run([...start, ev('node_end', 'build_ui'), ev('node_end', 'build_api'), ev('node_start', 'verify')], ['verify']),
  retry: run([...start, ev('node_end', 'build_ui'), ev('node_end', 'build_api'), ev('node_start', 'verify'), ev('node_end', 'verify'),
    { event: 'loop', edge: 'verify->build_api' }, ev('node_start', 'build_api')], ['build_api']),
  restart: run([...start, ev('node_end', 'build_api'), ev('node_start', 'build_api')], ['build_api']),
  instances: run([ev('node_start', 'plan'), ev('node_end', 'plan'), ev('node_start', 'build_ui#0'), ev('node_start', 'build_ui#1')], ['build_ui']),
  idle: run(start, []),
  none: run([], ['build_ui']),
}
// 중첩 팀 — 러너는 블록을 펼쳐 돌려 루프의 끝이 `블록.안쪽` 이다(backend/composite.py)
const nested = { nodes: [node('plan', 'claude', 'Plan'), { id: 'blk', kind: 'org', org_ref: 'inner_team' }, node('verify', 'opencode', 'Verify')],
  edges: [{ from: 'plan', to: 'blk', transfer: T }, { from: 'blk', to: 'verify', transfer: T },
    { from: 'verify', to: 'blk', condition: "output.verdict != 'pass'", max_iterations: 2, transfer: T }] }
out.active.nestedRetry = [...g.activeEdges(nested, [ev('node_start', 'plan'), ev('node_end', 'plan'), ev('node_start', 'blk.a'), ev('node_end', 'blk.a'),
  ev('node_start', 'verify'), ev('node_end', 'verify'), { event: 'loop', edge: 'verify->blk.a' }, ev('node_start', 'blk.a')], new Set(['blk']))].sort()
// 라우터가 닫은 가지 — 러너는 branch 사건(taken · pruned)을 내고 닫힌 엣지의 입력을 넘기지 않는다(_forward_inputs)
const merge = { nodes: [node('a', 'claude', 'A'), node('b', 'claude', 'B'), node('c', 'claude', 'C')],
  edges: [{ from: 'a', to: 'c', condition: "output.go == 'yes'", transfer: T }, { from: 'b', to: 'c', transfer: T }] }
const mergeRun = (branch) => [...g.activeEdges(merge, [ev('node_start', 'a'), ev('node_end', 'a'), { event: 'branch', node: 'a', ...branch },
  ev('node_start', 'b'), ev('node_end', 'b'), ev('node_start', 'c')], new Set(['c']))].sort()
out.active.pruned = mergeRun({ taken: [], pruned: ['c'] })
out.active.taken = mergeRun({ taken: ['c'], pruned: [] })
// 같은 두 노드 사이의 조건 엣지 둘 — branch 사건은 타깃 이름만 싣는다. 하나라도 열렸으면 닫지 않고, 둘 다 닫혔을 때만 닫는다
const twin = { nodes: [node('a', 'claude', 'A'), node('b', 'claude', 'B')],
  edges: [{ from: 'a', to: 'b', condition: "output.verdict == 'pass'", transfer: T }, { from: 'a', to: 'b', condition: "output.verdict == 'fail'", transfer: T }] }
const twinRun = (branch) => [...g.activeEdges(twin, [ev('node_start', 'a'), ev('node_end', 'a'), { event: 'branch', node: 'a', ...branch },
  ev('node_start', 'b')], new Set(['b']))].sort()
out.active.twinOneOpen = twinRun({ taken: ['b'], pruned: ['b'] })
out.active.twinBothClosed = twinRun({ taken: [], pruned: ['b', 'b'] })
// 루프의 다음 회차 — b 가 새 인계 없이 다시 돌 때(c 의 출력은 그대로) 앞 회차의 길을 두되, 그 사이 a 의 branch 사건이 닫은 엣지는 뺀다
const twinLoop = { nodes: [node('a', 'claude', 'A'), node('b', 'claude', 'B'), node('c', 'claude', 'C')],
  edges: [...twin.edges, { from: 'c', to: 'b', transfer: T }, { from: 'b', to: 'a', max_iterations: 1, transfer: T }] }
out.active.loopRoundClosed = [...g.activeEdges(twinLoop, [ev('node_start', 'a'), ev('node_end', 'a'), { event: 'branch', node: 'a', taken: ['b'], pruned: ['b'] },
  ev('node_start', 'c'), ev('node_end', 'c'), ev('node_start', 'b'), ev('node_end', 'b'), { event: 'loop', edge: 'b->a' },
  ev('node_start', 'a'), ev('node_end', 'a'), { event: 'branch', node: 'a', taken: [], pruned: ['b', 'b'] }, ev('node_start', 'b')], new Set(['b']))].sort()
// 재개(D19)가 되살린 출력은 다음 노드로 넘어간다 — 가지에서 건너뛴 노드는 넘기는 것이 없다
out.active.resumed = run([ev('node_skipped', 'plan', { reason: 'resume' }), ev('node_start', 'build_ui')], ['build_ui'])
out.active.branchSkipped = run([ev('node_skipped', 'plan', { reason: 'branch' }), ev('node_start', 'build_ui')], ['build_ui'])

// 지금 도는 노드 — 사건의 원래 이름(인스턴스 · 중첩 팀의 안쪽)마다 센다
const spawnGraph = { nodes: [node('lead', 'claude', 'Lead'), node('work', 'codex', 'Work')],
  edges: [{ from: 'lead', to: 'work', spawn: { over: 'items' }, transfer: T }] }
const spawnRun = [ev('node_start', 'lead'), ev('node_end', 'lead'), { event: 'spawn', source: 'lead', template: 'work', instances: 2 },
  ev('node_start', 'work#0'), ev('node_state', 'work#0', { state: 'running' }), ev('node_start', 'work#1'), ev('node_state', 'work#1', { state: 'running' }),
  ev('node_end', 'work#0'), ev('node_state', 'work#0', { state: 'done' })]
const spawnDone = [...spawnRun, ev('node_end', 'work#1'), ev('node_state', 'work#1', { state: 'done' }), ev('node_state', 'work', { state: 'done' })]
const asked = [ev('node_start', 'plan'), { event: 'permission_required', node: 'plan' }]
out.running = {
  spawnOneLeft: [...g.runningNodes(spawnGraph, spawnRun)].sort(),
  spawnEdge: [...g.activeEdges(spawnGraph, spawnRun, g.runningNodes(spawnGraph, spawnRun))].sort(),
  spawnAllDone: [...g.runningNodes(spawnGraph, spawnDone)].sort(),
  nested: [...g.runningNodes(nested, [ev('node_start', 'plan'), ev('node_end', 'plan'), ev('node_start', 'blk.a')])].sort(),
  waiting: [...g.runningNodes(ref, asked)].sort(),
  resolved: [...g.runningNodes(ref, [...asked, { event: 'permission_resolved', node: 'plan' }])].sort(),
  settled: [...g.runningNodes(ref, [ev('node_start', 'plan')], { node_states: { plan: { state: 'done' } } })].sort(),
}

// Codex 1회차 P2 재현 넷(2026-11-04) — 짧은 게이트 엣지에 병렬 표지까지 · 세로로 떨어진 좁은 이웃 · 나눈 다리가 막힌 루프 · 둘레 길을 건너는 곡선
const cond = (from, to) => ({ from, to, condition: "output.verdict != 'pass'", transfer: T })
out.badgeShort = summary(g.buildLayout({ policy: { max_parallel: 4 }, graph: { nodes: [at('a', 0, 0), at('b', 300, 0), at('c', 300, 200)],
  edges: [{ from: 'a', to: 'b', approval: true, transfer: T }, { from: 'a', to: 'c', transfer: T }], parallel_groups: [{ id: 'pg', nodes: ['b', 'c'] }] } }))
// 같은 배치를 카드 사이 53px 로 — 먼저 놓인 승인 알약이 가운데에 서서 병렬 표지가 설 자리가 없었다(64px 이하에서 한 자리에 겹쳤다, #382 의 남은 한계).
// 함께 다시 고르는 2px 후보가 끝자리를 빠뜨리면 53px 에서 다시 겹쳤다(#387 Codex 1회차). 52px 아래는 두 배지와 끝 여유가 길에 다 들지 않는다
out.badgeTight = summary(g.buildLayout({ policy: { max_parallel: 4 }, graph: { nodes: [at('a', 0, 0), at('b', 285, 0), at('c', 285, 200)],
  edges: [{ from: 'a', to: 'b', approval: true, transfer: T }, { from: 'a', to: 'c', transfer: T }], parallel_groups: [{ id: 'pg', nodes: ['b', 'c'] }] } }))
// 같은 배치를 카드 사이 40px 로 — 길이 두 배지와 끝 여유를 못 담아 함께 고르기도 자리가 없었고 병렬 표지가 승인 알약에 포개졌다(#387 의 남은 한계)
out.badgeStacked = summary(g.buildLayout({ policy: { max_parallel: 4 }, graph: { nodes: [at('a', 0, 0), at('b', 272, 0), at('c', 272, 200)],
  edges: [{ from: 'a', to: 'b', approval: true, transfer: T }, { from: 'a', to: 'c', transfer: T }], parallel_groups: [{ id: 'pg', nodes: ['b', 'c'] }] } },
  { fitLegacy: false }))
// 카드 사이 23px 의 라우터 길이 승인 알약 아래에서 9px 꺾인다 — 가장 가까운 선분만 보면 그 세로 선분을 읽어 카드 쪽(왼쪽 · 오른쪽)에 붙여 보다 포갰다
out.badgeJog = summary(g.buildLayout({ policy: { max_parallel: 4 }, graph: { nodes: [at('n0_0', 16, 1), at('n0_1', 8, 152), at('n1_0', 271, 10), at('n1_1', 274, 147),
  at('n1_2', 284, 287), at('n2_2', 552, 294)], edges: [{ from: 'n0_0', to: 'n1_0', approval: true, transfer: T }],
  parallel_groups: [{ id: 'pg1', nodes: ['n1_0', 'n1_1', 'n1_2'] }] } }, { fitLegacy: false }))
// 다른 엣지의 배지가 막는다 — 카드 사이 31px 의 b → c 는 승인 알약 자리가 가운데 하나뿐이고, a → d 의 가파른 곡선에 먼저 놓인 알약이 그 자리에 겹쳤다
// (같은 엣지의 배지만 함께 고르던 판, #387 의 남은 한계)
out.badgeOtherEdge = summary(g.buildLayout({ graph: { nodes: [at('a', 3, 10), at('b', 1, 114), at('c', 264, 118), at('d', 266, 232)],
  edges: [{ from: 'a', to: 'd', approval: true, transfer: T }, { from: 'b', to: 'c', approval: true, transfer: T }] } }, { fitLegacy: false }))
// 같은 두 카드 사이의 승인 엣지 스물 — 알약마다 막는 다른 엣지 알약을 모두 함께 고르던 판은 조합이 지수로 늘어 25초 넘게 걸렸다(#392 Codex 1회차 P1)
const bundleAt = performance.now()
const bundle = summary(g.buildLayout({ graph: { nodes: [at('a', 0, 0), at('b', 432, 0)],
  edges: Array.from({ length: 20 }, (_, i) => ({ from: 'a', to: 'b', condition: `text contains 'case${i}'`, approval: true, transfer: T })) } }, { fitLegacy: false }))
out.approvalBundle = { ms: performance.now() - bundleAt, ...bundle }
// 곁에 붙인 배지가 끝의 꺾쇠를 덮었다(#392 Codex 1회차 P2) — a → b 는 카드 사이 18px 의 짧은 라우터 길이고 병렬 표지를 승인 알약 위에 붙이면 끝점
// (250, 20)의 7px 꺾쇠에 닿는다. 아래(242, 47)는 비어 있다
out.badgeArrow = summary(g.buildLayout({ policy: { max_parallel: 4 }, graph: { nodes: [at('a', 0, 0), at('b', 250, -12), at('c', 800, 200)],
  edges: [{ from: 'a', to: 'b', approval: true, transfer: T }, { from: 'a', to: 'c', transfer: T }], parallel_groups: [{ id: 'pg', nodes: ['b', 'c'] }] } },
  { fitLegacy: false }))
// 배지 자리 점수 — 엣지 E 의 가운데 자리들은 카드 C 가 덮고, 나머지 자리마다 남의 선 101 개가 지난다(C 아래로 돌아간다). 닿음에 1000, 선 하나에 10 을 매기던
// 판은 카드 위 자리를 골랐다(#382 의 남은 한계). 길은 라우터 길로 주고(곡선 없음) 배지 자리만 본다
const crowdRects = [{ id: 'A', x: 0, y: 0, w: 232, h: 64 }, { id: 'B', x: 432, y: 0, w: 232, h: 64 }, { id: 'C', x: 300, y: 10, w: 64, h: 44 },
  { id: 'D', x: 0, y: 400, w: 232, h: 64 }, { id: 'F', x: 1000, y: 400, w: 232, h: 64 }]
const crowdRoutes = { E: { points: [[236, 32], [428, 32]], label: [332, 32] } }
const crowdLines = Array.from({ length: 101 }, (_, i) => `L${i}`)
for (const id of crowdLines) crowdRoutes[id] = { points: [[236, 32], [296, 32], [296, 80], [368, 80], [368, 32], [428, 32]] }
out.badgeCrowd = { rects: crowdRects, approval: p.edgePaths(crowdRects, [{ id: 'E', source: 'A', target: 'B', badges: { approval: true } },
  ...crowdLines.map((id) => ({ id, source: 'D', target: 'F' }))], crowdRoutes, {}, new Set()).E.badges.approval }
out.tightTall = summary(g.buildLayout({ graph: { nodes: [at('t', 600, 300), at('a', 340, 0), at('b', 0, 200), at('c', 0, 400)],
  edges: [{ from: 'a', to: 't', transfer: T }, { from: 'b', to: 't', transfer: T }, { from: 'c', to: 't', transfer: T }] } }))
out.legsBlocked = summary(g.buildLayout({ graph: { nodes: [at('s', 600, 200), at('t', 740, 500), at('u', 1040, 500), at('x1', 760, 400), at('x2', 1060, 400)],
  edges: [{ from: 't', to: 's', transfer: T }, { from: 'u', to: 's', transfer: T }, cond('s', 's'), cond('s', 't'), cond('s', 'u')] } }))
out.curveLane = summary(g.buildLayout({ graph: { nodes: [at('s', 600, 200), at('t', 740, 500), at('x', 760, 400), at('a', 0, 400), at('u', 1040, 600)],
  edges: [{ from: 't', to: 's', transfer: T }, { from: 'a', to: 'u', transfer: T }, cond('s', 't')] } }))
// #382 의 Codex 리뷰 P2 — 한 카드의 아래 변에서 옆 아래 카드 다섯으로 루프가 나가고 다리 자리 절반이 이웃 카드(t0)에 막힌다. 자리를 옮기기만 하던 판은 막힌
// 셋을 가운데 다리로 돌려 같은 카드의 길끼리 3쌍 건넜다
const fanIdx = [0, 1, 2, 3, 4]
out.fanBlocked = summary(g.buildLayout({ graph: { nodes: [at('s', 600, 200), ...fanIdx.flatMap((i) => [at(`t${i}`, 740 + 300 * i, 500), at(`x${i}`, 760 + 300 * i, 400)])],
  edges: [...fanIdx.map((i) => ({ from: `t${i}`, to: 's', transfer: T })), cond('s', 's'), ...fanIdx.map((i) => cond('s', `t${i}`))] } }))
// 같은 배치를 루프 열여덟로 — 다리가 설 수 있는 폭(113px)에 8px 간격으로는 다리 15개가 한계라, 루프 열넷이면 셋이 라우터 길이 됐다(#382 의 남은 한계).
// 열여덟(다리 20개)은 6px 로도 다 서지 않아 4px 까지 좁혀야 한다
const crowdIdx = Array.from({ length: 18 }, (_, i) => i)
out.fanCrowded = summary(g.buildLayout({ graph: { nodes: [at('s', 600, 200), ...crowdIdx.flatMap((i) => [at(`t${i}`, 740 + 300 * i, 500), at(`x${i}`, 760 + 300 * i, 400)])],
  edges: [...crowdIdx.map((i) => ({ from: `t${i}`, to: 's', transfer: T })), cond('s', 's'), ...crowdIdx.map((i) => cond('s', `t${i}`))] } }))
// 같은 배치를 루프 서른여섯 · 서른일곱으로 — 4px 로는 다리 29개가 한계라 루프 28개부터 라우터 길이 됐다(#387 의 남은 한계). 3px 이면 다리 38개(루프 36 +
// 제자리 루프 다리 둘)가 선다. 하나 더 많으면 자리를 못 받은 다리의 루프가 가운데 다리로 서서 뒤의 루프 여덟을 떨어뜨렸다
const fanSpec = (n) => ({ graph: { nodes: [at('s', 600, 200), ...Array.from({ length: n }, (_, i) => [at(`t${i}`, 740 + 300 * i, 500), at(`x${i}`, 760 + 300 * i, 400)]).flat()],
  edges: [...Array.from({ length: n }, (_, i) => ({ from: `t${i}`, to: 's', transfer: T })), cond('s', 's'), ...Array.from({ length: n }, (_, i) => cond('s', `t${i}`))] } })
out.fanPacked = summary(g.buildLayout(fanSpec(36)))
out.fanOverflow = summary(g.buildLayout(fanSpec(37)))
// #382 의 Codex 4회차 P2 와 무작위 배치 둘 — 나눈 다리로 폭이 바뀌어 높이 · 통로 여부가 달라지면 다리 자리만 맞추던 판은 루프를 잃었고(spanShift 의 제자리
// 루프, selfPairOuter 의 바깥 제자리 루프), 다른 방식을 검사 없이 받으면 평행한 루프 둘이 3px 거리에 포개지며 건넜다(parallelPair)
const laid = (nodes, edges) => summary(g.buildLayout({ graph: { nodes: nodes.map(([id, x, y]) => at(id, x, y)),
  edges: edges.map(([from, to, loop]) => (loop ? { from, to, max_iterations: 2, transfer: T } : { from, to, transfer: T })) } }, { fitLegacy: false }))
out.spanShift = laid([['a', 200, 0], ['s', 600, 300], ['t', 1000, 300], ['b', 460, 600], ['c', 1000, 100]],
  [['a', 's'], ['s', 't'], ['a', 'b'], ['a', 'c'], ['s', 's', 1], ['t', 's', 1]])
out.selfPairOuter = laid([['n0', 455, 167], ['n1', 766, 102], ['n2', 949, 729], ['n3', 768, 345], ['n4', 216, 554], ['n5', 745, 226], ['n6', 1216, 422], ['n7', 1086, 59]],
  [['n1', 'n0'], ['n2', 'n0'], ['n3', 'n0'], ['n4', 'n0'], ['n5', 'n3'], ['n6', 'n5'], ['n7', 'n5'], ['n2', 'n3', 1], ['n2', 'n2', 1], ['n7', 'n3', 1], ['n1', 'n3', 1], ['n2', 'n2', 1]])
out.parallelPair = laid([['n0', 950, 479], ['n1', 478, 318], ['n2', 605, 724], ['n3', 151, 277], ['n4', 1309, 476]],
  [['n1', 'n0'], ['n2', 'n0'], ['n3', 'n1'], ['n4', 'n2'], ['n2', 'n3', 1], ['n2', 'n4', 1], ['n2', 'n4', 1], ['n2', 'n2', 1], ['n3', 'n0', 1]])

// 같은 두 카드 사이의 정방향 둘 — 둘째는 라우터의 길(곡선은 한 줄로 포개진다)
out.dupes = summary(g.buildLayout({ graph: { nodes: [node('a', 'claude', 'A'), node('b', 'claude', 'B')],
  edges: [{ from: 'a', to: 'b', transfer: T }, { from: 'a', to: 'b', transfer: T }] } }))
// 공유 작업 폴더가 늘 있는 팀 — 그룹 멤버가 차례로 돌면 표지가 없고, 자기 worktree 를 가진 멤버 둘이면 선다
const worktree = (n) => ({ ...n, workspace: { mode: 'worktree' } })
const sharedFolder = (members) => { const s = reference(); s.policy = { max_parallel: 4, workspace: 'required' }; s.graph.nodes = s.graph.nodes.map((n) => (members.includes(n.id) ? worktree(n) : n)); return s }
out.sharedSerial = summary(g.buildLayout(sharedFolder([])))
out.sharedWorktrees = summary(g.buildLayout(sharedFolder(['build_ui', 'build_api'])))
// 폴더를 쓰는 노드 하나와 자기 worktree 노드 하나는 다른 슬롯이다(self.sem · _wt_sem) — max_parallel 1 이어도 함께 돈다
out.sharedMixed = summary(g.buildLayout(sharedFolder(['build_api'])))
const mixedSerial = sharedFolder(['build_api'])
mixedSerial.policy = { max_parallel: 1, workspace: 'required' }
out.sharedMixedSerial = summary(g.buildLayout(mixedSerial))
// 사람 · 함수 노드는 슬롯을 잡지 않는다(_slot) — max_parallel 1 이어도 에이전트 하나와 함께 돈다
const withHuman = reference(undefined, { max_parallel: 1 })
withHuman.graph.nodes = withHuman.graph.nodes.map((n) => (n.id === 'build_api' ? { id: 'build_api', kind: 'human' } : n))
out.serialHuman = summary(g.buildLayout(withHuman))

// 루프 알약의 글
out.labels = [g.loopLabel({ label: 'rework', condition: 'x' }), g.loopLabel({ condition: 'x' }), g.loopLabel({ max_iterations: 2 }), g.loopLabel(null)]

// 머리
const roster = [{ id: 'claude', name: 'Claude Code' }, { id: 'cursor', name: 'Cursor' }]
const head = { graph: { nodes: [node('late', 'claude', 'Late'), node('first', 'cursor', 'First'), node('again', 'claude', 'Again'),
  { id: 'gate', kind: 'human' }, { id: 'fn', kind: 'function', function: { name: 'concat' } }, { id: 'sub', kind: 'org', org_ref: 'x' },
  { id: 'raw', model: { id: 'gpt' } }, { id: 'empty' }],
  edges: [{ from: 'first', to: 'late', transfer: T }, { from: 'late', to: 'again', transfer: T }] } }
out.header = {
  faces: h.headerFaces(head, Object.fromEntries(roster.map((a) => [a.id, a]))).map((a) => (typeof a === 'string' ? a : a.name)),
  status: ['idle', 'running', 'done', 'failed', 'stopped', 'aborted_budget', undefined].map((run) => h.teamStatus({ run })),
  waiting: h.teamStatus({ run: 'running', waiting: true }),
  doneWaiting: h.teamStatus({ run: 'done', waiting: true }),
}

// 코퍼스 — 그래프마다 두 번(같은 입력 같은 출력)
const corpus = JSON.parse(readFileSync(corpusPath, 'utf8'))
out.corpus = corpus.map((c) => {
  const s = { graph: { parallel_groups: [], ...c.graph } }
  const a = summary(g.buildLayout(s, { fitLegacy: !c.editor }))
  const b = summary(g.buildLayout(JSON.parse(JSON.stringify(s)), { fitLegacy: !c.editor }))
  return { name: c.name, same: JSON.stringify(a) === JSON.stringify(b), ...a }
})
process.stdout.write(JSON.stringify(out))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 캔버스 그림은 node 로 부른다")
    return node


def _corpus() -> list[dict]:
    out = []
    for path, graph in iter_tracked_graphs():
        name = path.relative_to(REPO_ROOT).as_posix()
        auto = {**graph, "nodes": [{k: v for k, v in n.items() if k != "position"} for n in graph.get("nodes", [])]}
        out.append({"name": name, "graph": auto})
        if any("position" in n for n in graph.get("nodes", [])):
            out.append({"name": name + "@saved", "graph": graph})
    out += [{"name": g["name"], "graph": g["graph"]} for g in flow_graphs()]
    out += [{"name": g["name"], "graph": {"nodes": g["nodes"], "edges": g["edges"]}} for g in random_parity_graphs(count=300, seed=118, prefix="parity")]
    return out


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = _node()
    tmp = tmp_path_factory.mktemp("canvas-paths")
    corpus_path = tmp / "corpus.json"
    corpus_path.write_text(json.dumps(_corpus()), encoding="utf-8")
    runner = tmp / "scenario.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    proc = subprocess.run([node, str(runner), LIB.as_posix(), str(corpus_path)],
                          capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


# ── 기하 도우미(파이썬이 따로 잰다) ────────────────────────────────────────────────────────────────────────────


def _box(r: dict, pad: float = 0) -> tuple:
    return (r["x"] - pad, r["y"] - pad, r["x"] + r["w"] + pad, r["y"] + r["h"] + pad)


def _inside(pt, box) -> bool:
    return box[0] < pt[0] < box[2] and box[1] < pt[1] < box[3]


def _cubic(points, t: float) -> tuple:
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
    u = 1 - t
    return (u ** 3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * x3,
            u ** 3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y3)


def _line_samples(a, b, step: float = 2.0):
    n = max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / step))
    return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]


def _samples(geom) -> list:
    if geom["shape"] == "curve":
        return [_cubic(geom["points"], k / 256) for k in range(257)]
    pts = geom["points"]
    return [p for a, b in zip(pts, pts[1:]) for p in _line_samples(a, b)]


def _rects(r) -> dict:
    return {x["id"]: x for x in r["rects"]}


def _overlapping(rects: dict) -> bool:
    rs = list(rects.values())
    return any(_box(a)[0] < _box(b)[2] and _box(b)[0] < _box(a)[2] and _box(a)[1] < _box(b)[3] and _box(b)[1] < _box(a)[3]
               for i, a in enumerate(rs) for b in rs[i + 1:])


def _by_id(summary) -> dict:
    return {e["id"]: e for e in summary["edges"]}


def _lanes(summary) -> list:
    return [e for e in summary["edges"] if e["geom"] and e["geom"]["shape"] == "lane"]


def _row_step(a: dict, b: dict) -> float:
    """겹쳐 선 두 둘레 길 사이의 최소 — 둘 다 이름 알약을 달면 알약 높이 + 2, 아니면 LANE_STEP(edgePaths 의 laneStep)."""
    return max(LANE_STEP, LOOP_H + 2) if a["label"] and b["label"] else LANE_STEP


def _shared_rows(lanes: list) -> list:
    """가로로 겹치면서 _row_step 안에 선 둘레 길 쌍(쪽에 상관없이)."""
    out = []
    for i, a in enumerate(lanes):
        for b in lanes[i + 1:]:
            ga, gb = a["geom"], b["geom"]
            ax, bx = sorted([ga["points"][1][0], ga["points"][2][0]]), sorted([gb["points"][1][0], gb["points"][2][0]])
            if ax[1] > bx[0] and bx[1] > ax[0] and abs(ga["points"][1][1] - gb["points"][1][1]) < _row_step(a, b):
                out.append((a["id"], b["id"]))
    return out


# ── 참조 팀 ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_reference_team_reads_left_to_right_with_the_branches_in_their_written_order(result):
    rects = _rects(result["reference"])
    y = {k: v["y"] for k, v in rects.items()}
    x = {k: v["x"] for k, v in rects.items()}
    assert x["plan"] < x["build_ui"] == x["build_api"] < x["verify"] < x["review"]
    assert y["build_ui"] < y["plan"] == y["verify"] == y["review"] < y["build_api"]
    # 두 갈래는 ROW_BAND(300) 만큼 벌어지고 가운데 줄이 그 사이 한가운데다
    assert y["build_api"] - y["build_ui"] == 300
    assert y["plan"] - y["build_ui"] == 150


def test_forward_edges_are_curves_from_card_edge_to_card_edge(result):
    rects = _rects(result["reference"])
    # 끝점의 높이 — 한 변을 둘이 쓰면 가운데에서 위 · 아래로 PORT_PITCH 의 반씩(위쪽 카드로 가는 길이 위), 혼자면 가운데다(D570)
    mid = lambda r: r["y"] + r["h"] / 2  # noqa: E731
    half = PORT_PITCH / 2
    starts = {"e0": mid(rects["plan"]) - half, "e1": mid(rects["plan"]) + half, "e2": mid(rects["build_ui"]),
              "e3": mid(rects["build_api"]), "e4": mid(rects["verify"])}
    ends = {"e0": mid(rects["build_ui"]), "e1": mid(rects["build_api"]), "e2": mid(rects["verify"]) - half,
            "e3": mid(rects["verify"]) + half, "e4": mid(rects["review"])}
    for e in result["reference"]["edges"]:
        if e["kind"] == "loop":
            continue
        g = e["geom"]
        s, t = rects[e["source"]], rects[e["target"]]
        assert g["shape"] == "curve", e["id"]
        p0, c1, c2, p3 = g["points"]
        assert p0 == [s["x"] + s["w"], starts[e["id"]]], e["id"]
        assert p3 == [t["x"], ends[e["id"]]], e["id"]
        # 양 끝을 가로로 나가고 들어온다 — 조절점이 끝점과 같은 높이에, 가로 거리의 가운데에 선다
        assert c1[1] == p0[1] and c2[1] == p3[1], e["id"]
        assert c1[0] == c2[0] == (p0[0] + p3[0]) / 2, e["id"]
        assert result["d"][e["id"]].startswith("M ") and " C " in result["d"][e["id"]], e["id"]


def test_the_retry_loop_runs_under_the_build_api_card_and_the_return_goes_over_the_top(result):
    rects = _rects(result["reference"])
    edges = _by_id(result["reference"])
    retry, back = edges["e5"]["geom"], edges["e6"]["geom"]
    assert (retry["shape"], retry["side"]) == ("lane", "bottom")
    assert (back["shape"], back["side"]) == ("lane", "top")
    v, api, review, plan = rects["verify"], rects["build_api"], rects["review"], rects["plan"]
    # 소스의 아래 변 가운데 → 무리 밖 → 타깃의 아래 변 가운데(화살은 위로 들어간다)
    assert retry["points"][0] == [v["x"] + v["w"] / 2, v["y"] + v["h"]]
    assert retry["points"][-1] == [api["x"] + api["w"] / 2, api["y"] + api["h"]]
    lane_y = retry["points"][1][1]
    assert lane_y > max(r["y"] + r["h"] for r in rects.values())
    assert back["points"][0] == [review["x"] + review["w"] / 2, review["y"]]
    assert back["points"][-1] == [plan["x"] + plan["w"] / 2, plan["y"]]
    assert back["points"][1][1] < min(r["y"] for r in rects.values())
    # 알약 자리는 가로 구간의 가운데, 글은 조건이 있는 되돌림만 `retry`
    assert retry["mid"] == [(retry["points"][1][0] + retry["points"][2][0]) / 2, lane_y]
    assert (edges["e5"]["label"], edges["e6"]["label"]) == ("retry", None)
    assert result["d"]["e5"].startswith("M ") and " Q " in result["d"]["e5"]


def test_the_parallel_badge_sits_on_the_edge_into_the_top_member_of_a_parallel_group(result):
    assert [e["id"] for e in result["reference"]["edges"] if e["parallel"]] == ["e0"]
    # 그룹이 없으면 러너가 갈래를 하나씩 돌린다 — 표지가 없다. 정책이 한 번에 하나여도 없다
    assert [e["id"] for e in result["noGroup"]["edges"] if e["parallel"]] == []
    assert [e["id"] for e in result["serial"]["edges"] if e["parallel"]] == []


def test_each_shape_carries_the_handle_coordinates_xyflow_gives_its_edge(result):
    rects = _rects(result["reference"])
    for e in result["reference"]["edges"]:
        s, t = rects[e["source"]], rects[e["target"]]
        assert e["geom"]["handles"] == [s["x"] + s["w"] + HANDLE_OUT, s["y"] + s["h"] / 2, t["x"] - HANDLE_OUT, t["y"] + t["h"] / 2], e["id"]


# ── 곡선을 못 쓰는 자리 ─────────────────────────────────────────────────────────────────────────────────────────


def test_an_edge_that_skips_a_card_takes_the_router_path_around_it(result):
    rects = _rects(result["skip"])
    edges = _by_id(result["skip"])
    jump = edges["e1"]
    assert jump["geom"]["shape"] == "route"
    box = _box(rects["verification"], CLEAR)
    assert not [p for p in _samples(jump["geom"]) if _inside(p, box)]
    # 끝점은 손잡이 바깥이 아니라 카드 변이다. 위로 돌아가는 건너뛰기가 Research 의 위 끝점 · Synthesis 의 위 끝점을 쓴다 — 곧은 이웃 엣지와 엇갈리지 않는다(D570)
    r, s = rects["research"], rects["synthesis"]
    assert jump["geom"]["points"][0] == [r["x"] + r["w"], r["y"] + r["h"] / 2 - PORT_PITCH / 2]
    assert jump["geom"]["points"][-1] == [s["x"], s["y"] + s["h"] / 2 - PORT_PITCH / 2]
    assert edges["e0"]["geom"]["points"][0] == [r["x"] + r["w"], r["y"] + r["h"] / 2 + PORT_PITCH / 2]
    assert edges["e2"]["geom"]["points"][-1] == [s["x"], s["y"] + s["h"] / 2 + PORT_PITCH / 2]
    assert edges["e0"]["geom"]["shape"] == edges["e2"]["geom"]["shape"] == "curve"


def test_the_auto_layout_leaves_a_free_row_for_an_edge_that_skips_a_layer(result):
    """자동 배치(D641)는 층을 건너뛰는 엣지에 사이 층의 빈 칸(더미)을 남긴다 — Research → Synthesis 가 곧은 줄로 가고 Verification 은 그 아래 칸에 선다.
    그래서 건너뛰는 엣지도 남의 카드를 지나지 않는 곡선이다(옛 배치는 셋을 한 줄에 세워 라우터의 우회 길이었다)."""
    rects = _rects(result["skipAuto"])
    edges = _by_id(result["skipAuto"])
    assert rects["research"]["y"] == rects["synthesis"]["y"] < rects["verification"]["y"]
    assert [edges[i]["geom"]["shape"] for i in ("e0", "e1", "e2")] == ["curve", "curve", "curve"]
    box = _box(rects["verification"], CLEAR)
    assert not [p for p in _samples(edges["e1"]["geom"]) if _inside(p, box)]


def test_lanes_that_overlap_on_one_side_stack_outward_from_the_narrowest(result):
    edges = _by_id(result["nest"])
    lanes = {i: edges[i]["geom"] for i in ("e2", "e3", "e4")}
    assert all(g["shape"] == "lane" for g in lanes.values())
    for side in ("top", "bottom"):
        ys = sorted((abs(g["points"][1][1] - 72), i) for i, g in lanes.items() if g["side"] == side)
        for (d0, _), (d1, _) in zip(ys, ys[1:]):
            assert d1 - d0 >= LANE_STEP
    # 가장 넓은 c → a 는 진입 노드로 돌아가므로 위를 먼저 본다
    assert lanes["e3"]["side"] == "top"


def test_a_self_loop_spreads_its_legs_under_the_card(result):
    rects = _rects(result["self"])
    g = _by_id(result["self"])["e1"]["geom"]
    b = rects["b"]
    cx = b["x"] + b["w"] / 2
    assert g["shape"] == "lane"
    assert [g["points"][0][0], g["points"][-1][0]] == [cx + LOOP_SPREAD, cx - LOOP_SPREAD]


def test_a_loop_whose_legs_would_cross_a_card_on_both_sides_takes_the_router_path(result):
    g = _by_id(result["column"])["e2"]["geom"]
    assert g["shape"] == "route"


# ── 배치 ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_row_step_spreads_few_rows_and_never_goes_under_the_minimum(result):
    assert result["rowSteps"] == [300, 300, 160, 100, 100]


def test_branches_with_the_same_neighbours_keep_their_written_order(result):
    pos = result["fanOrder"]
    assert pos["zeta"]["y"] < pos["alpha"]["y"]


# ── 지금 일감이 흐르는 엣지 ──────────────────────────────────────────────────────────────────────────────────────


def test_active_edges_are_the_ones_that_handed_work_to_a_running_node(result):
    a = result["active"]
    assert a["fanout"] == ["e0", "e1"]
    assert a["oneDone"] == ["e1"]
    assert a["join"] == ["e2", "e3"]
    # 검증이 되돌린 회차는 retry 엣지가 흐른다 — Plan 에서 오는 엣지는 새로 건넨 것이 없다
    assert a["retry"] == ["e5"]
    # 새 인계 없이 다시 시작한 노드(재시도)는 앞의 길을 그대로 쓴다
    assert a["restart"] == ["e1"]
    # 인스턴스(`#`)는 템플릿으로 접힌다
    assert a["instances"] == ["e0"]
    assert a["idle"] == [] and a["none"] == []
    # 펼친 중첩 팀으로 돌아오는 루프(`verify->blk.a`)는 블록의 되돌림 엣지다 — Plan 에서 오는 엣지가 아니다
    assert a["nestedRetry"] == ["e2"]


def test_a_branch_the_router_closed_does_not_flow_and_a_resumed_output_does(result):
    a = result["active"]
    # 라우터 a 가 c 로 가는 조건 엣지를 닫았다 — 러너는 그 입력을 c 에 넘기지 않으니 b 에서 오는 엣지만 흐른다. 열었으면 둘 다
    assert a["pruned"] == ["e1"]
    assert a["taken"] == ["e0", "e1"]
    # 같은 두 노드 사이의 조건 엣지 둘 가운데 하나만 열리면 사건으로는 어느 쪽인지 모른다 — 일감은 b 로 갔으니 둘 다 흐른다. 둘 다 닫혔으면 흐르지 않는다
    assert a["twinOneOpen"] == ["e0", "e1"]
    assert a["twinBothClosed"] == []
    # 루프의 다음 회차가 a 의 두 엣지를 닫고 b 가 c 의 그대로인 출력으로 다시 돌면 c 에서 오는 엣지만 흐른다
    assert a["loopRoundClosed"] == ["e2"]
    # 재개가 되살린 출력은 인계다 — 가지에서 건너뛴 노드는 인계가 없다
    assert a["resumed"] == ["e0"]
    assert a["branchSkipped"] == []


def test_running_nodes_follow_each_instance_and_inner_node_by_its_own_name(result):
    r = result["running"]
    # spawn 인스턴스 하나가 끝나도 다른 인스턴스가 돌면 템플릿은 도는 중이고 리더 → 템플릿 엣지가 흐른다
    assert r["spawnOneLeft"] == ["work"]
    assert r["spawnEdge"] == ["e0"]
    assert r["spawnAllDone"] == []
    assert r["nested"] == ["blk"]
    # 사람을 기다리는 동안은 도는 것으로 세지 않고(카드가 Needs you), 풀리면 다시 센다. 사후 기록이 이긴다
    assert r["waiting"] == []
    assert r["resolved"] == ["plan"]
    assert r["settled"] == []


def test_two_edges_between_the_same_cards_are_parallel_curves(result):
    """같은 두 카드 사이의 정방향 둘은 끝점을 나눠 받아 PORT_PITCH 떨어진 평행한 곡선이다(D570) — 옛 판은 곡선 둘이 한 줄로 포개져 둘째를 라우터 길로 돌렸다."""
    edges = _by_id(result["dupes"])
    a, b = edges["e0"]["geom"], edges["e1"]["geom"]
    assert (a["shape"], b["shape"]) == ("curve", "curve")
    assert b["points"][0][1] - a["points"][0][1] == PORT_PITCH
    assert b["points"][3][1] - a["points"][3][1] == PORT_PITCH


def test_the_badge_counts_the_runner_slots_a_group_can_fill_at_once(result):
    def badges(key):
        return [e["id"] for e in result[key]["edges"] if e["parallel"]]
    # 공유 폴더를 쓰는 노드끼리는 슬롯 하나를 나눠 차례로 돈다 — 자기 worktree 를 가진 멤버 둘이면 함께 돈다
    assert badges("sharedSerial") == []
    assert badges("sharedWorktrees") == ["e0"]
    # 폴더 노드 하나와 worktree 노드 하나는 다른 슬롯이다 — max_parallel 1 이어도 함께 돈다
    assert badges("sharedMixed") == ["e0"]
    assert badges("sharedMixedSerial") == ["e0"]
    # 사람 · 함수 노드는 슬롯을 잡지 않는다 — max_parallel 1 이어도 에이전트와 함께 돈다
    assert badges("serialHuman") == ["e0"]


def test_the_loop_pill_says_the_label_then_retry_for_a_condition_and_nothing_for_a_count(result):
    assert result["labels"] == ["rework", "retry", None, None]


# ── 머리 ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_header_shows_each_agent_once_from_the_left(result):
    h = result["header"]
    assert h["faces"] == ["Cursor", "Claude Code"]


def test_the_header_status_uses_the_run_band_words(result):
    h = result["header"]
    assert h["status"][0] is None and h["status"][-1] is None
    assert [(s["key"], s["label"], s["tone"]) for s in h["status"][1:-1]] == [
        ("running", "Running", "live"), ("done", "Completed", "ok"), ("failed", "Failed", "err"),
        ("stopped", "Stopped", "idle"), ("aborted_budget", "Call cap reached", "err")]
    assert (h["waiting"]["key"], h["waiting"]["label"], h["waiting"]["pulse"]) == ("waiting", "Needs you", True)
    assert h["doneWaiting"]["key"] == "done"
    assert not any(s["pulse"] for s in h["status"][1:-1])


# ── 코퍼스 ──────────────────────────────────────────────────────────────────────────────────────────────────


def _corpus_cases(result):
    return [c for c in result["corpus"] if not _overlapping(_rects(c))]


def test_the_corpus_is_big_enough_to_mean_something(result):
    cases = _corpus_cases(result)
    shapes = [e["geom"]["shape"] for c in cases for e in c["edges"] if e["geom"]]
    assert len(cases) > 400
    assert shapes.count("curve") > 1000 and shapes.count("lane") > 200 and shapes.count("route") > 50


def test_every_drawable_edge_gets_a_shape(result):
    missing = []
    for c in _corpus_cases(result):
        rects = _rects(c)
        for e in c["edges"]:
            if e["source"] in rects and e["target"] in rects and not e["geom"]:
                missing.append(f"{c['name']} {e['id']}")
    assert missing == []


def test_curves_and_lanes_stay_off_the_other_cards(result):
    bad = []
    for c in _corpus_cases(result):
        rects = _rects(c)
        for e in c["edges"]:
            g = e["geom"]
            if not g or g["shape"] == "route":
                continue
            own = {e["source"], e["target"]}
            for rid, r in rects.items():
                if rid in own:
                    continue
                box = _box(r, CLEAR)
                hit = next((p for p in _samples(g) if _inside(p, box)), None)
                if hit:
                    bad.append(f"{c['name']} {e['id']} {g['shape']} crosses {rid} at {[round(v) for v in hit]}")
    assert bad[:20] == []


def _band(r: dict, y: float) -> bool:
    return r["y"] + PORT_INSET - 1e-6 <= y <= r["y"] + r["h"] - PORT_INSET + 1e-6


def test_curves_leave_and_enter_cards_at_their_side_edges(result):
    """곡선은 소스 오른쪽 변에서 나가 타깃 왼쪽 변으로 들고(높이는 위 · 아래 변에서 PORT_INSET 안의 띠), 양 끝을 가로로 나가고 든다."""
    bad = []
    for c in _corpus_cases(result):
        rects = _rects(c)
        for e in c["edges"]:
            g = e["geom"]
            if not g or g["shape"] != "curve":
                continue
            s, t = rects[e["source"]], rects[e["target"]]
            p0, c1, c2, p3 = g["points"]
            if p0[0] != s["x"] + s["w"] or not _band(s, p0[1]) or p3[0] != t["x"] or not _band(t, p3[1]) \
                    or c1[1] != p0[1] or c2[1] != p3[1] or p3[0] <= p0[0]:
                bad.append(f"{c['name']} {e['id']}: {g['points']}")
    assert bad[:20] == []


def _ends(c: dict) -> dict[tuple, list]:
    """카드 변마다 그 변에 닿는 정방향 · 라우터 길의 끝점 높이 — (카드, 'out' | 'in') → [(y, 엣지 id)]. 좁은 이웃(손잡이 바깥끼리 스텁 둘보다 가깝고 위아래로
    겹치거나, 틈이 스텁 최소 둘보다 좁은 카드)이 쓰는 변은 뺀다."""
    rects = _rects(c)
    sides: dict[tuple, list] = {}
    tight: set[tuple] = set()
    for e in c["edges"]:
        g = e["geom"]
        if not g or g["shape"] == "lane":
            continue
        a, z = g["points"][0], g["points"][-1]
        sides.setdefault((e["source"], "out"), []).append((a[1], e["id"]))
        sides.setdefault((e["target"], "in"), []).append((z[1], e["id"]))
        s, t = rects[e["source"]], rects[e["target"]]
        d = g["handles"][2] - g["handles"][0]
        if 0 <= d < 2 * STUB + 1 and (d < 2 * MIN_STUB or (s["y"] < t["y"] + t["h"] and t["y"] < s["y"] + s["h"])):
            tight |= {(e["source"], "out"), (e["target"], "in")}
    return {k: v for k, v in sides.items() if k not in tight}


def test_edges_on_one_card_side_never_share_an_end(result):
    """한 카드 변에 닿는 엣지들의 끝점(화살 끝 · 나가는 점)이 서로 MIN_PITCH 넘게 떨어진다(D570) — 화살촉이 한 점에 쌓이지 않고 나가는 첫 구간이 포개지지 않는다."""
    bad, checked = [], 0
    for c in _corpus_cases(result):
        for (card, side), ys in _ends(c).items():
            ys.sort()
            checked += len(ys) > 1
            bad += [f"{c['name']} {card} {side}: {a} {y0} / {b} {y1}" for (y0, a), (y1, b) in zip(ys, ys[1:]) if y1 - y0 < MIN_PITCH]
    assert checked > 300
    assert bad[:20] == []


def _segments(g: dict) -> list[tuple]:
    """직각 모양(라우터 길 · 둘레 길)의 선분 — (가로?, 좌표, 시작, 끝)."""
    out = []
    for a, b in zip(g["points"], g["points"][1:]):
        if abs(a[1] - b[1]) < 1e-9 and abs(a[0] - b[0]) > 1e-9:
            out.append((True, a[1], min(a[0], b[0]), max(a[0], b[0])))
        elif abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) > 1e-9:
            out.append((False, a[0], min(a[1], b[1]), max(a[1], b[1])))
    return out


def test_orthogonal_edges_never_run_on_top_of_each_other(result):
    """그려진 직각 길(라우터 길 · 둘레 길)끼리 1px 안의 같은 선에서 2px 넘게 함께 달리지 않는다(D570). 옛 캔버스는 출발지나 도착지를 같이 쓰는 엣지를 한 줄기로
    묶어 9노드 22엣지 gauntlet 에서만 4,000px 넘게 포개졌다 — 어느 선이 어디로 가는지 읽을 수 없었다. 건너는 것은 센다지 않는다(직교라 길이가 없다)."""
    bad = []
    for c in _corpus_cases(result):
        segs = [(e["id"], s) for e in c["edges"] if e["geom"] and e["geom"]["shape"] != "curve" for s in _segments(e["geom"])]
        for i, (a, (ha, ca, a0, a1)) in enumerate(segs):
            for b, (hb, cb, b0, b1) in segs[i + 1:]:
                if a != b and ha == hb and abs(ca - cb) < 1 and min(a1, b1) - max(a0, b0) > 2:
                    bad.append(f"{c['name']} {a} / {b} on {'y' if ha else 'x'}={ca:g} for {min(a1, b1) - max(a0, b0):g}px")
    assert bad[:20] == []


def _badge_boxes(c: dict) -> list[tuple]:
    out = []
    for e in c["edges"]:
        g = e["geom"]
        for kind, (x, y) in ((g or {}).get("badges") or {}).items():
            w, h = (round(len(e["label"]) * MONO_CHAR + LOOP_PAD), LOOP_H) if kind == "label" else BADGES[kind]
            out.append((f"{e['id']}:{kind}", (x - w / 2, y - h / 2, x + w / 2, y + h / 2)))
    return out


def test_badges_sit_clear_of_each_other_and_of_the_cards(result):
    """루프 알약 · 승인 알약 · 병렬 표지는 서로 겹치지 않고 카드를 덮지 않는다(D570) — 옛 판은 겹친 둘레 길의 `retry` 알약 둘이 포개졌다(gauntlet 의 아래)."""
    bad, seen = [], 0
    for c in _corpus_cases(result):
        boxes = _badge_boxes(c)
        seen += len(boxes)
        cards = [(rid, _box(r)) for rid, r in _rects(c).items()]
        for i, (a, ba) in enumerate(boxes):
            bad += [f"{c['name']} {a} / {b}" for b, bb in boxes[i + 1:] if ba[0] < bb[2] and bb[0] < ba[2] and ba[1] < bb[3] and bb[1] < ba[3]]
            bad += [f"{c['name']} {a} covers {rid}" for rid, rb in cards if ba[0] < rb[2] and rb[0] < ba[2] and ba[1] < rb[3] and rb[1] < ba[3]]
    assert seen > 100
    assert bad[:20] == []


def test_every_badge_has_a_spot_on_its_own_edge(result):
    """배지는 그 엣지의 모양 위에 선다 — 루프 알약은 둘레 길의 가로 구간 위, 나머지는 길 위의 한 점(곡선은 조각 근사 2px 안). 예외는 길이 짧아 한 엣지의
    배지가 길 위에 다 들지 않을 때 뒤 배지가 먼저 놓인 배지 곁에 붙는 것이다(코퍼스에는 없다 — badgeStacked · badgeJog 가 잰다)."""
    bad = []
    for c in _corpus_cases(result):
        for e in c["edges"]:
            g = e["geom"]
            for kind, (x, y) in ((g or {}).get("badges") or {}).items():
                pts = _samples(g)
                if min(math.hypot(px - x, py - y) for px, py in pts) > 2:
                    bad.append(f"{c['name']} {e['id']} {kind} at {x:g},{y:g} is off its path")
            want = {k for k, on in (("label", e["label"]), ("approval", e.get("approval")), ("parallel", e["parallel"])) if on}
            if g and want != set((g.get("badges") or {}).keys()):
                bad.append(f"{c['name']} {e['id']}: badges {sorted((g.get('badges') or {}).keys())} != {sorted(want)}")
    assert bad[:20] == []


def test_lanes_start_and_end_on_card_tops_or_bottoms_and_run_clear_of_the_cards_they_span(result):
    """둘레 길은 카드의 위 · 아래 변에서 나가고 든다(다리는 왼쪽 · 오른쪽 변에서 LEG_INSET 안 — 한 변에 여럿이면 나눠 선다). 가로 길은 두 카드의 변 너머이고
    그 폭에 걸친 어느 카드의 띠에도 들지 않는다 — 무리 밖이거나, 무리 밖으로는 다리가 남의 카드를 지나는 루프면 카드 줄 사이 통로다(D570)."""
    bad = []
    corridor = 0
    for c in _corpus_cases(result):
        rects = _rects(c)
        for e in c["edges"]:
            g = e["geom"]
            if not g or g["shape"] != "lane":
                continue
            s, t = rects[e["source"]], rects[e["target"]]
            down = g["side"] == "bottom"
            rim = (lambda r: r["y"] + r["h"]) if down else (lambda r: r["y"])
            (sx, sy), (_, y), _, (tx, ty) = g["points"]
            legs_ok = all(r["x"] + min(LEG_INSET, r["w"] / 2 - LOOP_SPREAD) - 1e-6 <= x <= r["x"] + r["w"] - min(LEG_INSET, r["w"] / 2 - LOOP_SPREAD) + 1e-6
                          for r, x in ((s, sx), (t, tx)))
            if sy != rim(s) or ty != rim(t) or not legs_ok:
                bad.append(f"{c['name']} {e['id']}: ends {g['points']}")
            if (down and y <= max(rim(s), rim(t))) or (not down and y >= min(rim(s), rim(t))):
                bad.append(f"{c['name']} {e['id']}: run y={y} is not beyond its own cards")
            lo, hi = min(sx, tx), max(sx, tx)
            spanned = [r for r in rects.values() if not (r["x"] + r["w"] <= lo or r["x"] >= hi)]
            for r in spanned:
                if r["y"] - LANE_CLEAR + 1e-6 < y < r["y"] + r["h"] + LANE_CLEAR - 1e-6 and r["id"] not in (e["source"], e["target"]):
                    bad.append(f"{c['name']} {e['id']}: run y={y} passes within {LANE_CLEAR}px of {r['id']}")
            corridor += any((down and y < r["y"]) or (not down and y > r["y"] + r["h"]) for r in spanned)
    assert corridor > 0, "no lane took a corridor between card rows — the corpus lost the case"
    assert bad[:20] == []


def _leg_crossings(c: dict, pair) -> list[str]:
    """둘레 길 둘에서 한 길의 다리(카드 변에서 가로 길까지의 세로)가 다른 길의 가로 구간을 건너는 자리 — pair(a, b) 가 참인 길 쌍만 잰다."""
    lanes = [e for e in c["edges"] if e["geom"] and e["geom"]["shape"] == "lane"]
    bad = []
    for ea in lanes:
        for eb in lanes:
            if ea is eb or not pair(ea, eb):
                continue
            ga, gb = ea["geom"], eb["geom"]
            (_, _), (b0, y), (b1, _), _ = gb["points"]
            lo, hi = min(b0, b1), max(b0, b1)
            for (x, rim), (_, depth) in ((ga["points"][0], ga["points"][1]), (ga["points"][3], ga["points"][2])):
                if lo + 0.5 < x < hi - 0.5 and min(rim, depth) + 0.5 < y < max(rim, depth) - 0.5:
                    bad.append(f"{c['name']} {ea['id']} leg x={x:g} crosses {eb['id']} at y={y:g}")
    return bad


def _share_a_card(a: dict, b: dict) -> bool:
    return bool({a["source"], a["target"]} & {b["source"], b["target"]})


def _lane_crossings(c: dict) -> list[str]:
    """한 카드를 같은 쪽으로 함께 쓰는 둘레 길끼리의 건넘."""
    return _leg_crossings(c, lambda a, b: a["geom"]["side"] == b["geom"]["side"] and _share_a_card(a, b))


def _stranger_crossings(c: dict) -> list[str]:
    """카드를 함께 쓰지 않는 둘레 길끼리의 건넘(쪽에 상관없이)."""
    return _leg_crossings(c, lambda a, b: not _share_a_card(a, b))


def test_lanes_that_share_a_card_never_cross(result):
    """한 카드의 같은 변에 다리를 둔 둘레 길끼리는 건너지 않는다 — 깊은 길의 다리가 얕은 길의 가로 구간 안에 서지 않는다(D570 의 다리 차례). 나눈 다리가 남의
    카드를 지나면 그 변의 자리 전체를 차례 그대로 옮기고 좁힌다 — 한 루프만 가운데 다리로 돌아가 차례가 섞이면 건넜다(Codex 1회차 P2, legsBlocked: s → t 가
    가운데로 돌아가고 s → u 의 다리가 그 가로 구간을 지났다). 카드를 함께 쓰지 않는 길끼리는 아래 시험이 잰다."""
    bad = [x for c in _corpus_cases(result) for x in _lane_crossings(c)]
    assert bad[:20] == []
    case = {"name": "legsBlocked", **result["legsBlocked"]}
    assert len([e for e in case["edges"] if e["geom"] and e["geom"]["shape"] == "lane"]) == 3
    assert _lane_crossings(case) == []


def test_a_lane_crossing_a_lane_on_other_cards_moves_to_the_other_side(result):
    """다리를 나눠도 풀리지 않게 건너는 둘레 길은 반대쪽(무리 밖 · 통로 중 값이 싼 것)에 놓아 보고 건너는 수가 줄면 옮긴다(D570). flipAfterGap 의 좁은 루프
    n1 → n2 는 아래 무리 밖(y=410)에서 두 다리가 넓은 루프 s → t 의 통로 길(y=390)을 건넜고 이제 위로 간다. flipFacing 의 l1 → l2 는 위(y=420)에서 두 다리가
    맞은편 통로 길(y=440)을 건넜고 이제 아래로 간다. 반대쪽이 막혔으면 그대로다(laneAfterGap · facingBehindGap — 막는 카드만 다르다).
    코퍼스(자동 배치)에는 여섯 쌍이 남는다. D552 의 배치에서는 parity-194 의 한 쌍(가운데 줄 n2 → n0 의 아래 길 다리가 n1 → n7 의 길을 건넘)이었고, D641 의
    층 배열이 건너뛰는 엣지에 빈 칸을 남기며 카드를 위아래로 옮기자 다른 루프 길들이 맞물렸다 — 예: flow-156 은 n0 → n2 가 곧게 가고 n1 이 한 칸 내려가,
    진입으로 돌아가는 n3 → n0 의 위 길을 n5 → n1 의 다리가 건넌다(옛 배치는 n3 → n0 이 아래였다). 엣지 전체의 교차는 D641 에서 크게 줄었고
    (tests/governance/test_edge_routing.py 의 test_the_layout_crosses_fewer_edges_than_the_d552_layout 가 숫자로 잠근다), 이 목록은 둘레 길끼리의 남은 건넘을
    그대로 적어 둔다 — 늘거나 바뀌면 이 시험이 알린다. 옮기기는 반대쪽의 무리 밖과 첫 통로만 본다."""
    for name, narrow, side in (("flipAfterGap", ("n1", "n2"), "top"), ("flipFacing", ("l1", "l2"), "bottom")):
        case = {"name": name, **result[name]}
        lanes = {(e["source"], e["target"]): e["geom"]["side"] for e in _lanes(case)}
        assert (lanes.get(("s", "t")), lanes.get(narrow)) == ("bottom", side), (name, lanes)
        assert _stranger_crossings(case) == []
    for name in ("laneAfterGap", "facingBehindGap"):
        assert len(_stranger_crossings({"name": name, **result[name]})) == 2, name
    assert [x for c in _corpus_cases(result) for x in _stranger_crossings(c)] == [
        "flow-32 e13 leg x=1756 crosses e14 at y=92", "flow-156 e6 leg x=556 crosses e7 at y=172", "parity-137 e5 leg x=544 crosses e12 at y=12",
        "parity-137 e24 leg x=1368 crosses e2 at y=732", "parity-165 e17 leg x=944 crosses e15 at y=296", "parity-194 e7 leg x=556 crosses e21 at y=162"]


def test_a_move_never_adds_a_crossing_with_a_loop_on_the_same_card(result):
    """옮길지는 다리를 나눠도 풀리지 않는 건넘을 모두 세어 정한다 — 다른 카드의 길과, 맞은편에 선 같은 카드의 길(D570). moveSharedCard 의 a → b 는 위에서
    c → d 의 다리에 건너지만, 아래 통로(y=238)로 옮기면 a → z 의 긴 다리(x=366)를 건넌다. 카드를 함께 쓰지 않는 길만 세던 옮기기는 그리로 옮겨, 같은 카드의
    둘레 길끼리 건너게 했다(#392 Codex 1회차 P2). 같은 그래프 오른쪽의 n1 → n2 는 옮겨야 덜 건너는 루프라, 마지막 견주기는 두 옮김을 함께 받았다. 이제
    a → b 는 위에 남고(dev 와 같은 모양) n1 → n2 만 옮긴다."""
    case = {"name": "moveSharedCard", **result["moveSharedCard"]}
    lanes = {(e["source"], e["target"]): e["geom"]["side"] for e in _lanes(case)}
    assert lanes == {("a", "z"): "top", ("a", "b"): "top", ("c", "d"): "top", ("s", "t"): "bottom", ("n1", "n2"): "top"}, lanes
    assert _leg_crossings(case, _share_a_card) == []


def test_a_move_that_costs_a_lane_is_undone(result):
    """옮김은 첫 배치의 모양(가운데 다리, 나중에 놓일 길까지 본 높이)으로 재므로, 마지막 배치를 옮기지 않은 판과 다시 견줘 둘레 길을 잃지 않고 실제로 덜
    건널 때만 옮긴 판을 쓴다(D570). moveKeepsLanes 에서 n1_0 → n1_3 을 위로 옮기면 덜 건너지만 n1_0 → n2_3 이 라우터 길로 떨어진다 — 둘레 길 다섯이
    그대로다."""
    case = {"name": "moveKeepsLanes", **result["moveKeepsLanes"]}
    lanes = {(e["source"], e["target"]): e["geom"]["side"] for e in _lanes(case)}
    assert len(lanes) == 5 and lanes.get(("n1_0", "n2_3")) == "top", lanes


def test_loops_on_one_card_facing_each_other_count_each_others_legs(result):
    """길의 값은 먼저 놓인 길을 쪽에 상관없이 다 보고, 새 길의 다리가 그 가로 구간을 건너든 그 다리가 새 길의 가로 구간을 건너든 crossLane 을 더한다(D570).
    sharedCardFacing 에서 n1_0 → n2_1 의 위 길 다리가 아래 줄에서 길게 올라와, n1_0 → n1_2 를 아래에 두면 그 가로 구간을 지난다. 같은 쪽 길의 제 다리만
    세던 값은 n1_0 → n1_2 를 아래에 두었고, 옮기기가 대신 n1_0 → n2_1 을 아래로 보내면 둘레 길 둘을 잃어 그 판은 버려졌다 — 둘이 건넌 채 남았다."""
    case = {"name": "sharedCardFacing", **result["sharedCardFacing"]}
    lanes = {(e["source"], e["target"]): e["geom"]["side"] for e in _lanes(case)}
    assert (len(_lanes(case)), lanes.get(("n1_0", "n1_2")), lanes.get(("n1_0", "n2_1"))) == (4, "top", "top"), lanes
    assert _leg_crossings(case, lambda a, b: True) == []


def test_loops_fanning_out_past_a_blocking_card_keep_their_order(result):
    """한 변의 다리 자리가 이웃 카드에 막히면 차례를 지킨 채 자리를 옮기고 간격을 좁혀 비어 있는 폭에 모두 세운다(D570) — 막힌 루프를 가운데 다리로 돌리던 판은
    루프 다섯이 막힌 쪽으로 나갈 때 같은 카드의 길끼리 3쌍 건넜다(#382 의 Codex 리뷰 P2)."""
    case = {"name": "fanBlocked", **result["fanBlocked"]}
    lanes = [e for e in case["edges"] if e["geom"] and e["geom"]["shape"] == "lane"]
    assert len(lanes) == 6, [(e["source"], e["target"], e["geom"] and e["geom"]["shape"]) for e in case["edges"]]
    assert _lane_crossings(case) == []
    legs = sorted([e["geom"]["points"][0][0] for e in lanes if e["source"] == "s"] + [e["geom"]["points"][-1][0] for e in lanes if e["target"] == "s"])
    assert len(legs) == 7 and all(b - a >= MIN_PITCH for a, b in zip(legs, legs[1:])), legs


def test_a_crowded_card_side_narrows_its_legs_before_giving_up_a_lane(result):
    """막힌 변에 다리가 많으면 간격을 8px 아래(6 · 4px)로도 좁혀 모두 세운다(D570) — 8px 에서 멈추던 판은 루프 열넷이 나가는 변에서 셋을 라우터 길로
    보냈다(#382 의 남은 한계). 루프 열여덟은 4px 이 있어야 다 선다(#387 Codex 1회차 P3 — 열넷은 6px 로 서서 4px 를 지키지 못했다)."""
    case = {"name": "fanCrowded", **result["fanCrowded"]}
    lanes = _lanes(case)
    assert len(lanes) == 19, [(e["source"], e["target"], e["geom"] and e["geom"]["shape"]) for e in case["edges"]]
    assert _lane_crossings(case) == [] and _shared_rows(lanes) == []
    legs = sorted([e["geom"]["points"][0][0] for e in lanes if e["source"] == "s"] + [e["geom"]["points"][-1][0] for e in lanes if e["target"] == "s"])
    assert len(legs) == 20 and all(b - a >= MIN_PITCH for a, b in zip(legs, legs[1:])), legs


def test_a_full_card_side_packs_legs_3px_apart_and_routes_only_the_overflow(result):
    """막힌 변의 다리는 3px 까지 좁힌다(D570) — 한 변의 다리끼리 부딪치지 않는 가장 좁은 간격이다(clashes). 4px 에서 멈추던 판은 다리가 설 수 있는 폭(113px)에
    다리 29개가 한계라 루프 28개부터 라우터 길이 됐다(#387 의 남은 한계). 3px 이면 다리 38개(루프 36 + 제자리 루프 다리 둘)가 선다. 그보다 많으면 자리를 못
    받은 다리의 루프만 라우터 길이다 — 그 루프가 가운데 다리로 서던 판은 다른 다리들 사이에 서서 루프 여덟을 떨어뜨렸다."""
    packed = {"name": "fanPacked", **result["fanPacked"]}
    lanes = _lanes(packed)
    assert len(lanes) == 37, [(e["source"], e["target"], e["geom"] and e["geom"]["shape"]) for e in packed["edges"] if e["kind"] == "loop"]
    assert _lane_crossings(packed) == [] and _shared_rows(lanes) == []
    legs = sorted([e["geom"]["points"][0][0] for e in lanes if e["source"] == "s"] + [e["geom"]["points"][-1][0] for e in lanes if e["target"] == "s"])
    assert len(legs) == 38 and all(b - a >= MIN_PITCH for a, b in zip(legs, legs[1:])), legs
    over = {"name": "fanOverflow", **result["fanOverflow"]}
    routed = [(e["source"], e["target"]) for e in over["edges"] if e["kind"] == "loop" and e["geom"]["shape"] != "lane"]
    assert (len(_lanes(over)), len(routed)) == (37, 1), routed
    assert _lane_crossings(over) == [] and _shared_rows(_lanes(over)) == []


def test_loops_keep_their_lanes_when_fitted_legs_change_the_level(result):
    """나눈 다리로 폭이 바뀌면 그 폭에 드는 카드가 달라져 높이와 통로 여부가 바뀐다 — 마지막 배치는 다른 방식 · 가운데 다리도 보되 먼저 놓인 길과 부딪치지
    않는 것만 받고, 다 막히면 그 높이로 다리를 다시 맞춘다(D570). 다리 자리만 맞추던 판은 spanShift 의 제자리 루프와 selfPairOuter 의 바깥 제자리 루프를
    라우터 길로 잃었고(#382 4회차 P2), 다른 방식을 검사 없이 받으면 parallelPair 의 평행한 루프 둘이 3px 거리에 포개지며 건넜다."""
    expected = {"spanShift": {"e4", "e5"}, "selfPairOuter": {"e8", "e11"}, "parallelPair": {"e5", "e6", "e7"}}
    for name, want in expected.items():
        case = {"name": name, **result[name]}
        lanes = _lanes(case)
        assert want <= {e["id"] for e in lanes}, (name, sorted(e["id"] for e in lanes))
        assert _lane_crossings(case) == [], name
        assert _shared_rows(lanes) == [], name
        legs: dict[tuple, list] = {}
        for e in lanes:
            legs.setdefault((e["source"], e["geom"]["side"]), []).append(e["geom"]["points"][0][0])
            legs.setdefault((e["target"], e["geom"]["side"]), []).append(e["geom"]["points"][-1][0])
        for key, xs in legs.items():
            xs.sort()
            assert all(b - a >= MIN_PITCH for a, b in zip(xs, xs[1:])), (name, key, xs)


def test_two_badges_on_one_short_edge_do_not_overlap(result):
    """짧은 게이트 엣지가 병렬 그룹으로도 들면 승인 알약과 병렬 표지가 한 엣지에 둘이다 — 비율 몇 자리가 모두 닿으면 길 전체에서 다시 찾아 겹치지 않는다(Codex 1회차 P2)."""
    e0 = _by_id(result["badgeShort"])["e0"]
    spots = e0["geom"]["badges"]
    assert set(spots) == {"approval", "parallel"}
    (ax, ay), (px, py) = spots["approval"], spots["parallel"]
    aw, ah = BADGES["approval"]
    pw, ph = BADGES["parallel"]
    assert abs(ax - px) >= (aw + pw) / 2 or abs(ay - py) >= (ah + ph) / 2, spots


def test_an_earlier_badge_moves_aside_when_the_next_one_on_its_edge_has_no_room(result):
    """같은 엣지의 뒤 배지가 설 자리가 없으면 먼저 놓인 배지와 함께 길 위 자리를 다시 고른다(D570) — 카드 사이 53px 인 게이트 엣지에서 승인 알약이 가운데에
    남아 병렬 표지가 그 위에 겹쳤다(64px 이하, #382 의 남은 한계). 함께 고르는 2px 후보가 끝자리를 빠뜨리던 판도 53px 에서 겹쳤다(#387 Codex 1회차 P2).
    둘 다 길 위에 있고 카드에 닿지 않는 것도 본다."""
    sc = result["badgeTight"]
    e0 = _by_id(sc)["e0"]
    spots = e0["geom"]["badges"]
    assert set(spots) == {"approval", "parallel"}
    boxes = {k: (x - BADGES[k][0] / 2, y - BADGES[k][1] / 2, x + BADGES[k][0] / 2, y + BADGES[k][1] / 2) for k, (x, y) in spots.items()}
    (a0, a1, a2, a3), (p0, p1, p2, p3) = boxes["approval"], boxes["parallel"]
    assert a2 + 2 <= p0 or p2 + 2 <= a0 or a3 + 2 <= p1 or p3 + 2 <= a1, spots
    pts = _samples(e0["geom"])
    for x, y in spots.values():
        assert min(math.hypot(px - x, py - y) for px, py in pts) <= 2, (x, y)
    for b in boxes.values():
        assert not any(_box(r, 2)[0] < b[2] and b[0] < _box(r, 2)[2] and _box(r, 2)[1] < b[3] and b[1] < _box(r, 2)[3] for r in sc["rects"]), b


def _apart(a: tuple, b: tuple, gap: float = 2) -> bool:
    return a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1]


def test_a_badge_stacks_beside_its_edge_partner_when_the_path_is_too_short(result):
    """길이 짧아 한 엣지의 두 배지와 끝 여유가 길 위에 다 들지 않으면(카드 사이 51px 아래) 뒤 배지가 먼저 놓인 배지 곁, 길에 수직인 쪽에 붙는다(D570).
    badgeStacked(카드 사이 40px)는 병렬 표지가 승인 알약에 포개지던 자리다(#387 의 남은 한계). badgeJog 는 라우터 길이 알약 아래에서 9px 꺾인다 — 가장
    가까운 선분만 보면 그 세로 선분을 읽어 카드 쪽에 붙여 보다 포갰다. 병렬 표지는 알약과 2px 넘게 떨어지고 카드에 닿지 않는다(badgeJog 의 알약은 카드
    사이 23px 에 22px 라 카드에 걸친다 — 그 자리는 재지 않는다)."""
    for name in ("badgeStacked", "badgeJog"):
        sc = result[name]
        spots = _by_id(sc)["e0"]["geom"]["badges"]
        assert set(spots) == {"approval", "parallel"}, name
        boxes = {k: (x - BADGES[k][0] / 2, y - BADGES[k][1] / 2, x + BADGES[k][0] / 2, y + BADGES[k][1] / 2) for k, (x, y) in spots.items()}
        assert _apart(boxes["approval"], boxes["parallel"]) and spots["approval"][0] == spots["parallel"][0], (name, spots)
        assert all(_apart(boxes["parallel"], _box(r), 2) for r in sc["rects"]), (name, spots)


def test_a_badge_blocked_by_another_edges_badge_moves_it_aside(result):
    """배지가 설 자리를 다른 엣지의 먼저 놓인 배지가 막으면 그 배지와 함께 다시 고른다(D570) — badgeOtherEdge 의 b → c 는 카드 사이 31px 라 승인 알약 자리가
    가운데 하나뿐이고, a → d 의 가파른 곡선에 먼저 놓인 알약이 그 자리에 3px 겹쳤다(같은 엣지의 배지만 함께 고르던 판, #387 의 남은 한계). 이제 a → d 의
    알약이 제 곡선 위에서 비켜서고, 둘 다 제 길 위에 있다."""
    sc = {"name": "badgeOtherEdge", **result["badgeOtherEdge"]}
    (_, a), (_, b) = _badge_boxes(sc)
    assert _apart(a, b), (a, b)
    for e in sc["edges"]:
        x, y = e["geom"]["badges"]["approval"]
        assert min(math.hypot(px - x, py - y) for px, py in _samples(e["geom"])) <= 2, (e["id"], x, y)


def test_many_gated_edges_between_two_cards_still_lay_out_at_once(result):
    """함께 다시 고르는 무리는 다른 엣지의 배지를 여섯까지만 들이고, 조합 찾기는 걸음 한도에서 멈춘다(D570) — 같은 두 카드 사이의 승인 엣지 스물에서 막는
    알약을 모두 들이던 판은 25초 넘게 돌았다(#392 Codex 1회차 P1). 시간 한도는 넉넉히 3초다(이 PC 에서 0.2초 아래). 알약은 카드 사이 200px 에 스물이라
    다 비켜서지 못하고 4쌍이 포갠다 — 무리를 셋까지로 줄이면 18쌍이었다."""
    sc = result["approvalBundle"]
    assert sc["ms"] < 3000, sc["ms"]
    boxes = [b for _, b in _badge_boxes({"name": "approvalBundle", **sc})]
    assert len(boxes) == 20
    assert sum(1 for i, a in enumerate(boxes) for b in boxes[i + 1:] if not _apart(a, b, 0)) <= 4


def test_a_stacked_badge_keeps_clear_of_the_arrowhead_and_the_handle(result):
    """먼저 놓인 배지 곁에 붙이는 자리는 길 끝의 7px 꺾쇠 둘레(8px)와 시작의 손잡이 둘레(handleOut 4px)를 피한다(D570) — badgeArrow 의 a → b 에서 승인 알약
    위에 붙인 병렬 표지가 끝점 (250, 20)의 꺾쇠를 덮었다(#392 Codex 1회차 P2). 이제 아래에 붙고, 알약 · 카드와도 2px 넘게 떨어진다."""
    sc = result["badgeArrow"]
    g = _by_id(sc)["e0"]["geom"]
    (x0, y0), (x1, y1) = g["points"][0], g["points"][-1]
    boxes = {k: (x - BADGES[k][0] / 2, y - BADGES[k][1] / 2, x + BADGES[k][0] / 2, y + BADGES[k][1] / 2) for k, (x, y) in g["badges"].items()}
    par = boxes["parallel"]
    assert _apart(par, (x1 - 8, y1 - 8, x1 + 8, y1 + 8), 0) and _apart(par, (x0 - 4, y0 - 4, x0 + 4, y0 + 4), 0), g["badges"]
    assert _apart(par, boxes["approval"]) and all(_apart(par, _box(r)) for r in sc["rects"]), g["badges"]


def test_a_clear_badge_spot_beats_a_colliding_one_however_many_lines_cross_it(result):
    """카드나 다른 배지에 닿지 않는 자리는 남의 선이 몇 개 지나든 닿는 자리보다 낫다(D570) — 엣지의 가운데 자리들을 카드가 덮고 나머지 자리마다 남의 선
    101 개가 지나면, 닿음 1000 · 선 하나 10 으로 매기던 판은 카드 위에 승인 알약을 세웠다(#382 의 남은 한계)."""
    sc = result["badgeCrowd"]
    x, y = sc["approval"]
    w, h = BADGES["approval"]
    c = _box(next(r for r in sc["rects"] if r["id"] == "C"), 2)
    assert not (x - w / 2 < c[2] and c[0] < x + w / 2 and y - h / 2 < c[3] and c[1] < y + h / 2), (x, y)


def test_cards_one_above_the_other_still_spread_their_ends(result):
    """손잡이 바깥끼리 좁아도 위아래로 떨어진 카드는 좁은 이웃이 아니다 — 받는 변의 끝점 셋이 나뉜다(Codex 1회차 P2: 세 화살이 [600,332] 한 점에 섰다)."""
    ends = sorted(e["geom"]["points"][-1][1] for e in result["tightTall"]["edges"])
    assert len(ends) == 3 and all(b - a >= MIN_PITCH for a, b in zip(ends, ends[1:])), ends


def test_a_curve_never_crosses_a_loop_lane_its_route_avoids(result):
    """곡선 고르기는 먼저 놓인 둘레 길도 그려진 선으로 본다 — a → u 의 곡선이 s → t 둘레 길의 다리와 가로 구간을 건넜고 그 직각 길은 피했다(Codex 1회차 P2)."""
    edges = _by_id(result["curveLane"])
    lane = edges["e2"]["geom"]
    assert lane["shape"] == "lane"
    au = edges["e1"]["geom"]
    pts = _samples(au)
    hits = [p for p in pts for (x0, y0), (x1, y1) in zip(lane["points"], lane["points"][1:])
            if (abs(x0 - x1) < 1e-9 and min(y0, y1) < p[1] < max(y0, y1) and abs(p[0] - x0) < 1)
            or (abs(y0 - y1) < 1e-9 and min(x0, x1) < p[0] < max(x0, x1) and abs(p[1] - y0) < 1)]
    assert hits == [], f"{au['shape']} a->u touches the lane at {hits[:3]}"


def test_lane_legs_on_one_card_side_stand_apart(result):
    """한 카드의 위(아래) 변에 선 둘레 길의 다리들은 서로 떨어져 선다(D570) — 옛 판은 같은 변의 루프 둘이 가운데 한 점에서 나가 다리가 포개졌다."""
    bad = []
    for c in _corpus_cases(result):
        legs: dict[tuple, list] = {}
        for e in c["edges"]:
            g = e["geom"]
            if not g or g["shape"] != "lane":
                continue
            legs.setdefault((e["source"], g["side"]), []).append((g["points"][0][0], e["id"]))
            legs.setdefault((e["target"], g["side"]), []).append((g["points"][-1][0], e["id"]))
        for (card, side), xs in legs.items():
            xs.sort()
            bad += [f"{c['name']} {card} {side}: {a} {x0} / {b} {x1}" for (x0, a), (x1, b) in zip(xs, xs[1:]) if x1 - x0 < MIN_PITCH]
    assert bad[:20] == []


def test_lanes_that_overlap_never_share_a_row(result):
    """가로로 겹치는 둘레 길은 쪽에 상관없이 한 줄(laneStep, 둘 다 알약이면 알약 높이 + 2 안)에 서지 않는다 — 두 카드 줄 사이에서는 위 줄의 아래 길과
    아래 줄의 위 길이 한 틈을 쓴다."""
    bad = [f"{c['name']} {a} / {b}" for c in _corpus_cases(result) for a, b in _shared_rows(_lanes(c))]
    assert bad[:20] == []


def test_a_corridor_lane_stands_outside_a_narrower_lane_that_uses_the_same_gap(result):
    """카드 줄 사이 통로를 도는 넓은 루프는 같은 틈을 무리 밖으로 쓰는 좁은 루프의 가로 길과 한 줄에 서지 않고 그 바깥에 선다(D570) — 안쪽에 서면 좁은
    루프의 다리가 넓은 길을 건넌다. 통로 높이를 고를 때 먼저 놓인 통로 길만 밀어내던 판은 둘을 같은 높이에 400px 포갰다(Bugbot, #374 병합 뒤).
    코퍼스에는 이 꼴이 없어 위 시험이 잡지 못했다."""
    sc = result["corridorShare"]
    rects = _rects(sc)
    lanes = {(e["source"], e["target"]): e["geom"] for e in sc["edges"] if e["geom"] and e["geom"]["shape"] == "lane"}
    wide, narrow = lanes[("s", "t")], lanes[("n1", "n2")]
    assert wide["side"] == narrow["side"]
    down = wide["side"] == "bottom"
    wy, ny = wide["points"][1][1], narrow["points"][1][1]
    row = rects["s"]
    gap = (row["y"] + row["h"], rects["b1"]["y"]) if down else (rects["a1"]["y"] + rects["a1"]["h"], row["y"])
    assert gap[0] < wy < gap[1], f"the wide loop no longer runs in the corridor: y={wy}, gap={gap}"
    assert abs(wy - ny) >= LANE_STEP, (wy, ny)
    assert (wy > ny) if down else (wy < ny), (wy, ny)


def test_loops_of_two_card_rows_take_their_own_sides_of_the_gap_between_them(result):
    """두 카드 줄 사이 한 틈을 위 줄의 아래 길과 아래 줄의 위 길이 함께 쓰면 둘은 한 줄에 서지 않고 저마다 제 줄 쪽에 선다(D570) — 위 줄의 길이 위,
    아래 줄의 길이 아래라야 한쪽 다리가 다른 쪽 가로 구간에 닿지 않는다. 쪽마다 따로 밀어내던 판은 둘을 y=392 에 1600px 포갰다(#384 의 Codex 리뷰).
    코퍼스에는 이 꼴이 없어 위 시험이 잡지 못했다."""
    sc = result["facingLanes"]
    rects = _rects(sc)
    lanes = {(e["source"], e["target"]): e for e in _lanes(sc)}
    upper, lower = lanes[("u0", "u2")], lanes[("l0", "l2")]
    assert (upper["geom"]["side"], lower["geom"]["side"]) == ("bottom", "top")
    gap = (rects["u0"]["y"] + rects["u0"]["h"], rects["l0"]["y"])
    uy, ly = upper["geom"]["points"][1][1], lower["geom"]["points"][1][1]
    assert gap[0] < uy and uy + _row_step(upper, lower) <= ly and ly < gap[1], (gap, uy, ly)


def test_a_corridor_lane_never_stands_past_a_facing_lane_at_the_start_of_its_gap(result):
    """맞은편 줄의 길이 통로의 앞 끝(같은 줄 카드 띠 바로 너머)에 서도 통로 길은 그 너머에 서지 않는다 — 그 틈을 못 쓰면 다른 자리를 찾는다(D570). 아래 줄의
    좁은 루프가 틈을 무리 밖으로 써서 위 줄 변 8px 아래에 서면, 넓은 루프는 그 틈 밖에 둘레 길을 낸다. 쪽마다 따로 보던 판은 넓은 길을 그 10px 아래에 세워
    좁은 길의 다리를 건넜고, 맞은편 길을 통로 안에서만 보면 넓은 루프가 라우터 길로 떨어졌다."""
    sc = result["facingOutside"]
    rects = _rects(sc)
    lanes = {(e["source"], e["target"]): e for e in _lanes(sc)}
    wide, narrow = lanes[("s", "t")], lanes[("l1", "l2")]
    gap = (rects["s"]["y"] + rects["s"]["h"], rects["l1"]["y"])
    wy, ny = wide["geom"]["points"][1][1], narrow["geom"]["points"][1][1]
    assert narrow["geom"]["side"] == "top" and gap[0] < ny < gap[1], (gap, narrow["geom"]["points"])
    assert not gap[0] < wy < gap[1], (gap, wide["geom"]["side"], wy)
    assert abs(wy - ny) >= _row_step(wide, narrow), (wy, ny)


def test_a_corridor_lane_squeezed_by_a_facing_lane_takes_the_nearest_height_that_fits(result):
    """맞은편 길이 첫 틈을 줄여 그 가운데가 최소 높이(변에서 laneClear + 4)보다 가까우면 통로 길은 최소 높이에 선다 — 그 높이가 맞은편 길의 한 칸 안쪽이면
    쓸 수 있는 자리다(D570). 줄인 틈의 가운데만 보던 판은 그 틈을 버려 넓은 루프를 라우터 길로 보냈다(#384 Codex 2회차 P2)."""
    sc = result["facingFirstGap"]
    rects = _rects(sc)
    lanes = {(e["source"], e["target"]): e for e in _lanes(sc)}
    wide, narrow = lanes[("s", "t")], lanes[("l1", "l2")]
    assert (wide["geom"]["side"], narrow["geom"]["side"]) == ("bottom", "top")
    gap = (rects["s"]["y"] + rects["s"]["h"], rects["l1"]["y"])
    wy, ny = wide["geom"]["points"][1][1], narrow["geom"]["points"][1][1]
    assert gap[0] + LANE_CLEAR + 4 <= wy and wy + _row_step(wide, narrow) <= ny < gap[1], (gap, wy, ny)


def test_labeled_lanes_on_opposite_sides_keep_the_pill_gap(result):
    """알약 단 두 둘레 길은 맞은편끼리도 알약 높이 + 2 이상 떨어진다(D570). 마지막 배치가 맞은편 길을 laneStep(16px)으로만 재던 판은 넓은 루프의 아래 길을
    제자리 루프의 위 길에서 18px 에 세웠고, 그 길이 제자리 루프의 두 다리를 건넜다(#384 Codex 2회차 P2). 넓은 루프는 다른 자리가 없어 라우터 길이다."""
    lanes = _lanes(result["facingLabels"])
    assert ("self", "self") in {(e["source"], e["target"]) for e in lanes}
    assert _shared_rows(lanes) == []


def test_a_corridor_lane_steps_past_a_lane_just_before_its_gap(result):
    """통로 시작 바로 앞(한 칸 안)에 선 같은 쪽 길도 통로 길을 바깥으로 민다(D570) — 같은 쪽 좁은 루프의 무리 밖 길이 넓은 루프 통로의 시작점 6px 앞에 서면
    넓은 길은 그 알약 간격(20px) 바깥에 선다. 통로 안의 길만 밀던 판은 18px 에 세웠고, 알약 간격으로 재는 마지막 검사가 그것을 라우터 길로 보냈다
    (#384 Codex 3회차 P2)."""
    lanes = {(e["source"], e["target"]): e for e in _lanes(result["laneBeforeGap"])}
    wide, narrow = lanes[("s", "t")], lanes[("n1", "n2")]
    assert (wide["geom"]["side"], narrow["geom"]["side"]) == ("bottom", "bottom")
    wy, ny = wide["geom"]["points"][1][1], narrow["geom"]["points"][1][1]
    assert wy >= ny + _row_step(wide, narrow), (wy, ny)


def test_a_corridor_lane_keeps_the_pill_gap_from_every_nearby_lane(result):
    """통로 높이는 가로로 겹치는 먼저 놓인 길을 쪽에 상관없이 모두 보고 한 칸(알약이면 20px) 떨어진다(D570) — 통로 끝 바로 뒤의 같은 쪽 길에는 그 안쪽에,
    앞 카드 띠보다 앞의 맞은편 길에는 그 바깥에 선다. 한쪽만 보던 판은 19 · 17px 자리를 골라 마지막 알약 간격 검사에 걸렸고 넓은 루프가 라우터 길이 됐다
    (#384 Codex 4회차 P2 둘)."""
    for name, narrow_key, side, wide_inside in (("laneAfterGap", ("n1", "n2"), "bottom", True), ("facingBehindGap", ("l1", "l2"), "top", False)):
        lanes = {(e["source"], e["target"]): e for e in _lanes(result[name])}
        assert ("s", "t") in lanes, (name, sorted(lanes))
        wide, narrow = lanes[("s", "t")], lanes[narrow_key]
        assert (wide["geom"]["side"], narrow["geom"]["side"]) == ("bottom", side), name
        wy, ny = wide["geom"]["points"][1][1], narrow["geom"]["points"][1][1]
        assert (ny - wy if wide_inside else wy - ny) >= _row_step(wide, narrow), (name, wy, ny)
        assert _shared_rows(_lanes(result[name])) == [], name


def test_an_outside_lane_stays_inside_a_facing_lane_past_the_card_band(result):
    """무리 밖 높이도 가로로 겹치는 먼저 놓인 길을 쪽에 상관없이 본다(D570) — 카드 띠 너머의 맞은편 길은 끝을 그 한 칸 안쪽으로 줄이고, 띠에서 laneClear + 4
    안으로 줄면 그 쪽 무리 밖에는 서지 않는다. outsideFacing 의 F 는 N 의 무리 밖 자리 너머 위 통로에서 N 과 15px 안으로 붙는다. 같은 쪽 길만 보던 판은 N 을
    띠에서 laneGap(y=92)에 세워 F 와 한 칸 안에 두었다(14px · 1px). 캔버스의 카드는 크기가 같아 이런 일이 없다(위 RUNNER 주석)."""
    roomy, tight = result["outsideFacing"]
    assert (roomy["N"]["side"], roomy["F"]["side"]) == ("bottom", "top"), roomy
    n_y, f_y = roomy["N"]["points"][1][1], roomy["F"]["points"][1][1]
    assert 64 + LANE_CLEAR + 4 <= n_y <= f_y - LANE_STEP, (n_y, f_y)
    assert (tight["N"]["side"], tight["F"]["side"]) == ("top", "top"), tight


def test_a_lane_beyond_the_gap_on_a_shared_card_does_not_close_the_gap(result):
    """같은 카드를 쓰는 같은 쪽 길은 통로 끝을 줄이지 않는다(D570) — 첫 배치는 다리를 카드 가운데에 세워 둘이 겹쳐 보이지만 다리를 나누면 가로로 비켜선다.
    그 길로 끝을 줄이던 판은 n1_0 → n1_1 루프 하나를 위 통로 대신 아래로 보냈다가 라우터 길로 잃었다."""
    sc = result["sharedCardBeyondGap"]
    lanes = _lanes(sc)
    sides = sorted((e["source"], e["target"], e["geom"]["side"]) for e in lanes)
    assert ("n1_0", "n1_1", "top") in sides and ("n1_0", "n1_1", "bottom") in sides, sides
    assert _shared_rows(lanes) == []
    assert _lane_crossings({"name": "sharedCardBeyondGap", **sc}) == []


def test_same_input_same_shapes(result):
    assert [c["name"] for c in result["corpus"] if not c["same"]] == []
