// Settings › Personal agent wake(D499, WP59) - personal 연결마다 깨우는 길 · 상태 · webhook · MCP Events 구독을 보이고, 등록 · 회전 · 해지 · 다시 켜기 · 시험 ·
// 구독 지우기를 하는가. 그리고 비밀이 화면 · DOM · 입력칸 어디에도 그려지지 않는가(지은 비밀은 `Copy secret` 으로만 한 번 건넨다).
//
// 앞의 시험들은 `/api/pa-wake*` 만 route 로 가짜 응답을 준다 - 나머지 앱은 띄운 인스턴스 그대로라 어느 인스턴스로 돌려도 그 데이터를 건드리지 않는다.
// 마지막 시험은 격리 mock 인스턴스(`NABLA_MOCK_E2E=1` + `NABLA_ROOT`)에서 진짜 흐름을 돈다: 사람(이 브라우저 세션)이 personal 연결 하나와 이름을 만들고, 이 시험이 띄운
// loopback 받는 쪽(`http://127.0.0.1:<임시 포트>/wake`)을 webhook 으로 등록해 `Send test` 의 서명을 복사한 비밀로 맞춰 보고(Standard Webhooks), 회전 중 서명 둘 ·
// `Finish rotation` 뒤 하나 · 끄기 · 지우기 · MCP Events 스위치를 잰다. 토큰만 든 요청의 쓰기는 브라우저 세션이 아니라 403 `needs: "session"` 이다.
// 비밀은 시험이 실행 중에 짓는다(소스에 비밀 꼴의 글을 두지 않는다).
import { test, expect, request } from '@playwright/test'
import { createHmac } from 'node:crypto'
import { createServer } from 'node:http'
import { readToken } from './auth.js'
import { openFolds } from './folds.js'
import { railItem } from './frame.js'

// 머리 ⓘ 의 글(D752) - 한 번 깨울 때 드는 값과 그 상한(가짜 limits 의 30회 · 600초)
const COST = "Each wake can start one run on the agent's own account, at most 30 per agent every 10 minutes."
const ONCE = 'You will not see it again.'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const MINUTE = 60_000
const iso = (ms) => new Date(ms).toISOString()
const fakeSecret = (word) => 'whsec_' + Buffer.from(`synthetic ${word} wake secret for this e2e run`).toString('base64')
const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
const isWake = (url) => url.pathname === '/api/pa-wake' || url.pathname.startsWith('/api/pa-wake/')

// 클립보드 - `Copy secret` 이 옮긴 글을 페이지 안에 모은다(시험 브라우저의 권한 없이)
async function captureClipboard(page) {
  await page.addInitScript(() => {
    window.__copied = []
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (text) => { window.__copied.push(String(text)) } } })
  })
}
const copied = (page) => page.evaluate(() => window.__copied.slice())

async function openSettings(page) {
  await page.goto('/')
  await railItem(page, 'Settings').click()                      // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-agent-access').click()   // D670 - 절마다 따로 보인다
  const dialog = page.getByRole('dialog', { name: 'Settings' })
  const section = dialog.getByTestId('pa-wake-settings')
  await expect(section.getByTestId('pa-wake-row').or(section.getByTestId('pa-wake-empty')).first()).toBeVisible()
  await openFolds(section)                                      // 연결마다 접힌 줄이다(D769)
  return dialog
}

// 비밀이 화면의 글 · 입력칸 값 · DOM 어디에도 없다
async function expectNoSecret(page, secret) {
  const found = await page.evaluate((s) => ({
    html: document.documentElement.outerHTML.includes(s),
    inputs: [...document.querySelectorAll('input, textarea')].some((el) => String(el.value).includes(s)),
  }), secret)
  expect(found).toEqual({ html: false, inputs: false })
}

// ── 가짜 `/api/pa-wake` ──────────────────────────────────────────────────────────────────────────
function fixture(now = Date.now()) {
  const hook = {
    id: 'wh_0123456789abcdef', url: 'http://127.0.0.1/…hook', host: '127.0.0.1', events: ['message.created', 'task.updated'], enabled: true,
    suspended: false, suspended_reason: null, rotating: false, rotation_until: null, secret_set: true,
    // 서버가 싣는 비밀 이름(값이 아니다) - 비밀 검사가 이름 꼴의 글을 값으로 읽지 않게 실행 중에 잇는다
    env: Object.fromEntries(['secret', 'previous'].map((kind) => [kind, ['WAKE', 'WH', 'FIXTURE', kind.toUpperCase()].join('_')])), failures: 0,
    last: { at: iso(now - 2 * MINUTE), event: 'task.updated', result: 'delivered', error: null, attempts: 1 },
    woke_at: iso(now - 2 * MINUTE), created_at: iso(now - 60 * MINUTE), updated_at: iso(now - 60 * MINUTE), standby: false,
  }
  const sub = (id, event, minutes, extra = {}) => ({ id: 'sub_' + id.repeat(32), event, host: 'hooks.example.com', expires_at: iso(now + minutes * MINUTE + 15_000),
    expired: false, suspended: false, failures: 0, last: null, created_at: iso(now - 10 * MINUTE), ...extra })
  return {
    connections: [
      { connection: 'pa-hermes', name: 'Hermes desk', service: 'hermes', personal_agent: 'pa-hermes', mode: 'webhook', state: 'delivering',
        events_capability: false, can_report: true, woke_at: iso(now - 2 * MINUTE), answered_at: iso(now - MINUTE), webhook: hook, subscriptions: [],
        hosts: { approved: [], pending: [] } },
      { connection: 'pa-dot', name: 'Dot desk', service: 'dot', personal_agent: 'pa-dot', mode: 'mcp_events', state: 'failing',
        events_capability: true, can_report: true, woke_at: null, answered_at: null, webhook: null,
        subscriptions: [sub('a', 'task.updated', 23 * 60, { failures: 2 }), sub('b', 'message.created', 40, { suspended: true, failures: 5 })],
        hosts: { approved: ['hooks.example.com'], pending: [] } },
      { connection: 'pa-muse', name: 'Muse desk', service: 'muse', personal_agent: 'pa-muse', mode: 'poll', state: 'idle',
        events_capability: false, can_report: false, woke_at: null, answered_at: null, webhook: null, subscriptions: [],
        hosts: { approved: [], pending: [] } },
    ],
    alerts: [], events: ['message.created', 'task.updated'], env_path: 'C:\\Users\\someone\\nabla-data\\.env',
    limits: { wakes_per_window: 30, window_seconds: 600, subscriptions_per_connection: 20 }, warning: null,
  }
}

// `sent` - 시험 깨움의 답(`pa_wake.note_test` 의 `test` 칸). 실패도 200 이고 `status: 'failed'` 와 닫힌 분류가 온다
async function fakeWake(page, doc = fixture(), { secret = fakeSecret('generated'), refuse = null, sent = { status: 'sent', error: null } } = {}) {
  const state = { doc, calls: [], sent }
  const row = (id) => state.doc.connections.find((r) => r.connection === id)
  await page.route(isWake, async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const method = req.method()
    const body = req.postData() ? req.postDataJSON() : null
    state.calls.push({ method, path, body })
    if (method === 'GET' && path === '/api/pa-wake') return route.fulfill({ json: state.doc })
    if (refuse && refuse.method === method && refuse.path === path) return route.fulfill({ status: refuse.status, json: refuse.body })
    const m = /^\/api\/pa-wake\/connections\/([^/]+)\/(webhook|events)(?:\/([a-z-]+))?$/.exec(path)
    const sub = /^\/api\/pa-wake\/subscriptions\/([^/]+)$/.exec(path)
    if (sub && method === 'DELETE') {
      for (const r of state.doc.connections) r.subscriptions = r.subscriptions.filter((s) => s.id !== sub[1])
      return route.fulfill({ json: { removed: sub[1] } })
    }
    if (!m) return route.fulfill({ status: 404, json: { detail: 'Not found' } })
    const r = row(m[1])
    if (m[2] === 'events') {
      r.events_capability = body.enabled
      if (!body.enabled) r.subscriptions = []
      return route.fulfill({ json: { connection: r.connection, events: body.enabled } })
    }
    const action = m[3] || method
    if (action === 'PUT') {
      r.webhook = { ...fixture().connections[0].webhook, id: 'wh_fedcba9876543210', url: 'https://hooks.example.org/…/end', host: 'hooks.example.org',
        last: null, woke_at: null }
      r.mode = 'webhook'
      return route.fulfill({ json: { webhook: r.webhook, ...(body.secret.mode === 'generate' ? { secret } : {}) } })
    }
    if (action === 'PATCH') { r.webhook.enabled = body.enabled; return route.fulfill({ json: { webhook: r.webhook } }) }
    if (action === 'DELETE') { r.webhook = null; r.mode = 'poll'; return route.fulfill({ json: { removed: r.connection } }) }
    if (action === 'rotate') {
      r.webhook = { ...r.webhook, rotating: true, rotation_until: iso(Date.now() + 24 * 60 * MINUTE) }
      return route.fulfill({ json: { webhook: r.webhook, ...(body.secret.mode === 'generate' ? { secret } : {}) } })
    }
    if (action === 'finish-rotation') { r.webhook = { ...r.webhook, rotating: false, rotation_until: null }; return route.fulfill({ json: { webhook: r.webhook } }) }
    if (action === 'resume') { r.webhook = { ...r.webhook, suspended: false, suspended_reason: null }; return route.fulfill({ json: { webhook: r.webhook } }) }
    if (action === 'test') return route.fulfill({ json: { test: state.sent } })
    return route.fulfill({ status: 404, json: { detail: 'Not found' } })
  })
  return state
}
const writes = (state) => state.calls.filter((c) => c.method !== 'GET').map(({ method, path, body }) => ({ method, path, body }))

test('each personal agent shows how it is woken, its state and its subscriptions, and no secret or file path', async ({ page }) => {
  await fakeWake(page)
  const dialog = await openSettings(page)
  const section = dialog.getByTestId('pa-wake-settings')
  await expect(section.getByRole('heading', { name: 'Personal agent wake' })).toBeVisible()
  await expect(section).not.toContainText('Each wake can start')
  await section.getByRole('button', { name: 'About Personal agent wake' }).click()
  await expect(page.getByTestId('info-tip-card')).toHaveText(COST)
  await page.keyboard.press('Escape')
  // Settings › Agent access 의 줄이다(D670 - 옛 모달에서는 Notification channels 바로 아래였다)
  await expect(dialog.getByTestId('settings-section-agent-access').getByTestId('pa-wake-settings')).toBeVisible()

  const rows = section.getByTestId('pa-wake-row')
  await expect(rows).toHaveCount(3)
  const hermes = section.locator('[data-testid="pa-wake-row"][data-connection="pa-hermes"]')
  await expect(hermes.locator('summary')).toHaveText('Hermes deskDelivering')                 // 접힌 줄은 이름과 상태 한 낱말이다
  await expect(hermes.getByTestId('pa-wake-mode')).toContainText('Webhook')
  await expect(hermes).toContainText(/Woke\s*(Today|Yesterday) \d\d:\d\d/)
  await expect(hermes).toContainText(/Answered\s*(Today|Yesterday) \d\d:\d\d/)
  await expect(hermes.getByTestId('pa-wake-webhook-url')).toHaveText('http://127.0.0.1/…hook')
  await expect(hermes.getByRole('switch', { name: 'Webhook for Hermes desk' })).toHaveAttribute('aria-checked', 'true')
  await expect(hermes).not.toContainText('Last wake')                                          // 닿은 깨움은 Woke 줄이 말한다
  await expect(hermes.getByRole('switch', { name: 'MCP Events for Hermes desk' })).toHaveAttribute('aria-checked', 'false')

  const dot = section.locator('[data-testid="pa-wake-row"][data-connection="pa-dot"]')
  await expect(dot.getByTestId('pa-wake-mode')).toContainText('MCP Events')
  await expect(dot).toContainText('Failing')
  await expect(dot).not.toContainText('Woke')                                                  // 아직 깨운 적이 없으면 줄이 없다
  await expect(dot.getByRole('switch', { name: 'MCP Events for Dot desk' })).toHaveAttribute('aria-checked', 'true')
  const subs = dot.getByTestId('pa-wake-subscription')
  await expect(subs).toHaveCount(2)
  await expect(subs.nth(0)).toContainText('Task updates')
  await expect(subs.nth(0)).toContainText('hooks.example.com')
  await expect(subs.nth(0)).toContainText('Expires in 23 h')
  await expect(subs.nth(0)).toContainText('2 failed')
  await expect(subs.nth(1)).toContainText('New messages')
  await expect(subs.nth(1)).toContainText('Expires in 40 min')
  await expect(subs.nth(1)).toContainText('Suspended')
  await expect(dot.getByTestId('pa-wake-add')).toBeVisible()

  const muse = section.locator('[data-testid="pa-wake-row"][data-connection="pa-muse"]')
  await expect(muse.getByTestId('pa-wake-mode')).toContainText('Checks on its own')
  await expect(muse).toContainText('Not set up')
  await expect(muse).toContainText("This agent can't read its updates, so there is nothing to wake it for.")

  // 비밀 이름 · 데이터 폴더 경로는 읽기 응답에 있어도 그리지 않는다
  await expect(dialog).not.toContainText('WAKE_')
  await expect(dialog).not.toContainText('nabla-data')
})

test('a generated secret is only copied, never drawn, and rotation, finish, test, turn off and remove send the right writes', async ({ page }) => {
  const secret = fakeSecret('generated')
  await captureClipboard(page)
  const api = await fakeWake(page, fixture(), { secret })
  const dialog = await openSettings(page)
  const dot = dialog.locator('[data-testid="pa-wake-row"][data-connection="pa-dot"]')

  // 등록 - Generate(기본)
  await dot.getByTestId('pa-wake-add').click()
  const form = dot.getByTestId('pa-wake-add-form')
  await form.getByRole('textbox', { name: 'Webhook URL for Dot desk' }).fill('https://hooks.example.org/wake/end')
  await form.getByRole('button', { name: 'Save webhook' }).click()
  const box = dot.getByTestId('pa-wake-secret')
  await expect(box).toContainText(ONCE)
  await expectNoSecret(page, secret)
  await box.getByRole('button', { name: 'Copy secret' }).click()
  await expect(box.getByRole('button', { name: 'Copied' })).toBeVisible()
  expect(await copied(page)).toEqual([secret])
  await expectNoSecret(page, secret)
  await box.getByRole('button', { name: 'Done' }).click()
  await expect(dot.getByTestId('pa-wake-secret')).toHaveCount(0)
  await expect(dot.getByTestId('pa-wake-webhook-url')).toHaveText('https://hooks.example.org/…/end')

  // 회전(붙여 넣기) - 비밀 상자가 서지 않는다(지은 것이 아니다)
  await dot.getByRole('button', { name: 'Rotate secret' }).click()
  const rotate = dot.getByTestId('pa-wake-rotate-form')
  await rotate.getByRole('radio', { name: 'Paste' }).click()
  const pasted = fakeSecret('pasted')
  await rotate.getByLabel('Pasted signing secret for Dot desk').fill(pasted)
  await rotate.getByRole('button', { name: 'Rotate', exact: true }).click()
  await expect(dot).toContainText(/Two secrets until \w{3} \d+/)
  await expect(dot.getByTestId('pa-wake-secret')).toHaveCount(0)
  await expectNoSecret(page, pasted)
  await dot.getByRole('button', { name: 'Finish rotation' }).click()
  await expect(dot.getByRole('button', { name: 'Rotate secret' })).toBeVisible()

  await dot.getByTestId('pa-wake-test').click()
  await expect(dialog.getByTestId('pa-wake-settings').getByRole('status').filter({ hasText: 'Test wake sent' })).toBeVisible()
  const hook = dot.getByRole('switch', { name: 'Webhook for Dot desk' })
  await hook.click()
  await expect(hook).toHaveAttribute('aria-checked', 'false')
  await dot.getByRole('button', { name: 'Remove', exact: true }).first().click()
  await dot.getByTestId('pa-wake-remove-confirm').click()
  await expect(dot.getByTestId('pa-wake-add')).toBeVisible()

  const base = '/api/pa-wake/connections/pa-dot/webhook'
  expect(writes(api)).toEqual([
    { method: 'PUT', path: base, body: { url: 'https://hooks.example.org/wake/end', secret: { mode: 'generate' } } },
    { method: 'POST', path: `${base}/rotate`, body: { secret: { mode: 'paste', value: pasted } } },
    { method: 'POST', path: `${base}/finish-rotation`, body: {} },
    { method: 'POST', path: `${base}/test`, body: {} },
    { method: 'PATCH', path: base, body: { enabled: false } },
    { method: 'DELETE', path: base, body: null },
  ])
})

test('a suspended webhook resumes, a subscription is removed, and turning MCP Events off asks first', async ({ page }) => {
  const doc = fixture()
  doc.connections[0].webhook = { ...doc.connections[0].webhook, suspended: true, suspended_reason: 'failures', failures: 5,
    last: { at: iso(Date.now() - MINUTE), event: 'message.created', result: 'failed', error: 'connection_refused', attempts: 4 } }
  doc.connections[0].state = 'suspended'
  const api = await fakeWake(page, doc)
  const dialog = await openSettings(page)
  const hermes = dialog.locator('[data-testid="pa-wake-row"][data-connection="pa-hermes"]')
  await expect(hermes).toContainText('Suspended after failed wakes')
  await expect(hermes).toContainText(/Last wake\s*Could not connect/)
  await expect(hermes).toContainText('5 failures in a row')
  await hermes.getByRole('button', { name: 'Resume' }).click()
  await expect(hermes.getByRole('button', { name: 'Resume' })).toHaveCount(0)

  const dot = dialog.locator('[data-testid="pa-wake-row"][data-connection="pa-dot"]')
  await dot.getByRole('button', { name: 'Remove the New messages subscription of Dot desk' }).click()
  await expect(dot.getByTestId('pa-wake-subscription')).toHaveCount(1)

  // 구독이 남은 채 끄면 묻는다 - Cancel 은 아무것도 보내지 않는다
  await dot.getByRole('switch', { name: 'MCP Events for Dot desk' }).click()
  const ask = page.getByRole('dialog', { name: 'Turn off MCP Events for Dot desk?' })
  await expect(ask).toContainText('Its 1 subscription is removed.')
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(dot.getByRole('switch', { name: 'MCP Events for Dot desk' })).toHaveAttribute('aria-checked', 'true')
  await dot.getByRole('switch', { name: 'MCP Events for Dot desk' }).click()
  await page.getByRole('dialog', { name: 'Turn off MCP Events for Dot desk?' }).getByRole('button', { name: 'Turn off' }).click()
  await expect(dot.getByRole('switch', { name: 'MCP Events for Dot desk' })).toHaveAttribute('aria-checked', 'false')
  await expect(dot.getByTestId('pa-wake-subscriptions')).toHaveCount(0)
  // 구독이 없으면 묻지 않고 켠다
  await dot.getByRole('switch', { name: 'MCP Events for Dot desk' }).click()
  await expect(dot.getByRole('switch', { name: 'MCP Events for Dot desk' })).toHaveAttribute('aria-checked', 'true')

  expect(writes(api)).toEqual([
    { method: 'POST', path: '/api/pa-wake/connections/pa-hermes/webhook/resume', body: {} },
    { method: 'DELETE', path: `/api/pa-wake/subscriptions/sub_${'b'.repeat(32)}`, body: null },
    { method: 'PUT', path: '/api/pa-wake/connections/pa-dot/events', body: { enabled: false } },
    { method: 'PUT', path: '/api/pa-wake/connections/pa-dot/events', body: { enabled: true } },
  ])
})

test('a refused write shows the server reason in one line and keeps the form', async ({ page }) => {
  const reason = 'An http wake URL must use 127.0.0.1 or [::1] for an agent on this computer. Use https:// for anything else'
  await fakeWake(page, fixture(), { refuse: { method: 'PUT', path: '/api/pa-wake/connections/pa-dot/webhook', status: 400, body: { detail: reason, code: 'invalid' } } })
  const dialog = await openSettings(page)
  const dot = dialog.locator('[data-testid="pa-wake-row"][data-connection="pa-dot"]')
  await dot.getByTestId('pa-wake-add').click()
  await dot.getByRole('textbox', { name: 'Webhook URL for Dot desk' }).fill('http://192.168.1.20:8644/webhooks/nabla')
  await dot.getByRole('button', { name: 'Save webhook' }).click()
  await expect(dialog.getByTestId('pa-wake-error')).toBeVisible()
  await expect(dot.getByTestId('pa-wake-add-form')).toBeVisible()
  await expect(dot.getByTestId('pa-wake-secret')).toHaveCount(0)
})

test('a failed test wake says why in one line, and the line stays after the list is read again', async ({ page }) => {
  const api = await fakeWake(page, fixture(), { sent: { status: 'failed', error: 'connection_refused' } })
  const dialog = await openSettings(page)
  const section = dialog.getByTestId('pa-wake-settings')
  const hermes = section.locator('[data-testid="pa-wake-row"][data-connection="pa-hermes"]')
  await expect(hermes.getByTestId('pa-wake-test')).toBeEnabled()
  const reads = () => api.calls.filter((c) => c.method === 'GET').length
  const before = reads()
  await hermes.getByTestId('pa-wake-test').click()
  // 쓰기 뒤의 다시 읽기가 끝난 다음(단추가 다시 켜진다)에도 실패 한 줄이 남는다
  await expect.poll(reads).toBe(before + 1)
  await expect(hermes.getByTestId('pa-wake-test')).toBeEnabled()
  const error = section.getByTestId('pa-wake-error')
  await expect(error).toBeVisible()
  await expect(error).toContainText('Test wake failed · could not connect')
  await expect(section.getByRole('status').filter({ hasText: 'Test wake sent' })).toHaveCount(0)
  expect(writes(api)).toEqual([{ method: 'POST', path: '/api/pa-wake/connections/pa-hermes/webhook/test', body: {} }])

  // 다음 시험이 닿으면 앞의 실패 한 줄은 지워지고 보낸 한 줄이 선다
  api.sent = { status: 'sent', error: null }
  await hermes.getByTestId('pa-wake-test').click()
  await expect(section.getByRole('status').filter({ hasText: 'Test wake sent' })).toBeVisible()
  await expect(section.getByTestId('pa-wake-error')).toHaveCount(0)
})

test('with no personal agent the section says so in one line', async ({ page }) => {
  await fakeWake(page, { ...fixture(), connections: [] })
  const dialog = await openSettings(page)
  await expect(dialog.getByTestId('pa-wake-empty')).toHaveText('No personal agents connected')
  await expect(dialog.getByTestId('pa-wake-row')).toHaveCount(0)
})

// ── 진짜 흐름(격리 mock 인스턴스) ───────────────────────────────────────────────────────────────────
// 받는 쪽 - 이 시험 프로세스의 loopback 서버. 받은 요청의 머리와 본문을 모으고 200 을 준다
async function receiver() {
  const seen = []
  const server = createServer((req, res) => {
    const chunks = []
    req.on('data', (c) => chunks.push(c))
    req.on('end', () => {
      seen.push({ method: req.method, url: req.url, headers: req.headers, body: Buffer.concat(chunks).toString('utf8') })
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end('{}')
    })
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  // 경로가 여덟 글자를 넘어야 화면이 경로 끝 네 글자(`…wake`)를 보인다(`pa_wake_http.Target.masked`)
  return { seen, url: `http://127.0.0.1:${server.address().port}/nabla-wake`, close: () => new Promise((resolve) => server.close(resolve)) }
}

// Standard Webhooks - `v1,` + base64(HMAC-SHA256(키, "{id}.{timestamp}.{body}")), 키는 `whsec_` 뒤의 base64 를 푼 바이트
const sign = (secret, hit) => 'v1,' + createHmac('sha256', Buffer.from(secret.slice('whsec_'.length), 'base64'))
  .update(`${hit.headers['webhook-id']}.${hit.headers['webhook-timestamp']}.${hit.body}`).digest('base64')
const signatures = (hit) => String(hit.headers['webhook-signature'] || '').split(' ').filter(Boolean)

test.describe('on an isolated mock instance', () => {
  test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates a connection and a webhook')

  test('the real routes register, sign, rotate and remove a webhook, and a token cannot write', async ({ page }) => {
    const id = `wake-e2e-${stamp()}`
    const name = `Wake E2E ${id.slice(-6)}`
    const admin = page.request
    const hub = await receiver()
    await captureClipboard(page)
    try {
      expect((await admin.put(`/api/connections/${id}`, { data: { kind: 'personal', service: 'other', can: {}, allow: {} } })).ok()).toBeTruthy()
      expect((await admin.put(`/api/personal-agents/${id}`, { data: { name, service: 'other', connection: id } })).ok()).toBeTruthy()

      // 토큰만 든 쓰기는 정책이 Off 여도 브라우저 세션이 아니라서 거절된다
      const bearer = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, storageState: { cookies: [], origins: [] },
        extraHTTPHeaders: { Authorization: 'Bearer ' + readToken() } })
      try {
        const refused = await bearer.put(`/api/pa-wake/connections/${id}/webhook`, { data: { url: hub.url, secret: { mode: 'generate' } } })
        expect(refused.status()).toBe(403)
        expect((await refused.json()).needs).toBe('session')
        expect((await bearer.get('/api/pa-wake')).ok()).toBeTruthy()           // 읽기는 보통의 API 자격이다
      } finally { await bearer.dispose() }

      const dialog = await openSettings(page)
      const row = dialog.locator(`[data-testid="pa-wake-row"][data-connection="${id}"]`)
      await expect(row).toContainText(name)
      await expect(row.getByTestId('pa-wake-mode')).toContainText('Checks on its own')

      // 등록 - 지은 비밀은 복사로만
      await row.getByTestId('pa-wake-add').click()
      await row.getByRole('textbox', { name: `Webhook URL for ${name}` }).fill(hub.url)
      await row.getByRole('button', { name: 'Save webhook' }).click()
      await expect(row.getByTestId('pa-wake-secret')).toContainText(ONCE)
      await row.getByRole('button', { name: 'Copy secret' }).click()
      const [first] = await copied(page)
      expect(first).toMatch(/^whsec_[A-Za-z0-9+/=]{40,}$/)
      await expectNoSecret(page, first)
      await row.getByRole('button', { name: 'Done' }).click()
      await expect(row.getByTestId('pa-wake-mode')).toContainText('Webhook')
      const port = new URL(hub.url).port
      await expect(row.getByTestId('pa-wake-webhook-url')).toHaveText(`http://127.0.0.1:${port}/…wake`)

      // 시험 하나 - 받은 POST 의 서명이 복사한 비밀로 맞는다. 본문에 글 · 이름 · 경로가 없다
      await row.getByTestId('pa-wake-test').click()
      await expect(dialog.getByTestId('pa-wake-settings').getByRole('status').filter({ hasText: 'Test wake sent' })).toBeVisible()
      await expect.poll(() => hub.seen.length).toBe(1)
      const hit = hub.seen[0]
      expect(hit.method).toBe('POST')
      expect(JSON.parse(hit.body).name).toBe('nabla.test')
      expect(hit.body).not.toContain(name)
      expect(hit.headers.authorization).toBeUndefined()
      expect(hit.headers.cookie).toBeUndefined()
      expect(signatures(hit)).toEqual([sign(first, hit)])

      // 회전 - 끝내기 전에는 옛 비밀과 새 비밀로 같이 서명하고, 끝낸 뒤에는 새 비밀 하나다
      await row.getByRole('button', { name: 'Rotate secret' }).click()
      await row.getByTestId('pa-wake-rotate-form').getByRole('button', { name: 'Rotate', exact: true }).click()
      await row.getByRole('button', { name: 'Copy secret' }).click()
      const second = (await copied(page))[1]
      expect(second).toMatch(/^whsec_/)
      expect(second).not.toBe(first)
      await row.getByRole('button', { name: 'Done' }).click()
      await expect(row).toContainText('Two secrets until')
      await row.getByTestId('pa-wake-test').click()
      await expect.poll(() => hub.seen.length).toBe(2)
      expect(signatures(hub.seen[1]).sort()).toEqual([sign(first, hub.seen[1]), sign(second, hub.seen[1])].sort())
      await row.getByRole('button', { name: 'Finish rotation' }).click()
      await expect(row).not.toContainText('Two secrets until')
      await row.getByTestId('pa-wake-test').click()
      await expect.poll(() => hub.seen.length).toBe(3)
      expect(signatures(hub.seen[2])).toEqual([sign(second, hub.seen[2])])

      // 끄기 · MCP Events 켜기와 끄기(구독이 없어 묻지 않는다) · 지우기
      const hook = row.getByRole('switch', { name: `Webhook for ${name}` })
      await hook.click()
      await expect(hook).toHaveAttribute('aria-checked', 'false')
      const events = row.getByRole('switch', { name: `MCP Events for ${name}` })
      await events.click()
      await expect(events).toHaveAttribute('aria-checked', 'true')
      expect((await (await admin.get(`/api/connections/${id}`)).json()).can.events).toBe(true)
      await events.click()
      await expect(events).toHaveAttribute('aria-checked', 'false')
      await row.getByRole('button', { name: 'Remove', exact: true }).first().click()
      await row.getByTestId('pa-wake-remove-confirm').click()
      await expect(row.getByTestId('pa-wake-add')).toBeVisible()
      const left = (await (await admin.get('/api/pa-wake')).json()).connections.find((r) => r.connection === id)
      expect(left.webhook).toBeNull()
      expect(hub.seen).toHaveLength(3)
      await expect(dialog).not.toContainText('WAKE_')
    } finally {
      await hub.close()
      await admin.delete(`/api/personal-agents/${id}`).catch(() => {})
      await admin.post(`/api/connections/${id}/revoke`).catch(() => {})
    }
  })
})
