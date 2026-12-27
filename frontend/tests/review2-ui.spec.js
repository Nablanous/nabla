// 검토 루프 2 — 라이브 인스턴스 UI 만(실모델 Run 은 누르지 않는다). 실패 = 결함 재현.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams, teamAction } from './agentHub.js'
import { expectStudioTeamId } from './studio.js'
import { pickTab } from './frame.js'

// 스크린샷은 test-results/ 아래(옛 값은 한 세션의 스크래치패드 절대 경로였다 — S6 carry, S10 에서 고침). NABLA_SHOT_DIR 로 바꾼다.
const SHOT = (process.env.NABLA_SHOT_DIR ?? 'test-results') + '/review2-'
const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

test.describe('review 2 — Build round trip', () => {
  test('open a team from the Build home, add an agent after the seed with +, set a node permission, Save, and the saved team carries the fields', async ({ page, request }) => {
    // 이 스펙 전용 팀을 API 로 만들어 두고 Build 홈의 카드로 연다. 옛 판은 Templates 서랍의 Debate 를 얹고 빈 슬롯마다 배정했다 —
    // 패턴은 2026-10-11 에 걷혔고, 이제 노드는 고른 에이전트를 단 채로만 생긴다(seed 의 `+` → Node 메뉴의 에이전트)
    const id = 'review2_' + Math.random().toString(36).slice(2, 8)
    const team = {
      meta: { id, name: `Review2 ${id}`, version: 1, status: 'draft' },
      graph: { nodes: [{ id: 'seed', agent_ref: 'claude', role_prompt: 'seed' }], edges: [], parallel_groups: [], final_output: 'seed' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
    }
    const mk = await request.post(`${API}/api/structures`, { data: team })
    expect(mk.ok()).toBeTruthy()
    try {
      await page.goto('/')
      await openAgentTeams(page)
      // 홈(S2) — 저장한 팀이 카드로 보이고 Open 으로 연다. 숨은 셀렉트의 <option> 도 같은 이름이라 카드로 좁힌다.
      const teamCard = page.getByTestId('team-row').filter({ hasText: `Review2 ${id}` }).first()
      await expect(teamCard).toBeVisible({ timeout: 8000 })
      await teamAction(page, `Review2 ${id}`, 'Edit')
      await expectStudioTeamId(page, id)
      // seed 의 빈 출력 핸들 `+` → Node 메뉴 → Codex. 새 노드는 seed 뒤에 relay 로 붙고, 골라진 채 인스펙터에 뜬다
      const seedTile = page.locator('.react-flow__node[data-id="seed"]').filter({ visible: true })
      await expect(seedTile).toBeVisible({ timeout: 10000 })
      await seedTile.hover()                                       // `+` 는 손이 올 때만 선다(D552)
      await seedTile.getByTestId('add-from-handle').click()
      const menu = page.getByRole('dialog', { name: 'Add node' })
      await menu.locator('[data-agent-id="codex"]').click()
      await expect(menu).toBeHidden()
      await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(2)
      const inspector = page.locator(INSPECTOR)
      // 새 노드의 id 는 에이전트 id 에서 딴다 - 접힌 Advanced › Node ID 가 말한다. 권한도 그 안(Execution)에 있다
      await inspector.getByRole('button', { name: /^Advanced/ }).click()
      await expect(inspector.getByRole('textbox', { name: 'Node ID', exact: true })).toHaveValue('codex')
      // 새 노드의 Permission = Full
      const permSel = inspector.locator('select').filter({ has: page.locator('option[value="full"]') })
      await permSel.last().selectOption('full')
      await page.screenshot({ path: SHOT + 'build-assigned.png' })
      const saved = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST', { timeout: 10000 })
      await page.getByRole('button', { name: 'Save', exact: true }).click()
      expect((await saved).ok()).toBeTruthy()
      const got = await (await request.get(`${API}/api/structures/${id}`)).json()
      const nodes = got.graph.nodes
      expect(nodes.map((n) => n.id)).toEqual(['seed', 'codex'])
      expect(nodes.every((n) => n.agent_ref)).toBeTruthy()
      expect(nodes.find((n) => n.id === 'codex').permission).toBe('full')
      expect(got.graph.edges).toEqual([{ from: 'seed', to: 'codex', transfer: { mode: 'relay', payload: 'full' } }])
      // `+` 로 최종 노드 뒤에 붙였으니 최종이 새 노드로 옮겨 갔다(손으로 고르지 않았다)
      expect(got.graph.final_output).toBe('codex')
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })
})

test.describe('review 2 — Runs timeline from portable recorded responses', () => {
  test('recorded lanes, received handoff, and deduplicated artifacts render without local run files', async ({ page }) => {
    // 저장 API와 이벤트 v2 계약을 브라우저 응답으로 심는다. 실제 원장의 유무·날짜에 기대지 않는다.
    const runId = 'review2-fixture-run'
    const roster = [
      { id: 'hermes', name: 'Hermes', runtime: 'cli', engine: { model_id: 'hermes' } },
      { id: 'claude', name: 'Claude', runtime: 'cli', engine: { model_id: 'claude-code' } },
      { id: 'codex', name: 'Codex', runtime: 'cli', engine: { model_id: 'codex' } },
    ]
    const assignments = [['researcher', 'hermes', 'Researcher'], ['implementer', 'claude', 'Implementer'], ['reviewer', 'codex', 'Reviewer']]
    const structure = {
      meta: { id: 'fixture_research_team', name: 'Recorded research team', version: 1, status: 'draft' },
      graph: {
        nodes: assignments.map(([id, agent_ref, title]) => ({ id, agent_ref, role: { title }, role_prompt: `Perform ${title.toLowerCase()} work.`, transport: 'headless' })),
        edges: [{ from: 'researcher', to: 'implementer' }, { from: 'implementer', to: 'reviewer' }],
        parallel_groups: [], final_output: 'reviewer',
      },
      policy: { max_parallel: 1, max_total_calls: 3 },
    }
    const at = (seconds) => new Date(Date.UTC(2026, 0, 15, 12, 0, seconds)).toISOString()
    const artifact = { node: 'researcher', path: '/recorded/artifacts/researcher/spec.md', kind: 'file', iteration: 1 }
    const events = [{ event: 'run_start', run_id: runId, ts: at(0) }]
    for (const [index, [node, agent_id]] of assignments.entries()) {
      events.push({ event: 'node_state', node, agent_id, state: 'running', iteration: 1, ts: at(index * 4) })
      if (node === 'researcher') events.push({ event: 'artifact', ...artifact, ts: at(3) })
      events.push({ event: 'node_state', node, agent_id, state: 'done', iteration: 1, ts: at(index * 4 + 4) })
    }
    const run = {
      run_id: runId, timestamp: at(0), status: 'completed', query: 'Review a recorded research handoff', structure,
      totals: { calls: 3, seconds: 12, tokens: { total: 120 }, cost_usd: null },
      final_output: 'The implementation matches the research specification.', artifacts: [artifact],
      node_executions: assignments.map(([node, agent_id], index) => ({
        node, agent_id, model: roster[index].engine.model_id, status: 'ok', iteration: 1, seconds: 4,
        transport: 'headless', tokens: { total: 40 }, output_raw: `${node} completed.`,
        prompt_composed: node === 'implementer' ? 'Role: Implementer\n[nabla:handoff] from Researcher\nUse the checked specification.\nInputs:\nSpecification content.' : 'Complete your assigned task.',
      })),
    }
    await page.route('**/api/registry/roster', route => route.fulfill({ json: roster }))
    await page.route('**/api/runs**', route => {
      const url = new URL(route.request().url())
      if (url.pathname === '/api/runs/active') return route.fulfill({ json: [] })
      if (url.pathname === '/api/runs/summary') return route.fulfill({ json: { total: { runs: 1, tokens: 120, cost_usd: null }, today: { runs: 0, cost_usd: null } } })
      if (url.pathname === '/api/runs') return route.fulfill({ json: [{ run_id: runId, timestamp: run.timestamp, query: run.query, structure_id: structure.meta.id, status: 'completed', calls: 3, tokens: 120 }] })
      if (url.pathname === `/api/runs/${runId}`) return route.fulfill({ json: run })
      if (url.pathname === `/api/runs/${runId}/events`) return route.fulfill({ json: { events: events.slice(Number(url.searchParams.get('since') || 0)), next: events.length, done: true } })
      return route.fulfill({ status: 404, json: { detail: 'No recorded response for this request' } })
    })
    await page.goto('/')
    await pickTab(page, 'Runs', 'runs')                             // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
    await page.getByPlaceholder('Search runs').fill(runId)
    // 행은 run id 로 고른다 — 팀 칸은 이름을 보인다(이름이 없는 옛 행만 id)
    const row = page.locator(`[data-testid="run-row"][data-run-id="${runId}"]`)
    await expect(row).toBeVisible({ timeout: 15000 })
    await row.click()
    const tl = page.getByTestId('run-timeline')
    await expect(tl).toBeVisible({ timeout: 10000 })
    for (const agent of ['Hermes', 'Claude', 'Codex']) await expect(tl.getByText(agent, { exact: true })).toBeVisible()
    // 캔버스 캡션 2행은 하네스 표시명이다 — Runs 캔버스에도 로스터가 넘어간다(S1 carry #1, S3 에서 해소)
    await expect(page.locator('.react-flow__node').filter({ hasText: 'Hermes' })).toHaveCount(1)
    await page.screenshot({ path: SHOT + 'runs-timeline.png' })
    // implementer 타일 → 노드 패널: 받은 핸드오프 머리말
    // 타임라인 막대(title 에 노드 이름)로 노드를 고른다 — 캔버스 타일은 react-flow pane 이 포인터를 가로챈다
    await tl.locator('[title*="implementer" i]').first().click()
    const panel = page.getByTestId('node-panel')
    await expect(panel).toBeVisible()
    await expect(panel.getByText('Received handoff')).toBeVisible()
    // 보낸 그대로의 인계 글은 접혀 있다(UI8 · S41) - 펼치면 한 글자도 바뀌지 않은 글이 보인다
    const sent = panel.getByTestId('node-handoff-sent')
    await expect(sent.getByText(/\[nabla:handoff\] from Researcher/)).toBeHidden()
    await sent.getByText('Show what was sent', { exact: true }).click()
    await expect(sent.getByText(/\[nabla:handoff\] from Researcher/)).toBeVisible()
    // 머리의 둘째 줄은 에이전트 이름이고 단계 id · 에이전트 id 는 접힌 Technical details 안에 있다(UI8 · S41)
    await expect(panel.getByTestId('node-panel-who')).toHaveText('Claude')
    const tech = panel.getByTestId('node-technical-details')
    await expect(tech.getByText('implementer', { exact: true })).toBeHidden()
    await tech.getByText('Technical details', { exact: true }).click()
    await expect(tech.getByText('implementer', { exact: true })).toBeVisible()
    // 실행 기록의 머리는 단계 이름 · 회차이고, 보낸 프롬프트는 접혀 있다가 한 글자도 바뀌지 않은 채 펼쳐진다
    const exec = panel.locator('[data-testid="node-exec"][data-node-id="implementer"]')
    await expect(exec).toContainText('Implementer · Round 1')
    await exec.getByRole('button', { name: 'Show what was sent' }).click()
    expect(await exec.locator('pre').first().textContent())
      .toBe('Role: Implementer\n[nabla:handoff] from Researcher\nUse the checked specification.\nInputs:\nSpecification content.')
    await page.screenshot({ path: SHOT + 'node-panel-implementer.png' })
    // researcher 는 spec.md 산출물이 있다
    await tl.locator('[title*="researcher" i]').first().click()
    await expect(panel.getByRole('radio', { name: 'Artifacts 1' })).toBeVisible()
    await expect(panel.getByRole('button', { name: 'spec.md', exact: true })).toHaveCount(1)
    await page.screenshot({ path: SHOT + 'node-panel-researcher.png' })
  })
})
