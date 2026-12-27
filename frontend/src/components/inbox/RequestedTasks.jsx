import { Fragment, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { assigneeLabel, openRunLabel, taskStatusWord } from '../../lib/inboxCopy.js'
import { refreshInbox } from '../../lib/liveData.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import ErrorNote from './ErrorNote.jsx'
import SenderFace from './SenderFace.jsx'
import TaskFacts from './TaskFacts.jsx'
import CountTitle from '../CountTitle.jsx'

// UI8 - 상태는 낱말(`Done` · `Not started`)로, run 단추는 `Open run` 으로 말한다. task · assignee · run 의 id 는 접힌 Technical details 에 그대로 있다.
export default function RequestedTasks({ tasks, total, agents = [], onOpenRun }) {
  const [problem, setProblem] = useState(null)       // 오류 한 줄과 원문 `{ line, detail }`
  const [details, setDetails] = useState({})
  const [busy, setBusy] = useState(null)
  const withdraw = async (id) => {
    setBusy(id); setProblem(null)
    try {
      const { task } = await api.stopTask(id)
      setDetails((prev) => ({ ...prev, [id]: task }))
      await refreshInbox(true)
    } catch (err) { setProblem(errorText(err, { doing: 'withdraw the task' })) }
    finally { setBusy(null) }
  }
  return <section aria-label="Tasks" data-testid="inbox-tasks" className="space-y-3">
    <CountTitle count={total}>Tasks</CountTitle>
    <ErrorNote error={problem} textTestId="inbox-tasks-error" />
    {tasks.map((task) => {
      const merged = { ...details[task.id], ...task }
      const assignee = assigneeLabel(merged)
      const runs = task.runs || []
      const sender = agents.find((a) => a.connection === task.connection)
      return <details key={task.id} className="card p-3" data-testid="inbox-task"
        onToggle={(e) => {
          if (!e.currentTarget.open || details[task.id]) return
          api.taskDetail(task.id).then((d) => setDetails((prev) => ({ ...prev, [task.id]: d })))
            .catch((err) => setProblem(errorText(err, { doing: 'load the task' })))
        }}>
        <summary className="flex cursor-pointer items-center gap-2.5 text-sm text-ink">
          <SenderFace agent={sender} name={sender?.name} assignee={task.assignee} size={24} />
          <span className="min-w-0 truncate">{task.brief?.task}</span>
        </summary>
        <div className="mt-3 space-y-3">
          <p className="text-sm text-mut">{taskStatusWord(merged)}</p>
          <TaskFacts task={merged} from={sender?.name} />
          {task.result?.summary && <div className="space-y-1">
            <p className="text-xs text-mut">Result · Not independently verified</p>
            <p className="text-sm text-ink whitespace-pre-wrap break-words">{task.result.summary}</p>
          </div>}
          {runs.map((run) => <button key={run.run_id} type="button" className="btn-secondary btn-sm"
            onClick={() => onOpenRun?.(run.run_id)}>{openRunLabel(run, runs.length)}</button>)}
          {task.status === 'requested' && <button type="button" className="btn-secondary btn-sm" disabled={busy !== null}
            onClick={() => withdraw(task.id)}>{busy === task.id ? 'Withdrawing…' : 'Withdraw'}</button>}
          {/* 같은 일의 상세(D590) - Tasks 목록 · 팀 상세와 같은 상세다 */}
          <button type="button" className="btn-ghost btn-sm ml-2" data-testid="open-in-tasks" onClick={() => openTaskDetail(task.id)}>Open in Tasks</button>
          <details className="text-xs" data-testid="task-technical-details">
            <summary className="cursor-pointer select-none text-mut hover:text-ink">Technical details</summary>
            <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
              <dt className="text-mut">Task ID</dt><dd className="font-mono text-ink break-all">{task.id}</dd>
              {task.origin?.conversation_ref && <><dt className="text-mut">Source</dt><dd className="text-ink break-all">{task.origin.conversation_ref}</dd></>}
              {assignee.id && <><dt className="text-mut">{assignee.idLabel}</dt><dd className="font-mono text-ink break-all">{assignee.id}</dd></>}
              {runs.map((run) => <Fragment key={run.run_id}><dt className="text-mut">Run ID</dt>
                <dd className="font-mono text-ink break-all">{run.run_id}</dd></Fragment>)}
            </dl>
          </details>
        </div>
      </details>
    })}
    {total > tasks.length && <p className="text-xs text-mut">Showing the latest {tasks.length} of {total} tasks.</p>}
  </section>
}
