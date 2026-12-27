// 레일 `Terminals`(D491) - 연결(열쇠 · MCP)이 열어 둔 터미널. 에이전트가 열면 아이콘의 수가 늘고 팝오버의 줄을 누르면 그 터미널의 창이 열려 사람이 보고 이어서 칠 수 있다.
// 열린 것이 없으면 **아무것도 그리지 않는다**(`Needs you` 와 같다) - 대부분의 사용자는 이 범위를 켜지 않는다. 사람이 연 터미널 · 러너의 PTY · 로그인 창은 여기 없다(각자의 자리가 있다).
// 줄은 최대 MAX_ROWS 개, 넘치면 `+N more` 가 같은 창을 연다(창 안에 전부 있다).
import { useRef } from 'react'
import RunningArc from '../../components/RunningArc.jsx'
import { IconTerminal } from '../../components/icons.jsx'
import RailItem from '../../components/app/RailItem.jsx'
import RailPopover, { FOCUS_RING } from '../../components/app/RailPopover.jsx'
import { usePopoverItem } from '../../lib/usePopoverItem.js'
import { occludesWebView } from '../browser/browserBridge.js'
import { terminalTurn } from './useAgentTerminals.js'

const MAX_ROWS = 4
const POPOVER_ID = 'agent-terminals-popover'

export default function SidebarTerminals({ rows, onOpen, popover, onPopover }) {
  const list = Array.isArray(rows) ? rows : []
  const btn = useRef(null)
  const { open, shown: visible, toggle, close } = usePopoverItem('terminals', popover, onPopover, { has: list.length > 0 })
  if (!visible) return null
  const shown = list.slice(0, MAX_ROWS)
  const more = list.length - shown.length
  const select = (id) => {
    close()
    btn.current?.focus()
    onOpen?.(id)
  }
  return (
    <>
      <RailItem icon={IconTerminal} label="Terminals" testId="agent-terminals-trigger" badge={{ count: list.length }}
        status={`${list.length} open ${list.length === 1 ? 'terminal' : 'terminals'}`}
        expanded={open} controls={POPOVER_ID} buttonRef={btn} onClick={toggle} occludes={occludesWebView} />
      <RailPopover open={open} anchor={btn} label="Terminals" id={POPOVER_ID} onClose={close}>
        <section aria-label="Terminals" data-testid="agent-terminals" className="w-72 max-w-full p-1">
          <div className="group-label px-2 pb-1 flex items-center gap-2">
            Terminals
            <span aria-live="polite" className="ml-auto tabular-nums text-mut" data-testid="agent-terminals-count">{list.length}</span>
          </div>
          <ul className="space-y-0.5">
            {shown.map((t) => {
              const working = terminalTurn(t) === 'working'
              return (
                <li key={t.id}>
                  <button type="button" data-testid="agent-terminal-row" data-terminal-id={t.id} data-opened-by={t.opened_by}
                    onClick={() => select(t.id)}
                    title={`Opened by ${t.opened_by} — ${working ? 'busy' : 'waiting for input'}. Open to watch or type`}
                    className={`rail-menu-row w-full flex h-7 items-center gap-2 px-2 rounded-md text-left text-xs text-mut hover:text-ink ${FOCUS_RING}`}>
                    <span className="min-w-0 flex-1 truncate">{t.label || 'shell'}</span>
                    <span className="shrink-0 max-w-[40%] truncate text-xs text-dim">{t.opened_by}</span>
                    {working && <RunningArc label="Terminal is busy" />}
                  </button>
                </li>
              )
            })}
          </ul>
          {more > 0 && (
            <button type="button" data-testid="agent-terminals-more" onClick={() => select(list[MAX_ROWS].id)}
              className={`rail-menu-row mt-0.5 w-full px-2 py-1 rounded-md text-left text-xs text-dim hover:text-ink ${FOCUS_RING}`}>
              +{more} more
            </button>
          )}
        </section>
      </RailPopover>
    </>
  )
}
