// 세션의 에이전트의 얼굴 - 저장한 팀은 Agent Hub 의 타일과 같은 팀 아이콘(D739)이다. `face` 는 `facesOf`(roomModel.js)의 재료다. 다른 컴퓨터의 팀은 그곳에서 읽은 멤버(`members`)로 그린다
import AgentAvatar from '../../components/AgentAvatar.jsx'
import SavedTeamIcon from '../../components/cards/SavedTeamIcon.jsx'
import TeamIcon from '../../components/cards/TeamIcon.jsx'
import { useFacesThere } from './facesThere.js'
import { useHomeComputer } from './hostApi.js'

export default function AgentFace({ face, size }) {
  if (face.members) return <TeamIcon members={face.members} size={size} />
  return face.team ? <SavedTeamIcon teamId={face.team} size={size} /> : <AgentAvatar agent={face.agent} agentRef={face.agentRef} size={size} />
}

/** 이 화면이 사는 컴퓨터에 저장한 팀의 얼굴 - 이 PC 의 팀은 id 로, 본인의 다른 컴퓨터의 팀은 그곳에서 읽은 얼굴(facesThere.js)에서 이름으로 찾는다. 모르는 팀은 사람들 표지다 */
export function TeamFace({ teamId = null, name, size }) {
  const home = useHomeComputer()
  const { teams } = useFacesThere(home?.deviceId, false)       // 읽기는 HomeHost 의 몫이다
  return teamId && !home ? <SavedTeamIcon teamId={teamId} size={size} /> : <TeamIcon members={teams.get(name)} size={size} />
}
