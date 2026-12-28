// Providers 의 계정 목록에서 계정을 더하고 이름을 바꾼다(D884). 더하는 곳은 목록의 끝 하나다 - Agent Hub 의 ⋯ 와 Advanced 에는 없다.
//
// 재는 것
//   · 폴더를 고르는 폼(D173 · D187 · D198 · D640): 묻는 것은 이름 하나이고 폴더 · 아이디는 접힌 Advanced 에 있다. 서버의 거절은 폼 안에 서고 폴더 때문이면 Advanced 를 편다.
//     등록이 끝나면 새 계정의 줄 안에서 곧바로 로그인 카드가 서고, 로그인이 확인되면 그 줄이 스스로 `Signed in as` 로 바뀐다. 이미 로그인된 폴더는 카드를 열지 않는다.
//   · 이름 바꾸기: 메뉴의 Rename… 하나다. 거절된 이름은 그 줄에 까닭이 서고 이름은 그대로다. 이름이 메일이면 화면에도 묻는 칸에도 메일을 적지 않는다(D703).
//   · 계정이 하나인 공급자(Grok)도 같은 줄이다. WSL 의 계정은 어느 WSL 인지 말하고, 이 PC 에 깔려 있기만 한 것은 목록 끝의 단추 하나로 들인다.
// 실제 콘솔이나 실제 ~/.claude* 경로는 건드리지 않는다 - 모든 API 가 스텁이다. 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py agent-add-account.spec.js
import { test, expect } from './nablaTest.js'
import { openAccountActions, openAccountForm, openConnectAdvanced, pickProvider } from './frame.js'
import { stubLoginTerminal } from './login-terminal.js'
import { CATALOG, ROSTER, STATUSES, openSettings, stubConnect } from './settingsConnectFixtures.js'

const PREFIX = 'C:\\Users\\demo\\.claude-'
const ACCOUNTS = '/api/agent-catalog/claude/accounts'
const TAKEN = 'This folder already exists and is not empty, so it may hold another sign-in. Choose a new folder.'

/**
 * Claude 의 상세를 연 화면. `refuse(body)` 가 글을 돌려주면 서버가 그 까닭으로 등록을 거절한다. 등록된 계정은 로스터와 설치 표에 함께 선다(서버의 답과 같다).
 * `accounts` 는 처음부터 있는 더한 계정이다
 */
async function claude(page, { refuse = () => null, accounts = [], hold = null, onWrite = () => null } = {}) {
  const roster = structuredClone(ROSTER)
  const statuses = structuredClone(STATUSES)
  const catalog = structuredClone(CATALOG)
  const install = catalog.installed.find((row) => row.id === 'claude')
  Object.assign(install, { accounts_supported: true, account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: PREFIX, login: true },
    agents: [{ id: 'claude', name: 'Claude Code', title: 'Claude Code', enabled: true, default: true, account_explicit: false }] })
  const register = ({ id, label, config_dir, name = `Claude Code · ${label}` }, status) => {
    const account = { vendor: 'claude', label, config_dir }
    roster.push({ id, name, harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base', account })
    install.agents.push({ id, name, title: label, enabled: true, default: false, account_explicit: true, relinkable: true, removable: true, account })
    server.statuses[id] = { id, installed: true, logged_in: false, login_available: true, ...status }
  }
  const { writes, state: server } = await stubConnect(page, { roster, catalog, statuses, onWrite: async (write) => {
    if (write.method !== 'POST' || write.path !== ACCOUNTS) return onWrite({ ...write, catalog, install })
    if (hold) await hold
    const detail = refuse(write.body)
    if (detail) return { status: 400, json: { detail } }
    register(write.body, write.body.existing ? { logged_in: true, email: 'personal@example.test' } : {})
    return { json: { ...catalog, account_id: write.body.id } }
  } })
  for (const account of accounts) register(account, account.status)
  const term = await stubLoginTerminal(page)                 // 로그인은 앱 안의 카드다(D474 · D699) - 세션 · 스트림 · 회수까지 스텁
  const setup = await openSettings(page)
  await pickProvider(setup, 'sub-claude')
  return { setup, term, server, posts: () => writes.filter((w) => w.method === 'POST' && w.path === ACCOUNTS).map((w) => w.body), writes }
}
const line = (setup, id) => setup.getByTestId(`connect-account-${id}`)
const titles = (setup, sub) => setup.getByTestId(`connect-sub-${sub}`).getByRole('region', { name: 'Accounts' }).locator('.settings-row-title')

test('the folder form asks one name, keeps a refused folder in place with the reason, and a new account signs in inside its own line', async ({ page }) => {
  const { setup, term, server, posts } = await claude(page, { refuse: (body) => (body.config_dir === `${PREFIX}work` ? TAKEN : null) })
  const form = await openAccountForm(setup, 'claude')
  await expect(form.locator('input[type="password"]')).toHaveCount(0)

  // D640 - 묻는 것은 이름 하나다. 폴더 · 아이디는 그 이름에서 짓고 Advanced 아래에 접혀 있다
  const advanced = form.getByTestId('account-form-advanced')
  const folder = form.getByLabel('Config directory', { exact: true })
  await expect(advanced).toHaveJSProperty('open', false)
  await expect(folder).toBeHidden()
  await expect(form.getByLabel('Account ID', { exact: true })).toBeHidden()
  await expect(form.getByTestId('account-form-hint')).toContainText('creates a new empty folder')
  await form.getByLabel('Account label', { exact: true }).fill('Work')
  await expect(folder).toHaveValue(`${PREFIX}work`)
  await expect(form.getByLabel('Account ID', { exact: true })).toHaveValue('claude-work')

  // 거절된 폴더 - 까닭은 폼 안에 서고 고칠 칸이 있는 Advanced 가 펴진다. 로그인으로 넘어가지 않는다
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(form.getByRole('alert')).toContainText('This folder already exists')
  await expect(advanced).toHaveJSProperty('open', true)
  await expect(folder).toBeVisible()
  await expect(folder).toHaveValue(`${PREFIX}work`)
  await expect(setup.getByTestId('sign-in-card')).toHaveCount(0)
  expect(term.opened).toEqual([])

  // 다른 폴더로 고쳐 보내면 새 계정이 목록에 서고, 그 줄 안에서 곧바로 로그인 카드가 선다(단추를 한 번 더 누르지 않는다)
  await folder.fill(`${PREFIX}work-2`)
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(form).toHaveCount(0)
  await expect(titles(setup, 'claude')).toHaveText(['Claude Code', 'Work'])
  const work = line(setup, 'claude-work')
  const card = work.getByTestId('sign-in-card')
  await expect(card).toBeVisible()
  await expect.poll(() => term.opened.map((o) => o.id)).toEqual(['claude-work'])
  expect(posts()).toEqual([
    { id: 'claude-work', label: 'Work', config_dir: `${PREFIX}work` },
    { id: 'claude-work', label: 'Work', config_dir: `${PREFIX}work-2` },
  ])

  // 사람이 브라우저에서 로그인을 마쳤다 - 확인되는 순간 카드가 닫히고 그 줄이 스스로 말한다. 메일은 가린 글이다(D703)
  server.statuses['claude-work'] = { ...server.statuses['claude-work'], logged_in: true, email: 'work@example.test', org: 'Example Org' }
  const meta = work.getByTestId('connect-account-claude-work-meta')
  await expect(meta).toContainText('Signed in as', { timeout: 15_000 })
  await expect(meta).toContainText('(Example Org)')
  await expect(meta.locator('.private-text[data-shown="false"]')).toHaveCount(1)
  expect(await page.content()).not.toContain('work@example.test')
  await expect(card).toHaveCount(0, { timeout: 10_000 })
  await expect(work.getByTestId('connect-account-claude-work-action')).toHaveCount(0)
})

test('a folder that is already signed in is used only when the person ticks it, and asks for no sign-in', async ({ page }) => {
  const refusal = "This folder already exists and is not empty, so it may hold another sign-in. Tick 'Use an existing folder' to use this one."
  const { setup, term, posts } = await claude(page, { refuse: (body) => (body.config_dir.endsWith('personal') && body.existing !== true ? refusal : null) })
  const form = await openAccountForm(setup, 'claude')
  await form.getByLabel('Account label', { exact: true }).fill('Personal')
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect(form.getByRole('alert')).toContainText("Tick 'Use an existing folder'")
  expect(posts().at(-1)).toEqual({ id: 'claude-personal', label: 'Personal', config_dir: `${PREFIX}personal` })

  // 체크하면 제안 폴더를 비우고, 사람이 고른 기존 폴더를 existing: true 로 보낸다
  const folder = form.getByLabel('Config directory', { exact: true })
  await form.getByLabel('Use an existing folder that is already signed in').check()
  await expect(folder).toHaveValue('')
  await expect(form.getByTestId('account-form-hint')).toContainText('keeps the sign-in that is already there')
  await folder.fill(`${PREFIX}personal`)
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect.poll(() => posts().at(-1)).toEqual({ id: 'claude-personal', label: 'Personal', config_dir: `${PREFIX}personal`, existing: true })

  // 이미 로그인된 폴더의 등록은 로그인 카드를 열지 않는다(D640) - 줄이 누구인지 말한다
  await expect(line(setup, 'claude-personal').getByTestId('connect-account-claude-personal-meta')).toContainText('Signed in as')
  await expect(setup.getByTestId('sign-in-card')).toHaveCount(0)
  expect(term.opened).toEqual([])
})

test('two quick Register presses send one registration', async ({ page }) => {
  let release
  const { setup, term, posts } = await claude(page, { hold: new Promise((resolve) => { release = resolve }) })
  const form = await openAccountForm(setup, 'claude')
  await form.getByLabel('Account label', { exact: true }).fill('Work')
  await form.locator('form').evaluate((f) => { f.requestSubmit(); f.requestSubmit() })      // 같은 틱의 두 번 - 단추가 꺼지기 전이다
  await page.waitForTimeout(200)
  release()
  await expect(line(setup, 'claude-work').getByTestId('sign-in-card')).toBeVisible()
  await expect.poll(() => term.opened.map((o) => o.id)).toEqual(['claude-work'])
  expect(posts()).toHaveLength(1)
})

test('the one place to add an account is the end of the list: neither the Agent Hub menu nor Advanced offers another', async ({ page }) => {
  const { setup } = await claude(page, { accounts: [{ id: 'claude-work', label: 'Work', config_dir: `${PREFIX}work` }] })
  await expect(setup.getByTestId('connect-sub-claude-add-account')).toHaveAccessibleName('Add a Claude account')
  await openConnectAdvanced(setup)
  const accounts = setup.getByTestId('accounts-claude')
  await expect(accounts.getByTestId('account-claude-work')).toBeVisible()
  await expect(accounts.getByRole('button', { name: 'Add account' })).toHaveCount(0)
  await setup.getByTestId('agent-hub-setup-back').click()
  await page.getByTestId('agents-more').click()
  await expect(page.getByRole('menu').getByRole('menuitem').first()).toBeVisible()
  await expect(page.getByRole('menuitem', { name: /account/i })).toHaveCount(0)
})

// ── 이름 바꾸기 ──────────────────────────────────────────────────────────

/** 서버의 이름 문(`PUT …/accounts/{id}/name`) - 로스터와 설치 표의 이름을 함께 바꾸고 새 표를 돌려준다 */
const renames = (taken = []) => ({ method, path, body, catalog, install }) => {
  const id = method === 'PUT' && path.match(/^\/api\/agent-catalog\/accounts\/([^/]+)\/name$/)?.[1]
  if (!id) return null
  if (taken.includes(body.name)) return { status: 400, json: { detail: `Another account is already named ${body.name}` } }
  install.agents.find((agent) => agent.id === decodeURIComponent(id)).title = body.name
  return { json: catalog }
}

test('any account can be renamed from its menu, the first one too, and a refused name says why on that line', async ({ page }) => {
  const { setup, writes } = await claude(page, { accounts: [{ id: 'claude-work', label: 'Work', config_dir: `${PREFIX}work` }], onWrite: renames(['Work']) })
  const sent = () => writes.filter((w) => w.path.endsWith('/name')).map((w) => [w.path.split('/').at(-2), w.body])
  const ask = page.getByRole('dialog', { name: 'Rename account' })
  const rename = async (id, name) => {
    await (await openAccountActions(setup, id)).getByRole('menuitem', { name: 'Rename…' }).click()
    await ask.getByRole('textbox').fill(name)
    await ask.getByRole('button', { name: 'Rename' }).click()
    await expect(ask).toHaveCount(0)
  }
  // 창은 지금 이름에서 시작한다. 같은 이름으로는 아무것도 보내지 않는다
  await (await openAccountActions(setup, 'claude-work')).getByRole('menuitem', { name: 'Rename…' }).click()
  await expect(ask.getByRole('textbox')).toHaveValue('Work')
  await ask.getByRole('button', { name: 'Rename' }).click()
  await expect(ask).toHaveCount(0)
  expect(sent()).toEqual([])

  await rename('claude', 'Work')
  await expect(line(setup, 'claude')).toContainText("Couldn't rename Claude Code — another account is already named Work")
  await expect(line(setup, 'claude-work')).not.toContainText('already named')
  await expect(titles(setup, 'claude')).toHaveText(['Claude Code', 'Work'])

  await rename('claude', 'Personal')
  await expect(titles(setup, 'claude')).toHaveText(['Personal', 'Work'])
  await expect(line(setup, 'claude')).not.toContainText('already named')
  expect(sent()).toEqual([['claude', { name: 'Work' }], ['claude', { name: 'Personal' }]])
})

test('an account named with an email is masked on its line, and the rename window starts empty instead of showing it', async ({ page }) => {
  const EMAIL = 'seat.owner@example.test'
  const { setup } = await claude(page, { onWrite: renames(), accounts: [{ id: 'claude-seat', label: EMAIL, config_dir: `${PREFIX}seat` }] })
  await expect(line(setup, 'claude-seat').locator('.settings-row-title .private-text[data-shown="false"]')).toHaveCount(1)
  // 단추 · 스위치의 이름에는 메일 대신 계정 id 가 선다
  await expect(line(setup, 'claude-seat').getByTestId('connect-account-claude-seat-switch')).toHaveAccessibleName('Turn off claude-seat')
  await (await openAccountActions(setup, 'claude-seat')).getByRole('menuitem', { name: 'Rename…' }).click()
  const ask = page.getByRole('dialog', { name: 'Rename account' })
  await expect(ask.getByRole('textbox')).toHaveValue('')
  expect(await page.content()).not.toContain(EMAIL)
  await ask.getByRole('textbox').fill('Seat')
  await ask.getByRole('button', { name: 'Rename' }).click()
  await expect(titles(setup, 'claude')).toHaveText(['Claude Code', 'Seat'])
})

// ── 계정이 하나인 공급자 · WSL ───────────────────────────────────────────

test('a provider with one account has the same line with the same actions, and nothing to add', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  catalog.installed.find((row) => row.id === 'grok').agents = [{ id: 'grok', name: 'Grok Build', title: 'Grok Build', enabled: true, default: true, removable: true }]
  await stubConnect(page, { catalog, statuses: { ...STATUSES, grok: { id: 'grok', installed: true, logged_in: true, login_available: true, logout_available: true } } })
  const setup = await openSettings(page)
  await pickProvider(setup, 'sub-grok')
  await expect(titles(setup, 'grok')).toHaveText(['Grok Build'])
  await expect(line(setup, 'grok').getByTestId('connect-account-grok-meta')).toHaveText('Signed in')
  await expect(line(setup, 'grok').getByTestId('connect-account-grok-switch')).toHaveAttribute('aria-checked', 'true')
  await expect((await openAccountActions(setup, 'grok')).getByRole('menuitem'))
    .toHaveText(['Sign in again', 'Rename…', 'Open agent page', 'Replace account…', 'Sign out', 'Remove account'])
  await page.keyboard.press('Escape')
  await expect(setup.getByTestId('connect-sub-grok-add-account')).toHaveCount(0)

  // 하나뿐인 계정의 일은 왼쪽 줄의 오른쪽 누름에서도 같다
  await setup.getByTestId('connect-pick-sub-grok').click({ button: 'right' })
  await expect(page.getByRole('menu').getByRole('menuitem').first()).toHaveText('Turn off')
  await expect(page.getByRole('menuitem', { name: 'Rename…' })).toBeVisible()
})

test('accounts in WSL say which WSL, and a tool that is only installed here joins the same list with one press', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  const grok = catalog.installed.find((row) => row.id === 'grok')
  const inWsl = { ...grok, location: 'WSL Ubuntu', distro: 'Ubuntu', path: '/usr/bin/grok', agent_id: 'grok-ubuntu',
    agents: [{ id: 'grok-ubuntu', name: 'Grok Build', title: 'Grok Build', enabled: true, default: true, removable: true }] }
  Object.assign(grok, { agent_id: null, enabled: false, agents: [] })
  catalog.installed.push(inWsl)
  catalog.distros = ['Ubuntu']
  const roster = [...ROSTER.filter((agent) => agent.id !== 'grok'),
    { id: 'grok-ubuntu', name: 'Grok Build', harness_id: 'grok', runtime: 'cli', enabled: true, engine: { wsl_distro: 'Ubuntu' } }]
  const { writes } = await stubConnect(page, { catalog, roster, statuses: { ...STATUSES, 'grok-ubuntu': { id: 'grok-ubuntu', installed: true, logged_in: true, login_available: false } },
    onWrite: ({ method, path, state }) => {
      if (method !== 'PUT' || path !== '/api/agent-catalog/grok/enabled') return null
      Object.assign(grok, { agent_id: 'grok', enabled: true, agents: [{ id: 'grok', name: 'Grok Build', title: 'Grok Build', enabled: true, default: true, removable: true }] })
      roster.push({ id: 'grok', name: 'Grok Build', harness_id: 'grok', runtime: 'cli', enabled: true })
      state.statuses.grok = { id: 'grok', installed: true, logged_in: true, login_available: true }
      return { json: catalog }
    } })
  const setup = await openSettings(page)
  await pickProvider(setup, 'sub-grok')
  await expect(titles(setup, 'grok')).toHaveText(['Grok Build · WSL Ubuntu'])
  await setup.getByTestId('connect-sub-grok-add-account').click()
  await expect(titles(setup, 'grok')).toHaveText(['Grok Build', 'Grok Build · WSL Ubuntu'])
  expect(writes.filter((w) => w.path === '/api/agent-catalog/grok/enabled').map((w) => w.body)).toEqual([{ distro: null, enabled: true }])
  await expect(setup.getByTestId('connect-sub-grok-add-account')).toHaveCount(0)
})
