import { useState } from 'react'
import { api } from '../../api.js'
import { agentNameOf } from '../../lib/chatStatus.js'
import { errorText } from '../../lib/errorText.js'
import { fmtWhen, humanizeId } from '../../lib/format.js'
import { REPORT_STATES, reportStateWord, taskStatusWord } from '../../lib/inboxCopy.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { openProjectRoom, openRoutine } from '../../lib/projectNav.js'
import { projectSource } from '../../lib/projectReport.js'
import { routineSource, troubleWords } from '../../lib/routineReport.js'
import { isCostWaiting } from '../../lib/spend.js'
import Notice from '../Notice.jsx'
import ErrorNote from './ErrorNote.jsx'
import ProjectReport, { ReportText } from './ProjectReport.jsx'
import RoutineReport from './RoutineReport.jsx'

// `write(fn, kind)` - 보고의 쓰기를 차례대로 보내는 사슬(Inbox 가 쥔다, D600 - 자동 읽음과 사람의 쓰기가 서버에 같은 차례로 닿는다). `onChanged(doc, kind)` 의 `kind` 는
// `state`(사람이 상태를 골랐다) · `note` 다. 사슬의 쓰기는 나중에 돌므로 고른 값 · 쓴 글은 누른 순간에 붙잡는다(그사이 제어형 select 가 옛 값으로 돌아간다)
const direct = (fn) => fn()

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

export default function ReportDetail({ report, agent, tasks, onChanged, onPreview, onOpenRun, onOpenReport, write = direct }) {
  const { roster } = useLiveRegistry()
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)       // 오류 한 줄과 원문 `{ line, detail }`
  const change = async (fn, kind, clearNote = false) => {
    setBusy(true); setProblem(null)
    try { onChanged(await write(fn, kind), kind); if (clearNote) setNote('') }
    catch (e) { setProblem(errorText(e, { doing: 'update the report' })) }
    finally { setBusy(false) }
  }
  const duty = agent?.duties?.find((d) => d.id === report.duty)
  const project = projectSource(report)                // 맡은 프로젝트의 보고(D813) - 담당 업무의 자리에 그 프로젝트가 선다
  const routine = routineSource(report)                // Routine 의 소식(D868) - 그 자리에 그 Routine 이 선다. 메모는 읽을 이가 없어 세우지 않는다: 답은 대화에서 한다
  const trouble = troubleWords(routine)
  // 보고자의 힌트는 자유 글이다 - 로스터의 에이전트 id 와 맞을 때만 이름으로 바꾼다
  const hintName = (hint) => (roster || []).some((a) => a?.id === hint) ? agentNameOf(roster, hint) : hint
  return <article className="space-y-5" data-testid="report-detail">
    <header className="space-y-2">
      <h2 className="text-lg font-medium text-ink break-words">{report.title}</h2>
      <p className="text-sm text-mut">{project?.sender.name || routine?.sender || agent?.name || humanizeId(report.personal_agent)} · {routine
        ? <button type="button" className="underline underline-offset-2 hover:text-ink" onClick={() => openRoutine(routine.routine_id)} title="Open routine" data-testid="report-open-routine">{routine.routine}</button>
        : project
        ? <button type="button" className="underline underline-offset-2 hover:text-ink" onClick={() => openProjectRoom(project.project_id)} title="Open project" data-testid="report-open-project">{project.project}</button>
        : duty?.title || (report.duty ? humanizeId(report.duty) : 'No duty')}
        {' · '}{fmtWhen(report.received_at)}</p>
      {agent?.runtime_agent && <p className="text-xs text-mut" data-testid="report-runs-on">Runs on {agentNameOf(roster, agent.runtime_agent)} · tasks can't be delegated back to it</p>}
      <label className="flex items-center gap-2 text-sm text-mut"><span className="shrink-0">Report state</span>
        <select className="input w-auto" value={report.state} disabled={busy} onChange={(e) => { const next = e.target.value; change(() => api.reportState(report.id, next), 'state') }}>
          {REPORT_STATES.map((state) => <option key={state} value={state}>{reportStateWord(state)}</option>)}
        </select></label>
    </header>
    <ErrorNote error={problem} />
    <ReportExecutionDisclosure report={report} />
    {trouble ? <Notice tone="err" title={trouble} testId="report-trouble" /> : <ReportText>{report.body}</ReportText>}
    {project && <ProjectReport source={project} />}
    {!!report.links?.length && <section><h3 className="text-sm font-medium text-ink mb-2">Links</h3>
      <ul className="space-y-1">{report.links.map((link, i) => <li key={i}>
        <a className="text-sm text-blue underline break-all" href={link.url} target="_blank" rel="noopener noreferrer">{link.title || link.url}</a>
      </li>)}</ul></section>}
    {routine && <RoutineReport report={report} onOpenRun={onOpenRun} onOpenReport={onOpenReport} />}
    {!!report.suggested_tasks?.length && <section className="space-y-2"><h3 className="text-sm font-medium text-ink">Suggested tasks</h3>
      {report.suggested_tasks.map((suggestion, i) => <div key={i} className="card p-3 space-y-2" data-testid="report-suggestion">
        <div className="text-sm text-ink whitespace-pre-wrap break-words">{suggestion.task}</div>
        {suggestion.agent_hint && <p className="text-xs text-mut">Suggested agent: {hintName(suggestion.agent_hint)}</p>}
        <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => onPreview(i + 1)}>Delegate…</button>
      </div>)}</section>}
    {!!tasks.length && <section className="space-y-2"><h3 className="text-sm font-medium text-ink">Delegated tasks</h3>
      {tasks.map((task) => <div key={task.id} className="card p-3 text-sm space-y-1" data-testid="delegated-task">
        <div className="text-ink break-words">{task.brief?.task || 'Delegated task'}</div>
        <div className="text-mut">{taskStatusWord(task) || 'Unavailable'}</div>
        {isCostWaiting(task) && <div className="text-warn" data-testid="delegated-task-cost-wait">Waiting for your cost approval</div>}
        {!!task.runs?.length && <button className="btn-secondary btn-sm" onClick={() => onOpenRun(task.runs.at(-1).run_id)}>Open run</button>}
      </div>)}</section>}
    {!routine && <section className="space-y-2"><h3 className="text-sm font-medium text-ink">Notes</h3>
      {(report.notes || []).map((n, i) => <div key={i} className="text-sm text-mut whitespace-pre-wrap break-words">{n.text}</div>)}
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); const text = note.trim(); change(() => api.reportNote(report.id, text), 'note', true) }}>
        <label className="block text-sm text-mut">Add a note<textarea className="input w-full mt-1" rows={3} maxLength={2000}
          value={note} onChange={(e) => setNote(e.target.value)} disabled={busy} /></label>
        <button type="submit" className="btn-secondary btn-sm" disabled={busy || !note.trim()}>Add note</button>
      </form>
    </section>}
  </article>
}
