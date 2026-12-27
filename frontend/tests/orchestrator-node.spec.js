// orchestrator 노드(D194, PRD orchestration §5 · 수용 기준 N3 · N4) — 캔버스의 Orchestrator 표지, 고르기 목록의 계산된 Recommended,
// 자격이 모자란 에이전트의 까닭 한 줄, 풀의 Assign workers. Run 은 누르지 않는다(실모델을 부르지 않는다).
// 표지 · 자격 칸은 서버가 로스터 응답에 계산해 싣는다(agent_profiles.recommendations · roster_eligibility) — 그 계산은 파이썬 시험이 잰다
// (tests/model/test_recommendations.py · tests/engine/test_orchestrator_rules.py). 여기서는 화면이 **계산된 행에만** 그리는지 본다. 그래서
// 로스터 응답을 route 로 받아 정해진 칸(합성)을 얹는다 — 인스턴스의 벤치마크 캐시 · 설치 상태로 결과가 갈리지 않게. 프로필 응답은 비운다
// (liveData 가 빈 표지를 프로필의 것으로 채우는 길이 있다).
// 팀은 API 로 심고 afterEach 에서 걷는다(cleanup.js — orchestration-toggles.spec.js 와 같은 규칙).
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { INSPECTOR } from './selectors.js'
import { expectStudioSaved, openStudioTeam } from './studio.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const T = { mode: 'relay', payload: 'full' }
const created = []

const FIT = 'Subtask lists may not parse: this agent has no enforced structured output'
const AUTO_WHY = 'Its own sub-agents cannot be turned off here'
const OK = { ok: true, reason: null, code: null }

// 로스터 행에 얹는 계산 칸(합성) — codex 만 표지를 받고, agy 는 orchestrator 자리의 까닭을, kimi 는 터미널 자리에서만 자동 배정의 까닭을
// 갖는다(서버는 자리의 전송로마다 따로 잰다 — 시험의 워커 템플릿은 claude 라 자리가 터미널이다)
function decorate(rows) {
  const list = Array.isArray(rows) ? rows : rows?.agents || []
  return list.map((a) => ({
    ...a,
    recommended: a.id === 'codex'
      ? [{ for: 'orchestrator_eligible', basis: 'public', source: 'epoch', badge: 'Recommended', tooltip: 'Recommended for orchestrator seats (test)' },
         { for: 'general', basis: 'public', source: 'epoch', badge: 'Recommended', tooltip: 'Recommended overall (test)' }]
      : [],
    eligibility: {
      orchestrator: a.id === 'agy' ? { ok: false, reasons: [FIT], codes: ['structured_output'] } : { ok: true, reasons: [], codes: [] },
      auto_worker: {
        headless: OK,
        pty: a.id === 'kimi' ? { ok: false, reason: AUTO_WHY, code: 'capability_missing' } : OK,
      },
    },
  }))
}

async function decorateRoster(page) {
  await page.route('**/api/registry/roster', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const res = await route.fetch()
    await route.fulfill({ response: res, json: decorate(await res.json()) })
  })
  await page.route('**/api/registry/profiles**', (route) => route.fulfill({ json: { agents: [] } }))
}

function seed(prefix, nodes, edges, final) {
  const id = prefix + Math.random().toString(36).slice(2, 8)
  return {
    meta: { id, name: `Orchestrator ${id}`, version: 1, status: 'draft' },
    graph: { nodes, edges, parallel_groups: [], final_output: final },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

const agent = (id, extra = {}) => ({ id, agent_ref: 'claude', role_prompt: `be ${id}`, role: { title: id }, ...extra })
const json = (schema) => ({ output_contract: 'structured_json', output_schema: schema })

const supervisorTeam = () => seed('orch_sup_',
  [agent('manager', { dispatch: true, ...json({ next: 'builder|done' }) }), agent('builder')],
  [{ from: 'manager', to: 'builder', condition: "output.next == 'builder'", transfer: T },
    { from: 'builder', to: 'manager', max_iterations: 3, transfer: T }],
  'manager')

const poolTeam = () => seed('orch_pool_',
  [agent('lead', json({ subtasks: 'list', final_answer: 'str' })), agent('worker', { is_template: true, pool: ['codex', 'kimi'] })],
  [{ from: 'lead', to: 'worker', spawn: { from_field: 'subtasks', max_instances: 3 }, transfer: T },
    { from: 'worker', to: 'lead', max_iterations: 1, transfer: T }],
  'lead')

async function open(page, request, team) {
  const mk = await request.post(`${API}/api/structures`, { data: team })
  expect(mk.ok()).toBeTruthy()
  created.push(team.meta.id)
  await decorateRoster(page)
  await page.goto('/')
  await openStudioTeam(page, { label: team.meta.name })
  await expect(page.locator('.react-flow__node').first()).toBeVisible({ timeout: 10000 })
  return page.locator(INSPECTOR)
}

async function save(page, request, id) {
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expectStudioSaved(page, { timeout: 8000 })
  return (await request.get(`${API}/api/structures/${id}`)).json()
}

const tile = (page, title) => page.locator('.react-flow__node').filter({ hasText: title }).first()
// 감독자 토글과 에이전트 풀은 노드 인스펙터의 접힌 Advanced › Execution 안이다 - 노드를 고를 때마다 패널이 새로 서므로 다시 연다
async function openAdvanced(inspector) {
  const header = inspector.getByRole('button', { name: /^Advanced/ })
  if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click()
}

test.describe('orchestrator node', () => {
  test.afterEach(async ({ page, request }) => {
    // 시험이 끝날 때 아직 도는 로스터 다시 읽기(liveData 의 갱신)가 route 안에서 터지지 않게 먼저 걷는다
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    for (const id of created.splice(0)) await removeTeam(request, id)
  })

  test('the Orchestrator badge sits only on the supervisor and the pool leader', async ({ page, request }) => {
    await open(page, request, supervisorTeam())
    await expect(tile(page, 'manager').getByTestId('orchestrator-badge')).toBeVisible()
    await expect(tile(page, 'manager').getByTestId('orchestrator-badge')).toHaveText('Orchestrator')
    await expect(tile(page, 'builder').getByTestId('orchestrator-badge')).toHaveCount(0)

    await openStudioTeam(page, '__home__')
    await open(page, request, poolTeam())
    await expect(tile(page, 'lead').getByTestId('orchestrator-badge')).toBeVisible()
    await expect(tile(page, 'worker').getByTestId('orchestrator-badge')).toHaveCount(0)
  })

  test('Recommended appears only on computed rows, and an agent short of the seat stays pickable with its reason', async ({ page, request }) => {
    const team = supervisorTeam()
    const inspector = await open(page, request, team)
    await tile(page, 'manager').click()
    await inspector.getByRole('button', { name: 'Change', exact: true }).click()
    const row = (id) => inspector.locator(`button[data-agent-id="${id}"]`)
    await expect(row('codex').getByTestId('recommended-badge')).toHaveText('Recommended')
    await expect(row('kimi').getByTestId('recommended-badge')).toHaveCount(0)
    await expect(row('agy').getByTestId('pick-reason')).toHaveText(FIT)
    await expect(row('agy')).toBeEnabled()
    await row('agy').click()
    await expect(inspector.getByTestId('orchestrator-fit')).toHaveText(FIT)
    await inspector.getByRole('button', { name: 'Change', exact: true }).click()
    await expect(row('agy')).toHaveAttribute('aria-pressed', 'true')       // 다시 열면 고른 에이전트가 표시돼 있다
    await expect(row('codex')).toHaveAttribute('aria-pressed', 'false')
    const got = await save(page, request, team.meta.id)
    expect(got.graph.nodes.find((n) => n.id === 'manager').agent_ref).toBe('agy')
  })

  test('Assign workers switches the pool to Nabla picks and says why it will not pick some agents', async ({ page, request }) => {
    const team = poolTeam()
    const inspector = await open(page, request, team)
    await tile(page, 'worker').click()
    await openAdvanced(inspector)
    const pool = inspector.getByTestId('agent-pool')
    await expect(pool).toBeVisible()
    await expect(pool.locator('[data-agent-id="codex"]').getByTestId('recommended-badge')).toHaveText('Recommended')
    await expect(pool.getByTestId('pick-reason')).toHaveCount(0)        // Leader picks — 자동 배정의 까닭은 아직 없다
    await inspector.getByLabel('Assign workers').selectOption('auto')
    // 후보(풀과 이 노드의 에이전트)는 칸 아래 글이 아니라 Nabla picks 옵션의 툴팁이 말한다
    await expect(inspector.getByTestId('assign-candidates')).toHaveCount(0)
    await expect(inspector.getByLabel('Assign workers').locator('option[value="auto"]')).toHaveAttribute('title', /from the pool and this node's agent$/)
    await expect(pool.locator('[data-agent-id="kimi"]').getByTestId('pick-reason')).toContainText(AUTO_WHY)
    await expect(pool.locator('[data-agent-id="codex"]').getByTestId('pick-reason')).toHaveCount(0)
    let got = await save(page, request, team.meta.id)
    expect(got.graph.nodes.find((n) => n.id === 'worker').assign).toBe('auto')
    await inspector.getByLabel('Assign workers').selectOption('leader')
    got = await save(page, request, team.meta.id)
    expect(got.graph.nodes.find((n) => n.id === 'worker').assign).toBeUndefined()
  })

  test('turning a node into a supervisor turns its own sub-agents off by default', async ({ page, request }) => {
    const team = supervisorTeam()
    delete team.graph.nodes[0].dispatch
    const inspector = await open(page, request, team)
    await tile(page, 'manager').click()
    await openAdvanced(inspector)
    await inspector.getByTestId('dispatch-toggle').getByLabel('Picks the next worker each round').check()
    const got = await save(page, request, team.meta.id)
    const manager = got.graph.nodes.find((n) => n.id === 'manager')
    expect(manager.dispatch).toBe(true)
    expect(manager.dynamic_workflow).toBe('off')
  })

  // Chat 의 에이전트 고르기에도 같은 표지가 서던 단언은 그 고르기와 함께 걷었다(D654)
  test('the node menu draws the computed badge', async ({ page, request }) => {
    await open(page, request, supervisorTeam())
    await page.getByTestId('studio-add').click()
    const menu = page.getByRole('dialog', { name: 'Add node' })
    await expect(menu.locator('button[data-agent-id="codex"]').getByTestId('recommended-badge')).toHaveText('Recommended')
    await expect(menu.locator('button[data-agent-id="kimi"]').getByTestId('recommended-badge')).toHaveCount(0)
    await page.keyboard.press('Escape')
  })
})
