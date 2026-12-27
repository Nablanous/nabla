// 웹 pane 탭 줄의 `+`(D196) — 누르면 메뉴가 열리고 New browser tab 을 고르면 바로 그 pane 에 웹 칸이 열린다(놓는 규칙은 paneLayout.openBrowserTab).
// Nabla pane 에는 띠가 없어 `+` 도 없다 — Chat 옆의 첫 웹 칸은 ⌘K 의 New browser tab 이 연다(D660, browserBridge.openWebTabBesideChat).
// 메뉴는 HTML 이라 웹 뷰가 덮으므로 여는 동안 뷰를 숨긴다(useEscape 의 덮임 셈). 판 · 줄은 공용 메뉴 부품(`.menu` · `.menu-item`, D662 3 · D710)이다.
import { useEffect, useRef, useState } from 'react'
import IconButton from '../../components/IconButton.jsx'
import { IconPlus } from '../../components/icons.jsx'
import { useEscape } from '../../lib/useEscape.js'
import { openBrowserTab } from './browserBridge.js'

export default function NewTabMenu({ paneId }) {
  const [open, setOpen] = useState(false)
  const wrap = useRef(null)
  const button = useRef(null)
  const item = useRef(null)
  const close = (refocus = true) => {
    setOpen(false)
    if (refocus) button.current?.focus()
  }
  useEscape(() => close(), { enabled: open })
  useEffect(() => {
    if (!open) return undefined
    item.current?.focus()
    const onDown = (event) => { if (!wrap.current?.contains(event.target)) setOpen(false) }
    document.addEventListener('mousedown', onDown, true)
    return () => document.removeEventListener('mousedown', onDown, true)
  }, [open])
  return (
    <div ref={wrap} className="relative shrink-0 mx-1" onBlur={(event) => { if (open && !wrap.current?.contains(event.relatedTarget)) setOpen(false) }}>
      <IconButton ref={button} label="New tab" icon={IconPlus} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)} />
      {open && (
        <div role="menu" aria-label="New tab" className="menu absolute left-0 top-full mt-1 z-popover min-w-44">
          <button ref={item} type="button" role="menuitem"
            className="menu-item"
            onClick={() => { close(false); openBrowserTab(paneId) }}>New browser tab</button>
        </div>
      )}
    </div>
  )
}
