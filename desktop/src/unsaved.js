'use strict'
// 저장하지 않은 작업 보호의 접착층(D492) — 코어(`unsaved-core.js`)에 창과 네이티브 대화상자를 이어 준다. 판단(무엇을 묻고 무엇을 하는가)은 코어가 하고, 여기는
//   ① 앱 문서(최상위 프레임)에만 묻고 그 문서의 답만 받는 IPC 한 쌍,
//   ② 네이티브 대화상자(최소화된 창은 먼저 복원한다 - 보이지 않는 대화상자가 앞을 막지 않게),
//   ③ 페이지의 beforeunload 가 떠남을 막았을 때의 중재(새로고침 같은, 셸이 묻지 않은 떠남)
// 를 맡는다.
//
// IPC 는 둘뿐이다 — 셸이 미는 `unsaved:request`({id, kind})와 창이 부르는 `unsaved:answer`({id, kind, answer}). 답은 셸이 낸 물음의 id 와 종류가 맞을 때 한 번만
// 받는다(그 id 는 셸이 지어 창으로만 보냈다). 보낸 쪽이 최상위 앱 문서가 아니면 거절한다 - 업데이터 · 웹 탭과 같은 `isAppSender` 문이다. 웹 칸에는 preload 도
// IPC 도 없으므로(D189) 이 길은 앱 문서의 것이다.
const { dialog, ipcMain } = require('electron')
const crypto = require('node:crypto')

const core = require('./unsaved-core')

const CHANNELS = Object.freeze({
  request: 'unsaved:request',
  answer: 'unsaved:answer',
})
const KINDS = Object.freeze(['query', 'save', 'discard'])

const ALLOW_RELOAD_MS = 5_000       // 허락한 새로고침 하나의 막음만 무시한다. 막음 없이 탐색이 확정돼도 닫고, 탐색이 확정되지 않으면 이 시간 뒤에 닫힌다

// log · getWindow() → BrowserWindow | null · isAppSender(event) · isAppDocument(url) · send(channel, payload) ·
// isLeaving() → bool(끝내기 · 업데이트로 이미 떠나기로 했다 - 페이지의 막음을 무시하고 보낸다) · waits(시험이 코어의 기다림을 줄인다)
function createUnsaved({ log, getWindow, isAppSender, isAppDocument, send, isLeaving, waits }) {
  const pending = new Map()       // id → {kind, resolve}
  let allowedUntil = 0            // 이때까지의 페이지 막음은 무시한다(허락한 새로고침)
  let reloading = false           // 새로고침을 묻는 중 - 겹쳐 묻지 않는다

  const liveWindow = () => {
    const win = getWindow()
    return win && !win.isDestroyed() && !win.webContents.isDestroyed() ? win : null
  }
  // 묻는 대상은 최상위 앱 문서뿐이다 - 상태 창(스플래시 · 기동 실패)에는 지킬 작업이 없다
  const appPage = () => {
    const win = liveWindow()
    return win && isAppDocument(win.webContents.getURL()) ? win : null
  }

  // 코어가 부르는 물음 - 앱 문서가 없으면 물을 곳이 없다(NO_PAGE). 신호가 중단되면(코어의 상한) 기다림을 접는다.
  function ask(kind, signal) {
    if (!appPage()) return Promise.resolve(core.NO_PAGE)
    return new Promise((resolve, reject) => {
      const id = crypto.randomUUID()
      const forget = () => pending.delete(id)
      pending.set(id, { kind, resolve: (answer) => { forget(); resolve(answer) } })
      signal.addEventListener('abort', () => { forget(); reject(new Error(`withdrawn: ${kind}`)) }, { once: true })
      try {
        send(CHANNELS.request, { id, kind })
      } catch (err) {
        forget()                                // 전송 예외는 코어의 타이머를 접는다. 그때도 대기 항목은 남기지 않는다
        reject(err)
      }
    })
  }

  // 최소화된 창 위의 확인 창은 보이지 않아 묻는 채로 걸린다(창 닫기의 확인과 같은 까닭) - 먼저 복원해 보이게 한다
  function surface() {
    const win = liveWindow()
    if (!win) return undefined
    if (win.isMinimized()) win.restore()
    win.show()
    return win
  }

  async function choose(spec) {
    const { type, message, detail, buttons, defaultId, cancelId, noLink } = spec
    const { response } = await dialog.showMessageBox(surface(), { type, message, detail, buttons, defaultId, cancelId, noLink })
    return response
  }

  async function alert(spec) {
    const { type, message, detail, buttons, defaultId, cancelId, noLink } = spec
    await dialog.showMessageBox(surface(), { type, message, detail, buttons, defaultId, cancelId, noLink })
  }

  const guard = core.createUnsavedGuard({ ask, choose, alert, log, waits })

  // 창의 답 - 낸 물음의 id 와 종류가 맞을 때 한 번만 받는다. 모르는 id(이미 접은 물음 · 지어낸 것)는 false.
  const guarded = (fn) => (event, payload) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn(payload)
  }
  ipcMain.handle(CHANNELS.answer, guarded((payload) => {
    const id = payload && typeof payload.id === 'string' ? payload.id : null
    const entry = id ? pending.get(id) : null
    if (!entry || !KINDS.includes(payload.kind) || entry.kind !== payload.kind) return false
    entry.resolve(payload.answer === undefined ? null : payload.answer)
    return true
  }))

  // 페이지의 beforeunload 가 떠남을 막았다(`will-prevent-unload`) - 화면은 저장하지 않은 작업이 있는 동안 늘 막는다. 이미 묻고 떠나기로 했거나(끝내기 · 업데이트 ·
  // 허락한 새로고침) 떠나는 중이면 막음을 무시하고 보낸다. 그렇지 않은 떠남은 새로고침뿐이다(이 창은 앱 문서 밖으로 이동하지 못한다 - `will-navigate`) -
  // 막힌 채로 두고 묻고, 사람이 떠나기로 하면 새로고침으로 떠난다. 이 이벤트의 처리기가 없으면 Electron 은 닫기 · 이동을 말없이 취소한다.
  function onPreventUnload(event) {
    if (isLeaving && isLeaving()) {
      event.preventDefault()
      return
    }
    if (Date.now() < allowedUntil) {
      allowedUntil = 0                         // 허락은 그 새로고침 하나의 것이다 - 쓰고 나면 다음 떠남은 다시 묻는다
      event.preventDefault()
      return
    }
    if (reloading) return
    reloading = true
    guard.check('reload')
      .then(async (verdict) => {
        if (!verdict.proceed) return
        await verdict.finish()                     // 정리가 끝난 뒤에 허락을 연다 - 정리가 길어져도 허락의 시간이 줄지 않는다
        allowedUntil = Date.now() + ALLOW_RELOAD_MS
        const win = liveWindow()
        if (win) win.webContents.reload()
      })
      .catch((err) => log.error('the reload question failed', err))
      .finally(() => { reloading = false })
  }

  return {
    check: guard.check,
    onPreventUnload,
    onDidNavigate: () => { allowedUntil = 0 },     // 탐색 확정 뒤 닫는다. did-start-loading 은 beforeunload 보다 먼저여서 허락한 새로고침까지 막는다
    pendingCount: () => pending.size,
  }
}

module.exports = { createUnsaved, CHANNELS, KINDS, ALLOW_RELOAD_MS }
