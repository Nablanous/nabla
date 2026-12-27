// 평가가 재는 것의 줄들(D769) - 글은 lib/evalRules.js 가 짓는다
export default function EvalRules({ rows }) {
  if (!rows.length) return <p className="text-sm text-dim">Nothing to check yet</p>
  return (
    <ul className="flex flex-col gap-1.5 text-sm text-ink">
      {rows.map((row, index) => (
        <li key={index} className="flex items-baseline gap-4">
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{row.text || <span className="text-dim">Not written yet</span>}</span>
          {row.note && <span className="shrink-0 text-xs text-dim tabular-nums">{row.note}</span>}
        </li>
      ))}
    </ul>
  )
}
