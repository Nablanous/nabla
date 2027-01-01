// 본인의 다른 컴퓨터가 한 답을 읽는 규칙(D886) - 대화에 선 카드(awayBuilder.js)와 루틴 카드(routineCards.js)가 함께 쓴다. 문이 한 말에는 `code` 가 있고 그 컴퓨터의 앱이 한 말에는 없다.
//
// 못 한 까닭은 셋으로 갈린다. 그 컴퓨터가 카드를 거절했으면(이름이 겹친다) 이 PC 에서와 같다. 문이 거절했으면(꺼졌다 · 승인이 없다 · 옛 판이다) 아무것도 하지 않은 것이니 그 한 줄을 그대로 보인다
// (`unreached` - 에이전트가 계획을 고쳐도 풀리지 않으므로 대화에 넘기지 않는다). 답을 듣지 못했으면 했을 수 있어 까닭을 싣지 않는다 - 카드가 먼저 확인하거나, 다시 누르면 같은 부탁이 같은 답을 받는다.
import { needsConnecting } from '../../lib/ownComputer.js'

const LOST = new Set(['connection_lost', 'computer_slow', 'computer_failed', 'answer_too_large'])
const OFFLINE = new Set(['computer_offline', 'unreachable', 'connection_lost', 'computer_slow'])

const atTheDoor = (error) => typeof error?.code === 'string'
const line = (error) => Object.assign(new Error(error.message, { cause: error.message }), { unreached: true })

/** 읽기의 실패 - 문의 409(옛 판)가 이름이 겹쳤다는 409 로 읽히지 않게 먼저 갈라 둔다 */
export const reading = (error) => { throw atTheDoor(error) ? line(error) : error }
/** 사람이 누른 것의 실패 */
export const sending = (error) => { throw LOST.has(error?.code) ? new Error(error.message) : atTheDoor(error) ? line(error) : error }

/** 옛 판의 Nabla 가 이 길을 모른다(409 `update_needed`, 또는 `code` 없는 403) */
export const isOlderAway = (error) => error?.code === 'update_needed' || (error?.status === 403 && !error?.code)

/** 다른 컴퓨터에 묻지 못한 까닭 한 줄(D919) - `{ kind, code, line }`. 문은 그 컴퓨터를 `that computer` 라고 부르므로 이름을 알면 그 자리에 넣는다. 그런 말이 없는 문장은 고치지 않는다 */
export function awayDoorStatus(error, computer = '') {
  const code = typeof error?.code === 'string' ? error.code : ''
  const who = computer || 'that computer'
  if (isOlderAway(error)) return { kind: 'older', code: 'update_needed', line: `Update Nabla on ${who}` }
  if (code === 'remote_access_needed') return { kind: 'unapproved', code, line: `Allow Remote access for this computer on ${who} first` }
  const said = error?.message || 'Could not reach that computer'
  const line = computer ? said.replace(/\b(?:that|the other) computer\b/i, () => computer) : said
  return { kind: needsConnecting(code) ? 'unapproved' : OFFLINE.has(code) ? 'offline' : 'error', code, line }
}
