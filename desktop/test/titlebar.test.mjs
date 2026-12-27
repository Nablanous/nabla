// 데스크톱 셸의 숨긴 제목 줄(titleBarStyle · titleBarOverlay)과 `window:theme` IPC(`window-theme.js`) 검증.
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
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-titlebar-'))
const ORIGIN = 'http://127.0.0.1:47219'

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

async function boot() {
  const home = fs.mkdtempSync(path.join(TMP, 'home-'))
  const root = path.join(home, 'data')
  fs.mkdirSync(root, { recursive: true })
  const state = { ipc: new Map(), url: 'about:blank', options: null, bgCalls: [], overlayCalls: [] }
  class Contents extends EventEmitter {
    getURL() { return state.url }
    isDestroyed() { return false }
    setWindowOpenHandler() {}
    getZoomLevel() { return 0 }
    send() {}
  }
  class FakeWindow extends EventEmitter {
    constructor(options) {
      super()
      state.options = options
      this.webContents = new Contents()
      state.window = this
    }
    async loadURL(url) { state.url = url }
    isDestroyed() { return false }
    isMinimized() { return false }
    show() {}
    hide() {}
    setProgressBar() {}
    setBackgroundColor(bg) { state.bgCalls.push(bg) }
    setTitleBarOverlay(overlay) { state.overlayCalls.push(overlay) }
  }
  const backend = {
    port: 47219, origin: ORIGIN, accessToken: () => 'token', waitPage: async () => null, waitReady: async () => ({ version: '0.4.0' }), onExit() {},
    isAlive: () => true, killTree: async () => null,
  }
  fakes = {
    electron: {
      app: Object.assign(new EventEmitter(), {
        isPackaged: false, userAgentFallback: 'Mozilla/5.0 Electron/43', whenReady: () => Promise.resolve(), commandLine: { appendSwitch() {} },
        requestSingleInstanceLock: () => true,
        setAppUserModelId() {},
        getName: () => 'Nabla Dev', getVersion: () => '0.4.0', setPath() {}, getPath: () => home,
        quit() {}, exit() {}, relaunch() {}, on() { return this },
      }),
      BrowserWindow: FakeWindow,
      Menu: { setApplicationMenu() {}, buildFromTemplate: () => ({ popup() {} }) },
      dialog: { showMessageBox: async () => ({ response: 0 }), showErrorBox() {} },
      ipcMain: { handle: (channel, fn) => state.ipc.set(channel, fn), on: (channel, fn) => state.ipc.set(channel, fn) },
      powerSaveBlocker: { start: () => 0, stop() {} },
      session: {
        defaultSession: {
          setPermissionRequestHandler() {},
          setPermissionCheckHandler() {},
          setUserAgent() {}, clearCache: async () => {}, resolveProxy: async () => 'DIRECT',
        },
      },
      shell: { openPath: async () => '' },
    },
    local: {
      './backend': { endProcess: async () => true, getJson: async () => ({ json: {} }), startBackend: () => backend },
      './layout': {
        identity: () => ({ flavor: 'dev', port: 47219, dataFolder: 'Nabla Dev', enginePort: 47223 }),
        appUserModelId: () => null,
        codeLayout: () => ({ python: 'python', appDir: TMP, dist: TMP, seed: TMP, engine: null, engineDigest: null, testSwitch: false }),
        dataRoot: () => root,
        browserProfile: () => path.join(home, 'browser'),
        engineHome: () => path.join(home, 'engine'),
        labsHome: () => path.join(home, 'labs'),
        useTestRoot: () => null,
      },
      './log': { createLogger: () => ({ info() {}, warn() {}, error() {} }) },
      './browser/tabs': { createBrowserTabs: () => ({ flush: async () => {}, hideAll() {}, openFromApp() {} }) },
      './updater': { createUpdater: () => ({ start() {}, takePending: () => null, isInstalling: () => false }) },
    },
  }
  for (const file of [MAIN, GLUE]) delete require.cache[file]
  require(MAIN)
  await until('the app document', () => state.url === `${ORIGIN}/#nabla-token=token`)
  state.url = `${ORIGIN}/`
  return state
}

test('desktop window hides the native titlebar and syncs theme overlay only for the app document', async () => {
  const state = await boot()
  assert.equal(state.options.backgroundColor, '#ffffff')                       // 첫 화면은 흰 바탕이다
  if (process.platform === 'win32') {
    assert.equal(state.options.titleBarStyle, 'hidden')
    assert.deepEqual(state.options.titleBarOverlay, { color: '#00000000', symbolColor: '#1d1d1f', height: 52 })
  } else if (process.platform === 'darwin') {
    assert.equal(state.options.titleBarStyle, 'hiddenInset')
    assert.deepEqual(state.options.trafficLightPosition, { x: 14, y: 12 })
  }

  // 판 정보는 보낸 쪽을 확인하지 않고 답한다 — 판 문자열 셋만 싣는다(제목 줄의 꼴은 preload 가 process 에서 읽는다)
  const infoEvent = {}
  state.ipc.get('desktop:info')(infoEvent)
  assert.deepEqual(Object.keys(infoEvent.returnValue), ['version', 'backendVersion', 'engineVersion'])

  const handler = state.ipc.get('window:theme')
  const appEvent = { sender: state.window.webContents, senderFrame: { parent: null, url: `${ORIGIN}/` } }
  const foreignEvent = { sender: state.window.webContents, senderFrame: { parent: null, url: 'https://evil.example/' } }
  const subFrameEvent = { sender: state.window.webContents, senderFrame: { parent: {}, url: `${ORIGIN}/` } }

  assert.equal(await handler(foreignEvent, { theme: 'light' }), false)
  assert.equal(await handler(subFrameEvent, { theme: 'light' }), false)
  assert.equal(await handler(appEvent, { theme: 'sepia' }), false)
  assert.equal(state.bgCalls.length, 0)

  assert.equal(await handler(appEvent, { theme: 'light' }), true)
  assert.equal(state.bgCalls.at(-1), '#ffffff')
  if (process.platform === 'win32') {
    assert.deepEqual(state.overlayCalls.at(-1), { color: '#00000000', symbolColor: '#1d1d1f', height: 52 })
  }

  assert.equal(await handler(appEvent, { theme: 'dark' }), true)
  assert.equal(state.bgCalls.at(-1), '#090909')
  if (process.platform === 'win32') {
    assert.deepEqual(state.overlayCalls.at(-1), { color: '#00000000', symbolColor: '#eef0f4', height: 52 })
  }
})
