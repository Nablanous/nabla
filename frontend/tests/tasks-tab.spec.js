// Tasks(D590) 끝에서 끝까지 - 격리 mock 인스턴스(임시 데이터 뿌리 · mock 어댑터)에서 사람이 쓰는 흐름 그대로 잰다. 씨앗은 실제 모듈 함수가 심은 위임 Task · Chat 대화 ·
// 끝난 run 과, 이 인스턴스에서 진짜로 돈 run 둘(실패한 팀 · 사람의 검토를 기다리는 팀)이다. 무엇을 심었는지는 매니페스트(`NABLA_TASKS_E2E_MANIFEST`)가 말한다 -
// 매니페스트가 없으면(상주 인스턴스 · 다른 판) 이 파일은 건너뛴다(사람의 데이터에 기대지 않는다).
// 화면 사진은 `NABLA_TASKS_SHOTS=1` 일 때만 `test-results/pictures/tasks-tab/` 에 쓴다(밝은 · 어두운 판).
// D597 뒤로 본문은 범위(Personal · Organization)와 두 묶음(In progress · Done)의 줄이다 - 이 파일은 조직이 없는 판(Free)을 잰다. 범위 · 계약은 `tasks-scopes.spec.js`.
import { readFileSync, mkdirSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from './nablaTest.js'
import { decideLater } from './approvalWindow.js'
import { inboxCount, openInbox, openTasks as openTasksView } from './frame.js'

const MANIFEST = process.env.NABLA_TASKS_E2E_MANIFEST
const M = MANIFEST ? JSON.parse(readFileSync(MANIFEST, 'utf8')) : null
const SHOTS = process.env.NABLA_TASKS_SHOTS === '1'
const SHOT_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '../test-results/pictures/tasks-tab')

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
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
})

test('Inbox and Tasks are off the rail and open from the palette, and Tasks keeps its project list in a left column', async ({ page }) => {
  await page.goto('/')
  await deferApproval(page)
  const order = await page.locator('aside [data-rail-tab]').evaluateAll((els) => els.map((el) => el.getAttribute('data-testid')))
  expect(order).toEqual(['rail-chat', 'rail-agents', 'rail-automations', 'rail-project'])   // 레일의 주 탭은 다섯이다(D660 6)
  await openTasksView(page)
  await expect(page.locator('aside [data-rail-tab][aria-current="page"]')).toHaveCount(0)        // 전체 화면의 Tasks 는 레일 항목이 아니다
  await expect(page.getByTestId('task-row').first()).toBeVisible({ timeout: 30_000 })
  const [index, board] = [await page.getByTestId('tasks-project-index').boundingBox(), await page.getByTestId('tasks-board').boundingBox()]
  expect(index.x + index.width).toBeLessThanOrEqual(board.x + 1)              // 프로젝트 목록은 본문 왼쪽 칸이다(옛 자리는 기록 판의 아래)
  await shots(page, 'rail-tabs')
})

test('the body lists every task as one row in In progress or Done, and each row names its agent or team', async ({ page }) => {
  await openTasks(page)
  await expect(page.getByTestId('tasks-scope').getByRole('radio', { name: 'Personal', exact: true })).toHaveAttribute('aria-checked', 'true')
  const groups = page.getByTestId('tasks-group')
  await expect(groups).toHaveCount(2)
  expect(await groups.evaluateAll((els) => els.map((el) => el.getAttribute('data-phase')))).toEqual(['in_progress', 'done'])
  const inProgress = page.locator('[data-testid="tasks-group"][data-phase="in_progress"]')
  const done = page.locator('[data-testid="tasks-group"][data-phase="done"]')
  // 줄 - 제목 · 맡은 쪽 · 상태 · 프로젝트 · 결과 단추. 에이전트의 일과 팀의 일이 한 목록이다
  const code = done.locator(`[data-testid="task-row"][data-ref="${M.runs.code}"]`)
  await expect(code.getByTestId('task-row-title')).toHaveText('Fix the login race')
  await expect(code.getByTestId('task-row-assignee')).toContainText('Review crew')
  await expect(code.getByTestId('task-row-status')).toHaveText('Failed')
  await expect(code.getByTestId('task-row-where')).toHaveText('nabla-demo')
  await expect(code.getByTestId('task-row-result')).toBeVisible()
  const finished = done.locator(`[data-testid="task-row"][data-ref="${M.tasks.done}"]`)
  await expect(finished.getByTestId('task-row-status')).toHaveText('Done')
  await expect(finished.getByTestId('task-row-assignee')).toContainText('From desktop-claude')
  const pending = inProgress.locator(`[data-testid="task-row"][data-ref="${M.tasks.pending}"]`)
  await expect(pending.getByTestId('task-row-status')).toHaveText('Waiting for you · Approval')
  await expect(pending.getByTestId('task-row-result')).toHaveCount(0)            // 결과가 없으면 단추가 없다
  await expect(card(page, M.chat).getByTestId('task-row-assignee')).toContainText('Codex')
  await expect(page.locator('[data-testid="task-row"][data-assignee="team"]').first()).toBeVisible()
  await expect(page.locator('[data-testid="task-row"][data-assignee="agent"]').first()).toBeVisible()
  await shots(page, 'board')
})

test('without organizations every task is Personal and Organization says why it is empty', async ({ page }) => {
  await openTasks(page)
  await expect(card(page, M.runs.land)).toBeVisible()                              // landing-site 의 일도 개인이다(조직이 없다)
  await page.getByTestId('tasks-scope').getByRole('radio', { name: 'Organization', exact: true }).click()
  const empty = page.getByTestId('tasks-empty')
  await expect(empty).toBeVisible({ timeout: 30_000 })
  await expect(empty).toContainText('Organizations with more than one member need Nabla Pro')
  await expect(empty.getByRole('button', { name: 'Upgrade your plan' })).toBeVisible()
  await expect(page.getByTestId('task-row')).toHaveCount(0)
  await page.getByTestId('tasks-scope').getByRole('radio', { name: 'Personal', exact: true }).click()
  await expect(card(page, M.runs.land)).toBeVisible()
})

test('the project column lists the projects of this scope and picking one shows only its rows', async ({ page }) => {
  await openTasks(page)
  const index = page.getByTestId('tasks-project-index')
  await expect(index.getByTestId('tasks-project-row').first()).toHaveText(/All tasks/)
  const demoRow = index.locator(`[data-testid="tasks-project-row"][data-project="${M.projects.demo}"]`)
  await expect(demoRow).toContainText('nabla-demo')
  await demoRow.click()
  await expect(demoRow).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('tasks-scope-line')).toContainText('Showing nabla-demo')
  const wheres = await page.getByTestId('task-row-where').allInnerTexts()
  expect(wheres.length).toBeGreaterThan(0)
  expect(new Set(wheres)).toEqual(new Set(['nabla-demo']))
  await shots(page, 'project-scope')
  await page.getByTestId('tasks-scope-line').getByRole('button', { name: 'Show all' }).click()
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
  await expect(gated.getByTestId('task-row-status')).toHaveText('Waiting for you · Review', { timeout: 30_000 })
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

test('Inbox keeps only what needs the person, marks handled tasks, and its cards jump to the same detail', async ({ page }) => {
  await page.goto('/')
  await deferApproval(page)
  await expect.poll(() => inboxCount(page), { timeout: 30_000 }).toBe(1)            // 기다리는 것만 - 시작 승인 하나(D660 - 엔진 사이드바의 Inbox 줄에 서는 수)
  await openInbox(page)
  const inbox = page.getByTestId('inbox-tab')
  const approval = inbox.locator(`[data-testid="start-approval-card"][data-task-id="${M.tasks.pending}"]`)
  await expect(approval).toBeVisible({ timeout: 30_000 })
  const handled = inbox.locator(`[data-testid="inbox-handled-row"][data-task-id="${M.tasks.done}"]`)
  await expect(handled.getByTestId('inbox-handled-word')).toContainText('Approved')
  await expect(inbox.getByTestId('inbox-task')).toHaveCount(0)                      // 처리한 일의 진행 · 결과는 Inbox 에 더 그리지 않는다
  await expect(approval.getByRole('button', { name: 'Approve', exact: true })).toBeEnabled()   // 씨앗의 요청은 진짜 요청처럼 승인할 수 있다(지문 · 조건 봉인이 맞다)
  await shots(page, 'inbox-handled')
  await handled.getByRole('button', { name: 'Open in Tasks' }).click()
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
