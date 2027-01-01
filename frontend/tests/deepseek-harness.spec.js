// DeepSeek 을 처음 잇는 사람의 길(D880) - 한 줄 안에서 설치 · 키 · 켜기가 차례로 이어지고, 이미 넣은 키는 다시 묻지 않는다. 키만 있고 하네스가 없으면 이어진 것으로 보이지 않는다.
// 그 위에 지은 에이전트의 상세와, Studio 에서 새로 짓는 길도 여기서 잰다. 서버는 가짜이고 키는 시험이 정한 글이다. 설치 · 키 · 켜기의 부품은 connect-provider.spec.js 가,
// 옛 폼의 칸은 studio-agents.spec.js 가, 무엇이 준비됐는가의 판정은 tests/model/test_chat_engines_harness.py 가 잰다.
import { test, expect } from './nablaTest.js'
import { chooseWay, openCreateAgent } from './addAgent.js'
import { openAgentCard, openBaseAgent } from './agentHub.js'
import { openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'
import { openSettingsSection, pickProvider } from './frame.js'
import { FAKE_KEY, computer, inChat, install, saveKey } from './deepseekFixture.js'
import { engineRow, engineStatus, stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { ROSTER, openSettings } from './settingsConnectFixtures.js'
import { CATALOG, DSH } from './studioAgentSeeds.js'

test('a first-time person gets DeepSeek in one place: install, key, on', async ({ page }) => {
  const world = await computer(page)
  const box = await openSettings(page)
  await box.getByTestId('connect-add').click()
  const add = box.getByTestId('connect-add-pane')
  await expect(add.getByRole('region', { name: 'Coding agents' }).getByRole('button', { name: /DeepSeek/ })).toHaveText('DeepSeekChat and teams')
  await expect(add.getByTestId('connect-tile-key-DEEPSEEK_API_KEY')).toHaveCount(0)      // 같은 회사가 두 번 서지 않는다
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await install(row, world)

  // 다 깔리면 남은 일은 키 하나다. 저장하면 그 키를 확인하고 곧바로 켜진다
  await row.getByTestId('connect-sub-deepseek-action').click()
  await expect(row.getByTestId('install-card')).toHaveCount(0)
  await saveKey(row)
  await expect.poll(world.turnedOn).toEqual([{ distro: null, enabled: true }])
  expect(world.pc.checks).toBe(1)
  await expect(row.getByTestId('connect-sub-deepseek-switch')).toHaveAttribute('aria-checked', 'true')
  await expect(row.getByTestId('connect-sub-deepseek-meta')).toContainText('API key saved')
  await expect(row.getByTestId('connect-sub-deepseek-action')).toHaveCount(0)
  await expect(row.getByTestId('key-input')).toHaveCount(0)
  await expect(box.getByTestId('connect-pick-sub-deepseek')).toHaveCount(1)
  expect(world.writes.filter((w) => w.path === '/api/settings/api-keys')).toHaveLength(1)
  expect(await page.content()).not.toContain(FAKE_KEY)
})

test('with only a key it says the harness is missing, and never asks for that key again', async ({ page }) => {
  const world = await computer(page, { keySaved: true })
  const box = await openSettings(page)
  const pick = box.getByTestId('connect-pick-sub-deepseek')
  await expect(pick).toContainText('Not installed')
  await expect(box.getByTestId('connect-pick-key-DEEPSEEK_API_KEY')).toHaveCount(0)
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await expect(row.getByTestId('connect-sub-deepseek-switch')).toHaveCount(0)
  await row.getByTestId('connect-sub-deepseek-action').click()
  await install(row, world)
  const next = row.getByTestId('connect-sub-deepseek-action')
  await expect(next).toHaveText('Turn on')
  await next.click()
  await expect.poll(world.turnedOn).toEqual([{ distro: null, enabled: true }])
  await expect(row.getByTestId('connect-sub-deepseek-meta')).toContainText('API key saved')
  await expect(row.getByTestId('key-input')).toHaveCount(0)
  expect(world.writes.filter((w) => w.path === '/api/settings/api-keys')).toEqual([])
})

test('a key DeepSeek refuses stops there and can be replaced', async ({ page }) => {
  const world = await computer(page, { installed: true, accepts: false })
  const box = await openSettings(page)
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await row.getByTestId('connect-sub-deepseek-action').click()
  await saveKey(row)
  await expect(row.getByTestId('connect-key-wrong')).toContainText("DeepSeek didn't accept this key")
  expect(await row.innerText()).not.toContain('401')
  expect(world.turnedOn()).toEqual([])
  world.pc.accepts = true
  await row.getByTestId('key-replace-again').click()
  await saveKey(row)
  await expect.poll(world.turnedOn).toEqual([{ distro: null, enabled: true }])
  await expect(row.getByTestId('connect-key-wrong')).toHaveCount(0)
})

test('leaving while the key is checked turns nothing on', async ({ page }) => {
  const world = await computer(page, { installed: true })
  let answer = null
  const asked = new Promise((resolve) => { answer = resolve })
  await page.route('**/api/registry/providers/deepseek/models*', async (route) => { await asked; await route.fulfill({ json: { ok: true, models: ['deepseek-v4-pro'], error: null } }) })
  const box = await openSettings(page)
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await row.getByTestId('connect-sub-deepseek-action').click()
  await saveKey(row)
  await expect(row.getByTestId('connect-key-check')).toBeVisible()
  await pickProvider(box, 'key-OPENAI_API_KEY')
  await expect(box.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('key-input')).toBeVisible()
  answer()
  await page.waitForTimeout(300)
  await expect(box.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('key-input')).toBeVisible()
  expect(world.turnedOn()).toEqual([])
  await pickProvider(box, 'sub-deepseek')
  await expect(box.getByTestId('connect-sub-deepseek-action')).toHaveText('Turn on')
})

test('an agent whose key is gone says so and asks for the key, not for a sign-in', async ({ page }) => {
  await computer(page, { added: true })
  const box = await openSettings(page)
  await expect(box.getByTestId('connect-pick-sub-deepseek')).toContainText('Key missing')
  await pickProvider(box, 'sub-deepseek')
  const row = box.getByTestId('connect-sub-deepseek')
  await expect(row.getByTestId('connect-sub-deepseek-action')).toHaveText('Add key')
  await row.getByTestId('connect-sub-deepseek-action').click()
  await saveKey(row)
  await expect(page.getByText('Saved the DeepSeek key')).toBeVisible()
  await expect(row.getByTestId('connect-sub-deepseek-meta')).toContainText('API key saved')
})

for (const [name, stuck] of [
  ['Nabla knows it cannot start', (why) => inChat({}, { code: 'cannot_start', message: why })],
  ['the engine tried to start it', (why) => inChat({ status: 'warning', message: why })],
]) {
  test(`DeepSeek says why it does not start, and is tried again: ${name}`, async ({ page }) => {
    await computer(page, { added: true, keySaved: true })
    const why = 'DeepSeek needs Node.js 26.13.1 or later.'
    let doc = stuck(why)
    let fresh = 0
    await page.route((url) => url.pathname === '/api/engine/status', (route) => route.fulfill({ json: engineStatus() }))
    await page.route((url) => url.pathname === '/api/engine/engines', (route) => route.fulfill({ json: doc }))
    await page.route('**/api/registry/roster/deepseek/status?fresh=1', (route) => { fresh += 1; doc = inChat({ status: 'unknown' }); return route.fallback() })
    const box = await openSettings(page)
    await expect(box.getByTestId('connect-pick-sub-deepseek')).toContainText("Can't start")
    await pickProvider(box, 'sub-deepseek')
    const problem = box.getByTestId('connect-sub-deepseek-problem')
    await expect(problem).toContainText(why)
    expect(fresh).toBe(0)
    await problem.getByRole('button', { name: 'Check again' }).click()
    await expect(problem).toHaveCount(0)                                               // 다시 해 보는 동안에는 앞의 까닭을 말하지 않는다
    expect(fresh).toBe(1)
    doc = stuck(why)
    await expect(problem).toContainText(why)                                           // 화면이 스스로 다시 읽어 그 결과를 말한다
    expect(fresh).toBe(1)
  })
}

test('Settings › API keys leads a saved DeepSeek key on to Chat', async ({ page }) => {
  await computer(page)
  const pane = await openSettings(page, 'keys')
  await pane.getByTestId('connect-key-DEEPSEEK_API_KEY-pill').click()
  const key = pane.getByTestId('connect-key-DEEPSEEK_API_KEY')
  await saveKey(key)
  await expect(key.getByTestId('connect-api-key-next')).toBeVisible()
  await key.getByTestId('key-use-in-chat').click()
  const box = page.getByTestId('agent-hub-setup')
  await expect(box.getByTestId('connect-pick-sub-deepseek')).toHaveAttribute('aria-current', 'true')
  await expect(box.getByTestId('connect-sub-deepseek-action')).toHaveText('Install')
})

// ── 그 위에 지은 에이전트의 상세 - 고르지 않은 모델과 강도는 정말 도는 것으로 읽히고, Nabla 가 정한 권한을 지키는 편에게 제 권한으로 돈다고 말하지 않는다
const FLASH = 'deepseek-official/deepseek-flash'
const PRO = 'deepseek-official/deepseek-v4-pro'
const MODEL = { id: 'dsh-acp', name: 'DeepSeek', interface: 'cli', adapter: 'acp', acp: { args: ['--profile', 'acp'], family: 'dsh' }, cli_model: FLASH, default_submodel: FLASH, default_effort: 'high', available: true, retiring: {}, submodels: [FLASH, PRO], efforts: [],
  submodel_labels: { [FLASH]: 'DeepSeek V4.1 Flash', [PRO]: 'DeepSeek V4 Pro' }, submodel_efforts: { [FLASH]: ['low', 'high', 'max'], [PRO]: ['low', 'high', 'max'] },
  catalog: { auth_type: 'api_key', metered: true, endpoint_unverified: [], combos: { [FLASH]: { effort_default: 'high' }, [PRO]: { effort_default: 'high' } } } }
const BASE = { id: 'deepseek', name: 'DeepSeek', harness_id: 'dsh', harness_name: 'DeepSeek Harness', agent_class: 'base', runtime: 'cli', source: 'user', effective_harness_mode: 'inherit',
  engine: { command: 'dsh', model_id: 'dsh-acp' }, capabilities: { permission: 'enforced' }, provenance: { source: 'harness-catalog', made_as: 'base' } }
const made = (id, name, submodel) => ({ ...BASE, id, name, agent_class: 'custom', specialized: true, engine: { model_id: 'dsh-acp', ...(submodel && { submodel }) }, provenance: { source: 'form', made_as: 'custom' } })
const HUB = [BASE, made('folder_helper', 'Folder helper'), made('bug_finder', 'Bug finder', PRO)]
const READY = { installed: true, logged_in: true, key: 'not_needed', readiness: { state: 'ready', reason: 'Ready: it starts in Chat with your API key', source: 'engine', at: null } }

/** Agent Hub 를 연 PC - DeepSeek 위의 에이전트 둘이 있고, 로스터 · 상태 · 엔진의 목록은 메모리에 있다 */
async function hub(page) {
  await stubAgentsTab(page, { roster: HUB, models: [MODEL], statuses: () => READY })
  await stubEngineChat(page)
  await stubEngineAgents(page, { agents: HUB.slice(1).map((agent) => engineRow(agent.id, agent.name, {
    baseDriver: 'acpRegistry', harness: 'dsh', baseAgentId: 'deepseek', baseAgentName: 'DeepSeek', enabled: true, runtimeModeCeiling: 'auto-accept-edits', permissionCeiling: 'edits',
    model: agent.engine.submodel ?? null })) })
  const saved = []
  await page.route('**/api/registry/roster', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: HUB })
    saved.push(route.request().postDataJSON().engine)
    return route.fulfill({ json: route.request().postDataJSON() })
  })
  await page.route(/\/api\/registry\/roster\/(deepseek|folder_helper|bug_finder)$/, (route) => route.fulfill({ json: HUB.find(({ id }) => route.request().url().endsWith(`/${id}`)) }))
  await openAgents(page)
  return saved
}
const model = (page) => page.getByTestId('agent-default-model')
const effort = (page) => page.getByTestId('agent-default-effort')
const picked = (select) => select.locator('option:checked')

test('an agent on DeepSeek without a model of its own shows the one it runs on, and picking one saves it', async ({ page }) => {
  const saved = await hub(page)
  await openAgentCard(page, 'folder_helper')
  await expect(page.getByTestId('agent-detail-status')).toContainText('Ready')
  await expect(picked(model(page))).toHaveText('DeepSeek V4.1 Flash')
  await expect(picked(effort(page))).toHaveText('High')
  await expect(model(page).locator('option')).toHaveText(['DeepSeek V4.1 Flash', 'DeepSeek V4 Pro'])        // Nabla 가 제 설정으로 띄우므로 "CLI 의 설정"은 없다
  await model(page).selectOption(PRO)
  await expect.poll(() => saved).toEqual([{ model_id: 'dsh-acp', submodel: PRO }])
  await expect(picked(effort(page))).toHaveText('High')
})

test('an effort nobody picked reads as what the model runs at, and Nabla holds the permission', async ({ page }) => {
  await hub(page)
  await openAgentCard(page, 'bug_finder')
  await expect(picked(model(page))).toHaveText('DeepSeek V4 Pro')
  await expect(picked(effort(page))).toHaveText('High')
  await expect(page.getByTestId('agent-engine')).toContainText('Highest permission')
  await expect(page.getByTestId('agent-permission-note')).toHaveCount(0)
  const details = await openAdvanced(page, 'agent-technical-details')
  await expect(details).toContainText('enforced')
  await expect(details).not.toContainText('Nabla’s dial')
  await expect(details).not.toContainText('Headless argv')
})

test('it is paid per token on your key, and offers no connection test the cost check would refuse', async ({ page }) => {
  await hub(page)
  await openAgentCard(page, 'bug_finder')
  const connection = await openAdvanced(page, 'agent-connection')
  await expect(connection.getByTestId('catalog-billing')).toHaveText('Pay per token')
  await expect(page.getByTestId('agent-last-test')).toHaveCount(0)
  await page.getByTestId('agent-detail-more').click()
  await expect(page.getByTestId('agent-detail-remove')).toBeVisible()
  await expect(page.getByTestId('agent-detail-test')).toHaveCount(0)
})

test('the page of DeepSeek itself offers its model for teams, and no permission of its own', async ({ page }) => {
  const saved = await hub(page)
  await openBaseAgent(page, 'deepseek')
  await expect(page.getByRole('heading', { level: 1, name: 'DeepSeek', exact: true })).toBeVisible()
  await expect(page.getByTestId('agent-system-prompt')).toBeVisible()
  await expect(page.getByTestId('agent-permission-note')).toHaveCount(0)
  await expect(picked(model(page))).toHaveText('DeepSeek V4.1 Flash')
  await model(page).selectOption(PRO)
  await expect.poll(() => saved).toEqual([{ command: 'dsh', model_id: 'dsh-acp', submodel: PRO }])
})

test('Settings › Spend measures each DeepSeek model once, with the size its documents give', async ({ page }) => {
  await hub(page)
  const size = { tokens: 1_048_576, source_url: 'https://api-docs.deepseek.com/quick_start/pricing', read_on: '2026-12-28' }
  const cost = { mode: 'measure', pair: { agent_id: 'deepseek', harness: 'dsh-acp', model: FLASH, effort: null }, request: { prompt: 'Write a long essay', output_cap: 16, cap_field: 'max_tokens' },
    estimate_usd_milli: 1, reservation_usd_milli: 1260, remaining_usd_milli: 5000, daily: { cap_usd: 5 }, can_press: true, needs_context_window: false, context_window: size }
  const measured = new Set([PRO])
  const sent = []
  const saves = []
  const billing = { class: 'metered', basis: 'catalog' }
  await page.route('**/api/spend/agents', (route) => route.fulfill({ json: { agents: HUB.map(({ id, name }) => ({ agent_id: id, name, billing, declared: null, harness: 'dsh-acp', ask: null,
    measure: id === 'deepseek' ? [FLASH, PRO].map((one) => ({ model: one, name: MODEL.submodel_labels[one], measured: measured.has(one) })) : [] })) } }))
  await page.route('**/api/registry/models/probe', (route) => {
    sent.push(route.request().postDataJSON())
    return route.fulfill({ json: sent.at(-1)._spend?.confirm
      ? { ok: false, stage: 'measure', error: 'finish_reason: max_tokens', text: '', seconds: 0.9, cost: { spent_usd_milli: 1 },
        measurement: { id: 'dsmeasurement', inconclusive: '', finish_reason: 'max_tokens', candidate: { pair: { harness: 'dsh-acp', model: FLASH, effort: '*' }, result: 'capped' } } }
      : { ok: false, stage: 'cost', code: 'needs_cost_approval', cost } })
  })
  await page.route('**/api/spend/bounds', (route) => {
    saves.push(route.request().postDataJSON())
    measured.add(FLASH)
    return route.fulfill({ json: { harness: 'dsh-acp', model: FLASH, cap_field: 'max_tokens', output_cap: 16, replaced: false } })
  })

  const pane = await openSettingsSection(page, 'spend')
  const rows = pane.getByTestId('spend-measure-row')
  await expect(rows).toHaveText([/DeepSeek V4\.1 Flash.*Measure cap/, /DeepSeek V4 Pro.*Measured/])      // 이미 잰 모델에는 단추가 없고, 그 위에 지은 에이전트는 따로 서지 않는다
  await pane.getByRole('button', { name: 'Measure cap of DeepSeek V4.1 Flash' }).click()
  const win = page.getByTestId('probe-cost-window')
  await expect(win.getByTestId('probe-cost-pair')).toHaveText('DeepSeek V4.1 Flash')
  await expect(win.getByTestId('probe-window-tokens')).toHaveValue('1048576')
  await expect(win.getByTestId('probe-window-url')).toHaveValue(size.source_url)
  await expect(win.getByTestId('probe-context-window')).toContainText("From the vendor's documentation.")
  expect(sent).toHaveLength(1)
  expect(sent[0]).toMatchObject({ id: 'dsh-acp', cli_model: FLASH })
  expect(sent[0]).not.toHaveProperty('_spend')                                                 // 창을 여는 것으로는 아무것도 나가지 않는다
  await win.getByTestId('probe-cost-run').click()
  await win.getByTestId('probe-save').click()
  await expect(win.getByTestId('probe-saved')).toBeVisible()
  expect(sent.slice(1).map((body) => body._spend)).toEqual([{ confirm: true, reservation_usd_milli: 1260, context_window: size }])
  expect(saves).toEqual([{ measurement: 'dsmeasurement' }])
  await win.getByTestId('probe-cost-done').click()
  await expect(rows).toHaveText([/DeepSeek V4\.1 Flash.*Measured/, /DeepSeek V4 Pro.*Measured/])
  await expect(pane.getByTestId('spend-measure-open')).toHaveCount(0)
})

// ── Studio › Agents 에서 새로 짓는 길 - 다른 공급자와 같은 New agent 창이 짓고, 아직 잇지 않은 PC 에서는 잇는 창이 먼저다. 옛 폼은 저장된 편을 고칠 때만 선다
const FOUND = { id: 'dsh', name: 'DeepSeek', also: ['DeepSeek Harness'], worksIn: 'chat', personOnly: true, agentId: null, connected: false }
const OLD = { id: 'coder', name: 'Coder', harness_id: 'dsh', harness_name: 'DeepSeek Harness', runtime: 'dsh', source: 'user', agent_class: 'base', specialized: true, enabled: true, description: 'Finds bugs',
  base_version: 'v1', provenance: { source: 'form', origin: 'dsh headless' }, engine: { command: 'dsh', model_id: 'coder' } }

/** Studio › Agents 를 연 그 PC(deepseekFixture.js) - `world.posts` 에 만들기 요청이 남고, 만든 편은 로스터와 엔진의 목록에 선다 */
async function studio(page, facts = {}, { old = false } = {}) {
  const world = await computer(page, facts)
  world.posts = []
  const rowsMade = () => world.posts.map((body, at) => ({ id: `made_${at}`, name: body.name, harness_id: 'dsh', harness_name: 'DeepSeek Harness', agent_class: 'custom', specialized: true, runtime: 'cli', enabled: true,
    source: 'user', description: body.description, effective_harness_mode: 'inherit', engine: { model_id: 'dsh-acp', submodel: body.model }, provenance: { source: 'chat', made_as: 'custom' } }))
  const rows = () => rowsMade().map((agent, at) => engineRow(agent.id, agent.name, { baseDriver: 'acpRegistry', harness: 'dsh', baseAgentId: 'deepseek', baseAgentName: 'DeepSeek', enabled: true,
    model: world.posts[at].model, modelLabel: 'DeepSeek V4 Pro' }))
  await stubAgentsTab(page, { roster: [], models: [MODEL], statuses: (id) => world.state.statuses[id] })
  await stubEngineChat(page)
  const answer = (path, reply) => page.route((url) => url.pathname === path, reply)
  await answer('/api/registry/roster', (route) => route.fulfill({ json: [...ROSTER, ...(world.pc.added ? [BASE] : []), ...(old ? [OLD] : []), ...rowsMade()] }))
  await answer('/api/engine/engines', (route) => route.fulfill({ json: inChat() }))
  await answer('/api/engine/agents', (route) => {
    if (route.request().method() === 'POST') {
      world.posts.push(route.request().postDataJSON())
      return route.fulfill({ status: 201, json: rows().at(-1) })
    }
    const { added } = world.pc
    return route.fulfill({ json: { revision: 'r1', agents: rows(), installed: [], connectable: [{ ...FOUND, agentId: added ? 'deepseek' : null, connected: added }] } })
  })
  await answer('/api/registry/studio-harnesses/catalog', (route) => route.fulfill({ json: { ...CATALOG, harnesses: CATALOG.harnesses.map((one) => (one.id === 'dsh' ? { ...one, installed: world.pc.installed } : one)) } }))
  await answer('/api/registry/harness/catalog', (route) => route.fulfill({ json: DSH }))
  await answer('/api/registry/studio-harnesses/coder', (route) => route.fulfill({ json: { id: 'coder', name: 'Coder', harness: 'dsh', description: 'Finds bugs', instructions: 'Read the whole diff first.',
    knowledge: { soul: null, skills: [], rubric: null }, base_version: 'v1', artifact_preview: null, patch: null,
    settings: { preset: '', provider: 'deepseek-official', model: 'deepseek-flash', permission: 'read-only', plugins: {}, mcp: [], api_key_env: 'DEEPSEEK_API_KEY' } } }))
  await openAgents(page)
  return world
}
const library = async (page) => {
  await page.getByTestId('agent-hub-studio').click()
  await page.getByTestId('studio-view-agents').click()
}
const maker = (page) => page.getByTestId('specialized-agent-form')
const connecting = (page) => page.getByTestId('connect-provider')
const ask = (page) => page.getByTestId('ask-box')

test('the DeepSeek card of Advanced agent setup opens the New agent window with DeepSeek chosen, and the agent stands in the list', async ({ page }) => {
  const world = await studio(page, { added: true, keySaved: true })
  await chooseWay(await openCreateAgent(page), 'dsh')
  const form = maker(page)
  await expect(form.getByTestId('specialized-base')).toContainText('DeepSeek')
  await expect(page.getByTestId('agent-editor')).toHaveCount(0)
  // `agent-default` 는 고를 모델이 아니다 - 고르지 않은 것이 그것이다
  await expect(form.getByTestId('specialized-model').locator('option')).toHaveText(['Default', 'DeepSeek V4.1 Flash', 'DeepSeek V4 Pro'])
  await form.getByTestId('specialized-model').selectOption({ label: 'DeepSeek V4 Pro' })
  await form.getByTestId('specialized-name').fill('Bug finder')
  await form.getByTestId('specialized-soul').fill('You find bugs.')
  await form.getByText('More options').click()
  await expect(form.getByTestId('specialized-ceiling')).toBeVisible()
  await expect(form.getByTestId('specialized-delegatable')).toHaveCount(0)                          // 사람과의 대화에서만 도는 편에는 다른 에이전트가 일을 넘길 수 없다
  await form.getByTestId('specialized-create').click()
  await expect(page.getByTestId('toast')).toContainText('Agent created')
  await expect(form).toHaveCount(0)
  expect(world.posts).toHaveLength(1)
  expect(world.posts[0]).toMatchObject({ baseAgent: 'deepseek', model: 'deepseek-official/deepseek-v4-pro', name: 'Bug finder', instructions: 'You find bugs.', permissionCeiling: 'plan' })
  expect(world.posts[0]).not.toHaveProperty('delegatable')
  await expect(page.locator('[data-testid="studio-agents-row"][data-id="made_0"]')).toBeVisible()
  await expect(page.getByTestId('agent-engine-enabled')).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByTestId('agent-engine-delegatable')).toHaveCount(0)
})

test('on a computer without DeepSeek the connect window comes first, and nothing installs before the person has seen the command', async ({ page }) => {
  const world = await studio(page)
  await library(page)
  await page.getByRole('region', { name: 'Not installed' }).getByTestId('harness-pick-dsh').click()
  await expect(connecting(page).getByRole('heading', { name: 'Connect DeepSeek' })).toBeVisible()
  await install(connecting(page), world)
  await saveKey(connecting(page))
  await expect(maker(page).getByTestId('specialized-base')).toContainText('DeepSeek')
  await expect(connecting(page)).toHaveCount(0)
  expect(world.turnedOn()).toEqual([{ distro: null, enabled: true }])
  // 만들지 않고 닫아도 이은 것은 남는다
  await maker(page).getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.getByTestId('harness-picker').getByTestId('harness-pick-dsh')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Not installed' }).getByTestId('harness-pick-dsh')).toHaveCount(0)
})

test('what was typed in another form comes along, and stays when the connect window is closed', async ({ page }) => {
  const world = await studio(page, { installed: true })
  await library(page)
  await page.getByTestId('harness-pick-claude').click()
  const claude = page.locator('[data-testid="agent-editor"][data-harness="claude"]')
  await claude.getByLabel('Agent name').fill('Release helper')
  await claude.getByTestId('agent-instructions').fill('Write the notes.')
  const backToPicker = () => claude.getByRole('button', { name: 'Runs on Claude Code' }).click()
  await backToPicker()
  await page.getByTestId('harness-pick-dsh').click()
  await connecting(page).getByRole('button', { name: 'Close', exact: true }).click()
  await page.getByTestId('harness-pick-claude').click()
  await expect(claude.getByLabel('Agent name')).toHaveValue('Release helper')
  await backToPicker()
  await page.getByTestId('harness-pick-dsh').click()
  await saveKey(connecting(page))
  await expect(maker(page).getByTestId('specialized-name')).toHaveValue('Release helper')
  await expect(maker(page).getByTestId('specialized-soul')).toHaveValue('Write the notes.')
  await expect(maker(page).getByTestId('specialized-base')).toContainText('DeepSeek')
  // 버리겠다고 한 글은 고르는 화면에도 남지 않는다
  await maker(page).getByRole('button', { name: 'Cancel', exact: true }).click()
  await ask(page).getByRole('button', { name: 'Discard', exact: true }).click()
  await page.getByTestId('harness-pick-claude').click()
  await expect(claude.getByLabel('Agent name')).toHaveValue('')
  expect(world.posts).toEqual([])
})

test('an agent of the old form can still be edited, and is made again in the window with its own words', async ({ page }) => {
  const world = await studio(page, { added: true, keySaved: true }, { old: true })
  await library(page)
  const editor = page.locator('[data-testid="agent-editor"][data-harness="dsh"]')
  await expect(editor.getByTestId('agent-old-form')).toContainText('Make it again to use it in Chat')
  await expect(editor.getByTestId('agent-permission')).toHaveValue('read-only')
  await expect(editor.getByTestId('agent-harness-change')).toHaveCount(0)
  await editor.getByTestId('agent-remake').click()
  await expect(maker(page).getByTestId('specialized-name')).toHaveValue('Coder')
  await expect(maker(page).getByTestId('specialized-soul')).toHaveValue('Read the whole diff first.')
  await maker(page).getByTestId('specialized-create').click()
  await expect(page.locator('[data-testid="studio-agents-row"][data-id="made_0"]')).toBeVisible()
  await expect(page.locator('[data-testid="studio-agents-row"][data-id="coder"]')).toBeVisible()      // 옛 편은 사람이 지울 때까지 남는다
  expect(world.posts[0]).toMatchObject({ baseAgent: 'deepseek', name: 'Coder', description: 'Finds bugs', instructions: 'Read the whole diff first.' })
})

test('a server that cannot be read says so where the window would stand', async ({ page }) => {
  await studio(page, { added: true, keySaved: true })
  await library(page)
  await page.route((url) => url.pathname === '/api/engine/agents', (route) => route.fulfill({ status: 500, json: { detail: 'down' } }))
  await page.getByTestId('harness-pick-dsh').click()
  await expect(page.getByText("Couldn't open DeepSeek")).toBeVisible()
  await expect(maker(page)).toHaveCount(0)
  await page.unroute((url) => url.pathname === '/api/engine/agents')
})
