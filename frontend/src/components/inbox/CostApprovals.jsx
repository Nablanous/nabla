// 종량 API 비용 승인(Nebula N1b-1) - Inbox 의 비용 카드와 `Active budgets`. 돈이 나가는 시작(Task · Team run · Chat · 노드 대화)은 사람이 여기서 **최대 지출**을 정해
// 승인해야만 나간다(브라우저 세션만 - 아니면 서버가 `needs: "session"` 403 을 내고 로그인 덮개가 열린다).
// 견적은 **기대값**이지 상한이 아니다 - 상한은 사람이 적는 최대 지출이고 서버의 요청 층 예약이 그것을 지킨다. 화면은 판정을 다시 짓지 않는다(입력 검증은 보조 -
// 서버도 같은 판정으로 거절하고, 그 거절 문장을 그대로 보인다). Task 의 지시 · 대상은 바깥 에이전트가 쓴 글이다 - 글로만 그린다(마크다운 · 링크 · HTML 없음).
// 답할 것은 대기 카드(승인 · 거절)다. 승인했지만 시작 전인 Task(철회)와 승인된 대화 예산(회수)은 거둘 수 있을 뿐이라 `Active budgets`(`CostBudgets`)에 선다(D900).
// UI8 - 허락한 짝은 `에이전트 이름 · 모델 이름 · 강도` 로 보인다. 승인이 묶인 정확한 짝(`agent_id / harness / model / effort`)과 id 는 지우지 않고 접힌 Technical details 에 둔다(D320).
import { Fragment, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { assigneeLabel, costDecisionError, pairLabel, pairRaw, permissionWord } from '../../lib/inboxCopy.js'
import { refreshInbox, useLiveRegistry } from '../../lib/liveData.js'
import { ROLE_LABEL, scopeLabel, sourceLabel, usd, usdMilli } from '../../lib/spend.js'
import ErrorNote, { DecisionError } from './ErrorNote.jsx'
import { expiresIn, shareTip } from './RunRequestCard.jsx'
import ApprovalActions from '../ui/ApprovalActions.jsx'

const TICK_MS = 30_000        // 남은 시간 표시를 다시 그리는 주기
const MAX_USD = 1000          // 승인 하나가 허락할 수 있는 최대 - 서버의 `approved_usd` 상한과 같다
const SESSION_SCOPES = ['chat_session', 'node_chat', 'nebula_session']      // 예산을 승인 때 통째로 걸고 여러 호출이 남은 몫을 나눠 쓰는 범위

export function useNow(active) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return undefined
    setNow(Date.now())
    const timer = setInterval(() => setNow(Date.now()), TICK_MS)
    return () => clearInterval(timer)
  }, [active])
  return now
}

// 결정 한 번의 상태 - 누르는 동안과 받아들여진 뒤에는 같은 카드로 두 번 누르지 못한다. 실패하면(다른 쪽이 먼저 닫았을 수 있다 - 409) 목록을 다시 읽어 닫힌 모습을 보인다.
// `error` 는 한 줄과 원문 `{ line, detail }` 이다(서버 문장이 읽을 만하면 그것이 한 줄이다).
export function useDecision() {
  const [busy, setBusy] = useState(null)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState(null)
  const locked = useRef(false)
  const run = async (kind, call) => {
    if (locked.current) return
    locked.current = true
    setBusy(kind); setError(null)
    try {
      await call()
      setSent(true)
      await refreshInbox(true)
    } catch (err) {
      setError(costDecisionError(err))
      refreshInbox(true).catch(() => {})
    } finally {
      locked.current = false
      setBusy(null)
    }
  }
  return { busy, sent, error, run, decided: busy !== null || sent }
}

function Daily({ daily }) {
  if (!daily) return null
  return <p className="text-xs text-mut" data-testid="cost-daily">
    <span className="text-ink">Daily cap for this data folder</span> · Today: {usd(daily.spent_usd)} of {usd(daily.cap_usd)} used, {usd(daily.reserved_usd)} reserved, {usd(daily.remaining_usd)} left
    {/* Del 의 설계 턴이 오늘 쓴 돈(D581) - 보이기만 한다. 이 상한이 아니라 사람마다의 월간 몫에 센다(노드 대화는 이 상한을 지나 위의 합계에 이미 있다) */}
    {daily.del_usd > 0 && <span data-testid="cost-daily-del"> · Del's design turns also spent {usd(daily.del_usd)} today, counted on its monthly quota instead</span>}
  </p>
}

function PairList({ pairs, roster, models }) {
  if (!Array.isArray(pairs) || !pairs.length) return null
  return <section className="space-y-1">
    <h4 className="text-sm font-medium text-ink">Paid models this can use</h4>
    <ul className="space-y-1 text-sm" data-testid="cost-approval-pairs">
      {pairs.map((p, i) => <li key={`${p.role}:${p.agent_id}:${p.harness}:${p.model}:${p.effort}:${i}`} data-testid="cost-approval-pair" data-role={p.role}
        className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-mut">{ROLE_LABEL[p.role] || p.role}</span>
        <span className="text-ink break-words">{pairLabel(p, roster, models)}</span>
        {Number(p.estimate_usd_milli) > 0 && <span className="text-mut">about {usdMilli(p.estimate_usd_milli)}</span>}
      </li>)}
    </ul>
  </section>
}

function TaskSummary({ task, roster, agents }) {
  if (!task) return <p className="text-sm text-mut">The task behind this approval could not be read.</p>
  const who = assigneeLabel(task, roster).text
  const from = agents.find((a) => a.connection === task.connection)?.name || task.connection
  return <div className="space-y-2 text-sm">
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
      <dt className="text-mut">Source</dt><dd className="text-ink break-all" data-testid="cost-approval-source">{sourceLabel(task.source)}{from ? ` · ${from}` : ''}</dd>
      <dt className="text-mut">Assignee</dt><dd className="text-ink break-all">{who}</dd>
      <dt className="text-mut">Folder</dt><dd className="text-ink break-all">{task.workspace || 'Scratch folder'}</dd>
      <dt className="text-mut">Permission</dt><dd className="text-ink">{permissionWord(task.permission) || '—'}</dd>
    </dl>
    <div>
      <h4 className="text-sm font-medium text-ink mb-1">Instructions</h4>
      <div className="whitespace-pre-wrap break-words text-ink" data-testid="cost-approval-task">{task.task}</div>
    </div>
  </div>
}

// 접힌 Technical details - 승인이 묶인 정확한 짝과 id. 화면의 문장으로 풀어 쓴 값의 날 원문이다(지우지 않는다).
function CostTechnical({ doc }) {
  const pairs = Array.isArray(doc.pairs) ? doc.pairs : []
  return <details className="text-xs" data-testid="cost-approval-technical">
    <summary className="cursor-pointer select-none text-mut hover:text-ink">Technical details</summary>
    <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
      {pairs.map((p, i) => <Fragment key={`${p.role}:${p.agent_id}:${p.harness}:${p.model}:${p.effort}:${i}`}>
        <dt className="text-mut">{ROLE_LABEL[p.role] || p.role}</dt>
        <dd className="font-mono text-ink break-all" data-testid="cost-approval-pair-raw">{pairRaw(p)}</dd>
      </Fragment>)}
      <dt className="text-mut">Approval ID</dt><dd className="font-mono text-ink break-all">{doc.approval_id}</dd>
      {doc.plan_id && <><dt className="text-mut">Plan ID</dt><dd className="font-mono text-ink break-all">{doc.plan_id}</dd></>}
      {doc.chat_id && <><dt className="text-mut">Chat ID</dt><dd className="font-mono text-ink break-all">{doc.chat_id}</dd></>}
    </dl>
  </details>
}

function PendingCard({ doc, daily, now, roster, models, agents }) {
  const task = doc.task
  const runRequest = doc.scope === 'task' && task?.source === 'run_request'
  const suggested = Math.max(0, Number(doc.suggested_max_usd_milli) || 0)
  const noRoom = suggested === 0
  const [typed, setTyped] = useState(null)       // 사람이 고친 값(문자열) - null 이면 서버의 제안을 따라간다(오늘 남은 몫이 바뀌면 제안도 바뀐다)
  const [share, setShare] = useState(true)
  const d = useDecision()
  const shown = typed ?? (noRoom ? '' : String(suggested / 1000))
  const amount = Number(shown)
  const left = Number(daily?.remaining_usd)
  const leftMilli = Number.isFinite(left) ? Math.round(left * 1000) : null
  const milli = Number.isFinite(amount) ? Math.ceil(amount * 1000 - 1e-6) : NaN         // 서버가 밀리달러로 올림한다
  let problem = ''
  if (!noRoom) {
    if (shown.trim() === '' || !Number.isFinite(amount) || amount <= 0) problem = 'Enter an amount above zero.'
    else if (amount > MAX_USD) problem = `One approval can allow at most ${usd(MAX_USD)}.`
    else if (leftMilli != null && milli > leftMilli) problem = `That is more than what is left of today's cap (${usd(left)}).`
  }
  const expiry = expiresIn(doc.expires_at, now)
  const expired = doc.expired === true || expiry === 'Expired'
  const canApprove = !expired && !noRoom && !problem && !d.decided
  const estimate = doc.estimate || {}
  const sharedWith = agents.find((a) => a.connection === task?.connection)?.name || task?.connection

  return <article className="card card-raised p-4 space-y-4" data-testid="cost-approval-card" data-approval-id={doc.approval_id} data-scope={doc.scope} data-state="pending"
    aria-label={`${scopeLabel(doc.scope)} cost approval`}>
    <header className="space-y-1">
      <h3 className="text-base font-medium text-ink break-words">Paid API cost for this {scopeLabel(doc.scope).toLowerCase()}</h3>
      {(expired || expiry) && <p className="text-sm text-mut break-words"><span data-testid="cost-approval-expiry">{expired ? 'Expired' : expiry}</span></p>}
    </header>

    {doc.scope === 'task' && <TaskSummary task={task} roster={roster} agents={agents} />}
    <PairList pairs={doc.pairs} roster={roster} models={models} />

    <p className="text-sm text-ink" data-testid="cost-approval-estimate">
      About {usdMilli(estimate.usd_milli)} <span className="text-mut">({estimate.basis === 'observed_p90' ? "an estimate from this model's recent runs" : 'an estimate from assumed tokens'}, not a cap)</span>
      {estimate.peak_applied && <> · <span data-testid="cost-approval-peak">Peak pricing applies</span></>}
    </p>

    <div className="space-y-1">
      <label className="flex items-center gap-2 flex-wrap text-sm text-ink">
        <span>Approved maximum (USD)</span>
        <input type="number" inputMode="decimal" min="0.001" max={MAX_USD} step="0.001" className="input w-32" value={shown} disabled={d.decided || noRoom}
          data-testid="cost-approval-max" onChange={(e) => setTyped(e.target.value)} />
      </label>
      {SESSION_SCOPES.includes(doc.scope) && <p className="text-xs text-mut" data-testid="cost-approval-budget-note">This budget covers the whole conversation until it runs out, expires or you revoke it.</p>}
      {problem && !d.decided && <p className="text-xs text-warn" data-testid="cost-approval-problem">{problem}</p>}
      {noRoom && <p className="text-xs text-warn" data-testid="cost-approval-no-room">{"Today's cap has no room for this. Raise the cap in Settings › Spend, or ask again tomorrow."}</p>}
    </div>

    <Daily daily={daily} />

    {runRequest && <label className="flex items-start gap-2 text-sm text-ink" title={shareTip(share)}>
      <input type="checkbox" className="mt-1" checked={share} disabled={d.decided} data-testid="cost-approval-share" onChange={(e) => setShare(e.target.checked)} />
      <span>Share the result summary with {sharedWith}</span>
    </label>}

    <DecisionError error={d.error} textTestId="cost-approval-error" />
    {d.sent && <p role="status" className="text-sm text-mut" data-testid="cost-approval-sent">Decision sent. Updating the Inbox…</p>}
    <ApprovalActions
      approve={{ testId: 'cost-approval-approve', disabled: !canApprove, busy: d.busy === 'approve',
        onClick: () => d.run('approve', () => api.approveSpend(doc.approval_id, { approved_usd: amount, ...(runRequest ? { share_result: share } : {}) })) }}
      reject={{ testId: 'cost-approval-reject', disabled: d.decided, busy: d.busy === 'reject', onClick: () => d.run('reject', () => api.rejectSpend(doc.approval_id)) }} />

    <CostTechnical doc={doc} />
  </article>
}

// 승인했지만 Task 가 아직 시작하지 않았다(커밋은 끝났고 시작을 알 수 없다) - 철회하면 걸어 둔 예약이 풀리고 Task 도 닫힌다.
function WaitingCard({ doc, roster, agents }) {
  const d = useDecision()
  return <article className="card p-4 space-y-3" data-testid="cost-approval-card" data-approval-id={doc.approval_id} data-scope={doc.scope} data-state="approved"
    aria-label="Approved cost, task not started">
    <header>
      <h3 className="text-base font-medium text-ink break-words">Paid API cost for this {scopeLabel(doc.scope).toLowerCase()}</h3>
    </header>
    <TaskSummary task={doc.task} roster={roster} agents={agents} />
    <p className="text-sm text-ink">Up to {usdMilli(doc.approved_usd_milli)} is reserved until the task starts</p>
    <ErrorNote error={d.error} textTestId="cost-approval-error" />
    {d.sent && <p role="status" className="text-sm text-mut" data-testid="cost-approval-sent">Withdrawn. Updating the Inbox…</p>}
    <div className="flex items-center gap-2 flex-wrap">
      <button type="button" className="btn-ghost btn-sm" data-testid="cost-approval-withdraw" disabled={d.decided}
        onClick={() => d.run('withdraw', () => api.rejectSpend(doc.approval_id))}>
        {d.busy === 'withdraw' ? 'Withdrawing…' : 'Withdraw'}</button>
    </div>
  </article>
}

function BudgetRow({ doc, now }) {
  const d = useDecision()
  const ledger = doc.ledger || {}
  // 한 번 쓰인 `run` 승인은 그 run 하나의 것이고 도는 중이다 - 회수하면 도는 run 의 예약이 풀리므로 단추를 두지 않는다(끝나면 서버가 정산하고 목록에서 빠진다)
  const inUse = doc.scope === 'run' && !!doc.run_id
  const left = ledger.state === 'never_reserved' ? 'not used yet' : `${usdMilli(ledger.remaining_usd_milli)} left`
  const expiry = inUse ? '' : expiresIn(doc.expires_at, now)
  return <li className="space-y-1" data-testid="cost-active-budget" data-approval-id={doc.approval_id} data-scope={doc.scope}>
    <div className="flex items-center gap-x-3 gap-y-1 flex-wrap text-sm">
      <span className="text-ink">{scopeLabel(doc.scope)}</span>
      {inUse && <span className="text-mut">In use</span>}
      <span className="text-mut">Approved {usdMilli(doc.approved_usd_milli)} · {left}</span>
      {expiry && <span className="text-mut">{expiry}</span>}
      {!inUse && <button type="button" className="btn-secondary btn-sm ml-auto" data-testid="cost-approval-revoke" disabled={d.decided}
        onClick={() => d.run('revoke', () => api.rejectSpend(doc.approval_id))}>
        {d.busy === 'revoke' ? 'Revoking…' : 'Revoke'}</button>}
    </div>
    <ErrorNote error={d.error} textTestId="cost-approval-error" />
  </li>
}

/** `docs` 는 사람의 답을 기다리는 승인(`costBuckets` 의 `pending`)이다 */
export default function CostApprovals({ docs, daily = null, error = null, agents = [], active = true }) {
  const now = useNow(active)
  const { roster, models } = useLiveRegistry()
  if (!docs.length && !error) return null
  return <section aria-label="Cost approvals" data-testid="inbox-cost-approvals" className="space-y-3">
    <ErrorNote error={error ? errorText(error, { doing: 'read cost approvals' }) : null} textTestId="cost-approvals-error" />
    {docs.map((doc) => <PendingCard key={doc.approval_id} doc={doc} daily={daily} now={now} roster={roster} models={models} agents={agents} />)}
  </section>
}

/** 이미 허락한 돈(`costBuckets` 의 `waiting` · `budgets`) */
export function CostBudgets({ waiting, budgets, agents = [], active = true }) {
  const now = useNow(active)
  const { roster } = useLiveRegistry()
  return <section aria-label="Active budgets" data-testid="cost-active-budgets" className="space-y-3">
    <h2 className="text-base font-medium text-ink">Active budgets</h2>
    {waiting.map((doc) => <WaitingCard key={doc.approval_id} doc={doc} roster={roster} agents={agents} />)}
    {budgets.length > 0 && <ul className="card p-3 space-y-3">{budgets.map((doc) => <BudgetRow key={doc.approval_id} doc={doc} now={now} />)}</ul>}
    {!waiting.length && !budgets.length && <p className="text-sm text-mut">No active budgets</p>}
  </section>
}
