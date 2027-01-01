// 업데이트 접착층(D489) — 한 번 눌러 받고 이어서 설치하는 길을 진짜 `updater.js` 로 잰다. electron 과 electron-updater 는 가짜를 끼운다
// (`Module._load` 를 가로채 `require` 가 가짜를 받는다 - 이 파일의 프로세스에만 걸린다). 전이는 `updater.test.mjs`(코어)가, 여기는 접착을 잰다:
// IPC 문 · 이벤트가 전이가 되는 길 · 받기가 설치로 이어지는 유일한 길 · 두 번 눌러도 한 번 · 도는 일이 있으면 보류 · 시험 손잡이.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import fs from 'node:fs'
import Module, { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { after, afterEach, test } from 'node:test'

const require = createRequire(import.meta.url)
const UPDATER = require.resolve('../src/updater.js')
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-update-flow-'))

let fakes = null
const realLoad = Module._load
Module._load = function patched(request, ...rest) {
  if (fakes && (request === 'electron' || request === 'electron-updater')) return fakes[request]
  return realLoad.call(this, request, ...rest)
}
// 시험이 어디서 실패하든 끝나지 않은 가짜 받기를 거절시키고 붙잡아 둔 재확인을 풀어 접착층의 타이머(받기 감시 5초 · 확인 상한 90초)가
// 프로세스를 붙잡지 않게 한다
const rigs = []
afterEach(() => {
  for (const r of rigs.splice(0)) {
    for (const gate of r.downloads) gate.reject(new Error('the test is over'))
    for (const gate of r.checkGates) gate.resolve(false)
  }
})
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
function deferred() {
  let resolve
  let reject
  const promise = new Promise((a, b) => { resolve = a; reject = b })
  return { promise, resolve, reject }
}

const NO_WORK = { serverRuns: [], cliRuns: 0, terminals: 0, terminalIds: [], unknown: [] }

// 가짜 셸 한 벌 - 진짜 `createUpdater` 가 가짜 electron · electron-updater 와 가짜 백엔드 의존성 위에서 돈다.
// offer: false 면 피드에 새 판이 없다. testSwitch: 시험 정체성 설치본인 척(무인 손잡이의 문). holdRechecks: 시작 때의 첫 확인 뒤의 확인은
// 시험이 문(`checkGates`)을 열어 줄 때까지 끝나지 않는다 - 열 때 넘긴 값(참 · 거짓)이 "새 판이 아직 있는가" 이다. checkError: 확인이 그 오류로 끝난다. page: 스스로
// 설치하지 않는 맥 앱(D832)인 척 - 연 페이지는 `opened` 에 센다.
function rig({ offer = true, offerNotes = undefined, version = '0.3.0', userDataDir = null, work = NO_WORK, testSwitch = false, holdRechecks = false, unsaved = null, checkError = null,
  page = false, platform = 'win32', rest = null } = {}) {
  const userData = userDataDir || fs.mkdtempSync(path.join(TMP, 'user-'))
  const installerPath = path.join(userData, 'update.exe')
  fs.writeFileSync(installerPath, 'installer')
  const handlers = new Map()
  const pushes = []
  const logs = []
  const downloads = []
  const checkGates = []
  let checks = 0
  const state = { work: { ...work } }
  const depCalls = []
  const autoUpdater = Object.assign(new EventEmitter(), {
    calls: [],
    installerPath,
    async checkForUpdates() {
      this.calls.push('check')
      checks += 1
      this.emit('checking-for-update')
      if (checkError) throw checkError
      let found = offer
      if (holdRechecks && checks > 1) {
        const gate = deferred()
        checkGates.push(gate)
        found = await gate.promise
      }
      if (found) this.emit('update-available', { version: '0.3.1', releaseNotes: offerNotes })
      else this.emit('update-not-available', { version: '0.3.0' })
      return { updateInfo: { version: found ? '0.3.1' : '0.3.0', releaseNotes: found ? offerNotes : undefined } }
    },
    // 받기는 시험이 문을 열어 줄 때까지 머문다 - 그 사이에 진행률을 보내고 상태를 본다
    async downloadUpdate() {
      const gate = deferred()
      this.calls.push('download')
      downloads.push(gate)
      await gate.promise
      this.emit('update-downloaded', { version: '0.3.1', releaseNotes: offerNotes })     // 진짜처럼 약속이 풀리기 전에 알린다
      return [installerPath]
    },
    quitAndInstall(...args) { this.calls.push(['quitAndInstall', ...args]) },
  })
  fakes = {
    electron: {
      app: { getVersion: () => version, isPackaged: true, getPath: () => userData, on: () => {} },
      ipcMain: { handle: (channel, fn) => handlers.set(channel, fn) },
      powerMonitor: { on: () => {} },
    },
    'electron-updater': { autoUpdater, NsisUpdater: class extends EventEmitter {
      async checkForUpdates() { this.emit('update-not-available'); return {} }
    }, CancellationToken: class { cancel() {} } },
  }
  delete require.cache[UPDATER]
  const { createUpdater } = require(UPDATER)
  const deps = {
    backendAlive: () => true,
    busyWork: async () => { depCalls.push('busyWork'); return state.work },
    stopRuns: async (ids) => { depCalls.push(`stopRuns:${ids.join(',')}`); return true },
    flushState: async () => { depCalls.push('flushState') },
    ...(rest ? {
      restStart: async (seconds) => { depCalls.push(`restStart:${seconds}`); return rest.start(seconds) },
      restStatus: async () => { depCalls.push('restStatus'); return rest.status() },
      restCancel: async () => { depCalls.push('restCancel') },
    } : {}),
    // 저장하지 않은 작업의 물음(D492) - 시험이 주면 그 답을 돌려준다. 없으면 이 의존성도 없다(업데이트 코어는 있을 때만 묻는다)
    ...(unsaved ? { confirmUnsaved: async () => { depCalls.push('confirmUnsaved'); return unsaved() } } : {}),
    beginQuit: () => { depCalls.push('beginQuit') },
    stopBackend: async () => { depCalls.push('stopBackend'); return { code: 0 } },
    killTree: async () => { depCalls.push('killTree') },
    portFree: async () => true,
    // 코어의 기다림(저장 상한 3초 등)이 시험 프로세스를 붙잡지 않게 - 풀리지 않은 타이머는 unref 한다
    sleep: (ms) => new Promise((resolve) => { setTimeout(resolve, ms).unref() }),
  }
  const installFailures = []
  const opened = []
  const log = {
    info: () => {},
    warn: (...a) => logs.push(['warn', ...a]),
    error: (...a) => logs.push(['error', ...a]),
  }
  const updater = createUpdater({
    log,
    testSwitch,
    isAppSender: (event) => event && event.trusted === true,
    send: (channel, payload) => pushes.push({ channel, payload }),
    installDeps: () => deps,
    onChange: () => {},
    onInstallFailed: (why) => installFailures.push(why),
    platform,
    ...(page ? { openPage: async () => { opened.push('page') } } : {}),
  })
  const status = () => pushes.filter((p) => p.channel === 'updater:status').map((p) => p.payload).at(-1) ?? updater.status()
  const made = {
    updater, autoUpdater, downloads, checkGates, depCalls, pushes, logs, installFailures, opened, userData, status,
    work: state.work,
    invoke: (channel, ...args) => handlers.get(channel)({ trusted: true }, ...args),
    stranger: (channel, ...args) => handlers.get(channel)({ trusted: false }, ...args),
    handlers,
    handedOver: () => autoUpdater.calls.filter((c) => Array.isArray(c) && c[0] === 'quitAndInstall'),
  }
  rigs.push(made)
  return made
}

async function started(options) {
  const r = rig(options)
  r.updater.start()
  await r.updater.check('manual')          // 시작 때 이미 도는 확인이 있으면 그 결과를 기다린다
  return r
}

test('a found update waits for a click: nothing downloads and nothing installs on its own', async () => {
  const r = await started()
  assert.equal(r.status().status, 'available')
  assert.equal(r.status().offered, '0.3.1')
  for (let i = 0; i < 5; i++) await tick()
  assert.deepEqual(r.autoUpdater.calls, ['check'])
  assert.deepEqual([r.autoUpdater.autoDownload, r.autoUpdater.autoInstallOnAppQuit, r.autoUpdater.allowDowngrade], [false, false, false])
  assert.deepEqual(r.depCalls, [])
})

test('Update and restart downloads with progress, then hands the installer over once nothing is running', async () => {
  const r = await started()
  const reply = await r.invoke('updater:updateAndRestart')
  assert.equal(reply.status, 'downloading')                  // 받기는 몇 분 걸릴 수 있어 곧바로 돌려준다
  assert.equal(reply.restart, true)
  assert.equal(reply.progress, 0)
  await until('the download to start', () => r.downloads.length === 1)
  r.autoUpdater.emit('download-progress', { percent: 42.4 })
  assert.equal(r.status().progress, 42)
  assert.equal(r.status().restart, true)
  assert.deepEqual(r.handedOver(), [])                       // 받는 동안은 설치로 가지 않는다
  r.downloads[0].resolve()
  await until('the hand-over', () => r.handedOver().length === 1)
  assert.deepEqual(r.autoUpdater.calls, ['check', 'download', ['quitAndInstall', false, true]])
  assert.deepEqual(r.depCalls, ['busyWork', 'flushState', 'busyWork', 'beginQuit', 'stopBackend'])      // 아무것도 멈추지 않았다 - 마지막 셈은 beginQuit 바로 앞이다
  const pending = JSON.parse(fs.readFileSync(path.join(r.userData, 'update-pending.json'), 'utf8'))
  assert.deepEqual([pending.from, pending.to], ['0.3.0', '0.3.1'])      // 다음 기동이 설치 여부를 알 수 있게
  const seen = r.pushes.map((p) => p.payload)
  assert.ok(seen.some((s) => s.status === 'downloading' && s.restart === true && s.progress === 0))
  assert.ok(seen.some((s) => s.status === 'downloaded' && s.restart === true))
})

test('running work holds the update: nothing stops, the state counts it, and only a confirmed list goes on', async () => {
  const r = await started({ work: { ...NO_WORK, serverRuns: ['r1'], terminals: 2, terminalIds: ['t1', 't2'] } })
  await r.invoke('updater:updateAndRestart')
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  await until('the hold', () => r.status().held !== null)
  const held = r.status()
  assert.deepEqual([held.status, held.restart, held.held], ['downloaded', false, { runs: 1, terminals: 2, engine: 0, unchecked: 0 }])
  assert.equal(held.error, null)                              // 보류는 오류가 아니다 - 사람의 확인을 기다리는 것이다
  assert.deepEqual(r.depCalls, ['busyWork'])                  // run 도 백엔드도 건드리지 않았다
  assert.deepEqual(r.handedOver(), [])
  for (let i = 0; i < 5; i++) await tick()
  assert.deepEqual(r.handedOver(), [])                        // 스스로 다시 시도하지 않는다
  // 창이 "다 멈춰도 된다" 를 보내도 받지 않는다 - 사람이 본 목록만 통한다
  const all = await r.invoke('updater:quitAndInstall', { confirmed: true })
  assert.equal(all.held, true)
  const partial = await r.invoke('updater:quitAndInstall', { confirmed: { runs: ['r1'], terminals: [] } })
  assert.equal(partial.held, true)
  assert.deepEqual(r.handedOver(), [])
  const out = await r.invoke('updater:quitAndInstall', { confirmed: { runs: ['r1'], terminals: ['t1', 't2'] } })
  assert.deepEqual(out, { ok: true })
  assert.equal(r.handedOver().length, 1)
  assert.ok(r.depCalls.includes('stopRuns:r1'))
  assert.equal(r.status().held, null)                         // 확인한 시도가 보류 표시를 비운다
})

test('after a hold, pressing Update and restart again tries again and goes through once the work is gone', async () => {
  const r = await started({ work: { ...NO_WORK, serverRuns: ['r1'], terminalIds: [] } })
  await r.invoke('updater:updateAndRestart')
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  await until('the hold', () => r.status().held !== null)
  const second = await r.invoke('updater:updateAndRestart')
  assert.equal(second.status, 'downloaded')                   // 받아 둔 판이라 받지 않고 바로 시도한다
  await until('the second hold', () => r.depCalls.filter((c) => c === 'busyWork').length === 2 && r.status().held !== null)
  assert.deepEqual(r.handedOver(), [])
  r.work.serverRuns = []                                       // 사람이 run 을 직접 끝냈다
  await r.invoke('updater:updateAndRestart')
  await until('the hand-over', () => r.handedOver().length === 1)
  assert.equal(r.autoUpdater.calls.filter((c) => c === 'download').length, 1)
})

test('a failed download drops the request, installs nothing, and a new press starts over', async () => {
  const r = await started()
  await r.invoke('updater:updateAndRestart')
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].reject(Object.assign(new Error('socket hang up ECONNRESET'), { code: 'ECONNRESET' }))
  await until('the error', () => r.status().status === 'error')
  const failed = r.status()
  assert.deepEqual([failed.restart, failed.offered, failed.error], [false, '0.3.1', 'The download was interrupted. Try again.'])
  assert.deepEqual(r.handedOver(), [])
  const again = await r.invoke('updater:updateAndRestart')
  assert.deepEqual([again.status, again.restart], ['downloading', true])
  await until('the second download', () => r.downloads.length === 2)
  r.downloads[1].resolve()
  await until('the hand-over', () => r.handedOver().length === 1)
})

test('pressing again during the download or the hand-over does not repeat either', async () => {
  const r = await started()
  await r.invoke('updater:updateAndRestart')
  const second = await r.invoke('updater:updateAndRestart')        // 받는 중 - 요청만 얹으니 같은 요청이다
  assert.deepEqual([second.status, second.restart], ['downloading', true])
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  await until('the hand-over', () => r.handedOver().length === 1)
  await r.invoke('updater:updateAndRestart')                       // 넘긴 뒤에 또 눌러도 둘째 설치는 없다
  for (let i = 0; i < 5; i++) await tick()
  assert.equal(r.autoUpdater.calls.filter((c) => c === 'download').length, 1)
  assert.equal(r.handedOver().length, 1)
  assert.equal(r.depCalls.filter((c) => c === 'beginQuit').length, 1)
})

test('a plain download never installs, and Update and restart on the downloaded update installs it', async () => {
  const r = await started()
  const done = r.invoke('updater:download')                        // 창의 Download - 요청 없는 받기
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  const snapshot = await done
  assert.deepEqual([snapshot.status, snapshot.restart], ['downloaded', false])
  for (let i = 0; i < 5; i++) await tick()
  assert.deepEqual(r.handedOver(), [])
  assert.deepEqual(r.depCalls, [])
  const reply = await r.invoke('updater:updateAndRestart')
  assert.equal(reply.restart, true)
  await until('the hand-over', () => r.handedOver().length === 1)
})

test('a download started from the window can be turned into a restart while it runs', async () => {
  const r = await started()
  const done = r.invoke('updater:download')
  await until('the download to start', () => r.downloads.length === 1)
  assert.equal(r.status().restart, false)
  await r.invoke('updater:updateAndRestart')
  assert.equal(r.status().restart, true)
  r.downloads[0].resolve()
  await done
  await until('the hand-over', () => r.handedOver().length === 1)
})

test('a click during a background re-check waits for the check, then downloads if the update is still offered', async () => {
  const r = await started({ holdRechecks: true })
  const recheck = r.updater.check('interval')                      // 4시간 주기의 확인 - 도는 동안 상태는 checking 이지만 앞에서 본 판은 남는다(카드가 보인다)
  await until('the re-check to start', () => r.status().status === 'checking')
  assert.equal(r.status().offered, '0.3.1')
  const click = r.invoke('updater:updateAndRestart')              // 이 클릭이 유실되면 안 된다
  for (let i = 0; i < 5; i++) await tick()
  assert.equal(r.downloads.length, 0)                              // 확인의 결과를 기다리는 중이라 아직 받지 않는다
  assert.equal(r.status().restart, false)
  r.checkGates[0].resolve(true)                                    // 확인이 끝났다 - 새 판이 아직 있다
  const reply = await click
  await recheck
  assert.deepEqual([reply.status, reply.restart], ['downloading', true])
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  await until('the hand-over', () => r.handedOver().length === 1)
  assert.equal(r.autoUpdater.calls.filter((c) => c === 'download').length, 1)
})

test('a click during a re-check that finds the update gone does nothing, and two clicks still download once', async () => {
  const gone = await started({ holdRechecks: true })
  const recheck = gone.updater.check('interval')
  await until('the re-check to start', () => gone.status().status === 'checking')
  const click = gone.invoke('updater:updateAndRestart')
  gone.checkGates[0].resolve(false)                                // 그 사이 피드가 그 판을 거뒀다
  const reply = await click
  await recheck
  assert.deepEqual([reply.status, reply.restart], ['not-available', false])
  assert.equal(gone.downloads.length, 0)
  assert.deepEqual(gone.handedOver(), [])
  const twice = await started({ holdRechecks: true })
  const again = twice.updater.check('manual')
  await until('the re-check to start', () => twice.status().status === 'checking')
  const first = twice.invoke('updater:updateAndRestart')
  const second = twice.invoke('updater:updateAndRestart')          // 같은 확인을 기다리는 두 번째 클릭
  twice.checkGates[0].resolve(true)
  await Promise.all([first, second, again])
  await until('the download to start', () => twice.downloads.length === 1)
  assert.equal(twice.autoUpdater.calls.filter((c) => c === 'download').length, 1)
  assert.equal(twice.status().restart, true)
})

test('only the app document may ask, and with nothing to update the request does nothing', async () => {
  const r = await started()
  assert.throws(() => r.stranger('updater:updateAndRestart'), /not allowed/)
  for (let i = 0; i < 3; i++) await tick()
  assert.deepEqual(r.autoUpdater.calls, ['check'])                 // 낯선 문서의 요청은 받기도 시작하지 않는다
  const idle = rig()                                                // start() 전 - 업데이터가 아직 없다
  assert.equal((await idle.invoke('updater:updateAndRestart')).status, 'idle')
  const current = await started({ offer: false })
  const reply = await current.invoke('updater:updateAndRestart')
  assert.deepEqual([reply.status, reply.restart], ['not-available', false])
  assert.deepEqual(current.autoUpdater.calls, ['check'])
  assert.deepEqual(current.pushes.filter((p) => p.payload.restart).length, 0)
})

test('the unattended test knob is the only way to install without a click, and only on the test identity', async () => {
  const previous = process.env.NABLA_DESKTOP_TEST_AUTO_UPDATE
  process.env.NABLA_DESKTOP_TEST_AUTO_UPDATE = '1'
  try {
    const release = await started({ testSwitch: false })          // 릴리스판에는 스위치 파일이 없다 - 손잡이가 환경에 있어도 닫혀 있다
    for (let i = 0; i < 5; i++) await tick()
    assert.deepEqual(release.autoUpdater.calls, ['check'])
    const test = await started({ testSwitch: true, work: { ...NO_WORK, serverRuns: ['r1'], terminalIds: [] } })
    await until('the unattended download', () => test.downloads.length === 1)
    test.downloads[0].resolve()
    await until('the unattended hand-over', () => test.handedOver().length === 1)
    assert.ok(test.depCalls.includes('stopRuns:r1'))              // 손잡이는 사람 없이 끝까지 간다 - 시험 설치본의 일이다
  } finally {
    if (previous === undefined) delete process.env.NABLA_DESKTOP_TEST_AUTO_UPDATE
    else process.env.NABLA_DESKTOP_TEST_AUTO_UPDATE = previous
  }
})

// ── 저장하지 않은 작업(D492) — 업데이트가 사람이 남긴 작업 앞에서 멈춘다 ────────────────────────────────────────────────────────────

const KEPT_OPEN = 'The update was not installed because you chose to keep your unsaved work open. Save it, then try again.'

test('unsaved work the person keeps open defers the install: nothing stops, the update stays ready with the reason, and a second press asks again', async () => {
  const answers = [{ proceed: false, outcome: 'cancelled', reason: KEPT_OPEN }, { proceed: true, outcome: 'saved', finish: async () => {} }]
  const r = await started({ unsaved: () => answers.shift() })
  await r.invoke('updater:updateAndRestart')
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  await until('the deferral', () => r.status().error === KEPT_OPEN)
  const kept = r.status()
  assert.deepEqual([kept.status, kept.restart, kept.held, kept.offered], ['downloaded', false, null, '0.3.1'])     // 받아 둔 판은 그대로, 카드가 계속 보인다
  assert.deepEqual(r.depCalls, ['busyWork', 'confirmUnsaved'])                  // run 도 백엔드도 건드리지 않았다
  assert.deepEqual(r.handedOver(), [])
  assert.equal(r.updater.isInstalling(), false)                                 // 설치 중이 아니다 - 창 닫기는 다시 받는다
  for (let i = 0; i < 5; i++) await tick()
  assert.deepEqual(r.handedOver(), [])                                          // 스스로 다시 시도하지 않는다
  const again = await r.invoke('updater:updateAndRestart')
  assert.equal(again.error, null)                                               // 새 시도가 앞 사유를 지운다
  await until('the hand-over', () => r.handedOver().length === 1)
  assert.deepEqual(r.depCalls, ['busyWork', 'confirmUnsaved', 'busyWork', 'confirmUnsaved', 'flushState', 'busyWork', 'beginQuit', 'stopBackend'])
  assert.equal(r.autoUpdater.calls.filter((c) => c === 'download').length, 1)
})

test('while the unsaved-work question is open the install counts as in progress, so a window close is not stacked on it', async () => {
  let release
  const gate = new Promise((resolve) => { release = resolve })
  const r = await started({ unsaved: async () => { await gate; return { proceed: false, outcome: 'cancelled', reason: KEPT_OPEN } } })
  const download = r.invoke('updater:download')                              // 창의 Download - 받기가 끝나야 돌아온다
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  await download
  assert.equal(r.status().status, 'downloaded')
  const install = r.invoke('updater:quitAndInstall', { confirmed: { runs: [], terminals: [] } })
  await until('the question', () => r.depCalls.includes('confirmUnsaved'))
  assert.equal(r.updater.isInstalling(), true)                                  // 셸의 requestQuit 이 이 값으로 창 닫기를 받지 않는다
  release()
  const out = await install
  assert.deepEqual([out.ok, out.deferred, out.reason], [false, true, KEPT_OPEN])
  assert.equal(r.updater.isInstalling(), false)
  assert.equal(r.status().error, KEPT_OPEN)
})

test('a window that cannot be asked defers the install; discarding finishes before anything irreversible starts', async () => {
  const stuck = await started({ unsaved: async () => ({ proceed: false, outcome: 'unreachable', reason: 'Nabla could not check for unsaved work, so the update was not installed. Try again.' }) })
  await stuck.invoke('updater:updateAndRestart')
  await until('the download to start', () => stuck.downloads.length === 1)
  stuck.downloads[0].resolve()
  await until('the deferral', () => stuck.status().error !== null)
  assert.match(stuck.status().error, /could not check for unsaved work/)
  assert.deepEqual(stuck.handedOver(), [])
  const order = []
  const discard = await started({ unsaved: async () => ({ proceed: true, outcome: 'discarded', finish: async () => { order.push('finish') } }) })
  await discard.invoke('updater:updateAndRestart')
  await until('the download to start', () => discard.downloads.length === 1)
  discard.downloads[0].resolve()
  await until('the hand-over', () => discard.handedOver().length === 1)
  assert.deepEqual(order, ['finish'])
  assert.ok(discard.depCalls.indexOf('confirmUnsaved') < discard.depCalls.indexOf('beginQuit'))
})

test('release notes survive hand-over into the next boot justUpdated notice without re-parsing, and mismatched versions stay silent', async () => {
  const r1 = await started({
    offerNotes: '<ul><li>Added What&#39;s New for &lt;example&gt; &amp;amp; docs</li><li>Fixed updater retry</li></ul>',
  })
  const expectedNotes = ["Added What's New for <example> &amp; docs", 'Fixed updater retry']
  assert.deepEqual(r1.status().releaseNotes, expectedNotes)
  await r1.invoke('updater:updateAndRestart')
  await until('the download to start', () => r1.downloads.length === 1)
  r1.downloads[0].resolve()
  await until('the hand-over', () => r1.handedOver().length === 1)
  const pending = JSON.parse(fs.readFileSync(path.join(r1.userData, 'update-pending.json'), 'utf8'))
  assert.deepEqual(pending.notes, expectedNotes)

  // 목표 판(0.3.1)이 아닌 다른 판(0.3.2)이 뜬 경우: 예전 0.3.1 노트를 0.3.2 이름으로 보이지 않는다
  const mismatchDir = fs.mkdtempSync(path.join(TMP, 'user-mismatch-'))
  fs.writeFileSync(path.join(mismatchDir, 'update-pending.json'), JSON.stringify(pending) + '\n')
  const rMismatch = rig({ version: '0.3.2', userDataDir: mismatchDir, offer: false })
  const mismatchTaken = rMismatch.updater.takePending()
  assert.equal(mismatchTaken.installed, true)
  rMismatch.updater.recordJustUpdated(mismatchTaken)
  assert.equal(rMismatch.status().justUpdated, null)

  // 새 판(0.3.1)으로 기동 — takePending 은 파일을 지우고, recordJustUpdated 가 창에 한 번 알린다(재파싱 없음)
  const r2 = rig({ version: '0.3.1', userDataDir: r1.userData, offer: false })
  const taken = r2.updater.takePending()
  assert.deepEqual(taken, { from: '0.3.0', to: '0.3.1', notes: expectedNotes, installed: true })
  assert.equal(r2.updater.takePending(), null)
  r2.updater.recordJustUpdated(taken)
  assert.deepEqual(r2.status().justUpdated, { from: '0.3.0', to: '0.3.1', notes: expectedNotes })
  // 낯선 문서는 닫을 수 없다
  assert.throws(() => r2.stranger('updater:dismissJustUpdated'), /not allowed/)
  const after = await r2.invoke('updater:dismissJustUpdated')
  assert.equal(after.justUpdated, null)
  assert.equal(r2.status().justUpdated, null)
})

test('manual retry uses a fresh updater after timeout and ignores stale results', async (t) => {
  const r = rig({ holdRechecks: true })
  r.updater.start()
  await r.updater.check()
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const stuck = r.updater.check()
  t.mock.timers.tick(90_000)
  const expired = await stuck
  assert.equal(expired.status, 'error')
  assert.match(expired.error, /did not answer within 90 s/)
  assert.equal(expired.offered, null)
  assert.deepEqual(expired.releaseNotes, [])
  assert.equal((await r.updater.check()).status, 'not-available')
  r.checkGates[0].resolve(true)
  await tick()
  assert.equal(r.status().status, 'not-available')
})

test('an automatic check timeout quietly clears an earlier offer and its notes', async (t) => {
  const r = await started({ holdRechecks: true, offerNotes: 'Faster startup' })
  assert.equal(r.status().status, 'available')
  assert.deepEqual(r.status().releaseNotes, ['Faster startup'])
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const stuck = r.updater.check('interval')
  t.mock.timers.tick(90_000)
  const expired = await stuck
  assert.equal(expired.status, 'idle')
  assert.equal(expired.error, null)
  assert.equal(expired.offered, null)
  assert.deepEqual(expired.releaseNotes, [])
  assert.ok(expired.failedAt)
  r.checkGates[0].resolve(true)
  await tick()
  assert.equal(r.status().status, 'idle')
  assert.equal((await r.updater.check()).status, 'not-available')
})

// ── 서명 전의 맥 앱(D832) ─────────────────────────────────────────────────────
test('an app that does not install by itself opens the download page, and nothing downloads or installs', async () => {
  const r = await started({ page: true, platform: 'darwin' })
  assert.deepEqual([r.status().status, r.status().offered, r.status().page], ['available', '0.3.1', true])
  assert.deepEqual(r.opened, [])                                        // 새 판을 찾은 것만으로는 아무것도 열지 않는다
  for (const channel of ['updater:download', 'updater:updateAndRestart']) await r.invoke(channel)
  assert.deepEqual(r.opened, ['page', 'page'])
  assert.equal((await r.invoke('updater:quitAndInstall', { confirmed: { runs: [], terminals: [], engine: [], unchecked: 0 } })).ok, false)
  assert.deepEqual(r.autoUpdater.calls, ['check'])
  assert.deepEqual([r.depCalls, r.status().status], [[], 'available'])
  assert.throws(() => r.stranger('updater:download'), /not allowed/)

  const none = await started({ page: true, platform: 'darwin', offer: false })
  await none.invoke('updater:updateAndRestart')
  assert.deepEqual(none.opened, [])                                     // 받을 판이 없으면 페이지도 열지 않는다
  assert.ok(!('page' in (await started()).updater.status()))            // 스스로 설치하는 앱의 스냅숏은 그대로다
})

test('a release without a Mac app is no update for a Mac, and stays a quiet failure elsewhere', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })                        // 조용한 실패가 거는 다시 확인하기가 프로세스를 붙잡지 않게
  const missing = Object.assign(new Error('Cannot find latest-mac.yml in the latest release artifacts (https://example.invalid/latest-mac.yml): HttpError: 404'),
    { code: 'ERR_UPDATER_CHANNEL_FILE_NOT_FOUND' })
  const mac = await started({ checkError: missing, platform: 'darwin' })
  assert.deepEqual([mac.status().status, mac.status().error, mac.logs], ['not-available', null, []])
  const windows = await started({ checkError: missing })
  assert.deepEqual([windows.status().status, windows.status().error], ['idle', null])
  assert.deepEqual(windows.logs.map(([level, what, info]) => [level, what, info.kind]), [['warn', 'update check failed', 'benign']])
})

// ── 설치 앞에 도는 대화가 걸음을 마치기를 기다린다(D903 결정 4) ─────────────────────────────────────────────────────────────────────────

const RESTING = { status: 200, json: { state: 'resting', waiting: 2, paused: 1, until: '2026-12-31T03:00:00.000Z' } }
const waits = { start: () => RESTING, status: () => RESTING }

async function waitingForChats(r) {
  await r.invoke('updater:updateAndRestart')
  await until('the download to start', () => r.downloads.length === 1)
  r.downloads[0].resolve()
  await until('the chats to rest', () => r.status().resting !== null)
  assert.deepEqual(r.status().resting, { waiting: 2 })
  assert.deepEqual([r.updater.isInstalling(), r.handedOver()], [true, []])
}

test('while the chats finish, Restart now installs at once', async () => {
  const r = await started({ rest: waits })
  // 기다리는 화면이 아닐 때의 누름은 다음 설치를 건드리지 않는다
  for (const channel of ['updater:restartNow', 'updater:cancelRestart']) {
    assert.throws(() => r.stranger(channel), /not allowed/)
    await r.invoke(channel)
  }
  assert.deepEqual(r.depCalls, [])
  await waitingForChats(r)
  await r.invoke('updater:restartNow')
  await until('the hand-over', () => r.handedOver().length === 1)
  assert.equal(r.status().resting, null)
  assert.ok(!r.depCalls.includes('restCancel'))
})

test('while the chats finish, Cancel lets them go on and leaves the update ready', async () => {
  const r = await started({ rest: waits })
  await waitingForChats(r)
  await r.invoke('updater:cancelRestart')
  await until('the attempt to end', () => !r.updater.isInstalling())
  const ready = (s) => [s.status, s.restart, s.held, s.resting, s.error]
  assert.deepEqual(ready(r.status()), ['downloaded', false, null, null, null])
  assert.deepEqual([r.handedOver(), r.depCalls.filter((call) => call === 'restCancel').length], [[], 1])

  // 창의 Stop and update 로 건 설치도 같다
  const installing = r.invoke('updater:quitAndInstall', { confirmed: { runs: [], terminals: [], engine: [], unchecked: 0 } })
  await until('the chats to rest again', () => r.status().resting !== null)
  await r.invoke('updater:cancelRestart')
  const { ok, cancelled } = await installing
  assert.deepEqual([ok, cancelled, ready(r.status())], [false, true, ['downloaded', false, null, null, null]])
})
