// Inbox 의 `Handled` 구역(D590) - 사람이 승인 · 거절 · 철회로 처리한 위임 Task 의 최근 다섯 줄. 진행 · 결과는 Inbox 에서 더 그리지 않고 Tasks 의 상세로 보낸다
// (`Open in Tasks` - 같은 일의 같은 상세). 줄은 얼굴 · 제목 · 한 일(`Approved` · `Declined` · `Withdrawn` · `Expired`) · 처리한 때다. 글은 바깥 에이전트가 쓴 것이라 글로만 그린다.
import { relTime } from '../../lib/format.js'
import { CLOSED_REASON } from '../../lib/inboxCopy.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import SenderFace from './SenderFace.jsx'
import CountTitle from '../CountTitle.jsx'

export const HANDLED_SHOWN = 5

/** 처리한 일의 한 낱말 - 승인 기록(`approval.state`)이 정본이다. 기한으로 닫힌 요청은 `Expired` */
export function handledWord(task) {
  const approval = task?.approval || {}
  if (approval.state === 'withdrawn') return approval.reason === 'expired' ? 'Expired' : 'Withdrawn'
  if (approval.state === 'rejected' || task?.status === 'rejected') return 'Declined'
  if (approval.state === 'approved' || approval.state === 'auto') return 'Approved'
  return 'Handled'
}

export default function HandledTasks({ tasks, agents = [] }) {
  const rows = [...tasks].sort((a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0)).slice(0, HANDLED_SHOWN)
  return (
    <section aria-label="Handled" data-testid="inbox-handled" className="space-y-2">
      <CountTitle>Handled</CountTitle>
      <ul className="card divide-y divide-line">
        {rows.map((task) => {
          const sender = agents.find((a) => a.connection === task.connection)
          const word = handledWord(task)
          // 사람이 아닌 까닭으로 닫혔으면(팀이 바뀜 · 조건이 바뀜) 그 한 줄 - 만료는 낱말(`Expired`)이 이미 말한다
          const reason = task.approval?.state === 'withdrawn' && task.approval?.reason !== 'expired'
            ? CLOSED_REASON[task.approval?.reason_code || task.approval?.reason] : null
          return (
            <li key={task.id} data-testid="inbox-handled-row" data-task-id={task.id} className="flex min-w-0 items-center gap-2.5 px-3 py-2">
              <SenderFace agent={sender} name={sender?.name} assignee={task.assignee} size={24} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm text-ink">{task.brief?.task}</span>
                <span className="block truncate text-xs text-mut" data-testid="inbox-handled-word">{word}{task.updated_at ? ` · ${relTime(task.updated_at)}` : ''}</span>
                {reason && <span className="block text-xs text-mut" data-testid="closed-reason">{reason}</span>}
              </span>
              <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => openTaskDetail(task.id)}>Open in Tasks</button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
