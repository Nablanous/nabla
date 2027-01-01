// Obsidian 스타일 지식 그래프의 순수 물리 · 필터 · 폴백 모듈(React · DOM 없음 — node --test 로 직접 검증한다).
// Barnes-Hut Quadtree O(N log N) 반발력 + 이웃 수로 나눈 스프링 인력 + 중심 인력 + 충돌 분리 + alpha 냉각으로
// 400개 이상의 기억 · 개념 노드도 부드럽게 배치하고 안정화되면 틱을 멈춘다(유휴 CPU 0%).
// 그림은 점과 줄기뿐이다 - 이름의 자리는 잡지 않는다. 캔버스의 크기를 점의 수로 나눈 칸(`unit`)이 줄기의 길이와 점의 크기를 정해, 몇 개든 화면을 고르게 채운다.
import { snippet } from './graphModel.js'

const PULL = 0.09                 // 가운데로 당기는 힘
const ROOM = 0.62                 // 캔버스에서 점들이 나눠 갖는 몫
const MIN_UNIT = 26               // 한 점이 갖는 칸의 한 변(px)
const MAX_UNIT = 124

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5))
const BOILERPLATE_TAGS = new Set(['auto-capture', 'run-episode', 'chat-episode', 'auto-curated', 'personal', 'task', 'agent', 'workspace', 'org'])

function hashString(text) {
  let h = 2166136261
  const s = String(text || '')
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return (h >>> 0) / 4294967295
}

/** 노드 반지름 — 연결 수(degree)에 따라 Obsidian 처럼 허브가 자연스럽게 커진다. */
export function nodeRadius(node) {
  return 3.6 + Math.min(8, Math.sqrt(Math.max(0, Number(node?.degree) || 0)) * 1.5)
}

/** 가리킨 노드의 이름 - 개념은 `#`, 기억은 본문을 한 줄로 편 것 */
export const nodeName = (node, max = 160) => (node?.node_type === 'concept' ? `#${snippet(node.label, max)}` : snippet(node?.body || node?.label, max))

/** 구판 서버나 스텁 응답에서 `/api/memory/graph/overview` 가 없을 때 목록 행으로 로컬 그래프를 만든다. */
export function fallbackOverview(memories) {
  const rows = Array.isArray(memories) ? memories : []
  const byTag = new Map()
  const memNodes = rows.map((m) => {
    const tags = Array.isArray(m?.tags)
      ? m.tags.filter((t) => typeof t === 'string' && !BOILERPLATE_TAGS.has(t.toLowerCase()) && !t.toLowerCase().startsWith('category:'))
      : []
    const body = String(m?.body || '')
    const firstLine = body.split('\n').map((s) => s.trim()).find(Boolean) || 'Memory'
    const label = firstLine.length > 44 ? `${firstLine.slice(0, 43).trimEnd()}…` : firstLine
    const node = {
      id: m.id,
      node_type: 'memory',
      label,
      body,
      scope: m.scope || 'personal',
      kind: m.kind || 'semantic',
      ...(m.category ? { category: m.category } : {}),
      status: m.status || 'confirmed',
      tags: Array.isArray(m?.tags) ? m.tags : [],
      concepts: tags,
      task_id: m.task_id || null,
      importance: Number(m.importance) || 0.5,
      support: Number(m.support) || 1,
      memory_degree: 0,
      degree: 0,
      provenance: m.provenance || {},
      place_name: m.place_name,
      agent_name: m.agent_name,
      owner_agent_id: m.owner_agent_id,
      created_at: m.created_at || null,
      updated_at: m.updated_at || null,
    }
    for (const tag of tags) {
      const slug = tag.toLowerCase()
      if (!byTag.has(slug)) byTag.set(slug, { id: `concept:${slug}`, label: tag, kind: 'tag', members: [] })
      byTag.get(slug).members.push(m.id)
    }
    return node
  })
  const conceptNodes = []
  const conceptLinks = []
  const byId = new Map(memNodes.map((n) => [n.id, n]))
  for (const bucket of byTag.values()) {
    conceptNodes.push({
      id: bucket.id,
      node_type: 'concept',
      label: bucket.label,
      kind: 'tag',
      scope: 'concept',
      degree: bucket.members.length,
    })
    for (const mid of bucket.members) {
      conceptLinks.push({
        id: `mention:${mid}:${bucket.id}`,
        source: mid,
        target: bucket.id,
        relation: 'mentions',
        origin: 'auto',
        edge_type: 'concept',
      })
      const mn = byId.get(mid)
      if (mn) mn.degree += 1
    }
  }
  const orphans = memNodes.filter((n) => n.degree === 0).length
  return {
    nodes: [...memNodes, ...conceptNodes],
    links: conceptLinks,
    matched_ids: [],
    stats: {
      memories: memNodes.length,
      concepts: conceptNodes.length,
      memory_links: 0,
      concept_links: conceptLinks.length,
      orphans,
      truncated: false,
    },
  }
}

/** 필터(개념 허브 · 고립 기억 · 검색어 강조)를 적용하고 인접 표를 짓는다. */
export function filterGraph(graph, { showConcepts = true, showOrphans = true, query = '' } = {}) {
  const rawNodes = Array.isArray(graph?.nodes) ? graph.nodes : []
  const rawLinks = Array.isArray(graph?.links) ? graph.links : []

  const keptByType = rawNodes.filter((n) => showConcepts || n.node_type !== 'concept')
  const keptIds = new Set(keptByType.map((n) => n.id))
  const activeLinks = rawLinks.filter((l) => keptIds.has(l.source) && keptIds.has(l.target) && (showConcepts || l.edge_type !== 'concept'))

  const deg = new Map()
  for (const n of keptByType) deg.set(n.id, 0)
  for (const l of activeLinks) {
    deg.set(l.source, (deg.get(l.source) || 0) + 1)
    deg.set(l.target, (deg.get(l.target) || 0) + 1)
  }

  const nodes = keptByType
    .filter((n) => showOrphans || n.node_type === 'concept' || (deg.get(n.id) || 0) > 0)
    .map((n) => ({ ...n, degree: deg.get(n.id) || 0 }))
  const visibleIds = new Set(nodes.map((n) => n.id))
  const links = activeLinks.filter((l) => visibleIds.has(l.source) && visibleIds.has(l.target))

  const neighbors = new Map()
  for (const n of nodes) neighbors.set(n.id, new Set([n.id]))
  for (const l of links) {
    neighbors.get(l.source)?.add(l.target)
    neighbors.get(l.target)?.add(l.source)
  }

  const matched = new Set()
  const needle = String(query || '').trim().toLowerCase()
  const serverMatched = Array.isArray(graph?.matched_ids) ? graph.matched_ids : []
  if (needle) {
    for (const id of serverMatched) {
      if (visibleIds.has(id)) matched.add(id)
    }
    for (const n of nodes) {
      const hay = `${n.label || ''} ${n.body || ''} ${(n.tags || []).join(' ')} ${(n.concepts || []).join(' ')}`.toLowerCase()
      if (hay.includes(needle)) matched.add(n.id)
    }
  }

  return { nodes, links, neighbors, matched, hasQuery: Boolean(needle) }
}

// ── Barnes-Hut Quadtree ────────────────────────────────────────────────────────
class QuadNode {
  constructor(x, y, half) {
    this.x = x
    this.y = y
    this.half = half
    this.mass = 0
    this.cx = 0
    this.cy = 0
    this.body = null
    this.children = null
  }

  quadrant(bx, by) {
    return (bx >= this.x ? 1 : 0) + (by >= this.y ? 2 : 0)
  }

  subdivide() {
    const h = this.half * 0.5
    this.children = [
      new QuadNode(this.x - h, this.y - h, h),
      new QuadNode(this.x + h, this.y - h, h),
      new QuadNode(this.x - h, this.y + h, h),
      new QuadNode(this.x + h, this.y + h, h),
    ]
  }

  insert(body, depth = 0) {
    if (this.mass === 0) {
      this.body = body
      this.mass = 1
      this.cx = body.x
      this.cy = body.y
      return
    }
    const nextMass = this.mass + 1
    this.cx = (this.cx * this.mass + body.x) / nextMass
    this.cy = (this.cy * this.mass + body.y) / nextMass
    this.mass = nextMass
    if (depth >= 16) return
    if (!this.children) {
      this.subdivide()
      const prev = this.body
      this.body = null
      if (prev) this.children[this.quadrant(prev.x, prev.y)].insert(prev, depth + 1)
    }
    this.children[this.quadrant(body.x, body.y)].insert(body, depth + 1)
  }

  applyRepulsion(body, strength, theta, alpha) {
    if (this.mass === 0 || this.body === body) return
    let dx = this.cx - body.x
    let dy = this.cy - body.y
    let distSq = dx * dx + dy * dy
    if (distSq < 1e-4) {
      dx = (hashString(body.id) - 0.5) * 0.5
      dy = (hashString(`${body.id}:y`) - 0.5) * 0.5
      distSq = dx * dx + dy * dy + 0.01
    }
    const width = this.half * 2
    if (!this.children || (width * width) / distSq < theta * theta) {
      // 거리에 반비례하는 힘 - 가운데로 당기는 힘과 만나 점들이 고른 간격으로 퍼진다(거리의 제곱이면 가까운 점만 밀려 한가운데에 뭉친다)
      const dist = Math.sqrt(distSq)
      const force = (strength * this.mass * alpha) / Math.max(12, dist)
      body.vx -= (dx / dist) * force
      body.vy -= (dy / dist) * force
      return
    }
    for (let i = 0; i < 4; i += 1) {
      this.children[i].applyRepulsion(body, strength, theta, alpha)
    }
  }
}

// 처음 자리 - 이웃이 많은 것부터 해바라기 씨처럼 놓고, 이미 놓인 이웃이 있으면 그 곁에서 시작한다. 엇갈리는 줄기가 적고, 같은 그래프는 늘 같은 모양이다.
// 앞서 그린 그래프의 점(`prev`)은 있던 자리에 그대로 둔다. 새로 놓은 점의 수를 돌려준다
function seed(nodes, links, unit, aspect, prev) {
  const near = new Map(nodes.map((n) => [n.id, []]))
  for (const l of links) {
    near.get(l.sourceNode.id).push(l.targetNode)
    near.get(l.targetNode.id).push(l.sourceNode)
  }
  const placed = new Set()
  for (const n of nodes) {
    const at = prev?.get(n.id)
    if (!at) continue
    n.x = at.x
    n.y = at.y
    placed.add(n.id)
  }
  const fresh = nodes.length - placed.size
  let roots = placed.size
  for (const n of nodes.filter((m) => !placed.has(m.id)).sort((a, b) => b.ties - a.ties || (a.id < b.id ? -1 : 1))) {
    const by = near.get(n.id).find((m) => placed.has(m.id))
    const angle = by ? hashString(n.id) * Math.PI * 2 : roots * GOLDEN_ANGLE
    const away = by ? unit * 0.7 : unit * 1.6 * Math.sqrt(roots)
    if (!by) roots += 1
    n.x = (by ? by.x : 0) + Math.cos(angle) * away * (by ? 1 : Math.sqrt(aspect))
    n.y = (by ? by.y : 0) + (Math.sin(angle) * away) / (by ? 1 : Math.sqrt(aspect))
    placed.add(n.id)
  }
  return fresh
}

/** 2D 힘-기반 물리 시뮬레이션 상태 생성. 캔버스의 크기로 한 점의 칸과 전체의 모양(가로세로 비)을 정해 배치가 거의 그 크기에 맞는다 - 넓은 창을 두고
 *  가운데에 뭉치지 않는다. 앞선 자리(`prevPositions`)를 주면 이어받는다 - 다 아는 점이면 하나도 움직이지 않고, 몇이 새로 왔으면 조금만 다시 잡는다. */
export function createSimulation(nodes, links, { prevPositions = null, width = 640, height = 380 } = {}) {
  const w = Math.max(240, Number(width) || 640)
  const h = Math.max(160, Number(height) || 380)
  const unit = Math.min(MAX_UNIT, Math.max(MIN_UNIT, Math.sqrt((w * h * ROOM) / Math.max(1, nodes.length))))
  const dot = Math.min(1.25, Math.max(0.62, unit / 66))
  const aspect = Math.min(2.4, Math.max(0.5, w / h))
  const simNodes = nodes.map((raw) => ({ ...raw, r: nodeRadius(raw) * dot, ties: 0, x: 0, y: 0, vx: 0, vy: 0, fx: null, fy: null }))
  const byId = new Map(simNodes.map((node) => [node.id, node]))
  const simLinks = links
    .map((l) => {
      const source = byId.get(l.source)
      const target = byId.get(l.target)
      if (!source || !target || source === target) return null
      source.ties += 1
      target.ties += 1
      return { ...l, sourceNode: source, targetNode: target }
    })
    .filter(Boolean)
  for (const l of simLinks) {
    const { sourceNode: a, targetNode: b } = l
    l.distance = unit * 0.42 + a.r + b.r
    // 이웃이 하나뿐인 끝은 단단히, 허브끼리는 느슨하게 - 잎이 줄기를 따라 허브 둘레에 핀다. 허브는 덜 끌려간다
    l.strength = 1 / Math.min(a.ties, b.ties)
    l.bias = a.ties / (a.ties + b.ties)
  }
  const fresh = seed(simNodes, simLinks, unit, aspect, prevPositions)

  return {
    nodes: simNodes,
    links: simLinks,
    byId,
    alpha: fresh === 0 ? 0 : fresh < simNodes.length / 2 ? 0.35 : 1,
    alphaMin: 0.008,
    alphaDecay: 0.022,
    velocityDecay: 0.6,
    // 당기는 힘 k 와 거리에 반비례하는 반발 q 가 만나면 한 점의 넓이는 πq/k 다
    chargeStrength: (unit * unit * PULL) / Math.PI,
    // 두 축의 당김을 가로세로 비만큼 달리해 캔버스와 같은 모양의 타원이 된다(합은 그대로라 간격은 같다)
    pullX: (2 * PULL) / (1 + aspect),
    pullY: (2 * PULL * aspect) / (1 + aspect),
    theta: 0.78,
    gap: Math.max(4, unit * 0.12),
  }
}

// 겹친 점을 가른다. 가장 크게 겹친 길이를 돌려준다
function separate(nodes, gap, push) {
  let worst = 0
  for (let i = 0; i < nodes.length; i += 1) {
    const a = nodes[i]
    for (let j = i + 1; j < nodes.length; j += 1) {
      const b = nodes[j]
      const dx = b.x - a.x
      const dy = b.y - a.y
      const room = a.r + b.r + gap
      const distSq = dx * dx + dy * dy
      if (distSq === 0 || distSq >= room * room) continue
      const dist = Math.sqrt(distSq)
      const move = ((room - dist) / dist) * push
      worst = Math.max(worst, room - dist)
      a.x -= dx * move
      a.y -= dy * move
      b.x += dx * move
      b.y += dy * move
    }
  }
  return worst
}

/** 그리기 전에 자리를 잡는다. `budgetMs` 안에 식으면 남은 겹침까지 풀고 true, 아직이면 false(남은 걸음은 화면에서 이어 간다). */
export function settleSimulation(sim, { budgetMs = 30 } = {}) {
  const until = performance.now() + budgetMs
  while (stepSimulation(sim)) {
    if (performance.now() > until) return false
  }
  for (let i = 0; i < 60 && separate(sim.nodes, sim.gap, 0.5) > 0.5; i += 1) { /* 남은 겹침이 없을 때까지 */ }
  return true
}

/** 시뮬레이션 1스텝 — 안정화되면 false 를 돌려 애니메이션 루프가 유휴 상태로 쉬게 한다. */
export function stepSimulation(sim) {
  const { nodes, links } = sim
  if (!nodes.length) return false
  if (sim.alpha < sim.alphaMin) return false

  const alpha = sim.alpha

  // 1. Quadtree 경계 계산 및 삽입
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (let i = 0; i < nodes.length; i += 1) {
    const p = nodes[i]
    if (p.x < minX) minX = p.x
    if (p.x > maxX) maxX = p.x
    if (p.y < minY) minY = p.y
    if (p.y > maxY) maxY = p.y
  }
  const cx = (minX + maxX) * 0.5
  const cy = (minY + maxY) * 0.5
  const half = Math.max(100, Math.max(maxX - minX, maxY - minY) * 0.55 + 24)
  const tree = new QuadNode(cx, cy, half)
  for (let i = 0; i < nodes.length; i += 1) {
    tree.insert(nodes[i])
  }

  // 2. Barnes-Hut 반발력 + 중심 인력
  for (let i = 0; i < nodes.length; i += 1) {
    const p = nodes[i]
    tree.applyRepulsion(p, sim.chargeStrength, sim.theta, alpha)
    p.vx -= p.x * sim.pullX * alpha
    p.vy -= p.y * sim.pullY * alpha
  }

  // 3. Hooke 스프링 인력
  for (let i = 0; i < links.length; i += 1) {
    const l = links[i]
    const a = l.sourceNode
    const b = l.targetNode
    const dx = b.x + b.vx - a.x - a.vx
    const dy = b.y + b.vy - a.y - a.vy
    const dist = Math.sqrt(dx * dx + dy * dy) || 0.01
    const delta = ((dist - l.distance) / dist) * l.strength * alpha
    a.vx += dx * delta * (1 - l.bias)
    a.vy += dy * delta * (1 - l.bias)
    b.vx -= dx * delta * l.bias
    b.vy -= dy * delta * l.bias
  }

  // 4. 가벼운 충돌 분리(근접 겹침 방지)
  if (nodes.length <= 450) separate(nodes, sim.gap, 0.25)

  // 5. 속도 적분 및 감쇠(핀 고정 노드는 위치 유지)
  for (let i = 0; i < nodes.length; i += 1) {
    const p = nodes[i]
    if (p.fx !== null && p.fy !== null) {
      p.x = p.fx
      p.y = p.fy
      p.vx = 0
      p.vy = 0
      continue
    }
    p.vx *= sim.velocityDecay
    p.vy *= sim.velocityDecay
    const maxStep = 28
    const speed = Math.sqrt(p.vx * p.vx + p.vy * p.vy)
    if (speed > maxStep) {
      p.vx = (p.vx / speed) * maxStep
      p.vy = (p.vy / speed) * maxStep
    }
    p.x += p.vx
    p.y += p.vy
  }

  sim.alpha *= 1 - sim.alphaDecay
  return sim.alpha >= sim.alphaMin
}

/** 노드 전체가 캔버스 안에 여유 있게 들어오도록 카메라(tx, ty, scale) 계산. */
export function fitCamera(nodes, width, height, { padding = 28 } = {}) {
  const w = Math.max(100, Number(width) || 640)
  const h = Math.max(100, Number(height) || 360)
  if (!nodes.length) return { tx: w / 2, ty: h / 2, scale: 1 }
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (const n of nodes) {
    const r = n.r || 8
    minX = Math.min(minX, n.x - r)
    maxX = Math.max(maxX, n.x + r)
    minY = Math.min(minY, n.y - r)
    maxY = Math.max(maxY, n.y + r)
  }
  const spanX = Math.max(80, maxX - minX)
  const spanY = Math.max(80, maxY - minY)
  const scale = Math.max(0.35, Math.min(1.3, Math.min((w - padding * 2) / spanX, (h - padding * 2) / spanY)))
  const cx = (minX + maxX) * 0.5
  const cy = (minY + maxY) * 0.5
  return { tx: w / 2 - cx * scale, ty: h / 2 - cy * scale, scale }
}

/** 화면 좌표(sx, sy)에서 가장 가까운 노드를 찾는다(히트 테스트). */
export function hitTestNode(nodes, camera, sx, sy, { slop = 6 } = {}) {
  const wx = (sx - camera.tx) / camera.scale
  const wy = (sy - camera.ty) / camera.scale
  let best = null
  let bestDist = Infinity
  for (let i = nodes.length - 1; i >= 0; i -= 1) {
    const n = nodes[i]
    const hitR = (n.r || 7) + slop / Math.max(0.5, camera.scale)
    const dx = n.x - wx
    const dy = n.y - wy
    const dSq = dx * dx + dy * dy
    if (dSq <= hitR * hitR && dSq < bestDist) {
      best = n
      bestDist = dSq
    }
  }
  return best
}
