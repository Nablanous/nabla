// PR 그림 - Studio 다듬기(머리줄의 높이 · 여백 · 이동 경로, 첫 화면의 칸 맞춤과 구역 머리)와 Agent Hub › Advanced agent setup 의 만들기 폼(D769 까지 Studio 의 화면이었다)을
// 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py polish-studio-capture.spec.js --pictures <출력 폴더>
// 로스터 · 팀 목록은 지어낸 표본의 스텁이고(agentsTab · agentHubFixtures) 저장하는 것은 없다. 판은 설정 응답의 `theme` 으로만 바꾼다(저장하지 않는다).
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { stubOwnerName } from './chatFixture.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { HUB_ROSTER, HUB_STATUSES, TEAMS, stubPictures, stubTeams } from './agentHubFixtures.js'
import { chooseWay, openCreateAgent } from './addAgent.js'
import { openStudio, teamAction } from './agentHub.js'
import { drawn } from './pictures.js'

const output = process.env.NABLA_POLISH_SCREENSHOTS
const studio = (page) => page.getByTestId('builder-studio')

async function open(page, theme) {
  test.skip(!output, 'Opt-in screenshots - the roster and the team list are stubs')
  mkdirSync(output, { recursive: true })
  // 스텁이 안 받는 API 는 실제 서버로 가지 않는다 - 레일의 Inbox · Needs you 배지까지 빈 값이다. 로그인 상태만 서버의 것이다. 먼저 걸어 뒤의 스텁이 이긴다
  await page.route('**/api/**', (route) => (new URL(route.request().url()).pathname.startsWith('/api/auth/') ? route.continue() : route.fulfill({ json: [] })))
  await stubOwnerName(page)
  await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES })
  await stubPictures(page)
  await stubTeams(page, TEAMS)
  await page.route((url) => url.pathname.startsWith('/api/structures/'), (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3] || '')
    const doc = TEAMS.find((s) => s.meta.id === id)
    return doc ? route.fulfill({ json: doc }) : route.fulfill({ status: 404, json: { detail: 'not found' } })
  })
  await page.route('**/api/settings', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: { theme } }) : route.fulfill({ json: {} })))
  await openAgents(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
}

const shot = async (page, theme, name) => {
  await drawn(page)
  await page.mouse.move(1439, 899)
  await page.screenshot({ path: join(output, `${name}-${theme}.png`), animations: 'disabled' })
}

test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

for (const theme of ['light', 'dark']) {
  test(`capture Create an agent (${theme} theme)`, async ({ page }) => {
    await open(page, theme)
    const surface = await openCreateAgent(page)
    await expect(surface).toHaveAttribute('data-step', 'way')
    await shot(page, theme, 'hub-create-ways')

    await chooseWay(surface, 'command')
    await expect(surface.getByTestId('agent-command')).toBeVisible()
    await shot(page, theme, 'hub-create-form')
  })

  test(`capture the Studio pages (${theme} theme)`, async ({ page }) => {
    await open(page, theme)
    await openStudio(page)
    await expect(studio(page)).toHaveAttribute('data-mode', 'workflows')
    await expect(studio(page).getByTestId('workflow-row')).toHaveCount(TEAMS.length)
    await shot(page, theme, 'studio-workflows')

    await studio(page).getByTestId('workflow-new').click()
    await expect(studio(page).getByTestId('empty-canvas')).toBeVisible()
    await shot(page, theme, 'studio-blank-canvas')
  })

  test(`capture a team on the canvas (${theme} theme)`, async ({ page }) => {
    await open(page, theme)
    await teamAction(page, 'Build and review', 'Edit')
    await expect(studio(page).locator('.react-flow__node')).toHaveCount(4)
    await shot(page, theme, 'studio-canvas')

    await studio(page).locator('.react-flow__node[data-id="coder"]').click()
    await expect(page.getByTestId('inspector')).toBeVisible()
    await shot(page, theme, 'studio-inspector')
  })
}
