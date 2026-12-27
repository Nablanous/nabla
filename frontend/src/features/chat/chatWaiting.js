// 레일의 Chat 항목에 서는 대기 수(D733 · D769). 값은 런타임의 `waitingThreads` 다(계약 `runtime/docs/nabla/interface.md` 6절).
import { useMemo, useSyncExternalStore } from 'react'
import { engineRequestRows } from '../../lib/agentsWaiting.js'
import { useLiveEngineRequests } from '../../lib/liveData.js'
import { needsYouStatus } from '../../lib/railStatus.js'
import { useEngineViews } from '../engine-chat/chatViews.js'
import { runtimeHandleNow } from './runtimeHost.js'

const NONE = Object.freeze([])
const NO_SOURCE = Object.freeze({ current: () => NONE, subscribe: () => () => {} })

/** 사람을 기다리는 대화의 수 - Needs you 가 이미 세는 대화는 뺀다. Chat 이 보이는 동안은 없다 */
export function useChatRailMark(chatVisible) {
  const { ready } = useEngineViews()
  const source = (ready && runtimeHandleNow()?.waitingThreads) || NO_SOURCE
  const waiting = useSyncExternalStore(source.subscribe, source.current, source.current)
  const { rows } = useLiveEngineRequests(ready)
  const inNeedsYou = new Set(chatVisible ? [] : engineRequestRows(rows).map((row) => row.engine.threadId))
  const count = chatVisible ? 0 : waiting.filter((id) => !inNeedsYou.has(id)).length
  return useMemo(() => (count ? { chat: { badge: { count }, status: needsYouStatus(count) } } : null), [count])
}
