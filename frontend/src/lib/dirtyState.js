// 저장하지 않은 작업의 등록부(D492) — 편집기 · 폼 · 입력칸이 "지금 닫으면 잃는 것이 있다" 를 여기에 적고, 떠남 보호(웹의 beforeunload · 데스크톱 셸의 묻기,
// lib/unloadGuard.js)가 한 곳에서 읽는다. React 도 브리지도 부르지 않는 순수 모듈이라 node 시험이 그대로 불러 잰다(`desktop/test/unsaved-registry.test.mjs`).
// 화면은 직접 부르지 않고 훅 `useDirtyGuard`(lib/useDirtyGuard.js)를 쓴다.
//
// 항목 하나 = {id, label, dirty, save?, discard?}
//   · label   — 사람에게 보이는 이름(셸의 대화상자 줄, 영어). 예: `Studio · My team`
//   · dirty   — 지금 잃을 것이 있나. 거짓이면 목록에 오르지 않는다
//   · save    — 있으면 "저장" 을 시킬 수 있다: 저장했으면 true(또는 undefined), 못 했으면 false · {ok: false, error} · 예외. 모든 항목에 있어야 셸이 Save 를 낸다
//   · discard — 있으면 사람이 버리기로 했을 때 정리한다(예: 저장해 둔 초안 지우기). 셸은 되돌릴 수 없는 단계 앞에서만 부른다
// 같은 id 를 다시 적으면 덮는다. 목록(snapshot)은 바뀔 때만 새 객체다 - 구독자는 `===` 로 바뀜을 알 수 있다.

const entries = new Map()      // id → {id, label, dirty, save, discard}
const listeners = new Set()

const EMPTY = Object.freeze({ dirty: false, items: Object.freeze([]) })
let snapshot = EMPTY

const sameItems = (a, b) => a.length === b.length
  && a.every((item, i) => item.id === b[i].id && item.label === b[i].label && item.canSave === b[i].canSave)

function rebuild() {
  const items = []
  for (const entry of entries.values()) {
    if (entry.dirty) items.push(Object.freeze({ id: entry.id, label: entry.label, canSave: typeof entry.save === 'function' }))
  }
  if (sameItems(items, snapshot.items)) return
  snapshot = items.length ? Object.freeze({ dirty: true, items: Object.freeze(items) }) : EMPTY
  for (const listener of [...listeners]) listener(snapshot)
}

const cleanLabel = (label) => (typeof label === 'string' && label.trim() ? label.trim() : 'Unsaved work')

/** 항목을 적는다(같은 id 면 덮는다). dirty 가 거짓이어도 항목은 남아 있다가 나중에 참이 될 수 있다. */
export function setDirtyEntry(id, { label, dirty, save, discard } = {}) {
  if (typeof id !== 'string' || !id) return
  entries.set(id, {
    id,
    label: cleanLabel(label),
    dirty: dirty === true,
    save: typeof save === 'function' ? save : undefined,
    discard: typeof discard === 'function' ? discard : undefined,
  })
  rebuild()
}

/** 항목을 지운다(편집기가 닫혔다). */
export function removeDirtyEntry(id) {
  if (entries.delete(id)) rebuild()
}

/** 지금 잃을 것이 있는 항목들 — {dirty, items: [{id, label, canSave}]}. 바뀌지 않았으면 같은 객체. */
export const getDirtySnapshot = () => snapshot

/** 목록이 바뀔 때마다 부른다(첫 호출은 없다). 해제 함수를 돌려준다. */
export function subscribeDirty(listener) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

const reasonOf = (err) => String((err && err.message) || err || 'Not saved.').slice(0, 200)

/** 잃을 것이 있는 항목을 하나씩 저장한다(등록한 순서대로, 하나가 실패해도 나머지는 시도한다).
 *  → {ok, failed: [{id, label, error}]}. 저장할 수 없는 항목(save 없음)이 있으면 ok 가 아니다. */
export async function saveDirty() {
  const failed = []
  for (const entry of [...entries.values()].filter((e) => e.dirty)) {
    if (typeof entry.save !== 'function') {
      failed.push({ id: entry.id, label: entry.label, error: 'This cannot be saved from here.' })
      continue
    }
    try {
      const out = await entry.save()
      if (out === false) failed.push({ id: entry.id, label: entry.label, error: 'Not saved.' })
      else if (out && out.ok === false) failed.push({ id: entry.id, label: entry.label, error: reasonOf(out.error) })
    } catch (err) {
      failed.push({ id: entry.id, label: entry.label, error: reasonOf(err) })
    }
  }
  return { ok: failed.length === 0, failed }
}

/** 사람이 버리기로 한 항목의 정리를 시킨다 - 실패는 삼킨다(떠나는 길을 막지 않는다). */
export async function discardDirty() {
  for (const entry of [...entries.values()].filter((e) => e.dirty && typeof e.discard === 'function')) {
    try {
      await entry.discard()
    } catch {
      // 정리하지 못해도 사람은 이미 버리기로 했다
    }
  }
  return { ok: true }
}

/** 시험용 — 등록부를 비운다. */
export function resetDirtyForTests() {
  entries.clear()
  listeners.clear()
  snapshot = EMPTY
}
