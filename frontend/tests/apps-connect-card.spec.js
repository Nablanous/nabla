// 연결 카드(MK6, agent-apps-gallery PRD §3.3) - 에이전트가 앱 연결을 청하면 Inbox 에 카드가 서고, 사람이 `Connect` 를 누르면 로그인이 열리고, 끝나면 `Connected` 가 된다.
// 카드는 예전에 Chat 의 턴 아래에도 섰다 - 그 자리는 Nabla 의 Chat 화면과 함께 걷었고(D654) 같은 부품(ConnectCard)의 동작을 이제 Inbox 의 카드에서 잰다.
// 구역 · 수 알약 · 누가 청했는지는 apps-connect-inbox.spec.js 가 잰다. `/api/apps/**` 는 apps-fixtures(MK1 모양)와 apps-connect-fixtures(MK3 의 요청 · 승인 · 키 · 콜백 모양 +
// 가짜 OAuth 제공자)가 답하고 나머지 /api 는 격리 mock 인스턴스의 것이다. 키링 · 실제 앱 · 실제 제공자는 부르지 않는다.
import { test, expect } from '@playwright/test'
import { stubApps } from './apps-fixtures.js'
import { CALLBACK_CANCELLED, CALLBACK_DONE, PROVIDER, SESSION_SENTENCE, cardOf, expectNoTrace, request, serverState, stubConnect } from './apps-connect-fixtures.js'
import { openInbox, openNeed } from './frame.js'

// 청한 에이전트는 로스터에 없는 id 다 - 카드는 id 를 사람 말(`Chips Agent`)로 푼다
const MINE = { agent_id: 'chips-agent', requested_by: 'agent:chips-agent' }

/** Inbox 를 열고 연결 카드 구역이 설 때까지 기다린다. 카드는 `requests` 로 미리 심는다. */
async function inboxCards(page, options = {}) {
  const apps = await stubApps(page)
  const connect = await stubConnect(page, { apps, ...options })
  await page.goto('/')
  await openInbox(page)
  await expect(page.getByTestId('inbox-app-requests')).toBeVisible()
  return { apps, connect }
}

test('a pending request shows the app, agent, who asked, access, the reason and Connect / Deny', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_chat_pending' })
  await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  await expect(card).toBeVisible()
  await expect(card).toHaveAttribute('data-where', 'inbox')
  await expect(card).toHaveAttribute('data-stage', 'pending')
  await expect(card.getByTestId('connect-card-title')).toHaveText('Connect Notion to Chips Agent?')
  await expect(card.getByTestId('connect-card-expiry')).toContainText(/Expires in 2[23] h/)
  await expect(card.locator('header')).not.toContainText('Needs your approval')            // 머리는 앱 · 제목 · 남은 시간뿐 - 단계 표지와 낱말이 없다
  await expect(card.locator('header').locator('.status-text, .running-arc')).toHaveCount(0)
  await expect(card.getByTestId('connect-card-access')).toHaveText('Default access')
  await expect(card.getByTestId('connect-card-reason')).toHaveText('I need your Notion pages to finish this task.')
  await expect(card.getByTestId('connect-card-connect')).toBeEnabled()
  await expect(card.getByTestId('connect-card-deny')).toBeEnabled()
  // Inbox 의 카드는 누가 어디서 청했는지 말한다(턴 아래 자리에서는 그 턴이 말했다)
  await expect(card.getByTestId('connect-card-from')).toHaveText('Chips Agent in a run')
})

test('what the agent wrote is drawn as plain text: no markup, no links, no script', async ({ page }) => {
  const nasty = 'Read <img src=x onerror="window.connectInjected=true"> and **bold** and [click](https://evil.example.test/steal)\nsecond line'
  const asked = request({ ...MINE, id: 'apr_plain', reason: nasty })
  await inboxCards(page, { requests: [asked] })
  const reason = cardOf(page, asked.id).getByTestId('connect-card-reason')
  await expect(reason).toHaveText(nasty)
  await expect(reason.locator('img, a, strong, script')).toHaveCount(0)
  expect(await page.evaluate(() => window.connectInjected)).toBeUndefined()
  await expect(cardOf(page, asked.id).locator('a')).toHaveCount(0)
})

test('a long reason is folded and opens on request', async ({ page }) => {
  const long = `${'Needs the whole workspace. '.repeat(40)}END`
  const asked = request({ ...MINE, id: 'apr_long', reason: long })
  await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  const reason = card.getByTestId('connect-card-reason')
  await expect(reason).toContainText('Needs the whole workspace.')
  expect(((await reason.textContent()) || '').length).toBeLessThan(long.length)
  await expect(reason).not.toContainText('END')
  const toggle = card.getByTestId('connect-card-reason-toggle')
  await expect(toggle).toHaveText('Show more')
  await toggle.click()
  await expect(reason).toHaveText(long.trim())
  await expect(toggle).toHaveText('Show less')
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
})

test('a read-only call asks for Read-only access whatever scopes the record lists', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_read', app: 'linear', access: 'read', scopes: ['read', 'write'] })
  await inboxCards(page, { requests: [asked] })
  await expect(cardOf(page, asked.id).getByTestId('connect-card-access')).toHaveText('Read-only')
})

test('Connect opens the provider window, and the card becomes Connected when the sign-in ends in that other window', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_oauth' })
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  const opened = page.context().waitForEvent('page')
  await card.getByTestId('connect-card-connect').click()
  const popup = await opened
  await popup.waitForLoadState('domcontentloaded')
  await expect(popup.getByRole('heading', { name: 'Fake provider' })).toBeVisible()
  expect(popup.url().startsWith(`${PROVIDER}/authorize?state=st_`)).toBe(true)
  // 승인이 서버에 닿았고, 카드는 로그인을 기다린다
  await expect(card).toHaveAttribute('data-stage', 'signing-in')
  await expect(card.getByTestId('connect-card-waiting')).toHaveText('Finish signing in to Notion in the window that opened.')
  await expect(card.getByTestId('connect-card-open')).toBeVisible()
  expect(serverState(connect, asked.id)).toBe('approved')
  expect(connect.calls.filter((c) => c.path.endsWith('/approve'))).toHaveLength(1)

  // 사람이 제공자의 창에서 허락한다 - 콜백은 그 창에서 끝나고, 이 창은 아무 소식도 받지 않는다. 요청의 상태를 다시 읽어 안다
  await popup.getByRole('link', { name: 'Allow' }).click()
  await expect(popup.getByText(CALLBACK_DONE)).toBeVisible()
  await expect(card).toHaveAttribute('data-stage', 'connected', { timeout: 10_000 })
  await expect(card.getByTestId('connect-card-title')).toHaveText('Notion connected to Chips Agent')
  await expect(card.getByTestId('connect-card-status')).toHaveText('Notion is on for Chips Agent.')
  await expect(card.getByTestId('connect-card-connect')).toHaveCount(0)
  expect(connect.callbacks).toHaveLength(1)
  expect(connect.callbacks[0]).toMatchObject({ known: true, code: 'fake-code', error: null })
  await popup.close()
})

test('a refused or failed sign-in says so and Try again starts a new one', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_retry' })
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  const first = page.context().waitForEvent('page')
  await card.getByTestId('connect-card-connect').click()
  const refused = await first
  await refused.getByRole('link', { name: 'Refuse' }).click()
  await expect(refused.getByText(CALLBACK_CANCELLED)).toBeVisible()
  await expect(card).toHaveAttribute('data-stage', 'failed', { timeout: 10_000 })
  await expect(card.getByTestId('connect-card-failed')).toHaveText('Access to Notion was refused on its sign-in page.')
  await refused.close()

  const second = page.context().waitForEvent('page')
  await card.getByTestId('connect-card-retry').click()
  const again = await second
  await again.getByRole('link', { name: 'Allow' }).click()
  await expect(card).toHaveAttribute('data-stage', 'connected', { timeout: 10_000 })
  expect(connect.calls.filter((c) => c.path.endsWith('/approve'))).toHaveLength(2)
  // 한 번 쓴 state 는 다시 받아들여지지 않는다
  expect(connect.callbacks.map((c) => c.known)).toEqual([true, true])
  await again.close()
})

test('a key app opens the key dialog, the key travels in the body only and leaves nothing on the page', async ({ page }) => {
  const KEY = 'ghp_synthetic_0123456789_abcdefghijklmnop'
  const asked = request({ ...MINE, id: 'apr_key', app: 'github' })
  const urls = []
  page.on('request', (req) => urls.push(req.url()))
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  await card.getByTestId('connect-card-connect').click()
  const dialog = page.getByTestId('key-dialog')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('heading', { name: 'Paste key for GitHub' })).toBeVisible()
  await expect(dialog.getByTestId('key-hint')).toContainText('fine-grained personal access token')
  const field = dialog.getByLabel('Key for GitHub')
  await expect(field).toHaveAttribute('type', 'password')
  await expect(field).toBeFocused()
  // 비어 있으면 서버에 보내지 않는다
  await dialog.getByTestId('key-save').click()
  await expect(dialog.getByTestId('key-empty')).toHaveText('Paste a key to continue')
  expect(connect.keys).toEqual([])
  await field.fill(`  ${KEY}  `)          // 붙여 넣은 키의 앞뒤 공백은 키가 아니다 - 서버에는 다듬어 간다
  // 입력한 값은 속성으로도 보이지 않는다(비제어 입력)
  expect(await field.evaluate((el) => el.outerHTML)).not.toContain(KEY)
  await dialog.getByTestId('key-save').click()
  await expect(dialog).toHaveCount(0)
  await expect(card).toHaveAttribute('data-stage', 'connected', { timeout: 10_000 })
  await expect(card.getByTestId('connect-card-status')).toBeFocused()        // 누른 단추가 사라진 자리에 초점이 남지 않고 상태 줄로 간다

  // 키는 `value` 로, 그 요청의 id 와 함께 간다 - 서버가 그 요청을 `connected` 로 닫는다(id 가 없으면 키만 저장되고 카드는 로그인 중으로 남는다)
  expect(connect.keys).toEqual([{ agent: 'chips-agent', app: 'github', value: KEY, requestId: asked.id }])
  expect(connect.calls.filter((c) => c.path.endsWith('/key'))).toEqual([{ method: 'POST', path: '/api/apps/agents/chips-agent/connections/github/key', keys: ['value', 'request_id'] }])
  await expectNoTrace(page, KEY)
  expect(urls.filter((u) => u.includes(KEY) || u.includes('ghp_'))).toEqual([])
  // 다시 읽은 목록 · 로그에도 값이 없다
  expect(JSON.stringify(connect.requests)).not.toContain(KEY)
})

test('a key the server refuses keeps the dialog open with one line, and Escape closes it without sending', async ({ page }) => {
  const KEY = 'ghp_synthetic_refused_000000000000000000'
  const asked = request({ ...MINE, id: 'apr_key_fail', app: 'github' })
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  await card.getByTestId('connect-card-connect').click()
  const dialog = page.getByTestId('key-dialog')
  connect.fail('POST', '/key$', 409, 'There is no sign-in waiting for this app')
  await dialog.getByLabel('Key for GitHub').fill(KEY)
  await dialog.getByTestId('key-save').click()
  await expect(dialog.getByTestId('key-error-text')).toHaveText("Couldn't save the key — there is no sign-in waiting for this app")
  await expect(dialog).toBeVisible()
  expect(connect.keys).toEqual([])
  // 다시 시도하면 된다 - 값은 입력칸에 남아 있다
  await dialog.getByTestId('key-save').click()
  await expect(dialog).toHaveCount(0)
  expect(connect.keys.map((k) => k.value)).toEqual([KEY])
  await expectNoTrace(page, KEY)
})

test('closing the key dialog sends nothing and leaves the request waiting for a key', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_key_close', app: 'github' })
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  await card.getByTestId('connect-card-connect').click()
  const dialog = page.getByTestId('key-dialog')
  await dialog.getByLabel('Key for GitHub').fill('ghp_synthetic_never_sent_00000000000000')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  expect(connect.keys).toEqual([])
  await expectNoTrace(page, 'ghp_synthetic_never_sent_00000000000000')
  // 승인은 났고 로그인이 끝나지 않았다 - 카드는 로그인 중이고 `Sign in` 이 새 눌림을 받는다
  await expect(card).toHaveAttribute('data-stage', 'signing-in')
  await expect(card.getByTestId('connect-card-waiting')).toContainText('GitHub')
  await expect(card.getByTestId('connect-card-signin')).toBeEnabled()
})

test('Deny takes a reason and sends it, and a denial without one sends none', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_deny' })
  const { connect } = await inboxCards(page, { requests: [asked, request({ ...MINE, id: 'apr_deny_plain', app: 'linear' })] })
  const card = cardOf(page, asked.id)
  await card.getByTestId('connect-card-deny').click()
  const reason = card.getByTestId('connect-card-deny-reason')
  await expect(reason).toBeFocused()
  await expect(reason).toHaveAttribute('placeholder', 'Reason for denying, sent to the agent (optional)')
  // 취소하면 아무것도 보내지 않고 단추가 돌아온다
  await card.getByRole('button', { name: 'Cancel' }).click()
  await expect(card.getByTestId('connect-card-connect')).toBeVisible()
  await expect(card.getByTestId('connect-card-deny')).toBeFocused()          // 접힌 입력이 있던 자리에서 초점이 사라지지 않는다
  expect(connect.calls).toEqual([])
  await card.getByTestId('connect-card-deny').click()
  await reason.fill('Not for this task')
  await card.getByTestId('connect-card-deny-confirm').click()
  await expect(card).toHaveAttribute('data-stage', 'denied')
  await expect(card.getByTestId('connect-card-title')).toHaveText('You denied Notion for Chips Agent')
  await expect(card.getByTestId('connect-card-status')).toBeFocused()
  expect(connect.denials).toEqual([{ note: 'Not for this task' }])

  await openNeed(page, 'app:apr_deny_plain')
  const plain = cardOf(page, 'apr_deny_plain')
  await plain.getByTestId('connect-card-deny').click()
  await plain.getByTestId('connect-card-deny-confirm').click()
  await expect(plain).toHaveAttribute('data-stage', 'denied')
  expect(connect.denials.at(-1)).toEqual({})
})

test('without a browser session Connect opens Sign in, says so in one line and starts nothing', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_locked' })
  const { connect } = await inboxCards(page, { requests: [asked], session: false })
  const card = cardOf(page, asked.id)
  let popups = 0
  page.context().on('page', () => { popups += 1 })
  await card.getByTestId('connect-card-connect').click()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  await expect(card.getByTestId('connect-card-error-text')).toHaveText("Couldn't start the sign-in — sign in to Nabla in the browser to do this")
  await expect(card).toContainText(SESSION_SENTENCE)               // 서버 원문은 접힌 Details 안에 있다
  expect(serverState(connect, asked.id)).toBe('pending')
  expect(popups).toBe(0)
  await expect(card).toHaveAttribute('data-stage', 'pending')
})

test('an answer that the server turns down (409) keeps the card waiting and says why', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_conflict' })
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  connect.fail('POST', '/approve$', 409, 'This request is already closed')
  await card.getByTestId('connect-card-connect').click()
  await expect(card.getByTestId('connect-card-error-text')).toHaveText("Couldn't start the sign-in — this request is already closed")
  await expect(card.getByTestId('connect-card-connect')).toBeEnabled()
  expect(serverState(connect, asked.id)).toBe('pending')
})

test('a sign-in address that is not https is never opened', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_badurl' })
  let popups = 0
  const { connect } = await inboxCards(page, { requests: [asked], signIn: () => ({ kind: 'oauth', url: 'javascript:alert(1)' }) })
  page.context().on('page', () => { popups += 1 })
  const card = cardOf(page, asked.id)
  await card.getByTestId('connect-card-connect').click()
  await expect(card.getByTestId('connect-card-error-text')).toHaveText("Couldn't start the sign-in — the server did not say how")
  expect(popups).toBe(0)
  expect(connect.calls.filter((c) => c.path.endsWith('/approve'))).toHaveLength(1)
})

test('a client app asks for the sign-in client first, keeps it out of the page and goes on to the provider window', async ({ page }) => {
  const ID = 'synthetic-client-id-0123456789'
  const SECRET = 'synthetic-client-secret-abcdefghijklmnop'
  const asked = request({ ...MINE, id: 'apr_client', app: 'slack' })
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  await card.getByTestId('connect-card-connect').click()
  const dialog = page.getByTestId('key-dialog')
  await expect(dialog.getByRole('heading', { name: 'Sign-in client for Slack' })).toBeVisible()
  await expect(card.getByTestId('connect-card-waiting')).toHaveText('Paste the sign-in client for Slack to continue.')
  // 둘 다 가린 칸이다
  const id = dialog.getByLabel('Client ID for Slack')
  const secret = dialog.getByLabel('Client secret for Slack')
  await expect(id).toHaveAttribute('type', 'password')
  await expect(secret).toHaveAttribute('type', 'password')
  await expect(id).toBeFocused()
  await id.fill(ID)
  await dialog.getByTestId('key-save').click()                     // secret 이 비었다
  await expect(dialog.getByTestId('key-empty')).toHaveText('Paste the client ID and the secret to continue')
  await expect(secret).toBeFocused()
  expect(connect.clients).toEqual({})
  await secret.fill(SECRET)
  const opened = page.context().waitForEvent('page')
  await dialog.getByTestId('key-save').click()
  const popup = await opened
  await expect(dialog).toHaveCount(0)
  // 저장하고 곧바로 로그인을 다시 시작했다 - 이번에는 제공자의 창이 열린다
  expect(connect.clients).toEqual({ slack: { id: ID, secret: SECRET } })
  expect(connect.calls.map((c) => [c.path.split('/').slice(-1)[0], c.keys])).toEqual([['approve', []], ['key', ['client_id', 'client_secret']], ['approve', []]])
  await popup.waitForLoadState('domcontentloaded')
  await expect(popup.getByRole('heading', { name: 'Fake provider' })).toBeVisible()
  await expectNoTrace(page, ID)
  await expectNoTrace(page, SECRET)
  await popup.getByRole('link', { name: 'Allow' }).click()
  await expect(card).toHaveAttribute('data-stage', 'connected', { timeout: 10_000 })
  await popup.close()
})

test('an app that needs no sign-in is connected by the approval alone: no window, no dialog', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_none', app: 'filesystem', reason: 'To read the notes folder.' })
  const { connect } = await inboxCards(page, { requests: [asked] })
  const card = cardOf(page, asked.id)
  let popups = 0
  page.context().on('page', () => { popups += 1 })
  await card.getByTestId('connect-card-connect').click()
  await expect(card).toHaveAttribute('data-stage', 'connected', { timeout: 10_000 })
  await expect(card.getByTestId('connect-card-title')).toHaveText('Filesystem connected to Chips Agent')
  await expect(page.getByTestId('key-dialog')).toHaveCount(0)
  expect(popups).toBe(0)
  expect(connect.calls.map((c) => c.path.split('/').slice(-1)[0])).toEqual(['approve'])
})

test('a custom app that lost its saved values says to add it again, as there is no window to type them in', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_values' })
  await inboxCards(page, { requests: [asked], signIn: () => ({ kind: 'values' }) })
  const card = cardOf(page, asked.id)
  await card.getByTestId('connect-card-connect').click()
  await expect(card.getByTestId('connect-card-error-text')).toHaveText("This app's saved values are missing. Remove it and add it again.")
  await expect(page.getByTestId('key-dialog')).toHaveCount(0)
})

test('an app the catalog does not list is named from its id in plain words, not shown raw', async ({ page }) => {
  const asked = request({ ...MINE, id: 'apr_unlisted', app: 'mystery-tool' })
  await inboxCards(page, { requests: [asked] })
  await expect(cardOf(page, asked.id).getByTestId('connect-card-title')).toHaveText('Connect Mystery Tool to Chips Agent?')
})
