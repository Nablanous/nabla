import { openStudioTeam } from './studio.js'
// 엣지 승인 게이트가 화면에서 실제로 서는가 (S4 edge-human-gate, D109).
//
// Run 을 **실제로 누른다.** 그래서 가짜 에이전트의 서버(`NABLA_MOCK_E2E=1`)에서만 돌고, 아니면 건너뛴다.
//
// 팀은 캔버스로 그리지 않고 API 로 심는다 — 이 스펙이 재는 것은 "엣지에 approval 을 켜면 실행이
// 멈추고 사람에게 묻는가" 이지 엣지를 그리는 조작이 아니다(그쪽은 node-edge-diet.spec.js).
import { test, expect } from './nablaTest.js'
import { openAgentTeams } from './agentHub.js'
import { removeRun, removeTeam } from './cleanup.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const TEAM = 's4_edge_gate_e2e'
let started = null      // 이 시험이 띄운 run - 중간에 떨어져도 걷는다. 도는 run 이 남으면 다음 시도가 Run 단추를 못 찾는다

function team() {
  const node = (id, title) => ({
    id,
    model: { id: 'claude-code' },
    agent_ref: 'claude',
    role_prompt: `You are the ${title}. Answer in one short sentence.`,
    role: { title },
    output_contract: 'prose',
  })
  return {
    meta: { id: TEAM, name: 'S4 edge gate (e2e)', version: 1, status: 'draft' },
    graph: {
      nodes: [node('drafter', 'Drafter'), node('shipper', 'Shipper')],
      edges: [{
        from: 'drafter', to: 'shipper', approval: true,
        handoff: { goal: 'Ship the draft only if it is safe' },
        transfer: { mode: 'relay', payload: 'full' },
      }],
      parallel_groups: [],
      final_output: 'shipper',
    },
    policy: { workspace: 'none', max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
}

async function startRun(page, request) {
  await request.post(`${API}/api/structures`, { data: team() })
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, TEAM)
  // 게이트 엣지에는 선 가운데 승인 알약이 하나 선다(옛 글리프 `‖` 는 걷혔다 — ui-overhaul §8.2).
  await expect(page.getByTestId('edge-approval')).toBeVisible({ timeout: 15000 })

  const runBtn = page.getByTestId('studio-run')
  await expect(runBtn).toBeEnabled()
  await runBtn.click()
  const sheet = page.getByTestId('run-sheet')
  await sheet.getByPlaceholder('Describe the task for this team').fill('smoke: draft then ship')
  const created = page.waitForResponse(
    (r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST', { timeout: 15000 })
  await sheet.getByRole('button', { name: 'Run', exact: true }).click()
  const { run_id: runId } = await (await created).json()
  started = runId
  expect(runId).toBeTruthy()

  // 게이트 — Run 뒤에는 대화 보기가 선다(D790). 사람을 기다리는 단계의 대화가 열리고 물음은 그 안에 있다. 이 단계는 아직 시작한 적이 없다.
  const session = page.getByTestId('run-sessions').getByTestId('session')
  await expect(session).toHaveAttribute('data-node', 'shipper', { timeout: 30000 })
  const ask = session.getByTestId('approve-box')
  await expect(ask).toContainText('Ship the draft only if it is safe')
  await expect(page.getByTestId('run-status')).toHaveText('Needs you')
  return { runId, ask }
}

test.describe('edge approval gate (mock backend)', () => {
  test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend. Set NABLA_MOCK_E2E=1 with NABLA_BASE_URL / NABLA_API_URL pointing at it.')

  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {}
    })
  })

  // 띄운 run 과 심은 팀은 도로 걷는다 — `structures/` 는 추적 파일 자리라 스펙이 레포에 팀을 남기면 안 된다.
  test.afterEach(async ({ request }) => {
    const run = started
    started = null
    await removeRun(request, run)
    await removeTeam(request, TEAM)
  })

  test('the run pauses at the gate; approving passes the note downstream and finishes', async ({ page, request }) => {
    const { runId, ask } = await startRun(page, request)

    await ask.getByLabel('Approval note').fill('ship it, but keep it short')
    await ask.getByRole('button', { name: 'Approve', exact: true }).click()

    await expect(page.getByTestId('run-status')).toHaveText(/Completed/, { timeout: 60000 })
    await expect(page.getByTestId('approve-box')).toHaveCount(0)

    const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
    expect(run.mock_run).toBe(true)
    expect(run.status).toBe('completed')
    // 승인 코멘트가 타깃 노드의 입력에 붙었다.
    const shipper = run.node_executions.find((e) => e.node === 'shipper')
    expect(shipper.prompt_composed).toContain('[승인자 코멘트]')
    expect(shipper.prompt_composed).toContain('ship it, but keep it short')
  })

  test('rejecting with no loop behind the gate stops the run and marks the node rejected', async ({ page, request }) => {
    const { runId, ask } = await startRun(page, request)

    await ask.getByLabel('Approval note').fill('not safe yet')
    await ask.getByRole('button', { name: 'Reject', exact: true }).click()

    await expect(page.getByTestId('run-status')).toHaveText(/Stopped/, { timeout: 60000 })

    const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
    expect(run.status).toBe('stopped')
    expect(run.node_states.shipper.state).toBe('stopped')
    expect(run.node_states.shipper.reason).toBe('rejected')
    // 게이트에서 멈춘 노드는 시작한 적이 없다 — 실행 기록이 없다(불변식 6).
    expect(run.node_executions.some((e) => e.node === 'shipper')).toBe(false)
  })
})
