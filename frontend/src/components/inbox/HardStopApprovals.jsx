// 하드 스톱 승인(WP17) - Inbox 의 `Hard-stop approvals` 한 구역. 판정기가 보호 영역(인증 · 비밀 · 결제 · DB · 되돌릴 수 없는 일 · 안전)을 건드린다고 본 PR 머리나
// Task 명세는 사람이 여기서 승인해야 병합 · 위임이 받아들인다. 결정은 이 PC 주인의 브라우저 세션만 한다(토큰 · 연결 열쇠 · tailnet 은 서버가 거절한다).
// 화면은 판정을 다시 짓지 않는다 - 읽은 기록의 `binding` 을 그대로 보내고 서버가 지금의 판 · 이유 · 기한으로 다시 잰다. 거절(판이 바뀌었다 · 기한이 지났다 ·
// 이미 닫혔다)은 서버의 문장을 그대로 보인다. 결정 잠금과 남은 시간은 `Cost approvals` 의 것을 같이 쓴다.
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { hardStopRows } from '../../lib/waitingDecisions.js'
import { useDecision, useNow } from './CostApprovals.jsx'
import ErrorNote from './ErrorNote.jsx'
import { expiresIn } from './RunRequestCard.jsx'
import ApprovalActions from '../ui/ApprovalActions.jsx'
import CountTitle from '../CountTitle.jsx'

const MAX_SPANS = 6       // 이유 한 줄에 보이는 줄 범위 - 나머지는 수로 접는다
const AREA_LABEL = { auth: 'Auth', secrets: 'Secrets', payment: 'Payment', db: 'Database', irreversible: 'Irreversible', safety: 'Safety', custom: 'Custom', project: 'Project', unknown: 'Unknown' }

// 기록의 시각은 초 단위 epoch 이다 - 남은 시간 표시(`expiresIn`)는 ISO 를 받는다. 유한해도 Date 범위 밖인 값은 `toISOString` 이 던져 Inbox 를 통째로 넘어뜨리므로
// 읽을 수 없는 기한으로 보고 줄을 빼기만 한다(기한은 결정 때 서버가 다시 잰다)
const isoOf = (seconds) => {
  if (typeof seconds !== 'number') return null
  const at = new Date(seconds * 1000)
  return Number.isFinite(at.getTime()) ? at.toISOString() : null
}
const codeLabel = (code) => {
  const text = String(code || 'unknown').replace(/_/g, ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

// 무엇을 승인하나 - id · 머리 SHA · 명세 해시는 접힌 Technical details 에만 있다(D736)
function subjectView(subject) {
  if (subject.kind === 'pr') return { title: `Pull request #${subject.number}`, line: subject.repository }
  return { title: subject.kind === 'task' ? 'Protected task' : 'Protected change', line: '' }
}

// 줄 범위 `{old: [시작, 줄 수], new: [시작, 줄 수]}` - 새 판에 남은 줄을 보이고, 지워지기만 한 곳은 옛 판의 줄에 (removed) 를 붙인다
function span([start, count]) { return count > 1 ? `${start}-${start + count - 1}` : String(start) }
function rangeText(ranges) {
  const parts = (Array.isArray(ranges) ? ranges : []).map((r) => {
    const fresh = Array.isArray(r?.new) && Number(r.new[1]) > 0
    const side = fresh ? r.new : r?.old
    if (!Array.isArray(side) || !Number.isFinite(Number(side[0]))) return null
    return fresh ? span(side.map(Number)) : `${span(side.map(Number))} (removed)`
  }).filter(Boolean)
  if (!parts.length) return ''
  const shown = parts.slice(0, MAX_SPANS).join(', ') + (parts.length > MAX_SPANS ? ` and ${parts.length - MAX_SPANS} more` : '')
  return `${parts.length === 1 && /^\d+(?: \(removed\))?$/.test(parts[0]) ? 'line' : 'lines'} ${shown}`
}

function Reasons({ reasons }) {
  const rows = (Array.isArray(reasons) ? reasons : []).filter((r) => r && typeof r === 'object')
  if (!rows.length) return null
  return <section className="space-y-1">
    <h4 className="text-sm font-medium text-ink">Protected changes</h4>
    <ul className="space-y-1 text-sm max-h-72 overflow-y-auto" data-testid="hard-stop-reasons">
      {rows.map((r, i) => {
        const lines = rangeText(r.ranges)
        return <li key={`${r.area}:${r.code}:${r.path}:${i}`} data-testid="hard-stop-reason" data-area={r.area || 'unknown'} data-code={r.code || ''}
          className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="font-medium text-ink">{AREA_LABEL[r.area] || r.area || 'Unknown'}</span>
          <span className="text-ink">{codeLabel(r.code)}</span>
          {r.path && <span className="font-mono text-ink break-all" data-testid="hard-stop-reason-path">{r.path}</span>}
          {lines && <span className="text-mut" data-testid="hard-stop-reason-lines">{lines}</span>}
        </li>
      })}
    </ul>
  </section>
}

// 접힌 Technical details - 승인이 묶인 날 값(대상의 전체 머리 · 명세 해시와 binding)과 id 다
function HardStopTechnical({ doc }) {
  const subject = doc.subject
  return <details className="text-xs" data-testid="hard-stop-technical">
    <summary className="cursor-pointer select-none text-mut hover:text-ink">Technical details</summary>
    <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
      <dt className="text-mut">Approval ID</dt><dd className="font-mono text-ink break-all">{doc.id}</dd>
      {subject.kind === 'pr' && <><dt className="text-mut">Head</dt><dd className="font-mono text-ink break-all" data-testid="hard-stop-head">{subject.head}</dd></>}
      {subject.kind === 'task' && <>
        <dt className="text-mut">Task ID</dt><dd className="font-mono text-ink break-all">{subject.task_id}</dd>
        <dt className="text-mut">Specification</dt><dd className="font-mono text-ink break-all">{subject.spec_hash}</dd>
      </>}
      <dt className="text-mut">Binding</dt><dd className="font-mono text-ink break-all">{doc.binding}</dd>
    </dl>
  </details>
}

function HardStopCard({ doc, now }) {
  const d = useDecision()
  const view = subjectView(doc.subject)
  const expiry = expiresIn(isoOf(doc.expires_at), now)
  const expired = expiry === 'Expired'
  const locked = expired || d.decided
  return <article className="card card-raised p-4 space-y-4" data-testid="hard-stop-card" data-approval-id={doc.id} data-kind={doc.subject.kind}
    aria-label={`Hard-stop approval: ${view.title}`}>
    <header className="space-y-1">
      <h3 className="text-base font-medium text-ink break-words" data-testid="hard-stop-title">{view.title}</h3>
      {view.line && <p className="text-sm text-ink break-all" data-testid="hard-stop-subject">{view.line}</p>}
      {expiry && <p className="text-sm text-mut"><span data-testid="hard-stop-expiry">{expiry}</span></p>}
    </header>

    <Reasons reasons={doc.reasons} />

    <ErrorNote error={d.error} textTestId="hard-stop-error" />
    {d.sent && <p role="status" className="text-sm text-mut" data-testid="hard-stop-sent">Decision sent. Updating the Inbox…</p>}
    <ApprovalActions
      approve={{ testId: 'hard-stop-approve', disabled: locked, busy: d.busy === 'approve', onClick: () => d.run('approve', () => api.hardStops.approve(doc.id, doc.binding)) }}
      reject={{ testId: 'hard-stop-reject', disabled: locked, busy: d.busy === 'reject', onClick: () => d.run('reject', () => api.hardStops.reject(doc.id, doc.binding)) }} />

    <HardStopTechnical doc={doc} />
  </article>
}

export default function HardStopApprovals({ rows, error = null, active = true }) {
  const now = useNow(active)
  const pending = hardStopRows(rows)
  if (!pending.length && !error) return null
  return <section aria-label="Hard-stop approvals" data-testid="inbox-hard-stops" className="space-y-3">
    <CountTitle count={pending.length}>Hard-stop approvals</CountTitle>
    <ErrorNote error={error ? errorText(error, { doing: 'read hard-stop approvals' }) : null} textTestId="hard-stops-error" />
    {pending.map((doc) => <HardStopCard key={doc.id} doc={doc} now={now} />)}
  </section>
}
