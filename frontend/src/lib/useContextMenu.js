// 줄의 오른쪽 누름 · Shift+F10 · ContextMenu 키 · ⋯ 단추가 같은 메뉴 하나를 연다(D698). 상태(열린 메뉴 · 자리 · 연 요소)는 이 훅이 쥐고 그리기는 ContextMenu 다.
//   const menu = useContextMenu()
//   <div {...menu.rowProps(items)}> … <button {...menu.buttonProps(items, 'row-1')}>⋯</button> … </div>
//   {menu.element}            - 한 화면에 한 번 그린다
// 항목 꼴: `{ id, label, icon?, shortcut?, disabled?, title?, danger?, onSelect }` · `{ type: 'sep' }` · `{ type: 'label', label }`.
import { createElement, useCallback, useState } from 'react'
import ContextMenu from '../components/ContextMenu.jsx'

const FOCUSABLE = 'button, a[href], input, select, textarea, [tabindex]'
const opensMenu = (e) => e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')

export function useContextMenu(currentItems = null) {
  const [state, setState] = useState(null)   // null | { items, at: { x, y } | { rect }, opener, owner }
  const close = useCallback(() => setState(null), [])

  const rowProps = (items) => ({
    onContextMenu: (e) => {
      if (!items?.length) return
      e.preventDefault()
      const opener = (e.target instanceof Element && e.target.closest(FOCUSABLE)) || e.currentTarget.querySelector(FOCUSABLE) || e.currentTarget
      setState({ items, at: { x: e.clientX, y: e.clientY }, opener, owner: null })
    },
    onKeyDown: (e) => {
      if (!items?.length || !opensMenu(e) || e.defaultPrevented) return
      e.preventDefault()
      const opener = document.activeElement instanceof HTMLElement ? document.activeElement : e.currentTarget
      const rect = opener.getBoundingClientRect()
      setState({ items, at: { x: rect.left + 8, y: rect.bottom }, opener, owner: null })
    },
  })

  // `align` - 메뉴를 단추의 어느 끝에 맞추나(`'end'` 오른쪽 끝 · `'start'` 왼쪽 끝). 줄의 왼쪽에 선 ⋯ 는 `'start'` 라야 메뉴가 제 줄 위로 떨어진다
  const buttonProps = (items, owner = 'button', { align = 'end' } = {}) => ({
    'aria-haspopup': 'menu',
    'aria-expanded': state?.owner === owner,
    onClick: (e) => {
      if (state?.owner === owner) { setState(null); return }
      setState({ items, at: { rect: e.currentTarget.getBoundingClientRect(), align }, opener: e.currentTarget, owner })
    },
  })

  const items = currentItems ?? state?.items
  const element = state && items?.length ? createElement(ContextMenu, { items, at: state.at, opener: state.opener, onClose: close }) : null
  return { rowProps, buttonProps, element, close, open: !!state }
}
