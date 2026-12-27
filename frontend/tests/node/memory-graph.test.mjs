// 기억 그래프(D716) · 정제 대기열(D718) 화면의 순수 판정 - features/memory/graphModel.js · captureModel.js 를 그대로 import 해 잰다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { NODE_H, NODE_W, RELATIONS, layout, linksOf, relationLabel, sides, snippet, toFlow, toggleRelation, wayLabel } from '../../src/features/memory/graphModel.js'
import { canRetry, countsLine, curatorChoices, outcome, reasonText, stateLabel } from '../../src/features/memory/captureModel.js'

const id = (c) => `mem_${c.repeat(32)}`
const A = id('a'), B = id('b'), C = id('c'), D = id('d')
const GRAPH = {
  root: A,
  depth: 2,
  truncated: false,
  nodes: [
    { id: A, hop: 0, body: 'Deploys go out on Friday.', scope: 'personal', status: 'confirmed' },
    { id: B, hop: 1, body: 'Release notes are written by the on-call.', scope: 'personal', status: 'inferred' },
    { id: C, hop: 1, body: 'Deploys used to go out on Thursday.', scope: 'task', status: 'confirmed' },
    { id: D, hop: 2, body: null, scope: 'personal', status: 'retired' },
  ],
  links: [
    { id: 'lnk_1', source: A, target: B, relation: 'supports', origin: 'human' },
    { id: 'lnk_2', source: A, target: C, relation: 'supersedes', origin: 'agent' },
    { id: 'lnk_3', source: B, target: D, relation: 'related', origin: 'auto' },
    { id: 'lnk_x', source: C, target: id('e'), relation: 'part_of', origin: 'human' },   // 다른 끝이 답에 없다(잘린 그래프)
  ],
}

test('the relation list matches the server and every relation has a label', () => {
  assert.deepEqual(RELATIONS, ['related', 'supports', 'contradicts', 'supersedes', 'derived_from', 'part_of'])
  for (const r of RELATIONS) assert.match(relationLabel(r), /^[A-Z][a-z ]+$/, r)
  assert.equal(relationLabel('derived_from'), 'Derived from')
})

test('layout puts the root in the middle and each hop on its own wide ring without overlaps', () => {
  const at = layout(GRAPH.nodes)
  const centre = (p) => ({ x: p.x + NODE_W / 2, y: p.y + NODE_H / 2 })
  assert.deepEqual(centre(at.get(A)), { x: 0, y: 0 })
  const onRing = (p, hop) => {
    const c = centre(p)
    return (c.x / (1.3 * 260 * hop)) ** 2 + (c.y / (0.62 * 260 * hop)) ** 2
  }
  for (const n of [B, C]) assert.ok(Math.abs(onRing(at.get(n), 1) - 1) < 0.02, `hop 1 ${n}`)
  assert.ok(Math.abs(onRing(at.get(D), 2) - 1) < 0.02, 'hop 2')
  // 붐비는 고리도 칸끼리 겹치지 않는다(가로 NODE_W 또는 세로 NODE_H 만큼 떨어진다)
  for (const size of [3, 5, 12, 30]) {
    const crowd = [{ id: 'root', hop: 0 }, ...Array.from({ length: size }, (_, i) => ({ id: `n${i}`, hop: 1 + (i % 2) }))]
    const pts = [...layout(crowd).values()]
    for (let i = 0; i < pts.length; i += 1) {
      for (let j = i + 1; j < pts.length; j += 1) {
        const apart = Math.abs(pts[i].x - pts[j].x) >= NODE_W || Math.abs(pts[i].y - pts[j].y) >= NODE_H
        assert.ok(apart, `${size}: boxes ${i} and ${j} overlap`)
      }
    }
  }
  assert.deepEqual(layout(GRAPH.nodes), at, 'same answer, same places')
})

test('an edge leaves and enters on the sides that face each other', () => {
  assert.deepEqual(sides({ x: 0, y: 0 }, { x: 300, y: 20 }), ['right', 'left'])
  assert.deepEqual(sides({ x: 0, y: 0 }, { x: -300, y: 20 }), ['left', 'right'])
  assert.deepEqual(sides({ x: 0, y: 0 }, { x: 40, y: 200 }), ['bottom', 'top'])
  assert.deepEqual(sides({ x: 0, y: 0 }, { x: 40, y: -200 }), ['top', 'bottom'])
  const edge = toFlow(GRAPH).edges[0]
  assert.match(edge.sourceHandle, /^s-(top|right|bottom|left)$/)
  assert.match(edge.targetHandle, /^t-(top|right|bottom|left)$/)
})

test('toFlow draws arrows only for directed relations and drops links to missing ends', () => {
  const flow = toFlow(GRAPH, { selected: B })
  assert.deepEqual(flow.nodes.map((n) => n.id), [A, B, C, D])
  assert.equal(flow.nodes.find((n) => n.id === A).data.root, true)
  assert.equal(flow.nodes.find((n) => n.id === B).selected, true)
  assert.deepEqual(flow.edges.map((e) => e.id), ['lnk_1', 'lnk_2', 'lnk_3'])
  const byId = Object.fromEntries(flow.edges.map((e) => [e.id, e]))
  assert.equal(byId.lnk_1.markerEnd.type, 'arrowclosed')
  assert.equal(byId.lnk_3.markerEnd, undefined, 'related has no direction')
  assert.match(byId.lnk_1.style.stroke, /^var\(--color-/, 'colors come from theme tokens')
  assert.deepEqual(toFlow(null), { nodes: [], edges: [] })
})

test('linksOf reads each link from the chosen memory and keeps ends outside the view', () => {
  const rows = linksOf(GRAPH, C)
  assert.deepEqual(rows.map((r) => [r.link.id, r.otherId, r.way]), [['lnk_2', A, 'in'], ['lnk_x', id('e'), 'out']])
  assert.equal(rows[1].other, null)
  assert.equal(wayLabel(rows[0]), '← Supersedes')
  assert.equal(wayLabel(rows[1]), 'Part of →')
  assert.equal(wayLabel(linksOf(GRAPH, D)[0]), 'Related')
})

test('the relation filter toggles one relation and all of them means no filter', () => {
  assert.deepEqual(toggleRelation([], 'supports'), ['supports'])
  assert.deepEqual(toggleRelation(['supports', 'related'], 'supports'), ['related'])
  const allButOne = RELATIONS.filter((r) => r !== 'part_of')
  assert.deepEqual(toggleRelation(allButOne, 'part_of'), [])
  assert.deepEqual(toggleRelation(['part_of', 'related'], 'supports'), ['related', 'supports', 'part_of'], 'kept in server order')
})

test('snippet folds whitespace and cuts with an ellipsis', () => {
  assert.equal(snippet('  a\n\nb  '), 'a b')
  assert.equal(snippet('x'.repeat(10), 5), 'xxxx…')
  assert.equal(snippet(null), '')
})

test('capture rows read as words, and only finished failures can be retried', () => {
  assert.equal(stateLabel('queued'), 'Waiting')
  assert.equal(canRetry({ state: 'failed' }), true)
  assert.equal(canRetry({ state: 'refused' }), true)
  assert.equal(canRetry({ state: 'done' }), false)
  assert.equal(canRetry({ state: 'running' }), false)
  assert.equal(outcome({ state: 'done', written: 2, linked: 1 }), 'Kept 2 memories, 1 link.')
  assert.equal(outcome({ state: 'done', written: 0, reason: 'nothing_new' }), 'Nothing new to keep.')
  assert.equal(outcome({ state: 'refused', reason: 'agent_missing' }), 'The agent is not in Agent Hub.')
  assert.equal(reasonText('some_future_tag'), 'Something went wrong.')
  assert.equal(reasonText(null), '')
})

test('the summary of the runs skips empty states', () => {
  assert.equal(countsLine({ queued: 2, running: 0, done: 5, failed: 1 }), '2 waiting · 5 done · 1 failed')
  assert.equal(countsLine({}), '')
})

test('curator choices keep roster ids and a chosen agent that left the roster', () => {
  const roster = [{ id: 'claude', name: 'Claude' }, { id: 'Bad Id', name: 'x' }, { id: 'codex' }, { id: 'claude', name: 'dup' }]
  assert.deepEqual(curatorChoices(roster, 'gone-agent'), [
    { id: 'claude', name: 'Claude' }, { id: 'codex', name: 'codex' }, { id: 'gone-agent', name: 'gone-agent (not in Agent Hub)' },
  ])
  assert.deepEqual(curatorChoices(null, ''), [])
})
