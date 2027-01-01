// 아직 시작하지 않은 Task 의 카드 - 시작이 거절됐거나 승인 없이 남은 옛 일이다. 사람이 할 일은 거두는 것뿐이고, 나머지는 Tasks 의 상세가 말한다.
import { useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { assigneeLabel, taskStatusWord } from '../../lib/inboxCopy.js'
import { refreshInbox } from '../../lib/liveData.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import { useTaskDetail } from '../../lib/useTaskDetail.js'
import { Button } from '../ui/index.js'
import ErrorNote, { DecisionError } from './ErrorNote.jsx'
import SenderFace from './SenderFace.jsx'
import TaskFacts from './TaskFacts.jsx'

export default function RequestedTask({ task, sender, active }) {
  const { detail, loadError } = useTaskDetail(task.id, task.updated_at, active)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const merged = { ...detail, ...task }
  const assignee = assigneeLabel(merged)
  const withdraw = async () => {
    setBusy(true); setProblem(null)
    try {
      await api.stopTask(task.id)
      await refreshInbox(true)
    } catch (err) { setProblem(errorText(err, { doing: 'withdraw the task' })) }
    finally { setBusy(false) }
  }
  return (
    <article className="card p-4 space-y-3" data-testid="inbox-task" data-task-id={task.id} aria-label="Task">
      <header className="flex items-center gap-2.5">
        <SenderFace agent={sender} name={sender?.name} assignee={task.assignee} size={24} />
        <p className="text-sm text-mut">{taskStatusWord(merged)}</p>
      </header>
      <TaskFacts task={merged} from={sender?.name} />
      {problem ? <DecisionError error={problem} textTestId="inbox-tasks-error" /> : <ErrorNote error={loadError} textTestId="inbox-tasks-error" />}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={busy} onClick={withdraw}>{busy ? 'Withdrawing…' : 'Withdraw'}</Button>
        {/* 같은 일의 상세(D590) - Tasks 목록 · 팀 상세와 같은 상세다 */}
        <Button variant="ghost" size="sm" data-testid="open-in-tasks" onClick={() => openTaskDetail(task.id)}>Open in Tasks</Button>
      </div>
      <details className="text-xs" data-testid="task-technical-details">
        <summary className="cursor-pointer select-none text-mut hover:text-ink">Technical details</summary>
        <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
          <dt className="text-mut">Task ID</dt><dd className="font-mono text-ink break-all">{task.id}</dd>
          {task.origin?.conversation_ref && <><dt className="text-mut">Source</dt><dd className="text-ink break-all">{task.origin.conversation_ref}</dd></>}
          {assignee.id && <><dt className="text-mut">{assignee.idLabel}</dt><dd className="font-mono text-ink break-all">{assignee.id}</dd></>}
        </dl>
      </details>
    </article>
  )
}
