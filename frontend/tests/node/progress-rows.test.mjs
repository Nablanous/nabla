// Build 진행판의 줄(lib/progressRows.js)과 배치 색인(lib/liveState.js indexRunEvents) - 옛 판은 이벤트 배치가 올 때마다 노드마다 이벤트 전체를 훑었다
// (노드 수 × 이벤트 수). 색인은 배치를 한 번 훑고 노드는 자기 몫만 본다. 여기서 재는 것은 둘이다: 결과가 옛 판과 한 칸도 다르지 않다는 것, 그리고 일의 양이
// 노드 수에 따라 늘지 않는다는 것(시간이 아니라 이벤트를 읽은 횟수로 잰다 - 부하에 흔들리지 않는다).
import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import { foldNodeLive, indexRunEvents, recordedNodeOutputs, runStructure } from '../../src/lib/liveState.js'
import { progressRows } from '../../src/lib/progressRows.js'
import { stepTitle } from '../../src/lib/teamRunCard.js'

// 옛 판 그대로(components/BuildProgress.jsx 에 있던 것) - 색인 없이 노드마다 이벤트 전체를 훑는다. 새 판의 결과를 이것과 견준다
function scanRows(structure, events = [], runDetail = null, roster = []) {
  const graph = runStructure(structure, events, runDetail)?.graph
  const nodes = new Map((graph?.nodes || []).map((n) => [n.id, n]))
  const baseNodes = new Map()
  const observed = new Set([...Object.keys(runDetail?.node_states || {}),
    ...(runDetail?.node_executions || []).map((e) => e.node), ...events.map((e) => e.node)].filter(Boolean))
  for (const id of observed) {
    if (!nodes.has(id)) {
      const base = nodes.get(id.split('#')[0]) || null
      baseNodes.set(id, base)
      nodes.set(id, { ...(base || {}), id, role: { title: stepTitle({ ...(base || {}), id }, base) } })
    }
  }
  const agents = new Map(roster.map((a) => [a.id, a]))
  return [...nodes.values()].filter((n) => !n.is_template || ![...observed].some((id) => id.startsWith(`${n.id}#`)))
    .map((node) => {
      const info = foldNodeLive(events, runDetail, node.id)
      const executions = (runDetail?.node_executions || []).filter((e) => e.node === node.id)
      const lastExecution = executions[executions.length - 1]
      let result = lastExecution?.output_parsed
      if (!result) {
        const ends = events.filter((e) => e.event === 'node_end' && e.node === node.id)
        const end = ends[ends.length - 1]
        if (end && !end.output_truncated) { try { result = JSON.parse(end.output_preview) } catch {} }
      }
      info.handoffNeeded = info.state === 'done' && result?.status === 'blocked'
      const agent = agents.get(info.agent_id || node.agent_ref)
      return { node, info, title: stepTitle(node, baseNodes.get(node.id) || null),
        agent: node.kind === 'human' ? 'You' : node.kind === 'function' ? 'Function'
          : agent?.name || node.agent_ref || node.model?.submodel || node.model?.id || 'Agent' }
    })
}

// ── 결정론적으로 지은 run ────────────────────────────────────────────
const STATES = ['queued', 'running', 'waiting', 'done', 'failed', 'usage_limited', 'stopped', 'skipped', 'idle']
const REASONS = ['usage_limited', 'awaiting_permission', 'awaiting_input', 'timeout', 'interrupted']
const AGENTS = ['claude', 'codex', 'agent_x']
const ROSTER = [{ id: 'claude', name: 'Claude' }, { id: 'codex', name: 'Codex' }, { id: 'agent_x', name: 'Agent X' }]
const LIMIT = { resets_at: '2026-12-01T00:00:00Z', provider: 'claude', reason: 'weekly' }

function prng(seed) {
  let s = seed >>> 0
  return () => {
    s = (s + 0x6D2B79F5) | 0
    let t = Math.imul(s ^ (s >>> 15), 1 | s)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/** 팀과 그 이벤트 스트림 - 일반 노드, 스폰 템플릿(`worker` · 인스턴스 `worker#N`), 인스턴스가 없는 템플릿(`scout`), 조직 블록(`blk` · 안쪽 `blk.inner_N`)이 섞인다 */
function makeRun({ seed, plain = 6, workers = 3, inner = 2, count = 300, start = true }) {
  const rnd = prng(seed)
  const pick = (list) => list[Math.floor(rnd() * list.length)]
  const chance = (p) => rnd() < p
  const nodes = []
  for (let i = 0; i < plain; i += 1) {
    nodes.push({ id: `step_${i}`, agent_ref: pick([...AGENTS, 'unlisted_agent']),
      ...(i % 5 === 3 ? { kind: 'human' } : i % 5 === 4 ? { kind: 'function' } : {}),
      ...(i % 2 ? { role: { title: `Step ${i}` } } : {}) })
  }
  nodes.push({ id: 'worker', agent_ref: 'claude', is_template: true, role: { title: 'Research' } })
  nodes.push({ id: 'scout', agent_ref: 'codex', is_template: true })
  nodes.push({ id: 'blk', kind: 'org', role: { title: 'Review block' } })
  const structure = { meta: { id: 'sq' }, graph: { nodes, edges: [] } }
  const names = [
    ...nodes.filter((n) => n.id !== 'scout').map((n) => n.id),
    ...Array.from({ length: workers }, (_, i) => `worker#${i}`),
    ...Array.from({ length: inner }, (_, i) => `blk.inner_${i}`),
    'blk.inner_0#1',
  ]
  const events = []
  let clock = Date.UTC(2026, 10, 1)
  const stamp = () => { clock += 1000 + Math.floor(rnd() * 4000); return new Date(clock).toISOString() }
  if (start) events.push({ event: 'run_start', run_id: 'r1', structure, ts: stamp() })
  const open = []
  for (let i = 0; i < count; i += 1) {
    const node = pick(names)
    const base = { node, ...(chance(0.9) ? { ts: stamp() } : {}), ...(chance(0.8) ? { iteration: 1 + Math.floor(rnd() * 3) } : {}),
      ...(node.includes('#') && chance(0.5) ? { template: node.split('#')[0] } : {}) }
    const roll = rnd()
    if (roll < 0.22) {
      events.push({ event: 'node_state', ...base, state: pick(STATES), ...(chance(0.3) ? { reason: pick(REASONS) } : {}),
        ...(chance(0.5) ? { agent_id: pick(AGENTS) } : {}), ...(chance(0.08) ? { usage_limit: LIMIT } : {}) })
    } else if (roll < 0.32) {
      events.push({ event: 'node_start', ...base, ...(chance(0.7) ? { agent_id: pick(AGENTS) } : {}), ...(chance(0.4) ? { transport: pick(['headless', 'pty']) } : {}) })
    } else if (roll < 0.44) {
      events.push({ event: 'node_end', ...base, status: pick(['ok', 'ok', 'ok', 'failed', 'timeout', 'parse_error', 'stopped', 'usage_limited']),
        ...(chance(0.25) ? { error: 'adapter failed' } : {}),
        ...(chance(0.7) ? { output_preview: pick([JSON.stringify({ status: 'blocked', need: 'input' }), JSON.stringify({ status: 'ok' }), 'a plain answer', '{"status": "blo']) } : {}),
        ...(chance(0.15) ? { output_truncated: true } : {}), ...(chance(0.2) ? { confidence: pick(['exact', 'high', 'low']) } : {}),
        ...(chance(0.08) ? { usage_limit: LIMIT } : {}) })
    } else if (roll < 0.47) {
      events.push({ event: 'node_skipped', ...base, reason: 'condition' })
    } else if (roll < 0.52) {
      events.push({ event: 'approval_required', ...base, prompt: 'Approve this step?', context_preview: 'context', context_chars: 1200, ask_id: `ask_${i}` })
    } else if (roll < 0.57) {
      const id = `perm_${i}`
      open.push({ id, node })
      events.push({ event: 'permission_required', ...base, approval: { id, node, tool: 'shell' } })
    } else if (roll < 0.60 && open.length) {
      const done = open.splice(Math.floor(rnd() * open.length), 1)[0]
      events.push({ event: 'permission_resolved', node: done.node, approval: { id: done.id } })
    } else if (roll < 0.90) {
      const kind = pick(['text', 'say', 'say', 'tool', 'write', 'think', 'result', 'tool_output', 'pty'])
      const ev = { event: chance(0.85) ? 'node_output' : 'node_progress', ...base, kind, text: `chunk ${i}\nsecond line ${i}` }
      if (kind === 'tool') ev.tool = 'read_file'
      if (kind === 'write') ev.target = `out/${i}.md`
      if (['text', 'say', 'think'].includes(kind) && chance(0.5)) {
        ev.block_id = `b${Math.floor(rnd() * 4)}`
        ev.text_mode = pick(['append', 'replace'])
        if (chance(0.2)) ev.block_done = true
      }
      if (kind === 'tool_output' || kind === 'result') {
        ev.call_id = `c${Math.floor(rnd() * 3)}`
        if (kind === 'tool_output') ev.text_mode = pick(['append', 'replace'])
        if (kind === 'result' && chance(0.3)) ev.ok = false
      }
      if (chance(0.1)) delete ev.kind
      events.push(ev)
    } else if (roll < 0.95) {
      events.push({ event: 'artifact', ...base, path: `artifacts/${node.replace(/[#.]/g, '_')}/${i % 7}.md`, kind: 'file' })
    } else if (roll < 0.97) {
      events.push({ event: 'budget', used: i })                                             // 노드 없는 이벤트
    } else if (roll < 0.985) {
      events.push({ event: 'spawn', template: 'worker', count: workers })                   // 템플릿으로만 귀속되는 이벤트
    } else {
      events.push({ event: 'node_output', node: 'step_0', template: 'worker', kind: 'say', text: `relayed ${i}` })   // 노드와 템플릿이 다른 블록이다
    }
  }
  // 사후 기록 - 진행 중 스냅샷(커서 `next`)과 끝난 run 의 기록
  const record = () => {
    const state = pick(STATES)
    const ended = ['done', 'failed', 'usage_limited', 'stopped', 'skipped'].includes(state)
    return { state, ...(chance(0.3) ? { reason: pick(REASONS) } : {}), started_at: stamp(), ...(ended ? { ended_at: stamp() } : {}),
      ...(chance(0.7) ? { iteration: 1 + Math.floor(rnd() * 3) } : {}), ...(chance(0.5) ? { agent_id: pick(AGENTS) } : {}),
      ...(chance(0.1) ? { usage_limit: LIMIT } : {}) }
  }
  const nodeStates = () => Object.fromEntries(names.filter(() => chance(0.5)).map((name) => [name, record()]))
  const executions = () => names.filter(() => chance(0.6)).flatMap((name) => Array.from({ length: 1 + Math.floor(rnd() * 3) }, (_, i) => ({
    node: name, status: pick(['ok', 'ok', 'failed', 'timeout', 'usage_limited', 'stopped']), iteration: i + 1,
    ...(chance(0.5) ? { output_parsed: pick([{ status: 'blocked' }, { status: 'ok' }, null]) } : {}),
    ...(chance(0.5) ? { output_raw: `full answer of ${name} #${i}` } : {}),
    ...(chance(0.3) ? { confidence: pick(['exact', 'low']) } : {}), ...(chance(0.3) ? { transport: pick(['headless', 'pty']) } : {}),
    ...(chance(0.1) ? { usage_limit: LIMIT } : {}),
  })))
  const artifacts = () => names.filter(() => chance(0.3)).map((name, i) => ({ node: name, path: `artifacts/${name.replace(/[#.]/g, '_')}/${i % 7}.md`, kind: 'file' }))
  const details = {
    stream: null,
    running: { status: 'running', next: Math.floor(events.length * 0.6), node_states: nodeStates() },
    runningNoCursor: { status: 'running', node_states: nodeStates() },
    finished: { status: 'completed', structure, node_states: nodeStates(), node_executions: executions(), artifacts: artifacts() },
    legacy: { status: 'failed', node_executions: executions(), artifacts: artifacts() },
  }
  return { structure, events, names, details, ids: [...new Set([...names, 'scout', 'worker', 'blk', 'blk.inner_0', 'never_seen'])] }
}

describe('the indexed fold returns what the full scan returns', () => {
  for (let seed = 1; seed <= 10; seed += 1) {
    test(`run ${seed}: every node, every kind of record`, () => {
      const run = makeRun({ seed, plain: 4 + (seed % 5), workers: 1 + (seed % 4), inner: seed % 3, start: seed % 4 !== 0 })
      for (const [label, detail] of Object.entries(run.details)) {
        const index = indexRunEvents(run.events, detail)
        for (const id of run.ids) {
          assert.deepStrictEqual(foldNodeLive(run.events, detail, id, index), foldNodeLive(run.events, detail, id), `${label} · fold ${id}`)
          assert.deepStrictEqual(recordedNodeOutputs(run.events, detail, id, index), recordedNodeOutputs(run.events, detail, id), `${label} · outputs ${id}`)
        }
        assert.deepStrictEqual(progressRows(run.structure, run.events, detail, ROSTER), scanRows(run.structure, run.events, detail, ROSTER), `${label} · rows`)
      }
    })
  }

  test('a run opened after it ended - no events, only the record', () => {
    const run = makeRun({ seed: 77 })
    for (const detail of [run.details.finished, run.details.legacy]) {
      const index = indexRunEvents([], detail)
      for (const id of run.ids) assert.deepStrictEqual(foldNodeLive([], detail, id, index), foldNodeLive([], detail, id), id)
      assert.deepStrictEqual(progressRows(run.structure, [], detail, ROSTER), scanRows(run.structure, [], detail, ROSTER))
    }
    assert.deepStrictEqual(progressRows(run.structure), scanRows(run.structure))
    assert.deepStrictEqual(progressRows(null), [])
  })
})

describe('what the board shows', () => {
  const structure = { meta: { id: 'sq' }, graph: { edges: [], nodes: [
    { id: 'plan', agent_ref: 'claude', role: { title: 'Plan' } },
    { id: 'worker', agent_ref: 'codex', is_template: true, role: { title: 'Research' } },
    { id: 'scout', agent_ref: 'codex', is_template: true, role: { title: 'Scout' } },
    { id: 'gate', kind: 'human', role: { title: 'Review' } },
    { id: 'merge', kind: 'function' },
  ] } }
  const events = [
    { event: 'node_state', node: 'plan', state: 'running', agent_id: 'agent_x' },
    { event: 'node_end', node: 'plan', status: 'ok', output_preview: JSON.stringify({ status: 'blocked' }) },
    { event: 'node_state', node: 'worker#0', state: 'running' },
    { event: 'node_state', node: 'worker#1', state: 'done' },
    { event: 'node_end', node: 'merge', status: 'ok', output_preview: JSON.stringify({ status: 'blocked' }), output_truncated: true },
  ]

  test('a template gives way to its instances, an unused template stays, and each row names who does it', () => {
    const rows = progressRows(structure, events, null, ROSTER)
    assert.deepEqual(rows.map((row) => [row.node.id, row.title, row.agent, row.info.state]), [
      ['plan', 'Plan', 'Agent X', 'done'],
      ['scout', 'Scout', 'Codex', 'idle'],
      ['gate', 'Review', 'You', 'idle'],
      ['merge', 'Merge', 'Function', 'done'],
      ['worker#0', 'Research 1', 'Codex', 'running'],
      ['worker#1', 'Research 2', 'Codex', 'done'],
    ])
  })

  test('a finished step that reported it is blocked asks for a handoff - unless its answer was cut short', () => {
    const rows = new Map(progressRows(structure, events, null, ROSTER).map((row) => [row.node.id, row.info.handoffNeeded]))
    assert.equal(rows.get('plan'), true)
    assert.equal(rows.get('merge'), false)
    assert.equal(rows.get('worker#1'), false)
  })

  test('a swarm is one step: its coordinator stands for every session', () => {
    const team = { graph: { edges: [{ from: 'plan', to: 'sweep' }], nodes: [
      { id: 'plan', agent_ref: 'claude' }, { id: 'sweep', agent_ref: 'claude', role: { title: 'Sweep' }, swarm: { workers: ['w1', 'w2'] } },
      { id: 'w1', agent_ref: 'codex', is_template: true }, { id: 'w2', agent_ref: 'codex', is_template: true }] } }
    const swarm = (done) => ({ event: 'swarm', node: 'sweep', phase: 'working', counts: { done, total: 5 } })
    const seen = [{ event: 'node_state', node: 'sweep', state: 'running' }, { event: 'node_state', node: 'sweep#plan-1', state: 'done' }, swarm(1),
      { event: 'node_state', node: 'w1#part-1', state: 'done' }, { event: 'node_state', node: 'w2#part-2', state: 'running' }, swarm(2)]
    const rows = progressRows(team, seen, null, ROSTER)
    assert.deepEqual(rows.map((row) => [row.node.id, row.info.state, row.swarm?.counts?.done]), [['plan', 'idle', undefined], ['sweep', 'running', 2]])
    assert.ok(!('swarm' in rows[0]))
    // 끝난 뒤에는 run.json 의 `swarms` 가 말한다
    assert.equal(progressRows(team, [], { swarms: [{ node: 'sweep', counts: { done: 5, total: 5 } }] }, ROSTER).at(-1).swarm.counts.done, 5)
  })

  test('the run snapshot wins over the team being edited', () => {
    const edited = { meta: { id: 'sq' }, graph: { nodes: [{ id: 'only-on-canvas' }], edges: [] } }
    const started = [{ event: 'run_start', structure }, ...events]
    assert.deepEqual(progressRows(edited, started, null, ROSTER).map((row) => row.node.id),
      progressRows(structure, events, null, ROSTER).map((row) => row.node.id))
  })
})

describe('the index keeps the fold honest', () => {
  test('positions are still positions in the whole stream - the live snapshot cursor depends on it', () => {
    // 스냅샷은 이벤트 셋(0 · 1 · 2)까지 접은 것이다. `b` 의 마지막 이벤트는 넷째(자리 3)라 스냅샷보다 새롭다 - `b` 의 몫 안에서의 차례(둘째)로 읽으면 낡은 것이 된다
    const events = [
      { event: 'node_state', node: 'a', state: 'running' },
      { event: 'node_state', node: 'b', state: 'running' },
      { event: 'node_state', node: 'a', state: 'done' },
      { event: 'node_state', node: 'b', state: 'done' },
    ]
    const detail = { status: 'running', next: 3, node_states: { a: { state: 'done' }, b: { state: 'waiting' } } }
    const index = indexRunEvents(events, detail)
    assert.equal(foldNodeLive(events, detail, 'b', index).state, 'done')
    assert.equal(foldNodeLive(events, detail, 'b').state, 'done')
    const older = { ...detail, next: 4 }
    assert.equal(foldNodeLive(events, older, 'b', indexRunEvents(events, older)).state, 'waiting')
  })

  test('an index built for another batch is not used', () => {
    const first = [{ event: 'node_state', node: 'a', state: 'running' }]
    const next = [...first, { event: 'node_state', node: 'a', state: 'failed', reason: 'timeout' }, { event: 'node_output', node: 'a', kind: 'say', text: 'late' }]
    const stale = indexRunEvents(first, null)
    assert.deepStrictEqual(foldNodeLive(next, null, 'a', stale), foldNodeLive(next, null, 'a'))
    assert.equal(foldNodeLive(next, null, 'a', stale).state, 'failed')
    const detail = { status: 'completed', node_executions: [{ node: 'a', status: 'ok', output_raw: 'answer' }] }
    assert.deepStrictEqual(foldNodeLive(first, detail, 'a', stale), foldNodeLive(first, detail, 'a'))
    assert.deepStrictEqual(recordedNodeOutputs(first, detail, 'a', stale), recordedNodeOutputs(first, detail, 'a'))
  })

  test('ownership follows the same three names the fold has always used', () => {
    const events = [
      { event: 'node_state', node: 'blk.inner#2', state: 'running' },
      { event: 'spawn', template: 'worker' },
      { event: 'budget' },
      { event: 'node_output', node: 'step', template: 'worker#1', kind: 'say', text: 'x' },
    ]
    const index = indexRunEvents(events, { node_executions: [{ node: 'blk.inner#2' }], artifacts: [{ node: 'worker#1', path: 'p' }] })
    assert.deepEqual(Object.fromEntries(index.owned), { 'blk.inner#2': [0], 'blk.inner': [0], blk: [0], worker: [1, 3], step: [3], 'worker#1': [3] })
    assert.deepEqual([...index.execs.keys()], ['blk.inner#2', 'blk.inner', 'blk'])
    assert.deepEqual([...index.artifacts.keys()], ['worker#1', 'worker'])
    assert.deepEqual([...index.v2Outputs], ['step'])
  })
})

// ── 일의 양 ────────────────────────────────────────────────────────
// 이벤트의 `event` 칸을 읽을 때마다 센다 - 접기는 이벤트를 볼 때마다 그 칸부터 읽는다
function counted(events) {
  let reads = 0
  const wrapped = events.map((ev) => new Proxy(ev, {
    get(target, key, receiver) { if (key === 'event') reads += 1; return Reflect.get(target, key, receiver) },
  }))
  return { events: wrapped, take: () => { const n = reads; reads = 0; return n } }
}

/** 같은 수의 이벤트를 `rows` 개의 노드에 고르게 나눈 run - 노드만 늘리고 이벤트는 그대로 둔다 */
function evenRun(rows, total) {
  const nodes = Array.from({ length: rows }, (_, i) => ({ id: `n${i}`, agent_ref: 'claude' }))
  const events = [{ event: 'run_start', structure: { graph: { nodes, edges: [] } } }]
  for (let i = 0; events.length < total; i += 1) {
    const node = `n${i % rows}`
    const phase = Math.floor(i / rows) % 4
    events.push(phase === 0 ? { event: 'node_state', node, state: 'running', iteration: 1 }
      : phase === 3 ? { event: 'node_end', node, status: 'ok', iteration: 1, output_preview: '{"status":"ok"}' }
        : { event: 'node_output', node, kind: 'say', iteration: 1, text: `line ${i}` })
  }
  return { structure: { graph: { nodes, edges: [] } }, events }
}

describe('how much of the stream a batch reads', () => {
  const TOTAL = 4000
  const work = (rows) => {
    const run = evenRun(rows, TOTAL)
    const watch = counted(run.events)
    const indexed = progressRows(run.structure, watch.events, null, [])
    const indexedReads = watch.take()
    const scanned = scanRows(run.structure, watch.events, null, [])
    const scanReads = watch.take()
    assert.equal(JSON.stringify(indexed), JSON.stringify(scanned))
    assert.equal(indexed.length, rows)
    return { indexedReads, scanReads }
  }

  test('the indexed board reads each event a bounded number of times, whatever the node count', () => {
    for (const rows of [10, 40, 160]) {
      const { indexedReads } = work(rows)
      assert.ok(indexedReads <= TOTAL * 16, `${rows} nodes: ${indexedReads} reads for ${TOTAL} events`)
    }
  })

  test('four times the nodes costs the full scan about four times as much, and the index about the same', () => {
    const small = work(40)
    const large = work(160)
    assert.ok(large.scanReads >= small.scanReads * 3, `full scan: ${small.scanReads} -> ${large.scanReads}`)
    assert.ok(large.indexedReads <= small.indexedReads * 1.25, `indexed: ${small.indexedReads} -> ${large.indexedReads}`)
  })

  test('at a hundred nodes the index does a tenth of the reads or less', () => {
    const { indexedReads, scanReads } = work(100)
    assert.ok(scanReads >= indexedReads * 10, `full scan ${scanReads} vs indexed ${indexedReads}`)
  })
})
