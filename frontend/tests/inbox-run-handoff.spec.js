// handoff(D568) - 오케스트레이터 · 단일 노드가 앱 다리의 `request_handoff` 로 청한 기록과 대화(TUI · 옛 Nabla 채팅)에서 난 기록이 Inbox 의 한 구역에 선다(D654 -
// Nabla 의 Chat 화면과 그 카드는 걷었다). 카드는
// 누가 어느 run 에서 청했는지 말하며, 폴더는 대화의 작업 폴더를 빌리지 않는다. Approve 가 터미널을 Nabla 옆 pane 에 열고, 대기 요청의 수는 Inbox 의 수에 더해진다(D571 · D660 - 엔진 사이드바의 Inbox 줄).
// 나머지 /api 는 격리 mock 인스턴스의 것이고 `/api/agent-handoffs/**` · `/api/terminals/term-1` 과 그 WS 는 이 파일이 가짜로 답한다 - 실제 CLI · PTY 는 없다.
import { test, expect } from './nablaTest.js'
import { inboxCount, needRows, openInbox as openInboxView, quietBotChats, quietDecisions } from './frame.js'

const RUN_ID = 'run-77'
const CHAT_FOLDER = 'C:/work/chat-repo'
const section = (page) => page.getByTestId('inbox-handoffs')
const card = (page) => section(page).getByTestId('handoff-card')

async function agentName(page, id) {
  const roster = await (await page.request.get('/api/registry/roster')).json()
  return (Array.isArray(roster) ? roster : roster.agents || []).find((a) => a.id === id)?.name || id
}

function fromRun(extra = {}) {
  return {
    schema: 1, id: 'hof_' + 'c'.repeat(32), requested_by: 'agent:claude', origin: { kind: 'run', run_id: RUN_ID, node: 'lead' }, target: 'claude',
    task: 'Pair with the person on the flaky upload test and fix it', task_kind: 'coding', reason: 'The upload test needs someone watching it rerun',
    cwd: null, permission_mode: 'default', route: { pick: 'routed', task_kind: 'coding', ranked: 2, rank: 1 }, surface: 'terminal',
    state: 'pending', created_at: '2026-11-04T07:40:00Z', expires_at: '2099-01-01T00:00:00Z', updated_at: '2026-11-04T07:40:00Z',
    ...extra,
  }
}

function fromChat(extra = {}) {
  return fromRun({ id: 'hof_' + 'd'.repeat(32), requested_by: 'agent:del', origin: { kind: 'chat', session_id: 'chat-12' }, route: null,
    task: 'Write the release notes from the merged pull requests', reason: 'Del asked for a writer', ...extra })
}

// 서버의 handoff · 터미널 라우트 대역 - 목록 읽기는 출처를 가리지 않고 모든 기록을 답한다(D654 - Inbox 는 `origin` 없이 읽는다). 누른 결정을 센다.
// 대화 옆 칸(D604)의 중계 라우트는 D651 3단계에 서버에서 걷었다 - 그 길로 오는 요청은 `stray` 에 남는다
async function stubRunHandoffs(page, ...rows) {
  const calls = { approve: [], cancel: [], stray: [], listed: [] }
  const state = { rows }
  const find = (id) => state.rows.find((r) => r.id === id)
  const put = (row) => { state.rows = state.rows.map((r) => (r.id === row.id ? row : r)) }
  await page.route(/\/api\/agent-handoffs(?:[/?]|$)/, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/agent-handoffs') {
      calls.listed.push(url.search)
      return route.fulfill({ json: { handoffs: state.rows } })
    }
    const hit = url.pathname.match(/^\/api\/agent-handoffs\/([^/]+)\/(approve|cancel)$/)
    if (!hit || req.method() !== 'POST' || !find(hit[1])) {
      calls.stray.push(`${req.method()} ${url.pathname}`)
      return route.fulfill({ status: 404, json: { detail: 'not in this fixture' } })
    }
    const body = req.postDataJSON()
    const row = find(hit[1])
    if (hit[2] === 'cancel') {
      calls.cancel.push({ id: row.id, body })
      put({ ...row, state: 'cancelled' })
      return route.fulfill({ json: find(row.id) })
    }
    calls.approve.push(body)
    const terminal = { id: 'term-1', label: 'Claude', agent_id: row.target, cwd: 'C:/scratch/nabla-term-1', alive: true, cols: 120, rows: 32 }
    put({ ...row, state: 'started', terminal_id: 'term-1', cwd_used: body.cwd, terminal: { id: 'term-1', alive: true } })
    return route.fulfill({ json: { handoff: find(row.id), terminal } })
  })
  await page.route(/\/api\/terminals\/term-1$/, (route) => route.fulfill({
    json: { id: 'term-1', label: 'Claude', agent_id: 'claude', cwd: 'C:/scratch/nabla-term-1', alive: true, cols: 120, rows: 32 },
  }))
  await page.routeWebSocket(/\/api\/terminals\/term-1\/stream$/, (ws) => {
    ws.onMessage(() => {})
    ws.send(JSON.stringify({ event: 'backlog', data: 'Fixture agent ready\r\n> ', info: { id: 'term-1', alive: true } }))
  })
  return calls
}

async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)                                              // Inbox 는 레일에 없다(D660) - 팔레트로 연다
}

test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 `Needs you` 와 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page); await quietDecisions(page) })

test('a run asked for a handoff: the Inbox card says who asked in which run and counts in the Inbox until the person decides', async ({ page }) => {
  // 대화의 작업 폴더가 있어도 run 의 카드는 그것을 쓰지 않는다 - 대화 밖의 요청이다
  await page.addInitScript((folder) => window.localStorage.setItem('nabla.chat.workspace', folder), CHAT_FOLDER)
  const calls = await stubRunHandoffs(page, fromRun())
  await openInbox(page)
  const claude = await agentName(page, 'claude')

  await expect(needRows(page)).toHaveText([`Continue this task with ${claude}?${claude}Approve`])
  await expect(card(page)).toHaveAttribute('data-stage', 'pending')
  await expect(card(page).getByTestId('handoff-card-title')).toHaveText(`Continue this task with ${claude}?`)
  await expect(card(page).getByTestId('handoff-card-from')).toHaveText(`Asked by ${claude} in a run · coding`)
  await expect(card(page).getByTestId('handoff-card-reason')).toHaveText('The upload test needs someone watching it rerun')
  await expect(card(page).getByTestId('handoff-card-folder')).toHaveText('A new scratch folder')
  await expect(card(page).getByTestId('handoff-card-mode')).toHaveText("The agent's own approval settings")
  await expect(card(page).getByTestId('handoff-card-run')).toBeVisible()
  await expect.poll(() => inboxCount(page)).toBe(1)
  await expect(page.getByTestId('inbox-empty-detail')).toHaveCount(0)
  expect(calls.listed.length).toBeGreaterThan(0)
  expect(calls.listed.every((search) => !search.includes('origin='))).toBe(true)          // 출처를 가리지 않는다(D654)
  expect(calls.approve).toEqual([])

  // 터미널 칸은 Chat 의 pane 에 선다 - Approve 가 칸을 놓고 그리로 간다
  await card(page).getByTestId('handoff-card-approve').click()
  await expect.poll(() => calls.approve).toEqual([{ cwd: null }])
  const tab = page.getByTestId('terminal-tab')
  await expect(tab).toBeVisible()
  await expect(page.getByTestId('inbox-tab')).toBeHidden()
  await expect(page.getByTestId('terminal-tab-title')).toHaveText(claude)
  await expect(tab.locator('.xterm-rows').first()).toContainText('Fixture agent ready')
  await expect(page.getByRole('tab', { name: claude, exact: true })).toHaveAttribute('aria-selected', 'true')

  await openInboxView(page)
  await expect(card(page)).toHaveAttribute('data-stage', 'running')
  await expect(card(page).getByTestId('handoff-card-status')).toHaveText('It is running in a terminal in Chat.')
  await expect(needRows(page)).toHaveCount(0)
  await expect.poll(() => inboxCount(page)).toBe(0)
  await card(page).getByTestId('handoff-card-show').click()
  await expect(page.getByTestId('inbox-tab')).toBeHidden()
  await expect(tab).toBeVisible()
})

test('a run that asks for bypass gets the No approvals warning and the whole task before Approve', async ({ page }) => {
  // run 이 청한 터미널도 승인 우회로 뜰 수 있다(11-04 owner 결정) - 카드는 Chat 의 bypass 카드처럼 경고 칩을 달고 과제를 접지 않는다
  const task = Array.from({ length: 8 }, (_, n) => `Step ${n + 1}: change the upload retry and rerun its test`).join('\n')
  const calls = await stubRunHandoffs(page, fromRun({ permission_mode: 'bypass', task }))
  await openInbox(page)
  await expect(card(page).getByTestId('handoff-card-mode')).toHaveText('No approvals')
  await expect(card(page).getByTestId('handoff-card-task')).toContainText('Step 8: change the upload retry')
  await expect(card(page).getByTestId('handoff-card-task-toggle')).toHaveCount(0)
  await card(page).getByTestId('handoff-card-approve').click()
  await expect.poll(() => calls.approve).toEqual([{ cwd: null }])
  await expect(page.getByTestId('terminal-tab')).toBeVisible()
})

test('Open run goes to the run that asked, Cancel starts nothing, and a decided card is gone once the person leaves the Inbox', async ({ page }) => {
  const calls = await stubRunHandoffs(page, fromRun())
  await openInbox(page)
  await card(page).getByTestId('handoff-card-run').click()
  await expect(page.getByTestId('inbox-tab')).toBeHidden()
  await expect(page.getByRole('region', { name: 'Runs', exact: true })).toBeVisible()

  // Inbox 는 레일 밖의 탭이다(D660 - 엔진이 없는 판은 전체 화면)
  await openInboxView(page)
  await card(page).getByTestId('handoff-card-cancel').click()
  await expect.poll(() => calls.cancel.length).toBe(1)
  expect(calls.cancel[0].id).toBe(fromRun().id)
  await expect(card(page)).toHaveAttribute('data-stage', 'cancelled')
  await expect(card(page).getByTestId('handoff-card-status')).toHaveText('Nothing was started.')
  expect(calls.approve).toEqual([])
  await expect(page.getByTestId('terminal-tab')).toHaveCount(0)

  // 끝난 카드는 Inbox 가 열려 있는 동안만 남는다 - 떠났다 바로 돌아와도(같은 응답이어도) 없다
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await expect(page.getByTestId('inbox-tab')).toBeHidden()
  await openInboxView(page)
  await expect(section(page)).toHaveCount(0)
})

// ── 대화에서 난 요청(D654) ── Nabla 의 Chat 화면의 카드가 걷혀 Inbox 가 그 자리다
test('a handoff asked in a chat waits in the Inbox too; one that opens a terminal is approved there like a run\'s', async ({ page }) => {
  const calls = await stubRunHandoffs(page, fromChat())
  await openInbox(page)
  await expect(needRows(page, 'handoff')).toHaveCount(1)
  await expect(card(page)).toHaveAttribute('data-surface', 'terminal')
  await expect(card(page).getByTestId('handoff-card-from')).toHaveText('Asked by Del in a chat · coding')
  await expect(card(page).getByTestId('handoff-card-run')).toHaveCount(0)
  await expect(card(page).getByTestId('handoff-card-side-chat')).toHaveCount(0)
  await expect.poll(() => inboxCount(page)).toBe(1)
  await card(page).getByTestId('handoff-card-approve').click()
  await expect.poll(() => calls.approve).toEqual([{ cwd: null }])
  await expect(page.getByTestId('terminal-tab')).toBeVisible()
  await expect(page.getByTestId('inbox-tab')).toBeHidden()
})

test('a chat handoff that would open a side chat cannot be approved: the card says why and offers Cancel only', async ({ page }) => {
  const calls = await stubRunHandoffs(page, fromChat({ surface: 'chat' }))
  await openInbox(page)
  await expect(card(page)).toHaveAttribute('data-surface', 'chat')
  await expect(card(page).getByTestId('handoff-card-side-chat')).toHaveText(
    'This handoff would open a side chat, which Nabla no longer has. Cancel it, then ask again in Chat if you still want it.')
  await expect(card(page).getByTestId('handoff-card-approve')).toHaveCount(0)
  await expect(card(page).getByTestId('handoff-card-folder-change')).toHaveCount(0)
  await expect(card(page).getByTestId('handoff-card-mode')).toHaveText('A chat beside the conversation')
  await expect.poll(() => inboxCount(page)).toBe(1)         // 사람이 정리할 일이라 수에 든다
  await card(page).getByTestId('handoff-card-cancel').click()
  await expect.poll(() => calls.cancel.length).toBe(1)
  await expect(card(page).getByTestId('handoff-card-status')).toHaveText('Nothing was started.')
  expect(calls.approve).toEqual([])
  await expect(page.getByTestId('terminal-tab')).toHaveCount(0)
})

test('a side chat that was opened before is over: the Inbox does not keep it and never asks to stop a relay', async ({ page }) => {
  // 옛 대화 옆 칸(D604)으로 넘긴 기록 - 그 칸과 중계는 D651 3단계에 걷혀 끝난 것이다. 끝난 카드는 Inbox 가 열려 있는 동안 본 것만 남는다
  const calls = await stubRunHandoffs(page, fromChat({ surface: 'chat', state: 'started', side_chat: 'side-3' }))
  await openInbox(page)
  await expect.poll(() => calls.listed.length).toBeGreaterThan(0)
  await expect(section(page)).toHaveCount(0)
  expect(calls.stray).toEqual([])
})
