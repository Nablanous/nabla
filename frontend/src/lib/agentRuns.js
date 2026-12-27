// 카드와 목록이 에이전트를 부르는 이름, 그리고 그 에이전트가 도는 하네스와 모델의 이름(D769). Agent Hub 의 카드와 Studio › Agents 의 목록이 같은 글을 쓴다.
import { BASE_DRIVER_NAME, agentOuterName, baseName, localPlace } from './agentCard.js'
import { resolvedDefault } from './chatModel.js'
import { displayName, friendlyModelLabel } from './format.js'
import { outerLabel } from './privateText.js'

/** 이름이 없으면 id 다(HTML 엔터티는 풀고 바깥 표면에 실리지 않을 주소 조각은 걷는다) */
export const cardName = (agent) => agentOuterName(displayName(agent.name), agent.id) || agent.id

/** `{ harness, model }` - `models` 는 모델 카탈로그의 행들, `row` 는 엔진 목록의 그 줄이다. 하네스의 기본 모델로 도는 에이전트는 `model` 이 비어 있다.
 *  사람이 지은 모델 이름에 든 메일은 걷는다(D703) */
export function agentRuns(agent, models, row = null) {
  const entry = (models || []).find((one) => one.id === agent.engine?.model_id) || null
  const harness = agent.harness_name || (row && baseName(row)) || (agent.on_local_model === true ? localPlace(entry?.api?.base_url) : '')
  // 로컬 모델의 이름은 모델 행이 갖는다(D768) - 부르는 이름(`small-writer@r1`)과 Chat 의 이름(`ep_<id>`)은 사람에게 보일 글이 아니다
  if (agent.on_local_model === true && entry?.name) return { harness, model: outerLabel(displayName(entry.name)) }
  const sub = agent.engine?.submodel || row?.model || (entry ? resolvedDefault(entry, agent, { mode: agent.effective_harness_mode }).submodel : '')
  return { harness, model: sub && sub !== 'agent-default' ? outerLabel(friendlyModelLabel(entry, sub)) : '' }
}

/** 이름 아래의 흐린 한 줄 - 모델이고, 없거나 이름과 같으면(Labs 의 모델로 만든 에이전트는 모델의 이름으로 시작한다) 도는 곳이다. 도는 곳의 이름이 없는 API 에이전트는 모델이 그대로 선다 */
export function runsLine(agent, { harness, model }) {
  if (model && (model !== cardName(agent) || !harness)) return model
  return harness === BASE_DRIVER_NAME.localModel ? 'This computer' : harness
}
