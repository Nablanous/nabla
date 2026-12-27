// 셸의 기동 차례를 진짜 `main.js` 로 잰다 - 백엔드 기동 · 프록시 알아내기(D783) · 캐시 비우기는 창과 겹쳐 돌고, 앱 문서는 백엔드가 포트를 쥐고(D795) 캐시가 비워진 뒤에
// 한 번 싣고, 뜨기 전에 창을 닫아도 막 뜬 백엔드를 끝낸다. 컴파일 결과를 다시 쓰게 하는 스위치와 창 설정, 작은 창(D841)이 앱 창과 이어진 자리도 여기서 잰다. electron · 백엔드 · 로거 · 업데이터 · 웹 탭 모듈은 가짜다(`Module._load` 를 가로챈다 - 이 파일의 프로세스에만 걸린다).
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import Module, { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { after, test } from 'node:test'

const require = createRequire(import.meta.url)
const MAIN = require.resolve('../src/main.js')
const GLUE = require.resolve('../src/unsaved.js')
const { splashPage } = require('../src/splash.js')
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-main-boot-'))
const ORIGIN = 'http://127.0.0.1:47219'
const APP_DOCUMENT = `${ORIGIN}/#nabla-token=token`

let fakes = null
const realLoad = Module._load
Module._load = function patched(request, parent, ...rest) {
  if (fakes) {
    if (request === 'electron') return fakes.electron
    if (parent && parent.filename === MAIN && Object.hasOwn(fakes.local, request)) return fakes.local[request]
  }
  return realLoad.call(this, request, parent, ...rest)
}
after(() => {
  Module._load = realLoad
  fs.rmSync(TMP, { recursive: true, force: true })
})

const tick = () => new Promise((resolve) => setImmediate(resolve))
async function until(what, predicate, ms = 3000) {
  const end = Date.now() + ms
  while (Date.now() < end) {
    if (predicate()) return
    await tick()
  }
  assert.fail(`timed out waiting for ${what}`)
}
const settle = async () => { for (let i = 0; i < 8; i++) await tick() }
// 창이 서기까지의 차례 - 스위치는 ready 전에, 프록시 알아내기는 백엔드가 뜨는 동안에 있다
const STARTED = ['switch', 'ready', 'backend', 'proxy:http://127.0.0.1', 'clearCache']
// `Promise.withResolvers` 는 CI 의 node 20 에 없다
function deferred() {
  let resolve, reject
  const promise = new Promise((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}

// 가짜 셸 - 백엔드의 준비(`ready`)와 캐시 비우기(`cleared`)는 시험이 풀 때까지 끝나지 않는다. `early` 면 앱보다 먼저 여는 문(`holds`)도 그렇고, 아니면 그 문이 없다.
async function boot({ failWindow = false, rejectWaitOnStop = false, resolveProxy = async () => 'DIRECT', early = false, refuseFirst = false, quickKey = null } = {}) {
  const home = fs.mkdtempSync(path.join(TMP, 'home-'))
  if (quickKey) fs.writeFileSync(path.join(home, 'quick-window.json'), JSON.stringify({ shortcut: quickKey }))
  // `window` · `windowOptions` · `handlers` 는 처음 연 창(앱 창)의 것이다
  const state = { events: [], loads: [], asked: [], logged: [], switches: [], windows: [], window: null, windowOptions: null, handlers: {}, appHandlers: {}, keys: new Map(), tabs: [] }
  const ready = deferred()
  const cleared = deferred()
  const holds = deferred()
  if (!early) holds.resolve(null)
  class Contents extends EventEmitter {
    getURL() { return state.loads.at(-1) || 'about:blank' }
    isDestroyed() { return false }
    setWindowOpenHandler(fn) { this.openLink = fn }
    send() {}
  }
  class FakeWindow extends EventEmitter {
    constructor(options) {
      super()
      if (failWindow) throw new Error('window creation failed')
      this.options = options
      this.handlers = {}
      this.webContents = new Contents()
      state.windows.push(this)
      if (state.windows.length > 1) return
      state.windowOptions = options
      state.handlers = this.handlers
      state.window = this
      state.events.push('window')
    }
    on(event, fn) { this.handlers[event] = fn; return this }
    async loadURL(url) {
      state.loads.push(url)
      if (refuseFirst && state.loads.filter((seen) => seen === APP_DOCUMENT).length === 1 && url === APP_DOCUMENT) {
        throw Object.assign(new Error(`ERR_EMPTY_RESPONSE (-324) loading '${url}'`), { code: 'ERR_EMPTY_RESPONSE' })
      }
    }
    isDestroyed() { return this.destroyed === true }
    isMinimized() { return false }
    isVisible() { return this.shown === true }
    isFocused() { return this.focused === true }
    getBounds() { return { x: 0, y: 0, width: 440, height: 640 } }
    setBounds() {}
    show() { this.shown = true }
    focus() { for (const win of state.windows) win.focused = win === this }
    hide() { this.shown = false }
    destroy() { this.destroyed = true }
    setProgressBar() {}
  }
  const backend = {
    port: 47219, origin: ORIGIN, accessToken: () => 'token', waitPage: () => holds.promise, waitReady: () => ready.promise, onExit() {}, isAlive: () => true, killTree: async () => null,
    stop: async () => {
      state.events.push('stop')
      if (rejectWaitOnStop) ready.reject(Object.assign(new Error('backend exited before ready'), { exit: { code: 0 } }))
      return { code: 0 }
    },
  }
  fakes = {
    electron: {
      app: Object.assign(new EventEmitter(), {
        isPackaged: false, userAgentFallback: 'Mozilla/5.0 Electron/43', whenReady: () => { state.events.push('ready'); return Promise.resolve() },
        commandLine: { appendSwitch: (name, value) => { state.events.push('switch'); state.switches.push([name, value]) } },
        requestSingleInstanceLock: () => true, setAppUserModelId() {},
        getName: () => 'Nabla Dev', getVersion: () => '0.4.0', setPath() {}, getPath: () => home,
        quit: () => state.events.push('quit'), exit: (code) => state.events.push(`exit:${code}`), relaunch() {},
        on(event, fn) { state.appHandlers[event] = fn; return this },
      }),
      BrowserWindow: FakeWindow,
      Menu: { setApplicationMenu() {}, buildFromTemplate: () => ({ popup() {} }) },
      dialog: { showMessageBox: async (_win, box) => { state.asked.push(box.message); return { response: 2 } }, showErrorBox: () => state.events.push('errorBox') },
      ipcMain: { handle() {}, on() {} },
      globalShortcut: { register: (key, fn) => { state.keys.set(key, fn); return true }, unregister: (key) => state.keys.delete(key) },
      screen: {
        getCursorScreenPoint: () => ({ x: 0, y: 0 }),
        getDisplayNearestPoint: () => ({ id: 1, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
        getDisplayMatching: () => ({ id: 1 }),
      },
      powerSaveBlocker: { start: () => 0, stop() {} },
      session: {
        defaultSession: {
          setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, setUserAgent() {},
          resolveProxy: (url) => { state.events.push(`proxy:${url}`); return resolveProxy() },
          clearCache: () => { state.events.push('clearCache'); return cleared.promise },
        },
      },
      shell: { openPath: async () => '' },
    },
    local: {
      './backend': { endProcess: async () => true, getJson: async () => ({ json: {} }), startBackend: () => { state.events.push('backend'); return backend } },
      './layout': {
        identity: () => ({ flavor: 'dev', port: 47219, dataFolder: 'Nabla Dev', enginePort: 47223 }),
        appUserModelId: () => null,
        codeLayout: () => ({ python: 'python', appDir: TMP, dist: TMP, seed: TMP, engine: null, engineDigest: null, testSwitch: false }),
        dataRoot: () => path.join(home, 'data'),
        browserProfile: () => path.join(home, 'browser'),
        engineHome: () => path.join(home, 'engine'),
        labsHome: () => path.join(home, 'labs'),
        useTestRoot: () => null,
      },
      './log': { createLogger: () => {
        const note = (...args) => state.logged.push(args.map((arg) => (arg instanceof Error ? arg.stack : JSON.stringify(arg))).join(' '))
        return { info: note, warn: note, error: note }
      } },
      './browser/tabs': { createBrowserTabs: () => ({ flush: async () => {}, hideAll() {}, openFromApp: (url) => state.tabs.push(url) }) },
      './updater': { createUpdater: () => ({ start: () => state.events.push('updater'), takePending: () => null, isInstalling: () => false }) },
    },
  }
  for (const file of [MAIN, GLUE]) delete require.cache[file]
  require(MAIN)
  if (!failWindow) await until('the window', () => state.window !== null)
  else await until('the backend start', () => state.events.includes('backend'))
  state.ready = () => ready.resolve({ version: '0.4.0' })
  state.fails = () => ready.reject(Object.assign(new Error('backend exited (1) before it was ready'), { exit: { code: 1 } }))
  state.holds = () => holds.resolve({ starting: true, version: '0.4.0' })
  state.cleared = () => cleared.resolve()
  return state
}

test('the backend and the new-version cache clear start before the window, and only the splash shows while they run', async () => {
  const s = await boot()
  assert.deepEqual(s.events, [...STARTED, 'window'])
  assert.deepEqual(s.loads, [splashPage()])
  s.ready()
  s.cleared()
  await until('the app document', () => s.loads.includes(APP_DOCUMENT))
})

for (const [first, second] of [['ready', 'cleared'], ['cleared', 'ready']]) {
  test(`the app document waits for both when the ${first} step finishes first`, async () => {
    const s = await boot()
    s[first]()
    await settle()
    assert.deepEqual(s.loads, [splashPage()])
    s[second]()
    await until('the app document', () => s.loads.includes(APP_DOCUMENT))
  })
}

for (const [first, second] of [['holds', 'cleared'], ['cleared', 'holds']]) {
  test(`the app document comes while the backend still starts, and only once (${first} first)`, async () => {
    const s = await boot({ early: true })
    s[first]()
    await settle()
    assert.deepEqual(s.loads, [splashPage()])
    s[second]()
    await until('the app document', () => s.loads.includes(APP_DOCUMENT))
    assert.ok(!s.events.includes('updater'), 'the backend is not ready yet')
    s.ready()
    await until('the end of the start', () => s.events.includes('updater'))
    assert.deepEqual(s.loads, [splashPage(), APP_DOCUMENT])
  })
}

test('a document that could not be loaded early is loaded again when the backend is ready, and the log never carries its token', async () => {
  const s = await boot({ early: true, refuseFirst: true })
  s.holds()
  s.cleared()
  await until('the first try', () => s.loads.length === 2)
  s.ready()
  await until('the end of the start', () => s.events.includes('updater'))
  assert.deepEqual(s.loads, [splashPage(), APP_DOCUMENT, APP_DOCUMENT])
  assert.ok(s.logged.some((line) => line.includes('ERR_EMPTY_RESPONSE')) && !s.logged.some((line) => line.includes('nabla-token')))
})

test('a backend that fails after its document was shown takes the document away before the failure is told', async () => {
  const s = await boot({ early: true })
  s.holds()
  s.cleared()
  await until('the app document', () => s.loads.includes(APP_DOCUMENT))
  s.fails()
  await until('the question', () => s.asked.length > 0)
  assert.deepEqual(s.loads, [splashPage(), APP_DOCUMENT, splashPage(), splashPage('Nabla could not start its backend.')])
  await until('the quit', () => s.events.includes('quit'))
})

test('closing the window before the backend holds its port never loads the app document', async () => {
  const s = await boot({ early: true })
  s.handlers.close({ preventDefault() {} })
  await until('the quit', () => s.events.includes('quit'))
  s.holds()
  s.cleared()
  await settle()
  assert.deepEqual(s.loads, [splashPage()])
  s.ready()
})

// 저장된 컴파일 결과(D783) - 스위치가 없으면 모듈 파일은 저장된 결과를 쓰지 않고, 창 설정이 없으면 두 번째 창에서야 저장한다
test('the shell lets module scripts reuse stored compiled code and stores it from the first window', async () => {
  const s = await boot()
  assert.deepEqual(s.switches, [['enable-features', 'BackgroundResourceFetch:background-script-response-processor/false']])
  assert.equal(s.windowOptions.webPreferences.v8CacheOptions, 'bypassHeatCheck')
})

for (const [what, resolveProxy] of [
  ['fails', () => Promise.reject(new Error('no proxy service'))],
  ['never ends', () => new Promise(() => {})],
]) {
  test(`a proxy lookup that ${what} does not hold the app document`, async () => {
    const unhandled = []
    const onUnhandled = (reason) => unhandled.push(reason)
    process.on('unhandledRejection', onUnhandled)
    try {
      const s = await boot({ resolveProxy })
      s.ready()
      s.cleared()
      await until('the app document', () => s.loads.includes(APP_DOCUMENT))
      assert.deepEqual(unhandled, [])
    } finally {
      process.off('unhandledRejection', onUnhandled)
    }
  })
}

test('closing the window before the backend is ready stops that backend and never loads the app document', async () => {
  const s = await boot()
  s.handlers.close({ preventDefault() {} })
  await until('the quit', () => s.events.includes('quit'))
  s.appHandlers['before-quit']({ preventDefault() {} })
  await settle()
  assert.ok(!s.events.includes('stop'), 'there is nothing to stop until the backend is ready')
  s.ready()
  s.cleared()
  await until('the backend stop', () => s.events.includes('stop'))
  await settle()
  assert.deepEqual(s.loads, [splashPage()])
})

test('a window creation failure stops a still-starting backend immediately before showing the error box', async () => {
  // 실제 `backend.js` 처럼 stop 이 자식을 끝내며 `waitReady()` 를 거부해도 미처리 거부(unhandledRejection)가 남지 않는다
  const unhandled = []
  const onUnhandled = (reason) => unhandled.push(reason)
  process.on('unhandledRejection', onUnhandled)
  try {
    const s = await boot({ failWindow: true, rejectWaitOnStop: true })
    await until('the error exit', () => s.events.includes('exit:1'))
    await settle()
    assert.deepEqual(s.events, [...STARTED, 'stop', 'errorBox', 'exit:1'])
    assert.deepEqual(unhandled, [])
  } finally {
    process.off('unhandledRejection', onUnhandled)
  }
})

// 작은 창(D841) - 규칙은 `quick-window.test.mjs` 가 재고, 여기서는 진짜 본체에 이어진 자리만 본다
const QUICK_KEY = 'Control+Shift+Space'
async function bootWithQuickKey() {
  const s = await boot({ quickKey: QUICK_KEY })
  assert.equal(s.keys.size, 0, 'the key does nothing until the app document is up')
  s.ready()
  s.cleared()
  await until('the key', () => s.keys.has(QUICK_KEY))
  s.keys.get(QUICK_KEY)()
  return s
}

test('the quick window opens the app document with the isolation of the main window and its own bridge', async () => {
  const s = await bootWithQuickKey()
  assert.equal(s.windows.length, 2)
  const [main, quick] = s.windows
  assert.ok(s.loads.includes(`${ORIGIN}/?window=quick`))
  const { preload, ...shared } = quick.options.webPreferences
  assert.equal(path.basename(preload), 'quick-preload.js')
  for (const [name, value] of Object.entries(shared)) assert.equal(main.options.webPreferences[name], value, name)
  assert.deepEqual([shared.contextIsolation, shared.sandbox, shared.nodeIntegration], [true, true, false])
  assert.deepEqual([quick.shown, quick.focused], [true, true])
})

test('a link in the quick window opens as a web tab of the main window, which comes forward', async () => {
  const s = await bootWithQuickKey()
  const [main, quick] = s.windows
  assert.deepEqual(quick.webContents.openLink({ url: 'https://example.com/' }), { action: 'deny' })
  assert.deepEqual(s.tabs, ['https://example.com/'])
  assert.deepEqual([quick.shown, main.focused], [false, true])
})

test('the quick window never outlives the main window, and the key goes back when Nabla ends', async () => {
  const s = await bootWithQuickKey()
  s.handlers.closed()
  assert.equal(s.windows[1].destroyed, true)
  s.appHandlers['will-quit']()
  assert.equal(s.keys.size, 0)
})
