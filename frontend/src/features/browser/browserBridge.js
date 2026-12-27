// 셸 브리지를 읽는 유일한 자리이자 Chat 의 pane 배치(D196)를 쥐는 저장소. 셸이 미는 메타데이터만 구독한다 — 칸 · 마이크와 카메라 묻기 ·
// 페이지가 띄운 대화상자(출처와 글) · 내려받기 표시 · Settings › Browser 의 설정(BT3) · 키가 든 칸(`focused`).
// 셸이 없는 웹에서는 같은 이름의 함수를 내놓는 엔진 연결(`engineBrowser.js`, D554)이 브리지 자리에 선다 — pane 배치는 두 판에서 한 벌이다.
//
// 배치는 화면의 것이다. 셸은 칸 목록(순서 · 주소 · 제목)을 쥐고, 화면은 그 칸들을 pane 에 놓아 보이는 칸들의 자리를 `views` 로 보낸다.
// 배치는 데스크톱에서만 앱 문서의 localStorage 에 남기고 id · 비율만 싣는다 — 주소 · 제목은 셸의 탭 파일에만 있다(D189 4).
import { useSyncExternalStore } from 'react'
import { createEngineBrowser } from './engineBrowser.js'
import * as panesModel from './paneLayout.js'

const LAYOUT_KEY = 'nabla.browser.layout'
const PERSIST_DELAY_MS = 300

const desktopBridge = () => (typeof window !== 'undefined' && window.nabla?.desktop?.browser) || null
let engine = null
const engineBridge = () => (engine ||= createEngineBrowser())
const bridge = () => desktopBridge() || engineBridge()

const listeners = new Set()
let model = {
  webTabs: [], layout: panesModel.initialLayout(), prompts: [], dialogs: [], downloads: [], settings: null, error: null, ready: false,
}
let bound = false
let visible = false
let pendingCreates = 0
const deferred = new Set()          // 사람이 연 새 칸의 답을 기다리는 동안 먼저 온 빈 칸 — 답이 오면 그 칸이 갈 pane 이 정해진다
let shellFocused = null
let persistTimer = null
let toastHost = null
const toastListeners = new Set()
const addressListeners = new Set()
const emit = () => { for (const listener of listeners) listener() }

export const hasBrowserBridge = () => Boolean(desktopBridge())
export const browserCall = (method, ...args) => Promise.resolve().then(() => bridge()?.[method](...args))
  .catch(() => ({ error: 'bridge' }))
// 웹의 칸 그림(`PageSurface`)이 프레임 · 입력을 잇는 자리 — 데스크톱에서는 부르지 않는다
export const engineSurface = () => engineBridge()

// ---- 배치 저장(데스크톱만)

function readSaved() {
  if (!hasBrowserBridge()) return null
  try { return panesModel.parseLayout(window.localStorage.getItem(LAYOUT_KEY)) } catch { return null }
}

function persistNow() {
  clearTimeout(persistTimer)
  persistTimer = null
  if (!hasBrowserBridge() || !model.ready) return
  try { window.localStorage.setItem(LAYOUT_KEY, panesModel.serializeLayout(model.layout)) } catch { /* 저장소를 못 쓰면 이번 실행에만 남는다 */ }
}

function persistSoon() {
  if (!hasBrowserBridge()) return
  clearTimeout(persistTimer)
  persistTimer = setTimeout(persistNow, PERSIST_DELAY_MS)
}

function commit(next) {
  if (next === model) return
  const moved = next.layout !== model.layout
  model = next
  if (moved && model.ready) persistSoon()
  emit()
  scheduleViews()
}

function setLayout(layout) {
  if (layout !== model.layout) commit({ ...model, layout })
}

// 셸이 아직 밀지 않은 새 칸 — 답(invoke)이 상태보다 먼저 오므로 그 사이에 칸 줄이 빈 줄로 보이게 둔다
function ensureRow(id) {
  if (model.webTabs.some((webTab) => webTab.id === id)) return model.webTabs
  return [...model.webTabs, { id, url: '', title: '', state: 'empty', opener: null }]
}

// ---- 셸의 상태

function receive(state) {
  if (!Array.isArray(state?.tabs)) return
  const ids = state.tabs.map((row) => row.id)
  let layout
  if (!model.ready) {
    layout = panesModel.reconcile(readSaved() || model.layout, ids, { initial: true }).layout
    // 첫 상태 전에 열린 앱 칸(저장된 배치에는 없다) — 다시 놓는다
    for (const id of panesModel.appTabs(model.layout)) {
      if (!panesModel.paneOf(layout, id)) layout = panesModel.openBesideNabla(layout, id)
    }
  } else {
    const result = panesModel.reconcile(model.layout, ids)
    layout = result.layout
    for (const id of result.orphans) {
      const row = state.tabs.find((item) => item.id === id)
      // 사람이 `+` 로 연 칸은 답이 와야 갈 pane 을 안다 — 그 사이 먼저 온 빈 칸은 답을 기다린다
      if (pendingCreates > 0 && !row?.opener && row?.state === 'empty') { deferred.add(id); continue }
      layout = panesModel.placeWebTab(layout, id, { opener: row?.opener || null })
    }
  }
  // 키가 든 칸(페이지를 누르거나 Tab 으로 들어갔다)의 pane 이 초점을 받는다. null(앱 문서로 돌아왔다)은 초점을 지우지 않는다
  const focused = typeof state.focused === 'string' ? state.focused : null
  if (focused && focused !== shellFocused) {
    const pane = panesModel.paneOf(layout, focused)
    if (pane) layout = panesModel.focusPane(layout, pane.id)
  }
  shellFocused = focused
  commit({
    ...model,
    webTabs: state.tabs, layout, ready: true,
    prompts: Array.isArray(state.prompts) ? state.prompts : [],
    dialogs: Array.isArray(state.dialogs) ? state.dialogs : [],
    downloads: Array.isArray(state.downloads) ? state.downloads : [],
    settings: state.settings && typeof state.settings === 'object' ? state.settings : model.settings,
  })
  if (pendingReveal && ids.includes(pendingReveal)) revealWebTab(pendingReveal)
}

// 기다리던 빈 칸 가운데 답으로 자리를 받지 못한 것 — 보통 자리에 놓는다
function flushDeferred() {
  if (pendingCreates > 0 || !deferred.size) return
  let layout = model.layout
  for (const id of deferred) {
    if (model.webTabs.some((webTab) => webTab.id === id)) layout = panesModel.placeWebTab(layout, id)
  }
  deferred.clear()
  setLayout(layout)
}

function bind() {
  if (bound || !bridge()) return
  bound = true
  bridge().onState((state) => receive(state))
  // 셸이 칸을 보이라고 했다 — 앱 문서의 링크(D193) · 페이지가 앞으로 연 새 칸 · Ctrl+T(D196). App 이 Chat 으로 가고 여기서 그 칸을 놓고 고른다
  bridge().onReveal?.((id) => {
    if (!id) return
    window.dispatchEvent(new Event(REVEAL_WEB_TAB))
    revealWebTab(id)
  })
  bridge().onFocusAddress?.((id) => requestAddressFocus(id))
  browserCall('list').then((state) => { if (!model.ready) receive(state) })
  if (typeof window !== 'undefined') {
    window.addEventListener('resize', scheduleViews)
    window.visualViewport?.addEventListener('resize', scheduleViews)
    window.addEventListener('pagehide', persistNow)
  }
}

// 셸 브리지를 미리 붙인다 — Chat 이 아직 마운트되지 않은 채(다른 사이드바 탭으로 시작) 셸이 웹 칸을 열어도 놓치지 않게 App 이 부른다
export function bindBrowserBridge() { bind() }

export function useBrowserStrip() {
  return useSyncExternalStore((listener) => { listeners.add(listener); bind(); return () => listeners.delete(listener) },
    () => model, () => model)
}

// ---- pane 동작

// 셸은 칸을 민 뒤에 알린다. 그래도 칸이 아직 없으면 다음 상태에서 고른다
let pendingReveal = null

function revealWebTab(id) {
  const row = model.webTabs.find((webTab) => webTab.id === id)
  if (!row) { pendingReveal = id; return }
  pendingReveal = null
  setLayout(panesModel.placeWebTab(model.layout, id, { opener: row.opener || null, activate: true }))
}

async function createRow(options) {
  pendingCreates += 1
  let result
  try {
    result = await browserCall('create', options)
  } finally {
    pendingCreates -= 1
  }
  // 칸이 생겼으면(프로필 실패) 오류는 그 칸의 도구 줄이 말한다 — 작업 영역 위에 또 띄우지 않는다
  if (result?.error && !result.id) commit({ ...model, error: result.error })
  else if (model.error) commit({ ...model, error: null })
  if (result?.id) {
    deferred.delete(result.id)
    commit({ ...model, webTabs: ensureRow(result.id) })
  }
  return result
}

// `+` → New browser tab. 웹 pane 에서는 그 pane 에, Nabla pane(없는 pane 포함)에서는 Chat 옆 자리(Nabla 오른쪽 pane, 없으면 오른쪽으로 쪼갠다)에 놓는다
export async function openBrowserTab(fromPaneId) {
  const result = await createRow({})
  if (result?.id) setLayout(panesModel.openBrowserTab(model.layout, fromPaneId, result.id))
  flushDeferred()
  return result
}

// ⌘K 의 New browser tab(D660) — Nabla pane 에는 `+` 가 없으므로 첫 웹 칸은 여기서 연다. Chat 옆 자리에 빈 칸을 열고 그 주소 칸이 포커스를 받는다
export function openWebTabBesideChat() {
  return openBrowserTab(panesModel.nablaPane(model.layout)?.id || null)
}

// 주소를 쥔 새 칸 — 막힌 팝업의 Open · 바깥 전용 링크의 Open link. 그 알림이 뜬 칸 바로 뒤에 놓는다
export async function createWebTab(options = {}, where = {}) {
  const result = await createRow({ text: options.text })
  if (result?.id) {
    const pane = where.paneId ? panesModel.findPane(model.layout, where.paneId) : null
    const after = pane && where.afterTabId ? pane.tabs.indexOf(where.afterTabId) : -1
    setLayout(pane
      ? panesModel.addTab(model.layout, pane.id, result.id, after >= 0 ? { index: after + 1 } : {})
      : panesModel.placeWebTab(model.layout, result.id, { activate: true }))
  }
  flushDeferred()
  return result
}

export function activateTab(tabId) { setLayout(panesModel.activate(model.layout, tabId)) }
// Chat pane 을 초점 pane 으로 — 그 pane 은 Nabla 하나만 들어 대화는 늘 보이고(D660), 고르기는 초점만 옮긴다(레일의 Chat 다시 누르기 · 로고 · 앱 주소)
export function showNabla() { setLayout(panesModel.activate(model.layout, panesModel.NABLA)) }
export function focusPane(paneId) { setLayout(panesModel.focusPane(model.layout, paneId)) }
export const closeWebTab = (tabId) => browserCall('close', tabId)
export function closePane(paneId) {
  const pane = panesModel.findPane(model.layout, paneId)
  for (const id of pane ? pane.tabs : []) if (id !== panesModel.NABLA) browserCall('close', id)
}

// 셸의 칸 순서(탭 파일)를 화면의 순서(pane 들을 DOM 순서로 이은 것)에 맞춰 둔다 — 셸이 모르는 앱 칸은 순서에서 뺀다
function syncShellOrder(layout, tabId) {
  if (panesModel.isAppTab(tabId)) return
  const order = panesModel.panes(layout).flatMap((pane) => pane.tabs)
    .filter((id) => id !== panesModel.NABLA && !panesModel.isAppTab(id))
  const at = order.indexOf(tabId)
  if (at >= 0) browserCall('move', tabId, at)
}

// 화면이 쥔 칸(앱 칸 — 종류는 appTabs.js 에 붙는다)을 Chat 옆에 놓고 고른다. 셸에는 보내지 않는다
export function placeAppTab(tabId) {
  if (panesModel.isAppTab(tabId)) setLayout(panesModel.openBesideNabla(model.layout, tabId))
}

// 화면이 쥔 칸을 배치에서 뺀다 — 비는 pane 은 접힌다
export function dropAppTab(tabId) {
  if (panesModel.isAppTab(tabId)) setLayout(panesModel.removeTab(model.layout, tabId))
}

export function moveWebTab(tabId, paneId, index) {
  const layout = panesModel.moveTab(model.layout, tabId, paneId, index)
  if (layout === model.layout) return
  setLayout(layout)
  syncShellOrder(layout, tabId)
}

export function splitWebTab(paneId, tabId, side) {
  const layout = panesModel.splitWithTab(model.layout, paneId, tabId, side)
  if (layout === model.layout) return
  setLayout(layout)
  syncShellOrder(layout, tabId)
}

export function movePane(paneId, targetId, side) { setLayout(panesModel.movePane(model.layout, paneId, targetId, side)) }
export function mergePane(paneId, targetId) { setLayout(panesModel.mergePane(model.layout, paneId, targetId)) }
export function setSplitRatio(splitId, ratio) { setLayout(panesModel.setRatio(model.layout, splitId, ratio)) }

// ---- 주소 칸으로 포커스(셸의 Ctrl+L · Ctrl+T, 화면의 새 칸)

let addressRequest = null

// id 칸이 든 pane 의 주소 칸으로 — id 가 없으면 초점 pane 의 고른 웹 칸
export function requestAddressFocus(id) {
  const target = id || panesModel.findPane(model.layout, model.layout.focused)?.active
  if (!target || target === panesModel.NABLA) return
  addressRequest = target
  for (const listener of addressListeners) listener(target)
}

// 도구 줄이 자기 칸의 요청만 받는다. 이미 와 있던 요청(도구 줄이 그린 뒤에 마운트됐다)은 한 번 건넨다
export function onAddressFocus(tabId, callback) {
  const listener = (id) => { if (id === tabId) { addressRequest = null; callback() } }
  addressListeners.add(listener)
  if (addressRequest === tabId) listener(tabId)
  return () => addressListeners.delete(listener)
}

// ---- 보이는 칸들의 자리(views) — 셸은 이 목록에 든 칸만 보이고 나머지를 숨긴다

const viewports = new Map()          // 웹 칸 id → 뷰의 자리를 대신하는 요소
let viewsQueued = false
let lastViews = null
let lastRows = []                    // 셸에 마지막으로 보낸 뷰 자리표의 행 — 덮개가 뷰를 숨겨도 그대로다(행은 자리표이지 보임이 아니다)
let observer = null

function viewObserver() {
  if (!observer && typeof ResizeObserver !== 'undefined') observer = new ResizeObserver(() => scheduleViews())
  return observer
}

export function scheduleViews() {
  if (viewsQueued) return
  viewsQueued = true
  queueMicrotask(sendViews)
}

function sendViews() {
  viewsQueued = false
  const rows = []
  if (visible) {
    for (const [id, element] of viewports) {
      if (!element.isConnected) continue
      const { x, y, width, height } = element.getBoundingClientRect()
      rows.push({ id, x, y, width, height })
    }
  }
  lastRows = rows
  const key = JSON.stringify(rows)
  if (key === lastViews) return
  lastViews = key
  browserCall('views', rows)
}

// 이 사각형(창 좌표 — `{ left, top, right, bottom }`)이 셸에 보낸 뷰 자리표의 어느 행과 겹치는가. 네이티브 뷰는 HTML 위에 그려지므로 그 위에 놓일 레일 툴팁이
// 가려지는지 판정하는 데 쓴다(app-frame PRD §4.4). 보낸 자리표로 재므로 덮개가 걸려 뷰가 숨은 뒤에도 답이 같다 — 덮개가 걸린 툴팁이 깜박이지 않는다.
// 판이 열렸거나 웹 칸이 없거나 Chat 이 안 보이면 행이 없어 늘 거짓이다. 셸이 없는 웹의 칸은 HTML 안의 그림이라 툴팁을 가리지 않는다.
export function occludesWebView(rect) {
  if (!rect || !hasBrowserBridge()) return false
  return lastRows.some((r) => r.width > 0 && r.height > 0
    && rect.left < r.x + r.width && rect.right > r.x && rect.top < r.y + r.height && rect.bottom > r.y)
}

// pane 의 웹 칸 자리가 마운트될 때 부른다 — 돌려준 함수로 뺀다
export function registerViewport(tabId, element) {
  if (!tabId || !element) return () => {}
  viewports.set(tabId, element)
  viewObserver()?.observe(element)
  scheduleViews()
  return () => {
    if (viewports.get(tabId) === element) viewports.delete(tabId)
    viewObserver()?.unobserve(element)
    scheduleViews()
  }
}

// Chat 이 보이는가 — 아니면(다른 사이드바 탭 · Studio) 모든 뷰를 숨긴다. 페이지는 산 채로 있다
export function setBrowserVisible(next) {
  visible = next
  scheduleViews()
}

// ---- 알림 자리(Toast)

export function setBrowserToastHost(node) {
  if (toastHost === node) return
  toastHost = node
  for (const listener of toastListeners) listener()
}
export function useBrowserToastHost() {
  return useSyncExternalStore((listener) => { toastListeners.add(listener); return () => toastListeners.delete(listener) },
    () => toastHost, () => null)
}

export const SHOW_NABLA = 'nabla:browser:show-nabla'
export const REVEAL_WEB_TAB = 'nabla:browser:reveal'
export function showNablaChat() { window.dispatchEvent(new Event(SHOW_NABLA)) }
