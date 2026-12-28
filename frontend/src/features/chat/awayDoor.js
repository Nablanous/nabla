// 본인의 다른 컴퓨터가 한 답을 읽는 규칙(D886) - 대화에 선 카드(awayBuilder.js)와 루틴 카드(routineCards.js)가 함께 쓴다. 문이 한 말에는 `code` 가 있고 그 컴퓨터의 앱이 한 말에는 없다.
//
// 못 한 까닭은 셋으로 갈린다. 그 컴퓨터가 카드를 거절했으면(이름이 겹친다) 이 PC 에서와 같다. 문이 거절했으면(꺼졌다 · 승인이 없다 · 옛 판이다) 아무것도 하지 않은 것이니 그 한 줄을 그대로 보인다
// (`unreached` - 에이전트가 계획을 고쳐도 풀리지 않으므로 대화에 넘기지 않는다). 답을 듣지 못했으면 했을 수 있어 까닭을 싣지 않는다 - 카드가 먼저 확인하거나, 다시 누르면 같은 부탁이 같은 답을 받는다.
const LOST = new Set(['connection_lost', 'computer_slow', 'computer_failed', 'answer_too_large'])

const atTheDoor = (error) => typeof error?.code === 'string'
const line = (error) => Object.assign(new Error(error.message, { cause: error.message }), { unreached: true })

/** 읽기의 실패 - 문의 409(옛 판)가 이름이 겹쳤다는 409 로 읽히지 않게 먼저 갈라 둔다 */
export const reading = (error) => { throw atTheDoor(error) ? line(error) : error }
/** 사람이 누른 것의 실패 */
export const sending = (error) => { throw LOST.has(error?.code) ? new Error(error.message) : atTheDoor(error) ? line(error) : error }
