// 한 줄은 얼굴, 제목, 사실 하나와 때다(D900). 결과는 줄과 따로 누를 수 있다.
// 본인의 다른 컴퓨터의 줄은 그 컴퓨터의 얼굴이다(facesThere.js). 같은 id 가 있어도 이 PC 의 로스터와 팀은 보지 않는다.
import { bySavedTeam, faceInput, requesterLine, statusTone } from '../../lib/taskBoard.js'
import { taskTime } from '../../lib/taskBoardList.js'
import { sessionFace } from '../../lib/sessionFace.js'
import { personOf } from '../../lib/projectSessions.js'
import { initials } from '../../lib/personalAgent.js'
import { useFacesThere } from '../../features/workspace/facesThere.js'
import { OtherPictures } from '../AgentAvatar.jsx'
import { Button } from '../ui/index.js'
import SavedTeamIcon from '../cards/SavedTeamIcon.jsx'
import PersonFace from '../PersonFace.jsx'
import SessionFace from '../SessionFace.jsx'
import RunningArc from '../RunningArc.jsx'
import StateWord from '../StateWord.jsx'

function Face({ item, agentOf, active }) {
  const { home, assignee } = item
  const there = useFacesThere(home?.deviceId, active)
  if (!home && bySavedTeam(item)) {
    return <span data-testid="task-row-team"><SavedTeamIcon teamId={assignee.id} size={24} /></span>
  }
  if (item.source === 'todo' && !assignee?.name && item.person) {
    return <PersonFace person={personOf(item.person)} size={24} />
  }
  const face = sessionFace(faceInput(item), home
    ? { agentOf: id => there.agents.get(id), teamOf: () => ({ members: there.teams.get(assignee.name) }) } : { agentOf })
  return (
    <OtherPictures.Provider value={home ? there.pictures : null}>
      <SessionFace face={face} size={24}
        empty={<span className="text-2xs font-medium" data-testid="task-row-team-initials">{initials(assignee?.name || '')}</span>} />
    </OtherPictures.Provider>
  )
}

export default function TaskRow({ item, agentOf, active, onOpen, onOpenResult, multiple, member, now }) {
  const running = ['running', 'working'].includes(item.status)
  const when = taskTime(item, now, member)
  const fact = multiple ? item.project?.name || 'No project' : item.assignee?.name
  const hint = [item.title, item.assignee?.name, item.requester && requesterLine(item), item.home?.computer].filter(Boolean).join('\n')
  const result = !member && item.result?.available
  const accessible = !member || ['delegated', 'task', 'run'].includes(item.source)
  const Main = accessible ? 'button' : 'div'
  return (
    <li className="list-row min-w-0" data-testid="task-row" data-ref={item.ref} data-status={item.status} data-outcome={item.outcome}
      data-assignee={item.assignee?.kind}>
      <Main {...(accessible && { type: 'button', onClick: () => onOpen(item) })} title={hint}
        className="flex min-w-0 flex-1 items-center gap-3 text-left">
        <span data-testid="task-row-face" className="list-row-face size-6 items-center justify-center"><Face item={item} agentOf={agentOf} active={active} /></span>
        <span className="list-row-title" data-testid="task-row-title">{item.title}</span>
        {fact && fact !== item.title && <span className="list-row-meta max-w-[35%] shrink-0 @max-[560px]:hidden"
          data-testid={multiple ? 'task-row-where' : 'task-row-assignee'}>{fact}</span>}
        <span className="ml-auto flex min-w-0 shrink-0 items-center gap-1.5 text-xs tabular-nums text-mut" data-testid="task-row-status">
          {running && <RunningArc label="Working" />}
          {when && (running || item.status === 'done' ? when : <StateWord tone={statusTone(item.status)}>{when}</StateWord>)}
        </span>
      </Main>
      {result && <Button variant="ghost" size="sm" data-testid="task-row-result" onClick={() => onOpenResult(item)}>Result</Button>}
    </li>
  )
}
