import { test, expect } from './nablaTest.js'
import { UAV, openTeam } from './teamDetailFixtures.js'

const TEAM = {
  ...UAV,
  graph: { ...UAV.graph, edges: [] },
  policy: { orchestration: { mode: 'dynamic', conductor: 'planner' } },
}

async function editRole(page) {
  const { detail } = await openTeam(page, UAV.meta.name, { teams: [TEAM] })
  const row = detail.getByTestId('team-member').filter({ hasText: 'Reviewer' })
  await row.getByRole('button', { name: 'Actions for Kimi' }).click()
  await page.getByTestId('context-menu').getByRole('menuitem', { name: 'Edit role…' }).click()
  return page.getByRole('dialog', { name: 'Edit role' })
}

test('Edit role keeps the opening base version and preserves the draft on a conflict', async ({ page }) => {
  const role = await editRole(page)
  let attempted
  await page.route((url) => url.pathname === '/api/structures', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    attempted = route.request().postDataJSON()
    return route.fulfill({ status: 409, json: { detail: 'The team was updated elsewhere' } })
  })
  const instructions = role.getByRole('textbox', { name: 'Instructions' })
  await expect(instructions).toHaveValue('Act as Reviewer')
  await instructions.fill('Check every result.')
  await role.getByRole('button', { name: 'Save' }).click()
  await expect(role.getByRole('alert')).toBeVisible()
  await expect(instructions).toHaveValue('Check every result.')
  expect(attempted.base_version).toBe(TEAM.base_version)
  expect(attempted.graph.nodes.at(-1).role_prompt).toBe('Check every result.')
  await role.getByRole('button', { name: 'Cancel' }).click()
  const confirm = page.getByRole('dialog', { name: 'Discard unsaved changes?' })
  await confirm.getByRole('button', { name: 'Cancel' }).click()
  await expect(instructions).toHaveValue('Check every result.')
  await role.getByRole('button', { name: 'Cancel' }).click()
  await confirm.getByRole('button', { name: 'Discard' }).click()
  await expect(role).toHaveCount(0)
})

test('roles in a workflow are read-only and its node settings open in Studio', async ({ page }) => {
  const { detail } = await openTeam(page, UAV.meta.name)
  // 차례가 정해진 팀의 칸에는 ⋯ 도 오른쪽 누름의 메뉴도 없다 - 역할은 Studio 에서 고친다
  const step = detail.locator('[data-testid="team-member"][data-node-id="planner"]')
  await expect(step).toContainText('Planner')
  await step.click({ button: 'right' })
  await expect(page.getByTestId('context-menu')).toHaveCount(0)
  await expect(detail.getByTestId('team-members').getByRole('button', { name: /^Actions for/ })).toHaveCount(0)
  await expect(page.getByRole('dialog', { name: 'Edit role' })).toHaveCount(0)
  await detail.getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()   // 미리보기 아래의 Open in Studio 는 걷었다
  await expect(page.getByTestId('builder-studio')).toBeVisible()
})
