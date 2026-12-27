// run 의 작업 기록(Trace, D588)은 Runs 의 run 상세에 있다(D639) — Runs 에서 run 을 열고 Trace 보기를 고르면 단계가 시간 순서로 서고, 도는 run 은 자라며, 다시 접힌다.
// 예전에는 Chat 의 답 꼬리 `Open in Runs` 로 열었다 - 그 길은 Nabla 의 Chat 화면과 함께 걷었고(D654) 이 파일은 Runs 의 목록 · 도는 run 줄에서 연다.
// run 의 상세 · 사건 · trace 는 runsFixture.js 가 가짜로 답하고 trace 는 fixtures/chat-trace.json 이다 — 손으로 쓴 JSON 이 아니라 backend/turn_trace.py 가 같은
// 사건에서 지은 것이고 tests/model/test_turn_trace.py 가 둘이 같은지 잰다. 화면은 계산하지 않고 그리기만 한다. 나머지 /api 는 격리 mock 인스턴스의 것이다.
import { test, expect } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { HALF, TURN, listRuns, runRow, serveRuns } from './runsFixture.js'
import { stubAdoptAll } from './adoptAll.js'
import { pickTab, railItem } from './frame.js'

const TRACES = JSON.parse(readFileSync(new URL('./fixtures/chat-trace.json', import.meta.url), 'utf8'))
const RUN = 'chips-run-1'
const CLAUDE_KINDS = ['start', 'thinking', 'tool', 'tool', 'model', 'tool', 'thinking', 'tool', 'model', 'tool', 'answer']
// trace 손잡이 — 픽스처 이름 · HTTP 상태 숫자 · 그 둘을 돌려주는 함수를 serveRuns 가 받는 꼴로
const traceOf = (pick) => () => {
  const value = typeof pick === 'function' ? pick() : pick
  return typeof value === 'string' ? TRACES[value] : value
}

test.beforeEach(async ({ page }) => { await stubAdoptAll(page) })

// Runs 탭은 팔레트의 Go to 로 연다 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
async function openRuns(page) {
  await pickTab(page, 'Runs', 'runs')
}

/** Runs 의 목록에서 그 run 의 줄을 누른다 */
async function openListedRun(page, id = RUN) {
  await page.locator(`[data-testid="run-row"][data-run-id="${id}"]`).click()
}

/** 끝난 run 하나 → Runs 목록 → 상세 → 펼친 Trace. runs 는 serveRuns 의 표(시험이 trace 를 바꾼다) */
async function finishedRun(page, trace) {
  const runs = { [RUN]: { trace: traceOf(trace), events: [...TURN] } }
  const seen = await serveRuns(page, runs)
  await listRuns(page, [runRow(RUN)])
  await page.goto('/')
  await openRuns(page)
  await openListedRun(page)
  await expect(page.getByTestId('run-final-output')).toBeVisible()
  await page.getByTestId('run-view-trace').click()
  await expect(page.getByTestId('run-view-trace')).toHaveAttribute('aria-checked', 'true')
  const timeline = page.getByTestId('run-trace').getByTestId('trace-timeline')
  await expect(timeline).toHaveAttribute('data-open', 'true')
  await expect(timeline.getByTestId('trace-body')).toBeVisible()
  return { timeline, seen, runs }
}

test('a finished run opens its Trace in Runs in time order, reads it once, and folds back', async ({ page }) => {
  const { timeline, seen } = await finishedRun(page, 'claude_done')
  await expect(page.getByTestId('run-trace')).toBeVisible()
  const steps = timeline.getByTestId('trace-step')
  await expect(steps).toHaveCount(CLAUDE_KINDS.length)
  expect(seen.trace).toEqual([RUN])                                                // 한 번 읽는다
  expect(seen.run).toContain(RUN)
  expect(await steps.evaluateAll((rows) => rows.map((row) => row.dataset.kind))).toEqual(CLAUDE_KINDS)
  await expect(timeline.getByTestId('trace-summary')).toHaveText('11 steps · 36.5s · slowest Bash 12.5s')
  await expect(timeline.locator('[data-testid="trace-step"][data-slow="true"]')).toHaveCount(3)
  const bash = steps.nth(5)
  await expect(bash.getByTestId('trace-step-time')).toHaveText('+0:09')
  await expect(bash.getByTestId('trace-step-duration')).toHaveText('12.5s')
  await expect(bash.getByTestId('trace-step-result')).toHaveText('Failed')
  await expect(bash).toContainText('Bash npm test')
  await expect(steps.nth(1)).toContainText('Text not provided')
  await expect(timeline.getByTestId('trace-coverage')).toHaveText('Claude Code sent its thinking without text')
  await expect(timeline).toContainText('Times are when Nabla received each event')
  // 접으면 몸이 숨고 요약은 남는다. 보기를 Canvas 로 바꾸면 캔버스 자리로 돌아간다
  const toggle = timeline.getByTestId('trace-toggle')
  await toggle.click()
  await expect(timeline.getByTestId('trace-body')).toHaveCount(0)
  await expect(timeline.getByTestId('trace-summary')).toBeVisible()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await page.getByTestId('run-view-canvas').click()
  await expect(page.getByTestId('run-trace')).toHaveCount(0)
  await expect(page.getByTestId('run-view-trace')).toHaveAttribute('aria-checked', 'false')
})

test('a run still going grows its trace in Runs, then reads once more as finished', async ({ page }) => {
  const runs = { [RUN]: { trace: traceOf('claude_live'), events: [...TURN.slice(0, 6)], done: false, detail: { status: 'running', final_output: '' } } }
  const seen = await serveRuns(page, runs)
  const live = [{ run_id: RUN, structure_name: 'Claude Code', query: 'Read the notes and run the check', elapsed: 4 }]
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: live } }))
  await page.goto('/')
  await openRuns(page)
  await page.getByTestId('live-runs').getByTestId('live-run-row').first().getByRole('button').first().click()   // 도는 run 의 줄(D701 - 옛 `Open` 글자)
  await page.getByTestId('run-view-trace').click()
  const timeline = page.getByTestId('run-trace').getByTestId('trace-timeline')
  await expect(timeline).toHaveAttribute('data-open', 'true')
  await expect(timeline).toHaveAttribute('data-live', 'true')
  await expect(timeline.getByTestId('trace-live')).toHaveText('Live')
  const steps = timeline.getByTestId('trace-step')
  await expect(steps).toHaveCount(6)
  const running = steps.last()
  await expect(running).toHaveAttribute('data-status', 'running')
  await expect(running.getByTestId('trace-step-result')).toHaveText('Running')
  const before = await running.getByTestId('trace-step-duration').textContent()
  await expect.poll(() => running.getByTestId('trace-step-duration').textContent(), { timeout: 5000 }).not.toBe(before)   // 화면 시계로 자란다
  // run 이 끝난다 — 사건 로그가 끝에 닿으면 Runs 가 확정 기록을 다시 읽고, Trace 는 한 번 더 읽어 끝난 꼴이 된다
  runs[RUN] = { trace: traceOf('claude_done'), events: [...TURN], done: true }
  await expect(timeline).toHaveAttribute('data-live', 'false', { timeout: 15000 })
  await expect(steps).toHaveCount(CLAUDE_KINDS.length)
  await expect(timeline.getByTestId('trace-summary')).toHaveText('11 steps · 36.5s · slowest Bash 12.5s')
  expect(seen.trace.length).toBeGreaterThanOrEqual(2)
})

test('a tool step opens to its target and output', async ({ page }) => {
  const { timeline } = await finishedRun(page, 'claude_done')
  const steps = timeline.getByTestId('trace-step')
  const bash = steps.nth(5)
  const head = bash.getByRole('button')
  await head.click()
  await expect(head).toHaveAttribute('aria-expanded', 'true')
  const details = bash.getByTestId('trace-step-details')
  await expect(details).toContainText('Targetnpm test')
  await expect(details).toContainText('Run the tests')
  await expect(details).toContainText('Output (first 12 of 24 lines)')
  await expect(details).toContainText("Error: ENOENT: no such file, open 'config.json'")
  await head.click()
  await expect(bash.getByTestId('trace-step-details')).toHaveCount(0)
  await expect(steps.nth(1).getByRole('button')).toHaveCount(0)        // 글 없는 생각은 펼칠 것이 없다
})

test('a Codex run labels its thinking as a summary and opens the whole summary', async ({ page }) => {
  const { timeline } = await finishedRun(page, 'codex_done')
  await expect(timeline.getByTestId('trace-coverage')).toHaveText('Thinking summary — raw thinking is not provided by Codex')
  const thought = timeline.getByTestId('trace-step').first()
  await expect(thought).toHaveAttribute('data-kind', 'thinking')
  await thought.getByRole('button').click()
  await expect(thought.getByTestId('trace-step-details')).toHaveText("**Planning the fix**\n\nI'll run the failing test first, then read the loader.")
  await expect(timeline.getByTestId('trace-step').nth(3)).toContainText('+4 -2')
})

test('an approval wait is its own step with the answer and how long it took', async ({ page }) => {
  const { timeline } = await finishedRun(page, 'approval_done')
  const wait = timeline.locator('[data-testid="trace-step"][data-kind="approval"]')
  await expect(wait).toContainText('Waiting for approval Bash rm -rf build')
  await expect(wait.getByTestId('trace-step-result')).toHaveText('Allowed')
  await expect(wait.getByTestId('trace-step-duration')).toHaveText('45.0s')
  await expect(timeline.getByTestId('trace-summary')).toHaveText('4 steps · 49.2s · slowest Bash 46.0s')
})

test('raw thinking and harnesses that report nothing are labeled honestly', async ({ page }) => {
  let pick = 'deepseek_done'
  const { timeline } = await finishedRun(page, () => pick)
  await expect(timeline.getByTestId('trace-coverage')).toHaveText('Thinking as streamed by DeepSeek API')
  // Canvas 로 갔다가 Trace 로 돌아오면 새로 읽는다
  pick = 'hermes_done'
  await page.getByTestId('run-view-canvas').click()
  await page.getByTestId('run-view-trace').click()
  const again = page.getByTestId('run-trace').getByTestId('trace-timeline')
  await expect(again.getByTestId('trace-coverage')).toHaveText('Hermes does not report its thinking · Hermes does not report tool steps')
  await expect(again.getByTestId('trace-step')).toHaveCount(1)
})

test('a run with several nodes heads each node with its agent and time', async ({ page }) => {
  const { timeline } = await finishedRun(page, 'team_done')
  const turns = timeline.getByTestId('trace-turn')
  await expect(turns).toHaveCount(2)
  await expect(turns.nth(0).locator('h4')).toHaveText('plan · Claude Code · 2.8s')
  await expect(turns.nth(1).locator('h4')).toHaveText('code · Codex · 7.2s')
  await expect(turns.nth(1).getByTestId('trace-step')).toHaveCount(3)
  await expect(timeline.getByTestId('trace-summary')).toHaveText('4 steps · 10.3s · slowest shell 5.5s')
})

test('a failed read says so and Retry loads the steps', async ({ page }) => {
  let answer = 503
  const { timeline } = await finishedRun(page, () => answer)
  await expect(timeline.getByRole('alert')).toHaveText("Couldn't load the traceRetry")
  answer = 'claude_done'
  await timeline.getByTestId('trace-retry').click()
  await expect(timeline.getByTestId('trace-step')).toHaveCount(CLAUDE_KINDS.length)
  await expect(timeline.getByRole('alert')).toHaveCount(0)
})

test('opening a run whose record is gone says so instead of an empty or stale page', async ({ page }) => {
  const runs = { 'chips-run-1': { trace: traceOf('claude_done'), events: [...TURN] } }
  await serveRuns(page, runs)
  await listRuns(page, [runRow('chips-run-2'), runRow('chips-run-1')])
  await page.goto('/')
  await openRuns(page)
  // 앞 run 을 연 뒤, 기록이 지워진 다른 run 을 연다 — 앞 run 의 상세가 남아 다른 run 을 보는 줄 모르고 읽지 않는다
  await openListedRun(page, 'chips-run-1')
  await expect(page.getByTestId('run-final-output')).toBeVisible()
  await page.getByTestId('run-view-trace').click()
  await expect(page.getByTestId('run-trace')).toBeVisible()
  await openListedRun(page, 'chips-run-2')
  await expect(page.getByTestId('run-missing')).toHaveText('This run was deleted or never saved')
  await expect(page.getByTestId('run-final-output')).toHaveCount(0)
  await expect(page.getByTestId('run-trace')).toHaveCount(0)
})

test('a run deleted after it was opened clears its detail when opened again with the same id', async ({ page }) => {
  const { runs } = await finishedRun(page, 'claude_done')
  await expect(page.getByTestId('run-final-output')).toBeVisible()
  await railItem(page, 'Chat').click()
  // 같은 run 이 그 사이 지워졌다 — 같은 id 라도 옛 상세 · Trace 를 남기지 않는다(교차 검토 1차 P2)
  runs[RUN] = { missing: true }
  await openRuns(page)
  await openListedRun(page)
  await expect(page.getByTestId('run-missing')).toHaveText('This run was deleted or never saved')
  await expect(page.getByTestId('run-final-output')).toHaveCount(0)
  await expect(page.getByTestId('run-trace')).toHaveCount(0)
})

test('the Trace of a running run rests while Runs is hidden and reads once more when Runs shows again', async ({ page }) => {
  const runs = { [RUN]: { trace: traceOf('claude_live'), events: [...HALF], done: false, detail: { status: 'running', final_output: '' } } }
  const seen = await serveRuns(page, runs)
  const live = [{ run_id: RUN, structure_name: 'Claude Code', query: 'Read the notes and run the check', elapsed: 4 }]
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: live } }))
  await page.goto('/')
  await openRuns(page)
  await page.getByTestId('live-runs').getByTestId('live-run-row').first().getByRole('button').first().click()   // 도는 run 의 줄(D701 - 옛 `Open` 글자)
  await page.getByTestId('run-view-trace').click()
  const timeline = page.getByTestId('run-trace').getByTestId('trace-timeline')
  await expect(timeline).toHaveAttribute('data-open', 'true')
  await expect(timeline).toHaveAttribute('data-live', 'true')
  await expect.poll(() => seen.trace.length).toBeGreaterThanOrEqual(1)
  // Runs 를 가린다 — 사건이 더 와도(Runs 의 사건 읽기는 계속 돈다) 가린 Trace 는 다시 읽지 않는다(교차 검토 1차 P2)
  await railItem(page, 'Chat').click()
  const before = seen.trace.length
  const pulls = seen.events.length
  runs[RUN] = { ...runs[RUN], events: [...TURN.slice(0, HALF.length + 2)] }
  await expect.poll(() => seen.events.length, { timeout: 10000 }).toBeGreaterThan(pulls + 1)
  await page.waitForTimeout(2500)                                                    // 다시 읽기 간격(1.5초)보다 길게
  expect(seen.trace.length).toBe(before)
  // 다시 Runs 를 보이면 한 번 더 읽는다
  runs[RUN] = { trace: traceOf('claude_done'), events: [...TURN], done: true }
  await openRuns(page)
  await expect.poll(() => seen.trace.length, { timeout: 10000 }).toBeGreaterThan(before)
  await expect(timeline).toHaveAttribute('data-live', 'false', { timeout: 15000 })
})
