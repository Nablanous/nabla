// 단계마다의 대화(lib/stepSessions.js, D790) - 무엇이 어느 차례로 서는가를 잰다: 단계의 차례, 고르지 않았을 때 보일 단계, 맡은 일과 답. 한 일의 줄은 work-rows.test.mjs 가 잰다.
import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import { answerSoFar, crewRows, followedStep, sessionRows, sessionWork, stepThread, subagentAt, subagentThread, swarmRows, timeSpent } from '../../src/lib/stepSessions.js'

const agent = (id, title, extra = {}) => ({ id, agent_ref: id === 'write' ? 'writer' : 'finder', role: { title }, ...extra })
const TEAM = { graph: {
  nodes: [agent('check', 'Review'), agent('find', 'Research'), agent('write', 'Draft', { model: { id: 'claude-code', submodel: 'claude-opus-4-6' } })],
  edges: [{ from: 'find', to: 'write' }, { from: 'write', to: 'check' }, { from: 'check', to: 'write', max_iterations: 2, condition: { field: 'verdict' } }] } }
const ROSTER = [{ id: 'finder', name: 'Market Researcher' }, { id: 'writer', name: 'Report Editor' }]
const T0 = Date.parse('2026-12-23T01:00:00Z')
const at = (s) => new Date(T0 + s * 1000).toISOString()
const start = (node, s, iteration = 1, extra = {}) => ({ event: 'node_start', node, iteration, ts: at(s), agent_id: null, transport: 'headless', ...extra })
const end = (node, s, output_preview, iteration = 1, extra = {}) => ({ event: 'node_end', node, iteration, ts: at(s), status: 'ok', output_preview, ...extra })
const piece = (node, s, kind, extra, iteration = 1) => ({ event: 'node_output', node, iteration, ts: at(s), kind, ...extra })
const RUN = { event: 'run_start', ts: at(0), structure: TEAM }

const thread = (id, events, more = {}) => {
  const rows = sessionRows(TEAM, events, more.runDetail || null, ROSTER)
  return stepThread(rows.find((r) => r.id === id), { rows, structure: TEAM, events, query: 'Write the September report', ...more })
}
const shape = (turns) => turns.map((t) => (t.kind === 'talk' ? `talk ${t.ev.message}` : `round ${t.iteration} ${t.state}`))

describe('the list of steps', () => {
  test('steps stand in working order, whatever order the team file has', () => {
    assert.deepEqual(sessionRows(TEAM, [RUN], null, ROSTER).map((r) => [r.id, r.agent, r.title, r.kind]), [
      ['find', 'Market Researcher', 'Research', 'agent'], ['write', 'Report Editor', 'Draft', 'agent'], ['check', 'Market Researcher', 'Review', 'agent']])
  })

  test('copies stand in number order where their step was, and a block gives way to its inner steps', () => {
    const team = { graph: { nodes: [agent('plan', 'Plan'), agent('worker', 'Work', { is_template: true }), { id: 'review', kind: 'org', role: { title: 'Review' } }, agent('sum', 'Sum up')],
      edges: [{ from: 'plan', to: 'worker', spawn: { from_field: 'tasks' } }, { from: 'worker', to: 'review' }, { from: 'review', to: 'sum' }] } }
    const events = [{ ...RUN, structure: team }, start('sum', 9), start('worker#10', 3), start('worker#2', 3), start('review.critic', 5), start('review.judge', 6)]
    assert.deepEqual(sessionRows(team, events).map((r) => r.id), ['plan', 'worker#2', 'worker#10', 'review.critic', 'review.judge', 'sum'])
    assert.deepEqual(sessionRows(team, events.slice(0, 1)).map((r) => [r.id, r.kind]), [['plan', 'agent'], ['worker', 'agent'], ['review', 'block'], ['sum', 'agent']])
    // 기록에는 펼친 단계만 남고 그 틀은 없을 수 있다
    assert.deepEqual(sessionRows({ graph: { nodes: [agent('worker#1', 'Work'), agent('worker#2', 'Work')], edges: [] } }).map((r) => r.id), ['worker#1', 'worker#2'])
  })
})

describe('the step on screen', () => {
  const rows = (...states) => states.map(([id, state, until]) => ({ id, info: { state, until } }))
  test('a step that waits for the person comes first, then a running one, then the one that ended last', () => {
    assert.equal(followedStep(rows(['a', 'done'], ['b', 'running'], ['c', 'waiting'])), 'c')
    assert.equal(followedStep(rows(['a', 'done'], ['b', 'running'], ['c', 'idle'])), 'b')
    assert.equal(followedStep(rows(['a', 'done', at(9)], ['b', 'failed', at(12)], ['c', 'done', at(5)], ['d', 'skipped', at(20)])), 'b')
    assert.equal(followedStep(rows(['a', 'idle'], ['b', 'idle'])), 'a')
    assert.equal(followedStep([]), null)
  })
  test('it does not jump between steps that run side by side', () => {
    assert.equal(followedStep(rows(['a', 'running'], ['b', 'running']), 'b'), 'b')
    assert.equal(followedStep(rows(['a', 'running'], ['b', 'done']), 'b'), 'a')
  })
})

describe('how long a step worked', () => {
  test('finished rounds add up, and a round still going says when it started', () => {
    const spent = timeSpent([start('write', 5), end('write', 25, 'a'), start('check', 26), start('write', 40, 2)])
    assert.deepEqual([spent.get('write'), spent.get('check'), spent.get('find')], [{ seconds: 20, since: T0 + 40_000 }, { seconds: 0, since: T0 + 26_000 }, undefined])
  })
  test('the time the record measured comes before the clock of the events', () => {
    const runDetail = { node_executions: [{ node: 'write', iteration: 1, seconds: 18.5 }, { node: 'write', iteration: 2, seconds: 4 }, { node: 'check', iteration: 1, seconds: null }] }
    const spent = timeSpent([start('write', 5), end('write', 25, 'a')], runDetail)
    assert.deepEqual([...spent], [['write', { seconds: 22.5, since: null }]])
  })
})

describe('the conversation of a step', () => {
  const events = [RUN, start('find', 1), piece('find', 2, 'think', { text: 'Two sources are enough.' }),
    piece('find', 3, 'tool', { tool: 'Read', target: 'data/september.csv', call_id: 'c1' }), piece('find', 4, 'result', { call_id: 'c1', ok: true, text: '12 rows' }),
    piece('find', 5, 'say', { text: 'B2B grew 13.6%.' }), end('find', 6, 'B2B grew 13.6%.'),
    start('write', 7), end('write', 9, '{"draft": "First draft"}'),
    start('check', 10), end('check', 12, '{"verdict": "retry", "note": "Add the source"}'),
    start('write', 13, 2), piece('write', 14, 'say', { text: 'Adding the so' }, 2)]

  test('the first step was given what the person asked', () => {
    const { turns, waitsFor } = thread('find', events)
    assert.deepEqual(shape(turns), ['round 1 done'])
    const [round] = turns
    assert.deepEqual(round.given, [{ from: null, answer: { text: 'Write the September report', data: null, clipped: false } }])
    assert.deepEqual(round.work.map((e) => e.kind), ['think', 'tool'], 'the answer is not repeated in the work')
    assert.equal(round.answer.text, 'B2B grew 13.6%.')
    assert.equal(round.seconds, 5)
    assert.deepEqual(waitsFor, [])
  })

  test('a later step was given the answer of the step before, and in the next round what came back', () => {
    const { turns } = thread('write', events)
    assert.deepEqual(shape(turns), ['round 1 done', 'round 2 running'])
    assert.deepEqual(turns[0].given.map((g) => [g.from.title, g.answer.text]), [['Research', 'B2B grew 13.6%.']])
    assert.deepEqual(turns[0].answer.data, { draft: 'First draft' })
    assert.deepEqual(turns[1].given.map((g) => [g.from.title, g.answer.data?.note]), [['Review', 'Add the source']], 'only what is new since the round before')
    assert.equal(turns[1].answer, null)
    assert.equal(answerSoFar(turns[1].work).text, 'Adding the so')
    assert.equal(turns[0].model, 'Claude Opus 4.6')
  })

  test('a step names its model the way its vendor calls it today', () => {
    const models = [{ id: 'claude-code', submodel_labels: { 'claude-opus-4-6': 'Opus, renamed' } }]
    assert.equal(thread('write', events, { models }).turns[0].model, 'Opus, renamed')
    assert.equal(thread('write', events, { models, agent: { id: 'writer', engine: { model_id: 'claude-code' } } }).turns[0].model, 'Opus, renamed')
  })

  test('a step that has not started says what it waits for', () => {
    assert.deepEqual(thread('check', events.slice(0, 8)), { turns: [], waitsFor: ['Draft'] })
  })

  test('the run record wins over the cut preview: whole answer, seconds and what was sent', () => {
    const runDetail = { status: 'completed', node_states: {}, node_executions: [{ node: 'find', iteration: 1, status: 'ok', seconds: 4.2, prompt_composed: '## Task\nWrite', output_raw: 'The whole answer', confidence: 'low' }] }
    const cut = events.map((e) => (e.event === 'node_end' && e.node === 'find' ? { ...e, output_preview: 'The wh', output_truncated: true } : e))
    const [round] = thread('find', cut, { runDetail }).turns
    assert.deepEqual([round.answer.text, round.answer.clipped, round.seconds, round.sent, round.approximate], ['The whole answer', false, 4.2, '## Task\nWrite', true])
    const [live] = thread('find', cut.slice(0, 7).filter((e) => e.kind !== 'say')).turns
    assert.deepEqual([live.answer.text, live.answer.clipped], ['The wh', true])
  })

  test('the record of a very large run says when it holds only the beginning of the answer', () => {
    const answer = (cut) => thread('find', events, { runDetail: { status: 'completed', node_executions: [{ node: 'find', iteration: 1, status: 'ok', output_raw: 'The begin', texts: { folder: 'f', cut } }] } }).turns[0].answer
    assert.deepEqual([['prompt', 'output'], ['prompt'], undefined].map((cut) => answer(cut).clipped), [true, false, false])
  })

  test('a run that kept only its record still reads as a conversation', () => {
    const runDetail = { status: 'completed', node_executions: [{ node: 'find', iteration: 1, status: 'ok', seconds: 3, output_raw: 'Found it' }, { node: 'write', iteration: 1, status: 'failed', error: 'timeout', seconds: 9, output_raw: '' }] }
    const [round] = thread('write', [], { runDetail }).turns
    assert.deepEqual([round.state, round.reason, round.answer, round.given[0].answer.text], ['failed', 'timeout', null, 'Found it'])
  })

  test('a copy is given its own share of the list', () => {
    const team = { graph: { nodes: [agent('plan', 'Plan'), agent('worker', 'Work', { is_template: true })], edges: [{ from: 'plan', to: 'worker', spawn: { from_field: 'tasks' } }] } }
    const spawned = [{ ...RUN, structure: team }, start('plan', 1), end('plan', 2, '{"tasks": ["Read the notes", {"title": "Check prices"}]}'), start('worker#0', 3), start('worker#1', 3)]
    const rows = sessionRows(team, spawned)
    const given = (id) => stepThread(rows.find((r) => r.id === id), { rows, structure: team, events: spawned }).turns[0].given[0].answer
    assert.equal(given('worker#0').text, 'Read the notes')
    assert.deepEqual(given('worker#1').data, { title: 'Check prices' })
  })

  test('the person who approves answers in words, not in JSON', () => {
    const team = { graph: { nodes: [agent('find', 'Research'), { id: 'ok', kind: 'human', role: { title: 'Approve' } }], edges: [{ from: 'find', to: 'ok' }] } }
    const gate = [{ ...RUN, structure: team }, start('find', 1), end('find', 2, 'Ready'), start('ok', 3), end('ok', 9, 'rejected: Numbers are wrong')]
    const rows = sessionRows(team, gate)
    const [round] = stepThread(rows.find((r) => r.id === 'ok'), { rows, structure: team, events: gate }).turns
    assert.deepEqual([round.verdict, round.answer, round.given[0].answer.text], [{ approved: false, note: 'Numbers are wrong' }, null, 'Ready'])
  })

  test('a person who is asked sees what there is to approve', () => {
    const team = { graph: { nodes: [{ id: 'ok', kind: 'human', role: { title: 'Approve' } }], edges: [] } }
    const asks = [{ ...RUN, structure: team }, { event: 'node_state', node: 'ok', state: 'waiting', reason: 'awaiting_input', iteration: 1, ts: at(1) },
      { event: 'approval_required', node: 'ok', iteration: 1, prompt: 'Send it?', context_preview: 'Dear team, …', context_chars: 5000, ts: at(1) }]
    const rows = sessionRows(team, asks)
    const [round] = stepThread(rows[0], { rows, structure: team, events: asks }).turns
    assert.deepEqual([round.state, round.given], ['waiting', [{ from: null, answer: { text: 'Dear team, …', data: null, clipped: true } }]])
  })

  test('messages stand where they were said', () => {
    const chat = { event: 'node_chat', node: 'write', message: 'Shorter, please', answer: 'Done', ok: true, ts: at(9.5) }
    assert.deepEqual(shape(thread('write', [...events.slice(0, 9), chat, ...events.slice(9)]).turns), ['round 1 done', 'talk Shorter, please', 'round 2 running'])
  })
})

test('a structured answer is not shown as raw JSON while it is written', () => {
  assert.deepEqual(answerSoFar([{ kind: 'text', text: '{"draft": "Fir' }]), { work: [], text: '', writing: true })
  assert.deepEqual(answerSoFar([{ kind: 'text', text: '[1] says so' }]).text, '[1] says so')
})

test('the record of a step is read by its round, and the list reads the last one', () => {
  const read = (node, iteration, target) => piece(node, 1, 'tool', { tool: 'Read', target }, iteration)
  const work = sessionWork([read('find', 1, 'a'), read('write', 1, 'b'), read('find', 2, 'c')])
  assert.deepEqual([work.entriesOf('find', 1), work.entriesOf('find', 2), work.latest('find'), work.latest('write'), work.latest('none')].map((list) => list.map((e) => e.target)),
    [['a'], ['c'], ['c'], ['b'], []])
})

describe('the subagents of a step', () => {
  const task = (s, id, more = {}) => piece('find', s, 'tool', { tool: 'Task', call_id: id, agent: 'Explore', desc: `Look at ${id}`, task: `Look at ${id} and name the file.`, ...more })
  const events = [RUN, start('find', 1), task(2, 'a'), piece('find', 3, 'tool', { tool: 'Read', target: 'a.md', call_id: 'a1', parent_id: 'a' }), task(4, 'deep', { parent_id: 'a' }),
    piece('find', 5, 'say', { text: 'It is a.md.', parent_id: 'a' }), piece('find', 6, 'result', { call_id: 'a', ok: true, text: 'It is a.md.', lines: 1 }), task(7, 'b')]
  const agents = (live) => sessionWork(events).subagentsOf('find', live)

  test('they stand under the step that started them, and say whether they still work', () => {
    assert.deepEqual(agents(true).map((a) => [a.key, a.verb, a.target, a.live]), [['1:a', 'Explore', 'Look at a', false], ['1:b', 'Explore', 'Look at b', true]])
    assert.deepEqual(agents(false).map((a) => a.live), [false, false], 'nothing works in a run that is over')
    assert.deepEqual(sessionWork(events).subagentsOf('write', true), [])
  })

  test('a path opens one of them, however deep', () => {
    assert.equal(subagentAt(agents(true), ['1:a', 'deep']).target, 'Look at deep')
    assert.deepEqual([subagentAt(agents(true), ['1:a', 'gone']), subagentAt(agents(true), ['1:x', 'deep']), subagentAt(agents(true), [])], [null, null, null])
  })

  test('its conversation reads like a step: what it was asked, what it did, what it said', () => {
    const talk = subagentThread(agents(true)[0])
    assert.deepEqual([talk.given[0].answer.text, talk.work.map((e) => e.tool), talk.answer.text, talk.seconds], ['Look at a and name the file.', ['Read', 'Task'], 'It is a.md.', 4])
    const open = subagentThread(agents(true)[1])
    assert.deepEqual([open.live, open.answer, open.work], [true, null, []])
  })
})

describe('the sessions of a swarm', () => {
  const T = T0 / 1000
  const tried = (n, worker, state, more = {}) => ({ n, kind: 'work', worker, instance: `${worker}#routes`, started_at: T + n * 10, ended_at: state === 'running' ? null : T + n * 10 + 5, state, reason: null, ...more })
  const DOC = { node: 'lead', iteration: 1, phase: 'working', desk: { agent: 'writer', agent_name: 'Report Editor' }, plan: { approach: 'One piece per file.', merge: 'Worst first.' },
    seats: [{ id: 'codex', agent: 'codex', agent_name: 'Codex', title: 'codex' }, { id: 'reviewer', agent: 'finder', agent_name: 'Market Researcher', title: 'Reviewer' }],
    calls: [{ kind: 'plan', instance: 'lead#plan', round: 1, state: 'ok', started_at: T + 1, ended_at: T + 4, agent: 'writer' }],
    items: [{ id: 'routes', order: 1, title: 'Check the routes', task: 'Check every route.', attempts: [tried(1, 'reviewer', 'failed', { reason: 'did not pass the check' }),
      tried(2, 'codex', 'ok', { kind: 'check', instance: 'codex#routes#check', reason: 'no line numbers' }), tried(3, 'reviewer', 'running')] },
    { id: 'later', order: 2, title: 'Rank them', task: 'Rank.', attempts: [] }] }
  const rows = (doc = DOC, events = []) => swarmRows(doc, events)

  test('each agent is one row, in the order it started; a piece sent back stays the same session', () => {
    assert.deepEqual(rows().map((r) => [r.id, r.title, r.agent, r.info.state]), [
      ['lead#plan', 'Plan the work', 'Report Editor', 'done'], ['reviewer#routes', 'Check the routes', 'Reviewer', 'running'], ['codex#routes#check', 'Check: Check the routes', 'Codex', 'done']])
    assert.deepEqual(rows()[1].asks, ['Check every route.', 'No line numbers'])
    assert.equal(rows({ ...DOC, phase: 'stopped' })[1].info.state, 'stopped', 'a swarm that is over leaves nothing working')
    assert.deepEqual(rows(null), [])
  })

  test('the look at the goal and the plan for what is missing say so, and name the agent that did them', () => {
    const call = (kind, n, agent) => ({ kind, instance: `lead#${kind}`, round: 1, state: 'ok', started_at: T + n, ended_at: T + n + 1, agent })
    const own = rows({ ...DOC, items: [], goal: [{ text: 'Every route is named' }, { text: 'Sorted by risk' }],
      calls: [...DOC.calls, call('merge', 40, 'writer'), call('judge', 50, 'finder'), call('mend', 60, 'writer'), call('digest-1-1', 70, 'writer')] })
    assert.deepEqual(own.map((r) => [r.title, r.agent, r.asks?.[0] ?? null]), [['Plan the work', 'Report Editor', null], ['Merge the results', 'Report Editor', 'Worst first.'],
      ['Check the goal', 'Market Researcher', 'Check that the answer meets every point\n- Every route is named\n- Sorted by risk'],
      ['Plan what is missing', 'Report Editor', 'Split what is still missing into pieces'], ['Merge a part', 'Report Editor', 'Worst first.']])
  })

  test('a piece that was split stays one session: first the split, then putting its parts together', () => {
    const big = { id: 'big', order: 1, title: 'Read the book', task: 'Read all of it.', attempts: [{ ...tried(1, 'codex', 'ok'), kind: 'split', instance: 'codex#big' },
      { ...tried(2, 'codex', 'ok'), kind: 'digest', instance: 'codex#big#digest' }, { ...tried(3, 'codex', 'ok'), instance: 'codex#big' }] }
    assert.deepEqual(rows({ ...DOC, calls: [], items: [big] }).map((r) => [r.title, r.asks]), [
      ['Read the book', ['Read all of it.', 'Combine the results of the parts']], ['Summary: Read the book', ['Shorten the long results of its parts']]])
  })

  test('only the events know that an agent waits for a person', () => {
    const waits = [start('reviewer#routes', 30), { event: 'node_state', node: 'reviewer#routes', state: 'waiting', iteration: 2, ts: at(31) }]
    assert.equal(rows(DOC, waits)[1].info.state, 'waiting')
  })

  test('only the sessions whose piece or events changed are folded again, and they never go stale', () => {
    const two = { ...DOC, items: [DOC.items[0], { id: 'other', order: 3, title: 'Read the README', task: 'Read it.', attempts: [{ ...tried(5, 'codex', 'running'), instance: 'codex#other' }] }] }
    const info = (list, id) => list.find((r) => r.id === id).info
    const first = [start('reviewer#routes', 30), start('codex#other', 50)]
    const before = rows(two, first)
    // 다른 세션에 사건이 하나 왔다 - 그 세션만 새로 접힌다
    const more = [...first, { event: 'node_state', node: 'codex#other', state: 'waiting', iteration: 1, ts: at(51) }]
    const after = rows({ ...two }, more)
    assert.equal(info(after, 'reviewer#routes'), info(before, 'reviewer#routes'))
    assert.deepEqual([info(before, 'codex#other').state, info(after, 'codex#other').state], ['running', 'waiting'])
    assert.equal(after[0].doc.items, two.items)
    // 조각이 바뀌면 새 사건이 없어도 새 모습이고, 스웜이 멈추면 도는 것이 없다
    const done = { ...two, items: [two.items[0], { ...two.items[1], attempts: [{ ...two.items[1].attempts[0], state: 'ok', ended_at: T + 60 }] }] }
    assert.equal(info(rows(done, more), 'codex#other').state, 'done')
    assert.equal(info(rows({ ...two, phase: 'stopped' }, more), 'codex#other').state, 'stopped')
    assert.equal(info(rows(two, more), 'codex#other').state, 'waiting')
    // 같은 수의 다른 사건들(다시 받은 목록)이면 그것을 읽는다
    const others = [start('reviewer#routes', 30), start('codex#other', 50), { event: 'node_state', node: 'codex#other', state: 'running', iteration: 1, ts: at(52) }]
    assert.equal(info(rows(two, others), 'codex#other').state, 'running')
  })

  test('its conversation starts with the piece it was given, and a round later with what was wrong', () => {
    const events = [start('reviewer#routes', 10), end('reviewer#routes', 15, 'All routes are fine', 1), start('reviewer#routes', 30, 2)]
    const own = rows(DOC, events)
    const { turns } = stepThread(own[1], { rows: own, events, query: 'Audit the service' })
    assert.deepEqual(turns.map((t) => [t.given[0].answer.text, t.answer?.text ?? null]), [['Check every route.', 'All routes are fine'], ['No line numbers', null]])
    const plan = stepThread(own[0], { rows: own, events: [start('lead#plan', 1)], query: 'Audit the service' })
    assert.equal(plan.turns[0].given[0].answer.text, 'Audit the service')
  })

  test('its time is the one the map shows, not the one its events tell', () => {
    const events = [start('reviewer#routes', 13), end('reviewer#routes', 14, 'All routes are fine', 1), start('reviewer#routes', 38, 2)]
    const own = rows(DOC, events)
    const spent = timeSpent(events, null, own)
    assert.deepEqual([spent.get('lead#plan'), spent.get('reviewer#routes')], [{ seconds: 3, since: null }, { seconds: 5, since: T0 + 30_000 }])
    const { turns } = stepThread(own[1], { rows: own, events })
    assert.deepEqual(turns.map((t) => [t.seconds, t.startedAt]), [[5, T0 + 10_000], [null, T0 + 30_000]])
  })

  test('the calls of the lead are its sessions, not steps of the run', () => {
    const structure = { graph: { nodes: [{ id: 'lead', agent_ref: 'writer', swarm: { workers: ['codex', 'reviewer'] } }, { id: 'codex', is_template: true }, { id: 'reviewer', is_template: true }], edges: [] } }
    const events = [start('lead', 0), start('lead#plan', 1), end('lead#plan', 4, '{}', 1), start('reviewer#routes', 10)]
    assert.deepEqual(sessionRows(structure, events).map((r) => r.id), ['lead'])
  })

  test('the lead’s own work is the agents it sent out', () => {
    assert.deepEqual(crewRows(rows()).map((r) => [r.kind, r.verb, r.target ?? r.text, r.live ?? null, r.open ?? null]), [
      ['agent', 'Report Editor', 'Plan the work', false, 'lead#plan'], ['text', undefined, 'One piece per file.', null, null],
      ['agent', 'Reviewer', 'Check the routes', true, 'reviewer#routes'], ['agent', 'Codex', 'Check: Check the routes', false, 'codex#routes#check']])
  })
})
