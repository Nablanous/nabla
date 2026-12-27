// 로컬 모델 - 이 PC 의 모델 서버(Ollama · LM Studio · llama.cpp · vLLM)와 Labs 의 모델 - 을 화면이 고르고 쓰는 꼴로 읽는다(D768). Labs 의 모델은 다른 컴퓨터에서도 돈다(D811).
// 순수 모듈이다(React · api.js 를 부르지 않는다).
// 모델은 어디서나 서버가 준 이름표 `ref`(`<서버>:<모델>`, backend/local_models.py 의 MODEL_REF)로 고른다. Labs 의 이름표에는 판 번호가 없어 판이 올라가도 같은 모델이다.
// 시험: tests/surface/test_local_models_logic.py
import { agentOuterName } from '../../../lib/agentCard.js'
import { displayName } from '../../../lib/format.js'

export const SERVERS = { ollama: 'Ollama', lmstudio: 'LM Studio', llamacpp: 'llama.cpp', vllm: 'vLLM', labs: 'Labs' }
// 글을 받아 글을 내는 역할만 도구가 된다(backend/model_tools.py 의 TEXT_ROLES)
const TEXT_ROLES = ['agent', 'utility_text']
// 도구의 칸 - backend/studio_library.py 의 Fields 와 studio_tools.py 의 Definition 이 재는 값이다
export const TOOL_LIMITS = { name: 200, description: 200, instructions: 8192 }

const list = (value) => (Array.isArray(value) ? value : [])
const isLabs = (model) => model.server_kind === 'labs'

export const modelName = (model) => model.display_name || model.id
/** 어느 모델인지 말하는 이름(로고를 고른다) - Labs 는 온 곳의 이름을 알리고, 다른 서버는 모델 id 가 그 이름이다 */
export const modelOrigin = (model) => model.base_model || model.id
/** 이름 아래의 한 가지 - Labs 의 모델은 무엇을 하는가(없으면 다른 컴퓨터의 이름), 다른 모델은 어느 서버의 것인가 */
export const modelFact = (model) => (isLabs(model) && (model.summary || model.runs_on)) || SERVERS[model.server_kind] || ''
/** 모델이 도는 컴퓨터. Labs 의 모델은 사람이 더한 다른 컴퓨터에서도 돈다(D811) */
export const computerOf = (model) => model.runs_on || (model.locality === 'remote' ? 'another computer' : 'this computer')
/** 고르는 칸에서 모델이 묶이는 이름 - 서버이고, 다른 컴퓨터의 모델은 그 컴퓨터가 따라붙는다 */
export const groupOf = (model) => [SERVERS[model.server_kind], model.runs_on].filter(Boolean).join(' · ')
export const canBeTool = (model) => TEXT_ROLES.includes(model.role)
/** Labs 가 한 가지 일에 맞다고 본 모델(`use_as` 가 `tool`)은 에이전트로 권하지 않는다 - Labs 에서 Make agent 를 누르면 그 모델의 쓰임이 바뀌어 여기에도 선다(D810) */
export const canBeAgent = (model) => Boolean(model.agent_capable) && model.use_as !== 'tool'
/** 도구를 부르지 못하는 모델인가 - 에이전트가 되어도 대화만 한다. 되는 일(`capabilities`)을 알리지 않는 서버의 모델은 부를 수 있다고 본다(엔진 · 팀 실행도 그렇게 부른다) */
export const chatOnly = (model) => list(model.capabilities).length > 0 && !model.supports_tools
// Labs 는 아직 임베딩을 서빙하지 않는다(D720)
export const canBeMemory = (model) => model.role === 'embedding' && !isLabs(model)

/** 발견 답(`GET /api/registry/local-models/discover`)에서 쓸 곳이 있는 모델만. Labs 의 것은 사람이 여기 쓰려고 켜 둔 모델이라 먼저 선다. Ollama 의 클라우드 모델
 *  (`runs_elsewhere`)은 이 PC 에서 돌지 않아 뺀다 */
export function modelsOf(data) {
  const usable = [...list(data?.agent_models), ...list(data?.non_agent_models)]
    .filter((model) => model.ref && !model.runs_elsewhere && (canBeAgent(model) || canBeTool(model) || canBeMemory(model)))
  return [...usable.filter(isLabs), ...usable.filter((model) => !isLabs(model))]
}

/** 판정을 지나지 못한 Labs 모델 `[{ name, origin, why }]` - 고를 수 없고 까닭만 보인다(D720) */
export const refusedModels = (data) => list(data?.labs_endpoints).filter((model) => model.labs_verdict && !model.labs_verdict.acceptable)
  .map((model) => ({ name: modelName(model), origin: modelOrigin(model), why: list(model.labs_verdict.reasons).map((reason) => reason.detail).find(Boolean) || "Nabla can't use this model" }))

/** Labs 에서 켠 모델 하나(`ref` · `title`)를 에이전트나 도구로 만들 수 없는 까닭 - 판정을 지나지 못했거나, 하는 일이 글로 묻고 답하는 것이 아니거나, 아직 보이지 않는다 */
export function whyUnusable(data, { ref, title }) {
  const refused = refusedModels(data).find((model) => model.name === title)
  if (refused) return refused.why
  return list(data?.labs_endpoints).some((model) => model.ref === ref)
    ? "Nabla can't use this kind of model in agents or tools yet."
    : "Nabla can't see this model yet. Try again in a moment."
}

/** 지금 답하는 서버의 이름. Labs 는 Nabla 가 필요할 때 띄우므로 켜 둔 모델이 있을 때만 센다 */
export const serverNames = (data) => list(data?.servers).filter((server) => server.reachable && (server.kind !== 'labs' || list(data.labs_endpoints).length > 0))
  .map((server) => server.label).join(' · ')

/** 저장해 둔 이름표의 모델 이름. 지금 찾은 모델이 아니면 이름표의 글이고, Labs 의 이름표는 사람이 읽을 이름이 아니라 빈 글이다 */
export function nameOfRef(ref, models) {
  const model = models.find((entry) => entry.ref === ref)
  if (model) return modelName(model)
  const at = String(ref || '').indexOf(':')
  return at < 0 || ref.startsWith('labs:') ? '' : ref.slice(at + 1)
}

// 이 PC 의 주소면 `<포트><경로>`, 아니면 null - localhost 와 127.0.0.1 은 같은 서버다
function hereAt(url) {
  try {
    const { hostname, port, pathname } = new URL(url)
    return /^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(hostname) ? { port, path: pathname.replace(/\/+$/, '') } : null
  } catch { return null }
}
// Ollama 는 꼬리표를 적지 않은 이름을 `:latest` 로 읽는다
const untagged = (name) => String(name || '').replace(/:latest$/, '')

/** 이 화면의 서버(발견 답의 `servers`)로 도는 에이전트 `[{ id, name, agent, row }]`. `rows` 는 등록 모델이고 `row` 가 그 에이전트의 것이다. 그 밖의 주소로 도는
 *  에이전트는 이 화면이 그 모델을 찾지 못하므로 싣지 않는다 */
export function localAgents(roster, rows, data) {
  const ports = new Set(list(data?.servers).map((server) => hereAt(server.base_url)?.port).filter(Boolean))
  return list(roster).flatMap((agent) => {
    const row = list(rows).find((entry) => entry.id === agent?.engine?.model_id && entry.interface === 'api')
    return ports.has(hereAt(row?.api?.base_url)?.port) ? [{ id: agent.id, name: agentOuterName(displayName(agent.name), agent.id), agent, row }] : []
  })
}

/** 로컬 모델로 도는 특화 에이전트인가 - `row` 는 그 에이전트의 모델 행이다. Chat 이 있으면 엔진 목록의 줄이 같은 것을 말한다(backend/chat_local_agents.py) */
export const onLocalModel = (agent, row) => agent.runtime === 'openai_compat' && agent.source === 'user' && !row?.api?.api_key_env && hereAt(row?.api?.base_url) !== null

/** 그 에이전트가 이 모델로 도는가. Labs 의 주소(`/serve/ep_<id>@r<판>/v1`)는 판만 다르면 같은 모델이다 */
export function isModelOf(model, { agent, row }) {
  const at = hereAt(row.api.base_url)
  if (isLabs(model)) return Boolean(at?.path.includes(`/serve/${model.endpoint_id}@`))
  const server = hereAt(model.base_url)
  return at?.port === server?.port && at?.path === server?.path && untagged(agent.engine.submodel || row.api.model) === untagged(model.id)
}

/** 모델 행이 Labs 의 모델을 부르면 Labs 가 그 모델에 붙인 이름(`ep_…`), 아니면 빈 글 - 꺼진 모델은 발견 답에 없으므로 주소에서 읽는다 */
export const labsEndpointOf = (row) => hereAt(row?.api?.base_url)?.path.match(/\/serve\/(ep_[0-9a-f]{16})@/)?.[1] || ''

/** 모델마다 그것으로 만든 것 `{ rows: [{ model, tools, agents }], orphans: { tools, agents } }`. 쓰는 것이 있는 모델이 먼저 서고, 모델을 지금 찾지 못한 것은 `orphans` 다 */
export function usesOf(models, tools, agents) {
  const rows = models.map((model) => ({ model, tools: tools.filter((tool) => tool.model === model.ref), agents: agents.filter((agent) => isModelOf(model, agent)) }))
  const used = (row) => row.tools.length + row.agents.length > 0
  return {
    rows: [...rows.filter(used), ...rows.filter((row) => !used(row))],
    orphans: { tools: tools.filter((tool) => !rows.some((row) => row.tools.includes(tool))), agents: agents.filter((agent) => !rows.some((row) => row.agents.includes(agent))) },
  }
}

// ── Memory ───────────────────────────────────────────────────────────────────
export const memoryBody = (model) => (model.server_kind === 'ollama' ? { provider: 'ollama', base_url: model.ollama_root, model: model.id }
  : { provider: 'openai', base_url: model.base_url, model: model.id })
export const usedForMemory = (config, model) => Boolean(config) && config.provider !== 'none' && config.model === model.id

// ── 도구 · 에이전트로 만들기 ─────────────────────────────────────────────────────
const oneLine = (text, limit) => String(text || '').replace(/\s+/g, ' ').trim().slice(0, limit)
/** 그 모델로 만드는 것의 첫 글 - Labs 에서 온 모델은 사람이 거기에 적은 이름 · 설명 · 지시문이고, 다른 모델은 이름뿐이다 */
export const wordsOf = (model, limits) => ({
  name: oneLine(model && modelName(model), limits.name),
  description: oneLine(model?.summary, limits.description),
  instructions: (model?.instructions || '').slice(0, limits.instructions),
})

/** 도구 창의 칸 → 막는 까닭(없으면 '') */
export function toolProblem(draft) {
  if (!draft.model) return 'Choose a model'
  if (!draft.name.trim()) return 'Give the tool a name'
  if (!draft.description.trim()) return 'Say what the tool does'
  return ''
}

const slug = (text) => String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 48).replace(/^_+|_+$/g, '')

/** 새 도구의 id - 이름에서 짓고, 영문 · 숫자가 없는 이름(한글)이면 모델의 이름에서 짓는다. 이미 있는 id 는 뒤에 번호를 단다 */
export function toolId(name, model, taken) {
  const base = slug(name) || slug(model?.id.replace(/@r\d+$/, '')) || 'local_tool'
  let id = base
  for (let n = 2; taken.includes(id); n += 1) id = `${base}_${n}`
  return id
}

/** `POST /api/studio/tools` · `PUT …/{id}` · `POST …/try` 가 함께 받는 정의 */
export const toolDefinition = (draft) => ({ operation: 'model', model: draft.model, expression: draft.instructions.trim() })
export const toolBody = (draft) => ({ name: draft.name.trim(), description: draft.description.trim(), ...toolDefinition(draft) })
