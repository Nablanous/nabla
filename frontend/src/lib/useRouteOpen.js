// 거름(`routeGate.js`)을 화면이 구독하는 훅 - React 를 가져오는 쪽은 이 파일 하나다. `routeGate.js` 는 `api.js` 가 읽으므로 아무것도 import 하지 않는다(그 까닭은 거기에).
import { useSyncExternalStore } from 'react'
import { routeOpen, subscribeRouteGate } from './routeGate.js'

/** 그 길이 이 세션에 열려 있는가 - 거름이 바뀌면 다시 그린다. 쓰기 단추처럼 그 길로만 가는 손잡이를 화면이 숨길 때 쓴다. */
export function useRouteOpen(method, url) {
  return useSyncExternalStore(subscribeRouteGate, () => routeOpen(method, url), () => true)
}
