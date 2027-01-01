import { useEffect, useState } from 'react'
import AgentFace from './AgentFace.jsx'
import { workElapsed, workingNow, workLabel } from './roomModel.js'

export default function RoomWork({ rows, faceOf, onSelect }) {
  const running = workingNow(rows)
  const [now, setNow] = useState(Date.now)
  const live = running.length > 0
  useEffect(() => {
    if (!live) return undefined
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [live])
  if (!live) return null
  const shown = running.slice(0, 3)
  return (
    <div className="room-work" data-several={shown.length > 1 || undefined} data-testid="room-work">
      {shown.map((row) => (
        <button type="button" key={row.source + row.id} className="btn-ghost btn-sm" aria-label={workLabel(row)} title={workLabel(row)} onClick={() => onSelect(row)}>
          <AgentFace face={faceOf(row)} size={16} />
          <span className="truncate flex-1 text-left">{workLabel(row)}</span>
          <time aria-hidden="true" dateTime={row.startedAt} className="shrink-0 tabular-nums">{workElapsed(row.startedAt, now)}</time>
        </button>
      ))}
      {running.length > 3 && <span className="shrink-0">and {running.length - 3} more</span>}
    </div>
  )
}
