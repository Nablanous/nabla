// Esc 스택의 창과 팝오버가 공유하는 셈. 겹친 창 하나를 닫아도 마지막 겹이 남으면 뷰는 숨는다.
import { useLayoutEffect, useSyncExternalStore } from 'react'
import { browserCall } from './browserBridge.js'

const owners = new Set()
const listeners = new Set()
let reported = false
let queued = false
function changed() {
  // 메뉴에서 모달로 넘기는 같은 커밋의 cleanup/setup 사이에 뷰를 잠깐 드러내지 않는다.
  if (!queued) {
    queued = true
    queueMicrotask(() => {
      queued = false
      const open = owners.size > 0
      if (reported !== open) browserCall('overlay', open)
      reported = open
    })
  }
  for (const listener of listeners) listener()
}
export function useBrowserOverlay(enabled = true) {
  useLayoutEffect(() => {
    if (!enabled) return undefined
    const owner = {}
    owners.add(owner)
    changed()
    return () => { owners.delete(owner); changed() }
  }, [enabled])
}
// 컴포넌트의 수명이 아니라 사람의 몸짓에 걸린 덮개 — 칸 · pane 을 끄는 동안과 나눔선을 잡은 동안(D196). 네이티브 뷰는 HTML 위에 그려지고
// 끄는 사건까지 가로채므로 몸짓이 끝날 때까지 모든 뷰를 숨긴다. 같은 key 를 두 번 켜도 하나다
const gestures = new Map()
export function setBrowserCover(key, on) {
  if (on && !gestures.has(key)) {
    const owner = {}
    gestures.set(key, owner)
    owners.add(owner)
    changed()
  } else if (!on && gestures.has(key)) {
    owners.delete(gestures.get(key))
    gestures.delete(key)
    changed()
  }
}
export function useBrowserCovered() {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener) },
    () => owners.size > 0, () => false)
}
