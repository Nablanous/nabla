'use strict'
// 업데이터 접착층(D148) — electron-updater 의 이벤트를 코어(`update-core.js`)의 전이로 옮기고, 바뀔 때마다 창에 알리고, 확인 주기를
// 돌리고, 화면의 요청(IPC 다섯)을 받는다. 판단(전이 · 분류 · backoff · 확인 시점 · 두 단계 설치 · 받은 뒤 이어서 설치할지)은 전부 코어가 한다.
// 자동 다운로드와 종료 시 자동 설치는 끈다 — 150~250MB 를 모르게 받거나, Windows 종료와 겹쳐 앱을 반쯤 지우는 일을 막는다.
// `setFeedURL` 을 부르지 않는다 — 피드는 빌드가 `app-update.yml` 에 박은 것만 쓴다(v26 문서: "Do not call setFeedURL").
//
// electron-updater 6.8.10 에서 확인한 것(소스):
//   · 확인 · 다운로드의 실패를 `error` 이벤트와 약속의 거절로 두 번 알린다 — 실패는 약속 쪽에서만 처리하고, 이벤트는 그 밖의 때만 본다.
//   · 요청의 시간 상한이 Electron 의 net 요청에는 걸리지 않고(`socket` 이벤트에 걸어 둔다), 프록시 인증은 `login` 이벤트로 넘겨
//     콜백을 기다린다 — 듣는 쪽이 없으면 끝나지 않는다. 그래서 `login` 은 거절하고, 확인에는 상한을, 다운로드에는 정체 감시를 둔다.
//   · 설치 프로그램 실행이 비동기로 실패하면(ENOENT 의 openPath 대체, elevate.exe) 오류를 알리지 않은 채 앱을 끝낸다 — 그래서 넘기기
//     전에 설치 파일이 있는지 보고, 넘긴 판을 userData 에 적어 다음 기동이 "설치되지 않았다" 를 알 수 있게 한다.
const { app, ipcMain, powerMonitor } = require('electron')
const fs = require('node:fs')
const path = require('node:path')

const core = require('./update-core')

const CHANNELS = Object.freeze({
  getStatus: 'updater:getStatus',
  check: 'updater:check',
  download: 'updater:download',
  updateAndRestart: 'updater:updateAndRestart',
  install: 'updater:quitAndInstall',
  restartNow: 'updater:restartNow',
  cancelRestart: 'updater:cancelRestart',
  dismissJustUpdated: 'updater:dismissJustUpdated',
  status: 'updater:status',
})

const CHECK_TIMEOUT_MS = 90_000
const DOWNLOAD_STALL_MS = 90_000

// 창에 보내는 스냅숏 — 확인 전 상태 · 사유를 기억하는 내부 칸(`before` · `beforeError`)은 싣지 않는다
function publicStatus(s) {
  const { status, current, offered, progress, error, checkedAt, failedAt, disabled, restart, held, resting, releaseNotes, justUpdated } = s
  return { status, current, offered, progress, error, checkedAt, failedAt, disabled, restart, held, resting, releaseNotes, justUpdated }
}

const OFFLINE = 'Could not reach the update server. Nabla will try again later.'

function withTimeout(promise, ms) {
  let timer = null
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(Object.assign(new Error(`the update server did not answer within ${ms / 1000} s`),
      { code: 'ETIMEDOUT', checkExpired: true })), ms)
  })
  return Promise.race([promise, timeout]).finally(() => clearTimeout(timer))
}

// log · testSwitch · isAppSender(event) · send(channel, payload) · installDeps() → 코어의 설치 의존성 ·
// onChange(snapshot) · onInstallFailed(reason) — 설치 프로그램을 띄우지 못했다(백엔드는 이미 멈췄다) ·
// openPage() — 스스로 설치하지 않는 앱(서명 전의 맥 앱, D832)이면 내려받는 쪽을 연다. 받을 판이 있다는 것까지만 알고 받기와 설치는 하지 않으며, 스냅숏에 `page` 가 선다
function createUpdater({ log, testSwitch, isAppSender, send, installDeps, onChange, onInstallFailed, openPage = null, platform = process.platform }) {
  let state = core.initialStatus(app.getVersion(), { disabled: !app.isPackaged })
  let autoUpdater = null
  let lastCheckAt = null
  let attempt = 0
  let retryTimer = null
  let checking = false
  let downloading = false
  let lastProgressAt = 0
  let installing = false
  let restChoice = null         // 설치 앞에 대화가 쉬기를 기다리는 동안 사람이 고르는 자리(D903 결정 4)
  let handedOver = false        // quitAndInstall 을 불렀다 — 그 뒤의 오류는 설치 실패다
  const pendingFile = path.join(app.getPath('userData'), 'update-pending.json')
  // 시험 정체성 설치본에서만 듣는 손잡이 — 업데이트 관측을 사람 클릭 없이 돌린다. 릴리스판에는 스위치 파일이 없다.
  const unattended = testSwitch && process.env.NABLA_DESKTOP_TEST_AUTO_UPDATE === '1'

  function snapshot() {
    return openPage ? { ...publicStatus(state), page: true } : publicStatus(state)
  }

  // 사람이 받겠다고 했다 — 받는 대신 그 페이지를 연다. 받을 판이 없으면 아무것도 열지 않는다
  async function visitPage() {
    if (state.offered) await openPage()
    return snapshot()
  }

  function apply(ev) {
    const next = core.transition(state, ev)
    if (next === state) return
    if (next.status !== state.status) log.info('update status', { from: state.status, to: next.status, offered: next.offered })
    state = next
    const out = snapshot()
    send(CHANNELS.status, out)
    if (onChange) onChange(out)
  }

  function scheduleRetry() {
    clearTimeout(retryTimer)
    const wait = core.backoffMs(attempt++)
    log.info('update check will retry', { inMs: wait })
    retryTimer = setTimeout(() => { check('retry') }, wait)
  }

  // 확인 중이면 그 확인의 결과를 기다린다(기동 실패 창의 `Check for updates` 가 자동 확인과 겹칠 때 '확인 중' 을 결과로 읽지 않게)
  let inflight = null
  function check(reason = 'manual') {
    if (!autoUpdater) return Promise.resolve(snapshot())
    if (inflight) return inflight
    if (!core.dueCheck({ reason, now: Date.now(), lastCheckAt, status: state.status })) return Promise.resolve(snapshot())
    inflight = runCheck(reason).finally(() => { inflight = null })
    return inflight
  }

  async function runCheck(reason) {
    lastCheckAt = Date.now()
    clearTimeout(retryTimer)
    apply({ type: 'check' })
    checking = true
    try {
      const result = await withTimeout(autoUpdater.checkForUpdates(), CHECK_TIMEOUT_MS)
      attempt = 0
      // 패키징된 실행에서는 null 이 오지 않는다 — 와도 확인 중에 머물지 않게 앞 상태로 돌린다
      if (!result) apply({ type: 'failure', phase: 'check', kind: 'benign', manual: reason === 'manual', message: OFFLINE, at: Date.now() })
    } catch (err) {
      // 그 릴리스에 맥 앱이 없다 — 맥 짓기가 실패해도 Windows 의 출시는 나간다(D832). 받을 판이 없는 것이지 실패가 아니다
      if (platform === 'darwin' && err.code === 'ERR_UPDATER_CHANNEL_FILE_NOT_FOUND') {
        attempt = 0
        apply({ type: 'not-available', at: Date.now() })
        return snapshot()
      }
      const { kind, reason: why } = core.classify(err)
      if (err.checkExpired) {
        const { MacUpdater, NsisUpdater } = require('electron-updater')
        configureUpdater(platform === 'darwin' ? new MacUpdater() : new NsisUpdater())
      }
      const checkKind = err.checkExpired ? 'expired' : kind
      log.warn('update check failed', { reason, kind: checkKind, error: why })
      apply({ type: 'failure', phase: 'check', kind: checkKind, manual: reason === 'manual', message: checkKind === 'benign' ? OFFLINE : why,
        at: Date.now() })
      if (kind === 'benign') scheduleRetry()
    } finally {
      checking = false
    }
    if (unattended && state.status === 'available') download().catch((err) => log.error('unattended download failed', err))
    return snapshot()
  }

  // restart — 받은 뒤 이어서 설치를 시도하라는 사람의 요청(`Update and restart`, D489). 요청이 없으면 받기는 받는 데서 끝난다.
  async function download({ restart = false } = {}) {
    if (openPage) return visitPage()
    if (!autoUpdater || downloading) return snapshot()
    if (core.transition(state, { type: 'download' }) === state) return snapshot()     // 받을 판이 없다
    apply({ type: 'download', restart })
    downloading = true
    // 진행이 멈추면 취소한다 — 상한 없는 요청이 `downloading` 에 영영 머물지 않게
    const { CancellationToken } = require('electron-updater')
    const token = new CancellationToken()
    let stalled = false
    lastProgressAt = Date.now()
    const watchdog = setInterval(() => {
      if (Date.now() - lastProgressAt > DOWNLOAD_STALL_MS) {
        stalled = true
        log.warn('update download stalled; cancelling', { stallMs: DOWNLOAD_STALL_MS })
        token.cancel()
      }
    }, 5000)
    try {
      await autoUpdater.downloadUpdate(token)     // 'update-downloaded' 가 약속보다 먼저 온다
    } catch (err) {
      const { kind, reason: why } = core.classify(err)
      log.warn('update download failed', { kind, error: why, stalled })
      const message = stalled ? 'The download stalled. Try again.'
        : kind === 'benign' ? 'The download was interrupted. Try again.' : why
      apply({ type: 'failure', phase: 'download', kind, message })
    } finally {
      clearInterval(watchdog)
      downloading = false
    }
    // 받기가 설치로 이어지는 길은 이 한 줄뿐이다 — 사람의 요청이나 시험 손잡이가 아니면 받아 둔 판은 설치될 때까지 머문다
    const follow = core.installAfterDownload(state, { unattended })
    if (follow) install(follow).catch((err) => log.error('follow-up install failed', err))
    return snapshot()
  }

  // `Update and restart`(D489) — 사람의 클릭 한 번으로 받고 이어서 설치한다. 설치로 가는 길은 기존의 두 단계 설치 하나뿐이다: 본 적 없는 사람으로
  // 시도하므로(`confirmed: false`) 서버 run 이나 터미널이 하나라도 돌면 설치하지 않고 보류하며(`held`), 목록을 본 사람의 `Stop and update`
  // 확인 뒤에만 멈춘다. 받기는 몇 분 걸릴 수 있어 받기를 기다리지 않고 돌려주고 이후는 상태가 말한다. 확인이 도는 중에 눌렀으면(카드는 앞에서 본 판이
  // 아직 유효하므로 확인 중에도 보인다) 그 확인의 결과를 기다린 뒤 그 결과로 처리한다 - 새 판이 아직 있으면 받고, 없어졌으면 아무 일도 하지 않는다.
  // 확인에는 90초 상한이 있어(`CHECK_TIMEOUT_MS`) 기다림도 그 안에 끝난다.
  async function updateAndRestart() {
    if (openPage) return visitPage()
    if (!autoUpdater) return snapshot()
    if (state.status === 'checking' && inflight) await inflight.catch(() => {})
    if (state.status === 'available' || (state.status === 'error' && state.offered)) {
      download({ restart: true }).catch((err) => log.error('update download failed unexpectedly', err))
    } else if (state.status === 'downloading') {
      apply({ type: 'restart' })           // 이미 받는 중 — 끝난 뒤 이어서 설치하라는 요청만 얹는다
    } else if (state.status === 'downloaded') {
      if (installing) return snapshot()
      apply({ type: 'restart' })           // 받아 둔 판 — 지금 시도한다
      install({ confirmed: false }).catch((err) => log.error('update install failed unexpectedly', err))
    }
    return snapshot()
  }

  function installerReady() {
    const file = autoUpdater && autoUpdater.installerPath
    return Boolean(file && fs.existsSync(file))
  }

  // 넘긴 판을 적어 둔다 — 설치 프로그램이 돌지 못하면 다음 기동이 같은 판으로 뜨고, 이 표식으로 그 사실을 안다
  function markPending() {
    try {
      fs.writeFileSync(pendingFile, JSON.stringify({
        from: app.getVersion(),
        to: state.offered,
        notes: state.releaseNotes,
        at: Date.now(),
      }) + '\n')
    } catch (err) {
      log.warn('could not record the pending update', String(err && err.message))
    }
  }

  // 앞 실행이 넘긴 업데이트의 결과 — {from, to, notes, installed} | null. 읽고 지운다(한 번만 알린다).
  function takePending() {
    let pending = null
    try {
      pending = JSON.parse(fs.readFileSync(pendingFile, 'utf8'))
    } catch {
      return null
    }
    try {
      fs.rmSync(pendingFile, { force: true })
    } catch {
      // 다음 기동이 한 번 더 알린다
    }
    if (!pending || typeof pending !== 'object') return null
    const installed = app.getVersion() !== pending.from
    const to = String(pending.to || '').trim()
    const notes = core.sanitizePlainNotes(pending.notes)
    log.info(installed ? 'update installed' : 'the handed-over update did not install', { ...pending, now: app.getVersion() })
    return { from: String(pending.from || ''), to, notes, installed }
  }

  function recordJustUpdated(pending) {
    const now = app.getVersion()
    // 넘겨 준 목표 판과 지금 실행된 판이 정확히 같을 때만 안내한다(중간에 다른 판을 수동 설치했으면 예전 노트를 보이지 않는다).
    if (!pending || !pending.installed || !pending.to || pending.to !== now) return snapshot()
    apply({ type: 'just-updated', from: pending.from, to: now, notes: pending.notes })
    return snapshot()
  }

  function dismissJustUpdated() {
    apply({ type: 'dismiss-just-updated' })
    return snapshot()
  }

  // 기다리는 화면의 두 단추 — 그 화면이 떠 있을 때만 듣는다(늦은 누름이 다음 설치를 건드리지 않게)
  function choose(what) {
    if (restChoice && state.resting) restChoice.choose(what)
    return snapshot()
  }

  async function install({ confirmed = false } = {}) {
    if (!autoUpdater || state.status !== 'downloaded') return { ok: false, reason: 'No update is ready to install.' }
    if (installing) return { ok: false, reason: 'The update is already being installed.' }
    installing = true
    apply({ type: 'install' })
    const deps = installDeps()
    const choice = core.createRestChoice()
    restChoice = choice
    let committed = false         // 되돌리지 않는 단계에 들어섰다 — 그 뒤의 실패는 셸을 다시 띄워야 되돌아온다
    let out
    try {
      out = await core.installUpdate({
        ...deps,
        log,
        installerReady,
        onResting: (waiting) => apply({ type: 'resting', waiting }),
        beginQuit: () => {
          committed = true
          deps.beginQuit()
        },
        quitAndInstall: () => {
          handedOver = true
          markPending()
          log.info('quitAndInstall', { version: state.offered })
          autoUpdater.quitAndInstall(false, true)
        },
      }, { confirmed, choice })
    } catch (err) {
      const { reason: why } = core.classify(err)
      log.error('update install failed', err)
      apply({ type: 'failure', phase: 'install', kind: 'fatal', message: why })
      installing = false
      if (committed && onInstallFailed) onInstallFailed(why)
      return { ok: false, reason: why }
    } finally {
      restChoice = null
    }
    if (out.held) {
      installing = false
      apply({ type: 'install-held', work: out.work })         // 센 개수를 상태에 남긴다 — 창이 닫혀 있어도 사이드바 카드가 말한다
      return { held: true, work: out.work }
    }
    if (!out.ok) {
      installing = false
      if (out.missing) apply({ type: 'lost', message: out.reason })
      else if (out.cancelled) apply({ type: 'install-cancelled', quiet: true })
      else apply({ type: 'install-cancelled', message: out.reason })
    }
    return out
  }

  function configureUpdater(client) {
    autoUpdater = client
    autoUpdater.logger = log
    autoUpdater.autoDownload = false
    autoUpdater.autoInstallOnAppQuit = false
    autoUpdater.allowDowngrade = false
    autoUpdater.disableWebInstaller = true      // 웹 설치 파일을 내지 않는다 — 그런 피드는 받지 않는다

    // 만료된 확인의 늦은 이벤트가 다음 확인의 상태를 덮어쓰지 않게 한다.
    const on = (event, handler) => client.on(event, (...args) => {
      if (client === autoUpdater) handler(...args)
    })
    on('checking-for-update', () => apply({ type: 'check' }))
    on('update-available', (info) => apply({ type: 'available', version: info && info.version, releaseNotes: info && info.releaseNotes, at: Date.now() }))
    on('update-not-available', () => apply({ type: 'not-available', at: Date.now() }))
    on('download-progress', (p) => {
      lastProgressAt = Date.now()
      apply({ type: 'progress', percent: p && p.percent })
    })
    on('update-downloaded', (info) => apply({ type: 'downloaded', version: info && info.version, releaseNotes: info && info.releaseNotes }))
    // 프록시 · 서버가 자격 증명을 물으면 빈 답으로 거절한다 — 듣지 않으면 요청이 끝나지 않는다(보이는 오류가 된다)
    autoUpdater.on('login', (_authInfo, callback) => {
      log.warn('the update server asked for credentials; refusing')
      callback()
    })
    // 리스너가 없으면 EventEmitter 의 'error' 는 던진다 — 늘 걸어 둔다
    on('error', (err) => {
      if (checking || downloading) return         // 그 약속의 거절이 처리한다
      const { kind, reason: why } = core.classify(err)
      log.error('updater error', { kind, error: why, handedOver })
      if (!handedOver) return
      // 설치 프로그램을 못 띄웠다 — 백엔드는 이미 멈췄고 창은 숨었다. 셸을 다시 띄워 되돌린다.
      apply({ type: 'failure', phase: 'install', kind: 'fatal', message: why })
      handedOver = false
      installing = false
      if (onInstallFailed) onInstallFailed(why)
    })

  }

  function start() {
    if (autoUpdater) return
    if (!app.isPackaged) {
      log.info('updater off: not packaged')
      return
    }
    // 첫 화면 뒤에 불러온다 — 백신이 켜진 기계에서 첫 창이 늦게 뜨지 않게.
    configureUpdater(require('electron-updater').autoUpdater)
    const due = (reason) => { check(reason).catch((err) => log.error('update check failed unexpectedly', err)) }
    const timer = setInterval(() => due('interval'), core.CHECK_INTERVAL_MS)
    if (timer.unref) timer.unref()
    app.on('browser-window-focus', () => due('focus'))
    powerMonitor.on('resume', () => due('resume'))
    due('startup')
  }

  // 보낸 쪽이 앱 문서가 아니면 거절한다 — 업데이터의 요청 다섯은 모두 이 확인을 지난다(판 정보 `desktop:info` 는 main.js)
  const guarded = (fn) => (event, ...args) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(...args)
  }
  ipcMain.handle(CHANNELS.getStatus, guarded(() => snapshot()))
  ipcMain.handle(CHANNELS.check, guarded(() => check('manual')))
  ipcMain.handle(CHANNELS.download, guarded(() => download()))
  ipcMain.handle(CHANNELS.updateAndRestart, guarded(() => updateAndRestart()))
  ipcMain.handle(CHANNELS.install, guarded((opts) => install({ confirmed: core.seenList(opts && opts.confirmed) })))
  ipcMain.handle(CHANNELS.restartNow, guarded(() => choose('now')))
  ipcMain.handle(CHANNELS.cancelRestart, guarded(() => choose('cancel')))
  ipcMain.handle(CHANNELS.dismissJustUpdated, guarded(() => dismissJustUpdated()))

  return {
    start,
    check,
    download,
    updateAndRestart,
    install,
    takePending,
    recordJustUpdated,
    dismissJustUpdated,
    status: snapshot,
    isInstalling: () => installing,
  }
}

module.exports = { createUpdater, CHANNELS }
