// 검증 미통과 표지 둘(V2-F-2) — 짧은 표지("Unresolved n", 사람이 볼 낱말)와 줄 목록.
// 표지는 Runs 목록 행·상세 머리·Build 실행 요약이, 목록은 Chat 답변 칸·Runs 상세가 쓴다. 문구는 lib/runOutcome.js 한 벌이다.
import StateWord from './StateWord.jsx'
import Notice from './Notice.jsx'
import { unresolvedHeading, unresolvedLine } from '../lib/runOutcome.js'

export function UnresolvedChip({ count, items = null }) {
  if (!(count > 0)) return null
  const title = items?.length
    ? items.map(unresolvedLine).join('\n')
    : `${count} check${count === 1 ? '' : 's'} ended unresolved — open the run for details`
  return (
    <StateWord tone="waiting" title={title} data-testid="unresolved-chip">Unresolved {count}</StateWord>
  )
}

export function UnresolvedList({ items, max = 4, className = '' }) {
  if (!items?.length) return null
  return (
    <Notice tone="warn" testId="unresolved-list" className={className}
      title={`${unresolvedHeading(items)} — the run ended with ${items.length} unresolved check${items.length === 1 ? '' : 's'}`}>
      {items.slice(0, max).map((u, i) => <div key={i}>{unresolvedLine(u)}</div>)}
      {items.length > max && <div>and {items.length - max} more</div>}
    </Notice>
  )
}
