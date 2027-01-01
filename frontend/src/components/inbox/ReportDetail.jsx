// 연 소식 하나(D900) - 누가 보냈고 언제인가, 그 글, 그 일이 돈 자리로 가는 단추, 같은 이의 앞선 소식의 차례다. 제안 · 맡길 일 · 메모는 있을 때만 그 사이에 선다.
import { useState } from 'react'
import { api } from '../../api.js'
import { agentNameOf } from '../../lib/chatStatus.js'
import { errorText } from '../../lib/errorText.js'
import { fmtWhen, humanizeId } from '../../lib/format.js'
import { fullWhen } from '../../lib/fullWhen.js'
import { taskStatusWord } from '../../lib/inboxCopy.js'
import { newsText, senderName } from '../../lib/inboxNews.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { projectSource } from '../../lib/projectReport.js'
import { routineSource, troubleWords } from '../../lib/routineReport.js'
import { isCostWaiting } from '../../lib/spend.js'
import RoutineProposals from '../automations/RoutineProposals.jsx'
import Notice from '../Notice.jsx'
import { Button } from '../ui/index.js'
import EarlierReports from './EarlierReports.jsx'
import ErrorNote from './ErrorNote.jsx'
import ProjectReport, { ReportText } from './ProjectReport.jsx'
import ReportActions from './ReportActions.jsx'
import { ReportFace } from './SenderFace.jsx'

function ReportExecutionDisclosure({ report }) {
  const exec = report?.execution && typeof report.execution === 'object' ? report.execution : null
  const reportLine = typeof report?.report_line === 'string' && report.report_line.trim() ? report.report_line.trim() : ''
  if (!exec && !reportLine) return null
  const nodes = Array.isArray(exec?.nodes) ? exec.nodes : []
  return (
    <section className="card p-3 space-y-2" aria-label="Nabla execution details" data-testid="report-execution-disclosure">
      <div className="text-xs font-medium text-ink">How it ran</div>
      {exec && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
          <dt className="text-mut">Agent</dt>
          <dd className="text-ink font-mono break-words" data-testid="report-execution-agent">{exec.agent || 'default'}</dd>
          <dt className="text-mut">Model</dt>
          <dd className="text-ink font-mono break-words" data-testid="report-execution-model">{exec.model || 'default'}</dd>
          <dt className="text-mut">Effort</dt>
          <dd className="text-ink font-mono break-words" data-testid="report-execution-effort">{exec.effort || 'default'}</dd>
        </dl>
      )}
      {nodes.length > 1 && (
        <ul className="space-y-1 border-t border-line pt-2 text-xs text-mut" data-testid="report-execution-nodes">
          {nodes.map((n, idx) => (
            <li key={n.node || idx} className="font-mono break-words">
              {n.node ? `${n.node}: ` : ''}{n.agent || 'default'} · {n.model || 'default'} · {n.effort || 'default'}
            </li>
          ))}
          {exec?.truncated && (
            <li className="text-warn" data-testid="report-execution-truncated">
              Showing {nodes.length}{typeof exec.total_nodes === 'number' ? ` of ${exec.total_nodes}` : ''} nodes (truncated).
            </li>
          )}
        </ul>
      )}
      {reportLine && (
        <p className="text-xs text-mut font-mono break-words" data-testid="report-execution-line">{reportLine}</p>
      )}
    </section>
  )
}

/** 비서의 보고에 사람이 적는 메모 - 그 비서가 다음에 읽는다. Routine 과 대화의 보고에는 읽을 이가 없어 서지 않는다: 답은 대화에서 한다.
 *  `write(fn)` 은 보고의 쓰기를 차례대로 보내는 사슬이다(tabs/Inbox.jsx 가 쥔다, D600) - 자동 읽음과 메모가 서버에 같은 차례로 닿는다 */
function Notes({ report, write, onChanged }) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const add = async (event) => {
    event.preventDefault()
    const text = note.trim()
    setBusy(true); setProblem(null)
    try {
      onChanged(await write(() => api.reportNote(report.id, text)))
      setNote('')
    } catch (error) { setProblem(errorText(error, { doing: 'add the note' })) }
    finally { setBusy(false) }
  }
  return (
    <section className="space-y-2" aria-label="Notes">
      {(report.notes || []).map((one, i) => <p key={i} className="text-sm text-mut whitespace-pre-wrap break-words" data-testid="report-note">{one.text}</p>)}
      <form className="space-y-2" onSubmit={add}>
        <label className="block text-sm text-mut">Add a note<textarea className="input w-full mt-1" rows={3} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} disabled={busy} /></label>
        <Button type="submit" size="sm" busy={busy} disabled={!note.trim()}>Add note</Button>
      </form>
      <ErrorNote error={problem} />
    </section>
  )
}

export default function ReportDetail({ report, agent, tasks, onChanged, onPreview, onOpenRun, onOpenReport, write }) {
  const { roster } = useLiveRegistry()
  const project = projectSource(report)
  const routine = routineSource(report)
  const trouble = troubleWords(routine)
  const { title, body } = newsText(report)
  const duty = report.duty && (agent?.duties?.find((one) => one.id === report.duty)?.title || humanizeId(report.duty))
  // 보고자의 힌트는 자유 글이다 - 로스터의 에이전트 id 와 맞을 때만 이름으로 바꾼다
  const hintName = (hint) => (roster || []).some((one) => one?.id === hint) ? agentNameOf(roster, hint) : hint
  return (
    <article className="space-y-5" data-testid="report-detail">
      <header className="flex min-w-0 items-center gap-2.5">
        <ReportFace report={report} agent={agent} size={28} />
        <h2 className="truncate text-base font-medium text-ink" data-testid="report-sender">{senderName(report)}</h2>
        <span className="min-w-0 truncate text-sm text-dim" data-testid="report-about">{project?.project || duty}</span>
        <time className="ml-auto shrink-0 text-xs tabular-nums text-dim" dateTime={report.received_at} title={fullWhen(report.received_at)}>{fmtWhen(report.received_at)}</time>
      </header>
      {trouble ? <Notice tone="err" title={trouble} testId="report-trouble" /> : <>
        {title && <h3 className="text-lg font-medium text-ink break-words" data-testid="report-title">{title}</h3>}
        {body && <ReportText>{body}</ReportText>}
      </>}
      {project && <ProjectReport source={project} />}
      {!!report.links?.length && <section><h3 className="text-sm font-medium text-ink mb-2">Links</h3>
        <ul className="space-y-1">{report.links.map((link, i) => <li key={i}>
          <a className="text-sm text-blue underline break-all" href={link.url} target="_blank" rel="noopener noreferrer">{link.title || link.url}</a>
        </li>)}</ul></section>}
      <ReportActions report={report} onOpenRun={onOpenRun} />
      {routine?.team_id && <RoutineProposals routineId={routine.routine_id} routineName={routine.routine} runId={routine.run_id} />}
      {!!report.suggested_tasks?.length && <section className="space-y-2"><h3 className="text-sm font-medium text-ink">Suggested tasks</h3>
        {agent?.runtime_agent && <p className="text-xs text-mut" data-testid="report-runs-on">Runs on {agentNameOf(roster, agent.runtime_agent)} · tasks can't be delegated back to it</p>}
        {report.suggested_tasks.map((suggestion, i) => <div key={i} className="card p-3 space-y-2" data-testid="report-suggestion">
          <div className="text-sm text-ink whitespace-pre-wrap break-words">{suggestion.task}</div>
          {suggestion.agent_hint && <p className="text-xs text-mut">Suggested agent: {hintName(suggestion.agent_hint)}</p>}
          <Button size="sm" onClick={() => onPreview(i + 1)}>Delegate…</Button>
        </div>)}</section>}
      {!!tasks.length && <section className="space-y-2"><h3 className="text-sm font-medium text-ink">Delegated tasks</h3>
        {tasks.map((task) => <div key={task.id} className="card p-3 text-sm space-y-1" data-testid="delegated-task">
          <div className="text-ink break-words">{task.brief?.task || 'Delegated task'}</div>
          <div className="text-mut">{taskStatusWord(task) || 'Unavailable'}</div>
          {isCostWaiting(task) && <div className="text-warn" data-testid="delegated-task-cost-wait">Waiting for your cost approval</div>}
          {!!task.runs?.length && <Button size="sm" onClick={() => onOpenRun(task.runs.at(-1).run_id)}>Open run</Button>}
        </div>)}</section>}
      <ReportExecutionDisclosure report={report} />
      {!routine && report.source?.kind !== 'engine' && <Notes report={report} write={write} onChanged={onChanged} />}
      <EarlierReports report={report} onOpen={onOpenReport} />
    </article>
  )
}
