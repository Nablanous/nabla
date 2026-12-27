// 세션의 에이전트의 얼굴 - 저장한 팀은 Agent Hub 의 타일과 같은 팀 아이콘(D739)이다. `face` 는 `facesOf`(roomModel.js)의 재료다
import AgentAvatar from '../../components/AgentAvatar.jsx'
import SavedTeamIcon from '../../components/cards/SavedTeamIcon.jsx'

export default function AgentFace({ face, size }) {
  return face.team ? <SavedTeamIcon teamId={face.team} size={size} /> : <AgentAvatar agent={face.agent} agentRef={face.agentRef} size={size} />
}
