// 기존 Settings 계정 설정은 Agent Hub 의 Advanced 에 있다. 계정별 로그인 상태와 사용량,
// 등록 후 같은 줄에서 이어지는 로그인 카드를 가짜 API 와 로그인 터미널로 확인한다.
import { test, expect } from './nablaTest.js'
import { stubConnect } from './settingsConnectFixtures.js'
import { stubLoginTerminal } from './login-terminal.js'
import { fakeShell, openConnectAdvanced, openConnectAgents } from './frame.js'

test.beforeEach(async ({ page }) => {
  await stubConnect(page)
})

const future = (h) => new Date(Date.now() + h * 3_600_000).toISOString()

// 로그인 줄의 메일은 가린 글이다(D703) - 줄은 `Signed in as` 를 말하고 메일 자리는 가림 글이라 DOM 에 메일이 없다. 조직 이름은 그대로 선다
async function expectSignedInAs(row, email, { org = '', ...options } = {}) {
  await expect(row).toContainText('Signed in as', options)
  await expect(row).not.toContainText(email)
  await expect(row.locator('.private-text[data-shown="false"]')).toHaveCount(1)
  if (org) await expect(row).toContainText(`(${org})`)
}

test('each account shows its sign-in, its usage bar and a Login while signed out', async ({ page }) => {
  const state = { signedIn: false }
  const term = await stubLoginTerminal(page)
  const account = { vendor: 'claude', label: 'Work', config_dir: 'C:\\Users\\demo\\.claude-work', credentials_ref: 'C:\\Users\\demo\\.claude-work\\.credentials.json' }
  await page.route('**/api/agent-catalog**', (route) => route.fulfill({ json: { installed: [{
    id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, path: 'C:\\Tools\\claude.exe', agent_id: 'claude',
    enabled: true, default: true, website: 'https://code.claude.com/docs/en/setup', accounts_supported: true,
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: true },
    agents: [
      { id: 'claude', name: 'Claude Code', enabled: true, default: true, account_explicit: false, account: null },
      { id: 'claude-work', name: 'Claude Code · Work', enabled: true, default: false, account_explicit: true, account },
    ] }], available: [], distros: [], errors: [] } }))
  await page.route('**/api/registry/roster/*/status*', (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-2)
    if (id === 'claude') return route.fulfill({ json: { installed: true, logged_in: true, email: 'default@example.test', login_available: true } })
    return route.fulfill({ json: state.signedIn
      ? { installed: true, logged_in: true, email: 'work@example.test', org: 'Example Org', login_available: true }
      : { installed: true, logged_in: false, email: null, login_available: true } })
  })
  await page.route('**/api/usage*', (route) => route.fulfill({ json: {
    as_of: new Date().toISOString(), providers: {}, local: { by_model: {}, by_agent: {}, days: [] }, accounts: [],
    agents: [{ id: 'claude-work', provider_id: 'claude', quota: { known: true, windows: [
      { id: 'session', label: 'Session (5h)', percent: 8, resets_at: future(4) },
      { id: 'weekly_all', label: 'Weekly (all)', percent: 22, resets_at: future(90) }] } }] } }))
  await page.goto('/')
  // D670 - 계정 줄(옛 Settings › Agents)은 Agent Hub › Connect agents 의 설치된 도구다(계정 메뉴를 거치지 않는다 - D710)
  const setup = await openConnectAgents(page)
  await openConnectAdvanced(setup)
  const accounts = page.getByTestId('accounts-claude')
  await expectSignedInAs(accounts.getByTestId('account-signin-claude'), 'default@example.test')
  await expect(accounts.getByTestId('account-login-claude')).toHaveCount(0)
  const work = accounts.getByTestId('account-signin-claude-work')
  await expect(work).toContainText('Not signed in')
  await expect(accounts.getByTestId('account-usage-claude-work')).toContainText('22%')
  await accounts.getByTestId('account-login-claude-work').click()
  // 로그인 카드는 계정 줄 안에 열린다.
  const pane = accounts.getByTestId('sign-in-card')
  await expect(pane).toBeVisible()
  await expect.poll(() => term.opened.map((o) => o.id), { timeout: 15000 }).toEqual(['claude-work'])
  state.signedIn = true
  await expectSignedInAs(work, 'work@example.test', { org: 'Example Org', timeout: 15000 })
  await expect(accounts.getByTestId('account-login-claude-work')).toHaveCount(0)
  // 실제 상태 확인이 로그인을 말하면 카드가 `Signed in` 을 잠시 보이고 스스로 닫힌다(D640) - 남은 로그인 세션도 그때 거둔다
  await expect(pane.getByTestId('sign-in-step')).toHaveText('Signed in')
  await expect(pane).toHaveCount(0, { timeout: 10_000 })
  await expect.poll(() => term.closed.length).toBeGreaterThanOrEqual(1)
  await expectSignedInAs(accounts.getByTestId('account-signin-claude-work'), 'work@example.test')    // 설정 창은 그대로 남아 있다
})

test('registering a new-folder account in Settings goes straight to its sign-in card', async ({ page }) => {
  const term = await stubLoginTerminal(page)
  const agents = [{ id: 'claude', name: 'Claude Code', enabled: true, default: true, account_explicit: false, account: null }]
  const posts = []
  await page.route('**/api/agent-catalog**', (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON()
      posts.push(body)
      agents.push({ id: body.id, name: `Claude Code · ${body.label}`, enabled: true, default: false, account_explicit: true,
        account: { vendor: 'claude', label: body.label, config_dir: body.config_dir } })
    }
    return route.fulfill({ json: { installed: [{
      id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, path: 'C:\\Tools\\claude.exe', agent_id: 'claude',
      enabled: true, default: true, website: 'https://code.claude.com/docs/en/setup', accounts_supported: true,
      account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: true }, agents }], available: [], distros: [], errors: [] } })
  })
  await page.route('**/api/registry/roster/*/status*', (route) => route.fulfill({ json: { installed: true, logged_in: false, email: null, login_available: true } }))
  await page.route('**/api/usage*', (route) => route.fulfill({ json: { as_of: new Date().toISOString(), providers: {}, local: { by_model: {}, by_agent: {}, days: [] }, accounts: [], agents: [] } }))
  await page.goto('/')
  // D670 - 계정 줄(옛 Settings › Agents)은 Agent Hub › Connect agents 의 설치된 도구다(계정 메뉴를 거치지 않는다 - D710)
  const setup = await openConnectAgents(page)
  await openConnectAdvanced(setup)
  const accounts = page.getByTestId('accounts-claude')
  await accounts.getByRole('button', { name: 'Add account', exact: true }).click()
  await expect(accounts.getByLabel('Config directory', { exact: true })).toBeHidden()         // 묻는 것은 이름 하나다
  await accounts.getByLabel('Account label', { exact: true }).fill('Work')
  await accounts.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(accounts.getByTestId('sign-in-card')).toBeVisible({ timeout: 15000 })
  await expect.poll(() => term.opened.map((o) => o.id), { timeout: 15000 }).toEqual(['claude-work'])
  expect(posts).toEqual([{ id: 'claude-work', label: 'Work', config_dir: 'C:\\Users\\demo\\.claude-work' }])
})

// 1차 교차 검토 P2 - Settings 의 등록 거절(폴더 충돌)은 폼 안에 서고 Advanced 를 편다. 맨 위 배너로 삼키면 폼이 실패를 몰라 같은 폴더를 다시 보낸다.
test('a folder the server refuses in Settings opens Advanced with the reason inside the form', async ({ page }) => {
  const term = await stubLoginTerminal(page)
  const agents = [{ id: 'claude', name: 'Claude Code', enabled: true, default: true, account_explicit: false, account: null }]
  const posts = []
  const taken = 'C:\\Users\\demo\\.claude-work'
  await page.route('**/api/agent-catalog**', (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON()
      posts.push(body)
      if (body.config_dir === taken) {
        return route.fulfill({ status: 400, json: { detail: 'This folder already exists and is not empty, so it may hold another sign-in. Choose a new folder.' } })
      }
      agents.push({ id: body.id, name: `Claude Code · ${body.label}`, enabled: true, default: false, account_explicit: true,
        account: { vendor: 'claude', label: body.label, config_dir: body.config_dir } })
    }
    return route.fulfill({ json: { installed: [{
      id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, path: 'C:\\Tools\\claude.exe', agent_id: 'claude',
      enabled: true, default: true, website: 'https://code.claude.com/docs/en/setup', accounts_supported: true,
      account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: true }, agents }], available: [], distros: [], errors: [] } })
  })
  await page.route('**/api/registry/roster/*/status*', (route) => route.fulfill({ json: { installed: true, logged_in: false, email: null, login_available: true } }))
  await page.route('**/api/usage*', (route) => route.fulfill({ json: { as_of: new Date().toISOString(), providers: {}, local: { by_model: {}, by_agent: {}, days: [] }, accounts: [], agents: [] } }))
  await page.goto('/')
  // D670 - 계정 줄(옛 Settings › Agents)은 Agent Hub › Connect agents 의 설치된 도구다(계정 메뉴를 거치지 않는다 - D710)
  const setup = await openConnectAgents(page)
  await openConnectAdvanced(setup)
  const accounts = page.getByTestId('accounts-claude')
  await accounts.getByRole('button', { name: 'Add account', exact: true }).click()
  await accounts.getByLabel('Account label', { exact: true }).fill('Work')
  await accounts.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect.poll(() => posts.length).toBe(1)
  // 까닭은 폼 안에 서고, 고칠 칸이 있는 Advanced 가 펴진다. 로그인 카드로 넘어가지 않는다
  await expect(accounts.getByRole('alert')).toContainText('This folder already exists')
  await expect(accounts.getByTestId('account-form-advanced')).toHaveAttribute('open', '')
  const folder = accounts.getByLabel('Config directory', { exact: true })
  await expect(folder).toBeVisible()
  await expect(folder).toHaveValue(taken)
  await expect(page.getByTestId('agent-catalog').locator(':scope > [role="alert"]')).toHaveCount(0)    // 맨 위 배너로 가지 않았다
  expect(term.opened).toEqual([])
  // 다른 폴더로 고쳐 다시 보내면 등록되고 그 계정의 로그인 카드로 이어진다
  await folder.fill('C:\\Users\\demo\\.claude-work-2')
  await accounts.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(accounts.getByTestId('sign-in-card')).toBeVisible({ timeout: 15000 })
  expect(posts.map((p) => p.config_dir)).toEqual([taken, 'C:\\Users\\demo\\.claude-work-2'])
})

// 1차 교차 검토 P1 - 데스크톱 창의 `window.open` 은 웹 칸이 되고(D193) 셸은 그 주소를 탭 파일에 적으며 칸을 보이려고 Settings 를 닫는다(그 안의 로그인 창과 CLI 가 끝난다).
// 그래서 카드는 데스크톱 창에서 셸의 전용 출구(`agent-login:openPage`)로 연다. 가짜 셸은 `window.open` 을 진짜 셸처럼 다룬다 - 웹 칸을 더하고 보이라고 알린다.
// 셸 쪽(그 출구가 탭 파일을 만들지 않고 알림을 보내지 않는다)은 desktop/test/agent-signin.test.mjs 가 진짜 tabs.js 로 잰다.
const SETTINGS_PAGE = 'https://claude.com/cai/oauth/authorize?code=true&client_id=SYNTHETIC&code_challenge=SYNTHETIC-CHALLENGE&state=SYNTHETIC-STATE'

test('in the desktop window the sign-in page opens through the shell, and Settings and the sign-in stay open', async ({ page }) => {
  await fakeShell(page)
  await page.addInitScript(() => {
    window.__opened = []
    window.__outside = []
    window.__outsideAnswer = { ok: true }
    window.open = (url) => { window.__opened.push(url); window.__browser.reveal('bt_signin', url); return null }
    window.nabla.desktop.agentSignIn = { openPage: async (url) => { window.__outside.push(url); return window.__outsideAnswer } }
  })
  const signIn = { kind: 'page', pages: [['claude.com', '/cai/oauth/authorize'], ['claude.ai', '/oauth/authorize']], code: false, paste: true }
  const term = await stubLoginTerminal(page, { signIn })
  const account = { vendor: 'claude', label: 'Work', config_dir: 'C:\\Users\\demo\\.claude-work' }
  await page.route('**/api/agent-catalog**', (route) => route.fulfill({ json: { installed: [{
    id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, path: 'C:\\Tools\\claude.exe', agent_id: 'claude',
    enabled: true, default: true, website: 'https://code.claude.com/docs/en/setup', accounts_supported: true,
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: true },
    agents: [
      { id: 'claude', name: 'Claude Code', enabled: true, default: true, account_explicit: false, account: null },
      { id: 'claude-work', name: 'Claude Code · Work', enabled: true, default: false, account_explicit: true, account },
    ] }], available: [], distros: [], errors: [] } }))
  await page.route('**/api/registry/roster/*/status*', (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-2)
    return route.fulfill({ json: { installed: true, logged_in: id === 'claude', email: null, login_available: true } })
  })
  await page.route('**/api/usage*', (route) => route.fulfill({ json: { as_of: new Date().toISOString(), providers: {}, local: { by_model: {}, by_agent: {}, days: [] }, accounts: [], agents: [] } }))
  await page.goto('/')
  // D670 - 계정 줄(옛 Settings › Agents)은 Agent Hub › Connect agents 의 설치된 도구다(계정 메뉴를 거치지 않는다 - D710)
  const setup = await openConnectAgents(page)
  await openConnectAdvanced(setup)
  const settings = page.getByTestId('agent-hub-setup')
  const accounts = page.getByTestId('accounts-claude')
  await accounts.getByTestId('account-login-claude-work').click()
  const pane = accounts.getByTestId('sign-in-card')
  await expect.poll(() => term.sockets).toBe(1)
  term.prompt({ url: SETTINGS_PAGE, paste: true })
  await pane.getByTestId('sign-in-open').click()
  await expect.poll(() => page.evaluate(() => window.__outside)).toEqual([SETTINGS_PAGE])
  expect(await page.evaluate(() => window.__opened)).toEqual([])                      // 웹 칸 길(window.open)에 들어서지 않았다
  expect(await page.evaluate(() => window.__browser.state.tabs)).toEqual([])          // 셸의 칸 목록 · 탭 파일에 주소가 없다
  await page.waitForTimeout(300)
  await expect(settings).toBeVisible()                                                 // 칸 보이기가 Settings 를 닫지 않았다
  await expect(pane).toBeVisible()
  await expect(pane.getByTestId('sign-in-paste')).toBeVisible()                        // 로그인은 이어진다 - 코드를 붙여 넣을 칸이 그대로다
  expect(term.closed).toEqual([])
  await expect(pane.getByTestId('sign-in-open-failed')).toHaveCount(0)
  // 셸이 열지 못했다고 답하면 카드가 그렇게 말하고, 그래도 window.open 으로 물러나지 않는다
  await page.evaluate(() => { window.__outsideAnswer = { ok: false, error: 'open' } })
  await pane.getByTestId('sign-in-open').click()
  await expect(pane.getByTestId('sign-in-open-failed')).toHaveText("Couldn't open your browser - the address is in the terminal output.")
  expect(await page.evaluate(() => window.__opened)).toEqual([])
  await expect(settings).toBeVisible()
})
