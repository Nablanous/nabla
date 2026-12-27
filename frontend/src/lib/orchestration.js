// 팀이 도는 방식 — 동적 팀(D644)과 스웜(D765). 화면이 읽고 쓰는 규칙이고, 컴파일 · 검증의 정본은 backend/orchestration.py · backend/swarm.py 다.
// 팀 문서는 `policy.orchestration = {mode, conductor, member_budget, swarm}` 를 갖고, run 기록은 평탄 스냅샷의
// `meta.expansion.conductors`(지휘자마다 한 줄 — 지휘자 노드 id · 답의 키 → 멤버 id, 중첩 블록이면 `block`)와 지휘자 실행마다의 `output_parsed` 를 갖는다.
// 스웜의 run 기록은 따로 있다(lib/swarm.js).

export const WORKFLOW = 'workflow'
export const DYNAMIC = 'dynamic'
export const SWARM = 'swarm'
export const DEFAULT_MEMBER_BUDGET = 3
export const MAX_MEMBER_BUDGET = 10
// 스웜 설정의 기본값과 한계 — backend/swarm.py `DEFAULTS` · `LIMITS` 의 사본이다(tests/governance/test_swarm_settings_parity.py 가 맞춰 본다).
// 동시 수(D850)와 조각 수(D852)의 기본은 Auto 다 — 칸을 적지 않는 것이 Auto 이고, 이 컴퓨터와 계정의 여유가 그때그때 정한다. null 을 문서에 적지 않는다
export const SWARM_DEFAULTS = Object.freeze({ max_workers: null, max_items: null, rounds: 2, attempts: 2, depth: 3, check: 'none', hedge: true })
export const SWARM_LIMITS = Object.freeze({ max_workers: [1, 1000], max_items: [1, 10000], rounds: [1, 5], attempts: [1, 5], depth: [0, 5] })
export const MAX_WORKER_KINDS = 32

/** 팀이 도는 방식 — 칸이 없으면 workflow 다. `team` · `fixed` 는 예전 번들과 저장된 run 스냅샷의 이름이다. */
export function teamMode(doc) {
  const mode = doc?.policy?.orchestration?.mode
  return mode === SWARM ? SWARM : mode === DYNAMIC || mode === 'team' ? DYNAMIC : WORKFLOW
}
export const isDynamic = (doc) => teamMode(doc) === DYNAMIC
export const isSwarm = (doc) => teamMode(doc) === SWARM
/** 그린 엣지를 돌지 않고 멤버만 쓰는 팀 — 동적 팀과 스웜(backend `orchestration.is_pool`). */
export const isPool = (doc) => teamMode(doc) !== WORKFLOW

const MODE_LABEL = { [WORKFLOW]: 'Workflow', [DYNAMIC]: 'Dynamic', [SWARM]: 'Swarm' }
export const teamModeLabel = (doc) => MODE_LABEL[teamMode(doc)]
/** 그 팀을 이끄는 멤버를 부르는 이름 — 스웜은 일을 나누는 코디네이터다. */
export const leadLabel = (mode) => (mode === SWARM ? 'Orchestrator' : 'Lead')
/** 노드에 적힌 역할 제목 - 스웜을 이끄는 자리는 0.6.0 까지 `Coordinator` 로 적혔고, 그때의 실행도 지금의 이름으로 보인다. */
export const writtenTitle = (node) => (node?.swarm && node.role?.title === 'Coordinator' ? leadLabel(SWARM) : node?.role?.title)
/** 그 방식으로 도는 데 필요한 멤버 수 — 스웜은 에이전트 하나로도 여러 조각을 한꺼번에 돌린다. */
export const minMembers = (mode) => (mode === SWARM ? 1 : 2)

/** 풀 멤버 — 에이전트 노드(종류를 안 적으면 에이전트), 그래프 순서. */
export const poolMembers = (doc) =>
  (doc?.graph?.nodes || []).filter((n) => n && n.id && (n.kind || 'agent') === 'agent')

/** 터미널에 띄우는 선언뿐인 에이전트 - 측정된 headless argv 가 없어 볼 사람이 없는 자리(지휘자 · 루틴)에서는 돌지 못한다 */
export const terminalOnly = (agent) => agent?.surface === 'pty' && !agent.engine?.headless

/** 이 멤버의 에이전트로 지휘자(스웜이면 코디네이터)가 돌 수 있는가 — 늘 headless 다. WSL 에이전트와 측정된 headless argv 가 없는 터미널 전용 에이전트는 못 한다
 *  (backend `orchestration.can_conduct`). 로스터에 없는 에이전트는 막지 않는다 — 없는 agent_ref 는 서버가 거절한다. */
export function canConduct(node, roster = []) {
  const agent = (Array.isArray(roster) ? roster : []).find((a) => a && a.id === node?.agent_ref)
  if (!agent) return true
  return !agent.engine?.wsl_distro && !terminalOnly(agent)
}

/** 지휘자가 실행체를 빌릴 멤버 — 적은 값이 멤버면 그것, 아니면 지휘할 수 있는 첫 멤버(backend `orchestration.lead_of`). */
export function conductorOf(doc, roster = []) {
  const members = poolMembers(doc)
  const want = doc?.policy?.orchestration?.conductor
  if (members.some((n) => n.id === want)) return want
  return (members.find((n) => canConduct(n, roster)) || members[0])?.id || ''
}

/** 지휘자가 서는가 — 멤버가 둘 이상인 동적 팀(하나면 그 멤버가 그대로 돈다, backend `orchestration.conducts`). */
export const conducts = (doc) => isDynamic(doc) && poolMembers(doc).length > 1

/** 실패 규칙의 실효값 — 적은 값, 없으면 지휘자가 서는 동적 팀은 skip(실패가 지휘자에게 돌아간다), 그 밖은 abort(backend `compile_dynamic`). */
export const effectiveFailureRule = (doc) => doc?.policy?.on_node_failure || (conducts(doc) ? 'skip' : 'abort')

// 스웜 설정이 이름으로 가리키는 노드들 — 팀 정책의 것과 노드에 적은 것이 같은 모양이다
function rewireSwarms(c, change) {
  for (const block of [c?.policy?.orchestration?.swarm, ...(c?.graph?.nodes || []).map((n) => n?.swarm)]) {
    for (const key of ['workers', 'specialists']) if (Array.isArray(block?.[key])) block[key] = change(block[key])
  }
}

/** 노드 id 를 바꿀 때 지휘자 칸과 스웜의 일꾼 이름도 따라간다(문서 사본 `c` 를 고친다) — Del 의 초안(`platform_drafts._rename_node`)과 같은 규칙. */
export function renameMember(c, from, to) {
  const o = c?.policy?.orchestration
  if (o && o.conductor === from) o.conductor = to
  rewireSwarms(c, (ids) => ids.map((id) => (id === from ? to : id)))
}

/** 노드를 지울 때 그 노드를 가리키던 칸을 지운다 — 지휘자였으면 지휘할 수 있는 첫 멤버가 지휘한다(Del 의 `remove_nodes` 와 같다). */
export function forgetMembers(c, ids) {
  const o = c?.policy?.orchestration
  if (o && ids.includes(o.conductor)) delete o.conductor
  rewireSwarms(c, (named) => named.filter((id) => !ids.includes(id)))
}

/** 문서 사본 `c` 의 방식을 바꾼다. workflow 는 칸을 지운다 — 없을 때와 같은 뜻이고 저장 표면을 줄인다. 동적 팀과 스웜 사이에서는 서로의 설정을 남긴다(되돌리면 그대로 돈다). */
export function setMode(c, mode) {
  c.policy = c.policy || {}
  if (mode === DYNAMIC || mode === SWARM) c.policy.orchestration = { ...(c.policy.orchestration || {}), mode }
  else delete c.policy.orchestration
}

// ── 스웜 팀의 설정(D765) ──
/** 팀에 적힌 스웜 설정 — 기본값과 같은 칸은 적지 않으므로 빈 객체일 수 있다. 전문 일꾼의 이름은 여기 없다(`specialistsOf`). */
export function swarmSettings(doc) {
  const { specialists, workers, ...settings } = doc?.policy?.orchestration?.swarm || {}
  return settings
}

/** 스웜 설정 한 칸을 바꾼다(문서 사본 `c`). 기본값과 같거나 빈 값이면 칸을 지운다 — 서버의 기본이 바뀌면 따라간다. */
export function setSwarmSetting(c, key, value) {
  const o = c.policy.orchestration
  const next = { ...(o.swarm || {}) }
  if (value === undefined || value === null || value === '' || value === SWARM_DEFAULTS[key] || (Array.isArray(value) && !value.length)) delete next[key]
  else next[key] = value
  if (Object.keys(next).length) o.swarm = next
  else delete o.swarm
}

/** 제 일에 맞는 조각만 맡는 멤버의 노드 id 들 — 멤버가 아닌 이름은 뺀다(서버도 무시한다). */
export function specialistsOf(doc) {
  const ids = new Set(poolMembers(doc).map((n) => n.id))
  return (doc?.policy?.orchestration?.swarm?.specialists || []).filter((id) => ids.has(id))
}

/** 새로 넣는 멤버 가운데 처음부터 전문 일꾼으로 설 노드 id 들 — 분야를 정해 지은 에이전트(로스터의 `agent_class: custom`)다. 아무 조각이나 맡을 멤버가 하나도
 *  없으면 아무도 전문 일꾼이 아니다(즉석 스웜의 `swarm_launch.build` 와 같은 규칙). */
export function defaultSpecialists(nodes, roster = []) {
  const custom = new Set(roster.filter((a) => a?.agent_class === 'custom').map((a) => a.id))
  const special = nodes.filter((n) => custom.has(n.agent_ref)).map((n) => n.id)
  return special.length < nodes.length ? special : []
}

/** run 의 지휘자 회차 — 지휘자마다 `{conductor, block, rounds: [{pattern, members}], used, total}`. 회차의 `members` 는 지휘자가 부른
 *  멤버이고, `used` 는 실제로 실행된 멤버 수다(예산이 다 된 멤버는 불러도 돌지 않는다). 동적 팀의 run 이 아니면 빈 목록. */
export function conductorRounds(run) {
  const records = run?.structure?.meta?.expansion?.conductors
  if (!Array.isArray(records)) return []
  const executions = Array.isArray(run.node_executions) ? run.node_executions : []
  const ran = new Set(executions.map((ex) => ex?.node))
  return records.filter((o) => o && typeof o.conductor === 'string').map((o) => {
    const members = o.members && typeof o.members === 'object' ? o.members : {}
    const rounds = executions
      .filter((ex) => ex?.node === o.conductor && ex.output_parsed && typeof ex.output_parsed === 'object')
      .map((ex) => {
        const p = ex.output_parsed
        const called = Object.entries(p.call && typeof p.call === 'object' ? p.call : {})
          .filter(([, on]) => on === true).map(([key]) => members[key] || key)
        return { pattern: typeof p.pattern === 'string' ? p.pattern : '', members: called }
      })
    const pool = Object.values(members)
    return { conductor: o.conductor, block: typeof o.block === 'string' ? o.block : '', rounds,
      used: pool.filter((id) => ran.has(id)).length, total: pool.length }
  }).filter((plan) => plan.rounds.length > 0)
}
