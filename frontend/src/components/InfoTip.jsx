// 설명 툴팁 ⓘ — 인스펙터 같은 좁은 패널에서 라벨 옆 한 줄 설명을 호버 · 포커스 · 클릭으로 보인다.
// 창은 body 로 portal 한다 — 패널의 overflow 가 자르지 않게. 자리는 트리거 바로 아래 4px(모자라면 위)이고 가로는 트리거를 품는다 —
// 트리거에서 카드까지 건널 빈 거리가 없어야 커서가 카드로 옮겨 가도 닫히지 않는다(WCAG 1.4.13 hoverable, 사람 손 속도에서도).
// 포인터는 200ms 뒤에 열어(스쳐 지나갈 때 번쩍 뜨지 않게) 키보드 포커스는 바로 연다. 클릭 · 탭은 토글(pinned)이다 —
// macOS Safari 는 클릭한 버튼에 포커스를 안 줘서 blur 가 오지 않으므로 고정된 카드의 바깥 pointerdown 이 닫기를 맡는다.
// 포커스가 트리거에 있는 동안은 커서가 떠나도 열려 있으며(persistent), Esc 로 닫힌다(dismissible).
// Esc 는 열려 있는 동안만 useEscape 스택(window capture)에 올라 맨 위 한 겹으로 받는다 — 캔버스의 Esc 선택 해제(StructureEditor)와
// Chat 의 실행 중지는 bubble 이라 그 앞에서 끊기고, 모달 안의 ⓘ 도 툴팁이 먼저 닫힌다. 닫혀 있으면 스택에 없어 Esc 는 그대로 지나간다.
// 설명은 늘 이 호버 ⓘ 다(D750 - 밀도는 `compact` 로 고정). 옛 판이 남긴 `nabla.density` 저장값은 읽지 않고 지우지도 않는다.
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import IconButton from './IconButton.jsx'
import { IconInfo } from './icons.jsx'
import { useEscape } from '../lib/useEscape.js'

const WIDTH = 280
const MARGIN = 8          // 화면 가장자리 여백
const OFFSET_Y = 4        // 트리거와 카드 사이 세로 간격
const OFFSET_X = 12       // 카드가 트리거보다 왼쪽으로 나오는 만큼
const OPEN_DELAY = 200    // 포인터가 스쳐 지나갈 때는 열리지 않게
const CLOSE_DELAY = 300   // 트리거 옆 빈 띠(12~20px)를 대각선 300px/s 로 건너 카드에 닿는 시간 — 120ms 로는 3/3 닫혔다(design §4.1 2차 개정)

export default function InfoTip({ label, text, className = '' }) {
  const [hover, setHover] = useState(false)    // 포인터가 트리거 또는 창 위에 있다
  const [focus, setFocus] = useState(false)    // 트리거에 키보드 포커스가 있다
  const [pinned, setPinned] = useState(false)  // 클릭 · 탭으로 고정했다
  const [pos, setPos] = useState(null)
  const btn = useRef(null)
  const box = useRef(null)
  const openTimer = useRef(null)
  const closeTimer = useRef(null)
  const cardDown = useRef(false)               // 카드를 누르는 중의 blur 는 고정을 풀지 않는다
  const id = useId()
  const open = hover || focus || pinned

  const clearTimers = () => { clearTimeout(openTimer.current); clearTimeout(closeTimer.current) }
  const enterTrigger = () => { clearTimeout(closeTimer.current); clearTimeout(openTimer.current); openTimer.current = setTimeout(() => setHover(true), OPEN_DELAY) }
  const enterCard = () => { clearTimers(); setHover(true) }
  const leave = () => { clearTimers(); closeTimer.current = setTimeout(() => setHover(false), CLOSE_DELAY) }
  const dismiss = () => { clearTimers(); setHover(false); setFocus(false); setPinned(false) }
  const toggle = () => { if (pinned) dismiss(); else { clearTimers(); setPinned(true) } }
  const blur = () => { setFocus(false); if (!cardDown.current) setPinned(false) }

  useEffect(() => clearTimers, [])
  useEscape(dismiss, { enabled: open })

  // 고정된 카드는 트리거와 카드 밖의 pointerdown(capture)으로 닫는다
  useEffect(() => {
    if (!pinned) return undefined
    const onDown = (e) => {
      if (btn.current?.contains(e.target) || box.current?.contains(e.target)) return
      dismiss()
    }
    document.addEventListener('pointerdown', onDown, true)
    return () => document.removeEventListener('pointerdown', onDown, true)
  }, [pinned])

  // 자리 — 창이 그려진 뒤 높이를 재서 정한다. 열려 있는 동안 프레임마다 다시 잰다: 레이아웃이 늦게 움직인다(검증 칩이 ~0.5초에 생겨 머리 줄이 감기면 아래 행이 6.5px 내려가는데 resize · scroll 은 오지 않는다).
  useLayoutEffect(() => {
    if (!open) { setPos(null); return undefined }
    const place = () => {
      const r = btn.current?.getBoundingClientRect()
      if (!r) return
      const h = box.current?.offsetHeight || 0
      const vw = window.innerWidth
      const vh = window.innerHeight
      const left = Math.max(MARGIN, Math.min(r.left - OFFSET_X, vw - WIDTH - MARGIN))
      let top = r.bottom + OFFSET_Y
      if (top + h > vh - MARGIN) top = r.top - OFFSET_Y - h
      top = Math.max(MARGIN, top)
      setPos((p) => (p && p.left === left && p.top === top ? p : { left, top }))
    }
    place()
    let raf = requestAnimationFrame(function tick() { place(); raf = requestAnimationFrame(tick) })
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => { cancelAnimationFrame(raf); window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true) }
  }, [open, text])

  if (!text || !String(text).trim()) return null   // 훅은 전부 위에 — 조기 return 뒤의 훅은 test_frontend_hook_rules 가 막는다
  return (
    <>
      <IconButton bare ref={btn} label={`About ${label}`} title="" icon={IconInfo} size={12}
        className={`inline-flex shrink-0 align-middle p-0.5 rounded-sm text-dim hover:text-ink ${className}`}
        aria-describedby={open ? id : undefined} data-testid="info-tip"
        onMouseEnter={enterTrigger} onMouseLeave={leave} onClick={toggle}
        onFocus={() => setFocus(true)} onBlur={blur} />
      {open && createPortal(
        <div ref={box} id={id} role="tooltip" data-testid="info-tip-card" onMouseEnter={enterCard} onMouseLeave={leave}
          onPointerDown={() => { cardDown.current = true; setTimeout(() => { cardDown.current = false }, 0) }}
          style={{ left: pos?.left ?? 0, top: pos?.top ?? 0, width: WIDTH, visibility: pos ? 'visible' : 'hidden' }}
          className="fixed z-dialog card rounded-lg bg-panel shadow-popover px-2.5 py-2 text-xs text-mut leading-relaxed">
          {text}
        </div>,
        document.body,
      )}
    </>
  )
}
