// 대화 기록 행의 얼굴(32px) - 대화의 상대를 Agent Hub 와 같은 얼굴(`AgentAvatar`)로 그린다. 판정은 lib/sessionFace.js 다.
// 팀은 Agent Hub 와 같은 팀 아이콘(D739 - 이 크기에서는 멤버 둘까지 대각선으로 앉고, 한 사람 · 빈 팀은 칸을 채운 원 하나)이고, 멤버를 모르면
// 그 아이콘의 빈 자리(`empty`, 기본은 사람들 아이콘)다. 저장한 팀이 없이 여럿이 한 일(`crew`)도 같은 아이콘이다.
// 칸의 크기는 늘 같아 제목 줄의 시작이 어긋나지 않는다. 얼굴은 장식이다(aria-hidden) - 이름은 행의 제목과 툴팁이 말한다.
import AgentAvatar from './AgentAvatar.jsx'
import TeamIcon from './cards/TeamIcon.jsx'

export const FACE_SIZE = 32

export default function SessionFace({ face, size = FACE_SIZE, empty = null }) {
  if (face.kind === 'agent') return <AgentAvatar agent={face.agent} agentRef={face.agentRef} size={size} />
  return <TeamIcon members={face.members} size={size} empty={empty} />
}
