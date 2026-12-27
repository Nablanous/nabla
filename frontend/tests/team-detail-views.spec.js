import { test, expect } from './nablaTest.js'
import { GATED, UAV, openTeam } from './teamDetailFixtures.js'
import { selectTeam, teamRow } from './agentHub.js'

const menu = (page, name) => page.getByTestId('context-menu').getByRole('menuitem', { name, exact: true })

/** 팀 그림의 칸들(D769) - 그려진 차례의 `[id, 이름, 둘째 줄]` 과 화면의 상자 */
const cells = (detail) => detail.getByTestId('team-member').evaluateAll((els) => els.map((el) => {
  const { left, right, top, bottom } = el.getBoundingClientRect()
  return { id: el.dataset.nodeId, name: el.querySelector('.shape-name')?.textContent, sub: el.querySelector('.shape-sub')?.textContent, left, right, top, bottom }
}))
/** 그려진 선들 - `[종류, 어디서, 어디로]` */
const links = (detail) => detail.getByTestId('team-members').locator('g[data-link]').evaluateAll((els) => els.map((el) => [el.dataset.link, el.dataset.from, el.dataset.to]))

test('a workflow opens with its steps drawn in the order they run, and the drawing edits nothing', async ({ page }) => {
  const { detail } = await openTeam(page, UAV.meta.name)
  await expect(detail).not.toContainText('4 agents · Workflow')                      // 제목 아래 메타 줄은 없다 - 팀 그림이 말한다
  await expect(detail).toContainText(UAV.meta.description)
  const members = detail.getByTestId('team-members')
  await expect(members.getByTestId('team-member')).toHaveCount(4)
  // 칸의 이름은 하는 일이고 둘째 줄이 맡은 에이전트다. 선은 엣지 하나에 하나다
  const drawn = await cells(detail)
  expect(drawn.map(({ id, name, sub }) => [id, name, sub])).toEqual([
    ['planner', 'Planner', 'Claude Code'], ['cad', 'CAD Agent', 'Claude Code'], ['cfd', 'CFD Agent', 'Codex'], ['reviewer', 'Reviewer', 'Kimi'],
  ])
  expect((await links(detail)).sort()).toEqual([['next', 'cad', 'reviewer'], ['next', 'cfd', 'reviewer'], ['next', 'planner', 'cad'], ['next', 'planner', 'cfd']])
  // 도는 차례대로 왼쪽에서 오른쪽으로 서고, 같은 때 도는 둘은 위아래로 선다
  const [planner, cad, cfd, reviewer] = drawn
  expect(planner.right).toBeLessThan(cad.left)
  expect(cad.left).toBe(cfd.left)
  expect(cad.bottom).toBeLessThan(cfd.top)
  expect(cad.right).toBeLessThan(reviewer.left)
  // 그림에는 고치는 손잡이가 없다 - 차례는 Studio 에서 고친다. 이 폭에서는 그림이 구르지 않는다
  await expect(members.getByRole('button', { name: /^Actions for|^Add|Delete/ })).toHaveCount(0)
  await expect(detail.locator('.react-flow')).toHaveCount(0)
  expect(await members.locator('.shape-scroll').evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
  await expect(detail.getByRole('radiogroup', { name: 'Team views' })).toHaveCount(0)
  await detail.getByTestId('team-actions').click()
  await menu(page, 'Edit team…').click()
  const form = page.getByRole('dialog', { name: 'Edit team' })
  await expect(form).not.toContainText('This team follows a custom workflow.')          // 까닭은 Edit in Studio 의 툴팁이다
  await expect(form.getByRole('checkbox', { name: 'Claude Code' })).toBeDisabled()
  await expect(form.getByRole('button', { name: 'Edit in Studio' })).toHaveAttribute('title', 'This team follows a custom workflow')
  await form.getByRole('button', { name: 'Cancel' }).click()
  await detail.getByRole('button', { name: 'Run with team', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Run team' })).toBeVisible()
})

test('a step opens the page of the agent that runs it, with the mouse and with the keyboard', async ({ page }) => {
  const { detail } = await openTeam(page, UAV.meta.name)
  await detail.getByRole('button', { name: 'CFD Agent (Codex)', exact: true }).click()
  await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Codex', exact: true })).toBeVisible()
  await selectTeam(page, UAV.meta.id)
  await detail.getByRole('button', { name: 'Reviewer (Kimi)', exact: true }).press('Enter')
  await expect(page.getByTestId('agent-detail').getByRole('heading', { level: 1, name: 'Kimi', exact: true })).toBeVisible()
})

test('nested team, function and approval roles stay visible on a workflow', async ({ page }) => {
  const { detail } = await openTeam(page, GATED.meta.name)
  const members = detail.getByTestId('team-members')
  for (const name of ['Claude Code', 'Nested team', 'Function', 'Human approval']) await expect(members).toContainText(name)
  await expect(members.getByRole('button', { name: 'Add agents' })).toHaveCount(0)
  await detail.getByTestId('team-actions').click()
  await menu(page, 'View org chart').click()
  const dialog = page.getByRole('dialog', { name: 'Release gate org chart' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByTestId('org-chart')).toBeVisible()
})

test('recent runs are collapsed, only load the selected team and open a run in Runs', async ({ page }) => {
  const { detail, calls } = await openTeam(page, UAV.meta.name)
  const recent = detail.getByTestId('team-recent-runs')
  await expect(recent.locator('summary')).toHaveText('Recent runs')                    // 접힌 머리에 개수를 싣지 않는다 - 펼치면 셋이다
  await expect(recent.getByTestId('team-recent-run').first()).toBeHidden()
  await recent.locator('summary').click()
  await expect(recent.getByTestId('team-recent-run')).toHaveCount(3)
  await expect(recent.getByTestId('team-recent-run').first()).toContainText('Size the wing for a 2 kg payload')
  expect(new Set(calls.runPages.filter((entry) => entry.startsWith('uav-design:')))).toEqual(new Set(['uav-design:5']))
  await recent.getByTestId('team-recent-run').first().click()
  await expect.poll(() => calls.runDetails).toContain('/api/runs/run_uav_3')
})

test('empty run history and Tasks remain available without Del', async ({ page }) => {
  await page.route('**/api/task-board?**', (route) => route.fulfill({ json: { items: [] } }))
  const { detail } = await openTeam(page, UAV.meta.name, { runs: [], agentsTab: { delProfile: null } })
  const recent = detail.getByTestId('team-recent-runs')
  await recent.locator('summary').click()
  await expect(recent).toContainText('No runs yet')
  const tasks = detail.getByTestId('team-tasks-group')
  await tasks.locator('summary').click()
  await expect(tasks.getByText('No tasks for this team yet')).toBeVisible()
  await expect(detail.getByRole('button', { name: 'Run with team', exact: true })).toBeEnabled()
})

test('Back returns to the list at narrow widths and keyboard can select a workflow', async ({ page }) => {
  await openTeam(page, UAV.meta.name, { viewport: { width: 800, height: 800 } })
  await selectTeam(page, '__home__')
  const row = teamRow(page, GATED.meta.id)
  await row.getByTestId('team-open').press('Enter')
  await expect(page.getByTestId('team-detail').getByRole('heading', { name: GATED.meta.name })).toBeVisible()
})
