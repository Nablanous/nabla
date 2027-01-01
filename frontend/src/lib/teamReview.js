// 팀 점검 응답을 화면의 말과 동작으로 바꾼다(D914).

/** 기간 묶음의 제목 */
export function periodTitle(periodId) {
  return periodId === '30d' ? 'Last 30 days' : 'Last 7 days'
}

/** 앞 기간 비교 툴팁 - 값이 없으면 빈 문자열 */
export function beforeTip(value, periodId) {
  if (value == null || value === '') return ''
  const days = periodId === '30d' ? 30 : 7
  return `${value} in the ${days} days before`
}

/** 작업 시간(시간 단위)을 짧은 화면 글로 바꾼다 */
export function formatHours(hours) {
  if (hours == null || !Number.isFinite(hours)) return null
  if (hours >= 10) return `${Math.round(hours)} h`
  if (hours <= 0) return '0 h'
  return `${Number(hours.toFixed(1))} h`
}

/** 루틴 회차 요약 */
export function formatRounds(rounds) {
  if (!rounds || typeof rounds !== 'object') return null
  const started = Number.isFinite(rounds.started) ? rounds.started : 0
  return rounds.quiet != null ? `${started}, ${rounds.quiet} found nothing` : String(started)
}

/** Last 7 days 묶음에 설 사실 줄들 - 모르는 값은 빼고 토큰 줄은 두지 않는다(Usage 에 있다) */
export function reviewFacts(review) {
  const now = review?.now
  if (!now || typeof now !== 'object') return []
  const before = review?.before && typeof review.before === 'object' ? review.before : null
  const periodId = review?.period?.id || '7d'
  const rows = []

  if (now.pull_requests != null) {
    rows.push({
      key: 'pull_requests',
      label: 'Pull requests merged',
      value: String(now.pull_requests),
      tip: before?.pull_requests != null ? beforeTip(String(before.pull_requests), periodId) : '',
    })
  }
  const hours = formatHours(now.hours)
  if (hours !== null) {
    const beforeHours = formatHours(before?.hours)
    rows.push({
      key: 'hours',
      label: 'Time worked',
      value: hours,
      tip: beforeHours !== null ? beforeTip(beforeHours, periodId) : '',
    })
  }
  const rounds = formatRounds(now.rounds)
  if (rounds !== null) {
    rows.push({
      key: 'rounds',
      label: 'Rounds',
      value: rounds,
      tip: before?.rounds?.started != null ? beforeTip(String(before.rounds.started), periodId) : '',
    })
  }
  return rows
}

/** Work 줄에 설 일한 사람 목록 - 차례가 있는 사람만 많은 차례로 max 명까지 */
export function workShares(now, max = 5) {
  if (!now || !Array.isArray(now.people)) return []
  const hasTokens = (now.tokens || 0) > 0
  return now.people
    .filter((person) => person && (person.turns || 0) > 0)
    .slice(0, max)
    .map((person, index) => ({
      key: person.agent_id || person.node_id || `${person.name || 'person'}:${index}`,
      agentId: person.agent_id || null,
      name: person.name || person.agent_id || 'Agent',
      shareText: hasTokens ? `${Math.round((person.share || 0) * 100)}%` : String(person.turns),
    }))
}

/** 제안 한 줄의 단추와 동작을 정한다. 풀 팀에서만 Remove · Add · Edit role 이 서고 흐름 팀은 Open in Studio 다 */
export function changeAction(change, { pool = true, removeReason = '', canOpenAgent = true, hasNode = true } = {}) {
  const kind = change?.kind || ''
  const target = change?.target || {}
  if (target.type === 'routine') {
    return { kind: 'open-routine', label: 'Open', variant: 'secondary', disabled: !target.id, title: '' }
  }
  if (kind === 'unused') {
    if (!pool) return { kind: 'open-studio', label: 'Open in Studio', variant: 'secondary', disabled: false, title: '' }
    return { kind: 'remove', label: 'Remove', variant: 'danger', disabled: !hasNode || Boolean(removeReason), title: removeReason || '' }
  }
  if (kind === 'helper') {
    if (!pool) return { kind: 'open-studio', label: 'Open in Studio', variant: 'secondary', disabled: false, title: '' }
    return { kind: 'add', label: 'Add', variant: 'secondary', disabled: !target.id, title: '' }
  }
  if (kind === 'lead_alone') {
    if (!pool) return { kind: 'open-studio', label: 'Open in Studio', variant: 'secondary', disabled: false, title: '' }
    return { kind: 'edit-role', label: 'Edit role', variant: 'secondary', disabled: !hasNode, title: '' }
  }
  return { kind: 'open-agent', label: 'Open', variant: 'secondary', disabled: !canOpenAgent || !target.id, title: '' }
}
