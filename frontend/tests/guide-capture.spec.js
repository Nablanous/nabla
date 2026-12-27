// 안내서(docs/guide)의 그림 가운데 다른 *-capture 스펙이 찍지 않는 것 - 지어낸 표본의 실제 제품 화면이고 켤 때만 돈다:
//   python scripts/browser_tests.py guide-capture.spec.js --pictures <출력 폴더>
// 사람 이름 · 메일 · 이 PC 의 경로가 없는 표본만 쓴다. 때는 찍는 지금에서 세므로 `2m ago` 같은 글이 낡지 않는다.
import { test, expect } from './nablaTest.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { routinesTab } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { stubEngineAgents, stubEngineChat } from './engineFixture.js'
import { openSettingsSection, pickTab } from './frame.js'
import { drawn } from './pictures.js'
import { openRoom } from './roomFixture.js'

const output = process.env.NABLA_GUIDE_SCREENSHOTS
test.skip(!output || process.env.NABLA_MOCK_E2E !== '1', 'Opt-in screenshots on an isolated mock instance')
test.use({ reducedMotion: 'reduce', viewport: { width: 1440, height: 900 } })

const MINUTE = 60_000
const ago = (minutes) => new Date(Date.now() - minutes * MINUTE).toISOString()
const answer = (page, path, json) => page.route((url) => url.pathname === path, (route) => (route.request().method() === 'GET' ? route.fulfill({ json }) : route.fallback()))
async function shot(page, name, scope = page) {
  await drawn(page, scope)
  await page.mouse.move(0, 899)
  mkdirSync(output, { recursive: true })
  await page.screenshot({ path: join(output, `${name}.png`), animations: 'disabled' })
}

const ROSTER = [
  { id: 'claude', name: 'Claude Code', harness_id: 'claude', agent_class: 'base', runtime: 'cli', enabled: true, engine: { command: 'claude', model_id: 'claude-sub' } },
  { id: 'codex', name: 'Codex', harness_id: 'codex', agent_class: 'base', runtime: 'cli', enabled: true, engine: { command: 'codex', model_id: 'codex-sub' } },
]
const MODELS = [
  { id: 'claude-sub', name: 'Claude Code', provider: 'anthropic', interface: 'cli', cli_model: 'claude-opus-5-6', submodels: ['claude-opus-5-6'], submodel_labels: { 'claude-opus-5-6': 'Claude Opus 5.6' }, submodel_efforts: { 'claude-opus-5-6': ['low', 'medium', 'high'] } },
  { id: 'codex-sub', name: 'Codex', provider: 'openai', interface: 'cli', cli_model: 'gpt-5.6-codex', submodels: ['gpt-5.6-codex'], submodel_labels: { 'gpt-5.6-codex': 'GPT-5.6 Codex' }, submodel_efforts: { 'gpt-5.6-codex': ['low', 'medium', 'high'] } },
]

// 이 컴퓨터의 이름(`Home PC`)도 표본이다 - 스텁이 없으면 Routines 의 컴퓨터 고르기와 Settings › Computers 에 이 PC 의 진짜 이름이 찍힌다
const HERE = { device_id: 'dev_home', name: 'Home PC', platform: 'windows', host_enabled: true, allow_remote_mcp: true, require_device_approval: true, direct_mode: 'off', prefer_direct: true, tunnel_connected: true,
  relay_online: true, reason_code: null, pc_home: { paired: false }, direct_endpoints: [], lan_endpoints: [] }
async function sample(page, tab = {}) {
  await stubAgentsTab(page, { roster: ROSTER, models: MODELS, ...tab })
  await answer(page, '/api/connect/status', { signed_in: true, account: { email: 'you@example.com' }, relay_url: 'https://connect.nablanous.com', auth_mode: 'supabase', this_device: HERE, pending_approvals_count: 0 })
  await answer(page, '/api/connect/devices', { devices: [
    { ...HERE, this_device: true, online: true, connected: false },
    { device_id: 'dev_laptop', name: 'Travel Laptop', platform: 'darwin', online: true, connected: true, transport: 'relay_e2ee', engine_environment_id: 'env_laptop', last_seen: ago(1) },
    { device_id: 'dev_studio', name: 'Studio PC', platform: 'linux', online: false, connected: false, last_seen: ago(400) },
  ] })
  for (const [path, json] of [['approvals', { approvals: [] }], ['clients', { clients: [] }], ['peer-links', { peer_links: [] }]]) await answer(page, `/api/connect/${path}`, json)
}

test('Routines', async ({ page }) => {
  const routine = (id, name, over) => ({
    id, name, kind: 'routine', runner: 'agent', enabled: true, owner: { agent_id: 'claude' }, description: '', trigger: { kind: 'schedule', cron: '0 9 * * 1-5', timezone: 'UTC' },
    notify: { when: 'changed' }, status: { completion: { result: 'completed', at: ago(95), run_id: 'run_sample' } }, ...over,
  })
  const inChat = (permission, over = {}) => ({ permission, conversation: 'new', worktree: true, model: 'claude-opus-5-6', effort: 'high', ...over })
  await sample(page)
  await answer(page, '/api/projects', { projects: [{ project_id: 'web', project_key: 'web', name: 'web-app' }] })
  await answer(page, '/api/hermes-import/status', { routines: [] })
  await answer(page, '/api/automations/routines', { routines: [
    routine('fix-checks', 'Fix failing checks', { schema: 2, project_id: 'web', chat: inChat('edits'),
      task: { template: 'Look at the checks that failed on the default branch since yesterday.\n\nFind the cause, fix it in this copy and run the checks again. Tell me what you changed and why.' },
      status: { last_thread: 'nabla-sample', completion: { result: 'completed', at: ago(95), thread_id: 'nabla-sample' } } }),
    routine('morning-summary', 'Morning summary', { owner: { agent_id: 'codex' }, trigger: { kind: 'schedule', cron: '30 8 * * 1-5', timezone: 'UTC' }, task: { template: 'List the open pull requests and what each one waits for.' } }),
    routine('new-issues', 'Sort new issues', { trigger: { kind: 'webhook', timezone: 'UTC' }, task: { template: 'Read the issue and suggest a label.' } }),
    routine('dependencies', 'Check dependencies', { enabled: false, trigger: { kind: 'schedule', cron: '0 7 * * 1', timezone: 'UTC' }, task: { template: 'List dependencies with a security update.' }, status: {} }),
  ] })
  await page.goto('/')
  await routinesTab(page).click()
  await page.getByTestId('automation-row').filter({ hasText: 'Fix failing checks' }).getByTestId('routine-open').click()
  await expect(page.getByTestId('routine-facts-project')).toContainText('web-app')
  await shot(page, 'routines')
})

test('Usage', async ({ page }) => {
  const slot = (chat, runs, tokens, over = {}) => ({ turns: chat + runs, chat_turns: chat, run_turns: runs, tokens, chat_tokens: Math.round(tokens * chat / (chat + runs)), run_tokens: Math.round(tokens * runs / (chat + runs)),
    unknown_token_turns: 0, floor_turns: 0, cost_usd: null, cost_reason: 'subscription', priced_turns: 0, unpriced_turns: 0, last_at: ago(12), ...over })
  const day = (n) => new Date(Date.now() - n * 1440 * MINUTE).toISOString().slice(0, 10)
  const amounts = [410_000, 530_000, 180_000, 90_000, 640_000, 720_000, 330_000]
  const windows = (list) => list.map(([label, percent, minutes]) => ({ id: label, label, percent, resets_at: new Date(Date.now() + minutes * MINUTE).toISOString() }))
  const account = (id, vendor, label, list) => ({ id, vendor, label, email: null, status: 'ok', connected: true, configured: false, known: true, fresh: true, quality: 'measured', windows: windows(list), as_of: ago(1), fetched_at: ago(1) })
  await sample(page)
  await answer(page, '/api/usage', { as_of: ago(0), providers: {}, agents: [], local: { days: [], by_model: {} }, accounts: [
    account('claude:default', 'claude', 'Personal', [['Session', 34, 119], ['Week', 61, 4400]]), account('codex:default', 'codex', 'Personal', [['Session', 12, 205], ['Week', 28, 7100]])] })
  await answer(page, '/api/spend/today', { spent_usd: 1.2, cap_usd: 5 })
  await page.route((url) => url.pathname === '/api/usage/summary', (route) => route.fulfill({ json: {
    as_of: ago(0), period: { id: '7d', start: day(6), end: day(0) }, engine: { reporting: true, configured: true },
    totals: slot(214, 61, 2_900_000, { cost_usd: 3.1, cost_reason: 'partial', priced_turns: 14, unpriced_turns: 0 }),
    breakdown: {
      agent: [
        { id: 'claude', name: 'Claude Code', kind: 'chat', ...slot(128, 0, 1_420_000) }, { id: 'codex', name: 'Codex', kind: 'chat', ...slot(86, 0, 870_000) },
        { id: 'reviewer', name: 'Code Reviewer', kind: 'agent', ...slot(0, 47, 540_000) }, { id: 'flash', name: 'DeepSeek Flash', kind: 'agent', ...slot(0, 14, 70_000, { cost_usd: 3.1, cost_reason: null, priced_turns: 14 }) }],
      model: [], team: [], project: [],
    },
    days: amounts.map((tokens, n) => ({ date: day(amounts.length - 1 - n), ...slot(30, 9, tokens) })),
  } }))
  await page.goto('/')
  await pickTab(page, 'Usage', 'stats')
  await expect(page.getByTestId('usage-tile-tokens')).toContainText('2.9M')
  await shot(page, 'usage')
})

test('Labs', async ({ page }) => {
  const GB = 1e9
  const model = (id, title, color, base, over) => ({
    id, endpoint_id: `ep_${id}`, computer_id: 'local', title, color, kind: 'agent', summary: '', instructions: '', state: 'on', problem: null, origin: 'huggingface', origin_label: base, origin_url: null, base_model: base,
    license: {}, quantization: 'Q4_K_M', size_bytes: 18 * GB, context: 32768, context_max: 131072, max_concurrency: 2, memory_bytes: 20 * GB, can_call_tools: true, reads_images: false, thinks: false, tool_check: null, checking: false, ...over,
  })
  const library = { engine: { state: 'ready' }, downloads: [],
    computers: [{ id: 'local', name: 'Home PC', this_pc: true, state: 'reachable', gpu: 'NVIDIA GeForce RTX 5090', gpu_memory_bytes: 32 * 2 ** 30 }],
    models: [
      model('coder', 'Qwen3 Coder 30B', 'violet', 'Qwen/Qwen3-Coder-30B', { summary: 'Writes and changes code' }),
      model('sorter', 'Ticket sorter', 'teal', 'Qwen/Qwen3-4B', { origin: 'trained', size_bytes: 4.3 * GB, memory_bytes: 6 * GB, summary: 'Gives each support ticket its label' }),
      model('gemma', 'Gemma 3 12B', 'blue', 'google/gemma-3-12b-it', { state: 'off', size_bytes: 8.1 * GB, can_call_tools: false, reads_images: true, summary: 'Reads pictures and answers questions' }),
    ] }
  await sample(page)
  await stubEngineChat(page)
  await stubEngineAgents(page)
  await page.route((url) => url.pathname.startsWith('/api/labs/'), (route) => {
    const path = new URL(route.request().url()).pathname
    const json = { '/api/labs/library': library, '/api/labs/library/suggestions': [], '/api/labs/library/found': [] }[path] ?? library.models.find((each) => path === `/api/labs/library/${each.id}`)
    return json ? route.fulfill({ json }) : route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
  await openAgents(page)
  await page.getByTestId('agent-hub-labs').click()
  await expect(page.getByTestId('labs-pane').getByTestId('labs-model-card')).toHaveCount(3)
  await shot(page, 'labs')
  await page.getByTestId('labs-pane').getByRole('button', { name: 'Qwen3 Coder 30B, On' }).click()
  await expect(page.getByTestId('labs-pane').getByTestId('labs-make-agent')).toBeVisible()
  await shot(page, 'labs-model')
})

test('Computers', async ({ page }) => {
  await sample(page)
  await stubEngineChat(page)
  await page.goto('/')
  const settings = await openSettingsSection(page, 'connect')
  await expect(settings.getByText('Travel Laptop').first()).toBeVisible()
  await shot(page, 'computers', settings)
})

test('People', async ({ page }) => {
  // 아직 조직이 없는 주인이 방에서 사람을 부른다 - 링크를 만들기 전의 창이라 사람 이름도 초대 토큰도 찍히지 않는다
  await openRoom(page, 'web-app', {
    access: { authenticated: true, via: 'session', sign_in: ['google'] }, plan: { tier: 'free', state: 'none', expires_at: null, seats: 1, used_seats: 0, license_id: null },
    async more({ key, pathname, reply }) {
      const json = key === 'GET /api/connect/status' ? { signed_in: true, account: { user_id: 'user_1', email: 'you@example.com', name: 'You', tier: 'free' }, relay_url: 'https://connect.nablanous.com', this_device: { ...HERE, engine_environment_id: 'env-here' } }
        : /^\/api\/organizations\/[^/]+\/invite-links$/.test(pathname) ? { reach: 'ready', links: [] } : null
      if (json) await reply(json)
      return Boolean(json)
    },
  })
  await page.getByTestId('room-invite').click()
  const box = page.getByTestId('invite-people')
  await box.getByTestId('invite-team-name').fill('Web team')
  await expect(box.getByTestId('invite-create')).toBeEnabled()
  await shot(page, 'people-invite')
})

test('Memory', async ({ page }) => {
  const memory = (id, body, over = {}) => ({ id, scope: 'personal', task_id: null, kind: 'semantic', status: 'confirmed', version: 1, body, tags: [], provenance: { origin: 'human', agent: null, connection: null },
    created_at: ago(over.minutes || 60), updated_at: ago(over.minutes || 60), ...over })
  const inWeb = { scope: 'task', task_id: 'project:web' }
  const by = (agent) => ({ status: 'inferred', provenance: { origin: 'agent', agent, connection: null } })
  await sample(page)
  await answer(page, '/api/projects', { projects: [{ project_id: 'web', project_key: 'web', name: 'web-app' }] })
  await answer(page, '/api/memory/status', { available: true, semantic: 'semantic search is off', entries: 4, embeddings: { provider: 'none', enabled: false, reason: 'semantic search is off' } })
  await answer(page, '/api/memory/search', { mode: 'recent', results: [
    memory('mem_1', 'Write short pull request titles and explain why, not what.', { tags: ['style'], minutes: 42 }),
    memory('mem_2', 'Releases go out on Tuesday. Nothing is merged on the day before.', { ...inWeb, tags: ['release'], minutes: 300 }),
    memory('mem_3', 'The checkout tests need the payment sandbox to be on.', { ...inWeb, ...by('codex'), tags: ['tests'], minutes: 1500 }),
    memory('mem_4', 'The date picker breaks in months with 31 days. Fixed by counting from the first day.', { ...inWeb, ...by('claude'), tags: ['bug'], minutes: 2900 }),
  ] })
  await answer(page, '/api/settings/memory', { capture: true, curator: false, curator_agent: null, notes_folder: 'Notes', notes: { state: 'ready', name: 'Notes', count: 214 } })
  await stubEngineChat(page)
  await page.setViewportSize({ width: 1440, height: 970 })   // `settings.png` 이 이 장면이다 - 설정의 목록이 끝까지 보이는 높이
  await page.goto('/')
  const settings = await openSettingsSection(page, 'memory')
  await expect(page.getByTestId('settings-nav-about')).toBeInViewport({ ratio: 1 })
  await expect(settings.getByTestId('memory-launcher-summary')).toHaveText('4 memories stored')
  await expect(settings.getByTestId('notes-folder-fact')).toContainText('214 notes')
  await shot(page, 'memory', settings)
  await settings.getByTestId('memory-open-search').click()
  await expect(page.getByTestId('memory-browser-modal').getByTestId('memory-list')).toContainText('payment sandbox')
  await shot(page, 'memory-list', page.getByTestId('memory-browser-modal'))
})

test('Settings', async ({ page }) => {
  await sample(page)
  await stubEngineChat(page)
  await page.goto('/')
  const settings = await openSettingsSection(page, 'appearance')
  await expect(page.getByTestId('settings-nav-about')).toBeVisible()
  await shot(page, 'settings', settings)
})
