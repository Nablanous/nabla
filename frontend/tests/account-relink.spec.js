// 막힌 계정의 상태와 고치는 길(D483) - Settings › Agents 의 계정 줄과 Usage 탭 카드가 같은 낱말(Not connected · Login expired · Usage unavailable)과
// 같은 단추(Sign in · Sign in again · Change folder · Retry)를 보이고, Change folder 가 계정을 이미 로그인된 다른 폴더에 다시 잇는다.
// 모든 API 와 로그인 터미널은 스텁이다 - 자격 값은 어디에도 없고, 경로는 이 파일에서 지어낸 값이다.
import { test, expect } from './nablaTest.js'
import { stubLoginTerminal } from './login-terminal.js'
import { openConnectAdvanced, openConnectAgents, pickTab } from './frame.js'

const HOUR = 3_600_000
const future = (h) => new Date(Date.now() + h * HOUR).toISOString()
const OLD_DIR = 'C:\\Users\\demo\\.claude-work'
const NEW_DIR = 'C:\\Users\\demo\\.claude-main'
const ACCOUNT_ID = 'claude:agent-claude-work'

const accountDoc = (dir) => ({ vendor: 'claude', label: 'work', config_dir: dir, credentials_ref: `${dir}\\.credentials.json` })

function catalog(state) {
  return { installed: [{
    id: 'claude', name: 'Claude Code', location: 'Windows', distro: null, path: 'C:\\Tools\\claude.exe', agent_id: 'claude',
    enabled: true, default: true, website: 'https://code.claude.com/docs/en/setup', accounts_supported: true,
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: true },
    agents: [
      { id: 'claude', name: 'Claude Code', enabled: true, default: true, account_explicit: false, account: null, relinkable: false },
      { id: 'claude-work', name: 'Claude Code · work', enabled: true, default: false, account_explicit: true,
        account: accountDoc(state.dir), relinkable: true },
    ] }], available: [], distros: [], errors: [] }
}

// 이 계정(claude-work)의 사용량 상태 - `health` 가 'ok' 가 아니면 서버가 주는 실패 모양 그대로다
const FAILURES = {
  expired: { status: 'auth_expired', failure_kind: 'stale-token', error: 'HTTP 401 — re-login required' },
  missing: { status: 'no_auth', failure_kind: 'missing-credentials' },
  network: { status: 'error', failure_kind: 'network', error: 'Usage lookup failed (URLError)' },
}

function usage(state) {
  const asOf = new Date().toISOString()
  const windows = [{ id: 'session', label: 'Session (5h)', percent: 17, resets_at: future(4) }]
  const work = state.health === 'ok'
    ? { id: ACCOUNT_ID, vendor: 'claude', label: 'work', default: false, email: null, plan: 'Max', status: 'ok', as_of: asOf, windows }
    : { id: ACCOUNT_ID, vendor: 'claude', label: 'work', default: false, email: null, plan: null, as_of: asOf, windows: [], ...FAILURES[state.health] }
  // 서버 `usage._quota` 의 모양 - 쿼터를 알면 남은 퍼센트도 있다(Usage 탭의 표가 읽는다)
  const quota = (known) => ({ known, fresh: known, windows: known ? windows : [], remaining_percent: known ? 83 : null })
  return {
    as_of: asOf, providers: {}, local: { by_model: {}, by_agent: {}, days: [] },
    accounts: [
      { id: 'claude', vendor: 'claude', label: null, default: true, email: 'default@example.test', plan: 'Max', status: 'ok', as_of: asOf, windows },
      work,
      ...state.extraAccounts.map((a) => ({ email: null, plan: null, as_of: asOf, windows: [], ...a })),
    ],
    agents: [
      { id: 'claude', name: 'Claude Code', runtime: 'cli', provider_id: 'claude', account_id: 'claude', quota: quota(true) },
      { id: 'claude-work', name: 'Claude Code · work', runtime: 'cli', provider_id: 'claude', account_id: ACCOUNT_ID, quota: quota(state.health === 'ok') },
    ],
  }
}

// 한 시험이 쓰는 스텁 한 벌 - `state` 를 바꾸면 다음 응답이 따라 바뀐다(다시 잇거나 로그인하면 건강해지는 것처럼)
async function stubAccounts(page, { health = 'expired', loggedIn = true, relinkError = null, extraAccounts = [] } = {}) {
  const state = { health, dir: OLD_DIR, relinks: [], usageUrls: [], extraAccounts }
  await page.route('**/api/agent-catalog**', async (route) => {
    const req = route.request()
    if (req.method() === 'PUT' && new URL(req.url()).pathname.endsWith('/config_dir')) {
      state.relinks.push({ url: new URL(req.url()).pathname, body: req.postDataJSON() })
      const error = relinkError && relinkError(req.postDataJSON())
      if (error) return route.fulfill({ status: 400, json: { detail: error } })
      state.dir = req.postDataJSON().config_dir
      state.health = 'ok'
      return route.fulfill({ json: catalog(state) })
    }
    return route.fulfill({ json: catalog(state) })
  })
  await page.route('**/api/registry/roster/*/status*', (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-2)
    return route.fulfill({ json: id === 'claude'
      ? { installed: true, logged_in: true, email: 'default@example.test', login_available: true }
      : { installed: true, logged_in: loggedIn, email: loggedIn ? 'work@example.test' : null, login_available: true } })
  })
  await page.route('**/api/usage*', (route) => {
    state.usageUrls.push(route.request().url())
    return route.fulfill({ json: usage(state) })
  })
  return state
}

async function openSettings(page) {
  await page.goto('/')
  // D670 - 옛 Settings 의 Connections · Agents · Usage accounts · Design assistant 는 Agent Hub › Connect agents 다(계정 메뉴를 거치지 않는다 - D710)
  await openConnectAdvanced(await openConnectAgents(page))
  return page.getByTestId('accounts-claude')
}

test('a login-expired account says so and offers Sign in again and Change folder (and the default account stays quiet)', async ({ page }) => {
  await stubAccounts(page, { health: 'expired' })
  const accounts = await openSettings(page)
  const row = accounts.getByTestId('account-claude-work')
  // 공식 상태는 로그인(true)이지만 사용량 조회는 거절당했다 - 그래서 Sign in 이 그대로 보여야 한다
  // 로그인 줄의 메일은 가린 글이다(D703) - 줄은 `Signed in as` 를 말하고 메일 자리는 가림 글이라 DOM 에 메일이 없다
  const signin = row.getByTestId('account-signin-claude-work')
  await expect(signin).toContainText('Signed in as')
  await expect(signin).not.toContainText('work@example.test')
  await expect(signin.locator('.private-text[data-shown="false"]')).toHaveCount(1)
  await expect(row.getByTestId('account-problem-claude-work')).toHaveText('Login expired')
  await expect(row.getByTestId('account-login-claude-work')).toHaveText('Sign in again')
  await expect(row.getByTestId('account-change-folder-claude-work')).toHaveText('Change folder')
  await expect(row.getByTestId('account-retry-claude-work')).toHaveCount(0)
  await expect(row).toContainText(`CLAUDE_CONFIG_DIR=${OLD_DIR}`)
  const main = accounts.getByTestId('account-claude')
  await expect(main.getByTestId('account-problem-claude')).toHaveCount(0)
  await expect(main.getByTestId('account-login-claude')).toHaveCount(0)
  await expect(main.getByTestId('account-change-folder-claude')).toHaveCount(0)   // CLI 의 기본 프로필은 바꿀 폴더가 없다
})

test('Change folder shows the server rejection in the form, then re-links and re-reads the usage', async ({ page }) => {
  const state = await stubAccounts(page, {
    health: 'expired',
    relinkError: (body) => (body.config_dir.includes('nope') ? 'That folder does not exist' : null),
  })
  const accounts = await openSettings(page)
  const row = accounts.getByTestId('account-claude-work')
  await row.getByTestId('account-change-folder-claude-work').click()
  const form = row.getByTestId('account-relink-claude-work')
  await expect(form).toBeVisible()
  await expect(row.getByTestId('account-change-folder-claude-work')).toHaveAttribute('aria-expanded', 'true')
  // 빈 칸은 서버에 가지 않고 폼이 말한다
  await form.getByRole('button', { name: 'Save folder' }).click()
  await expect(form.getByRole('alert')).toHaveText('Enter the folder you are signed in with')
  expect(state.relinks).toEqual([])
  // 서버가 거절하면 그 사유가 폼 안에 보이고 폼은 열려 있다 - 맨 위 배너에는 올리지 않는다
  await form.getByLabel('New folder for Claude Code · work').fill('C:\\Users\\demo\\nope')
  await form.getByRole('button', { name: 'Save folder' }).click()
  await expect(form.getByTestId('account-relink-error-claude-work')).toHaveText('That folder does not exist')
  await expect(form.getByLabel('New folder for Claude Code · work')).toBeFocused()                  // 고칠 수 있게 입력칸으로 돌아온다
  await expect(page.getByTestId('agent-catalog').getByRole('alert')).toHaveCount(1)
  expect(state.relinks.map((r) => r.body)).toEqual([{ config_dir: 'C:\\Users\\demo\\nope', existing: true }])
  await expect(row).toContainText(`CLAUDE_CONFIG_DIR=${OLD_DIR}`)
  // 올바른 폴더 - 다시 잇고 폼이 닫히고, 새 폴더가 보이고, 사용량이 건강해지면 막힘이 사라진다
  await form.getByLabel('New folder for Claude Code · work').fill(NEW_DIR)
  await form.getByRole('button', { name: 'Save folder' }).click()
  await expect(form).toHaveCount(0)
  expect(state.relinks.at(-1)).toEqual({
    url: '/api/agent-catalog/accounts/claude-work/config_dir', body: { config_dir: NEW_DIR, existing: true } })
  await expect(row).toContainText(`CLAUDE_CONFIG_DIR=${NEW_DIR}`)
  await expect(row.getByTestId('account-problem-claude-work')).toHaveCount(0)
  await expect(row.getByTestId('account-usage-claude-work')).toContainText('17%')
  await expect(row.getByTestId('account-login-claude-work')).toHaveCount(0)
  await expect(row.getByTestId('account-change-folder-claude-work')).toHaveCount(0)
  // 다시 읽기는 캐시 우회(refresh=1)가 아니라 전체 읽기다 - 서버가 이 계정의 캐시만 비웠다
  expect(state.usageUrls.some((u) => !u.includes('refresh=1') && !u.includes('cached=1'))).toBe(true)
})

test('a folder with no saved sign-in is Not connected: Sign in and Change folder; the form can be closed two ways', async ({ page }) => {
  await stubAccounts(page, { health: 'missing', loggedIn: false })
  const accounts = await openSettings(page)
  const row = accounts.getByTestId('account-claude-work')
  await expect(row.getByTestId('account-signin-claude-work')).toContainText('Not signed in')
  await expect(row.getByTestId('account-problem-claude-work')).toHaveText('Not connected')
  await expect(row.getByTestId('account-login-claude-work')).toHaveText('Sign in')
  await row.getByTestId('account-change-folder-claude-work').click()
  await expect(row.getByTestId('account-relink-claude-work')).toBeVisible()
  await row.getByTestId('account-relink-claude-work').getByRole('button', { name: 'Cancel' }).click()      // 폼의 Cancel
  await expect(row.getByTestId('account-relink-claude-work')).toHaveCount(0)
  await row.getByTestId('account-change-folder-claude-work').click()
  await expect(row.getByTestId('account-relink-claude-work')).toBeVisible()
  await row.getByTestId('account-change-folder-claude-work').click()                                     // 단추를 다시 누르면 접힌다
  await expect(row.getByTestId('account-relink-claude-work')).toHaveCount(0)
})

test('another lookup failure is Usage unavailable with Retry, which re-reads without the cache', async ({ page }) => {
  const state = await stubAccounts(page, { health: 'network' })
  const accounts = await openSettings(page)
  const row = accounts.getByTestId('account-claude-work')
  const chip = row.getByTestId('account-problem-claude-work')
  await expect(chip).toHaveText('Usage unavailable')
  await expect(chip).toHaveAttribute('title', /Network error/)
  await expect(row.getByTestId('account-login-claude-work')).toHaveCount(0)        // 로그인돼 있고 로그인 문제가 아니다
  await expect(row.getByTestId('account-change-folder-claude-work')).toHaveCount(0)
  state.health = 'ok'
  await row.getByTestId('account-retry-claude-work').click()
  await expect.poll(() => state.usageUrls.some((u) => u.includes('refresh=1'))).toBe(true)
  await expect(chip).toHaveCount(0)
  await expect(row.getByTestId('account-usage-claude-work')).toContainText('17%')
})

test('Sign in again opens the sign-in card although the CLI says signed in, and re-reads the usage when it ends', async ({ page }) => {
  const state = await stubAccounts(page, { health: 'expired' })
  const term = await stubLoginTerminal(page)
  const accounts = await openSettings(page)
  const row = accounts.getByTestId('account-claude-work')
  await row.getByTestId('account-login-claude-work').click()
  const pane = accounts.getByTestId('sign-in-card')               // 창이 아니라 계정 묶음 안의 카드다(D699)
  await expect(pane).toBeVisible()
  await expect.poll(() => term.opened.map((o) => o.id)).toEqual(['claude-work'])
  state.health = 'ok'                                   // 로그인을 마쳤다 - 이제 사용량 조회가 통한다
  term.exit(0)
  await expect(pane).toHaveCount(0, { timeout: 10_000 })   // 로그인이 확인된 카드는 스스로 닫힌다
  await expect(row.getByTestId('account-problem-claude-work')).toHaveCount(0)
  expect(state.usageUrls.some((u) => u.includes('refresh=1'))).toBe(true)
})

// ── Usage 탭 ─────────────────────────────────────────────────────────

// Usage 탭은 팔레트의 Go to 로 연다 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
async function openUsage(page) {
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')
}

test('Usage cards name the problem and offer the same fixes only where Nabla owns the account', async ({ page }) => {
  // 표시 전용 계정(Settings › Usage accounts) - 소유한 등록이 없다. 같은 낱말은 쓰되 로그인 · 폴더 바꾸기 단추는 없다
  const state = await stubAccounts(page, { health: 'expired', extraAccounts: [
    { id: 'claude:shared-login', vendor: 'claude', label: 'Shared', default: false, status: 'auth_expired', failure_kind: 'stale-token' },
    { id: 'claude:flaky', vendor: 'claude', label: 'Flaky', default: false, status: 'error', failure_kind: 'server' },
  ] })
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: [
    { id: 'claude', name: 'Claude Code', enabled: true, runtime: 'cli', engine: { model_id: 'claude-code' } },
    { id: 'claude-work', name: 'Claude Code · work', enabled: true, runtime: 'cli', engine: { model_id: 'claude-code' }, account: accountDoc(state.dir) },
  ] }))
  await openUsage(page)
  const owned = page.getByTestId(`usage-account-${ACCOUNT_ID}`)
  await expect(owned).toContainText('Login expired')
  await expect(owned.getByTestId(`account-login-${ACCOUNT_ID}`)).toHaveText('Sign in again')
  await expect(owned.getByTestId(`account-change-folder-${ACCOUNT_ID}`)).toHaveText('Change folder')
  await expect(owned.getByTestId(`account-retry-${ACCOUNT_ID}`)).toHaveCount(0)
  // 표시 전용 계정 - 같은 낱말, 단추 없음
  const shared = page.getByTestId('usage-account-claude:shared-login')
  await expect(shared).toContainText('Login expired')
  await expect(shared.getByTestId('usage-fix-claude:shared-login')).toHaveCount(0)
  // 다른 실패 - Usage unavailable 과 Retry 만(어느 계정이든)
  const flaky = page.getByTestId('usage-account-claude:flaky')
  await expect(flaky).toContainText('Usage unavailable')
  await expect(flaky.getByTestId('account-retry-claude:flaky')).toBeVisible()
  await expect(flaky.getByTestId('account-login-claude:flaky')).toHaveCount(0)
  // 기본 계정은 막히지 않았다 - 막대가 곧 상태라 낱말이 없다(D769)
  const healthy = page.getByTestId('usage-account-claude')
  await expect(healthy).toContainText('17% used')
  await expect(healthy.locator('.status-text')).toBeEmpty()
  await expect(page.getByTestId('usage-fix-claude')).toHaveCount(0)
  // 사용량 창도 같은 낱말이다
  await page.getByTestId('sidebar-usage-trigger').click()
  await expect(page.getByTestId(`usage-popover-row-${ACCOUNT_ID}`)).toContainText('Login expired')
  // 다른 조회 실패도 같은 세 이름 중 하나다 - 구체 사유(Server error)는 보조 줄이다
  const flakyRow = page.getByTestId('usage-popover-row-claude:flaky')
  await expect(flakyRow).toContainText('Usage unavailable')
  await expect(flakyRow.getByTestId('usage-popover-reason')).toHaveText('Server error')
  await page.keyboard.press('Escape')
  // Retry - 캐시를 우회해 다시 읽는다
  const before = state.usageUrls.filter((u) => u.includes('refresh=1')).length
  await flaky.getByTestId('account-retry-claude:flaky').click()
  await expect.poll(() => state.usageUrls.filter((u) => u.includes('refresh=1')).length).toBeGreaterThan(before)
  // Change folder - 같은 폼 · 같은 엔드포인트, 성공하면 카드가 건강해진다
  await owned.getByTestId(`account-change-folder-${ACCOUNT_ID}`).click()
  const form = owned.getByTestId(`account-relink-${ACCOUNT_ID}`)
  await form.getByLabel('New folder for Claude Code · work').fill(NEW_DIR)
  await form.getByRole('button', { name: 'Save folder' }).click()
  await expect(form).toHaveCount(0)
  expect(state.relinks.map((r) => r.body)).toEqual([{ config_dir: NEW_DIR, existing: true }])
  await expect(owned).not.toContainText('Login expired')
  await expect(owned).toContainText('17% used')
  await expect(owned.getByTestId(`usage-fix-${ACCOUNT_ID}`)).toHaveCount(0)
})

test('Sign in again from the Usage card opens the inline sign-in card and re-reads when it ends', async ({ page }) => {
  const state = await stubAccounts(page, { health: 'expired' })
  const term = await stubLoginTerminal(page)
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: [
    { id: 'claude', name: 'Claude Code', enabled: true, runtime: 'cli', engine: { model_id: 'claude-code' } },
    { id: 'claude-work', name: 'Claude Code · work', enabled: true, runtime: 'cli', engine: { model_id: 'claude-code' }, account: accountDoc(state.dir) },
  ] }))
  await openUsage(page)
  const owned = page.getByTestId(`usage-account-${ACCOUNT_ID}`)
  await owned.getByTestId(`account-login-${ACCOUNT_ID}`).click()
  await expect(owned.getByTestId('sign-in-card')).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect.poll(() => term.opened.map((o) => o.id)).toEqual(['claude-work'])
  await expect.poll(() => !!term.ws).toBe(true)
  state.health = 'ok'
  term.exit(0)
  await expect(owned).toContainText('17% used')
  await expect(owned).not.toContainText('Login expired')
  expect(state.usageUrls.some((u) => u.includes('refresh=1'))).toBe(true)
})

test('Usage retains a duplicate cleanup receipt after the sign-in card closes', async ({ page }) => {
  const { stubConnect } = await import('./settingsConnectFixtures.js')
  const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
  const { join } = await import('node:path')
  const output = process.env.NABLA_ACCOUNT_DEDUPE_SCREENSHOTS
  await stubConnect(page)
  const state = await stubAccounts(page, { health: 'expired', loggedIn: false })
  let removed = false
  const roster = [
    { id: 'claude', name: 'Claude Code', enabled: true, runtime: 'cli', engine: { model_id: 'claude-code' } },
    { id: 'claude-work', name: 'Claude Code · work', enabled: true, runtime: 'cli', engine: { model_id: 'claude-code' }, account: accountDoc(state.dir) },
  ]
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: removed ? roster.slice(0, 1) : roster }))
  await page.route('**/api/registry/roster/claude-work/status*', (route) => route.fulfill({ json: removed
    ? { installed: true, logged_in: false, duplicate_of: { id: 'claude', name: 'Claude Code' }, duplicate_removed: true, cleanup_pending: true }
    : { installed: true, logged_in: false, login_available: true } }))
  await page.route('**/api/usage*', (route) => {
    const data = usage(state)
    if (removed) { data.accounts = data.accounts.filter((a) => a.id !== ACCOUNT_ID); data.agents = data.agents.filter((a) => a.id !== 'claude-work') }
    return route.fulfill({ json: data })
  })
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  const term = await stubLoginTerminal(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await openUsage(page)
  const owned = page.getByTestId(`usage-account-${ACCOUNT_ID}`)
  await owned.getByTestId(`account-login-${ACCOUNT_ID}`).click()
  await expect.poll(() => term.sockets).toBe(1)
  const card = owned.getByTestId('sign-in-card')
  await card.getByTestId('sign-in-cancel').click()
  await expect(card).toHaveCount(0)
  removed = true
  const notice = page.getByTestId('usage-duplicate-notice')
  await expect(notice).toContainText('This account is already connected.')
  await expect(notice).toContainText('Account removed. Some settings could not be cleared.')
  await expect(owned).toHaveCount(0)
  if (output) await page.screenshot({ path: join(output, 'duplicate-cleanup-warning-usage.png'), animations: 'disabled' })
})

test('Kimi account folders show KIMI_CODE_HOME and Change folder re-links in Advanced and Usage', async ({ page }) => {
  const kimiOld = 'C:\\Users\\demo\\.kimi-code-work'
  const kimiNew = 'C:\\Users\\demo\\.kimi-code-main'
  const kimiAccId = 'kimi:agent-kimi-work'
  const state = { dir: kimiOld, health: 'expired', relinks: [] }
  const kimiAccountDoc = (dir) => ({ vendor: 'kimi', label: 'work', config_dir: dir, credentials_ref: `${dir}\\credentials\\kimi-code.json` })
  const kimiCatalog = () => ({ installed: [{
    id: 'kimi', name: 'Kimi', location: 'Windows', distro: null, path: 'C:\\Tools\\kimi.exe', agent_id: 'kimi',
    enabled: true, default: false, website: 'https://github.com/MoonshotAI/kimi-code', accounts_supported: true,
    account_setup: { env: 'KIMI_CODE_HOME', dir_prefix: 'C:\\Users\\demo\\.kimi-code-', login: true },
    agents: [
      { id: 'kimi', name: 'Kimi', enabled: true, default: false, account_explicit: false, account: null, relinkable: false },
      { id: 'kimi-work', name: 'Kimi · work', enabled: true, default: false, account_explicit: true,
        account: kimiAccountDoc(state.dir), relinkable: true },
    ],
  }], available: [], distros: [], errors: [] })
  const kimiUsage = () => {
    const asOf = new Date().toISOString()
    const windows = [{ id: 'session', label: 'Session (5h)', percent: 25, resets_at: future(4) }]
    const work = state.health === 'ok'
      ? { id: kimiAccId, vendor: 'kimi', label: 'work', default: false, email: null, plan: 'Pro', status: 'ok', as_of: asOf, windows }
      : { id: kimiAccId, vendor: 'kimi', label: 'work', default: false, email: null, plan: null, as_of: asOf, windows: [], ...FAILURES[state.health] }
    const quota = (known) => ({ known, fresh: known, windows: known ? windows : [], remaining_percent: known ? 75 : null })
    return {
      as_of: asOf, providers: {}, local: { by_model: {}, by_agent: {}, days: [] },
      accounts: [
        { id: 'kimi', vendor: 'kimi', label: null, default: true, email: null, plan: 'Pro', status: 'ok', as_of: asOf, windows },
        work,
      ],
      agents: [
        { id: 'kimi', name: 'Kimi', runtime: 'cli', provider_id: 'kimi', account_id: 'kimi', quota: quota(true) },
        { id: 'kimi-work', name: 'Kimi · work', runtime: 'cli', provider_id: 'kimi', account_id: kimiAccId, quota: quota(state.health === 'ok') },
      ],
    }
  }
  await page.route('**/api/agent-catalog**', async (route) => {
    const req = route.request()
    if (req.method() === 'PUT' && new URL(req.url()).pathname.endsWith('/config_dir')) {
      state.relinks.push({ url: new URL(req.url()).pathname, body: req.postDataJSON() })
      state.dir = req.postDataJSON().config_dir
      state.health = 'ok'
      return route.fulfill({ json: kimiCatalog() })
    }
    return route.fulfill({ json: kimiCatalog() })
  })
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: [
    { id: 'kimi', name: 'Kimi', enabled: true, runtime: 'cli', engine: { model_id: 'kimi' } },
    { id: 'kimi-work', name: 'Kimi · work', enabled: true, runtime: 'cli', engine: { model_id: 'kimi' }, account: kimiAccountDoc(state.dir) },
  ] }))
  await page.route('**/api/registry/roster/*/status*', (route) =>
    route.fulfill({ json: { installed: true, logged_in: true, email: null, login_available: true } }))
  await page.route('**/api/usage*', (route) => route.fulfill({ json: kimiUsage() }))

  await page.goto('/')
  await openConnectAdvanced(await openConnectAgents(page))
  const accounts = page.getByTestId('accounts-kimi')
  const row = accounts.getByTestId('account-kimi-work')
  await expect(row).toContainText(`KIMI_CODE_HOME=${kimiOld}`)
  await row.getByTestId('account-change-folder-kimi-work').click()
  const form = row.getByTestId('account-relink-kimi-work')
  await expect(form).toContainText('KIMI_CODE_HOME=<folder>')
  await form.getByLabel('New folder for Kimi · work').fill(kimiNew)
  await form.getByRole('button', { name: 'Save folder' }).click()
  await expect(form).toHaveCount(0)
  expect(state.relinks).toEqual([
    { url: '/api/agent-catalog/accounts/kimi-work/config_dir', body: { config_dir: kimiNew, existing: true } },
  ])
  await expect(row).toContainText(`KIMI_CODE_HOME=${kimiNew}`)

  // Usage 탭의 폴더 바꾸기도 Kimi 는 KIMI_CODE_HOME 을 보인다
  state.health = 'expired'
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')
  const owned = page.getByTestId(`usage-account-${kimiAccId}`)
  await owned.getByTestId(`account-change-folder-${kimiAccId}`).click()
  await expect(owned.getByTestId(`account-relink-${kimiAccId}`)).toContainText('KIMI_CODE_HOME=<folder>')
})
