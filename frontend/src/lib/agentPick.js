// 고르기 목록 행의 표지와 자격 한 줄(D194, PRD orchestration §5.6 · N3 · N4) — 노드 메뉴 · 인스펙터의 Agent · PoolPicker · Chat 의
// AgentPicker 가 이 하나를 쓴다. 뒤에 올 Agent Profiles 의 고르기 목록이 그대로 옮겨 쓸 자리다(BS5 를 기다리지 않는다 — D194).
// 서버가 로스터 응답에 계산해 실은 `recommended`(agent_profiles.recommendations)와 `eligibility`(agent_profiles.roster_eligibility)를
// 그리기만 한다. 고르는 규칙 · 에이전트 · 모델 이름을 여기서 다시 짓지 않는다(tests/governance/test_recommend_no_literals.py 가 잰다).

export const RECOMMENDED = 'Recommended'

/** 자리의 표지 도메인 — orchestrator 자리(감독자 · 풀 리더)는 그 자격의 표지, 과제 종류가 적힌 노드는 그 종류, 그 밖은 일반. */
export function slotDomain({ orchestrator = null, taskKind = null } = {}) {
  if (orchestrator) return 'orchestrator_eligible'
  return taskKind || 'general'
}

/** 에이전트 행의 Recommended 표지 — 서버가 그 자리의 도메인으로 계산한 행이 있을 때만. 과제 종류가 적힌 자리는 다른 도메인으로
 *  떨어지지 않는다(일반 표지를 코딩 자리에 붙이면 근거가 다른 말을 한다). 없으면 null. */
export function pickBadge(agent, slot = {}) {
  const list = Array.isArray(agent?.recommended) ? agent.recommended : []
  const domain = slotDomain(slot)
  const hit = list.find((r) => r && (r.for || r.domain) === domain)
  if (!hit) return null
  const tooltip = typeof hit.tooltip === 'string' && hit.tooltip
    ? hit.tooltip
    : [hit.metric, hit.source, hit.as_of && String(hit.as_of).slice(0, 10)].filter(Boolean).join(' · ')
  return { badge: RECOMMENDED, tooltip: tooltip || RECOMMENDED }
}

/** 이 자리에 앉힐 때의 까닭(N4) — 막지 않고 보이기만 한다. `{ line, all }` 또는 null.
 *  · orchestrator 자리 — 모자란 자격(정확한 답 · 구조화 출력 · 개인 프로필), 첫 줄을 보이고 나머지는 all 에
 *  · `autoWorker` — 풀의 Nabla picks 가 이 에이전트를 근거로 고를 수 없는 까닭(그 자리의 전송로 `seat` 로 잰 것) */
export function pickReason(agent, slot = {}) {
  const e = agent?.eligibility
  if (!e) return null
  if (slot.orchestrator) {
    const all = Array.isArray(e.orchestrator?.reasons) ? e.orchestrator.reasons.filter(Boolean) : []
    return all.length ? { line: all[0], all } : null
  }
  if (slot.autoWorker) {
    const r = e.auto_worker?.[slot.seat === 'pty' ? 'pty' : 'headless']
    return r && r.ok === false && r.reason ? { line: `Nabla won't pick it automatically: ${r.reason}`, all: [r.reason] } : null
  }
  return null
}
