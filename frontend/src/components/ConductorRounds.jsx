// 동적 팀(D644)의 run — 지휘자마다 한 줄: 회차마다 고른 패턴과 부른 멤버, 풀에서 실제로 실행된 멤버 수. 중첩한 동적 팀은 블록 이름을 붙인다.
// 고정 팀 · 옛 run 은 스냅샷에 `meta.expansion.conductors` 가 없어 그리지 않는다. Runs 상세와 실행 요약(Team · Studio)이 같이 쓴다.
import { roleTitle } from '../lib/chatStatus.js'
import { humanizeId } from '../lib/format.js'
import { conductorRounds } from '../lib/orchestration.js'

export default function ConductorRounds({ run, roster = [], className = '' }) {
  const plans = conductorRounds(run)
  if (!plans.length) return null
  const nodes = run.structure?.graph?.nodes || []
  const title = (id) => roleTitle(nodes.find((n) => n.id === id) || { id }, roster)
  return (
    <div className={className}>
      {plans.map((plan) => (
        <div key={plan.conductor} data-testid="conductor-rounds" className="text-xs text-dim flex items-center gap-x-1.5 gap-y-0.5 flex-wrap">
          <span className="font-medium text-mut">Conductor{plan.block && <span className="font-normal"> ({humanizeId(plan.block)})</span>}</span>
          {plan.rounds.map((r, i) => (
            <span key={i} data-testid="conductor-round">
              {i > 0 && '· '}{r.pattern || 'round'}{r.members.length > 0 && ` → ${r.members.map(title).join(', ')}`}
            </span>
          ))}
          <span data-testid="conductor-pool-use">· {plan.used} of {plan.total} agents used</span>
        </div>
      ))}
    </div>
  )
}
