// 격리 mock 서버에서 보고가 데이터로 남고, 위임 확인 뒤 실행되고, 외부 Task 는 사람이 시작 승인 창에서 승인한 뒤에야 시작되는지(D551) 검증한다.
import { test, expect, request } from './nablaTest.js'
import { readToken } from './auth.js'
import { openAgentTeams } from './agentHub.js'
import { expectWaiting, inboxCount, inboxUnread, needRows, openInbox as openInboxView, openNeed, openTasks, quietBotChats, quietDecisions } from './frame.js'

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 `Needs you` 와 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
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
      // 승인된 Task의 노드 시작 요청도 뒤 시험의 수에 남기지 않는다.
      else if (['running', 'waiting'].includes(task.status)) expect((await admin.post(`/api/tasks/${task.id}/stop`)).ok()).toBeTruthy()
    }
    await admin.post(`/api/connections/${conn}/revoke`)
  }
  await admin.dispose()
}

test('a report opens with its sender, secure Markdown, notes and a delegation after the preview is confirmed', async ({ page }) => {
  const { report, conn, admin } = await seed(page, 'delegate')
  try {
    await openInbox(page)
    await expect.poll(() => inboxUnread(page)).toBe(true)                                // 읽지 않은 소식은 수가 아니라 굵은 Inbox 줄이다(D900)
    const row = page.getByTestId('news-row').filter({ hasText: report.title })
    await expect(row).toContainText('Jason test')
    await expect(row.getByRole('button')).toHaveAccessibleName(/^Jason test ?, unread/) // 굵은 이름은 눈에만 보인다 - 읽어 주는 이름에는 낱말이 있다
    await row.click()
    const detail = page.getByTestId('report-detail')
    await expect(detail.getByTestId('report-sender')).toHaveText('Jason test')
    await expect(detail.getByTestId('report-about')).toHaveText('Coding requests')
    await expect(detail.getByTestId('report-title')).toHaveText(report.title)
    await expect(detail).toContainText('the findings')
    await expect(detail.getByTestId('report-runs-on')).toContainText('Runs on Hermes')           // 로스터의 이름 - id 가 아니다
    await expect(detail.getByTestId('report-runs-on')).toContainText("tasks can't be delegated back to it")
    const link = detail.getByRole('link', { name: 'Reference', exact: true })
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    await expect(detail.locator('img:not(.agent-face *)')).toHaveCount(0)                       // 보낸 이의 얼굴 말고는 그림이 없다 - 보고의 글이 부른 그림은 서지 않는다
    expect(await page.evaluate(() => window.inboxInjected)).toBeUndefined()
    await detail.getByLabel('Add a note').fill('Follow up tomorrow.')
    await detail.getByRole('button', { name: 'Add note' }).click()
    await expect(detail).toContainText('Follow up tomorrow.')
    await expect(detail.getByTestId('report-sender')).toHaveText('Jason test')            // 메모를 저장한 답에도 보낸 이가 남는다
    await expect(row).toHaveAttribute('data-state', 'read')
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
    // 승인한 Task 는 Inbox 에 없다(D900) - 진행 · 결과는 Tasks 에서 본다
    await expect(page.getByTestId('news-row').filter({ hasText: report.title })).toBeVisible()
    await expect(needRows(page).filter({ hasText: `${id} task` })).toHaveCount(0)
    await openTasks(page)
    await page.locator(`[data-testid="task-row"][data-ref="${first.id}"]`).getByRole('button').first().click()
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
  test(`${refused ? 'a refused start' : 'a legacy pending task'} can be withdrawn and leaves the count`, async ({ page }) => {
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
    await expectWaiting(page, 1)
    const tracked = page.getByTestId('inbox-task')
    await expect(tracked).toContainText('Not started')
    if (refused) {
      await expect(tracked.getByTestId('task-start-error')).toHaveText("Couldn't start this task — too many active runs")
    }
    await expect(tracked.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
    await expect(tracked.getByRole('button', { name: 'Reject', exact: true })).toHaveCount(0)
    await tracked.getByRole('button', { name: 'Withdraw', exact: true }).click()
    // 철회한 Task 는 목록에서 빠지고 그 자리에 다음 것이 선다 - 여기서는 아무것도 남지 않았다
    await expect(page.getByTestId('inbox-task')).toHaveCount(0)
    await expect(needRows(page, 'task')).toHaveCount(0)
    await expect.poll(() => inboxCount(page)).toBe(0)
    await expectWaiting(page, 0)                                                       // 다른 기다림이 없으면 레일에 아무 표시도 남지 않는다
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
  await tracked.getByRole('button', { name: 'Withdraw', exact: true }).click()
  await expect(page.getByTestId('inbox-tasks-error')).toHaveText("Couldn't withdraw the task")
  await expect(tracked.getByRole('alert')).toContainText('Try withdrawing again')       // 서버 원문은 접힌 Details 안에 그대로 있다
  await expect(tracked).toContainText('Not started')
  await expect(tracked.getByRole('button', { name: 'Withdraw', exact: true })).toBeEnabled()
  await expect.poll(() => inboxCount(page)).toBe(1)
})

test('an Inbox with nothing in it is one title and one action, and the overdue banner uses the common snapshot', async ({ page }) => {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route('**/api/tasks?*', (route) => route.fulfill({ json: { tasks: [], total: 0 } }))
  await page.route('**/api/inbox/overdue', (route) => route.fulfill({ json: { overdue: [{ name: 'Jason', title: 'Daily brief' }] } }))
  await openInbox(page)
  await expect(page.getByTestId('inbox-empty-detail')).toHaveText('Nothing needs youRefresh inbox')
  await expect(page.getByTestId('news-row')).toHaveCount(0)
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
    const row = page.getByTestId('news-row').filter({ hasText: report.title })
    await row.click()
    await expect(page.getByTestId('report-detail')).toBeVisible()
    // 열 때 한 번만 읽는다 - 자동 읽음(D600 · UI-3)은 별도 재조회 없이 조건부 상태 쓰기(`if_state: unread`)로 보낸다
    await expect.poll(() => detailCalls.length).toBe(1)
    await expect(row).toHaveAttribute('data-state', 'read')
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
  // 시작 전 Task 15 만 센다. 읽지 않은 보고 250 은 답을 기다리지 않으므로 수에 들지 않는다(D900)
  await expect.poll(() => inboxCount(page)).toBe(15)
  await expect.poll(() => inboxUnread(page)).toBe(true)
  await expectWaiting(page, 15)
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
  // 읽을 때마다 기다리는 에이전트가 하나씩 는다 - 레일의 수로 몇 번째 읽기까지 화면에 닿았는지 안다
  let cycle = 0
  await page.route('**/api/approvals?state=pending', (route) => route.fulfill({ json: [] }))
  await page.route('**/api/runs/active', (route) => { cycle += 1; return route.fulfill({ json: { runs: [{
    run_id: 'inbox-poll-baseline', structure_name: 'Inbox poll',
    nodes: Object.fromEntries(Array.from({ length: cycle }, (_, n) => [`reviewer_${n}`, { state: 'waiting' }])),
  }] } }) })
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
  // 그래서 시계를 밀기 전에 진행 중인 API 요청이 없고 마지막 응답이 처리된 때까지 기다린다. 틱의 첫 응답이 레일의 수를 이미 바꾸므로 화면은 이 기다림을 대신하지 못한다.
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
  // 개수만 먼저 도착할 수 있다. run 응답까지 반영된 뒤 가짜 시계를 진행한다: 시작 전 Task 15 와 n 번째 읽기의 기다리는 에이전트 n 이다
  const baseline = (n) => expectWaiting(page, 15 + n)
  await baseline(1)
  expect(await inboxCount(page)).toBe(16)
  expect([...reads].sort()).toEqual(counts)
  reads.length = 0
  await advance()
  await baseline(2)
  await expect.poll(() => reads.length).toBe(2)
  expect([...reads].sort()).toEqual(counts)

  reads.length = 0
  await openInboxView(page)
  await expect.poll(() => reads.length).toBe(5)
  expect([...reads].sort()).toEqual(lists)
  reads.length = 0
  await advance()
  await baseline(3)
  await expect.poll(() => reads.length).toBe(7)
  expect([...reads].sort()).toEqual([...counts, ...lists].sort())

  await page.getByRole('button', { name: 'Chat', exact: true }).click()
  reads.length = 0
  await advance()
  await baseline(4)
  await expect.poll(() => reads.length).toBe(2)
  expect([...reads].sort()).toEqual(counts)
  reads.length = 0
  await advance()
  await baseline(5)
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
    const row = (s) => page.getByTestId('news-row').filter({ hasText: s.report.title })
    await expect(row(one)).toHaveAttribute('data-state', 'unread')
    await row(one).click()
    const detail = page.getByTestId('report-detail')
    await expect(detail).toContainText('the findings')
    await expect.poll(() => stateOf(one)).toBe('read')                                   // 서버에 저장됐다 - 기존 상태 길이다
    await expect(row(one)).toHaveAttribute('data-state', 'read')
    await expect.poll(async () => (await unreadIds()).includes(one.report.id)).toBe(false)   // 안 읽음 목록(수의 정본)이 따라온다
    expect(await unreadIds()).toContain(two.report.id)
    // 들어오기와 다른 보고는 그대로다 - 열지 않은 보고는 끝까지 안 읽음이다
    expect(await stateOf(two)).toBe('unread')
    await expect(row(two)).toHaveAttribute('data-state', 'unread')
    expect(saves.filter((u) => u.includes(encodeURIComponent(two.report.id)) || u.includes(two.report.id))).toEqual([])
    // 새로 고쳐도 그대로다
    await openInbox(page)
    await expect(row(one)).toHaveAttribute('data-state', 'read')
    await expect(row(two)).toHaveAttribute('data-state', 'unread')
    expect(await stateOf(two)).toBe('unread')
  } finally {
    await cleanup(two.admin, two.report, [two.conn])
    await cleanup(one.admin, one.report, [one.conn])
  }
})

test('a missing open report leaves only older news under it', async ({ page }) => {
  const { report, conn, admin } = await seed(page, 'missing')
  try {
    const at = Date.parse(report.received_at)
    const reports = [
      { id: 'rpt_new', title: 'Newer report', received_at: new Date(at + 60000).toISOString() },
      { id: 'rpt_old', title: 'Older report', received_at: new Date(at - 60000).toISOString() },
    ]
    await page.route('**/api/inbox/reports?sender=*', (route) => route.fulfill({ json: { reports, total: reports.length } }))
    await openInbox(page)
    await page.getByTestId('news-row').filter({ hasText: report.title }).click()
    const detail = page.getByTestId('report-detail')
    await expect(detail.getByTestId('report-title')).toHaveText(report.title)
    await expect(detail.getByTestId('earlier-report')).toHaveText([/Older report/])
  } finally { await cleanup(admin, report, [conn]) }
})

test('a sender has one row, and its earlier reports are under the open one', async ({ page }) => {
  const { id, report, conn, admin } = await seed(page, 'earlier')
  try {
    const titles = Array.from({ length: 7 }, (_, i) => `Report ${i + 2} of ${id}`)
    for (const [i, title] of titles.entries()) {
      const sent = await admin.post('/api/inbox/reports', { data: { connection: conn, report_key: `2026-10-${12 + i}:coding`, duty: 'coding', title, body: `The whole text of ${title}.` } })
      expect(sent.ok(), await sent.text()).toBeTruthy()
    }
    // 받은 때가 같은 초여도 차례는 서버가 정한다 - 화면은 그 차례를 그대로 그린다
    const sent = (await (await admin.get(`/api/inbox/reports?sender=${encodeURIComponent(`personal:${id}`)}`)).json()).reports
    expect(sent.map((r) => r.title).sort()).toEqual([report.title, ...titles].sort())
    await openInbox(page)
    const row = page.locator(`[data-testid="news-row"][data-sender="personal:${id}"]`)
    await expect(row).toHaveCount(1)
    await expect(row).toContainText(sent[0].title)
    await row.click()
    const detail = page.getByTestId('report-detail')
    await expect(detail.getByTestId('report-title')).toHaveText(sent[0].title)
    const earlier = detail.getByTestId('earlier-report')
    await expect(earlier).toHaveCount(5)
    await expect(earlier.first()).toContainText(sent[1].title)
    await detail.getByRole('button', { name: 'Show 2 more', exact: true }).click()
    await expect(earlier).toHaveCount(7)
    await earlier.nth(1).click()
    await expect(detail.getByTestId('report-title')).toHaveText(sent[2].title)
    await expect(earlier).toHaveCount(5)                                                   // 연 소식보다 앞의 것만 그 아래에 선다
    await expect(earlier.first()).toContainText(sent[3].title)
    await expect(row).toHaveAttribute('aria-current', 'true')                              // 앞의 소식을 열어도 그 사람의 줄이 고른 줄이다
    await expect(row).toContainText(sent[0].title)
  } finally { await cleanup(admin, report, [conn]) }
})

test('opening a bot chat marks it seen through the session state', async ({ page }) => {
  // 봇 대화의 안 읽음은 세션 상태(WP22)의 `unread` 다 - 사람이 창을 열면 읽음 표지(`POST /api/session-state/seen`)가 간다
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
  await openNeed(page, `chat:${sid}`)
  await page.getByTestId('inbox-bot-chat').getByRole('button', { name: 'Open chat', exact: true }).click()
  await expect(page.getByTestId('bot-chat-dialog')).toBeVisible()
  await expect.poll(() => state.seen[0]).toEqual({ key: `chat:${sid}` })
  await page.getByTestId('operated-dialog-close').click()
  await expect(page.getByTestId('bot-chat-dialog')).toHaveCount(0)
})
