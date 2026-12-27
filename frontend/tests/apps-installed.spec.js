// 에이전트의 앱 창에서 더해진 앱의 줄(MK4 의 Installed 줄) - 켠 앱을 다룬다: Switch · Remove · Sign in, 줄의 ⋯ 에 Test · Disconnect, 창의 ⋯ 에 Restore previous 와 경고 · 등록된 서버. `/api/apps/**` 는 apps-fixtures 의 스텁이 답하고(MK1 의 응답 모양과 오류 문구) 나머지는 격리 mock 인스턴스의 것이다.
import { test, expect } from './nablaTest.js'
import { stubConnect } from './apps-connect-fixtures.js'
import { AGENTS, CODEX_WARNING, SHELL_WARNING, availableRow, conn, connectApp, connectedRow, openAgentApps, pick, stubApps, writes } from './apps-fixtures.js'

const list = (page, id) => page.getByTestId(`installed-agent-${id}`)
const sw = (page, agent, app) => page.getByTestId(`installed-switch-${agent}-${app}`)
const about = async (page) => {
  await pick(page, 'agent-apps-menu', 'agent-apps-about')
  return page.getByTestId('ask-box')
}

// claude: GitHub(연결됨) + Notion(로그인 필요), codex: Linear(꺼짐). hermes · kimi 는 앱이 없다
const agents = () => [
  { ...AGENTS[0], connections: [conn('github', { credential: 'bearer', secret_ref: true }), conn('notion', { credential: 'oauth_dcr', state: 'sign_in_needed' })] },
  { ...AGENTS[1], connections: [conn('linear', { credential: 'oauth_dcr', enabled: false, scopes: ['read'] })] },
  AGENTS[2], AGENTS[3],
].map((a) => structuredClone(a))

test('the apps on an agent show a switch and Remove; Test, Disconnect, warnings and registered MCP servers are in the menus', async ({ page }) => {
  await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Connected')
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByTestId('installed-remove-claude-github')).toBeVisible()
  await page.getByTestId('installed-more-claude-github').click()
  await expect(page.getByRole('menuitem')).toHaveText(['Test', 'Disconnect'])
  await page.keyboard.press('Escape')
  // 로그인이 필요한 앱: 상태가 말하고, Test 와 Disconnect 는 없다
  await expect(connectedRow(page, 'claude', 'notion').getByTestId('installed-state')).toHaveText('Sign-in needed')
  await expect(page.getByTestId('sign-in-claude-notion')).toBeVisible()
  await expect(page.getByTestId('installed-more-claude-notion')).toHaveCount(0)
  // 다른 에이전트의 앱은 이 목록에 없다 - Linear 는 Claude Code 에게는 아직 잇지 않은 앱이다
  await expect(connectedRow(page, 'codex', 'linear')).toHaveCount(0)
  await expect(availableRow(page, 'linear')).toBeVisible()

  const said = await about(page)
  await expect(said).toContainText(SHELL_WARNING)
  await expect(said).toContainText('MCP servers: docs')

  const codex = await page.context().newPage()
  await stubApps(codex, { agents: agents() })
  await openAgentApps(codex, 'codex')
  await expect(connectedRow(codex, 'codex', 'linear').getByTestId('installed-state')).toHaveText('Off')
  await expect(sw(codex, 'codex', 'linear')).toHaveAttribute('aria-checked', 'false')
  await codex.getByTestId('installed-more-codex-linear').click()
  await expect(codex.getByRole('menuitem')).toHaveText(['Disconnect'])                   // 끈 앱은 시험하지 않는다
  await codex.keyboard.press('Escape')
  const both = await about(codex)
  for (const warning of [SHELL_WARNING, CODEX_WARNING]) await expect(both).toContainText(warning)
  await codex.close()
})

test('the switch writes with the record revision, and the whole list is locked while it writes', async ({ page }) => {
  const state = await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  let release
  state.holdWrite = new Promise((resolve) => { release = resolve })
  await sw(page, 'claude', 'github').click()
  // 쓰는 동안 같은 에이전트의 다른 줄과 `Connect` 도 잠긴다 - 판이 겹쳐 쓰여 낡아지지 않게
  await expect(sw(page, 'claude', 'notion')).toBeDisabled()
  await expect(page.getByTestId('installed-remove-claude-github')).toBeDisabled()
  await expect(page.getByTestId('installed-remove-claude-notion')).toBeDisabled()
  await expect(page.getByTestId('agent-app-connect-linear')).toBeDisabled()
  release()
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'false')
  await expect(sw(page, 'claude', 'notion')).toBeEnabled()
  await expect(page.getByTestId('agent-app-connect-linear')).toBeEnabled()
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Off')
  expect(writes(state).map((c) => [c.method, c.path, c.body])).toEqual([['PATCH', '/api/apps/agents/claude/connections/github', { enabled: false, base_revision: 0 }]])

  // 다시 켜면 새 판으로 쓴다
  await sw(page, 'claude', 'github').click()
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'true')
  expect(writes(state).at(-1).body).toEqual({ enabled: true, base_revision: 1 })
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Connected')
})

test('a search with no results and Show all apps keep the list locked while a write is out, and its error stays on its row', async ({ page }) => {
  const state = await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  // 첫 쓰기를 붙들었다가 실패시킨다 - 이 라우트가 stubApps 보다 먼저 답한다(그래서 이 쓰기는 `writes(state)` 에 없다)
  let release
  const held = new Promise((resolve) => { release = resolve })
  const patches = []
  await page.route('**/api/apps/agents/claude/connections/github', async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    patches.push(route.request().postDataJSON())
    await held
    return route.fulfill({ status: 500, json: { detail: 'boom' } })
  })
  await sw(page, 'claude', 'github').click()
  await expect(sw(page, 'claude', 'notion')).toBeDisabled()
  const search = page.getByTestId('agent-apps-search')
  await search.fill('no-such-app')
  await expect(page.getByTestId('agent-apps-none')).toContainText('No apps match')
  await page.getByTestId('agent-apps-clear-search').click()
  // 목록은 떼였다 붙지 않았다 - 잠금이 그대로라 두 번째 쓰기가 같은 판으로 나가지 못한다
  await expect(page.locator('[data-app-row]:visible')).toHaveCount(9)
  await expect(sw(page, 'claude', 'notion')).toBeDisabled()
  await expect(page.getByTestId('installed-remove-claude-notion')).toBeDisabled()
  await expect(page.getByTestId('agent-app-connect-linear')).toBeDisabled()
  release()
  // 첫 쓰기의 실패는 그 줄에 선다 - 잃지 않는다
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-error')).toContainText("Couldn't turn off GitHub")
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'true')
  await expect(sw(page, 'claude', 'notion')).toBeEnabled()
  expect(patches).toEqual([{ enabled: false, base_revision: 0 }])
  expect(writes(state)).toEqual([])
})

test('a write on a row the search hides still lands on it: the other rows stay locked and the result shows when the search is cleared', async ({ page }) => {
  const state = await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  let release
  state.holdWrite = new Promise((resolve) => { release = resolve })
  await sw(page, 'claude', 'github').click()
  const search = page.getByTestId('agent-apps-search')
  await search.fill('notion')
  await expect(connectedRow(page, 'claude', 'github')).toBeHidden()
  await expect(sw(page, 'claude', 'notion')).toBeDisabled()
  release()
  await expect(sw(page, 'claude', 'notion')).toBeEnabled()
  await search.fill('')
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Off')
  expect(writes(state).map((c) => [c.method, c.path, c.body])).toEqual([['PATCH', '/api/apps/agents/claude/connections/github', { enabled: false, base_revision: 0 }]])
})

test('Test shows one line and changes nothing', async ({ page }) => {
  const state = await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  const test = () => pick(page, 'installed-more-claude-github', 'installed-test-claude-github')
  await test()
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-test-result')).toHaveText('Works · 12 tools')
  expect(writes(state).map((c) => c.path)).toEqual(['/api/apps/agents/claude/connections/github/test'])
  state.testResult = { ok: false, tool_count: 0, error: 'App connection test failed' }
  await test()
  // 실패는 빨간 한 줄이고 서버의 글은 그 줄을 눌러야 보인다
  const error = connectedRow(page, 'claude', 'github').getByTestId('installed-error')
  await expect(error.getByText("Couldn't connect GitHub")).toBeVisible()
  await expect(error.getByText('App connection test failed')).toBeHidden()
  await error.getByText("Couldn't connect GitHub").click()
  await expect(error.getByText('App connection test failed')).toBeVisible()
  // 시험은 기록을 바꾸지 않는다 - 판이 그대로라 다음 쓰기가 같은 base_revision 을 쓴다
  await sw(page, 'claude', 'github').click()
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'false')
  expect(writes(state).at(-1).body).toEqual({ enabled: false, base_revision: 0 })
})

test('Remove asks first, deletes with the revision, passes on a provider-side warning and leaves the app ready to connect again', async ({ page }) => {
  const state = await stubApps(page, { agents: agents(), removeWarning: 'Revoke access at the provider too' })
  await openAgentApps(page, 'claude')
  await page.getByTestId('installed-remove-claude-github').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Remove GitHub?')
  await expect(ask).toContainText('deletes its saved sign-in')
  await ask.getByRole('button', { name: 'Cancel' }).click()
  expect(writes(state)).toEqual([])
  await expect(connectedRow(page, 'claude', 'github')).toBeVisible()

  await page.getByTestId('installed-remove-claude-github').click()
  await ask.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(connectedRow(page, 'claude', 'github')).toHaveCount(0)
  expect(writes(state).map((c) => [c.method, c.path, c.query])).toEqual([['DELETE', '/api/apps/agents/claude/connections/github', '?base_revision=0']])
  await expect(list(page, 'claude').getByTestId('installed-notice')).toHaveText('GitHub: Revoke access at the provider too')
  // 같은 자리의 줄이 다시 `Connect` 가 되고 초점이 그리로 간다 - 누른 Remove 가 사라져도 키보드 자리를 잃지 않는다
  await expect(availableRow(page, 'github')).toBeVisible()
  await expect(page.getByTestId('agent-app-connect-github')).toBeFocused()
  // 남은 줄은 새 판으로 쓴다
  await sw(page, 'claude', 'notion').click()
  await expect(sw(page, 'claude', 'notion')).toHaveAttribute('aria-checked', 'false')
  expect(writes(state).at(-1).body).toEqual({ enabled: false, base_revision: 1 })
})

test('Disconnect asks first and says so when this version has no such route', async ({ page }) => {
  const state = await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  await pick(page, 'installed-more-claude-github', 'installed-disconnect-claude-github')
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Disconnect GitHub?')
  await ask.getByRole('button', { name: 'Disconnect', exact: true }).click()
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-error')).toHaveText('Disconnect is not available on this version yet')
  expect(writes(state).map((c) => [c.method, c.path])).toEqual([['POST', '/api/apps/agents/claude/connections/github/disconnect']])
  await expect(connectedRow(page, 'claude', 'github')).toBeVisible()
})

test('Restore previous appears after a change, asks first and goes back one step', async ({ page }) => {
  const state = await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  await page.getByTestId('agent-apps-menu').click()
  await expect(page.getByTestId('agent-apps-trademarks')).toBeVisible()
  await expect(page.getByTestId('installed-restore-claude')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await sw(page, 'claude', 'github').click()
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'false')
  await pick(page, 'agent-apps-menu', 'installed-restore-claude')
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Restore the previous apps?')
  await ask.getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'true')
  expect(writes(state).at(-1)).toMatchObject({ method: 'POST', path: '/api/apps/agents/claude/restore', body: { base_revision: 1 } })
})

test('a stale revision is shown on the row, the list is read again, and the next try works', async ({ page }) => {
  const state = await stubApps(page, { agents: agents() })
  await openAgentApps(page, 'claude')
  const reads = () => state.calls.filter((c) => c.method === 'GET' && c.path === '/api/apps/agents').length
  const before = reads()
  state.fail('PATCH', 'connections', 409, 'Apps changed. Reload and try again')
  await sw(page, 'claude', 'github').click()
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-error')).toContainText(/apps changed/i)
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'true')
  await expect.poll(reads).toBeGreaterThan(before)
  await sw(page, 'claude', 'github').click()
  await expect(sw(page, 'claude', 'github')).toHaveAttribute('aria-checked', 'false')
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-error')).toHaveCount(0)
})

test('a sign-in that failed in Connect Apps is one line with Try again, which signs in', async ({ page }) => {
  const apps = await stubApps(page, { agents: agents() })
  await stubConnect(page, { apps })
  await openAgentApps(page, 'claude', { all: false })
  const notion = connectedRow(page, 'claude', 'notion')
  const signIn = async (start, answer) => {
    const provider = page.waitForEvent('popup')
    await start()
    await (await provider).locator(answer).click()
  }

  await signIn(() => connectApp(page, 'claude', 'notion'), '#refuse')
  await expect(notion).toHaveText("Couldn't connect Notion Try again", { useInnerText: true })
  await signIn(() => notion.getByRole('button', { name: 'Try again' }).click(), '#allow')
  await expect(notion.getByTestId('installed-state')).toHaveText('Connected')
})

test('an agent with no apps lists every catalog app with Connect and no app rows', async ({ page }) => {
  await stubApps(page, { agents: AGENTS.map((a) => ({ ...a, registered_mcp: [] })) })
  await openAgentApps(page, 'claude')
  const claude = list(page, 'claude')
  await expect(claude.locator('[data-testid^="agent-app-row-"]')).toHaveCount(9)
  await expect(claude.locator('[data-testid^="installed-row-"]')).toHaveCount(0)
})
