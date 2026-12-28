import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { test, expect as baseExpect } from './nablaTest.js'
import { json, openApp, stubApi } from './people.js'
import { openSettingsSection } from './frame.js'
import { engineStatus } from './engineFixture.js'
import { stubLoginTerminal } from './login-terminal.js'
import { CATALOG, KEYS } from './settingsConnectFixtures.js'

const expect = baseExpect.configure({ timeout: 15_000 })
test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {}, viewport: { width: 1280, height: 860 } })

const SHOTS = process.env.NABLA_FIRST_RUN_SHOTS || ''
async function shots(page, name) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  for (const theme of ['light', 'dark']) {
    await page.emulateMedia({ colorScheme: theme })
    await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
    await page.screenshot({ path: path.join(SHOTS, `${name}-${theme}.png`), animations: 'disabled' })
  }
  await page.emulateMedia({ colorScheme: 'light' })
  await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
}

const SOLO = { authenticated: true, via: 'session' }
const NEW = { state: 'new', at: null, auto_open: true }
const DONE = { state: 'completed', at: '2026-12-01T00:00:00Z', auto_open: false }

const agent = (id, name) => ({ id, name, harness_id: id, runtime: 'cli', enabled: true })
const installed = (id, name) => ({ id, name, location: 'Windows', distro: null, binary: id, path: `C:/tools/${id}.exe`,
  agent_id: id, website: null, enabled: true, default: id === 'claude', agents: [] })
const FOUND = [agent('claude', 'Claude Code'), agent('codex', 'Codex'), agent('kimi', 'Kimi'), agent('hermes', 'Hermes')]
const FOUND_CATALOG = { ...CATALOG, installed: FOUND.map((a) => installed(a.harness_id, a.name)) }
const CLAUDE_OFFER = { id: 'claude', name: 'Claude Code', works_in: 'chat', install: 'synthetic installer' }
const NOTHING_CATALOG = { ...CATALOG, installed: [], available: [
  ...CATALOG.available,
  CLAUDE_OFFER,
  { id: 'codex', name: 'Codex', works_in: 'chat', install: 'synthetic installer' },
] }
const STATUS = {
  claude: { installed: true, logged_in: true, email: 'demo@example.com', login_available: true },
  codex: { installed: true, logged_in: false, login_available: true },
  kimi: { installed: true, logged_in: false, login_available: true },
  hermes: { installed: true, logged_in: null, login_available: false },
}
const HERMES = { installed: true, state: 'not_connected', connected: false, mcp_configured: false, connection_id: null, personal_agent_id: null,
  roster_agent_id: 'hermes', selected_profile: 'default', profiles: [{ id: 'default', name: 'default', active: true, job_count: 0 }],
  allowed_agents: [], chat_ready: false }
const HERMES_CONNECTED = { ...HERMES, state: 'connected', connected: true, mcp_configured: true, connection_id: 'hermes-personal',
  personal_agent_id: 'hermes-personal', allowed_agents: ['claude', 'codex'] }
const HERMES_ABSENT = { ...HERMES, installed: false, state: 'not_installed', roster_agent_id: null, selected_profile: null, profiles: [] }
const LOCAL_MODEL = { ref: 'ollama:qwen3-coder', id: 'qwen3-coder', display_name: 'Qwen3 Coder', server_kind: 'ollama', base_url: 'http://127.0.0.1:11434/v1',
  role: 'agent', agent_capable: true, supports_tools: true, capabilities: ['completion', 'tools'], efforts: [], parameter_size: '30B', context_length: 32768 }
const discovery = (agentModels) => ({ servers: [{ kind: 'ollama', label: 'Ollama', base_url: 'http://127.0.0.1:11434/v1', reachable: agentModels.length > 0,
  model_count: agentModels.length, agent_count: agentModels.length, non_agent_count: 0, error: null }],
  agent_models: agentModels, non_agent_models: [], labs_endpoints: [], labs_error: null, policy_note: '' })

function world({ roster = [], found = FOUND, catalog = FOUND_CATALOG, statuses = STATUS, hermes = HERMES, local = [LOCAL_MODEL],
  onboarding = NEW, holdModels = null, holdAdopt = null, holdCatalog = null, holdLocal = null, holdStatus = null } = {}) {
  const state = { roster: [...roster], answer: onboarding, writes: [], adopts: 0, hermes, hermesConnects: 0, added: [], projects: [],
    connect: { signedIn: false, shared: false, paired: false } }
  const connectStatus = () => json({ signed_in: state.connect.signedIn, account: state.connect.signedIn ? { user_id: 'usr_1', email: 'demo@example.com', tier: 'free' } : null,
    relay_url: 'https://connect.nablanous.com',
    this_device: { device_id: 'dev_here', name: 'Office PC', host_enabled: state.connect.shared, engine_environment_id: 'env-here' } })
  const codeState = () => ({ status: state.connect.paired ? 'paired' : 'waiting', reachable: true,
    device: state.connect.paired ? { client_jkt: 'jkt_1', label: 'Travel Laptop' } : null })
  const folder = { path: 'C:\\work\\sample-app', name: 'sample-app', parent: 'C:\\work', is_git: true, selectable: true, is_home: false, entries: [], roots: ['C:\\'], home: 'C:\\work' }
  const table = {
    'GET /api/auth/status': json(SOLO),
    'POST /api/auth/bootstrap': json({ detail: 'Not from this browser' }, 403),
    'GET /api/registry/roster': () => json(state.roster),
    'GET /api/registry/models': async () => { if (holdModels) await holdModels; return json([]) },
    'POST /api/registry/roster/adopt-all': async () => {
      state.adopts += 1
      if (holdAdopt) await holdAdopt
      state.roster = [...state.roster, ...found]
      return json({ added: found, skipped: [], errors: [], disabled_models: [] })
    },
    'GET /api/registry/roster/:id/status': async (_request, { id }) => { if (holdStatus) await holdStatus; return json(statuses[id] || { installed: false, logged_in: null }) },
    'GET /api/agent-catalog': async () => { if (holdCatalog) await holdCatalog; return json(catalog) },
    'GET /api/hermes/connect/status': () => json(state.hermes),
    'POST /api/hermes/connect': () => { state.hermesConnects += 1; state.hermes = HERMES_CONNECTED; return json(state.hermes) },
    'GET /api/registry/local-models/discover': async () => { if (holdLocal) await holdLocal; return json(discovery(local)) },
    'GET /api/settings/memory-embeddings': json({}),
    'GET /api/platform-agents': json({ agents: [] }),
    'GET /api/engine/status': json({ configured: false }),
    'GET /api/connect/status': connectStatus,
    'PUT /api/connect/settings': (request) => { state.connect.shared = request.postDataJSON().host_enabled === true; return connectStatus() },
    'POST /api/connect/auth/start': json({ login_id: 'login_1', authorize_url: 'https://connect.nablanous.com/v1/auth/authorize?login_id=login_1', expires_in: 300 }),
    'POST /api/connect/auth/poll': () => (state.connect.signedIn ? json({ status: 'authenticated' }) : json({ status: 'pending' }, 202)),
    'POST /api/connect/pairing-codes': () => json({ id: 'pair_1', expires_at: Math.floor(Date.now() / 1000) + 300, ...codeState(), code: 'K7M4-QP21',
      link: 'nabla-pair://relay/v1/dev_here/K7M4QP21' }),
    'GET /api/connect/pairing-codes/:id': () => json({ id: 'pair_1', expires_at: Math.floor(Date.now() / 1000) + 300, ...codeState() }),
    'DELETE /api/connect/pairing-codes/:id': json({ ok: true }),
    'GET /api/folders': json(folder),
    'GET /api/folders/recent': json({ recent: [] }),
    'GET /api/folders/projects': json({ projects: [] }),
    'GET /api/projects': () => json({ projects: state.projects }),
    'POST /api/projects': (request) => {
      state.added.push(request.postDataJSON())
      const project = { project_id: 'prj_sample', name: 'sample-app', clones: [{ path: folder.path }] }
      state.projects = [project]
      return json({ job_id: 'job_1', source: 'local', status: 'running', stage: 'registering', progress: 90, project: null, error: null }, 202)
    },
    'GET /api/projects/jobs/:id': () => json({ job_id: 'job_1', source: 'local', status: 'completed', stage: 'completed', progress: 100, project: state.projects[0], error: null }),
    'GET /api/onboarding': () => json(state.answer),
    'PUT /api/onboarding': (request) => {
      const next = request.postDataJSON()?.state
      state.writes.push(next)
      state.answer = { state: next, at: '2026-12-12T01:00:00Z', auto_open: false }
      return json(state.answer)
    },
  }
  return { state, table }
}

const firstRun = (page) => page.getByTestId('first-run-window')
const reads = (api) => api.calls.filter((call) => call === 'GET /api/onboarding').length
const strayWrites = (api) => api.unexpected.filter((call) => !call.startsWith('GET '))

test.describe('first-run window', () => {
  test('a fresh root opens one page: the agents of this PC, then the devices question, then a project, and Start records it once', async ({ page }) => {
    const { state, table } = world()
    const api = await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    const title = box.getByTestId('first-run-title')
    await expect(title).toBeFocused()
    expect(await title.evaluate((el) => getComputedStyle(el).outlineStyle)).toBe('none')
    expect(await box.evaluate((el) => { const s = getComputedStyle(el); return [s.boxShadow, s.borderTopWidth] })).toEqual(['none', '0px'])
    await expect(page.getByTestId('toast')).toHaveCount(0)

    const list = box.getByTestId('first-run-agents')
    await expect(list.getByTestId('connect-sub-claude-meta')).toContainText('Signed in as')
    await expect(list.getByTestId('connect-sub-chatgpt-action')).toHaveText('Sign in')
    await expect(list.getByTestId('connect-sub-kimi-action')).toHaveText('Sign in')
    await expect(list.getByTestId('connect-sub-hermes-action')).toHaveText('Connect')
    await expect(list.getByTestId('local-model-ollama:qwen3-coder')).toContainText('Qwen3 Coder')
    await expect(list.getByRole('button', { name: /^More actions/ })).toHaveCount(0)
    await expect(title).toHaveText('Welcome to Nabla. 1 agent ready.')
    const more = list.getByTestId('connect-install')
    await expect(more.getByTestId('connect-sub-copilot')).toBeHidden()
    await more.getByText('More agents').click()
    await expect(more.getByTestId('connect-sub-copilot-action')).toHaveText('Install')
    await more.getByText('More agents').click()
    await expect(list.getByTestId('first-run-agents-empty')).toHaveCount(0)
    expect(await box.innerText()).not.toMatch(/[A-Za-z]:[\\/]|https?:\/\/|\/api\//)
    await expect(box.locator('.btn-primary')).toHaveText(['Start'])
    await shots(page, '01-agents')

    await list.getByTestId('connect-sub-hermes-action').click()
    await list.getByTestId('hermes-connect-go').click()
    await expect(list.getByTestId('hermes-connect-step')).toHaveText('Hermes is connected')
    await expect(list.getByTestId('connect-sub-hermes-meta')).toHaveText('Connected as personal agent · default')
    await expect(title).toHaveText('Welcome to Nabla. 2 agents ready.')
    expect(state.hermesConnects).toBe(1)

    await expect(box.getByTestId('first-run-project')).toHaveCount(0)
    await box.getByTestId('first-run-devices-no').click()
    await expect(box.getByTestId('first-run-project-row')).toContainText('Pick a folder to work in')
    await expect(title).toHaveText("You're set. 2 agents ready.")
    await shots(page, '02-ready')

    await box.getByTestId('first-run-done').click()
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    expect(state.writes).toEqual(['completed'])
    expect(state.adopts).toBe(1)
    expect(reads(api)).toBe(1)
    expect(strayWrites(api)).toEqual([])

    await page.reload()
    await expect(page.locator('aside nav[aria-label="Main"]').getByRole('button').first()).toBeVisible({ timeout: 20_000 })
    await page.waitForTimeout(800)
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    expect(state.writes).toEqual(['completed'])
  })

  test('another computer: sign in, let it in with a code, and the page stays one calm list', async ({ page }) => {
    const { state, table } = world()
    await stubApi(page, table)
    await page.addInitScript(() => { window.open = (url) => { window.openedPage = String(url); return null } })
    await openApp(page)
    const box = firstRun(page)
    await box.getByTestId('first-run-devices-yes').click()
    await expect(box.getByTestId('first-run-devices-signin')).toContainText('Sign in with the same account on both.')
    await shots(page, '03-sign-in')
    await box.getByTestId('first-run-signin').click()
    await expect(box.getByTestId('first-run-devices-waiting')).toContainText('Finish signing in in your browser.')
    expect(await page.evaluate(() => window.openedPage)).toMatch(/^https:\/\/connect\.nablanous\.com\/v1\/auth\/authorize/)
    await expect(box.getByTestId('first-run-project')).toHaveCount(0)
    state.connect.signedIn = true

    await expect(box.getByTestId('first-run-share')).toBeVisible()
    await expect(box.getByTestId('first-run-project')).toBeVisible()
    expect(state.connect.shared).toBe(false)
    await box.getByTestId('first-run-share-go').click()
    await expect(box.getByTestId('pairing-code')).toHaveText('K7M4-QP21')
    expect(state.connect.shared).toBe(true)
    await shots(page, '04-code')
    state.connect.paired = true
    await expect(box.getByTestId('first-run-linked')).toHaveText('Travel Laptop can now use this computer.')
    await expect(box.getByTestId('pairing-code')).toHaveCount(0)
    await shots(page, '05-linked')
  })

  test('a picked folder becomes the project, and Start opens Chat', async ({ page }) => {
    const { state, table } = world()
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    await box.getByTestId('first-run-devices-no').click()
    await box.getByTestId('first-run-project-pick').click()
    const picker = page.getByTestId('folder-picker')
    await expect(picker).toBeVisible()
    await picker.getByRole('button', { name: 'Use this folder' }).click()
    await expect(picker).toHaveCount(0)
    await expect(box.getByTestId('first-run-project-row')).toContainText('sample-app')
    expect(state.added).toEqual([{ source: 'local', path: 'C:\\work\\sample-app' }])
    await box.getByTestId('first-run-done').click()
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    expect(state.writes).toEqual(['completed'])
  })

  test('while the search runs the page says so and asks nothing yet', async ({ page }) => {
    let release
    const { table } = world({ holdAdopt: new Promise((resolve) => { release = resolve }) })
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    await expect(box.getByRole('status').filter({ hasText: 'Looking for agents' })).toBeVisible()
    await expect(box.getByTestId('first-run-title')).toHaveText('Welcome to Nabla. Finding your agents.')
    await expect(box.getByTestId('first-run-agents')).toHaveCount(0)
    await expect(box.getByTestId('first-run-devices')).toHaveCount(0)
    release()
    await expect(box.getByTestId('connect-sub-hermes-action')).toHaveText('Connect')
    await expect(box.getByTestId('first-run-devices-ask')).toBeVisible()
  })

  test('the page, the agents it found and their sign-ins do not wait for the model list', async ({ page }) => {
    // 모델 목록은 CLI 마다 로그인을 묻고 온다 - 진짜 프로그램이 있는 PC 에서는 몇 초다
    const { table } = world({ holdModels: new Promise(() => {}) })
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    await expect(box.getByTestId('connect-sub-claude-meta')).toContainText('Signed in as')
    await expect(box.getByTestId('first-run-title')).toHaveText('Welcome to Nabla. 1 agent ready.')
    await expect(box.getByTestId('first-run-devices-ask')).toBeVisible()
    await expect(box.getByTestId('first-run-done')).toBeVisible()
  })

  test('rows only arrive below the ones already shown, so nothing moves while the install table, sign-ins and local models load', async ({ page }) => {
    let releaseCatalog, releaseLocal, releaseStatus
    const droid = { ...agent('droid', 'Droid'), agent_class: 'base' }
    const { table } = world({
      found: [...FOUND, droid],
      statuses: { ...STATUS, droid: { installed: true, logged_in: null, login_available: false } },
      holdCatalog: new Promise((resolve) => { releaseCatalog = resolve }),
      holdLocal: new Promise((resolve) => { releaseLocal = resolve }),
      holdStatus: new Promise((resolve) => { releaseStatus = resolve }),
    })
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    const list = box.getByTestId('first-run-agents')
    await expect(list.getByRole('status').filter({ hasText: 'Looking for agents' })).toBeVisible()
    await expect(list.locator('[data-agent-id]')).toHaveCount(0)

    releaseCatalog()
    const other = list.locator('[data-agent-id="droid"]')
    await expect(other).toBeVisible()
    const claude = await list.getByTestId('connect-sub-claude').boundingBox()
    const shown = await other.boundingBox()
    expect(shown.y).toBeGreaterThan(claude.y)

    // 로그인이 확인되면 그 줄의 둘째 글에 메일과 눈 단추가 선다 - 줄이 커지지 않아 아래의 줄은 그대로다
    releaseStatus()
    await expect(list.getByTestId('connect-sub-claude')).toContainText('Signed in as')
    expect((await list.getByTestId('connect-sub-claude').boundingBox()).height).toBe(claude.height)
    expect((await other.boundingBox()).y).toBe(shown.y)

    releaseLocal()
    const local = list.getByText('Qwen3 Coder')
    await expect(local).toBeVisible()
    expect((await other.boundingBox()).y).toBe(shown.y)
    expect((await local.boundingBox()).y).toBeGreaterThan(shown.y)
  })

  test('a long address gets shorter, and the button that shows it stays in sight', async ({ page }) => {
    const { table } = world({ statuses: { ...STATUS, claude: { ...STATUS.claude, email: 'a.very.long.name.that.does.not.fit.in.one.line@some-long-company-name.example.com' } } })
    await stubApi(page, table)
    await openApp(page)
    const row = firstRun(page).getByTestId('connect-sub-claude')
    const eye = row.getByRole('button', { name: 'Show email' })
    await expect(eye).toBeVisible()
    const meta = row.getByTestId('connect-sub-claude-meta')
    for (const width of [1280, 560]) {
      await page.setViewportSize({ width, height: 860 })
      await expect.poll(async () => { const [line, button] = [await meta.boundingBox(), await eye.boundingBox()]; return Math.round(line.x + line.width - button.x - button.width) }).toBe(0)
      expect(await meta.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
    }
    await eye.click()
    await expect(eye).toHaveAttribute('aria-pressed', 'true')
    await expect(meta).toContainText('a.very.long.name')
  })

  test('with no agent ready the one button is Skip for now, which records skipped and leaves the app as it was', async ({ page }) => {
    const { state, table } = world({ statuses: { ...STATUS, claude: { ...STATUS.claude, logged_in: false, email: null } } })
    const api = await stubApi(page, table)
    await openApp(page)
    await expect(firstRun(page).getByTestId('first-run-title')).toHaveText('Welcome to Nabla. Connect an agent to start.')
    await expect(firstRun(page).getByTestId('first-run-done')).toHaveCount(0)
    await firstRun(page).getByTestId('first-run-skip').click()
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    expect(state.writes).toEqual(['skipped'])
    expect(strayWrites(api)).toEqual([])
  })

  test('nothing found offers what works in Chat, and folds the rest', async ({ page }) => {
    const { state, table } = world({ found: [], catalog: NOTHING_CATALOG, statuses: {}, hermes: HERMES_ABSENT, local: [] })
    // Chat 이 스스로 깔 수 있는 Antigravity 는 로스터에 없어도 엔진의 목록에 있다 - 깔리지 않았으면 찾은 것이 아니다
    table['GET /api/engine/status'] = json(engineStatus())
    table['GET /api/engine/engines'] = json({ engine: { state: 'ok', code: null, message: null }, runningKnown: true, keepAwake: null, agents: {}, engines: [
      { instanceId: 'antigravity', driver: 'antigravity', account: 'default', name: 'Antigravity', useInChat: false, enabled: false, agents: [], engineOnly: true,
        instance: { installed: false, version: null, status: 'error', auth: 'unknown', authLabel: null, message: null } },
    ] })
    const api = await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    const list = box.getByTestId('first-run-agents')
    const offered = list.getByTestId('connect-subscriptions')
    await expect(offered.getByRole('button')).toHaveText(['Install', 'Install', 'Install', 'Install', 'Install'])
    await expect.poll(() => api.calls.includes('GET /api/engine/engines')).toBe(true)
    for (const id of ['claude', 'chatgpt', 'deepseek', 'antigravity', 'opencode']) await expect(offered.getByTestId(`connect-sub-${id}-action`)).toHaveText('Install')
    await expect(offered.getByTestId('connect-sub-claude-meta')).toHaveText('Your Claude plan through Claude Code')
    await expect(list.getByText('Antigravity', { exact: true })).toHaveCount(1)
    await expect(list.getByTestId('first-run-agents-empty')).toHaveCount(0)
    await expect(list.getByTestId('connect-local-models')).toHaveCount(0)
    await expect(box.getByTestId('first-run-title')).toHaveText('Welcome to Nabla. Install an agent to start.')
    await expect(box.getByTestId('first-run-devices-ask')).toBeVisible()
    await shots(page, '06-empty')
    const rest = list.getByTestId('connect-install')
    await expect(rest.getByTestId('connect-sub-hermes-action')).toBeHidden()
    await rest.getByText('More agents', { exact: true }).click()
    await expect(rest.getByTestId('connect-sub-hermes-action')).toHaveText('Install')
    await expect(rest.getByTestId('connect-sub-copilot-meta')).toHaveText('Your Copilot plan through Copilot CLI · Teams, in a terminal')
    await expect(rest.getByTestId('connect-sub-claude')).toHaveCount(0)
    await box.getByTestId('first-run-skip').click()
    expect(state.writes).toEqual(['skipped'])
  })

  test('an agent that cannot run in Chat is not enough to start: the ones that can are offered below it', async ({ page }) => {
    const kimi = agent('kimi', 'Kimi')
    const { table } = world({ found: [kimi], catalog: { ...NOTHING_CATALOG, installed: [{ ...installed('kimi', 'Kimi'), works_in: 'teams' }] }, statuses: { kimi: STATUS.kimi },
      hermes: HERMES_ABSENT, local: [] })
    await stubApi(page, table)
    await openApp(page)
    const rows = firstRun(page).getByTestId('connect-subscriptions')
    await expect(rows.getByRole('button')).toHaveText(['Sign in', 'Install', 'Install', 'Install', 'Install', 'Install'])
    await expect(rows.getByTestId('connect-sub-kimi-action')).toHaveText('Sign in')
  })

  test('an agent that runs on an API key takes the key in its row and is ready, with no sign-in', async ({ page }) => {
    const key = (saved) => ({ installed: true, logged_in: saved, login_available: false,
      snapshot: { auth: { status: saved ? 'authenticated' : 'unauthenticated', source: 'harness_key' } } })
    const statuses = { deepseek: key(false) }
    const keys = (saved) => ({ ...KEYS, keys: KEYS.keys.map((row) => (row.env === 'DEEPSEEK_API_KEY' ? { ...row, configured: saved, source: saved ? 'keyring' : null } : row)) })
    const { state, table } = world({ found: [{ ...agent('deepseek', 'DeepSeek'), harness_id: 'dsh' }], statuses, hermes: HERMES_ABSENT, local: [],
      catalog: { ...NOTHING_CATALOG, installed: [{ ...installed('dsh', 'DeepSeek'), agent_id: 'deepseek', works_in: 'chat' }],
        available: NOTHING_CATALOG.available.filter((row) => row.id !== 'dsh') } })
    const saved = []
    table['GET /api/settings/api-keys'] = () => json(keys(saved.length > 0))
    table['PUT /api/settings/api-keys'] = (request) => {
      saved.push(Object.keys(request.postDataJSON().keys))
      statuses.deepseek = key(true)
      return json({ ok: true, changed: ['DEEPSEEK_API_KEY'], keys: keys(true).keys, secure_storage: KEYS.secure_storage })
    }
    table['GET /api/registry/providers/deepseek/models'] = json({ ok: true, models: ['deepseek-v4-pro'], error: null })
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    const row = box.getByTestId('connect-sub-deepseek')
    await expect(row.getByTestId('connect-sub-deepseek-action')).toHaveText('Add key')
    await expect(box.getByRole('button', { name: 'Skip for now' })).toBeVisible()

    await row.getByTestId('connect-sub-deepseek-action').click()
    await row.getByTestId('key-input').fill('sk-TEST-only-not-a-real-key-88d1')
    await row.getByTestId('key-save').click()
    await expect(row.getByTestId('connect-sub-deepseek-meta')).toContainText('API key saved')
    await expect(row.getByTestId('connect-sub-deepseek-action')).toHaveCount(0)
    expect(saved).toEqual([['DEEPSEEK_API_KEY']])
    await box.getByRole('button', { name: 'No', exact: true }).click()
    await box.getByRole('button', { name: 'Start', exact: true }).click()
    await expect(box).toHaveCount(0)
    expect(state.writes).toEqual(['completed'])
  })

  test('installing an agent goes on to its sign-in in the same place, and no row moves', async ({ page }) => {
    let snapshot = NOTHING_CATALOG
    let stream, release, finished = false
    const rereading = new Promise((resolve) => { release = resolve })
    const { state, table } = world({ found: [], statuses: { claude: { ...STATUS.claude, logged_in: false, email: null } }, hermes: HERMES_ABSENT, local: [] })
    table['GET /api/agent-catalog'] = async () => { if (finished) await rereading; return json(snapshot) }
    table['GET /api/agent-catalog/claude/version'] = () => json({ installed: finished, version: finished ? '3.2.1' : null, offer: CLAUDE_OFFER })
    table['POST /api/agent-catalog/claude/setup'] = json({ id: 'first-run-install', alive: true })
    table['DELETE /api/terminals/first-run-install'] = json({ closed: true })
    table['PUT /api/agent-catalog/claude/enabled'] = () => {
      state.roster = [agent('claude', 'Claude Code')]
      snapshot = { ...snapshot, installed: [{ ...installed('claude', 'Claude Code'), works_in: 'chat' }] }
      return json(snapshot)
    }
    await stubApi(page, table)
    await stubLoginTerminal(page)
    await page.routeWebSocket('**/api/terminals/first-run-install/stream', (ws) => {
      stream = ws
      ws.send(JSON.stringify({ event: 'backlog', data: 'Synthetic installer running', info: { id: 'first-run-install', alive: true } }))
    })
    await openApp(page)
    const box = firstRun(page)
    const rows = box.getByTestId('connect-subscriptions')
    await rows.getByTestId('connect-sub-chatgpt-action').waitFor()
    const top = async (id) => Math.round((await rows.getByTestId(`connect-sub-${id}`).boundingBox()).y)
    const before = await top('claude')
    await rows.getByTestId('connect-sub-claude-action').click()
    const card = rows.getByTestId('install-card')
    const run = await card.getByTestId('install-run').boundingBox()
    await card.getByTestId('install-run').click()
    await expect.poll(() => Boolean(stream)).toBe(true)

    finished = true
    snapshot = { ...snapshot, installed: [{ ...installed('claude', 'Claude Code'), agent_id: null, enabled: false, works_in: 'chat' }],
      available: snapshot.available.filter((row) => row.id !== 'claude') }
    stream.send(JSON.stringify({ event: 'exit', info: { id: 'first-run-install', alive: false, exit_code: 0 } }))
    await expect(card.getByTestId('install-title')).toHaveText('Claude Code 3.2.1 is installed')
    await expect(card.getByTestId('install-done')).toHaveCount(0)
    await page.evaluate(() => {
      window.sawDone = false
      new MutationObserver(() => { if (document.querySelector('[data-testid="install-done"]')) window.sawDone = true }).observe(document.body, { childList: true, subtree: true })
    })
    release()
    const next = card.getByTestId('connect-sub-claude-action')
    await expect(next).toHaveText('Sign in')
    await expect(rows.getByTestId('connect-sub-claude-action')).toHaveCount(1)
    expect(Math.round((await next.boundingBox()).x)).toBe(Math.round(run.x))
    expect(await top('claude')).toBe(before)
    await shots(page, '07-installed')

    await next.click()
    await expect(rows.getByTestId('connect-sub-claude').getByTestId('sign-in-card')).toBeVisible()
    expect(await page.evaluate(() => window.sawDone)).toBe(false)
    await expect(card).toHaveCount(0)
    expect(await top('claude')).toBe(before)
    await expect(rows.getByTestId('connect-sub-chatgpt-action')).toHaveText('Install')
  })

  test('first run offers Windows installs when one WSL distro could not be checked', async ({ page }) => {
    const catalog = { ...NOTHING_CATALOG, available: [
      { id: 'devin', name: 'Devin', install: 'synthetic installer' },
      { id: 'hermes', name: 'Hermes', wsl_install: 'synthetic installer' },
    ], distros: ['Ubuntu'], errors: ['Could not inspect WSL Ubuntu'] }
    const { table } = world({ found: [], catalog, statuses: {}, hermes: HERMES_ABSENT, local: [] })
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    const list = box.getByTestId('first-run-agents')
    await expect(list.getByTestId('first-run-agents-empty')).toHaveText('No agents found on this computer.')
    await expect(list.getByText('More agents')).toHaveCount(0)
    await expect(list.getByTestId('connect-sub-devin-action')).toHaveText('Install')
    await expect(list.getByTestId('connect-sub-hermes-action')).toHaveCount(0)
  })

  test('focus rescan leaves the offered rows where they stand', async ({ page }) => {
    let release, scanning = false
    const pending = new Promise((resolve) => { release = resolve })
    const { table } = world({ found: [], catalog: NOTHING_CATALOG, statuses: {}, hermes: HERMES_ABSENT, local: [] })
    const read = table['GET /api/agent-catalog']
    table['GET /api/agent-catalog'] = async (...args) => {
      if (scanning) await pending
      return read(...args)
    }
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    const list = box.getByTestId('first-run-agents')
    const offered = list.getByTestId('connect-subscriptions')
    const rest = list.getByTestId('connect-install')
    await expect(offered.getByTestId('connect-sub-claude-action')).toHaveText('Install')
    await rest.getByText('More agents', { exact: true }).click()

    scanning = true
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(offered.getByTestId('connect-sub-claude-meta')).toHaveText('Checking installation')
    await expect(rest.getByTestId('connect-sub-devin-meta')).toHaveText('Checking installation')
    await expect(offered.getByTestId('connect-sub-devin')).toHaveCount(0)
    release()
    await expect(offered.getByTestId('connect-sub-claude-action')).toHaveText('Install')
  })

  test('first-run discovery keeps an open installer and its terminal across the empty-state transition', async ({ page }) => {
    const devin = { id: 'devin', name: 'Devin', install: 'synthetic installer' }
    let snapshot = { ...NOTHING_CATALOG, available: [{ id: 'claude', name: 'Claude Code', install: 'synthetic installer' }, devin] }
    let stream, starts = 0, closes = 0, finished = false
    const { table } = world({ found: [], statuses: {}, hermes: HERMES_ABSENT, local: [] })
    table['GET /api/agent-catalog'] = () => json(snapshot)
    table['GET /api/agent-catalog/devin/version'] = () => json({
      installed: finished, version: finished ? '1.2.3' : null, offer: devin,
    })
    table['POST /api/agent-catalog/devin/setup'] = () => {
      starts += 1
      return json({ id: 'first-run-install', alive: true })
    }
    table['DELETE /api/terminals/first-run-install'] = () => {
      closes += 1
      return json({ closed: true })
    }
    await stubApi(page, table)
    await page.routeWebSocket('**/api/terminals/first-run-install/stream', (ws) => {
      stream = ws
      ws.send(JSON.stringify({ event: 'backlog', data: 'Synthetic installer running', info: { id: 'first-run-install', alive: true } }))
    })
    await openApp(page)
    const box = firstRun(page)
    const list = box.getByTestId('first-run-agents')
    await expect(list.getByTestId('first-run-agents-empty')).toBeVisible()
    const install = list.getByTestId('connect-install')
    const summary = install.locator(':scope > summary')
    await expect(summary).toBeAttached()
    await expect(summary).toBeHidden()
    await install.getByTestId('connect-sub-devin-action').click()
    const card = install.getByTestId('install-card')
    await card.getByTestId('install-run').click()
    await expect.poll(() => Boolean(stream)).toBe(true)

    snapshot = { ...snapshot, installed: [installed('claude', 'Claude Code')], available: snapshot.available.filter((r) => r.id !== 'claude') }
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(list.getByTestId('connect-subscriptions').getByTestId('connect-sub-claude')).toBeVisible()
    await expect(list.getByTestId('first-run-agents-empty')).toHaveCount(0)
    await expect(summary).toBeVisible()
    await expect(summary).toHaveText('More agents')
    await expect(card).toBeVisible()
    await expect(card).toHaveAttribute('data-phase', 'running')
    expect(closes).toBe(0)

    finished = true
    stream.send(JSON.stringify({ event: 'exit', info: { id: 'first-run-install', alive: false, exit_code: 0 } }))
    await expect(card).toHaveAttribute('data-phase', 'done')
    expect(starts).toBe(1)
    expect(closes).toBe(0)
    await card.getByTestId('install-done').click()
    await expect.poll(() => closes).toBe(1)
  })

  test('a PC with only a local model never says nothing was found while the local scan runs', async ({ page }) => {
    let releaseLocal
    const { table } = world({ found: [], catalog: NOTHING_CATALOG, statuses: {}, hermes: HERMES_ABSENT, holdLocal: new Promise((resolve) => { releaseLocal = resolve }) })
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    const list = box.getByTestId('first-run-agents')
    await expect(list.getByTestId('connect-subscriptions')).toHaveCount(0)
    await page.waitForTimeout(500)
    await expect(list.getByTestId('first-run-agents-empty')).toHaveCount(0)
    await expect(list.getByTestId('connect-install')).toHaveCount(0)
    releaseLocal()
    await expect(list.getByTestId('local-model-ollama:qwen3-coder')).toContainText('Qwen3 Coder')
    await expect(list.getByTestId('first-run-agents-empty')).toHaveCount(0)
    await expect(list.getByText('More agents')).toBeVisible()
  })

  test('a PC with only a local model starts with it: Connect makes it ready, and Start opens Chat', async ({ page }) => {
    const { state, table } = world({ found: [], catalog: NOTHING_CATALOG, statuses: {}, hermes: HERMES_ABSENT })
    const rows = []
    table['GET /api/registry/models'] = () => json(rows)
    table['POST /api/engine/agents'] = (request) => {
      state.made = request.postDataJSON()
      rows.push({ id: 'ollama-qwen3-coder', name: 'Qwen3 Coder', interface: 'api', api: { base_url: 'http://127.0.0.1:11434/v1', model: 'qwen3-coder' } })
      state.roster = [{ ...agent('qwen3_coder', 'Qwen3 Coder'), runtime: 'openai_compat', source: 'user', engine: { model_id: 'ollama-qwen3-coder' } }]
      return json({ agentId: 'qwen3_coder' }, 201)
    }
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    await expect(box.getByTestId('first-run-title')).toHaveText('Welcome to Nabla. Connect an agent to start.')
    await expect(box.getByTestId('first-run-done')).toHaveCount(0)
    await box.getByTestId('local-connect-ollama:qwen3-coder').click()
    await expect(box.getByTestId('local-connected-ollama:qwen3-coder')).toHaveText('Added')
    expect(state.made).toEqual({ localModel: 'ollama:qwen3-coder', permissionCeiling: 'plan' })
    await expect(box.getByTestId('first-run-title')).toHaveText('Welcome to Nabla. 1 agent ready.')
    await box.getByTestId('first-run-done').click()
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    expect(state.writes).toEqual(['completed'])
  })

  test('when the list is taller than the window, the buttons sit on its bottom edge with no list showing below them', async ({ page }) => {
    const { table } = world({ found: [], catalog: NOTHING_CATALOG, statuses: {}, hermes: HERMES_ABSENT, local: [] })
    await stubApi(page, table)
    await page.setViewportSize({ width: 1280, height: 600 })
    await openApp(page)
    const box = firstRun(page)
    await box.getByText('More agents', { exact: true }).click()
    await expect(box.getByTestId('connect-sub-hermes-action')).toBeVisible()
    const edge = await page.evaluate(() => {
      const actions = document.querySelector('[data-testid="first-run-actions"]').getBoundingClientRect()
      const bottom = document.elementFromPoint(actions.left + actions.width / 2, innerHeight - 2)
      return { gap: Math.round(innerHeight - actions.bottom), covered: Boolean(bottom?.closest('[data-testid="first-run-actions"]')) }
    })
    expect(edge).toEqual({ gap: 0, covered: true })
  })

  test('Enter on the opened page changes nothing, and answering keeps the keyboard in the question', async ({ page }) => {
    const { state, table } = world()
    await stubApi(page, table)
    await openApp(page)
    const box = firstRun(page)
    await expect(box.getByTestId('first-run-title')).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(box.getByTestId('first-run-devices-ask')).toBeVisible()
    await box.getByTestId('first-run-devices-no').press('Enter')
    await expect(box.getByTestId('first-run-devices')).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(box).toBeVisible()
    expect(state.writes).toEqual([])
  })

  test('answering the moment the question appears keeps the keyboard in the question too', async ({ page }) => {
    const { table } = world()
    await stubApi(page, table)
    // 물음이 그려진 바로 그 순간에 누른다 - 그 그리기의 뒷일(effect)이 아직 남아 있는 때다
    await page.addInitScript(() => {
      new MutationObserver((_changes, observer) => {
        const no = document.querySelector('[data-testid="first-run-devices-no"]')
        if (!no) return
        observer.disconnect()
        no.focus()
        no.click()
      }).observe(document, { childList: true, subtree: true })
    })
    await openApp(page)
    const box = firstRun(page)
    await expect(box.getByTestId('first-run-devices-none')).toBeVisible()
    await expect(box.getByTestId('first-run-devices')).toBeFocused()
  })

  test('a root that already has agents never opens it on its own, even when the record still asks', async ({ page }) => {
    const { table } = world({ roster: [agent('claude', 'Claude Code')], found: [] })
    const api = await stubApi(page, table)
    await openApp(page)
    await expect.poll(() => api.calls.includes('POST /api/registry/roster/adopt-all')).toBe(true)
    await page.waitForTimeout(800)
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    expect(reads(api)).toBe(0)
  })

  test('Settings › About opens it again, closes the agents-found toast, and Esc records skipped', async ({ page }) => {
    const { state, table } = world({ roster: [agent('claude', 'Claude Code')], found: [agent('codex', 'Codex')], onboarding: DONE })
    const api = await stubApi(page, table)
    await openApp(page)
    await expect(page.getByTestId('toast')).toContainText('Added Codex')
    const pane = await openSettingsSection(page, 'about')
    await pane.getByTestId('settings-first-run-open').click()
    const box = firstRun(page)
    await expect(box.getByTestId('first-run-title')).toBeFocused()
    await expect(page.getByTestId('toast')).toHaveCount(0)
    await expect(box.getByTestId('connect-sub-chatgpt')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    await expect(pane).toBeVisible()
    expect(state.writes).toEqual(['skipped'])
    expect(reads(api)).toBe(0)
  })
})
