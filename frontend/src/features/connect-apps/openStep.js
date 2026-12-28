// 한 번에 하나만 서는 창의 문 - 묻는 쪽은 `ask` 의 약속을 기다리고, 창을 그리는 쪽은 지금의 물음(`current`)을 보다가 그 `done(답)` 으로 닫는다. 답 없이 닫으면 null 이다.
function stepDoor() {
  let step = null
  let count = 0
  const listeners = new Set()
  const show = (next) => {
    step = next
    for (const listener of listeners) listener()
  }
  return {
    current: () => step,
    subscribe(listener) {
      listeners.add(listener)
      return () => { listeners.delete(listener) }
    },
    ask(props, signal) {
      return new Promise((resolve) => {
        if (signal?.aborted) { resolve(null); return }
        count += 1
        const own = { ...props, id: count }
        own.done = (answer = null) => {
          if (step !== own) return
          show(null)
          resolve(answer)
        }
        signal?.addEventListener('abort', () => own.done(), { once: true })
        show(own)
      })
    },
  }
}

export const openStep = stepDoor()
export const ask = (kind, props, signal) => openStep.ask({ ...props, kind }, signal)

/** 공급자를 잇는 창(D880) - Chat 의 연결 카드가 묻고 Chat 칸이 그린다. 답은 이어진 에이전트의 id 다 */
export const openProvider = stepDoor()
