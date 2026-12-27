// 설치 · 갱신 · 갈아타기 카드(InstallCard)가 부르는 서버의 가짜(스펙이 아니다). 실제 설치 · CLI · 모델을 건드리지 않는다.
/** 설치 창의 서버 쪽 가짜 — 판(`version`) · 열기(`setup`) · 스트림(WS). `versions[id]` 를 바꾸면 다음 판 읽기가 그 값을 낸다. `exit(code)` 가 끝을 보낸다.
 *  `refusal` 을 주면 열기가 그 상태 · detail 로 거절한다(예: 옛 판이라 갱신 명령이 없다). `versionError` 를 넣으면 판 읽기가 그 글로 실패한다.
 *  `drop()` 은 스트림만 끊는다(세션은 서버에서 계속 돈다). `gone` 을 켜면 다음 스트림이 세션이 없다고 답한다(서버가 다시 떴다).
 *  `ended` 에 종료 코드를 넣으면 다음 스트림은 끝난 세션에 붙은 것처럼 답한다 — 서버가 끝난 설치 창의 세션을 남겨 두었다가(`agent_setup.EXIT_KEEP`) 내는 모양 그대로,
 *  지금까지의 출력 전체와 끝난 정보(backlog) 다음에 끝 표지(exit) */
export async function stubSetup(page, { offers = {}, versions = {}, refusal = null } = {}) {
  const state = { opened: [], closed: [], versionCalls: [], ws: null, sid: null, streams: 0, versions: { ...versions }, ended: null, refusal, versionError: null, gone: false }
  await page.route('**/api/agent-catalog/*/version', (r) => {
    const id = new URL(r.request().url()).pathname.split('/').at(-2)
    state.versionCalls.push(id)
    if (state.versionError) return r.fulfill({ status: 500, json: { detail: state.versionError } })
    const v = state.versions[id] || null
    return r.fulfill({ json: { harness_id: id, installed: Boolean(v), path: v ? `C:/fake/${id}.exe` : null, version: v, offer: offers[id] || null } })
  })
  await page.route('**/api/agent-catalog/*/setup', (r) => {
    const id = new URL(r.request().url()).pathname.split('/').at(-2)
    const body = r.request().postDataJSON()
    state.opened.push({ id, body })
    if (state.refusal) return r.fulfill({ status: state.refusal.status, json: { detail: state.refusal.detail } })
    const sid = `setup-${state.opened.length}`
    const command = (offers[id] || {})[body.action] || null
    return r.fulfill({ json: { id: sid, opened: true, alive: true, login: null, agent_id: null, label: `Setup · ${id}`,
      argv: ['powershell', '-NoLogo', '-Command', command], cwd: 'C:/Users/fake', cols: 100, rows: 28, exit_note: null, exit_code: null,
      action: body.action, command, source: 'https://example.invalid' } })
  })
  await page.route('**/api/terminals/setup-*', (r) => {
    if (r.request().method() === 'DELETE') { state.closed.push(new URL(r.request().url()).pathname.split('/').at(-1)); return r.fulfill({ json: { closed: true } }) }
    return r.fulfill({ json: { alive: true } })
  })
  await page.routeWebSocket(/\/api\/terminals\/setup-\d+\/stream$/, (ws) => {
    state.ws = ws
    state.streams += 1
    state.sid = new URL(ws.url()).pathname.split('/').at(-2)
    if (state.gone) { ws.send(JSON.stringify({ event: 'error', message: 'Terminal not found' })); return }
    if (state.ended !== null) {
      const info = { id: state.sid, alive: false, exit_note: `exited with code ${state.ended}`, exit_code: state.ended }
      ws.send(JSON.stringify({ event: 'backlog', data: 'Running the official command\r\nUpdated\r\n', info }))
      ws.send(JSON.stringify({ event: 'exit', info }))
      return
    }
    ws.send(JSON.stringify({ event: 'backlog', data: 'Running the official command\r\n', info: { id: state.sid, alive: true, exit_note: null, exit_code: null } }))
  })
  state.exit = (code) => state.ws.send(JSON.stringify({ event: 'exit',
    info: { id: state.sid, alive: false, exit_note: `exited with code ${code}`, exit_code: code } }))
  state.drop = () => state.ws.close({ code: 1001, reason: 'going away' })
  return state
}
