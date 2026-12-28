// 셸이 없는 웹(브라우저로 연 Nabla)의 칸(D554) — 데스크톱 셸의 `window.nabla.desktop.browser` 와 같은 이름의 함수를 내놓아 pane 배치가 두 판에서 한 벌로 돈다.
// 페이지는 이 PC 의 서버가 띄운 진짜 Chromium 에서 돈다. 이 파일은 그 엔진과의 WS 하나다: 칸 명령과 입력을 보내고, 칸 상태(글)와 화면 프레임(이진)을 받는다.
// 프레임은 칸을 그리는 쪽(`PageSurface.jsx`)이 `onFrame` 으로 받아 그린 뒤 `ackFrame` 으로 돌려준다 — 브라우저는 그 확인을 받아야 다음 프레임을 낸다. 보이지 않는 창은 그리지 않으니 CPU 도 쓰지 않는다.
//
// 엔진에 닿지 못하면(서버가 이 사람에게 칸을 주지 않는다 · 끊겼다) 칸 줄만 이 파일이 쥐고 주소는 `outside` 로 둔다 — 바깥으로 여는 길(`Open in system browser`)은 남는다.
import { isLoopbackHost, parseAddress } from './address.js'
import { routeRefusal } from '../../lib/routeGate.js'

const STREAM_PATH = '/api/web-tabs/stream'
const RETRY_MS = [500, 1000, 2000, 5000]
const CONNECT_WAIT_MS = 3000

function newId() {
  const bytes = new Uint8Array(8)
  globalThis.crypto.getRandomValues(bytes)
  return `bt_${Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')}`
}

const portOf = (place) => place.port || (place.protocol === 'https:' ? '443' : '80')

// 앱 주소인가 — 셸의 `policy.isAppUrl` 과 같은 뜻이다. 서버가 다시 재지만 앱 주소를 친 사람을 곧장 Nabla 칸으로 돌려보내려고 여기서도 본다
function isAppAddress(url, here = window.location) {
  const u = new URL(url)
  if (portOf(u) !== portOf(here)) return false
  return u.hostname === here.hostname || (isLoopbackHost(u.hostname) && isLoopbackHost(here.hostname))
}

function judge(text) {
  const parsed = parseAddress(text)
  if (parsed.error) return { error: parsed.error === 'empty' ? 'address' : parsed.error }
  return isAppAddress(parsed.url) ? { error: 'app' } : { url: parsed.url }
}

// 프레임 꾸러미: 머리 길이(u32 LE) · 머리(JSON) · JPEG
function readFrame(buffer) {
  const bytes = new Uint8Array(buffer)
  const size = bytes[0] + bytes[1] * 2 ** 8 + bytes[2] * 2 ** 16 + bytes[3] * 2 ** 24
  const head = JSON.parse(new TextDecoder().decode(bytes.subarray(4, 4 + size)))
  return { ...head, image: new Blob([bytes.subarray(4 + size)], { type: 'image/jpeg' }) }
}

export function createEngineBrowser() {
  let socket = null
  let opened = null                    // 지금의 연결 시도 — 열리면 true, 닿지 못하면 false 로 풀린다
  let settle = null
  let denied = false
  let retries = 0
  let retryTimer = null
  let nextId = 0
  let lastViews = []
  let local = []                       // 엔진에 닿지 못할 때의 칸 줄
  const replies = new Map()
  const listeners = new Set()
  const revealListeners = new Set()
  const frameListeners = new Map()     // 칸 id → 그리는 쪽

  let rows = []                        // 엔진이 마지막으로 민 칸들
  let live = false                     // 이 연결에서 서버가 칸 상태를 보냈다
  const usable = () => live && socket?.readyState === WebSocket.OPEN
  const publish = (state) => { rows = state.tabs; for (const fn of listeners) fn(state) }
  const localState = () => ({ tabs: local.map((tab) => ({ ...tab })), focused: null, prompts: [], dialogs: [], downloads: [], settings: null })
  const pushLocal = () => setTimeout(() => publish(localState()), 0)

  function onMessage(event) {
    if (typeof event.data !== 'string') {
      const frame = readFrame(event.data)
      const draw = frameListeners.get(frame.tab)
      if (typeof draw === 'function') draw(frame)
      else ackFrame(frame.tab, frame.ack)
      return
    }
    const message = JSON.parse(event.data)
    // 칸을 받을 수 있는지는 서버의 첫 말로 안다 — 연결이 열린 것만으로는 모른다
    if (message.event === 'state') {
      if (!live) {
        live = true
        if (lastViews.length) send({ op: 'views', id: 0, rows: lastViews })
        settle(true)
      }
      publish(message.state)
    } else if (message.event === 'reveal') for (const fn of revealListeners) fn(message.id)
    else if (message.event === 'denied') { denied = true; settle(false) }
    else if (message.event === 'reply') {
      if (!Number.isSafeInteger(message.id)) return
      const reply = replies.get(message.id)
      replies.delete(message.id)
      if (typeof reply === 'function') reply(message.result)
    }
  }

  function connect() {
    if (socket && socket.readyState <= WebSocket.OPEN) return opened
    // 이 세션에 닫힌 길이면(이 PC 의 멤버 - 계정의 WS 는 서버가 늘 닫는다) 열지도 다시 잇지도 않는다. 칸은 엔진에 닿지 못할 때처럼 이 파일이 쥐고, 다음 요청이 다시 잰다
    if (routeRefusal('WS', STREAM_PATH)) return Promise.resolve(false)
    opened = new Promise((resolve) => { settle = resolve })
    socket = new WebSocket(`${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}${STREAM_PATH}`)
    socket.binaryType = 'arraybuffer'
    socket.onopen = () => {
      retries = 0
      socket.send(JSON.stringify({ op: 'hello', languages: (navigator.languages || []).join(',') }))
    }
    socket.onmessage = onMessage
    socket.onclose = () => {
      socket = null
      live = false
      settle(false)
      for (const [id, reply] of replies) { reply({ error: 'engine' }); replies.delete(id) }
      if (denied) return
      clearTimeout(retryTimer)
      retryTimer = setTimeout(connect, RETRY_MS[Math.min(retries, RETRY_MS.length - 1)])
      retries += 1
    }
    return opened
  }

  function send(message) {
    if (usable()) socket.send(JSON.stringify(message))
  }

  async function ready() {
    if (usable()) return true
    if (denied) return false
    return Promise.race([connect(), new Promise((resolve) => { setTimeout(() => resolve(false), CONNECT_WAIT_MS) })])
  }

  async function call(op, fields = {}) {
    if (!(await ready())) return { error: 'engine' }
    nextId += 1
    const id = nextId
    return new Promise((resolve) => {
      replies.set(id, resolve)
      send({ op, id, ...fields })
    })
  }

  function ackFrame(tabId, ack) { send({ op: 'ack', tab: tabId, ack }) }

  const localTab = (id) => local.find((tab) => tab.id === id) || null
  const blank = (url = '') => ({ id: newId(), url, title: '', state: url ? 'outside' : 'empty', loading: false, canGoBack: false, canGoForward: false,
    secure: null, blocked: null, error: null, notice: null, opener: null })

  const engineUp = async () => (await ready()) && !denied

  return {
    list: async () => ((await engineUp()) ? call('list') : localState()),
    create: async (options) => {
      const text = typeof options?.text === 'string' ? options.text : ''
      const judged = text.trim() ? judge(text) : null
      if (judged?.error) return judged
      if (await engineUp()) return call('create', judged ? { url: judged.url } : {})
      const tab = blank(judged?.url)
      local = [...local, tab]
      pushLocal()
      return { id: tab.id }
    },
    close: async (id) => {
      if (localTab(id)) { local = local.filter((tab) => tab.id !== id); pushLocal(); return { ok: true } }
      return call('close', { tab: id })
    },
    navigate: async (id, text) => {
      const judged = judge(text)
      if (judged.error) return judged
      const row = localTab(id)
      if (row) { Object.assign(row, { url: judged.url, state: 'outside' }); pushLocal(); return { ok: true } }
      return call('navigate', { tab: id, url: judged.url })
    },
    move: async (id, index) => {
      const row = localTab(id)
      if (row) { local = local.filter((tab) => tab !== row); local.splice(index, 0, row); pushLocal(); return { ok: true } }
      return call('move', { tab: id, index })
    },
    back: (id) => call('back', { tab: id }),
    forward: (id) => call('forward', { tab: id }),
    reload: (id) => call('reload', { tab: id }),
    stop: (id) => call('stop', { tab: id }),
    // 자리는 HTML 안의 그림이라 x · y 를 쓰지 않는다 — 크기와 배율이 페이지의 뷰포트가 된다
    views: async (rows) => {
      lastViews = rows.map(({ id, width, height }) => ({ id, width, height, scale: Math.min(window.devicePixelRatio || 1, 2) }))
      if (usable()) send({ op: 'views', id: 0, rows: lastViews })
      return { ok: true }
    },
    overlay: async () => ({ ok: true }),
    // 사람이 고른 바깥 열기(http(s) 만)
    openOutside: async (id) => {
      const url = rows.find((tab) => tab.id === id)?.url || ''
      if (!/^https?:\/\//i.test(url) || !URL.canParse(url)) return { error: 'scheme' }
      const target = new URL(url)
      if (target.protocol !== 'https:' && target.protocol !== 'http:') return { error: 'scheme' }
      if (isAppAddress(target.href)) return { error: 'app' }
      window.open(target.href, '_blank', 'noopener,noreferrer')
      return { ok: true }
    },
    dialog: (id, answer) => call('dialog', { dialog: id, answer }),
    clearData: () => call('clearData'),
    permission: async () => ({ ok: true }),
    download: async () => ({ ok: true }),
    settings: async () => ({ ok: true }),
    onState: (fn) => {
      if (typeof fn !== 'function') return () => {}
      listeners.add(fn)
      connect()
      return () => listeners.delete(fn)
    },
    onFocusAddress: () => () => {},
    onReveal: (fn) => { revealListeners.add(fn); return () => revealListeners.delete(fn) },
    // 화면 쪽 — PageSurface
    onFrame: (tabId, fn) => { frameListeners.set(tabId, fn); return () => { if (frameListeners.get(tabId) === fn) frameListeners.delete(tabId) } },
    ackFrame,
    sendInput: (tabId, event) => send({ op: 'input', tab: tabId, event }),
    repaint: (tabId) => send({ op: 'repaint', tab: tabId }),
    selection: (tabId) => call('selection', { tab: tabId }),
  }
}
