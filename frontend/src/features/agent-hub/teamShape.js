// 팀 모양의 배치(D769) - 얼굴을 선으로 잇는 그림 두 가지의 자리와 선이다. 그리기는 TeamShape.jsx 가 한다.
//   treeShape   리더가 위에 서고 팀원이 그 아래에 나란히 선다 - 리더가 그때그때 맡기는 팀
//   flowShape   단계가 왼쪽에서 오른쪽으로 선다 - 차례가 정해진 워크플로. 같은 때 도는 단계는 위아래로 선다
// 자리는 모두 px 이고 글이나 DOM 을 재지 않는다 - 같은 팀은 늘 같은 그림이다. Chat 의 카드(runtime/apps/web/src/nabla/builder/teamShape.ts)는 두 함수의 사본이고
// tests/surface/test_team_shape.py 가 같은 입력으로 둘을 맞춘다.
import { orgOrder, edgeKind } from './orgChart.js'

/** 한 칸의 크기 - w · h 는 칸, pad 는 얼굴 위의 여백, face 는 얼굴의 지름, gap 은 칸 사이. `tight` 는 셋 이상이 위아래로 설 때의 낮은 칸이다 */
export const SHAPE = Object.freeze({
  lead: Object.freeze({ w: 200, h: 132, pad: 8, face: 64 }),
  cell: Object.freeze({ w: 128, h: 134, pad: 12, face: 52, gapX: 28, gapY: 8 }),
  tight: Object.freeze({ w: 128, h: 98, pad: 8, face: 40, gapX: 28, gapY: 4 }),
  treeGap: 4,
  drop: 40,
  perRow: 7,
})

const RADIUS = 12
const LANE = 20                 // 되돌아가는 선이 얼굴 위로 뜨는 높이
const LANE_STEP = 14

const n2 = (value) => Math.round(value * 100) / 100

/** 꺾은선을 둥근 모서리의 길로 */
export function bend(points, radius = RADIUS) {
  const [first, ...rest] = points
  let path = `M${n2(first[0])} ${n2(first[1])}`
  rest.forEach((point, i) => {
    const next = rest[i + 1]
    if (!next) { path += `L${n2(point[0])} ${n2(point[1])}`; return }
    const prev = i ? rest[i - 1] : first
    const before = Math.hypot(point[0] - prev[0], point[1] - prev[1])
    const after = Math.hypot(next[0] - point[0], next[1] - point[1])
    const r = Math.min(radius, before / 2, after / 2)
    if (r < 0.5) { path += `L${n2(point[0])} ${n2(point[1])}`; return }
    const enter = [point[0] - ((point[0] - prev[0]) / before) * r, point[1] - ((point[1] - prev[1]) / before) * r]
    const leave = [point[0] + ((next[0] - point[0]) / after) * r, point[1] + ((next[1] - point[1]) / after) * r]
    path += `L${n2(enter[0])} ${n2(enter[1])}Q${n2(point[0])} ${n2(point[1])} ${n2(leave[0])} ${n2(leave[1])}`
  })
  return path
}

/** 리더 하나와 팀원 `count` 명 - `{ lead, cells, path, width, height }`. 한 줄에 `perRow` 명까지 서고, 넘치면 줄을 고르게 나눈다 */
export function treeShape(count, { lead = SHAPE.lead, cell = SHAPE.cell, gap = SHAPE.treeGap, drop = SHAPE.drop, perRow = SHAPE.perRow } = {}) {
  const rows = Math.max(1, Math.ceil(count / perRow))
  const each = Math.max(1, Math.ceil(count / rows))
  const rowWidth = (n) => n * cell.w + (n - 1) * gap
  const rail = rows > 1 ? 16 : 0                 // 둘째 줄부터의 선이 지나는 왼쪽 길
  const width = Math.max(lead.w, rowWidth(Math.min(each, Math.max(1, count))) + rail * 2)
  const middle = width / 2
  const cells = []
  const lines = []
  for (let row = 0; row * each < count; row += 1) {
    const size = Math.min(each, count - row * each)
    const left = middle - rowWidth(size) / 2
    const y = lead.h + drop + row * (cell.h + drop)
    const bus = y - drop / 2
    const from = row === 0 ? [[middle, lead.h]] : [[middle, lead.h], [middle, lead.h + drop / 2], [rail / 2, lead.h + drop / 2]]
    for (let i = 0; i < size; i += 1) {
      const x = left + i * (cell.w + gap)
      const at = x + cell.w / 2
      cells.push({ x: n2(x), y })
      const end = [at, y + cell.pad - 6]
      lines.push(bend(Math.abs(at - from[from.length - 1][0]) < 1 ? [...from, end] : [...from, [from[from.length - 1][0], bus], [at, bus], end]))
    }
  }
  const height = cells.length ? cells[cells.length - 1].y + cell.h : lead.h
  return { lead: { x: n2(middle - lead.w / 2), y: 0 }, cells, path: lines.join(''), width: n2(width), height }
}

// 화살촉 - 끝점으로 모이는 열린 꺾쇠. 선의 마지막 방향을 따른다
function tipOf(points) {
  const [end, before] = [points[points.length - 1], points[points.length - 2]]
  const length = Math.hypot(end[0] - before[0], end[1] - before[1]) || 1
  const [dx, dy] = [(end[0] - before[0]) / length, (end[1] - before[1]) / length]
  const side = (sign) => `${n2(end[0] - dx * 4.5 - dy * 4.5 * sign)} ${n2(end[1] - dy * 4.5 + dx * 4.5 * sign)}`
  return `M${side(1)}L${n2(end[0])} ${n2(end[1])}L${side(-1)}`
}

/**
 * 단계의 칸과 선 - `places` 는 `[{ id, col, row }]`(row 는 반 칸이 있을 수 있다), `links` 는 `[{ from, to, back?, … }]`.
 * 이웃한 단계는 얼굴에서 얼굴로 바로 잇고, 단계를 건너뛰는 선과 되돌아가는 선은 얼굴 위로 지나간다. 결과의 `links` 에는 `path` · `tip` · `at`(선 가운데)이 붙는다
 */
export function flowShape(places, links = [], { cell = SHAPE.cell } = {}) {
  const spot = new Map(places.map((place) => [place.id, place]))
  const over = (link) => link.back || spot.get(link.to).col - spot.get(link.from).col !== 1
  const known = links.filter((link) => spot.has(link.from) && spot.has(link.to))
  const lift = known.some((link) => over(link) && Math.min(spot.get(link.from).row, spot.get(link.to).row) > 0) ? LANE + 10 : 0
  const x = (place) => place.col * (cell.w + cell.gapX)
  const y = (place) => place.row * (cell.h + cell.gapY + lift)
  const face = (place) => [x(place) + cell.w / 2, y(place) + cell.pad + cell.face / 2]
  const r = cell.face / 2
  // 얼굴 위의 길 - 사이에 선 칸의 얼굴이나 글을 지나게 되면 그 칸들보다 위로 올라간다. 같은 자리를 이미 지나는 선이 있으면 한 단 더 올라간다
  const lanes = []
  const lane = (a, b, height) => {
    const [low, high] = [Math.min(a.col, b.col), Math.max(a.col, b.col)]
    const between = places.filter((place) => place.col >= low && place.col <= high)
    let at = Math.min(face(a)[1], face(b)[1]) - r - height
    if (between.some((place) => y(place) + cell.pad < at + 4 && y(place) + cell.h > at - 4)) at = Math.min(...between.map((place) => face(place)[1])) - r - height
    while (lanes.some((used) => Math.abs(used.at - at) < LANE_STEP && used.low < high && low < used.high)) at -= LANE_STEP
    lanes.push({ at, low, high })
    return at
  }
  const drawn = known.map((link) => {
    const [a, b] = [spot.get(link.from), spot.get(link.to)]
    const [from, to] = [face(a), face(b)]
    let points
    let at
    if (link.back) {
      const top = lane(a, b, LANE)
      const shift = a === b ? 9 : 0
      points = [[from[0] + shift, from[1] - r - 5], [from[0] + shift, top], [to[0] - shift, top], [to[0] - shift, to[1] - r - 7]]
      at = [(from[0] + to[0]) / 2, top]
    } else if (over(link)) {
      const top = lane(a, b, LANE - 8)
      const [start, end] = [from[0] + r + 8, to[0] - r - 9]
      points = [[start, from[1]], [start + 16, from[1]], [start + 16, top], [end - 18, top], [end - 18, to[1]], [end, to[1]]]
      at = [(start + end) / 2, top]
    } else {
      const [start, end] = [from[0] + r + 8, to[0] - r - 9]
      const middle = (start + end) / 2
      points = Math.abs(from[1] - to[1]) < 1 ? [[start, from[1]], [end, to[1]]] : [[start, from[1]], [middle, from[1]], [middle, to[1]], [end, to[1]]]
      at = [middle, (from[1] + to[1]) / 2]
    }
    return { ...link, points, at }
  })
  const highest = Math.min(0, ...drawn.flatMap((link) => link.points.map((point) => point[1] - (link.back ? 10 : 2))))
  const move = ([px, py]) => [n2(px), n2(py - highest)]
  return {
    cells: places.map((place) => ({ id: place.id, x: n2(x(place)), y: n2(y(place) - highest) })),
    links: drawn.map(({ points, at, ...link }) => {
      const moved = points.map(move)
      return { ...link, path: bend(moved), tip: tipOf(moved), at: move(at) }
    }),
    width: n2(Math.max(...places.map(x)) + cell.w),
    height: n2(Math.max(...places.map(y)) + cell.h - highest),
  }
}

// 더 긴 길이 이미 말하는 선인가 - 계획 → 초안 → 검토가 있으면 계획 → 검토는 그리지 않는다(차례만 말하는 그림이다)
function implied(link, links) {
  const seen = new Set()
  const stack = links.filter((other) => other.from === link.from && other.to !== link.to).map((other) => other.to)
  while (stack.length) {
    const id = stack.pop()
    if (id === link.to) return true
    if (seen.has(id)) continue
    seen.add(id)
    for (const other of links) if (other.from === id) stack.push(other.to)
  }
  return false
}

const LABEL = 40

/** 팀 문서의 그래프 → 단계의 자리와 선. `note` 는 선에 서는 짧은 글(갈래의 이름 · 되돌림의 횟수)이고 `approval` 은 사람이 먼저 답하는 선이다 */
export function teamFlow(graph) {
  const nodes = (graph?.nodes || []).filter((node) => node && node.id != null)
  const edges = (graph?.edges || []).filter(Boolean)
  const known = new Set(nodes.map((node) => node.id))
  if (!nodes.length) return { places: [], links: [], rows: 0 }
  // 잇는 선이 없는 팀은 한 줄에 나란히 선다
  if (!edges.some((edge) => known.has(edge.from) && known.has(edge.to))) return { places: nodes.map((node, i) => ({ id: node.id, col: i, row: 0 })), links: [], rows: 1 }
  const { place, loops, cols } = orgOrder(nodes, edges)
  const all = edges.map((edge, i) => {
    const kind = edgeKind(edge, loops.has(i))
    const back = kind === 'loop'
    const label = typeof edge.label === 'string' ? edge.label.trim().slice(0, LABEL) : ''
    const rounds = Number.isInteger(edge.max_iterations) && edge.max_iterations > 0 ? `Up to ${edge.max_iterations}×` : ''
    return { from: edge.from, to: edge.to, back, approval: Boolean(edge.approval) && !back && kind !== 'spawn', note: label || (back ? rounds : '') }
  }).filter((link) => known.has(link.from) && known.has(link.to))
  const forward = all.filter((link) => !link.back)
  const seen = new Set()
  const links = all.filter((link) => {
    const key = `${link.from}>${link.to}:${link.back}`
    if (seen.has(key)) return false
    seen.add(key)
    return link.back || link.approval || link.note || !implied(link, forward)
  })
  return { places: nodes.map((node) => ({ id: node.id, col: place[node.id].row, row: place[node.id].col })), links, rows: cols }
}
