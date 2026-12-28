// 런타임이 청한 Nabla 자리(`openPlace`, D670)를 셸의 입구로 잇는 모듈 수준의 손잡이 - Chat 의 런타임 호스트(features/chat/runtimeHost.js)는 App 의 입구를 props 로
// 받지 않는다. App 이 여는 함수와 "Chat 탭이 화면에 보이는가" 를 놓고, 호스트는 청을 검사한 뒤 받을 때 이 둘을 지금 값으로 읽는다.
let opener = null
let recovery = null
let chatShown = false
const shownListeners = new Set()

/** App 이 여는 함수를 건다 - 걷는 함수를 돌려준다(같은 함수일 때만 걷는다) */
export function setPlaceOpener(fn) {
  opener = typeof fn === 'function' ? fn : null
  return () => { if (opener === fn) { opener = null; recovery = null } }
}

/** Chat 탭이 화면에 보이는가 - App 이 바뀔 때마다 놓는다(Settings 칸 · Studio 가 덮으면 거짓이다) */
export const setChatShown = (shown) => {
  const next = shown === true
  if (chatShown === next) return
  chatShown = next
  // 터미널에서 직접 로그인한 경우에도 Chat으로 돌아오면 원래 계정만 한 번 다시 확인한다.
  if (chatShown && recovery) confirmAgentLogin(recovery.agentId, recovery.environmentId)
  for (const fn of shownListeners) fn(chatShown)
}
export const chatShownNow = () => chatShown
export const subscribeChatShown = (fn) => {
  shownListeners.add(fn)
  return () => shownListeners.delete(fn)
}

/** 셸의 입구가 걸렸는가 - 멤버 앱은 걸지 않는다(Chat 칸이 제 Create project 창을 여는 것도 이것을 따른다) */
export const hasPlaceOpener = () => opener !== null

/** 검사를 마친 자리 하나를 연다 - 여는 함수가 없으면(멤버 앱 · 아직 걸리지 않음) 아무것도 하지 않는다 */
export function openPlace(place, onRecovered) {
  if (!opener) return false
  const recovering = place.place === 'agents' && !!place.agentId && typeof onRecovered === 'function'
  if (opener(place, recovering) === false) return false
  if (recovering) recovery = { agentId: place.agentId, environmentId: place.environmentId ?? null, onRecovered }
  return true
}

/** 그 계정의 로그인이 끝났다 - `environmentId` 는 본인의 다른 컴퓨터의 것일 때 그 엔진이다(D883) */
export function confirmAgentLogin(agentId, environmentId = null) {
  if (!recovery || recovery.agentId !== agentId || recovery.environmentId !== environmentId) return
  const { onRecovered } = recovery
  recovery = null
  onRecovered()
}
