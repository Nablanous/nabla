// 일 하나의 상세(D590) - Tasks 목록 · Team 상세 › Tasks · Inbox 의 카드가 같은 ref 로 이것을 연다(같은 부품 · 같은 API `GET /api/task-board/{ref}` - 같은 상세 · 같은 최신 상태).
// 칸: 머리(상태 · 맡은 쪽 · 프로젝트 · 폴더 · 맡긴 쪽 · 시각) · Needs you(무엇을 기다리는지와 결정하는 자리로 가는 단추) · 실패의 한 줄과 Retry ·
// Steps(노드마다) · Code((a) 에이전트마다의 작업 / (b) 통합 · 검증) · Result · Run history. 도는 일은 3초마다 다시 읽는다.
// Retry 는 사람이 돌린 run 사슬과 위임 Task(TB5, D627 - `POST /api/task-board/{ref}/retry`, 같은 Task 의 기록 끝에 `retry`)에 선다. run 사슬은 - 이미 있는 재개(`POST /api/runs/{run_id}/resume`, D19 - 끝난 노드는 건너뛰고 비용 문을 지난다)를 부르고, 새 run 은 서버가
// `resumed_from` 으로 같은 일의 기록 끝에 붙인다. 승인 단추는 여기 없다 - 결정은 지금 자리(Inbox · 팀 상세 · Chat)에서 한다.
// Hand off 는 위임 Task 의 담당 인계(D609 - `POST /api/task-board/{ref}/assignee`)다. 그 연결이 허락한 다른 에이전트를 고르면 같은 일을 실은 새 자식 Task 가 서고,
// 그 시작은 Inbox 에서 주인의 승인을 기다린다(시작 승인이 사람의 문이라 라우트에 따로 가드를 걸지 않았다).
// 엔진 스레드에서 도는 위임 Task(D651 3단계)는 run.json 이 없다 - `Open run` 대신 `Open in Chat`(머리 · 기록의 줄 · 결과)이 그 스레드를 Chat 탭에서 열고(`openTaskThread`),
// 사실 칸의 `Runs in` 이 실행 자리와 까닭 한 줄을 말한다(엔진이 돌리지 못해 Nabla 에서 도는 일도). 재시도는 같은 지시를 같은 스레드에 다시 보낸다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { humanizeId, relTime } from '../../lib/format.js'
import { CLOSED_REASON, permissionWord, serviceName } from '../../lib/inboxCopy.js'
import { plainErrorLine } from '../../lib/plainText.js'
import { HISTORY_WORD, MEMBER_WAITING_WORD, WAITING_WORD, assigneeLine, faceInput, requesterLine, runnerLine, scopeName, statusTone, statusWord, stepWord,
  waitingGo } from '../../lib/taskBoard.js'
import { refreshTaskBoard } from '../../lib/taskBoardStore.js'
import { sessionFace } from '../../lib/sessionFace.js'
import { stateTone } from '../../lib/statusStyle.js'
import ActivityIndicator from '../ActivityIndicator.jsx'
import Markdown from '../Markdown.jsx'
import SessionFace from '../SessionFace.jsx'
import ErrorLine from '../ErrorLine.jsx'
import StateWord from '../StateWord.jsx'
import { IconArrowLeft } from '../icons.jsx'
import ErrorState from '../ui/ErrorState.jsx'
import { canOpenThread, openTaskThread } from './openTaskThread.js'

const LIVE_MS = 3000
const LIVE = new Set(['running', 'waiting'])
// 담당 인계(D609)를 받는 일 - 서버(`tasks.TaskService.hand_off`)는 사슬의 지금 Task 가 시작 승인을 기다리거나 끝났을 때만 받는다. 도는 run · 사람을 기다리는 run ·
// 거절 · 철회된 일 · 팀 실행 요청에는 단추를 세우지 않는다. 판정의 정본은 서버이고 여기는 단추를 세울지만 정한다
const HANDOFF_STATUS = new Set(['not_started', 'done', 'failed', 'stopped'])
const HANDOFF_WAITING = new Set(['approval', 'cost_approval'])

function canHandOff(doc) {
  if (doc?.source !== 'delegated' || typeof doc.task?.connection !== 'string' || !doc.task.connection || doc.task.source === 'run_request') return false
  return HANDOFF_STATUS.has(doc.status) || (doc.status === 'waiting' && HANDOFF_WAITING.has(doc.waiting_on))
}

function Section({ title, children, testId }) {
  return (
    <section data-testid={testId} className="space-y-2">
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      {children}
    </section>
  )
}

function Facts({ doc }) {
  const task = doc.task || null
  const service = task?.service ? serviceName(task.service) : ''
  const runner = runnerLine(task?.runner)
  const rows = [
    ['Assignee', assigneeLine(doc)],
    ...(doc.scope ? [['Scope', scopeName(doc)]] : []),
    ...(doc.project?.name ? [['Project', doc.project.name]] : []),
    ...(doc.folder?.name ? [['Folder', doc.folder.name]] : []),
    ['Requested', `${requesterLine(doc)}${service && doc.requester?.kind === 'connection' ? ` · ${service}` : ''}`],
    ...(task?.conversation_ref ? [['Source', task.conversation_ref]] : []),
    ...(task?.permission ? [['Permission', permissionWord(task.permission)]] : []),
    ...(runner ? [['Runs in', <span key="runner" data-testid="task-detail-runner" data-runner={runner.kind}>{runner.kind === 'engine' ? 'Chat' : 'Nabla'}
      <span className="block text-xs text-mut" data-testid="task-detail-runner-reason">{runner.reason}</span></span>]] : []),
    ...(task?.source === 'run_request' && task.share_result != null
      ? [['Result summary', task.share_result ? 'Shared with the agent when the run ends' : 'Not shared with the agent']] : []),
    ...(doc.started_at ? [['Started', relTime(doc.started_at)]] : []),
    ...(doc.updated_at ? [['Updated', relTime(doc.updated_at)]] : []),
  ]
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm" data-testid="task-detail-facts">
      {rows.map(([label, value]) => (
        <div key={label} className="contents"><dt className="text-mut">{label}</dt><dd className="min-w-0 break-words text-ink">{value}</dd></div>
      ))}
    </dl>
  )
}

// `failure` 는 상세의 맨 위가 이미 말한 까닭이다 - 그 단계의 줄에서 되풀이하지 않는다
function Steps({ steps, member = false, failure = '' }) {
  return (
    <ul className="card divide-y divide-line" data-testid="task-steps">
      {steps.map((step) => (
        <li key={step.node} data-testid="task-step" data-node={step.node} data-status={step.status} className="px-3 py-2">
          <div className="flex min-w-0 items-center gap-2 text-sm">
            <span className="min-w-0 truncate font-medium text-ink">{step.role || humanizeId(step.node)}</span>
            {step.agent?.name && <span className="shrink-0 text-xs text-mut">{step.agent.name}</span>}
            <span className="flex-1" />
            <StateWord tone={stateTone(step.status)} className="shrink-0">{stepWord(step.status, { member })}{step.earlier ? ' in an earlier run' : ''}{step.iterations > 1 ? ` · ${step.iterations} rounds` : ''}</StateWord>
          </div>
          {step.waiting && <p className="mt-1 text-xs text-warn">{WAITING_WORD[step.waiting] || (member ? MEMBER_WAITING_WORD : 'Waiting for you')}</p>}
          {step.error && step.error !== failure && <ErrorState className="mt-1" title={step.error} testId="task-step-error" />}
          {step.output && (
            <details className="mt-1 text-xs">
              <summary className="cursor-pointer select-none text-mut hover:text-ink">Output</summary>
              <div className="mt-1 whitespace-pre-wrap break-words text-ink">{step.output}{step.output_truncated ? '…' : ''}</div>
            </details>
          )}
        </li>
      ))}
    </ul>
  )
}

// Retry 가 하는 일 - 단추의 툴팁이다(D736 - 실패 화면에는 한 줄과 다음 동작만 보인다)
const retryHint = (retry) => (retry.thread_id
  ? 'Retry sends the same instruction again in the same Chat conversation.'
  : `Retry picks up from the failed step. Finished steps are not run again.${retry.via === 'task' ? ' The new run is added to this task, and the agent that asked sees it.' : ''}`)

function Code({ code }) {
  const checks = code.integration || {}
  const lines = []
  if (checks.verdict) lines.push(`Checker verdict: ${checks.verdict}`)
  for (const u of checks.unresolved || []) lines.push(`Unresolved check${u.checker ? ` (${humanizeId(u.checker)})` : ''}${u.reason ? `: ${plainErrorLine(u.reason)}` : ''}`)
  if (checks.verification_failed) lines.push('The checks did not pass')
  if ((checks.deadlocked || []).length) lines.push(`Never ran: ${checks.deadlocked.map(humanizeId).join(', ')}`)
  if (checks.merge) lines.push(`Merge: ${checks.merge.state || 'recorded'}${(checks.merge.conflicts || []).length ? ` — conflicts in ${checks.merge.conflicts.join(', ')}` : ''}`)
  if (checks.tests) lines.push(`Tests: ${checks.tests.state || 'recorded'}${(checks.tests.failed || []).length ? ` — failed ${checks.tests.failed.join(', ')}` : ''}`)
  return (
    <div className="grid gap-3 md:grid-cols-2" data-testid="task-code">
      <div className="card p-3" data-testid="task-code-agents">
        <h4 className="group-label mb-1.5">Per-agent work</h4>
        {(code.per_agent || []).length ? (
          <ul className="space-y-1 text-sm">
            {code.per_agent.map((row) => (
              <li key={row.node} className="min-w-0">
                <span className="text-ink">{row.role || humanizeId(row.node)}</span>
                <span className={stateTone(row.status) === 'err' ? 'text-err' : 'text-mut'}> · {stepWord(row.status)}{row.folder ? ` in ${row.folder}` : ''}</span>
                {row.fallback && <p className="text-xs text-warn">Worked in the shared folder: {plainErrorLine(row.fallback)}</p>}
              </li>
            ))}
          </ul>
        ) : <p className="text-sm text-mut">No agent worked in its own worktree.</p>}
      </div>
      <div className="card p-3" data-testid="task-code-integration">
        <h4 className="group-label mb-1.5">Integration and checks</h4>
        {lines.length ? <ul className="list-disc space-y-1 pl-4 text-sm text-ink">{lines.map((l) => <li key={l} className="break-words">{l}</li>)}</ul>
          : <p className="text-sm text-mut">No checks recorded.</p>}
      </div>
    </div>
  )
}

// 멤버의 상세(`member`, D601)는 서버가 걷은 칸만 온다 - 결과는 있음 · 확인 · 파일 수(`artifact_count`)뿐이고 글 · 파일 이름 · run 기록 · 다시 돌리기 · 이동 길이 없다.
// 그래서 결과는 그 사실만 말하고(내용은 PC 주인의 것이다), Run history 는 그리지 않는다. 단추는 부르는 쪽이 넘기지 않는다
function MemberResult({ result }) {
  const files = Number(result.artifact_count) || 0
  return (
    <Section title="Result" testId="task-result">
      <div className="card p-3 space-y-1 text-sm" data-testid="task-member-result">
        <p className="text-ink">Only this Nabla's owner can open the result</p>
        {files > 0 && <p className="text-xs text-mut" data-testid="task-member-result-files">{files === 1 ? '1 file' : `${files} files`}</p>}
        {result.verified === false && <p className="text-xs text-mut">Not independently verified</p>}
      </div>
    </Section>
  )
}

// 담당 인계(D609) - 단추를 누르면 그 Task 의 연결 문서(`GET /api/connections/{id}`)가 허락한 에이전트(`allow.agents`)에서 지금 담당을 뺀 목록을 보인다(서버의
// 범위 판정 `tasks.check_scope` 와 같은 칸). 고른 에이전트와 본 줄의 revision(CAS)을 보내고, 낡은 줄(409)이면 서버의 문장을 그대로 보이고 다시 읽는다.
// 넘긴 뒤에는 새 자식 Task 가 Inbox 에서 주인의 시작 승인(종량이면 비용 승인)을 기다린다는 것을 한 줄로 말한다. 그 뒤 상세는 같은 줄의 새 담당을 보인다
function HandOff({ doc, available, agentOf, reload }) {
  const [open, setOpen] = useState(false)
  const [agents, setAgents] = useState(null)
  const [choice, setChoice] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const [done, setDone] = useState('')
  const seq = useRef(0)
  const nameOf = (id) => agentOf?.(id)?.name || id
  const current = doc.assignee?.kind === 'agent' ? doc.assignee.id : null
  const start = async () => {
    const my = ++seq.current
    setOpen(true); setAgents(null); setChoice(''); setProblem(null); setDone('')
    try {
      const conn = await api.connection(doc.task.connection)
      if (my !== seq.current) return
      const allowed = Array.isArray(conn?.allow?.agents) ? conn.allow.agents : []
      const ids = [...new Set(allowed.filter((id) => typeof id === 'string' && id && id !== current))]
      setAgents(ids); setChoice(ids[0] || '')
    } catch (e) {
      if (my !== seq.current) return
      setAgents([]); setProblem(errorText(e, { doing: 'read who can take this task' }))
    }
  }
  const cancel = () => { seq.current += 1; setOpen(false); setProblem(null) }
  const send = async () => {
    if (!choice || busy) return
    setBusy(true); setProblem(null)
    try {
      const out = await api.handOffTask(doc.ref, choice, doc.revision)
      const approval = out?.status === 'needs_cost_approval' ? 'cost approval' : 'approval'
      setDone(`Handed off to ${nameOf(choice)}. The new task waits for your ${approval} in Inbox before it starts.`)
      setOpen(false)
      await reload()
      refreshTaskBoard()
    } catch (e) {
      setProblem(errorText(e, { doing: 'hand off the task' }))
      if (e?.status === 409) reload()
    }
    finally { setBusy(false) }
  }
  if (!available && !done && !problem) return null
  return (
    <div className="space-y-2" data-testid="task-handoff">
      {available && !open && (
        <button type="button" className="btn-secondary" data-testid="task-handoff-button" onClick={start}>Hand off</button>
      )}
      {available && open && (
        <div className="card flex flex-wrap items-center gap-2 p-3" data-testid="task-handoff-picker">
          {agents === null && <ActivityIndicator label="Reading who can take this task" live className="text-sm text-mut" />}
          {agents?.length > 0 && (
            <>
              <label className="flex items-center gap-2 text-sm text-mut">
                Hand off to
                <select className="input w-56" value={choice} disabled={busy} data-testid="task-handoff-agent" onChange={(e) => setChoice(e.target.value)}>
                  {agents.map((id) => <option key={id} value={id}>{nameOf(id)}</option>)}
                </select>
              </label>
              <button type="button" className="btn-primary btn-sm" data-testid="task-handoff-confirm" disabled={busy || !choice} aria-busy={busy} onClick={send}>
                {busy ? 'Handing off…' : 'Hand off'}
              </button>
            </>
          )}
          {agents?.length === 0 && !problem && (
            <p className="text-sm text-mut" data-testid="task-handoff-none">No other agent is allowed on this task's connection.</p>
          )}
          {agents !== null && <button type="button" className="btn-ghost btn-sm" data-testid="task-handoff-cancel" disabled={busy} onClick={cancel}>Cancel</button>}
        </div>
      )}
      {problem && <ErrorLine text={problem.line} raw={problem.detail} textTestId="task-handoff-error" />}
      {done && <p role="status" className="text-sm text-mut" data-testid="task-handoff-done">{done}</p>}
    </div>
  )
}

export default function TaskDetail({ taskRef, onBack, onOpenRun = null, onOpenChat = null, onOpenTeam = null, onOpenInbox = null, agentOf = null, teamOf = null, member = false }) {
  const [doc, setDoc] = useState(null)
  const [problem, setProblem] = useState(null)
  const [retrying, setRetrying] = useState(false)
  const [retryProblem, setRetryProblem] = useState(null)
  const seq = useRef(0)
  const load = useCallback(() => {
    const my = ++seq.current
    return api.taskBoardItem(taskRef).then((d) => { if (my === seq.current) { setDoc(d); setProblem(null) } })
      .catch((e) => { if (my === seq.current) setProblem(errorText(e, { doing: 'open the task' })) })
  }, [taskRef])
  useEffect(() => { setDoc(null); setProblem(null); setRetryProblem(null); load(); return () => { seq.current += 1 } }, [load])
  const live = !!doc && LIVE.has(doc.status)
  useEffect(() => {
    if (!live) return undefined
    const t = setInterval(() => { if (document.visibilityState !== 'hidden') load() }, LIVE_MS)
    return () => clearInterval(t)
  }, [live, load])
  // 위임 Task(`retry.via === 'task'`, TB5 · D627)는 같은 Task 에 붙는 재시도 길이고 본 줄의 revision 을 CAS 로 싣는다(D609 - 그사이 줄이 바뀌었으면 409 로 다시 읽는다).
  // 사람이 돌린 run 사슬은 지금처럼 재개(D19)다
  const retry = async () => {
    if (!(doc?.retry?.run_id || doc?.retry?.via === 'task') || retrying) return
    setRetrying(true); setRetryProblem(null)
    try {
      if (doc.retry.via === 'task') await api.retryTask(doc.ref, doc.revision)
      else await api.resumeRun(doc.retry.run_id)
      await load()
      refreshTaskBoard()
    } catch (e) {
      setRetryProblem(errorText(e, { doing: 'retry the task' }))
      if (e?.status === 409) load()
    }
    finally { setRetrying(false) }
  }
  // Needs you 의 단추 - 이름과 누름을 한 판정(`waitingGo`)이 이 화면이 가진 여는 길로 정한다. Tasks 탭은 대화를 여는 길을 주지 않으므로(D654) 대화의 기다림은 Inbox 다
  const openers = { inbox: onOpenInbox, team: onOpenTeam, chat: onOpenChat, run: onOpenRun }
  const waitingTarget = waitingGo(doc, openers)
  const goWaiting = () => { if (waitingTarget) openers[waitingTarget.open](...waitingTarget.args) }
  return (
    <div className="h-full flex flex-col" data-testid="task-detail" data-ref={taskRef}>
      <header className="h-11 shrink-0 px-5 flex items-center gap-2">
        <button type="button" className="btn-ghost btn-sm -ml-2" onClick={onBack} data-testid="task-detail-back">
          <IconArrowLeft size={14} />All tasks
        </button>
      </header>
      <div className="flex-1 min-h-0 overflow-y-auto px-5 pb-8">
        {problem && <ErrorLine text={problem.line} raw={problem.detail} onRetry={load} textTestId="task-detail-error" />}
        {!doc && !problem && <ActivityIndicator label="Loading the task" live className="text-sm text-mut" />}
        {doc && (
          <div className="canvas-column pt-2">
            <div className="space-y-3">
              <div className="flex min-w-0 items-start gap-3">
                <SessionFace face={sessionFace(faceInput(doc), { agentOf, teamOf })} size={32} />
                <div className="min-w-0 flex-1">
                  <h2 className="break-words text-base font-medium text-ink" data-testid="task-detail-title">{doc.title}</h2>
                  <StateWord tone={statusTone(doc.status)} data-testid="task-detail-status">{statusWord(doc, { member })}</StateWord>
                </div>
                {doc.links?.team_id && onOpenTeam && (
                  <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => onOpenTeam(doc.links.team_id)}>Open team</button>
                )}
                {doc.links?.chat_id && onOpenChat && (
                  <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => onOpenChat(doc.links.chat_id)}>Open chat</button>
                )}
                {!member && doc.links?.thread_id && canOpenThread() && (
                  <button type="button" className="btn-secondary btn-sm shrink-0" data-testid="task-open-in-chat" data-thread-id={doc.links.thread_id}
                    onClick={() => openTaskThread(doc.links.thread_id)}>Open in Chat</button>
                )}
              </div>
              <Facts doc={doc} />
            </div>
            {doc.waiting && (
              <Section title="Needs you" testId="task-needs-you">
                <div className="card p-3 space-y-2">
                  <p className="text-sm text-ink" data-testid="task-needs-you-summary">{doc.waiting.summary}</p>
                  {(doc.waiting.nodes || []).map((n) => (
                    <p key={n.node} className="text-sm text-mut">{n.role || humanizeId(n.node)}: {WAITING_WORD[n.on] || 'Review'}</p>
                  ))}
                  {(doc.waiting.actions || []).map((a, i) => (
                    <p key={i} className="break-words text-sm text-mut" data-testid="task-needs-you-action">{a.tool || 'Action'}{a.summary ? `: ${a.summary}` : ''}</p>
                  ))}
                  {doc.waiting.conditions && (
                    <p className="text-xs text-dim">{Object.entries(doc.waiting.conditions).filter(([, v]) => v).map(([k, v]) => `${k}: ${typeof v === 'object' ? (v.name || v.id || '') : v}`).join(' · ')}</p>
                  )}
                  {waitingTarget && (
                    <button type="button" className="btn-primary btn-sm" data-testid="task-needs-you-go" onClick={goWaiting}>{waitingTarget.label}</button>
                  )}
                </div>
              </Section>
            )}
            {doc.status === 'failed' && doc.failure && <ErrorState title={doc.failure} testId="task-failure" />}
            {doc.task?.start_error && <ErrorState title="Couldn't start" detail={doc.task.start_error} testId="task-start-error" />}
            {(doc.retry?.available || doc.retry?.reason) && (
              <div className="space-y-2" data-testid="task-retry">
                {doc.retry.available ? (
                  <button type="button" className="btn-secondary" data-testid="task-retry-button" title={retryHint(doc.retry)} disabled={retrying} aria-busy={retrying} onClick={retry}>
                    {retrying ? 'Retrying…' : 'Retry'}
                  </button>
                ) : <p className="text-sm text-mut" data-testid="task-retry-reason">{doc.retry.reason}</p>}
                {retryProblem && <ErrorLine text={retryProblem.line} raw={retryProblem.detail} textTestId="task-retry-error" />}
              </div>
            )}
            {doc.status === 'withdrawn' && CLOSED_REASON[doc.task?.approval?.reason] && (
              <p role="status" className="text-sm text-mut" data-testid="task-closed-reason">{[CLOSED_REASON[doc.task.approval.reason], doc.task.approval.detail].filter(Boolean).join(' ')}</p>
            )}
            {(doc.kind === 'team' || (doc.steps || []).length > 1) && (doc.steps || []).length > 0 && (
              <Section title="Steps" testId="task-steps-section"><Steps steps={doc.steps} member={member} failure={doc.failure} /></Section>
            )}
            {doc.code && <Section title="Code" testId="task-code-section"><Code code={doc.code} /></Section>}
            {member && doc.result?.available && <MemberResult result={doc.result} />}
            {!member && doc.result?.available && (
              <Section title="Result" testId="task-result">
                <div className="card max-h-80 overflow-y-auto p-3 text-sm" data-testid="task-result-body">
                  {doc.result.verified === false && <p className="mb-1 text-xs text-mut">Not independently verified</p>}
                  {doc.result.text ? <Markdown skipHtml>{doc.result.text}</Markdown> : <span className="text-mut">No text result.</span>}
                </div>
                {doc.result.artifacts?.length > 0 && <p className="text-xs text-mut">Files: {doc.result.artifacts.join(', ')}</p>}
                <div className="flex gap-2">
                  {doc.result.run_id && onOpenRun && <button type="button" className="btn-secondary btn-sm" onClick={() => onOpenRun(doc.result.run_id)}>Open in Runs</button>}
                  {doc.result.thread_id && canOpenThread() && <button type="button" className="btn-secondary btn-sm" data-testid="task-result-open-in-chat"
                    onClick={() => openTaskThread(doc.result.thread_id)}>Open in Chat</button>}
                  {doc.result.chat_id && onOpenChat && <button type="button" className="btn-secondary btn-sm" onClick={() => onOpenChat(doc.result.chat_id)}>Open chat</button>}
                </div>
              </Section>
            )}
            {!member && <Section title="Run history" testId="task-history">
              {(doc.history || []).length ? (
                <ul className="card divide-y divide-line">
                  {doc.history.map((row, at) => (
                    <li key={row.run_id || `${row.thread_id || 'run'}-${at}`} data-testid="task-history-row" data-run-id={row.run_id || undefined}
                      data-thread-id={row.thread_id || undefined} data-kind={row.kind} className="flex min-w-0 items-center gap-2 px-3 h-10 text-sm">
                      <span className="shrink-0 text-ink">{HISTORY_WORD[row.kind] || 'Run'}</span>
                      <StateWord tone={statusTone(row.status)}>{statusWord({ status: row.status })}</StateWord>
                      {row.at && <span className="min-w-0 truncate text-xs text-dim">{relTime(row.at)}</span>}
                      <span className="flex-1" />
                      {row.thread_id ? (canOpenThread() && <button type="button" className="btn-ghost btn-sm shrink-0" data-testid="task-history-open-in-chat"
                        onClick={() => openTaskThread(row.thread_id)}>Open in Chat</button>)
                        : (onOpenRun && !row.live && <button type="button" className="btn-ghost btn-sm shrink-0" onClick={() => onOpenRun(row.run_id)}>Open run</button>)}
                    </li>
                  ))}
                </ul>
              ) : <p className="text-sm text-mut">No runs yet.</p>}
            </Section>}
            {!member && doc.source === 'delegated' && <HandOff doc={doc} available={canHandOff(doc)} agentOf={agentOf} reload={load} />}
          </div>
        )}
      </div>
    </div>
  )
}
