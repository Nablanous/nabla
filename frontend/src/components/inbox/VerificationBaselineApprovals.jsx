// 팀 검증 기준선 승인(Protected Verification Baseline) - Inbox 의 독립 카드.
// 한 줄 제목("Verification baseline changed")과 다음 행동(Approve · Reject · View changes)만 둔다.
// 단추는 공용 ApprovalActions · Button 만 쓰고, 배지·알약·파란 단추·외곽선 단추를 두지 않는다(docs/design-standard.md).
import { useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { categoryLabel, changeDetail, statusLabel, subjectContext, verificationBaselineRows, versionLabel } from '../../lib/verificationBaseline.js'
import { useDecision } from './CostApprovals.jsx'
import ErrorNote from './ErrorNote.jsx'
import { ApprovalActions, Button } from '../ui/index.js'

function ChangesPanel({ doc }) {
  const rows = (Array.isArray(doc.changes) ? doc.changes : []).filter((item) => item && typeof item === 'object')
  const context = subjectContext(doc)
  return (
    <div className="rounded-lg bg-panel2 px-3 py-2.5 space-y-2 text-xs" data-testid="verification-baseline-changes">
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-mut" data-testid="verification-baseline-meta">
        {context && <span className="font-medium text-ink" data-testid="verification-baseline-context">{context}</span>}
        <span data-testid="verification-baseline-version">{versionLabel(doc)}</span>
      </p>
      {rows.length > 0 && (
        <ul className="space-y-1.5 max-h-60 overflow-y-auto" data-testid="verification-baseline-change-list">
          {rows.map((item, idx) => {
            const detail = changeDetail(item)
            return (
              <li key={`${item.kind || 'item'}:${item.worktree_node || ''}:${item.path || idx}:${idx}`} data-testid="verification-baseline-change-item"
                className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-ink">
                <span className="font-medium text-mut">{categoryLabel(item.category)}</span>
                <span className="text-mut">{statusLabel(item.status)}</span>
                {item.worktree_node && (
                  <span className="font-mono text-mut" data-testid="verification-baseline-change-node">{item.worktree_node}</span>
                )}
                {item.path && <span className="font-mono break-all text-ink" data-testid="verification-baseline-change-path">{item.path}</span>}
                {detail && <span className="text-mut">{detail}</span>}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

function VerificationBaselineCard({ doc, showContextLine = false }) {
  const d = useDecision()
  const [open, setOpen] = useState(false)
  const locked = d.decided
  const context = showContextLine ? subjectContext(doc) : ''
  return (
    <article className="card card-raised p-4 space-y-3" data-testid="verification-baseline-card" data-approval-id={doc.id}
      aria-label="Verification baseline changed">
      <div className="space-y-0.5">
        <h3 className="text-sm font-medium text-ink" data-testid="verification-baseline-title">
          Verification baseline changed
        </h3>
        {context && <p className="text-xs text-mut" data-testid="verification-baseline-card-context">{context}</p>}
      </div>

      {open && <ChangesPanel doc={doc} />}

      <ErrorNote error={d.error} textTestId="verification-baseline-error" />
      {d.sent && <p role="status" className="text-sm text-mut" data-testid="verification-baseline-sent">Decision sent.</p>}

      <ApprovalActions
        approve={{
          testId: 'verification-baseline-approve',
          disabled: locked,
          busy: d.busy === 'approve',
          onClick: () => d.run('approve', () => api.verificationBaselines.approve(doc.id, doc.binding)),
        }}
        reject={{
          testId: 'verification-baseline-reject',
          disabled: locked,
          busy: d.busy === 'reject',
          onClick: () => d.run('reject', () => api.verificationBaselines.reject(doc.id, doc.binding)),
        }}>
        <Button variant="ghost" aria-expanded={open} data-testid="verification-baseline-view-changes"
          onClick={() => setOpen((was) => !was)}>
          {open ? 'Hide changes' : 'View changes'}
        </Button>
      </ApprovalActions>
    </article>
  )
}

export default function VerificationBaselineApprovals({ rows, error = null }) {
  const pending = verificationBaselineRows(rows)
  if (!pending.length && !error) return null
  return (
    <section aria-label="Verification baseline approvals" data-testid="inbox-verification-baselines" className="space-y-3">
      <ErrorNote error={error ? errorText(error, { doing: 'read verification baseline approvals' }) : null}
        textTestId="verification-baselines-error" />
      {pending.map((doc) => <VerificationBaselineCard key={doc.id} doc={doc} showContextLine={pending.length > 1} />)}
    </section>
  )
}
