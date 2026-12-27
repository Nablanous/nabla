// 실행의 대화 보기(D790) - 왼쪽에서 에이전트 하나를 고르면 오른쪽에 그가 맡은 일 · 한 일 · 답이 대화로 선다. 고르지 않으면 지금 일하는 에이전트를 따라간다.
// 사건과 기록은 픽스처가 답한다(sessionsFixture.js · swarmFixture.js) - 무엇이 어느 차례로 서는지는 tests/node/step-sessions.test.mjs, 엔진이 남기는 사건은 tests/engine/test_turn_steps.py 가 잰다.
import { expect, test } from './nablaTest.js'
import { pickTab } from './frame.js'
import { QUERY, RECORDS, RUN, broken, finished, serveSessions, waiting, working } from './sessionsFixture.js'
import { crowdedSwarm, folderOf, QUERY as AUDIT, quietEvents, RUN as SWARM_RUN, serveSwarm, sessionEvents } from './swarmFixture.js'

const view = (page) => page.getByTestId('run-sessions')
const row = (page, node) => page.locator(`[data-testid="session-row"][data-node="${node}"]`)
const session = (page) => page.getByTestId('session')
const rounds = (page) => page.getByTestId('session-round')

async function openRun(page, { done = false, query = QUERY } = {}) {
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')
  await page.getByTestId(done ? 'run-row' : 'live-run-row').filter({ hasText: query.slice(0, 20) }).getByRole('button').first().click()
  await page.getByTestId('run-view-sessions').click()
  await expect(view(page)).toBeVisible()
}
async function open(page, options, size = { width: 1440, height: 900 }) {
  await page.setViewportSize(size)
  const run = await serveSessions(page, options)
  await openRun(page, options)
  return run
}

test('opens on the agent at work and says what it does now', async ({ page }) => {
  await open(page, { events: working() })
  await expect(view(page)).toHaveAttribute('data-following', 'true')
  await expect(session(page)).toHaveAttribute('data-node', 'build')
  await expect(session(page).getByRole('heading', { name: 'Build' })).toBeVisible()
  // 목록 - 도는 단계는 호와 지난 시간, 끝난 단계는 걸린 시간, 아직인 단계는 아무 말이 없다
  await expect(row(page, 'build')).toHaveAttribute('data-state', 'running')
  await expect(row(page, 'build').getByRole('img', { name: 'Working' })).toBeVisible()
  await expect(row(page, 'build')).toContainText('Run the billing tests again')
  await expect(row(page, 'research').getByRole('img', { name: 'Working' })).toHaveCount(0)
  await expect(row(page, 'research')).toContainText(/\d+s/)
  await expect(row(page, 'review')).not.toContainText(/\d+s|Queued|Waiting/)
  // 한 일 - 마지막 몇 줄만 서고 앞의 일은 한 줄 뒤에 있다. 움직이는 줄은 하나뿐이다
  const work = session(page).getByTestId('work').last()
  await expect(work).toContainText(/Working for \d+/)
  await expect(work.locator('.shimmer-text')).toHaveCount(1)
  const failedTests = work.locator('[data-testid="work-row"][data-state="failed"]').filter({ hasText: 'Run the billing tests' })
  await expect(failedTests).toContainText('Failed')
  const before = await work.getByTestId('work-row').count()
  await work.getByTestId('work-earlier').click()
  await expect.poll(() => work.getByTestId('work-row').count()).toBeGreaterThan(before)
  // 줄을 누르면 준 것과 받은 것이 그 아래에 선다
  await failedTests.getByRole('button').click()
  await expect(work.getByTestId('work-detail')).toContainText('expected 1 row, got 0')
})

test('stays with the agent picked, and follows again when the working one is picked', async ({ page }) => {
  await open(page, { events: working() })
  await row(page, 'research').getByRole('button').click()
  await expect(session(page)).toHaveAttribute('data-node', 'research')
  await expect(view(page)).not.toHaveAttribute('data-following', 'true')
  await expect(session(page).getByTestId('session-given')).toContainText(QUERY)
  await expect(session(page).getByTestId('session-answer')).toContainText('What to build')
  // 끝난 일은 한 줄로 접혀 있고, 이름은 한 자리에만 있다
  const fold = session(page).getByTestId('work-toggle')
  await expect(fold).toHaveText(/^Worked for \d+/)
  await expect(session(page).getByTestId('work-row')).toHaveCount(0)
  await fold.click()
  await expect(session(page).getByTestId('work-row').filter({ hasText: 'WebSearch' })).toHaveCount(0)
  await expect(session(page).getByTestId('work-row').first()).toBeVisible()
  // 아직 시작하지 않은 단계는 무엇을 기다리는지 말한다
  await row(page, 'review').getByRole('button').click()
  await expect(session(page)).toContainText('Starts after Build')
  await expect(session(page).getByTestId('session-message')).toHaveCount(0)
  await row(page, 'build').getByRole('button').click()
  await expect(view(page)).toHaveAttribute('data-following', 'true')
})

test('opens the session of an agent that the agent started', async ({ page }) => {
  await open(page, { events: working() })
  const agents = page.getByTestId('session-subagent')
  await expect(agents).toHaveCount(2)
  await agents.filter({ hasText: 'Write tests for the filter' }).getByRole('button').click()
  const sub = page.getByTestId('subagent-session')
  await expect(sub).toHaveAttribute('data-state', 'running')
  await expect(sub.getByTestId('session-given')).toContainText('Write tests for useInvoiceSearch')
  await expect(sub.getByTestId('work-row').filter({ hasText: 'useInvoiceSearch.test.ts' })).toBeVisible()
  await expect(sub.getByTestId('session-message')).toHaveCount(0)
  await sub.getByRole('button', { name: 'Back to Build' }).click()
  await expect(session(page)).toHaveAttribute('data-node', 'build')
  // 대화 속의 줄도 같은 대화를 연다 - 끝난 것은 답까지 있다
  await session(page).getByTestId('work-earlier').click()
  await session(page).locator('[data-testid="work-row"][data-kind="agent"]').filter({ hasText: 'Check the empty state' }).getByRole('button').click()
  await expect(sub.getByTestId('session-answer')).toContainText('offers to clear the search')
})

test('a finished run reads round by round, down to what the person said', async ({ page }) => {
  await open(page, { events: finished(), done: true, detail: { status: 'completed', node_executions: RECORDS } })
  await expect(session(page)).toHaveAttribute('data-node', 'ship')
  await expect(page.getByTestId('session-verdict')).toHaveText('Approved: Looks good on my phone too')
  await row(page, 'build').getByRole('button').click()
  await expect(rounds(page)).toHaveCount(2)
  await expect(rounds(page).nth(0)).toContainText('Round 1')
  await expect(rounds(page).nth(0).getByTestId('session-given')).toContainText('What to build')
  // 되돌려받은 회차는 검토한 에이전트가 넘긴 글로 시작한다 - JSON 이 아니라 이름과 값이다
  const second = rounds(page).nth(1).getByTestId('session-given')
  await expect(second).toContainText('Review')
  await expect(second).toContainText('The empty state has no text.')
  await expect(second).not.toContainText('{')
  await expect(rounds(page).nth(1).getByTestId('session-answer')).toContainText('No results')
})

test('a step that waits for the person asks in its own session', async ({ page }) => {
  await open(page, { events: waiting() })
  const sent = []
  await page.route(`**/api/runs/${RUN}/nodes/ship/approve`, (route) => { sent.push(route.request().postDataJSON()); return route.fulfill({ json: { ok: true } }) })
  await expect(session(page)).toHaveAttribute('data-node', 'ship')
  await expect(row(page, 'ship')).toContainText('Needs you')
  const ask = session(page).getByTestId('approve-box')
  await expect(ask).toContainText('The billing search is ready. Put it live?')
  await ask.getByLabel('Approval note').fill('Ship it')
  await ask.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect.poll(() => sent).toEqual([expect.objectContaining({ text: 'Ship it' })])
})

test('a failed step says why, once', async ({ page }) => {
  const failed = { ...RECORDS[1], status: 'failed', output_raw: '', error: 'The agent stopped before it answered' }
  await open(page, { events: broken(), done: true, detail: { status: 'failed', node_executions: [RECORDS[0], failed] } })
  await expect(session(page)).toHaveAttribute('data-node', 'build')
  await expect(row(page, 'build')).toContainText('Failed')
  await expect(session(page).getByTestId('session-failure')).toHaveText('The agent stopped before it answered')
  await expect(session(page).getByTestId('session-answer')).toHaveCount(0)
  await row(page, 'review').getByRole('button').click()
  await expect(session(page)).toContainText('Did not run')
})

test('a finished agent answers in the same conversation', async ({ page }) => {
  await open(page, { events: finished(), done: true, detail: { status: 'completed', node_executions: RECORDS } })
  const asked = []
  await page.route(`**/api/runs/${RUN}/nodes/research/chat`, (route) => {
    asked.push(route.request().postDataJSON())
    return route.fulfill({ json: { ok: true, mode: 'resume', delivery: null, answer: 'The orders page: `src/orders/OrderTable.tsx`.', ts: '2026-12-23T00:00:00Z' } })
  })
  await row(page, 'research').getByRole('button').click()
  const box = session(page).getByTestId('session-message').getByRole('textbox')
  await box.fill('Which page did you copy the pattern from?')
  await box.press('Enter')
  const talk = session(page).getByTestId('session-talk')
  await expect(talk).toContainText('Which page did you copy the pattern from?')
  await expect(talk.getByTestId('session-answer')).toContainText('src/orders/OrderTable.tsx')
  expect(asked).toEqual([{ message: 'Which page did you copy the pattern from?' }])
  // 다른 에이전트를 보고 와도 주고받은 말은 남는다
  await row(page, 'review').getByRole('button').click()
  await expect(session(page).getByTestId('session-talk')).toHaveCount(0)
  await row(page, 'research').getByRole('button').click()
  await expect(session(page).getByTestId('session-talk')).toHaveCount(1)
})

test('in a narrow place the list stands behind the name', async ({ page }) => {
  await open(page, { events: working() }, { width: 900, height: 800 })
  await expect(page.getByTestId('session-list')).toBeHidden()
  await session(page).getByRole('button', { name: 'Build' }).click()
  await page.getByRole('menuitem', { name: 'Research' }).click()
  await expect(session(page)).toHaveAttribute('data-node', 'research')
})

test('a swarm of hundreds lists the sessions that work first, and opens the rest a page at a time', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await serveSwarm(page, { doc: crowdedSwarm(600, 300, 60) })
  await openRun(page, { query: AUDIT })
  const lines = page.getByTestId('session-list').getByTestId('session-row')
  await expect(page.getByTestId('sessions-busy')).toHaveText('20 more working')
  await expect(page.getByTestId('sessions-more')).toHaveText('301 finished')              // 조각 300 과 일을 나눈 호출 하나
  const first = await lines.count()
  expect(first).toBeLessThanOrEqual(42)
  await page.getByTestId('sessions-busy').click()
  await expect(lines).toHaveCount(first + 20)
  await page.getByTestId('sessions-more').click()
  await expect(lines).toHaveCount(first + 220)
  await page.getByRole('button', { name: 'Show 101 more' }).click()
  await expect(lines).toHaveCount(first + 321)
  await page.getByTestId('sessions-more').click()
  await expect(lines).toHaveCount(first + 20)
})

// 앞부분만 남긴 기록(D851) - 전문은 부른 것의 폴더에 있다
const lightRecords = (doc) => doc.items.map((item) => {
  const node = item.attempts[0].instance
  return { node, iteration: 1, status: 'ok', seconds: 12, prompt_composed: '', output_raw: `Beginning of ${item.id}`, texts: { folder: node.replace('#', '_'), cut: ['prompt', 'output'] } }
})

test('a very large run keeps only the beginnings of the answers, and reads the rest of the session that is opened', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const doc = crowdedSwarm(600, 600, 0)
  await serveSwarm(page, { doc, done: true, detail: { node_executions: lightRecords(doc) } })
  const asked = []
  let gone = false
  await page.route(`**/api/runs/${SWARM_RUN}/texts/*`, (route) => {
    const folder = route.request().url().split('/').pop()
    asked.push(folder)
    return gone ? route.fulfill({ status: 404, json: { detail: 'The full text of this call is not available' } })
      : route.fulfill({ json: { prompt: `What ${folder} was sent`, output: `Beginning of ${folder.split('_')[1]}, and its end` } })
  })
  await openRun(page, { done: true, query: AUDIT })
  await page.getByTestId('sessions-more').click()
  await row(page, 'codex#piece-1').getByRole('button').click()
  const answer = session(page).getByTestId('session-answer')
  await expect(answer).toContainText('Beginning of piece-1, and its end')
  await expect(answer).not.toContainText('Only the beginning was kept')
  // 전문이 사라졌으면 남은 앞부분을 보이고 그렇다고 말한다
  gone = true
  await row(page, 'claude#piece-2').getByRole('button').click()
  await expect(answer).toContainText('Beginning of piece-2')
  await expect(answer).toContainText('Only the beginning was kept')
  expect(asked).toEqual(['codex_piece-1', 'claude_piece-2'])
})

test('in a very large run the words of an agent are read while its session is open', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const doc = crowdedSwarm(600, 300, 60)
  await serveSwarm(page, { doc, events: quietEvents(doc) })
  const said = { 'codex#piece-301': [{ kind: 'say', text: 'I read ' }, { kind: 'say', text: 'module 301 fir' }], 'claude#piece-302': [{ kind: 'say', text: 'Module 302 has no tests.' }] }
  const asked = []
  await page.route(`**/api/runs/${SWARM_RUN}/texts/*`, (route) => {
    const url = new URL(route.request().url())
    const node = Object.keys(said).find((id) => folderOf(id) === url.pathname.split('/').pop())
    asked.push(node)
    return route.fulfill({ json: { stream: said[node].slice(Number(url.searchParams.get('since'))), done: false } })
  })
  await openRun(page, { query: AUDIT })
  await row(page, 'codex#piece-301').getByRole('button').click()
  await expect(session(page)).toContainText('I read module 301 fir')
  // 마지막 줄은 자라고 그 뒤에 새 줄이 선다 - 앞서 받은 글이 두 번 서지 않는다
  said['codex#piece-301'][1] = { kind: 'say', text: 'module 301 first.' }
  said['codex#piece-301'].push({ kind: 'tool', tool: 'Read', target: 'src/module_301.py', call_id: 'c1' })
  await expect(session(page).getByTestId('work-row').filter({ hasText: 'module_301.py' })).toBeVisible()
  await expect(session(page).getByText('I read module 301 first.', { exact: true })).toHaveCount(1)
  await row(page, 'claude#piece-302').getByRole('button').click()
  await expect(session(page)).toContainText('Module 302 has no tests.')
  await expect(session(page)).not.toContainText('module 301')
  expect(new Set(asked)).toEqual(new Set(Object.keys(said)))                      // 도는 예순 가운데 연 둘의 말만 읽는다
})

test('an agent with hundreds of records shows the last ones, and the earlier ones when asked', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const doc = crowdedSwarm(600, 600, 0)
  const records = lightRecords(doc)
  const own = records.filter(({ node }) => node.startsWith('codex#'))
  await serveSwarm(page, { doc, done: true, detail: { node_executions: records } })
  const asked = []
  await page.route(`**/api/runs/${SWARM_RUN}/texts/*`, (route) => {
    asked.push(route.request().url().split('/').pop())
    return route.fulfill({ json: { prompt: 'What was sent', output: 'The whole answer' } })
  })
  await openRun(page, { done: true, query: AUDIT })
  await page.getByTestId('run-view-canvas').click()
  await page.locator('.react-flow__node[data-id="codex"]:visible').click()
  const record = page.getByTestId('node-panel').getByTestId('node-exec')
  await expect(record).toHaveCount(20)
  await expect(record.last()).toContainText('The whole answer')            // 마지막 것만 펼쳐 있고, 전문도 그것만 읽는다
  expect([...new Set(asked)]).toEqual([own.at(-1).texts.folder])
  await page.getByRole('button', { name: `Show earlier records (${own.length - 20})` }).click()
  await expect(record).toHaveCount(70)
  await expect(page.getByRole('button', { name: `Show earlier records (${own.length - 70})` })).toBeVisible()
})

test('a swarm shows its sessions under the coordinator, the finished ones folded', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await serveSwarm(page, { events: sessionEvents() })
  await openRun(page, { query: AUDIT })
  await expect(row(page, 'codex#totals')).toHaveAttribute('data-state', 'running')
  const more = page.getByTestId('sessions-more')
  await expect(more).toHaveText(/^\d+ finished$/)
  await expect(row(page, 'reviewer#routes')).toHaveCount(0)
  await more.click()
  // 되돌려받아 이어서 한 조각은 한 세션의 두 회차다
  await row(page, 'reviewer#routes').getByRole('button').click()
  await expect(rounds(page)).toHaveCount(2)
  await expect(rounds(page).nth(0).getByTestId('session-given')).toContainText('Name the file and the line.')
  await expect(rounds(page).nth(1).getByTestId('session-answer')).toContainText('line 48 sets the cookie')
  // 코디네이터의 대화에는 맡긴 일이 한 줄씩 서고, 누르면 그 세션이 열린다
  await row(page, 'coordinator').getByRole('button').click()
  const handed = session(page).locator('[data-testid="work-row"][data-kind="agent"]').filter({ hasText: 'Recount the invoice totals' })
  await handed.getByRole('button').click()
  await expect(session(page)).toHaveAttribute('data-node', 'codex#totals')
})
