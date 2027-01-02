// Agent Hub 의 MCP 봇 창 - 클라우드 개인 에이전트(Grok Bot · dot · Muse)를 열쇠 없이 OAuth 원클릭으로 잇는다.
// 연결 열쇠 발급 · 회전 · 수동 등록 · 범위 · CLI 명령 절차가 없으며, MCP URL 과 앱별 원클릭 핸드오프(Grok Bot/Muse 메시지 복사, dot/ChatGPT URL 복사)만
// 제공한다. 예전 정적 열쇠가 남아 있는 경우에만 `Disconnect legacy key` 로 회수할 수 있다.
// 연결 API 는 메모리에 상태를 두는 가짜다(agentsTab.js 의 stubConnections) - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다.
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, ROSTER, STATUSES, stubComputerName, stubTeams } from './agentHubFixtures.js'
import { pickProvider } from './frame.js'

const SHOTS = process.env.NABLA_PERSONAL_CONTACT_SHOTS || ''
const D926_SHOTS = process.env.NABLA_ASSISTANT_CHECKS_SHOTS || ''
const ago = (ms) => new Date(Date.now() - ms - 30_000).toISOString()
const MINUTE = 60_000
const HOUR = 3_600_000
const DEFAULT_URL = 'https://mcp.nablanous.com/mcp'
const VERIFY_MSG = 'Call workspace_overview in Nabla now to confirm the connection.'
const grokMsg = (url) => `Add the MCP server ${url} and connect it. Then call workspace_overview in Nabla once to confirm the connection, and send your name and profile picture to Nabla.`
const museMsg = (url) => `Create a custom connector for the MCP server ${url}, then call workspace_overview in Nabla once to confirm the connection.`

async function openHub(page, { personal = [], connections = {}, personalWrite = null } = {}) {
  await page.setViewportSize({ width: 1400, height: 1000 })
  const calls = await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, personalAgents: personal, connections, personalWrite })
  await stubTeams(page, [])
  await openAgents(page)
  await expect(page.locator('.agent-card')).toHaveCount(ROSTER.length, { timeout: 15_000 })
  await expect(page.getByTestId('personal-agent-card').first()).toBeVisible({ timeout: 15_000 })
  return Object.assign(calls.connections, { calls })
}
const cardOf = (page, connection) => page.locator(`[data-testid="personal-agent-card"][data-personal-agent="${connection}"]`)
const dialogOf = (page) => page.getByTestId('personal-connect')
const conn = (id, extra = {}) => ({ ...CONNECTIONS.connections[0], id, service: id, tenant: id, ...extra })
const registered = (connection, extra = {}) => ({ id: connection, name: '', service: 'other', connection, status: 'active', max_permission: 'plan', last_report_at: null, registered: true, ...extra })
async function openWindow(page, connection) {
  await cardOf(page, connection).click()
  await expect(dialogOf(page)).toBeVisible()
  return dialogOf(page)
}

test('Grok Bot opens a keyless OAuth window with 1-click message copy, app link, web fallback and Team Bot warning', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  const state = await openHub(page)
  const dialog = await openWindow(page, 'grok-bot')
  await expect(dialog.getByRole('heading', { name: 'Grok Bot', level: 2 })).toBeVisible()
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('Not connected')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-on', 'false')
  await expect(dialog.getByTestId('connect-url')).toHaveText(DEFAULT_URL)
  await expect(dialog.getByTestId('connect-url-field')).toContainText('Hosted URL')
  // 데이터 출처 줄과 일반 Google 계정 문장은 싣지 않는다 - 호스팅 주소의 Google 로그인은 단계가 말한다
  await expect(dialog.getByTestId('connect-oauth-note')).toHaveCount(0)
  await expect(dialog).not.toContainText('Data source')
  await expect(dialog).not.toContainText('Use the Google account registered for this connection.')
  await expect(dialog.getByTestId('connect-steps')).toContainText('Sign in with Google')
  await expect(dialog.getByTestId('connect-invite-note')).toHaveText('For now, only an invited Google account can sign in here')

  const expectedMsg = grokMsg(DEFAULT_URL)
  await expect(dialog.getByTestId('connect-message')).toHaveText(expectedMsg)
  await expect(dialog.getByTestId('connect-verify-message')).toHaveCount(0)
  const primary = dialog.getByTestId('connect-primary-action')
  await expect(primary).toHaveText('Copy message and open Grok Bot')
  const appLink = await primary.getAttribute('data-app-link')
  expect(appLink).toBe(`grokbot://app/v1/prompt?text=${encodeURIComponent(expectedMsg)}`)
  const webLink = dialog.getByTestId('connect-primary-action-web')
  await expect(webLink).toHaveAttribute('href', 'https://x.ai/bot')
  await expect(webLink).toHaveAttribute('rel', 'noopener noreferrer')
  await expect(dialog.getByTestId('connect-warn')).toContainText('Do not add it to a shared Team Bot.')

  // 메시지 복사
  await dialog.getByTestId('connect-url-field').locator('summary').click()
  await dialog.getByTestId('connect-message-field').getByRole('button', { name: 'Copy message' }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(expectedMsg)

  // 열쇠 발급 · 회전 · 수동 등록 · 범위 · CLI 명령 UI 는 없다
  for (const gone of ['connect-create-key', 'connect-rotate-key', 'connect-register', 'connect-scope', 'connect-cli', 'connect-key-reveal', 'connect-disconnect']) {
    await expect(dialog.getByTestId(gone), gone).toHaveCount(0)
  }
  await expect(dialog.getByRole('textbox')).toHaveCount(0)
  expect(state.puts).toEqual([])
  expect(state.issued).toEqual([])
  expect(state.calls.personalWrites).toEqual([])
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
})

test('Dots, Muse, Duet and Gemini each open keyless OAuth windows tailored to their app', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await openHub(page)

  // dot (ChatGPT)
  let dialog = await openWindow(page, 'dot')
  await expect(dialog.getByTestId('connect-primary-action')).toHaveText('Copy URL and open ChatGPT / Dots')
  await expect(dialog.getByTestId('connect-url')).toHaveText(DEFAULT_URL)
  await expect(dialog.getByTestId('connect-message')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-verify-message')).toHaveText(VERIFY_MSG)
  await expect(dialog.getByTestId('connect-create-key')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-warn')).toHaveText('OpenAI lists custom MCP servers for ChatGPT Business, Enterprise and Edu on the web.')
  await page.keyboard.press('Escape')

  // Muse
  dialog = await openWindow(page, 'muse')
  await expect(dialog.getByTestId('connect-primary-action')).toHaveText('Copy message and open Muse')
  await expect(dialog.getByTestId('connect-message')).toHaveText(museMsg(DEFAULT_URL))
  await expect(dialog.getByTestId('connect-verify-message')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-create-key')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-warn')).toHaveCount(0)
  await page.keyboard.press('Escape')

  // Duet
  dialog = await openWindow(page, 'claude-duet')
  await expect(dialog.getByRole('heading', { name: 'Duet', level: 2 })).toBeVisible()
  await expect(dialog.getByTestId('connect-primary-action')).toHaveText('Open in Claude Duet')
  await expect(dialog.getByTestId('connect-url')).toHaveText(DEFAULT_URL)
  await expect(dialog.getByTestId('connect-message')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-verify-message')).toHaveText(VERIFY_MSG)
  await expect(dialog.getByTestId('connect-create-key')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-warn')).toHaveCount(0)
  await page.keyboard.press('Escape')

  // Gemini(D772)
  dialog = await openWindow(page, 'gemini')
  await expect(dialog.getByRole('heading', { name: 'Gemini', level: 2 })).toBeVisible()
  await expect(dialog.getByTestId('connect-primary-action')).toHaveText('Copy URL and open Gemini')
  await expect(dialog.getByTestId('connect-url')).toHaveText(DEFAULT_URL)
  await expect(dialog.getByTestId('connect-message')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-verify-message')).toHaveText(VERIFY_MSG)
  await expect(dialog.getByTestId('connect-create-key')).toHaveCount(0)
  // 긴 주의는 첫 문장만 보이고 나머지는 Details 안에 있다
  const warn = dialog.getByTestId('connect-warn')
  await expect(warn).toContainText('Use Gemini in English with a personal Google account and History on.')
  const rest = warn.getByText('You must be 18 or older and in the US.', { exact: true })
  await expect(rest).toBeHidden()
  await warn.getByText('Details', { exact: true }).click()
  await expect(rest).toBeVisible()
})

test('when the gateway host configures a custom MCP URL, the window uses it with the Active chip', async ({ page }) => {
  const customUrl = 'https://mcp.example.test/mcp'
  await openHub(page, {
    connections: {
      remote: { configured: true, url: customUrl, source: 'oauth', oauth_connections: ['dot'] },
    },
  })
  const dialog = await openWindow(page, 'grok-bot')
  await expect(dialog.getByTestId('connect-url')).toHaveText(customUrl)
  await expect(dialog.getByTestId('connect-url-field')).toContainText('Active')
  await expect(dialog.getByTestId('connect-oauth-note')).toContainText('OAuth is not set up for this bot on this host')
  await expect(dialog.getByTestId('connect-invite-note')).toHaveCount(0)                  // 이 PC 의 게이트웨이는 초대와 상관없다
  await expect(dialog.getByTestId('connect-message')).toHaveText(grokMsg(customUrl))
})

test('Check connection waits for the first call and flips to Connected only after the assistant calls Nabla', async ({ page }) => {
  const rows = { now: [] }
  const state = await openHub(page, {
    personal: () => rows.now,
    connections: {
      connections: [conn('grok-bot')],
      keys: {},
      remote: { configured: true, url: DEFAULT_URL, source: 'oauth', oauth_connections: ['grok-bot'] },
    },
  })
  const dialog = await openWindow(page, 'grok-bot')
  await expect(dialog.getByTestId('connect-oauth-note')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-on', 'false')

  // OAuth 와 등록이 끝났더라도 실제로 부르기 전에는 `Connected` 가 아니라 기다림 상태다
  rows.now = [registered('grok-bot', { name: 'Grok Bot', service: 'grok-bot', last_contact_at: null })]
  const before = state.urls.length
  await dialog.getByTestId('connect-check').click()
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('No contact yet')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-state', 'connected')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-on', 'false')
  await expect(dialog.getByTestId('connect-waiting')).toHaveText('Waiting for Grok Bot to call Nabla')
  await expect(dialog.getByTestId('connect-verified')).toHaveCount(0)
  await expect.poll(() => state.urls.length).toBeGreaterThan(before)
  expect(state.urls.slice(before).every((u) => u.startsWith('GET '))).toBe(true)
  expect(state.puts).toEqual([])
  expect(state.issued).toEqual([])

  if (SHOTS) {
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: join(SHOTS, 'personal-connect-waiting-desktop.png'), animations: 'disabled' })
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: join(SHOTS, 'personal-connect-waiting-mobile.png'), animations: 'disabled' })
    await page.setViewportSize({ width: 1400, height: 1000 })
  }

  // 비서가 도구를 한 번 부르면 `Connected` 로 바뀐다
  const calledAt = ago(MINUTE)
  rows.now = [registered('grok-bot', { name: 'Grok Bot', service: 'grok-bot', last_contact_at: calledAt })]
  state.contacts['grok-bot'] = calledAt
  await dialog.getByTestId('connect-check').click()
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('Connected')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-on', 'true')
  await expect(dialog.getByTestId('connect-waiting')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-verified')).toContainText('Connected')
  await expect(dialog.getByTestId('connect-verified')).toContainText('Last contact 1m ago')

  if (SHOTS) {
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: join(SHOTS, 'personal-connect-connected-desktop.png'), animations: 'disabled' })
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: join(SHOTS, 'personal-connect-connected-mobile.png'), animations: 'disabled' })
  }
})

test('hosted OAuth connect waits for the first PC Home call and flips to Connected once the assistant calls Nabla', async ({ page }) => {
  let callers = []
  await openHub(page)
  await page.route('**/api/connect/pc-home/callers', (route) => route.fulfill({ json: { callers, local_connection: callers.length ? { id: 'pc-home' } : null } }))
  await page.evaluate(() => { window.open = () => null })
  const dialog = await openWindow(page, 'claude-duet')
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('Not connected')
  await expect(dialog.getByTestId('connect-waiting')).toHaveCount(0)

  await dialog.getByTestId('connect-primary-action').click()
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('No contact yet')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-on', 'false')
  await expect(dialog.getByTestId('connect-waiting')).toHaveText('Waiting for Duet to call Nabla')
  if (SHOTS) {
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: join(SHOTS, 'personal-connect-duet-waiting-desktop.png'), animations: 'disabled' })
    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: join(SHOTS, 'personal-connect-duet-waiting-mobile.png'), animations: 'disabled' })
    await page.setViewportSize({ width: 1400, height: 1000 })
  }

  callers = [{ id: 'duet-seat', name: 'Claude Duet 1', service: 'claude-duet', last_seen_at: ago(MINUTE), bots: [] }]
  await dialog.getByTestId('connect-check').click()
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('Connected')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-on', 'true')
  await expect(dialog.getByTestId('connect-waiting')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-verified')).toContainText('Last contact 1m ago')
})

test('a legacy static key can be rotated or disconnected safely without falsely promising OAuth is already ready', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  const state = await openHub(page, { personal: [registered('grok-bot')], connections: CONNECTIONS })
  const dialog = await openWindow(page, 'grok-bot')
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('No contact yet')
  await expect(dialog.getByTestId('connect-waiting')).toHaveText('Waiting for Grok Bot to call Nabla')
  // 기존 레거시 키는 접힌 영역에서 회전 가능하고 원문은 화면에 그리지 않는다
  const legacy = dialog.getByTestId('connect-legacy-key')
  await legacy.locator('summary').click()
  await legacy.getByTestId('connect-rotate-key').click()
  const askRotate = page.getByTestId('ask-box')
  await expect(askRotate).toContainText('Rotate this legacy key?')
  await askRotate.getByRole('button', { name: 'Rotate', exact: true }).click()
  await expect(legacy.getByTestId('connect-key-reveal')).toBeVisible()
  expect(state.rotated).toHaveLength(1)
  expect(await page.content()).not.toContain(state.rotated[0].key)
  await legacy.getByTestId('connect-copy-key').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(state.rotated[0].key)
  await legacy.getByTestId('connect-hide-key').click()

  // OAuth 미설정 상태에서는 Disconnect 확인창이 OAuth가 계속 작동한다고 잘못 약속하지 않는다
  await expect(dialog.getByTestId('connect-disconnect')).toHaveText('Disconnect legacy key')
  await dialog.getByTestId('connect-disconnect').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Disconnect legacy key for Grok Bot?')
  await expect(ask).toContainText('Reconnect with OAuth afterward.')
  await expect(ask).not.toContainText('OAuth sign-in keeps working')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(state.keyRevoked).toEqual([])
  await dialog.getByTestId('connect-disconnect').click()
  await ask.getByRole('button', { name: 'Disconnect key', exact: true }).click()
  await expect(dialog.getByTestId('connect-disconnect')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-legacy-key')).toHaveCount(0)
  expect(state.keyRevoked).toEqual(['grok-bot'])
  expect(state.revoked).toEqual([])
  expect(state.connections['grok-bot'].revoked_at).toBeNull()
})

test('when clipboard copy fails, copy-and-open apps do not open a new tab and show a manual link instead', async ({ page }) => {
  await openHub(page)
  await page.evaluate(() => {
    window.__openedUrls = []
    window.open = (url) => { window.__openedUrls.push(url); return null }
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: () => Promise.reject(new Error('denied')) },
    })
  })
  const dialog = await openWindow(page, 'muse')
  await dialog.getByTestId('connect-primary-action').click()
  await expect(dialog.getByRole('alert')).toContainText('Could not copy automatically')
  await expect(dialog.getByRole('link', { name: 'Open Muse ↗' })).toHaveAttribute('href', 'https://muse.ai')
  expect(await page.evaluate(() => window.__openedUrls)).toEqual([])
})

test('revoked and no_tenant connections flag the local issue in one line while keeping the MCP URL visible', async ({ page }) => {
  const state = await openHub(page, {
    connections: {
      connections: [conn('grok-bot', { revoked_at: ago(HOUR) }), conn('muse', { tenant: undefined })],
      contacts: { 'grok-bot': ago(HOUR), muse: ago(HOUR) },          // 예전에 부른 기록이 있어도 지금 부를 수 없으면 이어진 것이 아니다
    },
  })
  let dialog = await openWindow(page, 'grok-bot')
  await expect(dialog.getByTestId('connect-status-line')).toHaveText('This connection was revoked. Create a new one with the CLI under another ID.')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-state', 'revoked')
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('Revoked')
  await expect(dialog.getByTestId('connect-primary-action')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-disconnect')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-url')).toHaveText(DEFAULT_URL)
  await page.keyboard.press('Escape')

  dialog = await openWindow(page, 'muse')
  await expect(dialog.getByTestId('connect-status-line')).toHaveText('This connection has no tenant, so the public gateway refuses it.')
  await expect(dialog.getByTestId('connect-lamp')).toHaveAttribute('data-state', 'no_tenant')
  await expect(dialog.getByTestId('connect-lamp')).toHaveText('Not connected')
  await expect(dialog.getByTestId('connect-verified')).toHaveCount(0)
  expect(state.puts).toEqual([])
  expect(state.issued).toEqual([])
})

// D760 - 봇의 Google 로그인은 그때 온라인인 이 PC 만 고르게 한다(D756). 그래서 연결 단추보다 먼저 이 PC 가 열려 있는지를 말한다
test('a cloud bot window says first whether this computer is open to it, and Set up leaves for that switch', async ({ page }) => {
  await openHub(page)
  await page.route((url) => url.pathname === '/api/connect/status', (route) => route.fulfill({ json: { signed_in: false, account: null,
    this_device: { device_id: 'dev_test', host_enabled: false, allow_remote_mcp: true, pc_home: { paired: false }, tunnel_connected: false, relay_online: false } } }))
  const dialog = await openWindow(page, 'muse')
  const row = dialog.getByTestId('connect-this-computer')
  await expect(row).toHaveAttribute('data-reach', 'off')
  await expect(row).toContainText('Turn this on first')
  await row.getByTestId('connect-this-computer-setup').click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByTestId('connect-section')).toBeVisible()
})

test('on the gateway host itself the window has no computer row, since the bot already comes here', async ({ page }) => {
  await openHub(page, { connections: { remote: { configured: true, url: DEFAULT_URL, source: 'oauth', oauth_connections: ['muse'] } } })
  const dialog = await openWindow(page, 'muse')
  await expect(dialog.getByTestId('connect-url')).toHaveText(DEFAULT_URL)
  await expect(dialog.getByTestId('connect-this-computer')).toHaveCount(0)
})

test('after connecting, the window shows the regular check step with copy and app fact, then updates when checks arrive', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  const calledAt = ago(MINUTE)
  const rows = {
    now: [
      registered('grok-bot', { name: 'Grok Bot', service: 'grok-bot', last_contact_at: calledAt, last_check_at: null, checks_every_seconds: null }),
      registered('dot', { name: 'Dots', service: 'dot', last_contact_at: calledAt, last_check_at: calledAt, checks_every_seconds: 10800 }),
      registered('claude-duet', { name: 'Duet', service: 'claude-duet', last_contact_at: calledAt, last_check_at: null, checks_every_seconds: null }),
      registered('gemini', { name: 'Gemini', service: 'gemini', last_contact_at: calledAt, last_check_at: null, checks_every_seconds: null }),
    ],
  }
  const state = await openHub(page, {
    personal: () => rows.now,
    connections: {
      connections: [conn('grok-bot'), conn('dot', { service: 'chatgpt' }), conn('claude-duet'), conn('gemini')],
      contacts: { 'grok-bot': calledAt, dot: calledAt, 'claude-duet': calledAt, gemini: calledAt },
      checks: { dot: { last_check_at: calledAt, checks_every_seconds: 10800 } },
      remote: { configured: true, url: DEFAULT_URL, source: 'oauth', oauth_connections: ['grok-bot', 'dot', 'claude-duet', 'gemini'] },
    },
  })
  await stubComputerName(page)
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('personal-agent-card').first()).toBeVisible({ timeout: 15_000 })

  // Grok Bot 연결 직후: 할 말 + 복사 + 앱별 짧은 사실이 서고 Done 은 늘 누를 수 있다
  let dialog = await openWindow(page, 'grok-bot')
  await expect(dialog.getByTestId('connect-verified')).toBeVisible()
  await expect(dialog.getByTestId('connect-check-say')).toHaveText('Say “Open Nabla and set up your regular check”')
  await expect(dialog.getByTestId('connect-check-note')).toHaveText("In Grok, set Nabla's tools to Always allow")
  await expect(dialog.getByTestId('connect-done')).toBeEnabled()
  await dialog.getByTestId('connect-check-copy').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Open Nabla and set up your regular check')

  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0)
  if (D926_SHOTS) {
    mkdirSync(D926_SHOTS, { recursive: true })
    await page.setViewportSize({ width: 1280, height: 900 })
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; return document.fonts.ready })
    await page.screenshot({ path: join(D926_SHOTS, 'connect-after-1280-light.png'), animations: 'disabled' })
    await page.setViewportSize({ width: 390, height: 844 })
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; return document.fonts.ready })
    await page.screenshot({ path: join(D926_SHOTS, 'connect-after-390-dark.png'), animations: 'disabled' })
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light' })
  }
  await page.setViewportSize({ width: 1400, height: 1000 })

  // 첫 정기 확인이 오면 폴링으로 곧바로 `First check received` 로 바뀐다
  const firstCheckAt = ago(MINUTE)
  rows.now = rows.now.map((r) => (r.connection === 'grok-bot' ? { ...r, last_check_at: firstCheckAt } : r))
  state.checks['grok-bot'] = { last_check_at: firstCheckAt, checks_every_seconds: null }
  await expect(dialog.getByTestId('connect-check-done')).toHaveText('First check received', { timeout: 6000 })
  await expect(dialog.getByTestId('connect-check-say')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-done')).toBeEnabled()
  await dialog.getByTestId('connect-done').click()
  await expect(dialog).toHaveCount(0)

  // 이미 정기 확인이 도는 Dots 는 주기를 말한다
  dialog = await openWindow(page, 'dot')
  await expect(dialog.getByTestId('connect-check-done')).toHaveText('Checks Nabla every 3 hours')
  await dialog.getByTestId('connect-done').click()

  // Duet 은 앱별 주의가 없고, Gemini 는 있다
  dialog = await openWindow(page, 'claude-duet')
  await expect(dialog.getByTestId('connect-check-say')).toHaveText('Say “Open Nabla and set up your regular check”')
  await expect(dialog.getByTestId('connect-check-note')).toHaveCount(0)
  await dialog.getByTestId('connect-done').click()

  dialog = await openWindow(page, 'gemini')
  await expect(dialog.getByTestId('connect-check-note')).toHaveText('Gemini asks you before each change')
  await dialog.getByTestId('connect-done').click()
})

test('Providers BotOAuth shows the regular check step after connecting and flips when checks arrive', async ({ page }) => {
  const calledAt = ago(MINUTE)
  let callers = [{ id: 'grok-seat', name: 'Grok Bot', service: 'grok-bot', last_seen_at: calledAt, last_check_at: null, checks_every_seconds: null, bots: [] }]
  await openHub(page, { connections: { checks: {} } })
  await page.route('**/api/agent-catalog*', (r) => r.fulfill({ json: { installed: [], available: [], distros: [], logins: {} } }))
  await page.route('**/api/settings/api-keys*', (r) => r.fulfill({ json: { keys: [], secure_storage: { available: true, backend: 'windows' } } }))
  await page.route('**/api/hermes/connect/status*', (r) => r.fulfill({ json: { installed: false, connected: false } }))
  await page.route('**/api/connect/pc-home/callers', (r) => r.fulfill({ json: { callers, local_connection: { id: 'pc-home' } } }))

  await page.getByTestId('agent-hub-connect-open').click()
  const grok = await pickProvider(page, 'bot-grok-bot')
  await expect(grok.getByTestId('bot-verified')).toBeVisible()
  await expect(grok.getByTestId('bot-check-say')).toHaveText('Say “Open Nabla and set up your regular check”')
  await expect(grok.getByTestId('bot-check-note')).toHaveText("In Grok, set Nabla's tools to Always allow")

  // 정기 확인이 도착하면 폴링으로 `Checks Nabla every 3 hours` 로 바뀐다
  callers = [{ ...callers[0], last_check_at: ago(MINUTE), checks_every_seconds: 10800 }]
  await expect(grok.getByTestId('bot-check-done')).toHaveText('Checks Nabla every 3 hours', { timeout: 6000 })
  await expect(grok.getByTestId('bot-check-say')).toHaveCount(0)
})
