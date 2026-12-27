// 채팅의 팀 실행 카드(D790) - Task 와 실행의 기록이 카드의 값으로 접히는가(lib/chatTeamRun.js), 그 값을 필요한 동안만 읽는가(features/chat/teamRuns.js).
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { afterEach, beforeEach, describe, mock } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chatTeamRun, teamRunId } from '../../src/lib/chatTeamRun.js'

const agent = (id, ref, title) => ({ id, kind: 'agent', agent_ref: ref, role: { title } })
const TEAM = { graph: {
  nodes: [agent('find', 'finder', 'Research'), { id: 'tests', kind: 'function', role: { title: 'Run the tests' } }, agent('write', 'writer', 'Draft'), { id: 'ship', kind: 'human', role: { title: 'Approve the release' } }],
  edges: [{ from: 'find', to: 'tests' }, { from: 'tests', to: 'write' }, { from: 'write', to: 'ship' }] } }
const ROSTER = [{ id: 'finder', name: 'Market Researcher' }, { id: 'writer', name: 'Report Editor' }]
const T0 = Date.parse('2026-12-23T01:00:00Z')
const at = (s) => new Date(T0 + s * 1000).toISOString()
const BEGUN = [{ event: 'run_start', ts: at(0), structure: TEAM }, { event: 'node_start', node: 'find', iteration: 1, ts: at(1) }, { event: 'node_state', node: 'find', state: 'running', iteration: 1, ts: at(1) },
  { event: 'node_output', node: 'find', iteration: 1, ts: at(4), kind: 'tool', tool: 'Read', target: 'docs/market.md', call_id: 'a' }]
const HANDED = [{ event: 'node_end', node: 'find', iteration: 1, ts: at(21), status: 'ok', output_preview: 'Found it' }, { event: 'node_state', node: 'find', state: 'done', iteration: 1, ts: at(21) },
  { event: 'node_state', node: 'ship', state: 'waiting', iteration: 1, ts: at(22) }]
const task = (over = {}) => ({ id: 'task_1', status: 'requested', approval: { state: 'pending' }, runs: [], run_request_view: { team_name: 'Release team' }, ...over })
const started = (over = {}) => task({ status: 'running', approval: { state: 'approved' }, runs: [{ run_id: 'run-1' }], ...over })
const live = (events) => ({ detail: { status: 'running', next: events.length }, events, live: true })
const names = { roster: ROSTER, driverOf: (id) => (id === 'finder' ? 'codex' : null) }

describe('what the card says', () => {
  test('a request waits for the person, then starts, or closes with one word why', () => {
    const said = (over) => { const { state, word } = chatTeamRun(task(over)); return [state, word] }
    assert.deepEqual(chatTeamRun(task()), { state: 'asked', word: '', team: 'Release team', runId: null, agents: [] })
    assert.deepEqual(said({ approval: { state: 'approved' } }), ['starting', ''])
    assert.deepEqual(said({ status: 'rejected' }), ['closed', 'Rejected'])
    assert.deepEqual(said({ status: 'withdrawn', approval: { reason: 'expired' } }), ['closed', 'Expired'])
    assert.equal(chatTeamRun(task({ run_request_view: {} })).team, '')
    assert.equal(teamRunId(task()), null)
  })

  test('while it runs, each agent says what it is doing now', () => {
    const run = chatTeamRun(started(), live(BEGUN), names)
    assert.deepEqual([run.state, run.runId], ['running', 'run-1'])
    assert.deepEqual(run.agents, [
      { id: 'find', title: 'Research', name: 'Market Researcher', agentId: 'finder', driver: 'codex', state: 'running', now: 'Reading market.md', seconds: 0, since: T0 + 1000 },
      { id: 'write', title: 'Draft', name: 'Report Editor', agentId: 'writer', driver: null, state: 'idle', now: '', seconds: 0, since: null }])
  })

  test('a step of the person shows only while it waits for them', () => {
    const { agents } = chatTeamRun(started(), live([...BEGUN, ...HANDED]), names)
    assert.deepEqual(agents.map((a) => [a.id, a.agentId, a.state, a.seconds]), [['find', 'finder', 'done', 20], ['write', 'writer', 'idle', 0], ['ship', null, 'waiting', 0]])
  })

  test('the record knows the end before the request does, and what never ran was skipped', () => {
    const over = (status) => ({ detail: { status, structure: TEAM, node_executions: [{ node: 'find', status: 'ok', seconds: 34.4 }], node_states: { find: { state: 'done' }, write: { state: 'idle' } } }, events: [], live: false })
    const run = chatTeamRun(started(), over('stopped'), names)
    assert.equal(run.state, 'stopped')
    assert.deepEqual(run.agents.map((a) => [a.id, a.state, a.seconds, a.since]), [['find', 'done', 34, null], ['write', 'skipped', 0, null]])
    assert.deepEqual(['completed', 'aborted_budget'].map((status) => chatTeamRun(started(), over(status), names).state), ['done', 'failed'])
    // 기록이 지워진 실행 - Task 가 끝을 안다
    assert.deepEqual([chatTeamRun(started({ status: 'completed' })).state, chatTeamRun(started({ status: 'completed' })).runId], ['done', null])
  })
})

/* ── 읽기 ──────────────────────────────────────────────────────── */

const FRONTEND = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const STUBS = {
  api: 'export const api={taskDetail:(...a)=>globalThis.__team.taskDetail(...a),run:(...a)=>globalThis.__team.run(...a)}',
  liveData: 'export const registry={current:()=>({roster:globalThis.__team.roster}),subscribe:()=>()=>{}};export const refreshRegistry=async()=>{}',
  placeOpener: 'export const chatShownNow=()=>globalThis.__team.shown;export const subscribeChatShown=(fn)=>{globalThis.__team.onShown=fn;return()=>{globalThis.__team.onShown=null}}',
}
async function load() {
  const { outputFiles } = await build({
    entryPoints: [path.join(FRONTEND, 'src/features/chat/teamRuns.js')], bundle: true, format: 'esm', platform: 'node', write: false, external: ['react'],
    plugins: [{ name: 'stubs', setup(b) {
      b.onResolve({ filter: /(?:api|liveData|placeOpener)\.js$/ }, ({ path: id }) => ({ path: path.basename(id, '.js'), namespace: 'stub' }))
      b.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path: id }) => ({ contents: STUBS[id] }))
    } }],
  })
  const text = outputFiles[0].text.replace(/from ?"react"/g, `from "${import.meta.resolve('react')}"`)
  return import(`data:text/javascript;base64,${Buffer.from(text).toString('base64')}#${Math.random()}`)
}
const settle = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve() }
const gone = () => Object.assign(new Error('gone'), { status: 404 })

describe('how the card reads', () => {
  let asked
  let teamRuns
  beforeEach(async () => {
    asked = []
    globalThis.__team = { roster: ROSTER, shown: true, onShown: null,
      taskDetail: async (id) => { asked.push(id); return started() },
      run: async (id, since) => { asked.push(`${id}@${since}`); return since ? { status: 'running', events: HANDED, next: BEGUN.length + HANDED.length } : { status: 'running', events: BEGUN, next: BEGUN.length } } }
    ;({ teamRuns } = await load())
    mock.timers.enable({ apis: ['setTimeout'] })
  })
  afterEach(() => { mock.timers.reset(); delete globalThis.__team })

  test('it reads only what is new, and stops when nobody looks', async () => {
    const source = teamRuns.follow('task_1')
    assert.equal(source.current(), undefined)
    let told = 0
    const off = source.subscribe(() => { told += 1 })
    await settle()
    assert.deepEqual([asked, source.current().agents[0].state], [['task_1', 'run-1@0'], 'running'])
    assert.equal(source.current(), source.current())
    mock.timers.tick(1500)
    await settle()
    assert.deepEqual([asked.at(-1), source.current().agents[0].state, told > 1], ['run-1@4', 'done', true])
    globalThis.__team.shown = false
    globalThis.__team.onShown(false)
    mock.timers.tick(60_000)
    await settle()
    const count = asked.length
    off()
    mock.timers.tick(60_000)
    await settle()
    assert.equal(asked.length, count)
  })

  test('a run that ended is read once more and never again', async () => {
    globalThis.__team.taskDetail = async () => { asked.push('task'); return started({ status: 'completed' }) }
    globalThis.__team.run = async () => { asked.push('run'); return { status: 'completed', structure: TEAM, node_executions: [] } }
    const source = teamRuns.follow('task_1')
    const off = source.subscribe(() => {})
    await settle()
    mock.timers.tick(60_000)
    await settle()
    off()
    source.subscribe(() => {})()
    assert.deepEqual([asked, source.current().state], [['task', 'run'], 'done'])
  })

  test("another computer's request is null, and a failed read is tried again", async () => {
    globalThis.__team.taskDetail = async () => { throw gone() }
    const away = teamRuns.follow('task_away')
    const off = away.subscribe(() => {})
    await settle()
    assert.equal(away.current(), null)
    off()
    let tries = 0
    globalThis.__team.taskDetail = async () => { tries += 1; if (tries === 1) throw new Error('offline'); return task() }
    const source = teamRuns.follow('task_2')
    const stop = source.subscribe(() => {})
    await settle()
    assert.equal(source.current(), undefined)
    mock.timers.tick(3000)
    await settle()
    assert.equal(source.current().state, 'asked')
    stop()
  })
})
