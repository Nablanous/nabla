// 프로젝트를 맡은 개인 에이전트(D813)의 순수 판정 - 맡을 수 있는 비서, 맡기는 말, 주기와 때의 글, 상태 낱말(managerModel.js), 쓸 수 있는 것과 그 저장(assistantAccess.js),
// 보고에 붙은 사실의 묶음(projectReport.js). 사진이 없는 프로젝트의 글자(projects.js 의 letterFace)도 여기서 잰다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { askText, cadenceText, managerState, manages, managing, untilText } from '../../src/features/workspace/managerModel.js'
import { allowAll, canEditFiles, limitsText, saveCanEdit } from '../../src/lib/assistantAccess.js'
import { factGroups, projectSource } from '../../src/lib/projectReport.js'
import { letterFace } from '../../src/lib/projects.js'
import { capabilitiesOf, enableAsk, switched } from '../../src/features/agent-hub/personalCapabilities.js'

test('Agents is available only to active personal connections with a tenant outside research', () => {
  const connection = { kind: 'personal', tenant: 'lab', can: { agents: false } }
  const rows = (changes) => capabilitiesOf({ ...connection, ...changes }, true, {}).filter(row => row.key === 'agents')
  const [agents] = rows()
  assert.equal(agents.label, 'Agents')
  assert.equal(rows().length, 1)
  for (const changes of [{ tenant: null }, { tenant: '' }, { revoked_at: '2026-01-01' }, { kind: 'local' }, { kind: 'service' }, { can: { research_scan: true } }]) {
    assert.deepEqual(rows(changes), [])
    assert.throws(() => switched(agents, { ...connection, ...changes }, true))
  }
  const question = enableAsk(agents, 'Muse', connection)
  assert.match(question.title, /Muse/)
  assert.match(question.hint, /create agents/)
  assert.match(question.hint, /computers/)
  assert.match(question.hint, /read and write memory.*sync your personal memories between the computer or server running Nabla and a linked computer/)
  const fresh = { ...connection, can: { agents: true, threads: true }, allow: { agents: ['editor'] } }
  const off = { ...fresh, can: { agents: false, threads: true } }
  assert.deepEqual(switched(agents, fresh, false), { skip: false, doc: off })
  assert.equal(fresh.can.agents, true)
  assert.deepEqual(switched(agents, off, true), { skip: false, doc: fresh })
  assert.equal(switched(agents, off, false).skip, true)
})

test('Agents reflects the remote app’s verified read and write tools', () => {
  const connection = { kind: 'personal', tenant: 'lab', can: { agents: true } }
  const state = (...tools) => capabilitiesOf(connection, true, { tools }).find(row => row.key === 'agents').state
  assert.equal(state('chat_agents').label, 'Unavailable')
  for (const read of ['workspace_overview', 'agents_list']) {
    assert.equal(state(read).label, 'Read only')
    assert.doesNotMatch(state(read).desc, /_/)
  }
  for (const write of ['agent_create', 'agent_invoke', 'pc_pair']) {
    const access = state('agents_list', write)
    assert.equal(access.label, '')
    assert.deepEqual(access.tools, ['agents_list', write])
    assert.doesNotMatch(access.desc, /_/)
  }
})

test('project to-dos follow the coding thread permissions of the remote app', () => {
  const connection = { kind: 'personal', can: { threads: true } }
  const state = (...tools) => capabilitiesOf(connection, true, { tools }).find(row => row.key === 'threads').state
  assert.equal(state('project_todos').label, 'Read only')
  assert.equal(state('project_todos', 'project_todo_add').label, '')
  assert.deepEqual(state('project_todo_add').tools, ['project_todo_add'])
})

const entry = (key, over = {}) => ({ key, service: null, row: null, card: { key, name: key }, ...over })
const remote = (id, bot = null) => entry(`pc-caller:${id}${bot ? `:${bot.id}` : ''}`, { pcCaller: { id }, ...(bot ? { bot } : {}) })
const manager = (over = {}) => ({ project_id: 'p1', check: 'PT1H', report: { every: 'P1D', at: '09:30', late: false }, paused: false, assistant: { id: 'grok', kind: 'caller', bot: null, connected: true }, ...over })

test('handing a project over is one sentence', () => {
  assert.equal(askText('web-app'), 'Manage web-app in Nabla')
})

test('a remote app can always manage, an agent on this computer once its coding threads are on', () => {
  const conn = { id: 'jason', kind: 'personal', can: { threads: true } }
  const of = (over) => managing(entry('jason'), { jason: { ...conn, ...over } })
  assert.equal(managing(remote('grok'), {}), 'ready')
  assert.equal(of({}), 'ready')
  assert.equal(of({ can: { threads: false } }), 'off')
  assert.equal(of({ can: undefined }), 'off')
  for (const never of [{ revoked_at: '2026-12-01T00:00:00Z' }, { kind: 'local' }, { kind: 'service' }, { tenant: 'usr-1' }, { can: { threads: true, research_scan: true } }]) assert.equal(of(never), null, JSON.stringify(never))
  assert.equal(managing(entry('jason'), {}), null)
  assert.equal(managing(entry('jason'), null), null)
})

test('the managing agent is found by its kind, its id and its bot', () => {
  const bot = { id: 'pm', name: 'Release PM' }
  assert.equal(manages(manager(), remote('grok')), true)
  assert.equal(manages(manager(), entry('grok')), false)                               // 같은 글자의 연결과 원격 앱은 다른 비서다
  assert.equal(manages(manager(), remote('grok', bot)), false)
  assert.equal(manages(manager({ assistant: { id: 'grok', kind: 'caller', bot: 'pm' } }), remote('grok', bot)), true)
  assert.equal(manages(manager({ assistant: { id: 'jason', kind: 'connection', bot: null } }), entry('jason')), true)
})

test('cadences read as plain words, and only a daily one holds a time', () => {
  assert.deepEqual(['PT1H', 'PT3H', 'P1D', 'P7D', 'P3D'].map((c) => cadenceText(c)), ['Every hour', 'Every 3 hours', 'Every day', 'Every week', 'Every 3 days'])
  assert.equal(cadenceText('P1D', '18:00'), 'Every day at 18:00')
  assert.equal(cadenceText('P3D', '08:05'), 'Every 3 days at 08:05')
  for (const wrong of ['', null, 'P0D', 'PT0H', 'PT90M', 'P1W']) assert.equal(cadenceText(wrong), '', String(wrong))
})

test('the next report is told in the shortest unit that says enough', () => {
  const now = Date.parse('2026-12-23T12:00:00Z')
  const at = (minutes) => new Date(now + minutes * 60_000).toISOString()
  assert.deepEqual([-5, 0, 20, 59, 60, 200, 47 * 60, 49 * 60, 7 * 1440].map((m) => untilText(at(m), now)), ['now', 'now', 'in 20m', 'in 59m', 'in 1h', 'in 3h', 'in 47h', 'in 2d', 'in 7d'])
  assert.equal(untilText(null, now), '')
  assert.equal(untilText('soon', now), '')
})

test('a manager says one state at most, and nothing while it works', () => {
  assert.equal(managerState(manager()), null)
  assert.equal(managerState(manager({ report: { late: true } })).label, 'Report late')
  assert.equal(managerState(manager({ paused: true, report: { late: true } })).label, 'Paused')
  assert.equal(managerState(manager({ paused: true, assistant: { connected: false } })).label, 'Not connected')
})

test('an app without its own word on files follows the connection the apps share', () => {
  const home = (max_permission) => ({ max_permission })
  assert.equal(canEditFiles({ caller: { max_permission: null }, home: home('edits') }), true)
  assert.equal(canEditFiles({ caller: { max_permission: 'plan' }, home: home('edits') }), false)
  assert.equal(canEditFiles({ caller: { max_permission: null }, home: null }), false)
  assert.equal(canEditFiles({ connection: { allow: { max_permission: 'edits' } } }), true)
  assert.equal(canEditFiles({ connection: {} }), false)
})

test('a change to one connection keeps the rest of the document that was just read', async () => {
  const saved = []
  const api = {
    connection: async (id) => ({ id, name: 'Jason', allow: { agents: ['codex'], max_permission: 'plan' } }),
    putConnection: async (id, doc) => saved.push([id, doc]),
    connect: { updatePcHomeCaller: async (id, body) => saved.push([id, body]) },
  }
  await saveCanEdit(api, { connection: 'jason' }, true)
  await allowAll(api, { connection: 'jason' })
  await saveCanEdit(api, { caller: 'grok' }, false)
  await allowAll(api, { caller: 'grok' })
  assert.deepEqual(saved, [
    ['jason', { id: 'jason', name: 'Jason', allow: { agents: ['codex'], max_permission: 'edits' } }], ['jason', { id: 'jason', name: 'Jason', allow: { agents: ['codex'], max_permission: 'plan', all: true } }],
    ['grok', { max_permission: 'plan' }], ['grok', { allow_all: true }],
  ])
})

test('a narrowed reach is counted, and an open one says nothing', () => {
  assert.equal(limitsText({ projects: [3, 5], agents: [2, 9], teams: [0, 1] }), '3 of 5 projects · 2 of 9 agents · 0 of 1 team')
  assert.equal(limitsText({ agents: [2, 9] }), '2 of 9 agents')
  for (const open of [null, undefined, {}]) assert.equal(limitsText(open), '')
})

test('a report shows only the groups that hold something, what needs a person first', () => {
  const facts = { state: 'ok', counts: { needs_you: 1, failed: 0, done: 12, in_progress: 2 }, needs_you: [{ thread_id: 'a' }], failed: [], done: [{ thread_id: 'b' }], in_progress: [] }
  assert.deepEqual(factGroups(facts).map(({ id, label, count, rows }) => [id, label, count, rows.length]), [['needs_you', 'Needs you', 1, 1], ['done', 'Done', 12, 1], ['in_progress', 'Running', 2, 0]])
  assert.deepEqual(factGroups({ state: 'down', counts: {} }), [])
  assert.deepEqual(factGroups(undefined), [])
  assert.equal(projectSource({ source: { kind: 'engine' } }), null)
  assert.equal(projectSource({ source: null }), null)
  assert.equal(projectSource({ source: { kind: 'project', project: 'web' } }).project, 'web')
})

test('a project without a picture gets its first letter in a color that a new name does not change', () => {
  assert.deepEqual(['web-app', '  _api', '논문 정리', '논문'.normalize('NFD'), 'ㅁ', '2026 plan', '🚀', '', null].map((name) => letterFace('p1', name).letter), ['W', 'A', '논', '논', 'ㅁ', '2', '🚀', '?', '?'])
  assert.equal(letterFace('p1', 'web').color, letterFace('p1', 'shop').color)
  const colors = new Set(Array.from({ length: 40 }, (_, i) => letterFace(`project-${i}`, 'web').color))
  assert.equal(colors.size, 8)
  assert.ok([...colors].every((color) => /^#[0-9a-f]{6}$/.test(color)))
})
