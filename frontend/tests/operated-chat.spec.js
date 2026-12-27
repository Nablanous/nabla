// 봇 대화(D587) - 연결(Grok Bot)이 MCP 로 연 Chat 대화가 화면에 봇 명의로 서고, 비서(D763)는 제 대화에서 사람에게 물은 뒤 곧바로 돌고, 주인이 비서에서 뺀 연결의 지시만
// 사람의 브라우저 승인 뒤에 돌고, 사람이 거절 · 멈춤 · 닫기를 할 수 있는가.
//
// 격리 mock 서버(`NABLA_MOCK_E2E=1` + `NABLA_ROOT`)에서 진짜 흐름을 돈다: 사람(이 브라우저 세션)이 personal 연결을 만들고 `Chats` 를 켜고 열쇠를 내면, 봇은 그 열쇠만 들고
// 연결 범위 라우트(`/api/connections/<id>/chat/*` - MCP 도구 `chat_*` 가 다리로 부르는 바로 그 라우트)로 대화를 시작하고 · 보내고 · 읽고 · 멈춘다. 화면 쪽은 Inbox 의
// `Chats to approve` 구역의 줄과 Inbox 의 수, 그 줄이 여는 봇 대화 창의 머리 표지 · 승인 카드 · 대화록, Workspace 의 방의 메시지와 그 메시지가 여는 같은 창,
// Settings › Connection keys 의 `Chats` 스위치를 잰다. 봇의 이름에는 `via MCP` 가 붙지 않고 머리에는 늘 보이는 사실 줄이 없다(D596).
// 봇 대화 입력창의 `@이름` 안내도 여기서 잰다. 닫힌 대화의 `Continue in a new chat` 과 답의 `Pass to agent` 는 Nabla 의 Chat 화면과 함께 걷었다(D654).
// 실제 MCP 클라이언트(공식 SDK)로 붙는 판은 PR 의 수동 E2E 에서 돌렸다 - 이 파일은 SDK 를 요구하지 않는다.
// 승인 문이 브라우저 세션만 받는 것(토큰 · 열쇠는 403)은 pytest 가 잰다(격리 인스턴스의 브라우저는 직접 로컬 자동 세션을 가져 "세션 없음" 을 만들 수 없다).
// 스크린샷은 `NABLA_OPERATED_CHAT_SHOTS=<출력 폴더>` 일 때만 찍는다(추적되는 문서 자산에 쓰지 않는다). 사람이 도는 차례를 멈추는 시험은 차례가 몇 초 걸리는
// mock 인스턴스(서버와 이 프로세스에 같은 `NABLA_MOCK_DELAY` ≥ 2)에서만 돈다.
import { test, expect, request } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { readToken } from './auth.js'
import { openFolds } from './folds.js'
import { inboxCount, openInbox, railItem } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1440, height: 900 } })
test.describe.configure({ timeout: 120000 })    // 차례가 mock 지연(`NABLA_MOCK_DELAY`)만큼 걸린다 - 첫 시험은 차례 셋을 돈다

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'
const AGENT = process.env.NABLA_E2E_CHAT_AGENT || 'claude'
const SHOTS = process.env.NABLA_OPERATED_CHAT_SHOTS || ''
const DELAY = Number(process.env.NABLA_MOCK_DELAY || 0)
const BOT_NAME = 'Grok Bot'

test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates connections, keys, a project and chats')

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
const nav = (page, name) => railItem(page, name)          // 주 탭은 nav 에도 아래 묶음에도 선다(D669 - Workspace 는 계정 얼굴 바로 위)

async function shot(page, name) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' })
}

// 작업 폴더 - 격리 뿌리 안의 빈 git 저장소. 봇은 이름(`demo`)만 알고 경로는 모른다
function makeRepo(id) {
  const dir = join(process.env.NABLA_ROOT, 'e2e-operated', id)
  mkdirSync(dir, { recursive: true })
  const git = (...args) => execFileSync('git', args, { cwd: dir, stdio: 'ignore' })
  git('init', '-q')
  git('-c', 'user.name=Nabla E2E', '-c', 'user.email=e2e@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'init')
  return dir
}

// 사람이 연결 · 개인 에이전트(이름이 화면의 봇 이름이다) · 작업 폴더 · (고르면) 프로젝트를 만들고 Chats 를 켠다. 봇은 열쇠만 든 쿠키 없는 컨텍스트다.
// `assistant` 가 아니면 주인이 비서에서 뺀 연결이다 - 그 지시는 Nabla 에서 사람의 승인을 기다린다. 비서는 제 대화에서 묻는다(D763).
async function seed(page, label, { chats = true, project = false, assistant = false } = {}) {
  const id = `oc-${label}-${stamp()}`
  const conn = `${id}-bot`
  const repo = makeRepo(id)
  expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
  const admin = page.request
  const saved = await admin.put(`/api/connections/${conn}`, { data: {
    kind: 'personal', service: 'grok-bot', personal_assistant: assistant, can: { chat_operate: chats },
    allow: { agents: [AGENT], workspace_roots: [{ name: 'demo', path: repo }], max_permission: 'plan' } } })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  const named = await admin.put(`/api/personal-agents/${id}`, { data: { name: BOT_NAME, service: 'grok-bot', connection: conn } })
  expect(named.ok(), await named.text()).toBeTruthy()
  const issued = await admin.post(`/api/connections/${conn}/key`)
  expect(issued.ok()).toBeTruthy()
  const bot = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  let projectId = null
  if (project) {
    const added = await admin.post('/api/projects', { data: { source: 'local', path: repo, name: `Operated ${label}` } })
    expect(added.status(), await added.text()).toBe(202)
    const job = (await added.json()).job_id
    let last = null
    await expect.poll(async () => {
      last = await (await admin.get(`/api/projects/jobs/${job}`)).json()
      return last.status
    }, { timeout: 30000 }).toBe('completed')
    projectId = last.project?.project_id || last.project_id || null
  }
  return { id, conn, repo, admin, bot, projectId, base: `/api/connections/${conn}/chat` }
}

// 이 연결이 연 대화를 닫는다 - 승인을 기다리는 지시가 남으면 같은 인스턴스의 다른 스펙이 읽는 Inbox(D654 - 봇 대화의 기다림을 센다)가 흔들린다
async function closeChats(ctx, base) {
  const listed = await ctx.get(`${base}/sessions`).then((r) => (r.ok() ? r.json() : null)).catch(() => null)
  for (const chat of listed?.chats || []) await ctx.post(`${base}/sessions/${chat.session_id}/stop`, { data: { close: true } }).catch(() => {})
}

async function cleanup({ conn, admin, bot }) {
  await closeChats(bot, `/api/connections/${conn}/chat`)
  await bot.dispose()
  await admin.post(`/api/connections/${conn}/revoke`).catch(() => {})
}

const botGet = async (s, sid) => (await s.bot.get(`${s.base}/sessions/${sid}`)).json()

// 로스터가 말하는 에이전트 이름 - 목록 줄 · 머리 표지가 이 이름을 보인다
async function agentNameOf(s, id = AGENT) {
  const rows = await (await s.admin.get('/api/registry/roster')).json()
  const list = Array.isArray(rows) ? rows : rows.agents || []
  return list.find((a) => a.id === id)?.name || id
}

/** 봇이 읽는 대화가 `pred` 를 만족할 때까지 다시 읽는다 - 마지막 답을 돌려준다 */
async function botUntil(s, sid, pred, timeout = 30000) {
  let last = null
  await expect.poll(async () => { last = await botGet(s, sid); return pred(last) }, { timeout, intervals: [250, 500, 1000] }).toBe(true)
  return last
}

const answers = (view) => view.messages.filter((m) => m.role === 'assistant')

async function start(s, requestId, message, extra = {}) {
  const res = await s.bot.post(`${s.base}/sessions`, { data: { request_id: requestId, agent_id: AGENT, message, workspace: 'demo', ...extra } })
  expect(res.ok(), await res.text()).toBeTruthy()
  return res.json()
}

async function send(s, sid, requestId, message) {
  const res = await s.bot.post(`${s.base}/sessions/${sid}/messages`, { data: { request_id: requestId, message } })
  expect(res.ok(), await res.text()).toBeTruthy()
  return res.json()
}

// Inbox 를 열고 `Chats to approve` 구역에서 그 대화의 줄을 돌려준다(D654) - 지시가 사람의 승인을 기다리는 대화만 선다(D763)
async function openInboxRow(page, sid) {
  await page.goto('/')
  await openInbox(page)                                                                   // Inbox 는 레일에 없다(D660) - 팔레트로 연다
  const row = page.getByTestId('inbox-bot-chats').locator(`[data-testid="inbox-bot-chat"][data-session-id="${sid}"]`)
  await expect(row).toBeVisible({ timeout: 20000 })
  return row
}

// 그 줄을 눌러 봇 대화 창을 연다 - 승인 · 멈춤 · 닫기 · 지시 · 넘겨받기가 이 창에 있다
async function openChat(page, sid) {
  const row = await openInboxRow(page, sid)
  await row.click()
  const view = page.getByTestId('bot-chat-dialog').locator(`[data-testid="operated-chat"][data-session-id="${sid}"]`)
  await expect(view).toBeVisible()
  return view
}

test('an assistant asks in its own chat, one yes covers the whole chat, and nothing waits in Inbox', async ({ page }) => {
  const s = await seed(page, 'asks', { assistant: true, project: true })
  try {
    const first = 'List the files in this folder.'
    const ask = { request_id: 'ask-1', agent_id: AGENT, message: first, workspace: 'demo', title: 'Assistant check' }
    // 1. 첫 부름 - 아무것도 시작하지 않고 봇이 제 대화에서 물을 말과 한 번 쓰는 표를 돌려준다
    const question = await (await s.bot.post(`${s.base}/sessions`, { data: ask })).json()
    expect(question).toEqual(expect.objectContaining({ status: 'confirmation_required', started: false }))
    expect(question.question).toContain(await agentNameOf(s))
    expect(question.confirmation_id).toMatch(/^pac_[0-9a-f]{32}$/)
    expect((await (await s.bot.get(`${s.base}/sessions`)).json()).chats).toEqual([])
    await page.goto('/')
    await openInbox(page)
    await expect(page.getByTestId('inbox-tab')).toBeVisible({ timeout: 20000 })
    await expect(page.locator('[data-testid="inbox-bot-chat"]').filter({ hasText: 'Assistant check' })).toHaveCount(0)

    // 2. 사람이 봇의 대화에서 좋다고 했다 - 같은 부름에 표를 실으면 승인 화면 없이 바로 돈다
    const started = await (await s.bot.post(`${s.base}/sessions`, { data: { ...ask, confirmation_id: question.confirmation_id } })).json()
    expect(started.created, JSON.stringify(started)).toBe(true)
    const sid = started.session_id
    await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 1)

    // 3. 같은 대화의 다음 말은 다시 묻지 않는다
    const next = await send(s, sid, 'ask-2', 'Now one line about each.')
    expect(['queued', 'running', 'idle']).toContain(next.status)
    await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 2)

    // 4. 대화는 그 프로젝트의 방에 서고, 열면 승인 카드 없이 두 답이 있다. Inbox 에는 아무 줄도 없다
    await expect(page.locator(`[data-testid="inbox-bot-chat"][data-session-id="${sid}"]`)).toHaveCount(0)
    await nav(page, 'Workspace').click()
    await page.locator(`[data-testid="workspace-nav-row"][data-project-id="${s.projectId}"]`).click()
    await page.locator(`[data-testid="room-message"][data-session-id="${sid}"]`).getByRole('button').first().click()
    const view = page.getByTestId('bot-chat-dialog').locator(`[data-testid="operated-chat"][data-session-id="${sid}"]`)
    await expect(view.locator('[data-testid="operated-message"][data-role="assistant"]')).toHaveCount(2, { timeout: 15000 })
    await expect(view.getByTestId('operated-approval')).toHaveCount(0)
    await shot(page, '00-assistant-chat')
    await view.getByTestId('operated-dialog-close').click()

    // 5. 주인이 `Don't ask` 를 고르면 새 대화도 묻지 않고 시작한다
    await page.goto('/#settings/agent-access')
    const key = page.getByTestId('connection-keys').locator(`[data-connection="${s.conn}"]`)
    const mode = key.getByTestId('start-mode')
    await expect(mode).toHaveValue('supervised_strict', { timeout: 15000 })
    await key.locator('summary').click()                                                           // 고르는 칸은 접힌 줄 안에 있다(D769)
    await mode.selectOption('full_access')
    await page.getByTestId('ask-box').getByRole('button', { name: "Don't ask" }).click()
    await expect(mode).toHaveValue('full_access')
    const free = await start(s, 'free-1', 'Say hello.', { title: 'No question' })
    expect(free.created, JSON.stringify(free)).toBe(true)
    await botUntil(s, free.session_id, (v) => v.status === 'idle' && answers(v).length === 1)
  } finally { await cleanup(s) }
})

test('an app that is not an assistant starts a chat with its key, the chat shows up as the bot\'s, and each instruction runs only after the owner approves it', async ({ page }) => {
  const s = await seed(page, 'flow', { project: true })
  try {
    // 봇이 고를 수 있는 것 - 허락된 에이전트와 작업 폴더 이름뿐이다(경로는 나가지 않는다)
    const options = await (await s.bot.get(`${s.base}/agents`)).json()
    expect(options.agents.map((a) => a.agent_id)).toEqual([AGENT])
    expect(options.workspaces).toEqual(['demo'])
    expect(JSON.stringify(options)).not.toContain(JSON.stringify(s.repo).slice(1, -1))

    // 시작 - 첫 지시는 사람의 승인을 기다린다. 같은 request_id 로 다시 부르면 같은 대화다(새로 만들지 않는다)
    const first = 'List the files in this folder and say what each one is for.'
    const started = await start(s, 'start-1', first, { title: 'Folder check' })
    expect(started.created).toBe(true)
    expect(started.status).toBe('pending_approval')
    expect(started.waiting).toEqual([expect.objectContaining({ request_id: 'start-1', text: first, status: 'pending_approval' })])
    expect(started.running).toBeNull()
    const sid = started.session_id
    const replay = await start(s, 'start-1', first, { title: 'Folder check' })
    expect(replay.session_id).toBe(sid)
    expect(replay.created).toBe(false)

    // Inbox › Chats to approve(D654) - 시작 승인을 기다리는 대화가 선다. 둘째 줄은 시작한 봇뿐이고(D790 - 대화 상대 에이전트의 이름은 봇의 하네스로 읽힌다) 상태 낱말은 없다 -
    // 구역 이름이 이미 말한다. Inbox 의 수가 그 대화를 센다(세션 상태 `Waiting` 의 `start_approval`). 다른 시험이 같은 인스턴스에 둔 일이 있어 수는 하한만 잰다
    const agentName = await agentNameOf(s)
    const row = await openInboxRow(page, sid)
    await expect(row).toHaveAttribute('data-state', 'waiting', { timeout: 20000 })
    await expect(row).toContainText('Folder check')
    await expect(row.getByTestId('inbox-bot-chat-line')).toHaveText(BOT_NAME)
    await expect(row).not.toContainText(agentName)
    await expect(row).not.toContainText('MCP')
    await expect.poll(() => inboxCount(page), { timeout: 20000 }).toBeGreaterThanOrEqual(1)   // Inbox 의 수(D660 - 엔진 사이드바의 Inbox 줄)가 기다리는 봇 대화를 센다
    await shot(page, '01-inbox-bot-chats')

    // 봇 대화 창 - 머리의 봇 · 에이전트 표지 · 상태, 승인 카드(조건과 세 단추), 사람의 입력창(D595).
    // 늘 보이는 사실 줄(`Started by … · Plan only`)은 없고 작업 폴더 · 권한은 에이전트 표지의 툴팁이다
    await row.click()
    const dialog = page.getByTestId('bot-chat-dialog')
    const view = dialog.locator(`[data-testid="operated-chat"][data-session-id="${sid}"]`)
    await expect(view).toBeVisible()
    const head = view.getByTestId('operated-head')
    await expect(head.getByTestId('operated-bot-name')).toHaveText(BOT_NAME)
    await expect(head.getByTestId('operated-bot')).toHaveAttribute('title', `${BOT_NAME} started this chat`)
    await expect(head.getByTestId('operated-agent-name')).toHaveText(agentName)
    await expect(head.getByTestId('operated-agent')).toHaveText(`with${agentName}`)
    await expect(head.getByTestId('operated-agent')).toHaveAttribute('title', 'demo · Plan only')
    await expect(view.getByTestId('operated-status')).toHaveText('Waiting for you')
    await expect(view.getByTestId('operated-facts')).toHaveCount(0)
    await expect(head).not.toContainText('Started by')
    await expect(head).not.toContainText('Plan only')
    await expect(head).not.toContainText('MCP')
    const card = view.getByTestId('operated-approval')
    await expect(card).toContainText(`${BOT_NAME} wants to run this instruction.`)
    await expect(card).toContainText(first)
    await expect(card.getByTestId('operated-approval-facts')).toContainText('Plan only · demo')
    await expect(view.getByTestId('operated-composer')).toBeVisible()
    await shot(page, '02-approval-card')

    // 이 지시만 승인 - 차례가 돌고 답이 대화록에 선다. 봇도 같은 답을 읽는다
    await card.getByTestId('operated-approve').click()
    const once = await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 1)
    expect(once.approval).toEqual({ scope: 'message' })
    expect(once.messages[0]).toEqual(expect.objectContaining({ role: 'user', from: 'you', request_id: 'start-1', text: first }))
    expect(answers(once)[0].status).toBeUndefined()
    await expect(view.locator('[data-testid="operated-message"][data-role="assistant"]')).toHaveCount(1, { timeout: 15000 })
    const asked = view.locator('[data-testid="operated-message"][data-role="user"]').first()
    await expect(asked.getByTestId('operated-speaker')).toHaveText(BOT_NAME)
    await expect(view.getByTestId('operated-transcript')).not.toContainText('via MCP')
    await expect(view.getByTestId('operated-status')).toHaveCount(0)                    // 할 일이 없는 대화에는 상태 말이 없다
    await expect(view.getByTestId('operated-approval')).toHaveCount(0)
    await shot(page, '03-first-answer')

    // 다음 지시 - 상시 허락이 없으니 다시 기다린다. 이번에는 대화 전체를 승인한다
    const second = 'Now give me a one-line summary.'
    const waiting = await send(s, sid, 'send-2', second)
    expect(waiting.status).toBe('pending_approval')
    await expect(view.getByTestId('operated-approval')).toContainText(second, { timeout: 15000 })
    await view.getByTestId('operated-approve-chat').click()
    const granted = await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 2)
    expect(granted.approval.scope).toBe('chat')
    await expect(view.locator('[data-testid="operated-message"][data-role="assistant"]')).toHaveCount(2, { timeout: 15000 })

    // 상시 허락 안의 지시는 승인 카드 없이 돈다
    const third = 'Thanks. One more line about the next step, please.'
    const queued = await send(s, sid, 'send-3', third)
    expect(['queued', 'running', 'idle']).toContain(queued.status)
    const three = await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 3)
    expect(three.messages.filter((m) => m.role === 'user').map((m) => m.request_id)).toEqual(['start-1', 'send-2', 'send-3'])
    await expect(view.locator('[data-testid="operated-message"][data-role="assistant"]')).toHaveCount(3, { timeout: 15000 })
    await expect(view.getByTestId('operated-approval')).toHaveCount(0)
    await shot(page, '04-whole-chat-approved')

    // 봇 대화를 통째로 덮을 길이 없다 - 대화 문서의 통째 저장 라우트는 D651 3단계에 걷혔고 서버가 대화록을 쥔다
    const doc = await (await s.admin.get(`/api/chat/sessions/${sid}`)).json()
    const overwrite = await s.admin.put(`/api/chat/sessions/${sid}`, { data: { ...doc, messages: [] } })
    expect(overwrite.status()).toBe(405)
    expect((await (await s.admin.get(`/api/chat/sessions/${sid}`)).json()).messages).toEqual(doc.messages)

    // 창을 닫으면 Inbox 로 돌아온다 - 승인할 것이 없어진 대화는 Inbox 에 없다
    await view.getByTestId('operated-dialog-close').click()
    await expect(dialog).toHaveCount(0)
    await expect(page.locator(`[data-testid="inbox-bot-chat"][data-session-id="${sid}"]`)).toHaveCount(0, { timeout: 20000 })

    // Workspace - 그 프로젝트의 방에 `Grok Bot` 의 메시지로 서고 대화 상대 에이전트가 그 옆에 온다(꼬리표 없음)
    expect(s.projectId).toBeTruthy()
    await nav(page, 'Workspace').click()
    await expect(page.getByTestId('workspace-tab')).toBeVisible()
    await page.locator(`[data-testid="workspace-nav-row"][data-project-id="${s.projectId}"]`).click()
    const session = page.locator(`[data-testid="room-message"][data-session-id="${sid}"]`)
    await expect(session).toBeVisible({ timeout: 15000 })
    await expect(session.getByRole('button', { name: 'Folder check', exact: true })).toBeVisible()
    await expect(session.getByText(BOT_NAME, { exact: true })).toBeVisible()
    await expect(session.getByTestId('room-message-agent')).toHaveText(agentName)
    await expect(session).not.toContainText('MCP')
    await shot(page, '05-workspace-sessions')

    // 그 메시지를 누르면 같은 봇 대화 창이 열린다(D654 - Chat 으로 넘어가지 않는다). 닫으면 봇은 더 보내지 못한다.
    // 사람의 새 대화로 잇는 단추(`Continue in a new chat`)는 Nabla 의 Chat 화면과 함께 걷었다
    await session.getByRole('button').first().click()
    const again = page.getByTestId('bot-chat-dialog').locator(`[data-testid="operated-chat"][data-session-id="${sid}"]`)
    await expect(again).toBeVisible()
    await again.getByTestId('operated-close').click()
    await expect(again.getByTestId('operated-status')).toHaveText('Closed')
    await expect(again.getByTestId('operated-close')).toHaveCount(0)
    await expect(again.getByTestId('operated-continue')).toHaveCount(0)
    expect((await botGet(s, sid)).status).toBe('closed')
    const late = await s.bot.post(`${s.base}/sessions/${sid}/messages`, { data: { request_id: 'send-4', message: 'Are you still there?' } })
    expect(late.status()).toBe(409)
    await shot(page, '06-closed')
  } finally { await cleanup(s) }
})

test('the owner can decline a bot\'s instruction, and the bot reads that it was declined', async ({ page }) => {
  const s = await seed(page, 'reject')
  try {
    const asked = 'Delete the old branches.'
    const { session_id: sid } = await start(s, 'start-1', asked, { title: 'Branch cleanup' })
    const view = await openChat(page, sid)
    await view.getByTestId('operated-approval').getByTestId('operated-reject').click()
    const after = await botUntil(s, sid, (v) => answers(v).length === 1)
    expect(after.status).toBe('idle')
    expect(answers(after)[0].status).toBe('rejected')
    expect(after.messages.find((m) => m.role === 'user').text).toBe(asked)
    const declined = view.locator('[data-testid="operated-message"][data-role="assistant"][data-status="rejected"]')
    await expect(declined).toHaveCount(1)
    await expect(declined).toContainText('Declined')
    await expect(view.getByTestId('operated-approval')).toHaveCount(0)
    await shot(page, '07-declined')
  } finally { await cleanup(s) }
})

test('the owner stops a running instruction from the chat', async ({ page }) => {
  test.skip(DELAY < 2, 'Needs a mock instance whose turns take a few seconds (the same NABLA_MOCK_DELAY of 2 or more for the server and this run)')
  const s = await seed(page, 'stop')
  try {
    const { session_id: sid } = await start(s, 'start-1', 'Read every file and write a long report.', { title: 'Long report' })
    const view = await openChat(page, sid)
    await view.getByTestId('operated-approve').click()
    const running = view.getByTestId('operated-running')
    await expect(running).toBeVisible({ timeout: 15000 })
    await expect(running.getByTestId('operated-speaker')).toHaveText(BOT_NAME)
    await expect(view.getByTestId('operated-status')).toHaveText('Running')
    await shot(page, '08-running')
    await running.getByTestId('operated-stop').click()
    const after = await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 1)
    expect(answers(after)[0].status).toBe('stopped')
    await expect(view.locator('[data-testid="operated-message"][data-role="assistant"][data-status="stopped"]')).toContainText('Stopped', { timeout: 15000 })
    await expect(view.getByTestId('operated-running')).toHaveCount(0)
    await shot(page, '09-stopped')
  } finally { await cleanup(s) }
})

test('a connection reaches the chat routes only after the owner turns Chats on in Settings', async ({ page }) => {
  const s = await seed(page, 'switch', { chats: false })
  try {
    const before = await s.bot.post(`${s.base}/sessions`, { data: { request_id: 'start-1', agent_id: AGENT, message: 'Hello', workspace: 'demo' } })
    expect(before.status()).toBe(403)

    await page.goto('/')
    await railItem(page, 'Settings').click()
    await page.getByTestId('settings-nav-agent-access').click()
    const row = page.getByTestId('connection-keys').locator(`[data-connection="${s.conn}"]`)
    await expect(row).toBeVisible({ timeout: 15000 })
    await openFolds(row)
    const toggle = row.getByTestId('chats-scope-toggle')
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    await toggle.click()
    const ask = page.getByTestId('ask-box')
    await expect(ask).toContainText(`Let ${await row.getByTestId('connection-name').innerText()} start and run chats?`)
    await expect(ask).toContainText('Each instruction waits for you in Inbox')
    await shot(page, '10-chats-switch')
    await ask.getByRole('button', { name: 'Allow chats' }).click()
    await expect(toggle).toHaveAttribute('aria-checked', 'true')
    expect((await (await s.admin.get(`/api/connections/${s.conn}`)).json()).can.chat_operate).toBe(true)

    const after = await start(s, 'start-1', 'Hello')
    expect(after.status).toBe('pending_approval')
  } finally { await cleanup(s) }
})


// ── 사람의 개입(D595) ─────────────────────────────────────────────────────────

test('the owner steps into a bot chat: the message runs without approval, ahead of the bot\'s waiting instruction, under the owner\'s own face', async ({ page }) => {
  const s = await seed(page, 'step-in')
  try {
    const asked = 'Summarise this folder.'
    const { session_id: sid } = await start(s, 'start-1', asked, { title: 'Folder summary' })
    const view = await openChat(page, sid)
    // 입력창 - 승인 카드가 서 있어도 사람은 말할 수 있다. 도는 차례가 없으니 `Send now` 는 없다
    await expect(view.getByTestId('operated-approval')).toContainText(asked)
    await expect(view.getByTestId('operated-composer')).toBeVisible()
    await expect(view.getByTestId('operated-send-now')).toHaveCount(0)
    await expect(view.getByTestId('operated-send')).toBeDisabled()
    const mine = 'Before that, list only the top-level files.'
    await view.getByTestId('operated-composer-input').fill(mine)
    await shot(page, '08-owner-composer')
    await view.getByTestId('operated-send').click()

    // 사람의 지시는 승인 없이 먼저 돈다 - 봇의 첫 지시는 그동안 승인 카드로 기다린다
    const after = await botUntil(s, sid, (v) => answers(v).length === 1 && v.status === 'pending_approval')
    expect(after.messages[0]).toEqual(expect.objectContaining({ role: 'user', from: 'owner', text: mine }))
    expect(after.waiting).toEqual([expect.objectContaining({ request_id: 'start-1', status: 'pending_approval' })])
    expect(after.control).toBe('bot')
    expect(JSON.stringify(after.messages)).not.toContain('avatar')              // 봇은 사람의 이름 · 얼굴을 받지 않는다
    await expect(view.getByTestId('operated-composer-input')).toHaveValue('')
    const owner = view.locator('[data-testid="operated-message"][data-role="user"][data-from="owner"]')
    await expect(owner).toHaveCount(1, { timeout: 15000 })
    await expect(owner).toContainText('You')                                     // 프로필이 이름을 말하지 않는 PC 의 기본
    await expect(owner.getByTestId('avatar')).toHaveCount(1)                     // 사람의 얼굴은 프로필 얼굴이다
    await expect(view.getByTestId('operated-approval')).toContainText(asked)

    // 봇의 지시를 승인하면 이어서 돈다. 대화록에는 두 쪽이 각자의 이름 · 얼굴로 선다
    await view.getByTestId('operated-approve').click()
    await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 2)
    const bot = view.locator('[data-testid="operated-message"][data-role="user"][data-from="bot"]')
    await expect(bot).toHaveCount(1, { timeout: 15000 })
    await expect(bot).toContainText(BOT_NAME)
    await expect(bot).not.toContainText('via MCP')                               // 봇의 이름에 꼬리표가 없다(D596)
    await expect(bot.getByTestId('avatar')).toHaveCount(0)                       // 봇의 얼굴은 사람의 얼굴이 아니다
    await expect(bot.locator('svg, img').first()).toBeVisible()
    await shot(page, '09-two-faces')
  } finally { await cleanup(s) }
})

test('Take over withdraws what the bot queued and blocks new instructions until the owner hands the chat back', async ({ page }) => {
  const s = await seed(page, 'take-over')
  try {
    const { session_id: sid } = await start(s, 'start-1', 'Plan the release.', { title: 'Release plan' })
    await send(s, sid, 'send-2', 'And write the changelog.')
    const view = await openChat(page, sid)
    await expect(view.getByTestId('operated-handback')).toHaveCount(0)
    await view.getByTestId('operated-takeover').click()
    await expect(view.getByTestId('operated-taken')).toHaveText('Taken over')
    await expect(view.getByTestId('operated-approval')).toHaveCount(0)
    await expect(view.getByTestId('operated-takeover')).toHaveCount(0)

    // 봇이 읽는 것 - 운전석은 사람이고, 봇의 기다리던 지시 둘은 거두어졌고, 새 지시는 409
    const taken = await botUntil(s, sid, (v) => v.control === 'owner')
    expect(taken.waiting).toEqual([])
    expect(answers(taken).map((m) => m.status)).toEqual(['withdrawn', 'withdrawn'])
    const blocked = await s.bot.post(`${s.base}/sessions/${sid}/messages`, { data: { request_id: 'send-3', message: 'Hello?' } })
    expect(blocked.status()).toBe(409)
    expect(await blocked.text()).toContain('The owner took over this chat')
    await shot(page, '10-taken-over')

    // 넘겨받은 동안에도 사람은 계속 말한다
    await view.getByTestId('operated-composer-input').fill('I will do the plan myself. Just list the open work.')
    await view.getByTestId('operated-send').click()
    const ran = await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 3)
    expect(answers(ran).map((m) => m.status || 'ok')).toEqual(['withdrawn', 'withdrawn', 'ok'])

    // 돌려주면 봇이 다시 보낼 수 있다 - 지시마다 승인은 그대로다
    await view.getByTestId('operated-handback').click()
    await expect(view.getByTestId('operated-taken')).toHaveCount(0)
    await expect(view.getByTestId('operated-takeover')).toBeVisible()
    const later = await send(s, sid, 'send-4', 'Back to you. One more thing.')
    expect(later.status).toBe('pending_approval')
    expect(later.control).toBe('bot')
    await expect(view.getByTestId('operated-approval')).toContainText('Back to you. One more thing.', { timeout: 15000 })
    await shot(page, '11-handed-back')
  } finally { await cleanup(s) }
})

test('Send now stops the running turn and the owner message runs next', async ({ page }) => {
  test.skip(DELAY < 2, 'Needs a mock instance whose turns take a few seconds (the same NABLA_MOCK_DELAY of 2 or more for the server and this run)')
  const s = await seed(page, 'send-now')
  try {
    const { session_id: sid } = await start(s, 'start-1', 'Read every file and write a long report.', { title: 'Long report' })
    const view = await openChat(page, sid)
    await view.getByTestId('operated-approve').click()
    await expect(view.getByTestId('operated-running')).toBeVisible({ timeout: 20000 })
    // 도는 차례가 있으면 `Send now` 가 서고 글이 있어야 켜진다
    await expect(view.getByTestId('operated-send-now')).toBeDisabled()
    const input = view.getByTestId('operated-composer-input')
    await input.fill('Stop that. Just say hello.')
    await expect(view.getByTestId('operated-send-now')).toBeEnabled()
    await shot(page, '12-send-now')
    await view.getByTestId('operated-send-now').click()

    const done = await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 2, 60000)
    expect(answers(done).map((m) => m.status || 'ok')).toEqual(['stopped', 'ok'])                          // 끊긴 차례는 stopped, 사람의 지시가 이어서 돌았다
    expect(done.messages.filter((m) => m.role === 'user').map((m) => m.from)).toEqual(['you', 'owner'])
    await expect(view.locator('[data-testid="operated-message"][data-role="assistant"][data-status="stopped"]')).toHaveCount(1, { timeout: 15000 })
    await expect(view.getByTestId('operated-running')).toHaveCount(0)
    await shot(page, '13-after-send-now')
  } finally { await cleanup(s) }
})

// ── 봇 대화 입력창의 `@이름`(D596) ─────────────────────────────────────────────────────────────────────────
// 닫힌 대화를 사람의 새 대화로 잇기 · 답을 옆 칸으로 넘기기(Pass to agent) · 사람의 Chat 입력창의 `@이름` 시험은 그 화면과 함께 걷었다(D654)
async function answeredChat(s, page, title, ask = 'Summarise the README in two lines.', extra = {}) {
  const { session_id: sid } = await start(s, 'start-1', ask, { title, ...extra })
  const view = await openChat(page, sid)
  await view.getByTestId('operated-approve').click()
  const done = await botUntil(s, sid, (v) => v.status === 'idle' && answers(v).length === 1)
  await expect(view.locator('[data-testid="operated-message"][data-role="assistant"]')).toHaveCount(1, { timeout: 15000 })
  return { sid, view, answer: answers(done)[0].text }
}

// ── 병합(#424 × D596): 주인의 이름을 말한 봇 · 봇 대화 입력창의 `@이름` ─────────────────
test('a bot that takes the owner\'s name stands under its connection, and the bot chat composer says who a mention reaches', async ({ page }) => {
  const s = await seed(page, 'twin')
  try {
    // 프로필이 이름을 말하지 않은 주인은 `You` 로 선다. 서버는 `You!` 를 받으므로, 그 이름을 말한 봇은 연결의 이름과 얼굴로 선다(D596)
    const { sid, view } = await answeredChat(s, page, 'Twin check', 'Plan the release.', { caller: { id: 'twin', name: 'You!' } })
    await expect(view.getByTestId('operated-bot-name')).toHaveText(BOT_NAME)
    const botLine = view.locator('[data-testid="operated-message"][data-role="user"][data-from="bot"]')
    await expect(botLine.getByTestId('operated-speaker')).toHaveText(BOT_NAME)
    await expect(view.getByTestId('operated-transcript')).not.toContainText('You!')
    expect((await botGet(s, sid)).messages[0].text).toBe('Plan the release.')

    // 입력창의 `@이름` - 이 대화의 봇은 알림이 가지 않고 다음에 읽을 때 본다. 다른 에이전트는 이 글이 누구에게 가는지만 말한다 - 옆 대화로 넘기는
    // 단추(`Pass to …`)는 옆 칸과 함께 걷었다(D654). 쓴 글은 그대로다
    const otherId = AGENT === 'codex' ? 'claude' : 'codex'
    const otherName = await agentNameOf(s, otherId)
    const box = view.getByTestId('operated-composer-input')
    const typed = `@grokbot and @${otherId}, check the release notes`
    await box.fill(typed)
    const note = view.getByTestId('mention-note')
    await expect(note.locator('[data-testid="mention-note-line"][data-kind="bot"]'))
      .toHaveText(`${BOT_NAME} won't be notified. It sees your message the next time it reads this chat.`, { timeout: 15000 })
    const line = note.locator('[data-testid="mention-note-line"][data-kind="agent"]')
    await expect(line).toContainText('This message goes to')
    await expect(note.getByTestId('mention-note-action')).toHaveCount(0)
    await expect(note).not.toContainText(`Pass to ${otherName}`)
    await expect(box).toHaveValue(typed)
    await shot(page, '19-bot-chat-mention')
    expect((await botGet(s, sid)).messages.length).toBe(2)
  } finally { await cleanup(s) }
})
