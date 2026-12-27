// 동적 팀(D644) — Team settings 의 How it runs 가 팀을 고정 워크플로와 에이전트 풀 사이에서 바꾸고, 동적 팀의 끝난 run 은
// 지휘자가 회차마다 고른 패턴과 멤버를 한 줄로 보인다. Run 을 누르는 시험은 NABLA_MOCK=1 인스턴스에서만 돈다 — mock 지휘자는 solo(첫 멤버) →
// review(둘째 멤버) → finish 로 패턴을 바꾸고 셋째 멤버는 부르지 않는다(backend/executor/adapters/mock.py `_conductor_answer`).
// NABLA_DYNAMIC_SHOTS 에 폴더를 주면 PR 증거 그림을 그 폴더에 남긴다.
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { authHeaders } from './auth.js'
import { openAgentTeams, teamAction } from './agentHub.js'
import { expectStudioSaved, openTeamSettings, studioRoot } from './studio.js'
import { pickTab } from './frame.js'
import { INSPECTOR } from './selectors.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const SHOTS = process.env.NABLA_DYNAMIC_SHOTS || ''
const uid = () => Math.random().toString(36).slice(2, 8)

const MEMBERS = [
  { id: 'planner', agent_ref: 'claude', role: { title: 'Planner' }, role_prompt: 'Break the task into steps.' },
  { id: 'builder', agent_ref: 'claude', role: { title: 'Builder' }, role_prompt: 'Do the work.' },
  { id: 'reviewer', agent_ref: 'claude', role: { title: 'Reviewer' }, role_prompt: 'Check the work.' },
]
const team = (id, name, orchestration) => ({
  meta: { id, name, version: 1, status: 'draft', description: 'Dynamic team fixture — deleted by the spec' },
  graph: {
    nodes: MEMBERS.map((n, i) => ({ ...n, position: { x: 80 + 260 * i, y: 120 } })),
    edges: [{ from: 'planner', to: 'builder', transfer: { mode: 'relay' } }, { from: 'builder', to: 'reviewer', transfer: { mode: 'relay' } }],
    parallel_groups: [],
    final_output: 'reviewer',
  },
  policy: { max_parallel: 1, retry_per_node: 0, ...(orchestration ? { orchestration } : {}) },
})

async function shot(target, name) {
  if (SHOTS) await target.screenshot({ path: `${SHOTS}/${name}.png` })
}

async function make(request, doc) {
  const res = await request.post(`${API}/api/structures`, { data: doc, headers: authHeaders() })
  expect(res.ok(), `could not create the fixture team: HTTP ${res.status()}`).toBeTruthy()
}

const saved = async (request, id) => (await (await request.get(`${API}/api/structures/${id}`, { headers: authHeaders() })).json())

test('Team settings turns a drawn workflow into a dynamic pool and back without losing the drawing', async ({ page, request }) => {
  const id = 'd644_settings_' + uid()
  const name = `Dynamic settings ${id}`
  await make(request, team(id, name, null))
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, name, 'Edit')
    await openTeamSettings(page)
    const mode = page.getByLabel('How it runs', { exact: true })
    await expect(mode).toHaveValue('workflow')
    await expect(page.getByLabel('Final output node', { exact: true })).toBeVisible()
    await expect(page.getByLabel('Conductor', { exact: true })).toHaveCount(0)

    await mode.selectOption('dynamic')
    const conductor = page.getByLabel('Conductor', { exact: true })
    await expect(conductor).toHaveValue('planner')
    await expect(conductor.locator('option')).toHaveText(['Planner', 'Builder', 'Reviewer'])
    await expect(page.getByLabel('Final output node', { exact: true })).toHaveCount(0)
    await expect(page.getByText('Parallel groups', { exact: true })).toHaveCount(0)
    // 실패 규칙을 안 적은 동적 풀은 멤버의 실패가 지휘자에게 돌아간다(compile 의 skip) — 화면도 그 실효값을 보인다(교차 검토 3회차 P2)
    await page.getByRole('button', { name: /^Advanced/ }).click()
    await expect(page.getByLabel('On node failure', { exact: true })).toHaveValue('skip')
    await conductor.selectOption('reviewer')
    await page.getByLabel('Calls per member', { exact: true }).fill('2')
    await shot(page, 'team-settings-dynamic')
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expectStudioSaved(page)
    const dynamic = await saved(request, id)
    expect(dynamic.policy.orchestration).toEqual({ mode: 'dynamic', conductor: 'reviewer', member_budget: 2 })
    expect(dynamic.graph.edges).toHaveLength(2)

    await mode.selectOption('workflow')
    await expect(page.getByLabel('Final output node', { exact: true })).toBeVisible()
    await expect(page.getByLabel('On node failure', { exact: true })).toHaveValue('abort')
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await page.getByRole('dialog', { name: 'Use a custom workflow?' }).getByRole('button', { name: 'Use workflow' }).click()
    await expectStudioSaved(page)
    const workflow = await saved(request, id)
    expect(workflow.policy.orchestration).toBeUndefined()
    expect(workflow.graph.edges).toHaveLength(2)
    expect(workflow.graph.final_output).toBe('reviewer')
  } finally { await removeTeam(request, id) }
})

test('a dynamic run calls only the members the conductor picks and says which patterns it used', async ({ page, request }) => {
  test.skip(!MOCK, 'runs the team - mock instance only (NABLA_MOCK_E2E=1)')
  test.setTimeout(180000)
  const id = 'd644_run_' + uid()
  const name = `Dynamic run ${id}`
  await make(request, team(id, name, { mode: 'dynamic' }))
  let runId = null
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, name, 'Edit')
    await studioRoot(page).getByTestId('studio-run').click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByRole('textbox', { name: 'Task', exact: true }).fill('Write a haiku about the sea and get it reviewed')
    const created = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST', { timeout: 30000 })
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    const res = await created
    runId = (await res.json()).run_id
    expect(runId).toBeTruthy()
    const status = async () => (await (await request.get(`${API}/api/runs/${runId}?since=100000000`, { headers: authHeaders() })).json()).status
    await expect.poll(status, { timeout: 150000, intervals: [500, 1000, 2000] }).not.toBe('running')
    const done = await (await request.get(`${API}/api/runs/${runId}`, { headers: authHeaders() })).json()
    expect(done.status).toBe('completed')
    expect(done.node_executions.map((e) => e.node)).toEqual(['conductor', 'planner', 'conductor', 'builder', 'conductor'])
    expect(done.skipped_nodes).toEqual(['reviewer'])

    const rounds = page.getByTestId('conductor-rounds').filter({ visible: true })
    await expect(rounds).toBeVisible({ timeout: 30000 })
    await expect(rounds.getByTestId('conductor-round')).toHaveText(['solo → Planner', '· review → Builder', '· finish'])
    await expect(rounds.getByTestId('conductor-pool-use')).toHaveText('· 2 of 3 agents used')
    await expect(page.locator('.react-flow__node[data-id="reviewer"] [data-state="skipped"]')).toHaveCount(1)
    await shot(page, 'studio-dynamic-run-summary')

    await page.getByTestId('build-progress').filter({ visible: true }).getByRole('button', { name: /Open in Runs/ }).click()
    const detail = page.getByTestId('conductor-rounds').filter({ visible: true })
    await expect(detail).toContainText('solo → Planner')
    await expect(page.getByTestId('run-final-output').filter({ visible: true })).toContainText('mock final answer from the conductor')
    await shot(page, 'runs-dynamic-detail')
  } finally { await removeTeam(request, id) }
})

// 교차 검토 1회차 P2 둘 — 지휘자가 부른 멤버와 실제로 실행된 멤버가 다를 수 있고(예산이 다 된 멤버는 불러도 돌지 않는다), 중첩한 동적 팀의
// 지휘자도 줄을 갖는다. run 응답은 route 로 주고 실모델은 부르지 않는다.
test('the conductor line counts the members that actually ran and shows a nested conductor too', async ({ page }) => {
  const id = 'd644-rounds-fixture'
  const query = 'Conductor line fixture'
  const say = (pattern, call) => ({ pattern, call, brief: {}, reason: pattern, answer: '' })
  const detail = {
    run_id: id, status: 'completed', query, final_output: 'Done.',
    structure: {
      meta: { id: 'pool_fixture', name: 'Pool fixture', expansion: { conductors: [
        { conductor: 'conductor', lead: 'a', member_budget: 1, members: { a: 'a', b: 'b' } },
        { conductor: 'team.conductor', lead: 'team.x', member_budget: 3, block: 'team', members: { x: 'team.x', y: 'team.y' } },
      ] } },
      graph: { nodes: [{ id: 'conductor', role: { title: 'Conductor' } }, { id: 'a', role: { title: 'Writer' } }, { id: 'b', role: { title: 'Checker' } },
        { id: 'team.conductor', role: { title: 'Conductor' } }, { id: 'team.x', role: { title: 'Scout' } }, { id: 'team.y', role: { title: 'Mapper' } }],
      edges: [], final_output: 'conductor' },
    },
    totals: { calls: 5, seconds: 2, tokens: { total: 10 }, tokens_unknown_calls: 0, tokens_complete: true },
    outcome: { unresolved: [] }, node_states: {},
    node_executions: [
      { node: 'conductor', status: 'ok', output_parsed: say('solo', { a: true, b: false }) },
      { node: 'a', status: 'ok' },
      { node: 'conductor', status: 'ok', output_parsed: say('split', { a: true, b: true }) },
      { node: 'team.conductor', status: 'ok', output_parsed: say('solo', { x: true, y: false }) },
      { node: 'team.x', status: 'ok' },
      { node: 'team.conductor', status: 'ok', output_parsed: say('finish', { x: false, y: false }) },
    ],
  }
  const row = { run_id: id, timestamp: new Date().toISOString(), mode: 'team', structure_name: 'Pool fixture', structure_id: 'pool_fixture',
    status: 'completed', query, calls: 5, seconds: 2, tokens: 10, cost_usd: 0, rating: null, workspace: null, unresolved: 0, tokens_unknown_calls: 0 }
  await page.route((url) => url.pathname === '/api/runs', (route) => route.fulfill({ json: { total: 1, runs: [row] } }))
  await page.route((url) => url.pathname === `/api/runs/${id}`, (route) => route.fulfill({ json: detail }))
  await page.route((url) => url.pathname === `/api/runs/${id}/events`, (route) => route.fulfill({ json: { run_id: id, events: [], next: 0, done: true } }))
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')                               // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.locator('[data-testid="run-row"]').filter({ hasText: query }).click()
  const lines = page.getByTestId('conductor-rounds').filter({ visible: true })
  await expect(lines).toHaveCount(2)
  // 둘째 회차는 b 도 불렀지만 a 의 예산이 다 돼 아무도 돌지 않았다 — 실제로 돈 멤버는 a 하나다
  await expect(lines.nth(0).getByTestId('conductor-round')).toHaveText(['solo → Writer', '· split → Writer, Checker'])
  await expect(lines.nth(0).getByTestId('conductor-pool-use')).toHaveText('· 1 of 2 agents used')
  await expect(lines.nth(1)).toContainText('Conductor (Team)')
  await expect(lines.nth(1).getByTestId('conductor-round')).toHaveText(['solo → Scout', '· finish'])
  await expect(lines.nth(1).getByTestId('conductor-pool-use')).toHaveText('· 1 of 2 agents used')
})

// 교차 검토 3회차 P2 — 지휘자 칸은 노드 id 로 멤버를 가리킨다. Studio 에서 그 멤버의 id 를 바꾸면 칸이 따라가고, 지우면 칸이 비어 지휘할 수 있는 첫 멤버가 지휘한다
test('renaming or deleting the conductor member in Studio keeps the conductor setting in step', async ({ page, request }) => {
  const id = 'd644_rename_' + uid()
  const name = `Dynamic rename ${id}`
  await make(request, team(id, name, { mode: 'dynamic', conductor: 'reviewer' }))
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, name, 'Edit')
    await page.locator('.react-flow__node[data-id="reviewer"]').filter({ visible: true }).click()
    const insp = page.locator(INSPECTOR)
    const advanced = insp.getByRole('button', { name: /^Advanced/ })
    if ((await advanced.getAttribute('aria-expanded')) !== 'true') await advanced.click()
    const nodeId = insp.getByRole('textbox', { name: 'Node ID', exact: true })
    await nodeId.fill('checker')
    await nodeId.press('Enter')
    await expect(page.locator('.react-flow__node[data-id="checker"]').filter({ visible: true })).toHaveCount(1)
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expectStudioSaved(page)
    expect((await saved(request, id)).policy.orchestration).toEqual({ mode: 'dynamic', conductor: 'checker' })

    await page.locator(INSPECTOR).getByRole('button', { name: 'Delete node (with edges)' }).click()
    await page.getByTestId('ask-box').getByRole('button', { name: 'Delete', exact: true }).click()
    await expect(page.locator('.react-flow__node[data-id="checker"]')).toHaveCount(0)
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expectStudioSaved(page)
    expect((await saved(request, id)).policy.orchestration).toEqual({ mode: 'dynamic' })
    await openTeamSettings(page)
    await expect(page.getByLabel('Conductor', { exact: true })).toHaveValue('planner')
  } finally { await removeTeam(request, id) }
})

// 캔버스에서 고른 노드를 Delete 로 지우는 길(`StructureEditor.deleteNodes`)도 노드 패널의 지우기와 같이 지휘자 칸을 지운다
test('deleting the conductor member from the canvas clears the conductor setting', async ({ page, request }) => {
  const id = 'd644_canvas_del_' + uid()
  const name = `Dynamic canvas delete ${id}`
  await make(request, team(id, name, { mode: 'dynamic', conductor: 'reviewer' }))
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, name, 'Edit')
    await page.locator('.react-flow__node[data-id="reviewer"]').filter({ visible: true }).click()
    await page.keyboard.press('Delete')
    await page.getByTestId('ask-box').getByRole('button', { name: 'Delete', exact: true }).click()
    await expect(page.locator('.react-flow__node[data-id="reviewer"]')).toHaveCount(0)
    await studioRoot(page).getByRole('button', { name: 'Save', exact: true }).click()
    await expectStudioSaved(page)
    expect((await saved(request, id)).policy.orchestration).toEqual({ mode: 'dynamic' })
  } finally { await removeTeam(request, id) }
})

// 교차 검토 10회차 P2 — 지휘자는 늘 headless 로 돈다. 그럴 수 없는 에이전트(WSL · 측정 전 터미널 전용)의 멤버는 Conductor 에서 고를 수 없고,
// 지휘자를 안 적었으면 고를 수 있는 첫 멤버가 맡는다. 로스터 응답만 route 로 바꿔 codex 를 WSL 에이전트로 보인다(서버의 로스터는 그대로다)
test('a member whose agent cannot run headless is not offered as the conductor', async ({ page, request }) => {
  const id = 'd644_wsl_' + uid()
  const name = `Dynamic wsl ${id}`
  const doc = team(id, name, { mode: 'dynamic' })
  doc.graph.nodes = [{ ...doc.graph.nodes[0], agent_ref: 'codex' }, doc.graph.nodes[1], doc.graph.nodes[2]]
  await make(request, doc)
  const items = await (await request.get(`${API}/api/registry/roster`, { headers: authHeaders() })).json()
  const list = Array.isArray(items) ? items : items.roster
  for (const agent of list) if (agent.id === 'codex') agent.engine = { ...agent.engine, wsl_distro: 'Ubuntu' }
  await page.route((url) => url.pathname === '/api/registry/roster', (route) => route.fulfill({ json: items }))
  try {
    await page.goto('/')
    await openAgentTeams(page)
    await teamAction(page, name, 'Edit')
    await openTeamSettings(page)
    const conductor = page.getByLabel('Conductor', { exact: true })
    await expect(conductor).toHaveValue('builder')
    await expect(conductor.locator('option[value="planner"]')).toHaveText('Planner (needs a terminal)')
    await expect(conductor.locator('option[value="planner"]')).toBeDisabled()
    await expect(conductor.locator('option[value="builder"]')).toBeEnabled()
  } finally { await removeTeam(request, id) }
})
