// 팀 워크플로를 mock 백엔드에서(S2 build-home, 2026-09-04) — Build 홈의 카드 목록 · 작업 폴더가 필요한 팀은 폴더 없이 못 돈다 ·
// Stop 이 다음 모델 호출 전에 멈춘다. 옛 첫 시험(M3 완료 조건 — Templates 서랍의 Pipeline 을 펼쳐 슬롯마다 배정하고 돌리던 것)은
// 출하 프리셋 · 패턴과 함께 걷혔고(2026-10-11), 빈 캔버스에서 팀을 짓고 돌려 Runs 에서 결과를 읽는 끝에서 끝까지는
// build-from-empty.spec.js 가 맡는다(running → Stop → Completed · 대화 보기 · 라이브 절 · mock_run 까지 그쪽으로 옮겼다).
//
// Run 을 **실제로 누른다.** 그래서 가짜 에이전트의 서버(`NABLA_MOCK_E2E=1`)에서만 돌고, 아니면 건너뛴다.
// mock 어댑터는 `NABLA_MOCK_DELAY` 초만큼 노드마다 자므로 `running` 이 한 프레임보다 길게 남는다. 끝나면 서버 기록의
// `mock_run` 이 true 인 것까지 본다 — 실모델이 돌았다면 여기서 빨강이다.
import { test, expect } from './nablaTest.js'
import { selectTeam, agentHubTab, openAgentTeams } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'

test.describe('team workflow on the mock backend — the home, the folder rule and Stop', () => {
  test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend. Set NABLA_MOCK_E2E=1 with NABLA_BASE_URL / NABLA_API_URL pointing at it.')

  test.beforeEach(async ({ page }) => {
    // 플랫폼은 Nabla 로 고정 — 이전 실행이 Del 로 두고 갔을 수 있다. 작업 폴더도 비운다(시트의 폴더 칩이 결정론적이게).
    await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
    await page.goto('/')
    await expect(agentHubTab(page)).toBeVisible()
  })

  // ── S2 QA 가 일회용 스펙으로만 증명했던 셋(S2 carry #4) — 여기로 흡수(S3) ──
  test('the team list shows saved workflows', async ({ page }) => {
    await openAgentTeams(page)
    await expect(page.getByTestId('team-list')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Save', exact: true })).toHaveCount(0)
    await expect(page.getByTestId('team-detail')).toHaveCount(0)
    const cards = page.getByTestId('team-row')
    await expect(cards.first()).toBeVisible({ timeout: 10000 })
    await expect(cards.filter({ hasText: 'Smoke team' })).toHaveCount(1)
  })

  test('a team whose policy requires a working folder cannot run without one', async ({ page, request }) => {
    const id = `s3req_${Date.now().toString(36)}`
    const team = {
      meta: { id, name: 'S3 requires folder', version: 1, status: 'draft', task_tags: [], description: '' },
      graph: { nodes: [{ id: 'solo', agent_ref: 'claude', role_prompt: '역할', output_contract: 'prose' }], edges: [], parallel_groups: [], final_output: 'solo' },
      policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0, workspace: 'required' },
    }
    const saved = await request.post(`${API}/api/structures`, { data: team })
    expect(saved.ok()).toBeTruthy()
    let runPosts = 0
    page.on('request', (r) => { if (r.url().endsWith('/api/runs') && r.method() === 'POST') runPosts += 1 })
    try {
      await openAgentTeams(page)
      await selectTeam(page, id)
      await expect(page.getByTestId('team-detail').getByTestId('team-member')).toHaveCount(1, { timeout: 10000 })
      await page.getByRole('button', { name: 'Run with team', exact: true }).click()
      const sheet = page.getByTestId('run-sheet')
      await expect(sheet.getByText('required', { exact: true })).toBeVisible()
      await sheet.getByPlaceholder('Describe the task for this team').fill('needs a folder')
      await sheet.getByRole('button', { name: 'Run', exact: true }).click()
      await expect(sheet.getByText('This team requires a working folder')).toBeVisible()
      await expect(sheet).toBeVisible()
      expect(runPosts).toBe(0)
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })

  test('Stop ends the run before the next model call and the toolbar returns to Run', async ({ page, request }) => {
    await openAgentTeams(page)
    await selectTeam(page, 'smoke_team')
    await expect(page.getByTestId('team-detail').getByTestId('team-member')).toHaveCount(3, { timeout: 10000 })
    await page.getByRole('button', { name: 'Run with team', exact: true }).click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByPlaceholder('Describe the task for this team').fill('smoke: stop me')
    const created = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST', { timeout: 15000 })
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    const response = await created
    expect(response.ok(), await response.text()).toBeTruthy()
    const { run_id: runId } = await response.json()
    await expect(page.locator('[data-testid="session-row"][data-state="running"]').first()).toBeVisible({ timeout: 15000 })
    await page.getByRole('button', { name: 'Stop', exact: true }).click()
    await expect(page.getByRole('region', { name: 'Live run' })).toHaveCount(0, { timeout: 20000 })
    await expect(page.getByRole('button', { name: 'Run with team', exact: true })).toBeEnabled()
    await expect(page.getByTestId('run-summary')).toHaveCount(0)
    const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
    expect(run.status).toBe('stopped')
    expect(run.mock_run).toBe(true)
  })
})
