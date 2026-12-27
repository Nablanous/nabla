// 위임 Task 의 엔진 스레드를 Chat 탭에서 연다(D651 3단계 - Tasks 상세 · 결과 창의 `Open in Chat`). 여는 일은 Chat 탭의 엔진 칸 몫이다 -
// `features/engine-chat/engineStatus.js` 의 `openInChat(threadId)` 하나가 탭을 바꾸고, Chat 칸이 런타임이 선 뒤 손잡이의 `openThread` 에 맡긴다(계약 6).
// 이름공간으로 읽는다 - 그 함수가 없는 빌드(그 줄기가
// 들어오기 전)에서는 단추가 서지 않을 뿐 화면이 깨지지 않는다.
import * as engineChat from '../../features/engine-chat/engineStatus.js'

/** 이 빌드가 스레드를 Chat 에서 열 수 있는가 */
export const canOpenThread = () => typeof engineChat.openInChat === 'function'

/** 그 스레드를 Chat 탭에서 연다 - 열 길이 없거나 스레드 id 가 비면 아무것도 하지 않는다 */
export function openTaskThread(threadId) {
  const open = engineChat.openInChat
  if (typeof open === 'function' && typeof threadId === 'string' && threadId) open(threadId)
}
