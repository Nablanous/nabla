// Agent Hub 의 New agent 창이 본인의 다른 컴퓨터에 만드는 길(D886) - id 를 여기서 짓고, 답을 놓치면 다시 보내지 않고 거기 있는지부터 본다. 창의 모습과 누름은 new-agent-other-computer.spec.js,
// 그 컴퓨터가 창의 에이전트를 알아보는지는 tests/surface/test_away_agents.py 가 본다.
import assert from 'node:assert/strict'
import test, { beforeEach } from 'node:test'
import { DOOR, UNHEARD, agentsThere, asked, computer as named, fresh, said } from './awayComputer.mjs'
import { specializedBody } from '../../src/features/agent-hub/engineAgent.js'

const CHECK = 'POST new-agents/check'
const CREATE = 'POST new-agents'
const MISSING = [404, { detail: 'Agent not found' }]
const TAKEN = [409, { error: { code: 'conflict', message: 'x' }, detail: 'That id is already used by another agent or prompt file' }]
const typed = (name = 'Release notes') => specializedBody({ name, description: 'Writes them.', soul: 'You write.', baseAgent: 'claude', model: '', ceiling: 'research', delegatable: true, face: { icon: 'pen', color: 'pink', head: 'helmet' } })
const made = ({ agent }) => [201, { agentId: agent.id, instanceId: `nabla-${agent.id}`, enabled: true, refusal: null }]
/** 거기 있는 그 에이전트 - `same` 이 거짓이면 같은 id 의 다른 것이다 */
const saved = (id, same = true) => [200, {
  agent: { id, runtime: 'cli', agent_class: 'custom', studioToolIds: [], engine: { model_id: 'claude-code' }, harness: {}, auth: {} },
  row: { agentId: id, instanceId: `nabla-${id}`, enabled: true, refusal: null, baseAgentId: 'claude', baseDriver: 'claudeAgent', model: null, permissionCeiling: 'research', runtimeModeCeiling: 'approval-required', delegatable: true },
  same: { agent: same, skills: {}, tools: {} },
}]

let there
const computer = (answers = {}) => {
  there = { [CHECK]: MISSING, [CREATE]: made, ...answers }
  return agentsThere(named(there))
}
const wrong = (promise) => promise.then(() => assert.fail('it was made'), (error) => error)
const keys = () => asked.map(([key]) => key)
beforeEach(fresh)

test('one press makes one agent there, with an id made from its name', async () => {
  assert.equal(await computer().create(typed()), 'release_notes')
  const [[key, { kind, agent }]] = asked
  assert.deepEqual([asked.length, key, kind], [1, CREATE, 'engine'])
  assert.deepEqual(agent, { id: 'release_notes', ...typed() })
  for (const [name, taken, id] of [['Release notes', ['release_notes'], 'release_notes_2'], ['3D Artist', [], 'd_artist'], ['Café Überprüfer', [], 'cafe_uberprufer'], ['리서처', ['agent'], 'agent_2'], ['Con', [], 'con_agent'],
    ['A name far longer than an id may ever be', [], 'a_name_far_longer_than_an_id']]) {
    assert.equal(await computer().create(typed(name), taken), id)
    assert.match(id, /^[a-z][a-z0-9_-]{0,31}$/)
  }
})

test('an id that something else there already uses is passed over', async () => {
  const other = computer({ [CREATE]: ({ agent }) => (agent.id === 'release_notes' ? TAKEN : made({ agent })), [CHECK]: () => saved('release_notes', false) })
  assert.equal(await other.create(typed()), 'release_notes_2')
  assert.deepEqual(keys(), [CREATE, CHECK, CREATE])
  // 지운 에이전트의 글이 남아 있으면 있는 에이전트가 아니어도 그 id 는 못 쓴다
  asked.length = 0
  assert.equal(await computer({ [CREATE]: ({ agent }) => (agent.id === 'release_notes' ? TAKEN : made({ agent })) }).create(typed()), 'release_notes_2')
  // 끝까지 겹치면 그 말을 한다
  asked.length = 0
  assert.equal((await wrong(computer({ [CREATE]: TAKEN }).create(typed()))).message, TAKEN[1].detail)
  assert.equal(asked.filter(([key]) => key === CREATE).length, 5)
})

test('a refusal made nothing, and is said as it is', async () => {
  for (const code of Object.keys(DOOR)) {
    const error = await wrong(computer({ [CREATE]: said(DOOR, code) }).create(typed()))
    assert.deepEqual([error.message, error.doubt, keys()], [DOOR[code][1], undefined, [CREATE]], code)
    asked.length = 0
  }
  const error = await wrong(computer({ [CREATE]: [400, { error: { code: 'invalid', message: 'x' }, detail: 'That installed agent is turned off' }] }).create(typed()))
  assert.deepEqual([error.message, error.doubt, keys()], ['That installed agent is turned off', undefined, [CREATE]])
})

test('a lost answer is looked for before anything is sent again', async () => {
  for (const [what, answer] of UNHEARD) {
    assert.equal(await computer({ [CREATE]: answer, [CHECK]: saved('release_notes') }).create(typed()), 'release_notes', what)
    const { message, doubt } = await wrong(computer({ [CREATE]: answer }).create(typed()))
    assert.deepEqual([message, doubt], [what === 'this app failed' ? 'boom' : 'Nothing was made on that computer', undefined], what)
    assert.deepEqual(keys(), [CREATE, CHECK, CREATE, CHECK], what)
    asked.length = 0
  }
})

test('what cannot be looked for stays in doubt, and looking again never makes one', async () => {
  const other = computer({ [CREATE]: null, [CHECK]: said(DOOR, 'computer_offline') })
  const { message, doubt } = await wrong(other.create(typed()))
  assert.deepEqual([message, doubt], [DOOR.computer_offline[1], { id: 'release_notes', ...typed() }])
  asked.length = 0
  assert.deepEqual((await wrong(other.look(doubt))).doubt, doubt)
  there[CHECK] = saved('release_notes')
  assert.equal(await other.look(doubt), 'release_notes')
  there[CHECK] = MISSING
  const gone = await wrong(other.look(doubt))
  assert.deepEqual([gone.message, gone.doubt], ['Nothing was made on that computer', undefined])
  assert.deepEqual(keys(), [CHECK, CHECK, CHECK])
})
