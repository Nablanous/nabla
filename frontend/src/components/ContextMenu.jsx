// 떠 있는 줄 메뉴(D698) - `lib/useContextMenu.js` 가 연다. 판은 공용 메뉴 부품(`.menu` · `.menu-item` · `.menu-sep` · `.menu-label`)이고 body 로 portal 한다.
// 자리: 포인터 자리(`{ x, y }`) 또는 ⋯ 단추 아래(`{ rect }` - 오른쪽 끝 맞춤, `align: 'start'` 면 왼쪽 끝 맞춤). 창 안 8px 로 자르고 아래가 모자라면 위로 뒤집는다.
// 왼쪽 끝 맞춤은 줄의 왼쪽에 선 ⋯ 의 것이다 - Agent Hub 타일의 ⋯ 는 판의 왼쪽 위라 오른쪽 끝을 맞추면 메뉴가 제 타일을 떠나 왼쪽 이웃 · 레일 위로 뻗는다(D710).
// 키: 첫 켜진 줄이 포커스를 받는다. ↑ ↓ 는 끝에서 돌고 Home · End 는 양끝, Enter · Space 는 고르고 Esc · Tab 은 닫는다. 글자 하나는 그 글자로 시작하는 다음 줄로 간다.
// 꺼진 줄은 `aria-disabled` 라 키보드가 닿고(`title` 이 까닭을 말한다) 고를 수는 없다. 닫히면 포커스는 메뉴를 연 줄 · 단추로 돌아간다(그 사이 다른 곳을 누른 때는 빼고).
// 닫는 때: 바깥 누름 · 스크롤 · 창이 포커스를 잃음 · 창 크기 바뀜 · 주소 바뀜 · 앱 단축키(Ctrl · ⌘ · Alt 조합 - Settings · 팔레트가 화면을 바꾼다) · 포커스가 메뉴 밖으로 감.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import Kbd from './Kbd.jsx'
import { useEscape } from '../lib/useEscape.js'

const EDGE = 8
const GAP = 4
const MODIFIER_KEYS = new Set(['Control', 'Meta', 'Alt', 'Shift'])

function place(at, box) {
  const vw = window.innerWidth
  const vh = window.innerHeight
  let left
  let top
  if (at.rect) {
    left = at.align === 'start' ? at.rect.left : at.rect.right - box.width
    top = at.rect.bottom + GAP
    if (top + box.height > vh - EDGE) top = at.rect.top - GAP - box.height
  } else {
    left = at.x
    top = at.y
    if (top + box.height > vh - EDGE) top = at.y - box.height
  }
  left = Math.min(Math.max(left, EDGE), Math.max(EDGE, vw - box.width - EDGE))
  top = Math.min(Math.max(top, EDGE), Math.max(EDGE, vh - box.height - EDGE))
  return { left, top }
}

export default function ContextMenu({ items, at, opener = null, onClose, label = 'Actions' }) {
  const ref = useRef(null)
  const rows = useRef([])
  const [pos, setPos] = useState(null)
  const choices = items.filter((item) => item && item.type !== 'sep' && item.type !== 'label')

  const finish = (restore) => {
    onClose()
    if (restore && opener instanceof HTMLElement && opener.isConnected) opener.focus()
  }

  // 열린 메뉴는 Esc 스택의 맨 위다(D701) - 스택은 capture 단계라 아래의 메뉴 키 처리보다 먼저 돈다. 메뉴를 스택에 올리지 않으면 Settings 칸 · 창 안에서 연 메뉴의
  // Esc 가 그 칸을 통째로 닫았다. 웹 칸을 가리는 덮개는 걸지 않는다(메뉴는 작은 판이다)
  useEscape(() => finish(true), { overlay: false })

  useLayoutEffect(() => {
    if (!ref.current) return
    setPos(place(at, ref.current.getBoundingClientRect()))
  }, [at])
  // Esc 는 창(Modal)보다 먼저 이 메뉴의 것이다 - 창의 Esc 는 window 의 잡기 단계(useEscape 스택)라 메뉴의 keydown 보다 먼저 돈다. 열린 메뉴가 스택 맨 위에 서서
  // 메뉴만 닫는다(D699 - New agent 창의 Provider 메뉴에서 Esc 가 창을 닫았다)
  useEscape(() => finish(true), { overlay: false })

  useEffect(() => {
    if (!pos) return
    const first = choices.findIndex((item) => !item.disabled)
    rows.current[first >= 0 ? first : 0]?.focus({ preventScroll: true })
  }, [pos === null])  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const inside = (target) => ref.current && target instanceof Node && ref.current.contains(target)
    // 메뉴를 연 ⋯ 단추를 다시 누르는 것은 그 단추의 누름이 닫는다(여기서 먼저 닫으면 그 누름이 다시 연다)
    const toggler = opener instanceof Element && opener.getAttribute('aria-haspopup') === 'menu'
    const outside = (e) => { if (!inside(e.target) && !(toggler && opener.contains(e.target))) finish(false) }
    const scroll = (e) => { if (!inside(e.target)) finish(document.activeElement === document.body || inside(document.activeElement)) }
    const away = () => finish(false)
    const shortcut = (e) => { if ((e.ctrlKey || e.metaKey || e.altKey) && !MODIFIER_KEYS.has(e.key)) finish(false) }
    const leave = (e) => { if (!inside(e.target) && e.target !== opener) finish(false) }
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('keydown', shortcut, true)
    document.addEventListener('focusin', leave, true)
    window.addEventListener('scroll', scroll, true)
    window.addEventListener('blur', away)
    window.addEventListener('resize', away)
    window.addEventListener('hashchange', away)
    window.addEventListener('popstate', away)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('keydown', shortcut, true)
      document.removeEventListener('focusin', leave, true)
      window.removeEventListener('scroll', scroll, true)
      window.removeEventListener('blur', away)
      window.removeEventListener('resize', away)
      window.removeEventListener('hashchange', away)
      window.removeEventListener('popstate', away)
    }
  })  // eslint-disable-line react-hooks/exhaustive-deps

  const choose = (item) => {
    if (item.disabled) return
    finish(true)
    item.onSelect?.()
  }

  const onKeyDown = (e) => {
    const list = rows.current.filter(Boolean)
    const here = list.indexOf(document.activeElement)
    const move = (to) => { e.preventDefault(); list[((to % list.length) + list.length) % list.length]?.focus() }
    if (e.key === 'ArrowDown') move(here + 1)
    else if (e.key === 'ArrowUp') move(here < 0 ? list.length - 1 : here - 1)
    else if (e.key === 'Home') move(0)
    else if (e.key === 'End') move(list.length - 1)
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(true) }
    else if (e.key === 'Tab') { e.preventDefault(); finish(true) }
    else if (e.key.length === 1 && /\S/.test(e.key) && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const letter = e.key.toLowerCase()
      const order = list.map((_, i) => (here + 1 + i) % list.length)
      const next = order.find((i) => String(choices[i]?.label || '').trim().toLowerCase().startsWith(letter))
      if (next !== undefined) move(next)
    }
  }

  const iconed = items.some((item) => item?.icon)          // 아이콘이 있는 줄과 없는 줄이 섞이면 글이 한 줄로 선다
  let at_ = -1
  const menu = (
    <div ref={ref} role="menu" aria-label={label} onKeyDown={onKeyDown} data-testid="context-menu"
      className="menu fixed z-dialog min-w-48 max-w-80 max-h-[calc(100vh-16px)] overflow-y-auto" style={pos ? { left: pos.left, top: pos.top } : { left: 0, top: 0, visibility: 'hidden' }}>
      {items.map((item, i) => {
        if (!item) return null
        if (item.type === 'sep') return <div key={`sep-${i}`} role="separator" className="menu-sep" />
        if (item.type === 'label') return <div key={`label-${i}`} role="presentation" className="menu-label">{item.label}</div>
        at_ += 1
        const index = at_
        const Icon = item.icon
        return (
          <button key={item.id || i} ref={(el) => { rows.current[index] = el }} type="button"
            role={item.checked === undefined ? 'menuitem' : 'menuitemcheckbox'} aria-checked={item.checked} tabIndex={-1}
            aria-disabled={item.disabled ? 'true' : undefined} title={item.title || undefined} data-testid={item.testId || (item.id ? `menu-${item.id}` : undefined)}
            onClick={() => choose(item)} className={item.danger ? 'menu-item danger' : 'menu-item'}>
            {Icon ? <Icon size={16} /> : iconed ? <span className="w-4 shrink-0" aria-hidden="true" /> : null}
            <span className="min-w-0 flex-1 truncate">{item.label}</span>
            {item.checked !== undefined && <span className="switch pointer-events-none" aria-hidden="true" aria-checked={item.checked} />}
            {item.shortcut ? <Kbd aria-hidden="true">{item.shortcut}</Kbd> : null}
          </button>
        )
      })}
    </div>
  )
  return createPortal(menu, document.body)
}
