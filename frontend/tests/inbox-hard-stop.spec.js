// 하드 스톱 승인(WP17) - 판정기가 보호 영역을 건드린다고 본 PR 머리 · Task 명세는 Inbox 의 `Hard-stop approvals` 카드에서 사람이 결정한다. 카드는 서버가 준 대기 기록을
// 그대로 그리고(대상 · 짧은 머리 · 영역 · 까닭 · 경로 · 줄 범위 · 남은 시간), Approve · Reject 는 읽은 기록의 `binding` 을 그대로 보낸다. 결정 뒤에는 목록을 다시 읽어 카드가 닫힌다.
// 결정을 브라우저 세션만 받는 것은 서버의 일이다(tests/surface 의 하드 스톱 시험이 잰다) - 여기서는 서버의 거절(세션이 필요하다 · 판이 바뀌었다)을 화면이 그대로 보이고
// 결정을 보낸 것으로 치지 않는 것, 닫힌 사람(403)에게는 구역이 조용히 없는 것을 잰다.
// 나머지 /api 는 격리 mock 인스턴스의 것이고 `/api/hard-stop-approvals/**` 만 이 파일이 가짜로 답한다 - 실제 기록 폴더를 만들거나 결정하지 않는다.
import { test, expect } from '@playwright/test'
import { openInbox as openInboxView, quietBotChats } from './frame.js'

const HEAD = '3f9c2d1e8b7a6f5e4d3c2b1a0f9e8d7c6b5a4f3e'
const BINDING = '5'.repeat(64)
const TASK_BINDING = '6'.repeat(64)
const section = (page) => page.getByTestId('inbox-hard-stops')
const card = (page) => section(page).getByTestId('hard-stop-card')

function prRecord(extra = {}) {
  const now = Date.now() / 1000
  return {
    schema: 1, id: 'hsa_' + BINDING, kind: 'hard_stop',
    subject: { kind: 'pr', repository: 'example/project', number: 9001, head: HEAD },
    binding: BINDING,
    reasons: [
      { area: 'auth', code: 'protected_path', path: 'backend/route_capabilities.py', ranges: [] },
      { area: 'secrets', code: 'protected_token', path: 'frontend/src/settings.js', ranges: [{ old: [10, 2], new: [10, 7] }, { old: [40, 1], new: [45, 0] }] },
    ],
    reasons_hash: '7'.repeat(64), state: 'pending', created_at: now - 60, expires_at: now + 2 * 3600 + 5 * 60,
    ...extra,
  }
}

function taskRecord() {
  const now = Date.now() / 1000
  return {
    schema: 1, id: 'hsa_' + TASK_BINDING, kind: 'hard_stop',
    subject: { kind: 'task', task_id: 'task_upload_fix', spec_hash: '8'.repeat(64) },
    binding: TASK_BINDING,
    reasons: [{ area: 'irreversible', code: 'protected_push', path: '', ranges: [] }],
    reasons_hash: '9'.repeat(64), state: 'pending', created_at: now - 30, expires_at: now + 20 * 60,
  }
}

// 서버의 하드 스톱 라우트 대역 - 대기 목록을 답하고, 누른 결정의 본문을 센다. `answer` 가 있으면 그 응답을 돌려주고(거절) 없으면 결정을 받아 목록에서 뺀다.
async function stubHardStops(page, rows, { list = null, answer = null, hold = null } = {}) {
  const calls = { listed: 0, approve: [], reject: [] }
  const state = { rows }
  await page.route(/\/api\/hard-stop-approvals(?:[/?]|$)/, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/hard-stop-approvals') {
      calls.listed += 1
      return route.fulfill(list || { json: state.rows })
    }
    const hit = url.pathname.match(/^\/api\/hard-stop-approvals\/([^/]+)\/(approve|reject)$/)
    if (!hit || req.method() !== 'POST') return route.fulfill({ status: 404, json: { detail: { reason: 'not_found', message: 'Hard-stop approval not found' } } })
    const [, id, action] = hit
    calls[action].push({ id: decodeURIComponent(id), body: req.postDataJSON() })
    if (hold) await hold
    if (answer) return route.fulfill(answer(action))
    const doc = state.rows.find((row) => row.id === id)
    state.rows = state.rows.filter((row) => row.id !== id)
    return route.fulfill({ json: { ...doc, state: action === 'approve' ? 'approved' : 'rejected', decision: { by: 'session', session: 'abcd1234', at: Date.now() / 1000 } } })
  })
  return calls
}

async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)
}

test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 Bot chats 구역과 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page) })

test('a pending PR hard stop reads as a card with the PR, reasons and time left, and Approve sends its binding once', async ({ page }) => {
  let release
  const hold = new Promise((resolve) => { release = resolve })
  const calls = await stubHardStops(page, [prRecord()], { hold })
  await openInbox(page)

  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Hard-stop approvals 1')
  await expect(card(page)).toHaveAttribute('data-kind', 'pr')
  await expect(card(page).getByTestId('hard-stop-title')).toHaveText('Pull request #9001')
  await expect(card(page).getByTestId('hard-stop-subject')).toHaveText('example/project')
  await expect(card(page).getByTestId('hard-stop-expiry')).toHaveText(/^Expires in 2 h (4|5) min$/)
  await expect(card(page).locator('header .chip')).toHaveCount(0)                        // 머리는 제목 · 대상 · 남은 시간뿐 - 상태 알약이 없다
  const reasons = card(page).getByTestId('hard-stop-reason')
  await expect(reasons).toHaveCount(2)
  await expect(reasons.nth(0)).toHaveAttribute('data-area', 'auth')
  await expect(reasons.nth(0)).toHaveAttribute('data-code', 'protected_path')
  await expect(reasons.nth(0)).toContainText('Auth')
  await expect(reasons.nth(0)).toContainText('Protected path')
  await expect(reasons.nth(0).getByTestId('hard-stop-reason-path')).toHaveText('backend/route_capabilities.py')
  await expect(reasons.nth(0).getByTestId('hard-stop-reason-lines')).toHaveCount(0)
  await expect(reasons.nth(1)).toContainText('Secrets')
  await expect(reasons.nth(1)).toContainText('Protected token')
  await expect(reasons.nth(1).getByTestId('hard-stop-reason-lines')).toHaveText('lines 10-16, 40 (removed)')
  await expect(page.getByTestId('inbox-empty-detail')).toHaveCount(0)

  // 승인이 묶인 날 값은 접힌 Technical details 에 있다
  await card(page).getByTestId('hard-stop-technical').locator('summary').click()
  await expect(card(page).getByTestId('hard-stop-head')).toHaveText(HEAD)
  await expect(card(page).getByTestId('hard-stop-technical')).toContainText(BINDING)
  expect(calls.approve).toEqual([])
  expect(calls.reject).toEqual([])

  // 두 번 눌러도 결정은 한 번이고, 응답을 기다리는 동안 두 단추가 다 잠긴다
  await card(page).getByTestId('hard-stop-approve').dblclick()
  await expect(card(page).getByTestId('hard-stop-approve')).toHaveText('Approving…')
  await expect(card(page).getByTestId('hard-stop-approve')).toBeDisabled()
  await expect(card(page).getByTestId('hard-stop-reject')).toBeDisabled()
  const listedBefore = calls.listed
  release()
  await expect(card(page)).toHaveCount(0)
  await expect(section(page)).toHaveCount(0)
  expect(calls.approve).toEqual([{ id: 'hsa_' + BINDING, body: { binding: BINDING } }])
  expect(calls.reject).toEqual([])
  expect(calls.listed).toBeGreaterThan(listedBefore)
})

test('a Task hard stop and a PR hard stop are separate cards, and Reject decides only its own card', async ({ page }) => {
  const calls = await stubHardStops(page, [prRecord(), taskRecord()])
  await openInbox(page)
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Hard-stop approvals 2')
  const task = section(page).locator('[data-testid="hard-stop-card"][data-kind="task"]')
  await expect(task.getByTestId('hard-stop-title')).toHaveText('Protected task')
  await expect(task.getByText('task_upload_fix')).toBeHidden()                         // id 와 명세 해시는 접힌 Technical details 에만 있다(D736)
  await expect(task.getByTestId('hard-stop-expiry')).toHaveText(/^Expires in (19|20) min$/)
  await expect(task.getByTestId('hard-stop-reason')).toContainText('Irreversible')
  await expect(task.getByTestId('hard-stop-reason')).toContainText('Protected push')
  await expect(task.getByTestId('hard-stop-reason-path')).toHaveCount(0)

  await task.getByTestId('hard-stop-reject').click()
  await expect(task).toHaveCount(0)
  await expect(card(page)).toHaveCount(1)
  await expect(card(page)).toHaveAttribute('data-kind', 'pr')
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Hard-stop approvals 1')
  expect(calls.reject).toEqual([{ id: 'hsa_' + TASK_BINDING, body: { binding: TASK_BINDING } }])
  expect(calls.approve).toEqual([])
})

test('an Approve that needs a browser session shows the reason, opens the sign-in gate and is not counted as sent', async ({ page }) => {
  const calls = await stubHardStops(page, [prRecord()], {
    answer: () => ({ status: 403, json: { detail: 'A browser session is required to decide a hard-stop approval', needs: 'session' } }),
  })
  await openInbox(page)
  await card(page).getByTestId('hard-stop-approve').click()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  await expect(card(page).getByTestId('hard-stop-error')).toHaveText('Sign in to Nabla in the browser to do this')
  await expect(card(page)).toContainText('A browser session is required to decide a hard-stop approval')
  await expect(card(page).getByTestId('hard-stop-sent')).toHaveCount(0)
  await expect(card(page).getByTestId('hard-stop-approve')).toHaveText('Approve')
  expect(calls.approve).toEqual([{ id: 'hsa_' + BINDING, body: { binding: BINDING } }])
})

test('a stale decision shows the server sentence, keeps the card and lets the person decide again', async ({ page }) => {
  const calls = await stubHardStops(page, [prRecord()], {
    answer: () => ({ status: 409, json: { detail: { reason: 'stale', message: 'The hard-stop approval no longer matches the current request' } } }),
  })
  await openInbox(page)
  await card(page).getByTestId('hard-stop-reject').click()
  await expect(card(page).getByTestId('hard-stop-error')).toHaveText('The hard-stop approval no longer matches the current request')
  await expect(card(page).getByTestId('hard-stop-sent')).toHaveCount(0)
  await expect(card(page).getByTestId('hard-stop-approve')).toBeEnabled()
  await expect(card(page).getByTestId('hard-stop-reject')).toBeEnabled()
  expect(calls.reject).toEqual([{ id: 'hsa_' + BINDING, body: { binding: BINDING } }])
  expect(calls.approve).toEqual([])
})

test('an expiry outside the date range leaves out the time-left line instead of breaking the Inbox', async ({ page }) => {
  // 서버는 유한한 수면 받는다 - Date 범위(±8.64e15 ms) 밖의 기한도 목록에 올 수 있다. 그 카드는 남은 시간 줄만 빠지고 결정은 서버가 기한을 다시 잰다
  const odd = prRecord({ id: 'hsa_' + TASK_BINDING, binding: TASK_BINDING, subject: { kind: 'pr', repository: 'example/other', number: 9002, head: HEAD }, expires_at: 1e13 })
  const calls = await stubHardStops(page, [prRecord(), odd])
  await openInbox(page)
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Hard-stop approvals 2')
  const oddCard = section(page).locator(`[data-approval-id="hsa_${TASK_BINDING}"]`)
  await expect(oddCard.getByTestId('hard-stop-title')).toHaveText('Pull request #9002')
  await expect(oddCard.getByTestId('hard-stop-expiry')).toHaveCount(0)
  await expect(oddCard).not.toContainText('Expired')
  await expect(oddCard.getByTestId('hard-stop-approve')).toBeEnabled()
  await expect(section(page).locator(`[data-approval-id="hsa_${BINDING}"]`).getByTestId('hard-stop-expiry')).toHaveText(/^Expires in 2 h (4|5) min$/)
  await expect(page.getByText("Couldn't show Inbox")).toHaveCount(0)
  await oddCard.getByTestId('hard-stop-approve').click()
  await expect(oddCard).toHaveCount(0)
  expect(calls.approve).toEqual([{ id: 'hsa_' + TASK_BINDING, body: { binding: TASK_BINDING } }])
})

test('a person the route is closed to (403) sees no hard-stop section and the Inbox stops asking until Refresh', async ({ page }) => {
  const calls = await stubHardStops(page, [], { list: { status: 403, json: { detail: 'This needs the owner of this computer' } } })
  let spendReads = 0
  page.on('request', (req) => { if (new URL(req.url()).pathname === '/api/spend/approvals') spendReads += 1 })
  await openInbox(page)
  await expect.poll(() => calls.listed).toBe(1)
  // 공용 주기가 두 번 더 돈 뒤에도(비용 승인 읽기로 잰다) 닫힌 라우트는 다시 읽지 않는다
  const seen = spendReads
  await expect.poll(() => spendReads, { timeout: 15_000 }).toBeGreaterThanOrEqual(seen + 2)
  expect(calls.listed).toBe(1)
  await expect(section(page)).toHaveCount(0)
  await expect(page.getByTestId('hard-stops-error')).toHaveCount(0)
  // 사람이 누른 Refresh 는 다시 알아본다
  await page.getByTestId('inbox-tab').locator('header').getByRole('button', { name: 'Refresh inbox' }).click()
  await expect.poll(() => calls.listed).toBe(2)
  await expect(section(page)).toHaveCount(0)
})

test('a list the server cannot read shows its error in the section instead of looking empty', async ({ page }) => {
  await stubHardStops(page, [], { list: { status: 409, json: { detail: { reason: 'unreadable', message: 'Hard-stop approval storage is unavailable' } } } })
  await openInbox(page)
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Hard-stop approvals')
  await expect(page.getByTestId('hard-stops-error')).toHaveText("Couldn't read hard-stop approvals — hard-stop approval storage is unavailable")
  await expect(card(page)).toHaveCount(0)
})
