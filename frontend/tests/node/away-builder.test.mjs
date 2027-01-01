// 다른 컴퓨터의 대화에 선 에이전트 카드(D886) - 그 컴퓨터의 것만 고르고, 그 컴퓨터에만 저장하고, 못 한 까닭을 셋으로 가른다. 나머지 카드와 루틴은 away-cards.test.mjs 다.
// 문의 규칙은 tests/surface/test_away_agents.py, 카드의 모습과 누름은 runtime 의 awayCards.browser.test.tsx, 화면이 어느 컴퓨터를 아는지는 chat-other-computer.spec.js 가 본다.
import assert from 'node:assert/strict'
import test, { beforeEach } from 'node:test'
import { DOOR, UNHEARD, asked, awayBuilder, computer as named, failure, fresh, provideRuntimeBuilder, read, said, setRuntimeComputers, startRuntime } from './awayComputer.mjs'

const AGENT = { id: 'cad_designer', name: 'CAD Designer', description: 'Models parts.', instructions: 'You design parts.', delegatable: true, items: [] }
const ON_CLAUDE = { base: 'claude', kind: 'engine', provider: 'claude', model: 'claude-opus-5-5', effort: null, runtimeMode: 'auto-accept-edits' }
const ON_A_KEY = { base: 'deepseek-api', kind: 'api', provider: 'deepseek', model: 'deepseek-chat', effort: null }
const CLAUDE = { id: 'claude-code', interface: 'cli', provider: 'anthropic', cli_model: 'claude-opus-5-5', submodels: ['claude-opus-5-5', 'claude-sonnet-5-5'] }
const DEEPSEEK = { id: 'deepseek-api', interface: 'api', provider: 'deepseek', submodels: ['deepseek-chat'], api: { format: 'openai_compat', api_key_env: 'DEEPSEEK_API_KEY', model: 'deepseek-chat' } }
const OFFERED = {
  bases: [{ id: 'claude', name: 'Claude Code', runtime: 'cli', harness_id: 'claude', engine: { model_id: 'claude-code' } }],
  models: [CLAUDE, DEEPSEEK], installed: [], connectable: [], statuses: { claude: { installed: true, logged_in: true } },
  keys: [{ env: 'DEEPSEEK_API_KEY', provider: 'deepseek', configured: true }],
  faces: { scout: { icon: 'compass', color: 'pink', head: 'helmet' } },
}
const MADE = { agentId: AGENT.id, instanceId: 'nabla-cad_designer', enabled: true, refusal: null }
const SAVED = {
  agent: { id: AGENT.id, runtime: 'cli', agent_class: 'custom', studioToolIds: [], engine: { model_id: 'claude-code', submodel: 'claude-opus-5-5' }, harness: {}, auth: {} },
  row: { agentId: AGENT.id, instanceId: 'nabla-cad_designer', enabled: true, refusal: null, baseAgentId: 'claude', baseDriver: 'claudeAgent', model: 'claude-opus-5-5', permissionCeiling: 'edits', delegatable: true },
  same: { agent: true, skills: {}, tools: {} },
}
const CHECK = 'POST new-agents/check'
const MISSING = [404, { detail: 'Agent not found' }]

let there
/** 에이전트를 만들 수 있는 새 컴퓨터 하나 */
function computer(answers = {}) {
  there = { 'GET new-agents': [200, OFFERED], [CHECK]: MISSING, 'POST new-agents': [201, MADE], ...answers }
  return awayBuilder(named(there))
}
beforeEach(fresh)

test('agent changes preview, accept with versions, and dismiss on that computer', async () => {
  const plan = { threadId: 't-1', messageId: 'm-1', proposedAt: '2026-12-30T00:00:00Z', changes: [{ id: 'editor', action: 'edit', name: 'News editor' }] }
  const previewRow = { id: 'editor', action: 'edit', status: 'ready', version: 'v1' }
  const CAP = 'POST chat-cards/capability'
  const answers = [
    [200, { status: 'preview', rows: [previewRow] }],
    [200, { status: 'applied', rows: [{ id: 'editor', action: 'edit', status: 'saved' }] }],
    [200, { status: 'dismissed', rows: [] }],
  ]
  const builder = computer({ [CAP]: () => answers.shift() })
  const shown = await read(builder.agentChanges.preview(plan))
  assert.deepEqual(shown.data, { status: 'preview', rows: [previewRow] })
  assert.deepEqual(await builder.agentChanges.decide(plan, { editor: 'v1' }), { status: 'applied', rows: [{ id: 'editor', action: 'edit', status: 'saved' }] })
  assert.deepEqual(await builder.agentChanges.decide(plan), { status: 'dismissed', rows: [] })
  assert.deepEqual(asked, [
    [CAP, { type: 'agent_changes', ...plan, action: 'preview' }],
    [CAP, { type: 'agent_changes', ...plan, action: 'accept', versions: { editor: 'v1' } }],
    [CAP, { type: 'agent_changes', ...plan, action: 'dismiss' }],
  ])
})

test('agent changes distinguish an older computer 403 from a door refusal or lost answer', async () => {
  const plan = { threadId: 't-1', messageId: 'm-2', proposedAt: '2026-12-30T00:00:00Z', changes: [{ id: 'editor', action: 'remove' }] }
  const CAP = 'POST chat-cards/capability'
  const older = await read(computer({ [CAP]: [403, { detail: 'Change agents on that computer' }] }).agentChanges.preview(plan))
  assert.deepEqual([older.phase, older.error.local, older.error.unreached], ['failed', true, undefined])

  for (const code of ['remote_access_needed', 'computer_offline']) {
    const blocked = await read(computer({ [CAP]: said(DOOR, code) }).agentChanges.preview(plan))
    assert.deepEqual([blocked.phase, blocked.error.cause, blocked.error.unreached, blocked.error.local], ['failed', DOOR[code][1], true, undefined], code)
    assert.deepEqual(
      await failure(computer({ [CAP]: said(DOOR, code) }).agentChanges.decide(plan, { editor: 'v1' })),
      { message: DOOR[code][1], cause: DOOR[code][1], unreached: true },
      code,
    )
  }
  for (const [, answer] of UNHEARD.slice(0, 4)) {
    const lost = await failure(computer({ [CAP]: answer }).agentChanges.decide(plan, { editor: 'v1' }))
    assert.deepEqual([lost.cause, lost.unreached], [undefined, undefined])
  }
})

test('a card offers what that computer has, and never asks this one', async () => {
  const builder = computer({ 'GET new-agents/programs?id=use_blender&id=use_kicad': [200, { tools: [{ id: 'use_blender', here: true, get: '' }] }] })
  const { data } = await read(builder.bases)
  assert.deepEqual(data.filter(({ ready }) => ready).map(({ id, kind }) => [id, kind]), [['claude', 'engine'], ['deepseek-api', 'api']])
  assert.deepEqual((await read(builder.tools(['use_blender', 'use_kicad']))).data, [{ id: 'use_blender', here: true, get: '' }])
  assert.deepEqual(asked.map(([key]) => key), ['GET new-agents', 'GET new-agents/programs?id=use_blender&id=use_kicad'])
})

test('a new face is unlike the ones on that computer, and an agent that is there keeps its own', async () => {
  const builder = computer()
  await read(builder.bases)
  const asLike = { ...AGENT, profileIcon: 'compass', profileColor: 'pink', profileHead: 'helmet' }
  const [first, second] = builder.faces([{ ...AGENT, id: 'one' }, { ...AGENT, id: 'two' }])
  assert.notDeepEqual(first, second)
  assert.deepEqual(builder.faces([asLike]), [{ profileIcon: 'compass', profileColor: 'pink', profileHead: 'helmet' }])
})

test('one press saves one agent there, and the card hears of it before the list is read again', async () => {
  const builder = computer()
  await read(builder.bases)
  asked.length = 0
  const told = []
  const made = await builder.saveAgent(AGENT, ON_CLAUDE, () => told.push(asked.length))
  assert.deepEqual(made, { agentId: AGENT.id, instanceId: 'nabla-cad_designer', defaultProjectId: null, chatAvailable: true })
  assert.deepEqual(told, [1])
  const [key, body] = asked[0]
  assert.deepEqual([key, body.kind, body.agent.id, body.agent.baseAgent, body.agent.model], ['POST new-agents', 'engine', AGENT.id, 'claude', 'claude-opus-5-5'])
  assert.deepEqual(asked.slice(1).map(([again]) => again), ['GET new-agents'])
})

test('an agent on an API key picks a model row of that computer', async () => {
  const builder = computer({ 'POST new-agents': [201, { agentId: AGENT.id, instanceId: null, enabled: true, refusal: null }] })
  await read(builder.bases)
  asked.length = 0
  const made = await builder.saveAgent(AGENT, ON_A_KEY)
  assert.deepEqual(made, { agentId: AGENT.id, instanceId: null, defaultProjectId: null, chatAvailable: false })
  const [, [key, { kind, agent }]] = asked
  assert.deepEqual([key, kind, agent.engine.model_id, agent.engine.model, agent.studio], ['POST new-agents', 'api', 'deepseek-api', 'deepseek-chat', { newSkills: [], instructions: AGENT.instructions }])
})

test('a door that says no made nothing: the card shows its line and the agent never hears it', async () => {
  for (const code of Object.keys(DOOR)) {
    const builder = computer({ 'POST new-agents': said(DOOR, code) })
    assert.deepEqual(await failure(builder.saveAgent(AGENT, ON_CLAUDE)), { message: "Couldn't create CAD Designer", cause: DOOR[code][1], unreached: true }, code)
    assert.deepEqual(asked.splice(0).map(([key]) => key), ['POST new-agents'], code)
  }
})

test('an answer that never came gives no reason, so the card looks before it says so', async () => {
  for (const [what, answer] of UNHEARD) {
    const builder = computer({ 'POST new-agents': answer })
    const { message, cause, unreached } = await failure(builder.saveAgent(AGENT, ON_CLAUDE))
    assert.deepEqual([message.startsWith("Couldn't create CAD Designer"), cause, unreached], [true, undefined, undefined], what)
  }
})

test('what that computer refuses reads as it does on this one', async () => {
  const taken = [409, { error: { code: 'conflict', message: 'x' }, detail: 'That id is already used by another agent' }]
  const other = { ...SAVED, same: { ...SAVED.same, agent: false } }
  for (const [answers, cause] of [
    [{ 'POST new-agents': [400, { detail: 'Choose an installed agent to build on' }] }, 'Choose an installed agent to build on'],
    [{ 'POST new-agents': taken, [CHECK]: [200, other] }, 'That id is already used by another agent'],
    [{ 'POST new-agents': taken }, 'That id is already used by another agent'],
  ]) {
    const { unreached, ...found } = await failure(computer(answers).saveAgent(AGENT, ON_CLAUDE))
    assert.deepEqual([found.cause, unreached], [cause, undefined])
    assert.match(found.message, /^Couldn't create CAD Designer/)
  }
  // 이미 만들어진 것이 이 카드의 것이면 두 번째 누름은 된 것이다 - 읽은 것 하나로 견준다
  const mine = computer({ 'POST new-agents': taken, [CHECK]: [200, SAVED] })
  asked.length = 0
  assert.equal((await mine.saveAgent(AGENT, ON_CLAUDE)).chatAvailable, true)
  assert.deepEqual(asked.slice(0, 2).map(([key]) => key), ['POST new-agents', CHECK])
})

test('a lost answer is checked on that computer, and a failed check is not a missing agent', async () => {
  assert.equal(await computer().matchesAgent(AGENT, ON_CLAUDE), false)
  assert.equal(await computer({ [CHECK]: [200, SAVED] }).matchesAgent(AGENT, ON_CLAUDE), true)
  assert.equal(await computer({ [CHECK]: [200, { ...SAVED, row: { ...SAVED.row, baseAgentId: 'codex' } }] }).matchesAgent(AGENT, ON_CLAUDE), false)
  assert.ok(asked.every(([key]) => key === CHECK))
  assert.deepEqual(await failure(computer({ [CHECK]: said(DOOR, 'computer_offline') }).matchesAgent(AGENT, ON_CLAUDE)),
    { message: DOOR.computer_offline[1], cause: DOOR.computer_offline[1], unreached: true })
})

test('that computer is asked only whether its texts are the ones on the card', async () => {
  const skill = { name: 'cad_modeling', title: 'CAD modeling', icon: 'box', description: 'Turn a brief into a part.', whenToUse: 'When a part needs a model.', tools: 'Fusion', task: 'Model it.', procedure: '1. Sketch.', checks: '- Fits.' }
  const tool = { id: 'part-id', name: 'Part id', description: 'Read the id', icon: 'tag', operation: 'json_pointer', expression: '/id' }
  const template = { id: 'part_title', kind: 'tool', mode: 'create', selected: true, title: 'Part title', description: 'Format it.', template: '{{number}}' }
  const plan = { ...AGENT, newSkills: [skill], newTools: [tool], items: [template] }
  const names = ['cad_modeling', 'studio_tool_part_title']
  const held = { ...SAVED, agent: { ...SAVED.agent, studioToolIds: ['part_title'], harness: { skills: ['cad_modeling.md'] } } }
  const same = { agent: true, skills: Object.fromEntries(names.map((name) => [name, true])), tools: { 'part-id': true } }
  const answer = (change) => computer({ [CHECK]: [200, { ...held, same: { ...same, ...change } }] }).matchesAgent(plan, ON_CLAUDE)
  assert.equal(await answer({}), true)
  const [, { id, agent, skills, tools }] = asked[0]
  assert.deepEqual([id, agent, tools], [AGENT.id, { name: AGENT.name, description: AGENT.description, instructions: AGENT.instructions }, { 'part-id': tool }])
  assert.deepEqual([skills.cad_modeling.icon, skills.cad_modeling.fields.when_to_use, skills.studio_tool_part_title.fields], ['box', skill.whenToUse, { title: 'Part title', description: 'Format it.', procedure: '{{number}}' }])
  for (const change of [{ agent: false }, ...names.map((name) => ({ skills: { ...same.skills, [name]: false } })), { skills: {} }, { tools: { 'part-id': false } }, { tools: {} }]) {
    assert.equal(await answer(change), false, JSON.stringify(change))
  }
})

test('a list that cannot be read says why, and is read again on a press', async () => {
  const builder = computer({ 'GET new-agents': said(DOOR, 'update_needed') })
  const failed = await read(builder.bases)
  assert.deepEqual([failed.phase, failed.data, failed.error.cause], ['failed', null, DOOR.update_needed[1]])
  there['GET new-agents'] = [200, OFFERED]
  builder.bases.retry()
  assert.equal((await read(builder.bases)).phase, 'ready')
})

test('apps show under their names but are connected on that computer', async () => {
  const { apps } = computer()
  assert.equal(apps.catalog.current(), null)
  globalThis.__apps = [{ id: 'figma', name: 'Figma', connected: true, agents: { cad_designer: { state: 'connected' } } }, { id: 'paper', name: 'Paper', unavailable: 'Coming later', agents: {} }]
  const listed = apps.catalog.current()
  assert.deepEqual(listed.map(({ name, connected, agents, unavailable }) => [name, connected, agents, unavailable]),
    [['Figma', false, {}, 'Connect it on that computer'], ['Paper', false, {}, 'Coming later']])
  assert.equal(apps.catalog.current(), listed)
  await assert.rejects(apps.connect([{ appId: 'figma', agentId: AGENT.id }]), /Connect it on that computer/)
})

test('a chat gets the way to its own computer, and none where Nabla cannot ask', async () => {
  const mine = { bases: {} }
  provideRuntimeBuilder(mine, awayBuilder)
  const { host } = await startRuntime()
  setRuntimeComputers([{ environmentId: 'env-laptop', deviceId: 'dev-laptop', name: 'Laptop' }])
  assert.deepEqual(host.computers.current(), [{ environmentId: 'env-laptop', name: 'Laptop' }])    // 기기의 id 는 런타임에 주지 않는다
  assert.equal(host.builder, mine)
  assert.equal(host.builderFor('env-laptop'), awayBuilder('dev-laptop'))
  assert.equal(host.builderFor('env-other'), null)
  setRuntimeComputers([])
  assert.equal(host.builderFor('env-laptop'), null)
})

test('of two computers with one engine id only the one in touch is asked, and neither when that does not tell them apart', async () => {
  provideRuntimeBuilder({}, awayBuilder)
  const { host } = await startRuntime()
  const rows = (first, second) => [{ environmentId: 'env-laptop', deviceId: 'dev-old', name: 'Old laptop', connected: first }, { environmentId: 'env-laptop', deviceId: 'dev-laptop', name: 'Laptop', connected: second }]
  for (const listed of [rows(false, true), rows(false, true).reverse()]) {
    setRuntimeComputers(listed)
    assert.deepEqual(host.computers.current(), [{ environmentId: 'env-laptop', name: 'Laptop' }])      // 카드가 말하는 이름과 저장하는 곳은 한 줄에서 온다
    assert.equal(host.builderFor('env-laptop'), awayBuilder('dev-laptop'))
  }
  for (const both of [true, false]) {
    setRuntimeComputers(rows(both, both))
    assert.deepEqual(host.computers.current(), [])
    assert.equal(host.builderFor('env-laptop'), null)
  }
})
