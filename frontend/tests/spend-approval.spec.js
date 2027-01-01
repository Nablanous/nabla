// 종량 API 비용 문의 화면(Nebula N1b-1) - Inbox 의 비용 카드와 `Active budgets` · Settings › Spend · 연결 시험의 비용 창 · 시작 호출자(Chat · Team · Runs · 노드 대화)가 받는 202.
//
// ⚠️ 격리 mock 인스턴스에서만 돈다(`NABLA_MOCK_E2E=1` + 그 인스턴스의 `NABLA_ROOT`). mock 인스턴스에서 비용 문은 기본으로 가만히 있다(어댑터가 돈을 쓸 수 없다) -
// 백엔드를 `NABLA_SPEND_GATE=on` 으로 띄우면 Task 문 · 진단 문(연결 시험)은 살아나고, 시작 문(run · chat)은 mock 공장이 `spends_money=False` 를 밝혀 여전히 열려 있다.
// 그래서 시작 호출자(Chat · Team · Runs · 노드 대화)의 202 는 서버가 아니라 `page.route` 로 흉내 낸 응답으로 잰다(모양은 서버의 `RunRefused.body()` 와 같다).
//
// 심는 법 - 이 파일이 직접 한다(별도 준비 단계가 없다):
//  · 종량 API 모델 둘을 API 로 등록한다. `e2e-paid` 는 단가 행 + 아래 증거 행이 있어 상한을 구할 수 있다(승인으로 열린다). `e2e-unbounded` 는 단가만 있어 출력 상한
//    증거가 없다(`cost_bound_unavailable` - 승인으로도 안 열린다). 둘 다 `https://….invalid` 주소라 어떤 경우에도 불리지 않는다(Task 는 mock 어댑터가 돌고, 연결 시험은
//    누르기 직전까지만 간다).
//  · 증거 행은 이 인스턴스의 `registry/spend_bounds.json`(`NABLA_ROOT` 아래 - 서버가 읽을 때마다 새로 읽는다)에 쓰고 끝나면 원래 내용으로 되돌린다. 이 행은 시험용으로
//    지어낸 값이다 - 실제 측정이 아니고 저장소의 표에는 들어가지 않는다.
//  · Task 는 연결을 하나 만들어 `POST /api/tasks` 로 맡긴다 → 202 와 대기 승인. 승인은 브라우저 세션이 눌러야 하므로(토큰은 403) 화면 밖의 승인도 로그인한 요청 컨텍스트로 한다.
//
// 돌리는 법:
//   python scripts/browser_tests.py spend-approval.spec.js --env NABLA_SPEND_GATE=on --env NABLA_MOCK_DELAY=25 --env E2E_PAID_API_KEY=fake
// `NABLA_MOCK_DELAY=25` 는 승인한 Task 의 run 이 몇 초 안에 끝나 예약이 풀리지 않게 한다 - 상한을 낮추는 시험(shrink)은 그 사이 살아 있는 승인이 필요하다.
// `E2E_PAID_API_KEY` 는 등록한 모델이 "키가 있다" 로 읽히게 하는 값이다(가짜여도 된다 - 부르지 않는다).
import { test, expect, request } from './nablaTest.js'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { readToken } from './auth.js'
import { decideLater } from './approvalWindow.js'
import { removeChatSession, removeModel } from './cleanup.js'
import { selectTeam, openAgentHub, openAgentTeams, openBaseAgent } from './agentHub.js'
import { chooseWay, openAdvanced, openCreateAgent } from './addAgent.js'
import { needRow, needRows, openInbox as openInboxView, openNeed, openSettingsSection, pickTab, quietBotChats, quietRow } from './frame.js'

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const ROOT = process.env.NABLA_ROOT || ''
const PAID = 'e2e-paid'
const UNBOUNDED = 'e2e-unbounded'
const PAID_MODEL = 'paid-e2e-1'
const COST_MESSAGE = 'This uses a paid API. Approve its cost in Inbox, then send it again.'
const DONE = ['rejected', 'withdrawn', 'completed', 'failed', 'stopped']
const stamp = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 5)
// Agent Hub › Add agent ▾ › Create agent… › API model › Custom - 접힌 Advanced(Agent ID · Server address · 단가)까지 열어 폼을 돌려준다
async function openCustomApi(page) {
  const panel = await openCreateAgent(page)
  await chooseWay(panel, 'http')
  await panel.getByTestId('provider-custom_api').click()
  await openAdvanced(panel)
  return panel
}

// 시험용으로 지어낸 증거 행 - `spend_gate.row_valid` 가 바라는 모양이다(상한에서 끊겼고, 과금하는 출력 칸의 값이 보낸 상한 이하, 문맥 창이 출처와 함께).
const FIXTURE_ROW = {
  pair: { harness: PAID, model: PAID_MODEL, effort: '*' },
  measured_on: '2026-10-20', api_version: 'openai_compat https://paid.e2e.invalid/v1', method: 'E2E fixture row - not a measurement',
  output_cap: 16, cap_field: 'max_tokens', finish_reason: 'length', usage_field: 'completion_tokens', usage: { completion_tokens: 16 },
  context_window: { tokens: 128000, source_url: 'https://example.org/e2e-context-window', read_on: '2026-10-20' }, result: 'capped',
}
const BOUNDS = (rows) => ({ schema: 'nabla.spend_bounds/1', note: 'E2E fixture - written by frontend/tests/spend-approval.spec.js on an isolated data root only', rows })
const apiModel = (id, model) => ({
  id, provider: 'external', interface: 'api', tier: 'mid', agentic: false, supports_session: false,
  api: { format: 'openai_compat', base_url: `https://${id}.e2e.invalid/v1`, api_key_env: 'E2E_PAID_API_KEY', model },
  submodels: [model], pricing: { input_per_mtok: 1, output_per_mtok: 2, currency: 'USD' }, notes: 'spend-approval e2e fixture',
})

let admin = null
let gateOn = false
let boundsFile = ''
let boundsBefore = null
const taskIds = []
const connections = []
const chatSessions = []

async function login(context) {
  const res = await context.post('/api/auth/login', { data: { token: readToken() } })
  expect(res.ok(), `login failed (HTTP ${res.status()})`).toBeTruthy()
}

// 연결 하나 + Task 하나. 종량 대상이면 202 `needs_cost_approval` 이다(Task 는 만들어졌고 아직 시작하지 않았다).
async function delegate(label, { agent = PAID, text } = {}) {
  const conn = `sa-${label}-${stamp()}`
  const put = await admin.put(`/api/connections/${conn}`, { data: { kind: 'local', service: 'claude', allow: { agents: [PAID, UNBOUNDED], max_permission: 'plan' } } })
  expect(put.ok(), await put.text()).toBeTruthy()
  connections.push(conn)
  const task = text ?? `Spend spec ${label} ${stamp()}`
  const res = await admin.post('/api/tasks', { data: { connection: conn, request_id: `req-${stamp()}`, task, agent_id: agent, permission: 'plan' } })
  const body = await res.json()
  // 비용 문이 붙들면 202 의 `task_id`, 아니면 Task 그대로라 `id` 다. 어느 쪽이든 시작 승인을 기다리는 Task 가 생겼으니 `retire` 가 치워야 한다(D551) -
  // 남으면 시작 승인 창이 뒤의 모든 스펙에서 화면을 덮는다
  const taskId = body.task_id ?? body.id
  if (taskId) taskIds.push(taskId)
  return { conn, task, res, body, taskId, approvalId: body.approval_id }
}

// 시험이 만든 Task 를 모두 끝내고 예약이 풀릴 때까지 기다린다 - 앞 시험의 예약이 뒤 시험의 "오늘 남은 몫" 을 흐리지 않게
async function retire() {
  for (const id of taskIds) {
    const t = await (await admin.get(`/api/tasks/${id}`)).json().catch(() => ({}))
    if (['requested', 'running', 'waiting'].includes(t.status)) await admin.post(`/api/tasks/${id}/stop`, { data: {} }).catch(() => {})
  }
  await expect.poll(async () => {
    const states = await Promise.all(taskIds.map(async (id) => (await (await admin.get(`/api/tasks/${id}`)).json().catch(() => ({}))).status))
    return states.every((s) => !s || DONE.includes(s))
  }, { timeout: 30000 }).toBe(true)
  await expect.poll(async () => (await (await admin.get('/api/spend/today')).json()).reserved_usd_milli, { timeout: 30000 }).toBe(0)
  taskIds.length = 0
}

async function setCap(usd) {
  const res = await admin.put('/api/spend/policy', { data: { daily_cap_usd: usd } })
  expect(res.ok(), await res.text()).toBeTruthy()
}

// `waiting` - 앱이 열리자마자 서는 시작 승인 창(personal 봇의 팀 실행 요청)을 그만큼 미룬 뒤 Inbox 로 간다(approvalWindow.js)
async function openInbox(page, waiting = 0) {
  await page.goto('/')
  await decideLater(page, waiting)
  await openInboxView(page)                                                               // Inbox 는 레일에 없다(D660) - 팔레트로 연다
}
// Settings 칸(D670)은 지난번 절이나 첫 절(Account)로 열린다 - Spend 절을 골라 연다
async function openSettings(page) {
  await page.goto('/')
  await openSettingsSection(page, 'spend')
  await expect(page.getByTestId('spend-settings')).toBeVisible()
}
const costCard = (page, approvalId) => page.locator(`[data-testid="cost-approval-card"][data-approval-id="${approvalId}"]`)

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 `Needs you` 와 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test.describe('the metered-API cost gate screens (isolated mock instance with NABLA_SPEND_GATE=on)', () => {
  test.skip(!MOCK || !ROOT, 'Needs an isolated NABLA_MOCK=1 instance: set NABLA_MOCK_E2E=1 and NABLA_ROOT (see the header of this file).')

  test.beforeAll(async () => {
    admin = await request.newContext({ baseURL: process.env.NABLA_BASE_URL })
    await login(admin)
    boundsFile = join(ROOT, 'registry', 'spend_bounds.json')
    boundsBefore = existsSync(boundsFile) ? readFileSync(boundsFile, 'utf-8') : null
    writeFileSync(boundsFile, JSON.stringify(BOUNDS([FIXTURE_ROW]), null, 2) + '\n', 'utf-8')
    for (const entry of [apiModel(PAID, PAID_MODEL), apiModel(UNBOUNDED, 'unbounded-e2e-1')]) {
      const saved = await admin.post('/api/registry/models', { data: entry })
      expect(saved.ok(), await saved.text()).toBeTruthy()
    }
    // 비용 문이 켜져 있는가 - 종량 대상의 Task 가 시작하지 않고 202 로 승인을 기다린다. 아니면 이 인스턴스는 `NABLA_SPEND_GATE=on` 이 아니다
    const probe = await delegate('detect')
    expect(probe.taskId, 'the detect Task must be tracked or it stays waiting for start approval').toBeTruthy()
    gateOn = probe.res.status() === 202
    await retire()
  })

  test.afterAll(async () => {
    if (!admin) return
    await retire().catch(() => {})
    await setCap(5).catch(() => {})
    for (const conn of connections) await admin.post(`/api/connections/${conn}/revoke`).catch(() => {})
    const cleaner = await request.newContext({ baseURL: process.env.NABLA_BASE_URL })
    for (const id of [PAID, UNBOUNDED]) await removeModel(cleaner, id)
    for (const id of chatSessions) await removeChatSession(cleaner, id)
    await cleaner.dispose()
    if (boundsFile) {
      if (boundsBefore == null) writeFileSync(boundsFile, JSON.stringify(BOUNDS([]), null, 2) + '\n', 'utf-8')
      else writeFileSync(boundsFile, boundsBefore, 'utf-8')
    }
    await admin.dispose()
  })

  test.beforeEach(() => { test.skip(!gateOn, 'The instance did not hold the paid Task for approval - start the backend with NABLA_SPEND_GATE=on') })

  // ── Inbox ────────────────────────────────────────────────────────────────────────────
  test('a paid Task waits as a card with its estimate, its models and today\'s budget - and nothing runs', async ({ page }) => {
    const seeded = await delegate('card')
    try {
      expect(seeded.res.status()).toBe(202)
      expect(seeded.body).toMatchObject({ status: 'needs_cost_approval', estimate: { basis: 'assumed_tokens' } })
      // 바깥 연결이 맡긴 Task 라 시작 승인 창도 선다(D551). 비용 승인 하나가 시작을 겸하므로 창은 그 말을 하고 Approve 를 켜지 않는다
      await page.goto('/')
      const win = page.getByTestId('start-approval-window')
      await expect(win.getByTestId('start-approval-task')).toHaveText(seeded.task)
      await expect(win.getByTestId('start-approval-cost-wait')).toHaveText('Approve its API cost first.')
      await expect(win.getByTestId('start-conditions')).toBeVisible()                           // 서버의 start_view 를 읽었다
      await expect(win.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
      await decideLater(page, 1)
      await openInboxView(page)
      await expect(needRow(page, `cost:${seeded.approvalId}`)).toBeVisible()
      await expect(needRows(page)).toHaveCount(1)                                                // 비용의 답이 시작도 정한다 - 한 일을 두 줄로 묻지 않는다
      const card = costCard(page, seeded.approvalId)
      await expect(card).toBeVisible()
      await expect(card).toHaveAttribute('data-scope', 'task')
      await expect(card.getByRole('heading', { level: 3 })).toHaveText('Paid API cost for this task')
      await expect(card.locator('.chip')).toHaveCount(0)
      await expect(card.getByTestId('cost-approval-source')).toHaveText(`Connection · ${seeded.conn}`)
      await expect(card.getByTestId('cost-approval-task')).toHaveText(seeded.task)
      const pair = card.getByTestId('cost-approval-pair')
      await expect(pair).toHaveCount(1)
      await expect(pair).toHaveAttribute('data-role', 'start')
      await expect(pair).toContainText('Start')
      await expect(pair).toContainText(PAID_MODEL)                                               // 모델 이름 - 에이전트도 `a / b / c` 가 아니라 이름으로 보인다
      await expect(pair).not.toContainText(`${PAID} / ${PAID}`)
      // 승인이 묶인 정확한 짝(agent / harness / model / effort)은 지워지지 않고 접힌 Technical details 에 있다(D320)
      const technical = card.getByTestId('cost-approval-technical')
      await expect(technical.getByTestId('cost-approval-pair-raw')).toBeHidden()
      await technical.locator('summary').click()
      await expect(technical.getByTestId('cost-approval-pair-raw')).toHaveText(`${PAID} / ${PAID} / ${PAID_MODEL}`)
      await expect(technical).toContainText(seeded.approvalId)
      await expect(card.getByTestId('cost-approval-estimate')).toHaveText('About $0.26 (an estimate from assumed tokens, not a cap)')
      await expect(card.getByTestId('cost-approval-max')).toHaveValue('0.312')                 // 견적에 다시 승인 문턱(20%)을 얹은 서버의 제안
      await expect(card.getByTestId('cost-daily')).toContainText('Daily cap for this data folder')
      await expect(card.getByTestId('cost-daily')).toContainText(/Today: \$\d+\.\d+ of \$5\.00 used, \$\d+\.\d+ reserved, \$\d+\.\d+ left/)
      await expect(card.getByTestId('cost-approval-expiry')).toHaveText(/^Expires in 23 h \d+ min$/)
      await expect(card.getByTestId('cost-approval-approve')).toBeEnabled()
      await expect(card.getByTestId('cost-approval-reject')).toBeEnabled()
      await expect(card.getByTestId('cost-approval-share')).toHaveCount(0)                      // 결과 공유는 팀 실행 요청에만 있다
      // 사람이 누르기 전에는 run 이 없다
      const task = await (await admin.get(`/api/tasks/${seeded.taskId}`)).json()
      expect(task).toMatchObject({ status: 'requested', runs: [], cost: { state: 'needs_cost_approval' } })
    } finally { await retire() }
  })

  test('Approve with a smaller maximum starts the Task, reserves that amount and clears the card', async ({ page }) => {
    const seeded = await delegate('approve')
    try {
      await openInbox(page, 1)
      const card = costCard(page, seeded.approvalId)
      await expect(card).toBeVisible()
      await card.getByTestId('cost-approval-max').fill('0.3')
      const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith(`/api/spend/approvals/${seeded.approvalId}/approve`))
      await card.getByTestId('cost-approval-approve').click()
      expect((await sent).postDataJSON()).toEqual({ approved_usd: 0.3 })                      // 사람이 정한 최대 지출 - 견적이 아니다
      await expect(card).toHaveCount(0)
      const task = await (await admin.get(`/api/tasks/${seeded.taskId}`)).json()
      expect(task.runs).toHaveLength(1)
      expect(task.approval).toMatchObject({ state: 'approved', by: 'human', proof: 'session' })
      expect(task.cost).toMatchObject({ state: 'approved', approved_usd: 0.3 })
      const today = await (await admin.get('/api/spend/today')).json()
      expect(today.reserved_usd_milli).toBeGreaterThanOrEqual(300)                              // 승인한 최대 지출 전부가 예약으로 걸렸다
      // 시작한 Task 는 승인 구역(카드 · 철회 · 대화 예산)이 아니라 Task 목록의 일이다 - 그 승인은 구역 어디에도 없다
      await expect(page.locator(`[data-approval-id="${seeded.approvalId}"]`)).toHaveCount(0)
    } finally { await retire() }
  })

  test('Reject closes the Task as rejected, starts nothing and holds no money', async ({ page }) => {
    const seeded = await delegate('reject')
    try {
      await openInbox(page, 1)
      const card = costCard(page, seeded.approvalId)
      await expect(card).toBeVisible()
      await card.getByTestId('cost-approval-reject').click()
      await expect(card).toHaveCount(0)
      const task = await (await admin.get(`/api/tasks/${seeded.taskId}`)).json()
      expect(task).toMatchObject({ status: 'rejected', runs: [] })
      expect(task.cost.state).toBe('denied')
      const all = (await (await admin.get('/api/spend/approvals?state=all')).json()).approvals
      expect(all.find((a) => a.approval_id === seeded.approvalId).state).toBe('denied')
      expect((await (await admin.get('/api/spend/today')).json()).reserved_usd_milli).toBe(0)
    } finally { await retire() }
  })

  test('the maximum is checked against today\'s cap: zero and too much are explained and cannot be approved', async ({ page }) => {
    const seeded = await delegate('check')
    try {
      await openInbox(page, 1)
      const card = costCard(page, seeded.approvalId)
      const max = card.getByTestId('cost-approval-max')
      const approve = card.getByTestId('cost-approval-approve')
      await expect(max).toHaveValue('0.312')
      await max.fill('99')
      await expect(card.getByTestId('cost-approval-problem')).toContainText("That is more than what is left of today's cap")
      await expect(approve).toBeDisabled()
      await max.fill('0')
      await expect(card.getByTestId('cost-approval-problem')).toHaveText('Enter an amount above zero.')
      await expect(approve).toBeDisabled()
      await max.fill('')
      await expect(approve).toBeDisabled()
      await max.fill('0.05')
      await expect(card.getByTestId('cost-approval-problem')).toHaveCount(0)
      await expect(approve).toBeEnabled()
      await expect(card.getByTestId('cost-approval-reject')).toBeEnabled()                      // 거절은 늘 열려 있다
      expect((await (await admin.get(`/api/tasks/${seeded.taskId}`)).json()).runs).toEqual([])
    } finally { await retire() }
  })

  test('a stale card whose maximum no longer fits shows the server\'s readable refusal, keeps the card and refreshes it', async ({ page }) => {
    const seeded = await delegate('stale')
    try {
      // 화면이 낡은 채로 누르게 한다 - 상한을 $0.20 으로 낮춰도 화면은 아직 남은 몫이 $5.00 이고 0.312 가 맞다고 믿는다. 시계를 멈춰 폴링을 세우고, 그 전에 나가 늦게
      // 돌아오는 읽기도 누를 때까지는 낮추기 전의 목록을 받게 한다
      let before = null
      await page.route('**/api/spend/approvals?*', async (route) => {
        const now = await route.fetch().catch(() => null)
        if (now) await route.fulfill(before ? { json: before } : { response: now })
      })
      await page.route('**/api/spend/approvals/*/approve', (route) => { before = null; return route.fallback() })
      await page.clock.install()
      await openInbox(page, 1)
      const card = costCard(page, seeded.approvalId)
      await expect(card.getByTestId('cost-approval-max')).toHaveValue('0.312')
      await page.clock.pauseAt(new Date(Date.now() + 5000))
      before = await (await admin.get('/api/spend/approvals?state=open&limit=100')).json()
      await setCap(0.2)
      await card.getByTestId('cost-approval-approve').click()
      const error = card.getByTestId('cost-approval-error')
      await expect(error).toContainText("Today's spend cap does not have room for this approval")
      await expect(error).toContainText('($0.20 left today)')                                   // 응답의 `daily` 로 남은 몫을 덧붙인다
      await expect(card).toBeVisible()                                                          // 카드는 남는다
      await expect(card.getByTestId('cost-approval-approve')).toBeEnabled()                    // 다시 누를 수 있다
      // 실패 뒤의 명시 재읽기 - 카드가 새 오늘 몫으로 고쳐 그려졌다(폴링은 멈춰 있다)
      await expect(card.getByTestId('cost-daily')).toContainText('of $0.20 used')
      await expect(card.getByTestId('cost-approval-max')).toHaveValue('0.2')
      const task = await (await admin.get(`/api/tasks/${seeded.taskId}`)).json()
      expect(task).toMatchObject({ status: 'requested', runs: [] })
    } finally { await setCap(5); await retire() }
  })

  test('Withdraw releases an approved Task that has not started', async ({ page }) => {
    // 승인은 `approved` 인데 Task 에 run 이 없는 상태는 커밋 뒤 · 시작 전이다 - 서버 응답을 그 모양으로 바꿔 화면의 한 줄을 본다(실제 서버는 이 틈이 매우 짧다)
    const seeded = await delegate('withdraw')
    try {
      await page.route('**/api/spend/approvals?*', async (route) => {
        const doc = await (await admin.get('/api/spend/approvals?state=open&limit=100')).json()
        doc.approvals = doc.approvals.map((a) => (a.approval_id === seeded.approvalId
          ? { ...a, state: 'approved', approved_usd_milli: 400, not_started: true, ledger: { state: 'live', remaining_usd_milli: 400 } } : a))
        return route.fulfill({ json: doc })
      })
      await openInbox(page, 1)
      await quietRow(page, 'budgets').click()                                                   // 답할 것이 아니라 거둘 수 있는 것이다
      const card = costCard(page, seeded.approvalId)
      await expect(card).toBeVisible()
      await expect(card).toHaveAttribute('data-state', 'approved')
      await expect(card).toContainText('Up to $0.40 is reserved until the task starts')
      await expect(card.getByTestId('cost-approval-approve')).toHaveCount(0)
      await expect(card.getByTestId('cost-approval-withdraw')).toBeEnabled()
      const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().endsWith(`/api/spend/approvals/${seeded.approvalId}/reject`))
      await card.getByTestId('cost-approval-withdraw').click()
      await sent
      // 서버는 이 승인이 아직 대기라 반려로 닫는다 - 같은 길이다
      await expect.poll(async () => (await (await admin.get(`/api/tasks/${seeded.taskId}`)).json()).status).toMatch(/rejected|withdrawn/)
    } finally { await retire() }
  })

  test('a Task from a team run request shows the share box, and Approve sends the choice with the maximum', async ({ page }) => {
    const approvalId = 'spa_' + 'a'.repeat(24)
    const taskId = 'task_' + 'b'.repeat(32)
    const card = {
      approval_id: approvalId, scope: 'task', state: 'pending', task_id: taskId, seq: 0, pair: {}, expired: false, ledger: { state: 'never_reserved', remaining_usd_milli: 0 },
      pairs: [{ agent_id: 'codex', harness: 'codex', model: 'm-1', effort: 'high', role: 'start', billing_basis: 'api_row', estimate_usd_milli: 1200 },
        { agent_id: 'codex', harness: 'codex', model: 'm-2', effort: '', role: 'fallback', billing_basis: 'api_row', estimate_usd_milli: 900 }],
      estimate: { usd_milli: 1200, basis: 'observed_p90', peak_applied: true }, suggested_max_usd_milli: 1440,
      expires_at: new Date(Date.now() + 5 * 3600_000).toISOString(), created_at: new Date().toISOString(),
      task: { id: taskId, status: 'requested', connection: 'grok-bot-test', assignee: { team_id: 'leads' }, task: 'Check the leads', workspace: null, permission: 'plan', source: 'run_request', has_run: false },
      not_started: false,
    }
    const bodies = []
    await page.route('**/api/spend/approvals?*', (route) => route.fulfill({ json: { approvals: [card], daily: { day: '2026-10-20', cap_usd: 5, spent_usd: 0, reserved_usd: 0, remaining_usd: 5 }, policy: {} } }))
    await page.route(`**/api/spend/approvals/${approvalId}/approve`, (route) => { bodies.push(route.request().postDataJSON()); return route.fulfill({ status: 409, json: { detail: 'This approval expired. Ask for the task again', code: 'expired' } }) })
    await openInbox(page)
    const shown = costCard(page, approvalId)
    await expect(shown).toBeVisible()
    await expect(shown.getByTestId('cost-approval-source')).toHaveText('Team run request · grok-bot-test')
    await expect(shown.getByTestId('cost-approval-pair')).toHaveCount(2)
    await expect(shown.getByTestId('cost-approval-pair').nth(1)).toContainText('Fallback')
    await expect(shown.getByTestId('cost-approval-estimate')).toContainText("an estimate from this model's recent runs")
    await expect(shown.getByTestId('cost-approval-peak')).toHaveText('Peak pricing applies')
    await expect(shown.getByTestId('cost-approval-share')).toBeChecked()                       // 기본 켬
    await shown.getByTestId('cost-approval-share').uncheck()
    await shown.getByTestId('cost-approval-approve').click()
    await expect(shown.getByTestId('cost-approval-error')).toHaveText('This approval expired. Ask for the task again')
    expect(bodies).toEqual([{ approved_usd: 1.44, share_result: false }])
  })

  test('with no room today the card says so and cannot be approved; an expired card shows Expired', async ({ page }) => {
    const base = {
      scope: 'chat_session', state: 'pending', seq: 0, pair: {}, ledger: { state: 'never_reserved', remaining_usd_milli: 0 }, chat_id: 'chat-e2e-1', not_started: false,
      pairs: [{ agent_id: 'codex', harness: 'codex', model: 'm-1', effort: '', role: 'start', billing_basis: 'api_row', estimate_usd_milli: 100 }],
      estimate: { usd_milli: 100, basis: 'assumed_tokens', peak_applied: false }, created_at: new Date().toISOString(),
    }
    const rows = [
      { ...base, approval_id: 'spa_' + '1'.repeat(24), expired: false, suggested_max_usd_milli: 0, expires_at: new Date(Date.now() + 3600_000).toISOString() },
      { ...base, approval_id: 'spa_' + '2'.repeat(24), expired: true, suggested_max_usd_milli: 500, expires_at: new Date(Date.now() - 3600_000).toISOString() },
    ]
    await page.route('**/api/spend/approvals?*', (route) => route.fulfill({ json: { approvals: rows, daily: { day: '2026-10-20', cap_usd: 5, spent_usd: 5, reserved_usd: 0, remaining_usd: 0 }, policy: {} } }))
    await openInbox(page)
    await openNeed(page, `cost:${rows[0].approval_id}`)
    const none = costCard(page, rows[0].approval_id)
    await expect(none.getByRole('heading', { level: 3 })).toHaveText('Paid API cost for this chat')
    await expect(none.getByTestId('cost-approval-no-room')).toContainText("Today's cap has no room for this")
    await expect(none.getByTestId('cost-approval-approve')).toBeDisabled()
    await expect(none.getByTestId('cost-approval-reject')).toBeEnabled()
    await expect(none.getByTestId('cost-approval-budget-note')).toHaveText('This budget covers the whole conversation until it runs out, expires or you revoke it.')
    await expect(none.getByTestId('cost-approval-budget-note')).toBeVisible()                   // 문장은 100자 안의 한 줄 - 숨기지 않는다
    await openNeed(page, `cost:${rows[1].approval_id}`)
    const old = costCard(page, rows[1].approval_id)
    await expect(old).toContainText('Expired')
    await expect(old.getByTestId('cost-approval-approve')).toBeDisabled()
    await expect(old.getByTestId('cost-approval-reject')).toBeEnabled()
  })

  test('approved conversation budgets are listed under Active budgets and can be revoked', async ({ page }) => {
    const approvalId = 'spa_' + 'c'.repeat(24)
    const row = {
      approval_id: approvalId, scope: 'chat_session', state: 'approved', seq: 0, pair: {}, pairs: [], chat_id: 'chat-e2e-2', expired: false, not_started: false,
      estimate: { usd_milli: 100, basis: 'assumed_tokens', peak_applied: false }, approved_usd_milli: 500, suggested_max_usd_milli: 500,
      ledger: { state: 'live', remaining_usd_milli: 350 }, created_at: new Date().toISOString(), expires_at: new Date(Date.now() + 5 * 3600_000).toISOString(),
    }
    const diagnostic = { ...row, approval_id: 'spa_' + 'd'.repeat(24), scope: 'diagnostic' }       // 연결 시험의 일회용 승인은 목록에 오르지 않는다
    // 한 번 쓰인 run 승인은 도는 중이라 회수 단추가 없다
    const inUse = { ...row, approval_id: 'spa_' + '8'.repeat(24), scope: 'run', run_id: 'abc123def456', plan_id: 'leads', approved_usd_milli: 300, ledger: { state: 'live', remaining_usd_milli: 120 } }
    let revoked = 0
    await page.route('**/api/spend/approvals?*', (route) => route.fulfill({ json: { approvals: revoked ? [inUse] : [row, inUse, diagnostic], daily: { day: '2026-10-20', cap_usd: 5, spent_usd: 0.15, reserved_usd: 0.35, remaining_usd: 4.5 }, policy: {} } }))
    await page.route(`**/api/spend/approvals/${approvalId}/reject`, (route) => { revoked += 1; return route.fulfill({ json: { ...row, state: 'withdrawn' } }) })
    await openInbox(page)
    const budgets = quietRow(page, 'budgets')
    await expect(budgets).toHaveText('Active budgets2')
    const list = page.getByTestId('cost-active-budgets')
    await expect(list).toHaveCount(0)                                                           // 답할 것이 아니라서 고르기 전에는 서지 않는다
    await expect(needRows(page)).toHaveCount(0)
    await budgets.click()
    const item = list.locator(`[data-testid="cost-active-budget"][data-approval-id="${approvalId}"]`)
    await expect(item).toContainText('Chat')
    await expect(item).toContainText('Approved $0.50')
    await expect(item).toContainText('$0.35 left')
    await expect(item).toContainText(/Expires in 4 h \d+ min/)
    const running = list.locator(`[data-testid="cost-active-budget"][data-approval-id="${inUse.approval_id}"]`)
    await expect(running).toContainText('Team run')
    await expect(running).toContainText('In use')
    await expect(running).toContainText('$0.12 left')
    await expect(running.getByTestId('cost-approval-revoke')).toHaveCount(0)
    await item.getByTestId('cost-approval-revoke').click()
    await expect(item).toHaveCount(0)
    await expect(budgets).toHaveText('Active budgets1')
    expect(revoked).toBe(1)
  })

  test('a team run request whose cost is not approved yet cannot be approved as a run, but can still be rejected', async ({ page }) => {
    const id = 'task_' + 'e'.repeat(32)
    const task = {
      id, connection: 'grok-bot-test', service: 'grok-bot', status: 'requested', source: { kind: 'run_request' }, assignee: { team_id: 'leads' }, permission: 'plan',
      workspace_ref: null, workspace: null, brief: { task: 'Check the leads', context: '', completion_criteria: [] }, approval: { state: 'pending' }, runs: [],
      fingerprint: 'abcdef012345' + '7'.repeat(52), team_version: '0123456789ab' + '8'.repeat(52), share_result: true,
      expires_at: new Date(Date.now() + 5 * 3600_000).toISOString(), created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
      cost: { billing: 'metered', state: 'needs_cost_approval', approval_id: 'spa_' + 'f'.repeat(24), approved_usd: 0, measured_usd: null },
    }
    const detail = { ...task, unenforced_nodes: [], run_request_view: { team_id: 'leads', team_version: task.team_version, team_version_now: task.team_version, team_changed: false,
      expires_at: task.expires_at, share_result: true, team_name: 'Leads reviewer',
      nodes: [{ id: 'reviewer', kind: 'agent', agent: 'codex', pool: [], permission: 'plan', declared: 'plan', role: 'Reviewer', role_prompt: 'Review.', role_prompt_truncated: false }] } }
    await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
    await page.route('**/api/personal-agents', (route) => route.fulfill({ json: { personal_agents: [] } }))
    await page.route('**/api/tasks?*', (route) => {
      const params = new URL(route.request().url()).searchParams
      const mine = !params.get('source') || params.get('source') === 'run_request'
      return route.fulfill({ json: { tasks: mine ? [task] : [], total: mine ? 1 : 0, run_requests: mine ? 1 : 0 } })
    })
    await page.route(/\/api\/tasks\/task_e+$/, (route) => route.fulfill({ json: detail }))
    await page.route('**/api/spend/approvals?*', (route) => route.fulfill({ json: { approvals: [], daily: null, policy: {} } }))
    await openInbox(page, 1)
    const run = page.getByTestId('run-request-card')
    await expect(run).toBeVisible()
    await expect(run.getByTestId('run-request-node')).toHaveCount(1)                            // 상세가 읽혔는데도
    await expect(run.getByTestId('run-request-cost-wait')).toHaveText('Approve its API cost first.')
    await expect(run.getByRole('button', { name: 'Approve', exact: true })).toBeDisabled()
    await expect(run.getByRole('button', { name: 'Reject', exact: true })).toBeEnabled()
    await expect(run.getByRole('button', { name: 'Withdraw', exact: true })).toBeEnabled()
  })

  // ── Settings › Spend ──────────────────────────────────────────────────────────────────────────────────
  test('lowering the cap reads a preview first, asks before it shrinks a live approval, and Cancel changes nothing', async ({ page }) => {
    const seeded = await delegate('shrink')
    try {
      const approved = await admin.post(`/api/spend/approvals/${seeded.approvalId}/approve`, { data: { approved_usd: 0.4 } })
      expect(approved.ok(), await approved.text()).toBeTruthy()
      const live = (await (await admin.get('/api/spend/approvals')).json()).approvals.find((a) => a.approval_id === seeded.approvalId)
      expect(live.ledger).toMatchObject({ state: 'live', remaining_usd_milli: 400 })          // 아직 도는 run 이 쥔 살아 있는 승인
      const writes = []
      page.on('request', (r) => { if (r.url().includes('/api/spend/policy') && r.method() !== 'GET') writes.push(`${r.method()} ${new URL(r.url()).pathname.replace('/api/spend/', '')}`) })
      await openSettings(page)
      const section = page.getByTestId('spend-settings')
      await expect(section.getByTestId('spend-cap')).toHaveValue('5')
      await expect(section.getByTestId('spend-today')).toContainText('$0.40 reserved')
      await expect(section.getByTestId('spend-save')).toBeDisabled()                            // 바뀐 것이 없으면 저장은 닫혀 있다
      await section.getByTestId('spend-cap').fill('0.2')
      await section.getByTestId('spend-save').click()
      const confirm = page.getByTestId('spend-shrink-confirm')
      await expect(confirm).toBeVisible()
      await expect(confirm.getByTestId('spend-shrink-summary')).toHaveText('Lowering the cap removes $0.20 from 1 approval that is waiting to be used.')
      await expect(confirm).not.toContainText(seeded.approvalId.slice(0, 12))                    // 내부 id 는 화면에 적지 않는다(D736)
      expect(writes).toEqual(['POST policy/preview'])                                           // 미리보기뿐 - 아직 쓰지 않았다
      await confirm.getByRole('button', { name: 'Cancel', exact: true }).click()
      await expect(confirm).toHaveCount(0)
      expect((await (await admin.get('/api/spend/policy')).json()).daily_cap_usd).toBe(5)
      await section.getByTestId('spend-save').click()
      await page.getByTestId('spend-shrink-confirm-lower').click()
      await expect(page.getByTestId('spend-shrink-confirm')).toHaveCount(0)
      await expect(section.getByTestId('spend-saved')).toHaveText('Saved. Removed $0.20 from 1 approval that was waiting to be used.')
      expect(writes).toEqual(['POST policy/preview', 'POST policy/preview', 'PUT policy'])
      expect((await (await admin.get('/api/spend/policy')).json()).daily_cap_usd).toBe(0.2)
      const after = (await (await admin.get('/api/spend/approvals')).json()).approvals.find((a) => a.approval_id === seeded.approvalId)
      expect(after.ledger.remaining_usd_milli).toBe(200)                                        // 남은 몫이 줄었다
    } finally { await setCap(5); await retire() }
  })

  test('raising the cap saves straight after the preview, a bad value is refused, and billing declarations show what the server keeps', async ({ page }) => {
    try {
      const writes = []
      page.on('request', (r) => { if (r.url().includes('/api/spend/') && r.method() !== 'GET') writes.push(`${r.method()} ${new URL(r.url()).pathname.replace('/api/spend/', '')}`) })
      await openSettings(page)
      const section = page.getByTestId('spend-settings')
      await expect(section).toContainText('This data folder only')                               // 서버가 말하는 범위 한 줄
      // 저장 하나를 나누는 칸 다섯(상한 · 다시 묻는 비율 · 만료 · 세션 예산 · 날의 경계)을 다 덮는 머리다 - 칸 하나의 이름(Daily cap)이 아니다(플랫폼 N7 수정 3)
      await expect(section.getByRole('heading', { level: 3, name: 'Limits and approvals', exact: true })).toBeVisible()
      await expect(section.getByTestId('spend-today')).toContainText(/Today \(\d{4}-\d{2}-\d{2}\): \$[\d.]+ spent, \$[\d.]+ reserved, \$[\d.]+ left of \$5\.00/)
      // 범위 밖의 값은 보내기 전에 막힌다
      await section.getByTestId('spend-cap').fill('5000')
      await expect(section.getByTestId('spend-cap-problem')).toHaveText('Use a value from 0 to 1000.')
      await expect(section.getByTestId('spend-save')).toBeDisabled()
      await section.getByTestId('spend-growth').fill('1.5')
      await expect(section.getByTestId('spend-growth-problem')).toHaveText('Use a whole number.')
      await section.getByTestId('spend-growth').fill('20')
      // 올리기는 미리보기 뒤 바로 저장한다
      await section.getByTestId('spend-cap').fill('6')
      await section.getByTestId('spend-ttl').fill('12')
      await section.getByTestId('spend-session-budget').fill('0.75')
      await section.getByTestId('spend-boundary').selectOption('utc')
      await section.getByTestId('spend-save').click()
      await expect(section.getByTestId('spend-saved')).toHaveText('Saved.')
      expect(writes).toEqual(['POST policy/preview', 'PUT policy'])
      expect(await (await admin.get('/api/spend/policy')).json()).toMatchObject({ daily_cap_usd: 6, approval_ttl_hours: 12, nebula_session_budget_usd: 0.75, day_boundary: 'utc' })
      await expect(page.getByTestId('spend-shrink-confirm')).toHaveCount(0)
      // 과금 선언 - 증거 없는 하네스는 선언이 먹고, 종량이 증명된 에이전트(API 모델)는 선언해도 종량이다
      const codex = section.locator('[data-testid="spend-billing-row"][data-agent="codex"]')
      await expect(codex.getByTestId('spend-billing-now')).toContainText('Pay per use')
      await codex.getByTestId('spend-billing-select').selectOption('subscription')
      await expect(codex.getByTestId('spend-billing-now')).toContainText('Subscription - your declaration')
      const paid = section.locator(`[data-testid="spend-billing-row"][data-agent="${PAID}"]`)
      await expect(paid.getByTestId('spend-billing-now')).toContainText('Pay per use - an API model')
      await paid.getByTestId('spend-billing-select').selectOption('subscription')
      await expect(paid.getByTestId('spend-billing-override')).toHaveText('Nabla knows this agent is pay per use, so your choice does not apply.')
      await expect(paid.getByTestId('spend-billing-now')).toContainText('Pay per use - an API model')
      await expect(paid.getByTestId('spend-billing-select')).toHaveValue('subscription')        // 선언은 적혀 있고, 서버가 말하는 분류는 종량이다
      await expect(section.getByTestId('spend-billing-note')).toContainText('counts as pay per use')
      for (const row of [codex, paid]) await row.getByTestId('spend-billing-select').selectOption('')
      await expect(codex.getByTestId('spend-billing-now')).toContainText('Pay per use')
      await expect(paid.getByTestId('spend-billing-override')).toHaveCount(0)
      expect(writes.filter((w) => w.startsWith('PUT billing/')).length).toBe(4)
    } finally { await setCap(5); await admin.put('/api/spend/policy', { data: { approval_ttl_hours: 24, nebula_session_budget_usd: 0.5, day_boundary: 'local' } }) }
  })

  test('a paid embedding provider reads as paused with the reason and keyword search, and keeps the chosen provider', async ({ page }) => {
    const saved = await admin.put('/api/settings/memory-embeddings', { data: { provider: 'openai', base_url: 'https://api.openai.com/v1', model: 'text-embedding-3-small' } })
    expect(saved.ok(), await saved.text()).toBeTruthy()
    try {
      const status = (await (await admin.get('/api/settings/memory-embeddings')).json()).status
      expect(status).toMatchObject({ enabled: false, paused: true })
      await page.goto('/')
      await openSettingsSection(page, 'memory')                                                // 임베딩 제공자는 Settings › Memory 에 있다(D670)
      const memory = page.getByTestId('memory-embeddings-settings')
      await memory.scrollIntoViewIfNeeded()
      await expect(memory.getByTestId('memory-embeddings-paused-chip')).toHaveText('Paused')
      await expect(memory.getByTestId('memory-embeddings-paused')).toHaveText(status.reason)
      await expect(memory.getByRole('radio', { name: 'OpenAI-compatible' })).toHaveAttribute('aria-checked', 'true')
      await expect(memory.getByTestId('memory-embeddings-base-url')).toHaveValue('https://api.openai.com/v1')       // 고른 제공자는 그대로 보인다
    } finally {
      await admin.put('/api/settings/memory-embeddings', { data: { provider: 'none' } })
    }
  })

  // ── 위임이 막힌 경우 · 연결 시험 ─────────────────────────────────────────────────────────────────────
  test('a delegation the gate refuses (nabla cannot cap the model) shows the server\'s readable reason and creates nothing', async ({ page }) => {
    const id = `sa-del-${stamp()}`
    const conn = `${id}-personal`
    connections.push(conn)
    const put = await admin.put(`/api/connections/${conn}`, { data: { kind: 'personal', service: 'hermes', allow: { agents: [UNBOUNDED], max_permission: 'plan' } } })
    expect(put.ok(), await put.text()).toBeTruthy()
    const duty = { id: 'coding', title: 'Coding requests', instructions: 'Report requests', follow_up: { agent_id: UNBOUNDED, permission: 'plan' } }
    expect((await admin.put(`/api/personal-agents/${id}`, { data: { name: 'Spend test', service: 'hermes', runtime_agent: 'hermes', connection: conn, duties: [duty] } })).ok()).toBeTruthy()
    const made = await admin.post('/api/inbox/reports', { data: { connection: conn, report_key: '2026-10-20:coding', duty: 'coding', title: `Report ${id}`,
      body: 'Please review the request.', links: [], suggested_tasks: [{ task: 'Review the complete request.', agent_hint: 'hermes' }] } })
    expect(made.ok(), await made.text()).toBeTruthy()
    const report = (await made.json()).report
    try {
      await openInbox(page)
      await page.getByTestId('news-row').filter({ hasText: report.title }).click()
      await page.getByTestId('report-detail').getByRole('button', { name: 'Delegate…' }).click()
      const preview = page.getByTestId('delegation-preview')
      await expect(preview).toContainText('Review the complete request.')
      const refused = page.waitForResponse((r) => r.url().endsWith(`/inbox/reports/${report.id}/delegate`))
      await preview.getByRole('button', { name: 'Delegate', exact: true }).click()
      const res = await refused
      expect(res.status()).toBe(422)
      expect(await res.json()).toMatchObject({ code: 'cost_bound_unavailable', reason: 'output_cap' })
      const alert = preview.getByRole('alert')
      await expect(preview.getByTestId('delegation-error')).toContainText("Couldn't delegate this — Nabla cannot cap what e2e-unbounded would spend")      // 한 줄은 사람 말이고
      await expect(alert).toContainText('Nabla cannot cap what e2e-unbounded would spend. ')                                                           // 서버 원문은 접힌 Details 안에 그대로 있다
      await expect(alert).toContainText('Run the measurement for this model in Settings')
      await expect(alert).not.toContainText('[object Object]')
      await expect(preview.getByRole('button', { name: 'Delegate', exact: true })).toBeEnabled()    // 끝없는 대기 없이 다시 누를 수 있다
      // 아무것도 만들어지지 않았다 - Task 도 승인도
      expect((await (await admin.get(`/api/tasks?connection=${conn}`)).json()).tasks).toEqual([])
      const open = (await (await admin.get('/api/spend/approvals')).json()).approvals
      expect(open.filter((a) => a.task?.connection === conn)).toEqual([])
    } finally { await admin.post(`/api/inbox/reports/${report.id}/state`, { data: { state: 'archived' } }) }
  })

  test('Test on a metered endpoint with no evidence opens the measurement window and sends nothing until Run test', async ({ page }) => {
    const sent = []
    await page.route('**/api/registry/models/probe', (route) => { sent.push(route.request().postDataJSON()); return route.continue() })
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCustomApi(page)
    await panel.getByTestId('agent-id').fill(`e2e-measure-${stamp()}`)
    await panel.getByTestId('api-base-url').fill('https://measure.e2e.invalid/v1')
    await panel.getByTestId('api-model-select').fill('measure-e2e-1')
    await panel.getByTestId('price-in').fill('1')
    await panel.getByTestId('price-out').fill('2')
    await panel.getByTestId('agent-test').click()
    const win = page.getByTestId('probe-cost-window')
    await expect(win).toBeVisible()
    await expect(win.getByRole('heading')).toHaveText("Measure this model's output cap")
    await expect(win.getByTestId('probe-cost-request')).toContainText('Write an extremely long, detailed essay')
    await expect(win).toContainText('16 tokens')                                                // 고정 요청의 출력 상한
    await expect(win.getByTestId('probe-cost-pair')).not.toContainText(' / ')                    // 모델 이름만 보인다 - 짝(`a / b / c`)과 상한 칸 이름은 접힌 Technical details 안이다
    const technical = win.getByTestId('probe-technical-details')
    await expect(technical.getByText('Cap field')).toBeHidden()
    await technical.locator('summary').click()
    await expect(technical.getByText('Cap field')).toBeVisible()
    await expect(technical.getByText('Cost pair')).toBeVisible()
    await technical.locator('summary').click()
    await expect(win.getByTestId('probe-cost-reservation')).toContainText('Not known yet')       // 문맥 창이 없으면 최악 비용도 없다
    await expect(win.getByTestId('probe-cost-remaining')).toContainText('of the $5.00 daily cap')
    await expect(win.getByTestId('probe-cost-run')).toBeDisabled()
    await expect(win.getByTestId('probe-window-calc')).toBeDisabled()                           // 문맥 창 세 칸이 있어야 계산한다
    expect(sent).toHaveLength(1)
    expect(sent[0]._spend).toBeUndefined()
    // 문맥 창 - 값 · https 출처 · 읽은 날
    await win.getByTestId('probe-window-tokens').fill('128000')
    await win.getByTestId('probe-window-url').fill('http://example.org/not-https')
    await win.getByTestId('probe-window-date').fill('2026-13-40')
    await expect(win.getByTestId('probe-window-problems')).toContainText('The source must be an https:// address.')
    await expect(win.getByTestId('probe-window-problems')).toContainText('Enter the day you read it as YYYY-MM-DD.')
    await expect(win.getByTestId('probe-window-calc')).toBeDisabled()
    await win.getByTestId('probe-window-url').fill('https://example.org/e2e-context-window')
    await win.getByTestId('probe-window-date').fill('2026-10-20')
    await expect(win.getByTestId('probe-window-problems')).toHaveCount(0)
    const calc = page.waitForResponse((r) => r.url().endsWith('/api/registry/models/probe'))
    await win.getByTestId('probe-window-calc').click()
    const described = await (await calc).json()
    expect(described.cost).toMatchObject({ mode: 'measure', needs_context_window: false, can_press: true, context_window: { tokens: 128000 } })
    await expect(win.getByTestId('probe-cost-reservation')).toContainText('for this one request')
    await expect(win.getByTestId('probe-cost-run')).toBeEnabled()
    // 계산은 누름이 아니다 - `confirm` 이 없다(서버는 창의 자료만 돌려준다)
    expect(sent).toHaveLength(2)
    expect(sent[1]._spend).toEqual({ context_window: { tokens: 128000, source_url: 'https://example.org/e2e-context-window', read_on: '2026-10-20' } })
    expect(sent.filter((body) => body._spend?.confirm)).toEqual([])
    // 창의 값을 고치면 보인 예약액은 낡은 것이다 - 다시 계산하기 전에는 누를 수 없다
    await win.getByTestId('probe-window-tokens').fill('256000')
    await expect(win.getByTestId('probe-window-stale')).toBeVisible()
    await expect(win.getByTestId('probe-cost-run')).toBeDisabled()
    await win.getByTestId('probe-cost-cancel').click()
    await expect(win).toHaveCount(0)
    expect(sent.filter((body) => body._spend?.confirm)).toEqual([])                              // 끝까지 누름은 없었다
    await expect(panel.getByTestId('probe-result')).toHaveCount(0)
  })

  // 측정 창에서 `Run test` 를 눌러 결과를 받은 자리 - 돈이 나가는 누름은 서버까지 가지 않고 `measurement` 를 답한다
  async function measured(page, measurement) {
    await page.route('**/api/registry/models/probe', async (route) => {
      if (!route.request().postDataJSON()._spend?.confirm) return route.continue()
      return route.fulfill({ json: { ok: false, stage: 'measure', error: 'finish_reason: length', text: '', seconds: 0.9, cost: { spent_usd_milli: 1 }, measurement } })
    })
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCustomApi(page)
    await panel.getByTestId('agent-id').fill('e2e-measure')
    await panel.getByTestId('api-base-url').fill('https://measure.e2e.invalid/v1')
    await panel.getByTestId('api-model-select').fill('measure-e2e-1')
    await panel.getByTestId('price-in').fill('1')
    await panel.getByTestId('price-out').fill('2')
    await panel.getByTestId('agent-test').click()
    const win = page.getByTestId('probe-cost-window')
    await win.getByTestId('probe-window-tokens').fill('128000')
    await win.getByTestId('probe-window-url').fill('https://example.org/e2e-context-window')
    await win.getByTestId('probe-window-date').fill('2026-10-20')
    await win.getByTestId('probe-window-calc').click()
    await win.getByTestId('probe-cost-run').click()
    await expect(win.getByTestId('probe-cost-result')).toBeVisible()
    return { panel, win }
  }
  const MEASURED = { candidate: { ...FIXTURE_ROW, pair: { harness: 'e2e-measure', model: 'measure-e2e-1', effort: '*' } }, id: 'e2emeasurement', inconclusive: '', finish_reason: 'length' }

  test('Save sends only the number of the measurement, says why it failed, and then says that the model can run', async ({ page }) => {
    const saves = []
    await page.route('**/api/spend/bounds', async (route) => {
      saves.push(route.request().postDataJSON())
      if (saves.length === 1) return route.fulfill({ status: 409, json: { detail: 'The measurement table is busy. Try again in a moment' } })
      return route.fulfill({ json: { harness: 'e2e-measure', model: 'measure-e2e-1', cap_field: 'max_tokens', output_cap: 16, replaced: false } })
    })
    const { panel, win } = await measured(page, MEASURED)
    await expect(win.getByTestId('probe-next-step')).toHaveText('Save this result so that Nabla can cap what this model spends.')
    await expect(win.getByTestId('probe-cost-done')).toHaveCount(0)
    expect(saves).toEqual([])                                                                     // 재기만 해서는 저장되지 않는다
    await win.getByTestId('probe-save').click()
    await expect(win.getByTestId('probe-save-problem')).toHaveText("Couldn't save the result — the measurement table is busy. Try again in a moment")
    await win.getByRole('button', { name: 'Save', exact: true }).click()                          // 실패한 뒤에도 같은 단추로 다시 누른다
    await expect(win.getByTestId('probe-saved')).toHaveText('Saved. This model can now run in teams and routines, and you approve each cost first.')
    expect(saves).toEqual([{ measurement: 'e2emeasurement' }, { measurement: 'e2emeasurement' }]) // 증거 행은 보내지 않는다 - 서버가 잰 것을 서버가 저장한다
    await expect(win.getByTestId('probe-save-problem')).toHaveCount(0)
    await expect(win.getByTestId('probe-save')).toHaveCount(0)
    await win.getByTestId('probe-cost-done').click()
    await expect(win).toHaveCount(0)
    await expect(panel.getByTestId('probe-saved')).toBeVisible()                                  // 폼의 결과 카드도 저장된 것으로 안다
    await expect(panel.getByTestId('probe-save')).toHaveCount(0)
  })

  test('a measurement that was not saved survives a click outside the window and can still be saved from the form', async ({ page }) => {
    const saves = []
    await page.route('**/api/spend/bounds', async (route) => {
      saves.push(route.request().postDataJSON())
      return route.fulfill({ json: { harness: 'e2e-measure', model: 'measure-e2e-1', cap_field: 'max_tokens', output_cap: 16, replaced: false } })
    })
    const { panel, win } = await measured(page, MEASURED)
    await page.getByTestId('probe-cost-backdrop').click({ position: { x: 5, y: 5 } })
    await expect(win.getByTestId('probe-save')).toBeVisible()
    await win.getByTestId('probe-cost-close').click()
    await expect(win).toHaveCount(0)
    expect(saves).toEqual([])
    await panel.getByRole('button', { name: 'Save result', exact: true }).click()
    await expect(panel.getByTestId('probe-saved')).toBeVisible()
    await expect(panel.getByTestId('probe-save')).toHaveCount(0)
    expect(saves).toEqual([{ measurement: 'e2emeasurement' }])
  })

  test('a server that cannot save the measurement offers no Save, and the window still closes', async ({ page }) => {
    const { panel, win } = await measured(page, { ...MEASURED, id: undefined })                   // 0.6.0 까지의 서버 - 번호가 없다
    await expect(win.getByTestId('probe-capped')).toBeVisible()
    await expect(win.getByTestId('probe-save')).toHaveCount(0)
    await expect(win.getByTestId('probe-next-step')).toHaveCount(0)                               // 할 수 없는 일을 시키지 않는다
    await win.getByTestId('probe-cost-done').click()
    await expect(win).toHaveCount(0)
    await expect(panel.getByTestId('probe-capped')).toBeVisible()
    await expect(panel.getByTestId('probe-save')).toHaveCount(0)
  })

  test('Run test sends one press with the shown worst case; the evidence row is read-only and folded', async ({ page }) => {
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
    const row = { ...FIXTURE_ROW, pair: { harness: 'e2e-measure', model: 'measure-e2e-1', effort: '*' } }
    const presses = []
    await page.route('**/api/registry/models/probe', async (route) => {
      const body = route.request().postDataJSON()
      if (!body._spend?.confirm) return route.continue()
      presses.push(body._spend)
      return route.fulfill({ json: { ok: false, stage: 'measure', error: 'finish_reason: length', text: '', seconds: 0.9, cost: { spent_usd_milli: 1 },
        measurement: { candidate: row, inconclusive: '', finish_reason: 'length', usage: { completion_tokens: 16 } } } })
    })
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCustomApi(page)
    await panel.getByTestId('agent-id').fill('e2e-measure')
    await panel.getByTestId('api-base-url').fill('https://measure.e2e.invalid/v1')
    await panel.getByTestId('api-model-select').fill('measure-e2e-1')
    await panel.getByTestId('price-in').fill('1')
    await panel.getByTestId('price-out').fill('2')
    await panel.getByTestId('agent-test').click()
    const win = page.getByTestId('probe-cost-window')
    await win.getByTestId('probe-window-tokens').fill('128000')
    await win.getByTestId('probe-window-url').fill('https://example.org/e2e-context-window')
    await win.getByTestId('probe-window-date').fill('2026-10-20')
    const calc = page.waitForResponse((r) => r.url().endsWith('/api/registry/models/probe') && !r.request().postDataJSON()?._spend?.confirm && !!r.request().postDataJSON()?._spend)
    await win.getByTestId('probe-window-calc').click()
    const shown = (await (await calc).json()).cost.reservation_usd_milli
    expect(presses).toEqual([])                                                                   // 눌러야 나간다
    await win.getByTestId('probe-cost-run').click()
    await expect(win.getByTestId('probe-cost-result')).toBeVisible()
    expect(presses).toEqual([{ confirm: true, reservation_usd_milli: shown, context_window: { tokens: 128000, source_url: 'https://example.org/e2e-context-window', read_on: '2026-10-20' } }])
    await expect(win.getByRole('status').filter({ hasText: 'Measurement finished' })).toBeVisible()
    await expect(win.getByTestId('probe-cost-answer')).toHaveText('The request stopped at the output cap.')
    await expect(win.getByTestId('probe-cost-spent')).toHaveText('Spent $0.001')
    await expect(win.getByTestId('probe-capped')).toHaveText('The vendor billed no more output than the cap that was sent.')
    // 증거 행 · 서버 원문 · 단계는 지워지지 않고 접힌 Technical details 안에 있다: 접힌 동안은 안 보이고 펴면 그대로 보인다
    const technical = win.getByTestId('probe-technical-details')
    const pre = win.getByTestId('probe-candidate')
    await expect(pre).toBeHidden()
    await technical.locator('summary').click()
    await expect(pre).toBeVisible()
    await expect(pre).toContainText('"result": "capped"')
    await expect(pre).toContainText('"harness": "e2e-measure"')
    expect(await pre.evaluate((el) => el.tagName)).toBe('PRE')                                    // 읽기 전용 - 입력칸이 아니다
    await expect(technical.getByText('finish_reason: length')).toBeVisible()                       // 서버 원문은 바깥 글에서 빠지고 여기에 그대로 있다
    await win.getByTestId('probe-candidate-copy').click()
    await expect(win.getByText('Copied', { exact: true })).toBeVisible()
    expect(JSON.parse(await page.evaluate(() => navigator.clipboard.readText()))).toEqual(row)
    await expect(win.getByTestId('probe-cost-run')).toHaveCount(0)                               // 한 번 눌렀으면 다시 누르지 않는다
    await win.getByTestId('probe-cost-done').click()
    await expect(win).toHaveCount(0)
    await expect(panel.getByTestId('probe-result')).toContainText('Measurement finished')       // 닫은 뒤에도 폼에 결과가 남는다
    await expect(panel.getByTestId('probe-capped')).toBeVisible()
    await expect(panel.getByTestId('probe-candidate')).toBeHidden()                              // 증거 행은 폼에서도 접힌 Technical details 안에 있다
    await panel.getByTestId('probe-technical-details').locator('summary').click()
    await expect(panel.getByTestId('probe-candidate')).toBeVisible()
  })

  test('a test that stops at the cost check says so once, with the server text in the details', async ({ page }) => {
    const refusal = 'Nabla cannot cap what this connection test would spend (price). Add a price row.'
    await page.route('**/api/registry/models/probe', async (route) => {
      if (!route.request().postDataJSON()._spend?.confirm) return route.continue()
      return route.fulfill({ json: { ok: false, stage: 'cost', code: 'cost_bound_unavailable', reason: 'price', fix: 'Add a price row.', error: refusal } })
    })
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCustomApi(page)
    await panel.getByTestId('agent-id').fill('e2e-measure')
    await panel.getByTestId('api-base-url').fill('https://measure.e2e.invalid/v1')
    await panel.getByTestId('api-model-select').fill('measure-e2e-1')
    await panel.getByTestId('price-in').fill('1')
    await panel.getByTestId('price-out').fill('2')
    await panel.getByTestId('agent-test').click()
    const win = page.getByTestId('probe-cost-window')
    await win.getByTestId('probe-window-tokens').fill('128000')
    await win.getByTestId('probe-window-url').fill('https://example.org/e2e-context-window')
    await win.getByTestId('probe-window-date').fill('2026-10-20')
    await win.getByTestId('probe-window-calc').click()
    await win.getByTestId('probe-cost-run').click()
    await expect(win.getByRole('alert')).toHaveText("Connection failed — nothing was sent, Nabla can't cap its cost")
    await expect(win.getByTestId('probe-cost-notice')).toHaveCount(0)
    await expect(win.getByText(refusal)).toBeHidden()
    await win.getByTestId('probe-technical-details').locator('summary').click()
    await expect(win.getByText(refusal)).toBeVisible()
  })

  test('an inconclusive measurement says why in plain words, and a refused press (stale) refreshes the window instead of sending', async ({ page }) => {
    let press = 0
    await page.route('**/api/registry/models/probe', async (route) => {
      const body = route.request().postDataJSON()
      if (!body._spend?.confirm) return route.continue()
      press += 1
      if (press === 1) {
        return route.fulfill({ json: { ok: false, stage: 'cost', code: 'stale', error: 'The cost changed since this window opened. Review it and press again',
          cost: { mode: 'measure', pair: { harness: 'e2e-measure', model: 'measure-e2e-1' }, request: { prompt: 'p', output_cap: 16, cap_field: 'max_tokens' }, estimate_usd_milli: 1,
            reservation_usd_milli: 300, remaining_usd_milli: 4000, daily: { cap_usd: 5 }, needs_context_window: false, can_press: true,
            context_window: { tokens: 128000, source_url: 'https://example.org/e2e-context-window', read_on: '2026-10-20' } } } })
      }
      return route.fulfill({ json: { ok: false, stage: 'measure', error: 'stopped', cost: { spent_usd_milli: 2 },
        measurement: { candidate: null, inconclusive: 'stopped_before_the_cap', finish_reason: 'stop' } } })
    })
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCustomApi(page)
    await panel.getByTestId('agent-id').fill('e2e-measure')
    await panel.getByTestId('api-base-url').fill('https://measure.e2e.invalid/v1')
    await panel.getByTestId('api-model-select').fill('measure-e2e-1')
    await panel.getByTestId('price-in').fill('1')
    await panel.getByTestId('price-out').fill('2')
    await panel.getByTestId('agent-test').click()
    const win = page.getByTestId('probe-cost-window')
    await win.getByTestId('probe-window-tokens').fill('128000')
    await win.getByTestId('probe-window-url').fill('https://example.org/e2e-context-window')
    await win.getByTestId('probe-window-date').fill('2026-10-20')
    await win.getByTestId('probe-window-calc').click()
    await expect(win.getByTestId('probe-cost-run')).toBeEnabled()
    await win.getByTestId('probe-cost-run').click()
    await expect(win.getByTestId('probe-cost-notice')).toHaveText('The cost changed — check it and run the test again')
    await expect(win.getByTestId('probe-cost-reservation')).toHaveText('$0.30 for this one request')    // 창이 새 값으로 고쳐졌다
    await expect(win.getByTestId('probe-cost-result')).toHaveCount(0)                            // 시험은 돌지 않았다
    await win.getByTestId('probe-cost-run').click()                                              // 사람이 다시 눌렀다
    await expect(win.getByTestId('probe-inconclusive')).toHaveText('The measurement was inconclusive. The model stopped before it reached the output cap, so the cap was not proven.')
    await expect(win.getByTestId('probe-candidate')).toHaveCount(0)
    await expect(win.getByTestId('probe-save')).toHaveCount(0)                                    // 증명하지 못한 것은 저장할 수 없다
    await expect(win.getByTestId('probe-cost-done')).toBeVisible()
    expect(press).toBe(2)
  })

  test('a metered endpoint nabla cannot price is refused with its reason and fix, and a free local endpoint tests as before', async ({ page }) => {
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const panel = await openCustomApi(page)
    await panel.getByTestId('agent-id').fill('e2e-no-price')
    await panel.getByTestId('api-base-url').fill('https://noprice.e2e.invalid/v1')
    await panel.getByTestId('api-model-select').fill('no-price-1')
    await panel.getByTestId('agent-test').click()
    const result = panel.getByTestId('probe-result')
    await expect(result).toHaveText("Didn't work — Nabla cannot cap what this connection test would spend (price)")      // 결과는 한 줄이다
    const details = panel.getByTestId('probe-details')                       // 옛 머리글 · 원문 · 고치는 길은 접힌 Details 안에 그대로 있다
    await expect(details).toContainText('Test not sent - Nabla cannot cap its cost')
    await expect(details).toContainText('Nabla cannot cap what this connection test would spend (price).')
    await expect(details).toContainText('This model has no price row for the chosen model name.')
    await expect(page.getByTestId('probe-cost-window')).toHaveCount(0)
    // 로컬 프리셋은 0 / 0 이 미리 채워진다 - 루프백 + 명시적 0 단가는 공짜라 비용 창 없이 지금처럼 시험한다(여기서는 아무것도 안 떠 있어 연결 실패가 정상이다)
    await panel.getByTestId('provider-local').click()
    await expect(panel.getByTestId('price-in')).toHaveValue('0')
    await expect(panel.getByTestId('price-out')).toHaveValue('0')
    await panel.getByTestId('agent-id').fill('e2e-local')
    await panel.getByTestId('api-model-select').fill('qwen3:14b')
    await panel.getByTestId('agent-test').click()
    await expect(panel.getByTestId('probe-result')).toContainText("Didn't work")
    await expect(panel.getByTestId('probe-details')).toContainText('Connection failed')
    await expect(page.getByTestId('probe-cost-window')).toHaveCount(0)
  })

  // ── 시작 호출자의 202 ────────────────────────────────────────────────────────────────────────────────
  // 서버가 비용 승인을 기다리는 시작에 주는 응답 - `RunRefused.body()`: HTTP 202, `detail` · `code` + 승인 카드의 칸 + `status`
  const WAIT = {
    detail: 'This run uses a paid API. Approve the cost in Inbox, then start it again', code: 'needs_cost_approval', status: 'needs_cost_approval',
    approval_id: 'spa_' + '9'.repeat(24), estimate: { usd_milli: 250, basis: 'assumed_tokens', peak_applied: false }, pairs: [],
    daily: { day: '2026-10-20', cap_usd: 5, spent_usd: 0, reserved_usd: 0, remaining_usd: 5 }, reason: 'no_approval',
  }

  // Chat 의 턴이 비용 승인을 기다릴 때의 한 줄을 재던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654 - 엔진 채팅은 자기 화면에 비용 문의 까닭을 보인다)

  test('Team: the run sheet shows the same sentence instead of "Run failed", stays open and can be sent again', async ({ page }) => {
    let posts = 0
    await page.route((url) => url.pathname === '/api/runs', (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      posts += 1
      return route.fulfill({ status: 202, json: WAIT })
    })
    await page.goto('/')
    await openAgentTeams(page)
    await selectTeam(page, 'smoke_team')
    await page.getByRole('button', { name: 'Run with team', exact: true }).click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByPlaceholder('Describe the task for this team').fill('a paid run')
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    await expect(sheet.getByTestId('run-error')).toContainText(COST_MESSAGE)
    await expect(sheet.getByTestId('run-error')).not.toContainText('Run failed')
    await expect(sheet.getByRole('button', { name: 'Run', exact: true })).toBeEnabled()          // 시작 중 표시가 풀렸다
    await expect(page.getByTestId('run-status')).toHaveCount(0)                                  // 시작한 것처럼 보이지 않는다
    await sheet.getByTestId('open-inbox').click()
    await expect(page.getByTestId('inbox-tab')).toBeVisible()
    expect(posts).toBe(1)
  })

  test('Runs: Resume on a stopped run shows the sentence with an Open Inbox button and does not attach to a run', async ({ page }) => {
    const team = await (await admin.get('/api/structures/smoke_team')).json()
    const query = `spend spec resume ${stamp()}`
    const started = await admin.post('/api/runs', { data: { query, structure: team, mode: 'manual', permission: 'plan' } })
    expect(started.ok(), await started.text()).toBeTruthy()
    const runId = (await started.json()).run_id
    await admin.post(`/api/runs/${runId}/stop`, { data: {} })
    await expect.poll(async () => (await (await admin.get(`/api/runs/${runId}`)).json()).status).toBe('stopped')
    try {
      await page.route((url) => /\/api\/runs\/[^/]+\/resume$/.test(url.pathname), (route) => route.fulfill({ status: 202, json: WAIT }))
      await page.goto('/')
      await pickTab(page, 'Runs', 'runs')                           // 팔레트의 Go to - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
      await page.getByText(query, { exact: true }).click()
      await page.getByRole('button', { name: 'Resume', exact: true }).click()
      // 비용 승인을 기다리는 응답은 오류가 아니라 멈춤이라 `Resume failed:` 접두 없이 그 문장 그대로 + Inbox 단추다(Chat 과 같다, UI8 S74)
      const alert = page.getByRole('alert').filter({ hasText: COST_MESSAGE })
      await expect(alert).toContainText(COST_MESSAGE)
      await expect(alert).not.toContainText('Resume failed')
      await expect(alert.getByTestId('open-inbox')).toBeVisible()
      await expect(page.getByText('Resuming', { exact: true })).toHaveCount(0)
      await alert.getByTestId('open-inbox').click()
      await expect(page.getByTestId('inbox-tab')).toBeVisible()
    } finally { await admin.delete(`/api/runs/${runId}`).catch(() => {}) }
  })

  test('Node chat: the paid-API wait and the "cannot cap" refusal both read as sentences in the panel', async ({ page }) => {
    let calls = 0
    await page.route((url) => /\/api\/runs\/spend-run\/nodes\/writer\/chat$/.test(url.pathname), (route) => {
      calls += 1
      if (calls === 1) return route.fulfill({ status: 202, json: { ...WAIT, ok: false, error: 'needs_cost_approval', mode: 'context', run_id: 'spend-run', node: 'writer', answer: null } })
      return route.fulfill({ json: { ok: false, error: 'cost_bound_unavailable', detail: 'Nabla cannot cap what this chat would spend (output_cap). Run the measurement for this model in Settings', mode: 'context', run_id: 'spend-run', node: 'writer', answer: null } })
    })
    await page.goto('/')
    await page.evaluate(async () => {
      const React = (await import('/node_modules/.vite/deps/react.js')).default
      const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
      const { default: NodePanel } = await import('/src/components/NodePanel.jsx')
      document.getElementById('root').style.display = 'none'
      const host = document.createElement('div')
      document.body.appendChild(host)
      const node = { id: 'writer', agent_ref: 'claude', model: { id: 'claude-code' }, role: { title: 'Writer' }, role_prompt: 'Write.' }
      createRoot(host).render(React.createElement('div', { style: { height: 600 } }, React.createElement(NodePanel, {
        nodeId: 'writer', structure: { meta: { id: 'sp', name: 'SP' }, graph: { nodes: [node], edges: [], final_output: 'writer' } },
        runDetail: { status: 'completed', run_id: 'spend-run' }, events: [], runId: 'spend-run', live: false, roster: [], onClose: () => {} })))
    })
    const talk = page.getByTestId('node-talk')
    await talk.getByTestId('node-talk-input').fill('What did you do?')
    await talk.getByTestId('node-talk-send').click()
    await expect(talk.getByTestId('node-talk-item').last()).toContainText(COST_MESSAGE)
    await expect(talk.getByTestId('node-talk-send')).toHaveText('Ask')                           // "Asking…" 이 풀렸다 - 끝없는 대기가 아니다
    await talk.getByTestId('node-talk-input').fill('And now?')
    await expect(talk.getByTestId('node-talk-send')).toBeEnabled()
    await talk.getByTestId('node-talk-send').click()
    await expect(talk.getByTestId('node-talk-item').last()).toContainText("Nabla cannot cap what this would spend, so it won't send.")
    await expect(talk.getByTestId('node-talk-item').last()).not.toContainText('cost_bound_unavailable')
  })

  test('Agents: a refused Test (billing not known to be a subscription) stays visible and points to Settings › Spend', async ({ page }) => {
    await page.goto('/')
    await openAgentHub(page)
    await openBaseAgent(page, 'codex')
    await page.getByTestId('agent-detail-more').click()
    const refused = page.waitForResponse((r) => r.url().endsWith('/api/registry/roster/codex/probe'))
    await page.getByTestId('agent-detail-test').click()
    expect((await refused).status()).toBe(400)
    // 머리 한 줄은 까닭의 첫머리(100자까지)다 - Settings › Spend 로 가라는 끝은 그 아래 Details 에 전문으로 있다
    await expect(page.getByTestId('probe-headline')).toContainText("Didn't work — Nabla does not know how Codex is billed, so it did not run this check")
    await page.getByTestId('probe-details').locator('summary').click()
    await expect(page.getByTestId('probe-details').getByText('Say once in Settings › Spend whether it is a subscription or pay-per-use.', { exact: false })).toBeVisible()
  })
})

// 과금 목록 읽기가 실패하면 기다림 표시(`Loading agents`)가 끝없이 남지 않고 그 오류와 Retry 가 선다 - Retry 는 목록만 다시 읽는다(D742).
// 개발 서버의 이중 마운트로 첫 읽기가 두 번일 수 있어 실패는 횟수가 아니라 깃발로 끈다
test('a failed billing list read shows its error with Retry instead of waiting forever', async ({ page }) => {
  let failing = true
  const reads = []
  await page.route('**/api/spend/agents', (route) => {
    reads.push(failing ? 'failed' : 'ok')
    return failing
      ? route.fulfill({ status: 500, json: { detail: 'The agent list is unavailable' } })
      : route.fulfill({ json: { agents: [{ agent_id: 'codex', name: 'Codex', billing: { class: 'metered' }, declared: null, harness: 'codex' }] } })
  })
  await openSettings(page)
  const section = page.getByTestId('spend-settings')
  await expect(section.getByTestId('spend-billing-error')).toBeVisible()
  await expect(section.getByText('Loading agents', { exact: true })).toHaveCount(0)
  failing = false
  await section.getByRole('button', { name: 'Retry', exact: true }).click()
  const row = section.locator('[data-testid="spend-billing-row"][data-agent="codex"]')
  await expect(row.locator('.settings-row-title')).toHaveText('Codex')
  await expect(section.getByTestId('spend-billing-error')).toHaveCount(0)
  expect(reads.at(-1)).toBe('ok')
})

// 에이전트가 많아도 과금 목록은 볼 줄만 먼저 선다: 구독이 아닌 줄과 사람이 고른 줄은 늘, 나머지는 앞의 다섯이다. 되돌린 줄은 눈앞에서 사라지지 않는다
test('a long billing list shows the agents to look at first and folds the rest', async ({ page }) => {
  const agents = Array.from({ length: 12 }, (_, i) => ({ agent_id: `agent-${i}`, name: `Agent ${i}`, billing: { class: 'subscription' }, declared: null, harness: 'claude-code' }))
  agents[8].billing = { class: 'metered' }
  agents[10].declared = 'subscription'
  await page.route('**/api/spend/agents', (route) => route.fulfill({ json: { agents } }))
  await page.route('**/api/spend/billing/*', (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop())
    agents.find((a) => a.agent_id === id).declared = route.request().postDataJSON()?.billing ?? null
    return route.fulfill({ json: { agent_id: id } })
  })
  await openSettings(page)
  const section = page.getByTestId('spend-settings')
  const rows = section.getByTestId('spend-billing-row')
  const ids = () => rows.evaluateAll((els) => els.map((el) => el.dataset.agent))
  const brief = [0, 1, 2, 3, 4, 8, 10].map((i) => `agent-${i}`)
  await expect.poll(ids).toEqual(brief)
  await section.locator('[data-agent="agent-10"]').getByTestId('spend-billing-select').selectOption('')
  await expect.poll(() => agents[10].declared).toBe(null)
  await expect.poll(ids).toEqual(brief)
  const more = section.getByTestId('spend-billing-more')
  await expect(more).toHaveText('5 more')
  await more.click()
  await expect(rows).toHaveCount(12)
  await expect(more).toHaveText('Show less')
  await more.click()
  await expect.poll(ids).toEqual(brief)
})

// 이름이 같은 두 에이전트의 과금 줄은 이름 옆의 흐린 id 로 갈리고, 고르기의 접근성 이름에도 id 가 붙는다 - 고르는 즉시 저장되므로 고른 줄의 id 로만 선언이 나가야 한다.
// 이름이 겹치지 않는 줄은 이름만 보인다(D742)
test('two agents with the same name have billing rows told apart by their id, and a declaration saves only for the chosen one', async ({ page }) => {
  const agents = [
    { agent_id: 'helper', name: 'Helper', billing: { class: 'metered' }, declared: null, harness: 'codex' },
    { agent_id: 'helper-2', name: 'Helper', billing: { class: 'metered' }, declared: null, harness: 'codex' },
    { agent_id: 'codex', name: 'Codex', billing: { class: 'metered' }, declared: null, harness: 'codex' },
  ]
  const declared = []
  await page.route('**/api/spend/agents', (route) => route.fulfill({ json: { agents } }))
  await page.route('**/api/spend/billing/*', (route) => {
    const req = route.request()
    const id = decodeURIComponent(new URL(req.url()).pathname.split('/').pop())
    const billing = req.postDataJSON()?.billing ?? null
    declared.push({ method: req.method(), id, billing })
    const target = agents.find((a) => a.agent_id === id)
    if (target) target.declared = billing
    return route.fulfill({ json: { agent_id: id, billing } })
  })
  await openSettings(page)
  const section = page.getByTestId('spend-settings')
  const row = (id) => section.locator(`[data-testid="spend-billing-row"][data-agent="${id}"]`)
  await expect(row('helper').getByTestId('spend-billing-id')).toHaveText('helper')
  await expect(row('helper-2').getByTestId('spend-billing-id')).toHaveText('helper-2')
  await expect(row('codex').getByTestId('spend-billing-id')).toHaveCount(0)
  await expect(row('codex').locator('.settings-row-title')).toHaveText('Codex')
  await expect(section.getByRole('combobox', { name: 'Billing for Codex', exact: true })).toBeVisible()
  await expect(section.getByRole('combobox', { name: 'Billing for Helper (helper)', exact: true })).toBeVisible()
  await section.getByRole('combobox', { name: 'Billing for Helper (helper-2)', exact: true }).selectOption('subscription')
  await expect(row('helper-2').getByTestId('spend-billing-select')).toHaveValue('subscription')
  expect(declared).toEqual([{ method: 'PUT', id: 'helper-2', billing: 'subscription' }])
  await expect(row('helper').getByTestId('spend-billing-select')).toHaveValue('')
})

// 한도에 닿은 대화를 다음 구독으로 잇는 스위치(D849) - 저장된 값을 그리고, 누르면 그 값 하나만 저장한다. 저장하지 못하면 까닭을 말하고 제자리로 돌아온다.
// 설정은 가짜로 답한다 - 어느 인스턴스로 돌려도 그 설정 파일을 건드리지 않는다
test('the switch for the next plan at a limit shows what is saved, saves only itself, and goes back when saving fails', async ({ page }) => {
  const puts = []
  let failing = false
  await page.route('**/api/settings', async (route) => {
    const req = route.request()
    if (req.method() !== 'PUT') {
      const res = await route.fetch()
      return route.fulfill({ response: res, json: { ...(await res.json()), chat_next_plan: true } })
    }
    puts.push(req.postDataJSON())
    return failing ? route.fulfill({ status: 500, json: { detail: 'The settings file is locked' } }) : route.fulfill({ json: req.postDataJSON() })
  })
  await openSettings(page)
  const section = page.getByTestId('spend-next-plan')
  const toggle = section.getByRole('switch', { name: 'Move on to the next plan at a limit' })
  await expect(toggle).toBeChecked()
  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await expect(toggle).toBeEnabled()
  expect(puts).toEqual([{ chat_next_plan: false }])
  failing = true
  await toggle.click()
  await expect(section.getByTestId('spend-next-plan-error')).toBeVisible()
  await expect(toggle).not.toBeChecked()
})
