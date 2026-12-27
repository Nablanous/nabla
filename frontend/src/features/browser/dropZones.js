// 끌어 온 칸 · pane 을 pane 몸통 어디에 놓는지 가르는 판정. 순수 — 사각형 하나와 점 하나만 본다.
const EDGE = 0.25 // 가장자리에서 이만큼(사각형 크기에 대한 비율)보다 가까우면 그쪽으로 쪼갠다

const clamp = (value, low, high) => Math.min(high, Math.max(low, value))

// rect 는 DOMRect 이거나 { x, y, width, height } · { left, top, width, height }, point 는 { x, y } (같은 좌표계).
// 네 변까지의 거리를 변 방향 크기로 나눠 비교한다. 가장 가까운 변이 EDGE 보다 가까우면 그 변, 아니면 'center'.
// 같은 거리면 left · right 가 top · bottom 보다 앞서고(left 가 right 보다 앞), 사각형 밖의 점은 안으로 끌어들인 뒤 잰다.
// 판정할 수 없는 입력(크기 0 · 숫자가 아닌 좌표)과 allowSplit === false 는 'center' 다
export function dropZoneAt(rect, point, options) {
  const allowSplit = options ? options.allowSplit !== false : true
  if (!allowSplit || !rect || !point) return 'center'
  const left = Number.isFinite(rect.left) ? rect.left : rect.x
  const top = Number.isFinite(rect.top) ? rect.top : rect.y
  const { width, height } = rect
  if (![left, top, width, height, point.x, point.y].every(Number.isFinite) || width <= 0 || height <= 0) return 'center'
  const x = clamp(point.x, left, left + width)
  const y = clamp(point.y, top, top + height)
  const near = [
    ['left', (x - left) / width],
    ['right', (left + width - x) / width],
    ['top', (y - top) / height],
    ['bottom', (top + height - y) / height],
  ]
  let best = near[0]
  for (const edge of near) if (edge[1] < best[1]) best = edge
  return best[1] < EDGE ? best[0] : 'center'
}
