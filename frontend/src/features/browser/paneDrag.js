// 칸 · pane 끌기(D196) — HTML5 끌어 놓기. 끄는 것은 이 모듈이 쥔다(dragover 에서는 dataTransfer 의 값을 읽을 수 없다). 끄는 동안은 모든
// 웹 뷰를 숨긴다 — 네이티브 뷰는 HTML 위에 그려지고 그 위를 지나는 끌기 사건을 페이지가 받기 때문이다(놓는 자리 표시도 가려진다).
// 끌어 나르는 자료형은 이 앱만 아는 이름이다 — `text/plain` 이면 대화 입력칸이나 페이지에 놓을 때 칸 id 가 글로 붙는다.
import { useSyncExternalStore } from 'react'
import { setBrowserCover } from './overlay.js'

export const DRAG_TYPE = 'application/x-nabla-pane-item'

let drag = null          // { kind: 'tab' | 'pane', id }
let hover = null         // { kind: 'body', paneId, zone, rect } | { kind: 'strip', paneId, x, top, height } — 놓을 자리 표시
let armed = false
let snapshot = { drag, hover }
const listeners = new Set()
const emit = () => { snapshot = { drag, hover }; for (const listener of listeners) listener() }

export function startDrag(event, item) {
  try {
    event.dataTransfer.setData(DRAG_TYPE, JSON.stringify(item))
    event.dataTransfer.effectAllowed = 'move'
  } catch { /* 자료를 싣지 못하면 이 앱 안의 놓기만 듣는다 */ }
  drag = item
  arm()
  // dragstart 안에서 화면을 바꾸면 Chromium 이 끌기를 바로 끝낼 수 있어 다음 차례로 미룬다
  setTimeout(() => {
    if (drag !== item) return
    setBrowserCover('drag', true)
    emit()
  }, 0)
}

export function endDrag() {
  disarm()
  if (!drag && !hover) return
  drag = null
  hover = null
  setBrowserCover('drag', false)
  emit()
}

export const currentDrag = () => drag
export const isPaneDrag = (event) => Boolean(drag) && Array.from(event.dataTransfer?.types || []).includes(DRAG_TYPE)

const sameHover = (a, b) => (a === b) || (Boolean(a) && Boolean(b) && Object.keys({ ...a, ...b })
  .every((key) => (key === 'rect' ? ['x', 'y', 'width', 'height'].every((k) => a.rect?.[k] === b.rect?.[k]) : a[key] === b[key])))

export function setDropHover(next) {
  if (sameHover(hover, next)) return
  hover = next
  emit()
}

// 끝을 놓친 끌기 — 끌던 요소가 놓기 전에 사라지면 dragend 가 문서까지 오지 않는다. 놓은 뒤의 첫 마우스 움직임(눌린 단추 없음)으로 걷는다
function onMissedEnd(event) {
  if (event.buttons === 0) endDrag()
}
const onDropAnywhere = () => setTimeout(endDrag, 0)   // 놓을 자리의 처리기가 끄는 것을 읽은 뒤에 걷는다

function arm() {
  if (armed || typeof window === 'undefined') return
  armed = true
  document.addEventListener('dragend', endDrag, true)
  window.addEventListener('drop', onDropAnywhere)
  window.addEventListener('mousemove', onMissedEnd, true)
}

function disarm() {
  if (!armed) return
  armed = false
  document.removeEventListener('dragend', endDrag, true)
  window.removeEventListener('drop', onDropAnywhere)
  window.removeEventListener('mousemove', onMissedEnd, true)
}

export function usePaneDrag() {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener) },
    () => snapshot, () => snapshot)
}
