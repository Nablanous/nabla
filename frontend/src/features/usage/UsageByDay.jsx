// Usage 화면(D671)의 날짜별 막대 — 기간의 날마다 한 막대, Chat(엔진 턴)과 runs(Tasks · Routines · 팀)로 나눈다. 두 몫은 무채색 두 단이다(D769).
// 날의 정확한 수는 막대의 툴팁이 든다. 90일이면 날짜 글은 열흘마다 하나만 적는다(막대가 좁아 글이 겹친다).
import { usd } from './usageModel.js'

const CHAT = 'var(--color-mut)'
const RUNS = 'var(--color-edge)'
const H = 112

const dayLabel = (iso) => {
  const d = new Date(iso + 'T00:00:00')
  return Number.isNaN(d.getTime()) ? iso : `${d.getMonth() + 1}/${d.getDate()}`
}

export default function UsageByDay({ days = [] }) {
  const max = Math.max(1, ...days.map((d) => (d.chat_tokens || 0) + (d.run_tokens || 0)))
  const every = days.length > 31 ? 10 : days.length > 14 ? 5 : 1
  return (
    <section className="card p-4 space-y-3" data-testid="usage-by-day">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-base font-medium text-ink">By day</h2>
        <div className="flex gap-3 text-xs text-mut">
          {[['Chat', CHAT], ['Runs', RUNS]].map(([name, color]) => (
            <span key={name} className="inline-flex items-center gap-1.5"><span className="inline-block h-2 w-2 rounded-[1px]" style={{ background: color }} />{name}</span>
          ))}
        </div>
      </div>
      <div className="flex items-end gap-px" style={{ height: H }}>
        {days.map((d) => {
          const chat = d.chat_tokens || 0
          const runs = d.run_tokens || 0
          const costLine = typeof d.cost_usd === 'number' && d.cost_usd > 0 ? `\nAPI cost ${usd(d.cost_usd)}` : ''
          const tip = `${d.date}\nChat ${chat.toLocaleString('en-US')} tokens · ${d.chat_turns} turns\nRuns ${runs.toLocaleString('en-US')} tokens · ${d.run_turns} turns${costLine}`
          return (
            <div key={d.date} className="flex-1 min-w-0 h-full flex flex-col justify-end overflow-hidden" title={tip} data-testid={`usage-day-${d.date}`}>
              {runs > 0 && <div className="w-full rounded-t-[1px]" style={{ height: Math.max(2, Math.round((runs / max) * H)), background: RUNS }} />}
              {chat > 0 && <div className="w-full" style={{ height: Math.max(2, Math.round((chat / max) * H)), background: CHAT }} />}
              {chat + runs === 0 && <div className="w-full h-px bg-line" />}
            </div>
          )
        })}
      </div>
      <div className="flex gap-px">
        {days.map((d, i) => (
          <div key={d.date} className="flex-1 min-w-0 text-center text-2xs text-dim tabular-nums overflow-visible whitespace-nowrap">
            {(days.length - 1 - i) % every === 0 ? dayLabel(d.date) : ''}
          </div>
        ))}
      </div>
    </section>
  )
}
