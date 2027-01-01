import { test, expect } from './nablaTest.js'
import { stubStatuses } from './agentsTab.js'
import { CATALOG, conn, openAgentApps, stubApps } from './apps-fixtures.js'
import { stubConnect } from './apps-connect-fixtures.js'
import { stubNative, stubTerminal } from './apps-native-fixtures.js'

const writer = (o = {}) => ({ id: 'writer', name: 'Writer', reachable: true, ...o })
const CLAUDE = { id: 'claude', name: 'Claude Code', reachable: true, agent_class: 'base' }
const HIGGSFIELD = { id: 'higgsfield', name: 'Higgsfield', description: 'Make videos and images', category: 'Media', capabilities: ['video'], available: true, credential: 'oauth_dcr',
  scopes: ['openid', 'offline_access'], default_scopes: ['openid', 'offline_access'], safety: { paid: true, notes: ['Every generation spends Higgsfield credits.'] } }
const FIGMA = { id: 'figma', name: 'Figma', description: 'Read designs', category: 'Design', capabilities: ['design'], available: false, unavailable_reason: 'Works with installed agents' }
const TRELLO = { id: 'trello', name: 'Trello', description: 'Boards and cards', category: 'Planning', capabilities: ['issues'], available: true, reads_only: true, reads: 'Look up cards', credential: 'oauth_dcr', scopes: ['read'], default_scopes: ['read'] }

const ownSettings = (app, o = {}) => ({
  supported: true, live: { available: true, checked_at: null },
  apps: [{ app, name: app, state: 'available', status: null, options: [], add: { kind: 'run' }, remove: { kind: 'run' }, ...o }],
})

const settings = (page) => page.getByTestId('settings')
const connectApps = (page) => page.getByRole('dialog', { name: 'Connect Apps' })
const button = (at, name) => at.getByRole('button', { name, exact: true })
const choice = (page, name) => page.getByRole('menuitem', { name, exact: true })
const agentRow = (page, name) => settings(page).getByRole('listitem').filter({ hasText: name })
const openFor = (page, at) => page.evaluate(async (target) => (await import('/src/lib/openConnectApps.js')).openConnectApps(target), at)
const stubInstalled = (page, id, installed) => stubStatuses(page,
  (one) => (id === '*' || one === id ? { installed, logged_in: installed || null } : undefined))
const stubDirectory = (page, ...apps) => page.route('**/api/apps/directory', (route) => route.fulfill({ json: { apps } }))

// 이 PC 에 무엇이 깔려 있든 같은 화면이 선다. Settings 는 깔리지 않은 에이전트를 빼고 앱을 적는다
test.beforeEach(({ page }) => stubInstalled(page, '*', true))

test('in Settings, an app connects to the agent picked on it, signing in on the way, and disconnects again', async ({ page }) => {
  const apps = await stubApps(page, { agents: [writer(), writer({ id: 'editor', name: 'Editor' })] })
  await stubConnect(page, { apps })
  await page.goto('/#settings/connect-apps')

  await button(settings(page), 'Connect Notion').click()
  const popup = page.waitForEvent('popup')
  await choice(page, 'Writer').click()
  await (await popup).locator('#allow').click()

  await button(settings(page), 'Connected').click()
  await button(settings(page), 'Notion options').click()
  await choice(page, 'Disconnect').click()
  await button(page.getByRole('dialog', { name: 'Disconnect Notion from Writer?' }), 'Disconnect').click()
  await button(settings(page), 'All').click()
  // 해제된 OAuth 앱은 다시 로그인할 때까지 설정을 이어 갈 수 있다.
  const notion = settings(page).getByRole('listitem').filter({ has: button(page, 'Notion') })
  await expect(button(notion, 'Finish setup')).toBeVisible()
  await expect(button(notion, 'Notion options')).toHaveCount(0)
})

test('an agent that is not installed or cannot take the app is not offered', async ({ page }) => {
  await stubApps(page, { agents: [writer(), writer({ id: 'cursor', name: 'Cursor' }), { ...CLAUDE, unusable: { linear: 'Not offered' } }] })
  await stubInstalled(page, 'cursor', false)
  await page.goto('/#settings/connect-apps')

  await button(settings(page), 'Linear').click()
  await expect(button(settings(page), 'Connect')).toHaveCount(1)
  await expect(agentRow(page, 'Writer')).toBeVisible()
})

test('with no agent installed, an app says to install one first', async ({ page }) => {
  await stubApps(page, { agents: [writer()] })
  await stubInstalled(page, 'writer', false)
  await page.goto('/#settings/connect-apps')

  await button(settings(page), 'Linear').click()
  await expect(settings(page)).toContainText('Install an agent in Agent Hub first')
  await expect(button(settings(page), 'Connect')).toHaveCount(0)
})

test('opened for an agent, an app connects to that agent', async ({ page }) => {
  await stubApps(page, { agents: [writer({ connections: [conn('linear')] }), writer({ id: 'editor', name: 'Editor', connections: [conn('notion')] })] })
  await page.goto('/')
  await openFor(page, { agentId: 'writer' })

  const apps = connectApps(page)
  await expect(button(apps, 'Linear options')).toBeVisible()
  await expect(button(apps, 'Connect Notion')).toBeVisible()
  await button(apps, 'Connect Filesystem').click()
  await expect(button(apps, 'Filesystem options')).toBeVisible()

  await button(apps, 'Add').click()
  await expect(choice(page, 'Filesystem')).toHaveCount(0)
  await choice(page, 'Playwright browser').click()
  await expect(button(apps, 'Disconnect')).toBeVisible()
  await button(apps, 'Back').click()
  await button(apps, 'Connected').click()
  await expect(apps.getByRole('listitem')).toHaveText([/Linear/, /Filesystem/, /Playwright browser/])
})

test('an app that still needs a sign-in is finished from the list', async ({ page }) => {
  await stubApps(page, { agents: [CLAUDE] })
  await stubNative(page, { claude: ownSettings('linear', { state: 'added', status: 'needs_auth', sign_in: { kind: 'terminal' } }) })
  const term = await stubTerminal(page)
  await page.goto('/')
  await openFor(page, { agentId: 'claude' })

  await button(connectApps(page), 'Finish setup').click()
  await expect.poll(() => term.sid).toBe('native-login-linear')
  term.exit(0)
  await expect(button(connectApps(page), 'Linear options')).toBeVisible()
})

test('a section opens all its apps, and Back returns to where the list was left', async ({ page }) => {
  await stubApps(page, { agents: [writer()] })
  await page.goto('/')
  await openFor(page, { agentId: 'writer' })

  const apps = connectApps(page)
  await button(apps, 'Popular').click()
  await expect(apps.getByRole('heading', { name: 'All apps' })).toBeVisible()
  await button(apps, 'Linear').click()
  await button(apps, 'Back').click()
  await expect(button(apps, 'Linear')).toBeFocused()
  await button(apps, 'Back').click()
  await expect(button(apps, 'Popular')).toBeFocused()
})

test('with many apps the everyday groups come first, a group opens whole, and search knows Korean names', async ({ page }) => {
  await stubApps(page, { agents: [writer()] })
  const many = ['Data', 'Media', 'Business', 'Design', 'Productivity'].flatMap((category) => (
    Array.from({ length: 12 }, (_, i) => ({ id: `${category}-${i}`.toLowerCase(), name: `${category} ${i}`, description: 'Boards and cards', category, available: true }))))
  await stubDirectory(page, { ...TRELLO, category: 'Data' }, ...many, { ...FIGMA, available: true, said: '피그마 디자인' })
  await page.goto('/#settings/connect-apps')

  const apps = settings(page)
  await expect(apps.getByRole('heading', { level: 3 })).toHaveText(['Popular', 'Productivity', 'Design', 'Media', 'Business', 'Data'])
  await button(apps, 'Media').click()
  await expect(apps.getByRole('listitem')).toHaveCount(12)
  await button(apps, 'Back').click()
  await button(apps, 'Popular').click()
  await expect(apps.getByRole('listitem')).toHaveCount(CATALOG.length + many.length + 2)
  // 앞의 열 개 가운데 아무도 못 쓰는 Vercel 은 끝에 선다
  await expect(apps.getByRole('listitem').nth(CATALOG.length)).toContainText('Productivity 0')
  await expect(apps.getByRole('listitem').last()).toContainText('Vercel')
  const search = apps.getByRole('searchbox')
  await search.fill('피그마')
  await expect(apps.getByRole('listitem')).toHaveText([/Figma/])
  await search.fill('boards')
  await expect(apps.getByRole('listitem')).toHaveCount(many.length + 1)
})

test('an app connected in the window shows on the agent page once the window closes', async ({ page }) => {
  await stubApps(page, { agents: [CLAUDE] })
  await stubNative(page, { claude: ownSettings('linear') })
  await openAgentApps(page, 'claude', { shown: false })
  await openFor(page, { agentId: 'claude', appId: 'linear' })

  await button(connectApps(page), 'Connect').click()
  await expect(button(connectApps(page), 'Disconnect')).toBeVisible()
  await button(connectApps(page), 'Close').click()
  await expect(page.getByTestId('agent-apps-bar').locator('[data-app="linear"]')).toBeVisible()
})

test('an app outside the built-in ones is found by search and connects to an installed agent', async ({ page }) => {
  await stubApps(page, { agents: [CLAUDE, writer()] })
  await stubDirectory(page, FIGMA)
  await stubNative(page, { claude: ownSettings('figma', { sign_in: { kind: 'terminal' } }) })
  const term = await stubTerminal(page)
  await page.goto('/')
  await openFor(page, { agentId: 'claude' })

  const apps = connectApps(page)
  await apps.getByRole('searchbox').fill('design')
  await button(apps, 'Figma').click()
  await button(apps, 'Connect').click()
  await expect.poll(() => term.sid).toBe('native-login-figma')
  term.exit(0)
  await expect(button(apps, 'Disconnect')).toBeVisible()

  await button(apps, 'Close').click()
  await openFor(page, { agentId: 'writer' })
  await expect(button(apps, 'Notion')).toBeVisible()
  await expect(button(apps, 'Figma')).toHaveCount(0)
})

test('an app a specialized agent can only read from says so, and asks for nothing more', async ({ page }) => {
  const apps = await stubApps(page, { agents: [CLAUDE, writer()], directory: [TRELLO, FIGMA] })
  await stubConnect(page, { apps })
  await stubNative(page, { claude: ownSettings('trello') })
  await page.goto('/')
  await openFor(page, { agentId: 'writer' })

  const window = connectApps(page)
  const trello = window.getByRole('listitem').filter({ has: button(page, 'Trello') })
  await expect(trello).toContainText('Read-only · Look up cards')
  await expect(button(window, 'Figma')).toHaveCount(0)
  await button(window, 'Trello').click()
  await expect(window).toContainText('Look up cards')
  const popup = page.waitForEvent('popup')
  await button(window, 'Connect').click()
  await (await popup).locator('#allow').click()
  await expect(button(window, 'Disconnect')).toBeVisible()
  await expect(window.getByText('Read-only', { exact: true })).toBeVisible()
  expect(apps.agents.find((agent) => agent.id === 'writer').connections).toMatchObject([{ app: 'trello', scopes: ['read'], state: 'connected' }])

  await button(window, 'Close').click()
  await openFor(page, { agentId: 'claude', appId: 'trello' })
  await expect(window).toContainText('Boards and cards')
  await expect(window).not.toContainText('Read-only')
})

test('in Settings, an app says which of the agents can only read from it', async ({ page }) => {
  await stubApps(page, { agents: [CLAUDE, writer()], directory: [TRELLO] })
  await stubNative(page, { claude: ownSettings('trello') })
  await page.goto('/#settings/connect-apps')

  const trello = settings(page).getByRole('listitem').filter({ has: button(page, 'Trello') })
  await expect(trello).toContainText('Boards and cards')
  await expect(trello).not.toContainText('Read-only')
  await button(settings(page), 'Trello').click()
  await expect(agentRow(page, 'Writer')).toContainText('Read-only')
  await expect(agentRow(page, 'Claude Code')).not.toContainText('Read-only')
})

test('an app that spends credits says so, and a specialized agent signs in to it', async ({ page }) => {
  const apps = await stubApps(page, { agents: [writer(), writer({ id: 'reader', name: 'Reader', unusable: { higgsfield: 'Reader only reads' } })], catalog: [HIGGSFIELD, ...CATALOG] })
  await stubConnect(page, { apps })
  await page.goto('/')
  await openFor(page, { agentId: 'writer', appId: 'higgsfield' })

  const window = connectApps(page)
  await expect(window).toContainText('Uses your Higgsfield credits')
  const popup = page.waitForEvent('popup')
  await button(window, 'Connect').click()
  await (await popup).locator('#allow').click()
  await expect(button(window, 'Disconnect')).toBeVisible()
  await button(window, 'Back').click()
  await button(window, 'Notion').click()
  await expect(button(window, 'Connect')).toBeVisible()
  await expect(window).not.toContainText('credits')

  await button(window, 'Close').click()
  await openFor(page, { agentId: 'reader', appId: 'higgsfield' })
  await expect(window).toContainText('Reader only reads')
  await expect(window).not.toContainText('credits')
})

test('a failed connection is one line with Try again', async ({ page }) => {
  const apps = await stubApps(page, { agents: [writer()] })
  apps.fail('POST', '/connections', 500, 'Disk is full')
  await page.goto('/')
  await page.evaluate(async () => {
    const { appConnections } = await import('/src/features/connect-apps/appConnections.js')
    appConnections.openMarketplace({ appId: 'filesystem', agentId: 'writer' })
  })

  const window = connectApps(page)
  await button(window, 'Connect').click()
  await expect(window.getByRole('alert')).toHaveText("Couldn't connect Filesystem")
  await button(window, 'Try again').click()
  await expect(button(window, 'Disconnect')).toBeVisible()
  await expect(window.getByRole('alert')).toHaveCount(0)
})

test('a failed connection is forgotten once its screen is left', async ({ page }) => {
  const apps = await stubApps(page, { agents: [writer()] })
  apps.fail('POST', '/connections', 500, 'Disk is full')
  await page.goto('/')
  await openFor(page, { agentId: 'writer' })

  const window = connectApps(page)
  await button(window, 'Connect Filesystem').click()
  await expect(button(window, 'Try again')).toBeFocused()
  await button(window, 'Connected').click()
  await button(window, 'All').click()
  await expect(button(window, 'Connect Filesystem')).toBeVisible()
})

test('an app nobody can use says why', async ({ page }) => {
  const refused = { github: 'Writer only reads', vercel: 'Writer only reads' }
  await stubApps(page, { agents: [writer({ unusable: refused })] })
  await page.goto('/#settings/connect-apps')

  for (const [name, reason] of [['GitHub', 'GitHub needs a specialized agent'], ['Vercel', 'Nabla is not approved']]) {
    await button(settings(page), name).click()
    await expect(settings(page)).toContainText(reason)
    await button(settings(page), 'Back').click()
  }
  await openFor(page, { agentId: 'writer', appId: 'github' })
  await expect(connectApps(page)).toContainText('Writer only reads')
})

test('apps that could not be read are read again with Retry', async ({ page }) => {
  const apps = await stubApps(page, { agents: [writer()] })
  apps.fail('GET', '/api/apps/catalog$', 500, 'Broken')
  await page.goto('/#settings/connect-apps')
  await page.getByRole('alert').getByRole('button', { name: 'Retry' }).click()
  await expect(button(settings(page), 'Notion')).toBeVisible()
})
