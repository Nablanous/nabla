// 담당 인계(D609) - Tasks 상세의 Hand off 가 위임 Task 의 연결이 허락한 에이전트(`allow.agents`)에서 지금 담당을 뺀 목록을 보이고, 고른 에이전트를 본 줄의
// revision(CAS)과 함께 `POST /api/task-board/{ref}/assignee` 로 보낸다. 넘긴 뒤에는 새 Task 가 Inbox 에서 시작 승인(종량이면 비용 승인 - 202 접수증)을 기다린다고
// 한 줄로 말하고, 낡은 줄(409)은 서버의 문장을 보이고 다시 읽는다. 도는 일 · 거절 · 철회 · 실행 요청에는 단추가 없다.
// API 는 route 스텁이다 - 서버 · 모델 없음. 서버의 판정(범위 · 철회 · 멱등 · CAS)은 tests/surface/test_task_handoff.py 가 잰다. 이름은 격리 mock 인스턴스의
// 로스터(registry/roster 사본)에서 온다.
import { test, expect } from '@playwright/test'

const REF = `task_${'d'.repeat(32)}`
const REVISION = '0123456789abcdef'
const NEXT_REVISION = 'fedcba9876543210'
const CONNECTION = 'claude-desktop'
const STALE = 'This task changed since you opened it. Reload it and try again.'

function detail({ handedTo = null, status = 'waiting', waitingOn = 'approval', source = 'chat', approval = {} } = {}) {
  const who = handedTo || { id: 'codex', name: 'Codex' }
  const waiting = status === 'waiting'
    ? { summary: 'Waiting for your approval to start', where: 'inbox', nodes: [], actions: [] }
    : null
  return {
    ref: REF, source: 'delegated', kind: 'personal', title: 'Fix the flaky upload test',
    assignee: { kind: 'agent', ...who }, requester: { kind: 'connection', id: CONNECTION, name: 'Claude Desktop', service: 'claude' },
    status, waiting_on: status === 'waiting' ? waitingOn : null, waiting,
    phase: ['done', 'failed', 'stopped', 'declined', 'withdrawn'].includes(status) ? 'done' : 'in_progress',
    updated_at: '2026-11-14T02:05:00Z', started_at: '2026-11-14T02:00:00Z', project: null, folder: { name: 'Scratch folder' },
    result: { available: false }, runs: 0, live: false, steps: [], history: [], revision: handedTo ? NEXT_REVISION : REVISION,
    task: { id: handedTo ? 'task_child' : REF, permission: 'edits', connection: CONNECTION, service: 'claude', source,
      conversation_ref: null, share_result: null, start_error: null, approval: { state: 'pending', by: null, at: null, reason: null, ...approval } },
    retry: { available: false, run_id: null, reason: null },
  }
}

async function stub(page, state) {
  state.gets = 0
  state.posts = []
  state.connectionReads = 0
  await page.route(/\/api\/task-board(\/[^?]*)?(\?.*)?$/, (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/task-board') return route.fulfill({ json: { items: [], total: 0, truncated: false, facets: { projects: [], teams: [], kinds: {} } } })
    if (path === `/api/task-board/${REF}` && req.method() === 'GET') {
      state.gets += 1
      return route.fulfill({ json: detail(state.doc) })
    }
    if (path === `/api/task-board/${REF}/assignee` && req.method() === 'POST') {
      state.posts.push(req.postDataJSON())
      if (state.refuse) return route.fulfill({ status: state.refuse.status, json: state.refuse.body })
      const picked = req.postDataJSON().assignee.id
      state.doc = { ...state.doc, handedTo: { id: picked, name: state.names[picked] } }
      const child = { id: 'task_child', status: 'requested', assignee: { agent_id: picked } }
      const before = { id: REF, status: 'withdrawn' }
      if (state.paid) return route.fulfill({ status: 202, json: { status: 'needs_cost_approval', task_id: 'task_child', approval_id: 'cost_1', task: child, from: before } })
      return route.fulfill({ json: { task: child, from: before } })
    }
    return route.fulfill({ status: 404, json: { detail: 'Not found' } })
  })
  await page.route(new RegExp(`/api/connections/${CONNECTION}$`), (route) => {
    if (route.request().method() !== 'GET') return route.fulfill({ status: 405, json: { detail: 'read only in this spec' } })
    state.connectionReads += 1
    return route.fulfill({ json: { id: CONNECTION, allow: { agents: state.allowed, teams: [], max_permission: 'edits' } } })
  })
}

async function openDetail(page) {
  await page.goto('/')
  // 앱이 상세 열기 사건의 수신기를 단 뒤에 보낸다(`taskBoardNav.onOpenTask` - App 의 효과) - 레일의 Chat 항목이 서면 앱이 선 것이다(D660 - Tasks 는 레일에 없다)
  await expect(page.getByTestId('rail-chat')).toBeVisible()
  await page.evaluate((ref) => window.dispatchEvent(new window.CustomEvent('nabla:open-task', { detail: { ref } })), REF)
  const view = page.getByTestId('task-detail')
  await expect(view).toHaveAttribute('data-ref', REF)
  await expect(view.getByTestId('task-detail-title')).toBeVisible()
  return view
}

const NAMES = { codex: 'Codex', claude: 'Claude Code', kimi: 'Kimi' }

test('Hand off offers the agents the connection allows and sends your pick with the revision you saw', async ({ page }) => {
  const state = { doc: {}, allowed: ['codex', 'claude', 'kimi'], names: NAMES }
  await stub(page, state)
  const view = await openDetail(page)
  await expect(view.getByTestId('task-detail-facts')).toContainText('Codex')
  await view.getByTestId('task-handoff-button').click()
  const agent = view.getByTestId('task-handoff-agent')
  // 지금 담당(Codex)은 목록에 없다 - 이름은 로스터에서 온다
  await expect(agent.locator('option')).toHaveText(['Claude Code', 'Kimi'])
  await agent.selectOption('kimi')
  const before = state.gets
  await view.getByTestId('task-handoff-confirm').click()
  await expect(view.getByTestId('task-handoff-done')).toHaveText('Handed off to Kimi. The new task waits for your approval in Inbox before it starts.')
  expect(state.posts).toEqual([{ assignee: { kind: 'agent', id: 'kimi' }, base_revision: REVISION }])
  await expect.poll(() => state.gets).toBeGreaterThan(before)
  await expect(view.getByTestId('task-detail-facts')).toContainText('Kimi')
  await expect(view.getByTestId('task-handoff-error')).toHaveCount(0)
})

test('a paid agent: the cost-approval answer is a receipt and the line names the cost approval', async ({ page }) => {
  const state = { doc: {}, allowed: ['codex', 'claude'], names: NAMES, paid: true }
  await stub(page, state)
  const view = await openDetail(page)
  await view.getByTestId('task-handoff-button').click()
  await expect(view.getByTestId('task-handoff-agent').locator('option')).toHaveText(['Claude Code'])
  await view.getByTestId('task-handoff-confirm').click()
  await expect(view.getByTestId('task-handoff-done')).toHaveText('Handed off to Claude Code. The new task waits for your cost approval in Inbox before it starts.')
  await expect(view.getByTestId('task-handoff-error')).toHaveCount(0)
  expect(state.posts).toEqual([{ assignee: { kind: 'agent', id: 'claude' }, base_revision: REVISION }])
})

test('a task that changed since you opened it shows the refusal and reads the task again', async ({ page }) => {
  const state = { doc: {}, allowed: ['codex', 'claude'], names: NAMES, refuse: { status: 409, body: { detail: STALE, revision: 'aaaaaaaaaaaaaaaa' } } }
  await stub(page, state)
  const view = await openDetail(page)
  await view.getByTestId('task-handoff-button').click()
  await expect(view.getByTestId('task-handoff-agent').locator('option')).toHaveText(['Claude Code'])
  const before = state.gets
  await view.getByTestId('task-handoff-confirm').click()
  await expect(view.getByTestId('task-handoff-error')).toContainText("Couldn't hand off the task — this task changed since you opened it")
  await expect.poll(() => state.gets).toBeGreaterThan(before)
  await expect(view.getByTestId('task-handoff-done')).toHaveCount(0)
  await expect(view.getByTestId('task-detail-facts')).toContainText('Codex')
})

test('with no other agent on the connection it says so, and Cancel closes it without sending', async ({ page }) => {
  const state = { doc: {}, allowed: ['codex'], names: NAMES }
  await stub(page, state)
  const view = await openDetail(page)
  await view.getByTestId('task-handoff-button').click()
  await expect(view.getByTestId('task-handoff-none')).toHaveText("No other agent is allowed on this task's connection.")
  await expect(view.getByTestId('task-handoff-confirm')).toHaveCount(0)
  await view.getByTestId('task-handoff-cancel').click()
  await expect(view.getByTestId('task-handoff-picker')).toHaveCount(0)
  await expect(view.getByTestId('task-handoff-button')).toBeVisible()
  expect(state.connectionReads).toBe(1)
  expect(state.posts).toEqual([])
})

test('a task you allowed that could not start says why, with the date the model ended', async ({ page }) => {
  const why = "This agent's model, o3-deep-research, ended on 2026-07-23. Choose another model."
  const state = { doc: { status: 'withdrawn', approval: { state: 'withdrawn', reason: 'not_started', detail: why } }, allowed: ['codex'], names: NAMES }
  await stub(page, state)
  const view = await openDetail(page)
  await expect(view.getByTestId('task-closed-reason')).toHaveText(`You allowed this, but it could not start. ${why}`)
})

test('no Hand off for a running task, a run waiting for review, a declined or withdrawn task, or a team run request', async ({ page }) => {
  const cases = [
    { status: 'running' },
    { status: 'waiting', waitingOn: 'review' },
    { status: 'declined' },
    { status: 'withdrawn' },
    { status: 'waiting', waitingOn: 'run_request', source: 'run_request' },
  ]
  for (const doc of cases) {
    const state = { doc, allowed: ['codex', 'claude'], names: NAMES }
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await stub(page, state)
    const view = await openDetail(page)
    await expect(view.getByTestId('task-detail-status')).toBeVisible()
    await expect(view.getByTestId('task-handoff-button'), JSON.stringify(doc)).toHaveCount(0)
    await expect(view.getByTestId('task-handoff'), JSON.stringify(doc)).toHaveCount(0)
  }
  // 같은 일이라도 끝났으면 다시 단추가 선다(시작 승인을 기다리는 판은 첫 시험이 잰다)
  for (const status of ['done', 'failed', 'stopped']) {
    const state = { doc: { status }, allowed: ['codex', 'claude'], names: NAMES }
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await stub(page, state)
    const view = await openDetail(page)
    await expect(view.getByTestId('task-handoff-button'), status).toBeVisible()
  }
})
