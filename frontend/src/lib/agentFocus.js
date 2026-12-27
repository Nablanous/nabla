// "이 에이전트가 로스터에 서면 그 상세를 열어 달라" 는 신호 한 건 - 방금 만든 에이전트를 여는 길(tabs/Agents.jsx)이 올린다.
// lib/justAdded.js 와 같은 모양의 모듈 저장소다(App.jsx 를 거치지 않는다) - 로스터가 그 편을 아직 읽지 못했어도 읽은 뒤에 열린다.
// 이미 있는 에이전트로 가는 길(Studio 의 `Edit agent` 도)은 이 신호가 아니라 App 의 `agentOpen` 이다 - 허브를 홈으로 돌리는 신호와 겹치지 않는다.
// 읽기만으로는 거두지 않는다(개발 서버의 StrictMode 가 효과를 두 번 돌려도 신호가 사라지지 않게). 그 신호로 움직이는 소비자(상세를 열거나, 저장하지 않은 글이 있어
// 먼저 묻는다)가 자기가 읽은 seq 로 거둔다.
// 순수 모듈이다(React import 없음, 훅은 lib/useAgentFocus.js) - 노드 시험이 부른다(tests/surface/test_agent_focus_logic.py).
export const EXPIRES_MS = 15000   // 허브가 이 안에 읽지 못한 신호는 낡았다 - 한참 뒤 허브를 열 때 지난 요청이 상세를 열지 않는다

let current = null                // { id, seq, at } | null
let lastSeq = 0
const listeners = new Set()
const emit = () => { for (const l of [...listeners]) l() }

/** 에이전트 상세를 열어 달라고 청한다. id 가 문자열이 아니거나 비면 아무것도 하지 않는다. `seq` 는 청할 때마다 늘어 같은 에이전트를 다시 청해도 효과가 다시 돈다. */
export function requestAgentFocus(id, now = Date.now()) {
  if (typeof id !== 'string' || !id) return null
  current = { id, seq: ++lastSeq, at: now }
  emit()
  return current
}

/** 신호를 거둔다. 소비자가 자기가 읽은 `seq` 로 부르며, 그 사이 더 새 신호가 왔으면 지우지 않는다. */
export function clearAgentFocus(seq) {
  if (current && current.seq === seq) { current = null; emit() }
}

export const getAgentFocus = () => current

export function subscribeAgentFocus(listener) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

/** 신호가 아직 쓸 만한가 - 신호가 있고 낡지 않았다. */
export function isFreshFocus(entry, now = Date.now()) {
  return Boolean(entry) && now - entry.at >= 0 && now - entry.at < EXPIRES_MS
}
