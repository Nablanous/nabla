// D410 — 검증이 끝내 통과하지 못한 run 은 Completed 가 아니라 Verification failed 로 보인다.
// 격리 mock 인스턴스(NABLA_MOCK_E2E=1)에서 진짜 팀을 돌린다: 요약 ⇄ 사실 검증, mock 판정자는 열거에 'pass' 가 없으면 늘 첫 대안(fail)을 낸다
// → 재작업 한 번을 쓰고도 끝내 통과 못 한다. 모델 호출 0 — 서버가 기록한 status 를 화면이 어떻게 읽는지(라벨 · 색 · 필터 · 재개 · 최종 결과 머리)를 잰다.
// 만든 팀과 run 은 finally 에서 지운다.
//
// ⚠️ Run 을 **실제로 누른다.** 상주(:5173 → :8000, 실모델)에서는 돌면 안 된다 — `NABLA_MOCK_E2E=1` 이 아니면 건너뛴다(다른 Run 스펙과 같은 규칙,
// 절차는 team-run.spec.js 머리). 켜져 있어도 서버가 mock 이 아니면(`mock_run` 이 거짓) 아래에서 멈춘다.
import { test, expect } from '@playwright/test'
import { authHeaders } from './auth.js'
import { removeRun, removeTeam } from './cleanup.js'
import { pickTab } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const uid = () => Math.random().toString(36).slice(2, 8)

const team = (id, name) => ({
  meta: { id, name, version: 1, status: 'draft', description: 'D410 fixture — deleted by the spec' },
  graph: {
    nodes: [
      { id: 'summarize', agent_ref: 'claude', role_prompt: 'write a short cited summary', position: { x: 80, y: 120 } },
      { id: 'fact_check', agent_ref: 'claude', role_prompt: 'check the summary', output_contract: 'structured_json',
        output_schema: { verdict: 'fail|retry', failed_items: 'list', feedback: 'str', verified_summary: 'str' },
        display_field: 'verified_summary', position: { x: 380, y: 120 } },
    ],
    edges: [
      { from: 'summarize', to: 'fact_check', transfer: { mode: 'relay', payload: 'full' } },
      { from: 'fact_check', to: 'summarize', condition: "output.verdict != 'pass'", max_iterations: 1,
        transfer: { mode: 'relay', payload: 'structured_json', cap: 16000 } },
    ],
    parallel_groups: [], final_output: 'fact_check',
  },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0, max_total_calls: 8 },
})

test('a run whose checker never passes shows Verification failed, a marked answer and Resume', async ({ page, request }) => {
  test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend. Set NABLA_MOCK_E2E=1 with NABLA_BASE_URL / NABLA_API_URL pointing at it.')
  const id = 'd410_' + uid()
  const query = `D410 check ${id}`
  const saved = await request.post(`${API}/api/structures`, { data: team(id, `D410 ${id}`), headers: authHeaders() })
  expect(saved.ok(), 'saving the fixture team').toBeTruthy()
  let runId
  try {
    const started = await request.post(`${API}/api/runs`, { data: { structure_id: id, query }, headers: authHeaders() })
    expect(started.ok(), 'starting the run').toBeTruthy()
    runId = (await started.json()).run_id
    const read = async () => (await request.get(`${API}/api/runs/${runId}`, { headers: authHeaders() })).json()
    await expect.poll(async () => (await read()).status, { timeout: 30000 }).not.toBe('running')
    const run = await read()
    expect(run.mock_run, 'the instance must run mock agents — never press Run against real ones').toBe(true)
    expect(run.status).toBe('verification_failed')
    expect(run.final_output).toMatch(/^⚠ UNVERIFIED/)
    expect(run.outcome.unresolved).toHaveLength(1)

    await page.goto('/')
    await pickTab(page, 'Runs', 'runs')                             // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)

    // 목록 — 날 이름이 아니라 라벨, 완료의 초록이 아니라 실패의 빨강
    const row = page.locator('[data-testid="run-row"]').filter({ hasText: query })
    await expect(row).toContainText('Verification failed')
    await expect(row).not.toContainText('Completed')
    await expect(row).toHaveAttribute('data-status', 'verification_failed')
    // 상태 거름은 목록 머리의 ⋯ 안이다(D701) - 항목이 있다
    const filter = async (label) => {
      await page.getByTestId('runs-filter-menu').click()
      await page.getByRole('menuitem', { name: label, exact: true }).click()
    }
    await filter('Verification failed')
    await expect(row).toBeVisible()
    await expect(page.getByTestId('runs-filter-line')).toContainText('Verification failed')
    await filter('Completed')
    await expect(row).toHaveCount(0)
    await filter('All statuses')

    // 상세 — 최종 결과가 검증되지 않았다고 먼저 말하고, 재개 단추가 있다
    await row.click()
    await expect(page.getByTestId('run-final-output')).toContainText('UNVERIFIED')
    await expect(page.getByRole('button', { name: 'Resume' })).toBeVisible()
  } finally {
    await removeRun(request, runId)
    await removeTeam(request, id)
  }
})
