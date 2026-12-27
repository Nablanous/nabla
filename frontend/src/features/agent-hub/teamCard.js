// Agent Teams 카드의 순수 모델(Workspace PRD §11.2, WP10) — 멤버 줄 · 준비 상태 · run 줄 · 사람 말 시각. 화면(TeamCard.jsx)은 그리기만 한다.
//
// 멤버는 팀의 노드 가운데 함수 노드(코드 — 모델이 없다)를 뺀 것이다. orchestrator 가 먼저 서고, 그다음은 조직도를 읽는 순서(층 → 층 안 순서)다.
// 이름표는 `역할 · 모델`(예 `Orchestrator · fable`) — 얼굴이 벤더를 말하므로 글은 모델의 짧은 이름이 먼저이고, 모르면 에이전트 이름이다.
// agents(로스터를 id 로 편 사전)와 teams(팀 id → 이름)는 모르면 null 이다 — 모르는 것은 막힘으로 세지 않는다.
import { shownModel } from '../../lib/chatModel.js'
import { isMethodKind, isUnassigned, orchestratorRoles } from '../../lib/graph.js'
import { displayName, humanizeId, statusLabel } from '../../lib/format.js'
import { isFunctionNode } from '../../lib/functions.js'
import { agentDisplayName } from '../../lib/nodeFamily.js'
import { orgOrder } from './orgChart.js'

// 카드에 서는 멤버 줄 — 넘치면 마지막 줄 끝에 `+n`
export const MEMBER_ROWS = 3

/** 멤버 하나의 얼굴 · 이름표 재료. kind: agent · model · team · human · unassigned · removed */
export function memberOf(node, { agents = null, teams = null, models = null, orchestrator = null, place = null } = {}) {
  const n = node || {}
  const base = {
    id: n.id, orchestrator, layer: place?.layer ?? 0, rank: place?.rank ?? 0,
    agentRef: n.agent_ref || null, modelId: n.model?.id || null, submodel: n.model?.submodel || null,
    warn: false, missing: false,
  }
  const role = n.role?.title || humanizeId(n.id)
  if (n.kind === 'org') {
    const name = teams && n.org_ref ? teams[n.org_ref] : null
    return { ...base, kind: 'team', role: n.role?.title || name || humanizeId(n.org_ref || n.id), label: 'Agent team' }
  }
  if (n.kind === 'human') return { ...base, kind: 'human', role, label: 'You' }
  if (isMethodKind(n.kind)) return { ...base, kind: 'removed', role, label: 'Removed pattern block', warn: true }
  if (isUnassigned(n)) return { ...base, kind: 'unassigned', role, label: 'Choose an agent', warn: true }
  if (n.agent_ref) {
    const doc = agents ? agents[n.agent_ref] || null : null
    const missing = agents != null && !doc
    const sub = n.model?.submodel || doc?.engine?.submodel
    return { ...base, kind: 'agent', role, label: sub ? shownModel(models, doc || n.model, sub) : agentDisplayName(doc, n.agent_ref), warn: missing, missing }
  }
  const m = n.model || {}
  return { ...base, kind: 'model', role, label: m.submodel ? shownModel(models, m, m.submodel) : (m.id || (m.tier ? 'Auto-assigned' : '')) }
}

/** 카드의 멤버 — 함수 노드를 빼고 orchestrator 먼저, 그다음 조직도의 읽는 순서. */
export function teamMembers(graph, { agents = null, teams = null } = {}) {
  const nodes = (graph?.nodes || []).filter((n) => n && n.id != null)
  const edges = graph?.edges || []
  const { place } = orgOrder(nodes, edges)
  const roles = orchestratorRoles(nodes, edges)
  return nodes
    .filter((n) => !isFunctionNode(n))
    .map((n) => memberOf(n, { agents, teams, orchestrator: roles.get(n.id) || null, place: place[n.id] }))
    .sort((a, b) => ((b.orchestrator ? 1 : 0) - (a.orchestrator ? 1 : 0)) || a.layer - b.layer || a.rank - b.rank)
}

const STEPS = { human: 'person', team: 'team' }

/**
 * 팀 아이콘(TeamIcon, D739)에 앉힐 얼굴 하나. 이름(name)은 역할이다 — 아이콘의 접근 이름 · 툴팁이 `Lead, Coder and 3 more` 로 읽는다.
 * 에이전트는 로스터 문서(얼굴은 그 문서의 harness_id 가 고른다)이고, 문서를 모르면 agent_ref 를 카탈로그 id 로 시도한다(AgentAvatar 의 agentRef 와 같다).
 * raw 모델은 엔진 칸만 든 문서라 그 모델의 프로바이더 마크가, 사람과 중첩 팀은 아이콘(`step`)이, 그 밖(빈 슬롯 · 걷힌 블록)은 이름만 든 문서라 중립 얼굴이 선다.
 */
export function stackFace(member, agents = null) {
  if (member.kind === 'agent') {
    const doc = agents ? agents[member.agentRef] || null : null
    return doc ? { ...doc, name: member.role } : { id: member.agentRef, harness_id: member.agentRef, name: member.role }
  }
  if (member.kind === 'model') return { name: member.role, engine: { model_id: member.modelId, submodel: member.submodel } }
  const step = STEPS[member.kind]
  return step ? { name: member.role, step } : { name: member.role }
}

/** 팀 그래프 하나의 아이콘 얼굴 - 리드 먼저, 그다음 조직도의 읽는 순서(`teamMembers`)의 `stackFace`. 같은 팀은 어느 화면에서도 같은 얼굴이 같은 자리에 앉는다 */
export const iconMembers = (graph, agents = null) => teamMembers(graph, { agents }).map((m) => stackFace(m, agents))

/** 대화 기록 행이 쓰는 팀 얼굴 - 팀 id → `{ name, members }`(멤버는 팀 카드와 같은 순서 · 같은 얼굴). `rows` 를 아직 모르면 빈 지도다. */
export function teamFaces(rows, roster = []) {
  const agents = Object.fromEntries((roster || []).map((a) => [a.id, a]))
  return new Map((rows || []).map((s) => [s.meta?.id, { name: s.meta?.name ? displayName(s.meta.name) : null, members: iconMembers(s.graph, agents) }]))
}

/** 준비 상태 — `Ready` 는 "지금 그대로 돌릴 수 있다" 이다. Studio 가 저장마다 `meta.status` 를 'draft' 로 쓰므로(StructureEditor) 그 칸으로는
 *  가를 수 없다 — 실행이 기대는 것(노드 · 에이전트 배정 · 등록된 에이전트 · 있는 팀 · 걷힌 패턴 블록)에서 유도한다. 이유는 툴팁 한 문장이다. */
export function teamReadiness(graph, { agents = null, teams = null } = {}) {
  const nodes = (graph?.nodes || []).filter(Boolean)
  if (!nodes.length) return { state: 'draft', reason: 'Add at least one node' }
  if (nodes.some((n) => isMethodKind(n.kind))) return { state: 'draft', reason: 'Has a removed pattern block' }
  const open = nodes.filter(isUnassigned).length
  if (open) return { state: 'draft', reason: open === 1 ? '1 node needs an agent' : `${open} nodes need an agent` }
  if (agents && nodes.some((n) => n.kind !== 'org' && n.agent_ref && !agents[n.agent_ref])) {
    return { state: 'draft', reason: 'Uses an agent that is not registered here' }
  }
  if (teams && nodes.some((n) => n.kind === 'org' && n.org_ref && !Object.prototype.hasOwnProperty.call(teams, n.org_ref))) {
    return { state: 'draft', reason: 'Uses an agent team that no longer exists' }
  }
  return { state: 'ready', reason: 'Ready to run' }
}

const when = (r) => {
  const t = Date.parse(r?.timestamp || '')
  return Number.isFinite(t) ? t : -Infinity
}

/** 팀마다 가장 최근 run 하나 — run 목록의 순서를 믿지 않고 시각으로 가른다(같으면 먼저 온 것). Map(structure_id → run 요약 행). */
export function lastRunsByTeam(runs) {
  const out = new Map()
  for (const r of runs || []) {
    const id = r?.structure_id
    if (!id) continue
    const prev = out.get(id)
    if (!prev || when(r) > when(prev)) out.set(id, r)
  }
  return out
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const pad2 = (v) => String(v).padStart(2, '0')

/** 사람 말 시각(ui-overhaul C12) — `Today 14:02` · `Yesterday` · `Oct 21` · 다른 해는 `Oct 21, 2025`. 못 읽으면 ''. now 는 시험이 고정한다. */
export function whenLabel(iso, now = Date.now()) {
  const t = Date.parse(iso || '')
  if (!Number.isFinite(t)) return ''
  const d = new Date(t)
  const today = new Date(now)
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  // 하루 길이가 23 · 25시간인 날(일광 절약)도 반올림으로 하루다
  const diff = Math.round((day(today) - day(d)) / 86_400_000)
  if (diff === 0) return `Today ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
  if (diff === 1) return 'Yesterday'
  const md = `${MONTHS[d.getMonth()]} ${d.getDate()}`
  return d.getFullYear() === today.getFullYear() ? md : `${md}, ${d.getFullYear()}`
}

/** 카드의 run 줄 — `0 runs` · `3 runs · Last run Today 14:02`. 마지막 run 이 완료가 아니면 그 상태 낱말(`Failed` 등)과 그 상태 값을 따로 준다
 *  (색은 그리는 쪽이 statusStyle 의 `stateTone` 으로 고른다 — 사람이 멈춘 `Stopped` 는 실패색이 아니다). */
export function runSummary(stats, last, now = Date.now()) {
  const n = Number(stats?.runs) || 0
  const parts = [`${n} ${n === 1 ? 'run' : 'runs'}`]
  const at = last ? whenLabel(last.timestamp, now) : ''
  if (at) parts.push(`Last run ${at}`)
  const st = last?.status
  const word = statusLabel(st)
  const outcome = at && st && st !== 'completed' && st !== 'done' ? word : ''
  return { text: parts.join(' · '), outcome, status: outcome ? st : '' }
}
