import { openStudioTeam } from './studio.js'
// 격리 mock에서 실제 대기열·세션·카드·레일 Needs you 팝오버·실행 재개를 잰다. 실모델 호출은 없다.
import { test, expect } from './nablaTest.js'
import { readToken, authHeaders, withApprovalAdmin } from './auth.js'
import { removeTeam } from './cleanup.js'
import { openAgentTeams } from './agentHub.js'
import { openRailPopover } from './frame.js'

/** 레일 Needs you 항목을 눌러 팝오버의 몸통(`needs-you`)을 돌려준다 - 목록은 팝오버를 열어야 보인다 */
const openNeedsYou = async (page) => (await openRailPopover(page, 'Needs you')).getByTestId('needs-you')

test.use({ storageState: { cookies: [], origins: [] } })
test.describe.configure({ mode: 'serial' })
test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Requires an isolated NABLA_MOCK=1 server')
const runIds = []
const teams = []
let previousPolicy = null

test.beforeEach(async ({ page }) => {
  previousPolicy = null
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  // 정책은 별도 브라우저 세션에서 준비하고 매 시험 뒤 원래 값으로 복구한다.
  await withApprovalAdmin(async (admin) => {
    const policy = await (await admin.get('/api/approvals/policy')).json()
    const { warning, updated_at, updated_by, ...settings } = policy
    previousPolicy = settings
    expect((await admin.put('/api/approvals/policy', { data: { ...settings, mode: 'auto', timeout_sec: 900 } })).ok()).toBe(true)
  })
  await page.addInitScript(() => { for (const key of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(key) })
})

test.afterEach(async ({ page }) => {
  try {
    while (runIds.length) await page.request.post(`/api/runs/${runIds.pop()}/stop`)
    while (teams.length) await removeTeam(page.request, teams.pop())
    const items = await (await page.request.get('/api/approvals')).json()
    for (const item of items) await page.request.post(`/api/approvals/${item.id}/deny`)
  } finally {
    // 같은 서버를 쓰는 뒤의 Run 시험이 이 편의 all·auto 정책 때문에 사람을 기다리지 않게 복구한다.
    if (previousPolicy) {
      await withApprovalAdmin(async (admin) => {
        expect((await admin.put('/api/approvals/policy', { data: previousPolicy })).ok()).toBe(true)
      })
      previousPolicy = null
    }
  }
})

// 모델 하나 run(D27 - `POST /api/runs` 의 `model_id`) - 채팅 턴 입구는 D651 3단계에서 걷힌다
async function start(page, data) {
  const response = await page.request.post('/api/runs', { data: { query: 'approval test', model_id: 'claude-code', ...data } })
  expect(response.ok(), await response.text()).toBe(true)
  const { run_id } = await response.json()
  runIds.push(run_id)
  return run_id
}

async function finish(page, id, expected) {
  await expect.poll(async () => (await (await page.request.get(`/api/runs/${id}`)).json()).status, { timeout: 15000 }).toBe(expected)
  return (await (await page.request.get(`/api/runs/${id}`)).json())
}

test('tool request appears in the rail Needs you popover; one-click Allow resumes the real mock run', async ({ page }) => {
  await page.goto('/')
  const id = await start(page, { query: '#approval-tool', permission: 'plan' })
  const sidebar = await openNeedsYou(page)
  await expect(sidebar).toBeVisible()
  await expect(sidebar.getByTestId('needs-you-item')).toHaveCount(1)
  await sidebar.getByTestId('needs-you-item').click()
  const list = page.getByRole('dialog', { name: 'Pending actions' })
  const card = list.getByTestId('permission-card')
  await expect(card).toContainText('Delete file')                                       // 도구는 사람 말이다 - 날 이름(`delete_file`)과 서버 id 는 접힌 Technical details 에 있다
  await expect(card).toContainText('via Mock Files')
  await expect(card.getByTestId('permission-arguments')).toContainText('Path')          // 앱의 도구에 보내는 것이 칸마다 선다
  await expect(card).toContainText('Delete')
  await expect(card).toContainText(/<workspace>[\\/]preview\.txt/)
  await expect(card).not.toHaveClass(/bg-warn/)                                         // 손으로 칠한 경고 상자가 아니라 중립 카드 + 상태 점
  const technical = card.getByTestId('permission-technical-details')
  await expect(technical.locator('dd').first()).toBeHidden()
  await technical.locator('summary').click()
  await expect(technical).toContainText('delete_file')
  await expect(technical).toContainText('mock-files')
  let send
  const sent = new Promise((resolve) => { send = resolve })
  await page.route('**/api/approvals/*/allow', async (route) => { await sent; return route.continue() })
  await card.getByRole('button', { name: 'Allow', exact: true }).click()
  await expect(card.getByRole('button', { name: 'Allowing…', exact: true })).toBeDisabled()
  send()
  const run = await finish(page, id, 'completed')
  expect(run.mock_run).toBe(true)
  expect(run.node_executions[0].approvals[0].decision.by).toBe('session')
  await expect(list.getByText('No pending actions')).toBeVisible()
})

test('Deny prevents a headless node from starting and fails without retry', async ({ page }) => {
  await page.goto('/')
  const id = await start(page, { permission: 'full' })
  await (await openNeedsYou(page)).getByTestId('needs-you-item').click()
  const card = page.getByRole('dialog', { name: 'Pending actions' }).getByTestId('permission-card')
  await expect(card).toContainText('Node start')
  await expect(card).toContainText('Start with full access')                            // 권한은 날 줄(`Permission: full`)이 아니라 문장에 실린다
  await expect(card.getByTestId('permission-arguments')).toHaveText('Requestapproval test')      // 맡긴 일이 선다. 에이전트의 지시문이 아니다
  await expect(card.getByTestId('permission-technical-details')).toContainText('full')   // 날 값은 접힌 Technical details 에 있다
  await card.getByRole('button', { name: 'Deny', exact: true }).click()
  await expect(page.getByTestId('approval-pin-modal')).toHaveCount(0)
  const run = await finish(page, id, 'failed')
  expect(run.node_executions).toHaveLength(1)
  expect(run.node_executions[0].reason).toBe('permission_denied')
  expect(run.call_executions || []).toHaveLength(0)
})

test('unattached CLI requests open from the rail Needs you popover and can be denied with a token', async ({ page }) => {
  // CLI 하트비트와 서버의 미부착 요청은 같은 대기다. 게이트 행으로 다시 세면 안 된다.
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: [
    { run_id: 'test-cli', source: 'cli', nodes: { worker: { state: 'waiting', reason: 'awaiting_permission' } } },
  ] } }))
  await page.goto('/')
  const response = await page.request.post('/api/approvals', { headers: authHeaders(), data: {
    cli_run_id: 'test-cli', agent: 'cli-agent', node: 'worker',
    action: { source: 'mcp', tool: 'publish_report', command: 'git push', paths: ['output/report.txt'] },
  } })
  expect(response.ok()).toBe(true)
  const item = await response.json()
  expect(item.run_id).toBeNull()
  const sidebar = await openNeedsYou(page)
  await expect(sidebar.getByTestId('needs-you-item')).toHaveCount(1)
  await sidebar.getByTestId('needs-you-item').click()
  const card = page.getByRole('dialog', { name: 'Pending actions' }).getByTestId('permission-card')
  await expect(card).toContainText('Publish report')
  await expect(card).toContainText('git push')
  await expect(card).toContainText('External send')
  const denied = await page.request.post(`/api/approvals/${item.id}/deny`, { headers: authHeaders() })
  expect(denied.ok()).toBe(true)
  await expect(page.getByRole('dialog', { name: 'Pending actions' }).getByText('No pending actions')).toBeVisible()
})

test('Build uses the tool approval card and stopping cancels its wait', async ({ page }) => {
  const id = 'e2e-approval-tool-team'
  const structure = { meta: { id, name: 'Approval tool test', version: 1, status: 'draft' },
    graph: { nodes: [{ id: 'worker', kind: 'agent', model: { id: 'claude-code' }, role_prompt: '#approval-tool', permission: 'plan', output_contract: 'prose' }],
      edges: [], final_output: 'worker' }, policy: { retry_per_node: 0, on_node_failure: 'abort' } }
  const saved = await page.request.post('/api/structures', { data: structure })
  expect(saved.ok(), await saved.text()).toBe(true)
  teams.push(id)
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, id)
  await page.getByTestId('studio-run').click()
  const sheet = page.getByTestId('run-sheet')
  await sheet.getByPlaceholder('Describe the task for this team').fill('#approval-tool')
  const created = page.waitForResponse((res) => res.url().endsWith('/api/runs') && res.request().method() === 'POST')
  await sheet.getByRole('button', { name: 'Run', exact: true }).click()
  const { run_id } = await (await created).json()
  runIds.push(run_id)
  const bar = page.getByTestId('approvals-bar')
  await expect(bar.getByTestId('permission-card')).toContainText('Delete file')
  await expect((await openNeedsYou(page)).getByTestId('needs-you-item')).toHaveCount(1)
  await page.keyboard.press('Escape')                                                    // 목록만 확인하고 팝오버를 닫는다
  await page.request.post(`/api/runs/${run_id}/stop`)
  const run = await finish(page, run_id, 'stopped')
  expect(run.node_executions[0].approvals[0].state).toBe('cancelled')
  await expect(bar).toBeHidden()
})

// Chat 의 턴 안에 같은 승인 카드가 서고 Deny 가 그 턴을 끝내던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654 - 같은 카드는 Inbox · Needs you · Runs 에 선다)
