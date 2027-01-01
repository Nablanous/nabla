// Usage 화면(D671)의 타일 넷 — 토큰 · 턴 · API 비용 · 오늘의 지출. 로딩 중에는 같은 자리의 뼈대 넷이고 `Unknown` 글을 쓰지 않는다.
// 엔진이 아직 턴을 보고하지 않았으면(포크 계약 4.3b) 토큰 타일이 `Chat turns are not counted yet.`, 턴 타일이 `From runs, Tasks and Routines` 를 말한다.
// 채팅 엔진이 아예 없는 판(`engine.configured` 가 false)에는 토큰 타일도 `From runs, Tasks and Routines` 다 - 셀 Chat 이 없다.
import Skeleton from '../../components/Skeleton.jsx'
import { MISSING, TIPS, compact, costCell, shareText, turnsText, usd } from './usageModel.js'

function Tile({ label, value, sub, tip, testId }) {
  return (
    <div className="card p-4 min-w-0" data-testid={testId}>
      <div className="text-xs font-medium text-mut">{label}</div>
      <div className={`mt-1.5 text-2xl leading-7 font-medium tracking-tight tabular-nums truncate ${value === MISSING ? 'text-dim' : 'text-ink'}`} title={tip}>{value}</div>
      <div className="mt-1.5 text-xs text-dim truncate" title={sub}>{sub}</div>
    </div>
  )
}

export function UsageTilesSkeleton() {
  // 실제 Tile 의 줄 높이와 여백(`text-xs` · `mt-1.5 text-2xl leading-7` · `mt-1.5 text-xs`)을 그대로 써서 자료가 올 때 아래 묶음이 뛰지 않게 한다
  return (
    <div className="grid gap-3 grid-cols-2 xl:grid-cols-4" data-testid="usage-tiles-loading" aria-hidden="true">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="card p-4 min-w-0">
          <div className="text-xs font-medium flex items-center"><span className="invisible select-none">&#8203;</span><Skeleton className="h-3 w-16" /></div>
          <div className="mt-1.5 text-2xl leading-7 flex items-center"><span className="invisible select-none">&#8203;</span><Skeleton className="h-7 w-24" /></div>
          <div className="mt-1.5 text-xs flex items-center"><span className="invisible select-none">&#8203;</span><Skeleton className="h-3 w-32" /></div>
        </div>
      ))}
    </div>
  )
}

export default function UsageTiles({ summary, spend, spendFailed }) {
  const totals = summary?.totals || {}
  const reporting = !!summary?.engine?.reporting
  const configured = summary?.engine?.configured !== false
  const tokensTip = totals.tokens == null ? TIPS.noTokens
    : `${totals.tokens.toLocaleString('en-US')} tokens${totals.floor_turns > 0 ? `. ${TIPS.floor}` : ''}`
  const cost = costCell(totals)
  const spent = typeof spend?.spent_usd === 'number' ? spend.spent_usd : null
  const cap = typeof spend?.cap_usd === 'number' ? spend.cap_usd : null
  return (
    <div className="grid gap-3 grid-cols-2 xl:grid-cols-4" data-testid="usage-tiles">
      <Tile testId="usage-tile-tokens" label="Tokens" value={compact(totals.tokens)} tip={tokensTip} sub={shareText(totals, reporting, configured)} />
      <Tile testId="usage-tile-turns" label="Turns" value={(totals.turns ?? 0).toLocaleString('en-US')} sub={turnsText(totals, reporting)} />
      <Tile testId="usage-tile-cost" label="API cost" value={cost.text} tip={cost.tip} sub="Nabla's model prices" />
      <Tile testId="usage-tile-spend" label="Spend today" value={spent == null ? MISSING : usd(spent)}
        tip={spent == null && spendFailed ? TIPS.spend : undefined}
        sub={cap == null ? 'Daily cap' : `of ${usd(cap)} daily cap`} />
    </div>
  )
}
