// 레일 툴팁 - 레일 항목 옆에 뜨는 작은 카드(app-frame PRD §4.4 - D653 부터 뒤집은 판이 아니라 엔진의 툴팁처럼 panel 면 · 머리카락 테두리 · 본문색 글자다). 이 파일은 셋을 든다.
//
// (1) 저장소: 모든 레일 항목이 상태 하나(lib/railTooltip.js 의 tooltipStep 상태)를 같이 본다. "다른 툴팁이 막 닫혔다" "훑는 중이다" 같은 판정이
//     항목 사이에 걸치므로 항목마다 상태를 두면 안 된다. 시계는 여기서 읽는다(순수 모듈은 시계를 읽지 않는다) - 사건마다 performance.now() 를
//     넘기고, 모듈이 알려 주는 다음 만기(nextWake)에 setTimeout 하나로 tick 을 보낸다.
// (2) useRailTooltip / useRailTooltipBlock: 항목에 붙이는 이벤트 묶음과, 레일 팝오버가 열린 동안 툴팁을 막는 훅.
// (3) RailTooltip / RailTooltipCard: body 로 portal 한 카드. 놓인 자리가 네이티브 웹 뷰와 겹치면(항목이 넘긴 occludes) 떠 있는 동안 덮개를 건다(PRD §4.4).
//
// 창 리스너(Esc · 스크롤 · 크기 바뀜 · 창이 포커스를 잃음)는 카드가 아니라 저장소가 쥔다 - 툴팁이 "열기 예약 중(300ms)" 이거나 "보이는 동안" 달리고 아니면 뗀다.
// 카드에 달면 예약 중에는 카드가 아직 없어서, 그 300ms 동안 창이 흐려지거나 크기가 바뀌거나 스크롤돼도 예약이 안 취소되고 툴팁이 그대로 떴다(AF1 리뷰 P2).
//
// Esc 는 닫기만 하고 사건을 멈추지 않는다(PRD §4.4). useEscape 스택에 올리지 않는다 - 올리면 커서가 레일 위에 있는 동안 Chat 입력칸의 Esc
// (도는 턴 멈추기)를 툴팁이 가로챈다. 그래서 window 의 bubble 단계에서 듣는다: 창 · 팝오버가 useEscape(capture)로 사건을 가져가면 여기에는 오지 않는다.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { useBrowserOverlay } from '../../features/browser/overlay.js'
import { initialTooltipState, nextWake, placeBeside, tooltipStep } from '../../lib/railTooltip.js'

/* ── 저장소 - 모듈에 하나뿐이다 ── */
let tip = initialTooltipState()
let timer = null        // 다음 만기에 tick 을 보내는 setTimeout 하나
let timerAt = null      // 그 타이머가 겨냥한 시각(nextWake 의 값)
let swapped = false     // 마지막 상태 바뀜이 "보이던 툴팁에서 다른 항목으로 바로 넘어감"이다 - 새 카드가 비침을 다시 틀지 않는다
let blockers = 0        // 열려 있는 레일 팝오버의 수
let windowBound = false // 창 리스너가 달려 있는가 - 열기 예약 중이거나 보이는 동안만
const anchors = new Map() // 항목 id -> 단추 요소 - 창 스크롤이 "이 툴팁의 앵커를 움직였는가" 를 잴 때 쓴다
const listeners = new Set()

const subscribe = (fn) => {
  listeners.add(fn)
  return () => { listeners.delete(fn) }
}
const serverOpen = () => false

// 만기를 건다. 상태가 안 바뀐 dispatch 끝에서도 부른다: setTimeout 이 performance.now() 기준으로 1ms 일찍 깨면 tick 이 아직 만기 전이라 같은 상태가
// 돌아오는데, 그때 다시 걸지 않으면 예약이 영영 안 열린다. 같은 시각을 겨냥한 타이머가 이미 있으면 그대로 둔다.
function arm() {
  const at = nextWake(tip)
  if (at === timerAt && (at === null || timer !== null)) return
  clearTimeout(timer)
  timer = null
  timerAt = at
  if (at === null) return
  timer = setTimeout(() => {
    timer = null
    dispatchRailTooltip({ type: 'tick' })
  }, Math.max(1, Math.ceil(at - performance.now())))
}

/** 상태 기계에 사건 하나를 먹인다. 상태가 바뀌었으면 구독자를 깨우고, 바뀌지 않았어도 만기는 다시 건다. */
export function dispatchRailTooltip(event) {
  const prev = tip
  const next = tooltipStep(prev, event, performance.now())
  if (next !== prev) {
    tip = next
    swapped = prev.shown !== null && next.shown !== null && prev.shown !== next.shown
    listeners.forEach((fn) => fn())
  }
  arm()
  syncWindowListeners()
}

/** 앵커는 ref 객체이거나 요소다. */
export function anchorElement(anchor) {
  const el = anchor && typeof anchor === 'object' && 'current' in anchor ? anchor.current : anchor
  return el || null
}

// 보이는 키보드 포커스(:focus-visible)인가 - 마우스로 누른 포커스에는 툴팁을 안 띄운다(§4.7). 이 선택자를 모르는 브라우저는 거짓이다
function focusVisible(el) {
  try { return !!el && el.matches(':focus-visible') } catch { return false }
}

// 돌려놓은 포커스인가 - Esc · Enter · Space 로 팝오버나 창을 닫거나 메뉴 항목을 고르면 포커스가 트리거로 돌아온다(`focus()`). 사용자가 옮겨 온 것이 아니라 돌려놓은 것이라 툴팁을 띄우지
// 않는다 - 띄우면 창이 닫히는 순간 돌아온 웹 칸이 툴팁의 덮개에 다시 숨는 깜빡임이 생긴다(덮개의 빈틈 - chat-browser-tabs 의 "no gap on menu handoff"). keydown 은 포커스가 돌아오기 전에 오고
// 다른 키가 눌리면 지워지므로(Esc 바로 뒤의 Tab 은 옮겨 가는 것이다) 마지막 키의 시각만 쥐고 짧은 창 안의 포커스만 돌려놓은 것으로 센다. 시계는 저장소와 같은 performance.now 다.
const HAND_BACK_KEYS = new Set(['Escape', 'Enter', ' '])
const HAND_BACK_WINDOW_MS = 400
let handBackAt = -Infinity
if (typeof window !== 'undefined') {
  window.addEventListener('keydown', (e) => { handBackAt = HAND_BACK_KEYS.has(e.key) ? performance.now() : -Infinity }, true)
}
const handedBack = () => performance.now() - handBackAt <= HAND_BACK_WINDOW_MS

/* ── 창 리스너 - 툴팁이 예약 중이거나 보이는 동안만 단다 ── */

// 스크롤은 앵커를 움직이는 것만 다룬다 - 문서 자체와 앵커를 품은 스크롤 영역(레일 안쪽). Chat 본문이 스트리밍 중 저절로 스크롤되는 것까지
// 닫으면 dismiss 가 hover 를 지워 툴팁이 사실상 못 뜬다. 포인터가 올린 툴팁은 닫는다(항목이 포인터 밑에서 움직였다). 키보드 포커스가 쥔 툴팁은
// 닫지 않고 카드가 자리를 다시 잰다 - 낮은 창에서 포커스가 항목을 보이게 스크롤하는 바로 그 스크롤이 방금 뜬 툴팁을 닫으면 키보드 사용자는 그 항목의 이름을 못 본다.
function onWindowScroll(e) {
  const id = tip.pending !== null ? tip.pending.id : tip.shown
  const el = id === null ? null : anchors.get(id)
  if (!(e.target === document || (e.target instanceof Element && el && e.target.contains(el)))) return
  if (tip.shown !== null && focusVisible(el)) return
  dispatchRailTooltip({ type: 'dismiss' })
}
const onWindowAway = () => dispatchRailTooltip({ type: 'dismiss' })
const onWindowKey = (e) => { if (e.key === 'Escape') dispatchRailTooltip({ type: 'escape' }) }

function syncWindowListeners() {
  const need = tip.pending !== null || tip.shown !== null
  if (need === windowBound || typeof window === 'undefined') return
  windowBound = need
  const toggle = need ? window.addEventListener.bind(window) : window.removeEventListener.bind(window)
  toggle('keydown', onWindowKey)
  toggle('scroll', onWindowScroll, true)
  toggle('resize', onWindowAway)
  toggle('blur', onWindowAway)
}

// 툴팁 위의 포인터 - 항목에서 툴팁으로 옮겨 가도 닫히지 않게 한다(WCAG 1.4.13 hoverable)
const TIP_BIND = {
  onPointerEnter: () => dispatchRailTooltip({ type: 'tipenter' }),
  onPointerLeave: () => dispatchRailTooltip({ type: 'tipleave' }),
}

/** 레일 항목 하나가 툴팁에 붙는 길. `id` 는 항목마다 다른 값이다. `open` 만 구독하므로 다른 항목의 툴팁이 뜨고 져도 이 항목은 다시 그리지 않는다. */
export function useRailTooltip(id) {
  const getOpen = useCallback(() => tip.shown === id, [id])
  const open = useSyncExternalStore(subscribe, getOpen, serverOpen)
  const bind = useMemo(() => ({
    // 앵커 요소는 창 스크롤이 "이 툴팁의 앵커가 움직였는가" 를 잴 때 쓴다 - 예약 중에는 카드가 아직 없어 항목이 직접 알린다
    onPointerEnter: (e) => { anchors.set(id, e.currentTarget); dispatchRailTooltip({ type: 'pointerenter', id }) },
    onPointerLeave: () => dispatchRailTooltip({ type: 'pointerleave', id }),
    onFocus: (e) => { anchors.set(id, e.currentTarget); dispatchRailTooltip({ type: 'focus', id, visible: focusVisible(e.currentTarget) && !handedBack() }) },
    onBlur: () => dispatchRailTooltip({ type: 'blur', id }),
    onPointerDown: () => dispatchRailTooltip({ type: 'press', id }),
    // 키보드로 누른 항목(Enter · Space)은 pointerdown 이 없다 - click 도 같은 누름 사건이다
    onClick: () => dispatchRailTooltip({ type: 'press', id }),
  }), [id])
  // 호버 · 포커스된 채 DOM 에서 사라지는 항목(보일 것이 없어져 빠지는 상태 항목)은 브라우저가 leave · blur 를 안 보낸다. 그 항목이 그린 카드도 함께 사라져
  // 카드 위의 포인터가 떠난다는 사건(tipleave)도 오지 않는다 - 저장소에 hover · focus · tip · shown 이 남으면 보이는 툴팁이 영영 안 닫히고 다음 호버의
  // 차가운 지연을 건너뛴다. 정리 때 `remove` 한 번이 그 항목을 가리키는 칸을 전부 지운다(멱등이라 StrictMode 의 이중 마운트에도 해가 없다).
  useEffect(() => () => {
    anchors.delete(id)
    dispatchRailTooltip({ type: 'remove', id })
  }, [id])
  return { open, bind, tipBind: TIP_BIND }
}

/** 레일 팝오버가 열려 있는 동안 어떤 툴팁도 안 뜨게 한다. 팝오버가 여럿 겹쳐도(바뀌는 순간) 마지막 하나가 닫혀야 풀린다. */
export function useRailTooltipBlock(open) {
  useEffect(() => {
    if (!open) return undefined
    blockers += 1
    dispatchRailTooltip({ type: 'popover', open: true })
    return () => {
      blockers = Math.max(0, blockers - 1)
      dispatchRailTooltip({ type: 'popover', open: blockers > 0 })
    }
  }, [open])
}

/** portal 없는 카드 알맹이 - 정적 마크업 시험이 이것을 그린다. 이름은 항목의 aria-label 이 이미 말하므로 카드는 통째로 aria-hidden 이다. */
export function RailTooltipCard({ label, status, style, cardRef, onPointerEnter, onPointerLeave }) {
  return (
    <div ref={cardRef} aria-hidden="true" data-testid="rail-tooltip" style={style}
      onPointerEnter={onPointerEnter} onPointerLeave={onPointerLeave}
      className="fixed z-popover w-max max-w-60 rounded-md border border-line bg-panel px-2 py-1 text-xs font-medium text-ink shadow-card">
      <div>{label}</div>
      {status ? <div className="text-2xs font-normal text-mut">{status}</div> : null}
    </div>
  )
}

// 120ms 비침 - index.css 의 키프레임을 쓴다(움직임 줄이기는 전역 규칙이 멈춘다)
const FADE = { animation: 'enter-fade var(--dur-fast) var(--ease-out) both' }

/**
 * 보이는 카드. 항목이 `open` 일 때만 마운트한다 - 마운트된 동안이 곧 보이는 동안이라 window 리스너도 여기에 둔다.
 * `occludes(rect)` 는 놓인 카드의 사각형(`{ left, top, right, bottom, width, height }`)이 네이티브 웹 뷰와 겹치는가다(주지 않으면 늘 거짓).
 * 참이면 카드가 떠 있는 동안 덮개를 건다(§4.4) - 네이티브 뷰는 HTML 의 z 와 상관없이 위에 그려져 툴팁을 가린다. 덮개는 `useBrowserOverlay`
 * 가 쥐고 같은 커밋의 cleanup / setup 사이에는 뷰를 드러내지 않으므로, 이웃 항목으로 바로 넘어가는 동안 덮개는 끊기지 않는다.
 */
export default function RailTooltip({ anchor, label, status, occludes, onPointerEnter, onPointerLeave }) {
  const cardRef = useRef(null)
  const anchorRef = useRef(anchor)
  anchorRef.current = anchor
  const occludesRef = useRef(occludes)
  occludesRef.current = occludes
  const [pos, setPos] = useState(null)
  // 이웃 항목으로 바로 넘어온 카드는 비침을 틀지 않는다(위아래로 훑을 때 항목마다 깜박이지 않게, §4.4)
  const [fade] = useState(() => !swapped)

  // 자리 - 그려진 카드의 크기를 재서 앵커 옆에 놓는다. 잰 뒤에야 보인다. 이름 · 상태 글이 바뀌면(과 키보드 포커스가 스크롤을 일으키면) 다시 잰다.
  // 좌표는 반올림한다(소수 높이가 반 픽셀 자리를 내지 않게)
  const place = useCallback(() => {
    const el = anchorElement(anchorRef.current)
    const card = cardRef.current
    if (!el || !card) return
    const size = { width: card.offsetWidth, height: card.offsetHeight }
    const next = placeBeside(el.getBoundingClientRect(), size, { width: window.innerWidth, height: window.innerHeight })
    const left = Math.round(next.left)
    const top = Math.round(next.top)
    const find = occludesRef.current
    const covers = typeof find === 'function'
      && !!find({ left, top, right: left + size.width, bottom: top + size.height, width: size.width, height: size.height })
    setPos((p) => (p && p.left === left && p.top === top && p.covers === covers ? p : { left, top, covers }))
  }, [])
  useLayoutEffect(() => { place() }, [anchor, label, status, place])

  // 자리가 정해진 뒤에야(= 보이는 동안) 겹침을 판정한다. 훅은 늘 부른다 - 겹치지 않으면 덮개를 걸지 않는 것뿐이다
  useBrowserOverlay(pos !== null && pos.covers)

  // 닫는 일(Esc · 크기 바뀜 · 창 포커스 잃음 · 스크롤)은 저장소의 창 리스너가 맡는다(위). 카드는 키보드 포커스가 쥔 툴팁의 자리 다시 재기만 한다 -
  // 낮은 창에서 포커스가 항목을 보이게 스크롤하는 스크롤이 카드를 항목 옆에 두어야 한다.
  useEffect(() => {
    const onScroll = (e) => {
      const el = anchorElement(anchorRef.current)
      if (!(e.target === document || (e.target instanceof Element && el && e.target.contains(el)))) return
      if (focusVisible(el)) place()
    }
    window.addEventListener('scroll', onScroll, true)
    return () => window.removeEventListener('scroll', onScroll, true)
  }, [place])

  const card = (
    <RailTooltipCard label={label} status={status} cardRef={cardRef}
      style={pos ? { left: pos.left, top: pos.top, ...(fade ? FADE : null) } : { left: 0, top: 0, visibility: 'hidden' }}
      onPointerEnter={onPointerEnter} onPointerLeave={onPointerLeave} />
  )
  return typeof document === 'undefined' ? card : createPortal(card, document.body)
}
