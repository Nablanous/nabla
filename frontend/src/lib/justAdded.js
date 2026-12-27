// 방금 만든 에이전트 한 편의 신호 - Create agent 가 끝나면 Studio 를 닫고 Agent Hub 로 돌아가 그 카드를 잠깐 강조하고 토스트 한 줄(`Added {이름}`)을 띄우는 데 쓴다(UI5).
// App.jsx 를 거치지 않는 모듈 저장소다(lib/liveData.js 와 같은 모양) - 허브가 아직 마운트되기 전에 올려도 마운트 때 읽는다.
// 이름은 싣지 않는다: 만드는 길 셋(폼 · 제공 끝점 · dsh 빌더)이 모두 id 만 넘기고, 허브가 로스터 행에서 이름을 읽는다(id 를 화면에 보이지 않는다).
// 읽으면서 거두지 않는다 - 소비자가 강조를 끝낼 때(`clearJustAdded(seq)`) 거둔다. 그래서 StrictMode 의 이중 효과에서도 신호가 사라지지 않는다.
// 순수 모듈이다(React import 없음, 훅은 lib/useJustAdded.js) - 노드 시험이 부른다(tests/surface/test_just_added_logic.py).
export const HIGHLIGHT_MS = 2000
// 허브가 이 안에 읽지 못한 신호(탭을 한 번도 안 열었거나 Studio 가 닫히지 않았다)는 낡았다 - 한참 뒤 허브를 열 때 지난 일을 알리지 않는다
export const EXPIRES_MS = 15000

let current = null              // { id, seq, at } | null
let lastSeq = 0
const listeners = new Set()
const emit = () => { for (const l of [...listeners]) l() }

/** 방금 만든 에이전트를 알린다. id 가 없으면 아무것도 하지 않는다. `seq` 는 알림마다 늘어 같은 에이전트를 다시 알려도 효과가 다시 돈다. */
export function announceAdded(id, now = Date.now()) {
  if (typeof id !== 'string' || !id) return null
  current = { id, seq: ++lastSeq, at: now }
  emit()
  return current
}

/** 신호를 거둔다. 소비자가 자기가 읽은 `seq` 로 부르며, 그 사이 더 새 신호가 왔으면 지우지 않는다. */
export function clearJustAdded(seq) {
  if (current && current.seq === seq) { current = null; emit() }
}

export const getJustAdded = () => current

export function subscribeJustAdded(listener) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

/** 신호가 아직 알릴 만한가 - 신호가 있고 낡지 않았다. */
export function isFresh(entry, now = Date.now()) {
  return Boolean(entry) && now - entry.at >= 0 && now - entry.at < EXPIRES_MS
}

/** 토스트 한 줄. 이름은 길면 자른다(토스트는 한 줄이다). 이름을 모르면 빈 글 - 호출 쪽이 알리지 않는다. */
export function addedMessage(name) {
  const text = typeof name === 'string' ? name.trim() : ''
  if (!text) return ''
  return `Added ${text.length > 60 ? `${text.slice(0, 59)}…` : text}`
}
