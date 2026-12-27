// 새 모델을 권하는 두 자리 - Agent Hub 의 안내와 고르는 창, 에이전트 상세의 Model 칸에 서는 줄(NewerModels.jsx). 무엇을 권하는지의 판정은 agent-model.test.mjs 가 재고,
// 여기서는 사람이 누르는 길을 잰다: 고른 에이전트만 저장되고, 닫은 안내는 다시 서지 않고, 상세의 줄은 누르면 모델을 바꾸고 사라진다. 상세에서 고른 모델이 저장을
// 기다리지 않고 보이는 것도 여기서 잰다. 끝난 모델의 API 에이전트는 키보다 그 끝을 먼저 듣고 같은 키의 모델로 옮긴다. 로스터는 메모리에 있다.
import { test, expect } from './nablaTest.js'
import { openAgentCard } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'

const MODELS = [{ id: 'claude-code', interface: 'cli', available: true, submodels: ['opus-9', 'haiku-9'], default_submodel: 'opus-9', default_effort: 'high', efforts: ['low', 'high'],
  submodel_labels: { 'opus-8': 'Opus 8', 'opus-9': 'Opus 9', 'haiku-8': 'Haiku 8', 'haiku-9': 'Haiku 9' }, superseded_by: { 'opus-8': 'opus-9', 'haiku-8': 'haiku-9' }, retiring: {} }]
const agent = (id, name, submodel) => ({ id, name, harness_id: 'claude', harness_name: 'Claude Code', runtime: 'cli', source: 'user', agent_class: 'custom', effective_harness_mode: 'inherit',
  engine: { command: 'claude', model_id: 'claude-code', submodel }, harness: { effort: 'high' }, provenance: { source: 'form', made_as: 'custom' } })

const READY = { installed: true, logged_in: true, key: 'not_needed', readiness: { state: 'ready', reason: 'Signed in', source: 'login', at: null } }

async function openHub(page, { more = [], models = MODELS, statuses = () => READY } = {}) {
  const roster = [agent('fixer', 'Bug Fixer', 'opus-8'), agent('writer', 'Release Writer', 'haiku-8'), agent('reader', 'Doc Reader', 'opus-9'), ...more]
  await stubAgentsTab(page, { roster, models, statuses })
  const saved = []
  await page.route('**/api/registry/roster', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: roster })
    const doc = route.request().postDataJSON()
    saved.push([doc.id, doc.engine.submodel, doc.harness.effort])
    roster[roster.findIndex(({ id }) => id === doc.id)] = doc
    return route.fulfill({ json: doc })
  })
  await page.route(/\/api\/registry\/roster\/(fixer|writer|reader|digger)$/, (route) => route.fulfill({ json: roster.find(({ id }) => route.request().url().endsWith(`/${id}`)) }))
  await openAgents(page)
  return saved
}
const notice = (page) => page.getByTestId('agent-hub-newer-models')

test('the hub offers the agents on an older model a newer one and changes only the ones that stay picked', async ({ page }) => {
  const saved = await openHub(page)
  await expect(notice(page)).toContainText('2 agents can use a newer model')
  await page.getByTestId('agent-hub-newer-models-review').click()
  const rows = page.getByTestId('newer-models-dialog').getByTestId('newer-model')
  await expect(rows).toHaveText(['Bug FixerOpus 8 → Opus 9', 'Release WriterHaiku 8 → Haiku 9'])
  await rows.nth(1).getByRole('checkbox').uncheck()
  await page.getByTestId('newer-models-update').click()
  await expect(page.getByTestId('newer-models-dialog')).toHaveCount(0)
  expect(saved).toEqual([['fixer', 'opus-9', 'high']])
  await expect(page.getByText('1 agent updated')).toBeVisible()

  // 남은 하나를 그대로 두기로 했으면 안내를 닫는다 - 다시 열어도 같은 것을 권하지 않는다
  await expect(notice(page)).toContainText('1 agent can use a newer model')
  await notice(page).getByRole('button', { name: 'Dismiss' }).click()
  await expect(notice(page)).toHaveCount(0)
  await openAgents(page)
  await expect(page.getByTestId('agent-open-writer')).toBeVisible()
  await expect(notice(page)).toHaveCount(0)
})

test("an agent's page changes its model in place", async ({ page }) => {
  const saved = await openHub(page)
  await openAgentCard(page, 'fixer')
  const row = page.getByTestId('agent-newer-model')
  await expect(row).toContainText('Opus 9 replaces this model')
  await row.getByRole('button', { name: 'Use it' }).click()
  await expect(row).toHaveCount(0)
  await expect(page.getByTestId('agent-default-model')).toHaveValue('opus-9')
  await expect.poll(() => saved).toEqual([['fixer', 'opus-9', 'high']])
})

test('a picked model shows while it is being saved, and the old one comes back when it cannot be', async ({ page }) => {
  await openHub(page)
  await openAgentCard(page, 'reader')
  const model = page.getByTestId('agent-default-model')
  let refuse
  await page.route('**/api/registry/roster', async (route) => {
    if (route.request().method() === 'GET') return route.fallback()
    await new Promise((resolve) => { refuse = resolve })
    return route.fulfill({ status: 500, json: { detail: 'The file is in use' } })
  })
  await model.selectOption('haiku-9')
  await expect.poll(() => typeof refuse).toBe('function')
  await expect(model).toHaveValue('haiku-9')
  refuse()
  await expect(model).toHaveValue('opus-9')
})

test('an agent on the current model is offered nothing', async ({ page }) => {
  await openHub(page)
  await openAgentCard(page, 'reader')
  await expect(page.getByTestId('agent-default-model')).toHaveValue('opus-9')
  await expect(page.getByTestId('agent-newer-model')).toHaveCount(0)
})

test('an agent whose model has ended hears that before a missing key, and picks another model on its page', async ({ page }) => {
  const api = (format, model) => ({ format, model, api_key_env: 'MAKER_KEY', base_url: 'https://models.example.test/v1' })
  const models = [...MODELS, { id: 'maker-research', interface: 'api', available: false, submodels: [], retire_after: { 'dig-1': '2026-07-23' }, submodel_labels: { 'dig-1': 'Dig 1' }, api: api('openai_responses', 'dig-1') },
    { id: 'maker-api', interface: 'api', available: true, submodels: ['chat-2', 'chat-1'], efforts: ['low', 'high'], submodel_labels: { 'chat-2': 'Chat 2', 'chat-1': 'Chat 1' }, api: api('openai_compat', 'chat-2') }]
  const digger = { ...agent('digger', 'Paper Digger'), harness_id: 'api', harness_name: 'API', runtime: 'openai_responses', auth: { api_key_env: 'MAKER_KEY' }, harness: {}, engine: { model_id: 'maker-research', model: 'dig-1', submodel: 'dig-1' } }
  let moved = null
  const why = "This agent's model, dig-1, ended on 2026-07-23."
  const status = (ended) => ({ installed: null, logged_in: null, key: 'missing', key_name: 'MAKER_KEY',
    readiness: ended ? { state: 'offline', source: 'model', reason_code: 'model_ended', reason: why, at: null } : { state: 'offline', source: 'key', reason: 'API key missing (MAKER_KEY)', at: null } })
  await openHub(page, { more: [digger], models, statuses: (id) => (id === 'digger' ? status(!moved) : READY) })
  await page.route('**/api/registry/roster', (route) => {
    if (route.request().method() === 'POST') moved = route.request().postDataJSON()
    return route.fallback()
  })
  await openAgentCard(page, 'digger')
  const detail = page.getByTestId('agent-detail')
  await expect(page.getByTestId('agent-detail-status')).toHaveText('Model ended')
  await expect(detail).toContainText(why)
  await expect(page.getByTestId('agent-key-add')).toHaveCount(0)

  const model = page.getByTestId('agent-default-model')
  await expect(model.locator('option')).toHaveText(['Dig 1', 'Chat 2', 'Chat 1'])
  await page.getByTestId('agent-model-choose').click()
  await expect(model).toBeFocused()
  await model.selectOption('chat-1')
  await expect.poll(() => [moved?.runtime, moved?.engine]).toEqual(['openai_compat', { model_id: 'maker-api', model: 'chat-1', submodel: 'chat-1', submodels: ['chat-1'] }])
  await expect(model.locator('option')).toHaveText(['Chat 2', 'Chat 1'])
  await expect(page.getByTestId('agent-key-add')).toBeVisible()                  // 이제 키가 남은 일이다
  // 고르지 않은 강도를 첫 단계로 보이지 않는다
  const effort = page.getByTestId('agent-default-effort')
  await expect(effort.locator('option:checked')).toHaveText("Model's own setting")
  await effort.selectOption('high')
  await expect.poll(() => moved.harness.effort).toBe('high')
  await effort.selectOption('')
  await expect.poll(() => 'effort' in moved.harness).toBe(false)
})
