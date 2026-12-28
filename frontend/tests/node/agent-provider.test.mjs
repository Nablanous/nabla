// 에이전트를 다른 구독으로 옮기기(D848) - 상세의 Provider 메뉴(`providerChoices`)와 계정 바꾸기 창의 모델 이름 · 보내는 결정(`movedModel` · `buildDecisions`), 한도가 풀릴 때까지 도는 자리의 한 줄(`standInLine`, D849).
import assert from 'node:assert/strict'
import test from 'node:test'
import { buildDecisions, movedModel } from '../../src/features/accounts/accountDependencyModel.js'
import { providerChoices, standInLine } from '../../src/features/agent-hub/engineAgent.js'

const base = (id, name, harness_id, extra = {}) => ({ id, name, harness_id, runtime: 'cli', agent_class: 'base', source: 'user', ...extra })
const AGENT = { id: 'reviewer', name: 'Reviewer', harness_id: 'codex', runtime: 'cli', agent_class: 'custom', source: 'user' }
const ROSTER = [base('deepseek', 'DeepSeek', 'dsh'), base('claude', 'Claude Code', 'claude'), base('claude-2', 'me@example.test', 'claude'), base('agy', 'Antigravity', 'antigravity'),
  base('codex', 'Codex', 'codex'), base('grok', 'Grok', 'grok'), AGENT]
const ROW = { agentId: 'reviewer', baseAgentId: 'codex', baseAgentName: 'Codex', baseDriver: 'codex', builtIn: false }
const READY = { installed: true, logged_in: true, readiness: { state: 'ready' } }
const STATUSES = { claude: READY, 'claude-2': READY, deepseek: READY, agy: { ...READY, logged_in: false }, codex: { ...READY, logged_in: false } }
const choices = (agent = AGENT, row = ROW, roster = ROSTER) => providerChoices(agent, row, roster, [ROW], STATUSES)

test('the provider menu starts with the one the agent runs on and names no mail address', () => {
  assert.deepEqual(choices(), [
    { id: 'codex', ready: false, label: 'Codex · Signed out' },
    { id: 'claude', ready: true, label: 'Claude Code' },
    { id: 'claude-2', ready: true, label: 'claude-2' },
    { id: 'agy', ready: false, label: 'Antigravity · Signed out' },
    { id: 'deepseek', ready: true, label: 'DeepSeek' },
  ])
})

test('a provider that was removed keeps its name in the menu', () => {
  assert.equal(choices(AGENT, { ...ROW, baseAgentId: 'codex-old', baseAgentName: 'Codex Work' })[0].id, 'codex-old')
})

test('agents that cannot move have no menu', () => {
  assert.deepEqual(choices(AGENT, null), [])
  assert.deepEqual(choices(AGENT, { ...ROW, builtIn: true }), [])
  assert.deepEqual(choices(AGENT, { ...ROW, baseDriver: 'localModel' }), [])
  assert.deepEqual(choices({ ...AGENT, schema: 2 }), [])
  assert.deepEqual(choices({ ...AGENT, agent_class: 'base' }), [])
  assert.deepEqual(choices({ ...AGENT, source: 'builtin' }), [])
  assert.deepEqual(choices(AGENT, ROW, [ROSTER[4], AGENT]), [])
})

test('an agent whose plan is at its limit says where it runs and until when, without a mail address', () => {
  const until = new Date(2026, 11, 25, 15, 0).toISOString()
  const line = (standIn) => standInLine({ ...ROW, standIn })
  assert.equal(line({ name: 'Codex (Work)', baseDriver: 'codex', model: 'gpt-6-1-sol', until }), 'Its plan is at the limit, so it runs on Codex (Work) with GPT-6.1 Sol until 12/25, 15:00.')
  assert.equal(line({ name: 'me@example.test', baseDriver: 'claudeAgent', model: null, until: null }), 'Its plan is at the limit, so it runs on Claude Code for now.')
  assert.equal(standInLine(ROW), '')
  assert.equal(standInLine(null), '')
})

test('replacing an account names the model of the other company and sends that same model', () => {
  const item = { ref_id: 'chat_agent:reviewer', current_account_id: 'codex', status: 'bound', can_unbind: true, compatible_account_ids: ['codex-2', 'claude', 'agy'],
    moves: { claude: { model: 'claude-opus-5-6', label: 'Claude Opus 5.6', effort: 'high' }, agy: { model: null, label: null, effort: null } } }
  assert.equal(movedModel(item, 'claude'), 'Claude Opus 5.6 · High')
  assert.equal(movedModel(item, 'codex-2'), '')
  assert.equal(movedModel(item, 'agy'), '')
  const sent = (target) => buildDecisions([item], { [item.ref_id]: target })[0]
  const kept = { ref_id: item.ref_id, action: 'rebind', expected_account_id: 'codex', expected_status: 'bound' }
  assert.deepEqual(sent('claude'), { ...kept, target_account_id: 'claude', model: 'claude-opus-5-6', effort: 'high' })
  assert.deepEqual(sent('codex-2'), { ...kept, target_account_id: 'codex-2' })
  assert.deepEqual(sent('agy'), { ...kept, target_account_id: 'agy' })
})
