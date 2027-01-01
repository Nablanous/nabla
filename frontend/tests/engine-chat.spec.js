// 채팅 엔진(D648 · D651 · D654 · D685 M3)의 Chat 탭 - Chat 탭은 Nabla 의 React 트리 안의 네이티브 런타임이다. 틀(iframe) · 창 사이의 글 · 따로 띄우는
// 준비 안내는 없다. 엔진 라우트(`/api/engine/status` · `/api/engine/embed`)는 engineFixture.js 가 가짜로 답하고 런타임은 가짜(tests/fakes/nativeRuntime.jsx)다
// (실제 엔진 · 모델 호출 없음). 나머지 API 는 격리 인스턴스가 답한다.
//
// 재는 것
//   · 구성됨 · 닿음 - 런타임이 Nabla 의 한 번 쓰는 주소(`/api/runtime/…#token=…`)로 한 번 로그인해 칸을 채운다. 문서에 틀이 하나도 없다. 호스트의 테마는 칠한 판을
//     따르고, Inbox 의 수(0 ~ 9999 로 자른다)와 Tasks 의 점은 호스트의 `badges` 다. 탭을 옮겨도 런타임은 다시 마운트되지 않는다(쓰던 글이 그대로다).
//   · 시작 유예 - 칸이 처음 선 뒤 약 20초 동안의 닿지 않음은 `Starting Chat…` 이고 다시 묻다가 엔진이 뜨면 스스로 런타임을 띄운다(닿지 않음이 번쩍이지 않는다).
//   · 닿지 않음 - 유예가 지나도 닿지 않으면 한 줄과 Retry. 그 뒤에도 10초마다 조용히 다시 묻고(화면은 그대로) 엔진이 뜨면 스스로 런타임을 띄운다.
//     로그인 청이 실패하면 멈춤과 Retry 이고, 다음 시도는 새 주소다.
//   · 구성되지 않음(그리고 그 길이 없는 서버의 404) - 멈춤 한 줄과 Retry 이고 주소를 청하지 않는다. 서버가 말한 까닭은 접힌 Details 에 있고 명령 줄은 어디에도 없다.
//   · 먼저 그리는 Chat(D783) - 지난번에 선 Chat 은 상태를 묻는 동안과 시작 중에 기억하는 목록으로 그린다. 그 동안 엔진에 아무것도 청하지 않고, 엔진이 답하면 같은 화면이
//     이어지고, 서지 못하면 걷고 까닭을 보인다. 처음 여는 브라우저 · 기억이 모자란 판 · 이 PC 의 주인이 아닌 세션 · 사람이 끈 Chat 에는 그리지 않는다.
//   · Open in Chat(D651 3단계) - 선 런타임에 스레드를 한 번 맡긴다. 아직 서지 않은 칸은 런타임이 선 뒤에 맡긴다. 마지막 누름이 이긴다.
//   · 데스크톱 앱(관리 모드, D659 - 상태의 `managed` 칸) - 시작 중은 0.1 · 0.15 · 0.2 · 0.25 · 0.35초 뒤, 그다음 0.5초마다 조용히 다시 읽다가 엔진이 뜨면 스스로 런타임을 띄우고
//     60초가 지나면 닿지 않음이다. 사람이 끈 Chat(`refused` 의 `engine_disabled`)은 `Turn Chat on`(다시 열기 `{repair: true}`), 그 밖의 거절과
//     멈춤(`failed`)은 Retry(다시 시도만 `{repair: false}`)이고, 둘 다 `POST /api/engine/setup` 뒤에 시작 중을 거쳐 런타임을 띄운다(답이 60초 없으면 그때의 상태에 맞는 단추가 돌아온다). 까닭 · 기록 파일 · 거절된 청의 까닭은 접힌 Details 에 있다.
// 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py engine-chat.spec.js
import { test, expect } from '@playwright/test'
import { stubAdoptAll } from './adoptAll.js'
import { ENGINE_LOG, engineDraft, engineStatus, hostValue, managedStatus, runtimeCalls, stubEngineChat } from './engineFixture.js'
import { railItem } from './frame.js'

const chat = (page) => page.getByTestId('runtime-chat')
const runtime = (page) => page.getByTestId('fake-runtime')
const retry = (page) => chat(page).getByRole('button', { name: 'Retry' })
const details = (page) => chat(page).locator('details:not([open])').first()
const advanceUntilUnreachable = async (page, unreachable, seconds) => {
  const timeout = Math.max(15_000, seconds * 375)
  await expect.poll(async () => {
    if (seconds > 0) {
      seconds -= 1
      await page.clock.runFor(1000)
    }
    return unreachable.isVisible()
  }, { timeout, intervals: [50] }).toBe(true)
}

const ready = (page, options) => expect(chat(page)).toHaveAttribute('data-view', 'ready', options)
const composer = (page) => page.getByPlaceholder(/^Message /)

async function openChat(page, options) {
  await stubAdoptAll(page)
  const calls = await stubEngineChat(page, options)
  await page.goto('/')
  return calls
}

// Chat 칸이 거친 상태(`data-view`)를 차례대로 적는다 - 잠깐 섰다 사라진 상태도 놓치지 않게
async function recordViews(page) {
  await page.addInitScript(() => {
    window.chatViews = []
    const note = () => {
      const view = document.querySelector('[data-testid="runtime-chat"]')?.getAttribute('data-view')
      if (view && window.chatViews.at(-1) !== view) window.chatViews.push(view)
    }
    new MutationObserver(note).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-view'] })
  })
}

test('a configured, reachable engine fills the Chat tab with the native runtime, signed in once with Nabla\'s address', async ({ page }) => {
  const calls = await openChat(page)
  await ready(page)
  await expect(runtime(page)).toBeVisible()
  await expect.poll(() => runtimeCalls(page, 'signIn')).toEqual(['/api/runtime/#token=ticket-1'])
  expect(calls.embed).toBe(1)                                                  // StrictMode 의 두 번 도는 효과에도 청은 하나다
  expect(calls.embedBodies).toEqual([{}])
  await expect(page.locator('iframe')).toHaveCount(0)                          // 틀이 없다 - 런타임은 Nabla 의 문서 안에 있다
  await expect(composer(page)).toHaveCount(0)
  await expect(page.getByTestId('chat-history')).toHaveCount(0)

  // 칸을 채운다 - Chat 칸의 상자와 런타임의 상자가 같다
  const box = await chat(page).boundingBox()
  const inner = await runtime(page).boundingBox()
  expect(inner.width).toBeGreaterThan(400)
  expect(inner.height).toBeGreaterThan(300)
  expect(Math.abs(inner.width - box.width)).toBeLessThanOrEqual(1)
  expect(Math.abs(inner.height - box.height)).toBeLessThanOrEqual(1)

  // 호스트의 테마는 칠한 판을 따른다
  const painted = await page.evaluate(() => document.documentElement.dataset.theme)
  await expect.poll(() => hostValue(page, 'theme')).toBe(painted)
  const other = painted === 'dark' ? 'light' : 'dark'
  await page.evaluate((theme) => { document.documentElement.dataset.theme = theme }, other)
  await expect.poll(() => hostValue(page, 'theme')).toBe(other)

  // 다른 탭에 갔다 와도 런타임은 다시 마운트되지 않는다 - 쓰던 글이 그대로다. Chat 의 Inbox 는 런타임 사이드바의 줄이다(D660 - 레일에 없다)
  await engineDraft(page).fill('half a thought')
  await expect(page.getByTestId('rail-inbox')).toHaveCount(0)
  await page.getByTestId('rail-project').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible({ timeout: 15_000 })     // 처음 읽는 화면이다
  await page.getByTestId('rail-chat').click()
  await expect(engineDraft(page)).toHaveValue('half a thought')
  expect(calls.embed).toBe(1)
  expect(await runtimeCalls(page, 'start')).toHaveLength(1)
})

test('the runtime gets the Inbox count, its unread news and the Tasks arc through the host, clamped to what it reads', async ({ page }) => {
  await page.route((url) => url.pathname === '/api/inbox/reports' && url.searchParams.get('state') === 'unread',
    (route) => route.fulfill({ json: { reports: [], total: 1 } }))
  await page.route((url) => url.pathname === '/api/tasks' && url.searchParams.get('status') === 'requested',
    (route) => route.fulfill({ json: { tasks: [], total: 12000 } }))
  await openChat(page)
  await ready(page)
  // 셈이 오면 9999 로 자른 수다(런타임은 0 ~ 9999 밖의 값을 통째로 버린다 - 줄은 100 부터 99+ 다). 읽지 않은 소식은 수에 들지 않는다. Tasks 는 도는 일이 없으니 거짓이다
  await expect.poll(() => hostValue(page, 'badges')).toEqual({ inbox: { count: 9999, unread: true }, tasks: { live: false } })
})

test('while the engine is still starting the Chat tab says so, asks again and opens the runtime by itself', async ({ page }) => {
  await recordViews(page)
  const calls = await openChat(page, { statuses: [engineStatus({ reachable: false }), engineStatus({ reachable: false }), engineStatus()] })
  const starting = page.getByTestId('runtime-chat-starting')
  await expect(starting).toBeVisible()
  await expect(starting).toContainText('Starting Chat…')
  await expect(retry(page)).toHaveCount(0)                                    // 기다리는 동안은 고칠 것이 없다 - Retry 도 없다
  // 1초 · 2초 뒤에 다시 묻고 셋째 답에서 엔진이 닿는다 - 다시 읽기 없이 런타임이 선다
  await ready(page, { timeout: 15000 })
  expect(calls.status).toBe(3)
  expect(calls.embed).toBe(1)
  const views = await page.evaluate(() => window.chatViews)
  expect(views).toContain('starting')
  expect(views).not.toContain('unreachable')                                  // "닿지 않는다" 는 한 번도 서지 않았다
})

test('an engine that still does not answer after the startup grace shows a short line and Retry, keeps checking quietly and opens by itself', async ({ page }) => {
  await recordViews(page)
  await page.clock.install()
  const statuses = [engineStatus({ reachable: false })]                        // 엔진이 뜬 답은 유예가 지난 뒤에 더한다
  const calls = await openChat(page, { statuses })
  await expect(page.getByTestId('runtime-chat-starting')).toBeVisible()
  const unreachable = page.getByTestId('runtime-chat-unreachable')
  await advanceUntilUnreachable(page, unreachable, 40)
  await expect(unreachable).toBeVisible()
  await expect(unreachable).toContainText("Chat isn't responding")
  await expect(retry(page)).toBeVisible()
  await expect(runtime(page)).toHaveCount(0)
  expect(calls.embed).toBe(0)                                                  // 닿지 않는 엔진에는 주소를 청하지 않는다
  const asked = calls.status
  expect(asked).toBeGreaterThanOrEqual(6)                                      // 유예 동안 다시 물었다(1 · 2 · 3 · 5 · 8초)
  // 유예 뒤에도 10초마다 한 번 조용히 다시 묻는다 - 화면은 닿지 않음과 Retry 그대로이고 읽는 중으로 번쩍이지 않는다
  await page.evaluate(() => { window.chatViews = [] })
  const nextStatus = page.waitForResponse('**/api/engine/status')
  await page.clock.runFor(10_000)
  await expect.poll(() => calls.status).toBe(asked + 1)
  await (await nextStatus).finished()
  await expect(unreachable).toBeVisible()
  expect(await page.evaluate(() => window.chatViews)).not.toContain('loading')
  // 엔진이 유예 뒤에 뜨면 다음 물음이 Retry · 새로 고침 없이 런타임을 띄운다
  statuses.push(engineStatus())
  await page.clock.runFor(10_000)
  await ready(page)
  expect(calls.status).toBe(asked + 2)
  expect(calls.embed).toBe(1)
})

test('after Retry an engine that does not answer says so at once', async ({ page }) => {
  // 사람이 누른 Retry 의 답은 그대로 보인다 - 시작 유예는 처음 설 때만이다
  const calls = await openChat(page, { statuses: [engineStatus({ configured: false, reachable: false }), engineStatus({ reachable: false })] })
  await expect(page.getByTestId('runtime-chat-failed')).toBeVisible()
  await retry(page).click()
  await expect(page.getByTestId('runtime-chat-unreachable')).toBeVisible()
  await expect(page.getByTestId('runtime-chat-starting')).toHaveCount(0)
  expect(calls.status).toBe(2)
})

test('a failed sign-in shows the reason and Retry signs in with a new one-time address; a 503 reads as not reachable', async ({ page }) => {
  const answers = { 1: { status: 500, json: { detail: 'boom' } }, 2: { status: 503, json: { error: { code: 'engine_unreachable', message: 'The engine did not answer' } } } }
  const calls = await openChat(page, { embed: (n) => answers[n] || { json: { url: `/api/runtime/#token=ticket-${n}` } } })
  const failed = page.getByTestId('runtime-chat-failed')
  await expect(failed).toBeVisible()
  await expect(failed).toContainText("Chat couldn't start")
  await expect(details(page)).toContainText('boom')
  await retry(page).click()
  await expect(page.getByTestId('runtime-chat-unreachable')).toBeVisible()
  await retry(page).click()
  await ready(page)
  await expect.poll(() => runtimeCalls(page, 'signIn')).toEqual(['/api/runtime/#token=ticket-3'])
  expect(calls.embed).toBe(3)
})

test('an engine that is not configured says Chat could not start, with the server\'s reason folded and no commands, and so does a server without the route', async ({ page }) => {
  const problems = ['No chat engine connection on this computer. Run nabla engine setup.', 'The embed secret is missing']
  for (const status of [engineStatus({ configured: false, reachable: false, problems }), 404]) {
    const calls = await openChat(page, { statuses: [status] })
    const failed = page.getByTestId('runtime-chat-failed')
    await expect(failed).toBeVisible()
    await expect(failed).toContainText("Chat couldn't start")
    if (typeof status !== 'number') {
      await expect(details(page)).toContainText('No chat engine connection on this computer. The embed secret is missing')
    }
    await expect(chat(page)).not.toContainText(/nabla engine|serve-engine|Set up the chat engine/)
    await expect(retry(page)).toBeVisible()
    // Nabla 가 만든 채팅은 없다 - 입력칸 · 기록 판이 대신 서지 않는다
    await expect(composer(page)).toHaveCount(0)
    await expect(page.getByTestId('chat-history')).toHaveCount(0)
    expect(calls.embed).toBe(0)
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

test('Retry on a Chat that could not start reads the status again and opens the runtime once the engine is set up', async ({ page }) => {
  const calls = await openChat(page, { statuses: [engineStatus({ configured: false, reachable: false }), engineStatus()] })
  await expect(page.getByTestId('runtime-chat-failed')).toBeVisible()
  expect(calls.embed).toBe(0)
  await retry(page).click()
  await ready(page)
  await expect(page.getByTestId('runtime-chat-failed')).toHaveCount(0)
  expect(calls.status).toBe(2)
  expect(calls.embed).toBe(1)
})

test('while the status is read the Chat tab says it is loading and never draws a chat of its own', async ({ page }) => {
  let release = null
  const holdStatus = new Promise((resolve) => { release = resolve })
  await openChat(page, { statuses: [engineStatus({ configured: false })], holdStatus })
  await expect(page.getByTestId('runtime-chat-loading')).toBeVisible()
  await expect(composer(page)).toHaveCount(0)
  release()
  await expect(page.getByTestId('runtime-chat-failed')).toBeVisible()
  await expect(composer(page)).toHaveCount(0)
})

// ── 먼저 그리는 Chat(D783) - 지난번에 선 Chat 은 엔진을 기다리는 동안 이 브라우저가 기억하는 목록으로 그린다 ──────────────────────────────────────────────
const stood = (page) => page.evaluate(() => localStorage.getItem('nabla.chat.stood'))
const REMEMBERED = { stood: true, runtime: { remembered: true } }

test('a Chat that stood here before is drawn while the engine starts, asks the engine nothing, and keeps what was typed once it answers', async ({ page }) => {
  await recordViews(page)
  const statuses = [managedStatus('starting')]
  const calls = await openChat(page, { ...REMEMBERED, statuses })
  await expect(runtime(page)).toBeVisible()
  await expect(chat(page)).toHaveAttribute('data-view', 'starting')
  await expect(page.getByTestId('runtime-chat-starting')).toHaveCount(0)
  await engineDraft(page).fill('half a thought')
  expect(calls.embed).toBe(0)
  expect(await runtimeCalls(page, 'signIn')).toEqual([])
  statuses.push(managedStatus('running'))
  await ready(page, { timeout: 15000 })
  await expect(engineDraft(page)).toHaveValue('half a thought')                // 같은 화면이 이어진다 - 다시 마운트되지 않았다
  expect(calls.embed).toBe(1)
  expect(await runtimeCalls(page, 'start')).toHaveLength(1)
})

test('an engine that does not come up takes the early Chat down for the reason and Retry', async ({ page }) => {
  const statuses = [managedStatus('starting')]
  await openChat(page, { ...REMEMBERED, statuses })
  await expect(runtime(page)).toBeVisible()
  statuses.push(managedStatus('failed', { code: 'not_ready', message: 'The chat engine stopped while starting (exit code 1)' }))
  await expect(chat(page).getByText("Chat couldn't start", { exact: true })).toBeVisible()
  await expect(retry(page)).toBeVisible()
  await expect(runtime(page)).toHaveCount(0)
  expect(await stood(page)).toBe('1')                                          // 이번에 서지 못한 것은 이 PC 에 Chat 이 없다는 뜻이 아니다
})

test('a browser that remembers too little waits as before, and remembers for next time once Chat stands', async ({ page }) => {
  const statuses = [managedStatus('starting')]
  await openChat(page, { stood: true, statuses })
  await expect(page.getByTestId('runtime-chat-starting')).toBeVisible()
  await expect.poll(() => runtimeCalls(page, 'early')).not.toEqual([])          // 물어보았고, 그릴 만큼을 기억하지 못했다
  await expect(runtime(page)).toHaveCount(0)
  statuses.push(managedStatus('running'))
  await ready(page, { timeout: 15000 })
})

test('the first Chat on this computer starts nothing before the engine answers, and a Chat a person turned off is not drawn early again', async ({ page }) => {
  const statuses = [managedStatus('starting')]
  await openChat(page, { runtime: { remembered: true }, statuses })
  await expect(page.getByTestId('runtime-chat-starting')).toBeVisible()
  expect(await runtimeCalls(page, 'early')).toEqual([])
  statuses.push(managedStatus('running'))
  await ready(page, { timeout: 15000 })
  await expect.poll(() => stood(page)).toBe('1')

  statuses.splice(0, statuses.length, managedStatus('refused', { code: 'engine_disabled', message: 'The chat engine connection is turned off in Nabla' }))
  await page.reload()
  await expect(page.getByTestId('runtime-chat-off')).toBeVisible()
  await expect(runtime(page)).toHaveCount(0)
  await expect.poll(() => stood(page)).toBeNull()
})

test('someone else signed in on this computer never sees the remembered Chat', async ({ page }) => {
  await page.route((url) => url.pathname === '/api/auth/status', (route) => route.fulfill({
    json: { authenticated: true, via: 'account', sign_in: ['google'], person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor' } } }))
  await openChat(page, { ...REMEMBERED, statuses: [managedStatus('starting')] })
  await expect(railItem(page, 'Workspace')).toBeVisible({ timeout: 20_000 })   // 앱은 열렸다
  await expect(runtime(page)).toHaveCount(0)
  expect(await runtimeCalls(page, 'early')).toEqual([])
})

// ── Open in Chat(D651 3단계 - 설계 §5.7) - Tasks 의 상세 · Inbox 의 엔진 줄이 맡긴 엔진 스레드를 Chat 탭에서 연다 ─────────────────────────────────────
// 선 런타임에 그 스레드를 한 번 맡긴다(손잡이의 `openThread`). 아직 서지 않은 칸은 런타임이 선 뒤에 맡긴다. 걸린 부탁은 하나이고 마지막 누름이 이긴다.
const THREAD = '0d6c2a8e-5b1f-4c3e-9a7d-2f6b8c1e4a90'
const OTHER_THREAD = '7a3f9c21-0b4e-4d6a-8c2f-5e1d9b7a3c60'
// 앱이 읽은 같은 모듈(engineStatus.js)의 입구를 부른다 - Tasks 의 상세 · Inbox 의 엔진 줄이 부르는 그 함수다
const openInChat = (page, threadId) => page.evaluate(async (id) => (await import('/src/features/engine-chat/engineStatus.js')).openInChat(id), threadId)

test('Open in Chat on a loaded Chat tab goes to Chat and hands the thread to the runtime once', async ({ page }) => {
  const calls = await openChat(page)
  await ready(page)
  await page.getByTestId('rail-project').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible({ timeout: 15_000 })     // 처음 읽는 화면이다
  expect(await openInChat(page, 'not a thread id')).toBe(false)                                // 엔진 스레드 id 꼴이 아니면 아무것도 하지 않는다
  await expect(page.getByTestId('workspace-tab')).toBeVisible()
  expect(await openInChat(page, THREAD)).toBe(true)
  await expect(runtime(page)).toBeVisible()
  await expect(page.getByTestId('rail-chat')).toHaveAttribute('aria-current', 'page')
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([THREAD])
  // 한 번만 간다 - 탭을 오가도 다시 맡기지 않고, 선 런타임은 다시 로그인하지 않는다
  await page.getByTestId('rail-project').click()
  await page.getByTestId('rail-chat').click()
  await ready(page)
  await page.waitForTimeout(300) // 돌아온 Chat 에서 늦은 재로그인이나 스레드 열기가 없어야 한다.
  expect(await runtimeCalls(page, 'openThread')).toEqual([THREAD])
  expect(calls.embed).toBe(1)
})

test('Open in Chat before the runtime stands hands the thread over once it has signed in', async ({ page }) => {
  let release = null
  const holdStatus = new Promise((resolve) => { release = resolve })                           // 상태를 읽는 중 - 런타임은 아직 없다
  const calls = await openChat(page, { holdStatus })
  await expect(page.getByTestId('runtime-chat-loading')).toBeVisible()
  expect(await openInChat(page, THREAD)).toBe(true)
  release()
  await ready(page)
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([THREAD])
  expect(calls.embedBodies).toEqual([{}])                                                     // 주소는 로그인만 한다 - 스레드는 손잡이가 연다
})

test('while the runtime is still signing in, the last Open in Chat wins and goes once', async ({ page }) => {
  let release = null
  const embedHold = new Promise((resolve) => { release = resolve })                            // 로그인 청이 떠났고 답을 기다린다
  const calls = await openChat(page, { embedHold })
  await expect.poll(() => calls.embed).toBe(1)
  expect(await openInChat(page, THREAD)).toBe(true)
  expect(await openInChat(page, OTHER_THREAD)).toBe(true)
  release()
  await ready(page)
  await expect.poll(() => runtimeCalls(page, 'openThread')).toEqual([OTHER_THREAD])
  await page.waitForTimeout(300) // 먼저 들어온 요청이나 같은 요청이 뒤늦게 다시 전달되는지 확인한다.
  expect(await runtimeCalls(page, 'openThread')).toEqual([OTHER_THREAD])
})

// ── 데스크톱 앱(관리 모드, D659) ──────────────────────────────────────────────
// 설치본에는 `nabla` CLI 도 상주 띄우개도 없다 - 어느 칸에도 그 명령 줄이 서지 않는다
async function expectNoCommands(page) {
  await expect(chat(page)).not.toContainText(/nabla engine|serve-engine|Set up the chat engine/)
}

// 다시 열기(`POST /api/engine/setup`) 전에는 `before`, 그 뒤 첫 읽기는 시작 중, 그다음은 엔진이 뜬 답이다
const afterSetup = (before) => (n, calls) => {
  if (calls.setupAt === null) return before
  return n <= calls.setupAt + 1 ? managedStatus('starting') : managedStatus('running')
}

test('in the desktop app a starting engine says so, reads the status again soon and opens the runtime by itself', async ({ page }) => {
  await recordViews(page)
  const statuses = [managedStatus('starting')]                                 // 엔진이 뜬 답은 시작 중을 본 뒤에 더한다 - 첫 간격(0.1초)은 화면을 읽는 틈보다 짧다
  const calls = await openChat(page, { statuses })
  await expect(page.getByTestId('runtime-chat-starting')).toContainText('Starting Chat…')
  await expect(retry(page)).toHaveCount(0)
  await expectNoCommands(page)
  // 곧(0.1초 · 0.15초 뒤) 다시 읽고, 엔진이 뜬 답이 오면 다시 읽기 없이 런타임이 선다
  await expect.poll(() => calls.status, { intervals: [50] }).toBeGreaterThanOrEqual(3)
  statuses.push(managedStatus('running'))
  await ready(page, { timeout: 15000 })
  expect(calls.embed).toBe(1)
  expect(calls.setups).toEqual([])
  const views = await page.evaluate(() => window.chatViews)
  expect(views).toContain('starting')
  expect(views).not.toContain('unreachable')
  expect(views).not.toContain('failed')
})

test('in the desktop app an engine still starting after a minute reads as not reachable and is still checked quietly', async ({ page }) => {
  await recordViews(page)
  await page.clock.install()
  const statuses = [managedStatus('starting')]
  const calls = await openChat(page, { statuses })
  await expect(page.getByTestId('runtime-chat-starting')).toBeVisible()
  const unreachable = page.getByTestId('runtime-chat-unreachable')
  await advanceUntilUnreachable(page, unreachable, 75)
  await expect(unreachable).toBeVisible()
  const asked = calls.status
  // 간격은 0.1 · 0.15 · 0.2 · 0.25 · 0.35초 뒤 0.5초다(60초에 많아야 125번). 가짜 시계를 1초씩 밀면 다음 타이머는 다시 그린 뒤에야 걸려 1초에 한 번은 읽는다
  expect(asked).toBeGreaterThanOrEqual(55)
  expect(asked).toBeLessThanOrEqual(126)
  expect(calls.embed).toBe(0)
  await expectNoCommands(page)
  // 그 뒤는 닿지 않음의 조용한 다시 묻기(10초)다 - 엔진이 뜨면 Retry 없이 런타임이 선다
  await page.clock.runFor(10_000)
  await expect.poll(() => calls.status).toBe(asked + 1)
  statuses.push(managedStatus('running'))
  await page.clock.runFor(10_000)
  await ready(page)
  expect(calls.setups).toEqual([])
})

test('in the desktop app a Chat a person turned off says so and turns back on from the Chat tab', async ({ page }) => {
  await recordViews(page)
  const refused = managedStatus('refused', { code: 'engine_disabled', message: 'The chat engine connection is turned off in Nabla',
    hint: 'To turn it back on, run nabla engine setup yourself' })
  const calls = await openChat(page, { statuses: afterSetup(refused) })
  const off = page.getByTestId('runtime-chat-off')
  await expect(off).toBeVisible()
  await expect(chat(page)).toHaveText('Chat is offTurn Chat onOpen Inbox')                // 까닭은 제목의 되풀이이고, CLI 를 치라는 할 일 대신 단추다
  await expect(retry(page)).toHaveCount(0)
  await expectNoCommands(page)
  expect(calls.embed).toBe(0)
  await page.getByTestId('runtime-chat-turn-on').click()
  await ready(page, { timeout: 15000 })
  expect(calls.setups).toEqual([{ repair: true }])
  expect(calls.embed).toBe(1)
  expect(await page.evaluate(() => window.chatViews)).toContain('starting')
})

test('in the desktop app an engine that runs without its setup offers to turn Chat back on, without the commands', async ({ page }) => {
  const notSetUp = managedStatus('running', {}, { configured: false, reachable: true, problems: [
    'The chat engine connection cannot use the chat engine routes. Run nabla engine setup.', 'The embed secret file is missing. Run nabla engine setup.'] })
  const calls = await openChat(page, { statuses: afterSetup(notSetUp) })
  await expect(page.getByTestId('runtime-chat-off')).toBeVisible()
  await expect(chat(page)).toHaveText('Chat is offTurn Chat onOpen Inbox')
  await expectNoCommands(page)
  await page.getByTestId('runtime-chat-turn-on').click()
  await ready(page, { timeout: 15000 })
  expect(calls.setups).toEqual([{ repair: true }])
})

test('in the desktop app a refusal the Chat tab cannot undo shows what to do and Retry asks again without reopening anything', async ({ page }) => {
  const refused = managedStatus('refused', { code: 'home_in_use', message: "Another chat engine uses this app's chat engine folder, so Nabla did not start a second one",
    hint: 'Quit the other program that uses it, then restart Nabla.' })
  const calls = await openChat(page, { statuses: afterSetup(refused) })
  await expect(chat(page).getByText("Chat couldn't start. Quit the other program that uses it, then restart Nabla.", { exact: true })).toBeVisible()
  await expect(details(page)).toContainText("Another chat engine uses this app's chat engine folder, so Nabla did not start a second one")
  await expect(page.getByTestId('runtime-chat-turn-on')).toHaveCount(0)
  await expectNoCommands(page)
  await retry(page).click()
  await ready(page, { timeout: 15000 })
  expect(calls.setups).toEqual([{ repair: false }])
})

test('in the desktop app a failed engine shows one line and Retry, which starts it again, and folds the reason and the log file', async ({ page }) => {
  await recordViews(page)
  const failed = managedStatus('failed', { code: 'not_ready', message: 'The chat engine stopped while starting (exit code 1)', hint: `See ${ENGINE_LOG}` })
  const calls = await openChat(page, { statuses: afterSetup(failed) })
  await expect(chat(page).getByText("Chat couldn't start", { exact: true })).toBeVisible()
  await expect(details(page)).toContainText(`The chat engine stopped while starting (exit code 1) ${ENGINE_LOG}`)     // 기록 파일을 가리키기만 하는 할 일은 기록 줄과 겹친다
  const reason = chat(page).getByText('The chat engine stopped while starting').first()
  await expect(reason).toBeHidden()
  await chat(page).getByText('Details', { exact: true }).click()
  await expect(reason).toBeVisible()
  await expect(page.getByTestId('runtime-chat-turn-on')).toHaveCount(0)
  await expectNoCommands(page)
  await retry(page).click()
  await ready(page, { timeout: 15000 })
  expect(calls.setups).toEqual([{ repair: false }])
  const views = await page.evaluate(() => window.chatViews)
  expect(views.slice(views.indexOf('failed'))).toContain('starting')
})

test('in the desktop app a Retry the server does not answer gives the failure and Retry back, and an engine that starts late opens by itself', async ({ page }) => {
  await page.clock.install()
  const statuses = [managedStatus('failed', { code: 'not_ready', message: 'The chat engine stopped while starting (exit code 1)' })]
  let release
  const embedHold = new Promise((resolve) => { release = resolve })
  await openChat(page, { statuses, embedHold })
  await page.route((url) => url.pathname === '/api/engine/setup', () => {})
  await retry(page).click()
  await expect(page.getByTestId('runtime-chat-starting')).toBeVisible()
  await page.clock.fastForward(60_000)
  await expect(chat(page).getByText("Chat couldn't start", { exact: true })).toBeVisible()
  await expect(details(page)).toContainText('Last try: Nabla did not answer')
  await expect(retry(page)).toBeVisible()
  statuses.push(managedStatus('refused', { code: 'engine_disabled', message: 'The chat engine connection is turned off in Nabla' }))
  await page.clock.runFor(10_000)
  await expect(page.getByTestId('runtime-chat-turn-on')).toBeVisible()
  await expect(page.getByTestId('runtime-chat-action-error')).toHaveCount(0)     // 답이 없던 것은 Retry 이지 Turn Chat on 이 아니다
  statuses.push(managedStatus('starting'))
  await page.clock.runFor(10_000)
  await expect(page.getByTestId('runtime-chat-starting')).toBeVisible()
  statuses.push(503)                                                          // 서버가 다시 뜨는 동안의 실패 한 번에 다시 읽기가 그치지 않는다
  await page.clock.runFor(1_000)
  await expect(page.getByTestId('runtime-chat-unreachable')).toBeVisible()
  await expect(details(page)).toContainText('Last try: Nabla did not answer')
  statuses.push(managedStatus('running'))
  await page.clock.runFor(10_000)
  await expect(page.getByTestId('runtime-chat-loading')).toBeVisible()
  statuses.push(503)                                                          // 런타임을 읽는 동안 서버가 한 번 답하지 못해도 읽는 중에 멈추지 않는다
  await page.clock.runFor(10_000)
  statuses.push(managedStatus('running'))
  release()
  await page.clock.runFor(10_000)
  await ready(page)
})

test('in the desktop app turning Chat on that the server refuses says why and keeps the button', async ({ page }) => {
  const refused = managedStatus('refused', { code: 'engine_disabled', message: 'The chat engine connection is turned off in Nabla' })
  const message = 'The connection chat-engine was revoked, and Nabla does not reuse a revoked connection id'
  const calls = await openChat(page, { statuses: [refused],
    setup: () => ({ status: 409, json: { error: { code: 'conflict', message }, detail: message } }) })
  await page.getByTestId('runtime-chat-turn-on').click()
  const error = page.getByTestId('runtime-chat-action-error')
  await expect(error).toBeVisible()
  await expect(error).toContainText("Couldn't turn Chat on")
  await expect(details(page)).toContainText(message)
  await expect(page.getByTestId('runtime-chat-turn-on')).toBeEnabled()
  await expect(page.getByTestId('runtime-chat-off')).toBeVisible()
  expect(calls.setups).toEqual([{ repair: true }])
  expect(calls.embed).toBe(0)
})
