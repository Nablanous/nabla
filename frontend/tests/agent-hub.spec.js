// Agent Hub 의 팀 카드 · 조직도 · Studio 단추와 에이전트별 기억 창을 검증한다.
// 팀 카드는 이름과 실행 방식을 보이고 Enter 로 상세를 연다. 조직도는 메뉴에서 연다.
// 팀은 API 로 심고 finally 에서 지운다(cleanup.js). 서버가 저장을 거절하는 모양(빈 슬롯 - 노드가 `model` 을 요구한다 - 과 노드 없는 팀)은 목록 응답
// (GET /api/structures)에 행을 덧붙여 재현한다. 카드와 조직도는 목록 행만 읽는다. 로스터 · 상태 · 기억은 route 스텁이다(agentsTab.js).
// Run 은 누르지 않는다(과금 0). 팀은 이 스펙이 만들고 지운다. 격리 인스턴스(mock)에서 돌렸고, 돌릴 때는 에이전트마다 자기 루트 · 포트로:
//   python scripts/browser_tests.py agent-hub.spec.js
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { stubAgentsTab } from './agentsTab.js'
import { agentHubTab, backToHub, openAgentHub, openAgentTeams } from './agentHub.js'
import { UNTITLED_TEAM, expectStudioTeamId, teamName, studioTeamId } from './studio.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const T = { mode: 'relay', payload: 'full' }
const DESCRIPTION = 'Hub fixture - deleted by the spec'
const uid = () => Math.random().toString(36).slice(2, 8)

// 노드 여섯의 감독자 팀: orchestrator(dispatch) 하나 · 에이전트 넷 · 사람 하나. 엣지 일곱 - 라벨(research), 승인(coder -> reviewer),
// 루프 둘(감독자로 돌아오는 max_iterations 와 조건만 있는 재작업 reviewer -> coder). 정방향은 모두 아래로 흐르고 다섯 줄이 선다.
// 에이전트는 전부 `claude` 다(global-setup 이 로스터에 있는지 확인하는 에이전트는 이것 하나다). openSlot 이면 writer 가 에이전트 없는 빈 슬롯이
// 된다 - 서버가 저장하지 않는 모양이라 목록 응답에 덧붙이는 행에서만 쓴다.
function hubTeam(id, name, { openSlot = false } = {}) {
  const agent = (nid, title, extra = {}) => ({ id: nid, agent_ref: 'claude', role: { title }, role_prompt: `Act as ${title}`, ...extra })
  return {
    meta: { id, name, version: 1, status: 'draft', description: DESCRIPTION },
    graph: {
      nodes: [
        agent('lead', 'Lead', { dispatch: true, output_contract: 'structured_json', output_schema: { next: 'researcher|coder|done' } }),
        agent('researcher', 'Researcher'),
        agent('coder', 'Coder'),
        agent('reviewer', 'Reviewer', { output_contract: 'structured_json', output_schema: { verdict: 'pass|revise' } }),
        openSlot ? { id: 'writer', role: { title: 'Writer' }, role_prompt: 'Act as Writer' } : agent('writer', 'Writer'),
        { id: 'approver', kind: 'human', role: { title: 'Approver' }, prompt: 'Approve the result' },
      ],
      edges: [
        { from: 'lead', to: 'researcher', condition: "output.next == 'researcher'", label: 'research', transfer: T },
        { from: 'lead', to: 'coder', condition: "output.next == 'coder'", transfer: T },
        { from: 'researcher', to: 'lead', max_iterations: 3, transfer: T },
        { from: 'coder', to: 'reviewer', approval: true, transfer: T },
        { from: 'reviewer', to: 'coder', condition: "output.verdict == 'revise'", transfer: T },
        { from: 'reviewer', to: 'writer', condition: "output.verdict == 'pass'", transfer: T },
        { from: 'writer', to: 'approver', transfer: T },
      ],
      parallel_groups: [], final_output: 'approver',
    },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

// 노드 하나의 팀 - 카드의 run 줄 시험이 쓴다
const soloTeam = (id, name) => ({
  meta: { id, name, version: 1, status: 'draft', description: DESCRIPTION },
  graph: { nodes: [{ id: 'one', agent_ref: 'claude', role_prompt: 'answer', position: { x: 80, y: 120 } }], edges: [], parallel_groups: [], final_output: 'one' },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})

async function save(request, doc) {
  const res = await request.post(`${API}/api/structures`, { data: doc })
  expect(res.ok(), `saving ${doc.meta.id}`).toBeTruthy()
}

// 목록 응답에 행을 덧붙인다 - 서버에 없는 팀라 열기 · 편집은 시험하지 않고 카드와 조직도의 그림만 본다
async function addListRows(page, docs) {
  const rows = docs.map((doc) => ({ ...doc, base_version: 'stub' }))
  await page.route('**/api/structures', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const res = await route.fetch()
    await route.fulfill({ response: res, json: [...(await res.json()), ...rows] })
  })
}

// 목록은 앱이 주기로 다시 읽는다 - 시험이 끝난 뒤에 답이 온 처리기의 실패가 통과한 시험을 떨어뜨리지 않게 끝에서 가로채기를 거둔다
test.afterEach(({ page }) => page.unrouteAll({ behavior: 'ignoreErrors' }))

const cardOf = (page, id) => page.locator(`[data-testid="team-row"][data-team-id="${id}"]`)
const chartDialog = (page) => page.getByTestId('org-chart-dialog')

async function openCards(page) {
  await page.goto('/')
  await openAgentTeams(page)
  await expect(page.getByTestId('team-list')).toBeVisible()
}

// 그 팀의 카드가 여는 조직도 창 - 보기는 카드 하나라(D631) 준비 상태 · run 줄 · 노드 수 · 설명은 이 창의 머리가 든다
async function openChart(page, id) {
  await backToHub(page)
  await cardOf(page, id).getByTestId('team-open').click()
  await page.getByTestId('team-actions').click()
  await page.getByRole('menuitem', { name: 'View org chart' }).click()
  await expect(chartDialog(page)).toBeVisible()
  return chartDialog(page)
}

async function closeChart(page) {
  await page.keyboard.press('Escape')
  await expect(chartDialog(page)).toHaveCount(0)
}

test('a team card seats four members in its icon with no +n count, names its workflow in its tooltip and opens its detail with Enter', async ({ page, request }) => {
  const id = 'wp10_row_' + uid()
  const name = 'Team row fixture'
  await save(request, hubTeam(id, name))
  try {
    await openCards(page)
    const row = cardOf(page, id)
    // 멤버 여섯(에이전트 다섯 · 사람 하나) - 60px 아이콘은 원 자리 넷에 앞의 넷을 앉히고 `+n` 칩이 없다(D739 - 온 수는 툴팁의 `N agents` 가 말한다)
    await expect(row.locator('.team-icon .team-seat')).toHaveCount(4)
    await expect(row.locator('.agent-face')).toHaveCount(4)
    await expect(row.locator('.chip')).toHaveCount(0)
    await expect(row.getByText('Workflow', { exact: true })).toHaveCount(0)               // 팀의 모양은 카드 글이 아니라 툴팁이 말한다
    await expect(row.getByTestId('team-open')).toHaveAttribute('title', /\d+ agents · Workflow/)
    await row.getByTestId('team-open').press('Enter')
    const detail = page.getByTestId('team-detail')
    await expect(detail.getByRole('heading', { name })).toBeVisible({ timeout: 15000 })
    await expect(detail).toContainText(DESCRIPTION)
    await expect(detail.getByRole('button', { name: 'Run with team' })).toBeEnabled()
  } finally { await removeTeam(request, id) }
})

test('the team card flags its latest run when it failed', async ({ page, request }) => {
  const failedId = 'wp10_runf_' + uid()
  const doneId = 'wp10_rund_' + uid()
  // 오늘의 지역 시각 - 자정 근처에 돌려도 같은 날이다. 시각이 미래여도 줄은 `Today` 로 읽는다
  const today = (h, m) => { const d = new Date(); d.setHours(h, m, 0, 0); return d.toISOString() }
  // 서버는 최신순으로 주지만 여기서는 일부러 옛 것을 앞에 둔다 - 줄은 순서가 아니라 시각으로 고른다
  const runs = [
    { run_id: 'hub_run_f1', structure_id: failedId, status: 'completed', timestamp: today(9, 5) },
    { run_id: 'hub_run_f2', structure_id: failedId, status: 'failed', timestamp: today(9, 41) },
    { run_id: 'hub_run_d1', structure_id: doneId, status: 'failed', timestamp: today(8, 12) },
    { run_id: 'hub_run_d2', structure_id: doneId, status: 'completed', timestamp: today(8, 30) },
    { run_id: 'hub_run_x', status: 'failed', timestamp: today(23, 59) },   // 팀 없이 돈 run 은 어느 줄에도 서지 않는다
  ]
  const asked = []
  await page.route((url) => url.pathname === '/api/runs', (route) => {
    const q = new URL(route.request().url()).searchParams
    if (q.get('limit') !== '200' || q.get('offset') !== '0') return route.continue()
    asked.push(q)
    return route.fulfill({ json: { total: runs.length, runs } })
  })
  try {
    await save(request, soloTeam(failedId, `Hub runs failed ${failedId}`))
    await save(request, soloTeam(doneId, `Hub runs done ${doneId}`))
    await openCards(page)
    await expect(cardOf(page, failedId).getByTestId('team-run-state')).toHaveText('Failed')
    await expect(cardOf(page, doneId).getByTestId('team-run-state')).toHaveCount(0)
    // 줄이 읽는 것은 팀을 가리지 않는 최신 목록 한 장이다
    expect(asked.length).toBeGreaterThan(0)
    expect(asked.every((q) => !q.has('structure_id'))).toBe(true)
  } finally {
    for (const id of [failedId, doneId]) await removeTeam(request, id)
  }
})

test('a run list that cannot be read leaves the team card usable', async ({ page, request }) => {
  const id = 'wp10_runx_' + uid()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route((url) => url.pathname === '/api/runs', (route) => {
    const q = new URL(route.request().url()).searchParams
    if (q.get('limit') !== '200' || q.get('offset') !== '0') return route.continue()
    return route.fulfill({ status: 500, json: { detail: 'run list is down' } })
  })
  // 실패한 응답이 화면에 닿은 뒤에 본다 - 그 전의 줄은 어떤 구현이어도 `0 runs` 뿐이다
  const failed = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/runs' && r.status() === 500)
  try {
    await save(request, soloTeam(id, `Hub runs down ${id}`))
    await openCards(page)
    await failed
    await expect(cardOf(page, id)).toBeVisible()
    await expect(cardOf(page, id).getByTestId('team-run-state')).toHaveCount(0)
    expect(errors).toEqual([])                                           // 읽기 실패가 화면을 깨뜨리지 않는다
  } finally {
    await removeTeam(request, id)
  }
})

test('the team menu opens an org chart that draws the workflow top to bottom', async ({ page, request }) => {
  test.setTimeout(90_000)
  const id = 'wp10_chart_' + uid()
  const name = `Hub chart ${id}`
  await save(request, hubTeam(id, name))
  try {
    await openCards(page)
    const dialog = await openChart(page, id)
    const chart = dialog.getByTestId('org-chart')
    await expect(chart.getByTestId('org-node')).toHaveCount(6)
    await expect(chart.getByTestId('org-edge')).toHaveCount(7)
    // 노드는 캔버스와 같은 공용 카드(AgentCard compact)다
    await expect(chart.locator('[data-testid="org-node"] > [data-card-shape="compact"]')).toHaveCount(6)

    // 배치 - 노드 칸의 data-row 와 엣지의 data-from / data-to 로 읽는다
    const facts = await chart.evaluate((root) => ({
      nodes: [...root.querySelectorAll('[data-testid="org-node"]')].map((el) => ({
        id: el.dataset.nodeId, row: Number(el.dataset.row), kind: el.dataset.kind, orchestrator: el.dataset.orchestrator || null,
      })),
      edges: [...root.querySelectorAll('[data-testid="org-edge"]')].map((el) => ({ from: el.dataset.from, to: el.dataset.to, kind: el.dataset.kind })),
    }))
    const row = Object.fromEntries(facts.nodes.map((n) => [n.id, n.row]))
    expect(facts.nodes.find((n) => n.id === 'lead')).toMatchObject({ row: 0, kind: 'agent', orchestrator: 'supervisor' })
    expect(facts.nodes.find((n) => n.id === 'approver')).toMatchObject({ kind: 'human' })
    for (const e of facts.edges) {
      if (e.kind === 'loop') expect(row[e.to], `loop ${e.from} -> ${e.to} goes back up`).toBeLessThan(row[e.from])
      else expect(row[e.to], `${e.kind} ${e.from} -> ${e.to} flows down`).toBeGreaterThan(row[e.from])
    }
    const loops = facts.edges.filter((e) => e.kind === 'loop').map((e) => `${e.from}>${e.to}`).sort()
    expect(loops).toEqual(['researcher>lead', 'reviewer>coder'])
    await expect(chart.locator('[data-testid="org-edge"][data-kind="loop"]')).toHaveCount(2)

    // 엣지 위의 라벨 하나 · 승인 표지 하나, 최종 노드의 별
    await expect(chart.getByTestId('org-edge-label')).toHaveCount(1)
    await expect(chart.getByTestId('org-edge-label')).toHaveText('research')
    await expect(chart.getByTestId('org-edge-approval')).toHaveCount(1)
    await expect(chart.getByTestId('org-edge-approval')).toHaveAttribute('title', 'Pauses for your approval')
    await expect(chart.locator('[data-node-id="lead"]')).toContainText('Orchestrator')
    await expect(chart.locator('[data-node-id="approver"]').getByTitle(/^Final/)).toHaveCount(1)
    await expect(chart.locator('[data-node-id="approver"]')).toContainText('Approver')
    await expect(chart.locator('[data-node-id="approver"]')).toContainText('You')

    await closeChart(page)
    // 흐름 미리보기 아래의 Open in Studio 는 걷었다 - 같은 길이 상세 맨 아래의 링크다
    await expect(page.getByRole('button', { name: 'Open in Studio', exact: true })).toHaveCount(0)
    await page.getByRole('button', { name: 'Customize workflow in Studio →', exact: true }).click()
    await expectStudioTeamId(page, id)
  } finally {
    await removeTeam(request, id)
  }
})

test('an unassigned workflow reports why it cannot run and an empty org chart renders an empty state', async ({ page }) => {
  const draft = hubTeam('open-slot', 'Open slot', { openSlot: true })
  const empty = { ...draft, meta: { ...draft.meta, id: 'empty-team', name: 'Empty team' }, graph: { nodes: [], edges: [] } }
  await addListRows(page, [draft, empty])
  await page.route('**/api/structures/open-slot', (route) => route.fulfill({ json: draft }))
  await page.route('**/api/structures/empty-team', (route) => route.fulfill({ json: empty }))
  await openCards(page)
  const chart = await openChart(page, 'open-slot')
  await expect(chart.locator('[data-node-id=writer]')).toContainText('Choose an agent')
  await closeChart(page)
  await expect(page.getByRole('button', { name: 'Run with team' })).toHaveAttribute('title', '1 node needs an agent')
  await openChart(page, 'empty-team')
  await expect(chart.getByText('No nodes yet')).toBeVisible()
})

const ROSTER = [
  { id: 'hub-claude', name: 'Hub Claude', harness_id: 'claude', runtime: 'cli', engine: { command: 'claude' } },
  { id: 'hub-codex', name: 'Hub Codex', harness_id: 'codex', runtime: 'cli', engine: { command: 'codex' } },
]

test('Agent Hub offers team actions and opens Studio on Workflows without asking for a name', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await page.goto('/')
  await openAgentHub(page)
  await expect(page.getByTestId('teams-group-add')).toHaveText('New team')
  // Studio 는 머리에 늘 보이는 단추다(D769) - ⋯ 메뉴에는 다시 서지 않는다
  const button = page.getByTestId('agent-hub-studio')
  await expect(button).toBeVisible()
  await expect(button).toHaveText('Studio')
  await expect(button).toHaveAttribute('title', 'Workflows, tools, skills and apps')
  await page.getByTestId('agents-more').click()
  await expect(page.getByTestId('agents-team-new')).toHaveText('New team')
  await expect(page.getByTestId('agents-team-import')).toHaveText('Import team…')
  await expect(page.getByRole('menuitem', { name: /Studio/ })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agents-team-new')).toHaveCount(0)
  await button.click()
  const studio = page.getByTestId('builder-studio')
  await expect(studio).toBeVisible()
  await expect(studio).toHaveAttribute('data-mode', 'workflows')
  await expect(studio.getByRole('heading', { name: 'Studio', exact: true })).toBeVisible()
  await expect(studio.getByRole('radiogroup', { name: 'Studio views' }).getByRole('radio')).toHaveText(['Workflows', 'Agents', 'Tools', 'Skills', 'Apps'])
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  // 연 흐름이 없다 - 묻지 않고 닫힌다
  await studio.getByTestId('studio-close').click()
  await expect(studio).toHaveCount(0)
  await expect(button).toBeVisible()
})

test('Studio brings a hidden working copy back instead of opening an empty Workflows view again', async ({ page }) => {
  await stubAgentsTab(page, { roster: ROSTER })
  await page.goto('/')
  await openAgentHub(page)
  const button = page.getByTestId('agent-hub-studio')
  const studio = page.getByTestId('builder-studio')
  await button.click()
  await studio.getByTestId('workflow-new').click()                                   // Workflows 의 `+`(New workflow) - 이름 없이 빈 캔버스다
  await expect(studio).toHaveAttribute('data-mode', 'workflows')
  await expect(page.getByTestId('ask-box')).toHaveCount(0)
  await expect(teamName(page)).toHaveText(UNTITLED_TEAM)
  await studio.getByTestId('empty-canvas').getByRole('button', { name: 'Add node', exact: true }).click()
  await page.getByRole('dialog', { name: 'Add node' }).locator('[data-agent-id="hub-claude"]').click()
  await expect(studio.locator('.react-flow__node')).toHaveCount(1)
  const kept = await studioTeamId(page)
  expect(kept).toMatch(/^draft_/)
  // 다른 탭으로 가면 Studio 는 숨고 작업본은 남는다
  await page.locator('aside nav').getByRole('button', { name: 'Chat', exact: true }).click()
  await expect(studio).toBeHidden()
  await agentHubTab(page).click()
  await button.click()
  await expect(studio).toBeVisible()
  await expect(studio).toHaveAttribute('data-mode', 'workflows')
  await expectStudioTeamId(page, kept)
  await expect(studio.locator('.react-flow__node')).toHaveCount(1)
  // 정리 - 놓은 노드는 저장하지 않고 버린다
  await studio.getByTestId('studio-close').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Discard', exact: true }).click()
  await expect(studio).toHaveCount(0)
})

test('View memory reads only the selected agent’s memories and closes back to its detail', async ({ page }) => {
  const memory = {
    id: 'mem_hub_1', scope: 'personal', task_id: null, kind: 'semantic', status: 'confirmed',
    body: 'Prefers short diffs when reviewing hub fixtures.', tags: ['prefs'],
    provenance: { origin: 'agent', agent: 'hub-claude', connection: null },
    created_at: '2026-10-14T00:00:00Z', updated_at: '2026-10-14T00:00:00Z',
  }
  const searches = []
  await page.route((url) => url.pathname.startsWith('/api/memory/'), (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/memory/status') {
      return route.fulfill({ json: { available: true, semantic: 'semantic search is off', entries: 3, embeddings: { provider: 'none', enabled: false } } })
    }
    if (url.pathname === '/api/memory/search') {
      searches.push(url.searchParams)
      // 그 에이전트의 거름이 실려 올 때만 기억을 돌려준다 - 화면에 본문이 보이면 거름이 실렸다는 뜻이다
      return route.fulfill({ json: { mode: 'recent', results: url.searchParams.get('agent') === 'hub-claude' ? [memory] : [] } })
    }
    return route.continue()
  })
  await stubAgentsTab(page, { roster: ROSTER })
  await page.goto('/')
  await openAgentHub(page)
  await page.locator('.agent-card[data-agent-id="hub-claude"] button').first().click()

  await expect(page.getByRole('heading', { name: 'Hub Claude', exact: true })).toBeVisible()
  await expect(page.getByTestId('agent-memory')).toHaveCount(0)
  expect(searches).toHaveLength(0)
  await page.getByRole('button', { name: 'More actions for this agent' }).click()
  await page.getByRole('menuitem', { name: /View memory/ }).click()
  const pane = page.getByTestId('agent-memory')
  await expect(pane).toBeVisible()
  await expect.poll(() => searches.some((q) => q.get('agent') === 'hub-claude')).toBe(true)
  await expect(pane.getByTestId('memory-card')).toHaveCount(1)
  await expect(pane).toContainText(memory.body)
  // 창의 제목이 누구의 기억인지 말하므로 본문에는 개수 · 검색 방식 칩이 없다(검색 방식은 Settings › Memory 의 임베딩 절이 말한다)
  await expect(pane).not.toContainText('from this agent')
  await expect(pane).not.toContainText('Keyword search')
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agent-memory')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Hub Claude', exact: true })).toBeVisible()

  // 다른 에이전트로 이동해도 기억 창을 열기 전에는 읽지 않는다.
  const before = searches.length
  await page.getByRole('button', { name: 'Back to Agent Hub', exact: true }).click()
  await page.locator('.agent-card[data-agent-id="hub-codex"] button').first().click()
  await expect(page.getByRole('heading', { name: 'Hub Codex', exact: true })).toBeVisible()
  await expect(page.getByTestId('agent-memory')).toHaveCount(0)
  expect(searches.slice(before).some((q) => q.get('agent') === 'hub-codex')).toBe(false)
})
