// 다른 컴퓨터의 Agent Hub 목록(`GET /api/agent-hub`, D888)에서 얼굴만 추린다. Agent Hub(OtherHub.jsx)와 그 컴퓨터의 방(facesThere.js)이 함께 쓴다.
const PICTURE = /^data:image\/(png|jpeg|webp);base64,/

/** `{agents, pictures, teams}` - 에이전트 id 의 카드와 얼굴, 팀 이름의 멤버들이다.
 *  사진은 이 컴퓨터가 읽는 웹 주소가 될 수 없다. 서버가 검사한 그림 자체만 남긴다. 팀의 id 는 오지 않으므로 이름으로 찾고, 이름이 겹치는 팀은 어느 쪽인지 알 수 없어 뺀다 */
export function hubFaces({ agents, teams }) {
  const cards = new Map(agents.map((agent) => [agent.id, agent]))
  const pictures = new Map()
  for (const { id, picture } of agents) if (!picture?.image || PICTURE.test(picture.image)) pictures.set(id, picture)
  const named = new Map()
  for (const team of teams) named.set(team.name, named.has(team.name) ? null : membersOf(team, cards))
  return { agents: cards, pictures, teams: new Map([...named].filter(([, members]) => members)) }
}

/** 팀 아이콘에 앉힐 멤버들 - 특화 에이전트는 제 카드로 바꾼다 */
export const membersOf = (team, cards) => (team.members || []).map((member) => cards.get(member.agent) || member)
