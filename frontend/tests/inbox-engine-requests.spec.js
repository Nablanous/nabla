// Inbox 의 엔진 줄(D651 3단계 - 설계 §4.8) - Nabla 가 만든 채팅 엔진 스레드(위임 Task · 터미널 대화)에서 사람의 답을 기다리는 요청이 Inbox 에 선다.
// 엔진이 서 있으므로 Inbox 는 Chat 안의 런타임 페이지에 놓인 Nabla 화면이다(D660 · D685 M3 - 카드는 그 보기 안에서 잰다).
// 기다리는 요청(`GET /api/engine/requests`)과 답(`POST /api/engine/threads/{thread}/requests/{request}`)은 engineFixture.js 가 가짜로 답하고, 엔진 칸(`/api/engine/status` ·
// `/api/engine/embed`)과 Chat 의 런타임도 가짜다 - 실제 엔진 · 모델 호출은 없다. Inbox 의 다른 수(보고 · Task · 도는 run · 승인 · 앱 요청 · handoff · 봇 대화 · 계획)는 0 으로 스텁해
// Inbox 의 수(런타임 사이드바의 Inbox 줄이 읽는 호스트의 `badges`)가 엔진 줄만 센다.
//
// 재는 것
//   · 승인류(`answer: approve`)는 카드에서 Chat 의 카드와 같은 말(Allow once · Deny)로 답한다 - 몸은 `{decision}` 이고 요청 id 는 경로 조각으로 부호화된다. 답한 뒤 카드는 그렇다고 말하고 다음 읽기에 사라진다.
//   · Inbox 의 수가 엔진 줄을 센다.
//   · 연결이 맡긴 Task 스레드의 Allow once 는 브라우저 세션만이다 - 서버의 403 `needs: session` 이면 까닭이 서고 셸의 로그인 덮개가 열리며 보낸 것으로 치지 않는다.
//   · 엔진 화면에서 먼저 답했으면(늦은 답의 409 `request_not_pending`) 카드가 이미 답했다고 말하고 줄이 사라진다.
//   · 글 답이 필요한 것 · 엔진 화면에서만 답하는 것은 답 단추 없이 `Open in Chat` 이고, 누르면 셸이 그 스레드를 런타임에 맡긴다(손잡이의 `openThread`).
// 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py inbox-engine-requests.spec.js
import { test, expect } from '@playwright/test'
import { stubAdoptAll } from './adoptAll.js'
import { engineRequest, engineStatus, engineSurface, engineViewsReady, hostValue, runtimeCalls, stubEngineChat, stubEngineRequests } from './engineFixture.js'
import { needRows, openInbox as openFullInbox, openNeed, pickTab, quietInbox } from './frame.js'

const TASK_THREAD = '0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90'
const TUI_THREAD = '7a3f9c21-0b4e-4d6a-8c2f-5e1d9b7a3c60'
const COMMAND = engineRequest('req:command:1')
const FILE = engineRequest('req:file:2', { kind: 'file-change', title: 'Edit a file', detail: 'src/login.js', createdAt: '2026-11-17T01:00:05Z' })
const QUESTION = engineRequest('req:ask:3', { threadId: TUI_THREAD, kind: 'user_input', title: '', detail: 'Which branch should I use?', answer: 'questions',
  caller: { kind: 'tui', key: null, label: 'Release prep' }, agent: { name: 'Claude Code', agentId: null, rosterAgent: 'claude' }, acceptNeedsSession: false })
const SIGN_IN = engineRequest('req:auth:4', { kind: 'auth_refresh', title: 'Sign in again', detail: '', answer: 'none' })
const choice = (value, description = value) => ({ value, label: value, description })
const ask = (id, questions, extra = {}) => engineRequest(id, { kind: 'user_input', title: questions[0].header, detail: questions.map((q) => q.question).join(' '),
  answer: 'questions', questions, ...extra })
const BRANCH = ask('req:ask:5', [{ id: 'branch', header: 'Branch', question: 'Which branch should I use?', multiSelect: false,
  options: [choice('main', 'What users run'), choice('dev (Recommended)')] }])
const PUBLISH = ask('req:ask:6', [{ id: 'publish', header: 'Publish', question: 'Publish the draft now?', multiSelect: false, options: [choice('Yes'), choice('No')] }],
  { threadId: TUI_THREAD, caller: QUESTION.caller, agent: QUESTION.agent })
const SETUP = ask('req:ask:7', [
  { id: 'language', header: 'Language', question: 'Which language?', multiSelect: false, options: [choice('English'), { ...choice(''), label: 'Either' }] },
  { id: 'checks', header: 'Checks', question: 'Which checks?', multiSelect: true, options: [choice('Unit tests'), choice('Lint'), choice('Type check')] }])
const SESSION_SENTENCE = "Answer this from the Nabla app on this computer. A delegated task's requests need a browser session."

const inbox = (page) => engineSurface(page, 'inbox')
const section = (page) => inbox(page).getByTestId('inbox-agents-waiting')
const cards = (page) => inbox(page).getByTestId('engine-request-card')
const card = (page, row) => inbox(page).locator(`[data-testid="engine-request-card"][data-request="${row.requestId}"]`)
const choices = (page, row) => card(page, row).getByTestId('engine-request-choice')
const open = (page, row) => openNeed(page, `agent:engine:${row.threadId}:${row.requestId}`)
// 런타임 사이드바의 Inbox 줄이 읽는 수 - 호스트의 `badges` 의 `inbox.count`
const engineCount = async (page) => (await hostValue(page, 'badges'))?.inbox?.count

async function openInbox(page, options) {
  await stubAdoptAll(page)
  await quietInbox(page)
  const chat = await stubEngineChat(page)
  const engine = await stubEngineRequests(page, options)
  await page.goto('/')
  await engineViewsReady(page)                                                            // Chat 의 런타임이 섰다
  await pickTab(page, 'Inbox')                                                            // Chat 에 머물며 런타임이 Inbox 페이지를 연다(D660)
  await expect(inbox(page).getByTestId('inbox-tab')).toBeVisible()
  return { engine, chat }
}

test('an engine approval shows its agent, task and command, counts in the Inbox, and Allow once answers it', async ({ page }) => {
  const { engine } = await openInbox(page, { requests: [COMMAND] })
  const row = card(page, COMMAND)
  await expect(row).toBeVisible()
  await expect(needRows(page)).toHaveText(['Run this?Code reviewerAllow'])
  await expect(row.getByTestId('engine-request-title')).toHaveText('Run this?')               // Chat 의 카드와 같은 물음이다
  await expect(row.locator('.chip')).toHaveCount(0)                                        // 머리에는 제목과 에이전트뿐 - 종류 알약이 없다
  await expect(row).toContainText('Code reviewer')
  await expect(row.getByTestId('engine-request-caller')).toHaveText('Task · Fix the login redirect')
  await expect(row.getByTestId('engine-request-detail')).toHaveText('npm test')
  await expect(row.getByRole('button', { name: 'Open in Tasks', exact: true })).toBeVisible()
  // 수는 엔진 사이드바의 Inbox 줄에 선다 - 그 줄이 보이는 동안 레일의 Chat 항목은 세지 않는다(D900)
  await expect.poll(() => engineCount(page)).toBe(1)
  await expect(page.getByTestId('rail-chat').getByTestId('tab-badge')).toHaveCount(0)

  await row.getByRole('button', { name: 'Allow once', exact: true }).click()
  await expect(row.getByTestId('engine-request-done')).toHaveText('Allowed. The agent goes on.')
  await expect(row.getByTestId('engine-request-approve')).toHaveCount(0)
  expect(engine.answers).toEqual([{ thread: TASK_THREAD, request: 'req:command:1', path: `/api/engine/threads/${TASK_THREAD}/requests/req%3Acommand%3A1`,
    body: { decision: 'accept' } }])
  // 서버가 그 요청을 걷었다 - 다음 읽기에서 카드도 구역도 사라지고 수가 빈다
  await expect(cards(page)).toHaveCount(0, { timeout: 10000 })
  await expect(section(page)).toHaveCount(0)
  await expect.poll(() => engineCount(page)).toBe(0)
})

test('Allow once on a delegated task needs a browser session: the reason shows, the sign-in gate opens and nothing counts as sent', async ({ page }) => {
  const { engine } = await openInbox(page, {
    requests: [COMMAND],
    answer: () => ({ status: 403, json: { detail: SESSION_SENTENCE, needs: 'session' } }),
  })
  const row = card(page, COMMAND)
  await row.getByTestId('engine-request-approve').click()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  await expect(row.getByTestId('engine-request-error')).toContainText("Couldn't send your answer — sign in to Nabla in the browser to do this")
  await expect(row.getByTestId('engine-request-error')).toContainText(SESSION_SENTENCE)                 // 서버의 문장은 접힌 Details 에 그대로 있다
  await expect(row.getByTestId('engine-request-done')).toHaveCount(0)
  await expect(row.getByTestId('engine-request-approve')).toHaveText('Allow once')
  expect(engine.answers.map((a) => a.body)).toEqual([{ decision: 'accept' }])
})

test('Deny answers with its decision, and a late answer says it was already answered and the row leaves', async ({ page }) => {
  const { engine } = await openInbox(page, {
    requests: [COMMAND, FILE],
    // 둘째 줄은 엔진 화면에서 먼저 답했다 - 서버는 409 이고 Inbox 의 표에서도 걷는다
    answer: ({ request, forget }) => {
      forget()
      if (request === FILE.requestId) {
        const message = 'This request is no longer waiting for an answer.'
        return { status: 409, json: { error: { code: 'request_not_pending', message }, detail: message } }
      }
      return { json: { requestId: request, status: 'answered' } }
    },
  })
  await expect(needRows(page)).toHaveCount(2)
  await expect(cards(page)).toHaveCount(1)
  await card(page, COMMAND).getByRole('button', { name: 'Deny', exact: true }).click()
  await expect(card(page, COMMAND).getByTestId('engine-request-done')).toHaveText('Denied. The agent decides what to do next.')
  await open(page, FILE)
  const late = card(page, FILE)
  await expect(late.getByTestId('engine-request-title')).toHaveText('Edit files?')
  await late.getByTestId('engine-request-approve').click()
  await expect(late.getByTestId('engine-request-done')).toHaveText('This was already answered.')
  await expect(late.getByTestId('engine-request-error')).toHaveCount(0)
  expect(engine.answers.map((a) => [a.request, a.body])).toEqual([['req:command:1', { decision: 'decline' }], ['req:file:2', { decision: 'accept' }]])
  await expect(cards(page)).toHaveCount(0, { timeout: 10000 })
})

test('a request that needs a written answer offers only Open in Chat, which opens that thread in the Chat tab', async ({ page }) => {
  const { engine, chat } = await openInbox(page, { requests: [QUESTION, SIGN_IN] })
  const question = card(page, QUESTION)
  await expect(question.getByTestId('engine-request-title')).toHaveText('Question')       // 엔진이 제목을 안 주면 종류의 낱말이 제목이다
  await expect(question).toContainText('Claude Code')
  await expect(question.getByTestId('engine-request-caller')).toHaveText('Terminal chat · Release prep')
  await expect(question.getByTestId('engine-request-detail')).toHaveText('Which branch should I use?')
  await expect(question.getByTestId('engine-request-note')).toHaveText('Answer this in Chat.')
  await expect(question.getByTestId('engine-request-approve')).toHaveCount(0)
  await expect(question.getByTestId('engine-request-decline')).toHaveCount(0)
  await expect(question.getByRole('button', { name: 'Open in Tasks', exact: true })).toHaveCount(0)   // 터미널 대화는 Task 가 아니다
  await open(page, SIGN_IN)
  const signIn = card(page, SIGN_IN)
  await expect(signIn.getByTestId('engine-request-title')).toHaveText('Sign in again')
  await expect(signIn.getByTestId('engine-request-note')).toHaveText('Answer this in Chat.')
  await expect(signIn.getByTestId('engine-request-approve')).toHaveCount(0)

  // 런타임은 이미 섰다 - 그 Inbox 보기 안의 Open in Chat 은 셸에 맡겨지고 셸이 그 스레드를 런타임에 맡긴다(D660 5)
  await open(page, QUESTION)
  await question.getByRole('button', { name: 'Open in Chat', exact: true }).click()
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([TUI_THREAD])
  await expect(page.getByTestId('fake-runtime-chat')).toBeVisible()
  expect(chat.embed).toBe(1)
  expect(engine.answers).toEqual([])
})

test('a question with choices shows the recommended one first, and picking one answers it', async ({ page }) => {
  const { engine } = await openInbox(page, { requests: [BRANCH] })
  const row = card(page, BRANCH)
  await expect(row.getByTestId('engine-request-question')).toHaveText('Which branch should I use?')
  await expect(choices(page, BRANCH)).toHaveText([/^dev Recommended/, /^main What users run/])
  await choices(page, BRANCH).first().click()
  await expect(row.getByTestId('engine-request-done')).toHaveText('Answered: dev')
  await expect(choices(page, BRANCH)).toHaveCount(0)
  expect(engine.answers).toEqual([{ thread: TASK_THREAD, request: 'req:ask:5', path: `/api/engine/threads/${TASK_THREAD}/requests/req%3Aask%3A5`,
    body: { answers: { branch: 'dev (Recommended)' } } }])
  await expect(cards(page)).toHaveCount(0, { timeout: 10000 })
})

test('a question answered in Chat leaves the Inbox, and the next one takes its place', async ({ page }) => {
  const { engine } = await openInbox(page, { requests: [BRANCH] })
  await card(page, BRANCH).getByRole('button', { name: 'Open in Chat', exact: true }).click()
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([TASK_THREAD])
  engine.requests = [PUBLISH]
  await pickTab(page, 'Inbox')
  await expect(choices(page, PUBLISH)).toHaveCount(2, { timeout: 10000 })
  await expect(card(page, BRANCH)).toHaveCount(0)
})

test('a number key answers only the question in use', async ({ page }) => {
  const { engine } = await openInbox(page, { requests: [BRANCH, PUBLISH] })
  const hint = (row) => choices(page, row).first().getByText('1', { exact: true })
  await expect(choices(page, BRANCH)).toHaveCount(2)
  await page.keyboard.press('1')
  await page.getByTestId('rail-chat').press('1')
  await expect(hint(BRANCH)).toBeHidden()
  await card(page, BRANCH).getByTestId('engine-request-question').click()
  await expect(hint(BRANCH)).toBeVisible()
  await page.keyboard.press('2')
  await expect(card(page, BRANCH).getByTestId('engine-request-done')).toHaveText('Answered: main')
  await page.keyboard.press('2')
  await open(page, PUBLISH)
  await expect(hint(PUBLISH)).toBeHidden()
  await card(page, PUBLISH).getByRole('button', { name: 'Open in Chat', exact: true }).press('2')
  await expect(card(page, PUBLISH).getByTestId('engine-request-done')).toHaveText('Answered: No')
  expect(engine.answers.map((a) => a.body.answers)).toEqual([{ branch: 'main' }, { publish: 'No' }])
})

test('a number does not pick a choice that is partly out of view', async ({ page }) => {
  const { engine } = await openInbox(page, { requests: [BRANCH] })
  const first = choices(page, BRANCH).first()
  await card(page, BRANCH).getByTestId('engine-request-question').click()
  const size = page.viewportSize()
  const { y, height } = await first.boundingBox()
  await page.setViewportSize({ ...size, height: Math.floor(y + height * 0.8) })
  await expect(first).toBeInViewport({ ratio: 0.6 })
  await expect(first).not.toBeInViewport({ ratio: 1 })
  await page.keyboard.press('1')
  await page.setViewportSize(size)
  await expect(choices(page, BRANCH).last()).toBeInViewport({ ratio: 1 })
  await page.keyboard.press('2')
  await expect(card(page, BRANCH).getByTestId('engine-request-done')).toHaveText('Answered: main')
  expect(engine.answers).toHaveLength(1)
})

test('several questions are sent together once each has an answer', async ({ page }) => {
  const { engine } = await openInbox(page, { requests: [SETUP] })
  const send = card(page, SETUP).getByTestId('engine-request-send')
  await card(page, SETUP).getByTestId('engine-request-question').first().click()
  await page.keyboard.press('2')
  await expect(send).toBeDisabled()
  for (const key of ['3', '5', '4', '3']) await page.keyboard.press(key)
  expect(engine.answers).toEqual([])
  await send.click()
  await expect(card(page, SETUP).getByTestId('engine-request-done')).toHaveText('Answered: Either, Lint, Type check')
  expect(engine.answers.map((a) => a.body)).toEqual([{ answers: { language: '', checks: ['Type check', 'Lint'] } }])
})

test('answers the server refuses stay picked', async ({ page }) => {
  let reply
  const { engine } = await openInbox(page, { requests: [SETUP], answer: () => new Promise((resolve) => { reply = resolve }) })
  for (const i of [0, 3]) await choices(page, SETUP).nth(i).click()
  await card(page, SETUP).getByTestId('engine-request-send').click()
  await choices(page, SETUP).last().dispatchEvent('click')
  await expect.poll(() => engine.answers.length).toBe(1)
  reply({ status: 403, json: { detail: SESSION_SENTENCE, needs: 'session' } })
  await expect(card(page, SETUP).getByTestId('engine-request-error')).toContainText("Couldn't send your answer")
  await expect(card(page, SETUP).locator('[aria-pressed="true"]')).toHaveText([/^English/, /^Lint/])
  await expect(card(page, SETUP).getByTestId('engine-request-send')).toBeEnabled()
})

test('an answer is sent once, and one that could not be sent shows a red error and can be picked again', async ({ page }) => {
  let reply
  const { engine } = await openInbox(page, { requests: [BRANCH], answer: () => new Promise((resolve) => { reply = resolve }) })
  const error = card(page, BRANCH).getByTestId('engine-request-error')
  await choices(page, BRANCH).first().press('1')
  await expect(choices(page, BRANCH).first()).toContainText('Sending…')
  await page.keyboard.press('2')
  await choices(page, BRANCH).last().dispatchEvent('click')
  await expect.poll(() => engine.answers.length).toBe(1)
  reply({ status: 502, json: { detail: 'The chat engine did not answer.' } })
  await expect(error).toContainText("Couldn't send your answer")
  await expect(error).toHaveClass(/text-err/)
  await expect(card(page, BRANCH).getByTestId('engine-request-done')).toHaveCount(0)
  expect(engine.answers).toHaveLength(1)
  await page.keyboard.press('2')
  await expect.poll(() => engine.answers.length).toBe(2)
  reply({ json: { requestId: BRANCH.requestId, status: 'answered' } })
  await expect(card(page, BRANCH).getByTestId('engine-request-done')).toHaveText('Answered: main')
  await expect(error).toHaveCount(0)
})

test('an answer that did not reach the agent shows a red error and opens in Chat', async ({ page }) => {
  const { engine } = await openInbox(page, { requests: [BRANCH], answer: ({ request }) => ({ json: { requestId: request, status: 'answered' } }) })
  await choices(page, BRANCH).first().click()
  await expect(card(page, BRANCH).getByTestId('engine-request-done')).toHaveText('Answered: dev')
  engine.requests = [{ ...BRANCH, status: 'undelivered', answer: 'none', questions: [] }]
  const error = card(page, BRANCH).getByTestId('engine-request-error')
  await expect(error).toHaveText('Your answer may not have reached the agent.', { timeout: 10000 })
  await expect(error).toHaveClass(/text-err/)
  await expect(card(page, BRANCH).getByTestId('engine-request-done')).toHaveCount(0)
  await expect(card(page, BRANCH).getByTestId('engine-request-detail')).toHaveText('Which branch should I use?')
  await card(page, BRANCH).getByRole('button', { name: 'Open in Chat', exact: true }).click()
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([TASK_THREAD])
})

// ── 대화에 묻힌 계획 · 질문 카드(D912) ────────────────────────────────────────────
const PLAN_THREAD = 'thread:project:demo:encoded%3A1'
const PLAN_ITEM = 'turn-item:run:encoded%3Aplan-1'
const ASK_ITEM = 'turn-item:run:encoded%3Aask-2'

function openCardDoc(itemId, extra = {}) {
  return {
    itemId,
    threadId: PLAN_THREAD,
    threadTitle: 'Build the design team',
    instanceId: 'nabla-reviewer',
    tool: 'nabla_build_agent',
    names: ['CAD Designer'],
    count: 1,
    question: null,
    shownAt: '2026-12-31T10:15:00.000Z',
    wroteAfter: false,
    sender: { id: 'agent:reviewer', name: 'Code Reviewer', agent_id: 'reviewer' },
    ...extra,
  }
}

async function stubOpenCards(page, { cards = [], list = null, dismiss = null } = {}) {
  const state = { cards: cards.map((row) => ({ ...row })), reads: 0, dismisses: [] }
  await page.route((url) => ['/api/engine/open-cards', '/api/engine/open-cards/dismiss'].includes(url.pathname), (route) => {
    const req = route.request()
    if (req.method() === 'GET') {
      state.reads += 1
      if (list) {
        const out = typeof list === 'function' ? list(state.reads) : list
        return route.fulfill({ status: out.status || 200, json: out.json })
      }
      return route.fulfill({ json: { cards: state.cards } })
    }
    const { itemId } = req.postDataJSON()
    state.dismisses.push(itemId)
    if (dismiss) {
      const out = dismiss(itemId)
      return route.fulfill({ status: out.status || 200, json: out.json })
    }
    state.cards = state.cards.filter((row) => row.itemId !== itemId)
    return route.fulfill({ json: { ok: true, dismissed: true } })
  })
  return state
}

async function openInboxWithCards(page, { cards = [], list = null, dismiss = null, requests = [], chatOptions = {} } = {}) {
  await stubAdoptAll(page)
  await quietInbox(page)
  const chat = await stubEngineChat(page, chatOptions)
  const engine = await stubEngineRequests(page, { requests })
  const openCards = await stubOpenCards(page, { cards, list, dismiss })
  await page.goto('/')
  if (!chatOptions.statuses || chatOptions.statuses[0]?.reachable !== false) {
    await engineViewsReady(page)
    await pickTab(page, 'Inbox')
    await expect(inbox(page).getByTestId('inbox-tab')).toBeVisible()
    return { chat, engine, openCards, scope: inbox(page) }
  }
  await openFullInbox(page)
  return { chat, engine, openCards, scope: page }
}

test('a waiting Chat plan card shows in Inbox with its framed runtime page, counts, and clears within 3s once answered', async ({ page }) => {
  const first = openCardDoc(PLAN_ITEM)
  const second = openCardDoc(ASK_ITEM, { tool: 'nabla_build_ask', names: [], count: 0, question: 'Which repo should we target?' })
  const { openCards, scope } = await openInboxWithCards(page, { cards: [first, second] })

  await expect(needRows(scope, 'card')).toHaveText([
    'Create CAD Designer?Code ReviewerReview',
    'Which repo should we target?Code ReviewerAnswer',
  ])
  await expect.poll(() => engineCount(page)).toBe(2)

  const panel = scope.getByTestId('open-card')
  await expect(panel.getByTestId('open-card-sender')).toHaveText('Code Reviewer')
  await expect(panel.getByTestId('open-card-thread')).toHaveText('Build the design team')
  await expect(panel.getByTestId('open-card-wrote-after')).toHaveCount(0)
  const expectedPath = `/nabla/card/${encodeURIComponent(PLAN_THREAD)}/${encodeURIComponent(PLAN_ITEM)}`
  await expect(panel.getByTestId('fake-runtime-page')).toHaveAttribute('data-path', expectedPath)

  // 엔진이 카드의 답을 기록해 목록에서 내리면, 선택된 카드의 3초 읽기가 줄과 수를 걷고 다음 카드를 세운다.
  openCards.cards = [second]
  await expect(needRows(scope, 'card')).toHaveText(['Which repo should we target?Code ReviewerAnswer'], { timeout: 6000 })
  await expect.poll(() => engineCount(page)).toBe(1)
  const secondPath = `/nabla/card/${encodeURIComponent(PLAN_THREAD)}/${encodeURIComponent(ASK_ITEM)}`
  await expect(panel.getByTestId('fake-runtime-page')).toHaveAttribute('data-path', secondPath)

  openCards.cards = []
  await expect(needRows(scope, 'card')).toHaveCount(0, { timeout: 6000 })
  await expect.poll(() => engineCount(page)).toBe(0)
})

test('Dismiss removes a waiting Chat card from Inbox and wroteAfter shows one plain note', async ({ page }) => {
  const cardDoc = openCardDoc(PLAN_ITEM, { wroteAfter: true })
  const { openCards, scope } = await openInboxWithCards(page, { cards: [cardDoc] })
  const panel = scope.getByTestId('open-card')
  await expect(panel.getByTestId('open-card-wrote-after')).toHaveText('You wrote in this chat after this card.')
  await expect(panel.locator('.chip')).toHaveCount(0)

  await panel.getByTestId('open-card-dismiss').click()
  await expect(needRows(scope, 'card')).toHaveCount(0)
  await expect.poll(() => engineCount(page)).toBe(0)
  expect(openCards.dismisses).toEqual([PLAN_ITEM])
})

test('when Chat is not running, the card shows the card-specific message with Open Chat instead of settings copy', async ({ page }) => {
  const cardDoc = openCardDoc(PLAN_ITEM)
  const { scope } = await openInboxWithCards(page, {
    cards: [cardDoc],
    chatOptions: { statuses: [engineStatus({ reachable: false })] },
  })
  const panel = scope.getByTestId('open-card')
  await expect(panel.getByTestId('settings-engine-away-card')).toContainText('This card is available while Chat is running.')
  await expect(panel).not.toContainText('Chat settings are available')
  await panel.getByRole('button', { name: 'Open Chat', exact: true }).click()
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
})

test('a 403 member window shows no Chat card row, no error, and stops polling open-cards', async ({ page }) => {
  const { openCards, scope } = await openInboxWithCards(page, {
    list: { status: 403, json: { detail: 'Review this card in Nabla on this computer.' } },
  })
  await expect(needRows(scope, 'card')).toHaveCount(0)
  await expect(scope.getByTestId('open-cards-error')).toHaveCount(0)
  await expect(scope.getByTestId('inbox-empty-detail')).toBeVisible()
  const initialReads = openCards.reads
  expect(initialReads).toBeGreaterThanOrEqual(1)
  await page.waitForTimeout(3500)
  expect(openCards.reads).toBe(initialReads)
})

test('open-cards does not poll every 3s while another Inbox item is selected, and fits a 390px viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const cardDoc = openCardDoc(PLAN_ITEM, { wroteAfter: true })
  const { openCards, scope } = await openInboxWithCards(page, { requests: [COMMAND], cards: [cardDoc] })

  // 먼저 선 엔진 요청(COMMAND)이 고른 상태다 - 4초가 지나도 open-cards 는 3초마다 다시 읽지 않는다.
  await expect(card(page, COMMAND)).toBeVisible()
  const readsBefore = openCards.reads
  await page.waitForTimeout(4000)
  expect(openCards.reads).toBe(readsBefore)

  // 계획 카드를 고르면 좁은 폭(390px)에서도 넘치지 않고, 그 동안에만 3초마다 다시 읽는다.
  await openNeed(scope, `card:${PLAN_ITEM}`)
  const panel = scope.getByTestId('open-card')
  await expect(panel).toBeVisible()
  await expect(panel.getByTestId('open-card-wrote-after')).toBeVisible()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  expect(overflow).toBeLessThanOrEqual(0)
  const box = await panel.boundingBox()
  expect(box.width).toBeLessThanOrEqual(390)

  await expect.poll(() => openCards.reads, { timeout: 6000 }).toBeGreaterThan(readsBefore)
})

test('a list that can not be read says so instead of Nothing needs you, and is read again until it can', async ({ page }) => {
  let down = true
  const { scope } = await openInboxWithCards(page, {
    list: () => (down ? { status: 503, json: { error: { code: 'engine_unreachable', message: "The chat engine isn't running, so Nabla could not reach it." }, detail: "The chat engine isn't running, so Nabla could not reach it." } }
      : { json: { cards: [openCardDoc(PLAN_ITEM)] } }),
  })
  await expect(scope.getByTestId('open-cards-error')).toBeVisible()
  await expect(scope.getByTestId('inbox-empty-detail')).toHaveCount(0)
  down = false
  await expect(scope.getByTestId('open-card')).toBeVisible({ timeout: 6000 })
  await expect(scope.getByTestId('open-cards-error')).toHaveCount(0)
})

test('a refused Dismiss keeps the card and says why', async ({ page }) => {
  const { scope } = await openInboxWithCards(page, {
    cards: [openCardDoc(PLAN_ITEM)], dismiss: () => ({ status: 503, json: { error: { code: 'engine_unreachable', message: 'x' }, detail: "The chat engine isn't running, so Nabla could not reach it." } }),
  })
  await scope.getByTestId('open-card-dismiss').click()
  await expect(scope.getByTestId('open-card-error')).toBeVisible()
  await expect(scope.getByTestId('open-card')).toBeVisible()
  await expect(scope.getByTestId('open-card-dismiss')).toBeEnabled()
})
