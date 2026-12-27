// 검토 루프 3 — 새 팀 입구(셀렉트 · Build 홈) · 검증 이슈 목록. 라이브 인스턴스, 실모델 Run 은 누르지 않고 팀도 저장하지 않는다.
// S2 build-home(2026-09-04): Library 탭이 없어져 입구가 바뀌었다 — 저장한 팀은 Build 홈의 카드다.
// 출하 프리셋 · 패턴(Templates 서랍)은 2026-10-11 에 걷혔다 — 그 위의 Open in Studio · Save as new team 을 재던 두 시험도 같이 나갔다.
// 새 팀은 이름을 묻지 않고 `Untitled team` 로 열린다(D532) — 이름은 첫 Save 가 묻는다(이 스펙은 저장하지 않는다).
// 노드가 없는 새 팀은 검증하지 않는다(빨간 '2 errors' 대신 중립 안내) — 이슈 목록은 노드를 놓은 뒤에 잰다.
import { test, expect } from './nablaTest.js'
import { openAgentTeams, chooseNewWorkflow } from './agentHub.js'
import { UNTITLED_TEAM, studioRoot, studioTeamId, teamSwitcher, teamName } from './studio.js'

const askBox = (page) => page.getByTestId('ask-box')

test.describe('review 3 — Build entry points', () => {
  test('New team from the selector opens a neutral empty canvas without asking a name; nodes bring the issues button and its list', async ({ page }) => {
    await page.goto('/')
    await openAgentTeams(page)
    await chooseNewWorkflow(page)
    await expect(askBox(page)).toHaveCount(0)
    // 빈 캔버스 안내 + 팀 고르기의 미저장 항목(`Unsaved`)
    await expect(page.getByText('Empty canvas')).toBeVisible()
    expect(await studioTeamId(page)).toMatch(/^draft_/)
    await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
    await teamSwitcher(page).click()
    await expect(studioRoot(page).locator('[role="option"][aria-selected="true"]')).toContainText('Unsaved')
    await page.keyboard.press('Escape')
    // 노드가 없으면 검증하지 않는다 — 오류 표시도 툴바의 안내 글도 없고(빈 캔버스가 말한다), 저장할 것이 없으니 Save 는 서지 않고 Run 은 까닭을 단 채 꺼져 있다
    await expect(page.getByTestId('studio-toolbar')).not.toContainText('Add a node to start')
    await expect(page.getByTestId('issues-button')).toHaveCount(0)
    await expect(page.getByTestId('studio-save')).toHaveCount(0)
    const run = page.getByTestId('studio-run')
    await expect(run).toBeDisabled()
    await expect(run).toHaveAttribute('title', 'Add at least one node first')
    // 잇지 않은 노드 둘 — 둘째는 최종 노드에 닿지 않는다는 경고를 받는다. 로스터의 앞 두 에이전트(하나뿐이면 같은 에이전트 둘)
    for (const pick of [0, 1]) {
      await page.getByTestId('studio-add').click()
      const menu = page.getByRole('dialog', { name: 'Add node' })
      const agents = menu.locator('[data-agent-id]')
      await expect(agents.first()).toBeVisible()
      await agents.nth(Math.min(pick, (await agents.count()) - 1)).click()
      await expect(menu).toBeHidden()
    }
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(2)
    await expect(page.getByText('Empty canvas')).toHaveCount(0)
    await expect(page.getByTestId('studio-save')).toBeVisible()
    await expect(run).toBeEnabled()
    // 버튼을 누르면 접근성 트리에 잡히는 목록이 뜬다(검토 3 #7)
    const issuesBtn = page.getByTestId('issues-button')
    await expect(issuesBtn).toBeVisible({ timeout: 8000 })
    await issuesBtn.click()
    const list = page.getByTestId('issues-list')
    await expect(list).toBeVisible()
    const items = list.getByRole('listitem')
    expect(await items.count()).toBeGreaterThan(0)
    await expect(list).toContainText('does not contribute to final_output')
    await expect(issuesBtn).toHaveAttribute('aria-expanded', 'true')
  })

  test('Build home "+ New team" opens an empty canvas', async ({ page }) => {
    await page.goto('/')
    await openAgentTeams(page)
    // 팀이 있으면 머리의 `+ New team`, 하나도 없으면 가운데 `New team` — 어느 쪽이든 같은 길이다
    await chooseNewWorkflow(page)
    await expect(page.getByText('Empty canvas')).toBeVisible({ timeout: 8000 })
    await expect(askBox(page)).toHaveCount(0)
    expect(await studioTeamId(page)).toMatch(/^draft_/)
    // Teams 로 돌아가면 미저장 변경이 없으므로 바로 홈이다
    await page.getByTestId('studio-close').click()
    await expect(page.getByTestId('team-list')).toBeVisible()
    await expect(page.getByTestId('builder-studio')).toHaveCount(0)
  })
})
