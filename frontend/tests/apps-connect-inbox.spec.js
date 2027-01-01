// Inbox 의 연결 카드와 그 수(MK6, agent-apps-gallery PRD §3.3) - 대화가 닫혔거나 개인 에이전트 · 오케스트레이터가 낸 요청은 Inbox 가 유일한 자리다. 사람이 Apps 탭에서 한
// `+ Add` 는 카드가 아니다(그 로그인 줄은 Installed 에 있다). 대기 요청의 수는 Inbox 의 수에 더해진다(D660 - 엔진 사이드바의 Inbox 줄, 옛 레일 알약).
// 나머지 /api 는 격리 mock 인스턴스의 것이고 `/api/apps/**` 는 apps-fixtures + apps-connect-fixtures 의 스텁이 답한다. 키링 · 실제 앱 · 실제 제공자는 부르지 않는다.
import { test, expect } from '@playwright/test'
import { stubApps } from './apps-fixtures.js'
import { CALLBACK_DONE, cardOf, request, serverState, stubConnect } from './apps-connect-fixtures.js'
import { inboxCount, needRows, openInbox as openInboxView, openNeed, quietBotChats, quietDecisions } from './frame.js'

// Inbox 의 수는 엔진 사이드바의 Inbox 줄에 선다(D660 - 옛 레일 알약과 같은 값). 엔진이 없는 이 인스턴스에서는 셸이 보낼 값을 읽는다
const count = (page) => inboxCount(page)
const section = (page) => page.getByTestId('inbox-app-requests')

async function agentName(page, id) {
  const roster = await (await page.request.get('/api/registry/roster')).json()
  return (Array.isArray(roster) ? roster : roster.agents || []).find((a) => a.id === id)?.name || id
}

/** 개인 에이전트 목록 - 연결 id 를 이름으로 푸는 재료다(Inbox 가 읽는 `GET /api/personal-agents`). */
const personal = (page, rows) => page.route('**/api/personal-agents*', (route) => route.fulfill({ json: { personal_agents: rows } }))

async function openInbox(page) {
  await page.goto('/')
  await openInboxView(page)
}

const dotRequest = (o = {}) => request({
  id: 'apr_dot', agent_id: 'codex', app: 'linear', requested_by: 'connection:dot-1', origin: { kind: 'connection', connection_id: 'dot-1' },
  reason: 'The 9am routine needs this week\'s issues.', access: 'read', scopes: ['read'], ...o,
})

// 다른 스펙이 같은 인스턴스에 남긴 봇 대화가 Inbox 의 `Needs you` 와 레일의 수에 끼지 않게 한다(D654 - 그 수가 봇 대화의 기다림을 센다)
test.beforeEach(async ({ page }) => { await quietBotChats(page); await quietDecisions(page) })

test('requests wait in the Inbox as cards that say who asked and where, and the ones the person already handled are not cards', async ({ page }) => {
  const mine = request({ id: 'apr_run', agent_id: 'claude', requested_by: 'agent:claude', origin: { kind: 'run', run_id: 'run-77', node: 'lead' } })
  const chat = request({ id: 'apr_chat', agent_id: 'claude', app: 'github', requested_by: 'agent:claude', origin: { kind: 'chat', chat_id: 'c-1' } })
  const handled = [
    request({ id: 'apr_tab', state: 'approved', origin: { kind: 'apps_tab' }, requested_by: 'session' }),          // 사람이 Apps 탭에서 한 `+ Add`
    request({ id: 'apr_denied', state: 'denied' }), request({ id: 'apr_done', state: 'connected' }),
  ]
  const apps = await stubApps(page)
  await stubConnect(page, { apps, requests: [mine, dotRequest(), chat, ...handled] })
  await personal(page, [{ id: 'dot', name: 'dot', connection: 'dot-1', duties: [] }])
  await openInbox(page)
  const claude = await agentName(page, 'claude')
  const codex = await agentName(page, 'codex')

  await expect(needRows(page)).toHaveCount(3)
  await expect(needRows(page).filter({ hasText: `Connect Linear to ${codex}?` })).toHaveText(`Connect Linear to ${codex}?dotConnect`)
  await openNeed(page, 'app:apr_run')
  await expect(page.getByTestId('connect-card')).toHaveCount(1)
  await expect(cardOf(page, 'apr_run').getByTestId('connect-card-title')).toHaveText(`Connect Notion to ${claude}?`)
  await expect(cardOf(page, 'apr_run').getByTestId('connect-card-from')).toHaveText(`${claude} in a run`)
  await openNeed(page, 'app:apr_chat')
  await expect(cardOf(page, 'apr_chat').getByTestId('connect-card-from')).toHaveText(`${claude} in a chat`)
  // 개인 에이전트가 다른 에이전트를 위해 청했다 - 대상은 Codex 이고 낸 쪽은 dot 이다
  await openNeed(page, 'app:apr_dot')
  const dot = cardOf(page, 'apr_dot')
  await expect(dot.getByTestId('connect-card-title')).toHaveText(`Connect Linear to ${codex}?`)
  await expect(dot.getByTestId('connect-card-from')).toHaveText('dot')
  await expect(dot.getByTestId('connect-card-access')).toHaveText('Read-only')
  await expect(dot.getByTestId('connect-card-reason')).toHaveText("The 9am routine needs this week's issues.")
  await expect(page.getByTestId('inbox-empty-detail')).toHaveCount(0)
})

test('with nothing waiting there is no section and the Inbox keeps its empty message', async ({ page }) => {
  const apps = await stubApps(page)
  await stubConnect(page, { apps, requests: [request({ id: 'apr_old', state: 'denied' })] })
  await openInbox(page)
  await expect(page.getByTestId('inbox-empty-detail')).toBeVisible()
  await expect(section(page)).toHaveCount(0)
  await expect.poll(() => count(page)).toBe(0)
})

test('the Inbox count counts the requests waiting for the person, and only those', async ({ page }) => {
  const apps = await stubApps(page)
  const connect = await stubConnect(page, { apps, requests: [
    request({ id: 'a' }), dotRequest({ id: 'b' }),
    request({ id: 'c', state: 'approved' }), request({ id: 'd', state: 'denied' }), request({ id: 'e', state: 'failed' }),
    request({ id: 'f', expires_at: new Date(Date.now() - 1000).toISOString() }),              // 대기였으나 만료
    request({ id: 'g', state: 'approved', origin: { kind: 'apps_tab' } }),
  ] })
  await page.goto('/')
  await expect.poll(() => count(page)).toBe(2)
  // 하나를 거절하면 수가 줄고, 새 요청이 오면 공용 주기에 늘어난다(별도 타이머 없이)
  connect.requests.find((r) => r.id === 'a').state = 'denied'
  await expect.poll(() => count(page), { timeout: 10_000 }).toBe(1)
  connect.requests.push(request({ id: 'h' }))
  await expect.poll(() => count(page), { timeout: 10_000 }).toBe(2)
})

test('Connect in the Inbox signs in through the provider window; the finished card stays while the Inbox is open and leaves with it', async ({ page }) => {
  const apps = await stubApps(page)
  const connect = await stubConnect(page, { apps, requests: [request({ id: 'apr_inbox_oauth', agent_id: 'claude', requested_by: 'agent:claude' }), dotRequest()] })
  await personal(page, [{ id: 'dot', name: 'dot', connection: 'dot-1', duties: [] }])
  await openInbox(page)
  await expect.poll(() => count(page)).toBe(2)
  await openNeed(page, 'app:apr_inbox_oauth')
  const card = cardOf(page, 'apr_inbox_oauth')
  const opened = page.context().waitForEvent('page')
  await card.getByTestId('connect-card-connect').click()
  const popup = await opened
  await popup.getByRole('link', { name: 'Allow' }).click()
  await expect(popup.getByText(CALLBACK_DONE)).toBeVisible()
  await expect(card).toHaveAttribute('data-stage', 'connected', { timeout: 10_000 })
  expect(serverState(connect, 'apr_inbox_oauth')).toBe('connected')
  // 끝난 카드는 확인할 수 있게 남고, 그 줄과 수는 이미 없다
  await expect(needRows(page)).toHaveCount(1)
  await expect.poll(() => count(page)).toBe(1)
  await popup.close()
  // Inbox 를 떠났다 돌아오면 끝난 카드는 쌓여 있지 않다
  await page.getByRole('button', { name: 'Chat', exact: true }).click()
  await openInboxView(page)
  await expect(cardOf(page, 'apr_inbox_oauth')).toHaveCount(0)
  await expect(page.getByTestId('connect-card')).toHaveCount(1)
})

test('Deny in the Inbox sends the reason, closes the card and drops the count', async ({ page }) => {
  const apps = await stubApps(page)
  const connect = await stubConnect(page, { apps, requests: [request({ id: 'apr_inbox_deny' })] })
  await openInbox(page)
  await expect.poll(() => count(page)).toBe(1)
  const card = cardOf(page, 'apr_inbox_deny')
  await card.getByTestId('connect-card-deny').click()
  await card.getByTestId('connect-card-deny-reason').fill('Use the read-only token instead')
  await card.getByTestId('connect-card-deny-confirm').click()
  await expect(card).toHaveAttribute('data-stage', 'denied')
  expect(connect.denials).toEqual([{ note: 'Use the read-only token instead' }])
  await expect.poll(() => count(page)).toBe(0)
})

test('a request that arrives while the Inbox is open gets a card on the next shared read', async ({ page }) => {
  const apps = await stubApps(page)
  const connect = await stubConnect(page, { apps, requests: [] })
  await openInbox(page)
  await expect(section(page)).toHaveCount(0)
  connect.requests.push(request({ id: 'apr_late' }))
  await expect(cardOf(page, 'apr_late')).toBeVisible({ timeout: 10_000 })
  await expect(needRows(page, 'app')).toHaveCount(1)
})

test('a version without the request routes is read once and left alone', async ({ page }) => {
  await page.clock.install()
  await page.clock.pauseAt(new Date())
  await page.addInitScript(() => {
    const origFetch = window.fetch
    window.__settled = { runs: 0, approvals: 0, appsReq: 0 }
    window.fetch = function patchedFetch(input, init) {
      const url = typeof input === 'string' ? input : input?.url || ''
      const key = url.includes('/api/apps/requests') ? 'appsReq'
        : url.includes('/api/runs/active') ? 'runs'
          : url.includes('/api/approvals') ? 'approvals' : null
      const promise = origFetch.call(this, input, init)
      if (!key) return promise
      return promise.then((res) => {
        for (const method of ['json', 'text']) {
          const orig = res[method]
          res[method] = function patchedBody(...args) {
            return orig.apply(this, args).finally(() => {
              // 본문 파싱 완료 뒤 후속 마이크로태스크(`J` 오류 · `mapError` · `inflight` 해제 · `scheduleActivity`)가 끝난 다음 턴에 센다
              const ch = new MessageChannel()
              ch.port1.onmessage = () => { ch.port1.close(); ch.port2.close(); window.__settled[key] += 1 }
              ch.port2.postMessage(null)
            })
          }
        }
        return res
      })
    }
  })
  const apps = await stubApps(page)
  const connect = await stubConnect(page, { apps, list404: true })
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: [] } }))
  await page.route('**/api/approvals?state=pending', (route) => route.fulfill({ json: [] }))
  const settledCycles = () => page.evaluate(() => Math.min(window.__settled.runs, window.__settled.approvals))
  await openInbox(page)
  await expect(page.getByTestId('inbox-empty-detail')).toBeVisible()
  await expect(section(page)).toHaveCount(0)
  await expect.poll(() => connect.reads).toBe(1)
  // 404 본문 파싱·상태 반영(`missing: true`, `inflight` 해제)과 다음 3초 폴링 타이머 등록이 끝난 뒤 가상 시계를 돌린다
  await expect.poll(() => page.evaluate(() => window.__settled.appsReq)).toBeGreaterThanOrEqual(1)
  await expect.poll(settledCycles).toBeGreaterThanOrEqual(1)
  // 공용 주기(3초)를 두 번 넘겨 다른 폴링이 실제로 돌아도 404 이후 재시도하지 않는다
  for (let step = 0; step < 2; step += 1) {
    const before = await settledCycles()
    await page.clock.runFor(3500)
    await expect.poll(settledCycles).toBeGreaterThanOrEqual(before + 1)
  }
  expect(connect.reads).toBe(1)
  await expect.poll(() => count(page)).toBe(0)
})
