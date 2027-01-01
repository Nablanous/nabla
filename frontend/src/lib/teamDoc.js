import { removeNodes } from './graphEdit.js'
import { defaultModelName, friendlyModelLabel } from './format.js'
import { conductorOf, defaultSpecialists, DYNAMIC, forgetMembers, isPool, isSwarm, poolMembers, setMode, setSwarmSetting, specialistsOf, SWARM, swarmSettings, teamMode } from './orchestration.js'
import { NEW_DOCUMENT_VERSION } from './repositoryMerge.js'

export const UNTITLED_TEAM = 'Untitled team'
export const DEFAULT_MEMBER_INSTRUCTIONS = '팀에서 맡은 작업을 수행합니다.'
const RESERVED_PREFIXES = ['single_', 'method_', 'component_']

export function teamSlug(name) {
  const slug = String(name || '').trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40) || 'team'
  return RESERVED_PREFIXES.some((prefix) => slug.startsWith(prefix)) ? `team_${slug}`.slice(0, 40).replace(/_+$/g, '') : slug
}

export function uniqueTeamId(base, taken) {
  let id = base
  for (let n = 2; taken.has(id); n += 1) id = `${base}_${n}`
  return id
}

export function blankTeam(name = UNTITLED_TEAM) {
  // 32진수 네 자리에는 난수의 하위 20비트가 고르게 들어간다.
  const suffix = crypto.getRandomValues(new Uint32Array(1))[0].toString(32).padStart(4, '0').slice(-4)
  return {
    meta: { id: `draft_${Date.now().toString(36)}${suffix}`, name, version: 1, status: 'draft', task_tags: [], description: '' },
    graph: { nodes: [], edges: [], parallel_groups: [] },
    policy: { max_parallel: 2, on_node_failure: 'abort', retry_per_node: 0 },
    base_version: NEW_DOCUMENT_VERSION,
  }
}

function memberNode(member, taken) {
  const slug = member.agent_ref.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
  const base = /^[a-z]/.test(slug) ? slug : `agent-${slug}`
  let id = base.slice(0, 32).replace(/-+$/, '')
  for (let n = 2; taken.has(id); n += 1) {
    const suffix = `-${n}`
    id = `${base.slice(0, 32 - suffix.length).replace(/-+$/, '')}${suffix}`
  }
  taken.add(id)
  return { id, kind: 'agent', agent_ref: member.agent_ref,
    ...(member.role?.title && { role: { title: member.role.title } }),
    role_prompt: member.role_prompt || DEFAULT_MEMBER_INSTRUCTIONS }
}

// 처음 들어오는 전문 에이전트를 전문 일꾼으로 세운다 — 이미 스웜이던 팀에서는 새 멤버만 본다(사람이 정해 둔 것은 그대로다). 아무 조각이나 맡을 멤버는 남긴다
function seatSpecialists(doc, fresh, roster) {
  const members = poolMembers(doc)
  const kept = specialistsOf(doc)
  const next = [...kept, ...defaultSpecialists(members, roster).filter((id) => fresh.has(id) && !kept.includes(id))]
  setSwarmSetting(doc, 'specialists', next.length < members.length ? next : kept)
}

/** 에이전트들로 팀을 짓거나 고친다 — `mode` 는 동적 팀(기본)이나 스웜이다. 기존 팀을 고칠 때는 유지한 노드의 id · 설정과 남아 있는 엣지를 보존한다.
 *  `swarm` 은 바꿀 스웜 설정, `roster` 는 전문 에이전트를 알아보는 데 쓴다. */
export function poolTeam({ name, goal = '', members, lead, existing = null, mode = DYNAMIC, swarm = {}, roster = [] }) {
  const doc = existing ? structuredClone(existing) : blankTeam(name)
  doc.meta.name = name
  doc.meta.description = goal
  if (existing && !isPool(existing)) return doc

  const kept = new Set(members.map((member) => member.id).filter(Boolean))
  const taken = new Set(doc.graph.nodes.map((node) => node.id))
  const dropped = doc.graph.nodes.filter((node) => node.agent_ref && (node.kind || 'agent') === 'agent' && !kept.has(node.id))
    .map((node) => node.id)
  if (dropped.length) {
    removeNodes(doc.graph, dropped)
    forgetMembers(doc, dropped)
  }
  let conductor = lead?.id
  const fresh = new Set(isSwarm(existing) ? [] : kept)
  for (const member of members) {
    if (kept.has(member.id) && taken.has(member.id)) continue
    const node = memberNode(member, taken)
    doc.graph.nodes.push(node)
    fresh.add(node.id)
    if (member === lead || (typeof lead === 'string' && lead === member.agent_ref)) conductor = node.id
  }
  setMode(doc, mode)
  doc.policy.orchestration.conductor = conductor
  if (mode === SWARM) {
    for (const [key, value] of Object.entries(swarm)) setSwarmSetting(doc, key, value)
    seatSpecialists(doc, fresh, roster)
  }
  if (!existing) {
    doc.meta.id = teamSlug(name)
    doc.graph.final_output = conductor
    delete doc.policy.on_node_failure
  }
  return doc
}

/** 풀 팀에 에이전트 하나를 멤버로 더한 문서를 돌려준다 — TeamForm 이 저장하는 것과 같은 꼴의 노드와 스웜 설정이다. */
export function addPoolMember(doc, agentId, roster = []) {
  if (!doc || !agentId || !isPool(doc)) return doc
  const existing = poolMembers(doc).filter((node) => node.agent_ref)
  if (existing.some((node) => node.agent_ref === agentId)) return doc
  const mode = teamMode(doc)
  const leadId = conductorOf(doc, roster)
  const lead = existing.find((node) => node.id === leadId) || existing[0]
  return poolTeam({
    name: doc.meta?.name || UNTITLED_TEAM,
    goal: doc.meta?.description || '',
    members: [...existing, { agent_ref: agentId }],
    lead,
    existing: doc,
    mode,
    swarm: swarmSettings(doc),
    roster,
  })
}

export function modelForAgent(agent, models = [], override) {
  const entry = models.find((model) => model.id === (override?.id || agent?.engine?.model_id))
  const submodel = override?.submodel || agent?.engine?.submodel || defaultModelName(entry)
  return friendlyModelLabel(entry, submodel) || entry?.name || ''
}
