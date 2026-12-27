// Apps 연결 카드 스펙의 공용 스텁(스펙 파일이 아니다 - testMatch 는 *.spec.js 만 본다). 요청 · 승인 · 거절 · 로그인 · 키 · OAuth 콜백(PRD §7 의 MK3 라우트)과 가짜 OAuth 제공자를 흉내 낸다.
// 모양은 MK3 의 코드(backend/app_access_api.py · app_sign_in.py · app_requests.py)를 읽은 것이다:
//   · `GET /api/apps/requests` -> { requests: [새것부터], pending }   · `GET /api/apps/requests/{id}` -> 요청 하나
//   · `POST .../requests/{id}/approve` -> { request, sign_in: { kind: "oauth", url } | { kind: "key" } | { kind: "client" } | { kind: "values" } | null }(null 은 이미 연결됐다)
//   · `POST .../requests/{id}/deny` 본문 { note? }   · `POST .../agents/{agent}/connections/{app}/sign-in` -> 승인과 같은 응답(요청 만들기와 승인이 한 동작)
//   · `POST .../agents/{agent}/connections/{app}/key` 본문 { value, request_id? } | { server, request_id? } | { client_id, client_secret? }
//   · 콜백 `GET /api/apps/oauth/callback?code|error&state` -> 결과마다 고정된 글(연결되면 200, 아니면 400)
// main의 실제 MK3 계약을 화면 시험 안에서 합성한다. 위 라우트만 가로채고 나머지 `/api/apps/**` 는 apps-fixtures(MK1 모양)로 넘긴다(`route.fallback()` - stubApps 뒤에 건다).
// 키링 · 실제 앱 · 실제 제공자는 부르지 않는다.
//
// 가짜 제공자는 브라우저 컨텍스트의 라우트다(`https://oauth.fake.test` - 이름 풀이 없이 가로챈다): 승인 응답이 준 주소를 연 창이 `Allow` / `Refuse` 두 링크가 있는 쪽을 보고,
// 누르면 콜백으로 가서 서버 노릇을 하는 이 스텁이 상태를 바꾼다. 콜백은 열어 준 화면과 다른 창에서 끝난다 -
// 화면은 그 사실을 직접 듣지 못하고 요청의 상태를 다시 읽어 안다(데스크톱의 웹 칸과 같은 모양).
// 값(키 · client 자격)은 `state.keys` · `state.clients` 에만 쌓인다 - 시험이 "본문으로만 왔다" 를 재려는 것이다. 호출 기록(`state.calls`)에는 값이 없고 본문의 칸 이름만 있다.
import { expect } from '@playwright/test'

export const PROVIDER = 'https://oauth.fake.test'
export const SESSION_SENTENCE = 'Approving an app connection needs a browser session in the Nabla web app'
export const CALLBACK_DONE = 'The app is connected. You can close this window and go back to Nabla.'
export const CALLBACK_CANCELLED = 'Sign-in was cancelled at the provider. Go back to Nabla to try again.'

const iso = (offsetMs) => new Date(Date.now() + offsetMs).toISOString()
let counter = 0

/** 서버 요청 기록 하나(PRD §5.1 · app_requests.py) - 칸을 덮어 쓴다. id 는 호출마다 다르다. */
export function request(o = {}) {
  counter += 1
  return {
    schema: 1, id: `apr_${String(counter).padStart(4, '0')}`, agent_id: 'claude', app: 'notion', scopes: [], access: 'write',
    reason: 'I need your Notion pages to finish this task.', origin: { kind: 'run', run_id: 'chips-run-1', node: 'agent' },
    requested_by: 'agent:claude', state: 'pending', created_at: iso(-60_000), expires_at: iso(23 * 3_600_000), updated_at: iso(-60_000), ...o,
  }
}

/**
 * 요청 라우트를 가짜 서버로 바꾼다. 옵션: `requests`(시작 기록) · `session`(거짓이면 승인 · 거절 · 로그인 · 키가 403 `needs: "session"`) · `apps`(stubApps 의 상태 - 연결 줄의 상태를 서버처럼 바꾸고
 * 카탈로그에서 앱의 자격 종류를 읽는다) · `signIn(request, catalogApp)`(승인 응답의 `sign_in` 을 덮어쓴다) · `list404`(요청 라우트가 없는 판).
 * 돌려주는 `state` 의 `requests`(서버가 쥔 기록) · `calls`(쓰기 요청 `{ method, path, keys }`) · `keys`(받은 키) · `clients`(받은 client 자격) · `denials`(거절 본문) · `callbacks`(콜백) ·
 * `reads`(목록 읽기 횟수)를 시험이 읽고, `fail(...)` 로 다음 요청 하나를 실패시키고, `hold.approve` · `hold.key` 약속으로 답을 붙들어 둔다.
 */
export async function stubConnect(page, options = {}) {
  const now = options.now || Date.now
  const state = {
    requests: (options.requests || []).map((r) => structuredClone(r)),
    session: options.session !== false,
    apps: options.apps || null,
    signIn: options.signIn || null,
    list404: options.list404 === true,
    calls: [], keys: [], clients: {}, denials: [], callbacks: [], reads: 0,
    authStates: new Map(),          // OAuth state -> 요청 id (한 번 쓰기)
    hold: { approve: null, key: null },
    failures: [],
  }
  state.fail = (method, pattern, status, detail) => state.failures.push({ method, pattern, status, detail })
  const find = (id) => state.requests.find((r) => r.id === id)
  const err = (route, status, detail, extra = {}) => route.fulfill({ status, json: { detail, ...extra } })
  const needSession = (route) => err(route, 403, SESSION_SENTENCE, { needs: 'session' })
  const catalogApp = (id) => state.apps?.app(id)

  // 서버가 연결 줄의 상태를 바꾸는 흉내 - Installed 가 새 모습을 읽는다
  const setConnection = (agentId, appId, patch) => {
    const agent = state.apps && state.apps.agents.find((a) => a.id === agentId)
    const conn = agent && agent.connections.find((c) => c.app === appId)
    if (conn) { Object.assign(conn, patch); agent.revision += 1 }
  }
  const connectionOf = (agentId, appId) => {
    const agent = state.apps && state.apps.agents.find((a) => a.id === agentId)
    return agent && agent.connections.find((c) => c.app === appId)
  }
  // 승인은 그 에이전트에 앱을 더하거나 켠다(app_sign_in.approve -> app_connections.attach). 자격이 없는 앱은 더하는 순간 연결된다
  const attach = (r) => {
    if (!state.apps) return
    let agent = state.apps.agents.find((a) => a.id === r.agent_id)
    if (!agent) {
      agent = { id: r.agent_id, name: r.agent_id, reachable: true, warnings: [], connections: [], backups: [], revision: 0 }
      state.apps.agents.push(agent)
    }
    if (agent.connections.some((c) => c.app === r.app)) return
    const app = catalogApp(r.app)
    const credential = app ? app.credential : 'none'
    agent.connections.push({ app: r.app, source: 'catalog', enabled: true, scopes: r.scopes || [], credential, secret_ref: false,
      added_at: new Date(now()).toISOString(), added_by: 'session', state: credential === 'none' ? 'connected' : 'sign_in_needed' })
    agent.revision += 1
  }
  state.complete = (id, ok = true, failure = 'provider_error') => {
    const r = find(id)
    r.state = ok ? 'connected' : 'failed'
    if (ok) { delete r.failure; setConnection(r.agent_id, r.app, { state: 'connected', secret_ref: true }) } else r.failure = failure
  }

  // 승인한 요청의 로그인 - app_sign_in._sign_in_for 와 같은 차례
  const startOf = (r) => {
    if (state.signIn) return state.signIn(r, catalogApp(r.app))
    const app = catalogApp(r.app)
    const conn = connectionOf(r.agent_id, r.app)
    if (conn && conn.state === 'connected' && conn.enabled) { state.complete(r.id); return null }
    if (conn && conn.source === 'custom') return { kind: 'values' }
    const credential = (app && app.credential) || (conn && conn.credential) || 'none'
    if (credential === 'none') { state.complete(r.id); return null }
    if (credential === 'bearer') return { kind: 'key' }
    if (credential === 'oauth_client' && !state.clients[r.app]) return { kind: 'client' }
    const nonce = `st_${Math.random().toString(36).slice(2)}`
    state.authStates.set(nonce, r.id)
    return { kind: 'oauth', url: `${PROVIDER}/authorize?state=${nonce}&client=nabla` }
  }

  await page.route('**/api/apps/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const method = req.method()
    const path = url.pathname
    const r = path.match(/^\/api\/apps\/requests(?:\/([^/]+)(?:\/(approve|deny))?)?$/)
    const k = path.match(/^\/api\/apps\/agents\/([^/]+)\/connections\/([^/]+)\/(key|sign-in|disconnect)$/)
    if (!r && !k) return route.fallback()

    if (r && !r[1] && method === 'GET') {
      state.reads += 1
      if (state.list404) return err(route, 404, 'Not Found')
      const rows = structuredClone(state.requests).sort((a, b) => (a.created_at < b.created_at ? 1 : -1))
      return route.fulfill({ json: { requests: rows, pending: rows.filter((x) => x.state === 'pending').length } })
    }
    if (r && r[1] && !r[2] && method === 'GET') {
      const hit = find(r[1])
      return hit ? route.fulfill({ json: structuredClone(hit) }) : err(route, 404, 'App request not found')
    }
    if (method !== 'POST') return route.fallback()

    let body = null
    try { body = req.postDataJSON() } catch { body = null }
    state.calls.push({ method, path, keys: body && typeof body === 'object' ? Object.keys(body) : [] })
    const planned = state.failures.findIndex((f) => f.method === method && new RegExp(f.pattern).test(path))
    if (planned >= 0) { const f = state.failures.splice(planned, 1)[0]; return err(route, f.status, f.detail) }

    // 거절만 `require_human`(좁히는 동작)이다 - 이 스텁의 session 거짓은 "브라우저 세션이 아니다" 를 뜻하고 거절은 토큰도 받는다
    if (!state.session && !(r && r[2] === 'deny')) return needSession(route)

    if (r && r[2] === 'approve') {
      if (state.hold.approve) await state.hold.approve
      const hit = find(r[1])
      if (!hit) return err(route, 404, 'App request not found')
      if (hit.state === 'expired' || (hit.state === 'pending' && Date.parse(hit.expires_at) <= now())) { hit.state = 'expired'; return err(route, 409, 'This app request expired. Ask the agent to request it again') }
      if (!['pending', 'approved', 'failed'].includes(hit.state)) return err(route, 409, 'This app request was already decided')
      attach(hit)
      hit.state = 'approved'
      hit.decided_by = 'sess'
      const sign_in = startOf(hit)
      return route.fulfill({ json: { request: structuredClone(hit), sign_in } })
    }
    if (r && r[2] === 'deny') {
      const hit = find(r[1])
      if (!hit) return err(route, 404, 'App request not found')
      if (!['pending', 'approved', 'failed'].includes(hit.state)) return err(route, 409, 'This app request was already decided')
      if (body && Object.keys(body).some((key) => key !== 'note')) return err(route, 400, 'A denial takes only a note')
      state.denials.push(body)
      hit.state = 'denied'
      if (body && body.note) hit.note = body.note
      return route.fulfill({ json: structuredClone(hit) })
    }
    if (k && k[3] === 'sign-in') {
      const conn = connectionOf(k[1], k[2])
      if (!conn) return err(route, 404, 'App connection not found')
      conn.enabled = true            // 로그인을 누른 것이 켜는 뜻이다(app_sign_in.start_for_connection)
      const made = request({ agent_id: k[1], app: k[2], state: 'approved', origin: { kind: 'apps_tab' }, requested_by: 'session', reason: '', scopes: conn.scopes || [], decided_by: 'sess' })
      state.requests.push(made)
      const sign_in = startOf(made)
      return route.fulfill({ json: { request: structuredClone(made), sign_in } })
    }
    if (k && k[3] === 'disconnect') {
      const conn = connectionOf(k[1], k[2])
      if (!conn) return err(route, 404, 'App connection not found')
      setConnection(k[1], k[2], { enabled: false, state: conn.credential === 'none' ? 'disconnected' : 'sign_in_needed', secret_ref: false })
      const agent = state.apps.agents.find((a) => a.id === k[1])
      return route.fulfill({ json: { schema: 1, agent_id: k[1], revision: agent.revision, connections: agent.connections.map((c) => ({ ...c })), warning: null } })
    }
    if (k && k[3] === 'key') {
      if (state.hold.key) await state.hold.key
      const shapes = [['value', 'request_id'], ['server', 'request_id'], ['client_id', 'client_secret']]
      const names = body && typeof body === 'object' ? Object.keys(body) : []
      const shape = shapes.find((s) => names.length && names.every((n) => s.includes(n)) && names.some((n) => n !== 'request_id'))
      if (!shape) return err(route, 400, 'Send value, server, or client_id')
      if (!connectionOf(k[1], k[2]) && state.apps) return err(route, 404, 'App connection not found')
      if (shape[0] === 'client_id') {
        if (typeof body.client_id !== 'string' || !body.client_id.trim()) return err(route, 400, 'Paste the client ID as one line of text')
        state.clients[k[2]] = { id: body.client_id, secret: body.client_secret || null }
        return route.fulfill({ json: { app: k[2], client: 'saved' } })
      }
      if (shape[0] === 'server') return err(route, 400, 'Only a Custom MCP takes its values again')
      const value = body.value
      if (typeof value !== 'string' || !value.trim()) return err(route, 400, 'Paste the key as one line of text')
      // `request_id` 를 주면 그 요청이 `approved` 여야 하고 끝나면 `connected` 로 닫힌다. 안 주면 키만 저장되고 요청은 그대로다(app_sign_in.enter_key)
      let closed = null
      if (body.request_id != null) {
        closed = find(body.request_id)
        if (!closed || closed.agent_id !== k[1] || closed.app !== k[2]) return err(route, 404, 'App request not found')
        if (closed.state !== 'approved') return err(route, 409, 'This app request was already decided')
      }
      state.keys.push({ agent: k[1], app: k[2], value, requestId: body.request_id ?? null })
      setConnection(k[1], k[2], { state: 'connected', secret_ref: true })
      if (closed) closed.state = 'connected'
      return route.fulfill({ json: { app: k[2], request: closed ? structuredClone(closed) : null } })
    }
    return route.fallback()
  })

  // 제공자의 창과 콜백은 컨텍스트의 라우트다 - 열린 창은 다른 페이지이고 페이지 라우트는 그 창에 닿지 않는다
  const context = page.context()
  await context.route(`${PROVIDER}/**`, (route) => {
    const u = new URL(route.request().url())
    if (u.pathname !== '/authorize') return route.fulfill({ status: 404, body: 'not found' })
    const callback = `${new URL(page.url()).origin}/api/apps/oauth/callback`
    const nonce = u.searchParams.get('state') || ''
    return route.fulfill({ contentType: 'text/html', body: `<!doctype html><meta charset="utf-8"><title>Fake provider</title><h1>Fake provider</h1><p>Allow access?</p>`
      + `<a id="allow" href="${callback}?code=fake-code&amp;state=${nonce}">Allow</a> <a id="refuse" href="${callback}?error=access_denied&amp;state=${nonce}">Refuse</a>` })
  })
  await context.route('**/api/apps/oauth/callback**', (route) => {
    const u = new URL(route.request().url())
    const nonce = u.searchParams.get('state') || ''
    const id = state.authStates.get(nonce)
    const cb = { state: nonce, known: !!id, code: u.searchParams.get('code'), error: u.searchParams.get('error') }
    state.callbacks.push(cb)
    const headers = { 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer' }
    if (!id) return route.fulfill({ status: 400, contentType: 'text/html', headers, body: '<!doctype html><title>Nabla</title><p>This sign-in link is no longer valid. Start sign-in again in Nabla.</p>' })
    state.authStates.delete(nonce)               // state 는 한 번만 쓴다
    const ok = !!cb.code && !cb.error
    state.complete(id, ok, cb.error === 'access_denied' ? 'access_denied' : 'provider_error')
    return route.fulfill({ status: ok ? 200 : 400, contentType: 'text/html', headers,
      body: `<!doctype html><title>Nabla</title><p>${ok ? CALLBACK_DONE : CALLBACK_CANCELLED}</p>` })
  })
  return state
}

/** 서버 요청 기록의 지금 상태 - 시험이 화면 말고 서버가 쥔 값을 본다. */
export const serverState = (state, id) => state.requests.find((r) => r.id === id).state

/** 카드 하나. */
export const cardOf = (page, id) => page.locator(`[data-testid="connect-card"][data-request="${id}"]`)

/** 화면 · 두 저장소 · 주소에 값이 남지 않았다 - 입력칸의 현재 값까지 훑는다. 값은 출력하지 않는다(통과하면 아무 말도 하지 않고, 실패하면 어디에 있는지만 말한다). */
export async function expectNoTrace(page, needle) {
  const where = await page.evaluate((text) => {
    const found = []
    const html = document.documentElement.outerHTML
    if (html.includes(text)) found.push('document markup')
    for (const el of document.querySelectorAll('input, textarea')) if ((el.value || '').includes(text)) found.push('input value')
    for (const store of [localStorage, sessionStorage]) {
      const name = store === localStorage ? 'localStorage' : 'sessionStorage'
      for (let i = 0; i < store.length; i += 1) {
        const key = store.key(i)
        if (key.includes(text) || (store.getItem(key) || '').includes(text)) found.push(name)
      }
    }
    if (location.href.includes(text) || document.referrer.includes(text)) found.push('address')
    if (document.title.includes(text)) found.push('title')
    return found
  }, needle)
  expect(where, 'the value was found on the page').toEqual([])
}
