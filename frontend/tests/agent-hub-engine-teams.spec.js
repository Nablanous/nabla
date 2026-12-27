import { test, expect } from './nablaTest.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { ROSTER, STATUSES, TEAMS } from './agentHubFixtures.js'
import { selectTeam } from './agentHub.js'
import { stubTeamData } from './teamDetailFixtures.js'
import { engineTeamsView, engineStatus, stubEngineAgents, stubEngineChat, stubEngineTeams } from './engineFixture.js'

const VIEW = engineTeamsView({
  teams: [{ id: 'build-review', name: 'Build and review' }, { id: 'research-scan', name: 'Research Scan', allowed: true }],
})

async function openHub(page, { status = engineStatus(), failPut = null } = {}) {
  await page.setViewportSize({ width: 1400, height: 1000 })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await stubTeamData(page, { teams: TEAMS, runs: [] })
  const chat = await stubEngineChat(page, { statuses: [status] })
  await stubEngineAgents(page, { agents: [] })
  const engine = await stubEngineTeams(page, { view: VIEW, failPut })
  await openAgents(page)
  await expect(page.getByTestId('team-row')).toHaveCount(TEAMS.length, { timeout: 15000 })
  return { chat, engine }
}

const allowed = (page) => page.getByRole('menuitemcheckbox', { name: 'Agents in Chat can run this team' })
const openMenu = (page) => page.getByTestId('team-actions').click()

test('Chat access is in the team detail menu and saves just that team', async ({ page }) => {
  const { engine } = await openHub(page)
  await expect(page.getByTestId('engine-team-limits')).toHaveCount(0)
  await selectTeam(page, 'build-review')
  await expect.poll(() => engine.reads).toBeGreaterThan(0)
  await openMenu(page)
  await expect(allowed(page)).toHaveAttribute('title', 'Each run waits for your approval in Inbox.')
  await expect(allowed(page)).not.toBeChecked()
  await allowed(page).click()
  await expect.poll(() => engine.puts).toEqual([{ id: 'build-review', body: { allowed: true } }])
  await openMenu(page)
  await expect(allowed(page)).toBeChecked()
  await page.getByRole('menuitem', { name: 'View org chart' }).click()
  await expect(page.getByTestId('org-chart-dialog')).toBeVisible()
  await expect(page.getByTestId('org-chart-dialog').getByRole('switch')).toHaveCount(0)
  await page.getByTestId('org-chart-dialog').getByRole('button', { name: 'Close' }).click()
  await selectTeam(page, 'research-scan')
  await openMenu(page)
  await expect(allowed(page)).toBeChecked()
})

test('a refused save shows why and keeps the stored setting', async ({ page }) => {
  const { engine } = await openHub(page, { failPut: 403 })
  await selectTeam(page, 'build-review')
  await expect.poll(() => engine.reads).toBeGreaterThan(0)
  await openMenu(page)
  await allowed(page).click()
  await expect(page.getByTestId('team-detail').getByRole('alert')).toContainText("Couldn't save this setting")
  await openMenu(page)
  await expect(allowed(page)).not.toBeChecked()
  expect(engine.puts).toEqual([{ id: 'build-review', body: { allowed: true } }])
})

test('the access item is absent when the engine is not configured', async ({ page }) => {
  const { chat, engine } = await openHub(page, { status: engineStatus({ configured: false, reachable: false }) })
  await expect.poll(() => chat.status).toBeGreaterThan(0)
  await selectTeam(page, 'build-review')
  await openMenu(page)
  await expect(allowed(page)).toHaveCount(0)
  expect(engine.reads).toBe(0)
})
