// 레일 팝오버(app-frame PRD §4.6) - 레일 오른쪽 8px(창 왼쪽에서 56px)에 열리고, 아래 묶음의 항목은 트리거의 아래 끝에 맞춰 위로 자란다.
// 계정 메뉴 · Needs you 같은 항목의 몸통(children)이 이 안에 선다. 너비는 내용이 정하고 높이는 창 높이 - 16px 에서 넘치면 안에서 스크롤한다.
//
// 한 번에 하나만 열리는 규칙은 상태를 쥔 쪽(App)의 몫이다 - 여기는 닫는 길만 안다: Esc(맨 위 한 겹, useEscape), 바깥 mousedown, 포커스가 밖으로 나감.
// 바깥 mousedown 은 capture 단계다 - React Flow(d3-zoom)가 캔버스 mousedown 의 bubble 을 끊는다(계정 메뉴가 이미 그렇게 한다).
// 닫히면 포커스는 트리거(앵커)로 돌아온다. 열려 있는 동안 웹 칸이 숨는 일은 useEscape 의 덮개가 이미 한다.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { PopoverScope } from '../../lib/popoverScope.js'
import { EDGE, pinEdge, placePopover } from '../../lib/railTooltip.js'
import { useEscape } from '../../lib/useEscape.js'
import { anchorElement, useRailTooltipBlock } from './RailTooltip.jsx'

// 포커스를 받을 수 있는 요소
const FOCUSABLE_SEL = 'a[href], button, input, select, textarea, summary, [contenteditable="true"], [tabindex]:not([tabindex="-1"])'
// 팝오버 몸통의 행(Needs you · 터미널 목록)이 쓰는 키보드 포커스 표시 - 팝오버 바탕 위에서는 배경색 변화만으로는 안 보여 억양색 테두리를 같이 준다
export const FOCUS_RING = 'focus:outline-2 focus:outline-blue focus:outline-offset-[-2px]'

/**
 * `open` 열림 · `anchor` 트리거(ref 객체나 요소) · `label` 접근 이름 · `onClose` 닫기 · `testId` · `id`(트리거의 aria-controls 가 가리킨다) ·
 * `role` `'dialog'`(기본) 또는 `'menu'`. 모달이 아니다 - aria-modal 을 달지 않는다.
 */
export default function RailPopover({ open, anchor, label, onClose, testId, id, role = 'dialog', children }) {
  const rootRef = useRef(null)
  const anchorRef = useRef(anchor)
  anchorRef.current = anchor
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  const [pos, setPos] = useState(null)
  // 몸통이 portal 로 body 에 그리는 창(Modal portal)은 DOM 으로는 밖이다 - 그 창이 자기 DOM 을 여기 등록하면 안쪽으로 센다(lib/popoverScope.js).
  // 안 세면 창 안의 첫 누름이 팝오버를 닫고, 몸통이 사라지면서 그 몸통이 연 창도 같이 사라진다
  const layers = useRef(new Set())
  const scope = useMemo(() => ({
    add: (ref) => {
      layers.current.add(ref)
      return () => { layers.current.delete(ref) }
    },
  }), [])

  useRailTooltipBlock(open)

  // 몸통이 연 창(Modal portal) 가운데 지금 떠 있는 맨 위 것의 대화상자 - 등록한 DOM 이 문서에 붙어 있으면 떠 있다(Set 은 등록 순서라 마지막이 맨 위).
  // 없으면 null. 포커스를 잃었을 때 되돌릴 곳을 고르는 데 쓴다
  const openChildDialog = () => {
    let top = null
    for (const ref of layers.current) if (ref.current && ref.current.isConnected) top = ref.current
    return top ? top.querySelector('[role="dialog"]') || top : null
  }

  // Esc 는 맨 위 한 겹만 닫는다 - 창 스택(useEscape)이 보장한다. 닫으면 포커스는 트리거로 돌아간다
  useEscape(() => {
    if (closeRef.current) closeRef.current()
    const el = anchorElement(anchorRef.current)
    if (el) el.focus()
  }, { enabled: open })

  // 자리 - 열린 뒤 앵커와 자기 크기를 재서 놓는다. 열려 있는 동안 창 크기와 프레임마다 다시 잰다(InfoTip 처럼: 레이아웃이 늦게 움직여도 따라간다).
  // 위치가 바뀐 때만 상태를 갱신한다. 상자는 자리의 한 끝으로 고정한다(`pinEdge` - 아래 묶음은 보통 아래 끝) - 열린 뒤 몸통이 자라면(늦게 온 등급 줄 · 펼친
  // Details · 새로 온 승인) 브라우저가 같은 레이아웃에서 반대쪽으로 키우고 maxHeight 가 창 안에 묶는다. 늘 위 끝으로 놓았을 때는 다음 프레임에 다시 놓을 때까지
  // 아래로 자라, 그 한 프레임이 창 밖에 그려졌다(D576 의 계정 메뉴 등급 줄)
  useLayoutEffect(() => {
    if (!open) {
      setPos(null)
      return undefined
    }
    const place = () => {
      const el = anchorElement(anchorRef.current)
      const root = rootRef.current
      if (!el || !root) return
      const viewport = { width: window.innerWidth, height: window.innerHeight }
      const next = placePopover(el.getBoundingClientRect(), { width: root.offsetWidth, height: root.offsetHeight }, viewport)
      // 좌표는 반올림한다 - 소수 높이(글 줄 높이)가 반 픽셀 자리를 내지 않게
      const left = Math.round(next.left)
      const pin = pinEdge(next, root.offsetHeight, viewport)
      const maxWidth = Math.max(0, viewport.width - left - EDGE)
      setPos((p) => (p && p.left === left && p.top === pin.top && p.bottom === pin.bottom && p.maxHeight === pin.maxHeight && p.maxWidth === maxWidth
        ? p
        : { left, ...pin, maxWidth }))
    }
    place()
    let raf = requestAnimationFrame(function tick() {
      place()
      // 열려 있는 동안 포커스를 쥐었던 요소가 사라져(행이 빠짐 · 받기가 시작돼 단추가 없어짐) 포커스가 문서로 떨어졌으면 팝오버 루트가 받는다 -
      // 안 그러면 키보드 사용자의 포커스가 길을 잃는다(다음 Tab 이 문서 처음에서 시작한다).
      // 단 몸통이 연 창(aria-modal)이 떠 있는 동안은 루트가 아니라 그 창이 받는다 - 루트는 창 뒤에 있어, 창 안의 승인 단추가 사라진 순간(Allow 를
      // 키보드로 누름) 루트가 포커스를 가져가면 다음 Tab 이 창 밖(뒤의 팝오버 줄)으로 나간다. 창의 대화상자가 받으면 창의 Tab 가두기가 이어 돈다
      const at = document.activeElement
      if (rootRef.current && (!at || at === document.body)) (openChildDialog() || rootRef.current).focus({ preventScroll: true })
      raf = requestAnimationFrame(tick)
    })
    window.addEventListener('resize', place)
    return () => {
      cancelAnimationFrame(raf)
      window.removeEventListener('resize', place)
    }
  }, [open])

  // 바깥 누름 · 포커스 이탈로 닫기, 열 때의 포커스, 닫을 때의 포커스 되돌리기
  useEffect(() => {
    if (!open) return undefined
    const root = rootRef.current
    const inLayer = (t) => {
      for (const ref of layers.current) if (ref.current && ref.current.contains(t)) return true
      return false
    }
    const inside = (t) => !!t && ((root && root.contains(t)) || !!anchorElement(anchorRef.current)?.contains(t) || inLayer(t))
    const onDown = (e) => {
      // 앵커 누름은 닫지 않는다 - 열고 닫는 토글은 앵커의 onClick 이 맡는다(여기서 닫으면 같은 누름에 다시 열린다)
      if (inside(e.target)) return
      if (closeRef.current) closeRef.current()
      const target = e.target instanceof Element ? e.target : null
      const hit = target ? target.closest(FOCUSABLE_SEL) : null
      // 컨트롤이 딸린 label 은 누르면 그 컨트롤이 포커스를 받는다 - 포커스를 받는 자리를 누른 것과 같다
      const label = target ? target.closest('label') : null
      const takesFocus = (hit && !hit.disabled) || !!(label && label.control && !label.control.disabled)
      if (!takesFocus) {
        // 한 프레임 뒤에 트리거로 돌려주되, 그 사이 다른 곳이 포커스를 가져갔으면 뺏지 않는다(누름의 기본 동작이 늦게 포커스를 옮기는 경우)
        requestAnimationFrame(() => {
          const at = document.activeElement
          if (at && at !== document.body && at !== document.documentElement) return
          anchorElement(anchorRef.current)?.focus()
        })
      }
    }
    // 포커스가 팝오버와 앵커 밖으로 나가면(Tab) 닫기만 한다 - 포커스는 건드리지 않는다
    const onFocusIn = (e) => { if (!inside(e.target)) { if (closeRef.current) closeRef.current() } }
    document.addEventListener('mousedown', onDown, true)
    document.addEventListener('focusin', onFocusIn)
    // 자식의 effect 가 이미 포커스를 쥐었으면 그대로 두고, 안에 포커스가 없으면 첫 포커스 가능 요소에(꺼진 단추는 건너뛴다), 없으면 루트에 준다
    if (root && !root.contains(document.activeElement)) {
      const took = Array.from(root.querySelectorAll(FOCUSABLE_SEL)).some((el) => {
        el.focus({ preventScroll: true })
        return document.activeElement === el
      })
      if (!took) root.focus({ preventScroll: true })
    }
    return () => {
      document.removeEventListener('mousedown', onDown, true)
      document.removeEventListener('focusin', onFocusIn)
      // 안에 있던 포커스 요소가 사라져 포커스가 잃어졌으면(항목을 골라 닫힘) 트리거로 돌려준다. 다른 곳에 포커스가 있으면 그대로 둔다
      const active = document.activeElement
      if (!active || active === document.body) anchorElement(anchorRef.current)?.focus()
    }
  }, [open])

  // 대화상자 꼴 팝오버의 Tab 경계 - 팝오버는 body 끝에 portal 되어 있어 마지막 요소의 Tab · 첫 요소(나 루트)의 Shift+Tab 이 본문의 엉뚱한 곳으로 튄다.
  // 경계에서는 닫고 트리거로 돌아간다(`role="menu"` 팝오버는 제 키보드 처리기가 Tab 을 맡는다). 안쪽 창(portal)의 Tab 은 그 창이 가둔다
  const onKeyDown = (e) => {
    if (e.key !== 'Tab' || e.defaultPrevented || role === 'menu') return
    const root = rootRef.current
    if (!root || !root.contains(e.target)) return
    const items = Array.from(root.querySelectorAll(FOCUSABLE_SEL)).filter((el) => !el.disabled && el.tabIndex >= 0 && el.offsetParent !== null)
    const at = document.activeElement
    // Tab 으로 닿지 않는 자리(tabindex=-1)가 첫 포커스인 몸통이 있다 - 업데이트 카드는 카드 자신(section)이 먼저 포커스를 받는다(첫 Enter 가 재시작을 걸지 않게).
    // 거기서의 Shift+Tab 은 첫 요소에서 거꾸로 가는 것과 같다: 그 자리가 첫 Tab 가능 요소보다 앞이거나 그것을 품으면 경계 밖으로 나간다. 뒤쪽도 대칭이다
    const first = items[0]
    const last = items[items.length - 1]
    const beforeFirst = !!at && !!first && at !== first && !!(at.compareDocumentPosition(first) & (Node.DOCUMENT_POSITION_FOLLOWING | Node.DOCUMENT_POSITION_CONTAINED_BY))
    const afterLast = !!at && !!last && at !== last && !!(last.compareDocumentPosition(at) & Node.DOCUMENT_POSITION_FOLLOWING) && !last.contains(at)
    const leaving = e.shiftKey ? (items.length === 0 || at === first || at === root || beforeFirst) : (items.length === 0 || at === last || afterLast)
    if (!leaving) return
    e.preventDefault()
    if (closeRef.current) closeRef.current()
    anchorElement(anchorRef.current)?.focus()
  }

  if (!open) return null
  // 재기 전(첫 그림 직전)에는 보이지 않게 한다. visibility 가 아니라 opacity 다 - visibility: hidden 인 요소는 포커스를 받지 못해, 같은 커밋의 자식 effect 가
  // 쥐려는 포커스(첫 항목 · autoFocus)가 조용히 실패한다. 이 상태는 layout effect 가 그림 전에 바꾸므로 화면에는 그려지지 않는다
  const style = pos
    ? { left: pos.left, top: pos.top, bottom: pos.bottom, maxHeight: pos.maxHeight, maxWidth: pos.maxWidth }
    : { left: 0, top: 0, opacity: 0 }
  const node = (
    <div ref={rootRef} id={id} role={role} aria-label={label} data-testid={testId} tabIndex={-1}
      style={style} onKeyDown={onKeyDown} className="fixed z-popover flex flex-col overflow-y-auto rounded-lg rail-glass rail-menu">
      <PopoverScope.Provider value={scope}>{children}</PopoverScope.Provider>
    </div>
  )
  // 서버(정적 마크업)에는 document 가 없다 - 그때는 제자리에 그린다
  return typeof document === 'undefined' ? node : createPortal(node, document.body)
}
