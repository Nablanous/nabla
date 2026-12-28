// Agents 머리줄의 메뉴 — `Add agent ▾`(주 동작) · `Add agent team ▾`(보조, Agent Hub)와 `⋯`(Rescan)가 한 부품을 쓴다(UI5, PRD 9.1 · L1: 머리줄 오른쪽 끝에 주 동작 하나).
// 모양과 키보드는 build/ToolbarMenus.jsx 의 OverflowMenu 와 같다: 트리거 아래에 열리고, Esc(useEscape 스택의 맨 위 한 겹) · 바깥 누르기 · 항목 고르기로
// 닫히며, 닫히면 포커스가 트리거로 돌아온다. 위 · 아래 · Home · End 로 항목을 오가고(꺼진 항목은 건너뛴다) 트리거에서 ↓ 를 누르면 열린다.
// 바깥 누르기는 ToolbarMenus 처럼 화면을 덮는 막이 아니라 document 의 pointerdown(capture)으로 잡는다(InfoTip 의 고정 카드와 같은 길) - 막은 sticky 머리줄의
// 쌓임 맥락 안에 갇혀서 같은 층의 다른 sticky 머리(Agent Teams)보다 뒤로 그려질 수 있다.
// 항목은 `{ id, label, onSelect, testId?, title?, icon?, leading?, trailing?, disabled?, checked?, danger? }`. 항목을 고르면 메뉴가 닫히고 포커스를 트리거로 돌린 **뒤에** onSelect 를 부른다 - 그 안에서
// 창이 열리면 Modal 이 연 자리(트리거)를 기억해 닫을 때 거기로 돌려준다. `leading` 은 아이콘 자리에 서는 얼굴(로고 등 — 16px 칸)이고 `icon` 보다 먼저다.
// `checked` 를 주면(참 · 거짓) 그 항목은 하나를 고르는 `menuitemradio` 다.
// 이름 없는 나눔은 `{ type: 'separator', id }` 이다(선 하나 - 그 뒤의 항목이 새 묶음이다). 묶음 머리는 `{ type: 'heading', id, label }` 이다 - 그 뒤의 항목들이 한 묶음(`role="group"`)이 되고 다음 머리나 끝까지 간다. 머리는 누를 수 없다(항목이 아니라서 화살표 이동에도 안 잡힌다).
// 트리거 아래에 판이 들어갈 자리가 창에 없고 위에는 있으면 위로 연다 - 표의 마지막 줄에 선 메뉴(Routines 의 줄 메뉴)가 창 밖으로 잘리지 않게.
// D662 3 · 4 - 판 · 줄 · 묶음 이름 · 나눔은 공용 메뉴 부품(`.menu` · `.menu-item` · `.menu-label` · `.menu-sep`)이다. `danger: true` 인 항목(Remove agent… 같은)은 `.menu-item.danger` 다.
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import IconButton from './IconButton.jsx'
import { IconChevronDown, IconMore } from './icons.jsx'
import { useEscape } from '../lib/useEscape.js'

const ENTRIES = '[role^="menuitem"]:not([disabled])'

// 머리를 만나면 새 묶음을 연다. 머리 앞의 항목들은 이름 없는 첫 묶음이다
function sectionsOf(list) {
  const out = [{ label: null, id: 'first', items: [] }]
  for (const item of list) {
    if (item.type === 'heading') out.push({ label: item.label, id: item.id || item.label, items: [] })
    else if (item.type === 'separator') out.push({ label: null, sep: true, id: item.id || `sep-${out.length}`, items: [] })
    else out[out.length - 1].items.push(item)
  }
  return out.filter((s) => s.items.length)
}

/** variant — 'primary'(글자 버튼 + 화살표) | 'secondary'(보조 글자 버튼 + 화살표) | 'icon'(`⋯` 아이콘 버튼) | 'caret'(화살표만 든 아이콘 버튼 - 주 동작 곁의 다른 길 메뉴, D747).
 *  label 은 메뉴의 이름이자 트리거의 이름이다. busy 는 트리거에 aria-busy 만 단다. size 'sm' 은 글자 버튼을 작은 단추(`.btn-sm`)로 둔다(입력칸의 줄, D766).
 *  트리거가 지금 값을 보이면 메뉴의 이름은 `menuLabel`, 트리거의 접근 이름은 `aria-label` 로 따로 준다. align — 판을 트리거의 어느 끝에 맞추나(`right` · `left`).
 *  long — 긴 이름 둘이 한 줄에 서는 메뉴다(조직과 그 컴퓨터, D885): 판이 넓고, 글자 버튼은 선 자리보다 넓어지지 않고 안의 글이 준다. */
export default function AgentsHeaderMenu({ testId, label, items, variant = 'icon', size = 'md', title = undefined, busy = false, disabled = false, align = 'right', long = false, menuLabel = label, 'aria-label': triggerLabel = undefined, onOpenChange }) {
  const [open, setOpen] = useState(false)
  const [up, setUp] = useState(false)
  const triggerRef = useRef(null)
  const wrapRef = useRef(null)
  const panelRef = useRef(null)
  const menuId = useId()
  const list = (items || []).filter(Boolean)
  const sections = sectionsOf(list)

  const close = (refocus = true) => { setOpen(false); if (refocus) triggerRef.current?.focus() }
  useEscape(() => close(), { enabled: open })
  useLayoutEffect(() => {
    if (!open || !onOpenChange) return
    onOpenChange(true)
    return () => onOpenChange(false)
  }, [open, onOpenChange])
  // 열 때마다 판의 높이와 트리거의 자리로 위 · 아래를 다시 정한다(그리기 전에 - 깜빡이지 않게)
  useLayoutEffect(() => {
    if (!open || !panelRef.current || !triggerRef.current) return
    const height = panelRef.current.offsetHeight + 8
    const box = triggerRef.current.getBoundingClientRect()
    setUp(window.innerHeight - box.bottom < height && box.top > height)
  }, [open])
  // 열리면 첫 (꺼지지 않은) 항목으로 포커스 - 판이 자리를 잡기 전에 스크롤을 끌지 않게 preventScroll
  useEffect(() => { if (open) panelRef.current?.querySelector(ENTRIES)?.focus({ preventScroll: true }) }, [open])
  // 바깥을 누르면 닫는다 - 포커스는 누른 곳이 가져간다
  useEffect(() => {
    if (!open) return undefined
    const onDown = (e) => { if (!wrapRef.current?.contains(e.target)) setOpen(false) }
    document.addEventListener('pointerdown', onDown, true)
    return () => document.removeEventListener('pointerdown', onDown, true)
  }, [open])

  const choose = (item) => { close(); item.onSelect?.() }
  const onPanelKey = (e) => {
    const entries = [...(panelRef.current?.querySelectorAll(ENTRIES) || [])]
    const i = entries.indexOf(document.activeElement)
    const to = { ArrowDown: (i + 1) % entries.length, ArrowUp: (i - 1 + entries.length) % entries.length, Home: 0, End: entries.length - 1 }[e.key]
    if (to != null && entries.length) { e.preventDefault(); entries[to].focus() }
    else if (e.key === 'Tab') close(false)
  }
  const onTriggerKey = (e) => {
    if (e.key === 'ArrowDown' && !open) { e.preventDefault(); setOpen(true) }
  }
  const aria = { 'aria-haspopup': 'menu', 'aria-expanded': open, 'aria-controls': open ? menuId : undefined, 'aria-busy': busy || undefined }

  return (
    <div className="relative flex items-center" ref={wrapRef}>
      {variant === 'primary' || variant === 'secondary' ? (
        <button ref={triggerRef} type="button" onClick={() => setOpen(!open)} onKeyDown={onTriggerKey}
          disabled={disabled} className={`${variant === 'primary' ? 'btn-primary' : 'btn-secondary'}${size === 'sm' ? ' btn-sm' : ''}${long ? ' min-w-0' : ''}`} data-testid={testId} title={title} aria-label={triggerLabel} {...aria}>
          {label} <IconChevronDown size={12} />
        </button>
      ) : (
        <IconButton ref={triggerRef} label={label} title={title} icon={variant === 'caret' ? IconChevronDown : IconMore} size="md" onClick={() => setOpen(!open)}
          disabled={disabled} onKeyDown={onTriggerKey} data-testid={testId} {...aria} />
      )}
      {open && (
        <div ref={panelRef} id={menuId} role="menu" aria-label={menuLabel} onKeyDown={onPanelKey}
          className={`menu absolute ${align === 'left' ? 'left-0' : 'right-0'} ${up ? 'bottom-full mb-1' : 'top-full mt-1'} z-dropdown ${long ? 'w-72' : 'w-60'} max-h-[min(24rem,60vh)] overflow-y-auto`}>
          {sections.map((section) => (
            <div key={section.id} role={section.label ? 'group' : undefined} aria-label={section.label || undefined}>
              {(section.label || section.sep) && <div aria-hidden="true" className="menu-sep" />}
              {section.label && <div aria-hidden="true" className="menu-label">{section.label}</div>}
              {section.items.map((item) => {
                const Icon = item.icon || null
                return (
                  <button key={item.id} type="button" role={item.checked === undefined ? 'menuitem' : 'menuitemradio'} aria-checked={item.checked}
                    data-testid={item.testId} disabled={item.disabled} title={item.title} onClick={() => choose(item)}
                    className={item.danger ? 'menu-item danger' : 'menu-item'}>
                    {item.leading ? <span className="shrink-0 inline-flex">{item.leading}</span> : Icon && <Icon size={16} className={item.danger ? 'shrink-0' : 'shrink-0 text-mut'} />}
                    {item.label}{item.trailing}
                  </button>
                )
              })}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
