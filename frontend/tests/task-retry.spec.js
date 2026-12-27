// 위임 Task 의 재시도(TB5, D627) - Tasks 상세의 Retry 가 위임 Task 면(`retry.via === 'task'`) 같은 Task 에 붙는 재시도 길(`POST /api/task-board/{ref}/retry`)을
// 본 줄의 revision(D609 CAS)과 함께 부르고, 새 run 이 같은 상세의 Run history 끝에 `retry` 로 선다. 종량 Task 는 단추 대신 까닭을 말하고, 낡은 줄(409)은 다시 읽는다.
// API 는 route 스텁이다 - 서버 · 모델 없음. 서버의 판정(세션만 · 연결 · 범위 · 같은 Task 의 기록)은 tests/surface/test_task_retry.py 가 실제 실행 관리자로 잰다.
import { test, expect } from '@playwright/test'

const REF = `task_${'c'.repeat(32)}`
const REVISION = '0123456789abcdef'
const PAID = "This task uses a paid API, and retrying it would need a new cost approval, which Nabla can't ask for yet. Ask the agent for a follow-up instead - it waits for your cost approval in Inbox"

function detail({ retried = false, retry = null } = {}) {
  const history = [{ run_id: 'run_first', kind: 'initial', status: 'failed', raw_status: 'failed', at: '2026-11-11T02:00:00Z', title: null, live: false }]
  if (retried) history.push({ run_id: 'run_second', kind: 'retry', status: 'running', raw_status: 'running', at: '2026-11-11T02:05:00Z', title: null, live: true })
  return {
    ref: REF, source: 'delegated', kind: 'personal', title: 'Fix the failing login test',
    assignee: { kind: 'agent', id: 'codex', name: 'Codex' }, requester: { kind: 'connection', id: 'claude-desktop', name: 'Claude Desktop', service: 'claude' },
    status: retried ? 'running' : 'failed', waiting_on: null, phase: retried ? 'in_progress' : 'done', outcome: retried ? null : 'failed',
    updated_at: '2026-11-11T02:05:00Z', started_at: '2026-11-11T02:00:00Z', project: null, folder: { name: 'Scratch folder' },
    result: { available: false }, runs: history.length, live: retried, steps: [], history, revision: retried ? 'fedcba9876543210' : REVISION,
    failure: retried ? null : 'The login test still fails',
    retry: retry ?? (retried ? { available: false, run_id: null, reason: null } : { available: true, run_id: 'run_first', reason: null, via: 'task' }),
  }
}

async function stubBoard(page, state) {
  state.gets = 0
  await page.route(/\/api\/task-board(\/[^?]*)?(\?.*)?$/, (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/task-board') return route.fulfill({ json: { items: [], total: 0, truncated: false, facets: { projects: [], teams: [], kinds: {} } } })
    if (path === `/api/task-board/${REF}` && req.method() === 'GET') {
      state.gets += 1
      return route.fulfill({ json: detail(state.doc) })
    }
    if (path === `/api/task-board/${REF}/retry` && req.method() === 'POST') {
      state.posts.push(req.postDataJSON())
      if (state.refuse) return route.fulfill({ status: state.refuse.status, json: state.refuse.body })
      state.doc = { retried: true }
      return route.fulfill({ json: { id: REF, status: 'running', runs: [{ run_id: 'run_first', kind: 'initial' }, { run_id: 'run_second', kind: 'retry', retry_of: 'run_first' }] } })
    }
    return route.fulfill({ status: 404, json: { detail: 'Not found' } })
  })
  // 상세의 Run 열기 · 단계 읽기 같은 곁가지가 실서버에 닿지 않게 - 상세는 Resume 경로를 부르지 않아야 한다
  await page.route(/\/api\/runs\/[^/]+\/resume$/, (route) => { state.resumes += 1; return route.fulfill({ status: 500, json: { detail: 'resume must not be called' } }) })
}

async function openDetail(page) {
  await page.goto('/')
  // 앱이 상세 열기 사건의 수신기를 단 뒤에 보낸다(`taskBoardNav.onOpenTask` - App 의 효과) - 레일의 Chat 항목이 서면 앱이 선 것이다(D660 - Tasks 는 레일에 없다)
  await expect(page.getByTestId('rail-chat')).toBeVisible()
  await page.evaluate((ref) => window.dispatchEvent(new window.CustomEvent('nabla:open-task', { detail: { ref } })), REF)
  const view = page.getByTestId('task-detail')
  await expect(view).toHaveAttribute('data-ref', REF)
  return view
}

test('Retry on a delegated task calls the task retry with the revision you saw and the new run joins the same history', async ({ page }) => {
  const state = { doc: {}, posts: [], resumes: 0 }
  await stubBoard(page, state)
  const view = await openDetail(page)
  await expect(view.getByTestId('task-history-row')).toHaveCount(1)
  await expect(view.getByTestId('task-retry-button')).toHaveAttribute('title', /The new run is added to this task/)
  await view.getByTestId('task-retry-button').click()
  await expect(view.getByTestId('task-history-row')).toHaveCount(2)
  await expect(view.getByTestId('task-history-row').nth(1)).toHaveAttribute('data-kind', 'retry')
  expect(state.posts).toEqual([{ base_revision: REVISION }])
  expect(state.resumes, 'a delegated task does not go through the run resume route').toBe(0)
  await expect(view.getByTestId('task-retry-button')).toHaveCount(0)
})

test('a paid delegated task says why it cannot be retried and offers no button', async ({ page }) => {
  const state = { doc: { retry: { available: false, run_id: null, reason: PAID } }, posts: [], resumes: 0 }
  await stubBoard(page, state)
  const view = await openDetail(page)
  await expect(view.getByTestId('task-retry-reason')).toHaveText(PAID)
  await expect(view.getByTestId('task-retry-button')).toHaveCount(0)
  expect(state.posts).toEqual([])
})

test('a task that changed since you opened it shows the refusal and reads the task again', async ({ page }) => {
  const state = { doc: {}, posts: [], resumes: 0, refuse: { status: 409, body: { detail: 'This task changed since you opened it. Reload it and try again.', revision: 'aaaaaaaaaaaaaaaa' } } }
  await stubBoard(page, state)
  const view = await openDetail(page)
  const before = state.gets
  await view.getByTestId('task-retry-button').click()
  await expect(view.getByTestId('task-retry-error')).toContainText("Couldn't retry the task — this task changed since you opened it")
  await expect.poll(() => state.gets).toBeGreaterThan(before)
  await expect(view.getByTestId('task-history-row')).toHaveCount(1)
})
