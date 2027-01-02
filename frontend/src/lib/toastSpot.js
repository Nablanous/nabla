// 떠 있는 알림(Toast)의 자리 - 오른쪽 아래 구석에서 가까우면서 단추 · 입력칸 · 사이드바 · 터미널을 가리지 않는 곳이다.
// 화면마다 높이를 적어 두지 않고 그 자리에 실제로 보이는 요소를 재므로 입력칸이 자라거나 패널이 열려도 맞다. 빈자리가 없으면 가장 덜 가리는 곳이다.
import { intervalWhileVisible, pageHidden } from './visiblePoll.js'
const STEP = 12           // 재는 점의 간격 - 이보다 작은 컨트롤은 없다
const INSET = 20          // 창 끝과의 사이
const GAP = 8             // 이웃 요소와의 사이
const CHECK_MS = 1000
const SCROLL_QUIET_MS = 500
const NARROW = '200px'     // 가장 좁은 pane(240px)에 드는 알림의 폭
const CONTROLS = 'button, a[href], input, textarea, select, summary, label, [contenteditable="true"], .react-flow__node, .xterm, '
  + '[data-slot="toast-viewport"] > *, [data-slot="toast-popup"], .notice[data-surface="float"], '      // Chat 의 알림 둘과 다른 알림
  + ['button', 'link', 'textbox', 'combobox', 'menuitem', 'option', 'switch', 'checkbox', 'radio', 'tab', 'slider'].map((role) => `[role="${role}"]`).join(', ')
const AREAS = 'nav, form, footer, iframe, canvas, [role="navigation"], [role="toolbar"]'
// 점 하나를 가리는 값. 알림을 한 칸(STEP) 옮기는 값이 1 이다 - 컨트롤은 아무리 멀어도 피하고, 글은 가까운 빈 곳이 있을 때만 피한다
const PAGE = 10000        // 데스크톱의 네이티브 웹 뷰는 알림을 덮는다
const CONTROL = 1000
const AREA = 1
const TEXT = 0.1
const MOVE_AT = 40        // 자리를 잡은 뒤 이만큼 더 가리게 되면 옮긴다 - 글이 흘러 들어온 것만으로는 옮기지 않는다

/** 구석에서 왼쪽으로 `i` 칸 · 위로 `j` 칸 간 알림이 가리는 값. `limit` 에 이르면 그만 잰다 */
function covered(size, view, costAt, i, j, limit = Infinity) {
  const cols = Math.ceil((size.width + 2 * GAP) / STEP)
  const rows = Math.ceil((size.height + 2 * GAP) / STEP)
  let sum = 0
  for (let b = 0; b <= rows; b += 1) {
    for (let a = 0; a <= cols; a += 1) {
      sum += costAt(view.width - INSET + GAP - (i + a) * STEP, view.height - INSET + GAP - (j + b) * STEP)
      if (sum >= limit) return sum
    }
  }
  return sum
}

/** 알림이 설 칸 `{ i, j, cover }` - 가리는 값과 구석에서의 거리를 더해 가장 작은 곳이고, 같으면 위로 올린 자리가 먼저다 */
export function findSpot(size, view, costAt) {
  const seen = new Map()
  const cost = (x, y) => {
    const key = `${x},${y}`
    if (!seen.has(key)) seen.set(key, costAt(x, y))
    return seen.get(key)
  }
  const left = Math.max(0, Math.floor((view.width - size.width - 2 * INSET) / STEP))
  const up = Math.max(0, Math.floor((view.height - size.height - 2 * INSET) / STEP))
  let best = { i: 0, j: 0, cover: Infinity, total: Infinity }
  for (let far = 0; far <= left + up && far < best.total; far += 1) {
    for (let i = Math.max(0, far - up); i <= Math.min(far, left); i += 1) {
      const cover = covered(size, view, cost, i, far - i, best.total - far)
      if (cover + far < best.total) best = { i, j: far - i, cover, total: cover + far }
    }
  }
  return best
}

function costAt(x, y) {
  const el = document.elementFromPoint(x, y)
  if (!el) return 0
  if (el.closest('[data-page-view]')) return PAGE
  if (el.closest(CONTROLS)) return CONTROL
  if (el.closest(AREAS) || getComputedStyle(el).cursor === 'pointer') return AREA       // 커서는 전체가 눌리는 표의 행 따위다
  return [...el.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.data.trim()) ? TEXT : 0
}

/** 알림이 떠 있는 동안 빈자리에 둔다. 거두는 함수를 돌려준다 */
export function keepClear(toast) {
  let spot = null
  let scrolledAt = -Infinity
  const sizeNow = () => ({ width: toast.offsetWidth, height: toast.offsetHeight })
  // 제 폭으로는 컨트롤을 가릴 수밖에 없으면 글을 여러 줄로 접은 좁은 꼴로도 찾는다
  const search = (view) => {
    const look = (maxWidth) => {
      toast.style.maxWidth = maxWidth
      const size = sizeNow()
      return { ...findSpot(size, view, costAt), ...size, maxWidth }
    }
    const own = look('')
    const narrow = own.cover < CONTROL ? own : look(NARROW)
    spot = narrow.cover < own.cover ? narrow : own
    toast.style.maxWidth = spot.maxWidth
    toast.style.right = `${INSET + spot.i * STEP}px`
    toast.style.bottom = `${INSET + spot.j * STEP}px`
  }
  const place = () => {
    if (pageHidden()) return
    // 누르려는 알림은 달아나지 않고, 굴리는 동안에는 지나가는 줄마다 비키지 않는다
    if (spot && (toast.matches(':hover, :focus-within') || performance.now() - scrolledAt < SCROLL_QUIET_MS)) return
    const size = sizeNow()
    if (!size.width) return
    if (spot && (spot.width !== size.width || spot.height !== size.height)) spot = null     // 글이 바뀌어 커졌다
    const view = { width: window.innerWidth, height: window.innerHeight }
    toast.style.pointerEvents = 'none'         // 알림 자신은 재지 않는다
    if (!spot || covered(size, view, costAt, spot.i, spot.j) > spot.cover + MOVE_AT) search(view)
    toast.style.pointerEvents = ''
  }
  const onResize = () => { spot = null }       // 창 크기가 바뀌면 다시 찾는다
  const onScroll = () => { scrolledAt = performance.now() }
  place()
  const stopPoll = intervalWhileVisible(place, CHECK_MS)
  window.addEventListener('resize', onResize)
  window.addEventListener('wheel', onScroll, { passive: true, capture: true })
  window.addEventListener('touchmove', onScroll, { passive: true, capture: true })
  return () => {
    stopPoll()
    toast.style.maxWidth = ''
    window.removeEventListener('resize', onResize)
    window.removeEventListener('wheel', onScroll, { capture: true })
    window.removeEventListener('touchmove', onScroll, { capture: true })
  }
}
