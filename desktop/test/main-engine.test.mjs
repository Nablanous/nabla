// 셸의 채팅 엔진 접착(D659)을 진짜 `main.js` 로 잰다 — electron · 백엔드 · 로거 · 업데이터 · 웹 탭 모듈은 가짜이고(`Module._load` 를 가로채 main.js 가 부르는
// 이름만 바꾼다 - 이 파일의 프로세스에만 걸린다), `engine.js` · `navigation.js` · `permissions.js` · `env.js` 는 진짜다. 소스 글만 보는 거버넌스 시험이 못 보는
// 접착을 잰다: 앱 창의 이동 처리기 · 권한이 엔진 출처를 어떻게 다루는가, 감독이 쓴 `engine.json` 을 언제 새로 읽는가.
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
const realLayout = require('../src/layout.js')
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-main-engine-'))
const ORIGIN = 'http://127.0.0.1:47219'
const ENGINE = 'http://127.0.0.1:47223'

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

// 가짜 셸 한 벌 + 진짜 main.js. 데이터 뿌리는 임시 폴더라 감독 대신 `engine.json` 을 써 볼 수 있다. layer 는 엔진 층(없으면 null), packaged 는
// 설치본인가, scratch 는 격리 손잡이(`layout.useTestRoot`)가 돌려줄 값이다.
async function boot({ layer = null, packaged = false, testSwitch = false, scratch = null, appId = undefined } = {}) {
  const home = fs.mkdtempSync(path.join(TMP, 'home-'))
  const root = path.join(home, 'data')
  fs.mkdirSync(root, { recursive: true })
  const state = { opened: [], handlers: {}, ipc: new Map(), permission: {}, url: 'about:blank', logs: [], starts: [], paths: [], knob: [], ended: [] }
  class Contents extends EventEmitter {
    getURL() { return state.url }
    isDestroyed() { return false }
    setWindowOpenHandler(fn) { state.openHandler = fn }
    getZoomLevel() { return 0 }
    send() {}
  }
  class FakeWindow extends EventEmitter {
    constructor() {
      super()
      this.webContents = new Contents()
      state.window = this
    }
    on(event, fn) { state.handlers[event] = fn; return this }
    async loadURL(url) { state.url = url }
    isDestroyed() { return false }
    isMinimized() { return false }
    show() {}
    hide() {}
    setProgressBar() {}
  }
  const backend = {
    port: 47219, origin: ORIGIN, accessToken: () => 'token', waitPage: async () => null, waitReady: async () => ({ version: '0.3.0' }), onExit() {},
    isAlive: () => true, killTree: async () => null,
    restStart: async (seconds) => ({ status: 200, json: { state: 'rested', seconds } }),
    restStatus: async () => ({ status: 200, json: { state: 'rested' } }),
    restCancel: async () => ({ status: 200, json: { state: 'off' } }),
  }
  fakes = {
    electron: {
      app: Object.assign(new EventEmitter(), {
        isPackaged: packaged, userAgentFallback: 'Mozilla/5.0 Electron/43', whenReady: () => Promise.resolve(), commandLine: { appendSwitch() {} },
        requestSingleInstanceLock: () => { state.paths.push('lock'); return true },
        setAppUserModelId: (value) => state.paths.push(['aumid', value]),
        getName: () => 'Nabla Dev', getVersion: () => '0.3.0', setPath: (name, value) => state.paths.push([name, value]), getPath: () => home,
        quit() {}, exit() {}, relaunch() {}, on() { return this },
      }),
      BrowserWindow: FakeWindow,
      Menu: { setApplicationMenu() {}, buildFromTemplate: () => ({ popup() {} }) },
      dialog: { showMessageBox: async () => ({ response: 0 }), showErrorBox() {} },
      ipcMain: { handle: (channel, fn) => state.ipc.set(channel, fn), on: (channel, fn) => state.ipc.set(channel, fn) },
      powerSaveBlocker: { start: () => 0, stop() {} },
      session: {
        defaultSession: {
          setPermissionRequestHandler: (fn) => { state.permission.request = fn },
          setPermissionCheckHandler: (fn) => { state.permission.check = fn },
          setUserAgent() {}, clearCache: async () => {}, resolveProxy: async () => 'DIRECT',
        },
      },
      shell: { openPath: async () => '' },
    },
    local: {
      './backend': { endProcess: async () => true, getJson: async () => ({ json: {} }), startBackend: (opts) => { state.starts.push(opts); return backend } },
      // 끝내는 손은 가짜다 - 이 시험이 PowerShell 을 띄워 무엇을 끝내지 않는다. 받은 값만 적는다(진짜는 `engine-end.test.mjs`)
      './engine-end': { endEngine: async (options) => { state.ended.push(options); return { ended: options.engines.filter(Boolean).map((one) => one.pid) } } },
      './layout': {
        identity: () => ({ flavor: 'dev', port: 47219, dataFolder: 'Nabla Dev', enginePort: 47223, ...(appId === undefined ? {} : { appId }) }),
        // 진짜 판정을 Windows 로 부른다 - 이 시험이 어느 OS 에서 돌든 설치본의 접착을 잰다
        appUserModelId: (id) => realLayout.appUserModelId(id, 'win32'),
        codeLayout: () => ({ python: 'python', appDir: TMP, dist: TMP, seed: TMP, engine: layer, engineDigest: layer ? 'c'.repeat(64) : null, testSwitch }),
        dataRoot: () => root,
        browserProfile: () => path.join(home, 'browser'),
        engineHome: () => path.join(home, 'engine'),
        labsHome: () => path.join(home, 'labs'),
        useTestRoot: (code, id) => { state.knob.push([code.testSwitch, id.dataFolder]); return scratch },
      },
      './log': { createLogger: () => ({ info: (...args) => state.logs.push(args), warn() {}, error() {} }) },
      './browser/tabs': { createBrowserTabs: (options) => { state.tabs = options; return { flush: async () => {}, hideAll() {}, openFromApp: (url) => state.opened.push(url) } } },
      './updater': { createUpdater: (options) => { state.installDeps = options.installDeps; return { start() {}, takePending: () => null, isInstalling: () => false } } },
    },
  }
  for (const file of [MAIN, GLUE]) delete require.cache[file]                     // unsaved.js 는 불릴 때 electron 을 잡는다
  require(MAIN)
  await until('the app document', () => state.url === `${ORIGIN}/#nabla-token=token`)
  state.url = `${ORIGIN}/`
  state.root = root
  state.home = home
  state.writeEngine = (doc) => fs.writeFileSync(path.join(root, 'engine.json'), JSON.stringify(doc))
  state.dropEngine = () => fs.rmSync(path.join(root, 'engine.json'), { force: true })
  const main = { parent: null, url: `${ORIGIN}/`, origin: ORIGIN }
  state.mainFrame = main
  state.frame = (origin) => ({ parent: main, origin, url: `${origin}/` })
  state.fire = (name, fields) => {
    const event = { prevented: false, preventDefault() { this.prevented = true }, isSameDocument: false, ...fields }
    state.window.webContents.emit(name, event)
    return event.prevented
  }
  return state
}

test('the app window keeps the app document lock on the main frame only and judges no subframe, engine running or not', async () => {
  const s = await boot()
  assert.equal(s.fire('will-redirect', { url: `${ENGINE}/after`, isMainFrame: false, frame: s.frame(ENGINE) }), false)
  s.writeEngine({ pid: 4321, port: 47223, origin: ENGINE, version: 'v', home: 'h', started: 1 })
  assert.equal(s.fire('will-redirect', { url: 'https://example.com/', isMainFrame: false, frame: s.frame(ENGINE) }), false)
  assert.equal(s.fire('will-frame-navigate', { url: 'https://github.com/x', isMainFrame: false, frame: s.frame(ENGINE) }), false)
  assert.equal(s.fire('will-redirect', { url: 'https://example.com/main', isMainFrame: true, frame: s.mainFrame }), true)
  assert.equal(s.fire('will-navigate', { url: `${ORIGIN}/?tab=chat`, isMainFrame: true, frame: s.mainFrame }), false)
  assert.deepEqual(s.opened, ['https://example.com/main'])
})

test('only the app document gets the clipboard, notifications and the microphone; the engine origin gets nothing', async () => {
  const s = await boot()
  const request = (permission, details, wc = s.window.webContents) => {
    let answer = null
    s.permission.request(wc, permission, (granted) => { answer = granted }, details)
    return answer
  }
  const check = (permission, origin, details) => s.permission.check(s.window.webContents, permission, origin, details)
  s.writeEngine({ pid: 1, port: 47223, origin: ENGINE })
  s.window.webContents.mainFrame = { ...s.mainFrame, frames: [{ origin: ENGINE, url: `${ENGINE}/` }] }
  assert.equal(request('clipboard-sanitized-write', { requestingUrl: `${ENGINE}/thread/1`, isMainFrame: false }), false)
  assert.equal(request('clipboard-sanitized-write', { requestingUrl: `${ORIGIN}/`, isMainFrame: true }), true)
  assert.equal(request('notifications', { requestingUrl: `${ORIGIN}/?tab=chat`, isMainFrame: true }), true)
  assert.equal(request('clipboard-read', { requestingUrl: `${ORIGIN}/`, isMainFrame: true }), false)
  assert.equal(check('clipboard-sanitized-write', ENGINE, { isMainFrame: false, embeddingOrigin: ORIGIN }), false)
  assert.equal(check('notifications', ORIGIN, { isMainFrame: true }), true)
  // 마이크(D840) - 처리기 둘이 Electron 의 자세한 값을 판정까지 넘긴다
  const mic = { requestingUrl: `${ORIGIN}/?tab=chat`, securityOrigin: `${ORIGIN}/`, isMainFrame: true }
  assert.equal(request('media', { ...mic, mediaTypes: ['audio'] }), true)
  assert.equal(request('media', { ...mic, mediaTypes: ['audio', 'video'] }), false)
  assert.equal(check('media', ORIGIN, { ...mic, mediaType: 'audio' }), true)
  assert.equal(check('media', ORIGIN, { ...mic, mediaType: 'video' }), false)
})

test('the backend is told the engine layer, the identity\'s engine home and its engine port, and nothing without a layer', async () => {
  const layer = path.join(TMP, 'layer')
  const s = await boot({ layer })
  const env = s.starts[0].extraEnv
  assert.equal(env.NABLA_ENGINE_MANAGED, '1')
  assert.equal(env.NABLA_ENGINE_DIR, layer)
  assert.equal(env.NABLA_ENGINE_DIGEST, 'c'.repeat(64))                 // 층을 믿는 값(R2 P2) - layout 의 engineTrust 가 준 그대로
  assert.equal(env.NABLA_ENGINE_HOME, path.join(s.home, 'engine'))
  assert.equal(env.NABLA_ENGINE_PORT, '47223')
  const none = await boot()
  assert.deepEqual(Object.keys(none.starts[0].extraEnv).filter((k) => k.startsWith('NABLA_ENGINE_')), [])
})

test('the isolation knob moves userData before the single-instance lock; without it only a dev run moves userData', async () => {
  const userData = path.join(TMP, 'scratch', 'Roaming', 'Nabla Test')
  const knobbed = await boot({ packaged: true, testSwitch: true, scratch: { root: path.join(TMP, 'scratch'), userData } })
  assert.deepEqual(knobbed.knob, [[true, 'Nabla Dev']])                       // 셸의 코드 자리(시험 스위치)와 정체성을 넘긴다
  assert.deepEqual(knobbed.paths, [['userData', userData], 'lock'])
  const installed = await boot({ packaged: true })
  assert.deepEqual(installed.paths, ['lock'])                                 // 설치본은 Electron 의 userData 그대로
  const dev = await boot()
  assert.deepEqual(dev.paths, [['userData', path.join(dev.home, 'Nabla Dev')], 'lock'])
})

test('the shell takes the appId of its identity as its AppUserModelID before the single-instance lock, and a dev run keeps the default', async () => {
  // 설치 프로그램은 바로가기에 appId 를 AUMID 로 적는다(D665) - 창이 같은 값을 써야 고정한 단추와 도는 창이 한 무리가 된다
  const installed = await boot({ packaged: true, appId: 'local.nabla.desktop.test' })
  assert.deepEqual(installed.paths, [['aumid', 'local.nabla.desktop.test'], 'lock'])
  const dev = await boot()                                                    // 개발 실행의 정체성(DEV)에는 appId 가 없다
  assert.ok(!dev.paths.some((entry) => Array.isArray(entry) && entry[0] === 'aumid'), JSON.stringify(dev.paths))
  const malformed = await boot({ packaged: true, appId: 'not an id' })
  assert.deepEqual(malformed.paths, ['lock'])
})

test('the update install waits on the engine pid it saw at the start and on the one engine.json names now', async () => {
  const s = await boot()
  assert.equal(await s.installDeps().engineGone(), true)                     // 엔진이 없다(engine.json 없음)
  const dead = await exitedPid()
  s.writeEngine({ pid: process.pid, port: 47223, origin: ENGINE })            // 이 node 는 살아 있다 — 엔진 대신
  const deps = s.installDeps()
  assert.equal(await deps.engineGone(), false)
  s.dropEngine()                                                              // 백엔드가 멈추며 감독이 지웠다 — 잡아 둔 PID 는 아직 산다
  assert.equal(await deps.engineGone(), false)
  s.writeEngine({ pid: dead, port: 47223, origin: ENGINE })                   // 끝난 엔진의 낡은 상태 파일(백엔드가 강제로 끝났다)
  assert.equal(await s.installDeps().engineGone(), true)
})

// B08 - 기다림의 상한을 넘긴 엔진을 끝내는 손은 기다리던 그 두 엔진의 신원(PID 와 감독이 적은 시작 시각)과 이 설치본의 엔진 층을 받는다. 시작 시각과
// 층은 그 PID 가 아직 감독이 띄운 엔진인지 가리는 기준이라 빠지면 안 된다 - 엔진을 싣지 않는 판은 층이 null 이고 끝낼 것이 없다.
test('an engine that outlives the wait is ended by the identities the install was waiting on, inside the engine layer of this install', async () => {
  const layer = path.join(TMP, 'layer')
  const s = await boot({ layer })
  s.writeEngine({ pid: 4321, port: 47223, origin: ENGINE, started: 1763370000.5 })
  const deps = s.installDeps()
  s.writeEngine({ pid: 4322, port: 47223, origin: ENGINE, started: 1763370090.25 })   // 설치가 시작된 뒤 감독이 엔진을 다시 띄웠다
  assert.deepEqual(await deps.endEngine(), { ended: [4321, 4322] })
  assert.deepEqual(s.ended, [{ engines: [{ pid: 4321, started: 1763370000.5 }, { pid: 4322, started: 1763370090.25 }], layer }])
  s.dropEngine()                                                              // 감독이 상태 파일을 지웠다 - 잡아 둔 신원은 남는다
  await deps.endEngine()
  assert.deepEqual(s.ended.at(-1), { engines: [{ pid: 4321, started: 1763370000.5 }, null], layer })
  // 시작 시각이 없는 상태 파일 - 신원은 PID 만 지닌 채 넘어가고, 끝내는 손이 그 PID 를 건드리지 않는다(`engine-end.test.mjs`)
  s.writeEngine({ pid: 4323, port: 47223, origin: ENGINE })
  await s.installDeps().endEngine()
  assert.deepEqual(s.ended.at(-1), { engines: [{ pid: 4323, started: null }, { pid: 4323, started: null }], layer })
  const none = await boot()
  await none.installDeps().endEngine()
  assert.deepEqual(none.ended, [{ engines: [null, null], layer: null }])
})

// 끝난 프로세스의 PID — node 하나를 띄우고 끝나기를 기다린다
async function exitedPid() {
  const { spawn } = await import('node:child_process')
  const child = spawn(process.execPath, ['-e', ''], { stdio: 'ignore', windowsHide: true })
  await new Promise((resolve) => child.on('exit', resolve))
  return child.pid
}

test('desktop:info reports the engine version this app ships, from the layer manifest', async () => {
  const layer = fs.mkdtempSync(path.join(TMP, 'layer-'))
  const version = '0.1.9-nabla.8c4509ba59b8519e2b11f764d9754a60b782085c'
  fs.writeFileSync(path.join(layer, '.nabla-engine.json'), JSON.stringify({ schema: 1, version, files: {} }))
  const info = (s) => {
    const event = {}
    s.ipc.get('desktop:info')(event)
    return event.returnValue
  }
  const s = await boot({ layer })
  assert.deepEqual(info(s), { version: '0.3.0', backendVersion: '0.3.0', engineVersion: version })
  assert.deepEqual(info(await boot()), { version: '0.3.0', backendVersion: '0.3.0', engineVersion: null })   // 엔진 층이 없는 판
})

test('web tabs ask the shell for the engine origin it read from engine.json', async () => {
  const s = await boot()
  assert.equal(s.tabs.getEngineOrigin(), null)
  s.writeEngine({ pid: 1, port: 47223, origin: ENGINE })
  s.window.webContents.emit('did-navigate')                                   // 앱 문서를 다시 실으면 새로 읽는다
  assert.equal(s.tabs.getEngineOrigin(), ENGINE)
  assert.equal(s.tabs.getAppOrigin(), ORIGIN)
})

test('installDeps wires backend rest endpoints for waiting on active chat steps', async () => {
  const s = await boot()
  const deps = s.installDeps()
  assert.deepEqual((await deps.restStart(90)).json, { state: 'rested', seconds: 90 })
  assert.deepEqual((await deps.restStatus()).json, { state: 'rested' })
  assert.deepEqual((await deps.restCancel()).json, { state: 'off' })
})
