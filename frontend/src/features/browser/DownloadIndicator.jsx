// 내려받기 표시(BT3, PRD §4.1 8 · §6.7) — 첫 웹 pane 의 탭 줄 오른쪽 끝(D660). 웹 pane 이 없으면(`floating`) 창 아래 가운데에 뜨고 목록은 위로 연다.
// 이번 실행에 저장 창에서 자리를 고른 내려받기가 없으면 그리지 않는다. 열면
// 목록이다 — 받는 중이면 진행과 Cancel, 끝났으면 Show in folder(폴더에서 보이기 — 받은 파일을 열지 않는다)와 목록에서 빼기. 목록은
// HTML 이라 웹 뷰가 그 위를 덮으므로 여는 동안 뷰를 숨긴다(useEscape 의 덮임 셈). 경로는 셸이 쥐고 여기에는 이름만 온다.
import { useEffect, useRef, useState } from 'react'
import IconButton from '../../components/IconButton.jsx'
import { IconDownload, IconX } from '../../components/icons.jsx'
import { useEscape } from '../../lib/useEscape.js'
import { browserCall } from './browserBridge.js'

const LIST_ID = 'browser-downloads'
// 자리 둘 — 띠 안(목록은 아래로, 오른쪽 끝에 맞춘다)과 창 아래 가운데에 뜬 판(토스트가 자리가 없을 때 서는 곳 · 목록은 위로)
const PLACES = {
  strip: { wrap: 'relative shrink-0 mr-1', list: 'right-0 top-full mt-1' },
  floating: { wrap: 'fixed bottom-5 left-1/2 -translate-x-1/2 z-popover card shadow-popover p-0.5', list: 'left-1/2 -translate-x-1/2 bottom-full mb-2' },
}

export function fmtBytes(n) {
  if (!Number.isFinite(n) || n < 0) return ''
  if (n < 1024) return `${n} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let v = n / 1024
  let i = 0
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v >= 10 ? Math.round(v) : v.toFixed(1)} ${units[i]}`
}

// 한 줄의 상태 글 — 받는 중이면 진행(전체를 모르면 받은 양만)
export function downloadStatus(row) {
  if (row.state === 'completed') return 'Done'
  if (row.state === 'cancelled') return 'Cancelled'
  if (row.state === 'failed') return 'Failed'
  if (row.total > 0) return `${Math.min(100, Math.floor((row.received / row.total) * 100))}% · ${fmtBytes(row.received)} of ${fmtBytes(row.total)}`
  return row.received > 0 ? fmtBytes(row.received) : 'Starting'
}

export default function DownloadIndicator({ downloads, floating = false }) {
  const place = floating ? PLACES.floating : PLACES.strip
  const [open, setOpen] = useState(false)
  const wrap = useRef(null)
  const button = useRef(null)
  const active = downloads.filter((row) => row.state === 'progressing').length
  const close = (refocus = true) => {
    setOpen(false)
    if (refocus) button.current?.focus()
  }
  useEscape(() => close(), { enabled: open && downloads.length > 0 })
  useEffect(() => {
    if (!open) return undefined
    const onDown = (event) => { if (!wrap.current?.contains(event.target)) setOpen(false) }
    document.addEventListener('mousedown', onDown, true)
    return () => document.removeEventListener('mousedown', onDown, true)
  }, [open])
  useEffect(() => { if (!downloads.length) setOpen(false) }, [downloads.length])
  if (!downloads.length) return null
  const act = (row, action) => browserCall('download', row.id, action)
  return (
    <div ref={wrap} className={place.wrap} data-testid="download-indicator">
      <button ref={button} type="button" onClick={() => setOpen((o) => !o)}
        aria-label={active ? `Downloads, ${active} in progress` : 'Downloads'} title="Downloads"
        aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? LIST_ID : undefined}
        className={`icon-btn flex items-center gap-1 ${active ? 'text-ink' : ''}`}>
        <IconDownload size={14} />
        {active > 0 && <span className="text-2xs tabular-nums">{active}</span>}
      </button>
      {open && (
        <div id={LIST_ID} role="dialog" aria-label="Downloads" data-testid="download-list"
          className={`absolute ${place.list} z-popover w-80 max-w-[90vw] max-h-[60vh] overflow-y-auto p-1 rounded-md border border-line2 bg-panel2 shadow-popover`}>
          {downloads.map((row) => (
            <div key={row.id} className="flex items-center gap-2 px-2 py-1.5" data-testid="download-row">
              <div className="flex-1 min-w-0">
                <div className="text-sm text-ink truncate" title={row.name}>{row.name}</div>
                <div className={`text-xs tabular-nums ${row.state === 'failed' ? 'text-err' : 'text-dim'}`}>{downloadStatus(row)}</div>
              </div>
              {row.state === 'progressing' && (
                <button type="button" className="btn-secondary btn-sm shrink-0" aria-label={`Cancel ${row.name}`}
                  onClick={() => act(row, 'cancel')}>Cancel</button>
              )}
              {row.state === 'completed' && (
                <button type="button" className="btn-secondary btn-sm shrink-0" aria-label={`Show ${row.name} in folder`}
                  onClick={() => act(row, 'show')}>Show in folder</button>
              )}
              {row.state !== 'progressing' && (
                <IconButton label={`Remove ${row.name} from the list`} icon={IconX} size={12} className="shrink-0"
                  onClick={() => act(row, 'dismiss')} />
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
