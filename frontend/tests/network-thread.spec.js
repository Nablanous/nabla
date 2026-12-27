// 두 에이전트 사이 대화(D628) - 봇 대화의 `Message from` 묶음을 펼쳐 `Conversation with <보낸 이>` 를 누르면, 보낸 연결과 그 대화의 운영 연결 사이에 오간 메일이
// 두 방향으로(그 대화로 온 것 · 서로의 메일함으로 간 것) 오래된 것부터 한 창에 선다. 셋째 연결의 메일은 그 창에 없다.
//
// 격리 mock 서버(`NABLA_MOCK_E2E=1` + `NABLA_ROOT`)에서 돈다: 사람(이 브라우저 세션)이 personal 연결 셋을 만들고 짝을 지어 열쇠를 내면, 봇들은 열쇠만 든 쿠키 없는
// 컨텍스트로 연결 범위 라우트(`/api/connections/<id>/network/*` · `/chat/*` - MCP 도구가 다리로 부르는 바로 그 라우트)를 부른다.
import { test, expect, request } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { readToken } from './auth.js'
import { openInbox } from './frame.js'

test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1440, height: 900 } })
test.describe.configure({ timeout: 180000 })

const MOCK = process.env.NABLA_MOCK_E2E === '1'
const KEY_HEADER = 'X-Nabla-Connection-Key'
const AGENT = process.env.NABLA_E2E_CHAT_AGENT || 'claude'

test.skip(!MOCK || !process.env.NABLA_ROOT, 'Needs an isolated mock instance (NABLA_MOCK_E2E=1 and its NABLA_ROOT) - it creates connections, keys and chats')

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

function makeRepo(id) {
  const dir = join(process.env.NABLA_ROOT, 'e2e-network-thread', id)
  mkdirSync(dir, { recursive: true })
  const git = (...args) => execFileSync('git', args, { cwd: dir, stdio: 'ignore' })
  git('init', '-q')
  git('-c', 'user.name=Nabla E2E', '-c', 'user.email=e2e@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'init')
  return dir
}

async function makeBot(admin, id, name, repo, peers = []) {
  const allow = { agents: [AGENT], workspace_roots: [{ name: 'demo', path: repo }], max_permission: 'plan', ...(peers.length ? { message_peers: peers } : {}) }
  expect((await admin.put(`/api/connections/${id}`, { data: { kind: 'personal', service: 'other', personal_assistant: false, can: { chat_operate: true, messages: true }, allow } })).ok()).toBeTruthy()
  expect((await admin.put(`/api/personal-agents/${id}`, { data: { name, service: 'other', connection: id } })).ok()).toBeTruthy()
  const issued = await admin.post(`/api/connections/${id}/key`)
  expect(issued.ok()).toBeTruthy()
  const ctx = await request.newContext({ baseURL: process.env.NABLA_BASE_URL, extraHTTPHeaders: { [KEY_HEADER]: (await issued.json()).key } })
  return { id, name, ctx, net: `/api/connections/${id}/network`, chat: `/api/connections/${id}/chat` }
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
  expect(out.body.state, JSON.stringify(out.body)).toBe('queued')
  return out.body
}

// 이 연결이 연 대화를 닫는다 - 승인을 기다리는 지시가 남으면 같은 인스턴스의 다른 스펙이 읽는 Inbox(D654 - 봇 대화의 기다림을 센다)가 흔들린다
async function closeChats(ctx, base) {
  const listed = await ctx.get(`${base}/sessions`).then((r) => (r.ok() ? r.json() : null)).catch(() => null)
  for (const chat of listed?.chats || []) await ctx.post(`${base}/sessions/${chat.session_id}/stop`, { data: { close: true } }).catch(() => {})
}

test('the Message from line opens the conversation between the sender and the agent that runs the chat, both ways', async ({ page }) => {
  const tag = `thread-${stamp()}`
  expect((await page.request.post('/api/auth/login', { data: { token: readToken() } })).ok()).toBeTruthy()
  const admin = page.request
  const repo = makeRepo(tag)
  const jz = await makeBot(admin, `nt-${tag}-jz`, 'Marlow PM', repo, [])
  const bc = await makeBot(admin, `nt-${tag}-bc`, 'Beacon PM', repo, [jz.id])
  const pm = await makeBot(admin, `nt-${tag}-pm`, 'Nablanous PM', repo, [jz.id])
  try {
    const started = await call(jz.ctx, 'post', `${jz.chat}/sessions`, { request_id: 'jz-1', agent_id: AGENT, message: 'Check the release folder.', workspace: 'demo', title: 'Marlow release check' })
    expect(started.status, JSON.stringify(started.body)).toBe(200)
    const sid = started.body.session_id

    // 둘 사이의 세 통 - 그 대화로 한 통, 답장은 PM 의 메일함으로, PM 이 Marlow 의 메일함으로 한 통. 셋째 연결(Beacon)의 메일은 그 대화에 오지만 둘 사이 대화가 아니다
    const asked = await sendMail(pm, `chat:${sid}`, 'Please check that the release notes mention the export button.', 'pm-1')
    await sendMail(jz, `pa:${pm.id}`, 'They do. The footer still says 2.3.', 'jz-r1', { reply_to: asked.id })
    await sendMail(pm, `pa:${jz.id}`, 'Thanks, I will fix the footer.', 'pm-2')
    await sendMail(bc, `chat:${sid}`, 'Unrelated: the staging DB restarts at noon.', 'bc-1')

    // 봇 대화는 Inbox 의 `Chats to approve` 구역에서 연다(D654). 주인이 비서에서 뺀 연결이라 첫 지시가 Nabla 의 승인을 기다린다(D763)
    await page.goto('/')
    await openInbox(page)                                                                   // Inbox 는 레일에 없다(D660) - 팔레트로 연다
    const row = page.getByTestId('inbox-bot-chats').locator(`[data-testid="inbox-bot-chat"][data-session-id="${sid}"]`)
    await expect(row).toBeVisible({ timeout: 20000 })
    await row.click()
    const view = page.getByTestId('bot-chat-dialog').locator(`[data-testid="operated-chat"][data-session-id="${sid}"]`)
    await expect(view).toBeVisible()

    // PM 의 묶음을 펼치면 대화 단추가 선다
    const divider = view.locator('[data-testid="network-divider"]').filter({ has: page.getByTestId('network-sender-name').filter({ hasText: 'Nablanous PM' }) })
    await expect(divider).toHaveCount(1, { timeout: 20000 })
    await divider.getByTestId('network-divider-toggle').click()
    const open = divider.getByTestId('network-thread-open')
    await expect(open).toHaveText('Conversation with Nablanous PM')
    await open.click()

    const box = page.getByTestId('network-thread')
    await expect(box).toBeVisible()
    await expect(box.getByRole('heading')).toHaveText('Nablanous PM and Marlow PM')
    const items = box.getByTestId('network-thread-message')
    await expect(items).toHaveCount(3, { timeout: 15000 })
    await expect(box.getByTestId('network-thread-sender')).toHaveText(['Nablanous PM', 'Marlow PM', 'Nablanous PM'])
    await expect(box.getByTestId('network-thread-where')).toHaveText(['In Marlow release check', "To Nablanous PM's inbox", "To Marlow PM's inbox"])
    await expect(items.nth(0)).toContainText('Please check that the release notes mention the export button.')
    await expect(items.nth(0).getByTestId('network-thread-state')).toHaveText('Answered')         // 답장(reply_to)이 붙은 메일
    await expect(box.getByTestId('network-thread-state').nth(1)).toHaveText('Not picked up yet')   // 메일함 메일 - check_inbox 전
    await expect(box).not.toContainText('staging DB')                                              // 셋째 연결의 메일은 둘 사이 대화가 아니다

    // 메일함에서 가져가면 Refresh 가 그 상태를 읽는다 - 창은 상태를 바꾸지 않는다
    expect((await call(pm.ctx, 'post', `${pm.net}/inbox`, {})).status).toBe(200)
    await box.getByTestId('network-thread-refresh').click()
    await expect(box.getByTestId('network-thread-state').nth(1)).toHaveText('Picked up', { timeout: 15000 })

    await page.keyboard.press('Escape')
    await expect(box).toHaveCount(0)

    // Beacon 의 묶음은 Beacon 과 Marlow 사이 대화를 연다
    const other = view.locator('[data-testid="network-divider"]').filter({ has: page.getByTestId('network-sender-name').filter({ hasText: 'Beacon PM' }) })
    await other.getByTestId('network-divider-toggle').click()
    await other.getByTestId('network-thread-open').click()
    await expect(box.getByRole('heading')).toHaveText('Beacon PM and Marlow PM')
    await expect(box.getByTestId('network-thread-message')).toHaveCount(1, { timeout: 15000 })
    await expect(box).toContainText('staging DB')
  } finally {
    for (const b of [pm, bc, jz]) {
      await closeChats(b.ctx, b.chat)
      await b.ctx.dispose()
      await admin.post(`/api/connections/${b.id}/revoke`).catch(() => {})
    }
  }
})
