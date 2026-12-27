// Agent Hub › 에이전트 상세 › Apps 의 줄에 있는 `Sign in`(MK6, agent-apps-gallery PRD §3.1 · §3.3 - 옛 Installed 줄, D517) - `Connect` 로 잇은 앱의 로그인 줄이 흐름에 이어진다:
// OAuth 앱은 제공자의 창, 키 앱은 키 창, 사람이 만든 OAuth 앱(Slack · Google)은 client 자격 창을 거쳐 제공자의 창. 첫 눌림은 `POST .../connections/{app}/sign-in`으로 시작하고,
// 이어 가기는 그 응답의 request.id로 승인한다. 요청 라우트가 없는 판에서는 단추가 꺼져 있다(MK4 의 계약 그대로). 이 파일은 로그인 흐름을 바꾸지 않은 채 단추의 자리만 옮긴 것을 잰다.
// `/api/apps/**` 는 apps-fixtures(MK1 모양)와 apps-connect-fixtures(MK3 모양 + 가짜 OAuth 제공자)가 답한다.
import { test, expect } from './nablaTest.js'
import { AGENTS, conn, openAgentApps, stubApps } from './apps-fixtures.js'
import { CALLBACK_DONE, PROVIDER, expectNoTrace, request, stubConnect } from './apps-connect-fixtures.js'
import { fakeShell } from './frame.js'

const row = (page, agent, app) => page.getByTestId(`installed-row-${agent}-${app}`)
const signIn = (page, agent, app) => page.getByTestId(`sign-in-${agent}-${app}`)
const latest = (connect, agent, app) => connect.requests.filter((r) => r.agent_id === agent && r.app === app).at(-1)

// claude: GitHub(키)와 Notion(OAuth)과 Slack(사람이 만든 OAuth 앱) 모두 `+ Add` 직후라 로그인이 필요하다
const agents = () => [
  { ...AGENTS[0], connections: [
    conn('github', { credential: 'bearer', state: 'sign_in_needed' }), conn('notion', { credential: 'oauth_dcr', state: 'sign_in_needed' }),
    conn('slack', { credential: 'oauth_client', state: 'sign_in_needed' })] },
  AGENTS[1], AGENTS[2], AGENTS[3],
].map((a) => structuredClone(a))

const openInstalled = (page) => openAgentApps(page, 'claude')

test('Sign in on an OAuth app opens the provider window, and the row becomes Connected when it ends there', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  await expect(signIn(page, 'claude', 'notion')).toBeEnabled()
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Sign-in needed')
  const opened = page.context().waitForEvent('page')
  await signIn(page, 'claude', 'notion').click()
  const popup = await opened
  await popup.waitForLoadState('domcontentloaded')
  await expect(popup.getByRole('heading', { name: 'Fake provider' })).toBeVisible()
  // 로그인 중에는 같은 단추가 창을 다시 연다
  await expect(signIn(page, 'claude', 'notion')).toHaveText('Open sign-in page')
  await expect(signIn(page, 'claude', 'notion')).toHaveAttribute('title', 'Open the sign-in page again')
  expect(connect.calls.map((c) => c.path)).toEqual(['/api/apps/agents/claude/connections/notion/sign-in'])
  // 요청은 `Sign in` 이 만들고 승인한 것이다(사람이 Apps 에서 한 일)
  expect(latest(connect, 'claude', 'notion')).toMatchObject({ state: 'approved', origin: { kind: 'apps_tab' }, requested_by: 'session' })
  await popup.getByRole('link', { name: 'Allow' }).click()
  await expect(popup.getByText(CALLBACK_DONE)).toBeVisible()
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  await expect(signIn(page, 'claude', 'notion')).toHaveCount(0)
  expect(latest(connect, 'claude', 'notion').state).toBe('connected')
  // 다른 줄은 그대로 로그인을 기다린다
  await expect(signIn(page, 'claude', 'github')).toBeEnabled()
  await popup.close()
})

// 데스크톱 창의 `window.open` 은 웹 칸이 되고(D193), 웹 칸은 로그인이 끝나고 돌아오는 이 앱의 콜백을 거절한다. 그래서 셸의 출구(`app-signin:openPage`, D861)로 시스템 브라우저에 연다.
// 셸이 무엇을 여는지는 desktop/test/app-signin.test.mjs 가 잰다.
test('in the desktop window Sign in opens the browser through the shell, never a web tab, and says so when it could not', async ({ page }) => {
  await fakeShell(page)
  await page.addInitScript(() => {
    window.__opened = []
    window.__outside = []
    window.__focused = 0
    window.__answer = { ok: false, error: 'open' }
    window.open = (url) => { window.__opened.push(url); return null }
    window.nabla.desktop.appSignIn = { openPage: async (url) => { window.__outside.push(url); return window.__answer } }
    window.nabla.desktop.signIn = { openBrowser: async () => ({ ok: false }), focusWindow: async () => { window.__focused += 1 } }
  })
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  await signIn(page, 'claude', 'notion').click()
  const error = row(page, 'claude', 'notion').getByTestId('installed-error')
  await expect(error).toContainText("Couldn't sign in to Notion")
  await expect(error).toContainText("Couldn't open your browser. Try again.")
  await page.evaluate(() => { window.__answer = { ok: true } })
  await error.getByRole('button', { name: 'Try again' }).click()
  await expect(error).toHaveCount(0)
  await expect(signIn(page, 'claude', 'notion')).toHaveText('Open sign-in page')
  await signIn(page, 'claude', 'notion').click()                                       // 같은 주소를 다시 연다
  await expect.poll(() => page.evaluate(() => window.__outside.length)).toBe(3)
  const outside = await page.evaluate(() => window.__outside)
  expect(outside.every((url) => url.startsWith(`${PROVIDER}/authorize?`))).toBe(true)
  expect(outside[2]).toBe(outside[1])
  // 로그인은 시스템 브라우저에서 끝난다 - 화면은 요청의 상태로 알고, 셸에 창을 앞으로 가져와 달라고 한 번 청한다
  connect.complete(latest(connect, 'claude', 'notion').id)
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  await expect.poll(() => page.evaluate(() => window.__focused)).toBe(1)
  expect(await page.evaluate(() => window.__opened)).toEqual([])
  expect(await page.evaluate(() => window.__browser.state.tabs)).toEqual([])
})

test('Sign in on a key app asks for the key in a dialog; the key goes in the body only, with the request it closes', async ({ page }) => {
  const KEY = 'ghp_synthetic_installed_9876543210abcdefg'
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  await signIn(page, 'claude', 'github').click()
  const dialog = page.getByTestId('key-dialog')
  await expect(dialog.getByRole('heading', { name: 'Paste key for GitHub' })).toBeVisible()
  await expect(dialog.getByText("Saved in this computer's secure storage for Claude Code only.")).toBeVisible()
  await dialog.getByLabel('Key for GitHub').fill(KEY)
  await dialog.getByTestId('key-save').click()
  await expect(dialog).toHaveCount(0)
  await expect(row(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  expect(connect.keys.map((k) => k.value)).toEqual([KEY])
  // 키는 `Sign in` 이 만든 요청의 id 와 함께 가서 서버가 그 요청을 닫는다
  expect(connect.keys[0].requestId).toBe(latest(connect, 'claude', 'github').id)
  expect(latest(connect, 'claude', 'github').state).toBe('connected')
  await expectNoTrace(page, KEY)
})

test('a sign-in under way keeps going while a search hides its row, and the row is Connected once the search is cleared', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  const opened = page.context().waitForEvent('page')
  await signIn(page, 'claude', 'notion').click()
  const popup = await opened
  await popup.waitForLoadState('domcontentloaded')
  await expect(signIn(page, 'claude', 'notion')).toHaveText('Open sign-in page')
  // 다른 앱을 찾는다 - Notion 의 줄은 숨지만 그 줄이 쥔 로그인(요청 추적 · 끝난 뒤의 다시 읽기)은 그대로 돈다
  const search = page.getByTestId('agent-apps-search')
  await search.fill('GitHub')
  await expect(row(page, 'claude', 'notion')).toBeHidden()
  await expect(row(page, 'claude', 'github')).toBeVisible()
  await popup.getByRole('link', { name: 'Allow' }).click()
  await expect(popup.getByText(CALLBACK_DONE)).toBeVisible()
  // 찾는 앱이 없는 검색과 `Show all apps` 를 지나도 같다
  await search.fill('no-such-app')
  await expect(page.getByTestId('agent-apps-none')).toContainText('No apps match')
  await page.getByTestId('agent-apps-clear-search').click()
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  await expect(signIn(page, 'claude', 'notion')).toHaveCount(0)
  expect(latest(connect, 'claude', 'notion').state).toBe('connected')
  await popup.close()
})

test('a key dialog that opens after a search hid its row still shows, and the key still goes in', async ({ page }) => {
  const KEY = 'synthetic-key-for-a-row-the-search-hid'
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  // 시작 응답을 붙들어 두고 그사이 검색어를 친다 - 응답이 오면 키 창은 검색이 숨긴 줄 안에서 열린다(줄 안의 창은 제자리에 그린다)
  let release
  const held = new Promise((resolve) => { release = resolve })
  await page.route('**/api/apps/agents/claude/connections/github/sign-in', async (route) => { await held; return route.fallback() })
  await signIn(page, 'claude', 'github').click()
  const search = page.getByTestId('agent-apps-search')
  await search.fill('Notion')
  await expect(row(page, 'claude', 'github')).toBeHidden()
  release()
  const dialog = page.getByTestId('key-dialog')
  await expect(dialog.getByRole('heading', { name: 'Paste key for GitHub' })).toBeVisible()
  await dialog.getByLabel('Key for GitHub').fill(KEY)
  await dialog.getByTestId('key-save').click()
  await expect(dialog).toHaveCount(0)
  // 창이 닫히면 줄은 다시 검색을 따른다
  await expect(row(page, 'claude', 'github')).toBeHidden()
  await search.fill('')
  await expect(row(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  expect(connect.keys.map((k) => k.value)).toEqual([KEY])
  await expectNoTrace(page, KEY)
})

test('a Remove that ends while a key window from another row is open leaves the focus in that window', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  await stubConnect(page, { apps })
  await openInstalled(page)
  let release
  apps.holdWrite = new Promise((resolve) => { release = resolve })
  await page.getByTestId('installed-remove-claude-notion').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Remove', exact: true }).click()
  // Remove 가 나가 있는 동안 GitHub 줄의 `Sign in` 이 키 창을 연다(줄 안의 SignInFlow)
  await signIn(page, 'claude', 'github').click()
  const dialog = page.getByTestId('key-dialog')
  await expect(dialog.getByRole('heading', { name: 'Paste key for GitHub' })).toBeVisible()
  release()
  // Notion 줄은 `Connect` 로 돌아왔지만 초점은 키 창 안에 그대로다
  await expect(page.getByTestId('agent-app-row-notion')).toBeVisible()
  await expect(page.getByTestId('agent-app-connect-notion')).not.toBeFocused()
  expect(await page.evaluate(() => !!document.activeElement && !!document.activeElement.closest('[data-testid="key-dialog"]'))).toBe(true)
  await dialog.getByTestId('key-cancel').click()
  await expect(dialog).toHaveCount(0)
})

test('Sign in on an app that needs your own sign-in client saves it and then opens the provider window', async ({ page }) => {
  const ID = 'synthetic-installed-client-id-0001'
  const SECRET = 'synthetic-installed-client-secret-0002'
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  await signIn(page, 'claude', 'slack').click()
  const initialId = latest(connect, 'claude', 'slack').id
  const dialog = page.getByTestId('key-dialog')
  await expect(dialog.getByRole('heading', { name: 'Sign-in client for Slack' })).toBeVisible()
  await dialog.getByLabel('Client ID for Slack').fill(ID)
  await dialog.getByLabel('Client secret for Slack').fill(SECRET)
  const opened = page.context().waitForEvent('page')
  await dialog.getByTestId('key-save').click()
  const popup = await opened
  await expect(dialog).toHaveCount(0)
  expect(connect.clients).toEqual({ slack: { id: ID, secret: SECRET } })
  expect(connect.requests).toHaveLength(1)
  expect(latest(connect, 'claude', 'slack').id).toBe(initialId)
  expect(connect.calls.map((c) => c.path.split('/').slice(-1)[0])).toEqual(['sign-in', 'key', 'approve'])
  await popup.getByRole('link', { name: 'Allow' }).click()
  await expect(row(page, 'claude', 'slack').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  await expectNoTrace(page, ID)
  await expectNoTrace(page, SECRET)
  await popup.close()
})

test('Sign in is off, with the reason, in a version that has no request routes', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  await stubConnect(page, { apps, list404: true })
  await openInstalled(page)
  await expect(signIn(page, 'claude', 'github')).toBeDisabled()
  await expect(signIn(page, 'claude', 'github')).toHaveAttribute('title', 'Sign-in is not available on this version yet')
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Sign-in needed')
})

test('Sign in starts fresh after an old expiry and resumes its own request after a failed attempt', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  // 앞의 요청은 만료됐다 - 새 `Sign in` 은 그것을 이어 가지 않고 새 요청을 만든다
  const connect = await stubConnect(page, { apps, requests: [request({ id: 'apr_old', agent_id: 'claude', app: 'notion', state: 'expired', origin: { kind: 'apps_tab' }, requested_by: 'session' })] })
  await openInstalled(page)
  const first = page.context().waitForEvent('page')
  await signIn(page, 'claude', 'notion').click()
  const refused = await first
  await refused.getByRole('link', { name: 'Refuse' }).click()
  await expect.poll(() => latest(connect, 'claude', 'notion').state, { timeout: 10_000 }).toBe('failed')
  await refused.close()
  // 실패 뒤에도 행은 그대로 로그인을 기다리고, 다시 누르면 새 로그인이 열린다(단추는 오래 기다린 뒤 처음 모양으로 돌아와 있다)
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Sign-in needed')
  await expect(signIn(page, 'claude', 'notion')).toHaveText('Sign in', { timeout: 10_000 })
  const second = page.context().waitForEvent('page')
  await signIn(page, 'claude', 'notion').click()
  const again = await second
  await again.getByRole('link', { name: 'Allow' }).click()
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  expect(connect.calls.map((c) => c.path.split('/').slice(-1)[0])).toEqual(['sign-in', 'approve'])
  expect(connect.requests.filter((r) => r.app === 'notion' && r.agent_id === 'claude')).toHaveLength(2)
  await again.close()
})

test('closing and reopening the key dialog resumes the same request', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  await signIn(page, 'claude', 'github').click()
  const initialId = latest(connect, 'claude', 'github').id
  for (let n = 0; n < 2; n += 1) {
    await expect(page.getByTestId('key-dialog')).toBeVisible()
    await page.getByTestId('key-cancel').click()
    await expect(page.getByTestId('key-dialog')).toHaveCount(0)
    await signIn(page, 'claude', 'github').click()
    await expect(page.getByTestId('key-dialog')).toBeVisible()
    expect(connect.requests).toHaveLength(1)
    expect(latest(connect, 'claude', 'github').id).toBe(initialId)
  }
  await page.getByLabel('Key for GitHub', { exact: true }).fill('synthetic-resumed-key-0001')
  await page.getByTestId('key-save').click()
  await expect(row(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Connected')
  expect(connect.keys[0].requestId).toBe(initialId)
  expect(connect.calls.map((c) => c.path.split('/').slice(-1)[0])).toEqual(['sign-in', 'approve', 'approve', 'key'])
})

test('an OAuth timeout restarts sign-in with the same request id', async ({ page }) => {
  await page.clock.install()
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  const first = page.context().waitForEvent('page')
  await signIn(page, 'claude', 'notion').click()
  const oldPopup = await first
  const initialId = latest(connect, 'claude', 'notion').id
  await expect(signIn(page, 'claude', 'notion')).toHaveText('Open sign-in page')
  await page.clock.fastForward(11 * 60_000)
  await expect(signIn(page, 'claude', 'notion')).toHaveText('Sign in')
  const second = page.context().waitForEvent('page')
  await signIn(page, 'claude', 'notion').click()
  const newPopup = await second
  expect(connect.requests).toHaveLength(1)
  expect(latest(connect, 'claude', 'notion').id).toBe(initialId)
  expect(connect.calls.map((c) => c.path.split('/').slice(-1)[0])).toEqual(['sign-in', 'approve'])
  await oldPopup.close()
  await newPopup.close()
})

test('a refused start is one red line on the row, and Try again signs in', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  connect.fail('POST', '/sign-in$', 409, 'This app request expired. Ask the agent to request it again')
  await signIn(page, 'claude', 'notion').click()
  const error = row(page, 'claude', 'notion').getByTestId('installed-error')
  await expect(error.getByText("Couldn't sign in to Notion")).toBeVisible()
  await expect(error.getByText('this app request expired')).toBeHidden()
  await expect(signIn(page, 'claude', 'notion')).toBeHidden()
  const again = error.getByRole('button', { name: 'Try again' })
  await expect(again).toBeFocused()
  const opened = page.context().waitForEvent('page')
  await again.click()
  const popup = await opened
  await expect(error).toHaveCount(0)
  await expect(signIn(page, 'claude', 'notion')).toHaveText('Open sign-in page')
  await popup.close()
})

test('without a browser session Sign in opens the sign-in screen, says so on the row and starts nothing', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  const connect = await stubConnect(page, { apps, session: false })
  await openInstalled(page)
  let popups = 0
  page.context().on('page', () => { popups += 1 })
  await signIn(page, 'claude', 'notion').click()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  await expect(row(page, 'claude', 'notion').getByTestId('installed-error')).toContainText("Couldn't sign in to Notion")
  expect(popups).toBe(0)
  expect(connect.requests).toEqual([])
})

test('Connect records the app on this agent, and the same row then signs in through the provider window', async ({ page }) => {
  const apps = await stubApps(page, { agents: [AGENTS[0], AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a)) })
  const connect = await stubConnect(page, { apps })
  await openInstalled(page)
  await page.getByTestId('agent-app-connect-notion').click()
  const dialog = page.getByTestId('connect-app')
  await expect(dialog.getByTestId('connect-app-next')).toHaveText("After connecting, sign in from this app's row")
  await dialog.getByTestId('connect-app-confirm').click()
  await expect(dialog).toHaveCount(0)
  // 잇기는 기록만 만든다 - 로그인은 아직 열리지 않았고, 줄이 `Sign-in needed` 와 `Sign in` 이 되며 초점이 그 단추로 간다
  expect(connect.calls).toEqual([])
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Sign-in needed')
  await expect(signIn(page, 'claude', 'notion')).toBeFocused()
  const opened = page.context().waitForEvent('page')
  await page.keyboard.press('Enter')
  const popup = await opened
  await popup.getByRole('link', { name: 'Allow' }).click()
  await expect(row(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Connected', { timeout: 10_000 })
  await expect(signIn(page, 'claude', 'notion')).toHaveCount(0)
  expect(latest(connect, 'claude', 'notion')).toMatchObject({ state: 'connected', origin: { kind: 'apps_tab' }, requested_by: 'session' })
  await popup.close()
})
