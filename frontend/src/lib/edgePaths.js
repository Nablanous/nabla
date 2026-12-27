// 캔버스 엣지의 그림(D552 · D570) — 노드 상자 · 엣지 · 라우터 경로를 받아 엣지마다 그릴 모양 하나와 그 위의 배지 자리를 정한다. import 는 lib/edgeRouting.js 하나뿐인
// 순수 ESM 이다(graph.js 가 부르고 tests/surface/test_canvas_paths_logic.py 가 node 로 바로 부른다). 루프 여부는 받기만 한다 — graph.js 가 loopEdgeIndices 로 정한 값이다(불변식 4).
//
// 모양은 셋이고, 끝점은 카드의 변이다(손잡이는 쉴 때 보이지 않으므로 선과 화살 끝이 카드 테두리에 닿는다).
//   curve — 정방향의 기본. 소스 오른쪽 변 → 타깃 왼쪽 변의 3차 베지어이고, 두 조절점이 가로 거리의 가운데에 서서 양 끝을 가로로 나가고 들어온다. 끝의 높이는
//           라우터가 엣지마다 나눠 준 손잡이 자리다(D570 — 한 변을 여럿이 쓰면 변 위에 고르게, 하나면 변 가운데). 곡선이 남의 카드(clear 만큼 부풀린 상자)를
//           지나거나 타깃이 소스 오른쪽으로 minRun 만큼 떨어져 있지 않으면 쓰지 않는다.
//   route — curve 를 못 쓰는 정방향과 둘레 길을 못 낸 루프. 라우터(edgeRouting.routeAll)의 직각 꺾은선 그대로이고 양 끝만 손잡이 바깥에서 카드 변으로 당긴다.
//   lane  — 루프의 기본(loopLanes — 라우터보다 먼저 놓는다). 소스의 아래(위) 변에서 가로 길을 돌아 타깃의 아래(위) 변으로 들어간다. 가로 길은 먼저 노드 무리
//           밖(그 폭에 걸친 모든 카드의 바깥, D552)이고, 두 쪽 다 다리가 남의 카드를 지나면 두 카드 너머의 통로를 돈다(D570). 폭이 좁은 루프부터 놓고, 가로로
//           겹치는 길은 한 칸씩 바깥으로 물러난다. 두 카드 줄 사이 한 틈을 위 줄의 아래 길과 아래 줄의 위 길이 함께 쓰면 나중 길은 먼저 길의 한 칸 안쪽, 제 줄
//           쪽에 선다. 쪽은 다리가 짧은 쪽이되 진입 노드(들어오는 정방향이 없다)로 돌아가는 루프는 위, 그 밖은 아래를 sidePrefer
//           만큼 먼저 본다. 다른 카드의 길이나 맞은편에 선 같은 카드의 길과 건너면 반대쪽으로 옮겨 본다. 한 변에 다리가 여럿이면 길이 서로
//           건너지 않는 차례로 나눠 선다(D570). 어느 쪽에도 못 놓으면 route 다.
// 같은 입력에는 같은 출력이다. 모양마다 `handles`(xyflow 가 그 엣지에 줄 소스 · 타깃 손잡이 좌표)를 싣는다 — 그리는 쪽이 둘을 맞대 보고 어긋나면(첫 프레임 · 낡은 배치)
// 이 모양을 버린다.
import { hitsRect, roundedPath } from './edgeRouting.js'

export const PATH_DEFAULTS = Object.freeze({
  handleOut: 4,    // 손잡이 바깥 가장자리(라우터의 handleOut) — xyflow 의 소스 x 는 카드 오른쪽 변 + 4, 타깃 x 는 왼쪽 변 − 4 다
  clear: 4,        // 곡선 · 다리가 남의 카드와 둘 최소 간격
  minRun: 24,      // curve 의 최소 가로 거리 — 이보다 가깝거나 타깃이 왼쪽에 있으면 곡선이 카드 쪽으로 휜다
  samples: 32,     // 곡선을 꺾은선으로 재는 조각 수
  laneGap: 28,     // 노드 무리의 가장자리(통로면 두 카드의 변)에서 첫 가로 길까지
  laneStep: 16,    // 겹치는 가로 길 사이
  laneRadius: 6,   // 가로 길의 모서리 반경
  laneClear: 8,    // 통로를 도는 가로 길이 그 폭에 걸친 카드와 둘 최소 간격
  loopSpread: 12,  // 한 변의 다리 사이의 반 — 다리 둘(제자리 루프)이면 가운데에서 이만큼씩 벌린다
  legInset: 24,    // 다리가 카드의 왼쪽 · 오른쪽 변에서 떨어지는 최소 거리
  sidePrefer: 40,  // 먼저 보는 쪽의 덤(px) — 다리 길이가 이만큼 안에서 같으면 그 쪽이다
  crossLane: 120,  // 새 길과 먼저 놓인 길이 한 번 건널 때의 벌점(px) — 새 길의 다리가 그 가로 구간을 건너든 그 다리가 새 길의 가로 구간을 건너든
  badgeGap: 2,     // 배지가 카드 · 다른 배지와 둘 간격
})

// 배지의 크기(D552 · D570) — 사람 승인 알약 · 병렬 표지는 [폭, 높이], 루프 이름 알약은 높이와 고정폭 글자(11px)의 폭으로 길이를 정한다. canvas/edges.jsx 가 같은 값으로 그린다
export const BADGE = Object.freeze({ approval: [22, 16], parallel: [12, 16], loopH: 18, monoChar: 6.7, loopPad: 16 })
export const loopPillWidth = (text) => Math.round(String(text).length * BADGE.monoChar + BADGE.loopPad)

/** 3차 베지어의 한 점
 * @param {number[]} p0
 * @param {number[]} p1
 * @param {number[]} p2
 * @param {number[]} p3
 * @param {number} t
 */
export function cubicAt([x0, y0], [x1, y1], [x2, y2], [x3, y3], t) {
  const u = 1 - t
  const a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t
  return [a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3]
}

const grown = (r, pad) => [r.x - pad, r.y - pad, r.x + r.w + pad, r.y + r.h + pad]
const centerX = (r) => r.x + r.w / 2

function curveOf(s, t, rects, o, y0 = s.y + s.h / 2, y3 = t.y + t.h / 2) {
  const p0 = [s.x + s.w, y0]
  const p3 = [t.x, y3]
  const run = p3[0] - p0[0]
  if (run < o.minRun) return null
  const c1 = [p0[0] + run / 2, p0[1]]
  const c2 = [p3[0] - run / 2, p3[1]]
  // 곡선은 두 끝점이 만드는 상자 안에 든다(조절점이 끝점의 높이에 선다) — 그 상자에 닿는 카드만 조각으로 잰다
  const top = Math.min(p0[1], p3[1]), bottom = Math.max(p0[1], p3[1])
  let pts = null
  for (const r of rects) {
    if (r.id === s.id || r.id === t.id) continue
    const box = grown(r, o.clear)
    if (box[2] <= p0[0] || box[0] >= p3[0] || box[3] <= top || box[1] >= bottom) continue
    pts ||= Array.from({ length: o.samples + 1 }, (_, i) => cubicAt(p0, c1, c2, p3, i / o.samples))
    for (let i = 1; i < pts.length; i++) if (hitsRect(pts[i - 1], pts[i], box)) return null
  }
  return { shape: 'curve', points: [p0, c1, c2, p3], mid: cubicAt(p0, c1, c2, p3, 0.5), end: p3 }
}

// 꺾은선의 길이 가운데 점 — 라우터가 라벨 자리를 못 냈을 때
function halfway(points) {
  return along(points, 0.5)
}

// 꺾은선 위의 점 — 전체 길이의 f 만큼 간 자리
function along(points, f) {
  let total = 0
  for (let i = 1; i < points.length; i++) total += Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1])
  let left = total * f
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]]
    const len = Math.hypot(b[0] - a[0], b[1] - a[1])
    if (len >= left && len > 0) return [a[0] + ((b[0] - a[0]) * left) / len, a[1] + ((b[1] - a[1]) * left) / len]
    left -= len
  }
  return points[points.length - 1]
}

function routeOf(route, s, t) {
  if (!route || !Array.isArray(route.points) || route.points.length < 2) return null
  const pts = route.points.map((p) => [p[0], p[1]])
  const n = pts.length
  // 라우터의 첫 · 끝 선분은 손잡이에서 곧게 나가는 가로 스텁이다 — 가로일 때만 x 를 카드 변으로 옮긴다(직교가 그대로다)
  if (pts[1][1] === pts[0][1]) pts[0][0] = s.x + s.w
  if (pts[n - 2][1] === pts[n - 1][1]) pts[n - 1][0] = t.x
  const mid = Array.isArray(route.label) ? [route.label[0], route.label[1]] : halfway(pts)
  return { shape: 'route', points: pts, radii: route.radii || null, mid, end: pts[n - 1] }
}

// ── 둘레 길 ────────────────────────────────────────────────────────────────────────────────────────────────────

// 통로의 높이들 — 두 카드의 변(from) 너머에서 다리 사이 폭에 걸친 카드(그 둘 말고)가 막지 않는 구간마다 하나, 가까운 것부터. 첫 통로는 변에서 laneGap,
// 그 밖은 막은 카드에서 laneGap 이고 통로가 좁으면 가운데다. 자리가 없으면 그 통로는 없다.
// 가로로 겹치는 먼저 놓인 길은 쪽에 상관없이 모두 한 칸(laneStep) 떨어뜨린다(D570). 넘어설 수 없는 길 — 앞 카드 띠 너머(이 틈이나 그 바깥)의 맞은편 길은
// 틈 건너 줄의 길이고(둘이 저마다 제 줄 쪽에 서야 다리가 서로의 가로 구간에 닿지 않는다, #384), 이 틈 너머의 같은 쪽 길은 카드 띠에 막혀 넘을 수 없다 — 은
// 통로의 끝을 그 한 칸 안쪽으로 줄인다. 줄인 통로의 가운데가 너무 가까우면 가장 가까운 높이에 선다. 나머지 — 이 틈 안 · 앞의 같은 쪽 길(무리 밖 길도 든다,
// 좁은 루프는 이 통로를 무리 밖으로 쓴다)과 앞 카드 띠 앞의 맞은편 길 — 은 그 한 칸 바깥으로 민다. 한쪽만 보면 마지막 배치의 알약 간격 검사(clashes)에 걸려
// 쓸 수 있는 높이를 두고 라우터 길이 됐다(#384 4회차 리뷰).
// 무리 밖(마지막 카드 너머)은 넣지 않는다 — 그 자리는 바깥 규칙(outsideLevel)이 본다
function corridorLevels(down, from, item, across, rects, placed, facing, o) {
  const out = (v) => (down ? v - from : from - v)
  const near = (l) => !(l.hi <= item.lo - o.laneStep || l.lo >= item.hi + o.laneStep)
  const blocks = rects.filter((r) => r.id !== item.s.id && r.id !== item.t.id && across(r)).map((r) => {
    const a = out(r.y), b = out(r.y + r.h)
    return [Math.min(a, b) - o.laneClear, Math.max(a, b) + o.laneClear]
  }).filter(([, b]) => b > 0).sort((p, q) => p[0] - q[0] || p[1] - q[1])
  const nearby = [...placed.filter(near).map((l) => [l, false]), ...facing.filter(near).map((l) => [l, true])]
  const shares = (l) => l.cards.has(item.s.id) || l.cards.has(item.t.id)
  const levels = []
  let start = 0
  for (const [a, b] of blocks) {
    if (a > start) {
      const first = start === 0
      const least = start + (first ? o.laneClear + 4 : 0)
      let end = a, floor = -Infinity
      for (const [l, opposite] of nearby) {
        const dl = out(l.y), step = laneStep(l, item, o)
        if (opposite ? dl > Math.max(0, start - o.laneClear) : dl > a) {
          // 같은 카드를 쓰는 같은 쪽 길은 끝을 줄이지 않는다 — 첫 배치는 다리를 카드 가운데에 세워 겹쳐 보이지만 다리를 나누면(spreadLegs) 대개 가로로
          // 비켜선다. 줄이면 첫 배치가 쓸 수 있는 쪽을 버려 루프가 라우터 길이 됐다. 나눈 뒤에도 한 칸 안에 겹치면 마지막 배치(clashes)가 막는다
          if (opposite || !shares(l)) end = Math.min(end, dl - step)
        } else floor = Math.max(floor, dl + step)
      }
      let d = Math.min(start + (first ? o.laneGap : o.laneGap - o.laneClear), (start + end) / 2)
      if (end < a) d = Math.max(d, least)
      d = Math.max(d, floor)
      if (d <= end && d >= least) levels.push(down ? from + d : from - d)
    }
    start = Math.max(start, b)
  }
  return levels
}

// 무리 밖의 높이(D552) — 그 폭에 걸친 모든 카드의 바깥(띠)에서 laneGap. 가로로 겹치는 먼저 놓인 길은 쪽에 상관없이 본다(D570, 통로와 같은 규칙). 같은 쪽
// 길과 띠 안의 맞은편 길은 그 한 칸 바깥으로 민다. 띠 너머의 맞은편 길은 띠 밖 다른 카드의 길이라 끝을 그 한 칸 안쪽으로 줄인다 — 넘어서면 두 다리가 그
// 길을 건넌다. 줄인 끝이 가까우면 띠와 그 끝의 가운데에 서고, 띠에서 laneClear + 4 안이면 자리가 없다(null). 캔버스의 카드는 크기가 모두 같아, 띠 너머에서
// 가로로 겹치는 맞은편 길은 이 길을 감싸므로 더 넓어 나중에 놓인다 — 끝을 줄이는 일은 크기가 다른 상자를 받는 호출에서 생긴다
function outsideLevel(down, from, item, across, rects, placed, facing, o) {
  const out = (v) => (down ? v - from : from - v)
  const near = (l) => !(l.hi <= item.lo - o.laneStep || l.lo >= item.hi + o.laneStep)
  let edge = 0
  for (const r of rects) if (across(r)) edge = Math.max(edge, out(down ? r.y + r.h : r.y))
  let end = Infinity, floor = -Infinity
  for (const l of placed) if (near(l)) floor = Math.max(floor, out(l.y) + laneStep(l, item, o))
  for (const l of facing) {
    if (!near(l)) continue
    if (out(l.y) > edge) end = Math.min(end, out(l.y) - laneStep(l, item, o))
    else floor = Math.max(floor, out(l.y) + laneStep(l, item, o))
  }
  const d = Math.max(Math.min(edge + o.laneGap, (edge + end) / 2), edge + o.laneClear + 4, floor)
  return d <= end ? (down ? from + d : from - d) : null
}

// 겹쳐 쌓는 두 가로 길 사이 — 둘 다 이름 알약을 달면 알약 높이 + 2(같은 자리에 서도 알약끼리 닿지 않는다, D570), 아니면 laneStep
const laneStep = (a, b, o) => (a.label && b.label ? Math.max(o.laneStep, BADGE.loopH + 2) : o.laneStep)

// 한 쪽(top · bottom)의 둘레 길 후보 — 못 쓰면 null. legs 는 두 다리의 x(없으면 카드 가운데). 두 다리가 같은 세로줄에 서면(제자리 루프 · 위아래로 놓인 짝)
// 가운데에서 loopSpread 씩 벌린다 — 나눈 다리를 받은 제자리 루프는 빼고(그 변의 자리가 좁혀졌으면 벌린 다리가 이웃 다리에 닿는다). corridor 면 무리 밖 대신
// 통로의 높이들을 가까운 것부터 보고 다리가 남의 카드를 안 지나는 첫 높이를 쓴다. seen 을 주면 처음 본 높이를 seen.y 에 담는다. placedBySide 는 먼저
// 놓인 길의 쪽별 목록({ top, bottom })이다 — 통로와 무리 밖의 높이는 두 쪽 길을 다 본다(corridorLevels · outsideLevel). 값은 두 다리의 길이에 먼저 놓인
// 길(두 쪽 다)과 건너는 수마다 crossLane 이다
function laneOn(side, item, rects, placedBySide, o, legs = null, corridor = false, seen = null) {
  const { s, t } = item
  const down = side === 'bottom'
  const placed = placedBySide[side]
  const rim = (r) => (down ? r.y + r.h : r.y)
  let [sx, tx] = legs || [centerX(s), centerX(t)]
  if (Math.abs(sx - tx) < 2 * o.loopSpread && !(legs && s.id === t.id)) {
    const m = (sx + tx) / 2
    sx = m + o.loopSpread
    tx = m - o.loopSpread
  }
  const span = { s, t, lo: Math.min(sx, tx), hi: Math.max(sx, tx), label: item.label }
  const across = (r) => !(r.x + r.w <= span.lo - o.clear || r.x >= span.hi + o.clear)
  const from = down ? Math.max(rim(s), rim(t)) : Math.min(rim(s), rim(t))
  const facing = placedBySide[down ? 'top' : 'bottom']
  const levels = corridor ? corridorLevels(down, from, span, across, rects, placed, facing, o)
    : [outsideLevel(down, from, span, across, rects, placed, facing, o)].filter((y) => y !== null)
  if (seen && levels.length) seen.y = levels[0]
  for (const y of levels) {
    let cost = 0
    let ok = true
    for (const [x, own, at] of [[sx, s, rim(s)], [tx, t, rim(t)]]) {
      cost += Math.abs(y - at)
      if (rects.some((r) => r.id !== own.id && hitsRect([x, at], [x, y], grown(r, o.clear)))) { ok = false; break }
    }
    if (!ok) continue
    const points = [[sx, rim(s)], [sx, y], [tx, y], [tx, rim(t)]]
    const c = { side, y, lo: span.lo, hi: span.hi, cost, points, mid: [(sx + tx) / 2, y], corridor, label: item.label }
    const lane = laneEntry(c, item)
    for (const l of [...placedBySide.top, ...placedBySide.bottom]) c.cost += o.crossLane * (legsAcross(lane, l) + legsAcross(l, lane))
    return c
  }
  return null
}

// 놓인 둘레 길의 기록 — 쪽 · 가로 구간 · 높이 · 두 카드 · 두 다리([x, 변의 높이, 카드 id])
const laneEntry = (c, it) => ({ id: it.id, side: c.side, lo: c.lo, hi: c.hi, y: c.y, label: c.label, cards: new Set([it.s.id, it.t.id]),
  legs: [[c.points[0][0], c.points[0][1], it.s.id], [c.points[3][0], c.points[3][1], it.t.id]] })

// 길 a 의 다리가 길 b 의 가로 구간을 건너는 수
const legsAcross = (a, b) => a.legs.filter(([x, rim]) => x > b.lo && x < b.hi && (b.y - rim) * (b.y - a.y) < 0).length

// 길 e 가 다리를 나눠도 풀리지 않게 건너는 수 — 같은 쪽에서 같은 카드를 쓰는 길끼리는 다리를 나눌 때(spreadLegs) 차례로 풀리므로 빼고, 다른 카드의 길과
// 맞은편에 선 같은 카드의 길은 센다
const tangles = (e, lanes) => lanes.reduce((n, l) => n + (l.side === e.side && [...e.cards].some((c) => l.cards.has(c)) ? 0 : legsAcross(e, l) + legsAcross(l, e)), 0)

// 그린 둘레 길끼리 한 길의 다리가 다른 길의 가로 구간을 건너는 수
function drawnCrossings(lanes, order) {
  const drawn = order.filter((it) => lanes[it.id]).map((it) => {
    const { side, points } = lanes[it.id]
    return laneEntry({ side, points, y: points[1][1], lo: Math.min(points[1][0], points[2][0]), hi: Math.max(points[1][0], points[2][0]) }, it)
  })
  let n = 0
  for (const a of drawn) for (const b of drawn) if (a !== b) n += legsAcross(a, b)
  return n
}

// 다리 사이를 좁혀 보는 간격(px) — 2 · loopSpread 로 다 못 세우면 이 차례로 본다. 6 · 4 · 3 은 다리가 막힌 변에 루프가 많을 때다(8px 까지만 보면 막히지
// 않은 폭이 113px 인 변에 다리 15개, 4px 까지면 29개가 한계라 루프 14개 · 28개가 나가는 변에서 몇이 라우터 길이 됐다). 3px 은 한 변의 다리끼리 부딪치지
// 않는 가장 좁은 간격이다(clashes — 3px 안이면 부딪친다, 선은 1px 이라 그 사이가 2px 남는다). 그 폭에는 다리 38개까지 선다
const LEG_PITCHES = [20, 16, 12, 8, 6, 4, 3]

// 한 변의 다리 자리(D570) — 차례대로 선 다리 n 개를 변 가운데에 2 · loopSpread 간격으로 둔다(양쪽 legInset 안에 다 들지 않으면 그 폭에 고르게 좁힌다).
// 어느 다리가 제 길의 높이까지 가며 남의 카드를 지나면(free 가 거짓) 자리 전체를 차례 그대로 2px 씩 왼쪽 · 오른쪽 번갈아 옮겨 보고, 그래도 막히면 간격을
// LEG_PITCHES 로 좁혀 다시 본다. 끝까지 막히면 막힌 다리가 가장 적은 자리이고, 그 다리의 루프는 둘레 길이 못 된다
function fitSlots(card, legs, o, free) {
  const n = legs.length
  const width = Math.max(0, card.w - 2 * o.legInset)
  const wide = Math.min(2 * o.loopSpread, width / Math.max(1, n - 1))
  let best = null
  for (const pitch of [wide, ...LEG_PITCHES.filter((p) => p < wide)]) {
    const room = Math.max(0, (width - (n - 1) * pitch) / 2)
    for (let k = 0; 2 * Math.ceil(k / 2) <= room; k++) {
      const d = (k % 2 ? -2 : 2) * Math.ceil(k / 2)
      const xs = Array.from({ length: n }, (_, i) => centerX(card) + d + (i - (n - 1) / 2) * pitch)
      const stuck = legs.filter((l, i) => !free(l, xs[i])).length
      if (!stuck) return xs
      if (!best || stuck < best.stuck) best = { xs, stuck }
    }
  }
  return best.xs
}

// 한 변에 선 다리들의 차례(D570) — 길이 왼쪽으로 가는 다리(다른 끝이 왼쪽)는 왼쪽에, 오른쪽으로 가는 다리는 오른쪽에 모으고, 그 안에서는 카드에 가까운(얕은)
// 길의 다리가 길이 가는 쪽 끝에 선다. 깊은 길의 다리가 얕은 길의 가로 구간 안에 서면 그 구간을 가로지르기 때문이다. 제자리 루프의 두 다리는 두 무리 사이에
// 붙고 깊은 것이 바깥이다. 자리는 fitSlots 가 다리마다 그 루프의 높이(depth 에 있으면 그것, 없으면 첫 배치의 f.y)까지 남의 카드를 안 지나게 고른다. 돌려주는
// 값은 [루프 id → [소스 다리 x, 타깃 다리 x], 그래도 막힌 다리가 있는 루프 id 의 Set]
function spreadLegs(first, order, rects, o, depth = new Map()) {
  const at = new Map()
  const push = (card, side, leg) => {
    const key = `${side} ${card.id}`
    if (!at.has(key)) at.set(key, { card, legs: [] })
    at.get(key).legs.push(leg)
  }
  order.forEach((it, k) => {
    const f = first.get(it.id)
    if (!f) return
    const rim = (r) => (f.side === 'bottom' ? r.y + r.h : r.y)
    const self = it.s.id === it.t.id
    const ds = Math.abs(f.y - rim(it.s)), dt = Math.abs(f.y - rim(it.t))
    const toward = Math.sign(centerX(it.t) - centerX(it.s))
    // dir — 그 다리에서 길이 가는 쪽(-1 왼쪽, 1 오른쪽). 제자리 루프는 소스 다리가 오른쪽에 서서 왼쪽의 타깃 다리로 간다
    const y = depth.get(it.id) ?? f.y
    push(it.s, f.side, { id: it.id, end: 0, dir: self ? -1 : toward || -1, depth: ds, self, k, rim: rim(it.s), y })
    push(it.t, f.side, { id: it.id, end: 1, dir: self ? 1 : -toward || 1, depth: dt, self, k, rim: rim(it.t), y })
  })
  const rank = (l) => (l.self ? 1 : l.dir < 0 ? 0 : 2)
  const key = (l) => (l.self ? (l.dir > 0 ? -l.depth : l.depth) : l.dir < 0 ? l.depth : -l.depth)
  const out = new Map()
  const stuck = new Set()
  for (const { card, legs } of at.values()) {
    legs.sort((a, b) => rank(a) - rank(b) || key(a) - key(b) || a.k - b.k || a.end - b.end)
    const free = (l, x) => !rects.some((r) => r.id !== card.id && hitsRect([x, l.rim], [x, l.y], grown(r, o.clear)))
    const xs = fitSlots(card, legs, o, free)
    legs.forEach((l, i) => {
      if (!out.has(l.id)) out.set(l.id, [null, null])
      out.get(l.id)[l.end] = xs[i]
      if (!free(l, xs[i])) stuck.add(l.id)
    })
  }
  return /** @type {const} */ ([out, stuck])
}

// 먼저 놓인 둘레 길과 부딪치는가(D570) — 가로로 겹치면서 laneStep(둘 다 알약이면 알약 높이 + 2) 안에 서거나(쪽에 상관없이 한 줄에 포개진다), 같은 쪽에서
// 같은 카드를 쓰는 두 길에서 한 길의 다리가 다른 길의 가로 구간을 건너거나, 한 카드 변의 다리끼리 3px 안이면 부딪친다. placed 는 쪽별 목록이고 그 길은
// legs([x, 변의 높이, 카드 id] 둘)와 cards 를 싣는다
function clashes(c, it, placed, o) {
  /** @type {Array<[number, number, string]>} */
  const legs = [[c.points[0][0], c.points[0][1], it.s.id], [c.points[3][0], c.points[3][1], it.t.id]]
  // 다리(x, 변의 높이)가 제 길의 높이(legY)까지 가며 lane 의 가로 구간을 지나는가
  /** @param {[number, number, string]} leg */
  const crosses = ([x, rim], legY, lane) => x > lane.lo + 0.5 && x < lane.hi - 0.5 && (lane.y - rim) * (lane.y - legY) < 0
  for (const l of [...placed.top, ...placed.bottom]) if (Math.min(c.hi, l.hi) > Math.max(c.lo, l.lo) && Math.abs(c.y - l.y) < laneStep(l, c, o)) return true
  for (const l of placed[c.side]) {
    if (legs.some(([x, , card]) => l.legs.some(([lx, , lc]) => lc === card && Math.abs(lx - x) < 3))) return true
    if (!l.cards.has(it.s.id) && !l.cards.has(it.t.id)) continue
    if (legs.some((leg) => crosses(leg, c.y, l)) || l.legs.some((leg) => crosses(leg, l.y, c))) return true
  }
  return false
}

/**
 * 루프의 둘레 길(D552 · D570) — 엣지 id → lane 모양. 못 놓은 루프는 빠진다(라우터의 길로 그린다). graph.js 의 routeCanvas 가 라우터보다 먼저 부른다 —
 * 둘레 길로 그릴 루프는 카드 좌우 변의 손잡이를 쓰지 않고, 라우터는 둘레 길을 피한다.
 * 네 걸음이다: (1) 다리를 카드 가운데에 세우고 좁은 루프부터 쪽과 높이를 고른다(무리 밖을 먼저, 두 쪽 다 막히면 통로). (2) 다리를 나눠도 풀리지 않게 건너는
 * 길(다른 카드의 길, 맞은편에 선 같은 카드의 길과)을 반대쪽에 놓아 보고 건너는 수가 줄면 옮긴다 — 마지막 배치를 옮기지 않은 판과 견줘 둘레 길을 잃지 않고
 * 실제로 덜 건널 때만 옮긴 판을 쓴다. (3) 카드의 위 · 아래 변마다 그 변에 선 다리를 나눈다(spreadLegs — 다리마다 제 길의 높이까지 남의 카드를
 * 안 지나는 자리, fitSlots). (4) 같은 쪽에 다시 놓는다. 나눈 다리로 폭이 바뀌면 그 폭에 드는 카드가 달라져 높이 · 통로 여부가 바뀔 수 있으므로, 나눈 다리 +
 * 처음 고른 방식(무리 밖 · 통로) → 나눈 다리 + 다른 방식 → 가운데 다리 + 처음 고른 방식 차례로 보고, 먼저 놓인 길과 부딪치지 않는(clashes) 첫 것을 쓴다. 다 안
 * 되면 첫 것에서 본 높이(더 깊은 쪽만)를 그 루프의 높이로 삼아 다리를 다시 맞추고 처음부터 놓는다(세 번까지). 그래도 안 되면 빠진다(라우터의 길). 가운데
 * 다리를 아무 검사 없이 쓰면 남은 다리의 차례 밖에 서서 같은 카드의 길끼리 건넌다(#382 의 Codex 리뷰). 나눌 때 자리를 못 받은 다리(변이 꽉 찼다)의 루프는
 * 가운데 다리를 보지 않는다 — 그 다리는 다른 다리들의 자리 사이에 서서, 뒤에 놓일 루프 여럿을 건넘 · 3px 검사로 떨어뜨렸다(변의 자리보다 다리가 하나 많을
 * 때 루프 여덟이 라우터 길이 됐다)
 */
export function loopLanes(rects, edges, opts = {}) {
  const o = { ...PATH_DEFAULTS, ...opts }
  const byId = new Map(rects.map((r) => [r.id, r]))
  const loops = []
  for (const e of edges) {
    if (!e.loop) continue
    const s = byId.get(e.source), t = byId.get(e.target)
    if (!s || !t) continue
    loops.push({ id: e.id, s, t, toEntry: !!e.toEntry, label: !!e.badges?.label, handles: [s.x + s.w + o.handleOut, s.y + s.h / 2, t.x - o.handleOut, t.y + t.h / 2] })
  }
  const order = loops.map((l, k) => ({ ...l, k, span: Math.abs(centerX(l.s) - centerX(l.t)) }))
    .sort((a, b) => a.span - b.span || a.k - b.k)
  const first = new Map()
  const placed = { top: [], bottom: [] }
  for (const it of order) {
    const prefer = it.toEntry ? 'top' : 'bottom'
    let best = null
    for (const corridor of [false, true]) {
      for (const side of ['top', 'bottom']) {
        const c = laneOn(side, it, rects, placed, o, null, corridor)
        if (!c) continue
        const score = c.cost + (side === prefer ? 0 : o.sidePrefer)
        if (!best || score < best.score) best = { ...c, score }
      }
      if (best) break
    }
    if (!best) continue
    placed[best.side].push(laneEntry(best, it))
    first.set(it.id, best)
  }
  // 좁은 길부터 놓으므로 먼저 놓인 길은 나중의 넓은 길이 제 가로 구간을 건너는지 모른다. 다리를 나눠도 풀리지 않게 건너는 길은 반대쪽(무리 밖 · 통로 중
  // 값이 싼 것)에 놓아 보고 그 수가 줄면 옮긴다. 옮긴 길이 다른 길의 셈을 바꾸므로 옮길 것이 없을 때까지 돈다(세 번까지)
  const kept = new Map(first)
  let moved = false
  for (let round = 0; round < 3; round++) {
    let again = false
    for (const it of order) {
      const f = first.get(it.id)
      if (!f) continue
      const mine = placed[f.side].find((l) => l.id === it.id)
      const rest = { top: placed.top.filter((l) => l !== mine), bottom: placed.bottom.filter((l) => l !== mine) }
      const others = [...rest.top, ...rest.bottom]
      const before = tangles(mine, others)
      if (!before) continue
      const other = f.side === 'top' ? 'bottom' : 'top'
      const alt = [false, true].map((corridor) => laneOn(other, it, rects, rest, o, null, corridor)).filter(Boolean).sort((a, b) => a.cost - b.cost)[0]
      if (!alt || tangles(laneEntry(alt, it), others) >= before) continue
      rest[other].push(laneEntry(alt, it))
      Object.assign(placed, rest)
      first.set(it.id, alt)
      again = moved = true
    }
    if (!again) break
  }
  // 옮김은 첫 배치의 모양(가운데 다리, 나중에 놓일 길까지 본 높이)으로 잰 것이라, 마지막 배치에서 옮기지 않은 판과 다시 견준다 — 둘레 길을 잃지 않고 실제로
  // 덜 건널 때만 옮긴 판이다(옮긴 길에 밀려 다른 루프가 라우터 길이 되는 촘촘한 배치가 있다)
  const out = settle(order, first, rects, o)
  if (!moved) return out
  const plain = settle(order, kept, rects, o)
  return Object.keys(out).length >= Object.keys(plain).length && drawnCrossings(out, order) < drawnCrossings(plain, order) ? out : plain
}

// 마지막 배치 — 다리를 나누고(spreadLegs) 고른 쪽에 다시 놓는다(loopLanes 의 네 걸음 가운데 (3) · (4)). first 는 루프 id → 첫 배치의 쪽 · 높이 · 방식
function settle(order, first, rects, o) {
  const depth = new Map()
  let out
  for (let round = 0; round < 3; round++) {
    const [legs, stuck] = spreadLegs(first, order, rects, o, depth)
    const final = { top: [], bottom: [] }
    let again = false
    out = Object.create(null)
    for (const it of order) {
      const f = first.get(it.id)
      if (!f) continue
      const seen = {}
      let c = null
      const tries = [[legs.get(it.id), f.corridor, seen], [legs.get(it.id), !f.corridor, null], ...(stuck.has(it.id) ? [] : [[null, f.corridor, null]])]
      for (const [lg, corridor, probe] of tries) {
        const t = laneOn(f.side, it, rects, final, o, lg, corridor, probe)
        if (t && !clashes(t, it, final, o)) { c = t; break }
      }
      if (!c) {
        const was = depth.get(it.id) ?? f.y
        const y = seen.y === undefined ? was : f.side === 'bottom' ? Math.max(was, seen.y) : Math.min(was, seen.y)
        if (y !== was) { depth.set(it.id, y); again = true }
        continue
      }
      final[f.side].push(laneEntry(c, it))
      out[it.id] = { shape: 'lane', side: f.side, points: c.points, radius: o.laneRadius, mid: c.mid, end: c.points[3], handles: it.handles }
    }
    if (!again) break
  }
  return out
}

// ── 배지 ───────────────────────────────────────────────────────────────────────────────────────────────────────

// 모양의 꺾은선 — 곡선은 samples 조각, 라우터 길 · 둘레 길은 꼭짓점 그대로(둥근 모서리는 배지 자리에 상관없다)
function polyline(g, o) {
  if (g.shape === 'curve') {
    /** @type {[number[], number[], number[], number[]]} */
    const controls = g.points
    return Array.from({ length: o.samples + 1 }, (_, i) => cubicAt(...controls, i / o.samples))
  }
  return g.points
}

// 꺾은선을 step 간격의 점으로
function resample(points, step) {
  const out = [points[0]]
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]]
    const n = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / step))
    for (let k = 1; k <= n; k++) out.push([a[0] + ((b[0] - a[0]) * k) / n, a[1] + ((b[1] - a[1]) * k) / n])
  }
  return out
}

const FRACTIONS = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.18, 0.82, 0.1, 0.9]

// 배지 후보 자리 — 둘레 길은 가로 구간 위, 그 밖은 길 전체에서 가운데부터 양쪽으로 번갈아. 라우터 길은 라우터가 고른 자리(mid — 그 엣지만 쓰는 긴 구간)가 먼저다.
// 끝에서 배지 크기의 반 + 10 안쪽은 넣지 않는다 — 손잡이 · 화살 끝을 덮는다. every 를 주면 그 간격(px)으로 길 전체를 가운데에서 가까운 차례로 본다(끝에서는
// 배지 너비의 반 + 8 — 배지가 7px 꺾쇠에 닿지 않는 데까지) — 짧은 엣지에 배지가 둘이면 비율 몇 개로는 자리가 모자라다
function candidates(g, line, b, every = 0) {
  const reach = every ? b.w / 2 + 8 : Math.max(b.w, b.h) / 2 + 10
  const run = g.shape === 'lane' ? [g.points[1], g.points[2]] : line
  let total = 0
  for (let i = 1; i < run.length; i++) total += Math.hypot(run[i][0] - run[i - 1][0], run[i][1] - run[i - 1][1])
  if (every) {
    const edge = g.shape === 'lane' ? b.w / 2 + 2 : reach
    const at = []
    for (let d = edge; d <= total - edge; d += every) at.push(d)
    // 끝자리도 넣는다 — 간격으로만 걸으면 total - edge 에 못 미쳐, 짧은 엣지에서 배지 둘이 비켜 설 마지막 자리를 놓쳤다
    if (at.length && total - edge - at[at.length - 1] > 1e-6) at.push(total - edge)
    return at.sort((p, q) => Math.abs(p - total / 2) - Math.abs(q - total / 2) || p - q).map((d) => along(run, d / total))
  }
  const out = g.shape === 'route' ? [g.mid] : []
  const edge = g.shape === 'lane' ? b.w / 2 + 4 : reach
  for (const f of FRACTIONS) if (total * f >= edge && total * (1 - f) >= edge) out.push(along(run, f))
  if (!out.length) out.push(g.mid)
  return out
}

const overlaps = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]

// 배지 자리(D570) — 루프 이름 알약 · 사람 승인 알약 · 병렬 표지를 그 엣지의 길 위에서 고른다. 카드나 먼저 놓인 배지에 닿지 않는 자리가 닿는 자리보다
// 늘 낫고(남의 선이 몇 개 지나든 — 닿음에 1000, 선 하나에 10 을 매기던 판은 선이 백 개 지나는 빈 자리를 닿는 자리에 지게 했다), 같은 쪽끼리는 남의 선이
// 덜 지나는 자리다(같으면 먼저 본 후보). 몇 개의 비율 자리가 모두 닿으면 길 전체를 2px 간격으로 다시 보고, 그래도 다 닿으면 같은 엣지에 먼저 놓인 배지와
// 이 배지가 카드에 안 닿는 자리를 막고 선 먼저 놓인 배지(다른 엣지 것도)를 함께 다시 고른다(jointSpots — 먼저 놓인 배지를 옮기면 비켜 설 자리가 있다).
// 그래도 닿는 것은 대개 길이 짧아 한 엣지의 배지가 길 위에 다 들지 않는 때다 — 그 엣지에 먼저 놓인 배지 곁, 길에 수직인 쪽도 같은 비교로 본다(카드 사이
// 51px 아래에서 승인 알약과 병렬 표지가 포개지던 자리. 그 배지만 길 밖이다). 놓는 차례는 루프 알약 → 승인 → 병렬, 같은 종류 안에서는 엣지 순서다. 모양에
// badges: { label?, approval?, parallel? } — 각 [x, y] — 를 싣는다. 엣지 사양의 badges 는 graph.js 가 정한다(무엇을 그릴지 — 여기서는 어디에 그릴지만)
function placeBadges(out, rects, edges, o) {
  const specs = []
  for (const e of edges) {
    if (!out[e.id] || !e.badges) continue
    const { label, approval, parallel } = e.badges
    if (label) specs.push({ id: e.id, kind: 'label', w: loopPillWidth(label), h: BADGE.loopH, rank: 0 })
    if (approval) specs.push({ id: e.id, kind: 'approval', w: BADGE.approval[0], h: BADGE.approval[1], rank: 1 })
    if (parallel) specs.push({ id: e.id, kind: 'parallel', w: BADGE.parallel[0], h: BADGE.parallel[1], rank: 2 })
  }
  if (!specs.length) return
  specs.sort((a, b) => a.rank - b.rank)
  const lines = new Map(Object.keys(out).map((id) => [id, polyline(out[id], o)]))
  const dots = [...lines].map(([id, pts]) => /** @type {const} */ ([id, resample(pts, 4)]))
  const cards = rects.map((r) => grown(r, o.badgeGap))
  const pad = (box) => [box[0] - o.badgeGap, box[1] - o.badgeGap, box[2] + o.badgeGap, box[3] + o.badgeGap]
  // 한 자리 — 카드나 다른 배지(others)에 닿는가, 남의 선이 몇 개 지나는가
  const rate = (b, p, others) => {
    const box = [p[0] - b.w / 2, p[1] - b.h / 2, p[0] + b.w / 2, p[1] + b.h / 2]
    const hit = cards.some((c) => overlaps(c, box)) || others.some((t) => overlaps(t.box, pad(box)))
    let crossed = 0
    for (const [id, pts] of dots) if (id !== b.id && pts.some(([x, y]) => x > box[0] && x < box[2] && y > box[1] && y < box[3])) crossed++
    return { p, box, hit, crossed }
  }
  const better = (r, best) => !best || r.hit < best.hit || (r.hit === best.hit && r.crossed < best.crossed)
  const taken = []
  // 한 배지가 제 엣지의 길 위에 설 자리 전부(2px) — 길이 짧아 끝 여유 안에 자리가 없으면 기본 후보(없으면 가운데)
  const spotsOf = (s, others) => {
    const fine = candidates(out[s.id], lines.get(s.id), s, 2)
    return (fine.length ? fine : candidates(out[s.id], lines.get(s.id), s)).map((p) => rate(s, p, others))
  }
  const move = (t, r) => {
    t.box = r.box
    out[t.spec.id].badges = { ...out[t.spec.id].badges, [t.spec.kind]: [r.p[0], r.p[1]] }
  }
  for (const b of specs) {
    const g = out[b.id]
    const pick = (spots, best) => {
      for (const p of spots) {
        const r = rate(b, p, taken)
        if (better(r, best)) best = r
        if (!r.hit && !r.crossed) break
      }
      return best
    }
    let best = pick(candidates(g, lines.get(b.id), b), null)
    if (best.hit) best = pick(candidates(g, lines.get(b.id), b, 2), best)
    if (best.hit) {
      // 같은 엣지에 먼저 놓인 배지와, 이 배지가 카드에 안 닿는 자리를 막고 선 먼저 놓인 배지(다른 엣지 것도)를 함께 다시 고른다. 다른 엣지 것은 가운데에서
      // 가까운 자리를 막는 것부터 여섯까지이고 조합 찾기는 걸음 한도에서 멈춘다(jointSpots) — 막는 배지를 모두 들여 끝까지 찾던 판은 같은 두 카드 사이의
      // 승인 엣지 스물에서 25초 넘게 돌았다(#392 Codex 1회차). 여섯 아래로 줄이면 그 다발에서 알약이 더 포갰다(셋이면 18쌍, 여섯 이상이면 4쌍)
      const blockers = new Set()
      for (const r of spotsOf(b, [])) {
        if (r.hit) continue
        for (const t of taken) if (t.spec.id !== b.id && blockers.size < 6 && overlaps(t.box, pad(r.box))) blockers.add(t)
      }
      const group = taken.filter((t) => t.spec.id === b.id || blockers.has(t))
      const others = taken.filter((t) => !group.includes(t))
      const joint = group.length ? jointSpots([...group.map((t) => t.spec), b], (s) => spotsOf(s, others), pad) : null
      if (joint) {
        group.forEach((t, i) => move(t, joint[i]))
        best = joint[group.length]
      }
    }
    if (best.hit) {
      // 길이 짧아 한 엣지의 배지가 길 위에 다 들지 않는다 — 먼저 놓인 배지 곁, 길에 수직인 쪽(가로 길이면 위 · 아래)도 본다. 시작점의 손잡이 둘레(handleOut)와
      // 끝점의 7px 꺾쇠 둘레(8px)에 닿는 자리는 뺀다 — 길 위의 후보가 끝 여유를 두는 것과 같은 까닭이다(꺾쇠를 덮었다, #392 Codex 1회차)
      const line = lines.get(b.id)
      const [[x0, y0], [x1, y1]] = [line[0], line[line.length - 1]]
      const ends = [[x0 - o.handleOut, y0 - o.handleOut, x0 + o.handleOut, y0 + o.handleOut], [x1 - 8, y1 - 8, x1 + 8, y1 + 8]]
      const clearOfEnds = ([x, y]) => !ends.some((e) => overlaps(e, [x - b.w / 2, y - b.h / 2, x + b.w / 2, y + b.h / 2]))
      for (const t of taken.filter((t) => t.spec.id === b.id)) {
        const [cx, cy] = [(t.box[0] + t.box[2]) / 2, (t.box[1] + t.box[3]) / 2]
        const beside = flatAt(line, t.box) ? [[cx, t.box[1] - o.badgeGap - b.h / 2], [cx, t.box[3] + o.badgeGap + b.h / 2]]
          : [[t.box[0] - o.badgeGap - b.w / 2, cy], [t.box[2] + o.badgeGap + b.w / 2, cy]]
        best = pick(beside.filter(clearOfEnds), best)
      }
    }
    taken.push({ spec: b, box: best.box })
    g.badges = { ...g.badges, [b.kind]: [best.p[0], best.p[1]] }
  }
}

// 꺾은선에서 상자를 지나는 가장 긴 선분이 가로인가 — 라우터 길이 배지 아래에서 몇 px 꺾여도 길의 방향을 읽는다(가장 가까운 선분만 보면 그 꺾임의 세로
// 선분을 읽어 카드 쪽으로 붙였다). 지나는 선분이 없으면 가로로 본다
function flatAt(line, box) {
  let len = -1, flat = true
  for (let i = 1; i < line.length; i++) {
    const [a, b] = [line[i - 1], line[i]]
    const dx = b[0] - a[0], dy = b[1] - a[1]
    if (hitsRect(a, b, box) && dx * dx + dy * dy > len) {
      len = dx * dx + dy * dy
      flat = Math.abs(dx) >= Math.abs(dy)
    }
  }
  return flat
}

// 배지 여럿을 함께 놓는다 — 배지마다 제 엣지의 길 위 자리(spotsOf) 가운데 카드 · 함께 놓지 않는 배지에 닿지 않는 것만 보고, 서로 닿지 않는 조합 가운데 남의
// 선이 가장 덜 지나는 것을 고른다(같으면 먼저 찾은 것 — 자리가 가운데에서 가까운 차례라 앞 배지가 가운데에 남는다). 그런 조합이 없으면 null. 찾기는 budget
// 걸음에서 멈추고 그때까지 찾은 가장 나은 조합을 쓴다(무작위 배치 3,322개에서 가장 긴 찾기가 693걸음이다)
function jointSpots(group, spotsOf, pad, budget = 10000) {
  const spots = group.map((b) => spotsOf(b).filter((r) => !r.hit))
  if (spots.some((s) => !s.length)) return null
  /** @type {{ picks: Array<{ p: number[], box: number[], hit: boolean, crossed: number }>, crossed: number } | null} */
  let best = null
  const walk = (i, chosen, crossed) => {
    if (--budget < 0 || (best && crossed >= best.crossed)) return
    if (i === group.length) { best = { picks: [...chosen], crossed }; return }
    for (const r of spots[i]) {
      if (chosen.some((c) => overlaps(c.box, pad(r.box)))) continue
      chosen.push(r)
      walk(i + 1, chosen, crossed + r.crossed)
      chosen.pop()
    }
  }
  walk(0, [], 0)
  return best && best.picks
}

/**
 * 엣지마다 그릴 모양.
 *   rects  [{ id, x, y, w, h }] — 카드 상자(graph.js nodeRect)
 *   edges  [{ id, source, target, loop, toEntry, badges? }] — graph.js buildLayout 의 routeEdges(loop · toEntry 는 graph.js 의 판정이다 — 여기서 다시 판정하지 않는다).
 *          badges 는 그 엣지에 설 배지 { label(루프 알약의 글), approval, parallel } — 자리는 여기서 고른다
 *   routes routeAll 의 출력(엣지 id → { points, label, radii, ok }) — 곡선의 끝 높이(라우터가 나눈 손잡이)와 curve · lane 을 못 낸 엣지의 길
 *   lanes  loopLanes 의 출력 — 없으면 여기서 놓는다(라우터를 먼저 부르지 않은 호출)
 * 같은 두 카드 사이의 정방향 여럿은 라우터가 나눈 손잡이로 평행한 곡선이 된다 — 손잡이를 못 나눠 끝이 같으면 둘째부터 라우터의 길이다.
 * 돌려주는 값: 엣지 id → { shape: 'curve' | 'route' | 'lane', points, mid, end, handles, radii?, radius?, side?, badges? }. 끝점이 없는 엣지와 길이 없는 엣지는 빠진다.
 */
export function edgePaths(rects, edges, routes = {}, lanes = null, curves = null, opts = {}) {
  const o = { ...PATH_DEFAULTS, ...opts }
  const byId = new Map()
  for (const r of rects) byId.set(r.id, r)
  const laneOf = lanes || loopLanes(rects, edges, opts)
  const bent = curves || keepCurves(rects, edges, routes, curveFits(rects, edges, routeEnds(routes), opts), opts, Object.values(laneOf).map((g) => g.points))
  const out = Object.create(null)
  for (const e of edges) {
    const s = byId.get(e.source), t = byId.get(e.target)
    if (!s || !t) continue
    const handles = [s.x + s.w + o.handleOut, s.y + s.h / 2, t.x - o.handleOut, t.y + t.h / 2]
    if (e.loop) {
      const g = laneOf[e.id] || routeOf(routes[e.id], s, t)
      if (g) out[e.id] = { ...g, handles }
      continue
    }
    // 곡선의 끝은 라우터가 나눠 준 손잡이 높이다(D570)
    const curve = bent.has(e.id) ? curveOf(s, t, rects, o, ...endsOf(routes[e.id], s, t)) : null
    const g = curve || routeOf(routes[e.id], s, t)
    if (g) out[e.id] = { ...g, handles }
  }
  placeBadges(out, rects, edges, o)
  return out
}

// 엣지의 두 끝 높이 — 라우터의 길이 있으면 그 끝(나눈 손잡이), 없으면 두 변의 가운데
const endsOf = (route, s, t) => (route?.points?.length >= 2
  ? [route.points[0][1], route.points[route.points.length - 1][1]] : [s.y + s.h / 2, t.y + t.h / 2])
const routeEnds = (routes) => new Map(Object.entries(routes || {}).map(([id, r]) => [id, endsOf(r)]))

/** 곡선 후보(D570) — 정방향 가운데 두 끝 높이(ends — 엣지 id → [소스 쪽 y, 타깃 쪽 y], 없으면 변 가운데)로 그린 곡선이 남의 카드를 안 지나는 엣지들.
 *  같은 두 끝을 둘이 쓰면(손잡이를 못 나눴다 — 곡선이 한 줄로 포개진다) 앞의 것만 */
export function curveFits(rects, edges, ends = new Map(), opts = {}) {
  const o = { ...PATH_DEFAULTS, ...opts }
  const byId = new Map(rects.map((r) => [r.id, r]))
  const out = new Set()
  const seen = new Set()
  for (const e of edges) {
    if (e.loop) continue
    const s = byId.get(e.source), t = byId.get(e.target)
    if (!s || !t) continue
    const y = ends.get(e.id) || [s.y + s.h / 2, t.y + t.h / 2]
    const key = JSON.stringify([e.source, e.target, ...y])
    if (seen.has(key) || !curveOf(s, t, rects, o, ...y)) continue
    seen.add(key)
    out.add(e.id)
  }
  return out
}

/** 곡선으로 남길 것(D570) — 후보 가운데 그려질 직각 길(곡선이 아닌 엣지의 라우터 길과 drawn — 먼저 놓인 둘레 길)을 건너는 곡선은 그 엣지의 직각 길로 바꾼다. 라우터는 손잡이 순서와 레인을
 *  직각 길끼리 건너지 않게 정하는데, 곡선은 채널 전체에서 완만하게 오르내려 손잡이 앞에서 꺾는 직각 길과 엇갈린다. 바꾼 길이 덜 건널 때만 바꾸고(어차피 건너는
 *  자리면 곡선을 둔다), 바뀐 길이 다른 곡선을 건널 수 있으니 바꿀 것이 없을 때까지 되풀이한다(곡선만 줄어드니 끝난다). 직각 길이 없는 팀(참조 그림)는 그대로다 */
export function keepCurves(rects, edges, routes, candidates, opts = {}, drawn = []) {
  const o = { ...PATH_DEFAULTS, ...opts }
  const byId = new Map(rects.map((r) => [r.id, r]))
  const keep = new Set(candidates)
  for (let changed = true; changed;) {
    changed = false
    const lines = [...Object.keys(routes || {}).filter((id) => !keep.has(id)).map((id) => routes[id].points), ...drawn]
    for (const e of edges) {
      if (!keep.has(e.id)) continue
      const s = byId.get(e.source), t = byId.get(e.target), r = routes?.[e.id]
      const c = s && t ? curveOf(s, t, rects, o, ...endsOf(r, s, t)) : null
      if (c && r && lines.length) {
        const curve = polyline(c, o)
        const was = lines.reduce((n, pts) => n + crossCount(curve, pts), 0)
        if (!was || lines.reduce((n, pts) => n + crossCount(r.points, pts), 0) >= was) continue
      } else if (c) continue
      keep.delete(e.id)
      changed = true
      break
    }
  }
  return keep
}

// 두 꺾은선이 건너는 수 — 끝점을 나누는 건넘은 세지 않는다
function crossCount(a, b) {
  let n = 0
  for (let i = 0; i + 1 < a.length; i++) {
    const [p, q] = [a[i], a[i + 1]]
    for (let j = 0; j + 1 < b.length; j++) {
      const [r, s] = [b[j], b[j + 1]]
      const d1 = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
      const d2 = (q[0] - p[0]) * (s[1] - p[1]) - (q[1] - p[1]) * (s[0] - p[0])
      const d3 = (s[0] - r[0]) * (p[1] - r[1]) - (s[1] - r[1]) * (p[0] - r[0])
      const d4 = (s[0] - r[0]) * (q[1] - r[1]) - (s[1] - r[1]) * (q[0] - r[0])
      if (d1 * d2 < 0 && d3 * d4 < 0) n++
    }
  }
  return n
}

/** 모양 → SVG 경로 d. route 는 라우터의 둥근 모서리(radius · 꼭짓점별 radii), lane 은 자기 반경이다 */
export function geometryPath(g, radius = 16) {
  if (g.shape === 'curve') {
    const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = g.points
    return `M ${x0} ${y0} C ${x1} ${y1} ${x2} ${y2} ${x3} ${y3}`
  }
  if (g.shape === 'lane') return roundedPath(g.points, g.radius ?? radius)
  return roundedPath(g.points, radius, g.radii)
}

/** 모양의 축소판 — 점마다 at(점 → 점), 반경은 s 배다(MiniPreview 가 캔버스와 같은 모양을 작게 그린다) */
export function scaleGeometry(g, at, s) {
  return {
    ...g, points: g.points.map(at), mid: at(g.mid), end: at(g.end),
    ...(g.radius != null ? { radius: g.radius * s } : {}),
    // 비어 있는 반경(null — "기본 반경")은 그대로 둔다. 0 으로 바꾸면 그 모서리가 각이 지고 S 곡선이 꺼진다
    ...(g.radii ? { radii: Object.fromEntries(Object.entries(g.radii).map(([k, v]) => [k, v == null ? v : v * s])) } : {}),
    ...(g.badges ? { badges: Object.fromEntries(Object.entries(g.badges).map(([k, p]) => [k, at(p)])) } : {}),
  }
}

/** 모든 모양을 덮는 상자 { minX, minY, maxX, maxY } — 베지어는 조절점의 상자 안에 든다. 모양이 없으면 null */
export function pathsBounds(paths) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const g of Object.values(paths || {})) {
    for (const [x, y] of g.points) {
      minX = Math.min(minX, x); maxX = Math.max(maxX, x)
      minY = Math.min(minY, y); maxY = Math.max(maxY, y)
    }
  }
  return Number.isFinite(minX) ? { minX, minY, maxX, maxY } : null
}
