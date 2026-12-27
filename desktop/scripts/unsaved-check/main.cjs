'use strict'
// 저장하지 않은 작업 보호의 실물 Electron 하네스(D492) — `desktop/scripts/unsaved-check.mjs` 가 띄운다. 앱이 아니다: 진짜 `preload.js`(샌드박스 + contextIsolation)와 진짜
// `unsaved.js` / `unsaved-core.js` 를 그대로 쓰고, 앱 문서 역할을 하는 작은 로컬 페이지와 숨긴 창 둘만 만든다. 네이티브 대화상자(`dialog.showMessageBox`)만 바꿔 끼워
// 아무도 기다리지 않게 한다. userData 는 러너가 정한 임시 폴더(NABLA_UNSAVED_CHECK_USER_DATA)라 설치본 · 개발 실행의 데이터에 닿지 않는다. 결과는 JSON 한 덩이로 NABLA_UNSAVED_CHECK_OUT 에 적는다.
//
// 이 하네스가 재는 것은 node 시험이 가짜 electron 으로 재지 못하는 Electron 의 실제 동작이다:
//   · 샌드박스 preload 의 `unsaved.respond` 가 contextBridge 건너로 화면의 async 응답기를 부르고 답이 id 로 돌아오는가
//   · 화면이 beforeunload 로 막으면 `will-prevent-unload` 가 오고, `preventDefault()` 가 그 떠남을 보내는가
//   · 처리기가 없으면 막힌 닫기가 말없이 취소되는가(그래서 처리기가 필수다)
// 사용자 제스처가 없는 페이지는 Chromium 이 새로고침의 beforeunload 를 건너뛴다 - 사람이 만진 페이지를 흉내 내려고 `executeJavaScript(…, true)` 를 쓴다(이 하네스의 일이다).
const { app, BrowserWindow, dialog, ipcMain } = require('electron')
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')

const SRC = path.resolve(__dirname, '..', '..', 'src')
const OUT = process.env.NABLA_UNSAVED_CHECK_OUT
const USER_DATA = process.env.NABLA_UNSAVED_CHECK_USER_DATA
const result = { steps: {}, error: null }
if (!OUT || !USER_DATA) throw new Error('run this through desktop/scripts/unsaved-check.mjs')
app.setPath('userData', USER_DATA)
app.commandLine.appendSwitch('disable-gpu')

// 임시 폴더는 Chromium 이 쥐고 있는 동안 지울 수 없다 - 러너가 프로세스가 끝난 뒤에 지운다
const finish = (code) => {
  try { fs.writeFileSync(OUT, JSON.stringify(result)) } catch { /* 러너가 없는 파일로 알아챈다 */ }
  app.exit(code)
}
process.on('uncaughtException', (err) => { result.error = String((err && err.stack) || err); finish(3) })

const PAGE = `<!doctype html><title>app</title><body>app document</body><script>
window.__dirty = false
window.__log = []
window.addEventListener('beforeunload', (e) => { if (window.__dirty) { e.preventDefault(); e.returnValue = '' } })
if (window.nabla && window.nabla.desktop && window.nabla.desktop.unsaved) {
  window.nabla.desktop.unsaved.respond(async (kind) => {
    window.__log.push(kind)
    if (kind === 'query') return { items: window.__dirty ? [{ id: 'x', label: 'Harness work', canSave: true }] : [] }
    if (kind === 'save') { window.__dirty = false; return { ok: true, failed: [] } }
    if (kind === 'discard') return { ok: true }
    return null
  })
}
</script>`

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

app.whenReady().then(async () => {
  // preload 가 창마다 한 번 동기로 읽는 판 정보 - 셸의 main.js 가 답하는 것과 같은 꼴이다
  ipcMain.on('desktop:info', (event) => { event.returnValue = { version: '0.0.0', backendVersion: '0.0.0' } })
  const server = http.createServer((req, res) => {
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    res.end(PAGE)
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const origin = `http://127.0.0.1:${server.address().port}`

  const shown = []
  let pick = 'Cancel'
  dialog.showMessageBox = async (parent, options) => {
    shown.push({ message: options.message, detail: options.detail, buttons: options.buttons })
    return { response: Math.max(0, options.buttons.indexOf(pick)) }
  }

  let win = null
  let leaving = false
  const isAppDocument = (url) => {
    try {
      const u = new URL(url)
      return u.origin === origin && u.pathname === '/'
    } catch {
      return false
    }
  }
  const windowAlive = () => win !== null && !win.isDestroyed()
  const isAppSender = (event) => {
    const frame = event && event.senderFrame
    return Boolean(windowAlive() && event.sender === win.webContents && frame && frame.parent === null && isAppDocument(frame.url))
  }
  const { createUnsaved } = require(path.join(SRC, 'unsaved.js'))
  const unsaved = createUnsaved({
    log: { info() {}, warn() {}, error() {} },
    getWindow: () => (windowAlive() ? win : null),
    isAppSender,
    isAppDocument,
    send: (channel, payload) => { if (windowAlive()) win.webContents.send(channel, payload) },
    isLeaving: () => leaving,
  })
  const makeWindow = async (withHandler) => {
    const w = new BrowserWindow({
      show: false,
      webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, preload: path.join(SRC, 'preload.js') },
    })
    if (withHandler) {
      w.webContents.on('will-prevent-unload', (event) => unsaved.onPreventUnload(event))
      w.webContents.on('did-navigate', () => unsaved.onDidNavigate())
    }
    await w.loadURL(`${origin}/`)
    return w
  }
  const run = (code, gesture = false) => win.webContents.executeJavaScript(code, gesture)
  const step = (name, value) => { result.steps[name] = value }

  try {
    win = await makeWindow(true)
    step('bridge', { respond: await run('typeof window.nabla.desktop.unsaved.respond'),
      keys: await run('Object.keys(window.nabla.desktop).filter((k) => k !== "browser").sort()') })

    let verdict = await unsaved.check('quit')
    step('clean', { proceed: verdict.proceed, outcome: verdict.outcome, log: await run('window.__log'), dialogs: shown.length })

    await run('window.__dirty = true; window.__log = []')
    pick = 'Cancel'
    verdict = await unsaved.check('close')
    step('cancel', { proceed: verdict.proceed, outcome: verdict.outcome, log: await run('window.__log'), buttons: shown.at(-1).buttons })

    await run('window.__log = []')
    pick = 'Discard'
    verdict = await unsaved.check('quit')
    const beforeFinish = await run('window.__log')
    await verdict.finish()
    step('discard', { proceed: verdict.proceed, outcome: verdict.outcome, beforeFinish, afterFinish: await run('window.__log') })

    await run('window.__dirty = true; window.__log = []')
    pick = 'Save'
    verdict = await unsaved.check('update')
    step('save', { proceed: verdict.proceed, outcome: verdict.outcome, log: await run('window.__log'), dirtyAfter: await run('window.__dirty'), detail: shown.at(-1).detail })

    // 새로고침 - 페이지가 막고, 셸이 묻고, Discard 면 그 새로고침 하나만 지나간다
    await run('0', true)
    await run('window.__dirty = true; window.__log = []')
    pick = 'Discard'
    const dialogsBefore = shown.length
    const reloaded = new Promise((resolve) => win.webContents.once('did-finish-load', resolve))
    win.webContents.reload()
    const reloadOutcome = await Promise.race([reloaded.then(() => 'reloaded'), sleep(8000).then(() => 'timeout')])
    step('reload', { outcome: reloadOutcome, details: shown.slice(dialogsBefore).map((d) => d.detail), logAfter: await run('window.__log'), dirtyAfter: await run('window.__dirty') })

    // Save 가 막음을 없애서 허락을 쓰지 않은 채 새 문서를 읽어도, 그 허락은 다음 문서에 남지 않는다.
    await run('0', true)
    await run('window.__dirty = true')
    pick = 'Save'
    const saveBefore = shown.length
    const savedReload = new Promise((resolve) => win.webContents.once('did-finish-load', resolve))
    win.webContents.reload()
    const savedOutcome = await Promise.race([savedReload.then(() => 'reloaded'), sleep(8000).then(() => 'timeout')])
    step('reloadSave', { outcome: savedOutcome, newDialogs: shown.length - saveBefore, dirtyAfter: await run('window.__dirty') })

    // Cancel 이면 페이지가 그대로다(새로고침으로 뜬 문서는 새 페이지라 제스처를 다시 준다)
    await run('0', true)
    await run('window.__dirty = true; window.__marker = "same page"')
    pick = 'Cancel'
    const cancelBefore = shown.length
    win.webContents.reload()
    await sleep(2500)
    step('reloadCancel', { marker: await run('window.__marker'), dirty: await run('window.__dirty'), newDialogs: shown.length - cancelBefore })

    // 처리기가 없으면 막힌 닫기는 말없이 취소된다
    const bare = await makeWindow(false)
    await bare.webContents.executeJavaScript('window.__dirty = true')
    let bareClosed = false
    bare.once('closed', () => { bareClosed = true })
    bare.close()
    await sleep(1500)
    step('noHandler', { closed: bareClosed })

    // 끝내는 중이면 처리기가 막음을 무시하고 보낸다 - 물음도 없다
    await run('window.__dirty = true')
    leaving = true
    const leavingBefore = shown.length
    let closed = false
    win.once('closed', () => { closed = true })
    win.close()
    await sleep(2500)
    step('leaving', { closed, newDialogs: shown.length - leavingBefore })
    if (!bare.isDestroyed()) bare.destroy()
  } catch (err) {
    result.error = String((err && err.stack) || err)
  } finally {
    server.close()
    finish(result.error ? 2 : 0)
  }
})
