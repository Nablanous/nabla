// 다른 컴퓨터의 Agent Hub 목록(`GET /api/agent-hub`, D888)에서 얼굴만 추린다. Agent Hub(OtherHub.jsx)와 그 컴퓨터의 화면들(facesThere.js)이 함께 쓴다.
const PICTURE = /^data:image\/(png|jpeg|webp);base64,/

/** 다른 컴퓨터의 Agent Hub 기억 키(D927) */
export const computerHubKey = (deviceId) => (deviceId ? `computer:${deviceId}:agent-hub` : '')

/** 상대의 응답에서 카드에 쓰는 상태 사실만 추린다. 중복 여부는 계정 id 를 받지 않는다. */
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

/** `GET /api/agent-hub` 답을 검증하고 상태 칸만 정리한다(OtherHub · facesThere · readAhead 공용, D888 · D927). */
export function normalizeRemoteHub(hub) {
  if (!Array.isArray(hub?.agents) || !Array.isArray(hub?.teams)) {
    throw Object.assign(new Error('Update Nabla there'), { code: 'update_needed' })
  }
  return { ...hub, agents: hub.agents.map((agent) => ({ ...agent, status: cardStatus(agent.status) })) }
}

/** `{agents, pictures, teams, teamsById}` - 에이전트 id 의 카드와 얼굴, 팀 이름(및 id 가 오면 id)의 멤버들이다.
 *  사진은 이 컴퓨터가 읽는 웹 주소가 될 수 없다. 서버가 검사한 그림 자체만 남긴다. 팀의 id 가 없는 판에서는 이름으로 찾고, 이름이 겹치는 팀은 어느 쪽인지 알 수 없어 뺀다 */
export function hubFaces({ agents, teams }) {
  const cards = new Map(agents.map((agent) => [agent.id, agent]))
  const pictures = new Map()
  for (const { id, picture } of agents) if (!picture?.image || PICTURE.test(picture.image)) pictures.set(id, picture)
  const named = new Map()
  const teamsById = new Map()
  for (const team of teams) {
    const members = membersOf(team, cards)
    named.set(team.name, named.has(team.name) ? null : members)
    if (typeof team.id === 'string' && team.id) teamsById.set(team.id, members)
  }
  return { agents: cards, pictures, teams: new Map([...named].filter(([, members]) => members)), teamsById }
}

/** 팀 아이콘에 앉힐 멤버들 - 특화 에이전트는 제 카드로 바꾼다 */
export const membersOf = (team, cards) => (team.members || []).map((member) => cards.get(member.agent) || member)

/** 다른 컴퓨터의 팀 멤버를 id → 이름 순으로 찾는다. 모르면 null 이다. */
export function resolveRemoteTeam(faces, { teamId = null, teamName = '' } = {}) {
  if (!faces) return null
  if (teamId && faces.teamsById?.has(teamId)) return faces.teamsById.get(teamId)
  const name = teamName || (teamId ? faces.teamNames?.get(teamId) : '') || ''
  return name && faces.teams?.has(name) ? faces.teams.get(name) : null
}
