// 봇 대화의 화자 신원(D593) - MCP 로 붙은 봇(Grok Bot · dot · Muse)이 연 대화가 그 봇의 이름과 얼굴로 서는가. Grok Bot 은 연결 하나를 여러 봇이 나눠 쓴다
// (Nablanous PM · Marlow PM · Beacon PM) - 저마다 제 이름 · 얼굴이고 일반 "Grok Bot" 이 아니다.
//
// 격리 mock 서버(`NABLA_MOCK_E2E=1` + `NABLA_ROOT`)에서 진짜 흐름을 돈다: 사람(이 브라우저 세션)이 연결 셋(서비스 grok-bot · dot · muse)을 만들고 Chats 를 켜고 열쇠를 낸다.
// 봇은 그 열쇠만 든 쿠키 없는 컨텍스트로 연결 범위 라우트(MCP 도구 `chat_start` · `chat_send` 가 다리로 부르는 그 라우트)를 부르고, 신원은 인자 `caller`(이름 · 그림의 data: URL)다.
// 화면 쪽은 Inbox 의 Bot chats 줄 얼굴 · 표지(D654 - 옛 자리는 Chat history), 봇 대화 창의 머리 표지 · 승인 카드 · 지시와 답의 머리 줄, Workspace › Sessions 의 줄을 잰다.
//   · 봇이 보낸 그림은 `[data-bot-face="caller"] img`(그 data: URL), 그림이 없으면 그 연결 서비스의 기본 얼굴 `[data-bot-face="service"] [data-logo="<서비스>-avatar"]` 다.
//   · 그림은 시험이 그린 PNG 다(실제 캐릭터 사진을 저장소에 넣지 않는다).
// 스크린샷은 `NABLA_BOT_AVATAR_SHOTS=<출력 폴더>` 일 때만 찍는다.
import { test, expect, request } from './nablaTest.js'
import { execFileSync } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { deflateSync } from 'node:zlib'
import { readToken } from './auth.js'
import { openInbox, railItem } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1440, height: 900 } })
test.describe.configure({ timeout: 180000 })

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'
const AGENT = process.env.NABLA_E2E_CHAT_AGENT || 'claude'
const SHOTS = process.env.NABLA_BOT_AVATAR_SHOTS || ''
const DELAY = Number(process.env.NABLA_MOCK_DELAY || 0)

test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates connections, keys, a project and chats')

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
const nav = (page, name) => railItem(page, name)          // 주 탭은 nav 에도 아래 묶음에도 선다(D669 - Workspace 는 계정 얼굴 바로 위)
// 봇이 스스로 말하는 이름(`caller.name`)은 실행마다 꼬리를 단다 - 서버는 다른 연결에 묶인 개인 에이전트의 이름을 받지 않는데(`bot_callers.TAKEN_HINT`, D593),
// 같은 인스턴스의 다른 스펙(agent-messaging · network-thread)이 `Nablanous PM` · `Marlow PM` · `Beacon PM` 개인 에이전트를 만들고 남긴다. 스크린샷(`SHOTS`)은
// 깨끗한 뿌리에서 찍으므로 그때는 꼬리 없는 그 이름이다
const TAIL = SHOTS ? '' : ` ${stamp().slice(-4)}`
const NABLANOUS_PM = `Nablanous PM${TAIL}`
const MARLOW_PM = `Marlow PM${TAIL}`
const BEACON_PM = `Beacon PM${TAIL}`

async function shot(page, name) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  // 앱 시작의 알림(에이전트를 찾았다 따위)이 장면을 가리지 않게 닫고, 그림이 다 그려진 뒤에 찍는다
  const toasts = page.getByTestId('toast')
  for (let i = await toasts.count(); i > 0; i--) await toasts.first().getByRole('button', { name: 'Dismiss' }).click().catch(() => {})
  await page.evaluate(() => Promise.all([...document.images].map((i) => (i.complete ? null : new Promise((r) => { i.onload = i.onerror = r })))))
  await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' })
}

// ── 시험의 얼굴 그림 - 둥근 얼굴에 눈 둘(PNG, node:zlib 만) ─────────────────────────────────────────
const CRC = Array.from({ length: 256 }, (_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})
const crc32 = (buf) => {
  let c = 0xffffffff
  for (const b of buf) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}
function pngChunk(type, data) {
  const len = Buffer.alloc(4)
  len.writeUInt32BE(data.length)
  const body = Buffer.concat([Buffer.from(type, 'ascii'), data])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(body))
  return Buffer.concat([len, body, crc])
}

/** 둥근 얼굴의 PNG data: URL - `rgb` 몸빛, `wide` 면 가로로 넓은 콩 모양. 흰 눈에 검은 눈동자 */
function face([r, g, b], { size = 96, wide = false } = {}) {
  const rows = []
  const cx = (size - 1) / 2
  const cy = (size - 1) / 2
  const rx = wide ? size * 0.47 : size * 0.44
  const ry = wide ? size * 0.36 : size * 0.44
  const eyes = [[cx - size * 0.15, cy - size * 0.06], [cx + size * 0.15, cy - size * 0.06]]
  for (let y = 0; y < size; y++) {
    const row = [0]
    for (let x = 0; x < size; x++) {
      const inside = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1
      const eye = eyes.find(([ex, ey]) => ((x - ex) / (size * 0.07)) ** 2 + ((y - ey) / (size * 0.1)) ** 2 <= 1)
      const pupil = eye && ((x - eye[0] - size * 0.015) / (size * 0.035)) ** 2 + ((y - eye[1] - size * 0.02) / (size * 0.05)) ** 2 <= 1
      if (!inside) row.push(0, 0, 0, 0)
      else if (pupil) row.push(28, 28, 32, 255)
      else if (eye) row.push(255, 255, 255, 255)
      else row.push(r, g, b, 255)
    }
    rows.push(Buffer.from(row))
  }
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(size, 0)
  ihdr.writeUInt32BE(size, 4)
  ihdr.set([8, 6, 0, 0, 0], 8)
  const png = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), pngChunk('IHDR', ihdr),
    pngChunk('IDAT', deflateSync(Buffer.concat(rows))), pngChunk('IEND', Buffer.alloc(0))])
  return 'data:image/png;base64,' + png.toString('base64')
}

const NABLANOUS = face([150, 96, 52], { wide: true })     // 갈색 콩
const MARLOW = face([70, 120, 235])                        // 파란 공

// ── 사람이 하는 준비 ─────────────────────────────────────────────────────────────────────────
function makeRepo(id) {
  const dir = join(process.env.NABLA_ROOT, 'e2e-bot-avatars', id)
  mkdirSync(dir, { recursive: true })
  const git = (...args) => execFileSync('git', args, { cwd: dir, stdio: 'ignore' })
  git('init', '-q')
  git('-c', 'user.name=Nabla E2E', '-c', 'user.email=e2e@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'init')
  return dir
}

/** 연결 하나(Chats 켬 · 그 폴더) + 사람이 정한 이름의 개인 에이전트 + 열쇠 - 봇은 열쇠만 든 컨텍스트다. `service` 는 연결의 서비스(사람이 적는 글),
 *  `agentService` 는 개인 에이전트의 서비스(Agent Hub › Bots 카드가 얼굴을 고르는 값)다 */
async function connection(admin, id, { key, service, name, agentService = service }, repo) {
  const conn = `${id}-${key}`
  const saved = await admin.put(`/api/connections/${conn}`, { data: {
    kind: 'personal', service, personal_assistant: false, can: { chat_operate: true },           // 비서에서 뺀 연결 - 첫 지시가 Inbox 에서 기다린다(D763)
    allow: { agents: [AGENT], workspace_roots: [{ name: 'demo', path: repo }], max_permission: 'plan' } } })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  const named = await admin.put(`/api/personal-agents/${conn}-agent`, { data: { name, service: agentService, connection: conn } })
  expect(named.ok(), await named.text()).toBeTruthy()
  const issued = await admin.post(`/api/connections/${conn}/key`)
  expect(issued.ok()).toBeTruthy()
  const bot = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  return { conn, bot, base: `/api/connections/${conn}/chat` }
}

async function addProject(admin, repo, name) {
  const added = await admin.post('/api/projects', { data: { source: 'local', path: repo, name } })
  expect(added.status(), await added.text()).toBe(202)
  const job = (await added.json()).job_id
  let last = null
  await expect.poll(async () => {
    last = await (await admin.get(`/api/projects/jobs/${job}`)).json()
    return last.status
  }, { timeout: 30000 }).toBe('completed')
  return last.project?.project_id || last.project_id || null
}

async function start(c, requestId, title, message, caller) {
  const res = await c.bot.post(`${c.base}/sessions`, { data: { request_id: requestId, agent_id: AGENT, title, message, workspace: 'demo',
    ...(caller ? { caller } : {}) } })
  expect(res.ok(), await res.text()).toBeTruthy()
  return res.json()
}

async function botUntil(c, sid, pred, timeout = 45000) {
  let last = null
  await expect.poll(async () => { last = await (await c.bot.get(`${c.base}/sessions/${sid}`)).json(); return pred(last) },
    { timeout, intervals: [250, 500, 1000] }).toBe(true)
  return last
}

const answers = (view) => view.messages.filter((m) => m.role === 'assistant')
const historyRow = (page, sid) => page.getByTestId('inbox-bot-chats').locator(`[data-testid="inbox-bot-chat"][data-session-id="${sid}"]`)
const dialog = (page) => page.getByTestId('bot-chat-dialog')
// 열린 봇 대화 창이 있으면 닫는다 - 창은 뒤의 화면을 막는다
async function closeView(page) {
  if (await dialog(page).count()) {
    await dialog(page).getByTestId('operated-dialog-close').click()
    await expect(dialog(page)).toHaveCount(0)
  }
}

// 이 연결이 연 대화를 닫는다 - 승인을 기다리는 지시가 남으면 같은 인스턴스의 다른 스펙이 읽는 Inbox(D654 - 봇 대화의 기다림을 센다)가 흔들린다
async function closeChats(ctx, base) {
  const listed = await ctx.get(`${base}/sessions`).then((r) => (r.ok() ? r.json() : null)).catch(() => null)
  for (const chat of listed?.chats || []) await ctx.post(`${base}/sessions/${chat.session_id}/stop`, { data: { close: true } }).catch(() => {})
}

async function openView(page, sid) {
  await closeView(page)
  await historyRow(page, sid).click()
  const view = dialog(page).locator(`[data-testid="operated-chat"][data-session-id="${sid}"]`)
  await expect(view).toBeVisible()
  return view
}

test('bots on MCP show their own names and faces in Inbox, the project room and every message header', async ({ page }) => {
  const id = `ba-${stamp()}`
  const repo = makeRepo(id)
  expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
  const admin = page.request
  // 이 PC 의 실제 Grok Bot 연결처럼 연결의 서비스는 `grok`, 개인 에이전트의 서비스는 `grok-bot` 이다 - 얼굴은 Agent Hub 처럼 개인 에이전트 쪽을 본다
  const grok = await connection(admin, id, { key: 'grok', service: 'grok', name: 'Grok Bot', agentService: 'grok-bot' }, repo)
  const dot = await connection(admin, id, { key: 'dot', service: 'dot', name: 'dot' }, repo)
  const muse = await connection(admin, id, { key: 'muse', service: 'muse', name: 'Muse', agentService: 'other' }, repo)   // 개인 에이전트의 서비스 표에는 muse 가 없다 - 얼굴은 연결의 서비스가 정한다
  const projectId = await addProject(admin, repo, `Bot avatars ${id}`)
  try {
    // Grok Bot 연결 하나를 세 봇이 나눠 쓴다 - 둘은 제 그림을 보내고 하나는 이름만 보낸다(그 연결 서비스의 기본 얼굴)
    const nab = await start(grok, 'nab-1', 'Nablanous weekly plan', 'Draft this week\'s plan for the Nablanous org from the open issues.',
      { id: 'nablanous-pm', name: NABLANOUS_PM, avatar: NABLANOUS })
    const jay = await start(grok, 'jay-1', 'Marlow release check', 'Check what blocks the next Marlow release.',
      { id: 'marlow-pm', name: MARLOW_PM, avatar: MARLOW })
    const bcn = await start(grok, 'bcn-1', 'Beacon backlog', 'Sort the Beacon backlog by risk.', { id: 'beacon-pm', name: BEACON_PM })
    // dot · Muse 는 신원 없이 - 사람이 정한 이름과 서비스의 캐릭터 사진으로 선다
    const dotChat = await start(dot, 'dot-1', 'dot morning brief', 'Summarise what changed overnight.')
    const museChat = await start(muse, 'muse-1', 'Muse reading list', 'List three things worth reading about MCP icons.')
    expect(nab.waiting[0].caller).toEqual({ id: 'nablanous-pm', name: NABLANOUS_PM })
    expect(jay.waiting[0].caller).toEqual({ id: 'marlow-pm', name: MARLOW_PM })
    expect(dotChat.waiting[0].caller).toBeUndefined()

    // ── Inbox › Chats to approve(D654) - 다섯 대화 모두 첫 지시의 승인을 기다린다 ──
    await page.goto('/')
    await openInbox(page)                                                                 // Inbox 는 레일에 없다(D660) - 팔레트로 연다
    const rows = [
      [nab, NABLANOUS_PM, NABLANOUS], [jay, MARLOW_PM, MARLOW], [bcn, BEACON_PM, 'grok-bot-avatar'],
      [dotChat, 'dot', 'dot-avatar'], [museChat, 'Muse', 'muse-avatar'],
    ]
    for (const [chat, name, faceOf] of rows) {
      const row = historyRow(page, chat.session_id)
      await expect(row).toBeVisible({ timeout: 20000 })
      // 둘째 줄은 시작한 봇뿐이다(D790 - 꼬리표도, 봇이 부리는 에이전트의 이름도 없다)
      await expect(row.getByTestId('inbox-bot-chat-line')).toHaveText(name)
      await expect(row).not.toContainText('MCP')
      if (faceOf.startsWith('data:')) {
        await expect(row.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', faceOf)
      } else {
        await expect(row.locator(`[data-bot-face="service"] [data-logo="${faceOf}"]`)).toHaveCount(1)
      }
    }
    // 다른 봇의 얼굴을 빌리지 않는다 - 그림이 없는 Beacon PM 은 봇들의 그림이 아니라 Grok Bot 의 기본 얼굴이다
    await expect(historyRow(page, bcn.session_id).locator('[data-bot-face="caller"]')).toHaveCount(0)
    await shot(page, '01-inbox-bot-chats')

    // ── 봇 대화 보기: Nablanous PM 의 대화 - 머리 표지 · 승인 카드 · 지시와 답의 머리 줄 ──
    const view = await openView(page, nab.session_id)
    await expect(view.getByTestId('operated-bot-name')).toHaveText(NABLANOUS_PM)
    await expect(view.locator('[data-testid="operated-bot"] [data-bot-face="caller"] img')).toHaveAttribute('src', NABLANOUS)
    await expect(view.getByTestId('operated-bot')).toHaveAttribute('title', `${NABLANOUS_PM} started this chat through your Grok Bot connection`)
    await expect(view.getByTestId('operated-facts')).toHaveCount(0)
    const card = view.getByTestId('operated-approval')
    await expect(card).toContainText(`${NABLANOUS_PM} wants to run this instruction.`)
    await expect(card.getByTestId('operated-approval-via')).toHaveText('Sent through your Grok Bot connection')
    await expect(card.getByTestId('operated-approval-via')).toHaveAttribute('title', 'The bot chose this name and picture')
    await expect(card.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', NABLANOUS)
    await card.getByTestId('operated-approve').click()
    await botUntil(grok, nab.session_id, (v) => v.status === 'idle' && answers(v).length === 1)
    const asked = view.locator('[data-testid="operated-message"][data-role="user"]').first()
    await expect(asked.getByTestId('operated-speaker')).toHaveText(NABLANOUS_PM, { timeout: 15000 })
    await expect(asked.getByTestId('operated-speaker')).toHaveAttribute('title', `${NABLANOUS_PM}, through your Grok Bot connection`)
    await expect(asked.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', NABLANOUS)
    const answered = view.locator('[data-testid="operated-message"][data-role="assistant"]').first()
    await expect(answered.locator('[data-testid="operated-header"] .agent-face')).toHaveCount(1)
    await expect(answered.getByTestId('operated-speaker')).not.toHaveText(/via MCP/)
    // 같은 연결의 다른 봇이 이 대화에 지시를 보낸다 - 그 지시는 Marlow PM 의 이름 · 얼굴로 선다
    const follow = await grok.bot.post(`${grok.base}/sessions/${nab.session_id}/messages`, { data: {
      request_id: 'jay-2', message: 'Also list what the Marlow release needs from Nablanous.', caller: { id: 'marlow-pm' } } })
    expect(follow.ok(), await follow.text()).toBeTruthy()
    await expect(card).toContainText(`${MARLOW_PM} wants to run this instruction.`, { timeout: 15000 })
    await expect(card.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', MARLOW)
    await card.getByTestId('operated-reject').click()
    const declined = view.locator('[data-testid="operated-message"][data-role="user"]').nth(1)
    await expect(declined.getByTestId('operated-speaker')).toHaveText(MARLOW_PM, { timeout: 15000 })
    await expect(declined.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', MARLOW)
    await expect(view.locator('[data-testid="operated-message"][data-role="assistant"][data-status="rejected"]')).toHaveCount(1)
    await shot(page, '02-message-headers-grok-bot-family')

    // ── dot 의 대화 - 신원 없이 온 봇은 사람이 정한 이름과 서비스의 캐릭터 사진이다 ──
    const dotView = await openView(page, dotChat.session_id)
    await expect(dotView.getByTestId('operated-bot-name')).toHaveText('dot')
    await expect(dotView.locator('[data-testid="operated-bot"] [data-logo="dot-avatar"]')).toHaveCount(1)
    const dotCard = dotView.getByTestId('operated-approval')
    await expect(dotCard).toContainText('dot wants to run this instruction.')
    await expect(dotCard.getByTestId('operated-approval-via')).toHaveCount(0)        // 이름이 연결의 이름이라 출처를 따로 밝힐 것이 없다
    await dotCard.getByTestId('operated-approve').click()
    await botUntil(dot, dotChat.session_id, (v) => v.status === 'idle' && answers(v).length === 1)
    const dotAsked = dotView.locator('[data-testid="operated-message"][data-role="user"]').first()
    await expect(dotAsked.getByTestId('operated-speaker')).toHaveText('dot', { timeout: 15000 })
    await expect(dotAsked.locator('[data-bot-face="service"] [data-logo="dot-avatar"]')).toHaveCount(1)
    await expect(dotView.locator('[data-testid="operated-message"][data-role="assistant"]')).toHaveCount(1)
    await shot(page, '03-message-headers-dot')

    // ── Muse 의 대화 - Muse 의 캐릭터 사진 ──
    const museView = await openView(page, museChat.session_id)
    await expect(museView.getByTestId('operated-bot-name')).toHaveText('Muse')
    await expect(museView.locator('[data-testid="operated-bot"] [data-logo="muse-avatar"]')).toHaveCount(1)
    await expect(museView.getByTestId('operated-approval').locator('[data-logo="muse-avatar"]')).toHaveCount(1)
    await shot(page, '04-approval-card-muse')

    // ── Workspace - 같은 대화들이 그 프로젝트의 방에 봇 얼굴 · 이름으로 선다 ──
    expect(projectId).toBeTruthy()
    await closeView(page)
    await nav(page, 'Workspace').click()
    await expect(page.getByTestId('workspace-tab')).toBeVisible()
    await page.locator(`[data-testid="workspace-nav-row"][data-project-id="${projectId}"]`).click()
    for (const [chat, name, faceOf] of rows) {
      const session = page.locator(`[data-testid="room-message"][data-session-id="${chat.session_id}"]`)
      await expect(session).toBeVisible({ timeout: 15000 })
      await expect(session.getByText(name, { exact: true })).toBeVisible()
      await expect(session.getByTestId('room-message-agent')).toBeVisible()
      await expect(session).not.toContainText('MCP')
      if (faceOf.startsWith('data:')) await expect(session.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', faceOf)
      else await expect(session.locator(`[data-bot-face="service"] [data-logo="${faceOf}"]`)).toHaveCount(1)
    }
    await shot(page, '05-project-room')
  } finally {
    for (const c of [grok, dot, muse]) {
      await closeChats(c.bot, c.base)
      await c.bot.dispose()
      await admin.post(`/api/connections/${c.conn}/revoke`).catch(() => {})
    }
  }
})

// 도는 차례의 머리 줄도 그 지시를 보낸 봇이다 - 차례가 몇 초 걸리는 mock 인스턴스(서버와 이 프로세스에 같은 `NABLA_MOCK_DELAY` ≥ 2)에서만 돈다
test('a running instruction shows the face and name of the bot that sent it', async ({ page }) => {
  test.skip(DELAY < 2, 'Needs a mock instance whose turns take a few seconds (the same NABLA_MOCK_DELAY of 2 or more for the server and this run)')
  const id = `bar-${stamp()}`
  const repo = makeRepo(id)
  expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
  const admin = page.request
  const grok = await connection(admin, id, { key: 'grok', service: 'grok', name: 'Grok Bot', agentService: 'grok-bot' }, repo)
  try {
    const chat = await start(grok, 'run-1', 'Nablanous long report', 'Read every open issue and write a long report.',
      { id: 'nablanous-pm', name: NABLANOUS_PM, avatar: NABLANOUS })
    await page.goto('/')
    await openInbox(page)                                                                 // Inbox 는 레일에 없다(D660) - 팔레트로 연다
    await expect(historyRow(page, chat.session_id)).toBeVisible({ timeout: 20000 })
    const view = await openView(page, chat.session_id)
    await view.getByTestId('operated-approve').click()
    const running = view.getByTestId('operated-running')
    await expect(running).toBeVisible({ timeout: 15000 })
    await expect(running.getByTestId('operated-speaker')).toHaveText(NABLANOUS_PM)
    await expect(running.locator('[data-bot-face="caller"] img')).toHaveAttribute('src', NABLANOUS)
    await shot(page, '06-running-turn-nablanous')
    await running.getByTestId('operated-stop').click()
    await botUntil(grok, chat.session_id, (v) => v.status === 'idle' && answers(v).length === 1)
    await expect(view.getByTestId('operated-running')).toHaveCount(0, { timeout: 15000 })
  } finally {
    await closeChats(grok.bot, grok.base)
    await grok.bot.dispose()
    await admin.post(`/api/connections/${grok.conn}/revoke`).catch(() => {})
  }
})
