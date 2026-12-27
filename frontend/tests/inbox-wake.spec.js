// 개인 에이전트 깨우기의 Inbox 카드(D499, WP59 둘째) - 처음 보는 callback 호스트로 MCP Events 구독을 맺으려 한 연결은 Inbox 에 `Allow wake deliveries to <host>` 카드를
// 남기고, 멈춘 webhook(사건 다섯이 잇달아 실패 · 한 시간 동안 성공 없음 · 받는 쪽의 410)은 `Resume` 카드를 남긴다. 허락 · 거두기 · 다시 켜기를 브라우저 세션에만 여는 것은
// 서버의 일이다(tests/surface 의 깨우기 시험 · test_approval_human.py 가 잰다) - 여기서는 서버의 거절(세션이 필요하다 · 상한)을 화면이 그대로 보이고 보낸 것으로 치지 않는 것, 카드가 없으면 아무것도 그리지 않는 것, 다른 Inbox 구역의 순서가
// 그대로인 것, 닫힌 사람(403)에게는 구역이 조용히 없고 Refresh 까지 다시 묻지 않는 것을 잰다.
// 앞의 시험들은 `/api/pa-wake/**` 만 이 파일이 가짜로 답한다(멈춘 webhook 은 바깥으로 실패를 쌓아야 생겨 실제로 만들 수 없다). 끝의 두 시험은 격리 mock 인스턴스에서
// 진짜 흐름을 돈다: 사람(이 브라우저 세션)이 personal 연결을 만들고 MCP Events 를 켜고 열쇠를 내면, 에이전트가 그 열쇠로 처음 보는 호스트에 구독을 청해 서버가 거절하며
// 카드를 세우고, 사람이 카드에서 허락 · 거두기를 누른다. 구독이 거절되므로 바깥으로 나가는 요청은 없다(호스트 허락은 이름만 적는다).
import { test, expect, request } from '@playwright/test'
import { randomBytes } from 'node:crypto'
import { openInbox as openInboxView, quietBotChats } from './frame.js'

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'
const section = (page) => page.getByTestId('inbox-wake')
const card = (page) => section(page).getByTestId('wake-card')
const cardOf = (page, kind, connection) => section(page).locator(`[data-testid="wake-card"][data-kind="${kind}"][data-connection="${connection}"]`)
const ago = (seconds) => new Date(Date.now() - seconds * 1000).toISOString()
const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

function hostAlert(extra = {}) {
  return { kind: 'host', connection: 'hermes-wake', name: 'Hermes', host: 'hooks.example.com', first_at: ago(120), last_at: ago(60), ...extra }
}

function webhookAlert(extra = {}) {
  return { kind: 'suspended', connection: 'hermes-wake', name: 'Hermes', destination: 'webhook', reason: 'failures', at: ago(300), ...extra }
}

// 서버의 깨우기 라우트 대역 - 알림을 답하고, 누른 동작의 연결 · 본문 · 경로를 센다. `answer` 가 있으면 그 응답을 돌려주고(거절) 없으면 동작을 받아 그 알림을 뺀다.
async function stubWake(page, alerts, { list = null, answer = null, hold = null } = {}) {
  const calls = { listed: 0, allow: [], dismiss: [], resume: [] }
  const state = { alerts }
  await page.route(/\/api\/pa-wake(?:[/?]|$)/, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/pa-wake') {
      calls.listed += 1
      return route.fulfill(list || { json: { connections: [], alerts: state.alerts, events: ['message.created', 'task.updated'], warning: null } })
    }
    const allow = url.pathname.match(/^\/api\/pa-wake\/connections\/([^/]+)\/hosts$/)
    const dismiss = url.pathname.match(/^\/api\/pa-wake\/connections\/([^/]+)\/hosts\/([^/]+)$/)
    const resume = url.pathname.match(/^\/api\/pa-wake\/connections\/([^/]+)\/webhook\/resume$/)
    let done
    if (allow && req.method() === 'POST') {
      const conn = decodeURIComponent(allow[1])
      const body = req.postDataJSON()
      calls.allow.push({ conn, body })
      done = () => { state.alerts = state.alerts.filter((a) => !(a.kind === 'host' && a.connection === conn && a.host === body.host)); return { connection: conn, host: body.host } }
    } else if (dismiss && req.method() === 'DELETE') {
      const conn = decodeURIComponent(dismiss[1])
      const host = decodeURIComponent(dismiss[2])
      calls.dismiss.push({ conn, host, raw: dismiss[2] })
      done = () => { state.alerts = state.alerts.filter((a) => !(a.kind === 'host' && a.connection === conn && a.host === host)); return { connection: conn, host, removed_subscriptions: 0 } }
    } else if (resume && req.method() === 'POST') {
      const conn = decodeURIComponent(resume[1])
      calls.resume.push({ conn })
      done = () => { state.alerts = state.alerts.filter((a) => !(a.kind === 'suspended' && a.destination === 'webhook' && a.connection === conn)); return { webhook: { id: 'wh_' + '1'.repeat(16) } } }
    } else return route.fulfill({ status: 404, json: { detail: 'Not found', code: 'not_found' } })
    if (hold) await hold
    if (answer) return route.fulfill(answer())
    return route.fulfill({ json: done() })
  })
  return calls
}

async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)
}

test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 Bot chats 구역과 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test('a first-seen callback host reads as an Allow card, and Allow sends that host for its connection once', async ({ page }) => {
  let release
  const hold = new Promise((resolve) => { release = resolve })
  const calls = await stubWake(page, [hostAlert()], { hold })
  await openInbox(page)

  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Personal agent wake 1')
  await expect(card(page)).toHaveAttribute('data-kind', 'host')
  await expect(card(page)).toHaveAttribute('data-host', 'hooks.example.com')
  await expect(card(page).getByTestId('wake-card-title')).toHaveText('Allow wake deliveries to hooks.example.com')
  await expect(card(page).getByTestId('wake-card-line')).toHaveText('Hermes tried to subscribe with this host')
  await expect(card(page).getByTestId('wake-card-when')).toHaveText(/^Asked (Today|Yesterday) \d\d:\d\d$/)
  await expect(card(page).locator('.chip')).toHaveCount(0)
  await expect(card(page)).toContainText('Only IDs and times are sent')
  await expect(page.getByTestId('inbox-empty-detail')).toHaveCount(0)
  expect(calls.allow).toEqual([])

  // 두 번 눌러도 허락은 한 번이고, 응답을 기다리는 동안 두 단추가 다 잠긴다
  await card(page).getByTestId('wake-allow').dblclick()
  await expect(card(page).getByTestId('wake-allow')).toHaveText('Allowing…')
  await expect(card(page).getByTestId('wake-allow')).toBeDisabled()
  await expect(card(page).getByTestId('wake-dismiss')).toBeDisabled()
  const listedBefore = calls.listed
  release()
  await expect(card(page)).toHaveCount(0)
  await expect(section(page)).toHaveCount(0)
  expect(calls.allow).toEqual([{ conn: 'hermes-wake', body: { host: 'hooks.example.com' } }])
  expect(calls.dismiss).toEqual([])
  expect(calls.listed).toBeGreaterThan(listedBefore)
})

test('Dismiss closes only its own card and sends a host with a port as one path segment', async ({ page }) => {
  const calls = await stubWake(page, [hostAlert(), hostAlert({ connection: 'grok-wake', name: 'Grok', host: 'wake.example.net:8443' })])
  await openInbox(page)
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Personal agent wake 2')
  const grok = cardOf(page, 'host', 'grok-wake')
  await expect(grok.getByTestId('wake-card-title')).toHaveText('Allow wake deliveries to wake.example.net:8443')
  await expect(grok.getByTestId('wake-card-line')).toHaveText('Grok tried to subscribe with this host')

  await grok.getByTestId('wake-dismiss').click()
  await expect(grok).toHaveCount(0)
  await expect(card(page)).toHaveCount(1)
  await expect(cardOf(page, 'host', 'hermes-wake')).toBeVisible()
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Personal agent wake 1')
  expect(calls.dismiss).toEqual([{ conn: 'grok-wake', host: 'wake.example.net:8443', raw: 'wake.example.net%3A8443' }])
  expect(calls.allow).toEqual([])
})

test('a suspended webhook reads as a card with its reason and Resume turns it back on, while a suspended subscription draws no card', async ({ page }) => {
  const calls = await stubWake(page, [
    webhookAlert(),
    { kind: 'suspended', connection: 'hermes-wake', name: 'Hermes', destination: 'subscription', subscription: 'sub_' + 'a'.repeat(32), reason: 'failures', at: ago(200) },
    webhookAlert({ connection: 'grok-wake', name: 'Grok', reason: 'gone' }),
  ])
  await openInbox(page)
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Personal agent wake 2')
  await expect(section(page).locator('[data-testid="wake-card"][data-kind="suspended"]')).toHaveCount(2)
  const hermes = cardOf(page, 'suspended', 'hermes-wake')
  await expect(hermes.getByTestId('wake-card-title')).toHaveText('Wakes to Hermes are suspended')
  await expect(hermes.getByTestId('wake-card-line')).toHaveText('Wakes kept failing: five in a row, or none delivered for an hour.')
  await expect(hermes.getByTestId('wake-card-when')).toHaveText(/^Suspended (Today|Yesterday) \d\d:\d\d$/)
  await expect(hermes).toContainText('The agent catches up on its own')
  const grok = cardOf(page, 'suspended', 'grok-wake')
  await expect(grok.getByTestId('wake-card-line')).toHaveText('The agent address answered that it no longer takes wakes.')
  await expect(section(page).getByTestId('wake-allow')).toHaveCount(0)

  await hermes.getByTestId('wake-resume').click()
  await expect(hermes).toHaveCount(0)
  await expect(grok).toBeVisible()
  expect(calls.resume).toEqual([{ conn: 'hermes-wake' }])
})

test('an Allow that needs a browser session shows the reason, opens the sign-in gate and is not counted as done', async ({ page }) => {
  const calls = await stubWake(page, [hostAlert()], {
    answer: () => ({ status: 403, json: { detail: 'A browser session is required to allow wake deliveries', needs: 'session' } }),
  })
  await openInbox(page)
  await card(page).getByTestId('wake-allow').click()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  await expect(card(page).getByTestId('wake-card-error')).toHaveText('Sign in to Nabla in the browser to do this')
  await expect(card(page)).toContainText('A browser session is required to allow wake deliveries')
  await expect(card(page).getByTestId('wake-card-sent')).toHaveCount(0)
  await expect(card(page).getByTestId('wake-allow')).toHaveText('Allow')
  expect(calls.allow).toEqual([{ conn: 'hermes-wake', body: { host: 'hooks.example.com' } }])
})

test('a refused Resume shows the server sentence, keeps the card and lets the person try again', async ({ page }) => {
  const calls = await stubWake(page, [webhookAlert()], {
    answer: () => ({ status: 409, json: { detail: 'Personal agent wake settings are busy, try again', code: 'conflict' } }),
  })
  await openInbox(page)
  await card(page).getByTestId('wake-resume').click()
  await expect(card(page).getByTestId('wake-card-error')).toHaveText('Personal agent wake settings are busy, try again')
  await expect(card(page).getByTestId('wake-card-sent')).toHaveCount(0)
  await expect(card(page).getByTestId('wake-resume')).toBeEnabled()
  await card(page).getByTestId('wake-resume').click()
  await expect.poll(() => calls.resume.length).toBe(2)
})

test('the wake section stands after the existing approval cards, and no alerts draw nothing', async ({ page }) => {
  const now = Date.now() / 1000
  const binding = '5'.repeat(64)
  await page.route(/\/api\/hard-stop-approvals(?:[/?]|$)/, (route) => route.fulfill({ json: [{
    schema: 1, id: 'hsa_' + binding, kind: 'hard_stop', subject: { kind: 'pr', repository: 'example/project', number: 9001, head: 'a'.repeat(40) },
    binding, reasons: [], reasons_hash: '7'.repeat(64), state: 'pending', created_at: now - 60, expires_at: now + 3600,
  }] }))
  await stubWake(page, [hostAlert()])
  await openInbox(page)
  await expect(page.getByTestId('inbox-hard-stops')).toBeVisible()
  await expect(section(page)).toBeVisible()
  // 문서 순서로 잰다 - 하드 스톱 구역이 깨우기 구역보다 앞이다(새 구역은 기존 구역 사이를 바꾸지 않고 승인 카드 묶음 끝에 선다)
  const order = await page.evaluate(() => {
    const hard = document.querySelector('[data-testid="inbox-hard-stops"]')
    const wake = document.querySelector('[data-testid="inbox-wake"]')
    return Boolean(hard.compareDocumentPosition(wake) & Node.DOCUMENT_POSITION_FOLLOWING) && hard.parentElement === wake.parentElement
  })
  expect(order).toBe(true)
  await page.unroute(/\/api\/pa-wake(?:[/?]|$)/)

  // 알림이 없으면(멈춘 구독 알림만 있어도) 구역이 없다 - 하드 스톱 구역은 그대로다
  await stubWake(page, [{ kind: 'suspended', connection: 'hermes-wake', name: 'Hermes', destination: 'subscription', subscription: 'sub_' + 'b'.repeat(32), reason: 'failures', at: ago(30) }])
  await page.getByTestId('inbox-tab').locator('header').getByRole('button', { name: 'Refresh inbox' }).click()
  await expect(section(page)).toHaveCount(0)
  await expect(page.getByTestId('inbox-hard-stops')).toBeVisible()
})

test('a new Allow request shows on the next 30-second read, and a closed route (403) is asked once until Refresh', async ({ page }) => {
  await page.clock.install()
  const state = { alerts: [], closed: false }
  let listed = 0
  await page.route(/\/api\/pa-wake(?:[/?]|$)/, (route) => {
    listed += 1
    return route.fulfill(state.closed ? { status: 403, json: { detail: 'This needs the owner of this computer' } }
      : { json: { connections: [], alerts: state.alerts, events: [], warning: null } })
  })
  await openInbox(page)
  await expect.poll(() => listed).toBe(2)                                   // 앱이 켜질 때(레일의 수) 한 번, Inbox 가 보일 때 한 번
  await expect(section(page)).toHaveCount(0)
  state.alerts = [hostAlert()]
  await page.clock.runFor(31_000)
  await expect(card(page)).toHaveCount(1)
  expect(listed).toBe(3)                                                    // 레일의 수와 카드가 30초 읽기 하나를 나눈다

  // 닫힌 길 - Refresh 가 한 번 알아낸 뒤 30초 읽기는 더 묻지 않고 구역도 오류도 없다. 사람의 Refresh 는 다시 알아본다
  state.closed = true
  await page.getByTestId('inbox-tab').locator('header').getByRole('button', { name: 'Refresh inbox' }).click()
  await expect.poll(() => listed).toBe(4)
  await expect(section(page)).toHaveCount(0)
  await page.clock.runFor(31_000)
  await page.clock.runFor(31_000)
  expect(listed).toBe(4)
  await expect(page.getByTestId('wake-alerts-error')).toHaveCount(0)
  await page.getByTestId('inbox-tab').locator('header').getByRole('button', { name: 'Refresh inbox' }).click()
  await expect.poll(() => listed).toBe(5)
})

test('the empty Inbox Refresh button asks a closed route (403) again too', async ({ page }) => {
  let listed = 0
  await page.route(/\/api\/pa-wake(?:[/?]|$)/, (route) => {
    listed += 1
    return route.fulfill({ status: 403, json: { detail: 'This needs the owner of this computer' } })
  })
  await openInbox(page)
  await expect.poll(() => listed).toBe(1)
  await expect(section(page)).toHaveCount(0)
  // 빈 안내의 단추도 머리의 단추와 같다 - 403 이 한 번 닫은 깨우기 읽기를 다시 묻는다
  await page.getByTestId('inbox-empty-detail').getByRole('button', { name: 'Refresh inbox' }).click()
  await expect.poll(() => listed).toBe(2)
  await expect(section(page)).toHaveCount(0)
})

test('a list the server cannot read shows its error in the section instead of looking empty', async ({ page }) => {
  await stubWake(page, [], { list: { status: 500, json: { detail: 'Personal agent wake settings could not be saved', code: 'internal' } } })
  await openInbox(page)
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Personal agent wake')
  await expect(page.getByTestId('wake-alerts-error')).toHaveText(/^Couldn't read personal agent wake alerts/)
  await expect(card(page)).toHaveCount(0)
})

// ── 격리 mock 인스턴스의 진짜 흐름 ─────────────────────────────────────
// 사람이 personal 연결을 만들고 MCP Events 를 켜고(브라우저 세션만 켠다) 개인 에이전트 이름을 붙인 뒤 열쇠를 낸다. 에이전트는 그 열쇠만 든 쿠키 없는 컨텍스트다
async function seed(page, label) {
  const conn = `wake-${label}-${stamp()}`
  const admin = page.request
  const saved = await admin.put(`/api/connections/${conn}`, { data: { kind: 'personal', service: 'hermes', can: { events: true }, allow: {} } })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  const named = await admin.put(`/api/personal-agents/${conn}-agent`, { data: { name: 'Wake Test Agent', service: 'hermes', connection: conn } })
  expect(named.ok(), await named.text()).toBeTruthy()
  const issued = await admin.post(`/api/connections/${conn}/key`)
  expect(issued.ok(), await issued.text()).toBeTruthy()
  // 빈 저장 상태를 직접 준다 - 시험 설정의 `storageState`(사람의 세션 쿠키)를 물려받으면 서버가 열쇠보다 세션을 먼저 읽어 구독 라우트가 403 이다
  const agent = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, storageState: { cookies: [], origins: [] },
    extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  return { conn, admin, agent, hosts: [] }
}

// 처음 보는 호스트로 구독을 청한다 - 서버는 저장하지 않고 403 과 허락 카드 한 장을 남긴다(주소로 아무것도 보내지 않는다). 비밀은 시험마다 새로 짓는 버릴 값이다
async function askHost(s, host) {
  s.hosts.push(host)
  const secret = 'whsec_' + randomBytes(32).toString('base64')
  const res = await s.agent.put(`/api/connections/${s.conn}/event-subscriptions`, {
    data: { name: 'message.created', arguments: {}, delivery: { mode: 'webhook', url: `https://${host}/nabla-wake`, secret } },
  })
  expect(res.status(), await res.text()).toBe(403)
  expect(await res.json()).toEqual(expect.objectContaining({ code: 'forbidden', reason: 'callback_host_not_approved' }))
}

const hostsOf = async (s) => ((await (await s.admin.get('/api/pa-wake')).json()).connections || []).find((row) => row.connection === s.conn)?.hosts

// 인스턴스를 같이 쓰는 다른 사양의 Inbox 가 흐트러지지 않게 이 시험이 남긴 카드 · 허락을 걷고 연결을 철회한다
async function cleanup(s) {
  for (const host of s.hosts) await s.admin.delete(`/api/pa-wake/connections/${s.conn}/hosts/${encodeURIComponent(host)}`).catch(() => {})
  await s.agent.dispose()
  await s.admin.post(`/api/connections/${s.conn}/revoke`).catch(() => {})
}

test('a real subscription to a first-seen host leaves an Allow card, and Allow records that host for the connection', async ({ page }) => {
  test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates a connection and a key')
  const s = await seed(page, 'allow')
  try {
    const host = `wake-${stamp()}.example.com`
    await askHost(s, host)
    expect(await hostsOf(s)).toEqual({ approved: [], pending: [host] })
    const read = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/pa-wake' && res.request().method() === 'GET')
    await openInbox(page)
    expect((await read).status()).toBe(200)
    const mine = section(page).locator(`[data-testid="wake-card"][data-kind="host"][data-connection="${s.conn}"]`)
    await expect(mine.getByTestId('wake-card-title')).toHaveText(`Allow wake deliveries to ${host}`)
    await expect(mine.getByTestId('wake-card-line')).toHaveText('Wake Test Agent tried to subscribe with this host')
    await mine.getByTestId('wake-allow').click()
    await expect(mine).toHaveCount(0)
    expect(await hostsOf(s)).toEqual({ approved: [host], pending: [] })
  } finally { await cleanup(s) }
})

test('a real Dismiss closes the card without allowing the host', async ({ page }) => {
  test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates a connection and a key')
  const s = await seed(page, 'dismiss')
  try {
    const host = `wake-${stamp()}.example.net:8443`
    await askHost(s, host)
    await openInbox(page)
    const mine = section(page).locator(`[data-testid="wake-card"][data-kind="host"][data-connection="${s.conn}"]`)
    await expect(mine.getByTestId('wake-card-title')).toHaveText(`Allow wake deliveries to ${host}`)
    await mine.getByTestId('wake-dismiss').click()
    await expect(mine).toHaveCount(0)
    expect(await hostsOf(s)).toEqual({ approved: [], pending: [] })
  } finally { await cleanup(s) }
})
