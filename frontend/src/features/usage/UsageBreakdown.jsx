// Usage 화면(D671)의 갈래 표 — Agent · Model · Team · Project. 행마다 턴 · 토큰 · API 비용 · 마지막 사용. 잴 수 없는 칸은 `—` 이고 그 까닭이 툴팁이다.
// 에이전트 행은 설계 어시스턴트의 몫이 실행자 행과 하네스 행에 둘 다 뜰 수 있다(서버의 귀속 규칙) - 다른 갈래와 합계는 한 턴을 한 번 센다.
import { useState } from 'react'
import SegTabs from '../../components/SegTabs.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import { DIMENSIONS, MISSING, costCell, lastUsed, rowId, rowName, tokensCell } from './usageModel.js'

const HEAD = 'px-3 py-2 border-b border-line text-xs text-dim font-medium whitespace-nowrap'
const CELL = 'px-3 py-2.5 text-ink whitespace-nowrap tabular-nums'

export function BreakdownSkeleton() {
  return <div className="px-1 py-2"><SkeletonLines rows={5} label="Loading usage" testId="usage-breakdown-loading" /></div>
}

export default function UsageBreakdown({ summary, now }) {
  const [dim, setDim] = useState('agent')
  const rows = summary?.breakdown?.[dim] || []
  const label = DIMENSIONS.find((d) => d.value === dim)?.label || 'Agent'
  return (
    <section className="card p-4 space-y-3" data-testid="usage-breakdown">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-base font-medium text-ink">Breakdown</h2>
        <SegTabs size="sm" label="Break usage down by" value={dim} onChange={setDim} testId="usage-breakdown-tabs"
          options={DIMENSIONS.map((d) => ({ ...d, testId: `usage-breakdown-${d.value}` }))} />
      </div>
      <div className="overflow-x-auto">
        <table className="text-sm border-collapse min-w-full" data-testid={`usage-table-${dim}`}>
          <thead>
            <tr>
              <th className={`${HEAD} text-left`}>{label}</th>
              {['Turns', 'Tokens', 'API cost', 'Last used'].map((h) => <th key={h} className={`${HEAD} text-right`}>{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const tokens = tokensCell(row)
              const cost = costCell(row)
              const chatOnly = row.chat_turns > 0 && row.run_turns === 0
              return (
                <tr key={String(row.id)} className="border-b border-line last:border-b-0 hover:bg-panel2 transition-colors" data-testid={`usage-row-${dim}-${rowId(row)}`}>
                  <td className={`${CELL} text-left`}>
                    <span title={dim === 'model' ? rowId(row) : undefined}>{rowName(dim, row)}</span>
                    {chatOnly && dim === 'agent' && <span className="ml-2 text-xs text-dim">Chat</span>}
                  </td>
                  <td className={`${CELL} text-right`}>{row.turns.toLocaleString('en-US')}</td>
                  <td className={`${CELL} text-right ${tokens.text === MISSING ? 'text-dim' : ''}`} title={tokens.tip}>{tokens.text}</td>
                  <td className={`${CELL} text-right ${cost.text === MISSING ? 'text-dim' : ''}`} title={cost.tip}>{cost.text}</td>
                  <td className={`${CELL} text-right text-mut`} title={row.last_at || undefined}>{lastUsed(row.last_at, now)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
