// 레일의 Chat 항목에 서는 수(D733 · D769 · D900) - 사람의 답을 기다리는 대화와 Inbox 의 일이다. 읽지 않은 소식은 세지 않는다.
// 값은 런타임의 `waitingThreads` · `viewRowsShown` · `shownChat` 이다(계약 `runtime/docs/nabla/interface.md` 6절).
import { useMemo, useSyncExternalStore } from 'react'
import { engineRequestRows } from '../../lib/agentsWaiting.js'
import { useLiveEngineRequests } from '../../lib/liveData.js'
import { waitingText } from '../../lib/railStatus.js'
import { useEngineViews } from '../engine-chat/chatViews.js'
import { runtimeHandleNow } from './runtimeHost.js'

const NONE = Object.freeze([])
const still = () => () => {}

function useSource(source, empty) {
  const read = () => (source ? source.current() : empty)
  return useSyncExternalStore(source ? source.subscribe : still, read, read)
}

/** Chat 이 보이고 그 사이드바가 펴져 있으면 Inbox 줄과 대화의 줄이 말하므로 여기에는 세우지 않는다. 사이드바를 접었거나, 다른 화면에 있거나, 엔진이 꺼져 있으면 이 수가 유일한 자리다.
 *  `inboxWaiting` 은 Inbox 가 세는 수(App)이고, 그 안에 든 대화는 다시 세지 않는다. 지금 화면에 연 대화의 물음도 세지 않는다 */
export function useChatRailMark(chatVisible, inboxWaiting) {
  const { ready } = useEngineViews()
  const runtime = (ready && runtimeHandleNow()) || null
  const waiting = useSource(runtime?.waitingThreads, NONE)
  const rowsShown = useSource(runtime?.viewRowsShown, false)
  const onScreen = useSource(runtime?.shownChat, null)?.threadId
  const { rows } = useLiveEngineRequests(ready)
  const inInbox = new Set(engineRequestRows(rows).map((row) => row.engine.threadId))
  const chats = waiting.filter((id) => !inInbox.has(id) && !(chatVisible && id === onScreen)).length
  const count = chatVisible && rowsShown ? 0 : inboxWaiting + chats
  return useMemo(() => (count ? { chat: { badge: { count }, status: waitingText(count) } } : null), [count])
}
