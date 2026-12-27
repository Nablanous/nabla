// 사람 쓰기가 끝났다는 신호(D607) - 초대 · 링크 · 역할 · 에이전트 실행 스위치 · 빼기가 서버에서 끝나면 api.js 가 울리고, Workspace 의 사람 칸이 듣고 다시 읽는다.
// 쓰기 화면(Settings › Members)은 비공개 people 모듈이라 core 화면이 import 할 수 없다 - 둘 다 아는 이 작은 core 모듈이 사이를 잇는다.
// React 와 저장소를 모른다. 창 안의 일이다(다른 창 · 다른 기기의 쓰기는 다음 읽기에서 보인다).
const listeners = new Set()

/** 사람 쓰기가 끝났다 */
export function notifyPeopleChanged() {
  for (const listener of [...listeners]) {
    try { listener() } catch { /* 듣는 쪽의 오류가 쓰기의 답을 막지 않는다 */ }
  }
}

/** 사람 쓰기가 끝날 때마다 부른다 - 끊는 함수를 돌려준다 */
export function onPeopleChanged(listener) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}
