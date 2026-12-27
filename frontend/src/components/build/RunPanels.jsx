// 실행 중·후 캔버스 아래 띠 둘 — 실행 요약과 승인 대기(D118 R1 — StructureEditor 에서 옮겼다).
import { useState } from 'react'
import { USAGE_LIMITED_LABEL_EN, extractUsageLimit, fmtResetTime } from '../../lib/format.js'
import { roleTitle } from '../../lib/chatStatus.js'
import { errorText } from '../../lib/errorText.js'
import { ApprovalActions, Button } from '../ui/index.js'
import RunWarnings from '../RunWarnings.jsx'
import ConductorRounds from '../ConductorRounds.jsx'
import GateContextNote from '../GateContextNote.jsx'
import { useNodeDecision, useSendingDecision } from '../../lib/useNodeDecision.js'
import PermissionCard from '../PermissionCard.jsx'

// ── 실행 요약(M3-B) — 끝난 run 의 최종 출력 위에, 다른 자리가 말하지 않는 것만 그린다: 한도 초과와 풀리는 시각 · 지휘자 회차 · 건너뛴 기억 단계.
// 상태는 캔버스 머리(터미널 보기에서는 실행 띠)가, 끝난 단계 수 · 실패 수 · 소요 · 미해결 · Open in Runs 는 실행 띠(BuildProgress)가 이미 말해서
// 옛 요약 줄(상태 · N steps done · failed · stopped · 소요 · 파일 수 · Unresolved · Open in Runs)은 걷었다. 할 말이 없으면 아무것도 그리지 않는다
export function RunSummary({ run }) {
  const ul = extractUsageLimit(run)
  const reset = ul ? fmtResetTime(ul.resets_at) : null
  return (
    <>
      {ul && (
        <div className="text-sm mb-1.5 flex items-center gap-1.5 font-medium text-warn" data-testid="run-summary">
          {USAGE_LIMITED_LABEL_EN}
          {reset && <span className="font-normal text-dim">· resets {reset}</span>}
        </div>
      )}
      {/* 동적 팀(D644) — 지휘자의 회차별 패턴과 멤버. 고정 팀면 그리지 않는다 */}
      <ConductorRounds run={run} className="mb-1.5" />
      {/* 건너뛴 기억 단계(D470) — run.json 의 `warnings`. 없으면 아무것도 그리지 않는다 */}
      <RunWarnings run={run} className="mb-1.5" />
    </>
  )
}

// ── 승인 대기(M3-B) — kind: human 노드가 멈춰 있을 때 캔버스 아래에 뜨는 상자 ──
// 줄 머리는 노드 id 가 아니라 역할 제목이다(B24) - structure 는 실행이 쥔 팀 스냅샷(스폰된 인스턴스 id 는 제목을 사람 말로 푼다), roster 는 제목이 없을 때의 에이전트 이름이다.
export function ApprovalsBar({ runId, items, onReview, structure = null, roster = [] }) {
  const titleOf = (nid) => roleTitle((structure?.graph?.nodes || []).find((n) => n.id === nid) || { id: nid }, roster)
  return (
    <div className="border-t border-line px-4 py-3 bg-panel space-y-2.5" data-testid="approvals-bar">
      {items.map((it) => it.approval ? <PermissionCard key={it.approval.id} approval={it.approval} />
        : <ApprovalItem key={it.node} runId={runId} item={it} title={titleOf(it.node)} onReview={onReview} />)}
    </div>
  )
}

// 띠의 한 줄 - 보내는 중인 결정은 같은 노드의 다른 승인 칸과 나눠 쓴다(D574). 메모와 오류는 이 줄 것이다.
// 위는 읽을 것(누가 · 무엇을 묻는지 · 넘어온 글, 오른쪽에 Review), 아래는 할 것(메모 · 승인 · 거절) 한 줄이다.
function ApprovalItem({ runId, item: it, title, onReview }) {
  const [text, setText] = useState('')
  const { decide, err } = useNodeDecision(runId)
  const decision = useSendingDecision(runId, it.node)
  return (
    <div className="text-sm">
      <div className="space-y-2.5">
        <div className="flex items-start gap-3">
          <div className="flex-1 min-w-0 space-y-0.5">
            <div className="text-ink font-medium">{title} needs your approval</div>
            {it.prompt && <div className="text-mut whitespace-pre-wrap break-words">{it.prompt}</div>}
            {it.context_preview && <div className="text-dim truncate" title={it.context_preview}>{it.context_preview}</div>}
            <GateContextNote runId={runId} node={it.node} iteration={it.iteration}
              shown={it.context_preview.length} total={it.context_chars} />
          </div>
          <Button variant="ghost" size="sm" className="-mt-1 shrink-0" onClick={() => onReview(it.node)}>Review</Button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input value={text} onChange={(e) => setText(e.target.value)} disabled={!!decision} aria-label="Approval note"
            placeholder="Add a note (optional)" className="input flex-1 min-w-[160px] py-1 text-sm" />
          <ApprovalActions size="sm"
            approve={{ disabled: !!decision, busy: decision === 'approve', onClick: () => decide(it.node, 'approve', text, it.ask_id) }}
            reject={{ disabled: !!decision, busy: decision === 'reject', onClick: () => decide(it.node, 'reject', text, it.ask_id) }} />
        </div>
        {err && <div role="alert" className="text-err text-sm">{errorText(err).line}</div>}
      </div>
    </div>
  )
}
