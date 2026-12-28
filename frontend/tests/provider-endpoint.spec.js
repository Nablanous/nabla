// Agents › Create agent › Provider endpoint (D487) - 하네스를 다른 제공자의 API 끝점에 향하게 하는 등록 폼.
//
// 앞 묶음은 서버를 가짜로 답한다(상태를 가진 스텁) - 폼이 키 **값**을 한 글자도 보내지 않고 변수 **이름**만 보내는지, 값처럼 보이는 글자를 서버에 가기 전에
// 막는지, 서버의 거절 사유를 그대로 보이는지, 지우기 흐름이 맞는지를 잰다. 뒤 묶음은 격리 mock 인스턴스(NABLA_MOCK_E2E=1)의 진짜 서버로 등록 → 목록 → 삭제를 끝까지
// 돌려, 저장된 것이 이름뿐이고 응답 어디에도 값이 없으며 로스터 에이전트가 같이 생기고 지워지는 것을 본다.
import { test, expect } from './nablaTest.js'
import { authHeaders } from './auth.js'
import { openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'
import { chooseWay, openCreateAgent } from './addAgent.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const SECRET_LOOKING = 'sk-fake-abcdefghijklmnopqrstuvwxyz0123'

const BASE_CATALOG = {
  schema: 1, updated: '2026-10-20', efforts: ['none', 'low', 'medium', 'high'], problems: [],
  // 서버(`model_catalog.flat_view`)가 싣는 규칙표의 부분집합 - 화면은 이 표로 키 변수 이름과 제공자 호스트를 미리 판정한다
  key_name_rules: { prefixes: ['ANTHROPIC_', 'CLAUDE_', 'AWS_', 'GITHUB_', 'NABLA_', 'NOTIFY_'], names: ['PATH', 'HOME', 'KUBECONFIG'], python: true },
  key_hosts: { DEEPSEEK_API_KEY: ['api.deepseek.com'], OPENAI_API_KEY: ['api.openai.com'] },
  harnesses: [{
    id: 'claude-code', label: 'Claude Code', command: 'claude', endpoints: ['anthropic-subscription', 'deepseek-anthropic'],
    custom_endpoints: true, protocols: ['anthropic'], permissions: null,
    rows: { 'claude-code': 'anthropic-subscription', 'claude-code-deepseek-anthropic': 'deepseek-anthropic' },
  }],
  endpoints: [
    { id: 'anthropic-subscription', label: 'Anthropic (subscription)', vendor: 'anthropic', protocol: 'native', base_url: null, api_key_env: null,
      key_set: null, auth_type: 'subscription', metered: false, unattended_ok: false, origin: 'builtin', unverified: [], sources: [], verified: '2026-10-20' },
    { id: 'deepseek-anthropic', label: 'DeepSeek API (Anthropic format)', vendor: 'deepseek', protocol: 'anthropic', base_url: 'https://api.deepseek.com/anthropic',
      api_key_env: 'DEEPSEEK_API_KEY', key_set: false, auth_type: 'api_key', metered: true, unattended_ok: true, origin: 'builtin', unverified: [], sources: [], verified: '2026-10-20' },
  ],
  combos: [
    { harness: 'claude-code', endpoint: 'deepseek-anthropic', model: 'deepseek-flash' },
    { harness: 'claude-code', endpoint: 'deepseek-anthropic', model: 'deepseek-v4-pro' },
  ],
}

/** 상태를 가진 가짜 서버 - POST 가 끝점을 더하고 DELETE 가 지운다. 본문을 `calls` 에 남긴다. `keySet` 은 그 키 변수가 서버에 이미 있는가다. */
async function stubServer(page, { rejectWith = null, keySet = false } = {}) {
  const calls = { posts: [], deletes: [] }
  const added = []
  await page.route('**/api/**', (route) => route.fulfill({ status: 404, json: { detail: 'Not stubbed' } }))
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { authenticated: true, via: 'session' } }))
  await stubAgentsTab(page, { roster: [] })
  await page.route('**/api/settings', (route) => route.fulfill({ json: {} }))
  const view = () => ({
    ...BASE_CATALOG,
    endpoints: [...BASE_CATALOG.endpoints, ...added.map((e) => e.endpoint)],
    combos: [...BASE_CATALOG.combos, ...added.flatMap((e) => e.combos)],
    harnesses: [{ ...BASE_CATALOG.harnesses[0], rows: { ...BASE_CATALOG.harnesses[0].rows, ...Object.fromEntries(added.map((e) => [e.row, e.endpoint.id])) } }],
  })
  await page.route('**/api/registry/model-catalog', (route) => route.fulfill({ json: view() }))
  await page.route('**/api/registry/model-catalog/endpoints', (route) => {
    const body = route.request().postDataJSON()
    calls.posts.push(body)
    if (rejectWith) return route.fulfill({ status: 400, json: { detail: rejectWith } })
    const keyName = body.api_key_env || null
    const same = added.findIndex((e) => e.endpoint.id === body.id)
    if (same >= 0) added.splice(same, 1)                                                      // 내 끝점의 id 는 교체다
    added.push({
      row: `${body.harness}-${body.id}`,
      endpoint: { id: body.id, label: body.label, vendor: null, protocol: 'anthropic', base_url: body.base_url, api_key_env: keyName,
                  key_set: keyName ? keySet : null, auth_type: keyName ? 'api_key' : 'none', metered: !!keyName, unattended_ok: true, origin: 'user', unverified: [], sources: [], verified: null },
      combos: body.models.map((m) => ({ harness: body.harness, endpoint: body.id, model: m.model })),
    })
    return route.fulfill({ json: { endpoint: { id: body.id }, row: `${body.harness}-${body.id}`, models: body.models.map((m) => m.model), agent: `${body.harness}-${body.id}` } })
  })
  await page.route('**/api/registry/model-catalog/endpoints/*', (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-1))
    calls.deletes.push(id)
    const at = added.findIndex((e) => e.endpoint.id === id)
    if (at >= 0) added.splice(at, 1)
    return route.fulfill({ json: { id, rows: [`claude-code-${id}`] } })
  })
  return calls
}

async function openPanel(page) {
  await openAgents(page)
  const create = await openCreateAgent(page)
  await chooseWay(create, 'endpoint')
  const panel = page.getByTestId('endpoint-panel')
  await expect(panel).toBeVisible()
  return panel
}

async function fillBasics(panel, { label = 'My gateway', url = 'https://gw.example.com/anthropic', model = 'gw-large' } = {}) {
  await panel.getByTestId('ep-label').fill(label)
  await panel.getByTestId('ep-base-url').fill(url)
  await panel.getByTestId('ep-model-0').fill(model)
}

test.describe('provider endpoint form (stubbed server)', () => {
  test('lists the built-in DeepSeek endpoint as pay-per-token with its key variable name', async ({ page }) => {
    await stubServer(page)
    const panel = await openPanel(page)
    const row = panel.getByTestId('endpoint-row-deepseek-anthropic')
    await expect(row).toContainText('DeepSeek API (Anthropic format)')
    await expect(row).toContainText('https://api.deepseek.com/anthropic')
    await expect(row).toHaveAttribute('title', 'Built in · 2 models · Pay per token')          // 줄에는 이름과 주소만 서고 나머지는 툴팁이다(D769)
    await expect(row.getByTestId('endpoint-key-deepseek-anthropic')).toHaveText('DEEPSEEK_API_KEY is not set')
    await expect(row.getByTestId('endpoint-delete-deepseek-anthropic')).toHaveCount(0)        // 내장 끝점은 못 지운다
  })

  test('a pasted key value is stopped in the form and never sent; only the variable name is', async ({ page }) => {
    const calls = await stubServer(page)
    const panel = await openPanel(page)
    await fillBasics(panel)
    await expect(panel.getByTestId('ep-id')).toHaveValue('my-gateway')                         // 이름에서 id 를 제안한다
    // 키 값을 붙여 넣은 사람 - 이름 칸이 막고 등록 단추가 꺼진다
    await panel.getByTestId('ep-key-name').fill(SECRET_LOOKING)
    await expect(panel.getByTestId('ep-key-warning')).toContainText('not a variable NAME')
    await expect(panel.getByTestId('ep-submit')).toBeDisabled()
    await panel.getByTestId('ep-key-name').fill('NABLA_API_TOKEN')                             // Nabla 가 쥔 이름도 미리 막는다
    await expect(panel.getByTestId('ep-key-warning')).toContainText('reserved for the system, Nabla or another service')
    await expect(panel.getByTestId('ep-submit')).toBeDisabled()
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await expect(panel.getByTestId('ep-key-warning')).toHaveCount(0)
    await expect(panel.getByText('Add MY_GATEWAY_KEY=… to your .env, then restart Nabla.')).toBeVisible()
    await panel.getByTestId('ep-in-0').fill('1')
    await panel.getByTestId('ep-out-0').fill('3')
    await expect(panel.getByTestId('ep-submit')).toBeEnabled()
    await panel.getByTestId('ep-submit').click()
    await expect.poll(() => calls.posts.length).toBe(1)
    expect(calls.posts[0]).toEqual({
      harness: 'claude-code', id: 'my-gateway', label: 'My gateway', base_url: 'https://gw.example.com/anthropic', api_key_env: 'MY_GATEWAY_KEY',
      models: [{ model: 'gw-large', price: { input: 1, cached_input: null, output: 3 } }],
    })
    expect(JSON.stringify(calls.posts)).not.toContain('sk-fake')
    await expect(panel.getByTestId('ep-result')).toContainText('Added My gateway')
    await expect(panel.getByTestId('ep-result')).toContainText('Add MY_GATEWAY_KEY=… to your .env, then restart Nabla.')
    await expect(panel.getByTestId('ep-open-agent')).toBeVisible()                              // 등록해도 Studio 는 넘어가지 않는다 - 안내가 남는다
    // 목록에 새 끝점이 뜨고 키가 아직 없다고 말한다
    const row = panel.getByTestId('endpoint-row-my-gateway')
    await expect(row).toHaveAttribute('title', 'Yours · 1 model · Pay per token')
    await expect(row.getByTestId('endpoint-key-my-gateway')).toHaveText('MY_GATEWAY_KEY is not set')
    // 폼은 비워진다
    await expect(panel.getByTestId('ep-label')).toHaveValue('')
    await expect(panel.getByTestId('ep-key-name')).toHaveValue('')
  })

  test('an endpoint whose key is already set has nothing left to do', async ({ page }) => {
    await stubServer(page, { keySet: true })
    const panel = await openPanel(page)
    await fillBasics(panel)
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await panel.getByTestId('ep-submit').click()
    await expect(panel.getByTestId('ep-result')).toContainText('Added My gateway')
    await expect(panel.getByTestId('ep-result')).not.toContainText('MY_GATEWAY_KEY')
  })

  test("another service's credential names and a known provider's key at a foreign address are stopped in the form", async ({ page }) => {
    const calls = await stubServer(page)
    const panel = await openPanel(page)
    await fillBasics(panel)
    for (const name of ['CLAUDE_CODE_OAUTH_TOKEN', 'ANTHROPIC_API_KEY', 'GITHUB_TOKEN', 'PATH', 'PYTHONPATH']) {
      await panel.getByTestId('ep-key-name').fill(name)
      await expect(panel.getByTestId('ep-key-warning'), name).toContainText('reserved for the system, Nabla or another service')
      await expect(panel.getByTestId('ep-submit'), name).toBeDisabled()
    }
    // 알려진 제공자의 키 변수는 그 제공자의 주소에만 - 게이트웨이 주소에는 막는다
    await panel.getByTestId('ep-key-name').fill('DEEPSEEK_API_KEY')
    await expect(panel.getByTestId('ep-problems')).toContainText('holds the key of api.deepseek.com')
    await expect(panel.getByTestId('ep-submit')).toBeDisabled()
    await panel.getByTestId('ep-base-url').fill('https://api.deepseek.com/anthropic')
    await expect(panel.getByTestId('ep-problems')).toHaveText('')
    await expect(panel.getByTestId('ep-submit')).toBeEnabled()
    expect(calls.posts).toHaveLength(0)
  })

  test('registering again with the id of your own endpoint replaces it, a built-in id is taken', async ({ page }) => {
    const calls = await stubServer(page)
    const panel = await openPanel(page)
    await fillBasics(panel)
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await panel.getByTestId('ep-submit').click()
    await expect(panel.getByTestId('endpoint-row-my-gateway')).toBeVisible()
    // 같은 이름으로 다시 - 내 끝점의 id 이므로 막히지 않고 교체 안내가 뜬다
    await fillBasics(panel, { url: 'https://gw2.example.com/anthropic' })
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await expect(panel.getByTestId('ep-replace-note')).toContainText('replaces its address, key name and models')
    await expect(panel.getByTestId('ep-submit')).toBeEnabled()
    await panel.getByTestId('ep-submit').click()
    await expect.poll(() => calls.posts.length).toBe(2)
    expect(calls.posts[1].base_url).toBe('https://gw2.example.com/anthropic')
    await expect(panel.locator('[data-testid^="endpoint-row-my-gateway"]')).toHaveCount(1)       // 두 줄이 되지 않는다
    await expect(panel.getByTestId('ep-label')).toHaveValue('')                                 // 답이 오면 폼이 비워진다 - 그 전에 쓴 글은 함께 지워진다
    // 내장 id 는 여전히 못 쓴다
    await fillBasics(panel, { label: 'DeepSeek API', url: 'https://gw3.example.com/anthropic' })
    await panel.getByTestId('ep-id').fill('deepseek-anthropic')
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await expect(panel.getByTestId('ep-problems')).toContainText("id 'deepseek-anthropic' is already taken")
    await expect(panel.getByTestId('ep-submit')).toBeDisabled()
  })

  test('a remote address needs a key name, a localhost address does not', async ({ page }) => {
    const calls = await stubServer(page)
    const panel = await openPanel(page)
    await fillBasics(panel, { label: 'Remote', url: 'https://gw.example.com/anthropic' })
    await expect(panel.getByTestId('ep-submit')).toBeDisabled()
    await expect(panel.getByTestId('ep-problems')).toContainText('A key variable name is required')
    await expect(panel.getByTestId('ep-metered-note')).toContainText('pay-per-token')
    await panel.getByTestId('ep-base-url').fill('http://localhost:11434/anthropic')
    await expect(panel.getByTestId('ep-submit')).toBeEnabled()
    await expect(panel.getByTestId('ep-metered-note')).toHaveCount(0)
    await panel.getByTestId('ep-submit').click()
    await expect.poll(() => calls.posts.length).toBe(1)
    expect(calls.posts[0]).not.toHaveProperty('api_key_env')                                   // 키 이름이 없으면 칸 자체가 없다
    await expect(panel.getByTestId('endpoint-row-remote')).toHaveAttribute('title', 'Yours · 1 model · Local')
    await expect(panel.getByTestId('endpoint-key-remote')).toHaveCount(0)                       // 키가 필요 없는 주소는 손볼 것이 없다
  })

  test('an address that carries a key, or sends one over plain http to another computer, is stopped in the form', async ({ page }) => {
    const calls = await stubServer(page)
    const panel = await openPanel(page)
    await fillBasics(panel)
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await panel.getByTestId('ep-base-url').fill('https://user:pw@gw.example.com/anthropic')
    await expect(panel.getByTestId('ep-problems')).toContainText('must not contain credentials')
    await expect(panel.getByTestId('ep-submit')).toBeDisabled()
    await panel.getByTestId('ep-base-url').fill('https://gw.example.com/anthropic?api_key=abc')
    await expect(panel.getByTestId('ep-problems')).toContainText('query string')
    await panel.getByTestId('ep-base-url').fill('http://gw.example.com/anthropic')
    await expect(panel.getByTestId('ep-problems')).toContainText('must use https')
    await expect(panel.getByTestId('ep-submit')).toBeDisabled()
    await panel.getByTestId('ep-base-url').fill('https://gw.example.com/anthropic')
    await expect(panel.getByTestId('ep-submit')).toBeEnabled()
    expect(calls.posts).toHaveLength(0)
  })

  test("the server's refusal is one short line with its text in the details, and keeps the form", async ({ page }) => {
    const refusal = "Endpoint id 'my-gateway' collides with a built-in endpoint"
    const calls = await stubServer(page, { rejectWith: refusal })
    const panel = await openPanel(page)
    await fillBasics(panel)
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await panel.getByTestId('ep-submit').click()
    const error = panel.getByTestId('ep-error')
    await expect(error.locator('.notice-title')).toHaveText("Couldn't add the endpoint")
    await expect(error.getByText(refusal)).toBeHidden()
    await error.getByText('Details').click()
    await expect(error.getByText(refusal)).toBeVisible()
    expect(calls.posts).toHaveLength(1)
    await expect(panel.getByTestId('ep-label')).toHaveValue('My gateway')                      // 폼 값은 남는다
    await expect(panel.getByTestId('ep-result')).toHaveCount(0)
  })

  test('removing an endpoint you added asks first and then deletes only that one', async ({ page }) => {
    const calls = await stubServer(page)
    const panel = await openPanel(page)
    await fillBasics(panel)
    await panel.getByTestId('ep-key-name').fill('MY_GATEWAY_KEY')
    await panel.getByTestId('ep-submit').click()
    const row = panel.getByTestId('endpoint-row-my-gateway')
    await expect(row).toBeVisible()
    await row.getByTestId('endpoint-delete-my-gateway').click()
    await row.getByRole('button', { name: 'Keep', exact: true }).click()                      // 취소하면 아무것도 지우지 않는다
    expect(calls.deletes).toEqual([])
    await row.getByTestId('endpoint-delete-my-gateway').click()
    await row.getByTestId('endpoint-delete-yes-my-gateway').click()
    await expect.poll(() => calls.deletes).toEqual(['my-gateway'])
    await expect(panel.getByTestId('endpoint-row-my-gateway')).toHaveCount(0)
    await expect(panel.getByTestId('endpoint-row-deepseek-anthropic')).toBeVisible()
  })
})

test.describe('provider endpoint registration (isolated mock instance)', () => {
  test.skip(!MOCK, 'Registers an endpoint and a roster agent in the data root - needs the isolated NABLA_MOCK=1 instance.')
  const ID = 'e2e-gateway'

  test('registers through the real server, stores only the variable name, and removes cleanly', async ({ page, request }) => {
    try {
      const panel = await openPanel(page)
      await panel.getByTestId('ep-label').fill('E2E gateway')
      await expect(panel.getByTestId('ep-id')).toHaveValue(ID)
      await panel.getByTestId('ep-base-url').fill('https://gw.e2e.example.test/anthropic')
      await panel.getByTestId('ep-key-name').fill('E2E_GATEWAY_KEY')
      await panel.getByTestId('ep-model-0').fill('e2e-large')
      await panel.getByTestId('ep-in-0').fill('2')
      await panel.getByTestId('ep-out-0').fill('6')
      await panel.getByTestId('ep-submit').click()
      await expect(panel.getByTestId('ep-result')).toContainText('Added E2E gateway')
      await expect(panel.getByTestId('ep-open-agent')).toBeVisible()
      const row = panel.getByTestId(`endpoint-row-${ID}`)
      await expect(row.getByTestId(`endpoint-key-${ID}`)).toHaveText('E2E_GATEWAY_KEY is not set')

      // 서버에 남은 것: 이름과 주소와 단가 - 값은 어디에도 없다
      const view = await (await request.get(`${API}/api/registry/model-catalog`, { headers: authHeaders() })).json()
      const endpoint = view.endpoints.find((e) => e.id === ID)
      expect(endpoint).toMatchObject({ api_key_env: 'E2E_GATEWAY_KEY', key_set: false, metered: true, auth_type: 'api_key', origin: 'user',
                                       base_url: 'https://gw.e2e.example.test/anthropic' })
      const combo = view.combos.find((c) => c.endpoint === ID)
      expect(combo).toMatchObject({ model: 'e2e-large', price: { input: 2, output: 6 } })
      expect(JSON.stringify(view)).not.toMatch(/sk-|secret/i)
      // 합성 행이 모델 목록에 나오고 종량으로 분류된다
      const models = await (await request.get(`${API}/api/registry/models`, { headers: authHeaders() })).json()
      const modelRow = models.find((m) => m.id === `claude-code-${ID}`)
      expect(modelRow).toBeTruthy()
      expect(modelRow.catalog).toMatchObject({ metered: true, auth_type: 'api_key' })
      // 로스터 에이전트가 같이 생긴다
      const agent = await request.get(`${API}/api/registry/roster/claude-code-${ID}`, { headers: authHeaders() })
      expect(agent.ok(), await agent.text()).toBeTruthy()

      // 다른 서비스의 자격 이름을 키로 지목하면 서버가 거절한다 - 화면을 우회한 직접 호출도 같다
      for (const name of ['CLAUDE_CODE_OAUTH_TOKEN', 'ANTHROPIC_API_KEY', 'GITHUB_TOKEN']) {
        const bad = await request.post(`${API}/api/registry/model-catalog/endpoints`, {
          headers: authHeaders(), data: { harness: 'claude-code', id: 'e2e-bad-name', base_url: 'https://bad.e2e.example.test/anthropic', api_key_env: name, models: [{ model: 'm' }] } })
        expect(bad.status(), name).toBe(400)
        expect((await bad.json()).detail, name).toContain(`api_key_env cannot name ${name}`)
      }
      const hostBind = await request.post(`${API}/api/registry/model-catalog/endpoints`, {
        headers: authHeaders(), data: { harness: 'claude-code', id: 'e2e-bad-host', base_url: 'https://bad.e2e.example.test/anthropic', api_key_env: 'DEEPSEEK_API_KEY', models: [{ model: 'm' }] } })
      expect(hostBind.status()).toBe(400)
      expect((await hostBind.json()).detail).toContain('api.deepseek.com')
      const none = await request.get(`${API}/api/registry/roster/claude-code-e2e-bad-name`, { headers: authHeaders() })
      expect(none.status()).toBe(404)                                                          // 거절된 등록은 에이전트도 남기지 않는다

      // 대화형 터미널은 끝점 에이전트에 열리지 않는다 - 구독 로그인으로 뜨기 때문이다(다른 에이전트의 터미널은 시작하지 않는다)
      const status = await (await request.get(`${API}/api/registry/roster/claude-code-${ID}/status`, { headers: authHeaders() })).json()
      expect(status.terminal).toBe(false)
      const term = await request.post(`${API}/api/terminals`, { headers: authHeaders(), data: { agent_id: `claude-code-${ID}` } })
      expect(term.status()).toBe(409)

      // 같은 id 를 다시 올리면 교체이고, 내장 id 는 거절된다
      const again = await request.post(`${API}/api/registry/model-catalog/endpoints`, {
        headers: authHeaders(), data: { harness: 'claude-code', id: ID, label: 'E2E gateway', base_url: 'https://gw2.e2e.example.test/anthropic', api_key_env: 'E2E_GATEWAY_KEY', models: [{ model: 'e2e-large', price: { input: 2, output: 6 } }] } })
      expect(again.ok(), await again.text()).toBeTruthy()
      const replaced = await (await request.get(`${API}/api/registry/model-catalog`, { headers: authHeaders() })).json()
      expect(replaced.endpoints.filter((e) => e.id === ID)).toHaveLength(1)
      expect(replaced.endpoints.find((e) => e.id === ID).base_url).toBe('https://gw2.e2e.example.test/anthropic')
      const clash = await request.post(`${API}/api/registry/model-catalog/endpoints`, {
        headers: authHeaders(), data: { harness: 'claude-code', id: 'deepseek-anthropic', base_url: 'https://x.example.test', api_key_env: 'X_KEY', models: [{ model: 'm' }] } })
      expect(clash.status()).toBe(400)

      await row.getByTestId(`endpoint-delete-${ID}`).click()
      await row.getByTestId(`endpoint-delete-yes-${ID}`).click()
      await expect(panel.getByTestId(`endpoint-row-${ID}`)).toHaveCount(0)
      const after = await (await request.get(`${API}/api/registry/model-catalog`, { headers: authHeaders() })).json()
      expect(after.endpoints.find((e) => e.id === ID)).toBeUndefined()
      expect((await request.get(`${API}/api/registry/roster/claude-code-${ID}`, { headers: authHeaders() })).status()).toBe(404)
    } finally {
      // 중간에 실패해도 데이터 뿌리에 남기지 않는다(404 는 이미 없는 것이다)
      await request.delete(`${API}/api/registry/model-catalog/endpoints/${ID}`, { headers: authHeaders() }).catch(() => null)
      await request.delete(`${API}/api/registry/roster/claude-code-${ID}`, { headers: authHeaders() }).catch(() => null)
    }
  })

  test("Open agent ends on the new agent's page; its Connection shows what the catalog knows about the combination: billing, endpoint, price and context", async ({ page, request }) => {
    const id = 'e2e-facts'
    try {
      const panel = await openPanel(page)
      await panel.getByTestId('ep-label').fill('E2E facts')
      await expect(panel.getByTestId('ep-id')).toHaveValue(id)
      await panel.getByTestId('ep-base-url').fill('https://facts.e2e.example.test/anthropic')
      await panel.getByTestId('ep-key-name').fill('E2E_FACTS_KEY')
      await panel.getByTestId('ep-model-0').fill('facts-large')
      await panel.getByTestId('ep-context-0').fill('1000000')
      await panel.getByTestId('ep-in-0').fill('2')
      await panel.getByTestId('ep-out-0').fill('6')
      await panel.getByTestId('ep-submit').click()
      await panel.getByTestId('ep-open-agent').click()
      // Open agent 은 만들기를 끝맺는다 - 만들기 보기가 닫히고 새 에이전트의 상세가 곧바로 선다(D699). 제 하네스의 기본 등록이라 홈에는 카드가 없다(D769).
      // 첫 목록(roster + 상태 탐침)은 서버를 막 띄웠으면 5초를 넘길 수 있다
      await expect(page.getByTestId('create-agent')).toHaveCount(0, { timeout: 30_000 })
      const detail = page.getByTestId('agent-detail')
      await expect(detail.getByRole('heading', { level: 1 })).toHaveText('Claude Code · E2E facts', { timeout: 30_000 })
      const facts = await openAdvanced(page, 'agent-connection')
      await expect(facts.getByTestId('catalog-billing')).toContainText('Pay per token', { timeout: 30_000 })
      await expect(facts.getByText('E2E facts · https://facts.e2e.example.test/anthropic · key: E2E_FACTS_KEY')).toBeVisible()
      await expect(facts.getByText('$2.00 in · $6.00 out per 1M tokens')).toBeVisible()
      await expect(facts.getByText('1,000,000 tokens')).toBeVisible()
      await detail.getByTestId('agent-detail-back').click()
      await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
      await expect(page.locator(`.agent-card[data-agent-id="claude-code-${id}"]`)).toHaveCount(0)
    } finally {
      await request.delete(`${API}/api/registry/model-catalog/endpoints/${id}`, { headers: authHeaders() }).catch(() => null)
      await request.delete(`${API}/api/registry/roster/claude-code-${id}`, { headers: authHeaders() }).catch(() => null)
    }
  })
})
