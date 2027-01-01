// 셸의 끝내기 · 새로고침 · 업데이트 설치 앞의 저장하지 않은 작업 물음(D492)을 진짜 `main.js` 로 잰다. electron · 백엔드 · 로거 · 업데이터 · 웹 탭 모듈은 가짜이고
// (`Module._load` 를 가로채 main.js 가 부르는 이름만 바꾼다 - 이 파일의 프로세스에만 걸린다), `unsaved.js` · `unsaved-core.js` · `update-core.js` 는 진짜다.
// 그래서 소스 글만 보는 거버넌스 시험이 못 보는 접착을 잰다: 창 닫기가 어떤 물음을 어떤 순서로 부르는가 · 뒤의 확인에서 취소하면 아무것도 버려지지 않는가 ·
// 창 밖의 끝내기도 같은 길을 지나는가 · `will-prevent-unload` 가 끝내는 중에는 보내고 아니면 묻는가 · 업데이트의 의존성에 이 물음이 들어 있는가.
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import Module, { createRequire } from 'node:module'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { after, test } from 'node:test'

const require = createRequire(import.meta.url)
const MAIN = require.resolve('../src/main.js')
const GLUE = require.resolve('../src/unsaved.js')
const CORE = require.resolve('../src/unsaved-core.js')
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-main-flow-'))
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
const settle = async () => { for (let i = 0; i < 8; i++) await tick() }

const NO_WORK = { serverRuns: [], cliRuns: 0, terminals: 0, terminalIds: [], unknown: [] }
const studio = { id: 'studio', label: 'Studio · Release squad', canSave: true }
const form = { id: 'form', label: 'New agent', canSave: false }

// 가짜 셸 한 벌 + 진짜 main.js. renderer(kind) 는 화면의 응답(undefined 면 답하지 않는다), pick 은 대화상자(메시지 → 누를 단추)다.
async function boot({ renderer = () => ({ items: [] }), work = NO_WORK, pick = {}, unsavedModule = null, packaged = false, clearCache = async () => {}, awakeSaved, rest = null } = {}) {
  const userData = fs.mkdtempSync(path.join(TMP, 'user-'))
  if (awakeSaved !== undefined) fs.writeFileSync(path.join(userData, 'keep-awake.json'), typeof awakeSaved === 'string' ? awakeSaved : JSON.stringify(awakeSaved))
  const state = {
    window: null, handlers: {}, appHandlers: {}, ipc: new Map(), requests: [], dialogs: [], calls: [], backendCalls: [], url: 'about:blank',
    renderer, work: typeof work === 'function' ? work : { ...work }, pick: { 'Nabla has unsaved work': 'Cancel', 'Nabla is still working': 'Cancel', ...pick },
    userData, blockers: new Set(), powerCalls: [], nextBlocker: 0, backendAlive: true, runsStop: true, updaterInstalling: false,
  }
  class Contents extends EventEmitter {
    getURL() { return state.url }
    isDestroyed() { return false }
    setWindowOpenHandler() {}
    getZoomLevel() { return 0 }
    setZoomLevel() {}
    toggleDevTools() {}
    reload() { state.calls.push('reload') }
    send(channel, payload) {
      if (channel !== 'unsaved:request') return
      state.requests.push(payload)
      Promise.resolve().then(async () => {
        const answer = await state.renderer(payload.kind, payload)
        if (answer === undefined) return
        const event = { sender: state.window.webContents, senderFrame: { parent: null, url: `${ORIGIN}/` } }
        await state.ipc.get('unsaved:answer')(event, { id: payload.id, kind: payload.kind, answer })
      })
    }
  }
  class FakeWindow extends EventEmitter {
    constructor(options) {
      super()
      state.windowOptions = options
      this.webContents = new Contents()
      state.window = this
      this.handlers = state.handlers
    }
    on(event, fn) { state.handlers[event] = fn; return this }
    async loadURL(url) { state.url = url }
    isDestroyed() { return false }
    isMinimized() { return false }
    restore() { state.calls.push('restore') }
    show() { state.calls.push('show') }
    hide() { state.calls.push('hide') }
    focus() { state.calls.push('focus') }
    isFocused() { return true }
    flashFrame(flag) { state.calls.push(['flash', flag]) }
    setProgressBar() {}
    isFullScreen() { return false }
    setFullScreen() {}
  }
  const backend = {
    port: 47219,
    origin: ORIGIN,
    accessToken: () => 'token',
    waitPage: async () => null, waitReady: async () => ({ version: '0.3.0' }),
    onExit: (fn) => { state.backendExited = fn },
    isAlive: () => state.backendAlive,
    busyWork: async () => { state.backendCalls.push('busyWork'); return typeof state.work === 'function' ? state.work() : state.work },
    stopRuns: async (ids) => { state.backendCalls.push(`stopRuns:${ids.join(',')}`); return state.runsStop },
    restStart: async (seconds) => { state.backendCalls.push(`restStart:${seconds}`); return rest ? rest.start(seconds) : { status: 200, json: { state: 'rested' } } },
    restStatus: async () => { state.backendCalls.push('restStatus'); return rest ? rest.status() : { status: 200, json: { state: 'rested' } } },
    restCancel: async () => { state.backendCalls.push('restCancel'); return rest && rest.cancel ? rest.cancel() : { status: 200, json: { state: 'off' } } },
    stop: async () => { state.backendCalls.push('stop'); return { code: 0 } },
    killTree: async () => null,
  }
  let installDeps = null
  fakes = {
    electron: {
      app: Object.assign(new EventEmitter(), {
        isPackaged: packaged,
        userAgentFallback: 'Mozilla/5.0 Electron/43',
        commandLine: { appendSwitch() {} },
        requestSingleInstanceLock: () => true,
        whenReady: () => Promise.resolve(),
        getName: () => 'Nabla Dev',
        getVersion: () => '0.3.0',
        setPath() {},
        getPath: () => userData,
        quit: () => state.calls.push('quit'),
        exit: (code) => state.calls.push(code === undefined ? 'exit' : ['exit', code]),
        relaunch: (options) => { state.calls.push('relaunch'); state.relaunchOptions = options },
        on(event, fn) { state.appHandlers[event] = fn; return this },
      }),
      BrowserWindow: FakeWindow,
      Menu: { setApplicationMenu() {}, buildFromTemplate: () => ({ popup() {} }) },
      dialog: {
        showMessageBox: async (parent, options) => {
          state.dialogs.push({ parent, options })
          const want = (await state.pick[options.message]) || options.buttons[options.buttons.length - 1]     // 약속을 넣으면 묻는 창이 열린 채로 있는다
          return { response: Math.max(0, options.buttons.indexOf(want)) }
        },
        showErrorBox() {},
      },
      ipcMain: { handle: (channel, fn) => state.ipc.set(channel, fn), on: (channel, fn) => state.ipc.set(channel, fn) },
      powerSaveBlocker: {
        start(kind) { const n = state.nextBlocker++; state.powerCalls.push(['start', kind, n]); state.blockers.add(n); return n },
        stop(n) { state.powerCalls.push(['stop', n]); assert.ok(state.blockers.delete(n)) },
      },
      session: { defaultSession: { setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, setUserAgent() {}, clearCache, resolveProxy: async () => 'DIRECT' } },
      shell: { openPath: async () => '' },
    },
    local: {
      './backend': { endProcess: async () => true, getJson: async () => ({ json: {} }), startBackend: () => backend },
      './layout': {
        identity: () => ({ flavor: 'dev', port: 47219, dataFolder: 'Nabla Dev' }),
        appUserModelId: () => null,
        codeLayout: () => ({ python: 'python', appDir: TMP, dist: TMP, seed: TMP, testSwitch: false }),
        dataRoot: () => path.join(userData, 'data'),
        browserProfile: () => path.join(userData, 'browser'),
        engineHome: () => path.join(userData, 'engine'),
        labsHome: () => path.join(userData, 'labs'),
        useTestRoot: () => null,
      },
      './log': { createLogger: () => ({ info() {}, warn() {}, error() {} }) },
      './browser/tabs': { createBrowserTabs: () => ({ flush: async () => {}, hideAll() {}, openFromApp() {} }) },
      './updater': {
        createUpdater: (options) => {
          installDeps = options.installDeps
          return { start() {}, takePending: () => null, isInstalling: () => state.updaterInstalling }
        },
      },
      ...(unsavedModule ? { './unsaved': unsavedModule } : {}),
    },
  }
  for (const file of [MAIN, GLUE, CORE]) delete require.cache[file]
  require(MAIN)
  await until('the app document', () => state.url === `${ORIGIN}/#nabla-token=token`)
  state.url = `${ORIGIN}/`                                                     // 화면이 토큰 조각을 지우고 앱 문서가 됐다
  state.installDeps = () => installDeps()
  state.close = () => {
    const event = { prevented: false, preventDefault() { this.prevented = true } }
    state.handlers.close(event)
    return event
  }
  state.event = () => ({ prevented: 0, preventDefault() { this.prevented += 1 } })
  state.invoke = (channel, payload, event = {}) => state.ipc.get(channel)({ sender: state.window.webContents, senderFrame: { parent: null, url: `${ORIGIN}/` }, ...event }, payload)
  return state
}

const dialogTitles = (s) => s.dialogs.map((d) => d.options.message)
const kinds = (s) => s.requests.map((q) => q.kind)

test('sign-in and a second launch restore and focus the main window, flashing only until focus arrives', async () => {
  const s = await boot()
  const focus = s.ipc.get('signin:focusWindow')
  const frame = { parent: null, url: `${ORIGIN}/` }
  const event = { sender: s.window.webContents, senderFrame: frame }
  assert.throws(() => focus({ ...event, senderFrame: { ...frame, parent: {} } }), /not allowed/)
  assert.throws(() => focus({ ...event, sender: {} }), /not allowed/)
  assert.deepEqual(s.calls, [])

  s.window.isMinimized = () => true
  s.window.isFocused = () => false
  focus(event)
  assert.deepEqual(s.calls, ['restore', 'show', 'focus', ['flash', true]])
  s.handlers.focus()
  assert.deepEqual(s.calls.at(-1), ['flash', false])

  s.calls.length = 0
  s.window.isMinimized = () => false
  s.window.isFocused = () => true
  s.appHandlers['second-instance']()
  assert.deepEqual(s.calls, ['show', 'focus'])
  s.calls.length = 0
  s.window.focus = () => { throw new Error('Focus denied') }
  s.window.isFocused = () => false
  focus(event)
  assert.deepEqual(s.calls, ['show', ['flash', true]])

  s.calls.length = 0
  s.window.isDestroyed = () => true
  s.appHandlers['second-instance']()
  assert.throws(() => focus(event), /not allowed/)
  assert.deepEqual(s.calls, [])
})

test('closing the window with nothing unsaved asks the window once and then quits as it always did', async () => {
  const s = await boot()
  const event = s.close()
  assert.equal(event.prevented, true)                                        // 창은 묻는 동안 닫히지 않는다
  await until('the quit', () => s.calls.includes('quit'))
  assert.deepEqual(kinds(s), ['query'])
  assert.deepEqual(s.dialogs, [])                                            // 깨끗하면 대화상자가 없다
  assert.deepEqual(s.backendCalls, ['busyWork'])
  const before = s.appHandlers['before-quit']
  const again = s.event()
  before(again)                                                               // 끝내기가 확정된 뒤의 before-quit 는 다시 묻지 않는다
  await settle()
  assert.deepEqual(kinds(s), ['query'])
})

test('Cancel keeps the window, nothing is saved or dropped, and the next close asks again', async () => {
  const s = await boot({ renderer: (kind) => (kind === 'query' ? { items: [studio] } : undefined) })
  s.close()
  await until('the dialog', () => s.dialogs.length === 1)
  assert.equal(s.dialogs[0].options.message, 'Nabla has unsaved work')
  assert.deepEqual(s.dialogs[0].options.buttons, ['Save', 'Discard', 'Cancel'])
  await settle()
  assert.deepEqual(kinds(s), ['query'])
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, [])                                       // 도는 일도 세지 않았다 - 저장하지 않은 작업이 먼저다
  s.close()
  await until('the second dialog', () => s.dialogs.length === 2)
})

test('Discard lets the window go but tears nothing down until the running-work question is answered', async () => {
  const s = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : kind === 'discard' ? { ok: true } : undefined),
    work: { ...NO_WORK, serverRuns: ['r1'] },
    pick: { 'Nabla has unsaved work': 'Discard', 'Nabla is still working': 'Cancel' },
  })
  s.close()
  await until('both questions', () => dialogTitles(s).length === 2)
  assert.deepEqual(dialogTitles(s), ['Nabla has unsaved work', 'Nabla is still working'])      // 저장하지 않은 작업이 먼저다
  await settle()
  assert.deepEqual(kinds(s), ['query'])                                      // 뒤의 확인에서 취소했다 - 아무것도 버려지지 않았다
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, ['busyWork'])
  // 이번에는 멈추기로 한다 - 그때야 run 을 멈추고 정리를 시킨 뒤 끝낸다
  s.pick['Nabla is still working'] = 'Stop and quit'
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.deepEqual(kinds(s), ['query', 'query', 'discard'])
  assert.deepEqual(s.backendCalls, ['busyWork', 'busyWork', 'busyWork', 'stopRuns:r1', 'busyWork'])   // run 정지 뒤, 정리 바로 앞에서 다시 셌다
})

test('Save asks the window to save before the running-work question, and a failed save keeps the window', async () => {
  const saved = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : kind === 'save' ? { ok: true, failed: [] } : undefined),
    pick: { 'Nabla has unsaved work': 'Save' },
  })
  saved.close()
  await until('the quit', () => saved.calls.includes('quit'))
  assert.deepEqual(kinds(saved), ['query', 'save'])
  const failed = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : kind === 'save' ? { ok: false, failed: [{ label: 'Studio', error: 'HTTP 409' }] } : undefined),
    pick: { 'Nabla has unsaved work': 'Save', 'Your unsaved work could not be saved': 'OK' },
  })
  failed.close()
  await until('the failure notice', () => dialogTitles(failed).includes('Your unsaved work could not be saved'))
  await settle()
  assert.ok(!failed.calls.includes('quit'))
  assert.deepEqual(failed.backendCalls, [])
})

test('when an item cannot be saved the dialog offers Discard and Cancel only', async () => {
  const s = await boot({ renderer: (kind) => (kind === 'query' ? { items: [studio, form] } : undefined) })
  s.close()
  await until('the dialog', () => s.dialogs.length === 1)
  assert.deepEqual(s.dialogs[0].options.buttons, ['Discard', 'Cancel'])
  assert.equal(s.dialogs[0].options.defaultId, 1)
})

test('a quit that does not come from the window (the app menu, the dock) goes through the same question', async () => {
  const s = await boot({ renderer: (kind) => (kind === 'query' ? { items: [studio] } : undefined) })
  const event = s.event()
  s.appHandlers['before-quit'](event)
  assert.equal(event.prevented, 1)
  await until('the dialog', () => s.dialogs.length === 1)
  assert.match(s.dialogs[0].options.detail, /Quitting Nabla now would lose it\./)
  const closing = boot({ renderer: (kind) => (kind === 'query' ? { items: [studio] } : undefined) })
  const t = await closing
  t.close()
  await until('the close dialog', () => t.dialogs.length === 1)
  assert.match(t.dialogs[0].options.detail, /Closing Nabla now would lose it\./)
})

test('a window that never answers cannot hold the quit', async () => {
  const s = await boot({ renderer: () => undefined })
  s.close()
  await until('the quit', () => s.calls.includes('quit'), 8000)               // 코어의 상한(3초) 뒤에 끝낸다
  assert.deepEqual(s.dialogs, [])
})

test('no app document, no question: a window showing the status page quits at once', async () => {
  const s = await boot({ renderer: () => ({ items: [studio] }) })
  s.url = 'data:text/html;charset=utf-8,Starting%20Nabla'                      // 기동 실패 · 시작 중의 상태 창 - 지킬 작업이 없다
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.deepEqual(s.requests, [])
  assert.deepEqual(s.dialogs, [])
})

test('an unload the shell did not ask for is held and asked; one it already agreed to is let through', async () => {
  const s = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : kind === 'discard' ? { ok: true } : undefined),
    pick: { 'Nabla has unsaved work': 'Cancel' },
  })
  const blocked = s.event()
  s.window.webContents.emit('will-prevent-unload', blocked)
  await until('the dialog', () => s.dialogs.length === 1)
  assert.match(s.dialogs[0].options.detail, /Reloading now would lose it\./)
  assert.equal(blocked.prevented, 0)                                          // 막힌 채로 둔다
  assert.ok(!s.calls.includes('reload'))
  // 끝내기를 확정한 뒤에는 묻지 않고 보낸다 - 처리기가 없거나 막으면 창이 닫히지 않아 끝내기가 영영 멈춘다
  const quitting = await boot({ renderer: (kind) => (kind === 'query' ? { items: [] } : undefined) })
  quitting.close()
  await until('the quit', () => quitting.calls.includes('quit'))
  const through = quitting.event()
  quitting.window.webContents.emit('will-prevent-unload', through)
  assert.equal(through.prevented, 1)
  await settle()
  assert.deepEqual(quitting.dialogs, [])
})

test('the update install asks about unsaved work through the shell, labelled as an update', async () => {
  const s = await boot({ renderer: (kind) => (kind === 'query' ? { items: [studio] } : undefined) })
  const deps = s.installDeps()
  assert.equal(typeof deps.confirmUnsaved, 'function')
  const asked = deps.confirmUnsaved()
  await until('the dialog', () => s.dialogs.length === 1)
  assert.match(s.dialogs[0].options.detail, /Installing the update restarts Nabla and would lose it\./)
  assert.match(s.dialogs[0].options.detail, /the update stays ready/)
  const verdict = await asked
  assert.deepEqual([verdict.proceed, verdict.outcome], [false, 'cancelled'])
  assert.match(verdict.reason, /you chose to keep your unsaved work open/)
})

test('a Save reload that needs no unload override cannot exempt the next page from asking', async () => {
  const s = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : { ok: true, failed: [] }),
    pick: { 'Nabla has unsaved work': 'Save' },
  })
  s.window.webContents.emit('will-prevent-unload', s.event())
  await until('the saved reload', () => s.calls.includes('reload'))
  await settle()
  // 저장으로 깨끗해진 페이지는 beforeunload 를 막지 않는다. 새 문서가 읽히면 이전 허락은 끝나야 한다.
  s.window.webContents.emit('did-start-loading')
  s.window.webContents.emit('did-navigate')
  s.pick['Nabla has unsaved work'] = 'Cancel'
  const next = s.event()
  s.window.webContents.emit('will-prevent-unload', next)
  assert.equal(next.prevented, 0)
  await until('a fresh question', () => s.dialogs.length === 2)
  assert.deepEqual(kinds(s), ['query', 'save', 'query'])
})

test('loading starts before the permitted reload checks beforeunload, so the allowance lasts until navigation commits', async () => {
  const s = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : { ok: true }),
    pick: { 'Nabla has unsaved work': 'Discard' },
  })
  s.window.webContents.emit('will-prevent-unload', s.event())
  await until('the permitted reload', () => s.calls.includes('reload'))
  await settle()
  s.window.webContents.emit('did-start-loading')
  const allowed = s.event()
  s.window.webContents.emit('will-prevent-unload', allowed)
  assert.equal(allowed.prevented, 1)
  await settle()
  assert.equal(s.dialogs.length, 1)
})

test('unsaved answers require the main app window and its top-level app document', async () => {
  const s = await boot({ renderer: () => undefined })
  const asked = s.installDeps().confirmUnsaved()
  await until('the query', () => s.requests.length === 1)
  const payload = { ...s.requests[0], answer: { items: [] } }
  const answer = s.ipc.get('unsaved:answer')
  const frame = { parent: null, url: `${ORIGIN}/` }
  for (const event of [
    { sender: {}, senderFrame: frame },
    { sender: s.window.webContents, senderFrame: { ...frame, parent: {} } },
    { sender: s.window.webContents, senderFrame: { ...frame, url: 'https://example.com/' } },
    { sender: s.window.webContents, senderFrame: { ...frame, url: `${ORIGIN}/other` } },
    { sender: s.window.webContents, senderFrame: null },
  ]) assert.throws(() => answer(event, payload), /not allowed/)
  assert.equal(await answer({ sender: s.window.webContents, senderFrame: frame }, payload), true)
  assert.equal((await asked).outcome, 'clean')
})

test('if the unsaved-work question itself breaks, quitting is not held hostage and the running-work question still runs', async () => {
  const broken = { createUnsaved: () => ({ check: async () => { throw new Error('boom') }, onPreventUnload() {}, onDidNavigate() {} }) }
  const s = await boot({ unsavedModule: broken, work: { ...NO_WORK, serverRuns: ['r1'] }, pick: { 'Nabla is still working': 'Stop and quit' } })
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.deepEqual(dialogTitles(s), ['Nabla is still working'])            // 도는 일의 확인은 그대로 거쳤다
  assert.deepEqual(s.backendCalls, ['busyWork', 'busyWork', 'stopRuns:r1', 'busyWork'])                       // run 정지 뒤에 다시 셌다
})

// R2 P1 - 채팅 엔진에서 도는 차례(위임 Task · 터미널 대화)는 run 목록에 없다. 끝내기는 그 차례를 묻고, 셈이 답하지 않으면 "아무것도 돌지 않는다" 로 읽지 않고,
// 사람이 고른 뒤 다시 세어 새로 시작된 일을 그 목록으로 다시 묻는다.
test('a chat engine turn alone makes quitting ask, and Cancel keeps it running', async () => {
  const s = await boot({ work: { ...NO_WORK, engineTurns: ['thread-a#run-1'] } })
  s.close()
  await until('the dialog', () => s.dialogs.length === 1)
  await settle()
  assert.equal(s.dialogs[0].options.message, 'Nabla is still working')
  assert.match(s.dialogs[0].options.detail, /1 chat reply in progress\. Quitting interrupts the chat replies\./)
  assert.ok(!s.calls.includes('quit') && !s.calls.includes('hide'))
  s.pick['Nabla is still working'] = 'Stop and quit'
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, ['busyWork', 'busyWork', 'busyWork'])     // 두 번째 끝내기는 고른 뒤 한 번 더 셌다 - 멈출 서버 run 은 없다
})

// D903 - 업데이트를 붙잡지 않는 대화도 끝내기에는 도는 일이다. 앱을 다시 열 때까지 쉰다고 말하고, 묻는 사이에 이어질지가 바뀐 차례로는 다시 묻지 않는다
test('chats that go on by themselves still make quitting ask, and it says they wait until Nabla opens again', async () => {
  const counts = [{ ...NO_WORK, enginePauses: ['thread-a#run-1', 'thread-b#run-2'] },
    { ...NO_WORK, enginePauses: ['thread-a#run-1'], engineTurns: ['thread-b#run-2'] }]
  const s = await boot({ work: () => counts.shift() || { ...NO_WORK }, pick: { 'Nabla is still working': 'Stop and quit' } })
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.equal(s.dialogs.length, 1)
  assert.match(s.dialogs[0].options.detail, /^2 chat replies in progress\. Quitting pauses the chat replies until you open Nabla again\./)
  const t = await boot({ work: { ...NO_WORK, engineTurns: ['thread-c#run-3'], enginePauses: ['thread-a#run-1'] } })
  t.close()
  await until('the dialog', () => t.dialogs.length === 1)
  assert.match(t.dialogs[0].options.detail,
    /^2 chat replies in progress\. Quitting interrupts 1 chat reply and pauses the other chats until you open Nabla again\./)
})

test('a count the chat engine did not answer is not read as idle', async () => {
  const s = await boot({ work: { ...NO_WORK, unknown: ['engine'] } })
  s.close()
  await until('the dialog', () => s.dialogs.length === 1)
  await settle()
  assert.equal(s.dialogs[0].options.message, 'Nabla could not check what is running')
  assert.deepEqual(s.dialogs[0].options.buttons, ['Quit anyway', 'Cancel'])
  assert.match(s.dialogs[0].options.detail, /could not check the chat engine/)
  assert.ok(!s.calls.includes('quit'))
  // 백엔드가 아무것도 답하지 않아도 같다 - 예전에는 묻지 않고 끝냈다
  const silent = await boot({ work: () => { throw new Error('timed out') } })
  silent.close()
  await until('the dialog', () => silent.dialogs.length === 1)
  await settle()
  assert.equal(silent.dialogs[0].options.message, 'Nabla could not check what is running')
  assert.ok(!silent.calls.includes('quit'))
  silent.pick['Nabla could not check what is running'] = 'Quit anyway'
  silent.close()
  await until('the quit', () => silent.calls.includes('quit'))
})

test('work that started while the person was answering is asked about again before anything stops', async () => {
  const counts = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'], engineTurns: ['thread-b#run-2'] },
    { ...NO_WORK, serverRuns: ['r1'], engineTurns: ['thread-b#run-2'] }]
  const s = await boot({ work: () => counts.shift() || { ...NO_WORK }, pick: { 'Nabla is still working': 'Stop and quit' } })
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.equal(s.dialogs.length, 2)                                          // 새 차례가 든 목록으로 한 번 더 물었다
  assert.match(s.dialogs[0].options.detail, /^1 run in progress\./)
  assert.match(s.dialogs[1].options.detail, /^1 run in progress and 1 chat reply in progress\./)
  assert.doesNotMatch(s.dialogs[1].options.detail, /already stopped/)          // 아직 아무것도 멈추지 않았다
  assert.deepEqual(s.backendCalls, ['busyWork', 'busyWork', 'busyWork', 'stopRuns:r1', 'busyWork'])
  // 두 번째 물음에서 취소하면 아무것도 멈추지 않는다
  const later = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'], engineTurns: ['thread-c#run-3'] }]
  const t = await boot({ work: () => later.shift() || { ...NO_WORK, serverRuns: ['r1'], engineTurns: ['thread-c#run-3'] } })
  t.pick['Nabla is still working'] = 'Stop and quit'
  const asked = t.dialogs.length
  const original = t.pick
  let n = 0
  t.pick = new Proxy(original, { get: (o, key) => (key === 'Nabla is still working' ? (n++ === 0 ? 'Stop and quit' : 'Cancel') : o[key]) })
  t.close()
  await until('both questions', () => t.dialogs.length === asked + 2)
  await settle()
  assert.ok(!t.calls.includes('quit') && !t.backendCalls.some((c) => c.startsWith('stopRuns')))
})

// E P3 · 감사 67 - 마지막 셈은 run 을 멈춘 뒤, Discard 의 정리와 끝내기 바로 앞이다. 본 목록의 run 을 멈추는 동안(최대 15초) 시작된 일은 목록 없이 끊지 않고, 끝내는
// 중을 거둔 뒤(창을 다시 보인다) 그 목록으로 다시 묻는다. 거기서 취소하면 끝내지 않고, 저장하지 않은 작업도 버려지지 않는다(D492 5)
test('work that starts while the runs stop is asked about before anything is discarded or the app quits', async () => {
  const counts = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'] }]
  const s = await boot({ work: () => counts.shift() || { ...NO_WORK, engineTurns: ['thread-d#run-4'] }, pick: { 'Nabla is still working': 'Stop and quit' } })
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.equal(s.dialogs.length, 2)                                          // run 을 멈추는 동안 엔진의 새 차례가 시작됐다 - 그 목록으로 다시 물었다
  assert.match(s.dialogs[1].options.detail, /^1 chat reply in progress./)
  assert.deepEqual(s.backendCalls, ['busyWork', 'busyWork', 'stopRuns:r1', 'busyWork', 'busyWork'])
  assert.ok(s.calls.lastIndexOf('show') > s.calls.indexOf('hide'))           // 숨긴 창을 다시 보이고 물었다
  // 두 번째 물음에서 취소하면 끝내지 않고 창이 남는다
  const again = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'] }]
  let n = 0
  const t = await boot({ work: () => again.shift() || { ...NO_WORK, engineTurns: ['thread-e#run-5'] } })
  t.pick = new Proxy(t.pick, { get: (o, key) => (key === 'Nabla is still working' ? (n++ === 0 ? 'Stop and quit' : 'Cancel') : o[key]) })
  t.close()
  await until('both questions', () => t.dialogs.length === 2)
  await settle()
  assert.ok(!t.calls.includes('quit'))
  // 다시 묻는 물음은 사람이 고른 run 이 이미 멈췄고 취소해도 그대로라고 말한다(감사 67 재검토 P3)
  assert.match(t.dialogs[1].options.detail, /The run you chose to stop was already stopped, even if you cancel\. You can resume it later\./)
  assert.doesNotMatch(t.dialogs[0].options.detail, /already stopped/)
  // Discard 를 고른 뒤 run 을 멈추는 동안 시작된 차례 - 다시 묻는 물음에서 취소하면 정리를 시키지 않는다(D492 5: 뒤에서 취소하면 아무것도 버려지지 않는다)
  const during = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'] }]
  let m = 0
  const u = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : kind === 'discard' ? { ok: true } : undefined),
    work: () => during.shift() || { ...NO_WORK, engineTurns: ['thread-f#run-6'] },
    pick: { 'Nabla has unsaved work': 'Discard' },
  })
  u.pick = new Proxy(u.pick, { get: (o, key) => (key === 'Nabla is still working' ? (m++ === 0 ? 'Stop and quit' : 'Cancel') : o[key]) })
  u.close()
  await until('the second running-work question', () => u.dialogs.length === 3)
  await settle()
  assert.deepEqual(dialogTitles(u), ['Nabla has unsaved work', 'Nabla is still working', 'Nabla is still working'])
  assert.deepEqual(kinds(u), ['query'])                                      // 아무것도 버려지지 않았다
  assert.deepEqual(u.backendCalls, ['busyWork', 'busyWork', 'stopRuns:r1', 'busyWork'])
  assert.ok(!u.calls.includes('quit'))
})

// R6-C 10 - 고른 run 이 시간 안에 멈추지 않았으면(stopRuns 가 false) 다시 묻는 물음은 그 run 이 멈췄다고 말하지 않는다 - 그 run 은 아직 도는 일로 보인다
test('asking again after runs that did not stop in time never says they were stopped', async () => {
  const counts = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'] }]
  let n = 0
  const s = await boot({ work: () => counts.shift() || { ...NO_WORK, serverRuns: ['r1'], engineTurns: ['thread-g#run-7'] } })
  s.runsStop = false
  s.pick = new Proxy(s.pick, { get: (o, key) => (key === 'Nabla is still working' ? (n++ === 0 ? 'Stop and quit' : 'Cancel') : o[key]) })
  s.close()
  await until('both questions', () => s.dialogs.length === 2)
  await settle()
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, ['busyWork', 'busyWork', 'stopRuns:r1', 'busyWork'])
  assert.match(s.dialogs[1].options.detail, /^1 run in progress and 1 chat reply in progress\./)
  assert.doesNotMatch(s.dialogs[1].options.detail, /already stopped/)
})

// 감사 67 재검토 P3 - 끝내기를 아직 거둘 수 있는 동안(run 을 멈추는 중, 마지막 셈 앞)의 창 밖 끝내기(트레이 · 메뉴 · 로그오프)는 그 셈을 건너뛰고 백엔드를
// 끝내지 않는다 - 도는 끝내기가 정한다. 그 셈이 새 일을 보면 다시 묻고, 그 물음은 고른 run 들이 이미 멈췄다고 말한다
test('a quit from outside the window while the runs stop waits for the last count, and asking again says the runs were already stopped', async () => {
  const counts = [{ ...NO_WORK, serverRuns: ['r1', 'r2'] }, { ...NO_WORK, serverRuns: ['r1', 'r2'] }]
  let outside = null
  let n = 0
  let s = null
  s = await boot({
    work: () => {
      const next = counts.shift()
      if (next) return next
      if (!outside) {                                                        // run 을 멈춘 직후, 마지막 셈 앞에 창 밖에서 끝내기를 청했다
        outside = s.event()
        s.appHandlers['before-quit'](outside)
      }
      return { ...NO_WORK, engineTurns: ['thread-i#run-9'] }
    },
  })
  s.pick = new Proxy(s.pick, { get: (o, key) => (key === 'Nabla is still working' ? (n++ === 0 ? 'Stop and quit' : 'Cancel') : o[key]) })
  s.close()
  await until('the second question', () => s.dialogs.length === 2)
  await settle()
  assert.equal(outside.prevented, 1)
  assert.ok(!s.backendCalls.includes('stop'), 'the backend was not shut down before the last count')
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, ['busyWork', 'busyWork', 'stopRuns:r1,r2', 'busyWork'])
  assert.match(s.dialogs[1].options.detail, /^1 chat reply in progress\./)
  assert.match(s.dialogs[1].options.detail, /The 2 runs you chose to stop were already stopped, even if you cancel\. You can resume them later\./)
})

// 감사 61/67 재검토 P2 - 정리(Discard)는 마지막 셈이 목록을 덮은 뒤에만 시킨다. 정리 뒤에는 다시 세지 않는다 - 다시 세어 묻고 그 물음에서 취소하면 이미 버린 작업을
// 되돌릴 수 없어 D492 5 가 깨진다. 정리하는 동안(DISCARD_WAIT_MS 까지) 시작된 차례는 끊긴다(D659 7 의 남는 틈)
test('a discard runs only after the last count, so no later question can cancel a quit whose unsaved work is gone', async () => {
  let late = { ...NO_WORK }
  const s = await boot({
    renderer: (kind) => {
      if (kind === 'query') return { items: [studio] }
      if (kind === 'discard') { late = { ...NO_WORK, engineTurns: ['thread-g#run-7'] }; return { ok: true } }
      return undefined
    },
    work: () => late,
    pick: { 'Nabla has unsaved work': 'Discard', 'Nabla is still working': 'Cancel' },
  })
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  await settle()
  assert.deepEqual(dialogTitles(s), ['Nabla has unsaved work'])               // 정리 뒤에 다시 묻지 않았다 - 버린 뒤의 취소는 없다
  assert.deepEqual(kinds(s), ['query', 'discard'])
  assert.deepEqual(s.backendCalls, ['busyWork'])                             // 셈은 정리 앞에 한 번이다
})

// 감사 67 재검토 P3 - run 을 멈추는 동안(끝내기를 아직 거둘 수 있다)의 재실행은 relaunch 를 바로 걸지 않는다. Electron 은 relaunch 를 거두지 못한다.
// 끝내기가 그대로 정해지면 그때 한 번 걸고, 거두면 다시 묻는 창이 앱을 보이므로 걸지 않는다(그 창에서 다시 끝내기를 골라도 사람은 이미 앱을 봤다)
test('launching again while the runs stop arms a relaunch only if that quit goes through', async () => {
  for (const [late, second] of [[false, null], [true, 'Cancel'], [true, 'Stop and quit']]) {
    const label = late ? `new work, then ${second}` : 'no new work'
    let n = 0
    let s = null
    const counts = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'] }]
    s = await boot({
      work: () => {
        const next = counts.shift()
        if (next) return next
        if (n === 1) s.appHandlers['second-instance']()                  // run 을 멈춘 직후, 마지막 셈 앞에 다시 실행했다
        return late ? { ...NO_WORK, engineTurns: ['thread-h#run-8'] } : { ...NO_WORK }
      },
    })
    s.pick = new Proxy(s.pick, { get: (o, key) => (key === 'Nabla is still working' ? (n++ === 0 ? 'Stop and quit' : second) : o[key]) })
    s.close()
    if (second === 'Cancel') {
      await until('the second question', () => s.dialogs.length === 2)
      await settle()
      assert.ok(!s.calls.includes('quit'), label)
      assert.ok(!s.calls.includes('relaunch'), `${label}: a withdrawn quit leaves no relaunch queued`)
      assert.ok(s.calls.lastIndexOf('show') > s.calls.indexOf('hide'), label)   // 다시 묻는 창이 앱을 보였다
      s.pick = { 'Nabla has unsaved work': 'Cancel', 'Nabla is still working': 'Stop and quit' }
      s.work = { ...NO_WORK }
      s.close()                                                              // 그 뒤의 평범한 끝내기는 다시 띄우지 않는다
      await until('the later quit', () => s.calls.includes('quit'))
      assert.ok(!s.calls.includes('relaunch'), `${label}: the later quit does not restart Nabla`)
      continue
    }
    await until('the quit', () => s.calls.includes('quit'))
    await settle()
    assert.equal(s.dialogs.length, late ? 2 : 1, label)
    assert.deepEqual(s.calls.filter((c) => c === 'relaunch'), late ? [] : ['relaunch'], label)
    if (!late) assert.ok(s.calls.indexOf('relaunch') < s.calls.indexOf('quit'), label)
  }
})

// D725 - 다시 띄울 때 처음의 실행 인자를 그대로 쓰면, 화면이 이미 가져간 페어링 링크가 또 창을 연다
test('restarting Nabla does not open a pairing link a second time', async (t) => {
  const argv = process.argv
  t.after(() => { process.argv = argv })
  const link = `nabla-pair://relay/v1/dev_${'a'.repeat(26)}/K7QM4XT9`
  process.argv = ['Nabla.exe', '--', link]
  const restart = async ({ taken }) => {
    const s = await boot({ pick: { "Nabla's backend stopped": 'Restart Nabla' } })
    if (taken) assert.equal(await s.invoke('pair:take'), link)
    s.backendExited({ code: 1 })
    await until('the restart', () => s.calls.includes('relaunch'))
    return s.relaunchOptions
  }
  assert.deepEqual(await restart({ taken: true }), { args: ['--'] })
  assert.deepEqual(await restart({ taken: false }), { args: ['--', link] })
})

// D659 7 - 데스크톱의 Chat 은 엔진 화면이라 거기서 연 대화는 Nabla 의 기록이 없다. 백엔드가 그 차례를 확인하지 못했다고 하면(`engineUnchecked`) 끝내기는
// 아무것도 돌지 않는다고 보지 않고 그 사실을 말하며 묻고, 그 수가 사람이 본 것보다 늘면 다시 묻는다.
test('chat engine turns the backend could not check make quitting ask, and a larger count asks again', async () => {
  const s = await boot({ work: { ...NO_WORK, engineTurns: [], engineUnchecked: 1 } })
  s.close()
  await until('the dialog', () => s.dialogs.length === 1)
  await settle()
  assert.equal(s.dialogs[0].options.message, 'Nabla could not check what is running')
  assert.deepEqual(s.dialogs[0].options.buttons, ['Quit anyway', 'Cancel'])
  assert.match(s.dialogs[0].options.detail, /cannot check 1 chat conversation in the chat engine, such as one started in the Chat tab/)
  // 왜 묻는가를 말한다 - 엔진이 그 대화가 끝났는지 아직 알려 주지 못한다(D659 7)
  assert.match(s.dialogs[0].options.detail, /Chat tab. The chat engine cannot yet tell Nabla whether it has finished, so a reply may still be in progress there and quitting would interrupt it./)
  assert.ok(!s.calls.includes('quit'))
  const counts = [{ ...NO_WORK, engineUnchecked: 1 }, { ...NO_WORK, engineUnchecked: 2 }, { ...NO_WORK, engineUnchecked: 2 }]
  const t = await boot({ work: () => counts.shift() || { ...NO_WORK, engineUnchecked: 2 },
    pick: { 'Nabla could not check what is running': 'Quit anyway' } })
  t.close()
  await until('the quit', () => t.calls.includes('quit'))
  assert.equal(t.dialogs.length, 2)                                          // 묻는 사이에 Chat 에서 새 대화가 시작됐다 - 그 수로 다시 물었다
  assert.match(t.dialogs[1].options.detail, /cannot check 2 chat conversations in the chat engine, such as one started in the Chat tab. The chat engine cannot yet tell Nabla whether they have finished,/)
})

test('a backend that already ended has nothing left to interrupt, so quitting does not ask', async () => {
  const s = await boot({ work: { ...NO_WORK, engineTurns: ['thread-a#run-1'] } })
  s.backendAlive = false
  s.close()
  await until('the quit', () => s.calls.includes('quit'))
  assert.deepEqual(s.dialogs, [])
  assert.deepEqual(s.backendCalls, [])
})

// WP49 - 컨트롤러만으로는 알 수 없는 진짜 main.js 의 지원 판정 · IPC 프레임 문 · 수명 연결을 잰다.
test('keep-awake is on by default only in packaged shells and preserves other persisted fields', async () => {
  const s = await boot({ packaged: true, awakeSaved: { otherChoice: 'preserve' } })
  assert.equal(s.windowOptions.webPreferences.backgroundThrottling, false)
  assert.deepEqual(await s.invoke('keep-awake:get'), { supported: true, enabled: true, active: false })
  await s.invoke('keep-awake:working', { working: true })
  assert.deepEqual(s.powerCalls, [['start', 'prevent-app-suspension', 0]])
  await s.invoke('keep-awake:enabled', { enabled: false })
  assert.equal(s.blockers.size, 0)
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(s.userData, 'keep-awake.json'), 'utf8')), { otherChoice: 'preserve', enabled: false })
  s.appHandlers['will-quit']()

  const dev = await boot({ awakeSaved: { enabled: false } })
  assert.equal(dev.windowOptions.webPreferences.backgroundThrottling, true)
  assert.deepEqual(await dev.invoke('keep-awake:get'), { supported: false, enabled: true, active: false })
  await dev.invoke('keep-awake:working', { working: true })
  await dev.invoke('keep-awake:enabled', { enabled: true })
  assert.deepEqual(dev.powerCalls, [])
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(dev.userData, 'keep-awake.json'), 'utf8')), { enabled: false })
})

test('keep-awake reloads an opt-out and treats malformed local settings as the on default', async () => {
  const optedOut = await boot({ packaged: true, awakeSaved: { enabled: false } })
  await optedOut.invoke('keep-awake:working', { working: true })
  assert.deepEqual(await optedOut.invoke('keep-awake:get'), { supported: true, enabled: false, active: false })
  assert.deepEqual(optedOut.powerCalls, [])
  const malformed = await boot({ packaged: true, awakeSaved: '{broken json' })
  assert.deepEqual(await malformed.invoke('keep-awake:get'), { supported: true, enabled: true, active: false })
})

test('all keep-awake requests require the actual app webContents and its top-level app document', async () => {
  const s = await boot({ packaged: true })
  const frame = { parent: null, url: `${ORIGIN}/` }
  for (const event of [
    { sender: {}, senderFrame: frame },
    { senderFrame: { ...frame, parent: {} } },
    { senderFrame: { ...frame, url: 'https://example.invalid/' } },
    { senderFrame: { ...frame, url: `${ORIGIN}/other` } },
    { senderFrame: null },
  ]) {
    for (const [channel, payload] of [['keep-awake:get'], ['keep-awake:enabled', { enabled: false }], ['keep-awake:working', { working: true }]]) {
      assert.throws(() => s.invoke(channel, payload, event), /not allowed/)
    }
  }
  assert.deepEqual(s.powerCalls, [])
  assert.ok(!fs.existsSync(path.join(s.userData, 'keep-awake.json')))
  assert.deepEqual(await s.invoke('keep-awake:get'), { supported: true, enabled: true, active: false })
})

test('keep-awake survives pending navigation and clears only when a new main document commits', async () => {
  const s = await boot({ packaged: true })
  await s.invoke('keep-awake:working', { working: true })
  s.window.webContents.emit('did-start-navigation', { isMainFrame: false, isSameDocument: false })
  s.window.webContents.emit('did-start-navigation', { isMainFrame: true, isSameDocument: true })
  s.window.hide()
  assert.equal(s.blockers.size, 1)
  s.window.webContents.emit('did-start-navigation', { isMainFrame: true, isSameDocument: false })
  assert.equal(s.blockers.size, 1) // beforeunload 에서 취소될 수 있는 시점에는 놓지 않는다.
  s.window.webContents.emit('did-navigate')
  assert.equal(s.blockers.size, 0)
  assert.deepEqual(s.powerCalls, [['start', 'prevent-app-suspension', 0], ['stop', 0]])
  assert.equal((await s.invoke('keep-awake:get')).enabled, true)
})

for (const event of ['render-process-gone', 'destroyed']) {
  test(`keep-awake releases on webContents ${event}`, async () => {
    const s = await boot({ packaged: true })
    await s.invoke('keep-awake:working', { working: true })
    s.window.webContents.emit(event)
    assert.equal(s.blockers.size, 0)
    assert.equal((await s.invoke('keep-awake:get')).active, false)
  })
}

test('keep-awake remains held when quitting is cancelled and is released once quitting is committed', async () => {
  const s = await boot({ packaged: true, renderer: (kind) => kind === 'query' ? { items: [studio] } : { ok: true } })
  await s.invoke('keep-awake:working', { working: true })
  s.close()
  await until('the cancelled quit dialog', () => s.dialogs.length === 1)
  await settle()
  assert.equal(s.blockers.size, 1)
  assert.ok(!s.calls.includes('quit'))
  s.pick['Nabla has unsaved work'] = 'Discard'
  s.close()
  await until('the committed quit', () => s.calls.includes('quit'))
  s.appHandlers['before-quit'](s.event())
  assert.equal(s.blockers.size, 0)
  await s.invoke('keep-awake:working', { working: true })
  s.appHandlers['will-quit']()
  assert.deepEqual(s.powerCalls, [['start', 'prevent-app-suspension', 0], ['stop', 0]])
})

test('backend exit and update shutdown release keep-awake and reject stale activity reacquisition', async () => {
  const failed = await boot({ packaged: true })
  await failed.invoke('keep-awake:working', { working: true })
  failed.backendAlive = false
  failed.backendExited({ code: 1 })
  assert.equal(failed.blockers.size, 0)
  await failed.invoke('keep-awake:working', { working: true })
  assert.equal(failed.blockers.size, 0)

  const updating = await boot({ packaged: true })
  await updating.invoke('keep-awake:working', { working: true })
  updating.installDeps().beginQuit()
  assert.equal(updating.blockers.size, 0)
  await updating.invoke('keep-awake:working', { working: true })
  assert.equal(updating.blockers.size, 0)
  assert.deepEqual(updating.powerCalls, [['start', 'prevent-app-suspension', 0], ['stop', 0]])
})

test('cache clear failure leaves the version marker pending', async () => {
  const state = await boot({ clearCache: async () => { throw new Error('busy') } })
  assert.equal(fs.existsSync(path.join(state.userData, 'last-version.json')), false)
  const next = await boot()
  assert.equal(JSON.parse(fs.readFileSync(path.join(next.userData, 'last-version.json'))).version, '0.3.0')
})

// ── 손으로 연 설치 프로그램이 떠 있는 앱을 닫는 흐름(D903) ────────────────────────────────────────────────────────────────────────────

async function openInstallWaiter(t, s) {
  const { pipePath } = require('../src/close-for-install.js')
  const id = crypto.randomUUID()
  const target = pipePath(id)
  const events = []
  let peer = null
  const server = net.createServer((socket) => {
    peer = socket
    events.push('connected')
    socket.setEncoding('utf8')
    socket.on('data', (chunk) => {
      const word = chunk.trim()
      if (word) events.push(word)
    })
    socket.on('error', () => {})
  })
  await new Promise((resolve) => server.listen(target, resolve))
  t.after(() => {
    if (peer && !peer.destroyed) peer.destroy()
    if (server.listening) server.close()
    if (process.platform !== 'win32') fs.rmSync(target, { force: true })
  })
  s.appHandlers['second-instance']({}, ['Nabla.exe', '--close-for-install'], '', { closeForInstall: id })
  return { events }
}

test('close-for-install quits at once when nothing would be interrupted, including chats that resume on their own', async (t) => {
  const s = await boot({ work: { ...NO_WORK, enginePauses: ['thread-a#run-1'] } })
  const { events } = await openInstallWaiter(t, s)
  await until('the quit', () => s.calls.includes('quit'))
  await settle()
  assert.deepEqual(s.dialogs, [])
  assert.ok(s.backendCalls.includes('restStart:90'))
  assert.ok(s.backendCalls.includes('stop'))
  assert.deepEqual(events, ['connected'])
})

test('close-for-install asks about work that would be cut (without mentioning resuming chats), Cancel sends stays, and confirming closes', async (t) => {
  const s = await boot({
    work: { ...NO_WORK, serverRuns: ['r1'], enginePauses: ['thread-a#run-1'] },
    pick: { 'Nabla is still working': 'Cancel' },
  })
  const first = await openInstallWaiter(t, s)
  await until('stays reply', () => first.events.includes('stays'))
  await settle()
  assert.equal(s.dialogs.length, 1)
  assert.match(s.dialogs[0].options.detail, /^1 run in progress\./)
  assert.doesNotMatch(s.dialogs[0].options.detail, /until you open Nabla again/)
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, ['busyWork'])

  s.pick['Nabla is still working'] = 'Stop and quit'
  const second = await openInstallWaiter(t, s)
  await until('the quit', () => s.calls.includes('quit'))
  await settle()
  assert.deepEqual(second.events, ['connected'])
  assert.ok(s.backendCalls.includes('stopRuns:r1'))
  assert.ok(s.backendCalls.includes('restStart:90'))
  assert.ok(s.backendCalls.includes('stop'))
})

test('close-for-install keeps the app open and sends stays when unsaved work is cancelled', async (t) => {
  const s = await boot({
    renderer: (kind) => (kind === 'query' ? { items: [studio] } : undefined),
    pick: { 'Nabla has unsaved work': 'Cancel' },
  })
  const { events } = await openInstallWaiter(t, s)
  await until('stays reply', () => events.includes('stays'))
  await settle()
  assert.deepEqual(dialogTitles(s), ['Nabla has unsaved work'])
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, ['busyWork'])
})

test('closing the window while close-for-install waits for chats to rest finishes at once', async (t) => {
  const RESTING = { status: 200, json: { state: 'resting', waiting: 1 } }
  const s = await boot({ rest: { start: () => RESTING, status: () => RESTING } })
  const { events } = await openInstallWaiter(t, s)
  await until('rest to begin', () => s.backendCalls.includes('restStart:90'))
  await settle()
  assert.ok(!s.calls.includes('quit'))
  s.close()
  await until('the quit after closing the window', () => s.calls.includes('quit'))
  await settle()
  assert.deepEqual(events, ['connected'])
  assert.ok(!s.backendCalls.includes('restCancel'))
  assert.ok(s.backendCalls.includes('stop'))
})

test('close-for-install sends unknown when running work cannot be counted', async (t) => {
  const s = await boot({ work: { ...NO_WORK, unknown: ['engine'] } })
  const { events } = await openInstallWaiter(t, s)
  await until('unknown reply', () => events.includes('unknown'))
  await settle()
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.dialogs, [])
})

test('an update in the app goes first, and an installer opened by hand goes away', async (t) => {
  const s = await boot()
  s.updaterInstalling = true
  const { events } = await openInstallWaiter(t, s)
  await until('stays reply', () => events.includes('stays'))
  await settle()
  assert.ok(!s.calls.includes('quit'))
  assert.deepEqual(s.backendCalls, [])
})

test('an installer opened while Nabla already asks about quitting follows that answer', async (t) => {
  for (const [answer, closes] of [['Cancel', false], ['Stop and quit', true]]) {
    const pressed = Promise.withResolvers()
    const s = await boot({ work: { ...NO_WORK, terminalIds: ['t1'] }, pick: { 'Nabla is still working': pressed.promise } })
    s.close()
    await until('the question', () => s.dialogs.length === 1)
    const { events } = await openInstallWaiter(t, s)
    await until('the connection', () => events.includes('connected'))
    await settle()
    assert.deepEqual(events, ['connected'], 'nothing is said while the question is open')
    assert.equal(s.dialogs.length, 1, 'the same work is not asked about twice')
    pressed.resolve(answer)
    await until('the outcome', () => (closes ? s.calls.includes('quit') : events.includes('stays')))
    await settle()
    assert.deepEqual(events, closes ? ['connected'] : ['connected', 'stays'])
    assert.equal(s.calls.includes('quit'), closes)
  }
})

test('an installer opened while a quit stops its runs goes away when that quit is taken back', async (t) => {
  const counts = [{ ...NO_WORK, serverRuns: ['r1'] }, { ...NO_WORK, serverRuns: ['r1'] }]
  const answers = ['Stop and quit', 'Cancel']
  let waiter = null
  const s = await boot({
    work: async () => {
      if (counts.length) return counts.shift()
      waiter ||= await openInstallWaiter(t, s)       // run 을 멈춘 뒤의 마지막 셈이다 - 끝내기를 아직 거둘 수 있다
      return { ...NO_WORK, engineTurns: ['thread-z#run-1'] }
    },
  })
  Object.defineProperty(s.pick, 'Nabla is still working', { get: () => answers.shift() })
  s.close()
  await until('stays reply', () => Boolean(waiter) && waiter.events.includes('stays'))
  await settle()
  assert.equal(s.dialogs.length, 2)
  assert.deepEqual(waiter.events, ['connected', 'stays'])
  assert.ok(!s.calls.includes('quit'))
})

test('an installer opened while Nabla is already closing waits without a word', async (t) => {
  const s = await boot()
  s.installDeps().beginQuit()
  const { events } = await openInstallWaiter(t, s)
  await until('the connection', () => events.includes('connected'))
  await settle()
  assert.deepEqual(events, ['connected'])
  assert.ok(!s.calls.includes('relaunch'))
})

test('launching with --close-for-install runs the waiter after userData and exits with its code without starting the app', async (t) => {
  const argv = process.argv
  t.after(() => { process.argv = argv })
  process.argv = ['Nabla.exe', '--close-for-install']
  const userData = fs.mkdtempSync(path.join(TMP, 'close-flag-'))
  const events = []
  let lockedData = null
  fakes = {
    electron: {
      app: Object.assign(new EventEmitter(), {
        isPackaged: false,
        userAgentFallback: 'Mozilla/5.0 Electron/43',
        commandLine: { appendSwitch() {} },
        requestSingleInstanceLock: (data) => { events.push('lock'); lockedData = data; return true },
        whenReady: () => { events.push('whenReady'); return Promise.resolve() },
        getName: () => 'Nabla Dev',
        getVersion: () => '0.3.0',
        setPath: (name) => events.push(['setPath', name]),
        getPath: () => userData,
        quit: () => events.push('quit'),
        exit: (code) => events.push(['exit', code]),
        relaunch: () => events.push('relaunch'),
        on() { return this },
      }),
      BrowserWindow: class { constructor() { events.push('window') } },
      Menu: { setApplicationMenu() {} },
      dialog: { showMessageBox: async () => ({ response: 0 }), showErrorBox() {} },
      ipcMain: { handle() {}, on() {} },
      powerSaveBlocker: { start: () => 0, stop() {} },
      session: { defaultSession: { setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, setUserAgent() {} } },
      shell: { openPath: async () => '' },
    },
    local: {
      './backend': { endProcess: async () => true, getJson: async () => ({ json: {} }), startBackend: () => { events.push('backend'); throw new Error('must not start') } },
      './layout': {
        identity: () => ({ flavor: 'dev', port: 47219, dataFolder: 'Nabla Dev' }),
        appUserModelId: () => null,
        codeLayout: () => ({ python: 'python', appDir: TMP, dist: TMP, seed: TMP, testSwitch: false }),
        dataRoot: () => path.join(userData, 'data'),
        browserProfile: () => path.join(userData, 'browser'),
        engineHome: () => path.join(userData, 'engine'),
        labsHome: () => path.join(userData, 'labs'),
        useTestRoot: () => null,
      },
      './log': { createLogger: () => { events.push('log'); return { info() {}, warn() {}, error() {} } } },
      './browser/tabs': { createBrowserTabs: () => ({ flush: async () => {}, hideAll() {}, openFromApp() {} }) },
      './updater': { createUpdater: () => ({ start() {}, takePending: () => null, isInstalling: () => false }) },
    },
  }
  for (const file of [MAIN, GLUE, CORE]) delete require.cache[file]
  require(MAIN)
  await until('exit(0)', () => events.some((e) => Array.isArray(e) && e[0] === 'exit'))
  assert.deepEqual(events, [['setPath', 'userData'], 'lock', ['exit', 0]])
  assert.ok(lockedData && typeof lockedData.closeForInstall === 'string')
})
