// 스웜 지도의 자리 계산(D765) — 장부 문서 하나를 노드 · 엣지의 좌표로 옮긴다. 순수 함수다(tests/node/swarm-layout.test.mjs).
//
// 왼쪽에서 오른쪽으로 읽는다:  코디네이터(+ 줄 선 조각)  →  [ 에이전트  →  세션 타일 ]  →  합치기
//   · 에이전트와 그 세션들은 옅은 판(lane) 하나에 담긴다. 합치기로 가는 선은 세션마다가 아니라 판마다 하나라 세션이 수백이어도 선이 엉키지 않는다.
//   · 판 안의 한 줄(row)은 차례로 한 일이고, 함께 돌던 일은 서로 다른 줄에 선다. 줄이 다 차면 다음 일은 아래의 새 줄에서 시작한다 -
//     적은 일꾼이 오래 도는 스웜도 옆으로 끝없이 길어지지 않는다. 한 줄에 몇 칸을 세울지는 지도가 놓인 칸을 보고 고른다(`shapeOf`) — 글이 가장 크게 읽히는 수다.
//   · 타일은 한 번 놓이면 제 에이전트 안에서 움직이지 않는다 — 줄은 시작한 순서대로 "그때 비어 있던 첫 줄" 이고, 뒤에 온 일은 앞의 자리를 바꾸지 않는다.
//   · 세션이 많아지면 타일을 줄인다(full → small). 글이 안 읽히는 큰 그림보다 한눈에 들어오는 작은 그림이 낫고, 자세한 것은 누르면 옆 칸이 말한다.
//   · 더 많아지면(dot → speck) 에이전트마다 점 판 하나가 된다(D851). 시작한 순서대로 왼쪽에서 오른쪽, 위에서 아래로 놓이고 함께 돌았는지는 말하지 않는다 -
//     천이 함께 도는 스웜에 줄을 천 개 세우면 지도가 실 한 가닥이 된다. 점은 노드가 아니라 그림이라 만 개여도 화면이 느려지지 않는다.
import { mainSession, partsOf, PLAN, queueOf, sessionById, sessionsBySeat, sessionsOf, sessionsOfItem, sessionState, splitSession } from './swarm.js'

export const CARD = { w: 248, h: 64 }                       // 코디네이터 · 에이전트 · 합치기
export const QUEUE = { head: 34, row: 26, pad: 8, rows: 8 } // 코디네이터 카드 안에 이어지는 줄 선 조각
export const TILE = {
  full: { w: 212, h: 52, gx: 20, gy: 10, cols: 4 },         // `cols` 는 한 줄의 상한이다
  small: { w: 156, h: 32, gx: 14, gy: 8, cols: 6 },
  dot: { w: 26, h: 26, gx: 5, gy: 5, cols: 60 },
  speck: { w: 8, h: 8, gx: 2, gy: 2, cols: 400 },
}
export const LANE = 14                                      // 판의 안쪽 여백
const TILE_MAX = { full: 48, small: 180, dot: 1000 }
/** 세션이 낱낱의 타일이 아니라 에이전트마다 점 판 하나로 서나. */
export const isField = (density) => density === 'dot' || density === 'speck'
const GAP = { desk: 84, tiles: 60, merge: 84, seat: 22, lane: 16 }
const SEATS_SHOWN = 8                                       // 일한 적 없는 에이전트는 이 수까지만 — 나머지는 한 장으로 접는다
const HANDOVER = 0.25                                       // 앞 세션의 끝과 다음 세션의 시작이 이만큼(초) 겹쳐도 같은 자리로 본다

/** 지금까지 가장 많이 함께 돈 수 — 사람이 정한 수가 없으면(Auto) 줄이 적어도 이만큼은 선다. */
export function peakOf(sessions) {
  const ends = sessions.map((s) => s.end ?? Infinity).sort((a, b) => a - b)
  let [most, over] = [0, 0]
  sessions.forEach((s, i) => {                              // `sessionsOf` 는 시작한 순서다
    while (ends[over] <= s.start + HANDOVER) over += 1
    most = Math.max(most, i + 1 - over)
  })
  return most
}

/** 타일의 크기 — 세션과 조각 가운데 많은 쪽으로 정한다(둘 다 늘기만 하므로 한 번 작아지면 되돌아가지 않는다). */
export function densityOf(sessions, total) {
  const n = Math.max(sessions || 0, total || 0)
  return Object.keys(TILE_MAX).find((d) => n <= TILE_MAX[d]) || 'speck'
}

const widthOf = (tile, columns) => CARD.w * 3 + GAP.desk + GAP.tiles + columns * (tile.w + tile.gx) - tile.gx + LANE + GAP.merge
const WORTH = 1.15                                          // 그림이 이만큼 커지지 않으면 이미 선 타일을 옮기지 않는다
const NEAR_BEST = 0.97                                      // 이만큼이면 같은 크기로 보고 칸이 많은 쪽을 고른다 — 차례가 옆으로 읽힌다

/**
 * 타일의 크기와 한 줄의 칸 수 `{ density, cols }` — 칸이 적으면 지도가 좁고 길어지고, 많으면 넓고 납작해진다. 놓인 칸(`room` `{ w, h }` px)에 맞췄을 때 가장 큰 그림이 되는 수를 고른다.
 * 끝났을 때의 세션 수로 재므로 스웜이 도는 동안에는 바뀌지 않는다. 조각이 늘거나 창이 달라져도 `WORTH` 만큼 커지지 않으면 `last` 를 지키고(타일이 자리를 옮기는 값을 치를 만해야 한다),
 * `hold`(사람이 지도를 옮겨 놓았다)면 그대로 둔다. 아직 나누지 않았거나 놓인 칸을 모르면 `cols` 가 null 이고 배치는 상한을 쓴다.
 */
export function shapeOf(doc, room, last = null, hold = false) {
  const sessions = doc ? sessionsOf(doc).length : 0
  const pieces = doc?.counts?.total || 0
  const density = densityOf(sessions, pieces)
  const tile = TILE[density]
  const now = last?.density === density ? last.cols : null
  const total = Math.max(sessions, pieces * (doc?.spec?.check === 'peer' ? 2 : 1))
  if (!total || !(room?.w > 0) || !(room?.h > 0) || (hold && now)) return { density, cols: now }
  const lanes = Math.min(SEATS_SHOWN, Math.max(1, (doc.seats || []).length))
  const atOnce = isField(density) ? 0 : Math.min(total, doc.limits?.max_workers || peakOf(sessionsOf(doc)))
  const scale = (cols) => {
    const rows = Math.max(Math.ceil(total / cols) + (lanes - 1) / 2, atOnce) / lanes      // 줄은 에이전트마다 끝이 남는다 — 평균 반 줄씩
    const height = lanes * (Math.max(CARD.h, rows * (tile.h + tile.gy) - tile.gy) + LANE * 2) + (lanes - 1) * GAP.lane
    return Math.min(1, room.w / widthOf(tile, cols), room.h / height)
  }
  const sizes = Array.from({ length: tile.cols }, (_, i) => scale(i + 1))
  const best = Math.max(...sizes)
  if (now && sizes[now - 1] * WORTH >= best) return { density, cols: now }
  let cols = tile.cols
  while (sizes[cols - 1] < best * NEAR_BEST) cols -= 1
  return { density, cols }
}

/** 한 에이전트의 세션들을 줄로 나눈다 — 시작한 순서로, 그때 비어 있고 자리가 남은 첫 줄에. 도는 세션은 줄을 붙들고 있고, `cols` 개가 찬 줄은 닫힌다. */
export function rowsOf(sessions, cols = Infinity) {
  const rows = []
  for (const s of sessions) {
    let at = rows.findIndex((r) => r.cells.length < cols && r.until !== null && r.until <= s.start + HANDOVER)
    if (at < 0) at = rows.push({ until: null, cells: [] }) - 1
    rows[at].cells.push(s)
    rows[at].until = s.end
  }
  return rows.map((r) => r.cells)
}

// ── 점 판 ──
const cellAt = (i, cols, tile) => ({ x: (i % cols) * (tile.w + tile.gx), y: Math.floor(i / cols) * (tile.h + tile.gy), w: tile.w, h: tile.h })
/** 점 판의 `i` 번째 칸 `{x, y, w, h}` — 판의 왼쪽 위에서 잰다. */
export const fieldCell = ({ cols, tile }, i) => cellAt(i, cols, tile)
/** 점 판의 한 자리(판의 왼쪽 위에서 잰 px)에 선 세션의 번호 — 칸 사이의 틈은 가까운 칸으로 친다. 아무도 없으면 -1. */
export function fieldHit({ sessions, cols, tile }, x, y) {
  const c = Math.floor((x + tile.gx / 2) / (tile.w + tile.gx))
  const i = Math.floor((y + tile.gy / 2) / (tile.h + tile.gy)) * cols + c
  return c >= 0 && c < cols && i >= 0 && i < sessions.length ? i : -1
}

// 상태마다 모양이 다르다 — 끝남 = 찬 점(굵기가 지름인 선의 둥근 끝), 도는 중 = 고리, 실패 = 가위표, 살펴볼 것 = 세모, 멈춤 = 짧은 줄. `u` 는 칸의 절반이다
const n1 = (v) => Math.round(v * 10) / 10
const DOT = {
  ok: () => 'h.01',
  live: (u) => { const r = n1(u * 0.6); return `m${-r},0a${r},${r} 0 1 0 ${2 * r},0a${r},${r} 0 1 0 ${-2 * r},0` },
  err: (u) => { const k = n1(u * 0.5); return `m${-k},${-k}l${2 * k},${2 * k}m0,${-2 * k}l${-2 * k},${2 * k}` },
  warn: (u) => { const k = n1(u * 0.6); return `m0,${-k}l${k},${n1(k * 1.8)}h${-2 * k}z` },
  idle: (u) => { const k = n1(u * 0.5); return `m${-k},0h${2 * k}` },
}
const PLATE = 500                                           // 한 판에 그리는 점 — 상태가 바뀌면 그 점이 든 판만 다시 그려진다
/** 점 판의 그림 — 점 `PLATE` 개마다 `{ 상태의 색(tone): 길 }` 하나. */
export function fieldDots({ sessions, cols, tile }) {
  const shapes = Object.fromEntries(Object.entries(DOT).map(([tone, shape]) => [tone, shape(tile.w / 2)]))
  const plates = []
  sessions.forEach((s, i) => {
    if (i % PLATE === 0) plates.push({})
    const { tone } = sessionState(s)
    const look = shapes[tone] ? tone : 'idle'
    const at = cellAt(i, cols, tile)
    const plate = plates[plates.length - 1]
    plate[look] = `${plate[look] || ''}M${at.x + tile.w / 2},${at.y + tile.h / 2}${shapes[look]}`
  })
  return plates
}
// 놓인 칸을 모를 때의 칸 수 — 가로가 조금 긴 네모다
const squareOf = (n) => Math.max(1, Math.ceil(Math.sqrt(n * 1.5)))

/** 그릴 에이전트들과 접은 에이전트들 — 한 번이라도 일한 자리는 늘 그리고, 노는 자리는 빈 만큼만 그린다. */
export function shownSeats(doc, sessions, expanded = false) {
  const busy = new Set(sessions.map((s) => s.seat))
  const seats = doc?.seats || []
  if (expanded || seats.length <= SEATS_SHOWN) return { shown: seats, folded: [] }
  let room = Math.max(0, SEATS_SHOWN - seats.filter((s) => busy.has(s.id)).length)
  const shown = seats.filter((s) => busy.has(s.id) || room-- > 0)
  return { shown, folded: seats.filter((s) => !shown.includes(s)) }
}

const box = (id, type, x, y, size, data) => ({ id, type, x: Math.round(x), y: Math.round(y), w: Math.round(size.w), h: Math.round(size.h), data })

/** 줄 선 조각 목록의 높이(코디네이터 카드에 이어지는 부분). 줄 수를 넘으면 `N more` 한 줄이 붙는다. */
export function queueHeight(count) {
  if (!count) return 0
  const rows = Math.min(count, QUEUE.rows) + (count > QUEUE.rows ? 1 : 0)
  return QUEUE.head + rows * QUEUE.row + QUEUE.pad
}

// 두 카드를 잇는 선 `{ d, len }` — 두 끝에서 수평으로 나가고 들어오는 곡선이다. 높이가 같으면 곧은 선이 된다. `len` 은 선 위를 흐르는 빛의 빠르기를 고르게 하는 데 쓴다
const SAMPLES = 12
function curve(x1, y1, x2, y2) {
  const k = Math.round((x2 - x1) * 0.5)
  const at = (t) => { const u = 1 - t; const [a, b, c, e] = [u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3]; return [a * x1 + b * (x1 + k) + c * (x2 - k) + e * x2, (a + b) * y1 + (c + e) * y2] }
  let len = 0
  for (let i = 1; i <= SAMPLES; i += 1) { const [p, q] = [at((i - 1) / SAMPLES), at(i / SAMPLES)]; len += Math.hypot(q[0] - p[0], q[1] - p[1]) }
  return { d: `M${x1},${y1} C${x1 + k},${y1} ${x2 - k},${y2} ${x2},${y2}`, len: Math.round(len) }
}

/**
 * 지도 한 장. `{ density, nodes[{id, type, x, y, w, h, data}], edges[{id, source, target, d, len, flow, tone, trunk}], width, height, at }`. `at(id)` 는 카드나 세션이 선 자리다 — 점 판의 점도 답한다.
 * 엣지의 `d` 는 그릴 길이고 두 끝이 카드의 테두리에 닿는다. `flow` 면 지금 일이 흐르는 선, `tone: 'ahead'` 는 아직 오지 않은 일의 선이고,
 * `trunk` 는 큰 카드끼리(코디네이터 → 에이전트 → 합치기) 잇는 줄기다.
 * 돌기 전의 팀(Studio 의 설계도)과 막 시작한 스웜은 같은 그림이다 — 세션이 생기면 그 자리에서 타일이 자란다. `cols` 는 `shapeOf` 가 고른 한 줄의 칸 수다.
 */
export function layoutSwarm(doc, { expanded = false, cols = null } = {}) {
  if (!doc) return { density: 'full', nodes: [], edges: [], width: 0, height: 0, at: () => null }
  const plan = doc.phase === PLAN
  const sessions = sessionsOf(doc)
  const density = densityOf(sessions.length, doc.counts?.total)
  const tile = TILE[density]
  const field = isField(density)
  const most = Math.min(cols || (field ? squareOf(Math.max(sessions.length, doc.counts?.total || 0)) : tile.cols), tile.cols)
  const { shown, folded } = plan ? { shown: doc.seats || [], folded: [] } : shownSeats(doc, sessions, expanded)
  const queue = plan ? [] : queueOf(doc)
  // 자리마다의 세션 — 점 판이면 몇 줄 몇 칸인지만 알면 되고, 타일이면 줄마다 누가 서는지를 안다
  const grids = new Map(shown.map(({ id }) => {
    const mine = sessionsBySeat(doc).get(id) || []
    const lines = field ? [] : rowsOf(mine, most)
    return [id, { mine, lines, rows: field ? Math.ceil(mine.length / most) : lines.length, wide: field ? Math.min(mine.length, most) : Math.max(0, ...lines.map((cells) => cells.length)) }]
  }))
  const columns = Math.max(0, ...[...grids.values()].map((g) => g.wide))
  const xSeat = CARD.w + GAP.desk
  const xTile = xSeat + CARD.w + GAP.tiles
  const xEnd = columns ? xTile + columns * (tile.w + tile.gx) - tile.gx + LANE : xSeat + CARD.w
  const xMerge = xEnd + GAP.merge

  // 에이전트마다 한 덩이 — 일한 적이 있으면 카드와 세션 줄이 판 하나에 담기고, 없으면 카드만 선다
  const lanes = []
  const blocks = []
  const seats = []                                          // 카드의 가운데 높이 — 코디네이터에서 오는 선이 닿는 자리
  const ends = []                                           // 합치기로 가는 선이 나오는 자리
  let y = 0
  let framed = false                                        // 바로 위의 덩이가 판인가 — 판끼리는 조금 더 붙인다
  for (const seat of shown) {
    const { mine, lines, rows, wide } = grids.get(seat.id)
    const tall = rows ? rows * (tile.h + tile.gy) - tile.gy : 0
    const inner = Math.max(CARD.h, tall)
    const h = rows ? inner + LANE * 2 : CARD.h
    if (y) y += framed && rows ? GAP.lane : GAP.seat
    framed = rows > 0
    const mid = Math.round(y + h / 2)
    const top = Math.round(mid - tall / 2)
    const id = `seat:${seat.id}`
    if (rows) lanes.push(box(`lane:${seat.id}`, 'lane', xSeat - LANE, y, { w: xEnd - xSeat + LANE, h }, { seat }))
    const cells = lines.flatMap((line, r) => line.map((s, c) => ({ s, r, c, x: xTile + c * (tile.w + tile.gx), y: top + r * (tile.h + tile.gy), from: c ? line[c - 1].id : id })))
    const dots = field && rows ? box(`field:${seat.id}`, 'field', xTile, top, { w: wide * (tile.w + tile.gx) - tile.gx, h: tall }, { seat, sessions: mine, cols: most, tile }) : null
    blocks.push(box(id, 'seat', xSeat, mid - CARD.h / 2, CARD, { seat }), ...cells.map((c) => box(c.s.id, 'session', c.x, c.y, tile, { session: c.s, density })), ...(dots ? [dots] : []))
    seats.push({ seat, id, mid, cells, dots })
    if (!seat.loose && (rows || !columns)) ends.push({ id: `m>${seat.id}`, source: id, x: rows ? xEnd : xSeat + CARD.w, y: mid, open: seat.active > 0 || !rows })
    y += h
  }
  if (folded.length) {
    if (y) y += GAP.seat
    blocks.push(box('seats:more', 'more', xSeat, y, { w: CARD.w, h: 36 }, { seats: folded }))
    seats.push({ id: 'seats:more', mid: y + 18, cells: [], idle: true })
    y += 36
  }
  // 코디네이터와 합치기는 에이전트들의 세로 가운데에 선다. 설계도의 마지막 한 장(에이전트를 더하는 단추)은 가운데를 재는 데 넣지 않는다
  const height = Math.max(CARD.h, y)
  const mid = Math.round(height / 2)
  if (plan) {
    blocks.push(box('add', 'add', xSeat, y + GAP.seat, { w: CARD.w, h: 36 }, {}))
    y += GAP.seat + 36
  }
  // (배열의 순서가 Tab 의 순서다 — 읽는 차례대로 코디네이터와 줄 선 조각 · 에이전트와 그 세션 · 합치기)
  const nodes = [...lanes, box('desk', 'desk', 0, mid - CARD.h / 2, { w: CARD.w, h: CARD.h + queueHeight(queue.length) }, { queue }), ...blocks,
    box('merge', 'merge', xMerge, mid - CARD.h / 2, CARD, {})]

  const edges = []
  for (const { seat, id, mid: at, cells, dots, idle } of seats) {
    if (seat?.loose) continue
    edges.push({ id: `d>${id}`, source: 'desk', target: id, ...curve(CARD.w, mid, xSeat, at), flow: !idle && seat.active > 0, tone: idle ? 'ahead' : null, trunk: true })
    if (dots) edges.push({ id: `f>${seat.id}`, source: id, target: dots.id, ...curve(xSeat + CARD.w, at, dots.x, dots.y + dots.h / 2), flow: seat.active > 0 })
    for (const { s, r, c, x, y: top, from } of cells) {
      const row = top + tile.h / 2
      edges.push({ id: `${seat.id}.${r}.${c}`, source: from, target: s.id, ...(c ? { d: `M${x - tile.gx},${row} L${x},${row}`, len: tile.gx } : curve(xSeat + CARD.w, at, x, row)), flow: s.state === 'running' })
    }
  }
  const merging = doc.phase === 'merging'
  for (const e of ends) edges.push({ id: e.id, source: e.source, target: 'merge', ...curve(e.x, e.y, xMerge, mid), flow: merging, tone: e.open && !plan ? 'ahead' : null, trunk: true })
  if (!ends.length) edges.push({ id: 'd>merge', source: 'desk', target: 'merge', ...curve(CARD.w, mid, xMerge, mid), flow: merging, tone: 'ahead', trunk: true })
  const boxes = new Map(nodes.map((n) => [n.id, n]))
  const dotAt = (id) => {
    const s = field && sessionById(doc, id)
    const on = s && boxes.get(`field:${s.seat}`)
    if (!on) return null
    const cell = cellAt(on.data.sessions.indexOf(s), most, tile)
    return { ...cell, id, x: on.x + cell.x, y: on.y + cell.y }
  }
  return { density, nodes, edges, width: xMerge + CARD.w, height: Math.max(y, ...nodes.map((n) => n.y + n.h)), at: (id) => boxes.get(id) || dotAt(id) }
}

// 꺾인 길 — 모서리를 둥글린다(반지름은 이웃한 두 마디의 절반을 넘지 않는다)
const ROUND = 8
function rounded(points) {
  const path = points.filter((p, i) => !i || p[0] !== points[i - 1][0] || p[1] !== points[i - 1][1])
  const toward = (from, to, r) => { const d = Math.hypot(to[0] - from[0], to[1] - from[1]); return [from[0] + ((to[0] - from[0]) * r) / d, from[1] + ((to[1] - from[1]) * r) / d] }
  let d = `M${path[0]}`
  for (let i = 1; i < path.length - 1; i += 1) {
    const [p, q, n] = [path[i - 1], path[i], path[i + 1]]
    const r = Math.min(ROUND, Math.hypot(q[0] - p[0], q[1] - p[1]) / 2, Math.hypot(n[0] - q[0], n[1] - q[1]) / 2)
    d += ` L${toward(q, p, r)} Q${q} ${toward(q, n, r)}`
  }
  return `${d} L${path[path.length - 1]}`
}

/** 두 타일을 잇는 꺾은 길의 점들 — 줄과 줄, 칸과 칸 사이의 골로만 다녀 다른 타일의 글을 가로지르지 않는다(칸의 자리는 모든 판이 같다). */
export function gutterPath(a, b, tile) {
  const [gx, gy, ay, by] = [tile.gx / 2, tile.gy / 2, a.y + a.h / 2, b.y + b.h / 2]
  if (a.x === b.x) return [[a.x, ay], [a.x - gx, ay], [a.x - gx, by], [b.x, by]]
  const right = b.x > a.x
  const [x1, x2] = right ? [a.x + a.w, b.x] : [a.x, b.x + b.w]
  const [g1, g2] = right ? [x1 + gx, x2 - gx] : [x1 - gx, x2 + gx]
  if (g1 === g2) return [[x1, ay], [g1, ay], [g1, by], [x2, by]]
  const row = by >= ay ? b.y - gy : b.y + b.h + gy          // 오는 쪽에 가까운 골
  return [[x1, ay], [g1, ay], [g1, row], [g2, row], [g2, by], [x2, by]]
}

/** 고른 세션에만 그리는 선 — 이 조각이 기다린 조각들, 같은 조각의 앞뒤 시도, 나눈 세션에서 부분들로 또 부분들에서 합친 세션으로(D852). `{id, source, target, kind: needs | again | parts, d}`.
 *  `map` 은 배치 한 장이다(길을 재는 데 쓴다). */
export function relationEdges(doc, picked, map = null) {
  if (!picked) return []
  const me = sessionById(doc, picked)
  if (!me) return []
  const out = []
  for (const need of me.item.needs || []) {
    const from = sessionsOfItem(doc, need).find((s) => s.kept) || null
    if (from) out.push({ id: `need:${from.id}>${me.id}`, source: from.id, target: me.id, kind: 'needs' })
  }
  const [tries, split] = [sessionsOfItem(doc, me.item.id), splitSession(doc, me.item.id)]
  for (let i = 1; i < tries.length; i += 1) if (tries[i - 1] !== split) out.push({ id: `again:${tries[i - 1].id}>${tries[i].id}`, source: tries[i - 1].id, target: tries[i].id, kind: 'again' })
  const part = (from, to) => { if (from && to) out.push({ id: `part:${from.id}>${to.id}`, source: from.id, target: to.id, kind: 'parts' }) }
  if (split && me.start >= split.start) for (const { id } of partsOf(doc, me.item.id)) part(me === split ? me : mainSession(doc, id), me === split ? mainSession(doc, id) : me)
  if (me.item.parent) {
    const [from, whole] = [splitSession(doc, me.item.parent), mainSession(doc, me.item.parent)]
    part(from, me)
    if (whole !== from) part(me, whole)
  }
  return out.map((e) => {
    const [a, b] = map ? [map.at(e.source), map.at(e.target)] : []
    return a && b ? { ...e, d: rounded(gutterPath(a, b, TILE[map.density])) } : e
  })
}
