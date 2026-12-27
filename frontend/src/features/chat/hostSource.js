// Nabla 의 읽기 하나를 런타임이 읽는 꼴(`{current, subscribe, retry}`)로 - 보는 화면이 설 때와 Chat 이 다시 보일 때 읽는다(그 사이 Agent Hub · Studio 에서 바뀌었을 수 있다).
// `current()` 는 읽기의 상태(readStore.js 의 `{phase, data}`)다 - 카드가 읽는 중과 못 읽음을 가른다.
// `every(data)` 를 주면 보는 화면이 있고 Chat 이 보이는 동안 그 답(ms)마다 다시 읽고, null 이면 쉰다. 이런 읽기는 한 번 온 뒤의 실패가 앞의 것을 지우지 않는다(잠깐 끊겨도 진행이 사라지지 않게).
import { chatShownNow, subscribeChatShown } from '../engine-chat/placeOpener.js'
import { readStore } from '../engine-chat/readStore.js'

export function hostSource(read, { every = null } = {}) {
  let last
  let watching = 0
  let timer
  const store = readStore(every === null ? read : async () => {
    try { last = await read() } catch (error) { if (last === undefined) throw error }
    return last
  })
  const again = () => { store.refresh(store.inflight === null, { quiet: true }) }
  if (every !== null) {
    store.subscribe(() => {
      clearTimeout(timer)
      const wait = watching > 0 && chatShownNow() ? every(store.state.data) : null
      if (wait !== null) timer = setTimeout(again, wait)
    })
  }
  return {
    current: store.snapshot,
    retry: () => { store.refresh(true) },
    /** 무언가를 바꾼 뒤의 다시 읽기 - 새 답이 놓이면 풀린다 */
    refresh: () => store.refresh(true, { quiet: true }),
    subscribe: (fn) => {
      watching += 1
      again()
      const offStore = store.subscribe(fn)
      const offShown = subscribeChatShown((shown) => { if (shown) again() })
      return () => {
        watching -= 1
        if (watching === 0) clearTimeout(timer)
        offStore()
        offShown()
      }
    },
  }
}
