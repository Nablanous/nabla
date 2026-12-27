// 다른 화면에서 프로젝트의 방과 Agent Hub › Providers 를 여는 길(D813) - Inbox 의 프로젝트 보고와 개인 에이전트의 상세가 그 방을, 방의 관리자 칸이 Providers 를 연다.
// App 이 이 사건을 받는다(`App.jsx`). 부품마다 prop 을 몇 겹 내려보내지 않으려고 창의 사건으로 둔다(lib/taskBoardNav.js 와 같은 꼴).
const PROJECT = 'nabla:open-project-room'
const PROVIDERS = 'nabla:open-providers'
const ROUTINE = 'nabla:open-routine'

const listen = (name, handler) => {
  const on = (event) => handler(event.detail?.id ?? null)
  window.addEventListener(name, on)
  return () => window.removeEventListener(name, on)
}

/** 그 프로젝트의 방을 연다 */
export const openProjectRoom = (id) => { window.dispatchEvent(new window.CustomEvent(PROJECT, { detail: { id } })) }
/** 받는 쪽 - 되돌린 함수로 구독을 끊는다 */
export const onOpenProjectRoom = (handler) => listen(PROJECT, handler)

/** Providers 를 연다 - `id` 는 고를 줄(`sub-deepseek`)이고, 단추의 `onClick` 에 그대로 걸 수 있게 글이 아니면 고르지 않는다 */
export const openProviders = (id = null) => { window.dispatchEvent(new window.CustomEvent(PROVIDERS, { detail: { id: typeof id === 'string' ? id : null } })) }
export const onOpenProviders = (handler) => listen(PROVIDERS, handler)

/** 그 Routine 의 상세를 연다 */
export const openRoutine = (id) => { window.dispatchEvent(new window.CustomEvent(ROUTINE, { detail: { id } })) }
export const onOpenRoutine = (handler) => listen(ROUTINE, handler)
