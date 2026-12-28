// 문서 · PR 의 그림 - Agent Hub › Providers(D760)와 개인 에이전트의 연결 창. 지어낸 표본(settingsConnectFixtures.js)의 실제 제품 화면이고 격리 mock 인스턴스에서만 켠다:
// NABLA_CONNECT_SCREENSHOTS=<출력 폴더> NABLA_MOCK_E2E=1. 판(밝은 · 어두운)은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다). 키 값은 어디에도 없고,
// 원격 주소는 게이트웨이의 공개 이름(`mcp.nablanous.com`)이라 이 PC 를 드러내지 않는다.
import { test, expect } from './nablaTest.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { openAccountForm, pickProvider } from './frame.js'
import { engineStatus, stubEngineChat } from './engineFixture.js'
import { stubLoginTerminal } from './login-terminal.js'
import { drawn } from './pictures.js'
import { CATALOG, KEYS, REMOTE_UNSET, ROSTER, STATUSES, openSettings, stubConnect } from './settingsConnectFixtures.js'

test.use({ reducedMotion: 'reduce' })

const output = process.env.NABLA_CONNECT_SCREENSHOTS
const enabled = Boolean(output) && process.env.NABLA_MOCK_E2E === '1'
const pc = (over = {}) => ({ signed_in: true, account: null, this_device: { device_id: 'dev_sample', host_enabled: true, allow_remote_mcp: true,
  pc_home: { paired: false }, tunnel_connected: true, relay_online: true, ...over } })

// 더 있는 코딩 에이전트는 이 인스턴스의 서버가 내는 표 그대로다 - 표본에는 몇 줄뿐이라 그림이 제품보다 비어 보인다
async function everyAgent(page) {
  const real = await (await page.request.get('/api/agent-catalog')).json()
  const known = new Set([...CATALOG.installed, ...CATALOG.available].map((row) => row.id))
  return { ...CATALOG, available: [...CATALOG.available, ...[...real.installed, ...real.available].filter((row) => row.works_in === 'terminal' && !known.has(row.id))
    .map(({ id, name, works_in }) => ({ id, name, works_in, install: null, wsl_install: null }))] }
}

async function open(page, { theme, width = 1280, height = 860, reach = pc(), ...stub }) {
  mkdirSync(output, { recursive: true })
  await page.setViewportSize({ width, height })
  await stubConnect(page, { theme, remote: REMOTE_UNSET, ...stub })
  await page.route((url) => url.pathname === '/api/connect/status', (route) => route.fulfill({ json: reach }))
  const setup = await openSettings(page)
  await expect(setup.getByTestId('connect-add')).toBeVisible()
  return { setup, shot: async (name) => {
    await drawn(page)
    await page.screenshot({ path: join(output, `${name}-${theme}.png`), animations: 'disabled' })
  } }
}

// 쓰던 PC - 계정 셋 · 한도 · 그 공급자로 도는 특화 에이전트 · Chat 만 아는 엔진 · 손으로 등록한 CLI · 로컬 모델
const hour = (n) => new Date(Date.now() + n * 3_600_000).toISOString()
const windows = (list) => list.map(([label, percent, hours]) => ({ id: label, label, percent, resets_at: hour(hours) }))
const quota = (list) => ({ known: true, fresh: true, windows: windows(list), all_windows: windows(list) })
const account = (id, label) => ({ id, name: `Claude Code · ${label}`, enabled: true, default: false, account_explicit: true, relinkable: true, removable: true,
  account: { vendor: 'claude', label, config_dir: `C:\\Users\\you\\.claude-${label.toLowerCase()}` } })
const custom = (id, name, harness, submodel) => ({ id, name, harness_id: harness, runtime: 'cli', enabled: true, specialized: true, agent_class: 'custom', engine: { command: harness, model_id: id, submodel } })
const engineOnly = (instanceId, driver, name) => ({ instanceId, driver, account: 'default', name, useInChat: instanceId === 'muse', enabled: instanceId === 'muse', agents: [], engineOnly: true,
  instance: { installed: true, version: '1.0.0', status: 'ready', message: null, auth: 'authenticated', authLabel: null, signInInChat: false, running: false, listed: true, pendingEnabled: null } })
const localModel = (id, size, over = {}) => ({ ref: `ollama:${id}`, id, display_name: id, server_kind: 'ollama', base_url: 'http://127.0.0.1:11434/v1', serve_base_url: 'http://127.0.0.1:11434/v1', role: 'agent',
  parameter_size: size, quantization: 'Q4_K_M', context_length: 131072, supports_tools: true, capabilities: [], ...over })
async function used(page, theme, size = {}) {
  const roster = [
    ...ROSTER,
    ...[['claude-work', 'Work'], ['claude-research', 'Research']].map(([id, label]) => ({ id, name: `Claude Code · ${label}`, harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base',
      engine: { command: 'claude', model_id: 'claude-code' }, account: { vendor: 'claude', label } })),
    { id: 'claude-api', name: 'Claude API', runtime: 'api', enabled: true, agent_class: 'base', engine: { model_id: 'claude-api' } },
    { id: 'aider', name: 'Aider', runtime: 'cli', enabled: true, agent_class: 'base', source: 'user', engine: { command: 'aider', model_id: 'aider' } },
    custom('code-reviewer', 'Code reviewer', 'claude', 'claude-opus-5-6'), custom('security-auditor', 'Security auditor', 'claude', 'claude-opus-5-6'),
    custom('release-writer', 'Release notes writer', 'claude', 'claude-sonnet-5-6'), custom('test-fixer', 'Test fixer', 'codex', 'gpt-5.6-codex'),
  ]
  const signedIn = { installed: true, logged_in: true, login_available: true, logout_available: true }
  const catalog = structuredClone(CATALOG)
  Object.assign(catalog.installed[0], { accounts_supported: true, account_setup: { env: 'CLAUDE_CONFIG_DIR', dir_prefix: 'C:\\Users\\you\\.claude-', login: true },
    agents: [{ id: 'claude', name: 'Claude Code', enabled: true, default: true, account_explicit: false, account: { vendor: 'claude', label: 'Claude Code' } }, account('claude-work', 'Work'), account('claude-research', 'Research')] })
  const view = await open(page, { theme, roster, catalog, keys: KEYS, ...size,
    statuses: { ...STATUSES, claude: { ...signedIn, email: 'demo@example.com' }, codex: signedIn, grok: signedIn, 'claude-work': { ...signedIn, email: 'work@example.com' }, 'claude-research': { ...signedIn, logged_in: false }, aider: signedIn,
      'claude-api': { installed: true, logged_in: null, login_available: false, readiness: { state: 'ready', reason: 'Key found' } } } })
  await stubEngineChat(page, { statuses: [engineStatus()] })
  await page.route((url) => url.pathname === '/api/registry/agent-pictures', (route) => route.fulfill({ json: Object.fromEntries(
    [['code-reviewer', 'review', 'blue'], ['security-auditor', 'shield', 'violet'], ['release-writer', 'pen', 'amber'], ['test-fixer', 'code', 'gray']].map(([id, icon, color]) => [id, { icon, color }])) }))
  await page.route((url) => url.pathname === '/api/usage', (route) => route.fulfill({ json: { as_of: new Date().toISOString(), providers: {}, accounts: [], local: { days: [], by_model: {} }, agents: [
    { id: 'claude', name: 'Claude Code', quota: quota([['Session', 34, 2], ['Week', 61, 74], ['Week (Opus)', 88, 74]]) }, { id: 'claude-work', name: 'Claude Code · Work', quota: quota([['Session', 12, 4], ['Week', 20, 90]]) },
  ] } }))
  await page.route((url) => url.pathname === '/api/engine/engines', (route) => route.fulfill({ json: { engine: { state: 'ready', code: null, message: null }, runningKnown: true, keepAwake: null, appliedRevision: 'r1',
    engines: [engineOnly('muse', 'muse', 'Muse Code'), engineOnly('gemini_cli', 'acpRegistry', 'Gemini CLI')], agents: {} } }))
  await page.route((url) => url.pathname === '/api/registry/local-models/discover', (route) => route.fulfill({ json: {
    servers: [{ kind: 'ollama', label: 'Ollama', base_url: 'http://127.0.0.1:11434/v1', reachable: true, model_count: 4 }], labs_endpoints: [], labs_error: null,
    agent_models: [localModel('qwen3-coder:30b', '30B'), localModel('gpt-oss:20b', '20B'), localModel('gemma3:12b', '12B', { supports_tools: false })],
    non_agent_models: [localModel('nomic-embed-text', '137M', { role: 'embedding', slot_hint: 'memory_embeddings' })] } }))
  await page.route((url) => url.pathname === '/api/settings/memory-embeddings', (route) => route.fulfill({ json: { provider: 'none', model: null } }))
  await page.route((url) => url.pathname === '/api/usage/accounts' || url.pathname === '/api/settings/usage-accounts', (route) => route.fulfill({ json: { vendors: [{ id: 'claude', name: 'Claude' }, { id: 'codex', name: 'Codex' }],
    accounts: [{ id: 'claude:shared', vendor: 'claude', label: 'Shared', email: null, configured: true }] } }))
  await page.reload()
  const setup = await openSettings(page)
  await expect(setup.getByTestId('connect-pick-local')).toBeVisible({ timeout: 15_000 })
  return { ...view, setup }
}

for (const theme of ['light', 'dark']) {
  test(`capture a computer in use (${theme})`, async ({ page }) => {
    test.skip(!enabled, 'Opt-in screenshots on an isolated mock instance')
    const { setup, shot } = await used(page, theme)
    await pickProvider(setup, 'sub-claude')
    await expect(setup.getByTestId('connect-account-claude-work')).toBeVisible()
    await shot('used')
    await openAccountForm(setup, 'claude')
    await shot('used-account-form')
    await pickProvider(setup, 'key-ANTHROPIC_API_KEY')
    await shot('used-key')
    await pickProvider(setup, 'other-engine-muse')
    await shot('used-engine')
    await pickProvider(setup, 'local')
    await expect(setup.getByTestId('local-model-ollama:gemma3:12b')).toBeVisible()
    await shot('used-local')
    await setup.getByTestId('agent-hub-advanced').click()
    await expect(setup.getByTestId('account-claude-work')).toBeVisible()
    await shot('used-advanced')
    await setup.getByTestId('connect-advanced').evaluate((el) => el.scrollTo(0, el.scrollHeight))
    await shot('used-advanced-end')
  })

  test(`capture a narrow window in use (${theme})`, async ({ page }) => {
    test.skip(!enabled, 'Opt-in screenshots on an isolated mock instance')
    const { setup, shot } = await used(page, theme, { width: 480 })
    await pickProvider(setup, 'sub-claude')
    await shot('used-narrow')
  })

  test(`capture Providers (${theme})`, async ({ page }) => {
    test.skip(!enabled, 'Opt-in screenshots on an isolated mock instance')
    await stubLoginTerminal(page)
    const { setup, shot } = await open(page, { theme, catalog: await everyAgent(page) })
    await shot('providers')
    await setup.getByTestId('connect-add').click()
    await expect(setup.getByTestId('connect-add-pane')).toBeVisible()
    await shot('providers-add')
    await setup.getByTestId('connect-tile-bot-muse').click()
    await expect(setup.getByTestId('connect-this-computer')).toHaveAttribute('data-reach', 'ready')
    await shot('providers-bot')
    await pickProvider(setup, 'sub-chatgpt')
    await setup.getByTestId('connect-account-codex-action').click()
    await expect(setup.getByTestId('sign-in-card')).toBeVisible()
    await shot('providers-sign-in')
  })

  test(`capture a computer that is not open to bots yet, and reads that failed (${theme})`, async ({ page }) => {
    test.skip(!enabled, 'Opt-in screenshots on an isolated mock instance')
    const { setup, shot } = await open(page, { theme, reach: pc({ host_enabled: false, tunnel_connected: false }) })
    await pickProvider(setup, 'bot-dot')
    await expect(setup.getByTestId('connect-this-computer')).toHaveAttribute('data-reach', 'off')
    await shot('providers-bot-off')
    await page.route((url) => ['/api/agent-catalog', '/api/settings/api-keys', '/api/connections'].includes(url.pathname),
      (route) => route.fulfill({ status: 503, json: { detail: 'Synthetic outage' } }))
    await page.reload()
    const again = await openSettings(page)
    await expect(again.getByTestId('connect-load-error')).toBeVisible()
    await shot('providers-error')
  })

  test(`capture a narrow window (${theme})`, async ({ page }) => {
    test.skip(!enabled, 'Opt-in screenshots on an isolated mock instance')
    const { setup, shot } = await open(page, { theme, width: 760 })
    await shot('providers-narrow-list')
    await pickProvider(setup, 'sub-claude')
    await shot('providers-narrow-detail')
  })
}
