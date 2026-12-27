// 공개판(MCP 처리 코드가 없는 설치, D663)의 화면 - 서버가 `GET /api/settings` 의 `features.mcp` 를 false 로 알리면 MCP · Apps · Personal agents 의 자리가 서지 않는다:
// Agent Hub 의 Personal Agents 구역, 에이전트 상세의 Apps 줄, Settings 의 Agent access 절(Personal agent wake 가 든 절, D670). 그 칸이 없거나 true 면(dev · 공식 앱)
// 그대로 선다. 로스터 · 상태 · 개요 · 연결은 스텁이다(`agentsTab.js`) - 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다. `/api/settings` 는 실제 서버의 답에 칸 하나만 바꾼다.
import { test, expect } from './nablaTest.js'
import { stubAgentsTab } from './agentsTab.js'
import { openAgentHub } from './agentHub.js'
import { CONNECTIONS } from './agentHubFixtures.js'
import { expectRosterLoaded, railItem } from './frame.js'

const ROSTER = [
  { id: 'hub-claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } },
]
const READY = { installed: true, logged_in: true, key: 'not_needed', login_available: true, readiness: { state: 'ready', reason: 'Signed in' } }

/** 실제 서버의 설정 답에 `features` 만 바꿔 싣는다 - null 이면 그 칸을 뺀다(옛 서버). */
async function features(page, value) {
  const asked = []
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    asked.push(route.request().url())
    let body
    try {
      body = await (await route.fetch()).json()
    } catch {
      return route.abort().catch(() => {})            // 시험이 끝난 뒤 늦게 온 읽기 - 답할 곳이 없다
    }
    if (value === null) delete body.features
    else body.features = value
    return route.fulfill({ json: body }).catch(() => {})
  })
  return asked
}

async function openHub(page, value) {
  await page.setViewportSize({ width: 1400, height: 900 })
  const calls = await stubAgentsTab(page, { roster: ROSTER, statuses: { 'hub-claude': READY }, personalAgents: [], connections: CONNECTIONS })
  const asked = await features(page, value)
  await page.goto('/')
  await openAgentHub(page)
  await expect(page.locator('.agent-card')).toHaveCount(ROSTER.length)
  await expect.poll(() => asked.length).toBeGreaterThan(0)
  return calls
}

/** 에이전트 상세를 연다 - 옛 보기 줄(Overview · Apps · …)은 없고 앱은 몸통의 Apps 줄이다(D699). */
async function openDetail(page) {
  await page.locator('.agent-card[data-agent-id="hub-claude"] button').first().click()
  await expect(page.getByTestId('agent-detail-header').locator('h1')).toHaveText('Claude Code')
  await expect(page.getByTestId('agent-equipment')).toContainText('Skills')            // 몸통이 섰다 - Apps 줄이 없는 것을 그 뒤에 본다
}

test('without MCP the hub has no Personal Agents section and an agent has no Apps', async ({ page }) => {
  await openHub(page, { mcp: false })
  await expect(page.getByTestId('personal-agents')).toHaveCount(0)
  await openDetail(page)
  await expect(page.getByTestId('agent-apps-bar')).toHaveCount(0)
})

for (const [label, value] of [['with MCP', { mcp: true }], ['on a server that does not say', null]]) {
  test(`${label} the hub keeps Personal Agents and an agent has its Apps`, async ({ page }) => {
    await openHub(page, value)
    await expect(page.getByTestId('personal-agents')).toBeVisible()
    await openDetail(page)
    await expect(page.getByTestId('agent-apps-bar')).toBeVisible()
  })
}

// Settings 칸(D670) - Personal agent wake 는 Agent access 절에 있다. MCP 가 없는 판에도 그 절은 선다(연결 열쇠 · 에이전트 신원 - 세 번째 독립 검토 3) -
// MCP 몫(개인 에이전트 깨우기 · 원격 MCP)만 절 안에서 숨는다
async function openSettings(page) {
  await page.goto('/')
  await railItem(page, 'Settings').click()                          // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const settings = page.getByTestId('settings')
  await expect(settings).toBeVisible()
  return settings
}

test('without MCP Settings keeps Agent access for connection keys and hides Personal agent wake', async ({ page }) => {
  await features(page, { mcp: false })
  await openSettings(page)
  await page.getByTestId('settings-nav-agent-access').click()
  const section = page.getByTestId('settings-section-agent-access')
  await expect(section.getByTestId('connection-keys')).toBeVisible()
  await expect(page.getByTestId('pa-wake-settings')).toHaveCount(0)
  await expect(page.getByTestId('settings-remote-mcp')).toHaveCount(0)
  await expect(page.getByText('Personal agent wake', { exact: true })).toHaveCount(0)
})

test('with MCP Settings keeps the Personal agent wake section', async ({ page }) => {
  await features(page, { mcp: true })
  await page.goto('/#settings/agent-access')
  const settings = page.getByTestId('settings')
  await expect(settings).toBeVisible()
  await expect(settings.getByTestId('settings-section-agent-access').getByTestId('pa-wake-settings')).toBeVisible()
})

/** 팔레트의 탭 항목 - 이름과 설명(`desc`)을 같이 읽는다. */
async function paletteTabs(page) {
  await expectRosterLoaded(page)          // 키 리스너는 첫 칠 뒤의 효과에서 걸린다(command-palette.spec.js 와 같은 기다림)
  await page.keyboard.press('Control+k')
  await expect(page.getByTestId('palette')).toBeVisible()
  const tabs = page.locator('[data-testid="palette-item"][data-kind="tab"]')
  await expect(tabs.first()).toBeVisible()
  return tabs
}

test('without MCP the palette has no Apps entry and keeps the owner copy for Memory and Tasks', async ({ page }) => {
  const asked = await features(page, { mcp: false })
  await page.goto('/')
  await expect.poll(() => asked.length).toBeGreaterThan(0)
  const tabs = await paletteTabs(page)
  await expect(tabs.filter({ hasText: 'Apps' })).toHaveCount(0)
  // 공개판의 주인 팔레트는 멤버 글(team memory · organization's tasks)로 바뀌지 않는다 - 주인의 표에서 Apps 만 뺀 것이다
  await expect(page.locator('[data-testid="palette-item"][data-item-id="tab:memory"]')).toContainText('In Settings — view, search and delete stored memories')
  await expect(tabs.filter({ hasText: 'team memory' })).toHaveCount(0)
  await expect(tabs.filter({ hasText: "organization's tasks" })).toHaveCount(0)
})

test('with MCP the palette keeps its Apps entry', async ({ page }) => {
  const asked = await features(page, { mcp: true })
  await page.goto('/')
  await expect.poll(() => asked.length).toBeGreaterThan(0)
  const tabs = await paletteTabs(page)
  await expect(page.locator('[data-testid="palette-item"][data-item-id="tab:apps"]')).toHaveCount(1)
  await expect(page.locator('[data-testid="palette-item"][data-item-id="tab:memory"]')).toContainText('In Settings — view, search and delete stored memories')
  await expect(tabs.filter({ hasText: 'team memory' })).toHaveCount(0)
})
