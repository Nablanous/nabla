// 한 기억의 옛 판들(D545) - temporal 계층이 켜진 설치에서만 읽힌다(꺼져 있으면 서버가 409 와 까닭 한 문장을 주고 그 문장이 오류 줄이 된다). 본문이 지워진 판은 비어 있다고 말한다.
// 개인 기억(`/api/memory`)과 팀 기억(`/api/team-memory`)의 응답 모양이 같아 읽는 길 `load(id, offset)` 만 갈아 끼운다.
import { useEffect, useState } from 'react'
import ActivityIndicator from './ActivityIndicator.jsx'
import { errorText } from '../lib/errorText.js'
import { fmtWhen } from '../lib/format.js'
import { fullWhen } from '../lib/fullWhen.js'
import { memoryStatusLabel } from '../lib/memoryCopy.js'

export default function MemoryHistory({ id, load }) {
  const [rows, setRows] = useState(null)
  const [page, setPage] = useState({ total: 0, next: null, complete: true })
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const take = (out, earlier) => {
    const seen = new Set(earlier.map((r) => r.revision_id))         // 읽는 사이 새 판이 생기면 뒤 쪽이 밀려 겹칠 수 있다
    setRows([...earlier, ...(Array.isArray(out?.revisions) ? out.revisions : []).filter((r) => !seen.has(r.revision_id))])
    setPage({ total: Number(out?.total) || 0, next: out?.next_offset ?? null, complete: out?.history_complete !== false })
  }
  useEffect(() => {
    let live = true
    load(id)
      .then((out) => { if (live) take(out, []) })
      .catch((e) => { if (live) setErr(errorText(e, { doing: 'load the history' })) })
    return () => { live = false }
  }, [id, load])
  const older = () => {
    setBusy(true)
    setErr(null)
    load(id, page.next)
      .then((out) => take(out, rows))
      .catch((e) => setErr(errorText(e, { doing: 'load older versions' })))
      .finally(() => setBusy(false))
  }
  if (!rows) return err ? <p role="alert" className="text-xs text-err">{err.line}</p> : <ActivityIndicator label="Loading history" className="text-xs text-dim" />
  return (
    <ol className="space-y-1.5 text-xs text-mut" data-testid="memory-history">
      {rows.map((r) => (
        <li key={r.revision_id} data-testid="memory-history-row" className={r.invalidated_at ? 'text-dim' : 'text-ink'}>
          <span className="whitespace-pre-wrap break-words">{r.body ?? 'Text removed'}</span>
          <span className="block tabular-nums" title={fullWhen(r.recorded_at)}>
            {memoryStatusLabel(r.status)} · saved {fmtWhen(r.recorded_at) || r.recorded_at}
            {r.valid_from ? ` · true from ${fmtWhen(r.valid_from) || r.valid_from}` : ''}
            {r.valid_to ? ` until ${fmtWhen(r.valid_to) || r.valid_to}` : ''}
          </span>
        </li>
      ))}
      {err && <li role="alert" className="text-err">{err.line}</li>}
      {page.next != null && (
        <li className="flex items-center gap-2">
          <button type="button" className="btn-secondary btn-sm" data-testid="memory-history-older" disabled={busy} onClick={older}>{busy ? 'Loading…' : 'Show older versions'}</button>
          <span className="tabular-nums" data-testid="memory-history-count">{rows.length} of {page.total}</span>
        </li>
      )}
      {page.next == null && !page.complete && <li className="text-dim">Earlier changes were not kept.</li>}
    </ol>
  )
}
