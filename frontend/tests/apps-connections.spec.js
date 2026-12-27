import { test, expect } from './nablaTest.js'
import { appsView, signInResult, storedMark, storedStatus } from '../src/features/connect-apps/connectionsModel.js'
import { agentRow, appRow } from '../src/features/marketplace/catalogView.js'
import { nativeView } from '../src/features/marketplace/nativeView.js'
import { conn, openAgentApps, pick, ROSTER, stubApps } from './apps-fixtures.js'
import { stubConnect } from './apps-connect-fixtures.js'
import { stubNative, stubTerminal } from './apps-native-fixtures.js'

const NOTION = appRow({ id: 'notion', name: 'Notion', available: true })
const CLAUDE = agentRow({ agent_id: 'claude', name: 'Claude Code', agent_class: 'base' })
const writer = (o = {}) => agentRow({ agent_id: 'writer', name: 'Writer', agent_class: 'custom', ...o })
const ownSettings = (apps, o = {}) => ({ supported: true, live: { available: true, checked_at: null }, apps, ...o })
const unsupported = (reason) => ({ state: 'failed', code: 'agent_unsupported', reason })

for (const [row, status] of [
  [{ state: 'available' }, null],
  [{ state: 'added', status: 'connected' }, { state: 'connected' }],
  [{ state: 'added', status: null }, { state: 'connected' }],
  [{ state: 'added', status: 'needs_auth' }, { state: 'needs_sign_in' }],
  [{ state: 'added', status: 'configured', detail: 'Not signed in' }, { state: 'needs_sign_in' }],
  [{ state: 'added', status: 'failed', detail: 'Connection refused' }, { state: 'failed', code: 'error', reason: "Couldn't connect Notion" }],
  [{ state: 'added', status: 'disabled' }, unsupported('Turned off in Claude Code')],
  [{ state: 'plugin', name: 'plugin:notion:notion' }, { state: 'connected' }],
  [{ state: 'elsewhere', name: 'my-notion' }, { state: 'connected' }],
  [{ state: 'conflict', name: 'notion' }, unsupported('Claude Code has another server named notion')],
  [{ state: 'unavailable', reason: 'Needs a key in plain text' }, unsupported('Needs a key in plain text')],
]) {
  test(`an installed agent's own settings: ${row.state} ${row.status || ''}`, () => {
    expect(storedStatus(NOTION, CLAUDE, nativeView(ownSettings([{ app: 'notion', ...row }])))).toEqual(status)
  })
}

test('an installed agent with no way to add apps says so for every app', () => {
  expect(storedStatus(NOTION, CLAUDE, nativeView(ownSettings([], { supported: false, reason: 'Runs in WSL' })))).toEqual(unsupported('Runs in WSL'))
})

test("a specialized agent's status comes from its connection, unless it cannot use the app", () => {
  expect(storedStatus(NOTION, writer())).toBeNull()
  expect(storedStatus(NOTION, writer({ connections: [conn('notion')] }))).toEqual({ state: 'connected' })
  expect(storedStatus(NOTION, writer({ connections: [conn('notion', { state: 'sign_in_needed' })] }))).toEqual({ state: 'needs_sign_in' })
  expect(storedStatus(NOTION, writer({ connections: [conn('notion', { enabled: false })] }))).toBeNull()
  expect(storedStatus(NOTION, writer({ connections: [conn('notion', { enabled: false, credential: 'oauth_dcr', state: 'sign_in_needed' })] }))).toEqual({ state: 'needs_sign_in' })
  expect(storedStatus(NOTION, writer({ connections: [conn('notion')], unusable: { notion: 'Read-only' } }))).toEqual(unsupported('Read-only'))
})

test('a past connected attempt never overrides a signed-out native or registered app', () => {
  const codex = agentRow({ agent_id: 'codex', name: 'Codex', agent_class: 'base' })
  const signedOutView = nativeView(ownSettings([{ app: 'notion', state: 'added', status: 'configured', detail: 'Not signed in' }], { live: { available: false, checked_at: null } }))
  const nativeAttempt = { appId: 'notion', agentId: 'codex', status: { state: 'connected' }, mark: storedMark(NOTION, codex, signedOutView) }
  expect(appsView([NOTION], [codex], new Map([['codex', signedOutView]]), [nativeAttempt])[0].agents.codex).toEqual({ state: 'needs_sign_in' })

  const disconnected = writer({ revision: 1, connections: [conn('notion', { enabled: false, credential: 'oauth_dcr', state: 'sign_in_needed' })] })
  const customAttempt = { appId: 'notion', agentId: 'writer', status: { state: 'connected' }, mark: storedMark(NOTION, disconnected) }
  expect(appsView([NOTION], [disconnected], new Map(), [customAttempt])[0].agents.writer).toEqual({ state: 'needs_sign_in' })
})

test('an app says whether the person has to sign in before an agent can use it', () => {
  const needsSignIn = (credential) => appsView([appRow({ id: 'notion', credential })], [], new Map(), [])[0].needsSignIn
  expect([needsSignIn('oauth_dcr'), needsSignIn('none')]).toEqual([true, false])
})

test('a finished attempt is shown until the stored status changes', () => {
  const waiting = writer({ connections: [conn('notion', { state: 'sign_in_needed' })] })
  const attempt = { appId: 'notion', agentId: 'writer', status: { state: 'cancelled' }, mark: storedMark(NOTION, waiting) }
  const statusWith = (agent, o = {}) => appsView([NOTION], [agent], new Map(), [{ ...attempt, ...o }])[0].agents.writer
  expect(statusWith(waiting)).toEqual({ state: 'cancelled' })
  expect(statusWith(writer({ connections: [conn('notion')] }))).toEqual({ state: 'connected' })
  expect(statusWith(writer(), { status: { state: 'connecting' }, mark: '' })).toEqual({ state: 'connecting' })
})

test('a sign-in ends when its request does, when it fails to start, or when nobody finishes it', () => {
  const of = (o) => signInResult({ error: null, tired: false, request: null, ...o }, NOTION)
  const failed = (code) => ({ state: 'failed', code, reason: "Couldn't connect Notion" })
  expect(of({})).toBeNull()
  expect(of({ request: { state: 'approved' } })).toBeNull()
  expect(of({ request: { state: 'connected' } })).toEqual({ state: 'connected' })
  expect(of({ request: { state: 'cancelled' } })).toEqual({ state: 'cancelled' })
  const expired = { state: 'failed', code: 'state_expired', reason: 'Sign-in expired' }
  expect(of({ request: { state: 'approved' }, tired: true })).toEqual(expired)
  expect(of({ request: { state: 'expired' } })).toEqual(expired)
  expect(of({ request: { state: 'failed', failure: 'state_expired' } })).toEqual(expired)
  expect(of({ request: { state: 'failed', failure: 'access_denied' } })).toEqual(failed('access_denied'))
  expect(of({ error: { line: 'HTTP 500' } })).toEqual(failed('error'))
})

/** 앱이 쓰는 바로 그 모듈을 불러야 App 이 창을 그린다. `seen` 에는 에이전트와 앱마다 지나온 상태가 쌓인다. */
async function openConnections(page) {
  await page.goto('/')
  return page.evaluateHandle(async () => {
    const { appConnections } = await import('/src/features/connect-apps/appConnections.js')
    const seen = {}
    appConnections.catalog.subscribe(() => {
      for (const app of appConnections.catalog.current() || []) {
        for (const [agent, { state }] of Object.entries(app.agents)) {
          const states = (seen[`${agent} ${app.id}`] ??= [])
          if (states.at(-1) !== state) states.push(state)
        }
      }
    })
    return { ...appConnections, seen }
  })
}
const step = (page, app) => page.getByRole('dialog', { name: app, exact: true })
const targets = (agentId, ...apps) => apps.map((appId) => ({ appId, agentId }))
const connect = (connections, ...args) => connections.evaluate((c, list) => c.connect(list), targets(...args))
const statusOf = (connections, agent, app) =>
  connections.evaluate((c, [g, a]) => c.catalog.current().find((x) => x.id === a).agents[g] ?? null, [agent, app])

test('apps connected in one call each report their own status', async ({ page }) => {
  const apps = await stubApps(page, { agents: [{ id: 'writer', name: 'Writer', reachable: true }] })
  const server = await stubConnect(page, { apps })
  const connections = await openConnections(page)
  const popup = page.waitForEvent('popup')
  const connecting = connect(connections, 'writer', 'notion', 'github', 'filesystem')

  const provider = await popup
  await expect(step(page, 'Notion')).toContainText('Continue in your browser')
  expect(await connections.evaluate((c) => c.seen)).toMatchObject({
    'writer notion': ['connecting', 'needs_sign_in'], 'writer github': ['connecting'], 'writer filesystem': ['connecting'],
  })
  await provider.locator('#allow').click()
  await page.getByLabel('Key for GitHub', { exact: true }).fill('fake-key')
  await page.getByTestId('key-save').click()
  await connecting

  expect(await connections.evaluate((c) => c.seen)).toMatchObject({
    'writer notion': ['connecting', 'needs_sign_in', 'connected'],
    'writer github': ['connecting', 'needs_sign_in', 'connected'],
    'writer filesystem': ['connecting', 'connected'],
  })
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await connections.evaluate((c, list) => c.detach(list), targets('writer', 'notion'))
  expect(await statusOf(connections, 'writer', 'notion')).toEqual({ state: 'needs_sign_in' })
  expect(await statusOf(connections, 'writer', 'github')).toEqual({ state: 'connected' })
  expect(await connections.evaluate((c) => c.catalog.current() === c.catalog.current())).toBe(true)
  await connections.evaluate((c, list) => c.detach(list), targets('writer', 'filesystem'))
  expect(await statusOf(connections, 'writer', 'filesystem')).toBeNull()
  const againPopup = page.waitForEvent('popup')
  const reconnecting = connect(connections, 'writer', 'notion')
  await (await againPopup).locator('#allow').click()
  await reconnecting
  expect(await statusOf(connections, 'writer', 'notion')).toEqual({ state: 'connected' })
  expect(server.keys).toHaveLength(1)
})

test('cancelling one app goes on to the next, and aborting skips the rest', async ({ page }) => {
  const apps = await stubApps(page, { agents: [{ id: 'writer', name: 'Writer', reachable: true }] })
  await stubConnect(page, { apps })
  const connections = await openConnections(page)
  const connecting = connections.evaluate((c, list) => {
    c.skip = new AbortController()
    return c.connect(list, { signal: c.skip.signal })
  }, targets('writer', 'notion', 'github', 'filesystem'))

  await step(page, 'Notion').getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByTestId('key-dialog')).toBeVisible()
  await connections.evaluate((c) => c.skip.abort())
  await connecting

  await expect(page.getByTestId('key-dialog')).toHaveCount(0)
  expect(await statusOf(connections, 'writer', 'notion')).toEqual({ state: 'cancelled' })
  expect(await statusOf(connections, 'writer', 'github')).toEqual({ state: 'cancelled' })
  expect(await statusOf(connections, 'writer', 'filesystem')).toBeNull()
  expect(apps.agents[0].connections.map((c) => c.app)).toEqual(['notion', 'github'])
})

const installed = (id) => ({ id, name: id, reachable: true, agent_class: 'base' })
const mcpApp = (app, o = {}) => ({
  app, name: app, state: 'available', status: null, options: [], sign_in: { kind: 'terminal' }, add: { kind: 'run' }, remove: { kind: 'run' }, ...o,
})

test('an installed agent gets the app in its own settings, and loses it again when the sign-in is cancelled or fails', async ({ page }) => {
  await stubApps(page, { agents: [installed('claude')] })
  const native = await stubNative(page, { claude: ownSettings(['notion', 'linear', 'supabase'].map((app) => mcpApp(app))) })
  const term = await stubTerminal(page)
  const connections = await openConnections(page)

  const connecting = connect(connections, 'claude', 'notion', 'linear', 'supabase')
  await expect.poll(() => term.sid).toBe('native-login-notion')
  await expect(step(page, 'Notion')).toContainText('Continue in your browser')
  term.exit(0)
  await expect.poll(() => term.sid).toBe('native-login-linear')
  await step(page, 'Linear').getByRole('button', { name: 'Cancel' }).click()
  await expect.poll(() => term.sid).toBe('native-login-supabase')
  term.exit(1)
  await connecting

  expect(await statusOf(connections, 'claude', 'notion')).toEqual({ state: 'connected' })
  expect(await statusOf(connections, 'claude', 'linear')).toEqual({ state: 'cancelled' })
  expect(await statusOf(connections, 'claude', 'supabase')).toEqual({ state: 'failed', code: 'error', reason: "Couldn't connect Supabase" })
  expect(native.views.claude.apps.map((a) => a.state)).toEqual(['added', 'available', 'available'])
})

test('a command that adds the app and signs in connects it only when the app ends up in the settings', async ({ page }) => {
  await stubApps(page, { agents: [installed('codex')] })
  const native = await stubNative(page, {
    codex: ownSettings(['notion', 'linear'].map((app) => mcpApp(app, { add: { kind: 'terminal' } }))),
  }, { interactive: ['codex'] })
  const [notion] = native.views.codex.apps
  const term = await stubTerminal(page)
  const connections = await openConnections(page)

  const connecting = connect(connections, 'codex', 'notion', 'linear')
  await expect.poll(() => term.sid).toBe('native-add-notion')
  Object.assign(notion, { state: 'added', status: 'configured' })
  term.exit(0)
  await expect.poll(() => term.sid).toBe('native-add-linear')
  term.exit(0)
  await connecting
  expect(await statusOf(connections, 'codex', 'notion')).toEqual({ state: 'connected' })
  expect(await statusOf(connections, 'codex', 'linear')).toEqual({ state: 'failed', code: 'error', reason: "Couldn't connect Linear" })
})

async function attachConnectionsHandle(page) {
  return page.evaluateHandle(async () => {
    const { appConnections } = await import('/src/features/connect-apps/appConnections.js')
    appConnections.catalog.subscribe(() => {})
    return appConnections
  })
}

test('signing out of a native app updates Connect Apps and the agent Apps row to needs attention right away', async ({ page }) => {
  await stubApps(page, { agents: [installed('codex')] })
  const native = await stubNative(page, {
    codex: ownSettings([mcpApp('notion', { state: 'added', status: 'configured', detail: 'Not signed in' })], { live: { available: false, checked_at: null } }),
  })
  const term = await stubTerminal(page)
  await openAgentApps(page, 'codex', { shown: false })
  const bar = page.getByTestId('agent-apps-bar')
  const connections = await attachConnectionsHandle(page)

  // 처음 상태: 로그아웃된 네이티브 앱은 아이콘에 로그인 필요 배지가 선다
  await expect(bar.locator('[data-app="notion"]')).toHaveAccessibleName('Notion, Sign-in needed')
  await expect.poll(() => statusOf(connections, 'codex', 'notion')).toEqual({ state: 'needs_sign_in' })

  // Connect Apps 로 로그인하면 새로고침 없이 양쪽 모두 연결됨으로 바뀐다
  const connecting = connect(connections, 'codex', 'notion')
  await expect.poll(() => term.sid).toBe('native-login-notion')
  native.views.codex.apps[0].detail = ''
  term.exit(0)
  await connecting
  expect(await statusOf(connections, 'codex', 'notion')).toEqual({ state: 'connected' })
  await expect(bar.locator('[data-app="notion"]')).toHaveAccessibleName('Notion')

  // 다시 로그아웃되고 보기를 읽으면 이전 로그인 성공 결과가 덮지 않고 양쪽이 곧바로 다시 로그인 필요로 바뀐다
  native.views.codex.apps[0].detail = 'Not signed in'
  await page.locator('aside').getByRole('button', { name: 'Workspace', exact: true }).click()
  await page.locator('aside').getByRole('button', { name: 'Agent Hub', exact: true }).click()
  // 다른 탭에서 레일로 돌아온 Agent Hub 는 홈이다(D746) - 그 에이전트의 상세를 다시 열어 Apps 줄을 본다
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(bar).toHaveCount(0)
  await page.locator('.agent-card[data-agent-id="codex"] button').first().click()
  await expect(bar.locator('[data-app="notion"]')).toHaveAccessibleName('Notion, Sign-in needed')
  await expect.poll(() => statusOf(connections, 'codex', 'notion')).toEqual({ state: 'needs_sign_in' })
})

test('disconnecting a registered agent app clears sign-in and shows needs_sign_in and attention right away', async ({ page }) => {
  const writerRoster = [...ROSTER, { id: 'writer', name: 'Writer', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } }]
  const apps = await stubApps(page, { agents: [{ id: 'writer', name: 'Writer', reachable: true }] })
  const server = await stubConnect(page, { apps })
  await openAgentApps(page, 'writer', { roster: writerRoster, shown: false })
  const bar = page.getByTestId('agent-apps-bar')
  const connections = await attachConnectionsHandle(page)

  // Connect Apps 로 로그인 -> 에이전트 페이지 아이콘 줄에 곧바로 뜬다
  const popup = page.waitForEvent('popup')
  const connecting = connect(connections, 'writer', 'notion')
  await (await popup).locator('#allow').click()
  await connecting
  expect(await statusOf(connections, 'writer', 'notion')).toEqual({ state: 'connected' })
  await expect(bar.locator('[data-app="notion"]')).toHaveAccessibleName('Notion')

  // Disconnect(detach) -> 실제 로그아웃 라우트를 부르고 새로고침 없이 양쪽 모두 다시 로그인 필요 + 배지
  await connections.evaluate((c, list) => c.detach(list), targets('writer', 'notion'))
  expect(server.calls.map((c) => `${c.method} ${c.path}`)).toContain('POST /api/apps/agents/writer/connections/notion/disconnect')
  expect(await statusOf(connections, 'writer', 'notion')).toEqual({ state: 'needs_sign_in' })
  await expect(bar.locator('[data-app="notion"]')).toHaveAccessibleName('Notion, Sign-in needed')
})

test('disconnecting a registered agent app from the agent page updates Connect Apps without resurrecting connected', async ({ page }) => {
  const writerRoster = [...ROSTER, { id: 'writer', name: 'Writer', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } }]
  const apps = await stubApps(page, { agents: [{ id: 'writer', name: 'Writer', reachable: true }] })
  await stubConnect(page, { apps })
  await openAgentApps(page, 'writer', { roster: writerRoster, shown: false })
  const bar = page.getByTestId('agent-apps-bar')
  const connections = await attachConnectionsHandle(page)

  const popup = page.waitForEvent('popup')
  const connecting = connect(connections, 'writer', 'notion')
  await (await popup).locator('#allow').click()
  await connecting
  expect(await statusOf(connections, 'writer', 'notion')).toEqual({ state: 'connected' })

  // 에이전트 페이지 목록에서 Disconnect 를 누른다
  await page.getByTestId('agent-apps-toggle').click()
  await pick(page, 'installed-more-writer-notion', 'installed-disconnect-writer-notion')
  await page.getByTestId('ask-box').getByRole('button', { name: 'Disconnect', exact: true }).click()
  await expect.poll(() => statusOf(connections, 'writer', 'notion')).toEqual({ state: 'needs_sign_in' })
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agent-apps-view')).toHaveCount(0)
  await expect(bar.locator('[data-app="notion"]')).toHaveAccessibleName('Notion, Sign-in needed')
})
