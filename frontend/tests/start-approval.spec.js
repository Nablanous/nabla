// 시작 승인 - 바깥(봇 · ChatGPT · Claude 의 Nabla MCP)에서 시작한 코딩 일과 personal 봇의 팀 실행 요청은 사람이 "Start this task with these settings?" 에
// Approve 를 눌러야만 돈다. 앱 어느 탭에서든 창이 서고(Inbox 가 보이는 동안은 기다린다), Inbox 에는 `Tasks to approve` 카드가, Del 의 handoff 카드에는 같은 조건 블록이 선다.
//
// 목록 · 상세 · 결정은 API 를 스텁한다(서버의 `start_view` 는 백엔드가 따로 짓는다 - 여기서는 그 계약의 꼴을 준다). 로스터 · 모델 카탈로그도 스텁이라 이름이 고정이다.
// 그림(창 라이트 · 다크, Inbox 카드, handoff 카드)은 켤 때만 찍는다: NABLA_START_APPROVAL_SHOTS=<출력 폴더>.
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { readToken } from './auth.js'
import { stubAdoptAll } from './adoptAll.js'
import { AGENT, DS_AGENT, fixture, stubOwnerName } from './chatFixture.js'
import { openInbox, pickTab, quietBotChats } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] } })

const SHOTS = process.env.NABLA_START_APPROVAL_SHOTS || ''
const HOUR = 3_600_000
const ROSTER = [
  { id: 'claude', name: 'Claude Code', runtime: 'cli', engine: { model_id: 'claude-code' }, provenance: { source: 'harness-catalog' } },
  { id: 'web-developer', name: 'Web Developer', runtime: 'cli', engine: { model_id: 'claude-code' }, provenance: { source: 'form', made_as: 'custom' } },
  { id: 'codex', name: 'Codex', runtime: 'cli', engine: { model_id: 'codex-cli' }, provenance: { source: 'harness-catalog' } },
]
const MODELS = [{ id: 'claude-code', interface: 'cli', available: true, submodels: ['claude-opus-5-6'], submodel_labels: { 'claude-opus-5-6': 'Opus 5.6' } }]
const TASK_TEXT = 'Add a dark-mode toggle to the settings page and run the tests'

const stamp = (msAgo = 0) => new Date(Date.now() - msAgo).toISOString()

function startTask(over = {}) {
  return {
    id: 'task_' + '1'.repeat(32), connection: 'codex-desk', service: 'chatgpt', status: 'requested', start_approval: true, source: { kind: 'chat' },
    assignee: { agent_id: 'web-developer' }, permission: 'edits', workspace_ref: 'web-app', workspace: null,
    brief: { task: TASK_TEXT, context: 'From the design review', completion_criteria: ['The tests pass'] },
    approval: { state: 'pending' }, runs: [], expires_at: new Date(Date.now() + 23.5 * HOUR).toISOString(),
    created_at: stamp(), updated_at: stamp(), ...over,
  }
}

function agentView(over = {}) {
  return {
    target: { kind: 'agent', id: 'web-developer', name: 'Web Developer' },
    nodes: [{ id: 'solo', agent_id: 'web-developer', agent_name: 'Web Developer', specialized: true, base_name: 'Claude Code',
      model: 'claude-opus-5-6', effort: 'max', permission: 'edits' }],
    requested: { model: 'claude-opus-5-6', effort: 'max' }, workspace: 'web-app',
    requester: { connection: 'codex-desk', service: 'chatgpt', kind: 'local' }, expires_at: new Date(Date.now() + 23.5 * HOUR).toISOString(),
    ...over,
  }
}

function runRequest(over = {}) {
  return {
    id: 'task_' + '2'.repeat(32), connection: 'grok-bot-test', service: 'grok-bot', status: 'requested', source: { kind: 'run_request' },
    assignee: { team_id: 'grok-leads-reviewer' }, permission: 'plan', workspace_ref: null, workspace: null,
    brief: { task: 'Check the leads', context: '', completion_criteria: [] }, approval: { state: 'pending' }, runs: [], share_result: true,
    expires_at: new Date(Date.now() + 20 * HOUR).toISOString(), created_at: stamp(120_000), updated_at: stamp(120_000), ...over,
  }
}

function runRequestDetail(task, { changed = false } = {}) {
  return {
    ...task, unenforced_nodes: [],
    run_request_view: { team_id: 'grok-leads-reviewer', team_changed: changed, team_name: 'Grok leads reviewer', expires_at: task.expires_at,
      nodes: [{ id: 'reviewer', kind: 'agent', agent: 'codex', pool: [], permission: 'plan', declared: 'plan', role: 'Reviewer',
        role_prompt: 'Review the leads and report duplicates.', role_prompt_truncated: false }] },
    start_view: { target: { kind: 'team', id: 'grok-leads-reviewer', name: 'Grok leads reviewer' },
      nodes: [{ id: 'reviewer', agent_id: 'codex', agent_name: 'Codex', specialized: false, base_name: null, model: null, effort: 'high', permission: 'plan' }],
      requested: { model: null, effort: null }, workspace: null, requester: { connection: 'grok-bot-test', service: 'grok-bot', kind: 'personal' },
      expires_at: task.expires_at },
  }
}

const detailOf = (task, view = agentView()) => ({ ...task, permission_enforced: true, ...(view ? { start_view: view } : {}) })

/** 목록(`state.tasks`) · 상세(`state.details`) · 결정을 스텁한다. 결정의 본문은 `calls` 에 쌓이고, 받아들인 결정은 그 Task 를 닫는다. */
async function stub(page, state) {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await stubAdoptAll(page)
  await page.route('**/api/registry/roster', (route) => route.fulfill({ json: ROSTER }))
  await page.route('**/api/registry/models', (route) => route.fulfill({ json: MODELS }))
  await page.route('**/api/inbox/reports?*', (route) => route.fulfill({ json: { reports: [], total: 0 } }))
  await page.route('**/api/personal-agents', (route) => route.fulfill({ json: { personal_agents: [] } }))
  await page.route('**/api/tasks?*', (route) => {
    const params = new URL(route.request().url()).searchParams
    const want = params.get('status')
    const from = params.get('source')
    const rows = state.tasks.filter((t) => (!want || t.status === want) && (!from || (t.source?.kind ?? 'chat') === from))
    const runs = rows.filter((t) => t.source?.kind === 'run_request').length
    return route.fulfill({ json: { tasks: rows.slice(0, Number(params.get('limit')) || 50), total: rows.length, run_requests: runs } })
  })
  const calls = { approve: [], reject: [] }
  await page.route(/\/api\/tasks\/task_[0-9a-f]+(\/(approve|reject))?$/, (route) => {
    const parts = new URL(route.request().url()).pathname.split('/')
    const verb = parts.at(-1)
    if (verb === 'approve' || verb === 'reject') {
      const id = parts.at(-2)
      calls[verb].push({ id, body: route.request().postDataJSON() })
      if (state.refuse) return route.fulfill(state.refuse)
      const task = state.tasks.find((t) => t.id === id)
      Object.assign(task, { status: verb === 'approve' ? 'running' : 'rejected', updated_at: stamp(),
        approval: { state: verb === 'approve' ? 'approved' : 'rejected', by: 'human' } })
      return route.fulfill({ json: task })
    }
    state.detailReads = (state.detailReads || 0) + 1
    const doc = state.details[verb]
    return route.fulfill(doc ? { json: doc } : { status: 404, json: { detail: 'Task not found' } })
  })
  return calls
}

const windowOf = (page) => page.getByTestId('start-approval-window')
const button = (scope, name) => scope.getByRole('button', { name, exact: true })

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 Bot chats 구역과 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test('a remote MCP task shows its app and delegation before a person approves', async ({ page }) => {
  const task = startTask({ source: { kind: 'remote_mcp', app: 'client.example.test', client: 'registration', delegation: 'abc123' } })
  const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
  await stub(page, state)
  await page.goto('/')
  await expect(windowOf(page).getByTestId('start-requester')).toHaveText('Remote MCP · client.example.test · app registration · link abc123')
  expect(state.tasks).toHaveLength(1)
})

test('a waiting start approval opens the window with the agent, its base, model, effort, permission, folder and requester', async ({ page }) => {
  await page.clock.install()
  await page.clock.pauseAt(new Date())                                                 // 1초 잠금이 단언보다 먼저 풀리지 않게 시계를 멈춘다
  const task = startTask()
  const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
  const calls = await stub(page, state)
  await page.goto('/')
  const win = windowOf(page)
  await expect(win).toBeVisible()
  await expect(win.getByRole('heading', { name: 'Start this task with these settings?' })).toBeVisible()
  await expect(win.getByTestId('start-agent')).toHaveText('Web Developer')
  await expect(win.getByTestId('start-based-on')).toHaveText('Based on Claude Code')
  await expect(win.getByTestId('start-model')).toHaveText('Opus 5.6')
  await expect(win.getByTestId('start-effort')).toHaveText('Max')
  await expect(win.getByTestId('start-asked-model')).toHaveCount(0)                    // 청한 그대로 돈다
  await expect(win.getByTestId('start-permission')).toHaveText('Can edit files')
  await expect(win.getByTestId('start-folder')).toHaveText('web-app')
  await expect(win.getByTestId('start-requester')).toHaveText('codex-desk · ChatGPT')
  await expect(win.getByTestId('start-approval-task')).toHaveText(TASK_TEXT)
  await expect(win.getByTestId('start-approval-expiry')).toHaveText(/^Expires in 23 h (29|30) min$/)
  await expect(win.getByTestId('start-approval-position')).toHaveCount(0)              // 하나뿐이면 차례를 말하지 않는다
  // 저절로 선 창은 곧바로 승인을 받지 않는다 - 마침 누르던 자리에 서도 승인이 눌리지 않게 잠깐 잠근다
  await expect(button(win, 'Approve')).toBeDisabled()
  await page.clock.runFor(1100)
  await expect(button(win, 'Approve')).toBeEnabled()
  await expect(button(win, 'Reject')).toBeEnabled()
  expect(calls.approve).toEqual([])
})

test('a model or effort Nabla does not pass reads CLI default, and what the requester asked for stays beside it', async ({ page }) => {
  const task = startTask()
  const view = agentView({ nodes: [{ ...agentView().nodes[0], model: null, effort: null, specialized: false, base_name: null }] })
  await stub(page, { tasks: [task], details: { [task.id]: detailOf(task, view) } })
  await page.goto('/')
  const win = windowOf(page)
  await expect(win.getByTestId('start-model')).toHaveText('CLI default')
  await expect(win.getByTestId('start-asked-model')).toHaveText('Asked for Opus 5.6')
  await expect(win.getByTestId('start-effort')).toHaveText('CLI default')
  await expect(win.getByTestId('start-asked-effort')).toHaveText('Asked for Max')
  await expect(win.getByTestId('start-based-on')).toHaveCount(0)
})

test('Approve posts once with an empty body and the window closes with the task', async ({ page }) => {
  const task = startTask()
  const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
  const calls = await stub(page, state)
  await page.goto('/')
  const win = windowOf(page)
  await button(win, 'Approve').click()
  await expect(win).toHaveCount(0)
  expect(calls.approve).toEqual([{ id: task.id, body: {} }])
  expect(calls.reject).toEqual([])
})

// 보드 줄의 revision(D609 A안) - 상세가 실은 값을 결정의 `base_revision` 으로 돌려보낸다. 서버가 "그 뒤에 바뀌었다"(409 + `revision`)면 창은 상세를 다시 읽고
// 그렇게 말하며, 다시 누르면 새 값을 싣는다. 상세에 값이 없으면(옛 서버) 아무것도 싣지 않는다
const REV = 'a'.repeat(16)
const withRev = (doc, revision = REV) => ({ ...doc, board: { ...(doc.board || {}), revision } })

test('Approve and Reject carry the revision the detail showed', async ({ page }) => {
  const one = startTask()
  const two = startTask({ id: 'task_' + '2'.repeat(32), created_at: stamp(1000) })
  const calls = await stub(page, { tasks: [one, two], details: { [one.id]: withRev(detailOf(one)), [two.id]: withRev(detailOf(two), 'b'.repeat(16)) } })
  await page.goto('/')
  const win = windowOf(page)
  await button(win, 'Approve').click()
  await expect.poll(() => calls.approve.length).toBe(1)
  await win.getByLabel('Reason for rejecting').fill('Later')
  await button(win, 'Reject').click()
  await expect(win).toHaveCount(0)
  expect([...calls.approve, ...calls.reject].map((c) => c.body)).toEqual([{ base_revision: 'b'.repeat(16) }, { comment: 'Later', base_revision: REV }])
})

test('a task that changed since it was opened is reloaded and says so, and the next try carries the new revision', async ({ page }) => {
  const task = startTask()
  const state = { tasks: [task], details: { [task.id]: withRev(detailOf(task)) },
                  refuse: { status: 409, json: { detail: 'This task changed since you opened it. Reload it and try again.', revision: 'c'.repeat(16) } } }
  const calls = await stub(page, state)
  await page.goto('/')
  const win = windowOf(page)
  await expect(button(win, 'Approve')).toBeEnabled()
  const reads = state.detailReads
  state.details[task.id] = withRev(detailOf(task), 'c'.repeat(16))                       // 서버의 지금 줄
  await button(win, 'Approve').click()
  await expect(win.getByTestId('start-approval-error')).toHaveText("This request changed since you opened it. It has been reloaded, so check it and try again.")
  await expect.poll(() => state.detailReads).toBeGreaterThan(reads)                       // 기다리지 않고 곧바로 다시 읽는다
  delete state.refuse
  await expect(button(win, 'Approve')).toBeEnabled()
  await button(win, 'Approve').click()
  await expect(win).toHaveCount(0)
  expect(calls.approve.map((c) => c.body)).toEqual([{ base_revision: REV }, { base_revision: 'c'.repeat(16) }])
})

test('other refusals keep their own words and a detail without a revision sends none', async ({ page }) => {
  const task = startTask()
  const state = { tasks: [task], details: { [task.id]: detailOf(task) },
                  refuse: { status: 409, json: { detail: 'This task is not waiting for approval' } } }
  const calls = await stub(page, state)
  await page.goto('/')
  const win = windowOf(page)
  await button(win, 'Approve').click()
  await expect(win.getByTestId('start-approval-error')).toContainText("Couldn't start this task")
  await expect(win.getByTestId('start-approval-error')).not.toContainText('It has been reloaded')
  expect(calls.approve.map((c) => c.body)).toEqual([{}])
})

test('Reject waits for the first detail read, and an unsettled revision posts nothing and reloads', async ({ page }) => {
  const task = startTask()
  let release = () => {}
  const held = new Promise((resolve) => { release = resolve })
  const state = { tasks: [task], details: { [task.id]: { ...detailOf(task), board: { revision: null } } } }
  const calls = await stub(page, state)
  await page.route(`**/api/tasks/${task.id}`, async (route) => { await held; return route.fallback() })   // 첫 상세 읽기를 붙잡는다
  await page.goto('/')
  const win = windowOf(page)
  await expect(button(win, 'Reject')).toBeDisabled()                      // 본 판의 revision 없이 결정하지 않는다
  release()
  await expect(button(win, 'Reject')).toBeEnabled()
  const reads = state.detailReads
  await button(win, 'Reject').click()
  await expect(win.getByTestId('start-approval-error')).toHaveText("This request changed since you opened it. It has been reloaded, so check it and try again.")
  await expect.poll(() => state.detailReads).toBeGreaterThan(reads)
  expect(calls.reject).toEqual([])
})

test('Reject posts the typed reason and nothing starts', async ({ page }) => {
  const task = startTask()
  const calls = await stub(page, { tasks: [task], details: { [task.id]: detailOf(task) } })
  await page.goto('/')
  const win = windowOf(page)
  await win.getByLabel('Reason for rejecting').fill('  Not this week  ')
  await button(win, 'Reject').click()
  await expect(win).toHaveCount(0)
  expect(calls.reject).toEqual([{ id: task.id, body: { comment: 'Not this week' } }])
  expect(calls.approve).toEqual([])
})

test('Decide later hides the window until the task changes, and the task waits in the Inbox as a card', async ({ page }) => {
  await page.clock.install()
  const task = startTask()
  const state = { tasks: [task], details: { [task.id]: detailOf(task) } }
  const calls = await stub(page, state)
  await page.goto('/')
  const win = windowOf(page)
  await button(win, 'Decide later').click()
  await expect(win).toHaveCount(0)
  await page.clock.runFor(3100)                                                        // 다음 읽기에도 같은 Task 면 다시 서지 않는다
  await expect(win).toHaveCount(0)
  await openInbox(page)
  const section = page.getByTestId('inbox-start-approvals')
  await expect(section).toContainText('Tasks to approve 1')
  const card = section.getByTestId('start-approval-card')
  await expect(card.getByTestId('start-agent')).toHaveText('Web Developer')
  await expect(card.getByTestId('start-based-on')).toHaveText('Based on Claude Code')
  await expect(page.getByTestId('inbox-task')).toHaveCount(0)                           // 같은 Task 가 아래 일반 목록에 다시 그려지지 않는다
  await page.getByRole('button', { name: 'Chat', exact: true }).click()
  await page.clock.runFor(3100)
  await expect(win).toHaveCount(0)
  // Task 가 바뀌면(서버가 고쳐 적었다) 다음 공용 읽기에서 다시 묻는다. 바꾸기 직전에 떠난 읽기가 부하로 늦게 돌아오면 그 주기는 옛 줄을 들고 끝나고
  // 다음 읽기는 그 뒤 3초다 - 시계를 한 번 밀어서는 닿지 않으므로 창이 설 때까지 1초씩 민다(읽기 주기의 위상에 기대지 않는다)
  task.updated_at = stamp()
  state.details[task.id] = detailOf(task)
  await expect.poll(async () => { await page.clock.runFor(1000); return win.count() }, { timeout: 15_000 }).toBe(1)
  await expect(win).toBeVisible()
  expect(calls.approve).toEqual([])
})

test('the window waits while the Inbox is open and stands up as soon as you leave it', async ({ page }) => {
  const state = { tasks: [], details: {} }
  await stub(page, state)
  await page.goto('/')
  await openInbox(page)
  const task = startTask()
  state.tasks.push(task)
  state.details[task.id] = detailOf(task)
  await expect(page.getByTestId('start-approval-card')).toBeVisible()                  // 다음 공용 읽기(3초)가 새 요청을 가져온다
  await expect(windowOf(page)).toHaveCount(0)                                           // 같은 카드가 있는 Inbox 를 창이 가리지 않는다
  await page.getByRole('button', { name: 'Chat', exact: true }).click()
  await expect(windowOf(page)).toBeVisible()
})

test('the window does not wait for a full-screen Inbox that failed to load its code', async ({ page }) => {
  const state = { tasks: [], details: {} }
  await stub(page, state)
  await page.route('**/src/tabs/Inbox.jsx*', (route) => route.abort('failed'))
  await page.goto('/')
  await pickTab(page, 'Inbox')
  await expect(page.getByText("Couldn't show Inbox")).toBeVisible()
  const task = startTask()
  state.tasks.push(task)
  state.details[task.id] = detailOf(task)
  await expect(windowOf(page)).toBeVisible()
})

test('the window stands up while Settings covers the Inbox', async ({ page }) => {
  const state = { tasks: [], details: {} }
  await stub(page, state)
  await page.goto('/')
  await openInbox(page)
  await page.keyboard.press('ControlOrMeta+,')
  await expect(page.getByTestId('settings')).toBeVisible()
  const task = startTask()
  state.tasks.push(task)
  state.details[task.id] = detailOf(task)
  await expect(windowOf(page)).toBeVisible()
})

// 승인 창의 차례(개수 읽기)와 Inbox 의 실행 요청 목록(목록 읽기)은 서로 다른 읽기다 - 목록이 늦는 동안 새 요청의 카드는 화면에 없으므로 창이 선다
test('a run request the full-screen Inbox has not listed yet opens the window until its card is on screen', async ({ page }) => {
  const state = { tasks: [], details: {} }
  await stub(page, state)
  let held = false
  let release
  const gate = new Promise((resolve) => { release = resolve })
  await page.route((url) => url.pathname === '/api/tasks' && url.searchParams.get('source') === 'run_request', async (route) => {
    if (held) await gate
    return route.fallback()
  })
  await page.goto('/')
  await openInbox(page)
  await expect(page.getByTestId('inbox-loading')).toHaveCount(0)
  const old = startTask()
  state.tasks.push(old)
  state.details[old.id] = detailOf(old)
  await expect(page.getByTestId('start-approval-card')).toBeVisible()
  await expect(windowOf(page)).toHaveCount(0)
  held = true
  const task = runRequest()
  state.tasks.push(task)
  state.details[task.id] = runRequestDetail(task)
  // 이미 카드가 선 일은 건너뛰고, 카드가 없는 새 요청만 묻는다
  await expect(windowOf(page)).toBeVisible()
  await expect(windowOf(page).getByTestId('start-approval-position')).toHaveCount(0)
  await expect(page.getByTestId('inbox-run-requests')).toHaveCount(0)
  release()
  await expect(page.getByTestId('inbox-run-requests')).toBeVisible()
  await expect(windowOf(page)).toHaveCount(0)
})

test('the Inbox card decides like the window', async ({ page }) => {
  const task = startTask()
  const calls = await stub(page, { tasks: [task], details: { [task.id]: detailOf(task) } })
  await page.goto('/')
  await button(windowOf(page), 'Decide later').click()
  await openInbox(page)
  const card = page.getByTestId('start-approval-card')
  await expect(card.getByTestId('start-model')).toHaveText('Opus 5.6')
  await button(card, 'Approve').click()
  await expect(page.getByTestId('inbox-start-approvals')).toHaveCount(0)
  await expect(windowOf(page)).toHaveCount(0)
  expect(calls.approve).toEqual([{ id: task.id, body: {} }])
})

test('a task waiting for its paid-API cost approval shows the note, keeps Approve off and still lets you reject', async ({ page }) => {
  await page.clock.install()
  await page.clock.pauseAt(new Date())
  const task = startTask({ cost: { state: 'needs_cost_approval', approval_id: 'spa_' + 'c'.repeat(32) } })
  const calls = await stub(page, { tasks: [task], details: { [task.id]: detailOf(task) } })
  await page.goto('/')
  const win = windowOf(page)
  await expect(win.getByTestId('start-approval-cost-wait')).toHaveText(
    'Approve its cost under Cost approvals to start it.')       // 비용 승인 하나가 시작 승인을 겸한다(D551)
  await page.clock.runFor(1100)
  await expect(button(win, 'Approve')).toBeDisabled()
  await button(win, 'Reject').click()
  await expect(win).toHaveCount(0)
  expect(calls.reject).toHaveLength(1)
  expect(calls.approve).toEqual([])
})

test('settings the server could not describe keep Approve off and say so, and Reject still works', async ({ page }) => {
  await page.clock.install()
  await page.clock.pauseAt(new Date())
  const task = startTask()
  const calls = await stub(page, { tasks: [task], details: { [task.id]: detailOf(task, null) } })
  await page.goto('/')
  const win = windowOf(page)
  await expect(win.getByTestId('start-approval-unreadable')).toHaveText("Couldn't read this task's settings.")
  await expect(win.getByTestId('start-conditions')).toHaveCount(0)
  await page.clock.runFor(1100)
  await expect(button(win, 'Approve')).toBeDisabled()
  await button(win, 'Reject').click()
  await expect.poll(() => calls.reject.length).toBe(1)
})

test('settings that changed after the request keep Approve off and say so, and Reject still works', async ({ page }) => {
  await page.clock.install()
  await page.clock.pauseAt(new Date())
  const task = startTask()
  const calls = await stub(page, { tasks: [task], details: { [task.id]: detailOf(task, agentView({ changed: true })) } })
  await page.goto('/')
  const win = windowOf(page)
  await expect(win.getByTestId('start-approval-changed')).toHaveText("The settings changed after this request, so it can't be approved.")
  await page.clock.runFor(1100)
  await expect(button(win, 'Approve')).toBeDisabled()
  await button(win, 'Reject').click()
  await expect.poll(() => calls.reject.length).toBe(1)
  expect(calls.approve).toEqual([])
})

test('run requests and start approvals share one queue, oldest first, and a run request sends the share choice', async ({ page }) => {
  const request = runRequest()
  const start = startTask()
  const state = { tasks: [start, request], details: { [request.id]: runRequestDetail(request), [start.id]: detailOf(start) } }
  const calls = await stub(page, state)
  await page.goto('/')
  const win = windowOf(page)
  await expect(win.getByTestId('start-approval-position')).toHaveText('1 of 2')
  await expect(win.getByTestId('start-team')).toHaveText('Grok leads reviewer')       // 오래된 실행 요청이 먼저다
  const node = win.getByTestId('start-node')
  await expect(node).toHaveCount(1)
  await expect(node).toContainText('Reviewer')
  await expect(node).toContainText('Codex')
  await expect(node).toContainText('CLI default')
  await expect(node).toContainText('High')
  await expect(node).toContainText('Read-only')
  await expect(win.getByTestId('start-requester')).toHaveText('grok-bot-test · Grok Bot')
  await win.getByText('Role instructions · Reviewer').click()
  await expect(win.getByTestId('start-approval-role')).toContainText('Review the leads and report duplicates.')
  const share = win.getByTestId('start-approval-share')
  await expect(share).toBeChecked()
  await expect(win).toContainText('Share the result summary with Grok Bot')
  await share.uncheck()
  await button(win, 'Approve').click()
  await expect(win.getByTestId('start-agent')).toHaveText('Web Developer')               // 다음 차례 - 남은 것이 하나라 차례를 말하지 않는다
  await expect(win.getByTestId('start-approval-position')).toHaveCount(0)
  await expect(win.getByTestId('start-approval-share')).toHaveCount(0)                 // 결과 공유는 실행 요청만 고른다
  await button(win, 'Approve').click()
  await expect(win).toHaveCount(0)
  expect(calls.approve).toEqual([{ id: request.id, body: { share_result: false } }, { id: start.id, body: {} }])
})

test('a team changed after the request keeps Approve off in the window and Reject still works', async ({ page }) => {
  await page.clock.install()
  await page.clock.pauseAt(new Date())
  const request = runRequest()
  const calls = await stub(page, { tasks: [request], details: { [request.id]: runRequestDetail(request, { changed: true }) } })
  await page.goto('/')
  const win = windowOf(page)
  await expect(win.getByTestId('start-approval-stale')).toHaveText("The team changed after this request, so it can't be approved.")
  await page.clock.runFor(1100)
  await expect(button(win, 'Approve')).toBeDisabled()
  await button(win, 'Reject').click()
  await expect.poll(() => calls.reject.length).toBe(1)
  expect(calls.approve).toEqual([])
})

// Del 의 handoff 카드 - 대화에서 난 기록 하나를 스텁하고 Inbox 의 Handoffs 구역에서 연다(D654 - 옛 자리는 Chat 의 그 턴 아래). 로스터의 chips-agent 는
// Claude Code 기반의 특화 에이전트다. 폴더는 요청자의 제안(`cwd`)이다 - 대화의 작업 폴더를 빌리던 Chat 의 카드는 걷었다.
const CHAT = 'chips-session-1'
const BASE = { id: 'claude', name: 'Claude Code', runtime: 'cli', engine: { model_id: 'claude-code' }, provenance: { source: 'harness-catalog' } }

function handoff(extra = {}) {
  return {
    schema: 1, id: 'hof_' + 'a'.repeat(32), requested_by: 'agent:del', origin: { kind: 'chat', chat_id: CHAT }, target: 'chips-agent',
    task: TASK_TEXT, task_kind: 'coding', reason: 'It has the best coding results on this PC', cwd: null, permission_mode: 'default',
    route: {}, state: 'pending', created_at: '2026-10-28T09:00:00Z', expires_at: '2099-01-01T00:00:00Z', updated_at: '2026-10-28T09:00:00Z', ...extra,
  }
}

async function handoffTurn(page) {
  await page.request.post('/api/auth/login', { data: { token: readToken() } })
  await fixture(page, { roster: [AGENT, DS_AGENT, BASE] })
  const state = { row: handoff({ cwd: 'C:/work/demo-repo' }) }
  await page.route(/\/api\/agent-handoffs(?:[/?]|$)/, (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/agent-handoffs') {
      return route.fulfill({ json: { handoffs: [state.row] } })                     // Inbox 는 출처를 가리지 않고 읽는다(D654)
    }
    if (req.method() === 'POST' && url.pathname.endsWith('/cancel')) {
      state.row = { ...state.row, state: 'cancelled' }
      return route.fulfill({ json: state.row })
    }
    return route.fulfill({ status: 404, json: { detail: 'not in this fixture' } })
  })
  await page.goto('/')
  await openInbox(page)
  const card = page.getByTestId('inbox-handoffs').getByTestId('handoff-card')
  await expect(card).toBeVisible()
  return card
}

test("Del's handoff card shows the same start conditions while it waits, and keeps its folder and approval rows", async ({ page }) => {
  const card = await handoffTurn(page)
  await expect(card.getByTestId('handoff-card-conditions-title')).toHaveText('Start this task with these settings?')
  await expect(card.getByTestId('start-agent')).toHaveText('Chips Agent')
  await expect(card.getByTestId('start-based-on')).toHaveText('Based on Claude Code')
  await expect(card.getByTestId('start-model')).toHaveText('CLI default')
  await expect(card.getByTestId('start-effort')).toHaveText('CLI default')
  await expect(card.getByTestId('start-permission')).toHaveCount(0)                    // 권한 대신 그 CLI 의 승인 줄이 선다
  await expect(card.getByTestId('handoff-card-folder')).toHaveText('C:/work/demo-repo')
  await expect(card.getByTestId('handoff-card-folder-change')).toBeVisible()
  await expect(card.getByTestId('handoff-card-mode')).toHaveText("The agent's own approval settings")
  await card.getByTestId('handoff-card-cancel').click()
  await expect(card).toHaveAttribute('data-stage', 'cancelled')
  await expect(card.getByTestId('handoff-card-conditions-title')).toHaveCount(0)        // 결정한 뒤에는 묻지 않는다
  await expect(card.getByTestId('start-conditions')).toHaveCount(0)
  await expect(card.getByTestId('handoff-card-folder')).toBeVisible()
})

// ── 그림(켤 때만) ────────────────────────────────────────────────────────────────────────────────────

async function theme(page, value) {
  await page.addInitScript((v) => { try { localStorage.setItem('nabla.theme', v) } catch { /* 막힌 저장소 */ } }, value)
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    return route.fulfill({ response, json: { ...(await response.json()), theme: value } })
  })
}

test.describe('screenshots', () => {
  test.skip(!SHOTS, 'Opt-in: set NABLA_START_APPROVAL_SHOTS to an output folder')
  test.use({ reducedMotion: 'reduce', viewport: { width: 1280, height: 860 } })

  for (const value of ['light', 'dark']) {
    test(`the approval window (${value})`, async ({ page }) => {
      mkdirSync(SHOTS, { recursive: true })
      await page.clock.install()
      const task = startTask({ created_at: stamp(300_000), updated_at: stamp(300_000) })
      const request = runRequest({ created_at: stamp(), updated_at: stamp() })
      await stub(page, { tasks: [task, request], details: { [task.id]: detailOf(task), [request.id]: runRequestDetail(request) } })
      await stubOwnerName(page)
      await theme(page, value)
      await page.goto('/')
      const win = windowOf(page)
      await expect(page.locator('html')).toHaveAttribute('data-theme', value)
      await expect(win.getByTestId('start-agent')).toHaveText('Web Developer')
      await expect(win.getByTestId('start-model')).toHaveText('Opus 5.6')                // 로스터 · 카탈로그가 온 뒤의 이름
      await page.clock.runFor(1100)
      await expect(button(win, 'Approve')).toBeEnabled()
      await page.mouse.move(0, 0)
      await page.screenshot({ path: join(SHOTS, `start-approval-window-${value}.png`), animations: 'disabled' })
      await win.screenshot({ path: join(SHOTS, `start-approval-window-${value}-dialog.png`), animations: 'disabled' })
    })
  }

  test('the Inbox card and the run request node table', async ({ page }) => {
    mkdirSync(SHOTS, { recursive: true })
    const task = startTask()
    const request = runRequest()
    await stub(page, { tasks: [task, request], details: { [task.id]: detailOf(task), [request.id]: runRequestDetail(request) } })
    await stubOwnerName(page)
    await theme(page, 'light')
    await page.goto('/')
    for (let n = 0; n < 2; n += 1) await button(windowOf(page), 'Decide later').click()
    await openInbox(page)
    const card = page.getByTestId('start-approval-card')
    await expect(card.getByTestId('start-model')).toHaveText('Opus 5.6')
    await expect(button(card, 'Approve')).toBeEnabled()
    await expect(page.getByTestId('run-request-model')).toHaveText('CLI default')
    await page.mouse.move(0, 0)
    await card.screenshot({ path: join(SHOTS, 'inbox-start-approval-card.png'), animations: 'disabled' })
    await page.getByTestId('run-request-card').screenshot({ path: join(SHOTS, 'inbox-run-request-card.png'), animations: 'disabled' })
  })

  test('the handoff card', async ({ page }) => {
    mkdirSync(SHOTS, { recursive: true })
    await stubOwnerName(page)
    const card = await handoffTurn(page)
    await expect(card.getByTestId('start-based-on')).toHaveText('Based on Claude Code')
    await page.mouse.move(0, 0)
    await card.screenshot({ path: join(SHOTS, 'handoff-card-conditions.png'), animations: 'disabled' })
  })
})
