// 스텁은 apps-fixtures 의 스텁 뒤에 건다 - 그쪽이 `/api/apps/**` 를 모두 받는다.

/**
 * `/api/apps/native/**` 를 가짜 서버로 바꾼다. `views` 는 에이전트 id -> 보기 문서이고 없는 에이전트는 404(라우트가 없는 판과 같은 답)다. 넣기는 그 줄을 `added` 로,
 * 빼기는 `available` 로 바꾸고, `interactive` 에 든 에이전트의 넣기는 터미널 세션을 돌려준다. 연결 확인은 `state.checked` 를 덧씌운다. 부른 요청은 `state.calls` 에 남는다.
 */
export async function stubNative(page, views, { interactive = [], checked = null } = {}) {
  const state = { views: structuredClone(views), calls: [], failures: [], checked }
  state.fail = (method, pattern, status, detail) => state.failures.push({ method, pattern, status, detail })
  await page.route('**/api/apps/native/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const method = req.method()
    let body = null
    if (method === 'POST') { try { body = req.postDataJSON() } catch { body = null } }
    state.calls.push({ method, path: url.pathname, body })
    const planned = state.failures.findIndex((f) => f.method === method && new RegExp(f.pattern).test(url.pathname))
    if (planned >= 0) { const f = state.failures.splice(planned, 1)[0]; return route.fulfill({ status: f.status, json: { detail: f.detail } }) }
    const [agent, app, tail] = url.pathname.replace(/^\/api\/apps\/native\//, '').split('/')
    const doc = state.views[agent]
    if (!doc) return route.fulfill({ status: 404, json: { detail: 'Not Found' } })
    if (method === 'GET' && !app) return route.fulfill({ json: doc })
    if (method === 'POST' && app === 'check' && !tail) {
      doc.live.checked_at = '2026-11-05T09:00:00Z'
      for (const [id, status] of Object.entries(state.checked || {})) Object.assign(doc.apps.find((a) => a.app === id), { status })
      return route.fulfill({ json: { view: doc } })
    }
    const hit = doc.apps.find((a) => a.app === app)
    if (!hit) return route.fulfill({ status: 404, json: { detail: 'App not found' } })
    if (method === 'POST' && !tail) {
      if (interactive.includes(agent)) return route.fulfill({ json: { terminal: { id: `native-add-${app}`, alive: true, label: 'mcp add', opened: true } } })
      Object.assign(hit, { state: 'added', status: 'configured' })
      return route.fulfill({ json: { view: doc } })
    }
    if (method === 'DELETE' && !tail) {
      Object.assign(hit, { state: 'available', status: null })
      return route.fulfill({ json: { view: doc } })
    }
    if (method === 'POST' && tail === 'sign-in') {
      return route.fulfill({ json: hit.sign_in.kind === 'note' ? { note: hit.sign_in.note } : { terminal: { id: `native-login-${app}`, alive: true, label: 'mcp login', opened: true } } })
    }
    return route.fulfill({ status: 404, json: { detail: 'Not Found' } })
  })
  return state
}

/** 공식 명령의 터미널 - 세션 읽기 · 닫기와 화면 스트림(가짜 WebSocket). `exit(code)` 로 프로세스가 끝난 것을 알린다. 화면이 보낸 틀은 `frames` 에 남는다. */
export async function stubTerminal(page) {
  const term = { ws: null, sid: '', closed: [], frames: [] }
  await page.route(/\/api\/terminals\/native-[\w-]+$/, (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-1)
    if (route.request().method() === 'GET') return route.fulfill({ json: { id, alive: true } })
    term.closed.push(id)
    return route.fulfill({ json: { closed: true } })
  })
  await page.routeWebSocket(/\/api\/terminals\/native-[\w-]+\/stream$/, (ws) => {
    term.ws = ws
    term.sid = new URL(ws.url()).pathname.split('/').at(-2)
    ws.onMessage((message) => { try { term.frames.push(JSON.parse(String(message))) } catch { /* 틀이 아닌 글 */ } })
    ws.send(JSON.stringify({ event: 'backlog', data: 'Opening the sign-in page in your browser\r\n', info: { id: term.sid, alive: true, exit_note: null, exit_code: null } }))
  })
  term.exit = (code) => term.ws.send(JSON.stringify({ event: 'exit', info: { id: term.sid, alive: false, exit_note: `exited with code ${code}`, exit_code: code } }))
  return term
}
