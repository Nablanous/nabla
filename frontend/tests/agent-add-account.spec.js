// Agents › Add another account 에서 이미 등록된 Claude Code 의 두 번째 계정을 등록하고 Sign in 으로 잇는지 검사한다(D187).
// 실제 콘솔이나 실제 ~/.claude* 경로는 절대 건드리지 않는다 — 모든 API 를 스텁한다.
import { test, expect } from './nablaTest.js'
import { stubLoginTerminal } from './login-terminal.js'
import { openAddAgent } from './addAgent.js'

test('Agents › Add another account registers another Claude Code account and its Sign in opens the official sign-in', async ({ page }) => {
  const roster = [
    { id: 'claude', name: 'Claude Code', runtime: 'cli', enabled: true, engine: { model_id: 'claude-code', command: 'claude' } },
  ]
  const accountPosts = []
  let terminalCalls = 0
  let rejectDuplicate = false

  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: roster }))
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({ json: { added: [], skipped: [], errors: [], disabled_models: [] } }))
  await page.route('**/api/registry/setup', (route) => route.fulfill({ json: {} }))
  await page.route('**/api/registry/roster/*/status*', (route) => {
    const url = route.request().url()
    const isNew = url.includes('/claude-work/status')
    return route.fulfill({
      json: {
        installed: true,
        logged_in: !isNew,
        email: isNew ? null : 'primary@example.com',
        key: 'not_needed',
        login_available: true,
      },
    })
  })
  await page.route('**/api/registry/roster/scan*', (route) =>
    route.fulfill({
      json: [
          {
            id: 'claude',
            name: 'Claude Code',
            command: 'claude',
            path: 'C:\\Tools\\claude.exe',
            status: 'in_roster',
            logged_in: true,
            account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\demo\\.claude-', login: true },
          },
          {
            id: 'codex',
            name: 'Codex',
            command: 'codex',
            path: null,
            status: 'not_found',
            logged_in: null,
            account_setup: { env: 'CODEX_HOME', dir_prefix: 'C:\\Users\\demo\\.codex-', login: true },
          },
      ],
    }),
  )
  await page.route('**/api/agent-catalog/claude/accounts', async (route) => {
    const body = route.request().postDataJSON()
    if (rejectDuplicate) {
      return route.fulfill({ status: 400, json: { detail: "This account directory is already registered as 'claude'" } })
    }
    accountPosts.push(body)
    roster.push({
      id: body.id,
      name: `Claude Code · ${body.label}`,
      runtime: 'cli',
      enabled: true,
      engine: { model_id: 'claude-code', command: 'claude', env: { CLAUDE_CONFIG_DIR: body.config_dir } },
      account: { vendor: 'claude', label: body.label, config_dir: body.config_dir, credentials_ref: `${body.config_dir}\\.credentials.json` },
    })
    return route.fulfill({ json: { installed: [], available: [], distros: [], errors: [] } })
  })
  const term = await stubLoginTerminal(page)                 // 로그인은 앱 안 창이다(D474) - 세션 · 스트림 · 회수까지 스텁
  await page.route('**/api/terminals', (route) => {
    if (route.request().method() === 'POST') terminalCalls += 1
    return route.fulfill({ status: 500, json: { detail: 'Unexpected terminal call' } })
  })

  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  // Add another account 창에는 계정을 들일 수 있는 행만 선다 - not_found 인 codex 는 없다
  const dialog = await openAddAgent(page, 'account')
  await expect(dialog.getByTestId('catalog-row-codex')).toHaveCount(0)
  const addAccountBtn = dialog.getByTestId('catalog-add-account-claude')
  await expect(addAccountBtn).toBeVisible()
  await addAccountBtn.click()

  const form = dialog.getByTestId('catalog-account-form-claude')
  await expect(form).toBeVisible()
  await expect(form.locator('input[type="password"]')).toHaveCount(0)

  // D640 - 묻는 것은 이름 하나다. 폴더 · 아이디는 그 이름에서 짓고 Advanced 아래에 접혀 있다
  const advanced = form.getByTestId('account-form-advanced')
  await expect(advanced).toHaveJSProperty('open', false)
  await expect(form.getByLabel('Config directory', { exact: true })).toBeHidden()
  await expect(form.getByLabel('Account ID', { exact: true })).toBeHidden()
  await form.getByLabel('Account label', { exact: true }).fill('Work')
  await expect(form.getByLabel('Config directory', { exact: true })).toHaveValue('C:\\Users\\demo\\.claude-work')
  await expect(form.getByLabel('Account ID', { exact: true })).toHaveValue('claude-work')

  // 400 오류가 폼 안에 그대로 보이고 폼이 닫히지 않는다 - 폴더 때문이면 Advanced 를 펴서 그 칸을 보인다. 실패한 등록은 로그인 카드로 넘어가지 않는다
  rejectDuplicate = true
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(form.getByRole('alert')).toContainText("This account directory is already registered as 'claude'")
  await expect(form).toBeVisible()
  await expect(advanced).toHaveJSProperty('open', true)
  await expect(form.getByLabel('Config directory', { exact: true })).toBeVisible()
  await expect(page.getByTestId('sign-in-card')).toHaveCount(0)
  expect(term.opened).toEqual([])

  // 정상 등록 → POST 몸통 확인 · 성공 줄 · 곧바로 로그인 카드(단추를 한 번 더 누르지 않는다)
  rejectDuplicate = false
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(dialog.getByTestId('sign-in-card')).toBeVisible()               // 창 안의 카드다(D699)
  await expect.poll(() => term.opened.map((o) => o.id)).toEqual(['claude-work'])
  expect(accountPosts).toEqual([
    { id: 'claude-work', label: 'Work', config_dir: 'C:\\Users\\demo\\.claude-work' },
  ])
  const msg = dialog.getByTestId('catalog-account-msg-claude')
  await expect(msg).toContainText('Added Claude Code · Work.')
  await expect(msg).not.toContainText('claude-work')                  // 계정 id 는 말하지 않는다
  expect(terminalCalls).toBe(0)
})

// D198 — 새 계정은 기본이 새 폴더다. 쓰던 프로필 이름과 겹친 제안 폴더는 서버가 거절하고, 기존 폴더는 체크해야 그대로 등록한다.
// Login 뒤에는 공식 `claude auth status` 가 로그인으로 바뀌는 순간 같은 줄이 "Signed in as …" 로 바뀐다. 모든 API 는 스텁이다.
async function accountFixture(page) {
  const roster = [{ id: 'claude', name: 'Claude Code', runtime: 'cli', enabled: true, engine: { model_id: 'claude-code', command: 'claude' } }]
  const state = { posts: [], signedIn: false, term: null }
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: roster }))
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({ json: { added: [], skipped: [], errors: [], disabled_models: [] } }))
  await page.route('**/api/registry/setup', (route) => route.fulfill({ json: {} }))
  await page.route('**/api/registry/roster/*/status*', (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-2)
    if (id !== 'claude-work') return route.fulfill({ json: { installed: true, logged_in: true, email: 'primary@example.test', key: 'not_needed', login_available: true } })
    return route.fulfill({ json: state.signedIn
      ? { installed: true, logged_in: true, email: 'work@example.test', org: 'Example Org', key: 'not_needed', login_available: true,
          readiness: { state: 'ready', reason: 'Signed in as work@example.test (Example Org)' } }
      : { installed: true, logged_in: false, email: null, key: 'not_needed', login_available: true,
          readiness: { state: 'offline', reason: 'Not signed in — use Login' } } })
  })
  await page.route('**/api/registry/roster/scan*', (route) => route.fulfill({ json: [{
    id: 'claude', name: 'Claude Code', command: 'claude', path: 'C:\Tools\claude.exe', status: 'in_roster', logged_in: true,
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\Users\demo\.claude-', login: true } }] }))
  await page.route('**/api/agent-catalog/claude/accounts', async (route) => {
    const body = route.request().postDataJSON()
    state.posts.push(body)
    if (body.config_dir.endsWith('.claude-personal') && body.existing !== true) {
      return route.fulfill({ status: 400, json: { detail: "This folder already exists and is not empty, so it may hold another sign-in. Choose a new folder such as C:\Users\demo\.claude-personal-2, or tick 'Use an existing folder' to register this one as it is" } })
    }
    roster.push({ id: body.id, name: `Claude Code · ${body.label}`, runtime: 'cli', enabled: true,
      engine: { model_id: 'claude-code', command: 'claude', env: { CLAUDE_CONFIG_DIR: body.config_dir } },
      account: { vendor: 'claude', label: body.label, config_dir: body.config_dir, credentials_ref: `${body.config_dir}\.credentials.json` } })
    return route.fulfill({ json: { installed: [], available: [], distros: [], errors: [] } })
  })
  state.term = await stubLoginTerminal(page)                // 로그인은 앱 안 창이다(D474)
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const dialog = await openAddAgent(page, 'account')                 // `Add agent ▾` › Add another account - 계정을 들일 수 있는 행만 선다
  await dialog.getByTestId('catalog-add-account-claude').click()
  return { state, dialog, form: dialog.getByTestId('catalog-account-form-claude') }
}

test('a suggested folder that already holds a profile is refused until Use an existing folder is ticked', async ({ page }) => {
  const { state, form } = await accountFixture(page)
  await form.getByLabel('Account label', { exact: true }).fill('Personal')
  await expect(form.getByLabel('Config directory', { exact: true })).toHaveValue('C:\Users\demo\.claude-personal')
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(form.getByRole('alert')).toContainText("tick 'Use an existing folder'")
  await expect(form.getByTestId('account-form-advanced')).toHaveJSProperty('open', true)    // 폴더 때문이다 - 고칠 칸을 편다
  expect(state.posts.at(-1)).toEqual({ id: 'claude-personal', label: 'Personal', config_dir: 'C:\Users\demo\.claude-personal' })
  // 체크하면 제안 폴더를 비우고, 사람이 고른 기존 폴더를 existing: true 로 보낸다
  await form.getByLabel('Use an existing folder that is already signed in').check()
  await expect(form.getByLabel('Config directory', { exact: true })).toHaveValue('')
  await expect(form.getByTestId('account-form-hint')).toContainText('keeps the sign-in that is already there')
  await form.getByLabel('Config directory', { exact: true }).fill('C:\Users\demo\.claude-personal')
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect.poll(() => state.posts.at(-1)).toEqual({ id: 'claude-personal', label: 'Personal',
    config_dir: 'C:\Users\demo\.claude-personal', existing: true })
  // 이미 로그인된 폴더를 고른 등록은 로그인 카드를 열지 않는다(D640)
  await expect(page.getByTestId('sign-in-card')).toHaveCount(0)
  expect(state.term.opened).toEqual([])
})

test('Register goes straight to the sign-in card, and the line turns into Signed in as … by itself', async ({ page }) => {
  const { state, dialog, form } = await accountFixture(page)
  await form.getByLabel('Account label', { exact: true }).fill('Work')
  await expect(form.getByTestId('account-form-hint')).toContainText('creates a new empty folder')
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  const pane = dialog.getByTestId('sign-in-card')
  await expect(pane).toBeVisible()                                // 단추를 한 번 더 누르지 않는다(D640)
  await expect.poll(() => state.term.opened.map((o) => o.id)).toEqual(['claude-work'])
  const msg = dialog.getByTestId('catalog-account-msg-claude')
  await expect(msg).toContainText('Added Claude Code · Work.')
  state.signedIn = true                                          // 사용자가 브라우저에서 로그인을 마쳤고 CLI 가 자격을 썼다
  // 메일은 가린 글이다(D703) - 줄이 바뀐 뒤 눈 단추를 눌러야 선다
  const signedIn = dialog.getByTestId('catalog-account-signed-in-claude')
  await expect(signedIn).toContainText('Signed in as', { timeout: 15000 })
  await expect(signedIn).not.toContainText('work@example.test')
  await expect(signedIn.locator('.private-text[data-shown="false"]')).toHaveCount(1)
  await expect(signedIn).toContainText('(Example Org)')
  await expect(dialog.getByTestId('catalog-account-login-claude')).toHaveCount(0)
  await expect(pane).toHaveCount(0, { timeout: 10_000 })          // 실제 상태 확인이 로그인을 말하자 카드가 스스로 닫혔다
})

test('two quick Register presses send one registration', async ({ page }) => {
  const { state, dialog, form } = await accountFixture(page)
  let release
  const held = new Promise((resolve) => { release = resolve })
  await page.route('**/api/agent-catalog/claude/accounts', async (route) => { await held; return route.fallback() })
  await form.getByLabel('Account label', { exact: true }).fill('Work')
  await form.locator('form').evaluate((f) => { f.requestSubmit(); f.requestSubmit() })      // 같은 틱의 두 번 - 단추가 꺼지기 전이다
  await page.waitForTimeout(200)
  release()
  await expect(dialog.getByTestId('sign-in-card')).toBeVisible()
  await expect.poll(() => state.term.opened.map((o) => o.id)).toEqual(['claude-work'])   // 창이 xterm 을 띄운 뒤에 로그인을 연다
  expect(state.posts).toHaveLength(1)
})

test('Add & sign in adds the account in one click, with no label or folder to invent, and opens its sign-in card in place', async ({ page }) => {
  const roster = [{ id: 'claude', name: 'Claude Code', runtime: 'cli', enabled: true, engine: { model_id: 'claude-code', command: 'claude' } }]
  const posts = []
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: roster }))
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({ json: { added: [], skipped: [], errors: [], disabled_models: [] } }))
  await page.route('**/api/registry/setup', (route) => route.fulfill({ json: {} }))
  await page.route('**/api/registry/roster/*/status*', (route) => {
    const fresh = new URL(route.request().url()).pathname.split('/').at(-2) === 'claude-2'
    return route.fulfill({ json: { installed: true, logged_in: !fresh, email: fresh ? null : 'primary@example.test', key: 'not_needed', login_available: true } })
  })
  await page.route('**/api/registry/roster/scan*', (route) => route.fulfill({ json: [{
    id: 'claude', name: 'Claude Code', command: 'claude', path: 'C:\Tools\claude.exe', status: 'in_roster', logged_in: true,
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\Users\demo\.claude-', login: true } }] }))
  await page.route('**/api/agent-catalog/claude/accounts', async (route) => {
    posts.push(route.request().postDataJSON())
    // 서버가 이름표 · 아이디 · 새 폴더를 고르고 만든 계정의 아이디를 싣는다
    const made = { id: 'claude-2', name: 'Claude Code · Account 2' }
    roster.push({ ...made, runtime: 'cli', enabled: true, engine: { model_id: 'claude-code', command: 'claude' },
      account: { vendor: 'claude', label: 'Account 2', config_dir: 'C:\Users\demo\.claude-account-2' } })
    return route.fulfill({ json: { installed: [{ id: 'claude', name: 'Claude Code', agents: [made] }], available: [], distros: [], errors: [], account_id: made.id } })
  })
  const term = await stubLoginTerminal(page)
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const dialog = await openAddAgent(page, 'account')
  await dialog.getByTestId('catalog-quick-add-claude').click()
  await expect.poll(() => posts).toEqual([{ auto: true }])
  await expect(dialog.getByTestId('catalog-account-form-claude')).toHaveCount(0)
  await expect(dialog.getByTestId('catalog-account-msg-claude')).toContainText('Added Claude Code · Account 2.')
  await expect(dialog.getByTestId('sign-in-card')).toBeVisible()
  await expect.poll(() => term.opened.map((o) => o.id)).toEqual(['claude-2'])
  // 이름표 · 폴더를 고르는 길은 따로 있다
  await dialog.getByTestId('catalog-add-account-claude').click()
  await expect(dialog.getByTestId('catalog-account-form-claude')).toBeVisible()
})

for (const leaveTab of [false, true]) test(`Add another account keeps a late duplicate cleanup receipt after the card closes (${leaveTab ? 'leave Hub tab' : 'stay'})`, async ({ page }) => {
  const { stubConnect, CATALOG, ROSTER, STATUSES } = await import('./settingsConnectFixtures.js')
  const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
  const { railItem } = await import('./frame.js')
  const { join } = await import('node:path')
  const output = process.env.NABLA_ACCOUNT_DEDUPE_SCREENSHOTS
  const roster = structuredClone(ROSTER)
  const catalog = structuredClone(CATALOG)
  const made = { id: 'claude-2', name: 'Claude Code · Account 2', runtime: 'cli', enabled: true, harness_id: 'claude',
    engine: { model_id: 'claude-code' }, account: { vendor: 'claude', label: 'Account 2' } }
  const { state, writes } = await stubConnect(page, { roster, catalog, statuses: STATUSES, onWrite: ({ method, path, state }) => {
    if (method !== 'POST' || path !== '/api/agent-catalog/claude/accounts') return null
    roster.push(made)
    state.statuses[made.id] = { installed: true, logged_in: false, login_available: true }
    return { json: { ...catalog, account_id: made.id, installed: [{ id: 'claude', name: 'Claude Code', agents: [made] }] } }
  } })
  await page.route('**/api/registry/roster/scan*', (route) => route.fulfill({ json: [{
    id: 'claude', name: 'Claude Code', command: 'claude', path: 'C:/Tools/claude.exe', status: 'in_roster', logged_in: true,
    account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:/Users/demo/.claude-', login: true } }] }))
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  const term = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['claude.com', '/cai/oauth/authorize']], code: false, paste: true } })
  await page.setViewportSize({ width: 1440, height: 900 })
  if (leaveTab) await page.clock.install()
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const dialog = await openAddAgent(page, 'account')
  await dialog.getByTestId('catalog-quick-add-claude').click()
  await expect.poll(() => term.sockets).toBe(1)
  term.prompt({ url: 'https://claude.com/cai/oauth/authorize?code=true&state=SYNTH', paste: true })
  const card = dialog.getByTestId('sign-in-card')
  await card.getByLabel('Code from the sign-in page').fill('SYNTH-CODE')
  await card.getByTestId('sign-in-paste-send').click()
  await expect.poll(() => term.typed.includes('\r')).toBe(true)
  await card.getByTestId('sign-in-cancel').click()
  await expect(card).toHaveCount(0)
  if (leaveTab) {
    await dialog.getByTestId('add-agent-done').click()
    await expect(dialog).toHaveCount(0)
    await railItem(page, 'Chat').click()
    await expect(page.getByTestId('agent-hub')).not.toBeVisible()
    await page.clock.fastForward(31_000)
  }
  roster.splice(roster.indexOf(made), 1)
  state.statuses[made.id] = { installed: true, logged_in: false, duplicate_of: { id: 'claude', name: 'Claude Code' },
    duplicate_removed: true, cleanup_pending: true }
  if (leaveTab) {
    let received = false
    const record = async (res) => {
      if (res.url().includes(`/roster/${made.id}/status?fresh=1`) && (await res.json().catch(() => null))?.cleanup_pending) received = true
    }
    page.on('response', record)
    await expect(async () => {
      await page.clock.fastForward(16_000)
      await expect.poll(() => received, { timeout: 2000 }).toBe(true)
    }).toPass({ timeout: 10000 })
    page.off('response', record)
    delete state.statuses[made.id]
    await page.clock.fastForward(61_000)
    await railItem(page, 'Agent Hub').click()
    await expect(page.getByTestId('agent-hub')).toBeVisible()
  }
  const notice = leaveTab ? page.getByTestId('agent-hub').getByTestId('toast') : dialog.getByTestId('catalog-account-duplicate-claude')
  await expect(notice).toContainText('This account is already connected.')
  await expect(notice).toContainText('Account removed. Some settings could not be cleared.')
  await expect(dialog.getByTestId('catalog-account-msg-claude')).toHaveCount(0)
  expect(writes.filter((w) => w.method === 'DELETE')).toHaveLength(0)
  if (output && !leaveTab) await page.screenshot({ path: join(output, 'duplicate-cleanup-warning-add-account.png'), animations: 'disabled' })
})
