// 웹 칸 엔진의 WS 대역(D554) - pane 배치 · 주소 칸을 재는 스펙이 진짜 브라우저 없이 돈다. 진짜 엔진은 chat-browser-web-mode.spec.js 가 잰다.
// 서버의 `backend/web_engine/api.py` 와 같은 꼴로 답한다: 칸 명령은 `reply`, 상태는 `state` 로 민다. 주소는 적어 두기만 하고 페이지는 없다.
const URL_PATTERN = /\/api\/web-tabs\/stream$/

const row = (id, url = '') => ({
  id, url, title: '', state: url ? 'live' : 'empty', loading: false, canGoBack: false, canGoForward: false,
  secure: url ? url.startsWith('https:') : null, blocked: null, error: null, notice: null, opener: null, owner: null,
})

export async function fakeEngine(page) {
  await page.routeWebSocket(URL_PATTERN, (ws) => {
    const tabs = []
    let next = 0
    const state = () => ({ tabs: tabs.map((tab) => ({ ...tab })), focused: null, prompts: [], dialogs: [], downloads: [], settings: null })
    const push = () => ws.send(JSON.stringify({ event: 'state', state: state() }))
    const answer = (id, result) => ws.send(JSON.stringify({ event: 'reply', id, result }))
    push()
    ws.onMessage((raw) => {
      const message = JSON.parse(raw)
      const tab = tabs.find((item) => item.id === message.tab)
      if (message.op === 'list') answer(message.id, state())
      else if (message.op === 'create') {
        next += 1
        const id = `bt_${String(next).padStart(16, '0')}`
        tabs.push(row(id, message.url))
        answer(message.id, { id })
        push()
      } else if (message.op === 'navigate' && tab) {
        Object.assign(tab, row(tab.id, message.url))
        answer(message.id, { ok: true })
        push()
      } else if (message.op === 'close') {
        tabs.splice(tabs.indexOf(tab), 1)
        answer(message.id, { ok: true })
        push()
      } else if (message.op === 'move' && tab) {
        tabs.splice(tabs.indexOf(tab), 1)
        tabs.splice(message.index, 0, tab)
        answer(message.id, { ok: true })
        push()
      } else if (message.id !== undefined) answer(message.id, { ok: true })
    })
  })
}

// 서버가 칸을 주지 않는 호출자 - 화면은 칸 줄만 쥐고 바깥으로 여는 길을 남긴다
export async function deniedEngine(page) {
  await page.routeWebSocket(URL_PATTERN, (ws) => {
    ws.send(JSON.stringify({ event: 'denied' }))
    ws.close()
  })
}
