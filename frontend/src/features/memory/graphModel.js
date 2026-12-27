// 기억 그래프(D716)의 순수 판정 - `GET /api/memory/graph` 의 답(`{root, depth, nodes, links, truncated}`)을 캔버스의 노드 · 엣지와 상세 칸의 줄로 옮긴다.
// React · xyflow 를 import 하지 않는다(node --test 가 그대로 읽는다). 관계 이름은 서버의 `MEMORY_LINK_RELATIONS`(backend/db.py)와 같은 닫힌 목록이다.

export const RELATIONS = ['related', 'supports', 'contradicts', 'supersedes', 'derived_from', 'part_of']
// 방향 없는 관계 - 서버가 두 끝을 id 순으로 적는다(backend/memory/graph.py 의 SYMMETRIC). 화살표를 달지 않는다
export const SYMMETRIC = new Set(['related', 'contradicts'])
export const DIRECTIONS = ['both', 'out', 'in']
export const MAX_DEPTH = 3

const LABELS = {
  related: 'Related',
  supports: 'Supports',
  contradicts: 'Contradicts',
  supersedes: 'Supersedes',
  derived_from: 'Derived from',
  part_of: 'Part of',
}
const ORIGINS = { human: 'Linked by you', agent: 'Linked by an agent', auto: 'Linked automatically' }

export const relationLabel = (relation) => LABELS[relation] || String(relation || '')
/** 엣지의 색 - 서로 어긋나는 두 기억만 빨갛다(색은 살펴볼 것에만 쓴다). 관계의 이름은 선 위의 글이 말한다 */
export const relationTone = (relation) => (relation === 'contradicts' ? 'var(--color-err)' : 'var(--color-mut)')
export const originLabel = (origin) => ORIGINS[origin] || ''

/** 한 줄 미리보기 - 공백을 접고 `max` 자에서 줄임표로 자른다. 지운 본문(null)은 빈 글이다. */
export function snippet(body, max = 80) {
  const text = String(body ?? '').replace(/\s+/g, ' ').trim()
  return text.length > max ? text.slice(0, max - 1).trimEnd() + '…' : text
}

export const NODE_W = 220
export const NODE_H = 64
const RING = 260
const GAP = 240
// 캔버스는 넓고 낮다 - 고리를 가로로 늘인 타원으로 그려 화면 맞춤이 글을 덜 줄인다. 위아래 칸 사이는 NODE_H 보다 넉넉하다
const RX = 1.3
const RY = 0.62

/** 시작 항목을 가운데에, 걸음(hop)마다 바깥 타원 고리에 놓는다. 고리가 붐비면 반지름을 늘려 칸이 겹치지 않게 한다. 같은 답이면 같은 자리다. */
export function layout(nodes) {
  const rings = new Map()
  for (const n of nodes) {
    const hop = Number.isInteger(n?.hop) && n.hop > 0 ? n.hop : 0
    if (!rings.has(hop)) rings.set(hop, [])
    rings.get(hop).push(n.id)
  }
  const at = new Map()
  let inner = 0                                                    // 안쪽 고리의 반지름 - 바깥 고리는 늘 한 고리만큼 더 멀다(붐벼서 늘어난 고리에 겹치지 않게)
  for (const [hop, ids] of [...rings].sort((a, b) => a[0] - b[0])) {
    if (hop === 0) {
      ids.forEach((id, i) => at.set(id, { x: i * GAP - NODE_W / 2, y: -NODE_H / 2 }))
      continue
    }
    const radius = Math.max(hop * RING, inner + RING, (ids.length * GAP) / (2 * Math.PI))
    inner = radius
    const turn = hop % 2 ? 0 : Math.PI / Math.max(ids.length, 1)     // 짝수 고리는 반 칸 돌려 안쪽 고리의 칸과 한 선에 서지 않게
    ids.forEach((id, i) => {
      const angle = turn + (2 * Math.PI * i) / ids.length - Math.PI / 2
      at.set(id, { x: Math.round(RX * radius * Math.cos(angle) - NODE_W / 2), y: Math.round(RY * radius * Math.sin(angle) - NODE_H / 2) })
    })
  }
  return at
}

/** 엣지가 붙을 두 칸의 변 - 다른 칸이 있는 쪽의 변이다(가로 · 세로 중 더 먼 쪽, 칸의 가로세로 비로 잰다). 늘 아래 → 위로 이으면 옆 칸의 화살표가 칸 밑에 묻혔다. */
export function sides(from, to) {
  const dx = (to.x - from.x) / NODE_W
  const dy = (to.y - from.y) / NODE_H
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? ['right', 'left'] : ['left', 'right']
  return dy >= 0 ? ['bottom', 'top'] : ['top', 'bottom']
}

/** 답 하나를 xyflow 의 `nodes` · `edges` 로. 노드의 `data` 에 원래 항목과 시작 항목 여부를 싣는다. */
export function toFlow(graph, { selected = null } = {}) {
  const nodes = Array.isArray(graph?.nodes) ? graph.nodes : []
  const links = Array.isArray(graph?.links) ? graph.links : []
  const ids = new Set(nodes.map((n) => n.id))
  const at = layout(nodes)
  return {
    nodes: nodes.map((n) => ({
      id: n.id,
      type: 'memory',
      position: at.get(n.id) || { x: 0, y: 0 },
      selected: n.id === selected,
      data: { memory: n, root: n.id === graph.root },
    })),
    edges: links.filter((l) => ids.has(l.source) && ids.has(l.target)).map((l) => {
      const color = relationTone(l.relation)
      const [out, into] = sides(at.get(l.source), at.get(l.target))
      return {
        id: l.id,
        source: l.source,
        target: l.target,
        sourceHandle: `s-${out}`,
        targetHandle: `t-${into}`,
        label: relationLabel(l.relation),
        style: { stroke: color, strokeWidth: 1.5 },
        ...(SYMMETRIC.has(l.relation) ? {} : { markerEnd: { type: 'arrowclosed', color } }),
        data: { link: l },
      }
    }),
  }
}

/** 한 항목에 닿는 링크를 상세 칸의 줄로 - 다른 끝 · 방향(`out` 은 이 항목이 출발점) · 관계. 다른 끝이 답에 없으면(잘린 그래프) 빼지 않고 끝 id 만 둔다. */
export function linksOf(graph, id) {
  const byId = new Map((graph?.nodes || []).map((n) => [n.id, n]))
  return (graph?.links || [])
    .filter((l) => l.source === id || l.target === id)
    .map((l) => {
      const otherId = l.source === id ? l.target : l.source
      const way = SYMMETRIC.has(l.relation) ? 'both' : l.source === id ? 'out' : 'in'
      return { link: l, otherId, other: byId.get(otherId) || null, way }
    })
}

/** 상세 칸의 관계 문장 - 방향 있는 관계는 누가 누구를 가리키는지 읽힌다(`Supports →` · `← Supports`). */
export function wayLabel(row) {
  const name = relationLabel(row.link.relation)
  if (row.way === 'out') return `${name} →`
  if (row.way === 'in') return `← ${name}`
  return name
}

/** 관계 거름의 다음 값 - 하나를 켜고 끈다. 전부 켜졌거나 하나도 없으면 빈 목록(= 모든 관계)이다. */
export function toggleRelation(current, relation) {
  const set = new Set(current)
  if (set.has(relation)) set.delete(relation)
  else set.add(relation)
  const next = RELATIONS.filter((r) => set.has(r))
  return next.length === RELATIONS.length ? [] : next
}
