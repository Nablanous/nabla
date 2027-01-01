// Tasks(D590) 끝에서 끝까지 - 격리 mock 인스턴스(임시 데이터 뿌리 · mock 어댑터)에서 사람이 쓰는 흐름 그대로 잰다. 씨앗은 실제 모듈 함수가 심은 위임 Task · Chat 대화 ·
// 끝난 run 과, 이 인스턴스에서 진짜로 돈 run 둘(실패한 팀 · 사람의 검토를 기다리는 팀)이다. 무엇을 심었는지는 매니페스트(`NABLA_TASKS_E2E_MANIFEST`)가 말한다 -
// 매니페스트가 없으면(상주 인스턴스 · 다른 판) 첫 묶음은 건너뛴다(사람의 데이터에 기대지 않는다).
// 화면 사진은 `NABLA_TASKS_SHOTS=1` 일 때만 `test-results/pictures/tasks-tab/` 에 쓴다(밝은 · 어두운 판).
// 프로젝트의 구분과 거름은 tasks-scopes.spec.js 가 잰다.
import { readFileSync, mkdirSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from './nablaTest.js'
import { fixture, stubOwnerName } from './chatFixture.js'
import { decideLater } from './approvalWindow.js'
import { inboxCount, needRows, openInbox, openTasks as openTasksView } from './frame.js'

const MANIFEST = process.env.NABLA_TASKS_E2E_MANIFEST
const M = MANIFEST ? JSON.parse(readFileSync(MANIFEST, 'utf8')) : null
const SHOTS = process.env.NABLA_TASKS_SHOTS === '1'
const SHOT_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '../test-results/pictures/tasks-tab')

test.describe('seeded isolated tasks', () => {
test.skip(!M, 'Tasks E2E needs the seeded isolated instance (NABLA_TASKS_E2E_MANIFEST)')
test.describe.configure({ mode: 'serial' })

const card = (page, ref) => page.getByTestId('tasks-tab').locator(`[data-testid="task-row"][data-ref="${ref}"]`)
// Tasks · Inbox 는 레일에 없다(D660 - Chat 의 엔진 사이드바의 줄). 엔진이 없는 이 인스턴스에서는 팔레트가 전체 화면을 연다(frame.js)

async function shot(page, name, { theme = 'light', locator = null } = {}) {
  if (!SHOTS) return
  mkdirSync(SHOT_DIR, { recursive: true })
  await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme)
  await page.waitForTimeout(150)
  const path = join(SHOT_DIR, `${name}-${theme}.png`)
  if (locator) await locator.screenshot({ path })
  else await page.screenshot({ path })
}

async function shots(page, name, opts = {}) {
  await shot(page, name, { ...opts, theme: 'light' })
  await shot(page, name, { ...opts, theme: 'dark' })
  if (SHOTS) await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'))
}

// 씨앗의 시작 승인 하나 - 앱이 열리면 어디서나 뜨는 창을 미룬다(요청은 Inbox 에 그대로). 바쁜 PC 에서는 첫 읽기가 늦어 창을 넉넉히 기다린다
async function deferApproval(page) {
  await expect(page.getByTestId('start-approval-window')).toBeVisible({ timeout: 30_000 })
  await decideLater(page, 1)
}

async function openTasks(page) {
  await page.goto('/')
  await deferApproval(page)
  await openTasksView(page)
  await expect(page.getByTestId('task-row').first()).toBeVisible({ timeout: 30_000 })
  for (const button of await page.getByRole('button', { name: /^([0-9]+ more|Show earlier)$/ }).all()) await button.click()
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
})

test('Inbox and Tasks open off the rail and Tasks has one list', async ({ page }) => {
  await page.goto('/')
  await deferApproval(page)
  const order = await page.locator('aside [data-rail-tab]').evaluateAll((els) => els.map((el) => el.getAttribute('data-testid')))
  expect(order).toEqual(['rail-chat', 'rail-agents', 'rail-automations', 'rail-project'])   // 레일의 주 탭은 다섯이다(D660 6)
  await openTasksView(page)
  await expect(page.locator('aside [data-rail-tab][aria-current="page"]')).toHaveCount(0)        // 전체 화면의 Tasks 는 레일 항목이 아니다
  await expect(page.getByTestId('task-row').first()).toBeVisible({ timeout: 30_000 })
  await expect(page.getByTestId('tasks-project-index')).toHaveCount(0)
  await shots(page, 'rail-tabs')
})

test('waiting work and results have distinct places on one board', async ({ page }) => {
  await openTasks(page)
  await expect(page.getByTestId('tasks-scope')).toHaveCount(0)
  await expect(card(page, M.tasks.pending).getByTestId('task-row-status')).toHaveText('Waiting for you')
  await expect(card(page, M.tasks.pending).getByTestId('task-row-result')).toHaveCount(0)
  await expect(card(page, M.runs.code).getByTestId('task-row-title')).toHaveText('Fix the login race')
  await expect(card(page, M.runs.code).getByTestId('task-row-status')).toHaveText('Failed')
  await expect(card(page, M.runs.code).getByTestId('task-row-where')).toHaveText('nabla-demo')
  await expect(card(page, M.runs.code).getByTestId('task-row-result')).toBeVisible()
  await expect(card(page, M.tasks.done)).toHaveAttribute('data-outcome', 'succeeded')
  await shots(page, 'board')
})

test('without organizations personal work is still here', async ({ page }) => {
  await openTasks(page)
  await expect(card(page, M.runs.land)).toBeVisible()
  await expect(page.getByTestId('tasks-org-filter')).toHaveCount(0)
})

test('the project picker narrows the list and can show everything again', async ({ page }) => {
  await openTasks(page)
  const picker = page.getByRole('combobox', { name: 'Project' })
  await picker.selectOption(M.projects.demo)
  await expect(card(page, M.runs.code).getByTestId('task-row-assignee')).toHaveText('Review crew')
  await expect(card(page, M.runs.land)).toHaveCount(0)
  await shots(page, 'project-scope')
  await picker.selectOption('')
  await expect(card(page, M.runs.land)).toBeVisible()
})

test('Open result opens the result straight from the row', async ({ page }) => {
  await openTasks(page)
  await card(page, M.runs.land).getByTestId('task-row-result').click()
  const dialog = page.getByTestId('task-result-dialog')
  await expect(dialog.getByTestId('task-result-text')).toContainText('Start free. Upgrade when your team grows.')
  await expect(dialog.getByRole('button', { name: 'Open in Runs' })).toBeVisible()
  await shots(page, 'result-dialog')
  await dialog.getByRole('button', { name: 'Close', exact: true }).last().click()
  await expect(dialog).toHaveCount(0)
})

test('a team code task shows per-agent work apart from integration and checks, with the cause', async ({ page }) => {
  await openTasks(page)
  await card(page, M.runs.code).getByTestId('task-row-title').click()
  const detail = page.getByTestId('task-detail')
  await expect(detail.getByTestId('task-detail-title')).toHaveText('Fix the login race')
  await expect(detail.getByTestId('task-detail-status')).toHaveText('Failed')
  await expect(detail.getByTestId('task-failure')).toHaveText('3 tests failed: test_login_race, test_refresh, test_logout')
  const steps = detail.getByTestId('task-step')
  await expect(steps).toHaveCount(3)
  await expect(detail.locator('[data-testid="task-step"][data-node="builder"]')).toHaveAttribute('data-status', 'done')
  await expect(detail.locator('[data-testid="task-step"][data-node="tester"]')).toHaveAttribute('data-status', 'failed')
  await expect(detail.locator('[data-testid="task-step"][data-node="checker"]')).toContainText('2 rounds')
  await expect(detail.getByTestId('task-code-agents')).toContainText('Builder')
  await expect(detail.getByTestId('task-code-agents')).toContainText("Worked in the shared folder: 'tester' is already checked out.")
  await expect(detail.getByTestId('task-code-integration')).toContainText('Checker verdict: fail')
  await expect(detail.getByTestId('task-code-integration')).toContainText('Unresolved check (Checker): The login tests still fail')
  await expect(detail.getByTestId('task-code-integration')).toContainText('The checks did not pass')
  await expect(detail.getByTestId('task-result-body')).toContainText('The checks did not pass')
  await expect(detail.getByTestId('task-history-row')).toHaveCount(1)
  await shots(page, 'detail-code')
  await detail.getByTestId('task-detail-back').click()
  await expect(page.getByTestId('tasks-tab')).toBeVisible()
})

test('Retry resumes the failed team run and the new run lands in the same task history', async ({ page }) => {
  await openTasks(page)
  const flaky = card(page, M.runs.flaky)
  await expect(flaky.getByTestId('task-row-status')).toHaveText('Failed', { timeout: 30_000 })
  await flaky.getByTestId('task-row-title').click()
  const detail = page.getByTestId('task-detail')
  await expect(detail.getByTestId('task-history-row')).toHaveCount(1)
  await expect(detail.getByTestId('task-failure')).toContainText('mock forced failure')
  await shots(page, 'detail-retry-before')
  await detail.getByTestId('task-retry-button').click()
  // 재개는 같은 일의 기록 끝에 선다 - 같은 ref 의 상세에 run 이 둘이고 둘째는 Retry 다
  await expect(detail.getByTestId('task-history-row')).toHaveCount(2, { timeout: 30_000 })
  await expect(detail.getByTestId('task-history-row').nth(1)).toHaveAttribute('data-kind', 'retry')
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', M.runs.flaky)
  await expect(detail.getByTestId('task-detail-status')).toHaveText('Failed', { timeout: 30_000 })
  // 앞 run 에서 끝난 단계는 다시 돌지 않는다 - "건너뜀" 이 아니라 앞 run 에서 끝남이다. 실패한 단계만 다시 돌았다
  const writer = detail.locator('[data-testid="task-step"][data-node="writer"]')
  await expect(writer).toHaveAttribute('data-status', 'done')
  await expect(writer).toContainText('Done in an earlier run')
  await expect(detail.locator('[data-testid="task-step"][data-node="proofreader"]')).toHaveAttribute('data-status', 'failed')
  await shots(page, 'detail-retry-after')
})

test('a run waiting for review shows what needs the person and goes to the team to decide', async ({ page }) => {
  await openTasks(page)
  const gated = card(page, M.runs.gated)
  await expect(gated.getByTestId('task-row-status')).toHaveText('Waiting for you', { timeout: 30_000 })
  await gated.getByTestId('task-row-title').click()
  const needs = page.getByTestId('task-needs-you')
  await expect(needs.getByTestId('task-needs-you-summary')).toHaveText('A person needs to review or answer before the run goes on')
  await expect(needs).toContainText('Owner review: Review')
  await shots(page, 'detail-waiting')
  await needs.getByTestId('task-needs-you-go').click()                              // Review in team - Agent Hub 의 그 팀
  await expect(page.getByTestId('team-detail')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByTestId('team-detail').locator('h2').first()).toHaveText('Launch check')
})

// 상세가 끝까지 선 뒤의 글 - 머리 · 실패 까닭 · Steps · Run history · Retry 가 모두 그려졌을 때 읽는다(시각 글은 비교에서 뺀다)
async function settledDetail(page) {
  const detail = page.getByTestId('task-detail')
  await expect(detail.getByTestId('task-failure')).toBeVisible()
  await expect(detail.getByTestId('task-step')).toHaveCount(3)
  await expect(detail.getByTestId('task-history-row')).toHaveCount(1)
  await expect(detail.getByTestId('task-retry')).toBeVisible()
  return (await detail.innerText()).replace(/\d+[smhd] ago|just now/g, '')
}

test('Team detail has a Tasks group whose cards open the same detail', async ({ page }) => {
  await openTasks(page)
  await card(page, M.runs.code).getByTestId('task-row-title').click()
  const fromBoard = await settledDetail(page)
  await page.getByTestId('task-detail').getByRole('button', { name: 'Open team' }).click()
  const tasksGroup = page.getByTestId('team-tasks-group')
  await tasksGroup.locator('summary').click()
  const teamTasks = page.getByTestId('team-tasks')
  await expect(teamTasks.locator(`[data-ref="${M.runs.code}"]`)).toBeVisible({ timeout: 30_000 })
  await shots(page, 'team-tasks-view')
  await teamTasks.locator(`[data-ref="${M.runs.code}"]`).getByTestId('task-card-title').click()
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', M.runs.code)
  await expect(page.getByTestId('task-detail-title')).toHaveText('Fix the login race')
  expect(await settledDetail(page)).toBe(fromBoard)                                   // 같은 상세 · 같은 상태
})

test('Inbox keeps only what needs the person, and its card jumps to the same detail', async ({ page }) => {
  await page.goto('/')
  await deferApproval(page)
  await expect.poll(() => inboxCount(page), { timeout: 30_000 }).toBe(1)            // 기다리는 것만 - 시작 승인 하나(D660 - 엔진 사이드바의 Inbox 줄에 서는 수)
  await openInbox(page)
  const inbox = page.getByTestId('inbox-tab')
  const approval = inbox.locator(`[data-testid="start-approval-card"][data-task-id="${M.tasks.pending}"]`)
  await expect(approval).toBeVisible({ timeout: 30_000 })
  await expect(needRows(page)).toHaveCount(1)                                       // 처리한 일은 Inbox 에 남지 않는다 - Tasks 가 그 진행과 결과를 보인다
  await expect(approval.getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()   // 씨앗의 요청은 진짜 요청처럼 승인할 수 있다(지문 · 조건 봉인이 맞다)
  await shots(page, 'inbox-approval')
  await openTasks(page)
  await card(page, M.tasks.done).getByTestId('task-row-title').click()
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', M.tasks.done)
  await expect(page.getByTestId('task-detail-status')).toHaveText('Done')
  await expect(page.getByTestId('task-result-body')).toContainText('The cache layer keeps rendered pages for 5 minutes.')
  await expect(page.getByTestId('task-result-body')).toContainText('Not independently verified')
  await openInbox(page)
  await approval.getByTestId('open-in-tasks').click()
  await expect(page.getByTestId('task-detail')).toHaveAttribute('data-ref', M.tasks.pending)
  await expect(page.getByTestId('task-needs-you')).toContainText('Approve or decline starting this task in Inbox')
  await shots(page, 'detail-approval')
  await page.getByTestId('task-needs-you-go').click()                               // Open in Inbox
  await expect(page.getByTestId('inbox-tab')).toBeVisible()
})

// TB5(D627) 뒤로 위임 Task 도 같은 Task 에 붙는 재시도가 선다 - 화면은 서버 상세의 `retry` 판정을 그대로 보인다(단추면 위임 Task 의 길, 아니면 그 까닭 한 줄).
// 씨앗의 run 이 체크포인트를 남겼는지는 씨앗이 정하므로 같은 ref 의 API 상세와 맞대어 잰다. 재시도의 서버 판정은 tests/surface/test_task_retry.py 가 잰다
test('a delegated failed task shows the retry the server offers for it, on the same task', async ({ page }) => {
  await openTasks(page)
  await card(page, M.tasks.failed).getByTestId('task-row-title').click()
  await expect(page.getByTestId('task-failure')).toHaveText('Subscription expired: sign in to Codex again')
  const doc = await (await page.request.get(`/api/task-board/${M.tasks.failed}`)).json()
  await expect(page.getByTestId('task-retry')).not.toContainText("Retry isn't available for tasks from connections yet")
  if (doc.retry.available) {
    expect(doc.retry.via).toBe('task')
    await expect(page.getByTestId('task-retry')).toHaveText('Retry')                           // 실패 화면은 한 줄과 다음 동작뿐이다(D736)
    await expect(page.getByTestId('task-retry-button')).toHaveAttribute('title', /The new run is added to this task/)
  } else {
    await expect(page.getByTestId('task-retry-reason')).toHaveText(doc.retry.reason)
    await expect(page.getByTestId('task-retry-button')).toHaveCount(0)
  }
})
})

test('a build without the team extension lists personal work without reading organization boards', async ({ page }) => {
  await stubOwnerName(page)
  await fixture(page)
  await page.route('**/src/features/team/extension.js*', route => route.fulfill({ contentType: 'application/javascript', body: 'export {}' }))
  const scopes = []
  const boards = []
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/organizations/task-boards') boards.push(request.method())
  })
  await page.route(/\/api\/task-board(\?.*)?$/, route => {
    scopes.push(new URL(route.request().url()).searchParams.get('scope'))
    const item = { ref: 'r-one', source: 'run', title: 'One personal run', status: 'running', started_at: '2026-11-20T12:00:00Z' }
    return route.fulfill({ json: { items: [item, { ...item, ref: 'idle', source: 'chat', status: 'done' }] } })
  })
  await page.goto('/')
  await openTasksView(page)
  await expect(page.getByTestId('task-row-title')).toHaveText(['One personal run'])
  await expect(page.getByTestId('tasks-project-filter')).toHaveCount(0)
  expect(scopes.length).toBeGreaterThan(0)
  expect(new Set(scopes)).toEqual(new Set(['personal']))
  expect(boards).toEqual([])
})
