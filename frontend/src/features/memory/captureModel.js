// 정제 대기열(D718)의 순수 판정 - `GET /api/memory/captures` 의 줄(`state` · `reason` 꼬리표)과 `GET /api/settings/memory` 의 자동 저장 · Curator 칸을
// 화면의 낱말로 옮긴다. 상태 · 까닭 꼬리표는 backend/memory/curator.py 의 닫힌 목록이다 - 모르는 꼬리표는 중립 문장으로 읽는다.

export const STATES = ['queued', 'running', 'done', 'failed', 'skipped', 'refused']
// 사람이 다시 줄 세울 수 있는 끝난 상태(curator.py 의 RETRYABLE)
export const RETRYABLE = new Set(['failed', 'skipped', 'refused'])

const STATE_LABELS = { queued: 'Waiting', running: 'Reading', done: 'Done', failed: 'Failed', skipped: 'Skipped', refused: 'Refused' }
// 상태 낱말은 칩이 아니라 글이다 - 실패 · 거절만 글 색을 받는다
const STATE_TONES = { failed: 'text-err', refused: 'text-warn' }
const REASONS = {
  off: 'This was turned off.',
  full: 'Too many runs were waiting.',
  episode_gone: 'The memory of the run was deleted.',
  not_owner_place: "It isn't one of your own runs.",
  not_readable: "The memory of the run couldn't be read.",
  expired: 'It waited more than 7 days.',
  agent_missing: 'The agent is not in Agent Hub.',
  busy: 'The agent was busy.',
  no_runner: "Runs couldn't start on this computer.",
  start_failed: "The agent didn't start.",
  timeout: 'The agent took too long.',
  unparsable: "The agent's answer couldn't be read.",
  nothing_new: 'Nothing new to keep.',
  error: 'Something went wrong.',
  lease_lost: 'Nabla closed before it finished.',
}

export const stateLabel = (state) => STATE_LABELS[state] || String(state || '')
export const stateTone = (state) => STATE_TONES[state] || ''
export const reasonText = (reason) => (reason ? REASONS[reason] || 'Something went wrong.' : '')
export const canRetry = (row) => RETRYABLE.has(row?.state)

/** 줄 하나의 결과 문장 - 끝낸 줄은 남긴 기억 · 링크 수, 나머지는 까닭이다. */
export function outcome(row) {
  if (row?.state === 'done') {
    const written = Number(row.written) || 0
    const linked = Number(row.linked) || 0
    if (!written) return reasonText(row.reason) || 'Nothing new to keep.'
    return `Kept ${written} ${written === 1 ? 'memory' : 'memories'}${linked ? `, ${linked} ${linked === 1 ? 'link' : 'links'}` : ''}.`
  }
  return reasonText(row?.reason)
}

/** 머리의 요약 - 0 인 상태는 빼고 `2 waiting · 1 failed` 꼴이다. 하나도 없으면 빈 글. */
export function countsLine(counts) {
  const parts = []
  for (const state of STATES) {
    const n = Number(counts?.[state]) || 0
    if (n) parts.push(`${n} ${stateLabel(state).toLowerCase()}`)
  }
  return parts.join(' · ')
}

/** Curator 로 고를 수 있는 에이전트 - 로스터의 id 꼴(설정의 `_AGENT_ID`)에 맞는 것만, 지금 고른 id 는 로스터에 없어도 남긴다(지운 에이전트를 숨기지 않는다). */
export function curatorChoices(roster, current) {
  const ok = (id) => typeof id === 'string' && /^[a-z][a-z0-9_-]{0,63}$/.test(id)
  const seen = new Set()
  const out = []
  for (const a of Array.isArray(roster) ? roster : []) {
    if (!ok(a?.id) || seen.has(a.id)) continue
    seen.add(a.id)
    out.push({ id: a.id, name: a.name || a.id })
  }
  if (ok(current) && !seen.has(current)) out.push({ id: current, name: `${current} (not in Agent Hub)` })
  return out
}
