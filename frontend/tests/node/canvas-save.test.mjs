// Save as · Duplicate 의 늦은 응답이 캔버스에 닿는 판정(lib/canvasSave.js) - 옛 판은 묻지 않고 캔버스를 요청을 보낼 때의 사본으로 바꾸고 되돌리기 이력을 비웠다.
// 여기의 캔버스는 components/StructureEditor.jsx 의 이력 규약(past · future 는 문서의 JSON 글, 편집은 past 에 쌓고 future 를 버린다)을 그대로 흉내 낸 작은 모형이다.
import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import { canvasTicket, landCopy, ontoCopy } from '../../src/lib/canvasSave.js'

const clone = (value) => JSON.parse(JSON.stringify(value))
const node = (id, prompt = id) => ({ id, agent_ref: 'claude', role_prompt: prompt, position: { x: 0, y: 0 } })
const team = (id, nodes, meta = {}) => ({
  meta: { id, name: 'Research', version: 1, status: 'testing', ...meta },
  graph: { nodes: nodes.map((n) => (typeof n === 'string' ? node(n) : n)), edges: [], parallel_groups: [], final_output: 'plan' },
  policy: { max_parallel: 1 },
  base_version: 'v-original',
})

// 캔버스의 모형 - 편집 · 되돌리기 · 다시 실행이 이력을 그 자리에서 고친다(StructureEditor 의 hist 와 같다)
function canvas(doc, gen = 1) {
  const c = { gen, working: doc, past: [], future: [] }
  c.edit = (change) => {
    c.past.push(JSON.stringify(c.working))
    c.future.length = 0
    const next = clone(c.working)
    change(next)
    c.working = next
  }
  c.undo = () => { c.future.push(JSON.stringify(c.working)); c.working = JSON.parse(c.past.pop()) }
  c.redo = () => { c.past.push(JSON.stringify(c.working)); c.working = JSON.parse(c.future.pop()) }
  c.open = (other) => { c.gen += 1; c.working = other; c.past = []; c.future = [] }
  c.land = (ticket, from, copy) => landCopy({ ticket, nowGen: c.gen, from, current: c.working, copy, history: c })
  return c
}

// 서버가 쓴 사본 - saveAs 와 duplicateTeam 가 보내는 모양에 서버가 기준 판과 제 칸을 채워 돌려준다
function savedAs(from, name) {
  const c = clone(from)
  c.meta.id = 'research-copy'
  c.meta.name = name
  c.meta.status = 'draft'
  return { ...c, base_version: 'v-copy', meta: { ...c.meta, updated_at: '2026-12-01T00:00:00Z' } }
}
function duplicated(from, name) {
  const c = savedAs(from, name)
  c.meta.id = `${from.meta.id}-x7k2`
  c.meta.parent_id = from.meta.id
  c.meta.version = (from.meta.version || 1) + 1
  return c
}

describe('a late copy response and the canvas it finds', () => {
  test('another team opened while the request ran - the response touches nothing', () => {
    const view = canvas(team('research', ['plan']))
    const from = view.working
    const ticket = canvasTicket(view.gen, view)
    const copy = savedAs(from, 'Research copy')
    view.open(team('billing', ['collect', 'report']))
    view.edit((doc) => { doc.graph.nodes.push(node('audit')) })
    assert.equal(view.land(ticket, from, copy), null)
  })

  test('the same generation but a different document, or a closed canvas, is not that canvas either', () => {
    const from = team('research', ['plan'])
    const ticket = canvasTicket(4, { past: [], future: [] })
    const copy = savedAs(from, 'Research copy')
    assert.equal(landCopy({ ticket, nowGen: 4, from, current: team('billing', ['plan']), copy, history: { past: [], future: [] } }), null)
    assert.equal(landCopy({ ticket, nowGen: 4, from, current: null, copy, history: { past: [], future: [] } }), null)
    assert.equal(landCopy({ ticket, nowGen: 5, from, current: from, copy, history: { past: [], future: [] } }), null)
  })

  test('a canvas nobody touched takes the copy as it is and starts a new history', () => {
    const view = canvas(team('research', ['plan']))
    view.edit((doc) => { doc.graph.nodes.push(node('draft')) })     // 요청 전의 편집 - 이력에 한 칸 있다
    const from = view.working
    const ticket = canvasTicket(view.gen, view)
    const copy = savedAs(from, 'Research copy')
    const landed = view.land(ticket, from, copy)
    assert.equal(landed.doc, copy)
    assert.equal(landed.history, null)
  })
})

describe('edits made while the copy was being saved', () => {
  const setup = () => {
    const view = canvas(team('research', ['plan']))
    view.edit((doc) => { doc.graph.nodes.push(node('draft')) })     // 요청 전
    const from = view.working
    const ticket = canvasTicket(view.gen, view)
    const copy = savedAs(from, 'Research copy')                     // 서버는 요청을 보낼 때의 문서를 썼다
    return { view, from, ticket, copy }
  }

  test('they stay on the canvas, on top of the copy', () => {
    const { view, from, ticket, copy } = setup()
    view.edit((doc) => { doc.graph.nodes.push(node('review')); doc.graph.nodes[0].role_prompt = 'plan carefully' })
    const landed = view.land(ticket, from, copy)
    assert.deepEqual(landed.doc.graph.nodes.map((n) => n.id), ['plan', 'draft', 'review'])
    assert.equal(landed.doc.graph.nodes[0].role_prompt, 'plan carefully')
    // 신원은 사본의 것이다 - 다음 저장이 원본이 아니라 사본을 쓴다
    assert.equal(landed.doc.meta.id, 'research-copy')
    assert.equal(landed.doc.base_version, 'v-copy')
    assert.equal(landed.doc.meta.name, 'Research copy')
    assert.equal(landed.doc.meta.status, 'draft')
    assert.equal(landed.doc.meta.updated_at, '2026-12-01T00:00:00Z')
    // 저장된 사본과 다르다 - 캔버스는 저장되지 않은 변경이 있다고 보인다
    assert.notDeepEqual(landed.doc.graph, copy.graph)
  })

  test('undo still reaches every earlier step, and no step goes back to the original team', () => {
    const { view, from, ticket, copy } = setup()
    view.edit((doc) => { doc.graph.nodes.push(node('review')) })
    view.edit((doc) => { doc.graph.nodes.push(node('publish')) })
    const landed = view.land(ticket, from, copy)
    const past = landed.history.past.map((snap) => JSON.parse(snap))
    assert.deepEqual(past.map((doc) => doc.graph.nodes.map((n) => n.id)),
      [['plan'], ['plan', 'draft'], ['plan', 'draft', 'review']])
    for (const doc of past) {
      assert.equal(doc.meta.id, 'research-copy')
      assert.equal(doc.base_version, 'v-copy')
      assert.equal(doc.meta.name, 'Research copy')
    }
    assert.deepEqual(landed.history.future, [])
    assert.equal(JSON.stringify(landed).includes('"id":"research"'), false)
    assert.equal(JSON.stringify(landed).includes('v-original'), false)
  })

  test('an edit that was undone before the response keeps its redo step', () => {
    const { view, from, ticket, copy } = setup()
    view.edit((doc) => { doc.graph.nodes.push(node('review')) })
    view.undo()                                                     // 캔버스는 보낸 문서와 같아졌지만 다시 실행할 것이 남았다
    assert.deepEqual(view.working, from)
    const landed = view.land(ticket, from, copy)
    assert.equal(landed.doc, copy)                                  // 내용이 같으면 서버의 사본 그대로다 - 저장되지 않은 변경으로 보이지 않는다
    const redo = landed.history.future.map((snap) => JSON.parse(snap))
    assert.deepEqual(redo.map((doc) => doc.graph.nodes.map((n) => n.id)), [['plan', 'draft', 'review']])
    assert.equal(redo[0].meta.id, 'research-copy')
    assert.equal(landed.history.past.length, 1)
  })

  test('history that changed without changing its length still counts as touched', () => {
    const view = canvas(team('research', ['plan']))
    view.edit((doc) => { doc.graph.nodes.push(node('draft')) })
    view.edit((doc) => { doc.graph.nodes.push(node('old-branch')) })
    view.undo()                                                     // 요청 전: 되돌린 것 하나, 다시 실행할 것 하나
    const from = view.working
    const ticket = canvasTicket(view.gen, view)
    const copy = savedAs(from, 'Research copy')
    view.edit((doc) => { doc.graph.nodes.push(node('new-branch')) })
    view.undo()                                                     // 요청 중: 길이는 그대로인데 다시 실행할 것이 다른 편집이다
    assert.deepEqual([view.past.length, view.future.length], [ticket.past.length, ticket.future.length])
    assert.deepEqual(view.working, from)
    const landed = view.land(ticket, from, copy)
    assert.notEqual(landed.history, null)
    assert.deepEqual(JSON.parse(landed.history.future[0]).graph.nodes.map((n) => n.id), ['plan', 'draft', 'new-branch'])
  })

  test('a name typed into Team settings while saving beats the name box', () => {
    const { view, from, ticket, copy } = setup()
    view.edit((doc) => { doc.meta.name = 'Renamed while saving'; doc.meta.description = 'new' })
    const landed = view.land(ticket, from, copy)
    assert.equal(landed.doc.meta.name, 'Renamed while saving')
    assert.equal(landed.doc.meta.description, 'new')
    assert.equal(landed.doc.meta.id, 'research-copy')
    assert.equal(landed.doc.meta.status, 'draft')
    // 그 이름을 고치기 전의 판은 이름 상자의 이름이다 - 되돌리면 사본의 이름으로 간다
    assert.equal(JSON.parse(landed.history.past.at(-1)).meta.name, 'Research copy')
  })

  test('Duplicate keeps the parent link and the new version on the canvas and in every step', () => {
    const view = canvas(team('research', ['plan'], { version: 3 }))
    const from = view.working
    const ticket = canvasTicket(view.gen, view)
    const copy = duplicated(from, 'Research (copy)')
    view.edit((doc) => { doc.graph.nodes.push(node('review')) })
    const landed = view.land(ticket, from, copy)
    for (const doc of [landed.doc, ...landed.history.past.map((snap) => JSON.parse(snap))]) {
      assert.equal(doc.meta.id, 'research-x7k2')
      assert.equal(doc.meta.parent_id, 'research')
      assert.equal(doc.meta.version, 4)
    }
    assert.deepEqual(landed.doc.graph.nodes.map((n) => n.id), ['plan', 'review'])
  })
})

describe('moving one document onto the copy', () => {
  const from = team('research', ['plan'], { tags: ['a'], owner: 'me' })
  const copy = { ...savedAs(from, 'Research copy') }

  test('the id is never taken from the canvas side, even from a step that had another id', () => {
    const placeholder = team('untitled-1', ['plan'], { tags: ['a'], owner: 'me' })
    assert.equal(ontoCopy(placeholder, from, copy).meta.id, 'research-copy')
  })

  test('a meta field the person removed stays removed, and one the server added stays added', () => {
    const mine = clone(from)
    delete mine.meta.owner
    mine.meta.tags = ['a', 'b']
    const moved = ontoCopy(mine, from, copy)
    assert.equal('owner' in moved.meta, false)
    assert.deepEqual(moved.meta.tags, ['a', 'b'])
    assert.equal(moved.meta.updated_at, '2026-12-01T00:00:00Z')
  })

  test('the ticket is a copy of the history lists, not the lists themselves', () => {
    const view = canvas(team('research', ['plan']))
    view.edit((doc) => { doc.graph.nodes.push(node('draft')) })
    const ticket = canvasTicket(view.gen, view)
    view.edit((doc) => { doc.graph.nodes.push(node('review')) })
    assert.equal(ticket.past.length, 1)
    assert.equal(view.past.length, 2)
    assert.equal(ticket.gen, 1)
  })
})
