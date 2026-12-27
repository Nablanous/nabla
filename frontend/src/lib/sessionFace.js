// 대화 기록 행의 얼굴 - 그 대화의 상대가 누구인가를 푼다. 그리는 쪽은 components/chat/SessionFace.jsx 다. 순수 모듈이다(tests/surface/test_chat_history_logic.py).
//
// 대화 문서의 칸으로 가른다. `agent` 없이 `structure` 만 있으면 팀 대화다 - TUI 의 `restore_session` 과 같은 판정이다. 옛 대화는 `model` 만 있고 그 모델의 제공자 마크가 얼굴이다.
// 아무것도 없으면 `AgentAvatar` 의 중립 얼굴이다.

/**
 * `agentOf(id)` 로스터 문서(모르면 null) · `teamOf(id)` `{ name, members }`(모르면 null - 아직 안 읽었거나 지워진 팀).
 * 돌려주는 값은 `{ kind: 'agent', agent, agentRef }` 이거나 `{ kind: 'team', name, members }` 이다. 모르는 팀의 `members` 는 빈 목록이고 `name` 은 null 이다.
 * 저장한 팀이 없는 일(스웜 · 에이전트 하나짜리 Routine)은 일한 에이전트들(`crew`, id 의 목록)이 얼굴이다 - 하나면 그 에이전트이고, 아니면 `{ kind: 'crew', members }` 이다.
 */
export function sessionFace(session, { agentOf = null, teamOf = null } = {}) {
  const s = session || {}
  if (s.crew) {
    if (s.crew.length === 1) return sessionFace({ agent: s.crew[0] }, { agentOf })
    return { kind: 'crew', members: s.crew.map((id) => (agentOf && agentOf(id)) || id) }
  }
  if (s.structure && !s.agent) {
    const team = teamOf ? teamOf(s.structure) : null
    return { kind: 'team', name: team?.name || null, members: team?.members || [] }
  }
  if (s.agent) return { kind: 'agent', agent: (agentOf && agentOf(s.agent)) || null, agentRef: s.agent }
  if (s.model) return { kind: 'agent', agent: { engine: { model_id: s.model.id, submodel: s.model.submodel } }, agentRef: null }
  return { kind: 'agent', agent: null, agentRef: null }
}
