// 레일 팝오버의 "안쪽" 을 DOM 이 아니라 React 트리로 넓힌다(app-frame AF2, AF1 리뷰 P2).
//
// 팝오버 몸통이 portal 로 body 에 그리는 창(`Modal portal` - Needs you 의 Pending actions)은 DOM 으로는 팝오버 밖이라, 그 안을 누르거나 포커스가
// 가면 팝오버의 "바깥 누름 · 포커스 이탈" 이 팝오버를 닫았다. 팝오버가 닫히면 몸통이 사라지고 몸통이 연 창도 같이 사라져 창의 첫 누름이 창을 없앴다.
// 창이 자기 DOM 을 이 context 로 알리면 팝오버가 그 안을 안쪽으로 센다. 팝오버 밖에서 부르면(context 없음) 아무 일도 없다.
import { createContext, useContext, useEffect } from 'react'

export const PopoverScope = createContext(null)

/** `ref`(요소를 든 ref 객체)가 가리키는 DOM 을, 이 컴포넌트를 품은 레일 팝오버의 안쪽으로 등록한다. */
export function useInsidePopover(ref, enabled = true) {
  const scope = useContext(PopoverScope)
  useEffect(() => {
    if (!scope || !enabled) return undefined
    return scope.add(ref)
  }, [scope, enabled, ref])
}
