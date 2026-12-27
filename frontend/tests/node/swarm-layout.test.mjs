// 스웜 지도의 자리 계산(D765) — 겹치지 않고, 한 번 놓인 타일이 움직이지 않고, 어떤 조각도 빠지지 않는다.
import assert from 'node:assert/strict'
import test from 'node:test'

import { CARD, densityOf, fieldCell, fieldDots, fieldHit, gutterPath, layoutSwarm, peakOf, relationEdges, rowsOf, shapeOf, shownSeats, TILE } from '../../src/lib/swarmLayout.js'
import { deskOf, laneById, memberName, mergeOf, planOf, quotaOf, seatName, sessionsOf } from '../../src/lib/swarm.js'

const attempt = (worker, item, start, { end = null, n = 1, kind = 'work', state = end === null ? 'running' : 'ok', instance = `${worker}#${item}` } = {}) => ({
  n, kind, worker, instance, lane: worker, started_at: start, iteration: 1, state, reason: null, ended_at: end, seconds: end === null ? null : end - start,
})
const piece = (id, order, state, attempts = [], more = {}) => ({
  id, order, title: id, state, attempts, needs: [], done_by: attempts.findLast((a) => a.state === 'ok')?.instance ?? null, ...more,
})
const seat = (id, more = {}) => ({ id, title: id, agent_name: id, lane: id, active: 0, ...more })
const doc = (items, seats, more = {}) => {
  const counts = { total: items.length }
  for (const i of items) counts[i.state] = (counts[i.state] || 0) + 1
  return { node: 'coordinator', iteration: 1, phase: 'working', round: 1, items, seats, lanes: [], calls: [], counts, ...more }
}

// 세션마다 선 자리 — 낱낱의 타일이든 점 판의 점이든 같은 것을 묻는다
const tilesOf = (map, d) => sessionsOf(d).map((s) => ({ ...map.at(s.id), session: s }))
// 지도에 선 것 전부 — 점 판은 그 판이 아니라 점 하나하나를 센다
const thingsOn = (map, d) => [...map.nodes.filter((n) => n.type !== 'session' && n.type !== 'field'), ...tilesOf(map, d)]
// 판(lane)은 바탕이라 겹침을 세지 않는다 — 제 카드와 타일을 담는지는 아래에서 따로 잰다
const overlaps = (all) => {
  const nodes = all.filter((n) => n.type !== 'lane')
  const hit = []
  for (let i = 0; i < nodes.length; i += 1) for (let j = i + 1; j < nodes.length; j += 1) {
    const [a, b] = [nodes[i], nodes[j]]
    if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) hit.push(`${a.id} × ${b.id}`)
  }
  return hit
}

// 여덟 일꾼이 조각 `count` 개를 나눠 도는 스웜 — `now` 까지 진행된 모습
function played(count, now, workers = ['a', 'b', 'c'], width = 3) {
  const free = workers.flatMap((w) => Array.from({ length: width }, () => ({ w, at: 0 })))
  const items = []
  for (let i = 0; i < count; i += 1) {
    const slot = free.sort((x, y) => x.at - y.at)[0]
    const start = slot.at
    const end = start + 5 + ((i * 7) % 11)
    slot.at = end
    const id = `p${i + 1}`
    if (start > now) items.push(piece(id, i + 1, 'ready'))
    else items.push(piece(id, i + 1, end <= now ? 'done' : 'running', [attempt(slot.w, id, start, end <= now ? { end } : {})]))
  }
  return doc(items, workers.map((w) => seat(w)))
}

test('nothing on the map overlaps, at every density and at every moment', () => {
  for (const [count, times] of [[6, [0, 4, 30]], [40, [0, 12, 60]], [160, [20, 90]], [500, [40, 400]], [2000, [900, 1e6]]]) {
    for (const now of times) {
      const d = played(count, now)
      const map = layoutSwarm(d)
      assert.deepEqual(overlaps(thingsOn(map, d)), [], `${count} pieces at ${now}s`)
      assert.ok([...map.nodes, ...tilesOf(map, d)].every((n) => n.x >= 0 && n.y >= 0 && n.x + n.w <= map.width && n.y + n.h <= map.height))
    }
  }
})

test('every piece is on the map: as a session tile or in the queue', () => {
  for (const [count, now] of [[40, 12], [500, 90], [2000, 900]]) {
    const { nodes } = layoutSwarm(played(count, now))
    const drawn = nodes.flatMap((n) => (n.type === 'session' ? [n.data.session] : n.type === 'field' ? n.data.sessions : []))
    const queued = nodes.find((n) => n.type === 'desk').data.queue
    assert.ok(drawn.length > 0 && queued.length > 0)
    assert.equal(new Set([...drawn.map((s) => s.item.id), ...queued.map((i) => i.id)]).size, count)
  }
})

test('a tile keeps its place inside its agent while the swarm moves on', () => {
  const place = (d) => {
    const tiles = tilesOf(layoutSwarm(d), d)
    const tops = {}
    for (const n of tiles) tops[n.session.seat] = Math.min(tops[n.session.seat] ?? Infinity, n.y)
    return new Map(tiles.map((n) => [n.id, [n.x, n.y - tops[n.session.seat]]]))
  }
  for (const [count, early, late] of [[30, 14, 40], [500, 90, 300], [2000, 200, 1500]]) {
    const before = place(played(count, early))
    const after = place(played(count, late))
    assert.ok(before.size > 5 && after.size > before.size)
    for (const [id, where] of before) assert.deepEqual(after.get(id), where, id)
  }
})

test('sessions that ran together never share a row', () => {
  const rows = rowsOf(sessionsOf(doc([
    piece('p1', 1, 'done', [attempt('a', 'p1', 0, { end: 10 })]), piece('p2', 2, 'done', [attempt('a', 'p2', 1, { end: 4 })]),
    piece('p3', 3, 'done', [attempt('a', 'p3', 4.1, { end: 9 })]), piece('p4', 4, 'running', [attempt('a', 'p4', 10.05)]),
  ], [seat('a')])))
  assert.deepEqual(rows.map((r) => r.map((s) => s.item.id)), [['p1', 'p4'], ['p2', 'p3']])
  // 앞 세션의 끝이 다음 세션의 시작보다 조금 늦게 적혀도 줄을 새로 만들지 않는다
  const close = rowsOf(sessionsOf(doc([piece('p1', 1, 'done', [attempt('a', 'p1', 0, { end: 10 })]), piece('p2', 2, 'running', [attempt('a', 'p2', 9.9)])], [seat('a')])))
  assert.equal(close.length, 1)
})

test('a long run wraps instead of growing sideways, and a full row stays as it is', () => {
  const inARow = (count) => doc(Array.from({ length: count }, (_, i) => piece(`p${i}`, i + 1, 'done', [attempt('a', `p${i}`, i * 10, { end: i * 10 + 9 })])), [seat('a')])
  const rows = (d) => rowsOf(sessionsOf(d), TILE.full.cols).map((r) => r.length)
  assert.deepEqual([rows(inARow(4)), rows(inARow(5)), rows(inARow(9))], [[4], [4, 1], [4, 4, 1]])
  const widths = [4, 30, 48].map((n) => layoutSwarm(inARow(n)).width)
  assert.equal(new Set(widths).size, 1, 'four in a row or forty-eight, the map is as wide')
  for (const n of [48, 180, 500]) assert.ok(layoutSwarm(inARow(n)).width < 2200, `${n} sessions one after another`)
})

// 지도를 칸에 맞췄을 때의 배율 — 지도는 제 크기보다 커지지 않는다
const zoomIn = (map, room) => Math.min(1, room.w / map.width, room.h / map.height)
const LAPTOP = { w: 1080, h: 730 }                          // 1440 × 900 창의 Runs 에서 지도가 놓이는 칸(여백을 뺐다)

test('a map is as many columns wide as reads largest in the room it has', () => {
  const rooms = [LAPTOP, { w: 720, h: 520 }, { w: 1540, h: 900 }, { w: 2150, h: 1240 }]
  for (const [count, workers] of [[6, 2], [15, 3], [24, 3], [48, 4], [90, 5], [170, 5], [260, 5], [480, 8], [2000, 5], [10000, 3]]) {
    const d = played(count, 1e6, Array.from({ length: workers }, (_, i) => `w${i}`))
    for (const room of rooms) {
      const { density, cols } = shapeOf(d, room)
      const zoom = (c) => zoomIn(layoutSwarm(d, { cols: c }), room)
      const step = Math.ceil(TILE[density].cols / 60)       // 점 판의 칸은 수백이다 — 사이를 띄워 견준다
      const best = Math.max(...Array.from({ length: Math.floor(TILE[density].cols / step) }, (_, i) => zoom((i + 1) * step)))
      assert.ok(zoom(cols) >= best * 0.85, `${count} pieces in ${room.w}×${room.h}: ${cols} columns read at ${zoom(cols).toFixed(2)}, ${best.toFixed(2)} is possible`)
    }
  }
  // 보통 창에서 셋이 조각 열다섯을 잇따라 하는 지도 — 14px 글씨가 10px 아래로 내려가지 않는다
  const fifteen = played(15, 1e6, ['a', 'b', 'c'], 1)
  assert.ok(zoomIn(layoutSwarm(fifteen, { cols: shapeOf(fifteen, LAPTOP).cols }), LAPTOP) > 0.72)
  assert.ok(zoomIn(layoutSwarm(fifteen), LAPTOP) < 0.6, 'four in a row were too small to read')
})

test('the columns stay as they are while the swarm works, and only move when it pays', () => {
  let last = null
  const seen = new Set()
  for (const now of [0, 4, 9, 14, 30, 60, 1e6]) {
    last = shapeOf(played(24, now), LAPTOP, last)
    seen.add(last.cols)
  }
  assert.equal(seen.size, 1)
  const d = played(24, 20)
  assert.deepEqual(shapeOf(d, { w: 1040, h: 700 }, last), last, 'a slightly smaller window')
  assert.equal(shapeOf(d, { w: 2400, h: 640 }, last).cols, TILE.full.cols, 'a wide and low one')
  assert.deepEqual(shapeOf(d, { w: 2400, h: 640 }, last, true), last, 'unless someone placed the map by hand')
  // 확인을 켠 스웜은 조각마다 세션이 둘이다 — 처음부터 그만큼을 센다
  const checked = { ...played(24, 0), spec: { check: 'peer' } }
  assert.equal(shapeOf(checked, LAPTOP).cols, shapeOf(played(48, 0), LAPTOP).cols)
  // 아직 나누지 않았거나 놓인 칸을 모르면 고르지 않는다
  assert.deepEqual([shapeOf(doc([], [seat('a')]), LAPTOP), shapeOf(d, null), shapeOf(null, LAPTOP)].map((s) => s.cols), [null, null, null])
})

test('with no number set, the map leaves a row for everyone that ran together', () => {
  assert.deepEqual([peakOf([]), peakOf(sessionsOf(played(40, 12))), peakOf(sessionsOf(played(40, 400, ['a'], 5)))], [0, 9, 5])
  // 마흔이 함께 돌고 있으면 줄도 마흔이다 - 그 수를 상한으로 적은 스웜과 같은 그림이고, 넷씩 도는 스웜의 그림이 아니다
  const crowd = doc(Array.from({ length: 40 }, (_, i) => piece(`p${i}`, i, 'running', [attempt('a', `p${i}`, 1)])), [seat('a')])
  const cols = (max_workers) => shapeOf({ ...crowd, limits: { max_workers } }, { w: 1200, h: 900 }).cols
  assert.equal(cols(null), cols(40))
  assert.notEqual(cols(null), cols(4))
})

test('two tries in the same session are two tiles', () => {
  const d = doc([piece('p1', 1, 'running', [attempt('a', 'p1', 0, { end: 3, state: 'failed' }), attempt('a', 'p1', 4, { n: 2 })])], [seat('a')])
  const tiles = layoutSwarm(d).nodes.filter((n) => n.type === 'session')
  assert.deepEqual(tiles.map((n) => n.id), ['run:a#p1@1', 'run:a#p1@2'])
  assert.deepEqual(tiles.map((n) => n.data.session.mark), ['', '2nd try'])
})

test('the tiles get smaller as the swarm grows, and never grow back', () => {
  assert.deepEqual([1, 48, 49, 180, 181, 1000, 1001, 10000].map((n) => densityOf(n, 0)), ['full', 'full', 'small', 'small', 'dot', 'dot', 'speck', 'speck'])
  assert.equal(densityOf(3, 200), 'dot')          // 아직 셋만 돌아도 조각이 200 이면 처음부터 작다 — 도는 중에 그림이 바뀌지 않는다
  for (const [count, density] of [[40, 'full'], [160, 'small'], [500, 'dot'], [2000, 'speck']]) {
    const d = played(count, 0)
    const map = layoutSwarm(d)
    assert.equal(map.density, density)
    assert.ok(tilesOf(map, d).length > 0 && tilesOf(map, d).every((t) => t.w === TILE[density].w && t.h === TILE[density].h))
  }
})

test('thousands of sessions are one drawing for each agent, and every dot is its session', () => {
  const d = played(2000, 900)
  const map = layoutSwarm(d)
  assert.ok(map.nodes.length < 12 && map.edges.length < 12, 'the map stays a handful of things however many pieces there are')
  const fields = map.nodes.filter((n) => n.type === 'field')
  assert.equal(fields.reduce((n, f) => n + f.data.sessions.length, 0), sessionsOf(d).length)
  for (const { x, y, w, h, data } of fields) {
    assert.ok(data.sessions.every((s) => s.seat === data.seat.id))
    data.sessions.forEach((s, i) => {
      const cell = fieldCell(data, i)
      const at = map.at(s.id)
      assert.deepEqual([at.x, at.y, at.w, at.h], [x + cell.x, y + cell.y, cell.w, cell.h])
      assert.equal(fieldHit(data, cell.x + cell.w / 2, cell.y + cell.h / 2), i)
      assert.equal(fieldHit(data, cell.x, cell.y), i)
    })
    // 마지막 줄의 빈 자리와 판의 바깥에는 아무도 없다
    const rest = data.sessions.length % data.cols
    if (rest) assert.equal(fieldHit(data, w - 1, h - 1), -1)
    assert.deepEqual([fieldHit(data, w + 20, 5), fieldHit(data, 5, h + 20), fieldHit(data, -20, 5)], [-1, -1, -1])
  }
  assert.equal(map.at('run:nobody@1'), null)
})

test('a dot tells its state by its shape, and only the plates that changed are drawn again', () => {
  const states = ['ok', 'failed', 'running', 'limited', 'cancelled']
  const mixed = doc(states.map((state, i) => piece(`p${i}`, i + 1, state === 'ok' ? 'done' : 'running', [attempt('a', `p${i}`, i, { end: state === 'running' ? null : i + 1, state })])), [seat('a')])
  const field = (d) => ({ sessions: sessionsOf(d), cols: 40, tile: TILE.speck })
  const [plate] = fieldDots(field(mixed))
  assert.deepEqual(Object.keys(plate).sort(), ['err', 'idle', 'live', 'ok', 'warn'])
  const shape = (d) => d.replace(/^M[\d.]+,[\d.]+/, '')      // 자리를 걷고 남은 모양
  assert.equal(new Set(Object.values(plate).map(shape)).size, 5)
  const before = played(1800, 700)
  const last = sessionsOf(before).length - 1
  const at = before.items.indexOf(sessionsOf(before)[last].item)
  const after = { ...before, items: before.items.map((i, n) => (n === at ? { ...i, attempts: i.attempts.map((a) => ({ ...a, state: 'failed', ended_at: a.started_at + 1 })) } : i)) }
  const [was, now] = [fieldDots(field(before)), fieldDots(field(after))]
  assert.ok(was.length > 1 && was.length === now.length)
  assert.deepEqual(was.slice(0, -1), now.slice(0, -1))
  assert.notDeepEqual(was.at(-1), now.at(-1))
})

test('agents that never worked fold into one card once there are many', () => {
  const seats = Array.from({ length: 12 }, (_, i) => seat(`s${i}`))
  const d = doc([piece('p1', 1, 'running', [attempt('s11', 'p1', 0)])], seats)
  const { shown, folded } = shownSeats(d, sessionsOf(d))
  assert.equal(shown.length, 8)
  assert.ok(shown.some((s) => s.id === 's11'), 'the one that works is always drawn')
  assert.equal(folded.length, 4)
  assert.ok(layoutSwarm(d).nodes.some((n) => n.type === 'more'))
  assert.equal(layoutSwarm(d, { expanded: true }).nodes.filter((n) => n.type === 'seat').length, 12)
})

test('edges run between things that are on the map, and only work that is going on flows', () => {
  const d = played(12, 6)
  d.seats[0].active = 2
  const map = layoutSwarm(d)
  const ids = new Set(map.nodes.map((n) => n.id))
  assert.ok(map.edges.every((e) => ids.has(e.source) && ids.has(e.target)))
  assert.equal(new Set(map.edges.map((e) => e.id)).size, map.edges.length)
  const running = new Set(map.nodes.filter((n) => n.data?.session?.state === 'running').map((n) => n.id))
  assert.ok(running.size > 0)
  for (const e of map.edges.filter((x) => x.target.startsWith('run:'))) assert.equal(e.flow, running.has(e.target))
  // 점 판에는 에이전트마다 선 하나가 가고, 그 에이전트가 일하는 동안 흐른다
  const many = played(600, 90)
  many.seats = many.seats.map((s) => ({ ...s, active: s.id === 'a' ? 3 : 0 }))
  assert.deepEqual(layoutSwarm(many).edges.filter((e) => e.target.startsWith('field:')).map((e) => [e.source, e.target, e.flow]), [['seat:a', 'field:a', true], ['seat:b', 'field:b', false], ['seat:c', 'field:c', false]])
  assert.ok(map.edges.filter((e) => e.target === 'merge').every((e) => !e.flow))
  assert.ok(layoutSwarm({ ...d, phase: 'merging' }).edges.filter((e) => e.target === 'merge').every((e) => e.flow))
})

test('every line ends on the edge of its cards, and an agent sends one line to the merge', () => {
  const ends = (d) => { const n = d.match(/-?\d+(\.\d+)?/g).map(Number); return [n.slice(0, 2), n.slice(-2)] }
  for (const [count, now] of [[6, 4], [40, 12], [160, 60], [500, 90]]) {
    const map = layoutSwarm(played(count, now))
    const at = new Map(map.nodes.map((n) => [n.id, n]))
    const middle = (n) => n.y + (n.type === 'desk' ? CARD.h : n.h) / 2
    for (const e of map.edges) {
      const [[x1, y1], [x2, y2]] = ends(e.d)
      const from = e.target === 'merge' ? at.get(e.source.replace('seat:', 'lane:')) || at.get(e.source) : at.get(e.source)
      const to = at.get(e.target)
      assert.equal(x1, from.x + from.w, `${e.id} leaves the right edge`)
      assert.deepEqual([x2, y2], [to.x, middle(to)], `${e.id} meets the left edge`)
      assert.ok(Math.abs(y1 - middle(from)) <= 1, e.id)
      assert.ok(e.len >= x2 - x1 && e.len > 0)
    }
    const merging = map.edges.filter((e) => e.target === 'merge').map((e) => e.source)
    assert.equal(new Set(merging).size, merging.length)
    assert.ok(merging.length <= 3)
  }
})

test('a lane holds its agent and every session of that agent', () => {
  for (const [count, now] of [[6, 4], [40, 60], [500, 90], [2000, 900]]) {
    const d = played(count, now)
    const map = layoutSwarm(d)
    const tiles = tilesOf(map, d)
    for (const lane of map.nodes.filter((n) => n.type === 'lane')) {
      const mine = [map.at(`seat:${lane.data.seat.id}`), ...tiles.filter((n) => n.session.seat === lane.data.seat.id)]
      assert.ok(mine.length > 1)
      for (const n of mine) assert.ok(n.x > lane.x && n.y > lane.y && n.x + n.w < lane.x + lane.w && n.y + n.h < lane.y + lane.h, `${n.id} in ${lane.id}`)
    }
  }
})

test('a line to an earlier try never crosses another session', () => {
  for (const [count, now, step] of [[40, 60, 1], [160, 90, 9], [500, 400, 41], [1500, 900, 97]]) {
    const d = played(count, now)
    const map = layoutSwarm(d)
    const tiles = tilesOf(map, d)
    const some = tiles.filter((_, i) => i % step === 0)
    assert.ok(some.length > 5)
    for (const a of some) for (const b of some.filter((t) => t !== a)) {
      const path = gutterPath(a, b, TILE[map.density])
      for (let i = 1; i < path.length; i += 1) {
        const [[x1, y1], [x2, y2]] = [path[i - 1], path[i]]
        const [l, r, t, u] = [Math.min(x1, x2), Math.max(x1, x2), Math.min(y1, y2), Math.max(y1, y2)]
        assert.ok(l === r || t === u, 'only straight steps')
        assert.ok(!tiles.some((n) => l < n.x + n.w && r > n.x && t < n.y + n.h && u > n.y), `${a.id} → ${b.id}`)
      }
    }
  }
})

test('a picked session shows what it waited for and its other tries', () => {
  const d = doc([
    piece('p1', 1, 'done', [attempt('a', 'p1', 0, { end: 5 })]),
    piece('p2', 2, 'done', [attempt('a', 'p2', 6, { end: 7, state: 'limited' }), attempt('b', 'p2', 8, { n: 2, end: 12 })], { needs: ['p1'] }),
  ], [seat('a'), seat('b')])
  const got = relationEdges(d, 'run:b#p2@2')
  assert.deepEqual(got.map((e) => [e.kind, e.source, e.target]), [['needs', 'run:a#p1@1', 'run:b#p2@2'], ['again', 'run:a#p2@1', 'run:b#p2@2']])
  assert.deepEqual(relationEdges(d, 'run:nobody@1'), [])
  assert.ok(relationEdges(d, 'run:b#p2@2', layoutSwarm(d)).every((e) => /^M[\d.,]+( L[\d.,-]+ Q[\d.,-]+ [\d.,-]+)+ L[\d.,-]+$/.test(e.d)))
})

test('a split piece is tied to its parts, and the parts to the session that puts them together', () => {
  const asked = attempt('a', 'big', 0, { end: 3, kind: 'split' })
  const parts = [piece('p1', 2, 'done', [attempt('b', 'p1', 4, { end: 6 })], { parent: 'big' }), piece('p2', 3, 'running', [attempt('a', 'p2', 4)], { parent: 'big' }), piece('p3', 4, 'ready', [], { parent: 'big' })]
  const lines = (d, id) => relationEdges(d, id).map((e) => [e.kind, e.source, e.target])
  const going = doc([piece('big', 1, 'waiting', [asked], { done_by: null }), ...parts], [seat('a'), seat('b')])
  assert.deepEqual(lines(going, 'run:a#big@1'), [['parts', 'run:a#big@1', 'run:b#p1@1'], ['parts', 'run:a#big@1', 'run:a#p2@1']])       // 아직 줄 선 부분에는 세션이 없다
  assert.deepEqual(lines(going, 'run:b#p1@1'), [['parts', 'run:a#big@1', 'run:b#p1@1']])
  const over = doc([piece('big', 1, 'done', [asked, attempt('a', 'big', 9, { n: 2, end: 12 })]), parts[0]], [seat('a'), seat('b')])
  assert.deepEqual(lines(over, 'run:a#big@2'), [['parts', 'run:b#p1@1', 'run:a#big@2']], 'the split and the merge are not two tries of the same work')
  assert.deepEqual(lines(over, 'run:b#p1@1'), [['parts', 'run:a#big@1', 'run:b#p1@1'], ['parts', 'run:b#p1@1', 'run:a#big@2']])
  assert.deepEqual(layoutSwarm(going).nodes.find((n) => n.id === 'desk').data.queue.map((i) => i.id), ['p3'])
})

test('a swarm that has not split its work yet still draws', () => {
  const map = layoutSwarm(doc([], [seat('a'), seat('b')], { phase: 'planning', counts: { total: 0 } }))
  assert.deepEqual(map.nodes.map((n) => n.type).sort(), ['desk', 'merge', 'seat', 'seat'])
  // 아직 아무도 일하지 않아도 합치기까지 이어져 있다 — 옅은 선이다
  assert.deepEqual(map.edges.map((e) => [e.source, e.target, e.tone]), [['desk', 'seat:a', null], ['desk', 'seat:b', null], ['seat:a', 'merge', 'ahead'], ['seat:b', 'merge', 'ahead']])
  assert.deepEqual(layoutSwarm(null).nodes, [])
})

// ── 돌기 전의 팀(Studio 의 설계도) ──
const ROSTER = [{ id: 'claude', name: 'Claude', engine: { model_id: 'claude-code', submodel: 'opus' } }, { id: 'sql', name: 'SQL expert', agent_class: 'custom' }]
const team = (nodes, swarm = {}, mode = 'swarm') => ({ graph: { nodes, edges: [] }, policy: { orchestration: { mode, conductor: 'lead', swarm } } })

test('a swarm team reads as coordinator, agents, merge before it runs', () => {
  const plan = planOf(team([{ id: 'lead', agent_ref: 'claude' }, { id: 'db', agent_ref: 'sql', role: { title: 'Migrations' } }, { id: 'empty' }], { specialists: ['db'], max_workers: 8, merge: 'collect' }), {
    roster: ROSTER, errors: new Set(['empty']),
    survey: { workers: [{ id: 'claude', remaining: 62, metered: false, why: null, held: null }, { id: 'sql', remaining: null, metered: true, why: 'Signed out' }] },
  })
  assert.deepEqual(plan.seats.map((s) => [s.id, seatName(s), s.specialist, s.closed, s.error]), [
    ['lead', 'Lead', false, null, false], ['db', 'Migrations', true, 'Signed out', false], ['empty', 'Empty', false, 'Choose an agent', true]])
  assert.equal(plan.seats[0].model, 'claude-code:opus')
  assert.equal(quotaOf(laneById(plan, plan.seats[0].lane)).text, '62% left')
  assert.deepEqual([deskOf(plan).line, mergeOf(plan).line, plan.desk.agent], ['Up to 8 at once', 'Every result in one list', 'claude'])
  assert.equal(deskOf(planOf(team([{ id: 'lead', agent_ref: 'claude' }]))).line, 'As many at once as will fit')
  const map = layoutSwarm(plan)
  assert.deepEqual(overlaps(map.nodes), [])
  assert.deepEqual(map.nodes.map((n) => n.id), ['desk', 'seat:lead', 'seat:db', 'seat:empty', 'add', 'merge'])
  assert.deepEqual(map.edges.map((e) => `${e.source}>${e.target}`).sort(), ['desk>seat:db', 'desk>seat:empty', 'desk>seat:lead', 'seat:db>merge', 'seat:empty>merge', 'seat:lead>merge'])
  assert.ok(map.nodes.every((n) => n.x + n.w <= map.width && n.y + n.h <= map.height))
})

test('a seat is called by its role, then by the name someone gave the node, then by its agent', () => {
  const name = (more) => seatName({ id: 'claude', title: 'claude', agent: 'claude', agent_name: 'Claude Code', ...more })
  assert.equal(name({ title: 'Reviewer' }), 'Reviewer')
  assert.equal(name({ id: 'risk_check', title: 'risk_check' }), 'Risk Check')
  assert.deepEqual([name({}), name({ id: 'claude-2', title: 'claude-2' }), name({ id: 'n_7f3a', title: 'n_7f3a' })], ['Claude Code', 'Claude Code', 'Claude Code'])
  assert.equal(name({ agent_name: '' }), 'Claude')
  assert.equal(seatName(null), '')
  assert.equal(memberName({ id: 'claude', agent_ref: 'claude' }, ROSTER), 'Claude')
})

test('a node a swarm cannot use stands apart with no line, and other teams have no plan', () => {
  const plan = planOf(team([{ id: 'lead', agent_ref: 'claude' }, { id: 'join', kind: 'function' }]), { roster: ROSTER })
  assert.deepEqual(plan.seats.map((s) => [s.id, !!s.loose, s.error]), [['lead', false, false], ['join', true, true]])
  assert.ok(layoutSwarm(plan).edges.every((e) => !`${e.source}${e.target}`.includes('join')))
  assert.equal(planOf(team([{ id: 'lead', agent_ref: 'claude' }], {}, 'dynamic')), null)
  assert.equal(planOf(team([])), null)
  assert.equal(planOf(null), null)
})
