// 설계 어시스턴트가 이 설치에 있는가 - 화면이 묻는 한 원천이다(계획 14절 「경계의 모양」 의 프런트 슬롯 문단). 답은 셋이다.
//   있음 `present` - 목록(`GET /api/platform-agents`)에 어시스턴트가 있다(오늘은 Del 하나).
//   꺼짐 `off`     - 목록에는 없고, 어시스턴트 자신의 설정 화면이 꺼져 있다고 알렸다(`noteAssistantEnabled`, Settings › Design assistant 의 켜기 스위치, D581).
//                    꺼진 Del 의 목록도 빈 목록이라 목록만으로는 꺼짐과 없음을 가르지 못한다. 그래서 그 화면이 읽은 뒤에만 꺼짐이 보이고,
//                    다른 화면에게 꺼짐과 없음은 같은 "어시스턴트가 없다" 갈래다(새 대화의 상대 · 카드 · 입구는 `state === ASSISTANT_PRESENT` 로만 가른다).
//   없음 `absent`  - 목록이 비었거나 그 라우트가 없다. 404(`api.js` 가 싣는 `err.status`)는 오류가 아니라 이 답이다 - 어시스턴트 없는 판의 서버다.
// 그 밖의 실패(5xx · 403 · 끊김)는 오류다. 마지막 목록을 그대로 두고 `error` 를 단다(그것을 배너로 띄우던 Nabla 의 Chat 화면은 D654 에서 걷었다).
// 목록이 한 번도 답하지 않았으면(`loaded` 가 거짓) `state` 는 null 이다 - 모를 때는 어느 화면도 어시스턴트를 세우지 않는다.
// 화면들은 한 벌을 나눠 본다. 언제 읽을지는 부르는 쪽이 정하고(`readAssistant(force)`, `useAssistant(active)`), 늦게 온 앞 요청의 답은 순번으로 버린다.
import { useEffect, useSyncExternalStore } from 'react'
import { api } from '../api.js'

export const ASSISTANT_PRESENT = 'present'
export const ASSISTANT_OFF = 'off'
export const ASSISTANT_ABSENT = 'absent'

/** 목록의 답(`agents`)과 알린 켜짐(`enabled`)으로 셋 가운데 하나를 고른다. 목록이 아직 한 번도 답하지 않았으면 null 이다 */
export function assistantState({ agents, enabled, loaded }) {
  if (!loaded) return null
  if (Array.isArray(agents) && agents.length > 0) return ASSISTANT_PRESENT
  return enabled === false ? ASSISTANT_OFF : ASSISTANT_ABSENT
}

const EMPTY = { agents: null, enabled: null, error: null, loaded: false, state: null }
const store = { snap: EMPTY, seq: 0, inflight: null, listeners: new Set() }

// 같은 목록을 다시 읽으면 앞 배열을 그대로 둔다 - 다시 읽기마다 새 배열이면 그것을 보는 화면(Chat 의 상대 목록)이 바뀐 것 없이 다시 계산한다
const sameList = (a, b) => Array.isArray(a) && Array.isArray(b) && JSON.stringify(a) === JSON.stringify(b)

function emit(next) {
  const prev = store.snap
  const agents = sameList(prev.agents, next.agents) ? prev.agents : next.agents
  if (agents === prev.agents && next.enabled === prev.enabled && next.error === prev.error && next.loaded === prev.loaded) return
  const snap = { agents, enabled: next.enabled, error: next.error, loaded: next.loaded }
  store.snap = { ...snap, state: assistantState(snap) }
  for (const fn of store.listeners) fn()
}
const subscribe = (fn) => { store.listeners.add(fn); return () => store.listeners.delete(fn) }
const snapshot = () => store.snap

// 뒤에 시작한 읽기가 이 읽기를 앞질렀다 - 이 읽기의 답은 저장소에 닿지 않으므로 약속도 저장소에 실릴 답(도는 새 읽기, 없으면 지금 저장소)을 따른다.
// 그래야 부르는 쪽(Chat 의 탭 진입 읽기)이 "다 읽었다" 고 정합화를 돌릴 때 저장소가 그 답을 이미 들고 있다(교차 리뷰 3회차 P2: 앞질린 성공으로 빈 저장소를 정합화했다)
function followLatest() {
  if (store.inflight) return store.inflight
  if (store.snap.error) return Promise.reject(new Error(store.snap.error))
  return store.snap.state
}

/** 목록을 읽는다. 풀리는 값은 저장소에 실린 답(`present` · `off` · `absent`)이고 404 는 빈 목록(없음)으로 풀린다. 그 밖의 실패는 거절한다.
 *  `force` 가 거짓이면 도는 읽기에 합친다. 참이면(탭에 들어올 때 · 무언가 바뀌었을 수 있을 때) 늘 새 요청이고, 그 앞 요청의 늦은 답은 저장소에 닿지 않는다 -
 *  앞질린 읽기의 약속은 앞지른 읽기의 결과로 풀린다(`followLatest`) */
export function readAssistant(force = false) {
  if (store.inflight && !force) return store.inflight
  const seq = ++store.seq
  const pending = api.platformAgents()
    .catch((e) => { if (e?.status === 404) return []; throw e })
    .then((list) => {
      if (seq !== store.seq) return followLatest()
      emit({ ...store.snap, agents: Array.isArray(list) ? list : [], error: null, loaded: true })
      return store.snap.state
    }, (e) => {
      if (seq !== store.seq) return followLatest()
      emit({ ...store.snap, error: e?.message || String(e) })
      throw e
    })
    .finally(() => { if (store.inflight === pending) store.inflight = null })
  store.inflight = pending
  return pending
}

/** 어시스턴트 자신의 설정 화면이 켜짐을 알린다 - 그 화면이 읽은 값과 켜고 끈 뒤의 값. 불리언이 아니면 모름(null)이다. 꺼짐은 이것으로만 안다 */
export function noteAssistantEnabled(enabled) {
  const value = typeof enabled === 'boolean' ? enabled : null
  if (value !== store.snap.enabled) emit({ ...store.snap, enabled: value })
}

/** `{state, agents, enabled, error, loaded}` - `active` 가 참이 될 때 읽는다(도는 읽기에 합친다). 거짓이면 읽지 않고 나눠 보기만 한다
 *  (읽는 때를 스스로 정하는 화면 - Chat 은 탭에 들어올 때, Agent Hub 는 들어올 때와 Rescan 뒤에 `readAssistant(true)` 를 부른다) */
export function useAssistant(active = true) {
  useEffect(() => { if (active) readAssistant().catch(() => {}) }, [active])
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}
