// 준비된 팀(D812 - features/agent-hub/ReadyTeams.jsx) - Agent Teams 아래의 선반, 팀 하나를 살피는 창, 더하기. 서버가 팀과 에이전트를 짓는 일은
// tests/surface/test_ready_teams_api.py 가 잰다. 모든 API 는 지어낸 표본의 스텁이라 이 스펙은 아무것도 만들지 않는다.
import { test, expect } from './nablaTest.js'
import { backToHub, teamRow } from './agentHub.js'
import { HUB_ROSTER, HUB_STATUSES, PICTURES, ROSTER, STATUSES, TEAMS, specialized, stubPictures, stubTeams } from './agentHubFixtures.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { stubApps, writes } from './apps-fixtures.js'

const LEAD = { id: 'tech-lead', name: 'Tech Lead', line: 'Splits a request into tasks', icon: 'bot', color: 'blue' }
const PLANNER = { id: 'product-planner', name: 'Product Planner', line: 'Turns an idea into requirements', icon: 'calendar', color: 'teal' }
const BUILDER = { id: 'ui-developer', name: 'UI Developer', line: 'Builds screens', icon: 'palette', color: 'rose' }
const CRITIC = { id: 'design-reviewer', name: 'Design Reviewer', line: 'Looks at a screen', icon: 'palette', color: 'magenta' }
const PLAYWRIGHT = { id: 'playwright', name: 'Playwright browser', line: 'Opens the screen and takes pictures', members: ['ui-developer', 'design-reviewer'], install: 'npx @playwright/mcp@latest' }
const FRONTEND = { id: 'frontend', name: 'Frontend', line: 'Builds a screen and looks at it before you do', team: null, members: [LEAD, BUILDER, CRITIC], apps: [PLAYWRIGHT] }
const PLANNING = { id: 'planning', name: 'Planning', line: 'Turns an idea into a plan', team: null, members: [PLANNER, LEAD], apps: [] }

// 창을 열면 서버가 고른 것 - UI Developer 는 다른 팀을 더하며 이미 만들어져 있다
const PICKS = {
  'tech-lead': { agent: null, base: 'claude-code', model: 'claude-opus-4-8', effort: 'high' },
  'ui-developer': { agent: 'ui_developer', base: null, model: null, effort: null },
  'design-reviewer': { agent: null, base: 'codex', model: 'gpt-5.6-codex', effort: 'high' },
  'product-planner': { agent: null, base: 'claude-code', model: 'claude-opus-4-8', effort: 'high' },
}
const MADE = specialized('ui_developer', 'UI Developer', 'claude', 'claude-sonnet-5')
const FACES = Object.fromEntries([['tech_lead', LEAD], ['ui_developer', BUILDER], ['design_reviewer', CRITIC]].map(([id, { icon, color }]) => [id, { icon, color }]))
const TEAM = {
  meta: { id: 'frontend', name: 'Frontend', version: 1, status: 'draft', description: FRONTEND.line, stats: { runs: 0 } },
  graph: { nodes: [['tech_lead', LEAD], ['ui_developer', BUILDER], ['design_reviewer', CRITIC]].map(([id, { name }]) => ({ id, kind: 'agent', agent_ref: id, role: { title: name }, role_prompt: name })),
    edges: [], parallel_groups: [], final_output: 'tech_lead' },
  policy: { max_parallel: 2, retry_per_node: 0, orchestration: { mode: 'dynamic', conductor: 'tech_lead' } }, base_version: 'fixture',
}

const shelf = (page) => page.getByTestId('ready-team-list')
const heading = (page) => page.getByTestId('ready-teams').getByRole('heading', { level: 3 })
const toggle = (page) => page.getByTestId('ready-teams-toggle')
const dialog = (page) => page.getByTestId('ready-team-dialog')
const open = (page, id) => page.locator(`[data-ready-team="${id}"]`).getByTestId('ready-team-open')
const member = (page, id) => dialog(page).locator(`[data-member="${id}"]`)
const add = (page) => page.getByTestId('ready-team-add')

/** `problem` - 연결된 하네스가 없는 PC 의 답, `hold` - 고르는 답을 붙드는 약속, `state.fail` - 다음 더하기를 거절하는 답. 더하면 팀 목록 · 로스터에 그 팀이 선다 */
async function openHub(page, { teams = [], roster = [], problem = null, hold = null } = {}) {
  const base = ROSTER.map((a) => ({ ...a, agent_class: 'base' }))
  const state = { teams: [...teams], roster: [...base, ...roster], posts: [], fail: null, apps: null }
  await stubAgentsTab(page, { roster: state.roster, statuses: { ...STATUSES, ...HUB_STATUSES } })
  await stubPictures(page, { ...PICTURES, ...FACES })
  await stubTeams(page, state.teams)
  state.apps = await stubApps(page, { agents: [] })
  await page.route((url) => url.pathname === '/api/structures/frontend', (route) => route.fulfill({ json: TEAM }))
  await page.route((url) => url.pathname.startsWith('/api/ready-teams'), async (route) => {
    const [, , , id, verb] = new URL(route.request().url()).pathname.split('/')
    const rows = [FRONTEND, PLANNING].map((row) => ({ ...row, team: state.teams.some((team) => team.meta.id === row.id) ? row.id : null }))
    if (!id) return route.fulfill({ json: { teams: rows } })
    const row = rows.find((each) => each.id === id)
    if (!verb) {
      await hold
      return route.fulfill({ json: { ...row, note: null, problem, members: row.members.map((each) => ({ ...each, ...PICKS[each.id], ...(problem && { base: null, model: null }) })) } })
    }
    state.posts.push(id)
    if (state.fail) { const answer = state.fail; state.fail = null; return route.fulfill(answer) }
    state.teams.push(TEAM)
    state.roster.push(specialized('tech_lead', 'Tech Lead'), specialized('design_reviewer', 'Design Reviewer', 'codex'))
    state.apps.agents.push(...['tech_lead', 'ui_developer', 'design_reviewer'].map((each) => ({ id: each, name: each, reachable: true, warnings: [], connections: [], backups: [], revision: 0 })))
    return route.fulfill({ json: { team: id, agents: ['tech_lead', 'ui_developer', 'design_reviewer'], created: ['tech_lead', 'design_reviewer'], already: false } })
  })
  await openAgents(page)
  await expect(page.getByTestId('agent-teams-section')).toBeVisible({ timeout: 30_000 })
  return state
}

test('with no team yet the ready-made teams stand open where the teams will be', async ({ page }) => {
  await openHub(page)
  await expect(shelf(page).locator('.hub-card-label')).toHaveText(['Frontend', 'Planning'])
  await expect(heading(page)).toHaveText('Ready-made')
  await expect(open(page, 'frontend')).toHaveAttribute('title', FRONTEND.line)
  await expect(shelf(page).locator('[data-ready-team="frontend"] [data-face]')).toHaveCount(3)
  // 비었다는 말도, 접는 단추도 없다 - 카드가 곧 할 일이다
  await expect(page.getByTestId('agent-teams-section')).not.toContainText('No teams yet')
  await expect(toggle(page)).toHaveCount(0)
})

test('with teams of your own the shelf waits behind one button, so Personal Agents keeps its place', async ({ page }) => {
  await openHub(page, { teams: TEAMS, roster: HUB_ROSTER.filter((a) => a.agent_class !== 'base') })
  await expect(page.getByTestId('team-row')).toHaveCount(TEAMS.length)
  await expect(heading(page).getByTestId('ready-teams-toggle')).toHaveAccessibleName('Ready-made 2')
  await expect(page.getByTestId('agent-teams-heading').locator('..').getByRole('button')).toHaveCount(1)
  await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false')
  await expect(shelf(page)).toHaveCount(0)
  await expect(page.getByTestId('personal-agents').locator('.hub-card').first()).toBeInViewport()
  await toggle(page).click()
  await expect(toggle(page)).toHaveAttribute('aria-expanded', 'true')
  await expect(shelf(page).locator('.hub-card')).toHaveCount(2)
  await toggle(page).click()
  await expect(shelf(page)).toHaveCount(0)

  // 찾기는 접힌 선반도 본다 - 이름과 하는 일로
  await page.getByTestId('agent-hub-search').click()
  await page.getByTestId('agent-hub-search-input').fill('a plan')
  await expect(shelf(page).locator('.hub-card-label')).toHaveText(['Planning'])
  await expect(page.getByTestId('agent-hub-no-matches')).toHaveCount(0)
  await expect(heading(page)).toHaveText('Ready-made')
  await expect(toggle(page)).toHaveCount(0)
  await page.getByTestId('agent-hub-search-input').fill('')
  await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false')
  await expect(shelf(page)).toHaveCount(0)
})

test('Tab reaches the ready-made heading after the team cards and toggling keeps focus there', async ({ page }) => {
  await openHub(page, { teams: [TEAMS[0]] })
  await expect(toggle(page)).toBeVisible()
  await page.getByTestId('team-row').getByRole('button').last().focus()
  await page.keyboard.press('Tab')
  await expect(toggle(page)).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(toggle(page)).toHaveAttribute('aria-expanded', 'true')
  await expect(shelf(page)).toBeVisible()
  await expect(toggle(page)).toBeFocused()
  await page.keyboard.press('Space')
  await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false')
  await expect(shelf(page)).toHaveCount(0)
  await expect(toggle(page)).toBeFocused()
})

test('the ready-made heading goes away when every team has been added', async ({ page }) => {
  const planning = { ...TEAM, meta: { ...TEAM.meta, id: PLANNING.id, name: PLANNING.name } }
  const response = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/ready-teams')
  await openHub(page, { teams: [TEAM, planning] })
  await response
  await expect(page.getByTestId('team-row')).toHaveCount(2)
  await expect(page.getByTestId('ready-teams')).toHaveCount(0)
  await expect(toggle(page)).toHaveCount(0)
})

test('the window shows the people at once and what each runs on when it is chosen', async ({ page }) => {
  let release
  await openHub(page, { roster: [MADE], hold: new Promise((resolve) => { release = resolve }) })
  await open(page, 'frontend').click()
  await expect(dialog(page)).toContainText(FRONTEND.line)
  await expect(dialog(page).getByTestId('ready-team-member').locator('.settings-row-title')).toHaveText(['Tech Lead', 'UI Developer', 'Design Reviewer'])
  await expect(dialog(page).locator('.agent-harness')).toHaveCount(0)
  await expect(add(page)).toBeEnabled()
  release()
  // 만들어질 에이전트는 서버가 고른 모델로, 이미 있는 에이전트는 제 모델로 선다
  for (const [id, logo, model] of [['tech-lead', 'claude', 'Claude Opus 4.8'], ['ui-developer', 'claude', 'Claude Sonnet 5'], ['design-reviewer', 'openai', 'GPT-5.6 Codex']]) {
    await expect(member(page, id).locator('.agent-harness [data-logo]'), id).toHaveAttribute('data-logo', logo)
    await expect(member(page, id), id).toContainText(model)
  }
  await page.keyboard.press('Escape')
  await expect(dialog(page)).toHaveCount(0)
  // 이름이 리더라고 말하지 않는 리더에만 Lead 가 붙는다
  await open(page, 'planning').click()
  await expect(dialog(page).locator('.settings-row-title')).toHaveText(['Product Planner · Lead', 'Tech Lead'])
  await expect(dialog(page).getByTestId('ready-team-app')).toHaveCount(0)
})

test('adding a team opens it, and the shelf no longer offers it', async ({ page }) => {
  const state = await openHub(page, { roster: [MADE] })
  await open(page, 'frontend').click()
  await add(page).click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(page.getByTestId('toast')).toHaveText(/^Frontend added/)
  const detail = page.getByTestId('team-detail')
  await expect(detail.getByRole('heading', { level: 2, name: 'Frontend', exact: true })).toBeVisible()
  // 역할이 에이전트의 이름과 같으면 이름만 한 번 적는다
  await expect(detail.getByTestId('team-member').locator('.shape-name')).toHaveText(['Tech Lead', 'UI Developer', 'Design Reviewer'])
  await expect(detail.getByTestId('team-member').locator('.shape-sub')).toHaveText(['Lead'])
  expect(state.posts).toEqual(['frontend'])
  expect(writes(state.apps), 'no app is connected unless it was chosen').toEqual([])
  await backToHub(page)
  await expect(teamRow(page, 'frontend')).toBeVisible()
  await expect(heading(page).getByTestId('ready-teams-toggle')).toHaveAccessibleName('Ready-made 1')
  await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false')
  await toggle(page).click()
  await expect(shelf(page).locator('.hub-card-label')).toHaveText(['Planning'])
})

test('a chosen app is connected for the members that use it', async ({ page }) => {
  const state = await openHub(page, { roster: [MADE] })
  await open(page, 'frontend').click()
  const app = dialog(page).getByTestId('ready-team-app')
  await expect(app).toContainText(PLAYWRIGHT.line)
  await expect(app.getByRole('checkbox')).not.toBeChecked()
  await app.getByRole('button', { name: 'About Playwright browser' }).hover()
  await expect(page.getByText(`Run ${PLAYWRIGHT.install} once in a terminal first`)).toBeVisible()
  await app.getByRole('checkbox').check()
  await add(page).click()
  await expect(page.getByTestId('team-detail')).toBeVisible()
  await expect.poll(() => writes(state.apps).map(({ path, body }) => [path, body.app, body.agents])).toEqual([
    ['/api/apps/connections', 'playwright', ['ui_developer']], ['/api/apps/connections', 'playwright', ['design_reviewer']]])
})

test('without a provider the window leads to Providers', async ({ page }) => {
  await openHub(page, { problem: 'Connect Claude Code, Codex or Antigravity first. The team runs on it' })
  await open(page, 'planning').click()
  await expect(dialog(page).getByRole('status')).toHaveText('Connect Claude Code, Codex or Antigravity first. The team runs on it')
  await expect(add(page)).toHaveCount(0)
  await dialog(page).getByRole('button', { name: 'Providers', exact: true }).click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-setup')).toBeVisible()
})

test('a team that could not be added stays in the window and can be added again', async ({ page }) => {
  const state = await openHub(page, { roster: [MADE] })
  state.fail = { status: 503, json: { detail: 'Nabla could not save the new agent, and nothing was kept. Try again' } }
  await open(page, 'frontend').click()
  await add(page).click()
  await expect(dialog(page).getByRole('alert')).toContainText('nothing was kept')
  await expect(teamRow(page, 'frontend')).toHaveCount(0)
  await add(page).click()
  await expect(page.getByTestId('team-detail')).toBeVisible()
  expect(state.posts).toEqual(['frontend', 'frontend'])
})
