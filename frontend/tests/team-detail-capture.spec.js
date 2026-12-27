// Teams 상세와 최근 실행을 두 테마에서 기록한다.
//   python scripts/browser_tests.py team-detail-capture.spec.js --pictures <출력 폴더>
// 모든 API 가 스텁이다(teamDetailFixtures). 보기 줄이 없는 옛 빌드에서는 열린 상세 한 장(`before`)만 찍는다. 판은 격리된 브라우저의 첫 테마로 정한다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { openTeam, TEAMS } from './teamDetailFixtures.js'
import { FANOUT_TEAM, HUB_ROSTER, HUB_STATUSES, RESEARCH_TEAM, SPECIALIZED, stubComputerName, stubPictures } from './agentHubFixtures.js'
import { backToHub, selectTeam, teamRow } from './agentHub.js'
import { drawn } from './pictures.js'

const research = {
  ...RESEARCH_TEAM,
  graph: { ...RESEARCH_TEAM.graph, edges: [] },
  policy: { orchestration: { mode: 'dynamic', conductor: 'research' } },
}

test.use({ reducedMotion: 'reduce' })

for (const theme of ['light', 'dark']) {
  test(`capture the team detail views (${theme} theme)`, async ({ page }) => {
    const output = process.env.NABLA_TEAM_DETAIL_SCREENSHOTS
    test.skip(!output, 'Opt-in screenshots - every API response is a stub')
    mkdirSync(output, { recursive: true })
    await page.addInitScript((choice) => localStorage.setItem('nabla.theme', choice), theme)
    await stubComputerName(page)
    await stubPictures(page)
    const { detail } = await openTeam(page, 'UAV design', {
      viewport: { width: 1440, height: 900 }, teams: [research, ...TEAMS, FANOUT_TEAM], agentsTab: { roster: HUB_ROSTER, statuses: HUB_STATUSES },
    })
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(detail.getByTestId('team-member')).toHaveCount(4)                  // 제목 아래 메타 줄은 걷었다 - 멤버 목록이 말한다
    // 로스터가 도착하기 전의 첫 그림은 실행체가 agent_ref 그대로다 - 이름이 선 뒤에 찍는다
    await expect(detail.locator('[data-testid="team-member"][data-node-id="planner"]')).toContainText('Claude Code')
    await page.mouse.move(0, 899)
    const shot = async (name) => { await drawn(page); await page.screenshot({ path: join(output, `team-detail-${name}-${theme}.png`), animations: 'disabled' }) }
    await shot('workflow')
    await detail.getByTestId('team-recent-runs').locator('summary').click()
    await expect(detail.getByTestId('team-recent-run').first()).toBeVisible()
    await shot('runs')
    await selectTeam(page, 'release-gate')
    const gated = page.getByTestId('team-detail')
    await expect(gated.getByTestId('team-members')).toContainText('Human approval')
    await shot('workflow-with-approval')
    await backToHub(page)
    await expect(page.getByTestId('agent-teams-heading')).toContainText('Agent Teams')
    await expect(teamRow(page, 'research-scan').getByTestId('team-open')).toHaveAttribute('title', /· Dynamic/)   // 팀의 모양은 카드의 툴팁이다
    await expect(teamRow(page, 'uav-design').getByTestId('team-open')).toHaveAttribute('title', /· Workflow/)
    await expect(page.locator('.agent-card')).toHaveCount(SPECIALIZED.length)
    await drawn(page)
    await page.mouse.move(0, 899)
    await page.screenshot({ path: join(output, `agent-hub-${theme}.png`), animations: 'disabled' })
    await selectTeam(page, 'research-scan')
    await expect(detail.getByTestId('team-member')).toHaveCount(3)
    await expect(detail.getByTestId('team-members')).toContainText('Lead')
    await page.mouse.move(0, 899)
    await shot('dynamic')
  })
}
