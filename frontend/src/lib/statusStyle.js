// 상태 → 색의 유일한 출처(D118). 전부 CSS 토큰이다 — 새 색 리터럴을 만들지 않는다.
//
// 캔버스 타일 테두리·대화 보기·상태 낱말·타임라인 막대·Runs 목록이 같은 말을 해야 한다. 옛 코드는 같은 표가
// 여덟 벌(ExecutionView STATUS_COLOR · NodePanel STATE_COLOR · RunTimeline BAR · Runs STATUS_BADGE · AgentPicker·AgentDetail
// TONE · useAgentStatus DOT_COLOR · Inspector ExecRecord)이라 한 자리만 고치면 화면끼리 갈렸다.

// 노드·run 상태 → 색. 이벤트 v2 상태 8종(D108)과 옛 status 어휘(ok|failed|timeout|parse_error|stopped)와
// run 상태(completed|failed|stopped|aborted_budget|verification_failed)를 같이 받는다.
// 실행 중 = 밝은 초록(+ .node-live 숨쉬는 링), 완료 = 차분한 초록 — 둘을 가르는 건 색이 아니라 링의 움직임과 상태 글자다.
export const STATE_COLOR = {
  running: 'var(--color-live)',
  done: 'var(--color-ok)', ok: 'var(--color-ok)', completed: 'var(--color-ok)',
  failed: 'var(--color-err)', timeout: 'var(--color-err)', parse_error: 'var(--color-err)',
  error: 'var(--color-err)', aborted_budget: 'var(--color-err)', verification_failed: 'var(--color-err)',
  usage_limited: 'var(--color-warn)',
  skipped: 'var(--color-dim)', stopped: 'var(--color-dim)', idle: 'var(--color-dim)',
  // 이벤트 v2(D108) — waiting 은 '사람이 필요하다', queued 는 차례를 기다린다
  waiting: 'var(--color-warn)', queued: 'var(--color-mut)',
}
export const stateColor = (state, fallback = 'var(--color-mut)') => STATE_COLOR[state] || fallback

// 상태 → 상태 낱말(StateWord)의 tone: 실패류는 err, 기다림·사용량 초과는 waiting, 도는 중은 live
export function stateTone(state) {
  if (state === 'running') return 'live'
  if (state === 'waiting' || state === 'usage_limited') return 'waiting'
  if (['failed', 'timeout', 'parse_error', 'error', 'aborted_budget', 'verification_failed'].includes(state)) return 'err'
  if (['done', 'ok', 'completed'].includes(state)) return 'ok'
  return 'idle'
}

// 타임라인 막대의 채움과 그 위의 글자 — 끝난 막대는 무채색, 도는 막대는 먹색에 숨을 쉰다(.node-bar-live). 색은 사람이 볼 일(실패 · 기다림)에만 선다(D769)
export function barStyle(state) {
  const tone = stateTone(state)
  if (tone === 'err' || tone === 'waiting') return { background: stateColor(state), color: 'var(--on-acc)' }
  if (tone === 'live') return { background: 'var(--color-ink)', color: 'var(--color-panel)' }
  return { background: tone === 'ok' ? 'var(--color-line2)' : 'var(--color-line)', color: 'var(--color-ink)' }
}
