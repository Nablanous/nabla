// 개인 에이전트의 상세(D634 · D813) - 카드를 누르면(클라우드 서비스는 ⋯ › Open agent page) 일반 에이전트와 같은 꼴의 상세가 목록 자리를 대신한다. 보이는 것은 얼굴 · 이름 · 상태 한 낱말과 설정
// 한 묶음(먼저 묻는가 · 파일 고치기 · 도구)이고, 맡은 프로젝트와 최근에 한 일은 있을 때만 선다. 연결의 사실(서비스 · 계정 · 돌리는 에이전트 · 연결 id · 붙는 주소)과 지우기는 `⋯` 뒤에 있다. 맡은 프로젝트의
// 줄은 project-manager.spec.js 가, 최근에 한 일 가운데 에이전트끼리의 메시지는 trusted-agents.spec.js 가, 앱 연결 요청은 apps-personal.spec.js 가 잰다.
// Remove 는 확인 창을 거쳐 등록을 지우고 연결을 철회한다(`DELETE /api/personal-agents/{id}`, 등록이 없는 연결은 `POST /api/connections/{id}/revoke`). 클라우드 서비스(고정 MCP)에는 Remove 가 없다.
// 개요 · 연결 · 등록 쓰기는 agentsTab.js 의 스텁이다 - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다.
import { openInbox, quietBotChats } from './frame.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect } from './nablaTest.js'
import { openAdvanced, openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, JASON, RESEARCH_TEAM, ROSTER as HARNESSES, STATUSES, specialized, stubTeams } from './agentHubFixtures.js'
import { caller, stubManagers } from './managerFixture.js'

const SHOTS = process.env.NABLA_ASSISTANT_CHECKS_SHOTS || ''
const agoMs = (ms) => new Date(Date.now() - ms - 30_000).toISOString()
const MINUTE = 60_000
const HOUR = 3_600_000
const DAY = 86_400_000

async function snapPair(page, baseName) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; return document.fonts.ready })
  await page.screenshot({ path: join(SHOTS, `${baseName}-1280-light.png`), animations: 'disabled' })
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark' })
  await page.screenshot({ path: join(SHOTS, baseName + '-1280-dark.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; return document.fonts.ready })
  await page.screenshot({ path: join(SHOTS, `${baseName}-390-dark.png`), animations: 'disabled' })
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light' })
  await page.setViewportSize({ width: 1400, height: 1000 })
}

const ROSTER = HARNESSES.map((agent) => ({ ...agent, agent_class: 'base' }))
const JASON_ROW = { ...JASON, registered: true, runtime_agent: 'codex' }               // 표본의 런타임은 로스터 표본에 있는 Codex 다(실제 Jason 은 Hermes 위에서 돈다)
/** Jason 의 연결 문서 - 이 PC 에서 도는 비서다(공개 주소로 오는 연결은 `tenant` 가 있다) */
const jason = (over = {}) => ({ ...CONNECTIONS.connections[0], id: 'hermes-jason', service: 'hermes', tenant: null, can: { chat_operate: true, report: true }, permission_tier: 'supervised_strict',
  allow: { all: true, agents: [], teams: [], workspace_roots: [], max_permission: 'plan' }, ...over })

async function openHub(page, { personal = [JASON_ROW], connections = CONNECTIONS, personalWrite = null } = {}) {
  await page.setViewportSize({ width: 1400, height: 1000 })
  const calls = await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, personalAgents: personal, connections, personalWrite })
  await stubTeams(page, [])
  await openAgents(page)
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  await expect(page.locator('.agent-card')).toHaveCount(0)                            // 로스터의 하네스는 모두 기본 등록이라 홈에 카드가 없다(D769)
  await expect(page.getByTestId('personal-agent-card').first()).toBeVisible()
  return calls
}
const cardOf = (page, connection) => page.locator(`[data-testid="personal-agent-card"][data-personal-agent="${connection}"]`)
const detailOf = (page) => page.getByTestId('personal-agent-detail')
async function openDetail(page, connection = 'hermes-jason') {
  await cardOf(page, connection).click()
  await expect(detailOf(page)).toBeVisible()
  return detailOf(page)
}
/** 상세의 ⋯ 에서 하나를 고르고 열린 창을 돌려준다 */
async function choose(page, name, windowId) {
  await detailOf(page).getByTestId('agent-detail-more').click()
  await page.getByRole('menuitem', { name }).click()
  const opened = page.getByTestId(windowId)
  await expect(opened).toBeVisible()
  return opened
}
const openInfo = (page) => choose(page, 'Connection details…', 'personal-connection-info')
const chooseRemove = (page) => choose(page, 'Remove personal agent…', 'personal-agent-remove-confirm')

test('a named bot shows its app and keeps the Nabla sign-in separate from the account label', async ({ page }) => {
  const email = 'owner@example.com'
  const shots = process.env.NABLA_ASSISTANT_FACE_SHOTS
  const callers = [
    caller('shared', 'Grok Bot', 'grok-bot', {
      account_label: 'Work', account_email: email,
      bots: [{ id: 'pm', name: 'Nablanous PM', last_seen_at: agoMs(5 * MINUTE) }],
    }),
    caller('grok', 'Grok Bot', 'grok-bot'), caller('usr-muse', 'Meta Muse 1', 'muse'),
    caller('duet', 'Claude Duet 1', 'claude-duet'), caller('dots', 'ChatGPT dot 1', 'dot'),
    caller('gpt', 'ChatGPT 1', 'chatgpt'), caller('usr-gemini', 'Gemini 1', 'gemini'),
    caller('cursor', 'Cursor', 'cursor'), caller('claude', 'Claude 1', 'claude'),
  ]
  const spark = { id: 'spark', name: 'Gemini Spark', service: 'spark', connection: 'usr-spark', status: 'active', last_contact_at: agoMs(20 * MINUTE) }
  await openHub(page, { personal: [spark], connections: { connections: [] } })
  await stubManagers(page, { projects: [], callers })
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const card = cardOf(page, 'shared:pm')
  await expect(card).toContainText('Nablanous PM')
  expect(await card.evaluate((el) => el.outerHTML)).not.toContain(email)
  async function capture(name) {
    if (!shots) return
    await page.evaluate(() => document.fonts.ready)
    for (const width of [390, 1360]) {
      await page.setViewportSize({ width, height: name === 'hub' && width === 390 ? 1280 : 900 })
      for (const theme of ['dark', 'light']) {
        await page.evaluate((value) => { document.documentElement.dataset.theme = value }, theme)
        await page.screenshot({ path: join(shots, `${name}-${width}-${theme}.png`), animations: 'disabled' })
      }
    }
  }
  await capture('hub')
  const detail = await openDetail(page, 'shared:pm')
  const status = detail.locator('.detail-status')
  await expect(status.getByText('Grok Bot', { exact: true })).toBeVisible()
  await expect(status.getByTestId('personal-agent-account-label')).toHaveText('Work')
  await expect(status).toContainText('Nabla account')
  const eye = status.getByRole('button', { name: 'Show email' })
  await expect(eye).toHaveAttribute('aria-pressed', 'false')
  expect(await detail.evaluate((el) => el.outerHTML)).not.toContain(email)
  await capture('detail')
  await eye.press('Enter')
  await expect(status.getByText(email, { exact: true })).toBeVisible()
  if (shots) await page.screenshot({ path: join(shots, 'detail-revealed-1360-light.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await status.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0)
  await eye.press('Space')
  await expect(status).not.toContainText(email)
  const info = await openInfo(page)
  await expect(info.getByTestId('personal-agent-account')).toHaveText('AccountWork')
  await expect(info.getByTestId('personal-agent-nabla-account')).toContainText('Nabla account')
  expect(await info.evaluate((el) => el.outerHTML)).not.toContain(email)
  await info.getByRole('button', { name: 'Show email' }).click()
  await expect(info.getByTestId('personal-agent-nabla-account')).toContainText(email)
})

test('an email typed as the account label stays hidden in the connection details', async ({ page }) => {
  const label = 'kim@example.com'
  await openHub(page, { connections: { connections: [] } })
  await stubManagers(page, { projects: [], callers: [caller('grok', 'Grok Bot', 'grok-bot', { account_label: label })] })
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  const detail = await openDetail(page, 'grok')
  expect(await detail.evaluate((el) => el.outerHTML)).not.toContain(label)
  const info = await openInfo(page)
  const row = info.getByTestId('personal-agent-account')
  expect(await info.evaluate((el) => el.outerHTML)).not.toContain(label)
  await row.getByRole('button', { name: 'Show email' }).click()
  await expect(row).toContainText(label)
})

test('the page is a face, one state word and one group of settings, and says nothing about what is not there', async ({ page }) => {
  await openHub(page, { connections: { connections: [jason()] } })
  const detail = await openDetail(page)
  await expect(page.getByTestId('agent-grid')).toHaveCount(0)                          // 목록 자리를 대신한다(로스터 에이전트의 상세처럼)
  await expect(page.getByTestId('agent-teams-section')).toBeHidden()                  // 허브도 로스터 상세처럼 Agent Teams 구역을 숨긴다(onDetailChange)
  const head = detail.getByTestId('agent-detail-header')
  await expect(head.getByRole('heading', { name: 'Jason', level: 1 })).toBeVisible()
  await expect(detail.locator('[data-logo="hermes"]')).toHaveCount(1)
  await expect(detail.getByTestId('personal-agent-detail-status')).toHaveText('Connected')
  await expect(detail.getByTestId('personal-agent-contact')).toHaveText('Last contact 3h ago')
  await expect(head).not.toContainText('Nabla account')
  await expect(head.getByRole('button', { name: 'Show email' })).toHaveCount(0)
  await expect(detail.locator('.settings-row-title')).toHaveText(['Access'])
  for (const id of ['personal-agent-tools', 'personal-can-edit', 'personal-allow-all']) await expect(detail.getByTestId(id)).toHaveCount(0)
  await snapPair(page, 'access-setting')
  for (const gone of ['personal-agent-status-line', 'personal-agent-projects', 'personal-agent-limits', 'personal-agent-apps-requests', 'personal-agent-recent']) await expect(detail.getByTestId(gone), gone).toHaveCount(0)
  for (const gone of ['Chat', 'Test', 'Login']) await expect(detail.getByRole('button', { name: gone, exact: true }), gone).toHaveCount(0)      // Nabla 가 이 에이전트를 실행하지 않는다
  for (const raw of ['hermes-jason', 'chat_start', 'nabla mcp']) await expect(detail).not.toContainText(raw)
  await head.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  await expect(detailOf(page)).toHaveCount(0)
  await expect(page.getByTestId('agent-grid')).toBeVisible()
  await expect(page.getByTestId('agent-teams-section')).toBeVisible()
})

test('the facts of the connection stand behind the menu, and Runs on opens the agent that runs it', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await openHub(page, { connections: { connections: [jason({ account_label: 'Work' })] } })
  await openDetail(page)
  const info = await openInfo(page)
  await expect(info.getByTestId('personal-agent-service')).toContainText('Hermes')
  await expect(info.getByTestId('personal-agent-account')).toContainText('Work')
  await expect(info.getByTestId('personal-agent-connection-id')).toContainText('hermes-jason')
  await expect(info.getByTestId('personal-agent-mcp-command')).toHaveText('nabla mcp --connection hermes-jason')      // 구역 없는 연결 - 이 PC 의 다리로 붙는다
  await expect(info.getByTestId('personal-agent-mcp-url')).toHaveCount(0)
  await info.getByRole('button', { name: 'Copy MCP command' }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('nabla mcp --connection hermes-jason')
  await info.getByTestId('personal-agent-runtime').click()                             // 카드가 없는 로스터 에이전트다
  await expect(detailOf(page)).toHaveCount(0)
  await expect(page.getByTestId('agent-detail-header').getByRole('heading', { name: 'Codex', level: 1 })).toBeVisible()
})

async function accessApi(page, calls, pending = []) {
  const saved = []
  await page.route('**/api/connect/assistant-access', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { pending } })
    const body = route.request().postDataJSON()
    saved.push(body)
    if (body.target) {
      const id = body.target.split(':')[1]
      const full = body.access === 'full'
      calls.connections.connections[id] = { ...jason(), assistant_access: body.access, permission_tier: full ? 'full_access' : 'supervised_strict',
        full_access_expires_at: body.hours ? new Date(Date.now() + body.hours * 3_600_000).toISOString() : null,
        full_access_scope: full ? { work: 'all' } : null, allow: { ...jason().allow, max_permission: 'edits' } }
    }
    pending = []
    return route.fulfill({ json: { pending } })
  })
  return saved
}

test('an assistant asks first until you turn that off, and you can pick when it asks again', async ({ page }) => {
  const calls = await openHub(page, { connections: { connections: [jason({ assistant_access: 'ask' })] } })
  const saved = await accessApi(page, calls)
  const start = (await openDetail(page)).getByTestId('personal-start')
  const ask = page.getByTestId('ask-box')
  await expect(start.locator('option')).toHaveText(['Ask first', 'Full access', "Full access for 24 hours", "Full access for 7 days"])
  await expect(start.locator('option:checked')).toHaveText('Ask first')

  await start.selectOption({ label: 'Full access' })
  await expect(ask).toContainText('Give Jason full access?')
  await expect(ask).toContainText('run commands on this PC')
  await expect(ask).toContainText('If you signed in with 0.7.14, sign in again from that app to create teams or stop threads.')
  await expect(ask).not.toContainText('future tools')
  await snapPair(page, 'access-confirm')
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(start.locator('option:checked')).toHaveText('Ask first')
  expect(saved).toEqual([])
  await start.selectOption({ label: 'Full access' })
  await ask.getByRole('button', { name: 'Give full access' }).click()
  await expect(start.locator('option:checked')).toHaveText('Full access')
  await start.selectOption({ label: "Full access for 24 hours" })                         // 이미 묻지 않는 연결의 기한만 바꾸는 것은 묻지 않는다
  await expect(start.locator('option:checked')).toHaveText(/^Full access until /)
  await start.selectOption({ label: 'Ask first' })                                     // 다시 묻게 하는 것은 확인이 없다
  await expect(start.locator('option:checked')).toHaveText('Ask first')
  expect(saved).toEqual([{ target: 'local:hermes-jason', access: 'full', hours: null }, { target: 'local:hermes-jason', access: 'full', hours: 24 },
    { target: 'local:hermes-jason', access: 'ask', hours: null }])
})

test('a limited assistant can choose Ask first directly without enabling full access', async ({ page }) => {
  const calls = await openHub(page, { connections: { connections: [jason()] } })
  const saved = await accessApi(page, calls)
  const start = (await openDetail(page)).getByTestId('personal-start')
  await expect(start.locator('option:checked')).toHaveText('Ask first (limited)')
  const dialog = page.getByTestId('ask-box')
  await start.selectOption('ask')
  await expect(dialog).toContainText('folder, agent and plan-only limits')
  await expect(dialog).toContainText('run commands on this PC')
  await expect(dialog).toContainText('all your agents, teams and projects')
  await expect(dialog).toContainText('available tools')
  await snapPair(page, 'access-ask')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(start).toHaveValue('legacy')
  expect(saved).toEqual([])
  await start.selectOption('ask')
  await dialog.getByRole('button', { name: 'Use Ask first' }).click()
  await expect(start).toHaveValue('ask')
  expect(saved).toEqual([{ target: 'local:hermes-jason', access: 'ask', hours: null }])
})

test('a choice from before the update covers chats only and says so until you choose again', async ({ page }) => {
  const old = jason({ permission_tier: 'full_access' })
  const calls = await openHub(page, { connections: { connections: [old] } })
  await accessApi(page, calls)
  const start = (await openDetail(page)).getByTestId('personal-start')
  await expect(start.locator('option:checked')).toHaveText("Don't ask in chats (limited)")
  await start.selectOption({ label: 'Full access' })
  await page.getByTestId('ask-box').getByRole('button', { name: 'Give full access' }).click()
  await expect(start.locator('option:checked')).toHaveText('Full access')
  await expect(start.locator('option')).toHaveText(['Ask first', 'Full access', "Full access for 24 hours", "Full access for 7 days"])
})

test('one access choice covers agents, teams, projects and edits', async ({ page }) => {
  const calls = await openHub(page, { connections: { connections: [jason()] } })
  const saved = await accessApi(page, calls)
  const detail = await openDetail(page)
  await expect(detail.getByRole('switch', { name: 'Edit files' })).toHaveCount(0)
  await detail.getByTestId('personal-start').selectOption('full')
  await page.getByRole('button', { name: 'Give full access' }).click()
  await expect(detail.getByTestId('personal-start')).toHaveValue('full')
  expect(saved).toEqual([{ target: 'local:hermes-jason', access: 'full', hours: null }])
  expect(calls.connections.puts).toEqual([])
})

test('a limited assistant and the others on the same list can be changed once in Agent Hub', async ({ page }) => {
  const narrow = { agents: ['codex'], teams: [], workspace_roots: [{ name: 'web-app', path: 'C:/src/web-app' }], max_permission: 'plan' }
  const pending = ['local:hermes-jason', 'remote:other']
  const saved = await accessApi(page, null, pending)
  const calls = await openHub(page, { connections: { connections: [jason({ allow: narrow })], limits: { 'hermes-jason': { projects: [1, 5], agents: [1, 9], teams: [0, 1] } } } })
  const offer = page.getByTestId('assistant-access-offer')
  await expect(offer).toContainText('all 2 connected assistants')
  await expect(offer).toContainText('edit files')
  await offer.scrollIntoViewIfNeeded()
  await snapPair(page, 'access-hub')
  await offer.getByRole('button', { name: 'Give full access' }).click()
  await expect(offer).toHaveCount(0)
  expect(saved).toEqual([{ pending, access: 'full' }])
  expect(calls.connections.puts).toEqual([])
})

test('Needs you asks once and keeping existing access dismisses it in both places', async ({ page }) => {
  const pending = ['local:hermes-jason', 'remote:other']
  await quietBotChats(page)
  const saved = await accessApi(page, null, pending)
  await openHub(page, { connections: { connections: [jason()] } })
  await openInbox(page)
  const offer = page.getByTestId('assistant-access-offer').filter({ visible: true })
  await expect(offer).toContainText('If you signed in with 0.7.14, sign in again from that app to create teams or stop threads.')
  await expect(offer).not.toContainText('future tools')
  await snapPair(page, 'access-needs-you')
  await offer.getByRole('button', { name: 'Keep current access' }).click()
  await expect(offer).toHaveCount(0)
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('personal-agent-card').first()).toBeVisible()
  await expect(page.getByTestId('assistant-access-offer')).toHaveCount(0)
  expect(saved).toEqual([{ pending, access: 'keep' }])
})

test('a remote app has the same two choices, saved for that app alone, and a save that fails says so', async ({ page }) => {
  await openHub(page, { personal: [] })
  const app = caller('usr-grok', 'Grok Bot', 'grok-bot', { account_label: 'Work', limits: { projects: [3, 5] }, last_seen_at: new Date(Date.now() - 20 * 60_000).toISOString() })
  const state = await stubManagers(page, { projects: [], callers: [app] })
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await page.getByRole('button', { name: 'Grok Bot (Work)', exact: true }).click()
  const detail = detailOf(page)
  await expect(detail.getByTestId('personal-agent-contact')).toHaveText('Last contact 20m ago')
  await expect(detail.getByTestId('personal-agent-account-label')).toHaveText('Work')
  await expect(detail.locator('.settings-row-title')).toHaveText(['Access'])
  const start = detail.getByTestId('personal-start')
  const saved = []
  await page.route('**/api/connect/assistant-access', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { pending: [] } })
    saved.push(route.request().postDataJSON())
    Object.assign(state.callers[0], { assistant_access: 'full', permission_tier: 'full_access', full_access_scope: { work: 'all' } })
    return route.fulfill({ json: { pending: [] } })
  })
  await start.selectOption('full')
  await page.getByTestId('ask-box').getByRole('button', { name: 'Give full access' }).click()
  await expect(start).toHaveValue('full')
  expect(saved).toEqual([{ target: 'remote:usr-grok', access: 'full', hours: null }])
  expect(state.asked.callers).toEqual([])
  await page.route('**/api/connect/assistant-access', (route) => route.fulfill({ status: 500, json: { detail: 'Disk is full' } }))
  await start.selectOption('ask')
  await expect(detail.getByTestId('personal-agent-settings-error')).toContainText("Couldn't save the change")
  await expect(start).toHaveValue('full')
})

test('folders added by hand can only be taken away, and a name and account change without reconnecting', async ({ page }) => {
  const roots = [{ name: 'notes', path: 'C:/fixture/notes' }, { name: 'archive', path: 'D:/fixture/archive' }]
  const calls = await openHub(page, { connections: { connections: [jason({ allow: { all: true, agents: [], teams: [], workspace_roots: roots, max_permission: 'plan' } })] } })
  await openDetail(page)
  const info = await openInfo(page)
  await info.getByRole('button', { name: 'Remove notes' }).click()
  await expect(info.getByTestId('personal-agent-folders')).toHaveText(/^Extra folders\s*archive$/)
  expect(calls.connections.puts.map((put) => put.body.allow.workspace_roots)).toEqual([[roots[1]]])
  await page.keyboard.press('Escape')

  const saved = []
  await page.route((url) => url.pathname === '/api/connections/hermes-jason/identity', (route) => { saved.push(route.request().postDataJSON()); return route.fulfill({ json: jason() }) })
  const identity = await choose(page, 'Edit name and account…', 'personal-agent-identity')
  await identity.getByLabel('Name').fill('Jason at work')
  await identity.getByLabel('App').selectOption({ label: 'Claude' })
  await identity.getByLabel('Account').fill('Work')
  await identity.getByRole('button', { name: 'Save' }).click()
  await expect(identity).toHaveCount(0)
  expect(saved).toEqual([{ service: 'claude', account_label: 'Work', name: 'Jason at work' }])
})

for (const [id, access, label] of [
  ['dot', { tools: ['list_team', 'message_status', 'get_duties'] }, 'Read only'],
  ['claude-duet', { tools: ['list_team', 'message_status', 'check_inbox', 'send_message', 'submit_report'] }, ''],
  ['grok-bot', null, 'Not verified'],
  ['muse', { reconnect: true }, 'Reconnect required'],
]) {
  test(`the ${id} detail separates configuration, contact and verified message access`, async ({ page }) => {
    const connection = { ...CONNECTIONS.connections[0], id, tenant: id, can: { messages: true, report: true } }
    const connections = { connections: [connection], remote: {
      configured: true, oauth_connections: [id], access: { [id]: access },
    } }
    const personal = [{ ...JASON_ROW, name: id, id, service: 'other', connection: id, runtime_agent: null,
      last_report_at: id === 'grok-bot' ? null : JASON.last_report_at }]
    await openHub(page, { personal, connections })
    const card = cardOf(page, id)
    await card.hover()
    await card.getByRole('button', { name: 'More actions' }).click()
    await page.getByTestId(`personal-agent-open-${id}`).click()
    const detail = detailOf(page)
    await expect(detail.getByTestId('personal-agent-detail-status')).toHaveText(access?.reconnect ? 'Reconnect required' : (id === 'grok-bot' ? 'No contact yet' : 'Connected'))
    const contact = detail.getByTestId('personal-agent-contact')
    if (id === 'grok-bot') await expect(contact).toHaveCount(0)
    else await expect(contact).toHaveText('Last contact 3h ago')
    const messages = (await openInfo(page)).getByTestId('personal-cap-messages')
    await expect(messages.getByRole('switch')).toHaveCount(0)
    const verified = messages.getByText('Messages', { exact: true })                    // 확인된 원격 도구의 낱말은 줄 이름의 툴팁이다
    await expect(messages).toHaveText(`Messages${label}`)                               // 다 되는 연결에는 스위치뿐이다 - 덧붙는 말이 없다
    if (id === 'dot') {
      await expect(verified).toHaveAttribute('title', 'List agents · Check status')     // 읽기 도구만 - Read inbox · Send to paired agents 가 없다
      for (const word of ['Read inbox', 'Send to paired agents']) await expect(messages).not.toContainText(word)
    } else if (id === 'claude-duet') {
      await expect(verified).toHaveAttribute('title', /Read inbox/)
      await expect(verified).toHaveAttribute('title', /Send to paired agents/)
    }
  })
}

test('an app outside personal assistant access still asks before enabling terminals', async ({ page }) => {
  const calls = await openHub(page, { connections: { connections: [jason({ personal_assistant: false })] } })
  const detail = await openDetail(page)
  await detail.getByTestId('personal-agent-tools').click()
  const tools = page.getByTestId('personal-tools')
  const terminals = tools.getByRole('switch', { name: 'Terminals for Jason' })
  await terminals.click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Allow terminals' }).click()
  await expect(terminals).toHaveAttribute('aria-checked', 'true')
  await terminals.click()
  await expect(terminals).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  expect(calls.connections.puts.map((put) => put.body.can.terminal)).toEqual([true, false])
})

test('a connection with a tenant shows the public MCP URL instead of the local command', async ({ page }) => {
  const connections = { connections: [{ ...CONNECTIONS.connections[0], id: 'grok-ops', service: 'grok-bot', tenant: 'grok-ops' }] }
  await openHub(page, { personal: [{ id: 'grok-ops', name: 'Grok Bot (ops)', service: 'grok-bot', connection: 'grok-ops', status: 'active', max_permission: 'plan',
    last_report_at: null, registered: true }], connections })
  const detail = await openDetail(page, 'grok-ops')
  await expect(detail.getByTestId('personal-agent-detail-status')).toHaveText('No contact yet')
  await expect(detail.getByTestId('personal-agent-contact')).toHaveCount(0)            // 보낸 보고도 온 때도 없으면 중복 줄을 두지 않는다
  const info = await openInfo(page)
  await expect(info.getByTestId('personal-agent-mcp-url')).toHaveText('https://mcp.nablanous.com/mcp')
  await expect(info.getByTestId('personal-agent-mcp-command')).toHaveCount(0)
})

test('Remove asks first, removes the registration and revokes its connection, then the card is gone', async ({ page }) => {
  const calls = await openHub(page, { personal: (c) => (c.personalWrites.length ? [] : [JASON_ROW]) })
  await openDetail(page)
  let confirm = await chooseRemove(page)
  await expect(confirm.getByRole('heading', { name: 'Remove this personal agent?' })).toBeVisible()
  await expect(confirm).toContainText('Jason leaves Agent Hub and its connection hermes-jason is revoked')
  await expect(confirm).toContainText('Its reports stay in Inbox.')
  await confirm.getByRole('button', { name: 'Keep', exact: true }).click()            // 지키면 아무 일도 없다
  await expect(confirm).toHaveCount(0)
  expect(calls.personalWrites).toEqual([])
  confirm = await chooseRemove(page)
  await confirm.getByTestId('personal-agent-remove-confirm-button').click()
  await expect(detailOf(page)).toHaveCount(0)
  await expect(cardOf(page, 'hermes-jason')).toHaveCount(0)
  expect(calls.personalWrites).toEqual([{ method: 'DELETE', id: 'jason', body: null }])
  expect(calls.connections.revoked).toEqual([])                                        // 등록이 있으면 연결 철회는 서버가 같이 한다
})

test('a refused Remove keeps the window open with the reason and the card stays', async ({ page }) => {
  await openHub(page, { personalWrite: () => ({ status: 409, json: { detail: 'The saved personal agent file is unreadable — fix or remove it first' } }) })
  await openDetail(page)
  const confirm = await chooseRemove(page)
  await confirm.getByTestId('personal-agent-remove-confirm-button').click()
  await expect(confirm.getByRole('alert')).toContainText(/the saved personal agent file is unreadable/i)
  await expect(confirm.getByTestId('personal-agent-remove-confirm-button')).toBeEnabled()
  await confirm.getByRole('button', { name: 'Keep', exact: true }).click()
  await expect(detailOf(page)).toBeVisible()
})

test('a connection without a registration is removed by revoking it, and it says so first', async ({ page }) => {
  const lonely = { id: 'lonely', name: 'lonely', service: 'other', connection: 'lonely', status: 'active', max_permission: 'plan', last_report_at: null, registered: false }
  const connections = { connections: [{ ...CONNECTIONS.connections[0], id: 'lonely', service: 'other' }] }
  const calls = await openHub(page, { personal: (c) => (c.connections.revoked.length ? [] : [lonely]), connections })
  const detail = await openDetail(page, 'lonely')
  await expect(detail.getByTestId('personal-agent-detail-status')).toHaveText('Not connected')
  await expect(detail.getByTestId('personal-agent-status-line')).toHaveText('Not registered in Nabla yet, so it cannot fetch duties or send reports.')
  const confirm = await chooseRemove(page)
  await expect(confirm).toContainText("The connection lonely is revoked and leaves Agent Hub. Its ID can't be used again.")
  await confirm.getByTestId('personal-agent-remove-confirm-button').click()
  await expect(detailOf(page)).toHaveCount(0)
  await expect(cardOf(page, 'lonely')).toHaveCount(0)
  expect(calls.connections.revoked).toEqual(['lonely'])
  expect(calls.personalWrites).toEqual([])                                             // 지울 등록이 없다
})

test('a revoked or muted personal agent says why in one line', async ({ page }) => {
  await openHub(page, { personal: [{ ...JASON_ROW, status: 'reporting_off' }, { ...JASON_ROW, id: 'old', name: 'Old bot', connection: 'old-bot', status: 'revoked', runtime_agent: null }] })
  let detail = await openDetail(page)
  await expect(detail.getByTestId('personal-agent-status-line')).toHaveText('Reporting is turned off on this connection.')
  await expect(detail.getByTestId('personal-agent-detail-status')).toHaveText('Not connected')
  await detail.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  detail = await openDetail(page, 'old-bot')
  await expect(detail.getByTestId('personal-agent-status-line')).toHaveText('This connection was revoked. Create a new one with the CLI under another ID.')
})

test('the fixed MCP services have no Remove - their card opens the bot window, not this detail', async ({ page }) => {
  await openHub(page)
  await cardOf(page, 'grok-bot').click()
  await expect(page.getByTestId('personal-connect')).toBeVisible()
  await expect(detailOf(page)).toHaveCount(0)
  await expect(page.getByText('Remove personal agent…')).toHaveCount(0)
  await expect(page.getByTestId('personal-connect').getByRole('button', { name: /remove|revoke/i })).toHaveCount(0)
})

test('regular checks show cadence and last check time, one check shows last check, and older servers hide the group', async ({ page }) => {
  await openHub(page, { personal: [] })
  const regular = caller('usr-grok', 'Grok Bot', 'grok-bot', {
    last_seen_at: agoMs(12 * MINUTE), last_check_at: agoMs(12 * MINUTE), checks_every_seconds: 10800,
  })
  const once = caller('usr-duet', 'Duet', 'claude-duet', {
    last_seen_at: agoMs(12 * MINUTE), last_check_at: agoMs(12 * MINUTE), checks_every_seconds: null,
  })
  const older = caller('usr-muse', 'Legacy Muse', 'muse', { last_seen_at: agoMs(20 * MINUTE) })
  await stubManagers(page, { projects: [], callers: [regular, once, older] })
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()

  // 정상 정기 확인: 카드에는 경고가 없고 상세 머리 바로 아래에 주기와 마지막 확인 시각이 선다
  await expect(cardOf(page, 'usr-grok').getByTestId('personal-agent-state')).toHaveText('Last contact 12m ago')
  await cardOf(page, 'usr-grok').click()
  let detail = detailOf(page)
  const checks = detail.getByTestId('personal-agent-checks')
  await expect(checks).toHaveAttribute('data-check-state', 'regular')
  await expect(checks).toContainText('Checks Nabla')
  await expect(checks.getByTestId('personal-checks-summary')).toHaveText('Every 3 hours')
  await expect(checks.getByTestId('personal-checks-last')).toHaveText('last 12m ago')
  await expect(checks.getByTestId('personal-checks-say')).toHaveCount(0)
  await expect(checks.getByTestId('personal-checks-note')).toHaveCount(0)

  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0)
  await snapPair(page, 'detail-regular')

  // 한 번만 확인한 비서: Last check 12m ago
  await detail.getByTestId('personal-agent-back').click()
  await cardOf(page, 'usr-duet').click()
  detail = detailOf(page)
  await expect(detail.getByTestId('personal-agent-checks')).toHaveAttribute('data-check-state', 'one')
  await expect(detail.getByTestId('personal-checks-summary')).toHaveText('Last check 12m ago')
  await expect(detail.getByTestId('personal-checks-say')).toHaveCount(0)

  // 옛 서버(정기 확인 칸 없음): 새 묶음이 서지 않는다
  await detail.getByTestId('personal-agent-back').click()
  await cardOf(page, 'usr-muse').click()
  await expect(detailOf(page).getByTestId('personal-agent-checks')).toHaveCount(0)
})

test('no regular check yet shows the sentence and quiet app fact without warning on the card, and never-called hides it', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await openHub(page, { personal: [] })
  const callers = [
    caller('usr-grok', 'Grok Bot Workspace Coordinator Assistant', 'grok-bot', { last_seen_at: agoMs(12 * MINUTE), last_check_at: null, checks_every_seconds: null }),
    caller('usr-dot', 'Dots', 'chatgpt', { last_seen_at: agoMs(12 * MINUTE), last_check_at: null, checks_every_seconds: null }),
    caller('usr-gemini', 'Gemini', 'gemini', { last_seen_at: agoMs(12 * MINUTE), last_check_at: null, checks_every_seconds: null }),
    caller('usr-duet', 'Duet', 'claude-duet', { last_seen_at: agoMs(12 * MINUTE), last_check_at: null, checks_every_seconds: null }),
    caller('usr-silent', 'Silent Muse', 'muse', { last_seen_at: null, last_check_at: null, checks_every_seconds: null }),
  ]
  await stubManagers(page, { projects: [], callers })
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()

  // 정기 확인이 아직 없어도 카드에서는 경고가 아니다
  const grokState = cardOf(page, 'usr-grok').getByTestId('personal-agent-state')
  await expect(grokState).toHaveText('Last contact 12m ago')
  await expect(grokState).not.toHaveAttribute('data-look', /attention|err/)

  await cardOf(page, 'usr-grok').click()
  let detail = detailOf(page)
  const checks = detail.getByTestId('personal-agent-checks')
  await expect(checks).toHaveAttribute('data-check-state', 'never')
  await expect(checks.getByTestId('personal-checks-summary')).toHaveText('No regular check yet')
  await expect(checks.getByTestId('personal-checks-say')).toHaveText('Say “Open Nabla and set up your regular check”')
  await expect(checks.getByTestId('personal-checks-note')).toHaveText("In Grok, set Nabla's tools to Always allow")
  await checks.getByTestId('personal-checks-copy').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Open Nabla and set up your regular check')

  // 390px 에서도 잘리지 않고 긴 이름이 줄바꿈된다
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0)
  const titleBox = await detail.getByRole('heading', { level: 1 }).boundingBox()
  expect(titleBox.height).toBeGreaterThan(28)
  await snapPair(page, 'detail-without')

  // dot · gemini · claude-duet 의 앱별 짧은 사실 확인
  for (const [id, note] of [
    ['usr-dot', 'ChatGPT may not run Nabla inside a scheduled task'],
    ['usr-gemini', 'Gemini asks you before each change'],
    ['usr-duet', null],
  ]) {
    await detail.getByTestId('personal-agent-back').click()
    await cardOf(page, id).click()
    detail = detailOf(page)
    await expect(detail.getByTestId('personal-checks-summary')).toHaveText('No regular check yet')
    if (note) await expect(detail.getByTestId('personal-checks-note')).toHaveText(note)
    else await expect(detail.getByTestId('personal-checks-note')).toHaveCount(0)
  }

  // 한 번도 Nabla 를 부른 적 없는 비서는 묶음이 서지 않는다
  await detail.getByTestId('personal-agent-back').click()
  await cardOf(page, 'usr-silent').click()
  await expect(detailOf(page).getByTestId('personal-agent-checks')).toHaveCount(0)
})

test('stopped regular checks warn on both the card and detail with the setup sentence', async ({ page }) => {
  await openHub(page, { personal: [] })
  const callers = [
    caller('usr-dot', 'Dots', 'chatgpt', { last_seen_at: agoMs(3 * DAY), last_check_at: agoMs(3 * DAY), checks_every_seconds: null }),
    caller('usr-grok', 'Grok Bot', 'grok-bot', { last_seen_at: agoMs(10 * HOUR), last_check_at: agoMs(10 * HOUR), checks_every_seconds: 10800 }),
  ]
  await stubManagers(page, { projects: [], callers })
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()

  for (const id of ['usr-dot', 'usr-grok']) {
    const state = cardOf(page, id).getByTestId('personal-agent-state')
    await expect(state).toHaveText('Checks stopped')
    await expect(state).toHaveAttribute('data-look', 'attention')
  }

  await cardOf(page, 'usr-dot').click()
  const detail = detailOf(page)
  await expect(detail.getByTestId('personal-agent-detail-status')).toHaveText('Checks stopped')
  await expect(detail.getByTestId('personal-agent-detail-status')).toHaveAttribute('data-look', 'attention')
  await expect(detail.getByTestId('personal-agent-detail-status')).toHaveAttribute('data-on', 'true')
  const checks = detail.getByTestId('personal-agent-checks')
  await expect(checks).toHaveAttribute('data-check-state', 'stopped')
  await expect(checks.getByTestId('personal-checks-summary')).toHaveText('Last check 3d ago')
  await expect(checks.getByTestId('personal-checks-summary')).toHaveAttribute('data-tone', 'warn')
  await expect(checks.getByTestId('personal-checks-say')).toHaveText('Say “Open Nabla and set up your regular check”')
  await expect(checks.getByTestId('personal-checks-note')).toHaveText('ChatGPT may not run Nabla inside a scheduled task')
})

test('an assistant-made specialized agent and team show Made by on their detail page, never on the card', async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 1000 })
  const madeAgent = specialized('pr-watcher', 'PR watcher', 'claude', 'claude-opus-4-8', {
    provenance: { source: 'form', origin: 'Agent Hub', made_as: 'custom', created_by: { connection: 'duet-seat', name: 'Claude Duet 1' } },
  })
  const humanAgent = specialized('human-reviewer', 'Human reviewer', 'codex', 'gpt-5.6-codex')
  const madeTeam = {
    ...RESEARCH_TEAM,
    meta: { ...RESEARCH_TEAM.meta, id: 'review-squad', name: 'Review squad', created_by: { connection: 'grok-seat', name: 'Grok Bot' } },
  }
  const humanTeam = { ...RESEARCH_TEAM, meta: { ...RESEARCH_TEAM.meta, id: 'human-team', name: 'Human team' } }

  await stubAgentsTab(page, {
    roster: [...ROSTER, madeAgent, humanAgent],
    statuses: { ...STATUSES, 'pr-watcher': STATUSES.codex, 'human-reviewer': STATUSES.codex },
    personalAgents: [],
    connections: {},
  })
  await stubTeams(page, [madeTeam, humanTeam])
  await page.route('**/api/structures/review-squad', (r) => r.fulfill({ json: madeTeam }))
  await page.route('**/api/structures/human-team', (r) => r.fulfill({ json: humanTeam }))
  await page.route('**/api/structures/*/review', (r) => r.fulfill({ status: 404, json: { detail: 'none' } }))
  await page.route('**/api/runs?*', (r) => r.fulfill({ json: { total: 0, runs: [] } }))
  await openAgents(page)

  // 카드에는 Made by 가 없다
  const agentCard = page.locator('[data-hub-item="agent:pr-watcher"]')
  await expect(agentCard).toBeVisible()
  await expect(agentCard).not.toContainText('Made by')
  await expect(agentCard).not.toContainText('Claude Duet 1')
  const teamCard = page.locator('[data-team-id="review-squad"]')
  await expect(teamCard).toBeVisible()
  await expect(teamCard).not.toContainText('Made by')
  await expect(teamCard).not.toContainText('Grok Bot')

  // 특화 에이전트 상세 머리와 Technical details 에 Made by 가 선다
  await agentCard.click()
  await expect(page.getByTestId('agent-detail-made-by')).toHaveText('Made by Claude Duet 1')
  const technical = await openAdvanced(page, 'agent-technical-details')
  await expect(technical.getByTestId('agent-made-by')).toContainText('Claude Duet 1')
  await page.getByTestId('agent-detail-back').click()

  // 사람이 만든 에이전트에는 없다
  await page.locator('[data-hub-item="agent:human-reviewer"]').click()
  await expect(page.getByTestId('agent-detail-made-by')).toHaveCount(0)
  await page.getByTestId('agent-detail-back').click()

  // 비서가 만든 팀 상세에는 Made by 가 선다
  await teamCard.click()
  await expect(page.getByTestId('team-detail-made-by')).toHaveText('Made by Grok Bot')
  await page.getByTestId('team-detail-back').click()

  // 사람이 만든 팀에는 없다
  await page.locator('[data-team-id="human-team"]').click()
  await expect(page.getByTestId('team-detail-made-by')).toHaveCount(0)
})
