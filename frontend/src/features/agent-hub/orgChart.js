// 조직도(Workspace PRD §11.2, WP10) — 팀 그래프를 위에서 아래로 그린 나무의 순수 배치다. 화면(OrgChart.jsx)은 이 결과를 그리기만 한다.
//
// 층과 층 안의 순서는 Team 캔버스의 layerPositions 를 세로로 쓴 것이다 — 층(longest-path)은 computeLayers 가, 층 안의 순서(교차 수를 세는 순서 매김, D641)는
// layerPositions 가 낸 좌표의 순서가 정한다. 캔버스의 간격 상수(층 220 · 줄 180)로 나눠 되읽지 않는다 — 캔버스 쪽(ui-overhaul UI2)이 그 상수를
// 바꿔도 순서는 그대로다. 새 배치 라이브러리는 없다.
// 루프 판정은 loopEdgeIndices(graph_util 의 사본, 불변식 4)를 받기만 하고, 엣지 종류(loop > spawn > branch > relay)는 buildLayout 과 같은 규칙이다 —
// tests/surface/test_agent_hub_logic.py 가 코퍼스로 두 판정을 맞춘다.
// 엣지 경로는 캔버스와 같은 라우터(edgeRouting.routeAll)를 전치한 좌표에서 부른다. 라우터는 출발 오른쪽 변 → 도착 왼쪽 변의 가로 흐름을 짓는데,
// x 와 y 를 바꾼 상자로 부르고 결과 점을 다시 바꾸면 출발 아래 변 → 도착 위 변의 세로 흐름이 된다(대각선 반사는 꺾은선의 직교와 상자 회피를 지킨다).
// 라우터의 방향 언어(정방향 우회는 위, 루프는 아래)는 전치 뒤 정방향 우회는 왼쪽, 루프는 오른쪽이 된다.
import { EDGE_RADIUS, computeLayers, layerPositions, orchestratorRoles } from '../../lib/graph.js'
import { roundedPath, routeAll } from '../../lib/edgeRouting.js'

// 카드는 AgentCard compact 의 크기다(ui-overhaul §6.3 — 232×64). 행 사이는 핸들 바깥(4) + 곧은 줄기(20)가 위아래로 들고 레인이 벌어질 자리다
export const ORG_CARD = Object.freeze({ w: 232, h: 64 })
export const ORG_GAP = Object.freeze({ x: 32, y: 72 })
// 그림 둘레 — 경로가 카드 밖(바깥 레일)으로 나간 만큼까지 넣은 뒤 더한다
export const ORG_PAD = 24
// 엣지 라벨(D33 — "조직도 화살표에 표시할 짧은 이름")의 스키마 상한
const LABEL_MAX = 40

/** 엣지 종류 — buildLayout 의 규칙 그대로(loop > spawn > branch > relay). isLoop 은 loopEdgeIndices 의 판정이다. */
export function edgeKind(edge, isLoop) {
  if (isLoop) return 'loop'
  if (edge?.spawn) return 'spawn'
  if (edge?.label || edge?.condition) return 'branch'
  return 'relay'
}

/** 엣지마다의 종류 — edges 와 같은 길이 · 같은 순서다(끝점이 없는 엣지도 자리를 지킨다). */
export function edgeKinds(nodes, edges = []) {
  const { loops } = computeLayers(nodes || [], edges || [])
  return (edges || []).map((e, i) => edgeKind(e, loops.has(i)))
}

/** 층 · 층 안 순서 · 열 — 카드의 멤버 순서와 조직도의 자리가 같이 쓴다.
 *  layer 는 computeLayers 의 층, row 는 위에서부터 몇째 줄인가, rank 는 줄 안의 순서, col 은 가운데 정렬을 넣은 열(반 칸이 생길 수 있다). */
export function orgOrder(nodes, edges = []) {
  const list = (nodes || []).filter((n) => n && n.id != null)
  const { layer, loops } = computeLayers(list, edges || [])
  const pos = layerPositions(list, edges || [])
  const byLayer = new Map()
  list.forEach((n, i) => {
    const l = layer[n.id] || 0
    if (!byLayer.has(l)) byLayer.set(l, [])
    byLayer.get(l).push({ id: n.id, i })
  })
  const layers = [...byLayer.keys()].sort((a, b) => a - b)
  const cols = Math.max(1, ...layers.map((l) => byLayer.get(l).length))
  const place = Object.create(null)
  layers.forEach((l, row) => {
    // 캔버스의 세로 좌표가 곧 이 줄의 가로 순서다. 같으면 노드 배열의 순서(결정론)
    const arr = byLayer.get(l).sort((a, b) => ((pos[a.id]?.y ?? 0) - (pos[b.id]?.y ?? 0)) || a.i - b.i)
    const off = (cols - arr.length) / 2
    arr.forEach((x, k) => { place[x.id] = { layer: l, row, rank: k, col: k + off } })
  })
  return { place, loops, rows: layers.length, cols }
}

const flip = ([x, y]) => [y, x]

/**
 * 조직도 한 장 — `{ nodes, edges, width, height }`. 좌표는 그림의 왼쪽 위가 (0, 0) 이고 ORG_PAD 만큼 비운다.
 *  · nodes: `{ id, x, y, w, h, row, layer, rank, entry, final, orchestrator, node }` — node 는 그래프의 노드 원본이다.
 *  · edges: `{ index, from, to, kind, label, approval, points, path, labelAt, routed }` — index 는 graph.edges 의 자리, 끝점이 없는 엣지는 빠진다.
 * 같은 그래프에는 같은 결과다(라우터도 이력을 보지 않는다).
 */
export function orgChartLayout(graph, { card = ORG_CARD, gap = ORG_GAP, pad = ORG_PAD } = {}) {
  const nodes = (graph?.nodes || []).filter((n) => n && n.id != null)
  const edges = (graph?.edges || []).filter(Boolean)
  if (!nodes.length) return { nodes: [], edges: [], width: 0, height: 0 }
  const { place, loops } = orgOrder(nodes, edges)
  const known = new Set(nodes.map((n) => n.id))
  const roles = orchestratorRoles(nodes, edges)
  // 진입 = 들어오는 정방향 연결이 없는 노드, 최종 = final_output(s) — buildLayout 과 같은 정의
  const hasIncoming = new Set()
  edges.forEach((e, i) => { if (!loops.has(i)) hasIncoming.add(e.to) })
  const finals = new Set([graph.final_output, ...(graph.final_outputs || [])].filter(Boolean))
  const pitchX = card.w + gap.x
  const pitchY = card.h + gap.y
  const boxes = nodes.map((n) => {
    const p = place[n.id]
    return {
      id: n.id, x: p.col * pitchX, y: p.row * pitchY, w: card.w, h: card.h, row: p.row, layer: p.layer, rank: p.rank,
      entry: !hasIncoming.has(n.id), final: finals.has(n.id), orchestrator: roles.get(n.id) || null, node: n,
    }
  })
  const byId = new Map(boxes.map((b) => [b.id, b]))

  const routeEdges = []
  edges.forEach((e, i) => {
    if (known.has(e.from) && known.has(e.to)) routeEdges.push({ id: `e${i}`, source: e.from, target: e.to, loop: loops.has(i) })
  })
  let routes = Object.create(null)
  try {
    // 전치한 상자 — 라우터 쪽의 x 가 그림의 y(층), 폭이 카드의 높이다
    routes = routeAll(boxes.map((b) => ({ id: b.id, x: b.y, y: b.x, w: b.h, h: b.w })), routeEdges, { radius: EDGE_RADIUS })
  } catch {
    routes = Object.create(null)   // 라우터 예외는 삼킨다(routeLayout 과 같다) — 아래의 곧은 폴백이 그린다
  }

  const out = []
  edges.forEach((e, i) => {
    const s = byId.get(e.from)
    const t = byId.get(e.to)
    if (!s || !t) return
    const route = routes[`e${i}`]
    const points = route
      ? route.points.map(flip)
      : [[s.x + s.w / 2, s.y + s.h], [t.x + t.w / 2, t.y]]
    const kind = edgeKind(e, loops.has(i))
    const label = typeof e.label === 'string' && e.label.trim() ? e.label.trim().slice(0, LABEL_MAX) : null
    out.push({
      index: i, from: e.from, to: e.to, kind, label,
      // 사람 승인 게이트(D109) — 캔버스처럼 루프 · 스폰 엣지에는 서지 않는다
      approval: !!e.approval && kind !== 'loop' && kind !== 'spawn',
      points, radii: route?.radii || null,
      labelAt: route?.label ? flip(route.label) : midpoint(points),
      routed: route ? route.ok : false,
    })
  })

  // 라벨 · 승인 표지 자리 — 그 엣지만 쓰는 가로 구간의 가운데가 먼저다(labelSpot)
  for (const e of out) e.labelAt = labelSpot(e, out) || e.labelAt

  // 경로가 카드 밖으로 나간 만큼까지 넣어 원점을 옮긴다
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const b of boxes) {
    minX = Math.min(minX, b.x); minY = Math.min(minY, b.y)
    maxX = Math.max(maxX, b.x + b.w); maxY = Math.max(maxY, b.y + b.h)
  }
  for (const e of out) for (const [x, y] of e.points) {
    minX = Math.min(minX, x); minY = Math.min(minY, y)
    maxX = Math.max(maxX, x); maxY = Math.max(maxY, y)
  }
  const dx = pad - minX
  const dy = pad - minY
  const move = ([x, y]) => [x + dx, y + dy]
  for (const b of boxes) { b.x += dx; b.y += dy }
  for (const e of out) {
    e.points = e.points.map(move)
    e.labelAt = move(e.labelAt)
    e.path = roundedPath(e.points, EDGE_RADIUS, e.radii)
  }
  return { nodes: boxes, edges: out, width: Math.ceil(maxX - minX + pad * 2), height: Math.ceil(maxY - minY + pad * 2) }
}

// 꺾은선의 가로 구간(그림 기준) — [y, 왼쪽 x, 오른쪽 x]
function horizontals(points) {
  const out = []
  for (let i = 1; i < points.length; i++) {
    const [x0, y0] = points[i - 1]
    const [x1, y1] = points[i]
    if (Math.abs(y0 - y1) < 1e-6 && Math.abs(x0 - x1) > 1) out.push([y0, Math.min(x0, x1), Math.max(x0, x1)])
  }
  return out
}

// 라벨 자리 — 그 엣지만 쓰는 가로 구간 가운데 가장 긴 것의 가운데. 라우터의 라벨 자리는 가로 흐름의 가로 구간을 고르므로 전치하면 세로 줄기가 되고,
// 한 출발지에서 갈라지는 분기들이 같은 줄기에 라벨을 얹어 두 갈래 모두의 라벨처럼 읽혔다(가지가 도착 카드로 들어가는 마지막 줄기에 앉으면 꺾쇠도 가린다).
// 가로 구간은 행 사이 틈을 달리므로 카드에 얹히지 않는다. 혼자 쓰는 가로 구간이 없으면(곧게 내려가는 엣지 · 남과 겹친 구간뿐) null — 라우터의 자리를 쓴다.
function labelSpot(edge, all) {
  let best = null
  for (const [y, a, b] of horizontals(edge.points)) {
    const shared = all.some((o) => o !== edge && horizontals(o.points)
      .some(([oy, oa, ob]) => Math.abs(oy - y) < 0.5 && Math.min(b, ob) - Math.max(a, oa) > 1))
    if (!shared && (!best || b - a > best[2] - best[1])) best = [y, a, b]
  }
  return best ? [(best[1] + best[2]) / 2, best[0]] : null
}

// 꺾은선의 길이 가운데 — 라우터가 라벨 자리를 못 낸 폴백 경로의 라벨 자리
function midpoint(points) {
  if (!points.length) return [0, 0]
  let total = 0
  for (let i = 1; i < points.length; i++) total += Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1])
  let left = total / 2
  for (let i = 1; i < points.length; i++) {
    const [x0, y0] = points[i - 1]
    const [x1, y1] = points[i]
    const len = Math.hypot(x1 - x0, y1 - y0)
    if (len >= left && len > 0) return [x0 + ((x1 - x0) * left) / len, y0 + ((y1 - y0) * left) / len]
    left -= len
  }
  return points[points.length - 1].slice()
}
