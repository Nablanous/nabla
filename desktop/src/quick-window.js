'use strict'
// 작은 창(D841) — 다른 앱을 쓰다가 단축키 하나로 부르는 두 번째 창이다. 화면은 앱 문서 그대로이고(`/?window=quick`) Chat 하나만 선다
// (`frontend/src/features/quick-window/QuickApp.jsx`). electron 을 import 하지 않고 받은 것만 써서 node 시험(`desktop/test/quick-window.test.mjs`)이 잰다.
//
// 단축키는 사람이 Settings › Shortcuts 에서 고른 때만 건다(처음은 꺼짐) - 다른 앱이 쓰던 키를 말없이 가져오지 않는다. 고른 키와 창의 자리는 userData 의
// `quick-window.json` 에 둔다. 다른 앱이 이미 쥔 키면 걸리지 않고, 화면이 그렇게 말한다(`taken`).
//
// 키를 누를 때마다: 숨어 있으면 띄운다 · 떠 있는데 다른 앱을 쓰는 중이면 앞으로 가져온다 · 이 창을 쓰는 중이면 화면에 알린다(`quick:key` - 듣기 시작, 한 번 더
// 누르면 보내기, 말할 수 없으면 창을 숨긴다. 무엇을 할지는 화면이 정한다). 창을 닫아도 숨기기만 하므로 에이전트의 일은 이어지고, 다음에는 곧바로 뜬다.
//
// 두 화면은 이 창을 거쳐서만 이야기한다. 작은 창이 보낼 수 있는 것은 숨기기(`quick:hide`)와 본 창에서 열어 달라는 부탁(`quick:open` - 대화 하나나 자리 하나)
// 둘이고, 부탁의 내용은 본 창의 화면이 제 닫힌 목록에 대어 읽는다. 보낸 쪽은 그 창의 최상위 앱 문서여야 한다.
const fs = require('node:fs')
const path = require('node:path')

const CHANNELS = Object.freeze({
  get: 'quick-window:get', set: 'quick-window:set', opened: 'quick-window:open',      // 본 창(Settings · App)
  hide: 'quick:hide', open: 'quick:open', shown: 'quick:shown', key: 'quick:key',     // 작은 창
})
const SIZE = Object.freeze({ width: 440, height: 640 })
const MIN_SIZE = Object.freeze({ width: 360, height: 420 })
const EDGE = 16
/** 앱 문서가 뜬 뒤 이만큼 지나 미리 만든다 - 처음 누를 때도 바로 뜨고, 앱이 뜨는 일과 겹치지 않는다 */
const WARM_MS = 5_000
/** 부탁 하나의 길이 상한 - 대화 하나나 자리 하나라 늘 짧다 */
const MAX_REQUEST = 4_096

/** 고를 수 있는 키 - `value` 는 Electron 이 읽는 이름, `label` 은 화면의 글이다 */
function shortcutChoices(platform) {
  if (platform === 'darwin') {
    return [
      { value: 'Command+Shift+Space', label: '⌘⇧Space' },
      { value: 'Control+Shift+Space', label: '⌃⇧Space' },
      { value: 'Alt+Space', label: '⌥Space' },
    ]
  }
  return ['Control+Shift+Space', 'Control+Alt+Space', 'Alt+Shift+Space', 'Alt+Space'].map((value) => ({ value, label: value.replace('Control', 'Ctrl') }))
}

const isBounds = (b) => Boolean(b) && ['x', 'y', 'width', 'height'].every((key) => Number.isFinite(b[key]))
const between = (value, min, max) => Math.round(Math.min(Math.max(value, min), Math.max(min, max)))

/** 창이 설 자리 - 지금 쓰는 화면(`area`)의 안이다. 사람이 옮겨 둔 자리(`saved`)는 그 화면에서만 그대로 쓰고, 없으면 오른쪽 아래다 */
function placeIn(area, saved, sameDisplay) {
  const width = between(saved ? saved.width : SIZE.width, Math.min(MIN_SIZE.width, area.width), area.width)
  const height = between(saved ? saved.height : SIZE.height, Math.min(MIN_SIZE.height, area.height), area.height)
  const right = area.x + area.width - width
  const bottom = area.y + area.height - height
  return {
    x: saved && sameDisplay ? between(saved.x, area.x, right) : Math.max(area.x, right - EDGE),
    y: saved && sameDisplay ? between(saved.y, area.y, bottom) : Math.max(area.y, bottom - EDGE),
    width,
    height,
  }
}

/** 화면이 보낸 부탁을 평범한 자료로 거른다 - `{threadId}` · `{place}` · 빈 것(창만 연다). 그 밖의 꼴과 긴 것은 빈 것이다 */
function readRequest(payload) {
  let text
  try {
    text = JSON.stringify(payload === undefined ? null : payload)
  } catch {
    return {}
  }
  if (typeof text !== 'string' || text.length > MAX_REQUEST) return {}
  const request = JSON.parse(text)
  if (request && typeof request.threadId === 'string') return { threadId: request.threadId }
  if (request && request.place && typeof request.place === 'object' && !Array.isArray(request.place)) return { place: request.place }
  return {}
}

// `openWindow(options)` 는 앱 창과 같은 문(링크 · 이동 · 메뉴 · 키)을 단 BrowserWindow 를 돌려준다. `canOpen()` 은 백엔드가 떠 있고 끝내는 중이 아닌가,
// `openMain(request)` 는 본 창을 앞으로 가져와 부탁을 넘긴다.
function createQuickWindow({ ipcMain, globalShortcut, screen, file, platform, log, isMainSender, isAppDocument, openWindow, getUrl, canOpen, isLeaving, openMain,
  now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout }) {
  const choices = shortcutChoices(platform)
  let win = null
  let background = null
  let hiddenAt = null
  /** 사람이 창을 끌어다 둔 자리. 에이전트가 앱에서 누를 곳을 가려 엔진이 비켜 세운 자리(`windowHandProgram.ts` 의 show)는 사람이 고른 것이 아니라 들지 않는다 */
  let chosen = null
  /** 우리가 준 크기. 화면 배율이 있으면 창이 말하는 크기는 올림이라, 그것을 적으면 옮길 때마다 1px 씩 자란다 */
  let size = SIZE
  let warming = null
  let registered = null        // 지금 운영체제에 건 키
  let disposed = false
  let settings = readSettings()

  function readSettings() {
    try {
      const saved = JSON.parse(fs.readFileSync(file, 'utf8'))
      return {
        shortcut: choices.some((c) => c.value === saved.shortcut) ? saved.shortcut : null,
        bounds: isBounds(saved.bounds) ? saved.bounds : null,
      }
    } catch (err) {
      if (err.code !== 'ENOENT') log.warn('could not read the quick window setting; it stays off', String(err && err.message))
      return { shortcut: null, bounds: null }
    }
  }

  function writeSettings(next) {
    const temporary = `${file}.tmp`
    fs.mkdirSync(path.dirname(file), { recursive: true })
    try {
      fs.writeFileSync(temporary, JSON.stringify(next) + '\n', 'utf8')
      fs.renameSync(temporary, file)
    } finally {
      fs.rmSync(temporary, { force: true })
    }
    settings = next
  }

  const alive = () => win !== null && !win.isDestroyed()
  const send = (channel, payload) => { if (alive() && !win.webContents.isDestroyed()) win.webContents.send(channel, payload) }
  const state = () => ({ shortcut: settings.shortcut, choices, taken: settings.shortcut !== null && registered !== settings.shortcut })

  function release() {
    if (registered !== null) globalShortcut.unregister(registered)
    registered = null
  }

  // 고른 키를 운영체제에 건다. 다른 앱이 쥔 키면 거짓이다
  function register(shortcut) {
    if (registered === shortcut) return true
    let ok = false
    try {
      ok = globalShortcut.register(shortcut, press)
    } catch (err) {
      log.warn('could not register the quick window key', String(err && err.message))
    }
    if (!ok) return false
    release()
    registered = shortcut
    return true
  }

  function setShortcut(value) {
    if (value !== null && !choices.some((c) => c.value === value)) throw new TypeError('unknown shortcut')
    if (disposed || value === settings.shortcut) return state()
    const before = registered
    // 걸리지 않는 키는 고르지 못한다 - 앞의 키를 그대로 쓴다
    if (value !== null && !register(value)) return { ...state(), refused: value }
    try {
      writeSettings({ ...settings, shortcut: value })
    } catch (err) {
      // 적지 못하면 바꾸지 않은 것이다 - 운영체제에 건 키도 되돌린다
      if (before === null) release()
      else register(before)
      throw err
    }
    if (value === null) {
      release()
      destroy()
    } else {
      warm()
    }
    return state()
  }

  function rememberPlace() {
    const bounds = chosen
    chosen = null
    if (bounds === null) return
    if (settings.bounds && Object.keys(bounds).every((key) => bounds[key] === settings.bounds[key])) return
    try {
      writeSettings({ ...settings, bounds })
    } catch (err) {
      log.warn('could not save where the quick window was', String(err && err.message))
    }
  }

  function hide() {
    if (!alive() || !win.isVisible()) return
    rememberPlace()
    hiddenAt = now()
    win.hide()
  }

  function show() {
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint())
    const { bounds } = settings
    const place = placeIn(display.workArea, bounds, bounds !== null && screen.getDisplayMatching(bounds).id === display.id)
    size = { width: place.width, height: place.height }
    win.setBounds(place)
    win.show()
    win.focus()
    send(CHANNELS.shown, { awayMs: hiddenAt === null ? 0 : Math.max(0, now() - hiddenAt) })
  }

  function press() {
    if (disposed || !canOpen()) return
    ensure()
    if (!win.isVisible()) show()
    else if (!win.isFocused()) win.focus()
    else send(CHANNELS.key)
  }

  function ensure() {
    if (alive()) return
    const opened = openWindow({
      ...SIZE,
      minWidth: MIN_SIZE.width,
      minHeight: MIN_SIZE.height,
      ...(background ? { backgroundColor: background } : {}),
      show: false,
      frame: false,
      alwaysOnTop: true,
      skipTaskbar: true,
      minimizable: false,
      maximizable: false,
      fullscreenable: false,
    })
    win = opened
    opened.on('close', (event) => {
      if (isLeaving()) return
      event.preventDefault()
      hide()
    })
    opened.on('closed', () => { if (win === opened) win = null })
    opened.on('moved', () => {
      const { x, y } = opened.getBounds()
      chosen = { x, y, ...size }
    })
    opened.on('resized', () => {
      chosen = opened.getBounds()
      size = { width: chosen.width, height: chosen.height }
    })
    // 이 화면에는 저장하지 않은 일을 묻는 길이 없다 - 막아 두면 끝내기가 멈춘다. 쓰던 글은 Chat 이 적어 둔다
    opened.webContents.on('will-prevent-unload', (event) => event.preventDefault())
    // 무너졌거나 뜨지 못한 화면은 버린다 - 다음에 누를 때 새로 만든다
    const discard = () => setTimer(() => { if (!opened.isDestroyed()) opened.destroy() }, 0)
    opened.webContents.on('render-process-gone', discard)
    opened.loadURL(getUrl()).catch((err) => {
      // 화면이 제 손으로 다시 여는 것은 실패가 아니다
      if (err && err.code === 'ERR_ABORTED') return
      log.warn('the quick window did not load', String(err && err.message))
      discard()
    })
  }

  // 키를 고른 사람의 창만 미리 만들어 숨겨 둔다
  function warm() {
    if (disposed || warming !== null || alive() || registered === null) return
    warming = setTimer(() => {
      warming = null
      if (!disposed && registered !== null && canOpen()) ensure()
    }, WARM_MS)
  }

  function destroy() {
    if (warming !== null) clearTimer(warming)
    warming = null
    if (!alive()) return
    if (win.isVisible()) rememberPlace()
    win.destroy()
    win = null
  }

  /** 앱 문서가 떴다 - 고른 키를 건다(다른 앱이 쥐고 있으면 Settings 가 말하고, 거기서 다시 볼 때 또 걸어 본다) */
  function start() {
    if (settings.shortcut !== null && !register(settings.shortcut)) log.info('another app holds the quick window key', settings.shortcut)
    warm()
  }

  /** 화면의 바탕색 - 크기를 바꿀 때 가장자리에 비치는 색이다 */
  function setBackground(color) {
    background = color
    if (alive()) win.setBackgroundColor(color)
  }

  function dispose() {
    disposed = true
    release()
    destroy()
  }

  const isQuickSender = (event) => {
    const frame = event && event.senderFrame
    return Boolean(alive() && event.sender === win.webContents && frame && frame.parent === null && isAppDocument(frame.url))
  }
  const guard = (allowed, fn) => (event, payload) => {
    if (!allowed(event)) throw new Error('not allowed')
    return fn(payload)
  }
  ipcMain.handle(CHANNELS.get, guard(isMainSender, () => {
    if (!disposed && settings.shortcut !== null && register(settings.shortcut)) warm()
    return state()
  }))
  ipcMain.handle(CHANNELS.set, guard(isMainSender, (payload) => setShortcut(payload ? payload.shortcut : undefined)))
  ipcMain.handle(CHANNELS.hide, guard(isQuickSender, () => { hide() }))
  ipcMain.handle(CHANNELS.open, guard(isQuickSender, (payload) => {
    hide()
    openMain(CHANNELS.opened, readRequest(payload))
  }))

  return { start, hide, setBackground, dispose, destroy }
}

module.exports = { CHANNELS, MIN_SIZE, SIZE, WARM_MS, createQuickWindow, placeIn, readRequest, shortcutChoices }
