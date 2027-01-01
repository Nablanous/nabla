// 본인의 다른 컴퓨터에 있는 에이전트 상세의 순수 규칙과 메모리 캐시(D923).
// React · DOM · api.js 를 부르지 않는다 - 노드 시험이 그대로 잰다. 다른 컴퓨터의 글은 메모리에만 두고 디스크에 적지 않는다.
import { allowedEfforts, pickerEfforts } from '../../lib/chatModel.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { submodelChoices } from '../../lib/nodeFamily.js'
import { reading, sending } from '../chat/awayDoor.js'
import { NAME_LIMIT, SOUL_LIMIT } from './engineAgent.js'

const MAX_CACHED_DETAILS = 32
const detailCache = new Map()
const modelsCache = new Map()
let saveSeq = 0

const cacheKey = (deviceId, agentId) => `${deviceId}\0${agentId}`

/** 다른 컴퓨터의 Agent Hub 기억 키(D927) */
export const computerHubKey = (deviceId) => (deviceId ? `computer:${deviceId}:agent-hub` : '')
const computerScopes = (deviceId) => ['remote', `computer:${deviceId}`]

function clearDetailsForDevice(deviceId) {
  if (!deviceId) return
  const prefix = `${deviceId}\0`
  for (const key of [...detailCache.keys()]) if (key.startsWith(prefix)) detailCache.delete(key)
  modelsCache.delete(deviceId)
}

// 공용 기억 저장소가 비워질 때 상세·모델 캐시도 함께 비운다(D927)
onForgetLastSeen((ev) => {
  if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'remote')) {
    detailCache.clear()
    modelsCache.clear()
  } else if (ev.type === 'scope' && ev.scope?.startsWith('computer:')) {
    clearDetailsForDevice(ev.scope.slice('computer:'.length))
  }
})

/** 마지막으로 읽은 상세(메모리 전용) */
export function cachedDetail(deviceId, agentId) {
  if (!deviceId || !agentId) return null
  return detailCache.get(cacheKey(deviceId, agentId)) || null
}

/** 상세를 메모리에만 둔다. 한도를 넘으면 가장 오래된 항목부터 비운다 */
export function rememberDetail(deviceId, agentId, detail) {
  if (!deviceId || !agentId || !detail) return
  const key = cacheKey(deviceId, agentId)
  detailCache.delete(key)
  detailCache.set(key, detail)
  while (detailCache.size > MAX_CACHED_DETAILS) detailCache.delete(detailCache.keys().next().value)
}

/** 그 컴퓨터의 캐시를 비운다(승인 철회 따위) */
export function forgetDeviceDetails(deviceId) {
  if (!deviceId) return
  clearDetailsForDevice(deviceId)
  lastSeen.forgetScope(`computer:${deviceId}`)
}

/** 시험용 메모리 캐시 초기화 */
export function clearDetailCache() {
  detailCache.clear()
  modelsCache.clear()
  lastSeen.forgetScope('remote')
}

export const cachedHub = (deviceId) => (deviceId ? lastSeen.peek(computerHubKey(deviceId)) || null : null)
export function rememberHub(deviceId, hub) {
  if (deviceId && hub && Array.isArray(hub.agents) && Array.isArray(hub.teams)) {
    lastSeen.set(computerHubKey(deviceId), hub, { scopes: computerScopes(deviceId) })
  }
}
export function patchHubAgent(deviceId, agent) {
  const key = computerHubKey(deviceId)
  if (!key || !agent?.id) return
  lastSeen.patch(key, (hub) => {
    if (!hub || !Array.isArray(hub.agents)) return undefined
    const idx = hub.agents.findIndex((row) => row.id === agent.id)
    if (idx < 0) return undefined
    const { editable: _editable, ...cut } = agent
    const next = [...hub.agents]
    next[idx] = { ...next[idx], ...cut }
    return { ...hub, agents: next }
  }, { scopes: computerScopes(deviceId) })
}

export const cachedModels = (deviceId) => (deviceId ? modelsCache.get(deviceId) || null : null)
export function rememberModels(deviceId, models) {
  if (deviceId && Array.isArray(models)) modelsCache.set(deviceId, models)
}

// 상대의 응답도 카드에 쓰는 사실만 읽는다. 중복 여부는 계정 id 를 받지 않는다.
export function cardStatus(status) {
  const facts = {}
  for (const key of ['installed', 'logged_in', 'uniqueness_verified']) {
    if (typeof status?.[key] === 'boolean') facts[key] = status[key]
  }
  if (status?.duplicate_of === true) facts.duplicate_of = true
  if (status?.key === 'missing') facts.key = 'missing'
  const source = status?.snapshot?.auth?.source
  if (['endpoint_key', 'harness_key'].includes(source)) facts.snapshot = { auth: { source } }
  const state = status?.readiness?.state
  if (['ready', 'offline', 'failing'].includes(state)) {
    facts.readiness = { state }
    const code = status.readiness.reason_code
    if (['model_disabled', 'model_ended', 'model_unavailable'].includes(code)) facts.readiness.reason_code = code
  }
  return facts
}

/** 새 상세 라우트를 모르는 옛 판 B 인가(코드 없는 403) */
export const isOlderAgentRoute = (error) => Boolean(error && error.status === 403 && typeof error.code !== 'string')

const text = (value) => (typeof value === 'string' ? value : '')
const rows = (list, pick) => (Array.isArray(list) ? list.filter((item) => item && typeof item === 'object').map(pick).filter(Boolean) : [])

/** `GET /api/agent-hub/agents/{id}` 답을 화면이 믿는 꼴로 정리한다 */
export function normalizeDetail(raw) {
  if (!raw || typeof raw !== 'object' || !raw.agent || typeof raw.agent.id !== 'string') {
    throw new Error('Update Nabla there')
  }
  const agent = {
    ...raw.agent,
    name: text(raw.agent.name) || raw.agent.id,
    description: text(raw.agent.description),
    model: text(raw.agent.model),
    effort: text(raw.agent.effort),
    enabled: raw.agent.enabled !== false,
    inChat: Boolean(raw.agent.inChat),
    editable: Boolean(raw.agent.editable),
    status: cardStatus(raw.agent.status),
    busy: raw.agent.busy === true,
    waiting: raw.agent.waiting === true,
  }
  const inst = raw.instructions && typeof raw.instructions === 'object' ? raw.instructions : {}
  const blocked = Array.isArray(inst.blocked) ? inst.blocked.filter((line) => typeof line === 'string' && line) : []
  const instructions = {
    text: typeof inst.text === 'string' ? inst.text : null,
    blocked,
  }
  const model = raw.model && typeof raw.model === 'object'
    ? { id: text(raw.model.id), submodel: text(raw.model.submodel), effort: text(raw.model.effort) }
    : { id: '', submodel: '', effort: '' }
  const named = (item) => (text(item.id) ? { id: text(item.id), name: text(item.name) || text(item.id), description: text(item.description) } : null)
  const short = (item) => (text(item.id) ? { id: text(item.id), name: text(item.name) || text(item.id) } : null)
  const routine = (item) => (text(item.id) ? { id: text(item.id), name: text(item.name) || text(item.id), enabled: item.enabled === true } : null)
  return {
    agent,
    version: text(raw.version),
    instructions,
    model,
    skills: rows(raw.skills, named),
    skill_choices: rows(raw.skill_choices, named),
    tools: rows(raw.tools, named),
    apps: rows(raw.apps, short),
    teams: rows(raw.teams, short),
    routines: rows(raw.routines, routine),
    permission: typeof raw.permission === 'string' ? raw.permission : null,
  }
}

/** `TextFileEditor` 가 읽는 지시문 문서 */
export function instructionsDoc(detail) {
  if (!detail) return null
  const blocked = detail.instructions?.blocked || []
  const unreadable = blocked.length > 0 || detail.instructions?.text === null
  return {
    text: unreadable ? '' : detail.instructions.text,
    version: detail.version || '',
    editable: Boolean(detail.agent?.editable) && !unreadable,
    limit: SOUL_LIMIT,
    reason: unreadable ? blocked.join(' ') : null,
    blocked,
  }
}

/** B 의 모델 행에서 고를 수 있는 모델과 강도 */
export function modelOptionsFor(detail, models) {
  const entry = (Array.isArray(models) ? models : []).find((row) => row && row.id === detail?.model?.id) || null
  const choices = submodelChoices(entry)
  const currentModel = detail?.model?.submodel || ''
  const unlisted = currentModel && !choices.includes(currentModel) ? currentModel : ''
  const modelOptions = [...(unlisted ? [unlisted] : []), ...choices]
  const currentEffort = detail?.model?.effort || ''
  const basis = currentModel || choices[0] || ''
  const efforts = entry ? pickerEfforts(entry, basis, 'inherit', currentEffort) : []
  const effortOptions = [...(currentEffort && !efforts.includes(currentEffort) ? [currentEffort] : []), ...efforts]
  return {
    entry,
    modelOptions,
    effortOptions,
    canPickModel: Boolean(detail?.agent?.editable && entry && modelOptions.length > 0),
  }
}

/** 모델을 바꿀 때 새 모델이 못 받는 강도는 함께 비운다 */
export function modelChangeFields(entry, currentEffort, nextModel) {
  const fields = { model: nextModel }
  if (currentEffort && entry && !allowedEfforts(entry, nextModel, 'inherit').includes(currentEffort)) {
    fields.effort = ''
  }
  return fields
}

const hasName = (value) => /[\p{L}\p{N}\p{P}\p{S}]/u.test(String(value || '').replace(/[\u115f\u1160\u2800\u3164\uffa0]/gu, ''))

/** 이름 입력칸의 문제 한 줄(로컬 AgentDetail 과 같은 기준) */
export function nameProblem(identity) {
  if (!identity) return ''
  if (!hasName(identity.name)) return 'Enter an agent name'
  if ([...identity.name].length > NAME_LIMIT) return `Use up to ${NAME_LIMIT} characters`
  return identity.problem || ''
}

/** D918 `agent_changes` 본문 */
export function buildAgentChangePlan({ agentId, fields, messageId, now = Date.now() }) {
  return {
    type: 'agent_changes',
    threadId: `agent-hub:${agentId}`,
    messageId,
    proposedAt: new Date(now + 120_000).toISOString(),
    changes: [{ id: agentId, action: 'edit', ...fields }],
  }
}

/**
 * B 의 에이전트를 D918 길(`POST /api/chat-cards/capability`)로 미리 보고 적용한다.
 * 다른 컴퓨터가 그사이 바꿨으면 `accept` 를 보내지 않고 `{ status: 'stale' }` 를 돌려준다.
 */
export async function saveOtherAgentChange({ agentId, fields, loaded, decide, now = () => Date.now(), makeId = null }) {
  const keys = Object.keys(fields || {})
  if (!keys.length) return { status: 'unchanged' }
  const ts = now()
  const messageId = makeId ? makeId() : `hub-${agentId}-${ts}-${++saveSeq}`
  const plan = buildAgentChangePlan({ agentId, fields, messageId, now: ts })

  let preview
  try {
    preview = await decide({ ...plan, action: 'preview' })
  } catch (error) {
    if (isOlderAgentRoute(error)) return { status: 'older' }
    reading(error)
  }

  const row = preview?.rows?.find((one) => one.id === agentId) || preview?.rows?.[0]
  if (!row) return { status: 'failed', reason: "Couldn't save the change" }
  if (row.status === 'unchanged') return { status: 'unchanged' }
  if (row.status === 'stale') return { status: 'stale', reason: row.reason || '' }
  if (row.status === 'failed') return { status: 'failed', reason: row.reason || "Couldn't save the change" }
  if (row.status !== 'ready' || typeof row.version !== 'string' || !row.version) {
    return { status: 'failed', reason: row.reason || "Couldn't save the change" }
  }
  // 카드가 읽은 판과 지금 판이 같을 때만 적용한다. 판을 모르면 같다고 믿지 않는다.
  if (!loaded?.version || row.agentVersion !== loaded.version) return { status: 'stale', reason: '' }

  let applied
  try {
    applied = await decide({ ...plan, action: 'accept', versions: { [agentId]: row.version } })
  } catch (error) {
    sending(error)
  }

  const done = applied?.rows?.find((one) => one.id === agentId) || applied?.rows?.[0]
  if (applied?.status === 'applied' || done?.status === 'saved') return { status: 'saved' }
  if (done?.status === 'stale') return { status: 'stale', reason: done.reason || '' }
  return { status: 'failed', reason: done?.reason || "Couldn't save the change" }
}
