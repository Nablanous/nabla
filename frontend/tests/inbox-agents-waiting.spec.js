// Inbox 의 기다리는 에이전트(TB4, D617) - 도는 run 이 사람을 기다리면 Inbox 에 카드가 서고, 답하면 그 답이 run 으로 돌아가 이어진다.
// 앞의 두 시험은 서버 응답을 스텁한다(`/api/runs/active` 의 `asks` · 승인 대기열 · Inbox 의 두 수) - 카드의 질문 · 인계 · 보낸 답의 본문(`ask_id`) · 알약 수 ·
// Agent Hub 의 점을 잰다. 마지막 시험은 격리 mock 인스턴스(`NABLA_MOCK_E2E=1`)에서 사람 노드가 든 팀을 정말 돌려, Inbox 에서 보낸 답이 하류 에이전트의
// 프롬프트에 들고 run 이 끝나는 것까지 잰다(모델 호출 0 - mock 어댑터).
import { test, expect, request } from './nablaTest.js'
import { readToken } from './auth.js'
import { inboxCount, needRows, openInbox as openInboxView, openNeed, quietBotChats, quietDecisions, railItem } from './frame.js'

const RUN = 'run_ask_live'
const TASK = 'task_' + '7'.repeat(32)
const QUESTION = 'Which database should we use for the store?'
const HANDOFF = 'Option A: Postgres (managed). Option B: SQLite (single file).'
const ASK = { node: 'ask', ask_id: 'a1b2c3d4e5f6', iteration: 1, kind: 'question', edge: null, role: 'Pick the database', question: QUESTION,
  handoff: HANDOFF, handoff_chars: HANDOFF.length, handoff_truncated: false }
const LIVE = { run_id: RUN, structure_id: 'ask-crew', structure_name: 'Ask crew', query: 'Build the store', elapsed: 4, busy_agents: [], agents: ['claude'],
  nodes: { planner: { state: 'done' }, ask: { state: 'waiting', reason: 'awaiting_input', iteration: 1 } }, waiting: ['ask'], permissions: [],
  asks: [ASK], task_id: TASK, chat_session_id: null }
const PERMISSION = { id: 'apv_tb4', run_id: 'run_perm_live', node: 'coder', agent: 'codex', state: 'pending', categories: [],
  action: { tool: 'Bash', command: 'npm test', summary: 'Run a command' } }


// 활동 읽기와 Inbox 의 두 수를 스텁한다 - `state.runs` · `state.approvals` 를 바꾸면 다음 3초 읽기가 그것을 본다(`refreshActivity` 는 바로 읽는다)
async function stubWaiting(page, state) {
  await page.route((url) => url.pathname === '/api/runs/active', (route) => route.fulfill({ json: { runs: state.runs } }))
  await page.route((url) => url.pathname === '/api/approvals', (route) => route.fulfill({ json: state.approvals }))
  await page.route((url) => url.pathname === '/api/inbox/reports' && url.searchParams.get('state') === 'unread',
    (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route((url) => url.pathname === '/api/tasks' && url.searchParams.get('status') === 'requested',
    (route) => route.fulfill({ json: { tasks: [], total: 0, run_requests: 0 } }))
  await page.route((url) => url.pathname === '/api/terminals', (route) => route.fulfill({ json: { terminals: [] } }))
}

async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)
}

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 `Needs you` 와 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page); await quietDecisions(page) })

test('a waiting question shows in Inbox and the answer goes to that run with the question id', async ({ page }) => {
  const state = { runs: [LIVE], approvals: [] }
  await stubWaiting(page, state)
  const bodies = []
  await page.route(new RegExp(`/api/runs/${RUN}/nodes/ask/(approve|reject)$`), async (route) => {
    bodies.push({ kind: route.request().url().split('/').at(-1), body: route.request().postDataJSON() })
    await route.fulfill({ json: { ok: true, node: 'ask', approved: true } })
  })
  await openInbox(page)
  const section = page.getByTestId('inbox-agents-waiting')
  await expect(section).toBeVisible()
  await expect(needRows(page)).toHaveText([`${QUESTION}Ask crewAnswer`])
  const card = section.getByTestId('agent-waiting-card')
  await expect(card).toHaveCount(1)
  await expect(card).toHaveAttribute('data-kind', 'question')
  await expect(card).toContainText('Pick the database')
  await expect(card).toContainText('Ask crew')
  await expect(card.locator('.chip')).toHaveCount(0)                                       // 머리는 제목과 팀뿐 - 종류 알약이 없다
  await expect(card.getByTestId('agent-waiting-question')).toHaveText(QUESTION)
  const handoff = card.getByTestId('agent-waiting-handoff')
  await expect(handoff.locator('pre')).toBeHidden()
  await handoff.locator('summary').click()
  await expect(handoff.locator('pre')).toHaveText(HANDOFF)

  await card.getByRole('textbox', { name: 'Your answer' }).fill('Use Postgres')
  await card.getByRole('button', { name: 'Approve', exact: true }).click()
  // 러너가 깨기 전(다음 읽기에 아직 기다림으로 보일 때)에는 카드가 보냈다고 말하고 다시 보낼 칸을 세우지 않는다
  await expect(card.getByTestId('agent-waiting-sent')).toContainText('The run goes on with your answer')
  await expect(card.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
  expect(bodies).toEqual([{ kind: 'approve', body: { text: 'Use Postgres', ask_id: ASK.ask_id } }])
  state.runs = []                                      // 러너가 답을 받아 이어 간다 - 다음 읽기에서 기다리지 않는다
  await expect(section, 'the card leaves once the run stops waiting').toHaveCount(0, { timeout: 10000 })
})

test('the Inbox count holds the waiting agents once, Agent Hub keeps only its dot, and Open in Tasks opens the task', async ({ page }) => {
  const second = { ...LIVE, run_id: 'run_ask_two', task_id: null, asks: [{ ...ASK, ask_id: 'f0f0f0f0f0f0', kind: 'review', edge: 'planner->impl', role: null, node: 'impl' }],
    nodes: { planner: { state: 'done' }, impl: { state: 'waiting', reason: 'awaiting_input', iteration: 1 } }, waiting: ['impl'] }
  // 권한 요청은 대기열의 줄 하나로만 센다 - 같은 run 의 노드가 `awaiting_permission` 으로 기다려도 두 번 세지 않는다
  const permRun = { ...LIVE, run_id: PERMISSION.run_id, task_id: null, asks: [], nodes: { coder: { state: 'waiting', reason: 'awaiting_permission' } }, waiting: ['coder'] }
  await stubWaiting(page, { runs: [LIVE, second, permRun], approvals: [PERMISSION] })
  await openInbox(page)
  await expect.poll(() => inboxCount(page)).toBe(3)                                        // Inbox 의 수(D660 - 엔진 사이드바의 Inbox 줄)
  const section = page.getByTestId('inbox-agents-waiting')
  await expect(needRows(page)).toHaveCount(3)
  await openNeed(page, 'agent:ask:run_ask_two:impl:f0f0f0f0f0f0')
  await expect(section.locator('[data-kind="review"]').getByRole('textbox', { name: 'Note (optional)' })).toBeVisible()
  await openNeed(page, `agent:perm:${PERMISSION.id}`)
  await expect(section.getByTestId('agent-waiting-card')).toHaveCount(0)
  await expect(section.getByTestId('permission-card')).toContainText('npm test')
  // Agent Hub 는 기다림의 표지를 달지 않는다(D769) - 같은 기다림은 Inbox 의 수가 센다
  const hub = railItem(page, 'Agent Hub')
  await expect(hub).toHaveAccessibleDescription(/waiting for your approval/)
  await expect(hub.getByTestId('rail-dot')).toHaveCount(0)
  await expect(hub.getByTestId('tab-badge')).toHaveCount(0)

  await openNeed(page, `agent:ask:${RUN}:ask:${ASK.ask_id}`)
  const opened = page.waitForRequest((req) => new URL(req.url()).pathname === `/api/task-board/${TASK}`)
  await section.locator(`[data-run-id="${RUN}"]`).getByRole('button', { name: 'Open in Tasks', exact: true }).click()
  await opened
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', TASK)               // 엔진이 없는 판 - 전체 화면의 Tasks 가 그 일을 연다(D660 6)
})

test('an approval card shows the whole command, names the folder once and says when a part is missing', async ({ page }) => {
  const command = 'ls C:/Windows/Fonts | head -n 2 && echo done'
  const action = { tool: 'Bash', command, workspace: '<home>\\jobs\\shop', paths: ['<workspace>', '<workspace>\\notes.txt'] }
  const state = { runs: [], approvals: [{ ...PERMISSION, agent: 'claude-code', node: 'claude-code', action }] }
  await stubWaiting(page, state)
  await openInbox(page)
  const card = page.getByTestId('inbox-agents-waiting').getByTestId('permission-card')
  await expect(card.locator('pre')).toHaveText(command)
  await expect(card.getByText('in shop', { exact: true })).toHaveAttribute('title', '<home>\\jobs\\shop')
  await expect(card.getByText('<workspace>', { exact: true })).toHaveCount(0)               // 작업 폴더는 이름으로 한 번만 말한다
  await expect(card.getByText('<workspace>\\notes.txt', { exact: true })).toBeVisible()
  await expect(card.getByText(/claude.?code/i)).toHaveCount(1)                              // 에이전트와 단계의 이름이 같으면 한 번만
  await expect(card.getByText('Only the first part of this request is shown.')).toHaveCount(0)
  state.approvals = [{ ...PERMISSION, id: 'apv_cut', action: { ...action, workspace: '<scratch>\\0f1d83f227fb\\001_claude-code', cut: true } }]
  await expect(card.getByText('Only the first part of this request is shown.')).toBeVisible({ timeout: 10000 })
  await expect(card.getByText('in a scratch folder', { exact: true })).toBeVisible()
})

test('an approval card says what an app gets and which work a start is for', async ({ page }) => {
  const letter = Array.from({ length: 12 }, (_, line) => `Line ${line + 1} of the letter.`).join('\n')
  const mail = { source: 'mcp', tool: 'send_email', server: 'mail', paths: [], urls: [], arguments: [['to', 'orders@a.example'], ['reply_to', 'me@a.example'], ['body', letter]] }
  const state = { runs: [], approvals: [{ ...PERMISSION, categories: ['external_send'], action: mail }] }
  await stubWaiting(page, state)
  await openInbox(page)
  const card = page.getByTestId('inbox-agents-waiting').getByTestId('permission-card')
  const rows = card.getByTestId('permission-arguments')
  await expect(rows.locator('dt')).toHaveText(['To', 'Reply to', 'Body'])
  await expect(rows.locator('dd').first()).toHaveText('orders@a.example')
  await expect(rows.getByText('Line 12 of the letter.')).toBeVisible()                                      // 앱에 가는 글은 접지 않는다
  await expect(rows.getByRole('button')).toHaveCount(0)
  const start = { source: 'node', tool: 'Start node', permission: 'full', paths: ['<workspace>'], arguments: [['request', letter], ['this_step', 'Check the letter']] }
  state.approvals = [{ ...PERMISSION, id: 'apv_start', action: start }]
  await expect(rows.locator('dt')).toHaveText(['Request', 'This step'], { timeout: 10000 })
  await expect(rows.getByText('Check the letter')).toBeVisible()
  const request = rows.locator('dd').first()
  const folded = (await request.boundingBox()).height
  await rows.getByRole('button', { name: 'Show more' }).click()
  expect((await request.boundingBox()).height).toBeGreaterThan(folded + 60)
})

// ── 격리 mock 인스턴스의 끝에서 끝 ──────────────────────────────────────
const asking = (id) => ({
  meta: { id, name: 'Ask crew e2e', version: 1, status: 'draft' },
  graph: {
    nodes: [
      { id: 'planner', model: { id: 'claude-code' }, role_prompt: 'List two database options' },
      { id: 'ask', kind: 'human', prompt: QUESTION, role: { title: 'Pick the database' } },
      { id: 'impl', model: { id: 'claude-code' }, role_prompt: 'Build with the chosen database' },
    ],
    edges: [{ from: 'planner', to: 'ask', transfer: { mode: 'relay' } }, { from: 'ask', to: 'impl', transfer: { mode: 'relay' } }],
    parallel_groups: [], final_output: 'impl',
  },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})

test('on a mock instance, answering from Inbox lets the real run go on with the answer', async ({ page }) => {
  test.skip(process.env.NABLA_MOCK_E2E !== '1', 'Needs an isolated NABLA_MOCK=1 instance')
  const admin = await request.newContext({ baseURL: process.env.NABLA_BASE_URL })
  let rid = null
  try {
    expect((await admin.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
    const started = await admin.post('/api/runs', { data: { query: `Build the store ${Date.now()}`, structure: asking(`ask-crew-e2e-${Date.now()}`) } })
    expect(started.ok(), await started.text()).toBeTruthy()
    rid = (await started.json()).run_id
    await openInbox(page)
    const row = page.locator(`[data-testid="need-row"][data-key^="agent:ask:${rid}:"]`)
    await expect(row, 'the run reaches the human node and its question shows').toBeVisible({ timeout: 60000 })
    await row.click()
    const card = page.getByTestId('inbox-agents-waiting').locator(`[data-run-id="${rid}"]`)
    await expect(card.getByTestId('agent-waiting-question')).toHaveText(QUESTION)
    await card.getByRole('textbox', { name: 'Your answer' }).fill('SQLite is enough for now')
    await card.getByRole('button', { name: 'Approve', exact: true }).click()
    await expect(card, 'the card leaves once the run goes on').toHaveCount(0, { timeout: 30000 })
    let run = null
    await expect.poll(async () => {
      const res = await admin.get(`/api/runs/${rid}`)
      run = res.ok() ? await res.json() : null
      return run?.status
    }, { timeout: 90000, intervals: [500, 1000] }).toBe('completed')
    const impl = run.node_executions.find((e) => e.node === 'impl')
    expect(impl.prompt_composed, 'the next agent received the answer').toContain('SQLite is enough for now')
    expect(run.node_executions.find((e) => e.node === 'ask').output_raw).toBe('approved: SQLite is enough for now')
    rid = null
  } finally {
    if (rid) await admin.post(`/api/runs/${rid}/stop`)
    await admin.dispose()
  }
})
