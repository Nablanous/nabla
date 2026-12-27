// Esc 로 닫는 모달 스택 — 겹쳐 열린 창(Add agent 위의 dsh 빌더, 설정 위의 확인 상자)에서
// **맨 위 하나만** 닫는다. 창마다 window 리스너를 달면 Esc 한 번에 전부 닫힌다(수정 루프 2).
//
// 마지막에 마운트된 창이 스택 맨 위다. 리스너는 capture 단계 하나뿐이라 Chat 의
// "Esc = 실행 중지" 같은 bubble 리스너는 창이 열려 있는 동안 못 받는다(그게 맞다).
import { useEffect, useRef } from 'react'
import { useBrowserOverlay } from '../features/browser/overlay.js'

const stack = []
let bound = false

function onKey(e) {
  if (e.key !== 'Escape' || !stack.length) return
  const top = stack[stack.length - 1]
  if (top.when && !top.when(e)) return
  e.preventDefault()
  e.stopPropagation()
  e.stopImmediatePropagation()
  top.fn()
}

/** onClose 를 Esc 에 건다. `when(e)` 가 false 를 주면 이번 Esc 는 지나간다(터미널 안 입력 등). */
export function useEscape(onClose, { enabled = true, when = null, overlay = true } = {}) {
  useBrowserOverlay(enabled && overlay)
  const fnRef = useRef(onClose)
  fnRef.current = onClose
  const whenRef = useRef(when)
  whenRef.current = when
  useEffect(() => {
    if (!enabled) return undefined
    const h = { fn: () => fnRef.current && fnRef.current(), when: (e) => (whenRef.current ? whenRef.current(e) : true) }
    stack.push(h)
    if (!bound) { window.addEventListener('keydown', onKey, true); bound = true }
    return () => { const i = stack.indexOf(h); if (i >= 0) stack.splice(i, 1) }
  }, [enabled])
}
