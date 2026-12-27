// PR 그림 - Create an agent 의 두 단계(D769 부터 Agent Hub › Advanced agent setup) · Studio 의 첫 화면 · 이름 없이 연 빈 캔버스 · 첫 Save 의 이름 상자(D532)를
// 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py studio-ux-capture.spec.js --pictures <출력 폴더>
// 로스터 · 팀 목록은 지어낸 표본의 스텁이고(agentsTab.js · agentHubFixtures.js) 저장하는 것은 없다 - 이름 상자는 찍고 닫는다. 판은 설정 응답의 `theme` 으로만 바꾼다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { chooseWay, openCreateAgent } from './addAgent.js'
import { openStudio } from './agentHub.js'
import { HUB_ROSTER, HUB_STATUSES, TEAMS, stubPictures, stubTeams } from './agentHubFixtures.js'
import { drawn } from './pictures.js'

const output = process.env.NABLA_STUDIO_UX_SCREENSHOTS
const studio = (page) => page.getByTestId('builder-studio')

async function open(page, theme) {
  test.skip(!output, 'Opt-in screenshots - the roster and the team list are stubs')
  mkdirSync(output, { recursive: true })
  await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES })
  await stubPictures(page)
  await stubTeams(page, TEAMS)
  await page.route('**/api/settings', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { theme } }) : route.fulfill({ json: {} })))
  await openAgents(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
}

async function shot(page, theme, name) {
  await drawn(page)
  await page.mouse.move(1439, 899)
  await page.screenshot({ path: join(output, `studio-ux-${name}-${theme}.png`), animations: 'disabled' })
}

test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

for (const theme of ['light', 'dark']) {
  test(`capture Create an agent and the Studio pages (${theme} theme)`, async ({ page }) => {
    await open(page, theme)
    const surface = await openCreateAgent(page)
    await expect(surface).toHaveAttribute('data-step', 'way')
    await shot(page, theme, '01-create-agent-ways')
    await chooseWay(surface, 'command')
    await expect(surface.getByTestId('agent-command')).toBeVisible()
    await shot(page, theme, '02-create-agent-form')
    await page.getByTestId('agent-hub-advanced-back').click()

    await openStudio(page)
    await expect(studio(page)).toHaveAttribute('data-mode', 'workflows')
    await expect(studio(page).getByTestId('workflow-row')).toHaveCount(TEAMS.length)
    await shot(page, theme, '03-start-page')

    await studio(page).getByTestId('workflow-new').click()
    await expect(studio(page).getByTestId('empty-canvas')).toBeVisible()
    await shot(page, theme, '04-new-workflow-blank')

    await studio(page).getByTestId('empty-canvas').getByRole('button', { name: 'Add node', exact: true }).click()
    await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="claude-code"]').click()
    await studio(page).getByTestId('studio-save').click()
    const ask = page.getByTestId('ask-box')
    await expect(ask.getByRole('textbox', { name: 'Name this team', exact: true })).toBeFocused()
    await shot(page, theme, '05-first-save-name')
    await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  })
}
