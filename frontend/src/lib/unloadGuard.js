// 떠남 보호(D492) — 등록부(lib/dirtyState.js)를 바깥 세계에 잇는다. 두 가지다.
//
//   1. beforeunload — 잃을 것이 있는 동안에만 건다(깨끗하면 달지 않는다: 브라우저의 뒤로/앞으로 캐시를 막지 않고, 묻지도 않는다). 웹에서는 브라우저가 "사이트를
//      나가시겠습니까" 를 묻는다. 데스크톱 셸에서는 같은 막음이 셸의 `will-prevent-unload` 로 가서 셸이 새로고침 같은 떠남을 중재한다(desktop/src/unsaved.js).
//   2. 셸의 물음에 답하는 응답기 — 데스크톱 셸의 preload 브리지(`window.nabla.desktop.unsaved`)가 있으면, 셸이 창 닫기 · 끝내기 · 새로고침 · 업데이트 설치 앞에서
//      'query'(잃을 항목 목록) · 'save'(저장) · 'discard'(버리기로 한 것의 정리)를 묻는다. 답은 평범한 자료이고 셸이 모양을 다시 읽는다. 브리지가 없으면(웹) 응답기는 없다.
//
// 이 파일은 React 를 부르지 않는다. `installUnloadGuard()` 는 main.jsx 에서 한 번 부르고, 화면 코드가 막음을 따로 달지 않는다
// (`tests/governance/test_unsaved_work_guard.py` 가 beforeunload 를 거는 곳이 여기 하나뿐임을 잰다).
import { discardDirty, getDirtySnapshot, saveDirty, subscribeDirty } from './dirtyState.js'

// 브라우저가 떠남 앞에 묻게 하는 표준 방법 — 글은 브라우저가 정한다(여기서 정할 수 없다)
const block = (event) => {
  event.preventDefault()
  event.returnValue = ''
}

/** 셸의 물음에 대한 답 — 'query' → {items: [{id, label, canSave}]} · 'save' → {ok, failed: [{label, error}]} · 'discard' → {ok}. 모르는 물음은 null. */
export async function answerUnsaved(kind) {
  if (kind === 'query') {
    return { items: getDirtySnapshot().items.map(({ id, label, canSave }) => ({ id, label, canSave })) }
  }
  if (kind === 'save') {
    const { ok, failed } = await saveDirty()
    return { ok, failed: failed.map(({ label, error }) => ({ label, error })) }
  }
  if (kind === 'discard') return discardDirty()
  return null
}

const bridgeOf = (win) => (win && win.nabla && win.nabla.desktop && win.nabla.desktop.unsaved) || null

/** 떠남 보호를 켠다(한 번). 돌려주는 해제 함수는 시험이 쓴다. win 은 시험이 가짜 창을 넣는 자리다. */
export function installUnloadGuard(win = typeof window !== 'undefined' ? window : null) {
  if (!win) return () => {}
  let armed = false
  const sync = () => {
    const want = getDirtySnapshot().dirty
    if (want && !armed) {
      win.addEventListener('beforeunload', block)
      armed = true
    } else if (!want && armed) {
      win.removeEventListener('beforeunload', block)
      armed = false
    }
  }
  const unsubscribe = subscribeDirty(sync)
  sync()
  const bridge = bridgeOf(win)
  let unbind = () => {}
  if (bridge && typeof bridge.respond === 'function') {
    try {
      unbind = bridge.respond(answerUnsaved) || unbind
    } catch {
      // 셸이 응답기를 받지 못한다 - 셸은 답이 없는 것으로 다룬다(끝내기는 막지 않고 업데이트는 미룬다)
    }
  }
  return () => {
    unsubscribe()
    if (armed) win.removeEventListener('beforeunload', block)
    armed = false
    unbind()
  }
}
