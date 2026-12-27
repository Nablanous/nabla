// 팀 검증 기준선 승인 카드(Inbox)의 순수 표시 도우미.

const SHORT_HASH = 12

const CATEGORY_LABELS = {
  verification_file: 'Test',
  fixture: 'Fixture',
  config: 'Config',
  checklist: 'Checklist',
  eval: 'Eval',
  evaluator: 'Evaluator',
}

const STATUS_LABELS = {
  modified: 'Modified',
  added: 'Added',
  deleted: 'Removed',
}

/** 서버 목록에서 사람이 결정할 수 있는 유효한 대기 검증 기준선 승인만 남긴다. */
export function verificationBaselineRows(rows) {
  return (Array.isArray(rows) ? rows : []).filter(
    (doc) => doc && typeof doc === 'object'
      && typeof doc.id === 'string' && doc.id
      && typeof doc.binding === 'string' && doc.binding
      && doc.state === 'pending'
      && typeof doc.old_baseline_hash === 'string' && doc.old_baseline_hash
      && typeof doc.new_baseline_hash === 'string' && doc.new_baseline_hash,
  )
}

export function versionLabel(doc) {
  const raw = doc?.old_baseline_version
  const from = Number.isInteger(raw) && raw >= 1 ? raw : 1
  return `Version ${from} → ${from + 1}`
}

/** 승인 대상(팀 · 실행)을 사람이 구분할 수 있는 짧은 표기로 만든다. */
export function subjectContext(doc) {
  const sub = doc?.subject
  if (!sub || typeof sub !== 'object') return ''
  const rawTeam = [sub.team_name, sub.team_id, sub.squad_name, sub.squad_id]
    .find((v) => typeof v === 'string' && v.trim())?.trim() || ''
  const team = rawTeam && rawTeam !== 'team' && rawTeam !== 'squad' ? rawTeam : ''
  const run = typeof sub.run_id === 'string' && sub.run_id.trim()
    ? sub.run_id.trim()
    : (typeof sub.root_run_id === 'string' ? sub.root_run_id.trim() : '')
  return [team, run].filter(Boolean).join(' · ')
}

export function shortHash(value) {
  if (typeof value !== 'string' || !value) return '—'
  if (value === 'absent') return 'absent'
  return value.slice(0, SHORT_HASH)
}

export function categoryLabel(category) {
  return CATEGORY_LABELS[category] || 'Baseline'
}

export function statusLabel(status) {
  return STATUS_LABELS[status] || 'Changed'
}

/** 변경 항목 한 줄의 메타데이터 요약(원문·비밀 없이 줄 수·판·필드만). */
export function changeDetail(change) {
  if (!change || typeof change !== 'object') return ''
  const parts = []
  if (typeof change.old_version === 'number' && typeof change.new_version === 'number' && change.old_version !== change.new_version) {
    parts.push(`v${change.old_version} to v${change.new_version}`)
  }
  if (typeof change.old_lines === 'number' && typeof change.new_lines === 'number') {
    const delta = change.new_lines - change.old_lines
    parts.push(delta === 0 ? `${change.new_lines} lines` : `${delta > 0 ? '+' : ''}${delta} lines`)
  } else if (typeof change.new_lines === 'number') {
    parts.push(`+${change.new_lines} lines`)
  } else if (typeof change.old_lines === 'number') {
    parts.push(`-${change.old_lines} lines`)
  }
  if (Array.isArray(change.changed_fields) && change.changed_fields.length > 0) {
    parts.push(change.changed_fields.join(', '))
  }
  return parts.join(' · ')
}
