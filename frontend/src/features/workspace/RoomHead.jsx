// 방의 머리(D766) - 이름 · 소개 한 줄 · 함께하는 사람의 얼굴 · 부르는 쪽의 단추(초대) · Channel 과 Tasks 를 가르는 전환 · ⋯. 주인의 방(Room)과 멤버의 방(`team` 슬롯의 MemberRoom)이
// 함께 쓴다. 돌아가기는 방 목록이 곁에 없을 때만 선다(좁은 창 · 다른 기기의 로비 - 부르는 쪽이 `onBack` 을 준다). 좁은 창에는 소개가 없고 단추들이 한 줄로 이름 아래에 선다.
import AgentFace from './AgentFace.jsx'
import { roomAgents, speakerOf } from './roomModel.js'
import AgentsHeaderMenu from '../../components/AgentsHeaderMenu.jsx'
import IconButton from '../../components/IconButton.jsx'
import { PersonFaces } from '../../components/PersonFace.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import StateWord from '../../components/StateWord.jsx'
import { IconArrowLeft } from '../../components/icons.jsx'

const VIEWS = [{ value: 'channel', label: 'Channel', testId: 'room-view-channel' }, { value: 'tasks', label: 'Tasks', testId: 'room-view-tasks' }]

/** `face` 는 프로젝트의 사진, `title` 은 이름의 칸(h1), `people` 은 Person[](얼굴을 누르면 `onPeople` - 지금 있는 사람이 앞이고 나머지는 흐리다), `menu` 는 ⋯ 의 항목이다 */
export default function RoomHead({ rows = [], faceOf, face, title, topic = '', paused = false, people = null, onPeople = null, view, onView, menu = null, onBack = null, backLabel = 'Back', children = null }) {
  const agents = roomAgents(rows)
  const faces = people?.length ? [...people].sort((a, b) => Number(b.here === true) - Number(a.here === true)) : null
  return (
    <div className="pane-header flex-wrap">
      {onBack && <IconButton label={backLabel} icon={IconArrowLeft} size="md" onClick={onBack} data-testid="room-back" />}
      <span className="room-name">{face}{title}</span>
      {paused && <StateWord title="Agents don't start on their own in this project">Paused</StateWord>}
      {topic && <span className="room-topic max-md:hidden" title={topic} data-testid="room-topic">{topic}</span>}
      <span className="flex-1" />
      <div className="room-tools">
        {agents.length > 0 && (
          <span className="inline-flex items-center gap-1" data-testid="room-agents" role="img" aria-label={agents.map((row) => speakerOf(row).name).join(', ')}>
            {agents.map((row) => <span key={row.source + row.id} className="inline-flex" title={speakerOf(row).name}><AgentFace face={faceOf(row)} size={20} /></span>)}
          </span>
        )}
        {faces && (
          <button type="button" className="btn-ghost btn-sm" onClick={onPeople} title="People" aria-label={`People: ${faces.map((p) => (p.here ? `${p.name} (here now)` : p.name)).join(', ')}`} data-testid="room-faces">
            <PersonFaces people={faces} size={24} />
          </button>
        )}
        {children}
        <SegTabs size="sm" label="View" value={view} onChange={onView} options={VIEWS} testId="room-view" />
        {menu && <AgentsHeaderMenu testId="project-more" label="More actions for this project" items={menu} />}
      </div>
    </div>
  )
}
