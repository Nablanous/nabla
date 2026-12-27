// Usage 화면(D671)의 읽기 — 고른 기간의 한 벌(`GET /api/usage/summary`)과 오늘의 지출(`GET /api/spend/today`, 읽기만).
// 기간을 바꾸면 앞 요청을 끊고 다시 읽는다 — 늦게 온 앞 기간의 답이 나중에 고른 기간을 덮지 않는다. 탭이 보이는 동안만 60초마다 다시 읽는다.
// 지출은 결제 경로의 읽기 라우트 하나만 부르고 실패하면 그 칸만 `—` 이다(화면 전체를 오류로 만들지 않는다). `once`(사용량 창, D724)면 기간마다 한 번만 읽고 지출은 부르지 않는다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'

const POLL_MS = 60_000

export default function useUsageSummary(period, { active = true, once = false } = {}) {
  const [state, setState] = useState({ data: null, error: null, period: null, at: null })
  const [spend, setSpend] = useState({ value: null, failed: false })
  const [busy, setBusy] = useState(false)
  const req = useRef(null)

  const load = useCallback((p) => {
    req.current?.abort()
    const ctrl = new AbortController()
    req.current = ctrl
    setBusy(true)
    return api.usageSummary(p, ctrl.signal)
      .then((data) => { if (!ctrl.signal.aborted) setState({ data, error: null, period: p, at: Date.now() }) })
      .catch((e) => {
        if (ctrl.signal.aborted || e?.name === 'AbortError') return
        // 다른 기간의 숫자는 버린다 - 새 기간 탭 아래에 앞 기간의 칸 · 막대 · "Updated" 가 남지 않는다(오류만 보인다)
        setState((s) => (s.period === p
          ? { ...s, error: e?.message || 'Request failed' }
          : { data: null, at: null, error: e?.message || 'Request failed', period: p }))
      })
      .finally(() => { if (req.current === ctrl) { req.current = null; setBusy(false) } })
  }, [])

  const loadSpend = useCallback(() => !once && api.spendToday()
    .then((value) => setSpend({ value, failed: false }))
    .catch(() => setSpend((s) => ({ value: s.value, failed: true }))), [once])

  useEffect(() => {
    if (!active) return undefined
    load(period)
    loadSpend()
    if (once) return undefined
    // 앞 읽기가 아직 돌면 이번 주기는 건너뛴다 - 끊고 다시 읽으면 60초보다 느린 한 벌은 영영 그려지지 않는다
    const tick = setInterval(() => {
      if (document.visibilityState !== 'visible') return
      loadSpend()
      if (!req.current) load(period)
    }, POLL_MS)
    return () => clearInterval(tick)
  }, [active, once, period, load, loadSpend])

  useEffect(() => () => req.current?.abort(), [])

  // 고른 기간의 값만 화면에 보인다 — 기간을 막 바꾼 동안에는 뼈대(로딩)다
  const current = state.period === period ? state : { data: null, error: null, at: null }
  return { data: current.data, error: current.error, at: current.at, busy, spend: spend.value, spendFailed: spend.failed,
    reload: () => { loadSpend(); return load(period) } }
}
