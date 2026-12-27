// macOS 의 셸(D832) - 폴더의 자리와 권한, 메뉴, 창을 닫아도 Dock 에 남는 것, 링크와 Dock 아이콘. 어느 OS 에서든 돈다 - 판은 인자나 바꿔 끼운 `process.platform` 으로
// 정하고, 진짜 macOS 에서만 뜻이 있는 권한은 POSIX 에서만 잰다. `node --test desktop/test/mac.test.mjs`. electron 없이 돈다.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import Module, { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { after, afterEach, test } from 'node:test'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const layout = require('../src/layout.js')
const { closeToDock, menuTemplate } = require('../mac/menu.js')
const { RELEASE_PAGE, releasePage } = require('../mac/updates.js')
const { localeEnv, logsEnv } = require('../src/env.js')
const { descendants } = require('../src/backend.js')
const flavors = require('../flavors.json')
const MAIN = fileURLToPath(new URL('../src/main.js', import.meta.url))

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-mac-shell-'))
after(() => fs.rmSync(TMP, { recursive: true, force: true }))
afterEach(() => layout.useTestRoot(null, flavors.test, {}))
const until = async (what, done) => {
  for (let i = 0; i < 200; i++) {
    if (done()) return
    await new Promise((resolve) => setTimeout(resolve, 5))
  }
  assert.fail(`timed out: ${what}`)
}

test('macOS keeps data under Application Support, its own files beside it, and logs under Library/Logs', () => {
  const home = os.homedir()
  const support = path.join(home, 'Library', 'Application Support', 'Nabla')
  assert.equal(layout.dataRoot(flavors.release, 'darwin'), path.join(support, 'data'))
  assert.equal(layout.browserProfile(flavors.release, 'darwin'), path.join(support, 'browser'))
  assert.equal(layout.engineHome(flavors.release, 'darwin'), path.join(support, 'engine'))
  assert.equal(layout.labsHome(flavors.release, 'darwin'), path.join(support, 'labs'))
  // Electron 의 기본 userData 는 `support` 바로 그 자리다 - 데이터 폴더와 섞이지 않는 형제를 쓴다
  assert.equal(layout.shellHome(flavors.release, 'darwin'), path.join(support, 'shell'))
  assert.equal(layout.logsFolder(flavors.release, 'darwin'), path.join(home, 'Library', 'Logs', 'Nabla'))
  assert.equal(layout.logsFolder(flavors.test, 'darwin'), path.join(home, 'Library', 'Logs', 'Nabla Test'))
  assert.equal(layout.pythonIn(path.join('res', 'python'), 'darwin'), path.join('res', 'python', 'python3.12'))
})

test('Windows keeps every place it had', () => {
  assert.equal(layout.logsFolder(flavors.release, 'win32'), path.join(layout.dataRoot(flavors.release, 'win32'), 'logs'))
  assert.equal(layout.pythonIn('C:/res/python', 'win32'), path.join('C:/res/python', 'python.exe'))
  assert.deepEqual(localeEnv({}, 'win32'), {})
  assert.deepEqual(logsEnv('C:/data/logs', 'win32'), {})
})

test('an isolated test run keeps the logs and the permissions inside its scratch folder', () => {
  const scratch = path.join(TMP, 'isolated')
  layout.useTestRoot({ testSwitch: true }, flavors.test, { NABLA_DESKTOP_TEST_ROOT: scratch })
  assert.equal(layout.logsFolder(flavors.test, 'darwin'), path.join(scratch, 'Logs', 'Nabla Test'))
  fs.mkdirSync(path.join(scratch, 'Local', 'Nabla Test', 'data'), { recursive: true, mode: 0o755 })
  assert.deepEqual(layout.ownerOnly(flavors.test, 'darwin'), [])
  const app = path.join(scratch, 'Local', 'Nabla Test')
  const made = [app, ...['data', 'browser', 'engine', 'labs', 'shell'].map((name) => path.join(app, name)), path.join(scratch, 'Logs', 'Nabla Test')]
  for (const dir of made) {
    assert.ok(fs.statSync(dir).isDirectory(), dir)
    if (process.platform !== 'win32') assert.equal(fs.statSync(dir).mode & 0o777, 0o700, dir)       // 이미 있던 폴더도 다시 잠근다
  }
})

test('a folder that cannot be made is reported, not thrown', () => {
  const scratch = path.join(TMP, 'blocked')
  layout.useTestRoot({ testSwitch: true }, flavors.test, { NABLA_DESKTOP_TEST_ROOT: scratch })
  fs.mkdirSync(path.join(scratch, 'Local', 'Nabla Test'), { recursive: true })
  fs.writeFileSync(path.join(scratch, 'Local', 'Nabla Test', 'engine'), 'a file where the folder goes')
  assert.deepEqual(layout.ownerOnly(flavors.test, 'darwin').map((one) => path.basename(one.dir)), ['engine'])
})

test('an app opened from Finder gets a UTF-8 locale, and one the person set is kept', () => {
  assert.deepEqual(localeEnv({ HOME: '/Users/me' }, 'darwin'), { LANG: 'en_US.UTF-8' })
  assert.deepEqual(localeEnv({ LANG: '' }, 'darwin'), { LANG: 'en_US.UTF-8' })
  for (const name of ['LANG', 'LC_ALL', 'LC_CTYPE']) assert.deepEqual(localeEnv({ [name]: 'ko_KR.UTF-8' }, 'darwin'), {}, name)
})

test('the menu bar has what a Mac app has, and nothing that reloads the page or opens DevTools', () => {
  const opened = []
  const menu = menuTemplate({ appName: 'Nabla', openSettings: () => opened.push('settings') })
  assert.deepEqual(menu.map((entry) => entry.role || entry.label), ['Nabla', 'fileMenu', 'editMenu', 'View', 'windowMenu'])
  const roles = menu.flatMap((entry) => [entry, ...(entry.submenu || [])]).map((entry) => entry.role).filter(Boolean)
  for (const role of ['about', 'services', 'hide', 'hideOthers', 'unhide', 'quit', 'togglefullscreen']) assert.ok(roles.includes(role), role)
  for (const role of ['reload', 'forceReload', 'toggleDevTools']) assert.ok(!roles.includes(role), role)
  const settings = menu[0].submenu.find((entry) => entry.label === 'Settings…')
  assert.equal(settings.accelerator, 'Cmd+,')
  settings.click()
  assert.deepEqual(opened, ['settings'])
})

test('closing hides the window, and a full-screen one leaves full screen first', () => {
  const calls = []
  const win = (full) => Object.assign(new EventEmitter(), {
    isFullScreen: () => full, hide: () => calls.push('hide'), setFullScreen: (on) => calls.push(`full:${on}`),
  })
  closeToDock(win(false))
  assert.deepEqual(calls.splice(0), ['hide'])
  const full = win(true)
  closeToDock(full)
  assert.deepEqual(calls.splice(0), ['full:false'])
  full.emit('leave-full-screen')
  assert.deepEqual(calls, ['hide'])
})

test('the processes under one process are found through every level, and no other', () => {
  const table = () => ['  10     1', ' 20    10', ' 21    10', '  30   20', ' 40     1', '  41    40', '', 'junk line'].join('\n')
  assert.deepEqual(descendants(10, table).sort(), [20, 21, 30])
  assert.deepEqual(descendants(41, table), [])
  assert.deepEqual(descendants(10, () => null), [])
  assert.deepEqual(descendants(5, () => '5 6\n6 5'), [6])                      // 돌고 도는 표에도 끝난다
})

// ── 셸의 진짜 main.js 를 macOS 로 ─────────────────────────────────────
let fakes = null
const load = Module._load
Module._load = function patched(request, parent, isMain) {
  if (fakes && parent && parent.filename === MAIN) {
    if (request === 'electron') return fakes.electron
    if (request in fakes.local) return fakes.local[request]
  }
  return load.call(this, request, parent, isMain)
}
const realPlatform = Object.getOwnPropertyDescriptor(process, 'platform')
after(() => { Module._load = load })
afterEach(() => {
  Object.defineProperty(process, 'platform', realPlatform)
  fakes = null
})

const ORIGIN = 'http://127.0.0.1:47219'
async function boot() {
  const home = fs.mkdtempSync(path.join(TMP, 'home-'))
  const state = { app: new EventEmitter(), window: null, paths: {}, started: null, shown: 0, hidden: 0, asked: [], links: [], quit: 0, menu: null, visible: true }
  class Contents extends EventEmitter {
    getURL() { return state.url || 'about:blank' }
    isDestroyed() { return false }
    setWindowOpenHandler() {}
    send(channel) { state.links.push(channel) }
  }
  class FakeWindow extends EventEmitter {
    constructor() {
      super()
      this.webContents = new Contents()
      state.window = this
    }
    async loadURL(url) { state.url = url }
    isDestroyed() { return false }
    isMinimized() { return false }
    isFocused() { return true }
    isFullScreen() { return false }
    isVisible() { return state.visible }
    show() { state.shown += 1; state.visible = true }
    hide() { state.hidden += 1; state.visible = false }
    focus() {}
    flashFrame() {}
    setProgressBar() {}
  }
  const backend = {
    port: 47219, origin: ORIGIN, accessToken: () => 'token', waitPage: async () => null, waitReady: async () => ({ version: '0.5.0' }), onExit() {}, isAlive: () => true,
    killTree: async () => null, stop: async () => ({ code: 0 }),
    busyWork: async () => ({ serverRuns: [], cliRuns: 0, terminals: 0, terminalIds: [], engineTurns: [], engineUnchecked: 0, unknown: [] }),
  }
  fakes = {
    electron: {
      app: Object.assign(state.app, {
        isPackaged: true, userAgentFallback: 'Mozilla/5.0 Electron/43', whenReady: () => Promise.resolve(), commandLine: { appendSwitch() {}, hasSwitch: () => false },
        requestSingleInstanceLock: () => true, getName: () => 'Nabla', getVersion: () => '0.5.0', focus: () => {},
        setPath: (name, value) => { state.paths[name] = value }, getPath: (name) => state.paths[name] || path.join(home, name),
        setAsDefaultProtocolClient() {}, quit: () => { state.quit += 1 }, exit() {}, relaunch() {},
      }),
      BrowserWindow: FakeWindow,
      Menu: { setApplicationMenu: (menu) => { state.menu = menu }, buildFromTemplate: (template) => template },
      dialog: { showMessageBox: async (parent, box) => { state.asked.push({ box, visible: state.visible, parent }); return { response: 2 } }, showErrorBox() {} },
      ipcMain: { handle() {}, on() {} },
      powerSaveBlocker: { start: () => 0, stop() {} },
      session: { defaultSession: { setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, setUserAgent() {}, resolveProxy: async () => '', clearCache: async () => {} } },
      shell: { openPath: async () => '' },
    },
    local: {
      './backend': { endProcess: async () => true, getJson: async () => ({ json: {} }), startBackend: (options) => { state.started = options; return backend } },
      './layout': {
        ...layout,
        identity: () => ({ flavor: 'release', port: 47219, dataFolder: 'Nabla', enginePort: 47223 }),
        codeLayout: () => ({ python: 'python', appDir: TMP, dist: TMP, seed: TMP, engine: null, engineDigest: null, testSwitch: false }),
        dataRoot: () => path.join(home, 'data'), logsFolder: () => path.join(home, 'Logs'), shellHome: () => path.join(home, 'shell'), browserProfile: () => path.join(home, 'browser'),
        ownerOnly: () => { fs.mkdirSync(path.join(home, 'shell'), { recursive: true }); return [{ dir: 'engine', code: 'EPERM' }] },
        useTestRoot: () => null,
      },
      './browser/tabs': { createBrowserTabs: () => ({ flush: async () => {}, hideAll() {}, openFromApp() {} }) },
      './updater': { createUpdater: () => ({ start() {}, takePending: () => null, isInstalling: () => false }) },
      './unsaved': { createUnsaved: () => ({ check: async (reason) => { state.checked = reason; return { proceed: true, finish: async () => {} } }, onPreventUnload() {}, onDidNavigate() {} }) },
    },
  }
  Object.defineProperty(process, 'platform', { value: 'darwin', configurable: true })
  delete require.cache[MAIN]
  require(MAIN)
  await until('the app document', () => String(state.url || '').startsWith(ORIGIN))
  return { state, home }
}
const pressed = () => ({ prevented: false, preventDefault() { this.prevented = true } })

test('on macOS the shell keeps its own files and its logs in their own folders', async () => {
  const { state, home } = await boot()
  assert.equal(state.paths.userData, path.join(home, 'shell'))
  assert.equal(state.started.extraEnv.NABLA_LOG_DIR, path.join(home, 'Logs'))
  const log = fs.readFileSync(path.join(home, 'Logs', 'desktop.log'), 'utf8')
  assert.match(log, /could not be locked to this user .*EPERM/)
})

test('closing the window leaves Nabla in the Dock without a question, and the Dock icon brings it back', async () => {
  const { state } = await boot()
  const event = pressed()
  state.window.emit('close', event)
  assert.ok(event.prevented)
  assert.deepEqual([state.hidden, state.quit, state.asked.length, state.checked], [1, 0, 0, undefined])
  state.app.emit('activate', {}, false)
  assert.equal(state.shown, 1)
  state.app.emit('activate', {}, true)                 // 보이는 창이 있으면 macOS 가 스스로 앞으로 가져온다
  assert.equal(state.shown, 1)
  state.window.emit('close', pressed())
  state.app.emit('activate', {}, true)                 // 보이는 창이 작은 창(D841)뿐일 때다
  assert.equal(state.shown, 2)
})

test('Cmd+Q still asks about unsaved work before it quits', async () => {
  const { state } = await boot()
  const event = pressed()
  state.app.emit('before-quit', event)
  assert.ok(event.prevented)
  await until('the quit', () => state.quit === 1)
  assert.equal(state.checked, 'quit')
  const close = pressed()
  state.window.emit('close', close)
  assert.ok(!close.prevented, 'a confirmed quit closes the window for real')
})

test('a link the person clicked reaches the app and brings the window forward', async () => {
  const { state } = await boot()
  state.window.emit('close', pressed())
  const event = pressed()
  state.app.emit('open-url', event, `nabla-pair://relay/v1/dev_${'a'.repeat(25)}7/K7QM4XT9`)
  assert.ok(event.prevented)
  assert.deepEqual([state.links.at(-1), state.shown], ['pair:arrived', 1])
})

test('Settings… in the menu brings the window forward and tells the page, and only the app document', async () => {
  const { state } = await boot()
  const settings = state.menu[0].submenu.find((entry) => entry.label === 'Settings…')
  state.window.emit('close', pressed())
  settings.click()
  assert.deepEqual([state.links, state.shown], [['settings:open'], 1])
  state.url = 'data:text/html,starting'                  // 백엔드를 기다리거나 멈춤을 알리는 화면에는 열 Settings 가 없다
  settings.click()
  assert.deepEqual(state.links, ['settings:open'])
})

test('only an app built to install by itself does; any other opens the page of the releases it reads', () => {
  const opened = []
  releasePage({ updates: 'page' }, (url) => opened.push(url))()
  releasePage({}, (url) => opened.push(url))()                          // 적혀 있지 않으면 닫힌 쪽이다
  assert.deepEqual(opened, [RELEASE_PAGE, RELEASE_PAGE])
  assert.equal(releasePage({ updates: 'install' }, () => assert.fail('no page')), null)
  const { owner, repo } = flavors.release.publish
  assert.equal(RELEASE_PAGE, `https://github.com/${owner}/${repo}/releases/latest`)
})
