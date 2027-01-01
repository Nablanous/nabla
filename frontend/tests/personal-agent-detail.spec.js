// 개인 에이전트의 상세(D634 · D813) - 카드를 누르면(클라우드 서비스는 ⋯ › Open agent page) 일반 에이전트와 같은 꼴의 상세가 목록 자리를 대신한다. 보이는 것은 얼굴 · 이름 · 상태 한 낱말과 설정
// 한 묶음(먼저 묻는가 · 파일 고치기 · 도구)이고, 맡은 프로젝트와 최근에 한 일은 있을 때만 선다. 연결의 사실(서비스 · 계정 · 돌리는 에이전트 · 연결 id · 붙는 주소)과 지우기는 `⋯` 뒤에 있다. 맡은 프로젝트의
// 줄은 project-manager.spec.js 가, 최근에 한 일 가운데 에이전트끼리의 메시지는 trusted-agents.spec.js 가, 앱 연결 요청은 apps-personal.spec.js 가 잰다.
// Remove 는 확인 창을 거쳐 등록을 지우고 연결을 철회한다(`DELETE /api/personal-agents/{id}`, 등록이 없는 연결은 `POST /api/connections/{id}/revoke`). 클라우드 서비스(고정 MCP)에는 Remove 가 없다.
// 개요 · 연결 · 등록 쓰기는 agentsTab.js 의 스텁이다 - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다.
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, JASON, ROSTER as HARNESSES, STATUSES, stubTeams } from './agentHubFixtures.js'
import { caller, stubManagers } from './managerFixture.js'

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
  await expect(detail.locator('.settings-row-title')).toHaveText(['Before starting work', 'Edit files', 'Tools'])
  await expect(detail.getByTestId('personal-agent-tools')).toContainText('2 on')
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

test('an assistant asks first until you turn that off, and you can pick when it asks again', async ({ page }) => {
  const saved = []
  const calls = await openHub(page, { connections: { connections: [jason()] } })
  await page.route((url) => url.pathname === '/api/connections/hermes-jason/permission-tier', (route) => {
    const body = route.request().postDataJSON()
    saved.push(body)
    const until = body.full_access_hours ? new Date(Date.now() + body.full_access_hours * 3_600_000).toISOString() : null
    calls.connections.connections['hermes-jason'] = { ...jason(), permission_tier: body.permission_tier, full_access_expires_at: until,   // 화면은 저장한 뒤 연결을 다시 읽는다
      ...(body.permission_tier === 'full_access' ? { full_access_scope: { work: 'all' } } : {}) }
    return route.fulfill({ json: calls.connections.connections['hermes-jason'] })
  })
  const start = (await openDetail(page)).getByTestId('personal-start')
  const ask = page.getByTestId('ask-box')
  await expect(start.locator('option')).toHaveText(['Ask first', "Don't ask", "Don't ask for 24 hours", "Don't ask for 7 days"])
  await expect(start.locator('option:checked')).toHaveText('Ask first')

  await start.selectOption({ label: "Don't ask" })
  await expect(ask).toContainText('Let Jason start work without asking?')
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(start.locator('option:checked')).toHaveText('Ask first')
  expect(saved).toEqual([])
  await start.selectOption({ label: "Don't ask" })
  await ask.getByRole('button', { name: "Don't ask" }).click()
  await expect(start.locator('option:checked')).toHaveText("Don't ask")
  await start.selectOption({ label: "Don't ask for 24 hours" })                         // 이미 묻지 않는 연결의 기한만 바꾸는 것은 묻지 않는다
  await expect(start.locator('option:checked')).toHaveText(/^Don't ask until /)
  await start.selectOption({ label: 'Ask first' })                                     // 다시 묻게 하는 것은 확인이 없다
  await expect(start.locator('option:checked')).toHaveText('Ask first')
  expect(saved).toEqual([{ permission_tier: 'full_access', full_access_hours: null }, { permission_tier: 'full_access', full_access_hours: 24 },
    { permission_tier: 'supervised_strict', full_access_hours: null }])
})

test('a choice from before the update covers chats only and says so until you choose again', async ({ page }) => {
  const old = jason({ permission_tier: 'full_access' })
  const calls = await openHub(page, { connections: { connections: [old] } })
  await page.route((url) => url.pathname === '/api/connections/hermes-jason/permission-tier', (route) => {
    calls.connections.connections[old.id] = { ...old, full_access_scope: { work: 'all' } }
    return route.fulfill({ json: calls.connections.connections[old.id] })
  })
  const start = (await openDetail(page)).getByTestId('personal-start')
  await expect(start.locator('option:checked')).toHaveText("Don't ask in chats")
  await start.selectOption({ label: "Don't ask" })
  await page.getByTestId('ask-box').getByRole('button', { name: "Don't ask" }).click()
  await expect(start.locator('option:checked')).toHaveText("Don't ask")
  await expect(start.locator('option')).toHaveText(['Ask first', "Don't ask", "Don't ask for 24 hours", "Don't ask for 7 days"])
})

test('it uses every agent, team and project, so there is nothing to pick but whether it may edit files', async ({ page }) => {
  const calls = await openHub(page, { connections: { connections: [jason()] } })
  const edit = (await openDetail(page)).getByRole('switch', { name: 'Edit files' })
  await expect(edit).toHaveAttribute('aria-checked', 'false')
  await edit.click()
  await expect(edit).toHaveAttribute('aria-checked', 'true')
  expect(calls.connections.puts.map((put) => [put.id, put.body.allow])).toEqual([['hermes-jason', { ...jason().allow, max_permission: 'edits' }]])
})

test('an agent limited before the update says how far it reaches, and one click opens everything', async ({ page }) => {
  const narrow = { agents: ['codex'], teams: [], workspace_roots: [{ name: 'web-app', path: 'C:/src/web-app' }], max_permission: 'plan' }
  const calls = await openHub(page, { connections: { connections: [jason({ allow: narrow })], limits: { 'hermes-jason': { projects: [1, 5], agents: [1, 9], teams: [0, 1] } } } })
  const detail = await openDetail(page)
  await expect(detail.getByTestId('personal-agent-limits')).toContainText('1 of 5 projects · 1 of 9 agents · 0 of 1 team')
  await detail.getByTestId('personal-allow-all').click()
  await expect(detail.getByTestId('personal-agent-limits')).toHaveCount(0)
  expect(calls.connections.puts.map((put) => put.body.allow)).toEqual([{ ...narrow, all: true }])       // 다른 칸은 그대로다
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
  await expect(detail.locator('.settings-row-title')).toHaveText(['Before starting work', 'Edit files', 'Access'])          // 도구는 앱마다 켜지 않는다
  const edit = detail.getByRole('switch', { name: 'Edit files' })
  await expect(edit).toHaveAttribute('aria-checked', 'true')                            // 제 값이 없으면 앱들이 함께 지나는 연결의 값이다
  await edit.click()
  await expect(edit).toHaveAttribute('aria-checked', 'false')
  await detail.getByTestId('personal-allow-all').click()
  await expect(detail.getByTestId('personal-agent-limits')).toHaveCount(0)
  expect(state.asked.callers).toEqual([{ id: 'usr-grok', max_permission: 'plan' }, { id: 'usr-grok', allow_all: true }])

  await page.route('**/api/connect/pc-home/callers/*', (route) => route.fulfill({ status: 500, json: { detail: 'Disk is full' } }))
  await edit.click()
  await expect(detail.getByTestId('personal-agent-settings-error')).toContainText("Couldn't save the change")
  await expect(edit).toHaveAttribute('aria-checked', 'false')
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
    await detail.getByTestId('personal-agent-tools').click()
    const messages = page.getByTestId('personal-tools').getByTestId('personal-cap-messages')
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

test('a tool that reaches far asks before it is turned on, and turning it off does not', async ({ page }) => {
  const calls = await openHub(page, { connections: { connections: [jason()] } })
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
