// 시작 승인 - 바깥(봇 · ChatGPT · Claude 의 Nabla MCP)에서 시작한 코딩 일과 personal 봇의 팀 실행 요청은 사람이 "이 설정으로 시작할까요?" 에 Approve 를 눌러야만 돈다.
// Reject 는 취소다. 결정 한 벌(`useStartDecision`)과 본문(`StartDecisionBody`)을 앱 어디서나 뜨는 승인 창(components/app/StartApprovalWindow.jsx)과
// Inbox 의 `Tasks to approve` 카드가 같이 쓴다 - 둘이 같은 조건을 같은 말로 보이고 같은 때에 승인을 켠다.
//
// Approve 가 켜지는 때: 상세를 지금 읽었고(`useTaskDetail` 의 `current`) 그 상세의 `start_view` 를 조건으로 읽었으며, 기한 전이고, 아직 기다리는 중이고, 비용 승인을 기다리지 않고,
// (팀 실행 요청이면) 팀이 요청 뒤에 바뀌지 않았고, 이 Task 가 화면에 선 지 `ARM_MS` 가 지났다. 마지막은 저절로 뜬 창이 사람이 마침 누르던 자리에 서서
// 승인이 눌리는 일을 막는다. Reject 는 안전한 쪽이라 상세를 못 읽어도 열려 있다. 서버가 어차피 같은 판정으로 다시 잰다 - 화면은 낡은 조건으로 승인을 권하지 않을 뿐이다.
// 지시 · 역할 지시 · 노드 이름은 바깥 에이전트가 쓴 글이다 - 글로만 그린다(마크다운 · 링크 · HTML 없음).
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { engineRequester, engineSource, nodeLabel, plainPermissionNote, remoteRequester, serviceName, taskStatusWord } from '../../lib/inboxCopy.js'
import { refreshInbox, useLiveRegistry } from '../../lib/liveData.js'
import { isCostWaiting } from '../../lib/spend.js'
import { isRunRequestTask, startConditions } from '../../lib/startApproval.js'
import { useTaskDetail } from '../../lib/useTaskDetail.js'
import { STALE_LINE, isStale, revisionState, withRevision } from '../../lib/taskRevision.js'
import { runnerLine } from '../../lib/taskBoard.js'
import ErrorNote from './ErrorNote.jsx'
import { TEAM_CHANGED, expiresIn, shareTip } from './RunRequestCard.jsx'
import StartConditions from './StartConditions.jsx'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import ApprovalActions from '../ui/ApprovalActions.jsx'
import CountTitle from '../CountTitle.jsx'

export const START_TITLE = 'Start this task with these settings?'
const ARM_MS = 1000          // 선 뒤 Approve 가 켜지기까지
const TICK_MS = 30_000       // 남은 시간 표시를 다시 그리는 주기
const REASON_CHARS = 2000    // 반려에 붙이는 글 - 서버의 COMMENT_CHARS 와 같다
const TASK_LINES = 4

/** 시작 승인 한 건의 상태와 결정. `active` 가 거짓이면(안 보이는 Inbox) 상세를 읽지 않고 Approve 도 켜지 않는다. */
export function useStartDecision(task, active = true) {
  const { roster, models } = useLiveRegistry()
  const { detail, loadError, current, reload } = useTaskDetail(task.id, task.updated_at, active)
  const [share, setShare] = useState(task.share_result !== false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(null)
  const [sent, setSent] = useState(false)       // 결정이 받아들여졌다 - 목록이 아직 낡았어도 두 번 누르지 못하게 잠근다
  const [error, setError] = useState(null)
  const [armed, setArmed] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const locked = useRef(false)                  // 같은 틱의 두 번째 누름 - 상태(busy)는 다음 그리기에서야 단추를 끈다
  useEffect(() => {
    if (!active) return undefined
    setNow(Date.now())
    const timer = setInterval(() => setNow(Date.now()), TICK_MS)
    return () => clearInterval(timer)
  }, [active])
  useEffect(() => {
    setArmed(false)
    if (!active) return undefined
    const timer = setTimeout(() => setArmed(true), ARM_MS)
    return () => clearTimeout(timer)
  }, [active, task.id])

  const runRequest = isRunRequestTask(task)
  const runView = detail?.run_request_view || null
  const remote = remoteRequester(detail) || remoteRequester(task)
  const fromEngine = remote || engineRequester(task)
  const engineFrom = remote || engineSource(task)
  const conditions = useMemo(() => {
    const labels = Object.fromEntries((Array.isArray(runView?.nodes) ? runView.nodes : []).map((n) => [n.id, nodeLabel(n)]))
    const read = startConditions(detail?.start_view, { roster, models, labels })
    if (!read) return read
    // 실행 자리(D651 3단계) - 에이전트 하나에게 맡긴 일은 요청 때 정한 자리(Chat 의 엔진 스레드 · Nabla 의 실행기)에서만 돈다. 그 자리도 승인이 붙는 조건이다
    const runner = runnerLine(detail?.start_view?.runner)
    return { ...read, ...(engineFrom ? { requester: engineFrom } : {}), ...(runner ? { runner } : {}) }
  }, [detail, runView, roster, models, engineFrom])
  const merged = { ...task, ...detail }
  const expiry = expiresIn(merged.expires_at, now)
  const closed = !!detail && detail.status !== 'requested'
  const teamChanged = runRequest && runView?.team_changed === true
  const conditionsChanged = detail?.start_view?.changed === true       // 요청 뒤에 조건이 바뀌었다 - 서버가 승인을 거절하니 켜지 않는다(D551)
  const costWait = isCostWaiting(merged)
  const unreadable = !!detail && (!conditions || (runRequest && !runView))
  const decided = busy !== null || sent
  const canApprove = armed && current && !unreadable && !!conditions && !teamChanged && !conditionsChanged && expiry !== 'Expired' && !closed && !decided && !costWait
  // 전권으로 도는 일은 긴 지시를 접지 않는다 - 뒤쪽에 묻힌 지시를 못 본 채 승인하지 않게(handoff 카드의 승인 우회와 같은 규칙)
  const fullAccess = (Array.isArray(detail?.start_view?.nodes) ? detail.start_view.nodes : []).some((n) => n?.permission === 'full')

  // 상세를 아직 한 번도 못 읽었으면(읽는 중) 결정을 잠깐 막는다 - 본 판의 revision 이 없는 결정이 CAS 를 비켜 가지 않게(Codex D609 A 1차 2). 읽기가
  // 실패했으면 Reject 는 열린다(안전한 쪽 - 서버가 어차피 같은 상태 검사를 한다)
  const detailPending = !detail && !loadError
  const decide = async (kind) => {
    if (locked.current || sent || detailPending) return
    if (detail && revisionState(detail) === 'unsettled') { reload(); setError({ line: STALE_LINE, detail: '' }); return }
    locked.current = true
    setBusy(kind); setError(null)
    try {
      // 본 상세의 보드 줄 revision 을 싣는다(D609 A안) - 그 뒤에 바뀌었으면 서버가 아무것도 하지 않고 409 다
      if (kind === 'approve') await api.approveTask(task.id, withRevision(runRequest ? { share_result: share } : {}, detail))
      else await api.rejectTask(task.id, withRevision(reason.trim() ? { comment: reason.trim() } : {}, detail))
      setSent(true)
      await refreshInbox(true)
    } catch (err) {
      if (isStale(err)) { reload(); setError({ line: STALE_LINE, detail: '' }) }
      else setError(errorText(err, { doing: kind === 'approve' ? 'start this task' : 'reject this task' }))
      refreshInbox(true).catch(() => {})     // 다른 쪽이 먼저 정했거나 기한이 지났을 수 있다(409) - 목록을 다시 읽어 닫힌 것을 치운다
    } finally {
      locked.current = false
      setBusy(null)
    }
  }

  return {
    task, merged, detail, loadError, detailPending, conditions, runRequest, runView, expiry, closed, teamChanged, conditionsChanged, costWait, unreadable, fullAccess,
    permissionNote: plainPermissionNote(detail?.permission_note),
    from: fromEngine || serviceName(task.service) || task.connection || 'the agent',
    share, setShare, reason, setReason, busy, sent, error, decided, canApprove, decide,
  }
}

function TaskText({ task, whole }) {
  const [more, setMore] = useState(false)
  const text = task.brief?.task || ''
  const context = task.brief?.context || ''
  const criteria = task.brief?.completion_criteria || []
  const long = !whole && (text.split('\n').length > TASK_LINES || text.length > 320)
  if (!text) return null
  return <div>
    <p className="text-xs text-mut">Task</p>
    <p className={`mt-0.5 whitespace-pre-wrap break-words text-ink ${long && !more ? 'line-clamp-4' : ''}`} data-testid="start-approval-task">{text}</p>
    {long && <button type="button" className="mt-1 text-xs text-mut hover:text-ink" aria-expanded={more} onClick={() => setMore((o) => !o)}>
      {more ? 'Show less' : 'Show the whole task'}</button>}
    {(context || criteria.length > 0) && <details className="mt-1 text-xs" data-testid="start-approval-context">
      <summary className="cursor-pointer select-none text-mut hover:text-ink">Context</summary>
      {context && <div className="mt-1 whitespace-pre-wrap break-words text-mut">{context}</div>}
      {criteria.length > 0 && <ul className="mt-1 list-disc pl-5 text-mut">{criteria.map((c, i) => <li key={i}>{c}</li>)}</ul>}
    </details>}
  </div>
}

/** 조건 블록 · 지시 · 막힌 까닭 · 결과 공유(팀 실행 요청) · 반려 사유 · 결정 오류. 단추는 부르는 쪽이 둔다. `position` 은 창의 `1 of N`. */
export function StartDecisionBody({ d, position = '' }) {
  const roles = (Array.isArray(d.runView?.nodes) ? d.runView.nodes : []).filter((n) => n && n.role_prompt)
  return <div className="space-y-3 text-sm">
    {(position || d.expiry) && <p className="text-xs text-mut">
      {position && <span data-testid="start-approval-position">{position}</span>}
      {position && d.expiry && ' · '}
      {d.expiry && <span data-testid="start-approval-expiry">{d.expiry}</span>}
    </p>}
    {!d.detail && !d.loadError && <p role="status" className="text-mut">Loading the settings…</p>}
    <ErrorNote error={d.loadError} textTestId="start-approval-load-error" />
    {d.unreadable && <p role="alert" className="text-err" data-testid="start-approval-unreadable">Couldn't read this task's settings.</p>}
    {d.conditions && <StartConditions conditions={d.conditions} />}
    <TaskText task={d.merged} whole={d.fullAccess} />
    {roles.map((n) => <details key={n.id} className="text-xs" data-testid="start-approval-role">
      <summary className="cursor-pointer select-none text-mut hover:text-ink">Role instructions · {nodeLabel(n)}</summary>
      <div className="mt-1 max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-mut">{n.role_prompt}{n.role_prompt_truncated ? '\n… (shortened)' : ''}</div>
    </details>)}
    {d.permissionNote && <p className="text-warn" data-testid="start-approval-permission-note">{d.permissionNote}</p>}
    {d.teamChanged && <p role="status" className="text-warn" data-testid="start-approval-stale">{TEAM_CHANGED}</p>}
    {d.conditionsChanged && !d.closed && <p role="status" className="text-warn" data-testid="start-approval-changed">
      The settings changed after this request, so it can't be approved.</p>}
    {d.closed && <p role="status" className="text-mut" data-testid="start-approval-closed">
      This request is no longer waiting ({taskStatusWord(d.detail).toLowerCase()}).</p>}
    {d.costWait && !d.closed && <p role="status" className="text-warn" data-testid="start-approval-cost-wait">
      Approve its cost under Cost approvals to start it.</p>}
    {d.runRequest && <label className="flex items-start gap-2 text-ink" title={shareTip(d.share)}>
      <input type="checkbox" className="mt-1" checked={d.share} disabled={d.decided} data-testid="start-approval-share"
        onChange={(e) => d.setShare(e.target.checked)} />
      <span>Share the result summary with {d.from}</span>
    </label>}
    <input className="input w-full" aria-label="Reason for rejecting" placeholder="Reason for rejecting, sent to the agent (optional)"
      maxLength={REASON_CHARS} value={d.reason} disabled={d.decided} onChange={(e) => d.setReason(e.target.value)} />
    <ErrorNote error={d.error} textTestId="start-approval-error" />
    {d.sent && <p role="status" className="text-mut" data-testid="start-approval-sent">Decision sent. Updating the Inbox…</p>}
  </div>
}

function StartApprovalCard({ task, active }) {
  const d = useStartDecision(task, active)
  return <article className={`card p-4 space-y-4${d.closed ? "" : " card-raised"}`} data-testid="start-approval-card" data-task-id={task.id} aria-label="Task to approve">
    <header>
      <h3 className="text-base font-medium text-ink">{START_TITLE}</h3>
    </header>
    <StartDecisionBody d={d} />
    <ApprovalActions approve={{ disabled: !d.canApprove, busy: d.busy === 'approve', onClick: () => d.decide('approve') }}
      reject={{ disabled: d.decided || d.closed || d.detailPending, busy: d.busy === 'reject', onClick: () => d.decide('reject') }}>
      {/* 같은 일의 상세(D590) - 승인 뒤의 진행 · 결과는 Tasks 에서 이어진다 */}
      <button type="button" className="btn-ghost ml-auto" data-testid="open-in-tasks" onClick={() => openTaskDetail(task.id)}>Open in Tasks</button>
    </ApprovalActions>
    <details className="text-sm" data-testid="start-approval-technical">
      <summary className="cursor-pointer select-none text-xs text-mut hover:text-ink">Technical details</summary>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        <dt className="text-mut">Task ID</dt><dd className="text-ink font-mono break-all">{task.id}</dd>
        <dt className="text-mut">Connection</dt><dd className="text-ink break-all">{task.connection}</dd>
      </dl>
    </details>
  </article>
}

// Inbox 의 한 구역 - 시작 승인을 기다리는 바깥 일을 카드로 늘 펼쳐 둔다. 같은 Task 는 아래 일반 `Tasks` 목록에 다시 그리지 않는다.
export function StartApprovalList({ tasks, active = true }) {
  return <section aria-label="Tasks to approve" data-testid="inbox-start-approvals" className="space-y-3">
    <CountTitle count={tasks.length}>Tasks to approve</CountTitle>
    {tasks.map((task) => <StartApprovalCard key={task.id} task={task} active={active} />)}
  </section>
}
