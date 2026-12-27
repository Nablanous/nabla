// Repository 의 파일(스킬 · 평가)을 번들 폴더로 끄는 상태(D611) - 기록 판의 대화 끌기(features/side-chat/sessionDrag.js, D604)와 같은 꼴이다.
// 자료형은 이 앱만 아는 이름이고(`text/plain` 이면 입력칸에 id 가 글로 붙는다), dragstart 안에서 화면을 바꾸면 Chromium 이 끌기를 바로 끝낼 수 있어
// 놓을 자리의 표시는 다음 차례에 세우며, 끄는 동안 네이티브 웹 뷰를 가린다. 끝을 놓친 끌기(끄는 사이 행이 목록에서 빠지면 dragend 가 문서까지 오지 않는다)는
// 놓은 뒤의 첫 마우스 움직임(눌린 단추 없음)으로 걷는다.
import { useSyncExternalStore } from 'react'
import { setBrowserCover } from '../browser/overlay.js'

/** 끌기 자료의 종류 - 다른 끌기(파일 · 글 · 칸 · 대화)와 섞이지 않는다 */
export const ITEM_DRAG_TYPE = 'application/x-nabla-repository-item'
const COVER = 'repository-item-drag'

let dragged = null                // 지금 끄는 파일 - `{ key, source }`(source 는 bundleFolders.dropPlan 의 꼴) 또는 null
let snapshot = null               // 화면이 읽는 값 - dragstart 다음 차례에만 바뀐다
let armed = false
const listeners = new Set()
const emit = () => { snapshot = dragged; for (const listener of listeners) listener() }

/** 파일 끌기가 시작됐다(행의 dragstart) - `source` 는 `{ from: 'library', name }` 또는 `{ from: 'bundle', bundle, path, stem }` */
export function startItemDrag(event, key, source) {
  if (!key || !source) return
  try {
    event.dataTransfer.setData(ITEM_DRAG_TYPE, key)
    event.dataTransfer.effectAllowed = 'copyMove'
  } catch { /* 자료를 싣지 못하면 놓을 자리가 이 모듈의 값을 읽는다 */ }
  const item = { key, source }
  dragged = item
  arm()
  setTimeout(() => {
    if (dragged !== item) return
    setBrowserCover(COVER, true)
    emit()
  }, 0)
}

/** 끌기가 끝났다(놓았거나 그만뒀거나 끝을 놓쳤다) */
export function endItemDrag() {
  disarm()
  if (dragged === null && snapshot === null) return
  dragged = null
  setBrowserCover(COVER, false)
  emit()
}

/** 지금 끄는 파일(없으면 null) - 놓을 자리의 dragover 는 dataTransfer 의 값을 읽을 수 없어 이것을 본다 */
export const draggedItem = () => dragged

/** 이 끌기 사건이 Repository 파일 끌기인가 */
export const isItemDrag = (event) => Boolean(dragged) && Array.from(event.dataTransfer?.types || []).includes(ITEM_DRAG_TYPE)

/** 지금 끄는 파일(없으면 null) - 바뀔 때만 다시 그린다 */
export function useItemDrag() {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener) }, () => snapshot, () => null)
}

function onMissedEnd(event) {
  if (event.buttons === 0) endItemDrag()
}
const onDropAnywhere = () => setTimeout(endItemDrag, 0)   // 놓을 자리의 처리기가 끄는 것을 읽은 뒤에 걷는다

function arm() {
  if (armed || typeof window === 'undefined') return
  armed = true
  document.addEventListener('dragend', endItemDrag, true)
  window.addEventListener('drop', onDropAnywhere)
  window.addEventListener('mousemove', onMissedEnd, true)
}

function disarm() {
  if (!armed) return
  armed = false
  document.removeEventListener('dragend', endItemDrag, true)
  window.removeEventListener('drop', onDropAnywhere)
  window.removeEventListener('mousemove', onMissedEnd, true)
}
