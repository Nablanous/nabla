import { expectStudioSaved, openStudioTeam, openTeamSettings } from './studio.js'
// S1 node-edge-diet(2026-09-04) — 캡션은 역할 + 하네스, 인스펙터는 선택이 있을 때만, 팀 설정은 Configure 뒤,
// 노드 인스펙터는 머리의 Role title → Agent → Instructions, 엣지에는 승인 토글과 인계 봉투. 실모델은 부르지 않는다.
// ⚠️ 캡션의 하네스명은 서버(`GET /api/registry/roster` 의 harness_name)가 준다 — 상주 backend 가 옛 코드면 여기서 빨강이다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

test.describe('S1 node-edge-diet', () => {
  test('caption shows role + harness, inspector collapses, Configure opens team settings, edge approval and handoff round-trip', async ({ page, request }) => {
    const id = 's1diet_' + Math.random().toString(36).slice(2, 8)
    const team = {
      meta: { id, name: `S1 diet ${id}`, version: 1, status: 'draft' },
      graph: {
        nodes: [
          { id: 'a', agent_ref: 'claude', role_prompt: 'first', role: { title: 'Planner' } },
          { id: 'b', agent_ref: 'claude', role_prompt: 'second' },
        ],
        edges: [{ from: 'a', to: 'b', transfer: { mode: 'relay', payload: 'full' } }],
        parallel_groups: [],
        final_output: 'b',
      },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    const mk = await request.post(`${API}/api/structures`, { data: team })
    expect(mk.ok()).toBeTruthy()
    try {
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, { label: `S1 diet ${id}` })

      // 캡션 — 1행 역할 제목, 2행 하네스 표시명(옛 `a · claude` 꼴이 아니다)
      const tileA = page.locator('.react-flow__node').filter({ hasText: 'Planner' }).first()
      await expect(tileA).toBeVisible({ timeout: 10000 })
      await expect(tileA).toContainText('Claude Code')   // 캡션 2행은 로스터 name(S10) — 카탈로그의 'Claude' 가 아니다
      await expect(tileA).not.toContainText('a · claude')

      // 선택이 없으면 인스펙터가 없다 — `⋯ › Team settings…` 가 팀 설정을 연다
      await expect(page.locator(INSPECTOR)).toHaveCount(0)
      await openTeamSettings(page)
      const inspector = page.locator(INSPECTOR)
      await expect(inspector.getByText('Team settings')).toBeVisible()
      await inspector.getByRole('button', { name: 'Close' }).click()
      await expect(page.locator(INSPECTOR)).toHaveCount(0)

      // 노드 인스펙터 — 머리에 Role title, Agent 줄에 에이전트 이름, Instructions, Scope 없음
      await tileA.click()
      await expect(inspector.getByRole('textbox', { name: 'Role title', exact: true })).toHaveValue('Planner')
      await expect(inspector.getByTestId('node-agent-row')).toContainText('Claude Code')
      await expect(inspector.getByText('Instructions', { exact: true })).toBeVisible()
      await expect(inspector.getByText('System prompt')).toHaveCount(0)
      await expect(inspector.getByPlaceholder(/^Scope/)).toHaveCount(0)

      // 엣지 인스펙터 — 승인 토글과 인계 봉투 → Save → 서버 왕복
      await page.locator('.react-flow__edge').first().click({ force: true })
      const approval = inspector.getByLabel('Requires human approval')
      await expect(approval).toBeVisible()
      await approval.check()
      await inspector.getByRole('textbox', { name: 'Goal', exact: true }).fill('ship the thing')   // 칸 이름은 Goal, 자리표시는 예시뿐이다
      await page.getByRole('button', { name: 'Save', exact: true }).click()
      await expectStudioSaved(page, { timeout: 8000 })
      const got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.edges[0].approval).toBe(true)
      expect(got.graph.edges[0].handoff?.goal).toBe('ship the thing')
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })
})
