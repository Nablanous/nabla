// D862 - Cursor 와 Grok 은 Grok Build 하나다. 옛 CLI 가 있는 PC 의 사람이 어디로 가는지와, 우리가 띄울 수 있는 에이전트가 빠짐없이 보이는지를 잰다.
//   · 옛 Cursor: 줄이 남아 `Cursor is now Grok Build` 라고 말하고, 단추 하나가 공식 명령을 보이고 돌린다. 갈아탄 뒤에도 팀은 사람이 옮길 때까지 Cursor 로 돈다.
//   · 옛 grok 1.x: 그대로 돈다고 말하고 새 판으로 가는 단추를 준다. · Cursor 를 쓴 적 없는 PC: Cursor 라는 말이 없다.
//   · 구독 표에 없는 코딩 에이전트는 작은 타일로 서고, 타일은 어디서 도는지를 말한다. 첫 설정 창도 같다.
// 모든 API 는 스텁이다 - 실제 CLI · 설치 · 계정 · 모델을 건드리지 않는다.
import { test, expect } from './nablaTest.js'
import { pickProvider } from './frame.js'
import { stubLoginTerminal } from './login-terminal.js'
import { json, openApp, stubApi } from './people.js'
import { CATALOG, CURSOR, ROSTER, STATUSES, openSettings, stubConnect } from './settingsConnectFixtures.js'
import { stubSetup } from './setup-terminal.js'

const CURSOR_AGENT = { id: 'cursor', name: 'Cursor', harness_id: 'cursor', runtime: 'cli', enabled: true }
const GROK_ROW = CATALOG.installed.find((row) => row.id === 'grok')
const without = (rows, id) => rows.filter((row) => row.id !== id)
const now = (ready, agentId = null) => ({ cursor: { ...CATALOG.successors.cursor, ready, agent_id: agentId } })
/** 옛 Cursor CLI 가 있는 PC - `grok` 은 없고 Cursor 로 도는 에이전트가 하나 있다 */
const oldCursor = () => ({
  catalog: { ...structuredClone(CATALOG), installed: [...without(CATALOG.installed, 'grok'), CURSOR], successors: now(false) },
  roster: [...without(ROSTER, 'grok'), CURSOR_AGENT],
  statuses: { ...STATUSES, cursor: { id: 'cursor', installed: true, logged_in: true, login_available: true } },
})

test('someone on the old Cursor CLI is told what it became, sees the official command before it runs, and keeps their agent', async ({ page }) => {
  const world = oldCursor()
  await stubConnect(page, world)
  const run = await stubSetup(page, { offers: { cursor: { switch: CURSOR.switch.command } } })
  const setup = await openSettings(page)
  await expect(setup.getByTestId('connect-pick-sub-cursor')).toContainText('Now Grok Build')
  await pickProvider(setup, 'sub-cursor')
  const cursor = setup.getByTestId('connect-sub-cursor')
  await expect(cursor.getByTestId('connect-sub-cursor-now')).toContainText('Cursor is now Grok Build')
  await expect(cursor.getByTestId('connect-sub-cursor-now')).toContainText('Teams on Cursor keep running until you move them.')
  await expect(cursor.getByTestId('connect-account-cursor-switch')).toHaveAttribute('aria-checked', 'true')      // 쓰던 에이전트는 그대로다

  await cursor.getByTestId('connect-sub-cursor-switch-to').click()
  const card = cursor.getByTestId('install-card')
  await expect(card.getByTestId('install-title')).toHaveText('Switch to Grok Build')
  await expect(card.getByTestId('install-note')).toContainText('You can go back later')
  await expect(card.getByTestId('install-guide')).toHaveAttribute('href', CURSOR.switch.docs)
  await expect(card.getByTestId('install-command')).toBeVisible()
  await expect(card.getByTestId('install-command')).toContainText('cursor-agent update --channel grok')
  expect(run.opened).toEqual([])                                                   // 누르기 전에는 아무것도 돌리지 않는다

  // 로그인하지 않아 거절된 갈아타기 - 무엇을 먼저 할지가 카드에 남는다
  await card.getByTestId('install-run').click()
  await expect.poll(() => run.opened.map(({ id, body }) => [id, body.action])).toEqual([['cursor', 'switch']])
  expect(Object.keys(run.opened[0].body).sort()).toEqual(['action', 'cols', 'rows'])                         // 명령은 서버의 표가 정한다
  await expect(card.getByTestId('install-title')).toHaveText('Switching to Grok Build…')
  await expect.poll(() => run.ws !== null).toBe(true)
  run.exit(1)
  await expect(card.getByTestId('install-error')).toContainText("Couldn't switch to Grok Build")
  await expect(card.getByTestId('install-note')).toContainText("Sign in first if you haven't.")

  // 다시 - 이번에는 됐다. 카드는 옮겨 간 CLI 의 판을 읽는다
  await card.getByRole('button', { name: 'Retry' }).click()
  await expect.poll(() => run.streams).toBe(2)
  run.versions.grok = '2.0.25'
  world.catalog.installed = [...without(CATALOG.installed, 'grok'), { ...GROK_ROW, agent_id: null, enabled: false }, { ...CURSOR, switch: undefined }]
  world.catalog.successors = now(true)
  run.exit(0)
  await expect(card.getByTestId('install-title')).toHaveText('Grok Build 2.0.25 is ready')
  expect(run.versionCalls).toEqual(['grok'])
  await card.getByTestId('install-done').click()
  await expect(cursor.getByTestId('connect-sub-cursor-now')).toContainText('Grok Build is on this computer. Sign in to use it.')
  await expect(cursor.getByTestId('connect-account-cursor-switch')).toHaveAttribute('aria-checked', 'true')
  await cursor.getByTestId('connect-sub-cursor-switch-to').click()
  await expect(setup.getByTestId('connect-sub-grok-add-account')).toHaveText('Add account')
})

test('someone signed out of Cursor can sign in from the switch card, except while the command runs', async ({ page }) => {
  const world = oldCursor()
  world.statuses.cursor = { id: 'cursor', installed: true, logged_in: false, login_available: true }
  await stubConnect(page, world)
  await stubLoginTerminal(page, { signIn: { kind: 'page', pages: [['cursor.com', '/loginDeepControl']], code: false, paste: false } })
  const run = await stubSetup(page, { offers: { cursor: { switch: CURSOR.switch.command } } })
  const setup = await openSettings(page)
  await pickProvider(setup, 'sub-cursor')
  const cursor = setup.getByTestId('connect-sub-cursor')
  const signIn = cursor.getByTestId('connect-account-cursor-action')
  await cursor.getByTestId('connect-sub-cursor-switch-to').click()
  await expect(signIn).toHaveText('Sign in')                                       // 카드가 로그인이 먼저라고 말한다 - 그 단추가 곁에 있다
  await cursor.getByTestId('install-run').click()
  await expect.poll(() => run.ws !== null).toBe(true)
  await expect(signIn).toHaveCount(0)                                              // 카드를 바꾸면 도는 명령이 끊긴다
  run.exit(1)
  await expect(cursor.getByTestId('install-error')).toContainText("Couldn't switch to Grok Build")
  await signIn.click()
  await expect(cursor.getByTestId('sign-in-card')).toBeVisible()
  await expect(cursor.getByTestId('install-card')).toHaveCount(0)
  await expect(cursor.getByTestId('connect-sub-cursor-now')).toContainText('Cursor is now Grok Build')
})

test('moving from Cursor starts on Grok Build, leaves out what the person keeps, and moves nothing before Move', async ({ page }) => {
  const catalog = { ...structuredClone(CATALOG), installed: [...CATALOG.installed, { ...CURSOR, switch: undefined }] }
  const { writes } = await stubConnect(page, { catalog, roster: [...ROSTER, CURSOR_AGENT],
    statuses: { ...STATUSES, cursor: { id: 'cursor', installed: true, logged_in: true, login_available: true } },
    onWrite: ({ path, body }) => (path === '/api/account-dependencies/rebind' ? { json: { rebound_count: body.decisions.length, left_unbound_count: 0 } } : null) })
  const item = (id, name, context, compatible) => ({ ref_id: `team_node:${id}:lead`, kind: 'team_node', group: 'teams', name, context, status: 'bound', current_account_id: 'cursor',
    can_unbind: false, compatible_account_ids: compatible })
  await page.route('**/api/account-dependencies/cursor', (route) => route.fulfill({ json: {
    account: { id: 'cursor', name: 'Cursor', provider: 'Cursor', exists: true, enabled: true },
    dependencies: [item('release', 'Release team', 'Lead', ['claude', 'grok']), item('docs', 'Docs team', 'Writer', ['grok']), item('old', 'Old team', 'Reviewer', [])],
    indirect_dependencies: [], replacement_accounts: [{ id: 'claude', name: 'Claude Code', enabled: true }, { id: 'grok', name: 'Grok Build', enabled: true }], total: 3, indirect_total: 0,
    counts: { studio_agents: 0, teams: 3, routines: 0, chat_defaults: 0 } } }))
  const setup = await openSettings(page)
  await pickProvider(setup, 'sub-cursor')
  await expect(setup.getByTestId('connect-sub-cursor-switch-to')).toHaveText('Move to Grok Build')
  await setup.getByTestId('connect-sub-cursor-switch-to').click()
  const dialog = page.getByTestId('account-dependency-dialog')
  await expect(dialog.getByRole('heading', { name: 'Move to Grok Build' })).toBeVisible()
  await expect(dialog.getByTestId('account-dependency-summary')).toHaveText('3 items use Cursor. Pick what moves.')
  await expect(dialog.getByTestId('dependency-select-team_node:release:lead')).toHaveValue('grok')
  await expect(dialog.getByTestId('dependency-select-team_node:docs:lead')).toHaveValue('grok')
  await expect(dialog.getByTestId('dependency-select-team_node:old:lead')).toHaveValue('')                    // 옮길 수 없는 것은 그대로다
  await expect(dialog.getByTestId('dependency-row-team_node:old:lead')).toContainText('No compatible account')
  expect(writes.filter((write) => write.path.startsWith('/api/account-dependencies'))).toEqual([])
  await dialog.getByTestId('dependency-select-team_node:docs:lead').selectOption({ label: 'Keep on Cursor' })
  await dialog.getByTestId('dependency-apply-button').click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByTestId('toast')).toHaveText(/Moved 1 item to Grok Build/)
  expect(writes.find((write) => write.path === '/api/account-dependencies/rebind').body).toEqual({ source_account_id: 'cursor', decisions: [
    { ref_id: 'team_node:release:lead', action: 'rebind', target_account_id: 'grok', expected_account_id: 'cursor', expected_status: 'bound' }] })
})

test('someone on grok 1.x hears that it keeps working and can switch to the new one', async ({ page }) => {
  const old = { ...GROK_ROW, version: '1.0.116', switch: { ...CURSOR.switch, command: 'grok update --channel unified' } }
  await stubConnect(page, { catalog: { ...structuredClone(CATALOG), installed: [...without(CATALOG.installed, 'grok'), old], successors: now(false) } })
  const run = await stubSetup(page, { offers: { grok: { switch: old.switch.command } }, versions: { grok: '1.0.116' } })
  const setup = await openSettings(page)
  await expect(setup.getByTestId('connect-pick-sub-cursor')).toHaveCount(0)
  await pickProvider(setup, 'sub-grok')
  const grok = setup.getByTestId('connect-sub-grok')
  await expect(grok.getByTestId('connect-sub-grok-now')).toContainText('A new Grok Build is out')
  await expect(grok.getByTestId('connect-sub-grok-now')).toContainText('You have 1.0.116, which keeps working.')
  await grok.getByTestId('connect-sub-grok-switch-to').click()
  const card = grok.getByTestId('install-card')
  await expect(card.getByTestId('install-title')).toHaveText('Switch to the new Grok Build')
  await card.getByTestId('install-run').click()
  await expect.poll(() => run.ws !== null).toBe(true)
  run.exit(0)                                                                      // 0 으로 끝났지만 판은 그대로다
  await expect(card.getByTestId('install-title')).toHaveText('Grok Build is still 1.0.116')
  run.versions.grok = '2.0.25'
  await card.getByTestId('install-check').click()
  await expect(card.getByTestId('install-title')).toHaveText('Grok Build 2.0.25 is ready')
})

test('without Cursor on this computer nothing offers it, and every other agent Nabla can run is a tile that says where it works', async ({ page }) => {
  const catalog = structuredClone(CATALOG)
  catalog.distros = ['Ubuntu']
  const roster = [...ROSTER]
  const { writes } = await stubConnect(page, { catalog, roster, onWrite: ({ method, path }) => {
    if (method !== 'PUT' || path !== '/api/agent-catalog/aider/enabled') return null
    catalog.installed = catalog.installed.map((row) => (row.id === 'aider' ? { ...row, agent_id: 'aider', enabled: true } : row))
    roster.push({ id: 'aider', name: 'Aider', harness_id: 'aider', runtime: 'cli', enabled: true, agent_class: 'base', surface: 'pty', engine: { command: 'aider' } })
    return { json: catalog }
  } })
  const run = await stubSetup(page, { offers: { aider: { install: 'python -m pip install aider-install', guide: 'https://aider.chat/docs/install.html' } } })
  const setup = await openSettings(page)
  await setup.getByTestId('connect-add').click()
  const add = setup.getByTestId('connect-add-pane')
  await expect(add.getByTestId('connect-tile-sub-antigravity')).toContainText('Chat and teams')
  await expect(add.getByTestId('connect-tile-sub-copilot')).toContainText('Teams, in a terminal')
  await expect(add).not.toContainText('Cursor')
  await expect(add).not.toContainText('Claude Agent Teams')                        // 띄울 길이 없는 행은 권하지 않는다

  // 타일 한 번이 곧 설치 단계이고, 깐 뒤에는 Add 한 번이 들이기다
  await add.getByTestId('connect-tile-more-aider').click()
  const aider = setup.getByTestId('connect-more-aider')
  await expect(aider.getByTestId('connect-more-aider-meta')).toHaveText('Not installedTeams, in a terminal')
  const card = aider.getByTestId('install-card')
  await expect(card.getByTestId('install-title')).toHaveText('Install Aider')
  await card.getByTestId('install-run').click()
  await expect.poll(() => run.ws !== null).toBe(true)
  run.versions.aider = '0.86.1'
  catalog.available = without(catalog.available, 'aider')
  catalog.installed.push({ id: 'aider', name: 'Aider', location: 'Windows', distro: null, binary: 'aider', path: 'C:/tools/aider.exe', agent_id: null, website: 'https://aider.chat/',
    enabled: false, default: false, works_in: 'terminal', agents: [] })
  run.exit(0)
  await expect(card.getByTestId('install-title')).toHaveText('Aider 0.86.1 is installed')
  await aider.getByTestId('connect-more-aider-action').click()
  await expect.poll(() => writes.find((write) => write.path === '/api/agent-catalog/aider/enabled')?.body).toEqual({ distro: null, enabled: true })
  await expect(setup.getByTestId('connect-other-agent-aider')).toBeVisible()       // 들인 뒤에는 Other providers 의 그 줄이다
  await expect(setup.getByTestId('connect-pick-more-aider')).toHaveCount(0)

  // 이 PC 의 명령이 없는 것 - WSL 의 명령이 있으면 그 셸에 쳐 두고, 없으면 공식 안내로 보낸다
  await pickProvider(setup, 'more-goose')
  await expect(setup.getByTestId('connect-more-goose').getByTestId('install-run')).toHaveText('Install in WSL Ubuntu')
  await pickProvider(setup, 'more-rovo')
  await expect(setup.getByTestId('connect-more-rovo').getByTestId('install-title')).toHaveText('No install command for this computer')
})

test.describe('first setup', () => {
  test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {} })

  test('an old Cursor row says what it became, and More agents lists the rest with where they work', async ({ page }) => {
    const { catalog, statuses } = oldCursor()
    const found = [{ ...CURSOR_AGENT }]
    catalog.installed = [CURSOR]
    const roster = []
    await stubApi(page, {
      'GET /api/auth/status': json({ authenticated: true, via: 'session' }), 'POST /api/auth/bootstrap': json({ detail: 'Not from this browser' }, 403),
      'GET /api/registry/roster': () => json(roster), 'GET /api/registry/models': json([]),
      'POST /api/registry/roster/adopt-all': () => { roster.push(...found); return json({ added: found, skipped: [], errors: [], disabled_models: [] }) },
      'GET /api/registry/roster/:id/status': (_request, { id }) => json(statuses[id] || { installed: false, logged_in: null }),
      'GET /api/agent-catalog': () => json(catalog), 'GET /api/hermes/connect/status': json({ installed: false, state: 'not_installed', connected: false, profiles: [], allowed_agents: [] }),
      'GET /api/registry/local-models/discover': json({ servers: [], agent_models: [], non_agent_models: [], labs_endpoints: [], labs_error: null, policy_note: '' }),
      'GET /api/settings/memory-embeddings': json({}), 'GET /api/platform-agents': json({ agents: [] }), 'GET /api/engine/status': json({ configured: false }),
      'GET /api/onboarding': json({ state: 'new', at: null, auto_open: true }), 'GET /api/projects': json({ projects: [] }),
    })
    await openApp(page)
    const list = page.getByTestId('first-run-agents')
    await expect(list.getByTestId('connect-sub-cursor-meta')).toHaveText('Cursor is now Grok Build')
    await list.getByTestId('connect-sub-cursor-switch-to-action').click()
    await expect(list.getByTestId('connect-sub-cursor').getByTestId('install-title')).toHaveText('Switch to Grok Build')
    await list.getByTestId('install-cancel').click()

    await list.getByText('More agents').click()
    const more = list.getByTestId('connect-install')
    await expect(more.getByTestId('connect-sub-copilot-meta')).toHaveText('Your Copilot plan through Copilot CLI · Teams, in a terminal')
    await expect(more.getByTestId('connect-sub-cursor')).toHaveCount(0)
    await expect(more.getByRole('region', { name: 'More coding agents' }).getByRole('button')).toHaveText(['Aider', 'Goose', 'Rovo Dev'])
    await more.getByTestId('connect-tile-more-aider').click()
    await expect(more.getByTestId('connect-more-aider').getByTestId('install-card')).toBeVisible()
    await expect(more.getByTestId('connect-tile-more-aider')).toHaveCount(0)
  })
})
