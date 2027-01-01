// Inbox 에서 답하는 에이전트의 기다림(TB4, D617) - 도는 run 이 사람을 기다리는 자리 하나마다 카드 하나. 사람 노드의 질문(`Question`) · 엣지 게이트의 인계 검토(`Review`)는
// 질문 · 인계 미리보기 · 답 칸 · Approve / Reject 이고, 답은 그 질문의 id(`ask_id`, D575)와 함께 기존 승인 라우트로 가서 그 노드의 출력이 된다(하류 에이전트가 받는다).
// 권한 요청은 기존 `PermissionCard`(Allow · Deny) 그대로다. 같은 기다림의 다른 결정 칸(승인 띠 · 노드 패널)과 보내는 중의 잠금을 나눈다(D574) - 먼저 온 답만
// 받는다. 카드는 다음 활동 읽기에서 기다림이 풀리면 사라지고, 그 뒤의 진행 · 결과는 Tasks 의 상세에서 이어진다(`Open in Tasks`).
// 질문 · 인계는 팀을 쓴 사람과 앞 에이전트의 글이라 글로만 그린다.
// 엔진 줄(D651 3단계 - 설계 §4.8)은 Nabla 가 만든 채팅 엔진 스레드(위임 Task · 터미널 대화)의 기다리는 요청이다. 승인류는 Allow once · Deny 로 바로 답하고(연결이 맡긴 Task 의
// 스레드면 Allow once 는 브라우저 세션만 - 서버가 403 `needs: session` 으로 말하면 로그인 덮개가 열린다), 글 답이 필요한 것과 엔진 화면에서만 답하는 것은 `Open in Chat` 만 낸다.
// 엔진 화면에서 먼저 답했으면 서버가 409 `request_not_pending` 이고 카드는 그렇다고 말한 뒤 다음 읽기에 사라진다. 요청 글(명령 줄 · 파일 경로 · 질문)은 엔진의 글이라 글로만 그린다.
import { useState } from 'react'
import { api } from '../../api.js'
import { askTitle, boardRef, engineAnsweredText, engineAsk, engineCallerLine, engineChoices, engineDoneText, escalationDoneText, escalationSummaryLine } from '../../lib/agentsWaiting.js'
import { errorText } from '../../lib/errorText.js'
import { humanizeId } from '../../lib/format.js'
import { refreshActivity } from '../../lib/liveData.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import { decisionLabel, useNodeDecision, useSendingDecision } from '../../lib/useNodeDecision.js'
import { openInChat } from '../../features/engine-chat/engineStatus.js'
import { useDraft } from '../../features/workspace/drafts.js'
import GateContextNote from '../GateContextNote.jsx'
import { IconCheck } from '../icons.jsx'
import Kbd from '../Kbd.jsx'
import PermissionCard from '../PermissionCard.jsx'
import ErrorNote, { DecisionError } from './ErrorNote.jsx'
import { ApprovalActions, Button } from '../ui/index.js'

function Links({ row, onOpenRun }) {
  const ref = boardRef(row)
  return (
    <div className="flex flex-wrap gap-2">
      {ref && <button type="button" className="btn-ghost btn-sm" onClick={() => openTaskDetail(ref)}>Open in Tasks</button>}
      {row.run_id && onOpenRun && <button type="button" className="btn-ghost btn-sm" onClick={() => onOpenRun(row.run_id)}>Open run</button>}
    </div>
  )
}

function AskCard({ row, onOpenRun }) {
  const ask = row.ask
  const [text, setText] = useDraft(`answer:${ask.ask_id || row.key}`)
  const [sent, setSent] = useState(null)
  const { decide, err } = useNodeDecision(row.run_id)
  const decision = useSendingDecision(row.run_id, row.node)
  const question = row.kind === 'question'
  const send = async (kind) => {
    if (await decide(row.node, kind, text, ask.ask_id)) { setSent(kind); setText(''); refreshActivity() }
  }
  const title = askTitle(row, humanizeId)
  const locked = !!decision || !!sent
  return (
    <div data-testid="agent-waiting-card" data-run-id={row.run_id} data-node={row.node} data-kind={row.kind} className="card card-raised p-4 text-sm space-y-3">
      <div className="flex items-center gap-2 min-w-0">
        <span className="font-medium text-ink truncate" title={title}>{title}</span>
        <span className="ml-auto min-w-0 truncate text-xs text-dim" title={row.name}>{row.name}</span>
      </div>
      {ask.question && <p data-testid="agent-waiting-question" className="text-ink whitespace-pre-wrap break-words">{ask.question}</p>}
      {ask.handoff && (
        <details className="text-xs" data-testid="agent-waiting-handoff">
          <summary className="cursor-pointer select-none text-mut hover:text-ink">What the agent handed over</summary>
          <pre className="mt-1 rounded-lg bg-panel2 px-3 py-2 font-mono whitespace-pre-wrap break-words text-ink">{ask.handoff}</pre>
          <GateContextNote runId={row.run_id} node={row.node} iteration={ask.iteration} shown={ask.handoff.length} total={ask.handoff_chars} className="mt-1" />
        </details>
      )}
      {sent ? <p role="status" data-testid="agent-waiting-sent" className="text-mut">{sent === 'approve' ? 'Sent. The run goes on with your answer.' : 'Rejected. The run decides what happens next.'}</p> : (
        <>
          <label className="block space-y-1">
            <span className="text-xs text-mut">{question ? 'Your answer' : 'Note (optional)'}</span>
            <textarea value={text} onChange={(e) => setText(e.target.value)} disabled={locked} rows={2} data-testid="agent-waiting-answer"
              placeholder={question ? 'The next agent receives this answer' : 'Sent with your decision'} className="input w-full text-sm" />
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn-primary btn-sm" disabled={locked} onClick={() => send('approve')}>{decisionLabel(decision, 'approve')}</button>
            <button type="button" className="btn-secondary btn-sm" disabled={locked} onClick={() => send('reject')}>{decisionLabel(decision, 'reject')}</button>
          </div>
        </>
      )}
      <DecisionError error={err ? errorText(err, { doing: 'send your answer' }) : null} />
      <Links row={row} onOpenRun={onOpenRun} />
    </div>
  )
}

function EscalationCard({ row, onOpenRun }) {
  const ask = row.ask
  const [direction, setDirection] = useDraft(`answer:${ask.ask_id || row.key}`)
  const [redirecting, setRedirecting] = useState(!!direction)
  const [sent, setSent] = useState(null)
  const { decide, err } = useNodeDecision(row.run_id)
  const decision = useSendingDecision(row.run_id, row.node)
  const esc = ask?.escalation || {}
  const issues = Array.isArray(esc.unresolved_issues) ? esc.unresolved_issues : []
  const title = askTitle(row, humanizeId)
  const summary = escalationSummaryLine(esc)
  const locked = !!decision || !!sent
  const sendResume = async () => {
    if (await decide(row.node, 'approve', '', ask.ask_id, 'resume')) { setSent('resume'); refreshActivity() }
  }
  const sendRedirect = async () => {
    const trimmed = direction.trim()
    if (!trimmed) return
    if (await decide(row.node, 'approve', trimmed, ask.ask_id, 'redirect')) { setSent('redirect'); setRedirecting(false); setDirection(''); refreshActivity() }
  }
  const sendStop = async () => {
    if (await decide(row.node, 'reject', '', ask.ask_id, 'stop')) { setSent('stop'); setRedirecting(false); refreshActivity() }
  }
  return (
    <div data-testid="agent-waiting-card" data-run-id={row.run_id} data-node={row.node} data-kind="escalation" className="card card-raised p-4 text-sm space-y-3">
      <div className="flex items-center gap-2 min-w-0">
        <span className="font-medium text-ink truncate" title={title}>{title}</span>
        <span className="ml-auto min-w-0 truncate text-xs text-dim" title={row.name}>{row.name}</span>
      </div>
      <p data-testid="escalation-summary" className="text-xs text-mut">{summary}</p>
      {(esc.last_verdict || esc.last_evaluation) && (
        <div data-testid="escalation-evaluation" className="space-y-1">
          <p className="text-xs text-mut">{esc.last_verdict ? `Last check · ${esc.last_verdict}` : 'Last check'}</p>
          {esc.last_evaluation && <p className="text-ink whitespace-pre-wrap break-words">{esc.last_evaluation}</p>}
        </div>
      )}
      {issues.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs text-mut">Remaining issues</p>
          <ul data-testid="escalation-issues" className="list-disc pl-5 space-y-1 text-ink">
            {issues.map((issue, idx) => <li key={idx} className="break-words">{issue}</li>)}
          </ul>
        </div>
      )}
      {sent ? <p role="status" data-testid="agent-waiting-sent" className="text-mut">{escalationDoneText(sent)}</p> : redirecting ? (
        <div className="space-y-2.5" data-testid="escalation-redirect-form">
          <label className="block space-y-1">
            <span className="text-xs text-mut">New direction</span>
            <textarea value={direction} onChange={(e) => setDirection(e.target.value)} disabled={locked} rows={2} autoFocus
              data-testid="escalation-direction-input" placeholder="Describe the new direction for the next attempt" className="input w-full text-sm" />
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="primary" size="sm" data-testid="escalation-send-direction" disabled={locked || !direction.trim()}
              busy={decision === 'redirect'} onClick={sendRedirect}>Send direction</Button>
            <Button variant="ghost" size="sm" data-testid="escalation-cancel-redirect" disabled={locked}
              onClick={() => setRedirecting(false)}>Cancel</Button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2" data-testid="escalation-actions">
          <Button variant="primary" size="sm" data-testid="escalation-resume" disabled={locked}
            busy={decision === 'resume'} onClick={sendResume}>Resume</Button>
          <Button variant="secondary" size="sm" data-testid="escalation-redirect" disabled={locked}
            onClick={() => setRedirecting(true)}>Change direction</Button>
          <Button variant="danger" size="sm" data-testid="escalation-stop" disabled={locked}
            busy={decision === 'stop'} onClick={sendStop}>Stop</Button>
        </div>
      )}
      <DecisionError error={err ? errorText(err, { doing: 'send your decision' }) : null} />
      <Links row={row} onOpenRun={onOpenRun} />
    </div>
  )
}

function WaitingCard({ row, onOpenRun }) {
  const title = askTitle(row, humanizeId)
  return (
    <div data-testid="agent-waiting-card" data-run-id={row.run_id} data-node={row.node} data-kind="waiting" className="card p-4 text-sm space-y-3">
      <div className="flex items-center gap-2 min-w-0">
        <span className="font-medium text-ink truncate" title={title}>{title}</span>
        <span className="ml-auto min-w-0 truncate text-xs text-dim" title={row.name}>{row.name}</span>
      </div>
      <p className="text-mut">Waiting for your answer</p>
      <Links row={row} onOpenRun={onOpenRun} />
    </div>
  )
}

// 엔진이 명령 줄 · 파일 경로를 싣는 요청은 모노 글이다. 질문 · 도구 입력은 문장이다
const MONO_KINDS = new Set(['command', 'file-read', 'file-change', 'dynamic_tool_call'])
// 엔진 화면에서 먼저 답했거나(409) 그 요청 · 스레드가 없어졌다(404) - 카드는 이미 답했다고 말하고 다음 읽기에 사라진다
const GONE_CODES = new Set(['request_not_pending', 'request_not_found', 'thread_not_found'])

function Choices({ id, questions, sending, onAnswer }) {
  const [picked, setAnswers] = useDraft(`choices:${id}`)
  const answers = picked || {}
  const sendsOnPick = questions.length === 1 && !questions[0].multiSelect
  const pick = ({ id, multiSelect }, value) => {
    if (sending) return
    const had = answers[id] || []
    const next = { ...answers, [id]: !multiSelect ? value : had.includes(value) ? had.filter((v) => v !== value) : [...had, value] }
    if (sendsOnPick) onAnswer(next)
    else setAnswers(next)
  }
  let count = 0
  return (
    <>
      {questions.map((question) => (
        <div key={question.id} role="group" aria-label={question.question} className="space-y-1">
          <p data-testid="engine-request-question" className="max-h-48 overflow-auto text-ink whitespace-pre-wrap break-words">{question.question}</p>
          <div className="rounded-lg bg-panel2 p-1">
            {engineChoices(question).map(({ value, label, note, recommended }) => {
              count += 1
              const key = count < 10 ? count : undefined
              const on = [(sending || answers)[question.id]].flat().includes(value)
              const tag = sendsOnPick && on ? 'Sending…' : recommended && 'Recommended'
              return (
                <button key={value} type="button" data-testid="engine-request-choice" className="menu-item" aria-disabled={!!sending} aria-pressed={on}
                  aria-keyshortcuts={key} onClick={() => pick(question, value)}>
                  {on ? <IconCheck size={14} className="shrink-0 text-ink" />
                    : <span className={`shrink-0 border border-dim ${question.multiSelect ? 'size-3.5 rounded-sm' : 'size-3.5 rounded-full'}`} />}
                  <span className="min-w-0 flex-1 break-words">
                    {label} {tag && <span className="text-xs text-dim">{tag}</span>}
                    {note && <span className="block text-xs text-dim">{note}</span>}
                  </span>
                  {key && <Kbd className="invisible group-focus-within:visible max-sm:hidden" aria-hidden="true">{key}</Kbd>}
                </button>
              )
            })}
          </div>
        </div>
      ))}
      {!sendsOnPick && <button type="button" data-testid="engine-request-send" className="btn-primary btn-sm"
        disabled={!!sending || !questions.every(({ id }) => [answers[id] ?? []].flat().length)} onClick={() => onAnswer(answers)}>{sending ? 'Sending…' : 'Send'}</button>}
    </>
  )
}

const onScreen = (el) => {
  const { left, right, top, bottom } = el.getBoundingClientRect()
  return [top + 1, bottom - 1].every((y) => el.contains(document.elementFromPoint((left + right) / 2, y)))
}
const pickByNumber = (e) => {
  if (!/^[1-9]$/.test(e.key) || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return
  const choice = e.currentTarget.querySelector(`[aria-keyshortcuts="${e.key}"]`)
  if (choice && onScreen(choice)) choice.click()
}

function EngineCard({ row }) {
  const engine = row.engine
  const [sending, setSending] = useState(null)
  const [done, setDone] = useState('')
  const [err, setErr] = useState(null)
  const send = async (answer, text) => {
    if (sending || done) return
    setSending(answer)
    setErr(null)
    try {
      await api.engine.answerRequest(engine.threadId, engine.requestId, answer)
      setDone(text)
    } catch (e) {
      if (GONE_CODES.has(e?.code)) setDone(engineDoneText('gone'))
      else setErr(e)
    } finally {
      setSending(null)
    }
  }
  const decide = (decision) => ({ disabled: !!sending, busy: sending?.decision === decision, onClick: () => send({ decision }, engineDoneText(decision)) })
  const choosing = !done && engine.questions.length > 0
  const { title, detail } = engineAsk(engine)
  const caller = engineCallerLine(engine)
  const ref = boardRef(row)
  const approving = !done && !choosing && engine.answer === 'approve'
  const links = (
    <div className={`flex flex-wrap gap-2${approving ? ' ml-auto' : ''}`}>
      <button type="button" className="btn-ghost btn-sm" onClick={() => openInChat(engine.threadId)}>Open in Chat</button>
      {ref && <button type="button" className="btn-ghost btn-sm" onClick={() => openTaskDetail(ref)}>Open in Tasks</button>}
    </div>
  )
  return (
    <div data-testid="engine-request-card" data-thread={engine.threadId} data-request={engine.requestId} data-answer={engine.answer}
      tabIndex={-1} onKeyDown={pickByNumber} className="group card card-raised p-4 text-sm space-y-3 outline-none!">
      <div className="flex items-center gap-2 min-w-0">
        <span className="font-medium text-ink truncate" title={title} data-testid="engine-request-title">{title}</span>
        <span className="ml-auto min-w-0 truncate text-xs text-dim" title={row.name}>{row.name}</span>
      </div>
      <p data-testid="engine-request-caller" className="text-xs text-mut truncate" title={caller}>{caller}</p>
      {detail && !choosing && (MONO_KINDS.has(engine.kind)
        ? <pre data-testid="engine-request-detail" className="max-h-48 overflow-auto rounded-lg bg-panel2 px-3 py-2 font-mono text-xs whitespace-pre-wrap break-words text-ink">{detail}</pre>
        : <p data-testid="engine-request-detail" className="max-h-48 overflow-auto text-ink whitespace-pre-wrap break-words">{detail}</p>)}
      {done ? <p role="status" data-testid="engine-request-done" className="text-mut">{done}</p>
        : choosing ? (
          <Choices id={row.key} questions={engine.questions} sending={sending?.answers}
            onAnswer={(answers) => send({ answers }, engineAnsweredText(engine.questions, answers))} />
        ) : approving ? (
          <ApprovalActions size="sm" approve={{ label: 'Allow once', testId: 'engine-request-approve', ...decide('accept') }}
            reject={{ label: 'Deny', testId: 'engine-request-decline', ...decide('decline') }}>{links}</ApprovalActions>
        ) : engine.undelivered ? <ErrorNote error={{ line: 'Your answer may not have reached the agent.' }} testId="engine-request-error" />
          : <p data-testid="engine-request-note" className="text-mut">Answer this in Chat.</p>}
      <DecisionError error={err ? errorText(err, { doing: 'send your answer' }) : null} testId="engine-request-error" />
      {!approving && links}
    </div>
  )
}

/** `rows` 는 `agentsWaiting.waitingRows(...)` 의 줄 · `onOpenRun(run_id)` 은 Runs 를 연다 · `engineError` 는 기다리는 엔진 요청을 읽지 못한 까닭(없으면 null) */
export default function AgentsWaiting({ rows, onOpenRun, engineError = null }) {
  if (!rows.length && !engineError) return null
  return (
    <section aria-label="Agents waiting for you" data-testid="inbox-agents-waiting" className="space-y-2">
      <ErrorNote error={engineError ? errorText(engineError, { doing: 'load chat requests' }) : null} testId="engine-requests-error" />
      <div className="space-y-3">
        {rows.map((row) => row.kind === 'permission'
          ? <PermissionCard key={row.key} approval={row.approval} />
          : row.kind === 'engine'
            ? <EngineCard key={`${row.key}:${row.engine.undelivered}`} row={row} />
            : row.kind === 'escalation'
              ? <EscalationCard key={row.key} row={row} onOpenRun={onOpenRun} />
              : row.kind === 'waiting'
                ? <WaitingCard key={row.key} row={row} onOpenRun={onOpenRun} />
                : <AskCard key={row.key} row={row} onOpenRun={onOpenRun} />)}
      </div>
    </section>
  )
}
