// Chat 턴의 작업 기록(Trace, D588)이 쓰는 시간 글 — 순수 함수라 node 로 잰다(tests/surface/test_trace_format_logic.py).
// 계산은 서버가 한다(backend/turn_trace.py). 여기서는 서버가 준 초를 사람이 읽는 글로 바꾸기만 한다.

// 길이 — 1분 미만은 소수 한 자리(`4.8s`), 그 위는 `1m 15s` · `1h 6m`. 모르면 `—`(0초와 다르다).
// 보일 값(소수 한 자리)으로 단위를 고른다 — 59.95초가 `60.0s` 로 나오지 않게(검토 FE5)
export function durationText(seconds) {
  const s = Number(seconds)
  if (seconds == null || !Number.isFinite(s) || s < 0) return '—'
  const shown = s.toFixed(1)
  if (Number(shown) < 60) return `${shown}s`
  const whole = Math.round(s)
  return whole < 3600 ? `${Math.floor(whole / 60)}m ${whole % 60}s` : `${Math.floor(whole / 3600)}h ${Math.floor((whole % 3600) / 60)}m`
}

// 턴 시작 기준 시각 — `+0:03`, 한 시간부터 `+1:02:03`. 모르면 빈 글
export function offsetText(seconds) {
  const s = Number(seconds)
  if (seconds == null || !Number.isFinite(s) || s < 0) return ''
  const whole = Math.floor(s)
  const mm = String(Math.floor((whole % 3600) / 60)).padStart(whole >= 3600 ? 2 : 1, '0')
  const ss = String(whole % 60).padStart(2, '0')
  return whole >= 3600 ? `+${Math.floor(whole / 3600)}:${mm}:${ss}` : `+${mm}:${ss}`
}
