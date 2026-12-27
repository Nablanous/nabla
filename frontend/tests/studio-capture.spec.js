// 문서 그림 - Studio 의 캔버스와 Agent Hub 의 팀 한 장. 지어낸 표본의 실제 제품 화면이고 격리 mock 인스턴스에서만 켠다: NABLA_STUDIO_SCREENSHOTS=<출력 폴더> NABLA_MOCK_E2E=1.
// 앱에 실린 Development 팀(D812)을 더해 그 에이전트들의 얼굴로 찍는다. 캔버스의 팀은 같은 에이전트로 여기서 심고, 만든 것은 끝에 모두 지운다.
import { test, expect } from './nablaTest.js'
import { join } from 'node:path'
import { mkdirSync } from 'node:fs'
import { openStudioTeam, studioRoot } from './studio.js'
import { openAgentTeams, selectTeam } from './agentHub.js'
import { authHeaders } from './auth.js'
import { removeAgent, removeTeam } from './cleanup.js'
import { expectRosterLoaded } from './frame.js'
import { drawn } from './pictures.js'
import { engineRow, engineStatus } from './engineFixture.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const READY = 'development'
const MADE = ['tech_lead', 'developer', 'test_engineer', 'code_reviewer']
const T = { mode: 'relay', payload: 'full' }
const node = (id, agent, title, x, y, extra = {}) => ({ id, agent_ref: agent, role: { title }, role_prompt: `Act as ${title}`, position: { x, y }, ...extra })
// 기획 → 구현 → 검토와 시험이 나란히 → 정리. 검토가 통과시킬 때까지 구현으로 되돌린다
const DELIVERY = {
  meta: { id: 'feature-delivery', name: 'Feature delivery', version: 1, status: 'draft', description: 'Plan a feature, build it, check it until it passes, then write the notes' },
  graph: {
    nodes: [node('planner', 'tech_lead', 'Plans the change', 0, 110), node('builder', 'developer', 'Builds it', 320, 110),
      node('reviewer', 'code_reviewer', 'Reviews it', 640, 0, { output_contract: 'structured_json', output_schema: { verdict: 'pass|revise' } }),
      node('tester', 'test_engineer', 'Runs the tests', 640, 220), node('writer', 'claude', 'Writes the notes', 960, 110)],
    edges: [{ from: 'planner', to: 'builder', transfer: T }, { from: 'builder', to: 'reviewer', transfer: T }, { from: 'builder', to: 'tester', transfer: T },
      { from: 'reviewer', to: 'builder', condition: "output.verdict == 'revise'", max_iterations: 2, transfer: T },
      { from: 'reviewer', to: 'writer', condition: "output.verdict == 'pass'", transfer: T }, { from: 'tester', to: 'writer', transfer: T }],
    parallel_groups: [], final_output: 'writer',
  },
  policy: { max_parallel: 2, on_node_failure: 'abort', retry_per_node: 0 },
}

test.use({ reducedMotion: 'reduce' })
test.afterEach(async ({ request }) => {
  if (!process.env.NABLA_STUDIO_SCREENSHOTS || process.env.NABLA_MOCK_E2E !== '1') return
  for (const id of [DELIVERY.meta.id, READY]) await removeTeam(request, id)
  for (const id of MADE) await removeAgent(request, id)
})

test('capture Team and Studio guide screens', async ({ page, request }) => {
  const output = process.env.NABLA_STUDIO_SCREENSHOTS
  test.skip(!output || process.env.NABLA_MOCK_E2E !== '1', 'Opt-in screenshots on an isolated mock instance')
  mkdirSync(output, { recursive: true })
  const added = await request.post(`${API}/api/ready-teams/${READY}/add`)      // 사람의 문이라 로그인한 화면의 세션으로 부른다
  expect(added.ok(), await added.text()).toBe(true)
  expect([...(await added.json()).agents].sort()).toEqual([...MADE].sort())
  const saved = await request.post(`${API}/api/structures`, { headers: authHeaders(), data: DELIVERY })
  expect(saved.ok(), await saved.text()).toBe(true)
  // 목록에는 그림의 두 팀만 선다 - 시험 준비가 심는 팀(global-setup.js)은 뺀다
  await page.route((url) => url.pathname === '/api/structures', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    return route.fulfill({ response, json: (await response.json()).filter((row) => [DELIVERY.meta.id, READY].includes(row.meta?.id)) })
  })
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({ json: { added: [], disabled_models: [] } }))
  // 설치본에는 채팅 엔진이 늘 있다 - 팀의 머리에 Chat 단추가 함께 선다
  await page.route('**/api/engine/status', (route) => route.fulfill({ json: engineStatus() }))
  await page.route('**/api/engine/agents', (route) => route.fulfill({ json: { revision: 'r1', agents: [engineRow(`squad--${READY}`, 'Development', { kind: 'team', teamId: READY, enabled: true })] } }))
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expectRosterLoaded(page)
  await openAgentTeams(page)
  await selectTeam(page, READY)
  await expect(page.getByTestId('team-detail').getByTestId('team-member')).toHaveCount(MADE.length)
  await expect(page.getByTestId('team-chat')).toBeEnabled()
  await drawn(page)
  await page.mouse.move(0, 899)
  await page.screenshot({ path: join(output, 'web-team.png'), animations: 'disabled' })
  await openStudioTeam(page, DELIVERY.meta.id)
  await expect(studioRoot(page).locator('.react-flow__node')).toHaveCount(DELIVERY.graph.nodes.length)
  await studioRoot(page).locator('.react-flow__controls-fitview').click()
  await drawn(page)
  await page.mouse.move(0, 899)
  await page.screenshot({ path: join(output, 'web-studio.png'), animations: 'disabled' })
})
