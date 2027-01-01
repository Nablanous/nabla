// D651 3단계 - 에이전트 하나에게 맡긴 위임 Task 는 요청 때 정한 자리에서만 돈다: 엔진이 그 담당을 돌릴 수 있으면 Chat 의 엔진 스레드(`Runs in Chat`), 아니면 Nabla 의
// 실행기(`Runs in Nabla` 와 까닭 한 줄). 시작 승인의 창 · Inbox 카드가 그 자리를 보이고, Tasks 상세는 엔진의 일에 `Open run` 대신 `Open in Chat` 을 세우며 Needs you 는
// Inbox 의 엔진 줄로 보낸다. 목록 · 상세 · 결정은 API 를 스텁하고(서버의 `start_view.runner` · 보드의 `links.thread_id` 는 백엔드가 짓는다 - 여기서는 그 꼴을 준다),
// 엔진의 라우트와 Chat 의 네이티브 런타임은 engineFixture.js 가 가짜로 답한다. 실제 엔진 · 모델 호출은 없다.
import { test, expect } from '@playwright/test'
import { readToken } from './auth.js'
import { stubAdoptAll } from './adoptAll.js'
import { engineSurface, engineViewsReady, runtimeCalls, stubEngineChat } from './engineFixture.js'
import { needRows, openInbox, openNeed, openTasks, pickTab, quietBotChats } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] } })

const HOUR = 3_600_000
const THREAD = '0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01'
const ENGINE_REASON = 'The chat engine runs this agent. You can watch the work and join in from Chat.'
const DOWN = "The chat engine isn't running, so Nabla could not reach it."
const ROSTER = [
  { id: 'claude', name: 'Claude Code', runtime: 'cli', engine: { model_id: 'claude-code' }, provenance: { source: 'harness-catalog' } },
  { id: 'kimi', name: 'Kimi', runtime: 'cli', engine: { model_id: 'kimi-cli' }, provenance: { source: 'harness-catalog' } },
]
const MODELS = [{ id: 'claude-code', interface: 'cli', available: true, submodels: ['claude-opus-5-5'], submodel_labels: { 'claude-opus-5-5': 'Opus 5.5' } }]
const stamp = (msAgo = 0) => new Date(Date.now() - msAgo).toISOString()
const ENGINE_ID = 'task_' + '1'.repeat(32)
const NABLA_ID = 'task_' + '2'.repeat(32)

function startTask(id, agent, over = {}) {
  return {
    id, connection: 'codex-desk', service: 'chatgpt', status: 'requested', start_approval: true, source: { kind: 'chat' },
    assignee: { agent_id: agent }, permission: 'edits', workspace_ref: 'nabla', workspace: null,
    brief: { task: `Fix the login redirect (${agent})`, context: '', completion_criteria: [] },
    approval: { state: 'pending' }, runs: [], expires_at: new Date(Date.now() + 23 * HOUR).toISOString(),
    created_at: stamp(id === ENGINE_ID ? 60_000 : 0), updated_at: stamp(), ...over,
  }
}

function startView(agent, name, runner, model = null) {
  return {
    target: { kind: 'agent', id: agent, name, specialized: false, base_name: null },
    nodes: [{ id: 'agent', agent_id: agent, agent_name: name, specialized: false, base_name: null, model, effort: null, permission: 'edits' }],
    requested: { model: null, effort: null }, workspace: 'nabla', requester: { connection: 'codex-desk', service: 'chatgpt', kind: 'local' },
    expires_at: new Date(Date.now() + 23 * HOUR).toISOString(), changed: false, runner,
  }
}

const ENGINE_TASK = startTask(ENGINE_ID, 'claude')
const NABLA_TASK = startTask(NABLA_ID, 'kimi')
const DETAILS = {
  [ENGINE_ID]: { ...ENGINE_TASK, permission_enforced: true, start_view: startView('claude', 'Claude Code', { kind: 'engine', reason: null }, 'claude-opus-5-5') },
  [NABLA_ID]: { ...NABLA_TASK, permission_enforced: true, start_view: startView('kimi', 'Kimi', { kind: 'nabla', reason: DOWN }) },
}

// 보드 - 엔진 스레드에서 사람을 기다리는 일 하나와 Nabla 의 실행기로 끝난 일 하나
function boardRow(ref, title, status, extra = {}) {
  return { ref, source: 'delegated', kind: 'personal', title, assignee: { kind: 'agent', id: 'claude', name: 'Claude Code' },
    requester: { kind: 'connection', id: 'codex-desk', name: 'codex-desk', service: 'chatgpt' }, status, updated_at: stamp(), started_at: stamp(HOUR),
    project: null, folder: { name: 'nabla' }, result: { available: false, kind: 'text', preview: '' }, runs: 1, live: status === 'waiting',
    team: null, scope: { kind: 'personal' }, phase: status === 'waiting' ? 'in_progress' : 'done', outcome: status === 'done' ? 'succeeded' : null,
    blocked: null, step: null, depends_on: [], last_actor: null, revision: 'a'.repeat(16), ...extra }
}
const ENGINE_ROW = boardRow(ENGINE_ID, 'Fix the login redirect', 'waiting', {
  waiting_on: 'permission', blocked: { reason: 'permission', needs: 'person' },
  links: { task_id: ENGINE_ID, chat_id: null, team_id: null, run_id: null, thread_id: THREAD },
})
const NABLA_ROW = boardRow(NABLA_ID, 'Rename the env helper', 'done', {
  assignee: { kind: 'agent', id: 'kimi', name: 'Kimi' }, result: { available: true, kind: 'text', preview: 'Renamed it.' },
  links: { task_id: NABLA_ID, chat_id: null, team_id: null, run_id: 'abc123def456' },
})
const TASK_BLOCK = (id, runner) => ({ id, permission: 'edits', connection: 'codex-desk', service: 'chatgpt', source: 'chat', conversation_ref: null,
  share_result: null, start_error: null, approval: { state: 'approved', by: 'human', at: stamp(), reason: null }, runner })
const BOARD_DETAILS = {
  [ENGINE_ID]: { ...ENGINE_ROW, steps: [], code: null, next_step: null, schema: 'nabla.task_board/1', generated_at: stamp(),
    history: [{ run_id: `run:thread:${THREAD}:ordinal:1`, kind: 'initial', status: 'waiting', raw_status: null, at: stamp(HOUR), title: null, live: true,
      thread_id: THREAD }],
    waiting: { on: 'permission', nodes: [], actions: [], where: 'engine', summary: 'The agent is waiting for you. Answer it in Inbox, or open the conversation in Chat.' },
    result: { available: false, text: '', truncated: false, artifacts: [], run_id: null, verified: null },
    retry: { available: false, run_id: null, reason: null },
    task: TASK_BLOCK(ENGINE_ID, { kind: 'engine', reason: null, model: 'claude-opus-5-5', effort: null, runtime_mode: 'auto-accept-edits',
      workspace_strategy: 'worktree' }) },
  [NABLA_ID]: { ...NABLA_ROW, steps: [], code: null, next_step: null, schema: 'nabla.task_board/1', generated_at: stamp(), waiting: null,
    history: [{ run_id: 'abc123def456', kind: 'initial', status: 'done', raw_status: 'completed', at: stamp(HOUR), title: null, live: false }],
    result: { available: true, text: 'Renamed it.', truncated: false, artifacts: [], run_id: 'abc123def456', verified: false },
    retry: { available: false, run_id: null, reason: null }, task: TASK_BLOCK(NABLA_ID, { kind: 'nabla', reason: DOWN }) },
}

/** 로그인(진짜) · 로스터 · 모델 · Inbox 의 빈 구역 · 시작 승인 목록과 상세 · 보드를 스텁한다. `tasks` 는 기다리는 시작 승인(없으면 빈 목록). */
async function stub(page, { tasks = [] } = {}) {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await stubAdoptAll(page)
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: ROSTER }))
  await page.route('**/api/registry/models', (route) => route.fulfill({ json: MODELS }))
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route('**/api/personal-agents', (route) => route.fulfill({ json: { personal_agents: [] } }))
  await page.route('**/api/engine/requests', (route) => route.fulfill({ json: { requests: [], watching: true } }))
  await page.route('**/api/tasks?*', (route) => {
    const from = new URL(route.request().url()).searchParams.get('source')
    const rows = from === 'run_request' ? [] : tasks
    return route.fulfill({ json: { tasks: rows, total: rows.length, run_requests: 0 } })
  })
  await page.route(/\/api\/tasks\/task_[0-9a-f]+$/, (route) => {
    const doc = DETAILS[new URL(route.request().url()).pathname.split('/').at(-1)]
    return route.fulfill(doc ? { json: doc } : { status: 404, json: { detail: 'Task not found' } })
  })
  await page.route(/\/api\/task-board(\?.*)?$/, (route) => route.fulfill({ json: { schema: 'nabla.task_board/1', items: [ENGINE_ROW, NABLA_ROW], total: 2,
    truncated: false, next_cursor: null, facets: { projects: [], teams: [], kinds: { personal: 2, team: 0 } } } }))
  await page.route(/\/api\/task-board\/task_[0-9a-f]+$/, (route) => {
    const doc = BOARD_DETAILS[new URL(route.request().url()).pathname.split('/').at(-1)]
    return route.fulfill(doc ? { json: doc } : { status: 404, json: { detail: 'Task not found' } })
  })
}

const windowOf = (page) => page.getByTestId('start-approval-window')
// 엔진이 없는 판(이 인스턴스의 상태)의 Tasks 는 전체 화면이다(D660 6 - 레일에 없어 팔레트로 연다). `scope` 는 그 화면이 선 자리(Chat 안의 Tasks 보기면 그 보기)다
const openTask = async (page, title, scope = page) => {
  if (scope === page) await openTasks(page)
  await scope.getByTestId('task-row').filter({ hasText: title }).getByRole('button').first().click()
  await expect(scope.getByTestId('task-detail')).toBeVisible()
}

test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test('the start approval says the task runs in Chat, and a task the engine cannot run says it runs in Nabla and why', async ({ page }) => {
  await stub(page, { tasks: [ENGINE_TASK, NABLA_TASK] })
  await page.goto('/')
  const win = windowOf(page)
  await expect(win).toBeVisible()
  await expect(win.getByTestId('start-agent')).toHaveText('Claude Code')                  // 오래된 것이 먼저 - 엔진에서 도는 일
  await expect(win.getByTestId('start-runner')).toHaveText('Runs in Chat')
  await expect(win.getByTestId('start-runner')).toHaveAttribute('data-runner', 'engine')
  await expect(win.getByTestId('start-runner-reason')).toHaveText(ENGINE_REASON)
  await expect(win.getByTestId('start-model')).toHaveText('Opus 5.5')                      // 엔진이 받을 모델
  await win.getByRole('button', { name: 'Decide later', exact: true }).click()
  await expect(win.getByTestId('start-agent')).toHaveText('Kimi')                         // 다음 차례 - 엔진이 돌리지 못하는 담당
  await expect(win.getByTestId('start-runner')).toHaveText('Runs in Nabla')
  await expect(win.getByTestId('start-runner-reason')).toHaveText(DOWN)
  await win.getByRole('button', { name: 'Decide later', exact: true }).click()
  await expect(win).toHaveCount(0)
  await openInbox(page)
  await expect(needRows(page, 'start')).toHaveCount(2)
  const card = page.getByTestId('start-approval-card')
  await openNeed(page, `start:${NABLA_ID}`)
  await expect(card.getByTestId('start-agent')).toHaveText('Kimi')
  await expect(card.getByTestId('start-runner')).toHaveText('Runs in Nabla')
  await expect(card.getByTestId('start-runner')).toHaveAttribute('data-runner', 'nabla')
  await expect(card.getByTestId('start-runner-reason')).toHaveText(DOWN)                  // 엔진이 돌리지 못한 까닭은 서버의 한 문장이다
  await openNeed(page, `start:${ENGINE_ID}`)
  await expect(card.getByTestId('start-runner')).toHaveText('Runs in Chat')
})

test('an engine task waiting for you says it runs in Chat, has no Runs link and sends Needs you to the Inbox', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await openTask(page, 'Fix the login redirect')
  const detail = page.getByTestId('task-detail')
  await expect(detail.getByTestId('task-detail-runner')).toContainText('Chat')
  await expect(detail.getByTestId('task-detail-runner')).toHaveAttribute('data-runner', 'engine')
  await expect(detail.getByTestId('task-detail-runner-reason')).toHaveText(ENGINE_REASON)
  await expect(detail.getByTestId('task-needs-you-summary')).toHaveText('The agent is waiting for you. Answer it in Inbox, or open the conversation in Chat.')
  const row = detail.getByTestId('task-history-row')
  await expect(row).toHaveAttribute('data-thread-id', THREAD)
  await expect(row.getByRole('button', { name: 'Open run' })).toHaveCount(0)              // 엔진의 일은 Nabla 의 run 이 아니다
  await detail.getByTestId('task-needs-you-go').click()
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
})

test('a task Nabla ran keeps its Runs link and says why it did not run in Chat', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await openTask(page, 'Rename the env helper')
  const detail = page.getByTestId('task-detail')
  await expect(detail.getByTestId('task-detail-runner')).toContainText('Nabla')
  await expect(detail.getByTestId('task-detail-runner-reason')).toHaveText(DOWN)
  await expect(detail.getByTestId('task-open-in-chat')).toHaveCount(0)
  await expect(detail.getByTestId('task-history-row').getByRole('button', { name: 'Open run' })).toBeVisible()
})

// Open in Chat 은 Chat 칸의 입구 하나(`engineStatus.js` 의 `openInChat`)를 부른다 - 부탁을 놓고 Chat 으로 가면, 런타임이 선 뒤에 그 스레드를 런타임의 손잡이에 한 번
// 맡긴다(`openThread`, 계약 6절 「Native host API」). 로그인 주소는 스레드를 싣지 않는다. Chat 이 첫 탭이라 칸은 앱이 뜰 때 서므로, 엔진 가짜를 page.goto 앞에 건다.
test('Open in Chat on an engine task inside the Chat Tasks view hands its conversation to the runtime that already stands', async ({ page }) => {
  const calls = await stubEngineChat(page)
  await stub(page)
  await page.goto('/')
  await engineViewsReady(page)                                                                    // Chat 의 런타임이 섰다
  // 런타임이 서 있으면 Tasks 는 Chat 안의 런타임 페이지에 놓인 Nabla 화면이다(D660) - 일의 상세와 그 Open in Chat 이 그 안에 선다
  await pickTab(page, 'Tasks')
  const tasks = engineSurface(page, 'tasks')
  await openTask(page, 'Fix the login redirect', tasks)
  const open = tasks.getByTestId('task-open-in-chat')
  await expect(open).toHaveAttribute('data-thread-id', THREAD)
  await open.click()
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([THREAD])
  await expect(page.getByTestId('fake-runtime-chat')).toBeVisible()                               // 런타임이 Tasks 보기에서 그 스레드로 갔다
  expect(calls.embedBodies).toEqual([{}])                                                         // 선 런타임은 다시 로그인하지 않는다
})

test('a task the shell opens from elsewhere shows in the Chat Tasks view, which selects it once it stands', async ({ page }) => {
  await stubEngineChat(page)
  await stub(page)
  await page.goto('/')
  await engineViewsReady(page)
  // 다른 화면의 Open in Tasks 와 같은 사건이다(lib/taskBoardNav.js) - 셸이 런타임에 Tasks 페이지를 청하고, 그 페이지의 화면이 서면 그 일을 고른다
  await page.evaluate(async (ref) => (await import('/src/lib/taskBoardNav.js')).openTaskDetail(ref), ENGINE_ID)
  await expect.poll(() => runtimeCalls(page, 'openView')).toEqual(['tasks'])
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('task-detail')).toHaveCount(1)                                    // 옛 전체 화면이 아니다 - 상세는 Chat 안의 Tasks 보기 하나에 선다
  await expect(engineSurface(page, 'tasks').getByTestId('task-detail')).toHaveAttribute('data-ref', ENGINE_ID)
})

test('Open in Chat on an engine task before the runtime stands hands that conversation over once it signs in', async ({ page }) => {
  let release = null
  const holdStatus = new Promise((resolve) => { release = resolve })                              // 엔진 상태를 읽는 중 - 런타임은 아직 서지 않았다
  const calls = await stubEngineChat(page, { holdStatus })
  await stub(page)
  await page.goto('/')
  await openTask(page, 'Fix the login redirect')
  await page.getByTestId('task-open-in-chat').click()
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await page.waitForTimeout(300)
  expect(await runtimeCalls(page, 'openThread')).toEqual([])                                     // 서기 전에는 맡기지 않는다
  release()
  await engineViewsReady(page)
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([THREAD])
  expect(calls.embedBodies).toEqual([{}])                                                         // 로그인 주소는 스레드를 싣지 않는다
  await page.waitForTimeout(300)
  expect(await runtimeCalls(page, 'openThread')).toEqual([THREAD])                                // 한 번만 맡긴다
})
