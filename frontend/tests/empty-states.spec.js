// 빈 화면에는 제목과 주 동작만 둔다(2026-10-05) — Build 홈 · Runs 의 빈 화면에 설명 문단이 없는지 응답을 비워 잰다. 응답은 전부 route 로
// 주므로 백엔드 데이터와 상관없이 돈다(상주에서 돌려도 아무것도 만들지 않는다). Chat 의 빈 화면은 `chat-model-chips.spec.js` ·
// `first-run.spec.js` 가, 나머지 빈 자리의 소스 쪽 규칙은 `tests/governance/test_empty_state_rule.py` 가 잰다.
import { test, expect } from './nablaTest.js'
import { openAgentTeams } from './agentHub.js'
import { pickTab } from './frame.js'

async function fakeApi(page) {
  await page.route('**/api/**', async (route) => {
    if (new URL(route.request().url()).pathname.startsWith('/api/auth/')) return route.continue()
    const path = new URL(route.request().url()).pathname
    if (path === '/api/runs/summary') return route.fulfill({ json: { total: { runs: 0, tokens: 0, cost_usd: 0 }, today: { runs: 0, cost_usd: 0 } } })
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } })
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [] } })
    if (path === '/api/runs/active') return route.fulfill({ json: { runs: [] } })
    if (path === '/api/settings') return route.fulfill({ json: {} })
    return route.fulfill({ json: [] })
  })
}

test('the Build home with no teams shows its title and the action, no paragraph', async ({ page }) => {
  await fakeApi(page)
  await page.goto('/')
  await openAgentTeams(page)
  const home = page.getByTestId('team-list')
  await expect(home).toBeVisible()
  await expect(home).toHaveText('No teams yet')
  await expect(page.getByTestId('agent-teams-section').getByTestId('teams-group-add')).toHaveText('New team')
})

test('the Runs tab with no runs says so once in the list and asks for no choice on the right', async ({ page }) => {
  await fakeApi(page)
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await expect(page.getByText('No runs yet', { exact: true })).toHaveCount(1)
  await expect(page.getByText('No runs yet', { exact: true })).toBeVisible()
  await expect(page.getByText('Select a run', { exact: true })).toHaveCount(0)
})
