// 격리 mock 서버에서 보고가 데이터로 남고, 위임 확인 뒤 실행되고, 외부 Task 는 사람이 시작 승인 창에서 승인한 뒤에야 시작되는지(D551) 검증한다.
import { test, expect, request } from './nablaTest.js'
import { readToken } from './auth.js'
import { openAgentTeams } from './agentHub.js'
import { inboxCount, openInbox as openInboxView, openRailPopover, quietBotChats, quietDecisions, railItem } from './frame.js'

/** 레일 Needs you 항목을 눌러 팝오버의 몸통(`needs-you`)을 돌려준다 - 목록은 팝오버를 열어야 보이고, 다음 동작을 가리지 않게 보고 나면 Esc 로 닫는다 */
const openNeedsYou = async (page) => (await openRailPopover(page, 'Needs you')).getByTestId('needs-you')

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 Bot chats 구역과 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page); await quietDecisions(page) })

test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Needs an isolated NABLA_MOCK=1 instance')
test.use({ storageState: { cookies: [], origins: [] } })

async function seed(page, label) {
  const baseURL = process.env.NABLA_BASE_URL
  const admin = await request.newContext({ baseURL })
  const id = `inbox-${label}-${Date.now()}`
  const conn = `${id}-personal`
  try {
    expect((await admin.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
    expect((await admin.put(`/api/connections/${conn}`, { data: { kind: 'personal', service: 'hermes', allow: { agents: ['codex'], max_permission: 'plan' } } })).ok()).toBeTruthy()
    const duty = { id: 'coding', title: 'Coding requests', instructions: 'Report requests', follow_up: { agent_id: 'codex', permission: 'plan' } }
    expect((await admin.put(`/api/personal-agents/${id}`, { data: { name: 'Jason test', service: 'hermes', runtime_agent: 'hermes', connection: conn, duties: [duty] } })).ok()).toBeTruthy()
    const response = await admin.post('/api/inbox/reports', { data: {
      connection: conn, report_key: '2026-10-11:coding', duty: 'coding', title: `Report ${id}`,
      body: 'Review **the findings**. [Reference](https://example.org/report)\n\n<img src=x onerror="window.inboxInjected=true">',
      links: [{ title: 'Source link', url: 'https://example.org/source' }],
      suggested_tasks: [{ task: 'Review the complete request.\nKeep this second line exactly.', agent_hint: 'hermes' }],
    } })
    expect(response.ok()).toBeTruthy()
    const report = (await response.json()).report
    expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
    return { id, conn, report, admin }
  } catch (e) { await admin.dispose(); throw e }
}

// Inbox 는 레일에 없다(D660 - 엔진 사이드바의 줄). 엔진이 없는 이 인스턴스에서는 팔레트가 전체 화면의 Inbox 를 연다
async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)
}

async function cleanup(admin, report, connections) {
  await admin.post(`/api/inbox/reports/${report.id}/state`, { data: { state: 'archived' } })
  for (const conn of connections) {
    const tasks = (await (await admin.get(`/api/tasks?connection=${conn}`)).json()).tasks || []
    for (const task of tasks) {
      if (task.status === 'requested') expect((await admin.post(`/api/tasks/${task.id}/stop`)).ok()).toBeTruthy()
      // 승인된 Task의 노드 시작 요청도 뒤 시험의 Needs you에 남기지 않는다.
      else if (['running', 'waiting'].includes(task.status)) expect((await admin.post(`/api/tasks/${task.id}/stop`)).ok()).toBeTruthy()
    }
    await admin.post(`/api/connections/${conn}/revoke`)
  }
  await admin.dispose()
}

test('report list, secure Markdown, notes, filters and delegation after preview confirmation', async ({ page }) => {
  const { report, conn, admin } = await seed(page, 'delegate')
  try {
    await openInbox(page)
    await expect((await openNeedsYou(page)).getByTestId('needs-you-inbox')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect.poll(() => inboxCount(page)).toBeGreaterThan(0)                         // Inbox 의 수(엔진 사이드바의 Inbox 줄에 선다)
    const row = page.getByTestId('report-row').filter({ hasText: report.title })
    await expect(row).toContainText('Jason test')
    await expect(row).toContainText('Coding requests')
    await expect(row).toContainText('Unread')                                          // 상태는 낱말이다 - 날 값(`unread`)이 아니다
    await row.click()
    const detail = page.getByTestId('report-detail')
    await expect(detail).toContainText('the findings')
    await expect(detail.getByTestId('report-runs-on')).toContainText('Runs on Hermes')           // 로스터의 이름 - id 가 아니다
    await expect(detail.getByTestId('report-runs-on')).toContainText("tasks can't be delegated back to it")
    const link = detail.getByRole('link', { name: 'Reference', exact: true })
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    await expect(detail.locator('img')).toHaveCount(0)
    expect(await page.evaluate(() => window.inboxInjected)).toBeUndefined()
    await detail.getByLabel('Add a note').fill('Follow up tomorrow.')
    await detail.getByRole('button', { name: 'Add note' }).click()
    await expect(detail).toContainText('Follow up tomorrow.')
    await detail.getByLabel('Report state').selectOption('read')
    await expect(row).toContainText('Read')
    await page.getByLabel('Filter reports').selectOption('unread')
    await expect(row).toHaveCount(0)
    await page.getByLabel('Filter reports').selectOption('read')
    await row.click()
    // 이 보고의 연결이 가진 Task 만 센다 - 같은 인스턴스의 다른 일꾼(아래 시험 · 다른 스펙)이 그새 만든 Task 는 세지 않는다
    const mine = async () => (await (await admin.get(`/api/tasks?connection=${conn}`)).json()).total
    const before = await mine()
    await detail.getByRole('button', { name: 'Delegate…' }).click()
    const preview = page.getByTestId('delegation-preview')
    await expect(preview).toContainText('Review the complete request.\nKeep this second line exactly.')
    await expect(preview).toContainText('Codex')                                // 로스터의 이름 - id(`codex`)는 미리보기에 없다
    await expect(preview).toContainText('Scratch folder')
    await expect(preview).toContainText('Read-only')
    await expect(preview.getByTestId('task-source')).toContainText(report.id)
    expect(await mine()).toBe(before)
    const writes = []
    page.on('response', (res) => { if (res.url().endsWith(`/inbox/reports/${report.id}/delegate`)) writes.push(res.status()) })
    await preview.getByRole('button', { name: 'Delegate', exact: true }).click()
    await expect(page.getByTestId('approval-pin-modal')).toHaveCount(0)
    await expect(preview).toBeHidden()
    await expect(detail.getByTestId('delegated-task')).toContainText('Review the complete request.')
    expect(writes).toEqual([200])
    const saved = await (await admin.get(`/api/inbox/reports/${report.id}`)).json()
    const task = await (await admin.get(`/api/tasks/${saved.actions[0].task_id}`)).json()
    expect(task.approval).toMatchObject({ by: 'human', proof: 'session' })
    expect(task.runs).toHaveLength(1)
    expect(await mine()).toBe(before + 1)
    expect(task.assignee).toEqual({ agent_id: 'codex' })
  } finally { await cleanup(admin, report, [conn]) }
})

test('external Tasks wait for a person to approve them in the window, then run, and Inbox tracks source, status, result and run', async ({ page }) => {
  const { id, conn: personalConn, report, admin } = await seed(page, 'tracking')
  const conn = `${id}-desk`
  try {
    expect((await admin.put(`/api/connections/${conn}`, { data: { kind: 'local', service: 'claude', allow: { agents: ['codex'], max_permission: 'plan' } } })).ok()).toBeTruthy()
    const body = { connection: conn, request_id: 'request-1', task: `${id} task`, agent_id: 'codex', permission: 'plan',
      origin: { service: 'chatgpt', conversation_ref: 'https://example.org/conversation' } }
    const response = await admin.post('/api/tasks', { data: body })
    expect(response.ok()).toBeTruthy()
    const first = await response.json()
    expect(first).toMatchObject({ status: 'requested', start_approval: true, approval: { state: 'pending' }, runs: [] })    // 검사는 지났고 사람을 기다린다
    const replay = await (await admin.post('/api/tasks', { data: body })).json()
    expect(replay.id).toBe(first.id)
    expect(replay.runs).toEqual([])
    // 사람이 앱의 승인 창에서 실제로 돌 조건을 보고 승인한다
    await page.goto('/')
    const win = page.getByTestId('start-approval-window')
    await expect(win.getByTestId('start-approval-task')).toHaveText(`${id} task`)
    await expect(win.getByTestId('start-agent')).toHaveText('Codex')
    await expect(win.getByTestId('start-permission')).toHaveText('Read-only')
    await expect(win.getByTestId('start-folder')).toHaveText('Scratch folder')
    await expect(win.getByTestId('start-requester')).toHaveText(`${conn} · Claude`)
    expect((await (await admin.get(`/api/tasks/${first.id}`)).json()).runs).toEqual([])                // 누르기 전에는 run 이 없다
    await win.getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(win).toHaveCount(0)
    await expect.poll(async () => (await (await admin.get(`/api/tasks/${first.id}`)).json()).status).toBe('completed')
    const done = await (await admin.get(`/api/tasks/${first.id}`)).json()
    expect(done.approval).toMatchObject({ state: 'approved', by: 'human', proof: 'session' })
    expect(done.runs).toHaveLength(1)
    await openInboxView(page)
    // 승인한 Task 는 Inbox 에서 Handled 줄이고(D590) 진행 · 결과는 Tasks 의 상세에서 이어진다 - 같은 일의 같은 상세다
    await expect(page.getByTestId('inbox-task').filter({ hasText: `${id} task` })).toHaveCount(0)
    const handled = page.locator(`[data-testid="inbox-handled-row"][data-task-id="${first.id}"]`)
    await expect(handled.getByTestId('inbox-handled-word')).toContainText('Approved')
    await handled.getByRole('button', { name: 'Open in Tasks', exact: true }).click()
    const tracked = page.getByTestId('task-detail')
    await expect(tracked).toHaveAttribute('data-ref', first.id)
    const facts = tracked.getByTestId('task-detail-facts')
    await expect(facts).toContainText(`${conn} · Claude`)                               // 연결 이름 + 서비스 이름(`claude` 가 아니라 Claude)
    await expect(facts).toContainText('Codex')
    await expect(facts).toContainText('Read-only')
    await expect(facts).toContainText('Scratch folder')
    await expect(tracked.getByTestId('task-detail-status')).toHaveText('Done')          // 날 상태(`completed`)가 아니라 낱말
    await expect(tracked).not.toContainText('Service:')
    await expect(facts).toContainText('https://example.org/conversation')
    await expect(tracked.getByTestId('task-result-body')).toContainText('Not independently verified')
    await expect(tracked.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
    await expect(tracked.getByRole('button', { name: 'Reject', exact: true })).toHaveCount(0)
    // 날 id 는 화면 글에 없다 - run 은 Run history 의 줄이 들고 단추 이름은 `Open run` 이다
    await expect(tracked.locator(`[data-testid="task-history-row"][data-run-id="${done.runs[0].run_id}"]`)).toBeVisible()
    await tracked.getByTestId('task-history-row').getByRole('button', { name: 'Open run', exact: true }).click()
    await expect(page.getByTestId('task-detail')).toBeHidden()
  } finally { await cleanup(admin, report, [conn, personalConn]) }
})

for (const refused of [true, false]) {
  test(`${refused ? 'a refused start' : 'a legacy pending task'} can be withdrawn and leaves Needs you`, async ({ page }) => {
    await page.request.post('/api/auth/login', { data: { token: readToken() } })
    await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
    const task = { id: 'task_' + '1'.repeat(32), connection: 'desktop-test', service: 'claude', status: 'requested',
      assignee: { agent_id: 'codex' }, permission: 'plan', brief: { task: 'A not-started task' }, runs: [],
      approval: { state: 'pending' },
      ...(refused ? { start_error: { status: 429, detail: 'Too many active runs' } } : {}) }
    await page.route('**/api/tasks?*', (route) => {
      const requested = new URL(route.request().url()).searchParams.get('status') === 'requested'
      const tasks = requested && task.status !== 'requested' ? [] : [task]
      return route.fulfill({ json: { tasks, total: tasks.length } })
    })
    await page.route(`**/api/tasks/${task.id}`, (route) => route.fulfill({ json: task }))
    let stops = 0
    await page.route(`**/api/tasks/${task.id}/stop`, (route) => {
      expect(route.request().method()).toBe('POST')
      stops += 1
      task.status = 'withdrawn'; task.approval.state = 'withdrawn'
      return route.fulfill({ json: { task, action: 'withdrawn' } })
    })
    await openInbox(page)
    await expect.poll(() => inboxCount(page)).toBe(1)
    await expect((await openNeedsYou(page)).getByTestId('needs-you-inbox')).toContainText('1 task not started')
    await page.keyboard.press('Escape')
    const tracked = page.getByTestId('inbox-task')
    await tracked.locator(':scope > summary').click()
    await expect(tracked).toContainText('Not started')
    if (refused) {
      await expect(tracked.getByTestId('task-start-error')).toHaveText("Couldn't start this task — too many active runs")
    }
    await expect(tracked.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
    await expect(tracked.getByRole('button', { name: 'Reject', exact: true })).toHaveCount(0)
    await tracked.getByRole('button', { name: 'Withdraw', exact: true }).click()
    // 철회한 Task 는 사람이 할 일에서 빠지고 Handled 줄이 된다(D590)
    await expect(page.getByTestId('inbox-task')).toHaveCount(0)
    await expect(page.locator(`[data-testid="inbox-handled-row"][data-task-id="${task.id}"]`).getByTestId('inbox-handled-word')).toContainText('Withdrawn')
    await expect.poll(() => inboxCount(page)).toBe(0)
    await expect(railItem(page, 'Needs you')).toHaveCount(0)                           // 다른 기다림이 없으면 항목 자체가 레일에서 사라진다
    expect(stops).toBe(1)
    expect(task.runs).toEqual([])
  })
}

test('a failed withdrawal shows the error and keeps the task available to withdraw', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  const task = { id: 'task_' + '2'.repeat(32), connection: 'desktop-test', service: 'claude', status: 'requested',
    assignee: { agent_id: 'codex' }, permission: 'plan', brief: { task: 'Withdrawal failed' }, runs: [] }
  await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [task], total: 1 } }))
  await page.route(`**/api/tasks/${task.id}`, (route) => route.fulfill({ json: task }))
  await page.route(`**/api/tasks/${task.id}/stop`, (route) => route.fulfill({ status: 503, json: { detail: 'Try withdrawing again' } }))
  await openInbox(page)
  const tracked = page.getByTestId('inbox-task')
  await tracked.locator(':scope > summary').click()
  await tracked.getByRole('button', { name: 'Withdraw', exact: true }).click()
  await expect(page.getByTestId('inbox-tasks-error')).toHaveText("Couldn't withdraw the task")
  await expect(page.getByTestId('inbox-tasks').getByRole('alert')).toContainText('Try withdrawing again')       // 서버 원문은 접힌 Details 안에 그대로 있다
  await expect(tracked).toContainText('Not started')
  await expect(tracked.getByRole('button', { name: 'Withdraw', exact: true })).toBeEnabled()
  await expect.poll(() => inboxCount(page)).toBe(1)
})

test('empty Inbox has only titles and primary actions, overdue banner uses the common snapshot', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [], total: 0 } }))
  await page.route('**/api/inbox/overdue', (route) => route.fulfill({ json: { overdue: [{ name: 'Jason', title: 'Daily brief' }] } }))
  await openInbox(page)
  await expect(page.getByTestId('inbox-tab')).toContainText('No reports yet')
  const title = page.getByText('No reports yet', { exact: true })
  await expect(title.locator('xpath=..')).toHaveText('No reports yetRefresh inbox')
  await expect(page.getByTestId('overdue-reports')).toHaveText('Overdue report: Jason · Daily brief')
})

test('several overdue reports are one count, and Show names them', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await page.route('**/api/inbox/overdue', (route) => route.fulfill({ json: { overdue: [{ name: 'Jason', title: 'Daily brief' }, { name: 'Mina', title: 'Weekly report' }] } }))
  await openInbox(page)
  const strip = page.getByTestId('overdue-reports')
  await expect(strip).toHaveText('2 overdue reportsShow')
  await strip.getByRole('button', { name: 'Show' }).click()
  await expect(strip).toContainText('Jason · Daily brief, Mina · Weekly report')
})

test('report detail is read only while the Inbox is open, polling stays shared', async ({ page }) => {
  const { report, conn, admin } = await seed(page, 'shared')
  try {
    const detailCalls = []
    page.on('request', (req) => { if (req.url().endsWith(`/api/inbox/reports/${report.id}`)) detailCalls.push(req.url()) })
    await openInbox(page)
    await page.getByTestId('report-row').filter({ hasText: report.title }).click()
    await expect(page.getByTestId('report-detail')).toBeVisible()
    // 열 때 한 번만 읽는다 - 자동 읽음(D600 · UI-3)은 별도 재조회 없이 조건부 상태 쓰기(`if_state: unread`)로 보낸다
    await expect.poll(() => detailCalls.length).toBe(1)
    await expect(page.getByTestId('report-detail').getByLabel('Report state')).toHaveValue('read')
    await page.getByRole('button', { name: 'Chat', exact: true }).click()
    await openAgentTeams(page)
    expect(detailCalls.length).toBe(1)                                                     // Inbox 를 떠나 있는 동안은 읽지 않는다
    await page.getByRole('button', { name: 'Chat', exact: true }).click()
    await openInboxView(page)
    await expect(page.getByTestId('report-detail')).toBeVisible()
    await expect.poll(() => detailCalls.length).toBe(2)                                    // 돌아오면 한 번 - 이미 읽은 보고라 더 읽지 않는다
    await page.waitForTimeout(500)
    expect(detailCalls.length).toBe(2)
  } finally { await cleanup(admin, report, [conn]) }
})

test('counts follow server totals beyond the displayed lists and share one poll with the rail', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  // 시계를 멈춰 둔다 - 주기의 틱은 `runFor` 로만 온다. Inbox 는 팔레트로 열어(D660) 레일 항목 한 번 누름보다 오래 걸리므로 그 사이에 틱이 끼지 않게
  await page.clock.install()
  await page.clock.pauseAt(new Date())
  let reads = 0
  await page.route('**/api/inbox/reports?*', (route) => {
    const unread = new URL(route.request().url()).searchParams.get('state') === 'unread'
    if (unread) reads += 1
    return route.fulfill({ json: { reports: [], total: unread ? 250 : 0 } })
  })
  await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [], total: new URL(route.request().url()).searchParams.get('status') ? 15 : 0 } }))
  await openInbox(page)
  await expect.poll(() => inboxCount(page)).toBe(265)
  await expect((await openNeedsYou(page)).getByTestId('needs-you-inbox')).toHaveText('250 unread reports · 15 tasks not started')
  await page.keyboard.press('Escape')
  expect(reads).toBe(1)
  await page.clock.runFor(3100)
  await expect.poll(() => reads).toBe(2)
  await page.getByRole('button', { name: 'Chat', exact: true }).click()
  await openInboxView(page)
  expect(reads).toBe(2)
})

test('hidden Inbox polls only two counts and visible lists start immediately and stop on close', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await page.clock.install()
  await page.clock.pauseAt(new Date())
  let cycle = 0
  await page.route('**/api/approvals?state=pending', (route) => route.fulfill({ json: [] }))
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: [{
    run_id: 'inbox-poll-baseline', structure_name: `Inbox poll ${++cycle}`, nodes: { reviewer: { state: 'waiting' } },
  }] } }))
  const reads = []
  await page.route((url) => url.pathname.startsWith('/api/inbox/') || url.pathname === '/api/tasks' ||
    url.pathname === '/api/personal-agents', (route) => {
    const url = new URL(route.request().url())
    reads.push(url.pathname + url.search)
    // 개수 둘 - 안 읽은 보고의 수, 그리고 시작 전 Task 목록(그 총수가 개수이고 같은 응답에서 시작 승인 창의 차례를 거른다)
    const params = url.searchParams
    const total = params.get('state') === 'unread' ? 250 : params.get('status') === 'requested' && !params.get('source') ? 15 : 0
    return route.fulfill({ json: { reports: [], tasks: [], overdue: [], personal_agents: [], total } })
  })
  const counts = ['/api/inbox/reports?state=unread&limit=1', '/api/tasks?status=requested&limit=50'].sort()
  const lists = ['/api/inbox/reports?limit=200', '/api/tasks?limit=200', '/api/tasks?status=requested&source=run_request&limit=200',
    '/api/inbox/overdue', '/api/personal-agents'].sort()
  // 가짜 시계는 멈춰 있어서 다음 주기의 타이머는 앞 틱이 응답을 다 기다려 끝난 뒤에야 걸린다 - 틱이 끝나기 전에 시계를 밀면 그 주기가 한 번 건너뛰어진다(읽기가 한 주기 늦게 온다).
  // 그래서 시계를 밀기 전에 진행 중인 API 요청이 없고 마지막 응답이 처리된 때까지 기다린다. 틱의 첫 응답이 `Inbox poll N` 을 이미 그리므로 화면은 이 기다림을 대신하지 못한다.
  let inflight = 0
  const isApi = (request) => new URL(request.url()).pathname.startsWith('/api/')
  page.on('request', (request) => { if (isApi(request)) inflight += 1 })
  const settled = (request) => { if (isApi(request)) inflight = Math.max(0, inflight - 1) }
  page.on('requestfinished', settled)
  page.on('requestfailed', settled)
  const advance = async () => {
    await expect.poll(() => inflight).toBe(0)
    await page.waitForTimeout(150)
    await page.clock.runFor(3100)
  }
  await page.goto('/')
  // 위의 스텁 run 하나가 사람을 기다린다 - Inbox 의 수는 안 읽은 보고 250 + 시작 전 Task 15 + 기다리는 에이전트 1 이다(TB4, D617)
  await expect.poll(() => inboxCount(page)).toBe(266)
  // 개수만 먼저 도착할 수 있다. 승인·run 응답까지 반영된 뒤 가짜 시계를 진행한다. 팝오버를 열어 첫 줄을 읽고 닫는다(레일 항목을 누르는 다음 동작을 가리지 않게)
  const baseline = {
    toContainText: async (text) => {
      const popover = await openRailPopover(page, 'Needs you')
      await expect(popover.getByTestId('needs-you-item')).toContainText(text)
      await page.keyboard.press('Escape')
      await expect(popover).toHaveCount(0)
    },
  }
  await baseline.toContainText('Inbox poll 1')
  expect([...reads].sort()).toEqual(counts)
  reads.length = 0
  await advance()
  await baseline.toContainText('Inbox poll 2')
  await expect.poll(() => reads.length).toBe(2)
  expect([...reads].sort()).toEqual(counts)

  reads.length = 0
  await openInboxView(page)
  await expect.poll(() => reads.length).toBe(5)
  expect([...reads].sort()).toEqual(lists)
  reads.length = 0
  await advance()
  await baseline.toContainText('Inbox poll 3')
  await expect.poll(() => reads.length).toBe(7)
  expect([...reads].sort()).toEqual([...counts, ...lists].sort())

  await page.getByRole('button', { name: 'Chat', exact: true }).click()
  reads.length = 0
  await advance()
  await baseline.toContainText('Inbox poll 4')
  await expect.poll(() => reads.length).toBe(2)
  expect([...reads].sort()).toEqual(counts)
  reads.length = 0
  await advance()
  await baseline.toContainText('Inbox poll 5')
  await expect.poll(() => reads.length).toBe(2)
  expect([...reads].sort()).toEqual(counts)
  // 열린 팝오버의 몸통도 다음 읽기로 바뀐다(옛 사이드바 목록처럼 살아 있다) - 닫지 않고 한 주기를 보낸다
  reads.length = 0
  const open = await openRailPopover(page, 'Needs you')
  await expect(open.getByTestId('needs-you-item')).toContainText('Inbox poll 5')
  await advance()
  await expect(open.getByTestId('needs-you-item')).toContainText('Inbox poll 6')
  await expect(open).toBeVisible()
  await expect.poll(() => reads.length).toBe(2)
  expect([...reads].sort()).toEqual(counts)
})

test('opening a report saves only that report as read once it shows, the unread list follows, and a reload keeps it (D600)', async ({ page }) => {
  const one = await seed(page, 'read-open')
  const two = await seed(page, 'read-left')
  try {
    const stateOf = async (s) => (await (await s.admin.get(`/api/inbox/reports/${s.report.id}`)).json()).state
    // 전체 수는 병렬로 도는 다른 시험이 바꾼다 - 이 시험이 심은 두 보고가 안 읽음 목록에 있는가만 잰다
    const unreadIds = async () => ((await (await one.admin.get('/api/inbox/reports?state=unread&limit=200')).json()).reports || []).map((r) => r.id)
    expect([await stateOf(one), await stateOf(two)]).toEqual(['unread', 'unread'])
    expect(await unreadIds()).toEqual(expect.arrayContaining([one.report.id, two.report.id]))
    const saves = []
    page.on('request', (req) => { if (req.method() === 'POST' && /\/api\/inbox\/reports\/[^/]+\/state$/.test(new URL(req.url()).pathname)) saves.push(req.url()) })
    await openInbox(page)
    const row = (s) => page.getByTestId('report-row').filter({ hasText: s.report.title })
    await expect(row(one)).toContainText('Unread')
    await row(one).click()
    const detail = page.getByTestId('report-detail')
    await expect(detail).toContainText('the findings')
    await expect.poll(() => stateOf(one)).toBe('read')                                   // 서버에 저장됐다 - 기존 상태 길이다
    await expect(detail.getByLabel('Report state')).toHaveValue('read')
    await expect(row(one)).not.toContainText('Unread')
    await expect.poll(async () => (await unreadIds()).includes(one.report.id)).toBe(false)   // 안 읽음 목록(수의 정본)이 따라온다
    expect(await unreadIds()).toContain(two.report.id)
    // 들어오기와 다른 보고는 그대로다 - 열지 않은 보고는 끝까지 안 읽음이다
    expect(await stateOf(two)).toBe('unread')
    await expect(row(two)).toContainText('Unread')
    expect(saves.filter((u) => u.includes(encodeURIComponent(two.report.id)) || u.includes(two.report.id))).toEqual([])
    // 새로 고쳐도 그대로다
    await openInbox(page)
    await expect(row(one)).not.toContainText('Unread')
    await expect(row(two)).toContainText('Unread')
    expect(await stateOf(two)).toBe('unread')
  } finally {
    await cleanup(two.admin, two.report, [two.conn])
    await cleanup(one.admin, one.report, [one.conn])
  }
})

test('opening a bot chat marks it seen through the session state, so its row stops being bold', async ({ page }) => {
  // 봇 대화의 안 읽음(굵은 줄)은 세션 상태(WP22)의 `unread` 다 - 사람이 창을 열면 읽음 표지(`POST /api/session-state/seen`)가 간다
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  const sid = `seen-${Date.now()}`
  const operator = { id: 'conn-grok', name: 'Grok Bot', service: 'grok-bot' }
  const doc = { id: sid, title: 'Weekly status report', agent: 'claude', updated_at: '2026-11-17T09:00:00Z', operator, messages: [] }
  const state = { unread: true, seen: [] }
  await page.route((url) => url.pathname === '/api/chat/sessions', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { sessions: [doc] } }) : route.fallback()))
  await page.route((url) => url.pathname === `/api/chat/sessions/${sid}`, (route) => route.fulfill({ json: doc }))
  await page.route((url) => url.pathname === '/api/session-state', (route) => route.fulfill({ json: {
    sessions: { [`chat:${sid}`]: { state: 'Waiting', evidence: 'approval', reason: 'start_approval', unread: state.unread } }, worktrees: {}, projects: {} } }))
  await page.route((url) => url.pathname === '/api/session-state/seen', (route) => {
    state.seen.push(route.request().postDataJSON())
    state.unread = false
    return route.fulfill({ json: { key: `chat:${sid}`, state: 'Waiting', unread: false } })
  })
  await openInbox(page)
  const row = page.locator(`[data-testid="inbox-bot-chat"][data-session-id="${sid}"]`)
  const title = row.getByText('Weekly status report', { exact: true })
  await expect(title).toHaveClass(/font-semibold/)
  await row.click()
  await expect(page.getByTestId('bot-chat-dialog')).toBeVisible()
  await expect.poll(() => state.seen[0]).toEqual({ key: `chat:${sid}` })
  await page.getByTestId('operated-dialog-close').click()
  await expect(page.getByTestId('bot-chat-dialog')).toHaveCount(0)
  await expect(title).not.toHaveClass(/font-semibold/)
})
