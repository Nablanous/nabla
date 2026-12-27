// PR 그림 - Agent Hub · Agent Teams 다듬기(구역 머리 · 여백 · 팀 상세의 머리와 팀 모양)를 라이트 · 다크로 찍는다. 켤 때만 돈다:
//   python scripts/browser_tests.py polish-hub-capture.spec.js --pictures <출력 폴더>
// 로스터 · 얼굴 · 팀 · 연결 · run 은 지어낸 표본의 스텁이고(agentsTab · agentHubFixtures · teamDetailFixtures) 저장하는 것은 없다. 판은 설정 응답의 `theme` 으로만 바꾼다
// (저장하지 않는다). 홈의 카드는 특화 에이전트의 것이고(D769) 팀 상세의 그림은 읽는 모양(`TeamShape`)이다 - 편집 캔버스는 polish-studio-capture 가 찍는다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { stubOwnerName } from './chatFixture.js'
import { openAgents, stubAgentsTab, usageRow } from './agentsTab.js'
import { CONNECTIONS, HUB_ROSTER, HUB_STATUSES, JASON, SPECIALIZED, TEAMS, stubPictures, stubTeams } from './agentHubFixtures.js'
import { openTeam } from './teamDetailFixtures.js'
import { drawn } from './pictures.js'

const output = process.env.NABLA_POLISH_SCREENSHOTS

async function prepare(page, viewport) {
  test.skip(!output, 'Opt-in screenshots - the data on screen is invented')
  mkdirSync(output, { recursive: true })
  // 스텁이 안 받는 API 는 실제 서버로 가지 않는다 - 레일의 Inbox · Needs you 배지까지 빈 값이다. 로그인 상태만 서버의 것이다. 먼저 걸어 뒤의 스텁이 이긴다
  await page.route('**/api/**', (route) => (new URL(route.request().url()).pathname.startsWith('/api/auth/') ? route.continue() : route.fulfill({ json: [] })))
  await page.setViewportSize(viewport)
  await stubOwnerName(page)
  await stubPictures(page)
}

const shot = (page, theme, name, options = {}) => page.screenshot({ path: join(output, `${name}-${theme}.png`), animations: 'disabled', ...options })
const settle = async (page) => { await drawn(page); await page.mouse.move(1439, 899) }

test.use({ reducedMotion: 'reduce' })

for (const theme of ['light', 'dark']) {
  test(`capture the Agent Hub (${theme} theme)`, async ({ page }) => {
    await prepare(page, { width: 1440, height: 1000 })
    await stubAgentsTab(page, { roster: HUB_ROSTER, statuses: HUB_STATUSES, personalAgents: [JASON], connections: CONNECTIONS, theme,
      usageAgents: [usageRow('claude-code', [{ id: 'five_hour', label: '5h', percent: 42, resets_at: new Date(Date.now() + 3 * 3600e3).toISOString() }])] })
    await stubTeams(page, TEAMS)
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.locator('.agent-card')).toHaveCount(SPECIALIZED.length)
    await expect(page.getByTestId('team-row')).toHaveCount(TEAMS.length)
    await settle(page)
    await shot(page, theme, 'hub-overview')
  })

  test(`capture the empty Agent Hub (${theme} theme)`, async ({ page }) => {
    await prepare(page, { width: 1440, height: 900 })
    await stubAgentsTab(page, { roster: [], statuses: {}, theme })
    await stubTeams(page, [])
    await openAgents(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(page.getByTestId('agents-heading')).toBeVisible()
    await expect(page.getByTestId('teams-group-add')).toBeVisible()
    await settle(page)
    await shot(page, theme, 'hub-empty')
  })

  test(`capture a team (${theme} theme)`, async ({ page }) => {
    await prepare(page, { width: 1440, height: 900 })
    const { detail } = await openTeam(page, 'UAV design', { viewport: { width: 1440, height: 900 }, agentsTab: { theme } })
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(detail.locator('[data-testid="team-member"][data-node-id="planner"]')).toContainText('Claude Code')
    await settle(page)
    await shot(page, theme, 'team-shape')

    await detail.getByTestId('team-recent-runs').locator('summary').click()
    await expect(detail.getByTestId('team-recent-run').first()).toBeVisible()
    await settle(page)
    await shot(page, theme, 'team-runs')
  })
}
