// 세션 상태 · 미읽음 표지와 worktree/project 롤업 순수 모델(WP22 · ADE3 · M2, D169).
// 브라우저와 Node 단위 시험(`node --test`) 양쪽에서 외부 의존성 없이 그대로 돈다.

export const URGENCY = Object.freeze({
  Waiting: 5,
  Failed: 4,
  Running: 3,
  Done: 2,
  Stopped: 1,
})

const FAILED_STATUSES = new Set([
  'failed',
  'timeout',
  'aborted_budget',
  'verification_failed',
  'parse_error',
  'error',
])

const COMPLETED_STATUSES = new Set(['completed', 'ok'])

export const chatSessionKey = (sessionId) => (sessionId ? `chat:${sessionId}` : null)
export const runSessionKey = (runId, nodeId = null) => (runId ? (nodeId ? `run:${runId}/${nodeId}` : `run:${runId}`) : null)
export const terminalSessionKey = (terminalId) => (terminalId ? `term:${terminalId}` : null)
export const externalSessionKey = (connection, key) => (connection && key ? `ext:${connection}/${key}` : null)

export function seenSince(seenAt, since, markedUnread = false) {
  if (markedUnread || !seenAt) return false
  if (!since) return true
  if (seenAt === since) return true
  const tSeen = Date.parse(seenAt)
  const tSince = Date.parse(since)
  if (!Number.isNaN(tSeen) && !Number.isNaN(tSince)) return tSeen >= tSince
  return String(seenAt) >= String(since)
}

// M2 §4.2 우선순위 표(1~9행). 터미널 화면 추정은 결코 Done 을 만들지 않는다(D116).
export function evaluateSessionState({
  approvalPending = false,
  approvalReason = null,
  runWaiting = false,
  runWaitingReason = null,
  screenWaiting = false,
  screenReason = null,
  runActive = false,
  hookWorking = false,
  runStatus = null,
  runReason = null,
  completedAt = null,
  since = null,
  seenAt = null,
  markedUnread = false,
  hasCompletedTurn = false,
  worktreeId = null,
} = {}) {
  const status = typeof runStatus === 'string' ? runStatus.trim().toLowerCase() : null
  const effectiveSince = since || completedAt || null
  const completionRef = completedAt || effectiveSince
  const isSeen = seenSince(seenAt, completionRef, markedUnread)

  if (approvalPending) {
    return {
      state: 'Waiting',
      unread: Boolean(markedUnread),
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'approval',
      reason: approvalReason || 'awaiting_permission',
    }
  }
  if (runWaiting || status === 'waiting') {
    return {
      state: 'Waiting',
      unread: Boolean(markedUnread),
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'run',
      reason: runWaitingReason || runReason || 'waiting',
    }
  }
  if (screenWaiting) {
    return {
      state: 'Waiting',
      unread: Boolean(markedUnread),
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'screen',
      reason: screenReason || 'terminal_prompt',
    }
  }
  if (runActive || status === 'running') {
    return {
      state: 'Running',
      unread: Boolean(markedUnread),
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'run',
      reason: runReason || null,
    }
  }
  if (hookWorking) {
    return {
      state: 'Running',
      unread: Boolean(markedUnread),
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'hook',
      reason: null,
    }
  }
  if ((COMPLETED_STATUSES.has(status) || (!status && hasCompletedTurn)) && !isSeen) {
    return {
      state: 'Done',
      unread: true,
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'run',
      reason: null,
    }
  }
  if (FAILED_STATUSES.has(status)) {
    return {
      state: 'Failed',
      unread: Boolean(markedUnread || (completionRef && !isSeen)),
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'run',
      reason: runReason || status,
    }
  }
  if (status === 'stopped') {
    return {
      state: 'Stopped',
      unread: Boolean(markedUnread),
      since: effectiveSince,
      worktree_id: worktreeId,
      evidence: 'run',
      reason: runReason || null,
    }
  }
  return {
    state: null,
    unread: Boolean(markedUnread),
    since: effectiveSince,
    worktree_id: worktreeId,
    evidence: 'none',
    reason: null,
  }
}

export function mostUrgentState(states = []) {
  let best = null
  let bestRank = 0
  for (const st of states) {
    const rank = URGENCY[st] || 0
    if (rank > bestRank) {
      best = st
      bestRank = rank
    }
  }
  return best
}

export function rollupWorktrees(sessions = {}, registeredWorktrees = {}) {
  const grouped = new Map()
  const projectOf = new Map()
  for (const [wtId, meta] of Object.entries(registeredWorktrees || {})) {
    if (!wtId) continue
    grouped.set(wtId, [])
    if (meta && typeof meta === 'object') projectOf.set(wtId, meta.project_id || null)
  }
  for (const row of Object.values(sessions || {})) {
    if (!row || typeof row !== 'object' || !row.worktree_id) continue
    const wtId = row.worktree_id
    if (!grouped.has(wtId)) grouped.set(wtId, [])
    grouped.get(wtId).push(row)
    if (!projectOf.has(wtId) && row.project_id) projectOf.set(wtId, row.project_id)
  }
  const out = {}
  for (const [wtId, items] of grouped.entries()) {
    out[wtId] = {
      state: mostUrgentState(items.map((item) => item.state)),
      unread: items.some((item) => Boolean(item.unread)),
      project_id: projectOf.get(wtId) || null,
    }
  }
  return out
}

export function rollupProjects(worktrees = {}, registeredProjects = []) {
  const grouped = new Map()
  for (const projId of registeredProjects || []) {
    if (projId) grouped.set(projId, [])
  }
  for (const wt of Object.values(worktrees || {})) {
    if (!wt || typeof wt !== 'object' || !wt.project_id) continue
    if (!grouped.has(wt.project_id)) grouped.set(wt.project_id, [])
    grouped.get(wt.project_id).push(wt)
  }
  const out = {}
  for (const [projId, items] of grouped.entries()) {
    out[projId] = {
      state: mostUrgentState(items.map((item) => item.state)),
      unread: items.some((item) => Boolean(item.unread)),
    }
  }
  return out
}

// 세션 상태 → 표지의 tone 과 말(components/StateWord.jsx)
export function sessionDotProps(entry) {
  if (!entry || typeof entry !== 'object') {
    return { tone: 'unknown', pulse: false, label: 'Unknown', title: 'Unknown', unread: false, visible: false }
  }
  const state = entry.state || null
  const unread = Boolean(entry.unread)

  if (state === 'Waiting') {
    return { tone: 'warn', pulse: false, label: 'Waiting', title: 'Waiting', unread, visible: true }
  }
  if (state === 'Running') {
    return { tone: 'live', pulse: true, label: 'Running', title: 'Running', unread, visible: true }
  }
  if (state === 'Done') {
    const title = unread ? 'Done · Unread' : 'Done'
    return { tone: 'ok', pulse: false, label: title, title, unread, visible: true }
  }
  if (state === 'Failed') {
    return { tone: 'err', pulse: false, label: 'Failed', title: 'Failed', unread, visible: true }
  }
  if (state === 'Stopped') {
    return { tone: 'off', pulse: false, label: 'Stopped', title: 'Stopped', unread, visible: true }
  }
  return {
    tone: unread ? 'ok' : 'unknown',
    pulse: false,
    label: unread ? 'Unread' : 'Unknown',
    title: unread ? 'Unread' : 'Unknown',
    unread,
    visible: unread,
  }
}

// 대화 기록 판의 행이 앞 칸에 그리는 점 — 사람이 볼 일이 있는 상태(Waiting · Failed · Stopped)면 그 점의 `sessionDotProps`, 아니면 null 이다.
// Running · Done · 안 읽음과 고른 대화의 도는 턴에는 점이 없다: 모두 초록 점이었고 지난 대화마다 서서 뜻을 잃었다(D530). 도는 턴은 대화 층의 멈춤 단추와
// 진행 글이, 안 읽음은 제목의 굵기가 말한다. 그리는 것과 읽어 주는 것은 따로다 - 화면 읽기 프로그램에는 점이 없는 상태도 `sessionDotProps` 의 label 을 숨은 글로 준다
const ROW_DOT_STATES = new Set(['Waiting', 'Failed', 'Stopped'])
export function sessionRowDot(entry) {
  return entry && ROW_DOT_STATES.has(entry.state) ? sessionDotProps(entry) : null
}

export function sessionOf(snapshot, keyOrChatId) {
  if (!snapshot || !snapshot.sessions || !keyOrChatId) return null
  const key = keyOrChatId.includes(':') ? keyOrChatId : chatSessionKey(keyOrChatId)
  return snapshot.sessions[key] || null
}

export function worktreeOf(snapshot, worktreeId) {
  if (!snapshot || !snapshot.worktrees || !worktreeId) return null
  return snapshot.worktrees[worktreeId] || null
}

export function projectOf(snapshot, projectId) {
  if (!snapshot || !snapshot.projects || !projectId) return null
  return snapshot.projects[projectId] || null
}

export function sessionStateSignature(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return ''
  const sKeys = Object.keys(snapshot.sessions || {}).sort()
  const wKeys = Object.keys(snapshot.worktrees || {}).sort()
  const pKeys = Object.keys(snapshot.projects || {}).sort()
  const sPart = sKeys.map((k) => {
    const r = snapshot.sessions[k] || {}
    return `${k}:${r.state || ''}:${r.unread ? 1 : 0}:${r.since || ''}:${r.worktree_id || ''}:${r.evidence || ''}:${r.reason || ''}`
  }).join('|')
  const wPart = wKeys.map((k) => {
    const r = snapshot.worktrees[k] || {}
    return `${k}:${r.state || ''}:${r.unread ? 1 : 0}:${r.project_id || ''}`
  }).join('|')
  const pPart = pKeys.map((k) => {
    const r = snapshot.projects[k] || {}
    return `${k}:${r.state || ''}:${r.unread ? 1 : 0}`
  }).join('|')
  return `${sPart}#${wPart}#${pPart}`
}
