// 한 단계에 말 걸기(S11 · D790) - 노드 패널의 대화 칸과 단계의 대화 화면이 같이 쓴다. 순수 ESM 이다(React 없음).
// 어떻게 답하는지는 서버가 정한다(backend/node_chat.py): 도는 터미널에는 타이핑하고(typed), 끝난 단계는 제 세션을 잇거나(resume) 기록으로 답한다(context).
import { costCodeText } from './spend.js'

const failed = (answer) => costCodeText(answer.error) || answer.detail || answer.error || 'failed'

/** run 의 `node_chat` 사건 → 주고받은 말 하나 */
export const talkOfEvent = (ev) => ({ message: ev.message, answer: ev.answer, mode: ev.mode, delivery: ev.delivery, warnings: ev.warnings ?? null, error: ev.ok === false ? failed(ev) : null, ts: ev.ts ?? null })

/** 단계에 한마디 보내고 답을 받는다. 비용 문이 막은 답(`cost_bound_unavailable` 은 200 `ok: false`)은 `error` 가 닫힌 코드다(Nebula N1b-1) */
export async function askNode(client, runId, nodeId, message) {
  const r = await client.nodeChat(runId, nodeId, message)
  return { answer: r.answer, mode: r.mode, delivery: r.delivery, ts: r.ts ?? null, warnings: r.warnings ?? null, error: r.ok === false ? failed(r) : null }
}

// 서버가 남긴 사건이 들어오면 같은 말의 먼저 그린 항목은 뺀다. 열쇠는 응답의 ts(사건과 같은 값 - 같은 질문 둘도 가른다)이고, ts 없는 옛 응답은 문답의 글이다
const same = (ev, item) => (item.ts ? ev.ts === item.ts : ev.message === item.message && (ev.answer ?? null) === (item.answer ?? null))

/** 보낸 말 가운데 아직 사건으로 오지 않은 것 - 답을 기다리는 말은 늘 남는다 */
export const unlogged = (events, items) => items.filter((item) => item.pending || !events.some((ev) => same(ev, item)))
