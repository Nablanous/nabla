// 이 브라우저에서 이 PC 주인의 Chat 이 지난번에 섰는가(D783) - 참이면 앱이 상태를 묻기 전에 런타임 묶음부터 읽고, 런타임이 기억하는 목록으로 Chat 을 먼저 그린다.
// 적는 것은 섰다는 표시 하나다(글 · 목록 · 이름은 적지 않는다 - 목록은 런타임이 제 저장소에 둔다). 저장소가 막힌 창에서는 늘 거짓이라 예전처럼 상태를 먼저 묻는다.
const KEY = 'nabla.chat.stood'

export function chatStoodHere() {
  try { return window.localStorage.getItem(KEY) === '1' } catch { return false }
}

/** Chat 이 섰다(`true`) · 이 판에는 설 Chat 이 없다(`false` - 엔진이 구성되지 않았거나 사람이 껐다) */
export function rememberChatStood(stood) {
  try {
    if (stood) window.localStorage.setItem(KEY, '1')
    else window.localStorage.removeItem(KEY)
  } catch { /* 막힌 저장소 - 다음에도 상태를 먼저 묻는다 */ }
}
