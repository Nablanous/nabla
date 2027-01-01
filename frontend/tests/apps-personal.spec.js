// Agent Hub › Personal Agents 의 앱 연결 요청(agent-apps-gallery PRD O3 · §3.2 · §5.1, D634) - 개인 에이전트(Grok Bot · dot · Muse · Jason)는 Nabla 밖에서 돌아 앱을 쓰지 않고,
// 다른 에이전트를 위해 앱 연결을 **요청**만 한다. 그 요청은 MCP 봇 창(클라우드 셋)과 개인 에이전트의 상세에 있을 때만 목록으로 선다.
// 옛 읽기 전용 Apps 창(`This agent runs outside Nabla` · 꺼진 `Add apps`)은 걷었다. 요청의 낸 쪽은 연결 id(`origin` · `requested_by`)로 맞춘다 - 요청 기록의 `agent_id` 는 대상이다.
// 연결 · 개인 에이전트 개요는 agentsTab 의 스텁이고 `/api/apps/**` 는 apps-fixtures 의 스텁이다 - 실제 연결 · 열쇠 · 키링 · 앱은 건드리지 않는다.
import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { CONNECTIONS, JASON, ROSTER, STATUSES, stubTeams } from './agentHubFixtures.js'
import { stubApps, writes } from './apps-fixtures.js'

const via = (connection) => ({ origin: { kind: 'connection', connection_id: connection }, requested_by: `connection:${connection}` })
const REQUESTS = [
  { id: 'apr_1', agent_id: 'claude', app: 'github', state: 'pending', ...via('dot') },                                                          // dot -> Claude
  { id: 'apr_2', agent_id: 'hermes', app: 'linear', state: 'approved', ...via('dot') },                                                        // dot -> Hermes
  { id: 'apr_3', agent_id: 'codex', app: 'notion', state: 'pending', ...via('grok-bot') },                                                     // Grok Bot -> Codex
  { id: 'apr_4', agent_id: 'kimi', app: 'supabase', state: 'denied', ...via('hermes-jason') },                                                 // Jason -> Kimi
  { id: 'apr_5', agent_id: 'claude', app: 'slack', state: 'pending', origin: { kind: 'apps_tab' } },                                           // 사람이 Apps 탭에서 - 개인 에이전트의 것이 아니다
  { id: 'apr_6', agent_id: 'codex', app: 'github', state: 'pending', origin: { kind: 'chat', chat_id: 'chat_1' }, requested_by: 'agent:claude' },   // 로스터 에이전트가 냈다
  { id: 'apr_7', agent_id: 'dot', app: 'github', state: 'pending', origin: { kind: 'chat', chat_id: 'chat_2' }, requested_by: 'agent:claude' },     // 대상이 dot 이라는 글일 뿐 dot 이 낸 것이 아니다
]
const SCOUT = { id: 'scout', name: 'Scout', service: 'claude-scheduled', connection: 'scout', status: 'active', max_permission: 'plan', last_report_at: null, registered: true }

// `requests` 가 null 이면 요청 라우트가 없는 판이다.
async function openHub(page, { personal = [], requests = REQUESTS } = {}) {
  await page.setViewportSize({ width: 1400, height: 1000 })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES, personalAgents: personal, connections: CONNECTIONS })
  await stubTeams(page, [])
  const state = await stubApps(page, { requests })
  await openAgents(page)
  await expect(page.getByTestId('agents-heading')).toBeVisible()
  await expect(page.locator('.agent-card')).toHaveCount(ROSTER.length)
  await expect(page.getByTestId('personal-agents').getByTestId('personal-agent-card').first()).toBeVisible()
  return state
}
const cardOf = (page, connection) => page.locator(`[data-testid="personal-agent-card"][data-personal-agent="${connection}"]`)
const botWindow = (page) => page.getByTestId('personal-connect')
const list = (scope) => scope.getByTestId('personal-agent-apps-requests')
const titles = (scope) => scope.getByTestId('personal-agent-apps-requests-title')
const states = (scope) => scope.getByTestId('personal-agent-apps-requests-state')
const requestReads = (state) => state.calls.filter((c) => c.method === 'GET' && c.path === '/api/apps/requests').length
async function openDetailApps(page, connection) {
  await cardOf(page, connection).click()
  const detail = page.getByTestId('personal-agent-detail')
  await expect(detail).toBeVisible()
  return detail.getByTestId('personal-agent-apps-view')
}

test('the dot window lists exactly the requests dot made, with their targets, and has no Add apps or reason text', async ({ page }) => {
  const state = await openHub(page)
  await cardOf(page, 'dot').click()
  const win = botWindow(page)
  await expect(win.getByRole('heading', { name: 'Requests from this agent' })).toBeVisible()
  // dot 이 낸 둘이다 - 대상은 Claude Code 와 Hermes(이름은 Apps 의 에이전트 목록에서)
  await expect(win.getByTestId('personal-agent-apps-requests-row')).toHaveCount(2)
  await expect(titles(win)).toHaveText(['GitHub for Claude Code', 'Linear for Hermes'])
  await expect(states(win)).toHaveText(['Waiting for you', 'Approved'])
  // 다른 연결이 낸 요청(Notion · Supabase) · 사람의 요청(Slack) · 에이전트가 낸 요청 · 대상 id 가 dot 인 글은 dot 의 요청이 아니다
  for (const other of ['Notion', 'Supabase', 'Slack']) await expect(win).not.toContainText(other)
  await expect(win.getByRole('button', { name: 'Add apps' })).toHaveCount(0)
  await expect(win).not.toContainText('This agent runs outside Nabla')
  await expect(win.getByRole('button', { name: /sign in/i })).toHaveCount(0)
  expect(writes(state)).toEqual([])                                                    // 읽기뿐이다
})

test('Grok Bot shows only its own request, and Muse, which asked for nothing, has no requests list at all', async ({ page }) => {
  await openHub(page)
  await cardOf(page, 'grok-bot').click()
  await expect(titles(botWindow(page))).toHaveText(['Notion for Codex'])
  await expect(states(botWindow(page))).toHaveText(['Waiting for you'])
  await expect(botWindow(page)).not.toContainText('GitHub')                             // dot 의 요청이 섞이지 않는다
  await page.keyboard.press('Escape')
  await cardOf(page, 'muse').click()
  await expect(botWindow(page)).toBeVisible()
  await expect(list(botWindow(page))).toHaveCount(0)                                   // 빈 상태 문구도 없다 - 요청이 있을 때만 선다
})

test('the page of a harness agent lists the requests it made, and has no such group when there are none', async ({ page }) => {
  await openHub(page, { personal: [JASON, SCOUT] })
  let apps = await openDetailApps(page, 'hermes-jason')
  await expect(titles(apps)).toHaveText(['Supabase for Kimi'])
  await expect(states(apps)).toHaveText(['Denied'])
  await page.getByTestId('personal-agent-detail').getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  apps = await openDetailApps(page, 'scout')
  await expect(page.getByTestId('personal-agent-detail')).toHaveAttribute('data-personal-agent', 'scout')
  await expect(list(apps)).toHaveCount(0)
})

test('without a requests route neither the bot window nor the page has a list or an error', async ({ page }) => {
  const state = await openHub(page, { personal: [JASON], requests: null })
  await cardOf(page, 'dot').click()
  await expect(botWindow(page)).toBeVisible()                                           // 창은 누를 때 읽는다(D927) - 레일도 같은 요청을 읽어 읽은 수만으로는 창이 섰는지 모른다
  await expect.poll(() => requestReads(state)).toBeGreaterThan(0)
  await expect(list(botWindow(page))).toHaveCount(0)
  await page.keyboard.press('Escape')
  const apps = await openDetailApps(page, 'hermes-jason')
  await expect(list(apps)).toHaveCount(0)
  await expect(apps.getByTestId('personal-agent-apps-requests-error')).toHaveCount(0)
})

test('a requests read that fails says so with Try again in the bot window, and Try again recovers', async ({ page }) => {
  const state = await openHub(page)
  state.fail('GET', '^/api/apps/requests$', 500, 'boom')
  await cardOf(page, 'dot').click()
  const win = botWindow(page)
  await expect(win.getByTestId('personal-agent-apps-requests-error')).toContainText("Couldn't load the requests")
  await expect(win.getByTestId('personal-agent-apps-requests-row')).toHaveCount(0)    // 읽지 못한 것을 "요청이 없다" 로 말하지 않는다
  let release
  const gate = new Promise((resolve) => { release = resolve })
  await page.route('**/api/apps/requests', async (route) => { await gate; await route.fallback() })
  const retry = win.getByTestId('personal-agent-apps-requests-retry')
  await retry.click()
  await expect(retry).toHaveAttribute('aria-busy', 'true')
  await expect(retry).toBeFocused()
  release()
  await expect(titles(win)).toHaveText(['GitHub for Claude Code', 'Linear for Hermes'])
  await expect(win.getByTestId('personal-agent-apps-requests-error')).toHaveCount(0)
  expect(requestReads(state)).toBeGreaterThanOrEqual(2)
})

test('while the requests are being read the bot window shows no skeleton, then the rows', async ({ page }) => {
  await openHub(page)
  let release
  const gate = new Promise((resolve) => { release = resolve })
  await page.route('**/api/apps/requests', async (route) => { await gate; await route.fallback() })
  await cardOf(page, 'dot').click()
  const win = botWindow(page)
  await expect(win.getByTestId('connect-primary-action')).toBeVisible()
  await expect(win.getByTestId('personal-agent-apps-requests-loading')).toHaveCount(0)   // 봇 창은 읽는 동안 비워 둔다(요청이 있을 때만 선다)
  release()
  await expect(titles(win)).toHaveText(['GitHub for Claude Code', 'Linear for Hermes'])
})

test('a target the Apps list does not know, and an app outside the catalog, show by their ids', async ({ page }) => {
  const requests = [{ id: 'apr_1', agent_id: 'ghost', app: 'custom-wiki', state: 'odd_state', ...via('muse') }]
  await openHub(page, { requests })
  await cardOf(page, 'muse').click()
  await expect(titles(botWindow(page))).toHaveText(['custom-wiki for ghost'])
  await expect(states(botWindow(page))).toHaveText(['Odd state'])
})
