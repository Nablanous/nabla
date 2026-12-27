// handoff 카드의 사람 동작 둘 - Approve(브라우저 세션만) · Cancel(`require_human`). 동작이 서버에 닿으면(성공이든 실패든) Inbox 의 handoff 읽기
// (lib/liveData.js 의 공용 저장소 - Inbox 의 카드와 레일의 수가 같은 줄을 본다)를 곧바로 다시 읽는다. 실패는 화면이 낡았다는 뜻일 수 있다(다른 창이 먼저 결정했다).
// 옛 자리는 useHandoffs.js 였다 - 대화마다의 기록 저장소(Chat 의 턴 아래 카드)는 Nabla 의 Chat 화면과 함께 걷었다(D654). 대화 옆 칸(D604)의 중계 멈춤은
// 그 중계와 함께 걷었다(D651 3단계).
import { api } from '../../api.js'
import { refreshRunHandoffs } from '../../lib/liveData.js'

const settle = async (call) => {
  try {
    return await call()
  } finally {
    refreshRunHandoffs(true)
  }
}

/** 사람의 Approve — 서버가 브라우저 세션을 확인하고 터미널을 띄운다(`{ handoff, terminal }`). 세션이 없으면 403 `needs: "session"` 이다. */
export const approveHandoff = (id, body) => settle(() => api.handoffs.approve(id, body))

/** 사람의 Cancel. */
export const cancelHandoff = (id) => settle(() => api.handoffs.cancel(id, {}))
