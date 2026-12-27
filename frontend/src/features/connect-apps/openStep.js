let step = null
let count = 0
const listeners = new Set()

function show(next) {
  step = next
  for (const listener of listeners) listener()
}

export const openStep = {
  current: () => step,
  subscribe(listener) {
    listeners.add(listener)
    return () => { listeners.delete(listener) }
  },
}

export function ask(kind, props, signal) {
  return new Promise((resolve) => {
    if (signal?.aborted) { resolve(null); return }
    count += 1
    const own = { ...props, kind, id: count }
    own.done = (answer = null) => {
      if (step !== own) return
      show(null)
      resolve(answer)
    }
    signal?.addEventListener('abort', () => own.done(), { once: true })
    show(own)
  })
}
