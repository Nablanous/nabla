// D699 - Agent Hub 는 Chat 과 같은 틀이고 로그인 · 설치는 줄 안에서 한다(명세 3.1 ~ 3.7).
//
// 재는 것
//   · 홈(D708 → D769): 머리(`Agent Hub` · 찾기 · `Studio` · `Providers` · ⋯ 메뉴의 항목과 차례), Agents(특화 에이전트뿐이다) · Agent Teams 의 카드 격자. 기본 공급자
//     (`agent_class: 'base'`)는 홈에 없고 Providers 에만 있다. 옛 `Chat only` 구역과 폴더 신뢰 안내가 없다. 카드가 연 상세의 Back 은 홈으로 돌아와 그 카드에 초점을
//     준다. 연 것은 기억하지 않는다 - 다시 열면 홈이다. 찾기 칸은 카드를 거르고 Esc 가 비우고 닫는다. 기본 공급자의 상세는 Providers 의 그 공급자에서 연다(D705).
//   · 로그인: 로그아웃된 에이전트의 띠 · Providers 의 줄이 로그인 카드를 줄 안에 연다 - 창(dialog)이 없고 터미널은 접힌 채다.
//     승인 페이지는 `Open browser`, 장치 코드는 `Copy code`, `Show terminal output` 이 카드 안에 터미널을 편다. Cancel 은 세션을 거둔다.
//   · Providers(D760 · D884): 막힌 도구마다 맨 위의 띠, 왼쪽은 이 PC 에 있는 공급자의 줄(상태 한 마디), 오른쪽은 고른 공급자 하나이고 그 계정이 한 목록으로 선다.
//     첫 계정도 더한 계정도 같은 줄이다(누구인지 · Sign in · 스위치 · ⋯). 목록 끝의 Add account 한 번이 들이기와 로그인이다.
//     깔리지 않은 CLI 는 Add provider 의 타일이고, 고르면 설치 카드가 선다 -
//     `Run install` 을 누를 때만 서버의 고정 표로 돌린다(D699 1). Devin 타일이 있다(D699 5).
//   · API 키는 줄 안의 칸으로 넣는다. 꺼진 Del 도 줄(`Off`)이 서고 그 상세의 `Use Del` 로 켠다. Advanced agent setup 은 Agent Hub 캔버스다.
// 모든 API 는 스텁이다(agentsTab.js · settingsConnectFixtures.js · login-terminal.js) - 실제 CLI · 설치 · 계정 · 모델을 건드리지 않는다. 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py agent-hub-providers.spec.js
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { openAccountActions, openAccountForm, pickProvider } from './frame.js'
import { stubLoginTerminal } from './login-terminal.js'
import { CATALOG, ROSTER, STATUSES, openSettings, stubConnect } from './settingsConnectFixtures.js'

const CODEX = { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', enabled: true, engine: { model_id: 'codex' }, agent_class: 'base' }
const CLAUDE = { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', enabled: true, engine: { model_id: 'claude-code' }, effective_transport: 'pty',
  agent_class: 'base' }
const WRITER = { id: 'writer', name: 'Writer', harness_id: 'claude', runtime: 'cli', enabled: true, engine: { model_id: 'claude-code' }, agent_class: 'custom' }
const REVIEWER = { id: 'reviewer', name: 'Reviewer', harness_id: 'codex', runtime: 'cli', enabled: true, engine: { model_id: 'codex' }, agent_class: 'custom' }
const AGY = { id: 'agy', name: 'Antigravity', harness_id: 'antigravity', runtime: 'cli', enabled: true, engine: { model_id: 'antigravity' }, agent_class: 'base' }
const PAGES = [['auth.openai.com', '/oauth/authorize']]
const PAGE = 'https://auth.openai.com/oauth/authorize?client_id=SYNTHETIC&state=SYNTHETIC'

async function openAgent(page, id) {
  await page.getByTestId(`agent-open-${id}`).click()
  await expect(page.getByTestId('agent-detail')).toBeVisible()
}

// 기본 공급자의 상세는 Providers 에서 그 공급자를 골라 계정의 ⋯ 로 연다(D705 · D884) - 설치 표는 가짜다(목록이 이 PC 의 설치에 흔들리지 않게)
async function openProviderPage(page, sub, id) {
  await page.getByTestId('agent-hub-connect-open').click()
  const setup = page.getByTestId('agent-hub-setup')
  await pickProvider(setup, `sub-${sub}`)
  await (await openAccountActions(setup, id)).getByRole('menuitem', { name: 'Open agent page' }).click()
  await expect(page.getByTestId('agent-detail')).toBeVisible()
}
const stubCatalog = (page) => page.route((url) => url.pathname === '/api/agent-catalog', (route) => route.fulfill({ json: CATALOG }))

test('the home holds Providers and the card groups, the header menu lists the rest, Back returns to the home, and the old sections are gone', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CLAUDE, CODEX, WRITER], statuses: { claude: { installed: true, logged_in: true }, codex: { installed: true, logged_in: true },
    writer: { installed: true, logged_in: true } } })
  await openAgents(page)
  const hub = page.getByTestId('agent-hub')
  await expect(hub.getByRole('heading', { name: 'Agent Hub', level: 1 })).toBeVisible()
  await expect(page.getByTestId('agent-hub-connect-open')).toHaveText(/Providers/)
  await expect(page.getByTestId('agents-heading')).toHaveText('Agents')            // 묶음 제목에 개수를 싣지 않는다 - 카드가 보인다
  await expect(page.getByTestId('agent-teams-heading')).toHaveText(/^Agent Teams/)
  // 홈에 서는 것은 특화 에이전트뿐이다(D769 - 판정은 로스터 응답의 `agent_class`, D705). 기본 공급자는 아래에서 Providers 가 든다
  const agents = page.getByTestId('agent-list')
  await expect(agents.locator('.agent-card[data-agent-id="writer"]')).toBeVisible()
  await expect(agents.locator('.agent-card')).toHaveCount(1)
  await expect(page.getByTestId('agents-first-note')).toHaveCount(0)            // 폴더 신뢰 안내는 걷었다 - PTY 로 도는 에이전트가 있어도 없다
  await expect(page.getByTestId('chat-only-agents')).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-studio')).toHaveText('Studio')       // Studio 는 ⋯ 의 항목이 아니라 머리의 단추다
  await page.getByTestId('agents-more').click()
  // 계정을 더하는 곳은 Providers 의 그 목록 하나다(D884) - 여기에는 없다
  await expect(page.getByRole('menu').getByRole('menuitem')).toHaveText(['New team', 'Import team…', 'Import from Hermes…',
    'Advanced agent setup…', /Rescan this computer|Rescanning…/])
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)

  // 카드는 상세를 Agent Hub 전체에 열고, 그 제목이 초점을 받는다. Back 은 홈으로 돌아와 연 카드에 초점을 준다
  await openAgent(page, 'writer')
  const title = page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Writer', exact: true })
  await expect(title).toBeFocused()
  await expect(page.getByTestId('agent-hub-overview')).toHaveCount(0)
  await page.getByTestId('agent-detail-back').click()
  await expect(page.getByTestId('agent-detail')).toHaveCount(0)
  await expect(page.getByTestId('agent-open-writer')).toBeFocused()

  // 연 것은 기억하지 않는다 - 다시 열면 홈이다
  await openAgent(page, 'writer')
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(page.getByTestId('agent-detail')).toHaveCount(0)

  // 기본 공급자는 Providers 의 제 줄에 있다 - 특화 에이전트는 거기 서지 않는다
  await page.getByTestId('agent-hub-connect-open').click()
  const list = page.getByTestId('agent-hub-setup').getByTestId('connect-list')
  for (const id of ['claude', 'codex']) await expect(list.locator(`[data-agent-id="${id}"]`)).toHaveCount(1)
  await expect(list.locator('[data-agent-id="writer"]')).toHaveCount(0)
})

test('search narrows every card group by name, and Esc clears and closes it', async ({ page }) => {
  await stubAgentsTab(page, { roster: [WRITER, REVIEWER] })
  await openAgents(page)
  await page.getByTestId('agent-hub-search').click()
  const field = page.getByTestId('agent-hub-search-input')
  await expect(field).toBeFocused()
  await field.fill('writ')
  await expect(page.getByTestId('agent-grid').locator('.agent-card')).toHaveCount(1)
  await expect(page.locator('.agent-card[data-agent-id="writer"]')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(field).toHaveCount(0)
  await expect(page.getByTestId('agent-grid').locator('.agent-card')).toHaveCount(2)
})

test('a signed-out agent signs in inside its page: the card offers the page, keeps the terminal folded and never opens a window', async ({ page }) => {
  const tab = await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: false, login_available: true } } })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: PAGES, code: false, paste: null } })
  await stubCatalog(page)
  await openAgents(page)
  await openProviderPage(page, 'chatgpt', 'codex')
  await expect(page.getByTestId('agent-problem')).toContainText('Sign in to use this agent.')
  await page.getByTestId('login-detail-codex').click()
  const card = page.getByTestId('agent-fix').getByTestId('sign-in-card')
  await expect(card).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)                          // 창이 아니다(D699 1)
  await expect.poll(() => login.opened.map((o) => o.id), { timeout: 20000 }).toEqual(['codex'])   // 개발 서버가 터미널 모듈을 처음 읽는 시간
  expect(tab.logins).toEqual([])                                                 // 로그인은 세션을 여는 공식 문 하나다(stubLoginTerminal 이 받는다)
  await expect(card.getByTestId('sign-in-terminal')).toHaveAttribute('data-open', 'false')
  await expect(card.getByTestId('sign-in-step')).toHaveText('Waiting for browser sign-in…')
  login.prompt({ url: PAGE })
  await expect(card).toHaveAttribute('data-stage', 'approve')
  await expect(card.getByTestId('sign-in-step')).toHaveText('Approve the sign-in in your browser')
  await expect(card.getByTestId('sign-in-detail')).toHaveText('auth.openai.com')
  await expect(card.getByTestId('sign-in-open')).toHaveText('Open browser')
  await card.getByTestId('sign-in-details').click()
  await expect(card.getByTestId('sign-in-terminal')).toHaveAttribute('data-open', 'true')
  await expect(card.getByTestId('sign-in-details')).toHaveText('Hide terminal output')
  await card.getByTestId('sign-in-cancel').click()
  await expect(card).toHaveCount(0)
  await expect.poll(() => login.closed).toEqual(['login-1'])                      // Cancel 은 로그인 프로세스를 거둔다
})

test('a device code shows with Copy code, and a menu-style CLI makes Show terminal output the main control', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: false, login_available: true } } })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['github.com', '/login/device']], code: true, paste: null } })
  await stubCatalog(page)
  await openAgents(page)
  await openProviderPage(page, 'chatgpt', 'codex')
  await page.getByTestId('login-detail-codex').click()
  const card = page.getByTestId('sign-in-card')
  await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(1)
  login.prompt({ url: 'https://github.com/login/device', code: 'ABCD-1234' })
  await expect(card.getByTestId('sign-in-step')).toHaveText('Enter this code in your browser')
  await expect(card.getByTestId('sign-in-code-value')).toHaveText('ABCD-1234')
  await expect(card.getByTestId('sign-in-copy')).toHaveText('Copy code')

  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await stubAgentsTab(page, { roster: [CODEX], statuses: { codex: { installed: true, logged_in: false, login_available: true } } })
  await stubLoginTerminal(page, { signIn: { kind: 'menu', pages: [], code: false, paste: null } })
  await stubCatalog(page)
  await openAgents(page)
  await openProviderPage(page, 'chatgpt', 'codex')
  await page.getByTestId('login-detail-codex').click()
  const menu = page.getByTestId('sign-in-card')
  await expect(menu).toHaveAttribute('data-stage', 'menu')
  await expect(menu.getByTestId('sign-in-step')).toHaveText('Answer a question in the terminal')
  await expect(menu.getByTestId('sign-in-details')).toHaveClass(/btn-secondary/)      // 주 동작이다 - 그래도 처음부터 펴지 않는다
  await expect(menu.getByTestId('sign-in-terminal')).toHaveAttribute('data-open', 'false')
})

test('a sign-in that needs a pasted code takes it in the card, says when the code is refused, and says Signed in only once the status confirms it', async ({ page }) => {
  let signedIn = false
  await stubAgentsTab(page, { roster: [AGY], statuses: () => ({ installed: true, logged_in: signedIn, login_available: !signedIn }) })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['accounts.google.com', '/o/oauth2/auth']], code: false, paste: true } })
  await stubCatalog(page)
  await openAgents(page)
  await openProviderPage(page, 'antigravity', 'agy')
  await page.getByTestId('login-detail-agy').click()
  const card = page.getByTestId('sign-in-card')
  const step = card.getByTestId('sign-in-step')
  const code = card.getByLabel('Code from the sign-in page')
  const google = { url: 'https://accounts.google.com/o/oauth2/auth?client_id=SYNTHETIC&state=SYNTHETIC', paste: true }
  await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(1)
  login.prompt(google)
  await expect(step).toHaveText('Paste the code from the sign-in page')
  await expect(code).toBeFocused()
  await code.fill('SYNTHETIC-OLD')
  await code.press('Enter')
  await expect(step).toHaveText('Checking sign-in…')
  await expect.poll(() => login.typed).toMatch(/SYNTHETIC-OLD.*\r$/)
  login.prompt({ ...google, rejected: true })
  await expect(step).toHaveText("That code didn't work")
  await expect(step).toHaveClass(/text-err/)

  await card.getByTestId('sign-in-retry').click()
  await expect.poll(() => login.sockets).toBe(2)
  login.prompt(google)
  await code.fill('SYNTHETIC-NEW')
  await card.getByTestId('sign-in-paste-send').click()
  await expect(step).toHaveText('Checking sign-in…')
  signedIn = true
  await expect(step).toHaveText('Signed in', { timeout: 15000 })
  await expect(card).toHaveCount(0)
})

async function stubInstall(page, offers) {
  const state = { opened: [] }
  await page.route('**/api/agent-catalog/*/version', (r) => {
    const id = new URL(r.request().url()).pathname.split('/').at(-2)
    return r.fulfill({ json: { harness_id: id, installed: false, path: null, version: null, offer: offers[id] || null } })
  })
  await page.route('**/api/agent-catalog/*/setup', (r) => {
    const id = new URL(r.request().url()).pathname.split('/').at(-2)
    state.opened.push({ id, body: r.request().postDataJSON() })
    return r.fulfill({ json: { id: 'setup-1', opened: true, alive: true, label: `Setup · ${id}`, exit_note: null, exit_code: null } })
  })
  await page.routeWebSocket(/\/api\/terminals\/setup-1\/stream$/, (ws) => {
    ws.send(JSON.stringify({ event: 'backlog', data: 'Running the official command\r\n', info: { id: 'setup-1', alive: true } }))
  })
  await page.route('**/api/terminals/setup-1', (r) => r.fulfill({ json: { closed: true } }))
  return state
}

test('Providers: one banner per missing tool, a switch instead of status chips, Add account takes in an installed CLI and signs in in place, Install runs only on Run install', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  const { writes } = await stubConnect(page, { catalog, onWrite: ({ method, path, state }) => {
    if (method === 'PUT' && path === '/api/agent-catalog/kimi/enabled') {
      catalog.installed = catalog.installed.map((r) => (r.id === 'kimi' ? { ...r, agent_id: 'kimi', enabled: true } : r))
      state.statuses.kimi = { installed: true, logged_in: false, login_available: true }
      return { json: catalog }
    }
    return null
  } })
  await page.route('**/api/registry/setup', (r) => r.fulfill({ json: { git: { ok: false }, node: { ok: true } } }))
  const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['www.kimi.com', '/code/authorize_device']], code: true, paste: null } })
  const install = await stubInstall(page, { copilot: { harness_id: 'copilot', name: 'Copilot CLI', install: 'npm install -g @github/copilot', guide: 'https://example.invalid/copilot' } })
  const setup = await openSettings(page, 'connect')

  await expect(setup.getByRole('heading', { name: 'Providers', level: 1 })).toBeVisible()
  await expect(page.getByTestId('setup-git')).toContainText("Git isn't installed.")
  await expect(page.getByTestId('setup-node')).toHaveCount(0)
  // 홈 머리의 Providers 단추에는 점도 표지도 없다(D786) - 빠진 것은 여는 창의 띠가 말한다
  await setup.getByTestId('agent-hub-setup-back').click()
  await expect(page.getByTestId('agent-hub-connect-open').locator('[role="img"], [role="status"]')).toHaveCount(0)
  await page.getByTestId('agent-hub-connect-open').click()
  await expect(setup.getByRole('heading', { name: 'Providers', level: 1 })).toBeVisible()

  // 상태 칩이 없다 - 계정의 스위치가 켜짐을 말하고, 할 일은 그 계정의 단추 하나다. 공급자의 머리에는 켜고 끌 것이 없다
  await expect(setup.getByTestId('connect-account-claude-switch')).toHaveAttribute('aria-checked', 'true')
  await expect(setup.getByTestId('connect-account-claude-switch')).toHaveAccessibleName('Turn off Claude Code')
  await expect(setup.getByTestId('connect-sub-claude').getByRole('switch')).toHaveCount(1)
  await expect(setup.getByTestId('connect-sub-claude').getByRole('button', { name: /^More actions for/ })).toHaveCount(1)
  await expect(setup.getByTestId('connect-account-claude-pill')).toHaveCount(0)
  // 저장된 키로 도는데 아직 깔리지 않은 DeepSeek 한 줄만 남은 일을 말한다(D880) - 나머지 줄은 이어진 것이라 이런 낱말이 없다
  const rows = setup.getByTestId('connect-list').locator('[data-testid^="connect-pick-"]')
  await expect(rows.filter({ hasText: /Not connected|Unknown|Not installed|Not checked yet|can.t check this sign-in/ })).toHaveText(['DeepSeekNot installed'])
  // 연결된 공급자의 메일은 가린 글이고 툴팁에도 왼쪽 줄에도 없다(D703) - 눈 단추를 누르면 선다
  const meta = setup.getByTestId('connect-account-claude-meta')
  await expect(meta).toContainText('Signed in as')
  await expect(meta).not.toContainText('demo@example.com')
  expect(await meta.getAttribute('title')).toBeNull()
  await meta.getByRole('button', { name: 'Show email' }).click()
  await expect(meta).toHaveText('Signed in as demo@example.com')
  await expect(setup.getByTestId('connect-pick-sub-claude')).not.toContainText('demo@example.com')
  // 줄 id 는 구독 id 다(ChatGPT 는 Codex 를 지난다) - 로그아웃된 줄은 할 일 한 마디고, 고르면 켜진 스위치와 Sign in 단추다. 확인할 수 없는 Grok 도 Sign in 이다
  await expect(setup.getByTestId('connect-pick-sub-chatgpt')).toContainText('Signed out')
  await pickProvider(setup, 'sub-chatgpt')
  await expect(setup.getByTestId('connect-account-codex-switch')).toHaveAttribute('aria-checked', 'true')
  await expect(setup.getByTestId('connect-account-codex-action')).toHaveText('Sign in')
  await pickProvider(setup, 'sub-grok')
  await expect(setup.getByTestId('connect-account-grok-action')).toHaveText('Sign in')
  // 이 PC 에 없는 공급자는 목록이 아니라 Add provider 의 타일이다
  await expect(setup.getByTestId('connect-pick-sub-copilot')).toHaveCount(0)
  await expect(setup.getByTestId('connect-sub-copilot')).toHaveCount(0)
  await setup.getByTestId('connect-add').click()
  await expect(setup.getByTestId('connect-tile-sub-copilot')).toBeVisible()
  await expect(setup.getByTestId('connect-tile-sub-devin')).toBeVisible()             // 공식 로그인 명령이 있다(D699 5)
  await expect(setup.getByTestId('connect-tile-sub-gemini')).toHaveCount(0)
  await expect(setup.getByTestId('connect-tile-sub-muse')).toHaveCount(0)             // 공식 길이 없는 구독은 개인 에이전트(Muse 봇)로 선다

  // 깔렸지만 아직 들이지 않은 Kimi - 빈 목록의 Add account 한 번이 들이기(PUT enabled) 다음 그 계정 줄 안의 로그인이다
  await pickProvider(setup, 'sub-kimi')
  await expect(setup.getByTestId('connect-sub-kimi').getByTestId(/^connect-account-/)).toHaveCount(0)
  await expect(setup.getByTestId('connect-sub-kimi-add-account')).toHaveText('Add account')
  await setup.getByTestId('connect-sub-kimi-add-account').click()
  await expect.poll(() => writes.filter((w) => w.path === '/api/agent-catalog/kimi/enabled').length).toBe(1)
  const card = setup.getByTestId('connect-account-kimi').getByTestId('sign-in-card')
  await expect(card).toBeVisible()
  await expect.poll(() => login.opened.map((o) => o.id), { timeout: 20000 }).toEqual(['kimi'])
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // 깔리지 않은 Copilot - 타일을 고르면 설치 카드가 곧바로 서고, Run install 을 누를 때만 서버가 고정 표로 돌린다
  await pickProvider(setup, 'sub-copilot')
  const installCard = setup.getByTestId('connect-sub-copilot').getByTestId('install-card')
  const command = installCard.getByTestId('install-command')
  await expect(command).toBeHidden()                                                                 // 명령은 접혀 있고 펼치면 읽는다
  await installCard.getByText('Command', { exact: true }).click()
  await expect(command).toBeVisible()
  await expect(command).toContainText('npm install -g @github/copilot')
  await expect(installCard.getByTestId('install-guide')).toHaveAttribute('href', 'https://example.invalid/copilot')
  expect(install.opened).toEqual([])
  await installCard.getByTestId('install-run').click()
  await expect.poll(() => install.opened.length).toBe(1)
  expect(install.opened[0].id).toBe('copilot')
  expect(Object.keys(install.opened[0].body).sort()).toEqual(['action', 'cols', 'rows'])   // 명령은 보내지 않는다 - 서버의 고정 표가 정한다
  await expect(installCard).toHaveAttribute('data-phase', 'running')
  await expect(installCard.getByTestId('install-terminal')).toHaveAttribute('data-open', 'false')
})

test('Add account on an installed CLI that is already signed in takes it in and asks for nothing more', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  await stubConnect(page, { catalog, onWrite: ({ method, path, state }) => {
    if (method !== 'PUT' || path !== '/api/agent-catalog/kimi/enabled') return null
    catalog.installed = catalog.installed.map((r) => (r.id === 'kimi' ? { ...r, agent_id: 'kimi', enabled: true } : r))
    state.statuses.kimi = { installed: true, logged_in: true, login_available: false }
    return { json: catalog }
  } })
  const setup = await openSettings(page, 'connect')
  await pickProvider(setup, 'sub-kimi')
  await setup.getByTestId('connect-sub-kimi-add-account').click()
  await expect(setup.getByTestId('connect-account-kimi-meta')).toHaveText('Signed in')
  await expect(setup.getByTestId('connect-account-kimi-switch')).toHaveAttribute('aria-checked', 'true')
  await expect(setup.getByTestId('sign-in-command-panel')).toHaveCount(0)
})

test('an API key goes in from its row, and Settings › API keys shows the same rows', async ({ page }) => {
  const { writes } = await stubConnect(page)
  const pane = await openSettings(page, 'keys')
  await pane.getByTestId('connect-key-OPENAI_API_KEY-pill').click()
  const field = pane.getByTestId('connect-key-OPENAI_API_KEY').getByTestId('key-input')
  await expect(field).toBeFocused()
  await field.fill('sk-synthetic-not-a-key')
  await pane.getByTestId('key-save').click()
  await expect.poll(() => writes.filter((w) => w.method === 'PUT' && w.path === '/api/settings/api-keys').length).toBe(1)
  // 든 키는 칩 대신 그 자리를 말한다
  await expect(pane.getByTestId('connect-key-ANTHROPIC_API_KEY-meta')).toHaveText('Stored in Windows Credential Manager')
  await expect(pane.getByTestId('connect-key-ANTHROPIC_API_KEY-pill')).toHaveCount(0)
  await expect(page.getByRole('dialog', { name: /API key/ })).toHaveCount(0)               // 옛 API 키 창은 없다
})

test('every Claude account is one line of the same list with its own switch, sign-in turns an account on, and Add account signs the new one in place', async ({ page }) => {
  const setupHint = { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\you\\.claude-', login: true }
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true, account_setup: setupHint } : r))
  const roster = [...structuredClone(ROSTER), { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: true,
    agent_class: 'base', account: { vendor: 'claude', label: 'Work' } }]
  const statuses = { ...STATUSES, 'claude-work': { id: 'claude-work', installed: true, logged_in: false, login_available: true } }
  const { writes, state: server } = await stubConnect(page, { catalog, roster, statuses, onWrite: ({ method, path, body, state }) => {
    const toggle = path.match(/^\/api\/agent-catalog\/accounts\/([^/]+)\/enabled$/)
    if (method === 'PUT' && toggle) {
      roster.find((a) => a.id === decodeURIComponent(toggle[1])).enabled = body.enabled
      return { json: { ok: true } }
    }
    if (method === 'POST' && path === '/api/agent-catalog/claude/accounts') {
      // 한 번 누름(`{auto: true}`) - 서버가 이름표 · 아이디 · 새 폴더를 고르고 만든 계정의 아이디를 싣는다
      const made = { id: 'claude-2', name: 'Claude Code · Account 2' }
      roster.push({ ...made, harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base',
        account: { vendor: 'claude', label: 'Account 2', config_dir: 'C:\\Users\\you\\.claude-account-2' } })
      state.statuses[made.id] = { id: made.id, installed: true, logged_in: false, login_available: true }
      return { json: { ...catalog, account_id: made.id,
        installed: catalog.installed.map((r) => (r.id === 'claude' ? { ...r, agents: [...(r.agents || []), made] } : r)) } }
    }
    return null
  } })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'terminal', pages: [], code: false, paste: null } })
  const setup = await openSettings(page, 'connect')

  // 첫 계정과 더한 계정이 한 목록의 같은 줄이다 - 저마다의 스위치 · Sign in · 메뉴. Other providers 에 다시 서지 않는다
  const list = setup.getByTestId('connect-sub-claude').getByRole('region', { name: 'Accounts' })
  await expect(list.locator('.settings-row-title')).toHaveText(['Claude Code', 'Work'])
  await expect(list.getByRole('switch')).toHaveCount(2)
  await expect(list.getByRole('button', { name: /^More actions for/ })).toHaveCount(2)
  const work = setup.getByTestId('connect-account-claude-work')
  await expect(work.getByTestId('connect-account-claude-work-action')).toHaveText('Sign in')
  await expect(setup.getByTestId('connect-other-agent-claude-work')).toHaveCount(0)
  const workSwitch = work.getByTestId('connect-account-claude-work-switch')
  await expect(workSwitch).toHaveAttribute('aria-checked', 'true')
  await workSwitch.click()
  await expect(workSwitch).toHaveAttribute('aria-checked', 'false')
  await expect(work.getByTestId('connect-account-claude-work-action')).toHaveCount(0)          // 꺼진 계정은 스위치가 먼저다
  expect(writes.filter((w) => w.path === '/api/agent-catalog/accounts/claude-work/enabled').map((w) => w.body)).toEqual([{ enabled: false }])
  // 스위치는 그 계정 하나만 바꾼다 - 첫 계정은 그대로다
  await expect(setup.getByTestId('connect-account-claude-switch')).toHaveAttribute('aria-checked', 'true')
  expect(writes.filter((w) => w.path === '/api/agent-catalog/claude/enabled')).toEqual([])

  const workWrites = () => writes.filter((w) => w.path === '/api/agent-catalog/accounts/claude-work/enabled').map((w) => w.body)
  const signInFromMenu = async () => {
    await work.getByRole('button', { name: 'More actions for Claude Code · Work' }).click()
    await page.getByRole('menuitem', { name: 'Sign in', exact: true }).click()
    await expect(work.getByTestId('sign-in-card')).toBeVisible()
  }
  // 꺼 둔 계정에 로그인 - CLI 가 0 으로 끝나도 서버의 fresh 상태가 아직 로그아웃이면 켜지 않는다
  await signInFromMenu()
  await expect.poll(() => login.opened.map((o) => o.id), { timeout: 20000 }).toEqual(['claude-work'])
  login.exit(0)
  await expect(work.getByTestId('sign-in-step')).toHaveText('Checking sign-in…')
  await expect(workSwitch).toHaveAttribute('aria-checked', 'false')
  expect(workWrites()).toEqual([{ enabled: false }])
  await work.getByTestId('sign-in-cancel').click()
  await expect(work.getByTestId('sign-in-card')).toHaveCount(0)

  // 다시 로그인 - 이번 시도가 시작된 뒤의 fresh 조회가 로그인을 확인하는 순간 그 계정이 켜진다
  await signInFromMenu()
  await expect.poll(() => login.opened.map((o) => o.id), { timeout: 20000 }).toEqual(['claude-work', 'claude-work'])
  server.statuses['claude-work'] = { ...server.statuses['claude-work'], logged_in: true }
  await expect(workSwitch).toHaveAttribute('aria-checked', 'true', { timeout: 15000 })
  expect(workWrites()).toEqual([{ enabled: false }, { enabled: true }])
  await expect(work.getByTestId('sign-in-card')).toHaveCount(0)

  // 목록 끝의 Add account - 한 번 누름이 곧 등록이다(묻는 폼이 없다). 서버가 고른 새 계정의 줄 안에서 로그인 카드가 열린다(창이 없다)
  await setup.getByTestId('connect-sub-claude-add-account').click()
  await expect.poll(() => writes.filter((w) => w.method === 'POST' && w.path === '/api/agent-catalog/claude/accounts').length).toBe(1)
  expect(writes.find((w) => w.path === '/api/agent-catalog/claude/accounts').body).toEqual({ auto: true })
  await expect(setup.getByTestId('connect-sub-claude-account-form')).toHaveCount(0)
  const fresh = setup.getByTestId('connect-account-claude-2')
  await expect(list.locator('.settings-row-title')).toHaveText(['Claude Code', 'Work', 'Account 2'])
  await expect(fresh.getByTestId('sign-in-card')).toBeVisible()
  await expect.poll(() => login.opened.map((o) => o.id), { timeout: 20000 }).toEqual(['claude-work', 'claude-work', 'claude-2'])
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('Sign out runs the official sign-out for a signed-in subscription or account, and the row asks to sign in again', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true } : r))
  const roster = [...structuredClone(ROSTER), { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: true,
    agent_class: 'base', account: { vendor: 'claude', label: 'Work' } }]
  const statuses = { ...STATUSES, claude: { ...STATUSES.claude, logout_available: true },
    'claude-work': { id: 'claude-work', installed: true, logged_in: true, email: 'work@example.com', login_available: true, logout_available: true } }
  const { writes } = await stubConnect(page, { catalog, roster, statuses, onWrite: ({ method, path, state }) => {
    const out = path.match(/^\/api\/registry\/roster\/([^/]+)\/logout$/)
    if (method !== 'POST' || !out) return null
    const id = decodeURIComponent(out[1])
    state.statuses[id] = { ...state.statuses[id], logged_in: false, email: null }
    return { json: { signed_out: true, agent_id: id } }
  } })
  const setup = await openSettings(page, 'connect')
  const logouts = () => writes.filter((w) => w.method === 'POST' && w.path.endsWith('/logout')).map((w) => w.path)
  const ask = page.getByRole('dialog', { name: 'Sign out of Claude Code · Work?' })

  // 계정 줄 - 확인 창을 지나야 돈다. 머무르면 아무것도 보내지 않는다
  const work = setup.getByTestId('connect-account-claude-work')
  await work.getByRole('button', { name: 'More actions for Claude Code · Work' }).click()
  await page.getByRole('menuitem', { name: 'Sign out', exact: true }).click()
  await ask.getByRole('button', { name: 'Cancel' }).click()
  expect(logouts()).toEqual([])
  await work.getByRole('button', { name: 'More actions for Claude Code · Work' }).click()
  await page.getByRole('menuitem', { name: 'Sign out', exact: true }).click()
  await ask.getByRole('button', { name: 'Sign out' }).click()
  await expect.poll(logouts).toEqual(['/api/registry/roster/claude-work/logout'])
  await expect(page.getByText('Signed out of Claude Code · Work')).toBeVisible()
  await expect(work.getByTestId('connect-account-claude-work-action')).toHaveText('Sign in')
  await work.getByRole('button', { name: 'More actions for Claude Code · Work' }).click()
  await expect(page.getByRole('menuitem', { name: 'Sign out', exact: true })).toHaveCount(0)      // 로그아웃된 계정에는 없다
  await page.keyboard.press('Escape')

  // 첫 계정 - 같은 길이고 옛 문서 링크(Sign-out help)는 서지 않는다
  await (await openAccountActions(setup, 'claude')).getByRole('menuitem', { name: 'Sign out', exact: true }).waitFor()
  await expect(page.getByRole('menuitem', { name: 'Sign-out help ↗' })).toHaveCount(0)
  await page.getByRole('menuitem', { name: 'Sign out', exact: true }).click()
  await page.getByRole('dialog', { name: 'Sign out of Claude Code?' }).getByRole('button', { name: 'Sign out' }).click()
  await expect.poll(logouts).toEqual(['/api/registry/roster/claude-work/logout', '/api/registry/roster/claude/logout'])
  await expect(setup.getByTestId('connect-account-claude-action')).toHaveText('Sign in')
})

test('a switch flipped during sign-in keeps the person’s choice when the sign-in is confirmed', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true } : r))
  const roster = [...structuredClone(ROSTER), { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: false,
    agent_class: 'base', account: { vendor: 'claude', label: 'Work' } }]
  const statuses = { ...STATUSES, 'claude-work': { id: 'claude-work', installed: true, logged_in: false, login_available: true } }
  const { writes, state: server } = await stubConnect(page, { catalog, roster, statuses, onWrite: ({ method, path, body }) => {
    const toggle = path.match(/^\/api\/agent-catalog\/accounts\/([^/]+)\/enabled$/)
    if (method !== 'PUT' || !toggle) return null
    roster.find((a) => a.id === decodeURIComponent(toggle[1])).enabled = body.enabled
    return { json: { ok: true } }
  } })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'terminal', pages: [], code: false, paste: null } })
  const setup = await openSettings(page, 'connect')
  const work = setup.getByTestId('connect-account-claude-work')
  const workSwitch = work.getByTestId('connect-account-claude-work-switch')
  await expect(workSwitch).toHaveAttribute('aria-checked', 'false')
  await work.getByRole('button', { name: 'More actions for Claude Code · Work' }).click()
  await page.getByRole('menuitem', { name: 'Sign in', exact: true }).click()
  await expect.poll(() => login.opened.map((o) => o.id), { timeout: 20000 }).toEqual(['claude-work'])

  // 로그인 중에 사람이 켰다가 다시 껐다 - 그 뒤 로그인이 확인돼도 꺼 둔 채다
  await workSwitch.click()
  await expect(workSwitch).toHaveAttribute('aria-checked', 'true')
  await workSwitch.click()
  await expect(workSwitch).toHaveAttribute('aria-checked', 'false')
  server.statuses['claude-work'] = { ...server.statuses['claude-work'], logged_in: true, email: 'work@example.com' }
  login.exit(0)
  await expect(work.getByTestId('sign-in-card')).toHaveCount(0, { timeout: 15000 })
  await expect(work.getByTestId('connect-account-claude-work-meta').getByRole('button', { name: 'Show email' })).toBeVisible({ timeout: 15000 })   // 확인이 실제로 왔다 - 누구의 것인지 안다
  await expect(work).not.toContainText('Signed in')                                          // 꺼 둔 계정이라 이어졌다고 하지 않는다
  await expect(workSwitch).toHaveAttribute('aria-checked', 'false')
  expect(writes.filter((w) => w.path === '/api/agent-catalog/accounts/claude-work/enabled').map((w) => w.body)).toEqual([{ enabled: true }, { enabled: false }])
})

test('a late registration never replaces a freshly opened add-account form on the same row', async ({ page }) => {
  const setupHint = { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\you\\.claude-', login: true }
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true, account_setup: setupHint } : r))
  const roster = structuredClone(ROSTER)
  let release
  const held = new Promise((resolve) => { release = resolve })
  const { writes } = await stubConnect(page, { catalog, roster, onWrite: async ({ method, path, body, state }) => {
    if (method !== 'POST' || path !== '/api/agent-catalog/claude/accounts') return null
    await held
    roster.push({ id: body.id, name: `Claude Code · ${body.label}`, harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'claude', label: body.label, config_dir: body.config_dir } })
    state.statuses[body.id] = { id: body.id, installed: true, logged_in: false, login_available: true }
    return { json: catalog }
  } })
  await stubLoginTerminal(page, { signIn: { kind: 'terminal', pages: [], code: false, paste: null } })
  const setup = await openSettings(page, 'connect')
  const form = setup.getByTestId('connect-sub-claude-account-form')
  const label = form.getByRole('textbox', { name: 'Account label' })
  await openAccountForm(setup, 'claude')
  await label.fill('Personal')
  await form.getByRole('button', { name: 'Register account' }).click()
  await expect.poll(() => writes.filter((w) => w.path === '/api/agent-catalog/claude/accounts').length).toBe(1)

  // 보낸 폼을 버리고(같은 줄의 다른 칸을 열며 초안을 버린다) 같은 줄의 폼을 새로 열어 다른 초안을 쓴다 - 늦게 끝난 첫 등록은 이 새 폼을 로그인 카드로 갈지 않는다.
  // 버리는 칸은 같은 목록에 서는 첫 계정의 Sign in again 이다 - 화면 아래쪽 칸으로 가면 그 초점이 화면을 굴리고, 메뉴는 굴림에 닫힌다
  await (await openAccountActions(setup, 'claude')).getByRole('menuitem', { name: 'Sign in again' }).click()
  await page.getByRole('dialog', { name: 'Discard unsaved changes?' }).getByRole('button', { name: 'Discard' }).click()
  await expect(form).toHaveCount(0)
  await expect(setup.getByTestId('connect-sub-claude').getByTestId('sign-in-card')).toBeVisible()
  await openAccountForm(setup, 'claude')
  await expect(setup.getByTestId('connect-sub-claude').getByTestId('sign-in-card')).toHaveCount(0)
  await expect(label).toHaveValue('')
  await label.fill('Second')
  release()
  await expect(setup.getByTestId('connect-account-claude-personal')).toBeVisible()
  await expect(setup.getByTestId('connect-account-claude-personal').getByTestId('sign-in-card')).toHaveCount(0)
  await expect(label).toHaveValue('Second')
})

test('an add-account draft asks before Open agent page leaves Providers', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true } : r))
  await stubConnect(page, { catalog, roster: structuredClone(ROSTER) })
  const setup = await openSettings(page, 'connect')
  await openAccountForm(setup, 'claude')
  const label = setup.getByTestId('connect-sub-claude-account-form').getByRole('textbox', { name: 'Account label' })
  await label.fill('Personal')
  const openAgentPage = async () => (await openAccountActions(setup, 'claude')).getByRole('menuitem', { name: 'Open agent page' }).click()
  // 캔버스를 떠나는 길도 쓰던 초안을 버릴지 묻는다(Agent Hub 의 떠남 확인) - 머무르면 초안이 그대로다
  const ask = page.getByRole('dialog', { name: 'Discard unsaved changes?' })
  await openAgentPage()
  await expect(ask).toBeVisible()
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(label).toHaveValue('Personal')
  await expect(page.getByTestId('agent-detail')).toHaveCount(0)
  await openAgentPage()
  await ask.getByRole('button', { name: 'Discard' }).click()
  await expect(page.getByTestId('agent-detail')).toBeVisible()
})

test('the add-account form keeps its draft behind a confirm, and a late registration does not take over another row', async ({ page }) => {
  const setupHint = { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\you\\.claude-', login: true }
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true, account_setup: setupHint } : r))
  const roster = structuredClone(ROSTER)
  let release
  const held = new Promise((resolve) => { release = resolve })
  const { writes } = await stubConnect(page, { catalog, roster, onWrite: async ({ method, path, body, state }) => {
    if (method !== 'POST' || path !== '/api/agent-catalog/claude/accounts') return null
    await held
    roster.push({ id: body.id, name: `Claude Code · ${body.label}`, harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'claude', label: body.label, config_dir: body.config_dir } })
    state.statuses[body.id] = { id: body.id, installed: true, logged_in: false, login_available: true }
    return { json: catalog }
  } })
  await stubLoginTerminal(page, { signIn: { kind: 'terminal', pages: [], code: false, paste: null } })
  const setup = await openSettings(page, 'connect')
  const ask = page.getByRole('dialog', { name: 'Discard unsaved changes?' })
  await openAccountForm(setup, 'claude')
  const form = setup.getByTestId('connect-sub-claude-account-form')
  await form.getByRole('textbox', { name: 'Account label' }).fill('Personal')

  // 다른 공급자의 칸을 열려 하면 쓰던 초안을 버릴지 묻는다 - 머무르면 그 공급자와 초안이 그대로다
  await setup.getByTestId('connect-add').click()
  await setup.getByTestId('connect-tile-key-OPENAI_API_KEY').click()
  await expect(ask).toBeVisible()
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(setup.getByLabel('OpenAI API key')).toHaveCount(0)
  await pickProvider(setup, 'sub-claude')
  await expect(form.getByRole('textbox', { name: 'Account label' })).toHaveValue('Personal')

  // 보낸 뒤 서버가 늦게 답하는 사이 다른 칸으로 옮겼다 - 늦은 등록은 그 칸을 덮지 않고 새 계정의 로그인 카드도 열지 않는다
  await form.getByRole('button', { name: 'Register account' }).click()
  await expect.poll(() => writes.filter((w) => w.path === '/api/agent-catalog/claude/accounts').length).toBe(1)
  await setup.getByTestId('connect-add').click()
  await setup.getByTestId('connect-tile-key-OPENAI_API_KEY').click()
  await ask.getByRole('button', { name: 'Discard' }).click()
  const keyInput = setup.getByLabel('OpenAI API key')
  await expect(keyInput).toBeVisible()
  const landed = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/agent-catalog' && roster.some((a) => a.id === 'claude-personal'))
  release()
  await landed                                                                     // 등록이 끝나 목록을 다시 읽었다 - 보고 있던 칸은 그대로다
  await expect(keyInput).toBeVisible()
  await pickProvider(setup, 'sub-claude')
  await expect(setup.getByTestId('connect-account-claude-personal')).toBeVisible()
  await expect(setup.getByTestId('sign-in-card')).toHaveCount(0)
})

test("a turned-off Del still has its row, Off, and its page's Use Del switch turns it on", async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX] })
  const puts = []
  await page.route('**/api/platform-agents', (r) => r.fulfill({ json: [] }))
  await page.route('**/api/settings', (r) => {
    if (r.request().method() === 'PUT') { puts.push(r.request().postDataJSON()); return r.fulfill({ json: { ok: true } }) }
    return r.fulfill({ json: { theme: 'light', features: { mcp: true, del: true }, design_assistant: { enabled: false } } })
  })
  await openAgents(page)
  const row = page.getByTestId('del-card')
  await expect(row).toBeVisible()
  await expect(row.getByTestId('del-off')).toHaveText('Off')
  await row.getByTestId('del-row-open').click()
  const del = page.getByTestId('del-detail')
  await expect(del).toBeVisible()
  const use = del.getByTestId('del-enabled')
  await expect(use).toHaveAttribute('aria-checked', 'false')
  await use.click()
  await expect.poll(() => puts).toEqual([{ design_assistant: { enabled: true } }])
})

test('an open Del page survives a sign-in refresh and goes back to the home once the server closes Del', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX] })
  const server = { del: true, slow: false }
  await page.route('**/api/platform-agents', (r) => r.fulfill({ json: [] }))
  await page.route('**/api/settings', async (r) => {
    // 다시 받기의 답을 늦춘다 - 그사이 문이 잠깐 닫힌다(`refreshFeatures` 의 FAIL_CLOSED)
    if (server.slow) await new Promise((done) => setTimeout(done, 1200))
    return r.fulfill({ json: { theme: 'light', features: { mcp: true, del: server.del }, design_assistant: { enabled: false } } })
  })
  await openAgents(page)
  await page.getByTestId('del-card').getByTestId('del-row-open').click()
  await expect(page.getByTestId('del-detail')).toBeVisible()

  // 다른 창의 로그인 · 다시 받기(`nabla:del-auth`) - 서버가 Del 을 계속 연다고 답하면 고른 Del 은 그대로다
  server.slow = true
  // 같은 출처의 가벼운 파일이면 된다 - 앱을 띄우지 않고 그 창의 저장소에 신호만 쓴다
  const other = await page.context().newPage()
  await other.goto('/favicon.svg')
  const signal = () => other.evaluate(() => localStorage.setItem('nabla:del-auth', String(Date.now())))
  await signal()
  await expect(page.getByTestId('del-detail')).toBeHidden()
  await expect(page.getByTestId('del-detail')).toBeVisible()
  await expect(page.getByTestId('agent-hub-setup')).toHaveCount(0)

  // 로그아웃 - 서버가 Del 을 닫았다고 답하면 카드가 빠지고 홈으로 돌아간다(D708)
  server.del = false
  await signal()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(page.getByTestId('del-card')).toHaveCount(0)
  await expect(page.getByTestId('del-detail')).toHaveCount(0)
  await other.close()
})

test('Advanced agent setup opens the creation forms inside Agent Hub, and Agent on this computer goes to Providers', async ({ page }) => {
  await stubAgentsTab(page, { roster: [CODEX] })
  await openAgents(page)
  await page.getByTestId('agents-more').click()
  await page.getByRole('menuitem', { name: 'Advanced agent setup…', exact: true }).click()
  const view = page.getByTestId('agent-hub-advanced-setup')
  await expect(view.getByRole('heading', { name: 'Advanced agent setup', level: 1 })).toBeVisible()
  await expect(view.getByTestId('create-agent')).toBeVisible()
  await expect(page.getByTestId('builder-studio')).toHaveCount(0)                   // Studio 를 열지 않는다(D699 4)
  await view.getByTestId('create-way-pc').click()
  await expect(page.getByTestId('agent-hub-setup')).toBeVisible()
})

test('Kimi accounts are lines of the same list with their own switch, quick add, and custom folder form', async ({ page }) => {
  const setupHint = { env: 'KIMI_CODE_HOME', dir_prefix: 'C:\\Users\\you\\.kimi-code-', login: true }
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'kimi'
    ? { ...r, agent_id: 'kimi', enabled: true, accounts_supported: true, account_setup: setupHint } : r))
  const roster = [
    ...structuredClone(ROSTER),
    { id: 'kimi', name: 'Kimi', harness_id: 'kimi', runtime: 'cli', enabled: true, agent_class: 'base' },
    { id: 'kimi-work', name: 'Kimi · Work', harness_id: 'kimi', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'kimi', label: 'Work', config_dir: 'C:\\Users\\you\\.kimi-code-work' } },
  ]
  const statuses = {
    ...STATUSES,
    kimi: { id: 'kimi', installed: true, logged_in: true, login_available: true },
    'kimi-work': { id: 'kimi-work', installed: true, logged_in: false, login_available: true },
  }
  const { writes } = await stubConnect(page, { catalog, roster, statuses, onWrite: ({ method, path, body, state }) => {
    const toggle = path.match(/^\/api\/agent-catalog\/accounts\/([^/]+)\/enabled$/)
    if (method === 'PUT' && toggle) {
      roster.find((a) => a.id === decodeURIComponent(toggle[1])).enabled = body.enabled
      return { json: { ok: true } }
    }
    if (method === 'POST' && path === '/api/agent-catalog/kimi/accounts') {
      const made = body?.auto
        ? { id: 'kimi-2', name: 'Kimi · Account 2', label: 'Account 2', config_dir: 'C:\\Users\\you\\.kimi-account-2' }
        : { id: body.id, name: `Kimi · ${body.label}`, label: body.label, config_dir: body.config_dir }
      roster.push({ id: made.id, name: made.name, harness_id: 'kimi', runtime: 'cli', enabled: true, agent_class: 'base',
        account: { vendor: 'kimi', label: made.label, config_dir: made.config_dir } })
      state.statuses[made.id] = { id: made.id, installed: true, logged_in: false, login_available: true }
      return { json: { ...catalog, account_id: made.id,
        installed: catalog.installed.map((r) => (r.id === 'kimi' ? { ...r, agents: [...(r.agents || []), made] } : r)) } }
    }
    return null
  } })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'terminal', pages: [], code: false, paste: null } })
  const setup = await openSettings(page, 'connect')
  await pickProvider(setup, 'sub-kimi')

  const titles = setup.getByTestId('connect-sub-kimi').getByRole('region', { name: 'Accounts' }).locator('.settings-row-title')
  await expect(titles).toHaveText(['Kimi', 'Work'])
  const work = setup.getByTestId('connect-account-kimi-work')
  await expect(work.getByTestId('connect-account-kimi-work-action')).toHaveText('Sign in')
  await expect(setup.getByTestId('connect-other-agent-kimi-work')).toHaveCount(0)

  const workSwitch = work.getByTestId('connect-account-kimi-work-switch')
  await expect(workSwitch).toHaveAttribute('aria-checked', 'true')
  await workSwitch.click()
  await expect(workSwitch).toHaveAttribute('aria-checked', 'false')
  expect(writes.filter((w) => w.path === '/api/agent-catalog/accounts/kimi-work/enabled').map((w) => w.body)).toEqual([{ enabled: false }])

  // 기본 Kimi 등록의 스위치도 ACCOUNT_HARNESSES 경로(단건 계정 토글)를 탄다
  const baseSwitch = setup.getByTestId('connect-account-kimi-switch')
  await baseSwitch.click()
  await expect(baseSwitch).toHaveAttribute('aria-checked', 'false')
  expect(writes.filter((w) => w.path === '/api/agent-catalog/accounts/kimi/enabled').map((w) => w.body)).toEqual([{ enabled: false }])
  expect(writes.filter((w) => w.path === '/api/agent-catalog/kimi/enabled')).toEqual([])

  // 빠른 추가 - 한 번 누름이 Kimi 계정 폴더를 만들고 새 줄 안에서 로그인 카드를 연다
  await setup.getByTestId('connect-sub-kimi-add-account').click()
  await expect.poll(() => writes.filter((w) => w.method === 'POST' && w.path === '/api/agent-catalog/kimi/accounts').length).toBe(1)
  expect(writes.find((w) => w.path === '/api/agent-catalog/kimi/accounts').body).toEqual({ auto: true })
  const fresh = setup.getByTestId('connect-account-kimi-2')
  await expect(titles).toHaveText(['Kimi', 'Work', 'Account 2'])
  await expect(fresh.getByTestId('sign-in-card')).toBeVisible()
  await expect.poll(() => login.opened.map((o) => o.id), { timeout: 20000 }).toEqual(['kimi-2'])
  await fresh.getByTestId('sign-in-cancel').click()

  // ⋯ › Add account with a custom folder… - KIMI_CODE_HOME 제안 폴더로 등록한다
  const form = await openAccountForm(setup, 'kimi')
  await form.getByLabel('Account label', { exact: true }).fill('Personal')
  await form.getByTestId('account-form-advanced').locator('summary').click()
  await expect(form.getByLabel('Config directory', { exact: true })).toHaveValue('C:\\Users\\you\\.kimi-code-personal')
  await expect(form.getByLabel('Account ID', { exact: true })).toHaveValue('kimi-personal')
  await expect(form).toContainText('KIMI_CODE_HOME=C:\\Users\\you\\.kimi-code-personal')
  await form.getByRole('button', { name: 'Register account', exact: true }).click()
  await expect.poll(() => writes.filter((w) => w.method === 'POST' && w.path === '/api/agent-catalog/kimi/accounts').length).toBe(2)
  expect(writes.filter((w) => w.path === '/api/agent-catalog/kimi/accounts')[1].body).toEqual({
    id: 'kimi-personal', label: 'Personal', config_dir: 'C:\\Users\\you\\.kimi-code-personal',
  })
  await expect(titles).toHaveText(['Kimi', 'Work', 'Account 2', 'Personal'])
})

for (const { cleanupPending, closeEarly } of [
  { cleanupPending: false, closeEarly: false }, { cleanupPending: true, closeEarly: false }, { cleanupPending: true, closeEarly: true },
]) test(`duplicate sign-in via paste-code is blocked and Remove account works across providers (cleanup ${cleanupPending ? 'pending' : 'complete'}, card ${closeEarly ? 'closed' : 'open'})`, async ({ page }) => {
  const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
  const { join } = await import('node:path')
  const { mkdirSync } = await import('node:fs')
  const output = process.env.NABLA_ACCOUNT_DEDUPE_SCREENSHOTS
  if (output) mkdirSync(output, { recursive: true })
  const setupHint = (env, prefix) => ({ env, dir_prefix: `C:\\Users\\you\\${prefix}`, login: true })
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (
    r.id === 'claude' ? { ...r, accounts_supported: true, account_setup: setupHint('CLAUDE_CONFIG_DIR', '.claude-') }
      : r.id === 'codex' ? { ...r, accounts_supported: true, account_setup: setupHint('CODEX_HOME', '.codex-') }
        : r
  ))
  catalog.installed = catalog.installed.filter((r) => r.id !== 'kimi')
  catalog.installed.push({ id: 'kimi', name: 'Kimi', location: 'Windows', distro: null, binary: 'kimi', path: 'C:\\tools\\kimi.exe',
    agent_id: 'kimi', enabled: true, default: false, accounts_supported: true, account_setup: setupHint('KIMI_CODE_HOME', '.kimi-code-'),
    agents: [{ id: 'kimi', name: 'Kimi', enabled: true, default: false, account_explicit: false }] })
  const roster = [
    ...structuredClone(ROSTER),
    { id: 'kimi', name: 'Kimi', harness_id: 'kimi', runtime: 'cli', enabled: true, agent_class: 'base' },
    { id: 'claude-2', name: 'Claude Code · Account 2', harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'claude', label: 'Account 2' } },
    { id: 'codex-2', name: 'Codex · Account 2', harness_id: 'codex', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'codex', label: 'Account 2' } },
    { id: 'kimi-2', name: 'Kimi · Account 2', harness_id: 'kimi', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'kimi', label: 'Account 2' } },
  ]
  const statuses = {
    ...STATUSES,
    claude: { ...STATUSES.claude, logged_in: true, email: 'owner@example.test', login_available: true, logout_available: true },
    codex: { ...STATUSES.codex, logged_in: true, email: 'owner@example.test', login_available: true, logout_available: true },
    kimi: { id: 'kimi', installed: true, logged_in: true, email: 'owner@example.test', login_available: true },
    'claude-2': { id: 'claude-2', installed: true, logged_in: true, email: 'second@example.test', login_available: true, logout_available: true },
    'codex-2': { id: 'codex-2', installed: true, logged_in: false, login_available: true },
    'kimi-2': { id: 'kimi-2', installed: true, logged_in: false, login_available: true },
  }
  const { writes, state: server } = await stubConnect(page, { catalog, roster, statuses, onWrite: ({ method, path, state }) => {
    const add = path.match(/^\/api\/agent-catalog\/(claude|codex|kimi)\/accounts$/)
    if (method === 'POST' && add) {
      const hid = add[1]
      const madeId = `${hid}-3`
      const toolName = hid === 'claude' ? 'Claude Code' : hid === 'codex' ? 'Codex' : 'Kimi'
      const made = { id: madeId, name: `${toolName} · Account 3` }
      roster.push({ ...made, harness_id: hid, runtime: 'cli', enabled: true, agent_class: 'base',
        account: { vendor: hid, label: 'Account 3', config_dir: `C:\\Users\\you\\.${hid}-account-3` } })
      state.statuses[madeId] = { id: madeId, installed: true, logged_in: false, login_available: true }
      return { json: { ...catalog, account_id: madeId,
        installed: catalog.installed.map((r) => (r.id === hid ? { ...r, agents: [...(r.agents || []), made] } : r)) } }
    }
    const del = path.match(/^\/api\/registry\/roster\/([^/]+)$/)
    if (method === 'DELETE' && del) {
      const id = decodeURIComponent(del[1])
      const idx = roster.findIndex((a) => a.id === id)
      if (idx >= 0) roster.splice(idx, 1)
      delete state.statuses[id]
      for (const item of catalog.installed) {
        if (item.agent_id === id) { item.agent_id = null; item.enabled = false }
        if (Array.isArray(item.agents)) item.agents = item.agents.filter((a) => a.id !== id)
      }
      return { json: { deleted: true, id } }
    }
    return null
  } })
  const login = await stubLoginTerminal(page, {
    signIn: { kind: 'page', pages: [['claude.com', '/cai/oauth/authorize']], code: false, paste: true },
  })
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  await page.setViewportSize({ width: 1440, height: 900 })
  const setup = await openSettings(page, 'connect')

  // 1) Duplicate block on Claude paste-code flow: backend removes the pending duplicate slot; UI refreshes without sending DELETE
  await setup.getByTestId('connect-sub-claude-add-account').click()
  const dupRow = setup.getByTestId('connect-account-claude-3')
  await expect(dupRow).toBeVisible()
  await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(1)
  login.prompt({ url: 'https://claude.com/cai/oauth/authorize?code=true&state=SYNTH', paste: true })
  const pasteInput = dupRow.getByLabel('Code from the sign-in page')
  await expect(pasteInput).toBeVisible()
  await pasteInput.fill('SYNTH-CODE')
  await dupRow.getByTestId('sign-in-paste-send').click()
  await expect.poll(() => login.typed.includes('\r')).toBe(true)
  if (closeEarly) {
    await dupRow.getByTestId('sign-in-cancel').click()
    await expect(dupRow.getByTestId('sign-in-card')).toHaveCount(0)
    await expect(setup.getByTestId('connect-sub-claude-duplicate')).toHaveCount(0)
  }
  // Simulate backend enforcing uniqueness on the pending slot (removing claude-3 from roster/catalog and reporting duplicate_of)
  const dupIdx = roster.findIndex((a) => a.id === 'claude-3')
  if (dupIdx >= 0) roster.splice(dupIdx, 1)
  for (const item of catalog.installed) {
    if (Array.isArray(item.agents)) item.agents = item.agents.filter((a) => a.id !== 'claude-3')
  }
  server.statuses['claude-3'] = {
    id: 'claude-3', installed: true, logged_in: false,
    duplicate_of: { id: 'claude', name: 'Claude' }, duplicate_removed: true,
    ...(cleanupPending ? { cleanup_pending: true } : {}),
  }
  if (!closeEarly) login.exit(0)

  // Duplicate slot is gone, existing accounts stay untouched, plain message appears, and client did not issue DELETE
  await expect(setup.getByTestId('connect-account-claude-3')).toHaveCount(0, { timeout: 15000 })
  const duplicateNotice = setup.getByTestId('connect-sub-claude-duplicate')
  await expect(duplicateNotice).toContainText('This account is already connected.')
  await expect(duplicateNotice.getByText('Account removed. Some settings could not be cleared.', { exact: true })).toHaveCount(cleanupPending ? 1 : 0)
  await expect(setup.getByTestId('connect-sub-claude')).toBeVisible()
  await expect(setup.getByTestId('connect-account-claude-2')).toBeVisible()
  expect(writes.filter((w) => w.method === 'DELETE')).toHaveLength(0)
  if (output && (!cleanupPending || closeEarly)) await page.screenshot({ path: join(output, cleanupPending ? 'duplicate-cleanup-warning.png' : 'duplicate-blocked.png'), animations: 'disabled' })
  if (cleanupPending) await duplicateNotice.getByRole('button', { name: 'Dismiss' }).click()   // 남은 일을 말하는 안내는 사람이 닫는다

  // 1b) Reauthenticating an established account as a duplicate preserves it (never client-deleted) and shows the plain message
  const acct2 = setup.getByTestId('connect-account-claude-2')
  await acct2.getByRole('button', { name: 'More actions for Claude Code · Account 2' }).click()
  await page.getByRole('menuitem', { name: 'Sign in again', exact: true }).click()
  await expect(acct2.getByTestId('sign-in-card')).toBeVisible()
  await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(2)
  await expect(duplicateNotice).toHaveCount(0)                                      // 다시 로그인을 시작하면 앞의 거절은 지난 일이다
  if (closeEarly) {
    // 기존 신원의 성공 상태는 새 로그인 결과가 아니다. 닫은 직후에도 이전 계정의 성공 상태를 한 번 받는다.
    const oldStatus = page.waitForResponse((res) => res.url().includes('/roster/claude-2/status?fresh=1'))
    await acct2.getByTestId('sign-in-cancel').click()
    await expect(acct2.getByTestId('sign-in-card')).toHaveCount(0)
    await oldStatus
    await expect(duplicateNotice).toHaveCount(0)
  }
  roster.find((a) => a.id === 'claude-2').enabled = false
  server.statuses['claude-2'] = {
    id: 'claude-2', installed: true, logged_in: true, email: 'owner@example.test',
    login_available: true, duplicate_of: { id: 'claude', name: 'Claude' }, duplicate_removed: false, duplicate_disabled: true,
  }
  if (!closeEarly) login.exit(0)
  await expect(acct2.getByTestId('sign-in-card')).toHaveCount(0, { timeout: 15000 })
  await expect(setup.getByTestId('connect-sub-claude-duplicate')).toContainText('This account is already connected.')
  await expect(duplicateNotice).not.toContainText('Account removed.')
  await expect(acct2).toBeVisible()
  expect(writes.filter((w) => w.method === 'DELETE')).toHaveLength(0)

  // 2) Delete account via ⋯ menu + light confirm (Cancel keeps it, Remove deletes it)
  await acct2.getByRole('button', { name: 'More actions for Claude Code · Account 2' }).click()
  if (output && !cleanupPending) await page.screenshot({ path: join(output, 'delete-menu.png'), animations: 'disabled' })
  await page.getByRole('menuitem', { name: 'Remove account', exact: true }).click()
  const confirm = page.getByRole('dialog', { name: 'Remove Claude Code · Account 2?' })
  await expect(confirm).toBeVisible()
  if (output && !cleanupPending) await page.screenshot({ path: join(output, 'delete-confirm.png'), animations: 'disabled' })
  await confirm.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(acct2).toBeVisible()

  await acct2.getByRole('button', { name: 'More actions for Claude Code · Account 2' }).click()
  await page.getByRole('menuitem', { name: 'Remove account', exact: true }).click()
  await confirm.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(setup.getByTestId('connect-account-claude-2')).toHaveCount(0)
  expect(writes.filter((w) => w.method === 'DELETE' && w.path === '/api/registry/roster/claude-2')).toHaveLength(1)

  // 3) Shared Remove account flow works for Codex and Kimi too
  for (const [sub, id, label] of [['chatgpt', 'codex-2', 'Codex · Account 2'], ['kimi', 'kimi-2', 'Kimi · Account 2']]) {
    await pickProvider(setup, `sub-${sub}`)
    const rowEl = setup.getByTestId(`connect-account-${id}`)
    await rowEl.getByRole('button', { name: `More actions for ${label}` }).click()
    await page.getByRole('menuitem', { name: 'Remove account', exact: true }).click()
    await page.getByRole('dialog', { name: `Remove ${label}?` }).getByRole('button', { name: 'Remove', exact: true }).click()
    await expect(setup.getByTestId(`connect-account-${id}`)).toHaveCount(0)
  }

  // 4) The first account goes the same way, and so does the only account of a provider that has one place for it (Grok)
  for (const [sub, id, label] of [['claude', 'claude', 'Claude Code'], ['grok', 'grok', 'Grok Build']]) {
    await pickProvider(setup, `sub-${sub}`)
    const line = setup.getByTestId(`connect-account-${id}`)
    const removeLine = async () => (await openAccountActions(setup, id)).getByRole('menuitem', { name: 'Remove account', exact: true }).click()
    await removeLine()
    const ask = page.getByRole('dialog', { name: `Remove ${label}?` })
    await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
    await expect(line).toBeVisible()
    expect(writes.filter((w) => w.method === 'DELETE' && w.path === `/api/registry/roster/${id}`)).toEqual([])
    await removeLine()
    await ask.getByRole('button', { name: 'Remove', exact: true }).click()
    await expect(line).toHaveCount(0)
    expect(writes.filter((w) => w.method === 'DELETE' && w.path === `/api/registry/roster/${id}`)).toHaveLength(1)
    // 떼어도 CLI 는 깔려 있다 - 같은 자리에서 다시 더한다
    await expect(setup.getByTestId(`connect-sub-${sub}-add-account`)).toHaveText('Add account')
  }
})

for (const { leaveProviders, disableFailed } of [
  { leaveProviders: false, disableFailed: false },
  { leaveProviders: true, disableFailed: false },
  { leaveProviders: false, disableFailed: true },
]) test(`overlapping closed sign-ins retain both duplicate receipts past the confirmation timeout (${disableFailed ? 'removal and deactivation failed' : leaveProviders ? 'leave providers' : 'stay'})`, async ({ page }) => {
  const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
  const { join } = await import('node:path')
  const { mkdirSync } = await import('node:fs')
  const output = process.env.NABLA_ACCOUNT_DEDUPE_SCREENSHOTS
  if (output) mkdirSync(output, { recursive: true })
  const catalog = structuredClone(CATALOG)
  const claude = catalog.installed.find((r) => r.id === 'claude')
  claude.accounts_supported = true
  claude.account_setup = { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:/Users/you/.claude-', login: true }
  const roster = structuredClone(ROSTER)
  let next = 2
  const { writes, state } = await stubConnect(page, { catalog, roster, statuses: structuredClone(STATUSES), onWrite: ({ method, path, state }) => {
    if (method !== 'POST' || path !== '/api/agent-catalog/claude/accounts') return null
    const n = next++
    const id = `claude-${n}`
    const made = { id, name: `Claude Code · Account ${n}`, harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'claude', label: `Account ${n}` } }
    roster.push(made)
    claude.agents.push(made)
    state.statuses[id] = { id, installed: true, logged_in: false, login_available: true }
    return { json: { ...catalog, account_id: id } }
  } })
  const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['claude.com', '/cai/oauth/authorize']], code: false, paste: true } })
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.clock.install()
  const setup = await openSettings(page, 'connect')
  for (const n of [2, 3]) {
    await setup.getByTestId('connect-sub-claude-add-account').click()
    const row = setup.getByTestId(`connect-account-claude-${n}`)
    await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(n - 1)
    login.prompt({ url: 'https://claude.com/cai/oauth/authorize', paste: true })
    await row.getByLabel('Code from the sign-in page').fill('SYNTH-CODE')
    await row.getByTestId('sign-in-paste-send').click()
    await expect.poll(() => login.typed.split('\r').length - 1).toBe(n - 1)
    if (!leaveProviders || n === 2) {
      await row.getByTestId('sign-in-cancel').click()
      await expect(row.getByTestId('sign-in-card')).toHaveCount(0)
    }
  }
  const notice = setup.getByTestId('connect-sub-claude-duplicate')
  await expect(notice).toHaveCount(0)
  if (leaveProviders) {
    // 두 번째 카드는 직접 닫지 않고 홈으로 간다. DOM 이 내려가도 Hub 가 두 감시를 쥔다.
    await setup.getByTestId('agent-hub-setup-back').click()
    await expect(setup).toHaveCount(0)
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  }
  // 두 카드가 닫힌 뒤 30초가 지나도 두 등록 모두 fresh 조회 대상으로 남는다.
  await page.clock.fastForward(31_000)
  roster.find((a) => a.id === 'claude-3').enabled = disableFailed
  state.statuses['claude-3'] = { installed: true, logged_in: false, duplicate_of: { id: 'claude', name: 'Claude' },
    duplicate_removed: false, duplicate_disabled: !disableFailed, duplicate_removal_failed: true }
  if (leaveProviders) {
    // 돌아가기 전에 실제 fresh 조회로 영수증을 받아야 한다.
    let received = false
    const record = async (res) => {
      if (res.url().includes('/roster/claude-3/status?fresh=1') && (await res.json().catch(() => null))?.duplicate_removal_failed) received = true
    }
    page.on('response', record)
    await expect(async () => {
      await page.clock.fastForward(16_000)
      await expect.poll(() => received, { timeout: 2000 }).toBe(true)
    }).toPass({ timeout: 10000 })
    page.off('response', record)
  } else {
    await page.clock.fastForward(16_000)
    await expect(notice.getByText('New account could not be removed.', { exact: true })).toHaveCount(1)      // 보조 글은 접힌 Details 안이다(D736)
    await expect(setup.getByTestId('connect-account-claude-3')).toBeVisible()
    await expect(setup.getByTestId('connect-account-claude-3-switch')).toHaveAttribute('aria-checked', String(disableFailed))
    await expect(setup.getByTestId('connect-account-claude-3-meta')).toContainText('Already connected')
    await notice.scrollIntoViewIfNeeded()
    if (output) await page.screenshot({ path: join(output, disableFailed ? 'duplicate-removal-and-deactivation-failed.png' : 'duplicate-removal-failed.png'), animations: 'disabled' })
  }

  // 두 번째 시도가 종료된 뒤에야 첫 번째의 영수증을 받는다. 먼저 표시한 실패 안내도 지워지지 않는다.
  roster.splice(roster.findIndex((a) => a.id === 'claude-2'), 1)
  claude.agents = claude.agents.filter((a) => a.id !== 'claude-2')
  state.statuses['claude-2'] = { installed: true, logged_in: false, duplicate_of: { id: 'claude', name: 'Claude' },
    duplicate_removed: true, cleanup_pending: true }
  if (leaveProviders) {
    let received = false
    const record = async (res) => {
      if (res.url().includes('/roster/claude-2/status?fresh=1') && (await res.json().catch(() => null))?.cleanup_pending) received = true
    }
    page.on('response', record)
    await expect(async () => {
      await page.clock.fastForward(16_000)
      await expect.poll(() => received, { timeout: 2000 }).toBe(true)
    }).toPass({ timeout: 10000 })
    page.off('response', record)
    await expect(setup).toHaveCount(0)
    // 서버 영수증은 오래 보관되지 않는다. 화면이 돌아오기 전에 만료되어도 이미 받은 두 안내는 남는다.
    delete state.statuses['claude-2']
    state.statuses['claude-3'] = { ...state.statuses['claude-3'], duplicate_removal_failed: false }
    await page.getByTestId('agent-hub-connect-open').click()
    await expect(setup).toBeVisible()
  }
  // 첫 영수증의 목록 갱신이 폴링 효과를 다시 세울 수도 있다. 새 효과의 한 주기까지 가상 시간을 보낸다.
  await expect(async () => {
    await page.clock.fastForward(16_000)
    await expect(notice.getByText('Account removed. Some settings could not be cleared.', { exact: true })).toHaveCount(1, { timeout: 2000 })
  }).toPass({ timeout: 10000 })
  await expect(notice.getByText('New account could not be removed.', { exact: true })).toHaveCount(1)
  await expect(notice.getByText('This account is already connected.', { exact: true })).toHaveCount(2)
  await expect(setup.getByTestId('connect-account-claude-2')).toHaveCount(0)
  await expect(setup.getByTestId('connect-account-claude-3')).toBeVisible()
  await expect(setup.getByTestId('sign-in-card')).toHaveCount(0)
  await expect(setup.getByTestId('connect-sub-claude')).toBeVisible()
  expect(writes.filter((w) => w.method === 'DELETE')).toHaveLength(0)
})

test('agent detail retains a delayed duplicate cleanup receipt while another tab is open', async ({ page }) => {
  const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
  const { railItem } = await import('./frame.js')
  const catalog = structuredClone(CATALOG)
  const claude = catalog.installed.find((r) => r.id === 'claude')
  claude.accounts_supported = true
  const pending = { id: 'claude-pending', name: 'Claude Code · Pending', harness_id: 'claude', runtime: 'cli',
    enabled: true, agent_class: 'base', engine: { model_id: 'claude-code' }, account: { vendor: 'claude', label: 'Pending' } }
  claude.agents = [pending]
  const roster = [...structuredClone(ROSTER), pending]
  const { state, writes } = await stubConnect(page, { catalog, roster, statuses: {
    ...STATUSES, [pending.id]: { installed: true, logged_in: false, login_available: true },
  } })
  await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
  await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
  await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
  const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['claude.com', '/cai/oauth/authorize']], code: false, paste: true } })
  await page.clock.install()
  const setup = await openSettings(page, 'connect')
  await setup.getByTestId(`connect-account-${pending.id}`).getByRole('button', { name: 'More actions for Claude Code · Pending' }).click()
  await page.getByRole('menuitem', { name: 'Open agent page' }).click()
  await expect(page.getByTestId('agent-detail')).toBeVisible()
  await page.getByTestId(`login-detail-${pending.id}`).click()
  const card = page.getByTestId('sign-in-card')
  await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(1)
  login.prompt({ url: 'https://claude.com/cai/oauth/authorize', paste: true })
  await card.getByLabel('Code from the sign-in page').fill('SYNTH-CODE')
  await card.getByTestId('sign-in-paste-send').click()
  await expect.poll(() => login.typed.includes('\r')).toBe(true)
  await card.getByTestId('sign-in-cancel').click()
  await expect(card).toHaveCount(0)

  // 탭이 보이지 않아도 후속 fresh 요청을 보내고, 돌아오기 전 서버 영수증이 만료되어도 토스트를 보존한다.
  const hub = page.getByTestId('agent-hub')
  await railItem(page, 'Chat').click()
  await expect(hub).not.toBeVisible()
  await page.clock.fastForward(31_000)
  roster.splice(roster.indexOf(pending), 1)
  claude.agents = []
  state.statuses[pending.id] = { installed: true, logged_in: false, duplicate_of: { id: 'claude', name: 'Claude' },
    duplicate_removed: true, cleanup_pending: true }
  let received = false
  const record = async (res) => {
    if (res.url().includes(`/roster/${pending.id}/status?fresh=1`) && (await res.json().catch(() => null))?.cleanup_pending) received = true
  }
  page.on('response', record)
  await expect(async () => {
    await page.clock.fastForward(16_000)
    await expect.poll(() => received, { timeout: 2000 }).toBe(true)
  }).toPass({ timeout: 10000 })
  page.off('response', record)
  delete state.statuses[pending.id]
  // 토스트의 표시 시간과 서버 영수증 수명을 모두 넘겨도 아직 보여 주지 않은 안내는 남는다.
  await page.clock.fastForward(61_000)
  await expect(hub).not.toBeVisible()
  await railItem(page, 'Agent Hub').click()
  await expect(hub).toBeVisible()
  const toast = hub.getByTestId('toast')
  await expect(toast).toContainText('This account is already connected.')
  await expect(toast).toContainText('Account removed. Some settings could not be cleared.')
  expect(writes.filter((w) => w.method === 'DELETE')).toHaveLength(0)
})

for (const failure of ['cleanup', 'removal']) {
  test(`Other providers retains a delayed duplicate ${failure} notice while another tab is open`, async ({ page }) => {
    const { ownerStatus, ONBOARDING_DONE } = await import('./people.js')
    const { railItem } = await import('./frame.js')
    // 구독 줄이 대표하지 않는 두 번째 기반 등록은 Other providers 에 선다.
    const other = { ...CLAUDE, id: 'claude-other', name: 'Claude Code · Other' }
    const roster = [...structuredClone(ROSTER), other]
    const { state } = await stubConnect(page, { roster, statuses: {
      ...STATUSES, [other.id]: { installed: true, logged_in: false, login_available: true },
    } })
    await page.route('**/api/auth/**', (route) => route.fulfill({ json: ownerStatus() }))
    await page.route('**/api/approvals/**', (route) => route.fulfill({ json: { mode: 'none' } }))
    await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
    const login = await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['claude.com', '/cai/oauth/authorize']], code: false, paste: true } })
    await page.clock.install()
    const setup = await openSettings(page, 'connect')
    await pickProvider(setup, `other-agent-${other.id}`)
    const row = setup.getByTestId(`connect-other-agent-${other.id}`)
    await row.getByRole('button', { name: 'More actions for Claude Code · Other' }).click()
    await page.getByRole('menuitem', { name: 'Sign in', exact: true }).press('Enter')
    const card = page.getByTestId('sign-in-card')
    await expect.poll(() => login.sockets, { timeout: 20000 }).toBe(1)
    login.prompt({ url: 'https://claude.com/cai/oauth/authorize', paste: true })
    await card.getByLabel('Code from the sign-in page').fill('SYNTH-CODE')
    await card.getByTestId('sign-in-paste-send').click()
    await expect.poll(() => login.typed.includes('\r')).toBe(true)
    await card.getByTestId('sign-in-cancel').click()
    await expect(card).toHaveCount(0)

    await railItem(page, 'Chat').click()
    await expect(setup).not.toBeVisible()
    await page.clock.fastForward(31_000)
    const outcome = failure === 'cleanup' ? { duplicate_removed: true, cleanup_pending: true }
      : { duplicate_removed: false, duplicate_disabled: false, duplicate_removal_failed: true }
    if (failure === 'cleanup') roster.splice(roster.indexOf(other), 1)
    state.statuses[other.id] = { installed: true, logged_in: false, duplicate_of: { id: 'claude', name: 'Claude' }, ...outcome }
    let received = false
    const record = async (res) => {
      if (res.url().includes(`/roster/${other.id}/status?fresh=1`) && (await res.json().catch(() => null))?.duplicate_of) received = true
    }
    page.on('response', record)
    await expect(async () => {
      await page.clock.fastForward(16_000)
      await expect.poll(() => received, { timeout: 2000 }).toBe(true)
    }).toPass({ timeout: 10000 })
    page.off('response', record)
    if (failure === 'cleanup') delete state.statuses[other.id]
    else state.statuses[other.id] = { installed: true, logged_in: null, uniqueness_verified: false }
    // 숨겨진 토스트가 6초 타이머로 영수증을 소비하면 서버 만료 뒤 복구할 수 없다.
    await page.clock.fastForward(61_000)
    await expect(setup).not.toBeVisible()
    // 레일로 돌아오면 Agent Hub 는 홈이다(D746) - Back 으로 나간 때와 같이 안내는 Hub 의 로그인 감시에 보존되어, Connect agents 를 다시 열면 선다
    await railItem(page, 'Agent Hub').click()
    await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
    await expect(setup).not.toBeVisible()
    await page.getByTestId('agent-hub-connect-open').click()
    await expect(setup).toBeVisible()
    const toast = setup.getByTestId('toast')
    await expect(toast).toContainText('This account is already connected.')
    await expect(toast).toContainText(failure === 'cleanup' ? 'Account removed. Some settings could not be cleared.' : 'New account could not be removed.')
  })
}

test('Providers keeps a plan-inactive Claude account visible in Usage, warns in Accounts, and links to Open billing instead of Sign in', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  catalog.installed = catalog.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true } : r))
  const roster = [
    ...structuredClone(ROSTER),
    { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base',
      account: { vendor: 'claude', label: 'Work' } },
  ]
  const statuses = {
    ...STATUSES,
    claude: { ...STATUSES.claude, installed: true, logged_in: true, email: 'first@example.test', login_available: true },
    'claude-work': { id: 'claude-work', installed: true, logged_in: true, email: 'work@example.test', login_available: true },
  }
  const resets = new Date(Date.now() + 3 * 3_600_000).toISOString()
  await stubConnect(page, { catalog, roster, statuses })
  await page.route('**/api/usage*', (route) => route.fulfill({ json: {
    as_of: new Date().toISOString(),
    providers: { claude: { status: 'error', failure_kind: 'plan-inactive', windows: [] } },
    local: { by_model: {}, by_agent: {}, days: [] },
    agents: [
      { id: 'claude', name: 'Claude Code', provider_id: 'claude', account_id: 'claude', quota: { known: false, fresh: false, windows: [] } },
      { id: 'claude-work', name: 'Claude Code · Work', provider_id: 'claude', account_id: 'claude:agent-claude-work',
        quota: { known: true, fresh: true, windows: [{ id: 'session', label: 'Session (5h)', percent: 34, resets_at: resets, severity: 'normal' }] } },
    ],
    accounts: [
      { id: 'claude', vendor: 'claude', label: null, default: true, email: 'first@example.test', plan: 'Max',
        status: 'error', failure_kind: 'plan-inactive', error: 'HTTP 403', windows: [] },
      { id: 'claude:agent-claude-work', vendor: 'claude', label: 'Work', default: false, email: 'work@example.test', plan: 'Pro',
        status: 'ok', as_of: new Date().toISOString(),
        windows: [{ id: 'session', label: 'Session (5h)', percent: 34, resets_at: resets, severity: 'normal' }] },
    ],
  } }))

  const setup = await openSettings(page, 'connect')
  // 왼쪽 목록 짧은 상태: 두 계정 중 하나만 막혔으므로 Account plan inactive
  await expect(setup.getByTestId('connect-pick-sub-claude')).toContainText('Account plan inactive')

  // Accounts 칸: 막힌 첫 계정 줄에 Plan inactive 낱말(warn) · Open billing 링크가 서고 로그인 단추는 없다
  const firstRow = setup.getByTestId('connect-account-claude')
  await expect(firstRow.getByTestId('connect-account-claude-block')).toHaveText('Plan inactive')
  await expect(firstRow.getByTestId('connect-account-claude-meta')).toContainText('Signed in as')
  await expect(firstRow).not.toContainText('first@example.test')
  const billing = firstRow.getByTestId('connect-account-claude-action')
  await expect(billing).toHaveText('Open billing')
  await expect(billing).toHaveAttribute('href', 'https://claude.ai/settings/billing')
  await expect(firstRow.getByRole('button', { name: /Sign in/ })).toHaveCount(0)

  // 둘째 계정(정상)은 막힘 낱말도 조치 단추도 없다
  const secondRow = setup.getByTestId('connect-account-claude-work')
  await expect(secondRow.getByTestId('connect-account-claude-work-block')).toHaveCount(0)
  await expect(secondRow.getByTestId('connect-account-claude-work-action')).toHaveCount(0)

  // Usage 칸: 두 계정 모두 서고, 첫 계정은 Plan inactive, 둘째 계정은 34% 막대다
  const usage = setup.getByTestId('connect-usage')
  await expect(usage).toBeVisible()
  await expect(usage.locator('h3')).toHaveText(['Claude Code', 'Work'])
  await expect(usage.getByTestId('connect-usage-state-claude')).toHaveText('Plan inactive')
  await expect(usage.getByTestId('connect-usage-claude-work')).toContainText('34%')
})
