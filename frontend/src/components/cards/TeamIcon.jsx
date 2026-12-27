// 팀 아이콘(D739) - 멤버의 얼굴을 모아 앉힌 무리 하나. Agent Hub 카드 · Team 상세 머리와 목록 · Tasks 줄 · 캔버스 머리 · 대화 기록 행이 같이 쓴다.
// 자리는 lib/teamIcon.js 가 정하고(40px 부터 넷까지, 그보다 작으면 리드를 앞세운 단체 사진 - D855), 얼굴은 판 없이 그 자리에 바로 앉는다(D769).
// 자리마다 `.agent-face` 가 하나다(빈 자리는 자리 자체).
//   members  에이전트 문서의 목록이다(문자열이면 agentRef 로 본다. `step` 이 있으면 사람 · 중첩 팀이라 동그라미 안의 아이콘이다). 앞이 리드다. 비면 중립 자리 하나에 `empty`(기본은 사람들 아이콘)가 선다.
//   size     상자의 한 변(px).  label  참이면 role="img" 와 접근 이름 · 툴팁(앉은 멤버의 이름 - `teamIconLabel`)을 단다. 아니면 장식이다(aria-hidden).
import AgentAvatar from '../AgentAvatar.jsx'
import HarnessLogo from '../HarnessLogo.jsx'
import { StepFace } from '../ToolIcon.jsx'
import { IconUsers } from '../icons.jsx'
import { teamIconLabel, teamSeats } from '../../lib/teamIcon.js'

const place = ({ x, y, d }) => ({ left: x, top: y, width: d, height: d })

function Seat({ seat, member }) {
  const agent = typeof member === 'string' ? null : member
  const agentRef = typeof member === 'string' ? member : null
  return (
    <span className="team-seat" style={place(seat)}>
      {agent?.step ? <StepFace name={agent.step} size={seat.d} className="agent-face" />
        : <AgentAvatar agent={agent} agentRef={agentRef} size={seat.d} harness={false}
          fallback={seat.logo < seat.d && <span className="agent-face"><HarnessLogo agent={agent} agentRef={agentRef} size={seat.logo} /></span>} />}
    </span>
  )
}

export default function TeamIcon({ members = [], size, label = false, empty = null }) {
  const list = Array.isArray(members) ? members.filter(Boolean) : []
  const seats = teamSeats(list.length, size)
  const text = label ? teamIconLabel(list, seats.length) : ''
  const a11y = text ? { role: 'img', 'aria-label': text, title: text } : { 'aria-hidden': 'true' }
  return (
    <span className="team-icon" style={{ width: size, height: size }} {...a11y}>
      {list.length
        ? seats.map((seat, i) => <Seat key={i} seat={seat} member={list[i]} />)
        : <span className="team-seat agent-face" data-empty="" style={place(seats[0])}>{empty || <IconUsers size={Math.round(seats[0].d * 0.7)} />}</span>}
    </span>
  )
}
