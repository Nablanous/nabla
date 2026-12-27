// 일 하나의 상세를 여는 길(D590) - Team 상세 › Tasks · Inbox 의 카드 · Tasks 목록이 같은 ref 로 같은 상세를 연다. App 이 이 사건을 받아 Tasks 탭을 열고
// 그 ref 를 고른다(`App.jsx`). 부품마다 prop 을 몇 겹 내려보내지 않으려고 창의 사건으로 둔다(`REVEAL_WEB_TAB` 과 같은 꼴).
export const OPEN_TASK_EVENT = 'nabla:open-task'

/** ref 의 상세를 연다 - ref 는 `task_…` · `chat-…` · `run-…` */
export function openTaskDetail(ref) {
  if (typeof window === 'undefined' || typeof ref !== 'string' || !ref) return
  window.dispatchEvent(new window.CustomEvent(OPEN_TASK_EVENT, { detail: { ref } }))
}

// 기다리는 시작 승인을 다시 묻는 길(D790) - `Decide later` 로 미룬 창을 채팅의 팀 실행 카드가 다시 연다. 받는 쪽은 StartApprovalWindow 다
const REVIEW_START_EVENT = 'nabla:review-start'

/** 그 Task 의 승인 창을 연다 */
export function reviewStart(ref) {
  window.dispatchEvent(new window.CustomEvent(REVIEW_START_EVENT, { detail: { ref } }))
}

/** 승인 창 열기 요청을 받는다 - 되돌린 함수로 구독을 끊는다 */
export function onReviewStart(handler) {
  const listen = (e) => handler(e.detail.ref)
  window.addEventListener(REVIEW_START_EVENT, listen)
  return () => window.removeEventListener(REVIEW_START_EVENT, listen)
}

/** 상세 열기 요청을 받는다 - 되돌린 함수로 구독을 끊는다 */
export function onOpenTask(handler) {
  if (typeof window === 'undefined') return () => {}
  const listen = (e) => { const ref = e?.detail?.ref; if (typeof ref === 'string' && ref) handler(ref) }
  window.addEventListener(OPEN_TASK_EVENT, listen)
  return () => window.removeEventListener(OPEN_TASK_EVENT, listen)
}
