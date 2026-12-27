// 사용량 창의 Agents(D724) - 에이전트마다 걸리는 한도와, Models 에서 고른 기간에 Chat 과 실행으로 쓴 토큰이다.
import { useMemo } from 'react'
import AgentAvatar, { HarnessMark } from '../../components/AgentAvatar.jsx'
import AgentLogo from '../../components/AgentLogo.jsx'
import { isPlatformMark } from '../../components/BrandMark.jsx'
import HarnessLogo from '../../components/HarnessLogo.jsx'
import Skeleton from '../../components/Skeleton.jsx'
import { useLiveRegistry } from '../../lib/liveData.js'
import { agentRows } from '../../lib/usageAgents.js'
import { PERIODS, limitTone, usedLine } from './usageModel.js'

function Face({ row, doc }) {
  if (doc || isPlatformMark(row.id)) return <AgentAvatar agent={doc} agentRef={row.id} size={16} />
  if (row.vendor) return <HarnessLogo agentRef={row.vendor} size={16} />
  return <AgentLogo modelId={row.model} size={16} />
}

function Agent({ row, doc, used, loading }) {
  const { limit } = row
  const line = used ? usedLine(row.use) : null
  return (
    <li data-testid={`usage-agent-row-${row.id}`} className="flex min-w-0 gap-2">
      <span className="mt-0.5 flex h-4 shrink-0"><Face row={row} doc={doc} /></span>
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-baseline gap-2">
          <span className="truncate text-ink" title={row.detail || undefined}>{row.name}</span>
          <HarnessMark agent={doc} agentRef={row.id} className="self-center" />
          {limit?.unknown ? (
            <span data-testid={`usage-agent-unknown-${row.id}`} className="ml-auto shrink-0 text-xs tabular-nums text-dim" title={limit.title}>{limit.text}</span>
          ) : limit ? (
            <span data-testid={`usage-agent-limit-${row.id}`} className={`ml-auto shrink-0 text-xs tabular-nums ${limitTone(limit.severity, limit.stale)}`} title={limit.title}>
              {`${limit.text} used`}
            </span>
          ) : null}
        </div>
        {limit?.note ? <div data-testid={`usage-agent-note-${row.id}`} className="truncate text-xs text-mut">{limit.note}</div> : null}
        {line ? <div data-testid={`usage-agent-tokens-${row.id}`} className="truncate text-xs tabular-nums text-dim" title={line.tip}>{line.text}</div>
          : loading ? <Skeleton className="my-0.5 h-3 w-20" /> : null}
      </div>
    </li>
  )
}

export default function UsageAgents({ snap, now, summary, period }) {
  const { roster } = useLiveRegistry()
  const docs = useMemo(() => new Map((Array.isArray(roster) ? roster : []).filter((a) => a && a.id).map((a) => [a.id, a])), [roster])
  const used = summary.data?.breakdown?.agent
  const rows = useMemo(() => agentRows(snap.data, { now, at: snap.at || null, used }), [snap.data, snap.at, now, used])
  return (
    <section data-testid="usage-agents" aria-labelledby="usage-agents-title" className="space-y-2.5">
      <div className="flex items-baseline gap-2">
        <h3 id="usage-agents-title" className="text-sm font-medium text-ink">Agents</h3>
        <span data-testid="usage-agents-period" className="text-xs text-dim">{PERIODS.find((p) => p.value === period)?.label}</span>
      </div>
      {rows.length === 0 ? <div className="text-dim">No agents yet</div> : (
        <ul className="grid gap-x-8 gap-y-3 min-[860px]:grid-cols-2">{rows.map((r) => <Agent key={r.id} row={r} doc={docs.get(r.id)} used={Boolean(summary.data)} loading={!summary.error} />)}</ul>
      )}
    </section>
  )
}
