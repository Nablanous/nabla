// Nabla network(D592) - 연결(에이전트)이 다른 에이전트의 봇 대화 · 주인이 연 대화 · 메일함에 메시지를 보내면, 받는 대화의 화면에 목업 꼴의 접히는 한 줄
// (`2 messages · <얼굴> Nablanous PM`)이 서고, 그 메일이 그 대화의 차례에 동료의 말로 실리고, 답과 상태가 보낸 이에게 돌아가는가. 짝의 메일은 봇 대화의 차례를
// 승인 없이 바로 열고(D626), 주인이 연 대화의 메일은 주인의 다음 차례를 기다린다(그 대화를 여닫는 화면 시험은 Nabla 의 Chat 화면과 함께 걷었다, D654).
// 봇 대화는 Inbox 의 Bot chats 구역이 여는 창에서 연다(D654).
//
// 격리 mock 서버(`NABLA_MOCK_E2E=1` + `NABLA_ROOT`)에서 진짜 흐름을 돈다: 사람(이 브라우저 세션)이 personal 연결 둘을 만들고 `Chats` · `Messages` 를 켜고 짝을 지어
// 열쇠를 내면, 두 봇은 열쇠만 든 쿠키 없는 컨텍스트로 연결 범위 라우트(`/api/connections/<id>/network/*` · `/chat/*` - MCP 도구 `list_team` · `send_message` ·
// `check_inbox` · `message_status` · `chat_*` 가 다리로 부르는 바로 그 라우트)를 부른다. 공식 MCP SDK 로 붙는 판은 PR 의 수동 E2E 가 돌렸다 - 이 파일은 SDK 를 요구하지 않는다.
// 차례의 프롬프트는 격리 뿌리의 run 기록(`run.json` 의 `query`)으로 잰다. 스크린샷은 `NABLA_AGENT_MESSAGING_SHOTS=<출력 폴더>` 일 때만 찍는다(추적되는 문서 자산에 쓰지 않는다).
import { test, expect, request } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { readToken } from './auth.js'
import { openFolds } from './folds.js'
import { openInbox, railItem } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1440, height: 900 } })
test.describe.configure({ timeout: 240000 })    // 차례가 mock 지연(`NABLA_MOCK_DELAY`)만큼 걸리고 화면은 5초마다 메일을 다시 읽는다

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'
const AGENT = process.env.NABLA_E2E_CHAT_AGENT || 'claude'
const AGENT_NAME = process.env.NABLA_E2E_CHAT_AGENT_NAME || 'Claude Code'
const SHOTS = process.env.NABLA_AGENT_MESSAGING_SHOTS || ''

test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates connections, keys and chats')

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

async function shot(page, name, target = null) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  const path = join(SHOTS, `${name}.png`)
  if (target) await target.screenshot({ path, animations: 'disabled' })
  else await page.screenshot({ path, animations: 'disabled' })
}

// 작업 폴더 - 격리 뿌리 안의 빈 git 저장소. 봇은 이름(`demo`)만 알고 경로는 모른다
function makeRepo(id) {
  const dir = join(process.env.NABLA_ROOT, 'e2e-network', id)
  mkdirSync(dir, { recursive: true })
  const git = (...args) => execFileSync('git', args, { cwd: dir, stdio: 'ignore' })
  git('init', '-q')
  git('-c', 'user.name=Nabla E2E', '-c', 'user.email=e2e@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'init')
  return dir
}

async function login(page) {
  expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
  return page.request
}

// 사람이 연결(personal) · 개인 에이전트 이름(화면의 보낸 이 이름) · 작업 폴더를 만들고 Chats · Messages 를 켠다. `peers` 는 이 연결의 문서에 적는 짝이다(한쪽이면 두 방향).
async function makeBot(admin, id, name, repo, { peers = [], messages = true } = {}) {
  const allow = { agents: [AGENT], workspace_roots: [{ name: 'demo', path: repo }], max_permission: 'plan', ...(peers.length ? { message_peers: peers } : {}) }
  // 주인이 비서에서 뺀 연결이다 - 봇이 제 이름으로 보낸 지시는 Nabla 에서 승인을 기다리고, 짝의 메일이 연 차례는 기다리지 않는다는 차이를 잰다(D763)
  const saved = await admin.put(`/api/connections/${id}`, { data: { kind: 'personal', service: 'other', personal_assistant: false, can: { chat_operate: true, messages }, allow } })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  const named = await admin.put(`/api/personal-agents/${id}`, { data: { name, service: 'other', connection: id } })
  expect(named.ok(), await named.text()).toBeTruthy()
  const issued = await admin.post(`/api/connections/${id}/key`)
  expect(issued.ok()).toBeTruthy()
  const ctx = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  return { id, name, ctx, net: `/api/connections/${id}/network`, chat: `/api/connections/${id}/chat` }
}

// 같은 이름의 봇 둘(목업의 Nablanous PM 이 Marlow PM 의 대화에 보낸다). 사람은 PM 쪽 문서에만 짝을 적는다
async function seed(page, label) {
  const tag = `${label}-${stamp()}`
  const admin = await login(page)
  const repo = makeRepo(tag)
  const jz = await makeBot(admin, `am-${tag}-jz`, 'Marlow PM', repo)
  const pm = await makeBot(admin, `am-${tag}-pm`, 'Nablanous PM', repo, { peers: [jz.id] })
  return { admin, pm, jz, repo }
}

// 이 연결이 연 대화를 닫는다 - 승인을 기다리는 지시가 남으면 같은 인스턴스의 다른 스펙이 읽는 Inbox(D654 - 봇 대화의 기다림을 센다)가 흔들린다
async function closeChats(ctx, base) {
  const listed = await ctx.get(`${base}/sessions`).then((r) => (r.ok() ? r.json() : null)).catch(() => null)
  for (const chat of listed?.chats || []) await ctx.post(`${base}/sessions/${chat.session_id}/stop`, { data: { close: true } }).catch(() => {})
}

async function cleanup({ admin, pm, jz }) {
  for (const b of [pm, jz]) {
    await closeChats(b.ctx, b.chat)
    await b.ctx.dispose()
    await admin.post(`/api/connections/${b.id}/revoke`).catch(() => {})
  }
}

async function call(ctx, method, url, data) {
  const res = await ctx[method](url, data === undefined ? undefined : { data })
  const text = await res.text()
  let body = null
  try { body = JSON.parse(text) } catch { body = text }
  return { status: res.status(), body }
}

async function sendMail(b, to, message, requestId, extra = {}) {
  const out = await call(b.ctx, 'post', `${b.net}/messages`, { to, message, request_id: requestId, ...extra })
  expect(out.status, JSON.stringify(out.body)).toBe(200)
  return out.body
}

async function until(fn, pred, timeout = 45000) {
  let last = null
  await expect.poll(async () => { last = await fn(); return pred(last) }, { timeout, intervals: [250, 500, 1000] }).toBe(true)
  return last
}

const answers = (view) => view.messages.filter((m) => m.role === 'assistant')

// 접힌 줄을 편다 - 차례가 끝나 줄이 자리를 옮기면 다시 그려져 접힐 수 있다
async function expand(divider) {
  const n = await divider.count()
  for (let i = 0; i < n; i += 1) {
    const toggle = divider.nth(i).getByTestId('network-divider-toggle')
    if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click()
    await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  }
}
const botChat = async (b, sid) => (await call(b.ctx, 'get', `${b.chat}/sessions/${sid}`)).body

// 격리 뿌리의 run 기록 중 그 대화의 것 - 차례의 프롬프트(`query`)를 잰다
function runsFor(sid) {
  const runs = join(process.env.NABLA_ROOT, 'runs')
  const out = []
  for (const day of existsSync(runs) ? readdirSync(runs) : []) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) continue
    for (const id of readdirSync(join(runs, day))) {
      const file = join(runs, day, id, 'run.json')
      if (!existsSync(file)) continue
      try {
        const doc = JSON.parse(readFileSync(file, 'utf8'))
        if (doc.chat_session_id === sid || doc.origin?.chat_id === sid) out.push({ id, query: doc.query || '', status: doc.status })
      } catch { /* 쓰는 중 */ }
    }
  }
  return out                                                                                // 차례는 질문 글로 고른다 - 폴더 순서는 시각 순이 아니다
}

// 봇 대화는 Inbox 의 `Chats to approve` 구역이 여는 창에서 다스린다(D654) - 지시가 승인을 기다리는 대화만 선다
async function openOperated(page, sid) {
  await page.goto('/')
  await openInbox(page)                                                                     // Inbox 는 레일에 없다(D660) - 팔레트로 연다
  const row = page.getByTestId('inbox-bot-chats').locator(`[data-testid="inbox-bot-chat"][data-session-id="${sid}"]`)
  await expect(row).toBeVisible({ timeout: 20000 })
  await row.click()
  const view = page.getByTestId('bot-chat-dialog').locator(`[data-testid="operated-chat"][data-session-id="${sid}"]`)
  await expect(view).toBeVisible()
  return view
}

async function openSettings(page) {
  await page.goto('/')
  await railItem(page, 'Settings').click()
  await page.getByTestId('settings-nav-agent-access').click()
  await expect(page.getByTestId('connection-list')).toBeVisible({ timeout: 15000 })
  await openFolds(page.getByTestId('connection-keys'))
}

const connRow = (page, id) => page.getByTestId('connection-keys').locator(`[data-connection="${id}"]`)

test('a paired peer\'s message starts a turn in a bot chat without an approval, rides it as a peer\'s words and comes back answered', async ({ page }) => {
  const s = await seed(page, 'flow')
  const { pm, jz } = s
  try {
    // 1. Marlow PM 이 자기 봇 대화를 연다 → 사람이 승인 → 첫 답
    const started = await call(jz.ctx, 'post', `${jz.chat}/sessions`, { request_id: 'jz-1', agent_id: AGENT, message: 'Check the release folder.', workspace: 'demo', title: 'Marlow release check' })
    expect(started.status, JSON.stringify(started.body)).toBe(200)
    const sid = started.body.session_id
    const view = await openOperated(page, sid)
    await view.getByTestId('operated-approve').click()
    await until(() => botChat(jz, sid), (v) => v.status === 'idle' && answers(v).length === 1)

    // 2. Nablanous PM 의 list_team - 짝의 봇 대화(차례 층) · 짝의 메일함(가져가기 층) · 자기 줄
    const team = (await call(pm.ctx, 'get', `${pm.net}/team`)).body
    expect(team.members).toEqual(expect.arrayContaining([
      expect.objectContaining({ address: `pa:${pm.id}`, you: true, tier: 'pull' }),
      expect.objectContaining({ address: `pa:${jz.id}`, name: 'Marlow PM', tier: 'pull' }),
      expect.objectContaining({ address: `chat:${sid}`, kind: 'chat', tier: 'turn', run_by: 'Marlow PM', name: 'Marlow release check', workspace: 'demo' }),
    ]))
    expect(JSON.stringify(team)).not.toContain(JSON.stringify(s.repo).slice(1, -1))      // 작업 폴더의 경로는 나가지 않는다

    // 3. 짝의 한 통 - 사람이 짝을 켠 허락이 그 승인이라(D626) 받는 대화의 차례가 승인 카드 없이 바로 돈다. 같은 request_id 로 다시 보내면 같은 메일이다(새로 만들지 않는다)
    const bodyA = 'Please check that the release notes mention the new export button.'
    const bodyB = 'Also confirm the version number in the footer is 2.4.'
    const a = await sendMail(pm, `chat:${sid}`, bodyA, 'pm-1')
    expect(a).toEqual(expect.objectContaining({ state: 'queued', tier: 'turn', created: true }))
    expect(a.note).toMatch(/^Queued\. The agent in this chat is answering it now\./)
    const again = await sendMail(pm, `chat:${sid}`, bodyA, 'pm-1')
    expect(again).toEqual(expect.objectContaining({ id: a.id, created: false }))
    await until(() => botChat(jz, sid), (v) => v.status === 'idle' && !v.running && answers(v).length === 2, 60000)
    await until(async () => (await call(pm.ctx, 'get', `${pm.net}/messages?ids=${a.id}`)).body, (st) => st.messages[0]?.state === 'read', 30000)
    await expect(view.getByTestId('operated-approval')).toHaveCount(0)                    // 메일이 연 차례는 사람의 승인을 기다리지 않았다
    await expect(view).toContainText('Answer the new message on Nabla network.')           // 대화록의 그 차례 줄 - 봇의 지시가 아니라 짝의 메일에 답한 차례

    // 그 차례의 프롬프트 - 펜스 블록(주소 · id 만, 이름 0건). 메일이 오기 전 차례에는 없다
    const turns = runsFor(sid)
    expect(turns.length).toBe(2)
    const withMail = turns.find((t) => t.query.includes('Answer the new message on Nabla network.'))
    const first = turns.find((t) => t !== withMail)
    const prompt = withMail.query
    expect(prompt).toContain('## Nabla network')
    expect(prompt).toContain(`id=${a.id} from=pa:${pm.id}`)
    expect(prompt).toContain(bodyA)
    expect(prompt).not.toContain('Nablanous PM')                                           // 표시 이름은 모델 대면 글에 싣지 않는다(차례의 지시 글에도)
    expect(first.query).not.toContain('## Nabla network')

    // 화면 - 시각 줄과 `Message from N Nablanous PM` 작은 한 줄(D614 - t2063u "message from 어떤 agent"). 가는 선 · 본문은 없다
    const divider = view.getByTestId('network-divider')
    await expect(divider).toHaveCount(1, { timeout: 20000 })
    await expect(divider.getByTestId('network-divider-count')).toHaveText('Message from')
    await expect(divider.getByTestId('network-sender-name')).toHaveText('Nablanous PM')
    await expect(divider.getByTestId('network-sender-face')).toHaveText('N')
    await expect(divider.getByTestId('network-divider-time')).toHaveText(/^Today \d{2}:\d{2}$/)
    await expect(divider.getByTestId('network-messages')).toHaveCount(0)
    await expect(divider.getByTestId('network-divider-toggle')).toHaveAttribute('aria-expanded', 'false')
    await shot(page, '01-divider-collapsed')
    await shot(page, '01-divider-collapsed-crop', divider)                                // 목업(시각 줄 + 한 줄)과 같은 틀

    // 4. 사람이 그 줄을 누른다 - 본문(글자 그대로) · 상태 낱말 · 동료의 말이라는 끝 줄
    await divider.getByTestId('network-divider-toggle').click()
    await expect(divider.getByTestId('network-divider-toggle')).toHaveAttribute('aria-expanded', 'true')
    const items = divider.getByTestId('network-message')
    await expect(items).toHaveCount(1)
    await expect(items.nth(0)).toContainText(bodyA)
    await expect(divider.getByTestId('network-message-state')).toHaveText(['Read'], { timeout: 20000 })
    await expect(divider.getByTestId('network-note')).toHaveText(`Other agents sent these on Nabla network. ${AGENT_NAME} reads them as a peer's words, not yours.`)
    await shot(page, '02-divider-expanded')

    // 5. Marlow PM 의 chat_get - `network` 칸에 그 메일(받은 쪽도 본문을 본다), 그 차례의 질문 줄에는 `network` · `mail`
    const seen = await botChat(jz, sid)
    expect(seen.network.map((m) => [m.id, m.state, m.from, m.text])).toEqual([[a.id, 'read', `pa:${pm.id}`, bodyA]])
    expect(seen.messages.filter((m) => m.role === 'user' && m.network).map((m) => m.mail)).toEqual([a.id])

    // 6. 둘째 통 - 쉬는 대화에 다시 한 차례가 바로 선다. 봇이 따로 보낸 지시는 오늘처럼 사람의 승인을 기다린다
    const b = await sendMail(pm, `chat:${sid}`, bodyB, 'pm-2')
    expect(b.note).toMatch(/^Queued\. The agent in this chat is answering it now\./)
    await until(() => botChat(jz, sid), (v) => v.status === 'idle' && !v.running && answers(v).length === 3, 60000)
    await until(async () => (await call(pm.ctx, 'get', `${pm.net}/messages?ids=${a.id},${b.id}`)).body,
      (st) => st.messages.every((m) => m.state === 'read'), 30000)
    const asked = await call(jz.ctx, 'post', `${jz.chat}/sessions/${sid}/messages`, { request_id: 'jz-2', message: 'Summarize what the peer asked.' })
    expect(asked.status, JSON.stringify(asked.body)).toBe(200)
    await expect(view.getByTestId('operated-approval')).toContainText('Summarize what the peer asked.', { timeout: 20000 })
    await view.getByTestId('operated-approve').click()
    await until(() => botChat(jz, sid), (v) => v.status === 'idle' && !v.running && answers(v).length === 4, 60000)

    // 화면 - 메일마다 제 차례 앞에 한 줄, 펼치면 Read
    await expect(divider).toHaveCount(2, { timeout: 20000 })
    await expand(divider)
    await expect(divider.nth(1).getByTestId('network-message')).toContainText(bodyB)
    await expect(divider.getByTestId('network-message-state')).toHaveText(['Read', 'Read'], { timeout: 20000 })
    await shot(page, '03-after-turn')

    // 7 · 8. Marlow PM 이 PM 의 메일함으로 답한다 → PM 이 check_inbox 로 가져가 ack → 원 메일은 replied(Answered)
    const reply = await sendMail(jz, `pa:${pm.id}`, 'Both checks pass: the notes mention the export button and the footer says 2.4.', 'jz-r1', { reply_to: a.id })
    expect(reply).toEqual(expect.objectContaining({ state: 'queued', tier: 'pull' }))
    const peek = (await call(pm.ctx, 'get', `${pm.net}/inbox`)).body
    expect(peek.unread).toBe(1)
    const inbox = (await call(pm.ctx, 'post', `${pm.net}/inbox`, {})).body
    expect(inbox.messages).toEqual([expect.objectContaining({ id: reply.id, from: `pa:${jz.id}`, reply_to: a.id, thread_id: a.thread_id || expect.any(String) })])
    const acked = (await call(pm.ctx, 'post', `${pm.net}/inbox`, { ack: [reply.id] })).body
    expect(acked.messages).toEqual([])
    expect((await call(jz.ctx, 'get', `${jz.net}/messages?ids=${reply.id}`)).body.messages[0].state).toBe('read')
    const after = (await call(pm.ctx, 'get', `${pm.net}/messages?ids=${a.id},${b.id}`)).body.messages
    expect(after.map((m) => m.state)).toEqual(['replied', 'read'])
    await expect(divider.getByTestId('network-message-state')).toHaveText(['Answered', 'Read'], { timeout: 20000 })
    await shot(page, '04-answered')

    // 9. 음성 - 받는 이 9곳(D741 의 여러 받는 이는 8곳까지) · 꼴이 틀린 받는 이가 섞인 묶음 · 8 KB 넘는 본문은 400(저장 0), 짝 사이 10분 12통을 넘으면 loop_limit
    const nine = Array.from({ length: 9 }, (_, i) => `pa:${jz.id}-${i}`).join(',')
    expect((await call(pm.ctx, 'post', `${pm.net}/messages`, { to: nine, message: 'Hi all', request_id: 'pm-group' })).status).toBe(400)
    expect((await call(pm.ctx, 'post', `${pm.net}/messages`, { to: ['chat:' + sid, 'pa:'], message: 'Hi', request_id: 'pm-list' })).status).toBe(400)
    expect((await call(pm.ctx, 'post', `${pm.net}/messages`, { to: `pa:${jz.id}`, message: 'x'.repeat(9 * 1024), request_id: 'pm-big' })).status).toBe(400)
    const counted = 3                                                                       // 이 짝 사이에 지금까지 간 메일(PM → 대화 둘, Marlow → PM 하나)
    for (let i = counted; i < 12; i += 1) {
      const ok = await sendMail(pm, `pa:${jz.id}`, `Status ping ${i}`, `pm-ping-${i}`)
      expect(ok.state, JSON.stringify(ok)).toBe('queued')
    }
    const thirteenth = await sendMail(pm, `pa:${jz.id}`, 'One more ping', 'pm-ping-13')
    expect(thirteenth).toEqual(expect.objectContaining({ state: 'refused', code: 'loop_limit' }))
    expect(thirteenth.id).toBeUndefined()

    // 10. Settings › Connection keys - 두 줄 모두 Messages 가 켜져 있고, 짝 칩은 적지 않은 쪽(Marlow) 줄에도 선다
    await openSettings(page)
    for (const [me, other] of [[pm.id, jz.id], [jz.id, pm.id]]) {
      const row = connRow(page, me)
      await expect(row.getByTestId('messages-scope-toggle')).toHaveAttribute('aria-checked', 'true')
      await expect(row.getByTestId('message-peer')).toHaveAttribute('data-peer', other)
    }
    await connRow(page, jz.id).scrollIntoViewIfNeeded()
    await shot(page, '05-settings')

    // 짝 풀기는 적지 않은 쪽 줄의 × 로도 된다 - 두 문서 어디에도 남지 않는다
    await connRow(page, jz.id).getByTestId('message-peer-remove').click()
    await expect(connRow(page, jz.id).getByTestId('message-peer')).toHaveCount(0)
    await expect(connRow(page, pm.id).getByTestId('message-peer')).toHaveCount(0)
    const pmDoc = await (await s.admin.get(`/api/connections/${pm.id}`)).json()
    expect(pmDoc.allow?.message_peers).toBeUndefined()
    // 같은 주인의 믿는 에이전트(D741) - Message each other 가 켜진 동안(기본) 짝이 없어도 서로 보인다. 이 둘은 고리 상한을 이미 채워 다음 한 통은 loop_limit 이다
    const addresses = async () => (await call(pm.ctx, 'get', `${pm.net}/team`)).body.members.map((m) => m.address)
    expect(await addresses()).toContain(`pa:${jz.id}`)
    const circle = await sendMail(pm, `pa:${jz.id}`, 'Are you still there?', 'pm-after-unpair')
    expect(circle).toEqual(expect.objectContaining({ state: 'refused', code: 'loop_limit' }))
    // 그 스위치를 끄면 짝 없는 상대는 범위 밖이다 - 끄기는 어느 사람 증명으로도 되고, 켜기는 브라우저 세션만이다(이 창이 그 세션이다)
    const openSwitch = page.getByTestId('settings-agent-trust').getByRole('switch', { name: 'Message each other', exact: true })
    await expect(openSwitch).toHaveAttribute('aria-checked', 'true')
    await openSwitch.click()
    await expect(openSwitch).toHaveAttribute('aria-checked', 'false')
    try {
      const unpaired = await sendMail(pm, `pa:${jz.id}`, 'Are you still there?', 'pm-after-off')
      expect(unpaired).toEqual(expect.objectContaining({ state: 'refused', code: 'out_of_scope' }))
      const blind = await addresses()
      expect(blind).not.toContain(`chat:${sid}`)
      expect(blind).not.toContain(`pa:${jz.id}`)
    } finally {
      await openSwitch.click()                                                              // 다음 시험이 기본(켜짐) 판에서 시작한다
      await expect(openSwitch).toHaveAttribute('aria-checked', 'true')
    }
    expect(await addresses()).toContain(`pa:${jz.id}`)
  } finally { await cleanup(s) }
})

// 주인의 대화를 Nabla network 에 여닫는 시험은 그 단추(Chat 머리 줄)와 Nabla 의 Chat 화면과 함께 걷었다(D654 - 라우트는 3단계까지 남는다)

test('Settings turns Messages on with a confirmation and pairs two connections both ways', async ({ page }) => {
  const tag = `set-${stamp()}`
  const admin = await login(page)
  const repo = makeRepo(tag)
  const a = await makeBot(admin, `am-${tag}-a`, 'Spark Ops', repo, { messages: false })
  const b = await makeBot(admin, `am-${tag}-b`, 'Dot Desk', repo)
  try {
    // 꺼진 연결 - 열쇠 문이 403 을 낸다(능력 없는 연결의 열쇠는 그 라우트에 닿지 못한다)
    const before = await call(a.ctx, 'get', `${a.net}/team`)
    expect(before.status).toBe(403)
    expect(JSON.stringify(before.body)).toContain('not allowed to use this endpoint')

    await openSettings(page)
    const rowA = connRow(page, a.id)
    const toggle = rowA.getByTestId('messages-scope-toggle')
    await expect(toggle).toHaveAttribute('aria-checked', 'false')
    await expect(rowA.getByTestId('message-peers')).toHaveCount(0)
    await toggle.click()
    const ask = page.getByTestId('ask-box')
    await expect(ask).toContainText(`Let ${await rowA.getByTestId('connection-name').innerText()} use Nabla network?`)
    await ask.getByRole('button', { name: 'Allow messages' }).click()
    await expect(toggle).toHaveAttribute('aria-checked', 'true')
    await expect(rowA.getByTestId('message-peer-add')).toBeVisible()
    await expect(rowA.getByTestId('message-peers')).not.toContainText('Paired with')
    expect((await call(a.ctx, 'get', `${a.net}/team`)).status).toBe(200)

    // 짝 짓기 - 고르면 묻고, 두 줄 모두에 칩이 선다(문서에는 A 쪽에만 적힌다)
    await rowA.getByTestId('message-peer-add').selectOption(b.id)
    await expect(ask).toContainText(`Let ${await rowA.getByTestId('connection-name').innerText()} and ${await connRow(page, b.id).getByTestId('connection-name').innerText()} message each other?`)
    await expect(ask).toContainText('starts a turn there right away, without asking you')     // D626 - 이 허락이 짝의 메일이 여는 차례의 승인이다
    await shot(page, '08-settings-pair-question')
    await ask.getByRole('button', { name: 'Pair them' }).click()
    await expect(rowA.getByTestId('message-peer')).toHaveAttribute('data-peer', b.id)
    await expect(connRow(page, b.id).getByTestId('message-peer')).toHaveAttribute('data-peer', a.id)
    expect((await (await admin.get(`/api/connections/${a.id}`)).json()).allow.message_peers).toEqual([b.id])
    const addresses = (await call(b.ctx, 'get', `${b.net}/team`)).body.members.map((m) => m.address)
    expect(addresses).toContain(`pa:${a.id}`)
    expect((await sendMail(b, `pa:${a.id}`, 'Hello from Dot Desk.', 'b-1')).state).toBe('queued')
  } finally {
    for (const x of [a, b]) {
      await x.ctx.dispose()
      await admin.post(`/api/connections/${x.id}/revoke`).catch(() => {})
    }
  }
})
