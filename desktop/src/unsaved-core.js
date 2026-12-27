'use strict'
// 저장하지 않은 작업 보호의 코어(D492) — electron 을 import 하지 않는 순수 모듈이다. 창 닫기 · 끝내기 · 새로고침 · 업데이트 설치 앞에서
// 화면에 "지금 닫으면 잃는 것이 있나" 를 묻고, 있으면 Save / Discard / Cancel 로 사람에게 되묻는 순서를 정한다. 창과 네이티브 대화상자는 접착층
// (`unsaved.js`)이 주입한다 — 이 파일은 시험이 가짜 의존성으로 잰다(`desktop/test/unsaved-core.test.mjs`).
//
// 화면이 답하는 것은 평범한 자료뿐이다: 'query' → {items: [{id, label, canSave}]}, 'save' → {ok, failed: [{label, error}]}, 'discard' → {ok}.
// 셸은 그 모양을 다시 읽는다(`readReport` · `readSave`) — 읽을 수 없는 답은 "답이 없다" 와 같이 다룬다. 화면이 보낸 글은 대화상자에 그대로 싣지
// 않고 제어 문자를 걷고 길이를 자른다.
//
// 대화상자의 선택은 되돌릴 수 있는 쪽부터 끝낸다: Save 는 저장을 시키고(실패하면 떠나지 않는다), Discard 는 그 자리에서 아무것도 지우지 않고
// "버려도 된다" 만 돌려준다. 정리(`finish`)는 호출한 쪽이 되돌릴 수 없는 단계에 들어설 때 부른다 — 뒤의 확인(도는 일을 멈출까요)에서 취소하면
// 아무것도 버려지지 않아야 하기 때문이다.

const QUERY_WAIT_MS = 3_000        // 화면이 목록을 답하는 상한 — 보통은 즉시다. 넘기면 화면이 멈춘 것으로 본다
const SAVE_WAIT_MS = 20_000        // 저장을 시킨 뒤 기다리는 상한 — 서버에 쓰는 저장이 몇 초 걸릴 수 있다
const DISCARD_WAIT_MS = 2_000      // 정리를 시킨 뒤 기다리는 상한 — 기다림이 끝나도 떠난다

const MAX_ITEMS = 24               // 화면이 보고하는 항목의 상한
const SHOWN_ITEMS = 8              // 대화상자에 적는 줄의 상한
const MAX_ID = 64
const MAX_LABEL = 80
const MAX_ERROR = 160

const REASONS = Object.freeze(['close', 'quit', 'reload', 'update'])

// 물을 앱 문서가 없다(상태 창 · 창이 없음) — 지킬 작업도 없다. 화면이 답한 `null` 과 섞이지 않게 따로 둔 표지다.
const NO_PAGE = Object.freeze({ noPage: true })

const UNREACHABLE = 'Nabla could not check for unsaved work, so the update was not installed. Try again.'
const KEPT_OPEN = 'The update was not installed because you chose to keep your unsaved work open. Save it, then try again.'
const NOT_SAVED = 'Your unsaved work could not be saved, so the update was not installed. Save it yourself or discard it, then try again.'

const noop = () => {}
const quietLog = { info: noop, warn: noop, error: noop }

// 대화상자 줄을 속일 수 있는 글자 — 제어 문자 · 줄 구분 · 방향 제어 · 폭 없는 글자. 소스에 이스케이프를 적지 않으려고 코드 포인트로 가른다.
function strippable(code) {
  return code <= 0x1f || (code >= 0x7f && code <= 0x9f) || (code >= 0x200b && code <= 0x200f) || (code >= 0x2028 && code <= 0x202e)
    || (code >= 0x2060 && code <= 0x2069) || code === 0xfeff
}

// 화면이 보낸 글 → 한 줄의 짧은 글. 비면 fallback.
function cleanText(raw, max, fallback) {
  const text = typeof raw === 'string' ? raw : ''
  let out = ''
  for (const ch of text) out += strippable(ch.codePointAt(0)) ? ' ' : ch
  out = out.replace(/\s+/g, ' ').trim()
  if (out.length > max) out = `${out.slice(0, max - 1).trimEnd()}…`
  return out || fallback
}

// 'query' 의 답 → {items, extra} | null(읽을 수 없다). NO_PAGE 는 빈 목록이다.
function readReport(raw) {
  if (raw === NO_PAGE) return { items: [], extra: 0 }
  if (!raw || typeof raw !== 'object' || !Array.isArray(raw.items)) return null
  const items = []
  const seen = new Set()
  for (const row of raw.items.slice(0, MAX_ITEMS)) {
    if (!row || typeof row !== 'object') continue
    const id = typeof row.id === 'string' && row.id.length > 0 && row.id.length <= MAX_ID ? row.id : null
    if (!id || seen.has(id)) continue
    seen.add(id)
    items.push({ id, label: cleanText(row.label, MAX_LABEL, 'Unsaved work'), canSave: row.canSave === true })
  }
  return { items, extra: Math.max(0, raw.items.length - MAX_ITEMS) }
}

// 'save' 의 답 → {ok, failed: [{label, error}]}. 읽을 수 없으면 저장되지 않은 것으로 본다(떠나지 않는다).
function readSave(raw) {
  if (raw === NO_PAGE) return { ok: true, failed: [] }
  if (!raw || typeof raw !== 'object' || typeof raw.ok !== 'boolean') return { ok: false, failed: [] }
  const failed = (Array.isArray(raw.failed) ? raw.failed : []).slice(0, SHOWN_ITEMS).map((row) => ({
    label: cleanText(row && row.label, MAX_LABEL, 'Unsaved work'),
    error: cleanText(row && row.error, MAX_ERROR, ''),
  }))
  return { ok: raw.ok, failed }
}

const EFFECT = {
  close: 'Closing Nabla now would lose it.',
  quit: 'Quitting Nabla now would lose it.',
  reload: 'Reloading now would lose it.',
  update: 'Installing the update restarts Nabla and would lose it.',
}

// 대화상자의 명세 — 버튼 순서와 그 뜻(`actions`)을 같이 돌려준다. 접착층은 `showMessageBox` 에 그대로 싣고 누른 번호를 돌려준다.
// 저장할 수 없는 항목이 하나라도 있으면 Save 를 내지 않는다(저장한다고 해 놓고 버리는 일이 없게) — 기본 단추는 늘 안전한 쪽(Save · Cancel)이다.
function dialogFor(reason, report) {
  const canSave = report.items.length > 0 && report.items.every((item) => item.canSave)
  const lines = report.items.slice(0, SHOWN_ITEMS).map((item) => `• ${item.label}`)
  const hidden = Math.max(0, report.items.length - SHOWN_ITEMS) + (report.extra || 0)
  if (hidden > 0) lines.push(`• and ${hidden} more`)
  const keeps = reason === 'update' ? 'goes back to Nabla and the update stays ready' : 'goes back to Nabla'
  const tail = canSave
    ? `Save keeps it, Discard throws it away, and Cancel ${keeps}.`
    : `Some of it cannot be saved from here. Discard throws it away; Cancel ${keeps} so you can keep it.`
  const actions = canSave ? ['save', 'discard', 'cancel'] : ['discard', 'cancel']
  const buttons = actions.map((a) => ({ save: 'Save', discard: 'Discard', cancel: 'Cancel' })[a])
  return {
    type: 'warning',
    message: 'Nabla has unsaved work',
    detail: `${lines.join('\n')}\n\n${EFFECT[reason] || EFFECT.quit} ${tail}`,
    buttons,
    actions,
    defaultId: canSave ? 0 : buttons.length - 1,
    cancelId: buttons.length - 1,
    noLink: true,
  }
}

function saveFailedSpec(result) {
  const lines = result.failed.map((row) => `• ${row.label}${row.error ? `: ${row.error}` : ''}`)
  return {
    type: 'error',
    message: 'Your unsaved work could not be saved',
    detail: `${lines.length ? `${lines.join('\n')}\n\n` : ''}Nothing was closed. Fix the problem and try again, or discard the work when you leave.`,
    buttons: ['OK'],
    defaultId: 0,
    cancelId: 0,
    noLink: true,
  }
}

// 의존성(접착층이 주입, 시험은 가짜로):
//   ask(kind, signal) → 약속 — 화면에 'query' | 'save' | 'discard' 를 묻고 답을 돌려준다. 앱 문서가 없으면 NO_PAGE. 신호가 중단되면 기다림을 접는다.
//   choose(spec) → 약속(누른 단추의 번호)      alert(spec) → 약속 — 확인 하나뿐인 알림
//   waits — {query, save, discard} 밀리초(시험이 줄인다)
// check(reason) 가 돌려주는 것: {proceed, outcome, reason?, finish()}
//   proceed true  — outcome 은 clean(잃을 것이 없다) · saved · discarded · unreachable(화면이 답하지 않았다 — 끝내기 · 새로고침은 떠난다)
//   proceed false — outcome 은 cancelled · not-saved · unreachable(업데이트만: 모르는 채 재시작하지 않는다). reason 은 사람이 읽을 한 줄.
//   finish() — 되돌릴 수 없는 단계 앞에서 부른다. Discard 였다면 화면에 정리를 시킨다(상한이 지나면 그냥 떠난다). 그 밖에는 아무 일도 없다.
function createUnsavedGuard({ ask, choose, alert, log = quietLog, waits = {} }) {
  const wait = { query: QUERY_WAIT_MS, save: SAVE_WAIT_MS, discard: DISCARD_WAIT_MS, ...waits }
  let tail = Promise.resolve()

  // 상한을 이 코어가 건다 — 화면이 멈춰도 끝내기가 영영 걸리지 않게(접착층의 타이머에 기대지 않는다). 상한이 지나면 신호를 중단해 접착층이 대기를 접는다.
  function call(kind) {
    const controller = new AbortController()
    let timer = null
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => {
        controller.abort()
        reject(Object.assign(new Error(`no answer to ${kind} within ${wait[kind]} ms`), { code: 'ETIMEDOUT' }))
      }, wait[kind])
    })
    return Promise.race([Promise.resolve().then(() => ask(kind, controller.signal)), timeout]).finally(() => clearTimeout(timer))
  }

  const verdict = (proceed, outcome, extra = {}) => ({ proceed, outcome, finish: async () => {}, ...extra })

  async function discardNow() {
    try {
      await call('discard')
    } catch (err) {
      log.warn('could not tell the window to drop its unsaved work', String((err && err.message) || err))
    }
  }

  async function run(reason) {
    let report = null
    let failure = null
    try {
      report = readReport(await call('query'))
    } catch (err) {
      failure = String((err && err.message) || err)
    }
    if (!report) {
      // 화면이 답하지 않았다. 끝내기 · 새로고침은 멈추지 않는다 — 멈춘 화면 때문에 앱이 끝나지 않는 쪽이 더 나쁘다. 업데이트는 미룰 수 있고
      // 모르는 채 재시작하면 쓰던 작업이 사라지므로 설치하지 않는다(창 닫기가 세지 못해도 끝내고 업데이트는 세지 못하면 미루는 D146 · D148 과 같은 결).
      log.warn('could not read the unsaved work of the window', { reason, error: failure || 'unreadable answer' })
      return reason === 'update'
        ? verdict(false, 'unreachable', { reason: UNREACHABLE })
        : verdict(true, 'unreachable')
    }
    if (!report.items.length) return verdict(true, 'clean')

    const spec = dialogFor(reason, report)
    let picked
    try {
      picked = await choose(spec)
    } catch (err) {
      log.warn('the unsaved-work dialog failed; keeping Nabla open', String((err && err.message) || err))
      return verdict(false, 'cancelled', { reason: KEPT_OPEN })
    }
    const action = spec.actions[picked] || 'cancel'
    log.info('unsaved work', { reason, items: report.items.length + report.extra, action })
    if (action === 'cancel') return verdict(false, 'cancelled', { reason: KEPT_OPEN })
    if (action === 'discard') return verdict(true, 'discarded', { finish: discardNow })

    let saved
    try {
      saved = readSave(await call('save'))
    } catch (err) {
      log.warn('saving the unsaved work did not finish', String((err && err.message) || err))
      saved = { ok: false, failed: [] }
    }
    if (saved.ok) return verdict(true, 'saved')
    try {
      await alert(saveFailedSpec(saved))
    } catch (err) {
      log.warn('could not show the save failure', String((err && err.message) || err))
    }
    return verdict(false, 'not-saved', { reason: NOT_SAVED })
  }

  // 한 번에 하나 — 창 닫기의 물음이 떠 있는 동안 업데이트나 새로고침이 두 번째 대화상자를 겹쳐 띄우지 않는다. 앞 물음이 끝난 뒤에 자기 물음을 새로 묻는다.
  function check(reason) {
    const why = REASONS.includes(reason) ? reason : 'quit'
    const next = tail.then(() => run(why), () => run(why))
    tail = next.catch(noop)
    return next
  }

  return { check }
}

module.exports = {
  QUERY_WAIT_MS,
  SAVE_WAIT_MS,
  DISCARD_WAIT_MS,
  MAX_ITEMS,
  SHOWN_ITEMS,
  REASONS,
  NO_PAGE,
  UNREACHABLE,
  KEPT_OPEN,
  NOT_SAVED,
  cleanText,
  readReport,
  readSave,
  dialogFor,
  createUnsavedGuard,
}
