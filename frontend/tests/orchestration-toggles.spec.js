import { expectStudioSaved, openStudioTeam } from './studio.js'
// 오케스트레이션 토글(D137·D138·D139)이 인스펙터에서 켜지고 저장까지 가는가 — 실모델은 부르지 않는다(Run 을 안 누른다).
//   · 노드: 조건 엣지가 나가는 노드에 "Picks the next worker each round"(dispatch), 워커 템플릿에 "Agent pool"(pool) - 둘 다 Advanced › Execution 안
//   · 엣지: 감독자로 돌아오는 엣지는 "Return to manager"(예산만), 루프에 두 토글(fresh_context · share_round),
//           스폰에 "One at a time, passing results forward"(spawn.sequential) - 루프 · 스폰의 토글은 엣지 Advanced 맨 위
// 팀은 API 로 심고 afterEach 에서 걷는다 — `structures/` 는 추적 파일 자리다. try/finally 로 걷으면 시간 초과로 끊긴 테스트의
// 팀이 남는다(2026-09-29 격리 루트에 하나 남았다 — 시간 초과는 테스트 함수를 다시 이어 주지 않는다).
// 걷는 일은 cleanup.js 의 removeTeam 이 한다 — 몇 번 다시 시도하고, 끝내 못 지우면 팀 id 를 대고 경고한다.
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const T = { mode: 'relay', payload: 'full' }
const created = []

function seed(prefix, nodes, edges, final) {
  const id = prefix + Math.random().toString(36).slice(2, 8)
  return {
    meta: { id, name: `Toggles ${id}`, version: 1, status: 'draft' },
    graph: { nodes, edges, parallel_groups: [], final_output: final },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

const agent = (id, extra = {}) => ({ id, agent_ref: 'claude', role_prompt: `be ${id}`, role: { title: id }, ...extra })
const json = (schema) => ({ output_contract: 'structured_json', output_schema: schema })

async function open(page, request, team) {
  const mk = await request.post(`${API}/api/structures`, { data: team })
  expect(mk.ok()).toBeTruthy()
  created.push(team.meta.id)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: team.meta.name })
  await expect(page.locator('.react-flow__node').first()).toBeVisible({ timeout: 10000 })
  return page.locator(INSPECTOR)
}

async function save(page, request, id) {
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expectStudioSaved(page, { timeout: 8000 })
  return (await request.get(`${API}/api/structures/${id}`)).json()
}

const node = (page, title) => page.locator('.react-flow__node').filter({ hasText: title }).first()
// 루프 엣지는 캔버스 위로 크게 도는 경로라 경계 상자의 가운데가 빈 캔버스다 — 좌표 클릭 대신 클릭 이벤트를 직접 보낸다
const pickEdge = (page, i) => page.getByTestId(`rf__edge-e${i}`).dispatchEvent('click')
// 이 토글들은 노드 · 엣지 인스펙터의 접힌 Advanced 안에 있다 - 고를 때마다 패널이 새로 서므로 다시 연다(이미 열려 있으면 그대로)
async function openAdvanced(inspector) {
  const header = inspector.getByRole('button', { name: /^Advanced/ })
  if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click()
}

test.describe('orchestration toggles', () => {
  test.afterEach(async ({ request }) => {
    for (const id of created.splice(0)) await removeTeam(request, id)
  })

  test('dispatch toggle on the manager, and the return edge shows only its budget', async ({ page, request }) => {
    const team = seed('tg_disp_',
      [agent('manager', { ...json({ next: 'builder|done' }) }), agent('builder')],
      [{ from: 'manager', to: 'builder', condition: "output.next == 'builder'", transfer: T },
        { from: 'builder', to: 'manager', max_iterations: 3, transfer: T }],
      'manager')
    const inspector = await open(page, request, team)
    await node(page, 'manager').click()
    await openAdvanced(inspector)
    const toggle = inspector.getByTestId('dispatch-toggle').getByLabel('Picks the next worker each round')
    await expect(toggle).not.toBeChecked()
    await toggle.check()
    const got = await save(page, request, team.meta.id)
    expect(got.graph.nodes.find((n) => n.id === 'manager').dispatch).toBe(true)

    await pickEdge(page, 1)
    await expect(inspector.getByText('Return to manager')).toBeVisible()
    await expect(inspector.getByText('Budget (rounds)')).toBeVisible()
    await expect(inspector.getByText('Loop condition')).toHaveCount(0)

    await node(page, 'builder').click()
    await openAdvanced(inspector)                                           // 펼친 Execution 에서도
    await expect(inspector.getByTestId('advanced-execution')).toBeVisible()
    await expect(inspector.getByTestId('dispatch-toggle')).toHaveCount(0)   // 조건 엣지가 안 나가는 노드에는 없다
  })

  test('loop toggles round-trip through Save', async ({ page, request }) => {
    const team = seed('tg_loop_',
      [agent('writer'), agent('judge', json({ verdict: 'pass|fail' }))],
      [{ from: 'writer', to: 'judge', transfer: T },
        { from: 'judge', to: 'writer', condition: "output.verdict != 'pass'", max_iterations: 2, transfer: T }],
      'writer')
    const inspector = await open(page, request, team)
    await pickEdge(page, 1)
    const advanced = inspector.getByRole('button', { name: /^Advanced/ })
    await expect(advanced).toHaveText('Advanced')
    await openAdvanced(inspector)
    await inspector.getByLabel('Fresh start each round').check()
    await inspector.getByLabel('Share outputs within the loop').check()
    await expect(advanced).toHaveText('Advanced · 2 set')                  // 접어도 켠 토글이 머리에서 보인다
    const got = await save(page, request, team.meta.id)
    expect(got.graph.edges[1].fresh_context).toBe(true)
    expect(got.graph.edges[1].share_round).toBe(true)
  })

  test('sequential spawn and the agent pool round-trip through Save', async ({ page, request }) => {
    const team = seed('tg_pool_',
      [agent('lead', json({ subtasks: 'list', final_answer: 'str' })), agent('worker', { is_template: true })],
      [{ from: 'lead', to: 'worker', spawn: { from_field: 'subtasks', max_instances: 3 }, transfer: T },
        { from: 'worker', to: 'lead', max_iterations: 1, transfer: T }],
      'lead')
    const inspector = await open(page, request, team)
    await pickEdge(page, 0)
    await openAdvanced(inspector)
    await inspector.getByLabel('One at a time, passing results forward').check()

    await node(page, 'worker').click()
    await openAdvanced(inspector)
    const pool = inspector.getByTestId('agent-pool')
    await expect(pool).toBeVisible()
    await pool.getByRole('switch').first().check()
    const got = await save(page, request, team.meta.id)
    expect(got.graph.edges[0].spawn.sequential).toBe(true)
    const w = got.graph.nodes.find((n) => n.id === 'worker')
    expect(Array.isArray(w.pool) && w.pool.length).toBe(1)
  })
})
