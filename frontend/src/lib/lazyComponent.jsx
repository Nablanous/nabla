import { useEffect, useState } from 'react'

/**
 * 경량 지연 컴포넌트 래퍼 (`App.jsx` 의 `screen()` 과 같은 계약).
 * `React.lazy` + `<Suspense>` 의 300ms 표시 지연을 피하고, 한 번 읽은 모듈은 캐시해
 * 다음 마운트부터 동기적으로 그린다. 실패 시 ErrorBoundary 로 던지며 다음 시도 때 다시 읽는다.
 */
export function lazyComponent(load, { fallback = null, pick = (mod) => mod.default } = {}) {
  let Loaded = null
  let inflight = null
  const read = () => {
    if (Loaded) return Promise.resolve(Loaded)
    if (!inflight) {
      inflight = load().then(
        (mod) => {
          Loaded = pick(mod)
          return Loaded
        },
        (err) => {
          inflight = null
          throw err
        },
      )
    }
    return inflight
  }
  function LazyComponent(props) {
    const [ready, setReady] = useState(() => Boolean(Loaded))
    const [failure, setFailure] = useState(null)
    useEffect(() => {
      if (Loaded) {
        if (!ready) setReady(true)
        return
      }
      let alive = true
      read().then(
        () => { if (alive) setReady(true) },
        (err) => { if (alive) setFailure(Object.assign(err, { reloadPage: true })) },
      )
      return () => { alive = false }
    }, [ready])
    if (failure) throw failure
    return Loaded ? <Loaded {...props} /> : fallback
  }
  LazyComponent.preload = read
  return LazyComponent
}
