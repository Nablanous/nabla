// 보이는 창에서만 도는 주기 읽기 — 가려진 창(`document.hidden`)에서는 쉬고, 다시 보이면 곧바로 읽는다. 첫 읽기는 창이 가려져 있어도 부른다.
export const pageHidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden'

/** 창이 다시 보일 때마다 `fn` 을 부른다 - 끊는 함수를 돌려준다 */
export function onPageShown(fn) {
  if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') return () => {}
  const listen = () => { if (!pageHidden()) fn() }
  document.addEventListener('visibilitychange', listen)
  return () => document.removeEventListener('visibilitychange', listen)
}

/** `ms` 마다 `fn` 을 부르되 가려진 차례는 건너뛰고 창이 다시 보이면 곧바로 부른다. 첫 호출은 부르는 쪽의 몫이다. 멈추는 함수를 돌려준다 */
export function intervalWhileVisible(fn, ms) {
  const timer = setInterval(() => { if (!pageHidden()) fn() }, ms)
  const off = onPageShown(fn)
  return () => { clearInterval(timer); off() }
}

/** `load()` 를 곧바로 부르고 끝날 때마다 `ms` 뒤에 다시 부른다. 가려진 창에서는 다음 차례가 쉬고 다시 보이면 곧바로 부른다. 도는 읽기와 겹쳐 부르지 않는다.
 *  `load` 는 약속을 돌려줄 수 있고 실패는 `load` 가 처리한다. 멈추는 함수를 돌려준다 */
export function pollWhileVisible(load, ms) {
  let timer = null
  let busy = false
  let live = true
  const run = () => {
    clearTimeout(timer)
    if (!live || busy) return
    busy = true
    new Promise((resolve) => resolve(load())).catch(() => {}).finally(() => {
      busy = false
      if (live) timer = setTimeout(() => { if (!pageHidden()) run() }, ms)
    })
  }
  const off = onPageShown(run)
  run()
  return () => { live = false; clearTimeout(timer); off() }
}
