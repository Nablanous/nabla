import { openStudioTeam } from './studio.js'
// 실제 mock 실행을 보면서 병렬 업무, 검토 진입, 승인 후 완료를 확인한다.
// 패턴 템플릿을 재던 두 시험(MethodConfig 의 기본 배정 · Research to Design 삽입)은 출하 프리셋 · 패턴과 함께 걷혔다(2026-10-11).
import { test, expect } from './nablaTest.js'
import { openAgentTeams } from './agentHub.js'


const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const TEAM = 'build_progress_e2e'

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k)
  })
})

test('progress folds expanded tasks and reports missing deliverables without inventing success', async ({ page }) => {
  await page.goto('/')
  const rows = await page.evaluate(async () => {
    const { progressRows } = await import('/src/components/BuildProgress.jsx')
    // 펼친 블록의 점 붙은 id(block.worker · block.cad)는 중첩 팀(kind: org)의 평탄화가 낸다 — 행은 run_start 스냅숏에서 읽는다
    const structure = { graph: { nodes: [{ id: 'block', kind: 'org', org_ref: 'inner_team' }] } }
    const snapshot = { graph: { nodes: [
      { id: 'block.worker', is_template: true, role: { title: 'Research' }, agent_ref: 'researcher' },
      { id: 'block.cad', role: { title: 'CAD' }, agent_ref: 'maker' },
    ] } }
    const events = [
      { event: 'run_start', structure: snapshot },
      { event: 'node_state', node: 'block.worker#0', state: 'done' },
      { event: 'node_state', node: 'block.worker#1', state: 'running' },
      { event: 'node_state', node: 'block.cad', state: 'done' },
      { event: 'node_end', node: 'block.cad', status: 'ok', output_preview: '{"status":"blocked","artifacts":[]}' },
    ]
    return progressRows(structure, events, null, [{ id: 'maker', name: 'CAD agent' }])
      .map((r) => ({ id: r.node.id, agent: r.agent, state: r.info.state, handoff: r.info.handoffNeeded }))
  })
  expect(rows.map((r) => r.id)).toEqual(['block.cad', 'block.worker#0', 'block.worker#1'])
  expect(rows.find((r) => r.id === 'block.worker#1').state).toBe('running')
  expect(rows.find((r) => r.id === 'block.cad')).toMatchObject({ agent: 'CAD agent', state: 'done', handoff: true })
})

test.describe('workflow progress with an actual mock run', () => {
  test.skip(!MOCK, 'Requires NABLA_MOCK_E2E=1 and a separate mock backend.')
  test.afterAll(async ({ request }) => { await request.delete(`${API}/api/structures/${TEAM}`) })

  test('shows completed and waiting tasks; review opens the approval in one click', async ({ page, request }) => {
    const agent = (id, title) => ({ id, agent_ref: 'claude', role: { title }, role_prompt: '짧은 결과를 작성하라.', transport: 'headless' })
    const edge = (from, to) => ({ from, to, transfer: { mode: 'relay', payload: 'full' } })
    const team = {
      meta: { id: TEAM, name: 'Build progress test', status: 'draft' },
      graph: { nodes: [agent('research', 'Research sources'), agent('checks', 'Check constraints'),
        { id: 'review', kind: 'human', role: { title: 'Design review' }, prompt: 'Review the research and constraints.' }, agent('deliver', 'Delivery')],
      edges: [edge('research', 'review'), edge('checks', 'review'), edge('review', 'deliver')], parallel_groups: [], final_output: 'deliver' },
      policy: { workspace: 'none', max_parallel: 2, retry_per_node: 0, on_node_failure: 'abort' },
    }
    const saved = await request.post(`${API}/api/structures`, { data: team })
    expect(saved.ok()).toBeTruthy()
    await page.goto('/')
    await openAgentTeams(page)
    await openStudioTeam(page, TEAM)
    await page.getByTestId('studio-run').click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByPlaceholder('Describe the task for this team').fill('Research a small desk organizer concept.')
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    const progress = page.getByTestId('build-progress')
    await expect(progress).toBeVisible()
    await expect(progress.locator('[data-node="review"]')).toHaveAttribute('data-state', 'waiting', { timeout: 30000 })
    await expect(progress.locator('[data-state="done"]')).toHaveCount(2)
    await expect(progress.locator('[data-node="deliver"]')).toHaveAttribute('data-state', 'idle')
    await progress.getByTestId('review-next-task').click()
    const detail = page.getByTestId('progress-detail')
    await expect(detail.getByRole('dialog', { name: 'Task details: Design review' })).toBeVisible()
    await expect(detail).toContainText('Review inputs')
    await expect(detail).toContainText('Review the research and constraints.')
    const approval = detail.getByTestId('approve-box')
    await approval.getByRole('textbox').fill('Proceed with the checked dimensions.')
    await approval.getByRole('button', { name: 'Approve', exact: true }).click()
    await detail.getByRole('button', { name: 'Close task details', exact: true }).click()
    await expect(progress.getByTestId('review-next-task')).toBeHidden()
    await expect(progress.locator('[data-state="done"]')).toHaveCount(4, { timeout: 30000 })
    await expect(progress).toContainText('4/4 steps finished')
  })
})
