// Agent Hub 의 MCP 봇 창 - 클라우드 개인 에이전트(Grok Bot · dot · Muse)를 열쇠 없이 OAuth 원클릭으로 잇는다.
// 연결 열쇠 발급 · 회전 · 수동 등록 · 범위 · CLI 명령 절차가 없으며, MCP URL 과 앱별 원클릭 핸드오프(Grok Bot/Muse 메시지 복사, dot/ChatGPT URL 복사)만
// 제공한다. 예전 정적 열쇠가 남아 있는 경우에만 `Disconnect legacy key` 로 회수할 수 있다.
// 연결 API 는 메모리에 상태를 두는 가짜다(agentsTab.js 의 stubConnections) - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다.
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, ROSTER, STATUSES, stubTeams } from './agentHubFixtures.js'

const SHOTS = process.env.NABLA_PERSONAL_CONTACT_SHOTS || ''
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

test('dot and Muse each open keyless OAuth windows tailored to their app', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await openHub(page)

  // dot (ChatGPT)
  let dialog = await openWindow(page, 'dot')
  await expect(dialog.getByTestId('connect-primary-action')).toHaveText('Copy URL and open ChatGPT / Dots')
  await expect(dialog.getByTestId('connect-url')).toHaveText(DEFAULT_URL)
  await expect(dialog.getByTestId('connect-message')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-verify-message')).toHaveText(VERIFY_MSG)
  await expect(dialog.getByTestId('connect-create-key')).toHaveCount(0)
  await expect(dialog.getByTestId('connect-warn')).toHaveCount(0)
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
