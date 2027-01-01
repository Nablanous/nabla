// 연 소식 아래에 서는 같은 이의 앞선 소식(D900) - 목록에는 보낸 이마다 마지막 하나만 서므로 며칠 비운 사람은 나머지를 여기서 읽는다.
// 못 읽으면 조용히 비운다(연 소식은 그대로 선다).
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { fmtRowTime } from '../../lib/format.js'
import { fullWhen } from '../../lib/fullWhen.js'
import { earlierReports, newsLine } from '../../lib/inboxNews.js'
import { Button } from '../ui/index.js'

const SHOWN = 5

export default function EarlierReports({ report, onOpen }) {
  const [rows, setRows] = useState([])
  const [all, setAll] = useState(false)
  const { id, received_at } = report
  const sender = report.sender.id
  useEffect(() => {
    let stale = false
    api.senderReports(sender).then(({ reports }) => {
      if (!stale) setRows(earlierReports(reports, { id, received_at }))
    }, () => {})
    return () => { stale = true }
  }, [id, received_at, sender])
  if (!rows.length) return null
  // 마지막으로 읽은 소식보다 뒤에 온 것만 굵다 - 그보다 앞의 것은 읽지 않고 지나갔다
  const read = rows.findIndex((row) => row.state !== 'unread')
  const fresh = read < 0 ? rows.length : read
  const shown = all ? rows : rows.slice(0, SHOWN)
  return (
    <section aria-label="Earlier reports" className="border-t border-line pt-3" data-testid="earlier-reports">
      <ul className="-mx-2">
        {shown.map((row, i) => (
          <li key={row.id}>
            <button type="button" className="flex w-full items-baseline gap-3 rounded-md px-2 py-1 text-left text-sm hover:bg-hover" data-testid="earlier-report" data-report-id={row.id}
              title={fullWhen(row.received_at)} onClick={() => onOpen(row.id)}>
              <span className="w-12 shrink-0 text-xs tabular-nums text-dim">{fmtRowTime(row.received_at)}</span>
              <span className={`min-w-0 truncate ${i < fresh ? 'font-semibold text-ink' : 'text-mut'}`}>{newsLine(row)}{i < fresh && <span className="sr-only">, unread</span>}</span>
            </button>
          </li>
        ))}
      </ul>
      {rows.length > shown.length && <Button variant="ghost" size="sm" className="-ml-1" onClick={() => setAll(true)}>Show {rows.length - shown.length} more</Button>}
    </section>
  )
}
