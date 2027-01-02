// 보이는 창에서만 도는 주기 읽기 — 가려진 창(`document.hidden`)에서는 타이머를 멈추고, 다시 보이면 곧바로 읽는다.
export const pageHidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden'

const bindVisibility = (fn) => {
  if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') return () => {}
  document.addEventListener('visibilitychange', fn)
  return () => document.removeEventListener('visibilitychange', fn)
}

/** 창이 다시 보일 때마다 `fn` 을 부른다 - 끊는 함수를 돌려준다 */
export const onPageShown = (fn) => bindVisibility(() => { if (!pageHidden()) fn() })

/** `ms` 마다 `fn` 을 부르되 가려진 창에서는 타이머를 멈추고 다시 보이면 곧바로 부른 뒤 재개한다. 멈추는 함수를 돌려준다 */
export function intervalWhileVisible(fn, ms) {
  let timer = null
  const stop = () => { if (timer != null) { clearInterval(timer); timer = null } }
  const start = () => { if (timer == null && !pageHidden()) timer = setInterval(() => { if (pageHidden()) stop(); else fn() }, ms) }
  start()
  const off = bindVisibility(() => { if (pageHidden()) stop(); else { fn(); start() } })
  return () => { stop(); off() }
}

/** `load()` 를 곧바로 부르고 끝날 때마다 `ms` 뒤에 다시 부른다. 가려진 창에서는 타이머를 멈추고 다시 보이면 곧바로 부른다. */
export function pollWhileVisible(load, ms) {
  let timer = null, busy = false, live = true
  const stop = () => { clearTimeout(timer); timer = null }
  const run = () => {
    stop()
    if (!live || busy) return
    busy = true
    new Promise((r) => r(load())).catch(() => {}).finally(() => {
      busy = false
      if (live && !pageHidden()) timer = setTimeout(() => { if (!pageHidden()) run() }, ms)
    })
  }
  const off = bindVisibility(() => { if (pageHidden()) stop(); else run() })
  run()
  return () => { live = false; stop(); off() }
}
