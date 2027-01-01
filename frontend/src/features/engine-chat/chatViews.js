// Chat 의 엔진 보기(D660 - 엔진 사이드바의 Inbox · Tasks 줄과 `/nabla/*` 페이지)를 잇는 모듈 수준 저장소다(Provider 없음, openRequest.js 와 같은 꼴). 두 방향이다:
//   · 셸 → 런타임 - Inbox 의 수와 읽지 않은 소식, Tasks 의 도는 호(`counts`). App 이 놓고, 네이티브 런타임이 호스트의 `badges` 로 읽는다(features/chat/runtimeHost.js).
//   · 런타임 → 셸 - Chat 의 런타임이 떠서 보기를 열 수 있는가(`ready`)와 화면에 있는 런타임의 보기(`view`, 없으면 null). RuntimeChat 이 놓고 App 이 읽는다:
//     Inbox · Tasks 를 여는 입구가 런타임에 그 보기를 청할지 옛 전체 화면으로 물러날지, 시작 승인 창이 기다릴지(`view === 'inbox'`). 엔진이 서기 전에 먼저 그린
//     Chat(D783)은 `ready` 가 아니지만 그 안에서 연 보기는 화면의 사실이라 `view` 로 알린다.
// 런타임이 뜨는 중인가(`booting`)도 놓는다. 그 사이의 Inbox · Tasks 청은 App 이 걸어 두고(`useQueuedView`) 런타임이 받지 못하면 전체 화면으로 물러난다.
// 값이 같으면 스냅숏을 바꾸지 않는다 - 구독한 화면은 바뀔 때만 다시 그린다.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { isChatView } from './engineChat.js'
import { currentOpenRequest, requestOpenView, takeOpenRequest, useLatestOpenSeq } from './openRequest.js'

const NO_COUNTS = Object.freeze({ inbox: 0, unread: false, live: false })
const NO_RUNTIME = Object.freeze({ ready: false, view: null })

let counts = NO_COUNTS
let runtime = NO_RUNTIME
let drawn = false          // 런타임의 화면이 그려져 있는가
let reported = null        // 런타임이 마지막으로 알린 보기 - 런타임은 바뀔 때만 알리므로 그려져 있지 않은 동안의 것도 둔다
let booting = false
const countListeners = new Set()
const runtimeListeners = new Set()
const emit = (listeners) => { for (const fn of [...listeners]) fn() }

/** 런타임에 알릴 수와 표지를 놓는다 - `inbox` 는 사람의 답을 기다리는 것의 수(자르기는 `viewsBadges` 가 한다), `unread` 는 읽지 않은 소식이 있는가, `live` 는 도는 Task 가 있는가 */
export function setViewCounts({ inbox = 0, unread = false, live = false } = {}) {
  const next = { inbox: Number.isFinite(inbox) ? inbox : 0, unread: unread === true, live: live === true }
  if (next.inbox === counts.inbox && next.unread === counts.unread && next.live === counts.live) return
  counts = Object.freeze(next)
  emit(countListeners)
}

/** 수와 표지가 바뀌면 부른다 - 되돌린 함수로 끊는다 */
export const subscribeViewCounts = (fn) => { countListeners.add(fn); return () => countListeners.delete(fn) }

/** 지금의 `{inbox, unread, live}` */
export const viewCountsNow = () => counts

/** `{inbox, unread, live}` */
export const useViewCounts = () => useSyncExternalStore(subscribeViewCounts, viewCountsNow, viewCountsNow)

function setRuntime(next) {
  if (next.ready === runtime.ready && next.view === runtime.view) return
  runtime = Object.freeze(next)
  emit(runtimeListeners)
}

/** Chat 의 런타임이 떠서 보기를 열 수 있다(`true`) · 내려갔다(`false`). `shown` 은 그 화면이 그려져 있는가다 - 서기 전에 먼저 그린 Chat 은 `(false, true)` 이고,
 *  그려져 있지 않으면 보기도 없다 */
export function setRuntimeReady(ready, shown = ready) {
  drawn = shown === true
  setRuntime({ ready: ready === true, view: drawn ? reported : null })
}

/** 런타임이 알린 보기(호스트의 `onView`) - 둘 밖의 값은 null(그 페이지가 아니다) */
export function setEngineView(view) {
  reported = isChatView(view) ? view : null
  if (drawn) setRuntime({ ready: runtime.ready, view: reported })
}

const subscribeRuntime = (fn) => { runtimeListeners.add(fn); return () => runtimeListeners.delete(fn) }
const runtimeSnapshot = () => runtime

/** 지금의 `{ready, view}` - 한 번 걸어 둔 받이(창 사건)가 렌더 밖의 최신 값을 읽을 때 */
export const engineViewsNow = runtimeSnapshot

/** `{ready, view}` - App 이 입구의 길과 시작 승인 창의 기다림을 고른다 */
export const useEngineViews = () => useSyncExternalStore(subscribeRuntime, runtimeSnapshot, runtimeSnapshot)

/** 런타임이 뜨는 중인가를 놓는다(RuntimeChat) */
export function setEngineBooting(next) {
  if (booting === (next === true)) return
  booting = next === true
  emit(runtimeListeners)
}
export const engineBootingNow = () => booting

/** 뜨는 중에 걸어 둔 보기 청이 런타임이 서기를 기다리는 시간(ms) - 넘으면 전체 화면이다(Inbox 는 사람의 승인 자리라 오래 붙들지 않는다) */
export const VIEW_BOOT_WAIT_MS = 10_000
/** 선 런타임이 걸어 둔 보기를 보이기를 기다리는 시간(ms) */
export const VIEW_ANSWER_MS = 3_000

/**
 * 런타임이 뜨는 중에 청한 Inbox · Tasks - 부탁을 걸어 두고(openRequest.js, 런타임이 서면 연다) 런타임이 받지 못하면(닿지 않음 · 멈춤 · 너무 늦음)
 * `fallBack(view, pick)` 으로 셸의 전체 화면을 연다. 받은 것은 런타임이 **그 보기**를 알렸을 때뿐이다 - 다른 보기의 답은 기다림을 끝내지 않는다.
 * 사람이 Chat 을 떠났거나, 더 새 부탁을 놓았거나, 선 보기에서 다른 곳으로 갔으면 청을 걷고 아무것도 열지 않는다. 기한은 청할 때 정해지고 상태가 흔들려도
 * 다시 늘지 않는다. 고를 항목 `pick` 은 받아들여진 때에만 `arrive(view, pick)` 으로 넘긴다 - 걷힌 청의 항목은 나중에 선 화면에 남지 않는다.
 * 돌려주는 것은 거는 함수 `(view, pick)` 이다
 */
export function useQueuedView(chatVisible, fallBack, arrive) {
  const [queued, setQueued] = useState(null)          // {view, pick, seq, at}
  const actions = useRef(null)
  actions.current = { fallBack, arrive }
  const answerBy = useRef(null)
  const latestSeq = useLatestOpenSeq()
  const starting = useSyncExternalStore(subscribeRuntime, engineBootingNow, engineBootingNow)
  const { ready, view } = useEngineViews()
  useEffect(() => {
    if (!queued) return undefined
    const end = () => {
      setQueued(null)
      takeOpenRequest({ seq: queued.seq })            // 아직 열지 않았으면 걷는다(새 부탁은 남는다)
    }
    const giveUp = () => {
      end()
      actions.current.fallBack(queued.view, queued.pick)
    }
    if (!chatVisible || latestSeq !== queued.seq) { end(); return undefined }
    if (view === queued.view) {
      end()                                           // 먼저 그린 Chat 에서 이미 열려 있으면 부탁이 아직 걸려 있다
      actions.current.arrive(queued.view, queued.pick)
      return undefined
    }
    if (!starting && !ready) { giveUp(); return undefined }
    if (ready) answerBy.current ??= Math.min(Date.now(), queued.at + VIEW_BOOT_WAIT_MS) + VIEW_ANSWER_MS
    const timer = setTimeout(giveUp, (answerBy.current ?? queued.at + VIEW_BOOT_WAIT_MS) - Date.now())
    return () => clearTimeout(timer)
  }, [queued, chatVisible, latestSeq, starting, ready, view])
  return useCallback((target, pick) => {
    requestOpenView(target)
    const request = currentOpenRequest()
    answerBy.current = null
    setQueued({ view: target, pick, seq: request.seq, at: request.at })
  }, [])
}
