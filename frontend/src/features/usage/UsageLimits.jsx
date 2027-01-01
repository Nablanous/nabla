// 사용량 창의 Accounts(D724) - 구독 계정마다 한 칸이다. 다 찬 한도는 접는다(D198).
// 메일은 없다(D703) - 레일이 여는 바깥 표면이고, 계정의 메일과 고치는 단추는 Usage 탭이 맡는다.
import AgentAvatar from '../../components/AgentAvatar.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import { UsageBar } from '../../components/UsageParts.jsx'
import { ErrorState } from '../../components/ui/index.js'
import { formatResetDuration, isExhausted, percentText, PROBLEM_HINT, PROBLEM_LABEL, resetMs, severityOf, spendText, UNKNOWN_TEXT } from '../../lib/usageBar.js'
import { ageText, limitTone } from './usageModel.js'

const HINT_BY_LABEL = Object.fromEntries(Object.entries(PROBLEM_LABEL).map(([k, label]) => [label, PROBLEM_HINT[k]]))
const WARN_LABELS = new Set([PROBLEM_LABEL['plan-inactive'], PROBLEM_LABEL.refused, PROBLEM_LABEL['limit-reached']])

const COLUMNS = 'grid items-center gap-x-2.5 gap-y-1.5 text-xs grid-cols-[minmax(6.5rem,max-content)_minmax(1.5rem,1fr)_2.25rem_6.5rem] max-sm:grid-cols-[5.5rem_minmax(1.5rem,1fr)_2.25rem_3.25rem]'

function Until({ word, at, now, spend }) {
  const left = Number.isFinite(at) ? formatResetDuration(at - now) : ''
  return (
    <>
      <span className="whitespace-nowrap text-right tabular-nums text-dim">
        {left ? <span className="max-sm:sr-only">{left === 'now' ? word : `${word} in`} </span> : null}{left}
      </span>
      {spend ? <span data-testid="usage-window-spend" className="col-span-3 col-start-2 truncate tabular-nums text-dim">{spend}</span> : null}
    </>
  )
}

function Limit({ w, stale, now }) {
  const name = w.label || w.id
  const severity = severityOf(w)
  return (
    <>
      <span className="truncate text-mut" title={name}>{name}</span>
      <UsageBar percent={w.percent} severity={severity} track="bg-line" className={stale ? 'w-full opacity-50' : 'w-full'} />
      <span className={`text-right tabular-nums ${limitTone(severity, stale)}`}>{percentText(w.percent, 'used')}</span>
      <Until word="Resets" at={resetMs(w)} now={now} spend={spendText(w)} />
    </>
  )
}

const limits = (list, row, now) => list.map((w, i) => <Limit key={`${w.id || w.label || i}:${w.scope_model || ''}`} w={w} stale={row.stale} now={now} />)

/** 한 계정의 한도 줄들 - 이름 · 막대 · 쓴 만큼 · 다시 차는 때(Providers 의 상세가 쓴다) */
export function LimitLines({ windows, stale = false, now = Date.now() }) {
  return <div className={COLUMNS}>{limits(windows, { stale }, now)}</div>
}

function Account({ row, now }) {
  const open = row.blocked ? [] : row.windows.filter((w) => !isExhausted(w))
  const folded = row.blocked ? row.windows : row.windows.filter(isExhausted)
  const measured = row.line || row.expired
  // 막힌 까닭 하나가 왼쪽, 보이는 값의 나이가 오른쪽 끝이다(까닭이 없으면 나이의 글이 줄을 차지한다)
  const problem = row.state.reason || (measured && row.state.label) || ''
  const { note, age } = row.state
  const shared = Array.isArray(row.agents) && row.agents.length > 1 ? `Shared by ${row.agents.join(' · ')}` : ''
  return (
    <li data-testid={`usage-popover-row-${row.id}`} className="min-w-0 space-y-2 rounded-xl border border-line px-3.5 py-3">
      <div className="flex h-6 min-w-0 items-center gap-2">
        <AgentAvatar agentRef={row.vendor || row.id} size={18} />
        <span className="truncate font-medium text-ink">{!row.tag && row.label ? `${row.name} (${row.label})` : row.title || row.name}</span>
        {row.plan ? <span className="min-w-8 truncate text-xs text-dim">{row.plan}</span> : null}
        {row.line ? (
          <span className="ml-auto shrink-0 text-xs text-dim">
            <span data-testid={`usage-popover-percent-${row.id}`} className={`text-lg font-medium tabular-nums ${limitTone(row.severity, row.stale)}`}>{percentText(row.percent, 'used')}</span> used
          </span>
        ) : row.expired ? (
          <span data-testid={`usage-popover-unknown-${row.id}`} className="ml-auto shrink-0 text-lg font-medium text-dim" title={row.state.label}>{UNKNOWN_TEXT}</span>
        ) : (
          <span className={`ml-auto shrink-0 text-xs ${['empty', 'waiting'].includes(row.state.kind) ? 'text-dim' : row.state.label === PROBLEM_LABEL.unavailable ? 'text-err' : WARN_LABELS.has(row.state.label) ? 'font-medium text-warn' : 'text-ink'}`}
            title={HINT_BY_LABEL[row.state.label] || undefined}>
            {row.state.label}
          </span>
        )}
      </div>
      {shared ? <div data-testid={`usage-popover-shared-${row.id}`} className="truncate text-xs text-dim" title={shared}>{shared}</div> : null}
      {problem || note ? (
        <div data-testid="usage-popover-reason" className="flex min-w-0 items-baseline gap-3 text-xs text-mut">
          <span className="min-w-0 truncate" title={problem || note}>{problem || note}</span>
          {problem && age ? <span className="ml-auto shrink-0 tabular-nums text-dim" title={note}>{age}</span> : null}
        </div>
      ) : null}
      {row.blocked ? (
        <div data-testid={`usage-popover-blocked-${row.id}`} className={COLUMNS}>
          <span className="truncate text-err">All limits used</span>
          <UsageBar percent={100} severity="critical" track="bg-line" className="col-span-2 w-full" />
          <Until word="Usable" at={row.usableAt} now={now} spend={row.windows.map(spendText).find(Boolean)} />
        </div>
      ) : open.length > 0 ? <div className={COLUMNS}>{limits(open, row, now)}</div> : null}
      {folded.length > 0 ? (
        <details data-testid={`usage-popover-exhausted-${row.id}`}>
          <summary className="w-fit cursor-pointer select-none text-xs text-dim hover:text-ink">
            {row.blocked ? `Show ${folded.length} ${folded.length === 1 ? 'limit' : 'limits'}` : `${folded.length} used up`}
          </summary>
          <div className={`mt-2 ${COLUMNS}`}>{limits(folded, row, now)}</div>
        </details>
      ) : null}
    </li>
  )
}

export default function UsageLimits({ rows, snap, now, onRetry }) {
  const ages = rows.map((r) => r.ageSeconds).filter(Number.isFinite)
  return (
    <section data-testid="usage-accounts-section" aria-labelledby="usage-accounts-title" className="space-y-2.5">
      <div className="flex items-baseline gap-2">
        <h3 id="usage-accounts-title" className="text-sm font-medium text-ink">Accounts</h3>
        {snap.at ? <span className="text-xs tabular-nums text-dim">{ageText(ages.length ? Math.min(...ages) * 1000 : now - snap.at)}</span> : null}
      </div>
      {rows.length > 0 ? (
        <ul className="grid gap-3 min-[860px]:grid-cols-2">{rows.map((r) => <Account key={r.id} row={r} now={now} />)}</ul>
      ) : snap.error && !snap.data ? <ErrorState title="Couldn't load limits" detail={snap.error} onRetry={onRetry} />
        : snap.loaded ? <div className="text-dim">No usage data yet</div>
          : <SkeletonLines rows={4} label="Loading limits" />}
    </section>
  )
}
