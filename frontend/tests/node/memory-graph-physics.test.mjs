// Obsidian 스타일 지식 그래프의 배치 · 거름 · 폴백 · 그림 단위 시험 — DOM 없이 graphPhysics.js 와 graphDraw.js 를 직접 잰다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { drawGraph, stemAlpha } from '../../src/features/memory/graphDraw.js'
import {
  createSimulation,
  fallbackOverview,
  filterGraph,
  fitCamera,
  hitTestNode,
  nodeName,
  nodeRadius,
  settleSimulation,
  stepSimulation,
} from '../../src/features/memory/graphPhysics.js'

const SAMPLE = {
  nodes: [
    { id: 'mem_a', node_type: 'memory', label: 'SQLite WAL mode', body: 'Use SQLite WAL mode for memory storage.', scope: 'personal', kind: 'semantic', tags: ['sqlite'], concepts: ['sqlite'] },
    { id: 'mem_b', node_type: 'memory', label: 'Memory migration', body: 'Migrated legacy memory.db to memory.sqlite.', scope: 'task', kind: 'episodic', tags: ['sqlite'], concepts: ['sqlite'] },
    { id: 'mem_orphan', node_type: 'memory', label: 'Standalone note', body: 'Prefers dark theme in Nabla.', scope: 'personal', kind: 'semantic', tags: [], concepts: [] },
    { id: 'concept:sqlite', node_type: 'concept', label: 'sqlite', kind: 'tag', scope: 'concept' },
  ],
  links: [
    { id: 'lnk_1', source: 'mem_a', target: 'mem_b', relation: 'related', origin: 'auto', edge_type: 'memory' },
    { id: 'm_1', source: 'mem_a', target: 'concept:sqlite', relation: 'mentions', origin: 'auto', edge_type: 'concept' },
    { id: 'm_2', source: 'mem_b', target: 'concept:sqlite', relation: 'mentions', origin: 'auto', edge_type: 'concept' },
  ],
  matched_ids: ['mem_a'],
}

test('nodeRadius grows with the number of links and stays small enough for a quiet picture', () => {
  assert.ok(nodeRadius({ degree: 8 }) > nodeRadius({ degree: 1 }))
  assert.ok(nodeRadius({ degree: 1 }) > nodeRadius({}))
  assert.ok(nodeRadius({ degree: 5000 }) < 12)
})

test('nodeName marks topics and reads a memory as one line', () => {
  assert.equal(nodeName({ node_type: 'concept', label: 'release' }), '#release')
  assert.equal(nodeName({ node_type: 'memory', label: 'Tag the…', body: 'Tag the release,\n  then build.' }), 'Tag the release, then build.')
  assert.equal(nodeName({ node_type: 'memory', body: 'x'.repeat(400) }).length, 160)
  assert.equal(nodeName(null), '')
})

test('filterGraph toggles concepts, hides orphans, builds neighbor sets and matches queries', () => {
  const full = filterGraph(SAMPLE, { showConcepts: true, showOrphans: true, query: 'sqlite' })
  assert.equal(full.nodes.length, 4)
  assert.equal(full.links.length, 3)
  assert.equal(full.hasQuery, true)
  assert.ok(full.matched.has('mem_a') && full.matched.has('mem_b') && full.matched.has('concept:sqlite'))
  assert.ok(!full.matched.has('mem_orphan'))
  assert.ok(full.neighbors.get('mem_a').has('mem_b'))
  assert.ok(full.neighbors.get('mem_a').has('concept:sqlite'))

  const noTopics = filterGraph(SAMPLE, { showConcepts: false, showOrphans: true })
  assert.equal(noTopics.nodes.every((n) => n.node_type !== 'concept'), true)
  assert.equal(noTopics.links.length, 1)

  const noOrphans = filterGraph(SAMPLE, { showConcepts: false, showOrphans: false })
  assert.deepEqual(noOrphans.nodes.map((n) => n.id), ['mem_a', 'mem_b'])
  assert.equal(noOrphans.nodes[0].degree, 1)
})

test('fallbackOverview strips boilerplate tags and builds concept hubs locally', () => {
  const built = fallbackOverview([
    { id: 'mem_1', body: 'Use PostgreSQL for analytics.', tags: ['auto-capture', 'postgres'], scope: 'personal' },
    { id: 'mem_2', body: 'Tune PostgreSQL pool size.', tags: ['chat-episode', 'postgres'], scope: 'personal' },
    { id: 'mem_3', body: 'Unrelated coffee preference.', tags: ['personal'], scope: 'personal' },
  ])
  assert.equal(built.stats.memories, 3)
  assert.equal(built.stats.concepts, 1)
  assert.equal(built.stats.orphans, 1)
  assert.ok(built.nodes.some((n) => n.id === 'concept:postgres' && n.degree === 2))
  assert.equal(built.links.length, 2)
})

test('Barnes-Hut simulation cools down cleanly to idle with finite coordinates and respects pinned nodes', () => {
  const { nodes, links } = filterGraph(SAMPLE, { showConcepts: true, showOrphans: true })
  const sim = createSimulation(nodes, links)
  const pinned = sim.byId.get('mem_a')
  pinned.fx = 12
  pinned.fy = -18

  let steps = 0
  while (stepSimulation(sim) && steps < 400) steps += 1
  assert.ok(steps > 20 && steps < 350, `expected smooth cooling, got ${steps} steps`)
  assert.equal(stepSimulation(sim), false, 'simulation must stop when cooled')
  assert.equal(pinned.x, 12)
  assert.equal(pinned.y, -18)
  for (const n of sim.nodes) {
    assert.ok(Number.isFinite(n.x) && Number.isFinite(n.y), `finite coords for ${n.id}`)
  }

  // 다 아는 점이면 그 자리에 그대로 있고 더 움직이지 않는다 - 찾는 말을 치거나 글을 고쳐도 그림이 흔들리지 않는다
  const prevPositions = new Map(sim.nodes.map((n) => [n.id, { x: n.x, y: n.y }]))
  const same = createSimulation(nodes, links, { prevPositions })
  assert.equal(stepSimulation(same), false)
  assert.deepEqual(same.nodes.map((n) => [n.id, n.x, n.y]), sim.nodes.map((n) => [n.id, n.x, n.y]))
  // 새로 온 점 하나는 이웃 곁에서 시작하고 나머지는 조금만 다시 잡는다
  const added = createSimulation([...nodes, { id: 'mem_new', node_type: 'memory' }], [...links, { id: 'l_new', source: 'mem_new', target: 'mem_a', edge_type: 'memory' }], { prevPositions })
  const [fresh, near] = [added.byId.get('mem_new'), added.byId.get('mem_a')]
  assert.equal(near.x, 12)
  assert.ok(Math.hypot(fresh.x - near.x, fresh.y - near.y) < 100)
  assert.ok(added.alpha > 0 && added.alpha < 1)
})

test('Barnes-Hut quadtree handles 150 nodes without NaN or overlap collapse', () => {
  const manyNodes = Array.from({ length: 150 }, (_, i) => ({
    id: `mem_${i}`,
    node_type: i % 10 === 0 ? 'concept' : 'memory',
    label: `Node ${i}`,
    degree: i % 5,
  }))
  const manyLinks = Array.from({ length: 140 }, (_, i) => ({
    id: `lnk_${i}`,
    source: `mem_${i}`,
    target: `mem_${(i + 1) % 150}`,
    edge_type: i % 3 === 0 ? 'concept' : 'memory',
  }))
  const sim = createSimulation(manyNodes, manyLinks)
  for (let t = 0; t < 40; t += 1) stepSimulation(sim)
  for (const n of sim.nodes) {
    assert.ok(Number.isFinite(n.x) && Number.isFinite(n.y))
  }
})

test('fitCamera frames all nodes and hitTestNode resolves screen coordinates back to the node', () => {
  const emptyCam = fitCamera([], 800, 400)
  assert.deepEqual(emptyCam, { tx: 400, ty: 200, scale: 1 })

  const nodes = [
    { id: 'n1', x: -120, y: -40, r: 8 },
    { id: 'n2', x: 120, y: 40, r: 8 },
  ]
  const cam = fitCamera(nodes, 800, 400)
  assert.ok(cam.scale >= 0.35 && cam.scale <= 1.45)
  const sx = nodes[0].x * cam.scale + cam.tx
  const sy = nodes[0].y * cam.scale + cam.ty
  assert.equal(hitTestNode(nodes, cam, sx, sy)?.id, 'n1')
  assert.equal(hitTestNode(nodes, cam, sx + 120, sy + 120), null)
})

const madeUp = (memories, topics) => ({
  nodes: [
    ...Array.from({ length: memories }, (_, i) => ({ id: `mem_${i}`, node_type: 'memory', label: `Memory ${i}`, degree: 1 })),
    ...Array.from({ length: topics }, (_, i) => ({ id: `concept:${i}`, node_type: 'concept', label: `topic ${i}`, degree: Math.ceil(memories / topics) })),
  ],
  links: Array.from({ length: memories }, (_, i) => ({ id: `m_${i}`, source: `mem_${i}`, target: `concept:${i % topics}`, edge_type: 'concept' })),
})
const settled = (memories, topics, size) => {
  const { nodes, links } = madeUp(memories, topics)
  const sim = createSimulation(nodes, links, size)
  assert.equal(settleSimulation(sim, { budgetMs: 5000 }), true)
  return sim
}

test('a settled graph fills the canvas, keeps its dots apart and stays big enough to point at', () => {
  for (const [memories, topics, width, height] of [[1, 1, 870, 499], [5, 2, 870, 499], [14, 3, 870, 499], [80, 9, 870, 499], [240, 30, 870, 499], [14, 3, 870, 256], [14, 3, 312, 395]]) {
    const sim = settled(memories, topics, { width, height })
    const cam = fitCamera(sim.nodes, width, height)
    const name = `${memories} memories at ${width}x${height}`
    for (let i = 0; i < sim.nodes.length; i += 1) for (let j = i + 1; j < sim.nodes.length; j += 1) {
      const [a, b] = [sim.nodes[i], sim.nodes[j]]
      assert.ok(Math.hypot(a.x - b.x, a.y - b.y) >= a.r + b.r, `${a.id} and ${b.id} do not touch, ${name}`)
    }
    for (const n of sim.nodes) {
      const [x, y, r] = [n.x * cam.scale + cam.tx, n.y * cam.scale + cam.ty, n.r * cam.scale]
      assert.ok(x - r >= 0 && x + r <= width && y - r >= 0 && y + r <= height, `${n.id} is inside, ${name}`)
      assert.ok(r > 1.5, `${n.id} can be seen, ${name}`)
      assert.equal(hitTestNode(sim.nodes, cam, x, y, { slop: 8 })?.id, n.id, `${n.id} can be pointed at, ${name}`)
    }
  }
})

test('the memories of a topic stand around it, closer than the other topics', () => {
  const sim = settled(24, 3, { width: 870, height: 499 })
  const away = (a, b) => Math.hypot(a.x - b.x, a.y - b.y)
  for (const m of sim.nodes.filter((n) => n.node_type === 'memory')) {
    const own = sim.links.find((l) => l.sourceNode === m).targetNode
    for (const other of sim.nodes.filter((n) => n.node_type === 'concept' && n !== own)) assert.ok(away(m, own) < away(m, other), `${m.id} stands by ${own.id}`)
  }
})

test('the same graph always lands on the same picture', () => {
  const at = () => settled(20, 4, { width: 870, height: 499 }).nodes.map((n) => [n.id, n.x, n.y])
  assert.deepEqual(at(), at())
})

test('settleSimulation hands a layout over to the screen when its time is up', () => {
  const { nodes, links } = madeUp(60, 6)
  const sim = createSimulation(nodes, links)
  assert.equal(settleSimulation(sim, { budgetMs: -1 }), false)
  assert.equal(stepSimulation(sim), true, 'the rest of the steps are still to do')
})

// 캔버스에 무엇을 그렸는지 적기만 하는 2D 맥락 - 부른 적 없는 이름(`fillText` · `setLineDash`)은 곧 없는 함수라 던진다
function recorder() {
  const log = []
  const ctx = { globalAlpha: 1, fillStyle: '', strokeStyle: '', lineWidth: 1 }
  let path = []
  Object.assign(ctx, {
    setTransform() {}, clearRect() {},
    beginPath() { path = [] },
    moveTo(x, y) { path.push(['from', x, y]) },
    lineTo(x, y) { path.push(['to', x, y]) },
    arc(x, y, r, from, to) { path.push(['dot', x, y, r, to - from]) },
    stroke() { log.push({ kind: 'stem', path, alpha: ctx.globalAlpha, color: ctx.strokeStyle, width: ctx.lineWidth }) },
    fill() { log.push({ kind: 'dot', path, alpha: ctx.globalAlpha, color: ctx.fillStyle }) },
  })
  return { ctx, log }
}
const PALETTE = { bg: 'bg', mut: 'mut', acc: 'acc' }
function drawn(extra = {}) {
  const { nodes, links } = filterGraph(SAMPLE)
  const sim = createSimulation(nodes, links, { width: 640, height: 380 })
  settleSimulation(sim, { budgetMs: 5000 })
  const { ctx, log } = recorder()
  drawGraph(ctx, { nodes: sim.nodes, links: sim.links, camera: fitCamera(sim.nodes, 640, 380), palette: PALETTE, width: 640, height: 380, ...extra })
  const at = (id) => sim.byId.get(id)
  const last = (id) => log.filter((e) => e.kind === 'dot' && e.path[0][1] === at(id).x && e.path[0][2] === at(id).y).at(-1)
  return { sim, log, last, stems: log.filter((e) => e.kind === 'stem') }
}

test('the picture is round dots and thin stems of one colour, with no text at all', () => {
  const { sim, log, last, stems } = drawn()
  for (const n of sim.nodes) {
    assert.equal(last(n.id).path[0][0], 'dot')
    assert.ok(Math.abs(last(n.id).path[0][4] - Math.PI * 2) < 1e-9, 'a full circle, topics too')
    assert.equal(last(n.id).color, 'mut')
  }
  assert.equal(stems.reduce((sum, s) => sum + s.path.filter((p) => p[0] === 'to').length, 0), sim.links.length)
  assert.ok(stems.every((s) => s.color === 'mut' && s.width * fitCamera(sim.nodes, 640, 380).scale <= 1.5))
  assert.ok(log.every((e) => e.color !== 'acc'))
  assert.ok(last('concept:sqlite').alpha < last('mem_a').alpha, 'a topic is one shade quieter than a memory')
})

test('pointing at a dot lights it and its links and lets the rest step back', () => {
  const { neighbors } = filterGraph(SAMPLE)
  const { last, stems } = drawn({ focus: 'mem_b', lit: 1, neighbors: neighbors.get('mem_b') })
  assert.deepEqual([last('mem_b').color, last('mem_b').alpha], ['acc', 1])
  assert.equal(last('mem_a').alpha, 1, 'a linked memory stays bright')
  assert.ok(last('mem_orphan').alpha < 0.3)
  const lit = stems.filter((s) => s.color === 'acc')
  assert.equal(lit.length, 1)
  assert.equal(lit[0].path.filter((p) => p[0] === 'to').length, 2)
  assert.ok(stems.find((s) => s.color === 'mut').alpha < lit[0].alpha)
  // 막 가리킨 때에는 아직 평소의 그림과 같다 - 거기서부터 조금씩 바뀐다
  const start = drawn({ focus: 'mem_b', lit: 0, neighbors: neighbors.get('mem_b') })
  const rest = drawn()
  assert.equal(start.last('mem_orphan').alpha, rest.last('mem_orphan').alpha)
  assert.equal(start.last('concept:sqlite').alpha, rest.last('concept:sqlite').alpha)
})

test('a search lights what it found', () => {
  const { last } = drawn({ matched: new Set(['mem_a']) })
  assert.deepEqual([last('mem_a').color, last('mem_a').alpha], ['acc', 1])
  assert.ok(last('mem_b').alpha < 0.3)
})

test('stems get quieter as a graph gets crowded but never vanish', () => {
  assert.ok(stemAlpha(5) > stemAlpha(200))
  assert.ok(stemAlpha(100000) >= 0.2)
  assert.ok(stemAlpha(0) <= 0.6)
})
