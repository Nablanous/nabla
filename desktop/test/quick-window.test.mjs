// 작은 창(D841) - 단축키로 부르는 두 번째 창의 규칙을 가짜 창 · 가짜 단축키로 잰다. electron 없이 돈다.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { after, test } from 'node:test'

const require = createRequire(import.meta.url)
const { CHANNELS, MIN_SIZE, SIZE, WARM_MS, createQuickWindow, placeIn, readRequest, shortcutChoices } = require('../src/quick-window.js')

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-quick-window-'))
after(() => fs.rmSync(TMP, { recursive: true, force: true }))

const URL = 'http://127.0.0.1:47219/?window=quick'
const KEY = 'Control+Shift+Space'
const OTHER = 'Alt+Space'
const LEFT = { id: 1, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }
const RIGHT = { id: 2, workArea: { x: 1920, y: 0, width: 1280, height: 680 } }

class FakeWindow extends EventEmitter {
  constructor(options, load) {
    super()
    this.options = options
    this.sent = []
    this.shown = false
    this.focused = false
    this.dead = false
    this.bounds = { x: 0, y: 0, width: options.width, height: options.height }
    this.webContents = Object.assign(new EventEmitter(), {
      isDestroyed: () => this.dead,
      send: (channel, payload) => this.sent.push([channel, payload]),
    })
    this.load = load
  }
  loadURL(url) { this.url = url; return this.load() }
  isDestroyed() { return this.dead }
  isVisible() { return this.shown }
  isFocused() { return this.focused }
  getBounds() { return { ...this.bounds } }
  setBounds(bounds) { this.bounds = { ...bounds } }
  setBackgroundColor(color) { this.background = color }
  show() { this.shown = true }
  focus() { this.focused = true }
  hide() { this.shown = false; this.focused = false }
  destroy() { this.dead = true; this.shown = false; this.emit('closed') }
}

function shell({ saved, taken = [], load = async () => {}, file = path.join(fs.mkdtempSync(path.join(TMP, 'home-')), 'quick-window.json') } = {}) {
  if (saved !== undefined) fs.writeFileSync(file, typeof saved === 'string' ? saved : JSON.stringify(saved))
  const s = {
    file, windows: [], keys: new Map(), taken: new Set(taken), ipc: {}, opened: [], warnings: [], timers: [], clock: 0, canOpen: true, leaving: false, cursor: LEFT,
    get win() { return s.windows.at(-1) },
    saved: () => JSON.parse(fs.readFileSync(file, 'utf8')),
    // 운영체제가 단축키를 전하는 자리
    press: (key = KEY) => s.keys.get(key)(),
    run: (ms = WARM_MS) => { for (const timer of s.timers.splice(0)) if (timer.ms <= ms) timer.fn(); else s.timers.push(timer) },
    main: (channel, payload) => s.ipc[channel]({ sender: 'main' }, payload),
    quick: (channel, payload, frame = { parent: null, url: URL }) => s.ipc[channel]({ sender: s.win && s.win.webContents, senderFrame: frame }, payload),
  }
  s.controller = createQuickWindow({
    ipcMain: { handle: (channel, fn) => { s.ipc[channel] = fn } },
    globalShortcut: {
      register: (key, fn) => { if (s.taken.has(key)) return false; s.keys.set(key, fn); return true },
      unregister: (key) => s.keys.delete(key),
    },
    screen: {
      getCursorScreenPoint: () => ({ x: 0, y: 0 }),
      getDisplayNearestPoint: () => s.cursor,
      getDisplayMatching: (bounds) => (bounds.x >= RIGHT.workArea.x ? RIGHT : LEFT),
    },
    file,
    platform: 'win32',
    log: { info() {}, warn: (...args) => s.warnings.push(args.join(' ')) },
    isMainSender: (event) => event.sender === 'main',
    isAppDocument: (url) => url === URL,
    openWindow: (options) => { const win = new FakeWindow(options, load); s.windows.push(win); return win },
    getUrl: () => URL,
    canOpen: () => s.canOpen,
    isLeaving: () => s.leaving,
    openMain: (channel, request) => s.opened.push([channel, request]),
    now: () => s.clock,
    setTimer: (fn, ms) => { const timer = { fn, ms }; s.timers.push(timer); return timer },
    clearTimer: (timer) => { s.timers = s.timers.filter((t) => t !== timer) },
  })
  return s
}

test('it is off until a person picks a key: no key is taken and no window is made', () => {
  const s = shell()
  s.controller.start()
  s.run()
  assert.equal(s.keys.size, 0)
  assert.equal(s.windows.length, 0)
  assert.deepEqual(s.main(CHANNELS.get), { shortcut: null, choices: shortcutChoices('win32'), taken: false })
  assert.equal(fs.existsSync(s.file), false)
})

test('a picked key is saved and taken, and the window is made ready out of sight', () => {
  const s = shell()
  assert.deepEqual(s.main(CHANNELS.set, { shortcut: KEY }), { shortcut: KEY, choices: shortcutChoices('win32'), taken: false })
  assert.deepEqual([...s.keys.keys()], [KEY])
  assert.equal(s.saved().shortcut, KEY)
  assert.equal(s.windows.length, 0)
  s.run()
  assert.equal(s.win.url, URL)
  assert.equal(s.win.shown, false)
  const { show, frame, alwaysOnTop, skipTaskbar } = s.win.options
  assert.deepEqual({ show, frame, alwaysOnTop, skipTaskbar }, { show: false, frame: false, alwaysOnTop: true, skipTaskbar: true })
})

test('the key shows the window, brings it back to the front, and then belongs to the page', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.run()
  s.press()
  assert.equal(s.windows.length, 1)
  assert.deepEqual([s.win.shown, s.win.focused], [true, true])
  assert.deepEqual(s.win.sent, [[CHANNELS.shown, { awayMs: 0 }]])
  // 다른 앱을 쓰는 중이다 - 앞으로 가져오기만 한다
  s.win.focused = false
  s.press()
  assert.equal(s.win.focused, true)
  assert.equal(s.win.sent.length, 1)
  s.press()
  assert.deepEqual(s.win.sent.at(-1), [CHANNELS.key, undefined])
  assert.equal(s.win.shown, true)
})

test('a press before the window was made makes it at once', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  assert.deepEqual([s.windows.length, s.win.shown], [1, true])
  s.run()
  assert.equal(s.windows.length, 1)
})

test('the page is told how long the window was away', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  s.clock = 1_000
  s.quick(CHANNELS.hide)
  assert.equal(s.win.shown, false)
  s.clock = 61_000
  s.press()
  assert.deepEqual(s.win.sent.at(-1), [CHANNELS.shown, { awayMs: 60_000 }])
})

test('closing hides it, so the work in it goes on; when Nabla ends it closes', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  let prevented = false
  s.win.emit('close', { preventDefault: () => { prevented = true } })
  assert.deepEqual([prevented, s.win.shown, s.win.dead], [true, false, false])
  s.leaving = true
  prevented = false
  s.win.emit('close', { preventDefault: () => { prevented = true } })
  assert.equal(prevented, false)
})

test('the page may not hold the window open when Nabla ends', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  let left = false
  s.win.webContents.emit('will-prevent-unload', { preventDefault: () => { left = true } })
  assert.equal(left, true)
})

test('nothing opens while the backend is away or Nabla is ending', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.canOpen = false
  s.run()
  s.press()
  assert.equal(s.windows.length, 0)
})

test('a key another app holds is refused and the one before stays', () => {
  const s = shell({ saved: { shortcut: KEY }, taken: [OTHER] })
  s.controller.start()
  const answer = s.main(CHANNELS.set, { shortcut: OTHER })
  assert.deepEqual([answer.shortcut, answer.refused, answer.taken], [KEY, OTHER, false])
  assert.deepEqual([...s.keys.keys()], [KEY])
  assert.equal(s.saved().shortcut, KEY)
})

test('changing the key gives the old one back', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.main(CHANNELS.set, { shortcut: OTHER })
  assert.deepEqual([...s.keys.keys()], [OTHER])
  assert.equal(s.saved().shortcut, OTHER)
})

test('a saved key that another app took meanwhile is told, and taken again once it is free', () => {
  const s = shell({ saved: { shortcut: KEY }, taken: [KEY] })
  s.controller.start()
  s.run()
  assert.equal(s.windows.length, 0)
  assert.deepEqual([s.main(CHANNELS.get).shortcut, s.main(CHANNELS.get).taken], [KEY, true])
  s.taken.clear()
  assert.equal(s.main(CHANNELS.get).taken, false)
  s.run()
  assert.equal(s.windows.length, 1)
})

test('switching it off gives the key back and ends the window', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.run()
  const { win } = s
  assert.equal(s.main(CHANNELS.set, { shortcut: null }).shortcut, null)
  assert.deepEqual([s.keys.size, win.dead, s.saved().shortcut], [0, true, null])
})

test('a key the shell does not know is not taken', () => {
  const s = shell()
  assert.throws(() => s.main(CHANNELS.set, { shortcut: 'Control+C' }), TypeError)
  assert.throws(() => s.main(CHANNELS.set, undefined), TypeError)
  assert.equal(s.keys.size, 0)
})

test('a choice that could not be saved is not made', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  // 적을 자리에 폴더가 서 있다
  fs.rmSync(s.file)
  fs.mkdirSync(s.file)
  assert.throws(() => s.main(CHANNELS.set, { shortcut: OTHER }))
  assert.deepEqual([...s.keys.keys()], [KEY])
  assert.equal(s.main(CHANNELS.get).shortcut, KEY)
})

test('an unreadable setting leaves it off', () => {
  for (const saved of ['{', 'null', JSON.stringify({ shortcut: 'Control+C', bounds: 'x' })]) {
    const s = shell({ saved })
    s.controller.start()
    assert.equal(s.main(CHANNELS.get).shortcut, null)
    assert.equal(s.keys.size, 0)
  }
})

test('it opens at the bottom right of the screen in use, and where it was left on that screen', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  assert.deepEqual(s.win.bounds, { x: 1920 - SIZE.width - 16, y: 1040 - SIZE.height - 16, ...SIZE })
  s.win.bounds = { x: 100, y: 50, width: 500, height: 700 }
  s.win.emit('resized')
  // 에이전트가 가린 앱을 누르려고 비켜 세운 자리는 적지 않는다
  s.win.bounds = { x: 900, y: 50, width: 500, height: 700 }
  s.quick(CHANNELS.hide)
  assert.deepEqual(s.saved().bounds, { x: 100, y: 50, width: 500, height: 700 })
  s.press()
  assert.deepEqual(s.win.bounds, { x: 100, y: 50, width: 500, height: 700 })
  s.quick(CHANNELS.hide)
  // 다른 화면을 쓰는 중이다 - 그 화면의 오른쪽 아래에 맞는 크기로 선다
  s.cursor = RIGHT
  s.press()
  assert.deepEqual(s.win.bounds, { x: 1920 + 1280 - 500 - 16, y: 0, width: 500, height: 680 })
})

test('a window that is only moved keeps its size, though a scaled screen reports it a pixel larger', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  for (const x of [100, 200]) {
    s.press()
    s.win.bounds = { x, y: 50, width: s.win.bounds.width + 1, height: s.win.bounds.height + 1 }
    s.win.emit('moved')
    s.quick(CHANNELS.hide)
    assert.deepEqual(s.saved().bounds, { x, y: 50, ...SIZE })
  }
})

test('a place that no longer fits is moved inside the screen', () => {
  const area = { x: 0, y: 0, width: 800, height: 600 }
  assert.deepEqual(placeIn(area, { x: 700, y: -40, width: 440, height: 640 }, true), { x: 360, y: 0, width: 440, height: 600 })
  assert.deepEqual(placeIn(area, { x: 10, y: 10, width: 100, height: 100 }, true), { x: 10, y: 10, ...MIN_SIZE })
  assert.deepEqual(placeIn({ x: 0, y: 0, width: 300, height: 300 }, null, false), { x: 0, y: 0, width: 300, height: 300 })
})

test('a page that broke or did not load is dropped, and the next press makes a new one', async () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  s.win.webContents.emit('render-process-gone')
  s.run()
  assert.equal(s.win.dead, true)
  s.press()
  assert.deepEqual([s.windows.length, s.win.shown], [2, true])

  let failure = new Error('ERR_CONNECTION_REFUSED')
  const broken = shell({ saved: { shortcut: KEY }, load: async () => { throw failure } })
  broken.controller.start()
  broken.press()
  await Promise.resolve().then(() => {})
  broken.run()
  assert.deepEqual([broken.win.dead, broken.warnings.length], [true, 1])

  // 화면이 스스로 다시 여는 것은 실패가 아니다
  failure = Object.assign(new Error('ERR_ABORTED'), { code: 'ERR_ABORTED' })
  broken.press()
  await Promise.resolve().then(() => {})
  broken.run()
  assert.deepEqual([broken.win.dead, broken.warnings.length], [false, 1])
})

test('opening something in Nabla hands the main window plain data and steps aside', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  s.quick(CHANNELS.open, { threadId: 'thread-1', more: 'x' })
  assert.equal(s.win.shown, false)
  assert.deepEqual(s.opened, [[CHANNELS.opened, { threadId: 'thread-1' }]])
  const place = { section: 'settings', tab: 'browser' }
  assert.deepEqual(readRequest({ place }), { place })
  for (const odd of [undefined, null, 'x', 7, [], { place: 'x' }, { place: ['x'] }, { threadId: 7 }, { threadId: 'x'.repeat(5_000) }]) assert.deepEqual(readRequest(odd), {})
})

test('each window reaches only its own calls', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.press()
  for (const channel of [CHANNELS.hide, CHANNELS.open]) {
    assert.throws(() => s.main(channel), /not allowed/)
    // 하위 프레임과 앱 문서 밖의 주소는 그 창에 있어도 받지 않는다
    assert.throws(() => s.quick(channel, {}, { parent: {}, url: URL }), /not allowed/)
    assert.throws(() => s.quick(channel, {}, { parent: null, url: 'https://example.com/' }), /not allowed/)
    assert.throws(() => s.quick(channel, {}, null), /not allowed/)
  }
  for (const channel of [CHANNELS.get, CHANNELS.set]) assert.throws(() => s.quick(channel, { shortcut: OTHER }), /not allowed/)
  assert.equal(s.win.shown, true)
})

test('it follows the theme, also when it is made later', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.setBackground('#090909')
  s.controller.start()
  s.press()
  assert.equal(s.win.options.backgroundColor, '#090909')
  s.controller.setBackground('#ffffff')
  assert.equal(s.win.background, '#ffffff')
})

test('when Nabla ends the key is given back and nothing is made any more', () => {
  const s = shell({ saved: { shortcut: KEY } })
  s.controller.start()
  s.controller.dispose()
  s.run()
  assert.deepEqual([s.keys.size, s.windows.length], [0, 0])
  assert.equal(s.main(CHANNELS.get).shortcut, KEY)
  assert.equal(s.keys.size, 0)
})
