// Tasks 보드의 카드 하나(D590) - Team 상세 › Tasks 가 쓴다(Tasks 본문의 한 줄은 `TaskRow` 이고 `Open result` 단추는 거기에 있다). 얼굴 · 제목 · 맡은 쪽 · 맡긴 쪽 · 상태 · 마지막 갱신.
// 카드를 누르면 상세다. 글은 서버가 준 그대로 글로만 그린다(바깥 에이전트가 쓴 글이 섞인다).
import { relTime } from '../../lib/format.js'
import { assigneeLine, faceInput, requesterLine, statusTone, statusWord } from '../../lib/taskBoard.js'
import { sessionFace } from '../../lib/sessionFace.js'
import SessionFace from '../SessionFace.jsx'
import StateWord from '../StateWord.jsx'

export default function TaskCard({ item, agentOf = null, teamOf = null, onOpen }) {
  const face = sessionFace(faceInput(item), { agentOf, teamOf })
  const status = statusWord(item)
  const updated = item.updated_at ? relTime(item.updated_at) : ''
  return (
    <div data-testid="task-card" data-ref={item.ref} data-status={item.status} data-kind={item.kind}
      className="card task-card group relative flex min-w-0 flex-col gap-2.5 p-3 transition-colors hover:bg-hover">
      <button type="button" onClick={() => onOpen(item.ref)} aria-label={`${item.title} — ${status}`}
        className="flex min-w-0 items-start gap-2.5 text-left after:absolute after:inset-0 after:rounded-[inherit] after:content-['']">
        <SessionFace face={face} size={28} />
        <span className="min-w-0 flex-1">
          <span className="block line-clamp-2 break-words text-sm font-medium leading-5 text-ink" data-testid="task-card-title">{item.title}</span>
          <span className="mt-0.5 block truncate text-xs text-mut" data-testid="task-card-assignee">
            {assigneeLine(item)}<span className="text-dim"> · {requesterLine(item)}</span>
          </span>
        </span>
      </button>
      <div className="flex min-w-0 items-center gap-2 text-xs">
        <StateWord tone={statusTone(item.status)} data-testid="task-card-status">{status}</StateWord>
        {updated && <span className="shrink-0 text-dim" title={item.updated_at}>· {updated}</span>}
      </div>
    </div>
  )
}
