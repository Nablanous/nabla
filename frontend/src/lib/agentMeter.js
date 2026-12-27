// 사이드바 `Agents` 줄의 미터(pip) 규칙(ux12-traycer-extras) — 누가 일하고 누가 기다리는지를 접힌 줄에서도 점으로 본다.
// 동작은 Traycer 의 `agent-meter.tsx` 를 참고했다: 점은 최대 4개, 사람을 기다리는 것은 **마지막 자리 하나**, 넘치면 `+N`.
// Nabla 의 상태는 working · waiting 둘뿐이라 Traycer 의 background 점은 없다. 코드는 옮기지 않았다.

export const MAX_PIPS = 4

const count = (n) => (typeof n === 'number' && Number.isFinite(n) && n > 0 ? Math.floor(n) : 0)

/** `{ pips, more, label }` — `pips` 는 `'busy' | 'waiting'` 의 앞에서부터 그리는 목록, `more` 는 못 그린 에이전트 수,
 *  `label` 은 접근 문구(`2 working, 1 waiting for you`)이고 아무도 없으면 빈 글이다. */
export function meterPips({ busy = 0, waiting = 0, max = MAX_PIPS } = {}) {
  const b = count(busy)
  const w = count(waiting)
  if (!b && !w) return { pips: [], more: 0, label: '' }
  const slots = Math.max(1, count(max) || MAX_PIPS)
  const attention = w > 0 ? 1 : 0                       // 기다림은 마지막 자리를 예약한다
  const pips = Array(Math.min(b, slots - attention)).fill('busy')
  if (attention) pips.push('waiting')
  const parts = []
  if (b) parts.push(`${b} working`)
  if (w) parts.push(`${w} waiting for you`)
  return { pips, more: b + w - pips.length, label: parts.join(', ') }
}

/** 활동(`useAgentActivity` 의 `busyAgents` · `waitingAgents` 집합)에서 미터가 셀 수 `{ busy, waiting }`. 기다리는 에이전트는 일하는 쪽에서 뺀다 - 한 에이전트가 한 노드에서
 *  기다리고 다른 노드에서 일해도 기다림 하나다(옛 사이드바 `Agents` 행의 점과 같은 우선순위: waiting 이 이긴다). 집합 대신 배열이 와도 · 칸이 없어도 · activity 가
 *  null 이어도 0 을 센다(옛 `SidebarAgents` 안의 셈을 순수 함수로 옮겼다, app-frame AF2). */
export function meterCounts(activity) {
  const asSet = (v) => (v instanceof Set ? v : new Set(Array.isArray(v) ? v : []))
  const waiting = asSet(activity && activity.waitingAgents)
  const busy = [...asSet(activity && activity.busyAgents)].filter((id) => !waiting.has(id)).length
  return { busy, waiting: waiting.size }
}

/** Agent Hub 레일 항목의 툴팁 둘째 줄 · `aria-describedby` 글. 점(`'waiting'` 이 `'busy'` 를 이긴다) 문장 뒤에 미터 글(`2 working, 1 waiting for you`)을 ` · ` 로 잇는다.
 *  점도 미터도 없으면 빈 글(둘째 줄이 없다). */
export function agentHubStatus({ dot = null, activity = null } = {}) {
  const note = dot === 'waiting' ? 'A run is waiting for your approval' : dot === 'busy' ? 'A run is in progress' : ''
  const { label } = meterPips(meterCounts(activity))
  return [note, label].filter(Boolean).join(' · ')
}
