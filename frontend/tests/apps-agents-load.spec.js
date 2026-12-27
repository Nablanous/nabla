// 에이전트 상세의 Apps 줄 · 앱 창 · Custom MCP 창이 에이전트 목록의 읽기 상태를 그대로 말하는가 - 읽는 중이면 뼈대, 못 읽었으면 오류와 `Try again`, 다시 읽기가 실패했으면 이미 읽은
// 목록을 남긴 채 낡았을 수 있다는 한 줄. 목록을 읽지 못한 것을 "이 에이전트에는 Apps 가 없다" · "등록된 에이전트가 없다" 로 말하지 않는다(PR #217 리뷰의 P2 를 D517 의 화면에 옮겼다).
// `/api/apps/**` 는 apps-fixtures 의 스텁이 답한다 - `state.fail` 은 다음 요청 하나만 실패시키고 `state.holdAgents` 는 약속이 풀릴 때까지 읽기를 붙든다.
// 격리 mock 인스턴스에서만 돈다(상주 :5173 · :8000 금지). 키링 · 실제 앱 · 실모델은 부르지 않는다.
import { test, expect } from './nablaTest.js'
import { connectedRow, conn, AGENTS, openAgentApps, pick, stubApps } from './apps-fixtures.js'

const agentReads = (state) => state.calls.filter((c) => c.method === 'GET' && c.path === '/api/apps/agents')
const railButton = (page, name) => page.locator('aside').getByRole('button', { name, exact: true })
const withGithub = () => [{ ...AGENTS[0], connections: [conn('github')] }, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a))

test('a failed agents read (HTTP 500) is one red line with Try again on the agent page, and the apps show once it is read', async ({ page }) => {
  const agents = [{ ...AGENTS[0], connections: [conn('github'), conn('linear', { state: 'sign_in_needed' })] }, ...AGENTS.slice(1)]
  const state = await stubApps(page, { agents })
  for (let i = 0; i < 2; i += 1) state.fail('GET', '^/api/apps/agents$', 500, 'boom')   // 줄이 한 번, appConnections 가 한 번 읽는다
  await openAgentApps(page, 'claude', { shown: false })
  const bar = page.getByTestId('agent-apps-bar')
  await expect(bar.getByTestId('agent-apps-unread')).toContainText("Couldn't load apps")
  await expect(bar).not.toContainText('boom')

  // 앞의 두 읽기가 한 요청으로 합쳐졌으면 첫 누름도 실패한다
  await expect(async () => {
    await bar.getByTestId('agent-apps-unread-retry').click({ timeout: 2000 })
    await expect(bar.locator('[data-app]')).toHaveCount(2, { timeout: 2000 })
  }).toPass()
  await expect(bar.locator('[data-app="github"]')).toHaveAccessibleName('GitHub')
  await expect(bar.locator('[data-app="linear"]')).toHaveAccessibleName('Linear, Sign-in needed')
  await bar.getByTestId('agent-apps-toggle').click()
  await expect(connectedRow(page, 'claude', 'linear')).toBeVisible()
})

test('while the agents are still being read the window shows a loading status, and its menu and search wait for the list', async ({ page }) => {
  const state = await stubApps(page)
  let release
  state.holdAgents = new Promise((resolve) => { release = resolve })
  await openAgentApps(page, 'claude', { all: false })
  const view = page.getByTestId('agent-apps-view')
  await expect(view.getByRole('status').filter({ hasText: 'Loading apps' })).toBeVisible()
  await expect(view.getByTestId('agent-apps-menu')).toHaveCount(0)
  await expect(view.getByTestId('agent-apps-search')).toHaveCount(0)
  release()
  await pick(page, 'agent-apps-menu', 'agent-apps-all')
  await expect(page.getByTestId('agent-app-connect-github')).toBeEnabled()
  await expect(view.getByTestId('agent-apps-search')).toBeVisible()
})

test('a list read earlier stays on screen under a red line when a later read fails - in the apps window and in the Custom MCP window', async ({ page }) => {
  const state = await stubApps(page, { agents: withGithub() })
  await openAgentApps(page, 'claude')
  await expect(connectedRow(page, 'claude', 'github')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agent-apps')).toHaveCount(0)

  // 다른 탭에 갔다 오면 Agent Hub 는 홈이다(D746). 그 에이전트를 다시 열면 Apps 줄이, 창을 열면 창이 목록을 다시 읽는다 - 그 읽기가 실패한다
  await railButton(page, /^Workspace/).click()
  await railButton(page, /^Agent Hub/).click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  for (let i = 0; i < 2; i += 1) state.fail('GET', '^/api/apps/agents$', 500, 'boom')
  await page.locator('.agent-card[data-agent-id="claude"] button').first().click()
  await page.getByTestId('agent-apps-toggle').click()
  const view = page.getByTestId('agent-apps')
  await expect(view.getByTestId('agent-apps-stale')).toContainText("Couldn't refresh this agent's apps")
  await expect(connectedRow(page, 'claude', 'github')).toBeVisible()
  await expect(view.getByTestId('agent-apps-error')).toHaveCount(0)

  // Custom MCP 창의 `Agent` 구역도 같은 한 줄을 단다(창이 뷰의 한 줄을 가린다) - 읽은 기록대로 그 에이전트에 더할 수 있다
  await pick(page, 'agent-apps-menu', 'agent-apps-custom')
  const form = page.getByTestId('custom-mcp-form')
  await expect(form.getByTestId('custom-agent-stale')).toContainText('This may be out of date')
  await expect(form.getByTestId('custom-agent-row')).toHaveAttribute('data-status', 'ready')
  await form.getByTestId('custom-agent-retry').click()
  await expect(form.getByTestId('custom-agent-stale')).toHaveCount(0)
  await expect(view.getByTestId('agent-apps-stale')).toHaveCount(0)
  await form.getByRole('button', { name: 'Cancel' }).click()
})

test('the Apps row keeps icons and shows May be out of date with Retry when a read fails', async ({ page }) => {
  const agents = [{ ...AGENTS[0], connections: [conn('github'), conn('linear', { state: 'sign_in_needed' })] }, ...AGENTS.slice(1)]
  const state = await stubApps(page, { agents })
  for (let i = 0; i < 2; i += 1) state.fail('GET', '^/api/apps/agents$', 500, 'boom')
  for (let i = 0; i < 3; i += 1) state.fail('GET', '^/api/apps/catalog$', 500, 'boom')
  await openAgentApps(page, 'claude', { shown: false })
  const bar = page.getByTestId('agent-apps-bar')
  await expect(async () => {
    await bar.getByTestId('agent-apps-unread-retry').click({ timeout: 2000 })
    await expect(bar.locator('[data-app="github"]')).toBeVisible({ timeout: 2000 })
  }).toPass()

  // 앱이 보여도 실패한 읽기는 말한다 - Retry 는 실패한 읽기만 다시 한다
  const outdated = bar.getByTestId('agent-apps-outdated')
  await expect(outdated).toContainText('May be out of date')
  const reads = agentReads(state).length
  await expect(async () => {
    await outdated.getByRole('button', { name: 'Retry' }).click({ timeout: 2000 })
    await expect(outdated).toHaveCount(0, { timeout: 2000 })
  }).toPass()
  expect(agentReads(state)).toHaveLength(reads)
  await expect(bar.locator('[data-app="github"]')).toHaveAccessibleName('GitHub')
  await expect(bar.locator('[data-app="linear"]')).toHaveAccessibleName('Linear, Sign-in needed')

  // 다른 탭에 갔다 오면 Agent Hub 는 홈이다(D746) - 그 에이전트를 다시 열면 Apps 줄이 목록을 다시 읽고, 그 읽기가 실패한다
  await railButton(page, /^Workspace/).click()
  await expect(bar).toBeHidden()
  await railButton(page, /^Agent Hub/).click()
  await expect(page.getByTestId('agent-hub-overview')).toBeVisible()
  state.fail('GET', '^/api/apps/agents$', 500, 'boom')
  await page.locator('.agent-card[data-agent-id="claude"] button').first().click()
  await expect(outdated).toContainText('May be out of date')
  await expect(bar.locator('[data-app="github"]')).toBeVisible()
  await outdated.getByRole('button', { name: 'Retry' }).click()
  await expect(outdated).toHaveCount(0)

  await bar.getByTestId('agent-apps-toggle').click()
  await expect(connectedRow(page, 'claude', 'linear')).toBeVisible()
})
