// 레일 툴팁의 열고 닫는 판정과 자리 계산(app-frame PRD §4.4 · §4.6, AF1) - 순수 모듈이다.
// React · DOM · 시계 읽기 · 타이머를 쓰지 않는다. 시각(now)은 부르는 쪽이 단조 시계(performance.now())로 넘기고,
// 타이머는 부르는 쪽이 nextWake 로 건다. 그래서 노드가 import() 로 바로 부른다(tests/surface/test_rail_tooltip_logic.py).
// 레일의 모든 항목이 상태 하나를 나눠 본다 - 위아래로 훑을 때 항목마다 따로 기다리지 않게 하는 길이 그것뿐이다.
//
// tooltipStep(state, event, now) 의 사건. 처리는 늘 (1) 만기 정리 -> (2) 사건 반영 -> (3) 정착 순서다.
//   pointerenter {id} · pointerleave {id}   포인터가 항목에 들어오고 나간다(늦게 온 옛 항목의 leave 는 새 hover 를 못 지운다)
//   tipenter · tipleave                     포인터가 툴팁 위로 옮겨 가고 나간다(WCAG 1.4.13 hoverable)
//   focus {id, visible} · blur {id}         키보드 포커스 - :focus-visible 일 때(visible === true)만 센다
//   escape                                  보이는 툴팁을 접는다. 사건을 가로채지 않으니 안 보이면 아무 일도 없다
//   press {id}                              누름(포인터 누름 · 클릭)
//   remove {id}                             항목이 DOM 에서 사라졌다 - 그 항목을 가리키는 칸(포인터 · 툴팁 위의 포인터 · 포커스 · 예약 · 보이는 툴팁 · 접힘)을 모두 지운다
//   dismiss                                 창 스크롤 · 크기 바뀜 · 창이 포커스를 잃음
//   popover {open}                          레일 팝오버가 열려 있는 동안은 어떤 툴팁도 안 뜬다
//   tick                                    타이머가 깨웠다 - 만기 정리 말고는 없다

export const OPEN_DELAY = 300   // 차가운 열기: 포인터가 항목에 머문 지 300ms
export const WARM_MS = 500      // 다른 레일 툴팁이 닫힌 지 500ms 안이면 따뜻하다(< 로 잰다 - 499ms 는 따뜻, 정확히 500ms 부터 차갑다)
export const CLOSE_DELAY = 100  // 포인터가 항목과 툴팁 둘 다에서 떠난 뒤 닫기까지

// 자리 계산(px)
export const RAIL_PAD = 8       // 항목 오른쪽 끝에서 레일 오른쪽 끝까지(32px 칸 + 양쪽 8px = 48px 레일, §4.1)
export const TOOLTIP_GAP = 6    // 레일 오른쪽에서 툴팁까지(§4.4)
export const POPOVER_GAP = 8    // 레일 오른쪽에서 팝오버까지(§4.6 - 창 왼쪽에서 56px)
export const EDGE = 8           // 창 가장자리에서 안쪽 여백

// 상태의 칸
//   shown       지금 보이는 툴팁의 항목 id
//   hover       포인터가 올라가 있는 항목 id
//   tip         포인터가 툴팁 위에 있다
//   focus       보이는 키보드 포커스를 가진 항목 id
//   pending     차가운 열기 예약 { id, at } - shown 이 null 일 때만
//   closeAt     닫기 예약 시각 - shown 이 있을 때만
//   lastClosed  마지막으로 툴팁이 닫힌 시각. 처음 값은 0 이 아니라 null 이다: 0 이면 앱을 연 직후 500ms 안의 첫 호버가
//               따뜻하게 읽혀 300ms 를 건너뛴다(performance.now() 는 0 에서 센다)
//   held        Esc · 누름 · 스크롤로 접은 항목들(목록, 없으면 null) - 각 항목의 포인터와 포커스가 모두 떠날 때까지 다시 안 연다.
//               둘 이상일 수 있다: 클릭으로 접은 항목 위에 포인터가 남은 채 키보드 포커스 항목을 Esc 로 접으면 접은 것이 둘이다
//   blocked     레일 팝오버가 열려 있다
/** 새 상태 객체. */
export function initialTooltipState() {
  return {
    shown: null,
    hover: null,
    tip: false,
    focus: null,
    pending: null,
    closeAt: null,
    lastClosed: null,
    held: null,
    blocked: false,
  }
}

/** 접는다. 닫힌 시각 at 이 lastClosed 가 되어 따뜻함의 기준이 된다. */
function hide(s, at) {
  s.shown = null
  s.tip = false
  s.pending = null
  s.closeAt = null
  s.lastClosed = at
}

/** (1) 만기 정리 - 사건 종류와 상관없이 먼저 한다. 타이머가 늦게 깨어나도 "예약 시각에 이미 일어난 일" 이 사건 뒤로 밀리지 않는다. */
function expire(s, now) {
  if (s.closeAt !== null && now >= s.closeAt) {
    s.lastClosed = s.closeAt   // 닫힌 시각은 깨어난 시각이 아니라 예약 시각이다 - 늦은 깨움이 따뜻함을 늘리지 않게
    s.shown = null
    s.tip = false
    s.closeAt = null
  }
  if (s.pending !== null && now >= s.pending.at) {
    s.shown = s.pending.id
    s.pending = null
  }
}

/** (2) 사건 반영. 아는 사건이면 true, 모르는 type 이면 false(만기 정리만 하고 끝난다). */
function reflect(s, e, now) {
  const id = e?.id ?? null
  switch (e?.type) {
    case 'pointerenter':
      s.hover = id
      s.tip = false
      return true
    case 'pointerleave':
      if (s.hover === id) s.hover = null
      return true
    case 'tipenter':
      if (s.shown !== null) s.tip = true
      return true
    case 'tipleave':
      s.tip = false
      return true
    case 'focus':
      if (e.visible === true) s.focus = id   // 마우스로 생긴 포커스는 :focus-visible 이 아니다
      return true
    case 'blur':
      if (s.focus === id) s.focus = null
      return true
    case 'escape':
      if (s.shown !== null) {
        s.held = hold(hold(s.held, s.shown), s.focus)   // 포커스 항목도 접는다 - 안 그러면 포인터 툴팁을 접자마자 포커스 항목이 대신 뜬다
        hide(s, now)
      }
      return true
    case 'press':
      // 누른 항목 · 포커스 항목 · 포인터가 올라간 항목을 접는다. 포인터를 누르면 포커스는 이어 옮겨 가지만 그 사이 다른 툴팁이 뜨지 않게 하고,
      // 키보드로 누른 때(Enter · Space)는 눌린 항목과 포인터 밑의 항목이 다르다 - 포인터 밑 항목을 안 접으면 방금 접은 툴팁이 바로 되살아난다
      s.held = hold(hold(hold(s.held, id), s.focus), s.hover)
      if (s.shown !== null) hide(s, now)
      s.pending = null
      return true
    case 'remove':
      // 항목이 사라지면 브라우저는 leave · blur 를 보내지 않고, 그 항목이 그린 카드(툴팁 위의 포인터)도 함께 사라져 tipleave 가 오지 않는다 -
      // 남기면 보이는 툴팁이 영영 안 닫히고(tip 이 참인 채) 다음 호버의 차가운 지연을 건너뛴다. 사라진 항목을 가리키는 칸을 전부 지운다
      if (s.hover === id) s.hover = null
      if (s.focus === id) s.focus = null
      if (s.pending !== null && s.pending.id === id) s.pending = null
      if (s.shown === id) {
        s.tip = false
        hide(s, now)
      }
      if (s.held !== null && s.held.includes(id)) {
        const rest = s.held.filter((h) => h !== id)
        s.held = rest.length === 0 ? null : rest
      }
      return true
    case 'dismiss':
      s.hover = null
      s.tip = false
      s.held = s.focus === null ? null : [s.focus]   // 포커스가 남은 항목이 스크롤 직후 바로 다시 뜨지 않게(포인터는 위에서 지웠다)
      if (s.shown !== null) hide(s, now)
      s.pending = null
      return true
    case 'popover':
      s.blocked = !!e.open
      if (s.blocked) {
        if (s.shown !== null) hide(s, now)
        s.pending = null
        s.closeAt = null
      }
      return true
    case 'tick':
      return true
    default:
      return false
  }
}

/** 접힌 항목 목록에 id 를 더한다(이미 있으면 그대로). 받은 목록은 고치지 않는다. */
function hold(list, id) {
  if (id === null) return list
  return list !== null && list.includes(id) ? list : [...(list || []), id]
}

/** 접힌 항목은 그 항목의 포인터와 포커스가 모두 떠나야 다시 열린다 - 포인터도 포커스도 안 남은 항목을 목록에서 뺀다. */
function releaseHeld(s) {
  if (s.held === null) return
  const keep = s.held.filter((id) => id === s.hover || id === s.focus)
  s.held = keep.length === 0 ? null : keep.length === s.held.length ? s.held : keep
}

/** 툴팁을 붙잡고 있는 항목. 포인터가 툴팁 위의 포인터를 이기고 그것이 포커스를 이긴다. 접힌 항목은 건너뛴다. */
function holder(s) {
  for (const id of [s.hover, s.tip ? s.shown : null, s.focus]) {
    if (id !== null && !(s.held !== null && s.held.includes(id))) return id
  }
  return null
}

/** (3) 정착 - 누가 붙잡고 있는지로 다음 한 걸음(그대로 · 닫기 예약 · 바로 열기 · 열기 예약)을 정한다. focusLeft: 포커스를 쥔 항목이 이 사건으로 떠났다. */
function settle(s, focusLeft, now) {
  const want = s.blocked ? null : holder(s)
  if (want === s.shown) {
    s.pending = null
    s.closeAt = null
    return
  }
  if (want === null) {
    s.pending = null
    if (focusLeft) hide(s, now)                                   // 포커스가 떠남은 지연이 없다
    else if (s.closeAt === null) s.closeAt = now + CLOSE_DELAY    // 이미 예약이 있으면 그대로 - 사건이 와도 닫힘이 밀리지 않게
    return
  }
  s.closeAt = null
  const warm = s.lastClosed !== null && now - s.lastClosed < WARM_MS
  // 훑는 중(다른 툴팁이 보인다) · 키보드 포커스 · 따뜻함은 기다리지 않는다
  if (s.shown !== null || want === s.focus || warm) {
    s.shown = want
    s.tip = false
    s.pending = null
  } else if (s.pending === null || s.pending.id !== want) {
    s.pending = { id: want, at: now + OPEN_DELAY }   // 같은 항목을 이미 기다리는 중이면 시계를 되감지 않는다
  }
}

const KEYS = ['shown', 'hover', 'tip', 'focus', 'closeAt', 'lastClosed', 'blocked']

function sameState(a, b) {
  for (const k of KEYS) if (a[k] !== b[k]) return false
  if (a.held !== b.held && !(a.held !== null && b.held !== null && a.held.length === b.held.length && a.held.every((id, i) => id === b.held[i]))) return false
  const p = a.pending
  const q = b.pending
  return p === q || (p !== null && q !== null && p.id === q.id && p.at === q.at)
}

/**
 * 사건 하나를 먹인 다음 상태. now 는 부르는 쪽이 넘기는 단조 시각(ms)이다.
 * 새 객체를 돌려주되 아무것도 안 바뀌었으면 받은 객체 그대로 돌려준다(useSyncExternalStore 가 다시 그리지 않게).
 * 받은 상태는 고치지 않는다.
 */
export function tooltipStep(state, event, now) {
  const s = { ...state }
  expire(s, now)
  if (reflect(s, event, now)) {
    releaseHeld(s)
    // 포커스를 쥔 항목이 실제로 떠났을 때만 지연 없이 닫는다 - 포커스를 안 쥔 항목의 blur 가 포인터의 100ms 유예(툴팁으로 건너가는 시간)를 자르지 않게
    settle(s, event.type === 'blur' && state.focus !== null && s.focus === null, now)
  }
  return sameState(state, s) ? state : s
}

/** 타이머를 걸 시각 - 열기 예약과 닫기 예약 중 있는 쪽. 없으면 null. 부르는 쪽이 setTimeout(tick, at - now) 로 건다. */
export function nextWake(state) {
  const times = []
  if (state.pending) times.push(state.pending.at)
  if (state.closeAt != null) times.push(state.closeAt)
  return times.length ? Math.min(...times) : null
}

// ── 자리 계산 - anchor 는 { left, top, right, bottom }(DOMRect 꼴), size 와 viewport 는 { width, height } ──

/** 구간이 뒤집히면(크기가 창보다 크다) 아래 끝이 아니라 위 끝에 붙인다. */
function pull(v, lo, hi) {
  return hi < lo ? lo : Math.min(Math.max(v, lo), hi)
}

/** 가로 자리 - 오른쪽이 기본이고 창 밖이면 왼쪽으로 뒤집는다(뒤집은 쪽이 EDGE 안일 때만). 어느 쪽도 안 맞으면 오른쪽에서 당기기만 한다. */
function alongX(anchor, width, viewport, gap) {
  const hi = viewport.width - EDGE - width
  const right = anchor.right + gap
  if (right <= hi) return { left: pull(right, EDGE, hi), side: 'right' }
  const left = anchor.left - gap - width
  if (left >= EDGE) return { left: pull(left, EDGE, hi), side: 'left' }
  return { left: pull(right, EDGE, hi), side: 'right' }
}

/** 툴팁 자리: 항목의 오른쪽(레일 밖 6px), 세로는 항목의 가운데. */
export function placeBeside(anchor, size, viewport) {
  const { left, side } = alongX(anchor, size.width, viewport, RAIL_PAD + TOOLTIP_GAP)
  const top = pull((anchor.top + anchor.bottom) / 2 - size.height / 2, EDGE, viewport.height - EDGE - size.height)
  return { left, top, side }
}

/** 팝오버 자리: 레일 밖 8px, 아래 끝을 트리거의 아래 끝에 맞춘다(아래 묶음은 위로 자란다). 창보다 크면 maxHeight 로 줄여 안에서 스크롤한다. */
export function placePopover(anchor, size, viewport) {
  const { left, side } = alongX(anchor, size.width, viewport, RAIL_PAD + POPOVER_GAP)
  const maxHeight = Math.max(0, viewport.height - 2 * EDGE)
  const h = Math.min(size.height, maxHeight)
  const top = pull(anchor.bottom - h, EDGE, viewport.height - EDGE - h)
  return { left, top, maxHeight, side }
}

/** 놓은 자리(`placePopover` 의 값)를 어느 끝으로 고정하는가 - 열린 뒤 몸통이 자라면(늦게 온 줄 · 펼친 Details · 새로 온 승인) 고정한 끝의
 *  반대쪽으로 자란다. 위 가장자리로 당겨진 자리(트리거 위의 자리가 모자람)는 위 끝 `{ top }` 으로 고정해 아래로 자라게 하고 maxHeight 는 그대로다(아래로는 그
 *  높이가 창 안에 묶는다). 나머지는 아래 끝 `{ bottom }` 으로 고정해 위로 자라게 하고, maxHeight 를 그 아래 끝 위의 자리(위 가장자리 EDGE 까지)로 묶는다.
 *  그래서 몸통이 얼마로 자라든 상자는 다시 놓기 전에도 창 안이다 - 위의 자리보다 더 자라면 다음 프레임에 다시 놓을 때까지 안에서 스크롤할 뿐이다.
 *  `height` 는 잰 높이, 지금 높이에서 상자의 자리는 받은 자리 그대로다. */
export function pinEdge(place, height, viewport) {
  const top = Math.round(place.top)
  if (top <= EDGE) return { top, maxHeight: place.maxHeight }
  const bottom = viewport.height - top - Math.min(height, place.maxHeight)
  return { bottom, maxHeight: Math.max(0, viewport.height - bottom - EDGE) }
}
