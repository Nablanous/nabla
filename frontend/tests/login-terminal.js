// 앱 안 로그인 터미널(D474)의 스텁 — 로그인 POST 가 세션을 주고, 스트림(WS)이 화면을 흘리고, DELETE 가 회수를 기록한다.
// 스펙마다 `/login` 을 따로 흉내 내면 낡은 모양(`{opened: true}` — 세션 id 가 없다)이 남으므로 한 벌로 둔다. 실제 터미널 · 계정 · 모델을 건드리지 않는다.
//
// 돌려주는 `state`:
//   opened  — 로그인 POST 마다 {id, body}      closed — DELETE 가 온 세션 id        typed — 창에서 친 글 전부(키 입력 프레임의 data)
//   sockets — 스트림이 열린 횟수                 print(text) / exit(code) — 화면에 글을 흘리고 프로세스가 끝났다고 알린다(스트림이 아직 안 열렸으면 열린 뒤에 간다)
//   resize  — 창이 보낸 {cols, rows} 프레임      prompt({url, code, paste, rejected}) — 서버가 화면에서 찾은 승인 재료(D640 의 `auth_prompt` 사건)를 보낸다
// `signIn` 을 주면 세션 정보에 로그인 카드의 모양(D640 의 `sign_in` - `{kind, pages, code, paste}`)을 싣는다. 안 주면 옛 서버처럼 칸이 없다(카드는 터미널을 편다).
export async function stubLoginTerminal(page, { sessionId = 'login-1', screen = 'Fake sign-in\r\nPaste code: ', fail = null, signIn = null } = {}) {
  const state = { opened: [], closed: [], typed: '', sockets: 0, resize: [], ws: null }
  const agentOf = new Map()
  const early = []
  const send = (event) => { if (state.ws) state.ws.send(JSON.stringify(event)); else early.push(event) }
  const extra = signIn ? { sign_in: signIn } : {}
  await page.route('**/api/registry/roster/*/login', (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-2)
    state.opened.push({ id, body: route.request().postDataJSON() })
    if (fail) return route.fulfill({ status: fail.status ?? 503, json: { detail: fail.detail } })
    agentOf.set(sessionId, id)
    return route.fulfill({ json: { id: sessionId, opened: true, alive: true, login: id, label: `Sign in · ${id}`, agent_id: null,
      argv: ['fake-cli', 'login'], cwd: 'C:/Users/fake', cols: 100, rows: 28, exit_note: null, ...extra } })
  })
  await page.route(`**/api/terminals/${sessionId}`, (route) => {
    if (route.request().method() === 'DELETE') {
      state.closed.push(sessionId)
      return route.fulfill({ json: { closed: true, id: sessionId } })
    }
    return route.fulfill({ json: { id: sessionId, alive: true, login: agentOf.get(sessionId) ?? null, ...extra } })
  })
  await page.routeWebSocket(`**/api/terminals/${sessionId}/stream`, (ws) => {
    state.sockets += 1
    state.ws = ws
    ws.onMessage((m) => {
      let msg
      try { msg = JSON.parse(String(m)) } catch { return }
      if (msg.event === 'data') state.typed += msg.data
      else if (msg.event === 'resize') state.resize.push({ cols: msg.cols, rows: msg.rows })
    })
    ws.send(JSON.stringify({ event: 'backlog', data: screen, info: { id: sessionId, alive: true, login: agentOf.get(sessionId) ?? null, exit_note: null, ...extra } }))
    for (const event of early.splice(0)) send(event)
  })
  state.print = (text) => send({ event: 'data', data: text })
  state.prompt = ({ url = null, code = null, paste = false, rejected = false } = {}) =>
    send({ event: 'auth_prompt', url, code, paste, rejected })
  state.exit = (code = 0) => send({
    event: 'exit', info: { id: sessionId, alive: false, login: agentOf.get(sessionId) ?? null, exit_note: `exited with code ${code}`, exit_code: code, ...extra } })
  return state
}
