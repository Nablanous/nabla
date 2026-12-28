// 저장된 에이전트의 모델을 새 모델로 권하는 판정(lib/agentModel.js) - 무엇을 권하고 무엇을 권하지 않는지, 옮길 때 문서의 어느 칸이 바뀌는지를 잰다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { CLI_OWN, apiModelRow, followsCli, newerModel, newerModelChange, newerModelLine, newerModels, newerModelsNotice, runningEffort, setAgentModel, setApiModel, shownModel } from '../../src/lib/agentModel.js'

const MODELS = [{
  id: 'claude-code', submodels: ['opus-9', 'haiku-9'], default_submodel: 'opus-9', default_effort: 'medium',
  submodel_labels: { 'opus-8': 'Opus 8', 'opus-9': 'Opus 9', 'opus-5': 'Opus 5', 'haiku-8': 'Haiku 8' },
  submodel_efforts: { 'opus-9': ['low', 'high'], 'haiku-9': [] },
  superseded_by: { 'opus-8': 'opus-9', 'haiku-8': 'haiku-9', 'sonnet-8': 'sonnet-9' }, retiring: { 'opus-5': -3, 'haiku-8': 12 },
}]
const [CLAUDE] = MODELS
const agent = (submodel, more = {}) => ({
  id: 'fixer', name: 'Fixer', source: 'user', runtime: 'cli', effective_harness_mode: 'inherit', engine: { model_id: 'claude-code', submodel }, harness: {}, ...more,
})

test('an agent is offered the model that came after its own', () => {
  assert.deepEqual(newerModel(agent('opus-8'), CLAUDE), { from: 'opus-8', to: 'opus-9', left: null })
  assert.deepEqual(newerModel(agent('haiku-8'), CLAUDE), { from: 'haiku-8', to: 'haiku-9', left: 12 })
})

test('a new model that the table does not know yet comes before the one the table names', () => {
  const entry = { ...CLAUDE, submodels: ['opus-10', 'haiku-9'], newer: { 'opus-8': 'opus-10', 'opus-9': 'opus-10' } }
  assert.deepEqual(newerModel(agent('opus-8'), entry), { from: 'opus-8', to: 'opus-10', left: null })
  assert.deepEqual(newerModel(agent('opus-9'), entry), { from: 'opus-9', to: 'opus-10', left: null })
})

test('a model that ends without a successor leads to the default one', () => {
  assert.deepEqual(newerModel(agent('opus-5'), CLAUDE), { from: 'opus-5', to: 'opus-9', left: -3 })
})

test('nothing is offered to an agent that is up to date, follows its CLI, is not the person\'s own, or cannot get the model', () => {
  assert.equal(newerModel(agent('opus-9'), CLAUDE), null)
  assert.equal(newerModel(agent(undefined), CLAUDE), null)
  assert.equal(newerModel(agent('opus-8', { source: 'builtin' }), CLAUDE), null)
  assert.equal(newerModel(agent('opus-8', { effective_harness_mode: 'isolated' }), CLAUDE), null)
  assert.equal(newerModel(agent('opus-8', { runtime: 'openai_compat' }), CLAUDE), null)
  assert.equal(newerModel(agent('sonnet-8'), CLAUDE), null)
  assert.equal(newerModel(agent('opus-8'), null), null)
})

test('the hub lists every such agent and says first that a model has ended', () => {
  const rows = newerModels([agent('opus-8'), agent('opus-9', { id: 'new' }), agent('haiku-8', { id: 'tiny' })], MODELS)
  assert.deepEqual(rows.map((row) => row.agent.id), ['fixer', 'tiny'])
  assert.deepEqual(newerModelsNotice(rows), { title: '2 agents can use a newer model', tone: 'info' })
  assert.deepEqual(newerModelsNotice(newerModels([agent('opus-8'), agent('opus-5')], MODELS)), { title: '1 agent uses a model that has ended', tone: 'warn' })
  assert.deepEqual(newerModels(null, null), [])
})

test('the lines name the models the way the menus do', () => {
  const line = (submodel, retiring) => {
    const entry = retiring === undefined ? CLAUDE : { ...CLAUDE, retiring: { [submodel]: retiring } }
    const row = { entry, ...newerModel(agent(submodel), entry) }
    return [newerModelLine(entry, row), newerModelChange(row)]
  }
  assert.deepEqual(line('opus-8'), ['Opus 9 replaces this model', 'Opus 8 → Opus 9'])
  assert.deepEqual(line('haiku-8'), ['Haiku 8 ends in 12 days', 'Haiku 8 → Haiku 9 · ends in 12 days'])
  assert.deepEqual(line('opus-8', 1), ['Opus 8 ends in 1 day', 'Opus 8 → Opus 9 · ends in 1 day'])
  assert.deepEqual(line('opus-8', 0), ['Opus 8 ends today', 'Opus 8 → Opus 9 · ends today'])
  assert.deepEqual(line('opus-5'), ['Opus 5 has ended', 'Opus 5 → Opus 9 · has ended'])
})

test('moving an agent changes its model and drops only an effort the new one does not take', () => {
  const moved = (from, to, effort) => {
    const doc = { engine: { model_id: 'claude-code', submodel: from }, harness: { effort, skills: ['a.md'] } }
    setAgentModel(doc, CLAUDE, to, 'inherit')
    return doc
  }
  assert.deepEqual(moved('opus-8', 'opus-9', 'high'), { engine: { model_id: 'claude-code', submodel: 'opus-9' }, harness: { effort: 'high', skills: ['a.md'] } })
  assert.deepEqual(moved('haiku-8', 'haiku-9', 'high'), { engine: { model_id: 'claude-code', submodel: 'haiku-9' }, harness: { skills: ['a.md'] } })
  assert.deepEqual(moved('opus-8', CLI_OWN, 'high').engine, { model_id: 'claude-code', model_source: 'cli' })
})

// 모델과 강도를 고르지 않은 에이전트의 메뉴 - 고른 적 없는 것을 고른 것처럼 보이지 않는다
const OWN = { id: 'open-acp', interface: 'cli', cli_model: 'agent-default', submodels: ['agent-default', 'flash', 'pro'], catalog: { combos: { 'agent-default': { effort_default: null }, pro: { effort_default: 'high' } } } }

test('a model nobody picked reads as the setting of the CLI that picks it, or as the default of the table', () => {
  const none = { submodel: '', effort: '' }
  assert.equal(shownModel(OWN, {}, none, ['flash', 'pro']), CLI_OWN)
  assert.equal(shownModel(OWN, { submodel: 'pro' }, { submodel: 'pro' }, ['flash', 'pro']), 'pro')
  assert.equal(shownModel(CLAUDE, {}, { submodel: 'opus-9' }, CLAUDE.submodels), 'opus-9')
  assert.equal(shownModel(CLAUDE, {}, none, CLAUDE.submodels), 'opus-9')
  assert.equal(shownModel(CLAUDE, { model_source: 'cli' }, none, CLAUDE.submodels), CLI_OWN)
  assert.equal(shownModel({ submodels: ['a', 'b'] }, {}, none, ['a', 'b']), 'a')
})

test('a program that Nabla starts with its own settings leaves no model to its CLI', () => {
  const HELD = { id: 'dsh-acp', interface: 'cli', adapter: 'acp', cli_model: 'flash', submodels: ['flash', 'pro'], default_submodel: 'flash', catalog: { auth_type: 'api_key' } }
  assert.deepEqual([OWN, CLAUDE, null, { adapter: 'acp', catalog: { auth_type: 'subscription' } }, { catalog: { auth_type: 'api_key' } }].map(followsCli), [true, true, true, true, true])
  assert.equal(followsCli(HELD), false)
  assert.equal(shownModel(HELD, { model_source: 'cli' }, { submodel: '', effort: '' }, ['flash', 'pro']), 'flash')
})

test('an effort nobody picked reads as what the model runs at', () => {
  const levels = ['low', 'high', 'max']
  assert.equal(runningEffort(OWN, { submodel: 'pro', effort: '' }, levels), 'high')
  assert.equal(runningEffort(OWN, { submodel: 'pro', effort: 'max' }, levels), 'max')
  assert.equal(runningEffort({ ...OWN, effort_vendor_default: 'max' }, { submodel: 'flash', effort: '' }, levels), 'max')
  assert.equal(runningEffort(OWN, { submodel: 'pro', effort: '' }, ['low', 'max']), 'low')       // 그 모델이 받지 않는 기본은 말하지 않는다
  assert.equal(runningEffort(null, { submodel: '', effort: '' }, []), '')
})

// API 에이전트 - 같은 키를 쓰는 행이 둘이고, 조사 전용 행의 모델은 모두 끝났다
const API_ROWS = [
  { id: 'other-api', submodels: ['far-1'], api: { format: 'openai_compat', api_key_env: 'OTHER_KEY' } },
  { id: 'maker-research', submodels: [], api: { format: 'openai_responses', api_key_env: 'MAKER_KEY', model: 'dig-1' } },
  { id: 'maker-jobs', submodels: ['job-1'], api: { format: 'openai_responses', api_key_env: 'MAKER_KEY' } },
  { id: 'maker-api', submodels: ['chat-2', 'chat-1'], submodel_efforts: { 'chat-2': ['low'], 'chat-1': [] }, api: { format: 'openai_compat', api_key_env: 'MAKER_KEY' } },
]
const [OTHER, RESEARCH, , CHAT] = API_ROWS
const digger = (more = {}) => ({ ...agent('dig-1', { runtime: 'openai_responses', engine: { model_id: 'maker-research', model: 'dig-1', submodel: 'dig-1', submodels: ['dig-1', 'dig-0'] } }), ...more })

test('an API agent picks from its own row, and from the other row of the same key when every model of its own has ended', () => {
  assert.equal(apiModelRow(digger(), RESEARCH, API_ROWS), CHAT)
  assert.equal(apiModelRow(digger({ runtime: 'openai_compat' }), OTHER, API_ROWS), OTHER)
  assert.equal(apiModelRow(digger(), RESEARCH, [RESEARCH, OTHER]), null)
  assert.equal(apiModelRow(digger(), { ...RESEARCH, api: { format: 'openai_responses' } }, API_ROWS), null)
})

test('an agent that is built in, was built in Studio, runs a CLI or has no model row has no API row to pick from', () => {
  assert.equal(apiModelRow(digger({ source: 'builtin' }), RESEARCH, API_ROWS), null)
  assert.equal(apiModelRow(digger({ schema: 2 }), RESEARCH, API_ROWS), null)
  assert.equal(apiModelRow(agent('opus-8'), CLAUDE, API_ROWS), null)
  assert.equal(apiModelRow(digger(), null, API_ROWS), null)
})

test('a new model of an API agent brings its row and format along, and drops only an effort it does not take', () => {
  const moved = (value, effort) => {
    const doc = { ...digger(), harness: { effort, skills: ['a.md'] } }
    doc.engine = { ...doc.engine }
    setApiModel(doc, CHAT, value)
    return [doc.runtime, doc.engine, doc.harness]
  }
  const engine = (name) => ({ model_id: 'maker-api', model: name, submodel: name, submodels: [name] })
  assert.deepEqual(moved('chat-2', 'low'), ['openai_compat', engine('chat-2'), { effort: 'low', skills: ['a.md'] }])
  assert.deepEqual(moved('chat-1', 'low'), ['openai_compat', engine('chat-1'), { skills: ['a.md'] }])
})
