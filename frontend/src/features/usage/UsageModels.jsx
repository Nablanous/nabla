// 사용량 창의 Models(D724) - 고른 기간에 모델마다 얼마나 썼는지 보인다.
// 서버(`GET /api/usage/summary`)가 센 값을 그대로 쓴다 - 모르는 칸은 `—` 이고 까닭은 툴팁이다(usageModel.js).
import { useMemo, useState } from 'react'
import AgentLogo from '../../components/AgentLogo.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import Skeleton from '../../components/Skeleton.jsx'
import { ErrorState } from '../../components/ui/index.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { outerLabel } from '../../lib/privateText.js'
import { MISSING, PERIODS, ageText, compact, costCell, isEmptyPeriod, rowId, rowName, shareText, tokensCell } from './usageModel.js'

const TOP = 8
// 34% 는 아래 표의 첫 열 폭과 같다
const SUMMARY = 'grid min-h-15 grid-cols-[34%_minmax(0,1fr)] items-start gap-y-2 max-sm:grid-cols-1'
const HEAD = 'pb-1.5 text-xs font-normal text-dim'
const NUMBER = 'py-1.5 text-right tabular-nums'

const dayName = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })

function DailyTokens({ days }) {
  const max = Math.max(1, ...days.map((d) => d.tokens || 0))
  return (
    <div className="min-w-0">
      <div role="img" aria-label={`Tokens per day, last ${days.length} days`} data-testid="usage-models-days" className="flex h-10 justify-between gap-0.5 border-b border-line2">
        {days.map((d) => (
          <span key={d.date} title={`${dayName(d.date)} · ${d.tokens == null ? 'no token counts' : `${compact(d.tokens)} tokens`}`} className="flex h-full min-w-0 max-w-5 flex-1 items-end">
            <span className="block w-full rounded-t-[2px] bg-mut" style={{ height: d.tokens ? `max(2px, ${(d.tokens / max) * 100}%)` : 0 }} />
          </span>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-2xs tabular-nums text-dim"><span>{dayName(days[0].date)}</span><span>{dayName(days[days.length - 1].date)}</span></div>
    </div>
  )
}

function ModelTable({ rows, total }) {
  const { models } = useLiveRegistry()
  const [all, setAll] = useState(false)
  // Chat 의 줄은 카탈로그 id 가 아니라 모델 이름으로 온다
  const labels = useMemo(() => Object.assign({}, ...(Array.isArray(models) ? models : []).map((m) => m?.submodel_labels)), [models])
  const priced = rows.some((r) => r.cost_usd != null)
  const shown = all ? rows : rows.slice(0, TOP)
  return (
    <div>
      <table className="w-full table-fixed text-sm" data-testid="usage-models-table">
        <thead>
          <tr>
            <th scope="col" className={`w-[34%] text-left max-sm:w-auto ${HEAD}`}>Model</th>
            <th scope="col" className={`text-left max-sm:hidden ${HEAD}`}>Share</th>
            <th scope="col" className={`w-20 text-right ${HEAD}`}>Tokens</th>
            <th scope="col" className={`w-16 text-right max-sm:hidden ${HEAD}`}>Turns</th>
            {priced ? <th scope="col" className={`w-20 text-right ${HEAD}`}>Cost</th> : null}
          </tr>
        </thead>
        <tbody>
          {shown.map((row) => {
            const name = outerLabel(labels[row.id]) || rowName('model', row)
            const tokens = tokensCell(row)
            const cost = costCell(row)
            const share = total > 0 ? (row.tokens / total) * 100 : 0
            return (
              <tr key={String(row.id)} data-testid={`usage-model-${rowId(row)}`} className="border-t border-line">
                <td className="py-1.5 pr-3">
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="flex shrink-0"><AgentLogo modelId={row.id} size={16} /></span>
                    <span className="truncate text-ink" title={rowId(row)}>{name}</span>
                  </span>
                </td>
                <td className="pr-3 max-sm:hidden">
                  {row.tokens == null ? null : (
                    <span role="img" aria-label={`${Math.round(share)}%`} title={`${Math.round(share)}% of tokens`} className="block h-1 overflow-hidden rounded-[2px] bg-line">
                      <span className="block h-full rounded-[2px] bg-mut" style={{ width: `${share}%` }} />
                    </span>
                  )}
                </td>
                <td className={`${NUMBER} ${tokens.text === MISSING ? 'text-dim' : 'text-ink'}`} title={tokens.tip}>{tokens.text}</td>
                <td className={`${NUMBER} text-mut max-sm:hidden`}>{row.turns.toLocaleString('en-US')}</td>
                {priced ? <td className={`${NUMBER} ${cost.text === MISSING ? 'text-dim' : 'text-mut'}`} title={cost.tip}>{cost.text}</td> : null}
              </tr>
            )
          })}
        </tbody>
      </table>
      {rows.length > TOP ? (
        <button type="button" className="link-btn-quiet mt-2 text-xs" aria-expanded={all} onClick={() => setAll(!all)}>{all ? 'Show less' : `Show ${rows.length - TOP} more`}</button>
      ) : null}
    </div>
  )
}

// 합과 표의 높이를 지켜 기간을 바꿀 때 창의 스크롤이 튀지 않는다
function Loading() {
  return (
    <div role="status">
      <span className="sr-only">Loading model usage</span>
      <div className={`${SUMMARY} mb-8`}><Skeleton className="h-5 w-24" /><Skeleton className="h-10 w-full" /></div>
      {Array.from({ length: TOP }, (_, i) => <div key={i} className="flex h-8 items-center border-t border-line"><Skeleton className="h-3 w-full" /></div>)}
    </div>
  )
}

export default function UsageModels({ summary, now, period, onPeriod }) {
  const { data, error, at, reload } = summary
  const totals = data?.totals || {}
  const tokens = tokensCell(totals)
  const cost = costCell(totals)
  const days = data?.days || []
  return (
    <section data-testid="usage-models" aria-labelledby="usage-models-title" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-baseline gap-2">
          <h3 id="usage-models-title" className="text-sm font-medium text-ink">Models</h3>
          {at ? <span className="text-xs tabular-nums text-dim">{ageText(now - at)}</span> : null}
        </div>
        <SegTabs size="sm" label="Period" value={period} onChange={onPeriod} testId="usage-models-period" options={PERIODS} />
      </div>
      {error ? <ErrorState title="Couldn't load model usage" detail={error} onRetry={reload} /> : null}
      {data && !isEmptyPeriod(data) ? (
        <>
          <div className={SUMMARY}>
            <div>
              <div title={tokens.tip}><span className="text-lg font-medium text-ink">{tokens.text}</span> <span className="text-xs text-dim">tokens</span></div>
              <div className="text-xs tabular-nums text-mut" title={cost.tip}>
                {`${totals.turns.toLocaleString('en-US')} turns`}{totals.cost_usd != null ? ` · ${cost.text}` : ''}
              </div>
              {data.engine?.reporting ? null : <div className="text-xs text-dim">{shareText(totals, false, data.engine?.configured)}</div>}
            </div>
            {days.length > 1 ? <DailyTokens days={days} /> : null}
          </div>
          <ModelTable rows={data.breakdown?.model || []} total={totals.tokens} />
        </>
      ) : data ? <div className="text-dim">No usage in this period</div> : error ? null : <Loading />}
    </section>
  )
}
