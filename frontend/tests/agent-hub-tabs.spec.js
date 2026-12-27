// 레일의 주 탭은 Chat · Agent Hub · Routines · Workspace 이고, Skills 는 Studio 에 있다(D698).
// 옛 Team 탭은 Agent Hub 의 Agent Teams 구역, 옛 Memory 탭은 Settings › Memory, 옛 Apps 탭(D517)은 Agent Hub 의
// 에이전트 상세 › Apps 다. 옛 id(`org` · `apps` · `memory`)는 자리로 연다(lib/tabPlaces.js) — ⌘K 의 최근 항목이 끊기지 않는다. 로스터 · 상태는 스텁이고(agentsTab.js),
// Apps 기록은 apps-fixtures 의 스텁이며, 팀 하나만 API 로 만들어 cleanup.js 로 지운다. Run 은 누르지 않는다.
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { stubAgentsTab } from './agentsTab.js'
import { agentHubTab, openAgentTeams, routinesTab, teamAction } from './agentHub.js'
import { stubApps } from './apps-fixtures.js'
import { expectRosterLoaded, rail, railTabNames } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
// 홈에 카드로 서는 것은 특화 에이전트다(D769) - 기본 공급자는 Providers 에만 있다
const ROSTER = [
  { id: 'hub-claude', name: 'Hub Claude', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' }, agent_class: 'custom' },
  { id: 'hub-codex', name: 'Hub Codex', harness_id: 'codex', runtime: 'cli', engine: { command: 'codex' }, agent_class: 'custom' },
]
const team = (id) => ({
  meta: { id, name: `Hub team ${id}`, version: 1, status: 'draft', description: 'WP02 fixture — deleted by the spec' },
  graph: { nodes: [{ id: 'one', agent_ref: 'claude', role_prompt: 'answer', position: { x: 80, y: 120 } }],
    edges: [], parallel_groups: [], final_output: 'one' },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})

async function openDel(page) {
  await page.getByTestId('del-card').getByRole('button').first().click()
  await expect(page.getByTestId('del-detail')).toBeVisible()
}

async function stubDel(page) {
  // Del 카드는 서버의 목록이 Del 을 낼 때만 선다(D707 - 주인 라이선스가 없는 격리 뿌리는 빈 목록이다) - 이 시험은 그 목록을 흉내 낸다
  await page.route((url) => url.pathname === '/api/platform-agents', (route) => route.fulfill({ json: { agents: [{ id: 'del', name: 'Del' }] } }))
}

async function openPalette(page) {
  // 키 리스너는 첫 칠 뒤의 효과에서 걸린다 — 로스터를 읽은 뒤에 누른다(command-palette.spec.js 와 같은 기다림)
  await expectRosterLoaded(page)
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('palette')).toBeVisible()
}

test('the rail main tabs are Chat, Agent Hub, Routines and Workspace, and the old tabs are gone', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await page.goto('/')
  await expect(agentHubTab(page)).toBeVisible()                                  // 입구(AccessGate)가 앱을 그린 뒤에 센다
  // 레일에는 글자가 없다 - 탭의 이름은 `aria-label` 이고 숫자 표지(aria-hidden)는 이름에 섞이지 않는다
  // Inbox · Tasks 는 D660 부터 Chat 의 엔진 사이드바의 줄이다(그 전 D654 는 레일의 주 탭, 옛 자리는 Chat 기록 판 머리의 탭)
  // Workspace 는 아래 묶음의 끝, 계정 얼굴 바로 위다(D669)
  expect(await railTabNames(page)).toEqual(['Chat', 'Agent Hub', 'Routines', 'Workspace'])
  const nav = rail(page)
  for (const old of ['Team', 'Agents', 'Automations', 'Memory', 'Apps', 'Inbox', 'Tasks', 'Repository']) await expect(nav.getByRole('button', { name: old, exact: true })).toHaveCount(0)
  await routinesTab(page).click()
  await expect(page.getByTestId('automations-tab').getByRole('heading', { name: 'Routines', exact: true })).toBeVisible()
  await expect(routinesTab(page)).toHaveAttribute('aria-current', 'page')
})

test('Agent Hub shows the agents and, below them, Agent Teams; a team fills the hub until Back to Agent Hub', async ({ page, request }) => {
  const id = 'wp02hub_' + Math.random().toString(36).slice(2, 8)
  const mk = await request.post(`${API}/api/structures`, { data: team(id) })
  expect(mk.ok()).toBeTruthy()
  try {
    await stubAgentsTab(page, { roster: ROSTER })
    await page.goto('/')
    await openAgentTeams(page)
    await expect(agentHubTab(page)).toHaveAttribute('aria-current', 'page')
    const hub = page.getByTestId('agent-hub')
    await expect(hub.getByRole('heading', { name: 'Agent Hub', exact: true })).toBeVisible()
    const grid = page.getByTestId('agent-grid')
    await expect(grid.locator('.agent-card')).toHaveCount(ROSTER.length)
    const section = page.getByTestId('agent-teams-section')
    await expect(section.getByRole('heading', { name: /^Agent Teams\b/ }).first()).toBeVisible()
    // 구역은 에이전트 아래에 선다(한 페이지)
    const gridBox = await grid.boundingBox()
    const sectionBox = await section.boundingBox()
    expect(sectionBox.y).toBeGreaterThan(gridBox.y + gridBox.height - 1)
    await expect(section.getByTestId('team-row').filter({ hasText: `Hub team ${id}` })).toBeVisible()
    await teamAction(page, `Hub team ${id}`, 'Open')
    // 열린 팀은 Agent Hub 를 다 쓴다 — 에이전트 부분은 숨는다
    await expect(page.getByTestId('team-detail')).toBeVisible()
    await expect(grid).toBeHidden()
    await expect(hub.getByRole('heading', { name: 'Agent Hub', exact: true })).toBeHidden()
    await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
    await expect(page.getByTestId('team-detail')).toBeHidden()
    await expect(section).toBeInViewport()
    await expect(grid).toBeAttached()
    await expect(grid.locator('.agent-card')).toHaveCount(ROSTER.length)
  } finally { await removeTeam(request, id) }
})

test('an agent detail fills Agent Hub and hides Agent Teams until it goes back', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await stubDel(page)
  await page.goto('/')
  await openAgentTeams(page)
  const section = page.getByTestId('agent-teams-section')
  await openDel(page)
  await expect(section).toBeHidden()
  await page.getByTestId('del-detail').getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  await expect(page.getByTestId('del-detail')).toHaveCount(0)
  await expect(section).toBeVisible()
})

test('Agent Hub and Agent Teams return to the lists and reopening the team restores its draft', async ({ page, request }) => {
  const id = 'wp02nav_' + Math.random().toString(36).slice(2, 8)
  const mk = await request.post(`${API}/api/structures`, { data: team(id) })
  expect(mk.ok()).toBeTruthy()
  try {
    await stubAgentsTab(page, { roster: [...ROSTER, { ...ROSTER[0], id: 'claude', name: 'Claude Code' }] })
    await page.goto('/')
    await expectRosterLoaded(page)          // goto 바로 뒤에 - 팀을 연 뒤에는 첫 로스터 읽기가 최근 요청 100개 밖으로 밀린다(frame.js). 아래 팔레트가 이 기다림을 다시 쓴다
    await openAgentTeams(page)
    await teamAction(page, `Hub team ${id}`, 'Open')
    const detail = page.getByTestId('team-detail')
    await expect(detail).toBeVisible()
    // Run 시트의 초안을 남겨 TeamDetail 의 로컬 상태도 함께 보존하는지 잰다. 실행 요청은 보내지 않는다.
    await detail.getByRole('button', { name: 'Run with team', exact: true }).click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByRole('textbox', { name: 'Task', exact: true }).fill('Keep this navigation draft')
    await sheet.getByRole('button', { name: 'Cancel', exact: true }).click()
    // 명시 목적지는 관리 목록을 드러낸다 - 옛 입구였던 Chat 의 에이전트 고르기 `Manage agents` 는 그 화면과 함께 걷었고(D654) 팔레트의 Agent Hub 가 같은 길이다
    await page.locator('aside nav').getByRole('button', { name: 'Chat', exact: true }).click()
    await openPalette(page)
    await page.getByTestId('palette-input').fill('Agent Hub')
    await page.locator('[data-testid="palette-item"][data-item-id="tab:agents"]').first().click()
    await expect(page.getByTestId('agent-grid')).toBeVisible()
    await expect(page.getByTestId('team-row').filter({ hasText: `Hub team ${id}` })).toBeVisible()
    await expect(detail).toBeHidden()
    await openPalette(page)
    await page.getByTestId('palette-input').fill('Agent Teams')
    await page.locator('[data-testid="palette-item"][data-item-id="tab:org"]').first().click()
    await expect(page.getByTestId('agent-teams-section')).toBeInViewport()
    await expect(detail).toBeHidden()
    await teamAction(page, `Hub team ${id}`, 'Open')
    await expect(detail).toBeVisible()
    await expect(page.getByTestId('agent-grid')).toBeHidden()
    await detail.getByRole('button', { name: 'Run with team', exact: true }).click()
    await expect(sheet.getByRole('textbox', { name: 'Task', exact: true })).toHaveValue('Keep this navigation draft')
    await sheet.getByRole('button', { name: 'Cancel', exact: true }).click()
    // 다른 탭에서 레일로 돌아오면 홈이다(D746 - 옛 규칙은 연 상세를 유지했다). 숨긴 채 남은 스쿼드 화면의 초안은 그대로이고, 팔레트의 Agent Hub 목적지도 관리 목록을 연다.
    await page.locator('aside nav').getByRole('button', { name: 'Chat', exact: true }).click()
    await agentHubTab(page).click()
    await expect(page.getByTestId('agent-grid')).toBeVisible()
    await expect(detail).toBeHidden()
    await openPalette(page)
    await page.getByTestId('palette-input').fill('Agent Hub')
    await page.locator('[data-testid="palette-item"][data-item-id="tab:agents"]').first().click()
    await expect(page.getByTestId('agent-grid')).toBeVisible()
    await teamAction(page, `Hub team ${id}`, 'Run')
    await expect(sheet.getByRole('textbox', { name: 'Task', exact: true })).toHaveValue('Keep this navigation draft')
    await sheet.getByRole('button', { name: 'Cancel', exact: true }).click()
  } finally { await removeTeam(request, id) }
})

test('⌘K places: Agent Teams opens that section (even from an agent detail) and Memory opens Settings › Memory', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await stubDel(page)
  await page.goto('/')
  await expectRosterLoaded(page)          // goto 바로 뒤에 - 상세를 연 뒤에는 첫 로스터 읽기가 최근 요청 100개 밖으로 밀린다(frame.js)
  await agentHubTab(page).click()
  await openDel(page)
  await openPalette(page)
  await page.getByTestId('palette-input').fill('Agent Teams')
  const teams = page.locator('[data-testid="palette-item"][data-item-id="tab:org"]')
  await expect(teams).toContainText('Agent Teams')
  await expect(teams).toHaveAttribute('data-kind', 'tab')
  await teams.click()
  await expect(page.getByTestId('del-detail')).toHaveCount(0)                  // 에이전트 상세는 목록으로 돌아갔다
  await expect(page.getByTestId('agent-teams-section')).toBeInViewport()
  await expect(agentHubTab(page)).toHaveAttribute('aria-current', 'page')
  await openPalette(page)
  await page.getByTestId('palette-input').fill('Memory')
  await page.locator('[data-testid="palette-item"][data-item-id="tab:memory"]').click()
  const settings = page.getByRole('dialog', { name: 'Settings' })
  await expect(settings.getByTestId('settings-memory')).toBeInViewport()
  await expect(settings.getByTestId('settings-memory-browser')).toBeVisible()
  await expect(agentHubTab(page)).not.toHaveAttribute('aria-current', 'page')  // Settings 가 레일에서 현재 자리다.
})

test('saved ⌘K recents from the old Team, Apps and Memory tabs still open their places', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await page.addInitScript(() => { try { localStorage.setItem('nabla.palette.recent', JSON.stringify(['tab:org', 'tab:apps', 'tab:memory'])) } catch { /* 저장소가 없어도 돈다 */ } })
  await page.goto('/')
  await openPalette(page)
  const groups = page.getByTestId('palette-group')
  await expect(groups.first()).toHaveAttribute('data-group', 'recent')
  const items = page.getByTestId('palette-item')
  await expect(items.nth(0)).toHaveAttribute('data-item-id', 'tab:org')
  await expect(items.nth(0)).toContainText('Agent Teams')
  await expect(items.nth(1)).toHaveAttribute('data-item-id', 'tab:apps')
  await expect(items.nth(1)).toContainText('Apps')
  await expect(items.nth(2)).toHaveAttribute('data-item-id', 'tab:memory')
  await expect(items.nth(2)).toContainText('Memory')
  await items.nth(0).click()
  await expect(page.getByTestId('agent-teams-section')).toBeInViewport()
  await openPalette(page)
  await page.locator('[data-testid="palette-item"][data-item-id="tab:memory"]').first().click()   // Recent 의 것 — Go to 에도 같은 항목이 있다
  await expect(page.getByRole('dialog', { name: 'Settings' }).getByTestId('settings-memory')).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Settings' })).toHaveCount(0)
  // 옛 Apps 탭의 최근 항목은 연 상세가 없으면 첫 에이전트의 상세를 연다 - 앱은 에이전트 상세의 MCP & plugins 에서 잇는다
  await openPalette(page)
  await page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]').first().click()
  await expect(agentHubTab(page)).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('agent-detail-header').locator('h1')).toHaveText('Hub Claude')
})

test('⌘K Apps, the old Apps tab, opens the apps window: an open agent detail stays open, and without one the first agent opens there', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await stubApps(page, { agents: ROSTER.map((a) => ({ id: a.id, name: a.name, reachable: true, warnings: [] })) })
  await stubDel(page)
  await page.goto('/')
  await expectRosterLoaded(page)          // goto 바로 뒤에 - 상세를 연 뒤에는 첫 로스터 읽기가 최근 요청 100개 밖으로 밀린다(frame.js)
  await agentHubTab(page).click()
  const heading = page.getByTestId('agent-detail-header').locator('h1')
  const list = page.getByTestId('agent-apps-view')
  // 연 상세는 닫지 않는다 - 그 위에 앱 창이 열린다
  await page.getByTestId('agent-open-hub-codex').click()
  await expect(heading).toHaveText('Hub Codex')
  await expect(list).toHaveCount(0)
  await openPalette(page)
  await page.getByTestId('palette-input').fill('Apps')
  const apps = page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]').first()
  await expect(apps).toHaveAttribute('data-kind', 'tab')
  await expect(apps).toContainText('In Agent Hub')
  await apps.click()
  await expect(heading).toHaveText('Hub Codex')
  await expect(list).toContainText('No apps yet')

  // 다른 탭에서 불러도 같다 - 열린 상세는 닫히지 않는다
  await page.keyboard.press('Escape')
  await expect(list).toHaveCount(0)
  await page.locator('aside nav').getByRole('button', { name: 'Chat', exact: true }).click()
  await openPalette(page)
  await page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]').first().click()
  await expect(agentHubTab(page)).toHaveAttribute('aria-current', 'page')
  await expect(heading).toHaveText('Hub Codex')
  await expect(list).toBeVisible()

  // 연 상세가 없으면(홈) 첫 에이전트를 열고, 방금 선 그 상세가 청을 받아 앱 창을 연다
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).first().click()
  await expect(page.getByTestId('agent-grid')).toBeVisible()
  await openPalette(page)
  await page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]').first().click()
  await expect(heading).toHaveText('Hub Claude')
  await expect(list).toBeVisible()

  // Del 상세에는 앱 창이 없다 - 첫 에이전트의 상세를 연다
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).first().click()
  await openDel(page)
  await openPalette(page)
  await page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]').first().click()
  await expect(page.getByTestId('del-detail')).toHaveCount(0)
  await expect(heading).toHaveText('Hub Claude')
})

// 특화 에이전트가 하나도 없는 PC(갓 깐 Nabla)에서도 Apps 는 갈 곳이 있다 - 홈에 카드가 없는 기본 공급자의 상세를 연다
test('⌘K Apps opens the first specialized agent, and the first provider when there is none', async ({ page }) => {
  const providers = [
    { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' }, agent_class: 'base' },
    { id: 'codex', name: 'Codex', harness_id: 'codex', runtime: 'cli', engine: { command: 'codex' }, agent_class: 'base' },
  ]
  const roster = [...providers]
  await stubAgentsTab(page, { roster })
  await stubApps(page, { agents: [...providers, ROSTER[0]].map((a) => ({ id: a.id, name: a.name, reachable: true, warnings: [] })) })
  await page.goto('/')
  await expectRosterLoaded(page)
  await agentHubTab(page).click()
  await expect(page.locator('.agent-card')).toHaveCount(0)
  const heading = page.getByTestId('agent-detail-header').locator('h1')
  const openApps = async () => {
    await openPalette(page)
    await page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]').first().click()
  }
  await openApps()
  await expect(heading).toHaveText('Claude Code')
  await expect(page.getByTestId('agent-apps-view')).toBeVisible()

  roster.push(ROSTER[0])                                                          // 로스터의 끝에 서도 특화 에이전트가 먼저다
  await page.reload()
  await openApps()
  await expect(heading).toHaveText('Hub Claude')
  await expect(page.getByTestId('agent-apps-view')).toBeVisible()
})

test('⌘K Apps keeps an open personal agent page and goes to the apps it asked for', async ({ page }) => {
  const asked = { id: 'apr_1', agent_id: 'codex', app: 'github', state: 'pending', origin: { kind: 'connection', connection_id: 'hermes-jason' }, requested_by: 'connection:hermes-jason' }
  await page.route('**/api/apps/requests*', (route) => route.fulfill({ json: { requests: [asked] } }))
  await stubAgentsTab(page, { roster: ROSTER,
    personalAgents: [{ id: 'jason', name: 'Jason', service: 'hermes', connection: 'hermes-jason', status: 'active', max_permission: 'edits' }] })
  await page.goto('/')
  await expectRosterLoaded(page)
  await agentHubTab(page).click()
  await page.locator('[data-testid="personal-agent-card"][data-personal-agent="hermes-jason"] [data-list-row-trigger]').click()
  const detail = page.getByTestId('personal-agent-detail')
  const apps = detail.getByTestId('personal-agent-apps-requests')
  await expect(detail.locator('h1')).toHaveText('Jason')
  await expect(apps).toBeVisible()
  await openPalette(page)
  await page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]').first().click()
  await expect(detail.locator('h1')).toHaveText('Jason')
  await expect(apps).toBeInViewport()
})
