// 저장된 모델 이름을 화면에 적는 말(D814) - 벤더가 이름을 바꾸면 저장한 이름은 그대로 두고 화면만 지금 이름을 보인다. 에이전트 없이 모델만 적은 단계에서
// 옛 이름이 남기 쉬워, 그 이름을 적는 자리(실행의 단계 줄 · 팀의 멤버 · 조직도 칸)를 여기서 함께 잰다. 회차의 모델 줄은 step-sessions.test.mjs 가 잰다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { memberOf } from '../../src/features/agent-hub/teamCard.js'
import { shownModel } from '../../src/lib/chatModel.js'
import { modelLabelOf } from '../../src/lib/chatStatus.js'
import { sessionRows } from '../../src/lib/stepSessions.js'
import { teamMembers } from '../../src/lib/teamMembers.js'

const SAVED = 'Gemini 4 Neon (High)'
const TODAY = 'Gemini Neon (High)'
const MODELS = [{ id: 'antigravity', submodel_labels: { [SAVED]: TODAY, 'google/neon': 'Neon (chat/tools)' } }]
const step = { id: 'check', role: { title: 'Check' }, model: { id: 'antigravity', submodel: SAVED } }
const TEAM = { graph: { nodes: [step], edges: [] } }

test('a saved model name is shown the way its vendor calls it today', () => {
  assert.equal(shownModel(MODELS, { id: 'antigravity' }, SAVED), TODAY)
  assert.equal(shownModel(MODELS, { id: 'scout', engine: { model_id: 'antigravity' } }, SAVED), TODAY)
})

test('only a name nobody knows loses its provider, a known one is shown whole', () => {
  assert.equal(shownModel(MODELS, { id: 'antigravity' }, 'google/neon'), 'Neon (chat/tools)')
  assert.equal(shownModel(MODELS, { id: 'antigravity' }, 'google/other'), 'other')
  assert.equal(shownModel(null, { id: 'antigravity' }, SAVED), SAVED)
  assert.equal(shownModel(MODELS, null, undefined), '')
})

test('a model that left the list keeps a name people can read', () => {
  const entry = { id: 'claude-code', submodels: ['claude-opus-9'], submodel_labels: { 'claude-opus-9': 'Claude Opus 9' }, superseded_by: { 'claude-opus-8-5': 'claude-opus-9' } }
  const names = (...slugs) => slugs.map((slug) => modelLabelOf([entry], 'claude-code', slug))
  assert.deepEqual(names('claude-opus-9', 'claude-opus-8-5'), ['Claude Opus 9', 'Claude Opus 8.5'])
  // 표도 목록도 모르는 이름은 지어내지 않고 그대로 보인다.
  assert.deepEqual(names('my-own-model'), ['my-own-model'])
})

test('a step without an agent carries that name in the run, on the team page and in the org chart', () => {
  const names = (models) => [sessionRows(TEAM, [], null, [], models)[0].agent, teamMembers(TEAM, [], models)[0].runner, memberOf(step, { models }).label]
  assert.deepEqual(names(MODELS), [TODAY, TODAY, TODAY])
  assert.deepEqual(names(null), [SAVED, SAVED, SAVED])
})

test('an agent that saved the old name shows today\'s name in the org chart', () => {
  const agents = { scout: { id: 'scout', name: 'Scout', engine: { model_id: 'antigravity', submodel: SAVED } } }
  assert.equal(memberOf({ id: 'find', agent_ref: 'scout' }, { agents, models: MODELS }).label, TODAY)
})

test('steps on one model stay one group on the team page, whatever the screen calls it', () => {
  const [group, ...rest] = teamMembers({ graph: { nodes: [step, { ...step, id: 'recheck' }], edges: [] } }, [], MODELS)
  assert.deepEqual([group.members.map((m) => m.id), group.submodel, rest.length], [['check', 'recheck'], SAVED, 0])
})
