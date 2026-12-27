// 검증 표시 - 문제가 있을 때만 서는 `⚠ N` 단추와 그 문제 목록 팝오버(ui-overhaul B5). 경고는 warn, 오류가 하나라도 있으면 err 다 - 억양색은 경고에 쓰지 않는다.
// 문제가 없으면 아무것도 그리지 않는다(옛 늘 보이던 `No issues` 는 정보가 아니라 잡음이었다). 늦게 나타나도 오른쪽 묶음에서 자기 자리만 차지하므로(툴바는 한 줄이다)
// 다른 단추를 밀지 않는다. 모양(채운 원 / 윤곽 원)도 오류와 경고를 가른다 - 색만으로 말하지 않는다.
import { IconAlertCircle, IconErrorFill } from '../icons.jsx'
import { usePopover } from './ToolbarMenus.jsx'

const count = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`

export function IssuesMenu({ errors = [], warnings = [] }) {
  const { open, setOpen, triggerRef, panelRef } = usePopover(null)
  const total = errors.length + warnings.length
  if (!total) return null
  const failing = errors.length > 0
  const Icon = failing ? IconErrorFill : IconAlertCircle
  const name = failing ? `${count(errors.length, 'error')}${warnings.length ? ` and ${count(warnings.length, 'warning')}` : ''}` : count(warnings.length, 'warning')
  return (
    <div className="relative">
      <button ref={triggerRef} type="button" onClick={() => setOpen(!open)} data-testid="issues-button"
        className="btn-ghost btn-sm tabular-nums"
        aria-label={name} title={`${name} — show what needs attention`} aria-expanded={open} aria-controls={open ? 'build-issues' : undefined}>
        <span className={`inline-flex items-center gap-1 ${failing ? 'text-err' : 'text-warn'}`}><Icon size={14} className="shrink-0" /> {total}</span>
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-sticky" onClick={() => setOpen(false)} />
          <div ref={panelRef} className="menu absolute right-0 top-full mt-1 z-dropdown w-[26rem] max-w-[90vw] max-h-72 overflow-y-auto p-2">
            <ul id="build-issues" role="list" aria-label="Validation issues" data-testid="issues-list" className="space-y-1 text-sm">
              {errors.map((e, i) => <li key={'e' + i} className="text-err"><span className="sr-only">Error: </span>{e}</li>)}
              {warnings.map((w, i) => <li key={'w' + i} className="text-mut"><span className="sr-only">Warning: </span>{w}</li>)}
            </ul>
          </div>
        </>
      )}
    </div>
  )
}
