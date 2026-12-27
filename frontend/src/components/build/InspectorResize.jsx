// 인스펙터 칸의 왼쪽 가장자리 손잡이(ui-overhaul §8.6) - 끌어서 폭을 320 ~ 560px 안에서 고른다. 세로 `separator` 라 키보드로도 닿는다:
// ← 는 넓히고 → 는 좁히며(가장자리가 왼쪽에 있다) Home · End 는 끝으로 가고, 두 번 누르면 처음 폭(360)으로 돌아간다. 계산은 lib/inspectorWidth.js(node 시험) 한 곳이다.
// 포인터를 붙잡아(setPointerCapture) 끄는 동안 마우스가 캔버스나 다른 창 위로 나가도 끊기지 않는다. 폭을 정하는 값은 부른 쪽이 쥐고(onChange),
// 끌기가 끝나거나 키를 한 번 누를 때만 onCommit 으로 저장하게 한다 - 끄는 동안 localStorage 를 쓰지 않는다.
import { useRef, useState } from 'react'
import { INSPECTOR_WIDTH, widthAfterDrag, widthAfterKey } from '../../lib/inspectorWidth.js'

export function InspectorResize({ width, onChange, onCommit }) {
  const drag = useRef(null)            // { x, width, last } - 끌기를 시작한 자리와 마지막으로 낸 폭
  const [dragging, setDragging] = useState(false)
  const onPointerDown = (e) => {
    if (e.button !== 0) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = { x: e.clientX, width, last: width }
    setDragging(true)
  }
  const onPointerMove = (e) => {
    const d = drag.current
    if (!d) return
    const next = widthAfterDrag(d.width, d.x, e.clientX)
    if (next === d.last) return
    d.last = next
    onChange(next)
  }
  const end = (e) => {
    const d = drag.current
    if (!d) return
    drag.current = null
    setDragging(false)
    try { e.currentTarget.releasePointerCapture(e.pointerId) } catch { /* 이미 놓인 포인터 */ }
    onCommit(d.last)
  }
  const onKeyDown = (e) => {
    const next = widthAfterKey(width, e.key)
    if (next == null) return
    e.preventDefault()
    if (next !== width) { onChange(next); onCommit(next) }
  }
  return (
    <div role="separator" aria-orientation="vertical" aria-label="Resize inspector" tabIndex={0} data-testid="inspector-resize" data-dragging={dragging}
      aria-valuenow={width} aria-valuemin={INSPECTOR_WIDTH.min} aria-valuemax={INSPECTOR_WIDTH.max}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={end} onPointerCancel={end} onKeyDown={onKeyDown}
      onDoubleClick={() => { onChange(INSPECTOR_WIDTH.initial); onCommit(INSPECTOR_WIDTH.initial) }}
      className="group absolute inset-y-0 -left-1 z-sticky w-2 cursor-col-resize touch-none outline-none">
      <span className="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 bg-transparent transition-colors group-hover:bg-blue group-focus-visible:bg-blue group-data-[dragging=true]:bg-blue" />
    </div>
  )
}
