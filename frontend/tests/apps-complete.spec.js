// Apps 를 끝까지 - 에이전트의 앱 창의 줄이 로고와 이름을, 이 에이전트에 더해진 앱이면 관리 단추를, 아니면 `Connect` 를 그린다.
// `Connect` 는 잇기 창을 거쳐 이 에이전트 하나에 연결 기록을 만들고 줄이 그 자리에서 연결 줄이 된다. 더해진 앱은 그 줄에서 끄고 빼며(Remove), 끊기(Disconnect)는 줄의 ⋯ 에 있다.
// 읽는 중 · 찾는 앱 없음 · 카탈로그를 못 읽음을 따로 말한다(D513 · D514 의 상태 · 마크 규칙 그대로).
// `/api/apps/**` 는 apps-fixtures 의 가짜다(MK1 의 응답 모양) - Disconnect 라우트(MK3 의 `POST …/disconnect`)는 이 파일이 서버처럼 흉내 낸다(끄고 로그인을 지운다).
// NABLA_APPS_SCREENSHOTS=<폴더> 를 주면 장면마다 밝은 판 · 어두운 판 그림을 그 폴더에 남긴다(검수용 - 시험의 판정에는 쓰지 않는다).
import { test, expect } from './nablaTest.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { AGENTS, SHELL_WARNING, availableRow, conn, connectedRow, openAgentApps, pick, stubApps, writes } from './apps-fixtures.js'

const folder = process.env.NABLA_APPS_SCREENSHOTS || ''
// 공식 파일(GitHub · Linear · Vercel · Notion 은 판마다 두 장, Supabase · Playwright · MCP 는 제 색 SVG, Google Drive · Slack 은 PNG)은 <img> 로 선다
// 카탈로그 아홉 앱 모두 마크가 있다 - 2026-11-05 결정(D583 의 9)으로 Slack · Playwright · Notion 과 Filesystem(MCP 프로젝트의 마크 `mcp`)도
const MARKED = {
  github: 'github', notion: 'notion', linear: 'linear', 'google-drive': 'google-drive', supabase: 'supabase', vercel: 'vercel',
  slack: 'slack', playwright: 'playwright', filesystem: 'mcp',
}

async function shot(page, name, theme, target = null) {
  if (!folder) return
  await page.evaluate(() => document.fonts.ready)
  mkdirSync(folder, { recursive: true })
  const path = join(folder, `apps-${name}-${theme}.png`)
  if (target) await target.screenshot({ path, animations: 'disabled' })
  else await page.screenshot({ path, animations: 'disabled' })
}

/** 서버(MK3 `app_sign_in.disconnect`)처럼: 이 PC 의 로그인을 지우고 연결을 끈다(앱은 에이전트에 남는다). */
async function stubDisconnect(page, state, warning = null) {
  await page.route('**/api/apps/agents/*/connections/*/disconnect', (route) => {
    const [, agentId, appId] = new URL(route.request().url()).pathname.match(/\/agents\/([^/]+)\/connections\/([^/]+)\/disconnect$/)
    state.calls.push({ method: 'POST', path: `/api/apps/agents/${agentId}/connections/${appId}/disconnect`, query: '', body: {} })
    const agent = state.agents.find((a) => a.id === agentId)
    agent.connections = agent.connections.map((c) => (c.app === appId ? { ...c, enabled: false, state: 'sign_in_needed', secret_ref: false } : c))
    agent.revision += 1
    return route.fulfill({ json: { schema: 1, agent_id: agentId, revision: agent.revision, connections: agent.connections, warning } })
  })
}

const REVOKE = 'Revoke access at the provider too'

for (const theme of ['light', 'dark']) {
  test(`Connect adds an app to this agent: the dialog says what it needs, and the row turns Connected in place with the focus on it (${theme})`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 })
    const state = await stubApps(page)
    await openAgentApps(page, 'claude', { theme })
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    // 처음에는 어느 앱도 더해지지 않았다 - 줄마다 `Connect` 이고 상태가 없다
    await expect(page.getByTestId('agent-app-connect-filesystem')).toBeEnabled()
    await expect(connectedRow(page, 'claude', 'filesystem')).toHaveCount(0)
    await shot(page, 'agent-apps', theme)

    await page.getByTestId('agent-app-connect-filesystem').click()
    const dialog = page.getByTestId('connect-app')
    await expect(dialog.getByRole('heading', { name: 'Connect Filesystem' })).toBeVisible()
    await expect(dialog.getByTestId('connect-app-type')).toHaveText('Program on this computer')
    await expect(dialog.getByTestId('connect-app-install-command')).toHaveText('npx -y @modelcontextprotocol/server-filesystem <dirs>')
    // 잇기 전에 이 에이전트의 경고가 선다
    await expect(dialog.getByTestId('connect-app-warnings')).toHaveText(SHELL_WARNING)
    await expect(dialog.getByTestId('connect-app-access')).toHaveCount(0)            // 범위를 선언하지 않은 앱이다
    await expect(dialog.getByTestId('connect-app-next')).toHaveCount(0)              // 로그인이 필요 없는 앱이다
    expect(writes(state)).toEqual([])
    await shot(page, 'connect-dialog', theme, dialog)
    await dialog.getByTestId('connect-app-confirm').click()
    await expect(dialog).toHaveCount(0)
    expect(writes(state)).toEqual([{ method: 'POST', path: '/api/apps/connections', query: '', body: { app: 'filesystem', agents: ['claude'] } }])

    // 같은 자리의 줄이 연결 줄이 되고 초점이 그 줄의 첫 단추로 간다
    const row = connectedRow(page, 'claude', 'filesystem')
    await expect(row.getByTestId('installed-state')).toHaveText('Connected')
    await expect(availableRow(page, 'filesystem')).toHaveCount(0)
    await expect(page.getByTestId('agent-apps-section-browser-files')).toContainText('Filesystem')
    await expect(page.getByTestId('installed-more-claude-filesystem')).toBeFocused()
    await shot(page, 'connected-row', theme, row)

    // 더해진 앱의 이름은 같은 창을 정보만으로 연다 - 상태와 설치 명령이 있고 다시 잇는 단추는 없다
    await row.getByTestId('agent-app-open-filesystem').click()
    await expect(dialog.getByRole('heading', { name: 'Filesystem' })).toBeVisible()
    await expect(dialog.getByTestId('connect-app-state')).toHaveText('Connected on Claude Code')
    await expect(dialog.getByTestId('connect-app-install')).toBeVisible()
    await expect(dialog.getByTestId('connect-app-confirm')).toHaveCount(0)
    await expect(dialog.getByTestId('connect-app-warnings')).toHaveCount(0)
    await dialog.getByTestId('connect-app-close').click()
    await expect(dialog).toHaveCount(0)
    expect(writes(state)).toHaveLength(1)
  })
}

test('Disconnect and Remove on a row ask first and pass on the provider-side warning, and Remove takes the app off this agent only', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 })
  const agents = [
    { ...AGENTS[0], connections: [conn('github', { credential: 'bearer', secret_ref: true, state: 'connected' }), conn('filesystem')] },
    { ...AGENTS[1], connections: [conn('github', { credential: 'bearer', state: 'sign_in_needed' })] },
    AGENTS[2], AGENTS[3],
  ].map((a) => structuredClone(a))
  // 제공자 쪽 철회가 안 닿았다는 서버의 경고(`warning`)를 Remove · Disconnect 둘 다 돌려준다 - 화면이 버리지 않는지 본다(PR #269 리뷰 P2)
  const state = await stubApps(page, { agents, removeWarning: REVOKE })
  await stubDisconnect(page, state, REVOKE)
  await openAgentApps(page, 'claude')
  const github = connectedRow(page, 'claude', 'github')
  await expect(github.getByTestId('installed-state')).toHaveText('Connected')
  await page.getByTestId('installed-more-claude-filesystem').click()
  await expect(page.getByRole('menuitem')).toHaveText(['Test'])                               // 자격이 있는 연결만 끊을 수 있다
  await page.keyboard.press('Escape')
  await shot(page, 'manage', 'light')

  // Disconnect - 묻고, 이 PC 의 로그인을 지운다(앱은 Claude Code 에 남는다)
  await pick(page, 'installed-more-claude-github', 'installed-disconnect-claude-github')
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText('Disconnect GitHub?')
  await expect(ask).toContainText('The app stays on Claude Code')
  await shot(page, 'disconnect-confirm', 'light')
  await ask.getByRole('button', { name: 'Disconnect', exact: true }).click()
  await expect(github.getByTestId('installed-state')).toHaveText('Off')
  expect(writes(state).map((c) => `${c.method} ${c.path}`)).toEqual(['POST /api/apps/agents/claude/connections/github/disconnect'])
  await expect(page.getByTestId('installed-notice')).toHaveText(`GitHub: ${REVOKE}`)

  // 켜기 · 끄기는 그 에이전트의 판으로 쓴다 - 다음 쓰기가 앞 경고를 지운다
  await page.getByTestId('installed-switch-claude-github').click()
  await expect.poll(() => writes(state).at(-1)).toMatchObject({ method: 'PATCH', path: '/api/apps/agents/claude/connections/github', body: { enabled: true } })
  await expect(page.getByTestId('installed-notice')).toHaveCount(0)

  // Remove - 묻고, 이 에이전트에서만 뺀다. 줄은 다시 `Connect` 가 되고 경고는 남는다
  await page.getByRole('button', { name: 'Remove GitHub', exact: true }).click()
  await expect(page.getByTestId('ask-box')).toContainText('Remove GitHub?')
  await page.getByTestId('ask-box').getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(github).toHaveCount(0)
  await expect(availableRow(page, 'github')).toBeVisible()
  expect(writes(state).at(-1)).toMatchObject({ method: 'DELETE', path: '/api/apps/agents/claude/connections/github' })
  await expect(page.getByTestId('installed-notice')).toHaveText(`GitHub: ${REVOKE}`)
  // Codex 의 GitHub 는 그대로다 - 연결은 에이전트마다 따로다
  expect(state.agents.find((a) => a.id === 'codex').connections.map((c) => c.app)).toEqual(['github'])
})

test('every app shows its real mark from the central logo map, without letters and without any network request', async ({ page }) => {
  const external = []
  page.on('request', (r) => { const u = new URL(r.url()); if (!['127.0.0.1', 'localhost'].includes(u.hostname) && !u.protocol.startsWith('data')) external.push(u.host) })
  await stubApps(page)
  await openAgentApps(page, 'claude')
  for (const [id, key] of Object.entries(MARKED)) {
    const row = availableRow(page, id)
    await expect(row.locator('[data-logo="mark"]'), id).toHaveCount(1)
    await expect(row.locator(`[data-logo="${key}"] path, [data-logo="${key}"] img, img[data-logo="${key}"]`), id).not.toHaveCount(0)
  }
  for (const id of Object.keys(MARKED)) await expect(availableRow(page, id).locator('[data-logo="letters"]'), id).toHaveCount(0)
  // 로고는 장식이다 - 이름은 옆의 글자가 말한다
  await expect(availableRow(page, 'github').locator('[data-logo="mark"]')).toHaveAttribute('aria-hidden', 'true')
  // 분류는 구역 제목이 말하고 설명은 이름의 툴팁이다
  await expect(page.getByTestId('agent-apps-section-data')).toContainText('Data')
  await expect(page.getByTestId('agent-app-open-notion')).toHaveAttribute('title', 'Search and work with workspace pages.')
  // 다리에 붙을 수 없는 앱(D661 5)은 그 까닭 한 줄이 선다 - 되는 것처럼 Connect 를 내밀지 않는다
  await expect(availableRow(page, 'supabase')).toContainText('Needs a project setting Nabla cannot store yet')
  expect(external).toEqual([])
  await shot(page, 'logos', 'light', page.getByTestId('installed-agent-claude'))
})

for (const theme of ['light', 'dark']) {
  test(`loading and search states each say what is going on (${theme})`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 860 })
    const state = await stubApps(page)
    let release
    state.holdCatalog = new Promise((r) => { release = r })
    await openAgentApps(page, 'claude', { all: false, theme })
    await expect(page.getByTestId('agent-apps-loading')).toContainText('Loading apps')
    await expect(page.getByTestId('agent-apps-search')).toHaveCount(0)
    await shot(page, 'loading', theme)
    release()
    await pick(page, 'agent-apps-menu', 'agent-apps-all')
    await expect(page.locator('[data-app-row]')).toHaveCount(9)

    // 검색은 이름 · 설명 · 분류를 훑는다. 맞지 않는 줄은 숨을 뿐 목록에서 빠지지 않는다(줄이 쥔 로그인 · 목록의 쓰기 잠금이 검색에 끊기지 않게)
    const search = page.getByTestId('agent-apps-search')
    await search.fill('pull requests')
    await expect(page.locator('[data-app-row]:visible')).toHaveCount(1)
    await expect(availableRow(page, 'github')).toBeVisible()
    await expect(page.locator('[data-app-row]')).toHaveCount(9)
    await expect(page.locator('[data-testid^="agent-apps-section-"]:visible h3')).toHaveText(['Developer'])
    await search.fill('browser & files')
    await expect(page.locator('[data-app-row]:visible')).toHaveCount(2)

    // 찾는 앱이 없으면 제목 하나와 되돌리는 단추 하나 - 누르면 다 보이고 초점이 검색창으로 간다
    await search.fill('no-such-app')
    await expect(page.getByTestId('agent-apps-none')).toContainText('No apps match')
    await expect(page.locator('[data-app-row]:visible')).toHaveCount(0)
    await shot(page, 'empty-search', theme)
    await page.getByTestId('agent-apps-clear-search').click()
    await expect(search).toHaveValue('')
    await expect(search).toBeFocused()
    await expect(page.locator('[data-app-row]:visible')).toHaveCount(9)
  })
}

test('a catalog that cannot be read says so with Try again, and the apps already on the agent stay manageable', async ({ page }) => {
  await stubApps(page, { agents: [{ ...AGENTS[0], connections: [conn('github')] }, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a)) })
  let down = true
  await page.route('**/api/apps/catalog', (route) => (down ? route.fulfill({ status: 500, json: { detail: 'down' } }) : route.fallback()))
  await openAgentApps(page, 'claude')
  await expect(page.getByTestId('agent-apps-catalog-error')).toContainText("Couldn't load the apps")
  // 카탈로그 없이도 더해진 앱의 줄은 남는다(끄고 지우려면) - 잇는 줄은 없다
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-switch-claude-github')).toBeEnabled()
  await expect(page.locator('[data-testid^="agent-app-connect-"]')).toHaveCount(0)
  await shot(page, 'error', 'light')
  down = false
  await page.getByTestId('agent-apps-catalog-error-retry').click()
  await expect(page.getByTestId('agent-apps-catalog-error')).toHaveCount(0)
  await expect(page.locator('[data-app-row]')).toHaveCount(9)
  await expect(page.getByTestId('agent-apps-section-developer')).toContainText('GitHub')
})
