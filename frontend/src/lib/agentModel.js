// 저장된 에이전트의 모델 - 바꾸는 규칙 하나와, 지금 모델의 뒤를 이은 것이 있는지(카탈로그의 `superseded_by`, 카탈로그가 아직 모르는 새 모델이면 `newer`) · 곧 끝나는지
// (`retiring`)의 판정이다.
// 저장된 모델은 스스로 바뀌지 않으므로 에이전트의 상세와 Agent Hub 가 이 답으로 권하고, 바꾸는 것은 사람이 누를 때다. 순수 ESM 이다(React 없음).
import { allowedEfforts, catalogDefault, catalogEntry, resolvedDefault, runningDefault } from './chatModel.js'
import { friendlyModelLabel } from './format.js'
import { effortVendorDefault } from './models.js'
import { API_RUNTIMES, submodelChoices } from './nodeFamily.js'

/** 모델 메뉴의 값으로만 쓰는 표지다 - 저장은 `engine.model_source: "cli"` 한 칸이다 */
export const CLI_OWN = '__cli'

/** 로스터 문서의 모델을 바꾼다. 새 모델이 못 받는 강도는 지운다(Chat 의 rosterPickModel 과 같은 규칙) */
export function setAgentModel(doc, entry, value, mode) {
  delete doc.engine.submodel
  delete doc.engine.model_source
  if (value === CLI_OWN) doc.engine.model_source = 'cli'
  else if (value) doc.engine.submodel = value
  const next = resolvedDefault(entry, doc, { mode })
  if (doc.harness.effort && !allowedEfforts(entry, next.submodel, mode).includes(doc.harness.effort)) delete doc.harness.effort
}

/** 사람의 CLI 설정이 모델을 정할 수 있는 행인가. Nabla 가 쥔 키로 도는 ACP 하네스(DeepSeek)는 Nabla 가 제 설정으로 띄우고 사람의 설정을 읽지 않는다(D880) */
export const followsCli = (entry) => !(entry?.adapter === 'acp' && entry.catalog?.auth_type === 'api_key')

/** 고를 수 있는 모델 - 사람의 CLI 설정을 그대로 쓰는 에이전트만 모델을 고른다(그 밖은 빈 목록) */
export const modelChoices = (agent, entry) =>
  (agent.runtime === 'cli' && agent.effective_harness_mode === 'inherit' ? submodelChoices(entry) : [])

/** 모델 메뉴가 지금 값으로 보일 것. 고르지 않은 모델은 그 CLI 가 고르는 행(`agent-default`)이면 CLI 의 설정이다 - 목록의 첫 모델을 고른 것처럼 보이지 않는다.
 *  `resolved` 는 `resolvedDefault` 의 답, `choices` 는 메뉴의 모델이다 */
export function shownModel(entry, engine, resolved, choices) {
  if (engine.submodel) return engine.submodel
  if (engine.model_source === 'cli' && followsCli(entry)) return CLI_OWN
  return resolved.submodel || catalogDefault(entry)[0] || (runningDefault(entry) === 'agent-default' ? CLI_OWN : choices[0]) || ''
}

/** 강도를 고르지 않았을 때 그 모델이 도는 강도 - 카탈로그의 기본 짝, 그 모델의 기본, 벤더의 기본 차례다(서버 `agent_profiles.model_default_effort` 와 같은 차례).
 *  아무것도 모르면 목록의 첫 값이다 */
export function runningEffort(entry, resolved, levels) {
  const own = entry?.catalog?.combos?.[resolved.submodel]?.effort_default
  return resolved.effort || [own, effortVendorDefault(entry)].find((value) => levels.includes(value)) || levels[0] || ''
}

// 에이전트가 쓰는 API 의 꼴 - 조사 전용 API(`openai_responses` · `gemini_interactions`)는 여기 들지 않는다
const AGENT_FORMATS = new Set(['openai_compat', 'anthropic'])

/** API 에이전트의 모델을 고르는 행 - 제 행이고, 그 행의 모델이 모두 끝났으면 같은 키를 쓰는 공급자의 행이다. 고를 것이 없거나 API 에이전트가 아니면 null 이다
 *  (Studio 가 지은 편, `schema: 2` 는 거기서 고친다) */
export function apiModelRow(agent, entry, models) {
  if (agent.source !== 'user' || agent.schema === 2 || !API_RUNTIMES.has(agent.runtime) || !entry?.api) return null
  if (submodelChoices(entry).length > 0) return entry
  const key = entry.api.api_key_env
  return (key && (models || []).find((row) => row.api?.api_key_env === key && AGENT_FORMATS.has(row.api.format) && submodelChoices(row).length > 0)) || null
}

/** API 에이전트의 모델을 바꾼다 - 행을 옮기면 그 행의 꼴(`runtime`)도 함께 간다. 새 모델이 못 받는 강도는 지운다 */
export function setApiModel(doc, row, value) {
  doc.runtime = row.api.format
  Object.assign(doc.engine, { model_id: row.id, model: value, submodel: value, submodels: [value] })
  if (doc.harness.effort && !allowedEfforts(row, value, 'inherit').includes(doc.harness.effort)) delete doc.harness.effort
}

/** 이 에이전트에 권할 모델 `{from, to, left}`, 없으면 null. `left` 는 지금 모델이 끝날 때까지의 날(끝났으면 음수)이고 끝날 날이 없으면 null 이다.
 *  뒤를 이은 모델이 적혀 있지 않은 채 끝나는 모델에는 그 공급자의 기본 모델을 권한다 */
export function newerModel(agent, entry) {
  const from = agent.source === 'user' ? agent.engine?.submodel : ''
  const ends = entry?.retiring?.[from]
  const left = typeof ends === 'number' ? ends : null
  const to = entry?.newer?.[from] || entry?.superseded_by?.[from] || (left === null ? '' : catalogDefault(entry)[0])
  return from && to && to !== from && modelChoices(agent, entry).includes(to) ? { from, to, left } : null
}

/** 권할 것이 있는 에이전트들 `[{agent, entry, from, to, left}]` */
export const newerModels = (roster, models) => (roster || []).flatMap((agent) => {
  const entry = catalogEntry(models, agent)
  const newer = newerModel(agent, entry)
  return newer ? [{ agent, entry, ...newer }] : []
})

const ending = (left) => (left < 0 ? 'has ended' : left === 0 ? 'ends today' : `ends in ${left} ${left === 1 ? 'day' : 'days'}`)

/** 에이전트의 상세에 서는 한 줄 */
export const newerModelLine = (entry, { from, to, left }) =>
  (left === null ? `${friendlyModelLabel(entry, to)} replaces this model` : `${friendlyModelLabel(entry, from)} ${ending(left)}`)

/** 고르는 창의 한 줄 - 무엇에서 무엇으로 */
export const newerModelChange = ({ entry, from, to, left }) =>
  [`${friendlyModelLabel(entry, from)} → ${friendlyModelLabel(entry, to)}`, left !== null && ending(left)].filter(Boolean).join(' · ')

/** Agent Hub 의 안내 한 줄 `{title, tone}` - 끝난 모델을 쓰는 에이전트가 있으면 그것부터 말한다 */
export function newerModelsNotice(rows) {
  const ended = rows.filter(({ left }) => left !== null && left < 0).length
  const count = ended || rows.length
  const who = `${count} ${count === 1 ? 'agent' : 'agents'}`
  return ended
    ? { title: `${who} ${count === 1 ? 'uses' : 'use'} a model that has ended`, tone: 'warn' }
    : { title: `${who} can use a newer model`, tone: 'info' }
}
