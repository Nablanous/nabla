// Inbox 이어받기(침묵 감지 · 구조화 인수인계 제안) 순수 도우미 — DOM · React 의존 없이 Node 에서 단위 검증한다.
// 카드에는 사람이 읽는 이름만 선다 — 연결 id(`dots-personal`) · 에이전트 id · 체크포인트 단계 slug · task id 는 카드 글에 그리지 않는다.
// 복사하는 재개 패키지(`copyPackText`)는 다른 에이전트가 읽는 글이라 단계 · 시각을 그대로 싣는다(task id 만 걷는다).
import { humanizeId } from './format.js'
import { FALLBACK_NAME } from './personalAgent.js'

const TYPE_LABELS = Object.freeze({
  share_context: 'Share context',
  transfer_manager: 'Transfer manager',
  hand_off_execution: 'Hand off execution',
})

export function handoffTypeLabel(type) {
  return TYPE_LABELS[type] || TYPE_LABELS.share_context
}

export function formatSilentDuration(seconds) {
  const s = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0
  if (s < 60) return `${s}s`
  const mins = Math.floor(s / 60)
  if (mins < 60) return `${mins}m`
  const hours = Math.floor(mins / 60)
  const remMins = mins % 60
  if (hours < 24) return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`
  const days = Math.floor(hours / 24)
  return `${days}d`
}

// 서버의 `handoff_packs.OWNER_CONNECTION` — 이 PC 주인이 화면에서 낸 제안의 연결 자리
const OWNER_CONNECTION = 'owner'
/** 이름을 알 수 없는 연결 · 실행체의 이름 — 연결 id 를 대신 그리지 않는다 */
export const UNKNOWN_ASSISTANT = 'Assistant'

const str = (value) => (typeof value === 'string' ? value.trim() : '')
// 이름 후보 — 비었거나 서버가 이름 대신 id 를 채운 값(`name == id`, tasks.resolve_manager · handoff_silence 의 연결 대체)이면 ''
const nameOr = (value, ...ids) => {
  const name = str(value)
  return name && !ids.some((id) => str(id) === name) ? name : ''
}
const findBy = (rows, key, value) => (Array.isArray(rows) && value
  ? rows.find((row) => row && typeof row === 'object' && row[key] === value) || null
  : null)

/**
 * 신원 하나(`{kind, id, name}` — 서버의 manager · executor · target_* · 침묵 경보의 assistant) → 카드가 그릴 `{ kind, id, name, personal, agent }`.
 * `personal` 은 Inbox 가 읽은 개인 에이전트 문서(`GET /api/personal-agents`), `agent` 는 로스터 문서다 — 얼굴을 고르는 데 쓴다.
 * 이름은 문서의 이름 → 서버가 붙인 이름 순이다. 개인 에이전트 문서의 이름은 Agent Hub 카드(`personalAgent.personalCard`)와 같은 규칙으로
 * 연결 id 와 같을 때만 버리고, 서버가 붙인 이름은 id 와 같으면 버린다(이름이 없을 때 id 로 채운다). 연결은 그 연결에 묶인 개인 에이전트의 이름이고,
 * 묶인 문서가 있는데 이름이 없으면 Agent Hub 처럼 `Personal agent`, 모르는 연결이면 `Assistant`, 이 PC 주인(`owner`)이면 `You` 다. 로스터 에이전트 · 팀은 이름이 없으면 id 를 낱말로 푼다(Inbox 의 다른 카드와 같다).
 */
export function resolveWho(who, { personalAgents = [], roster = [] } = {}) {
  if (!who || typeof who !== 'object') return null
  const kind = str(who.kind)
  const id = str(who.id)
  if (kind === 'personal_agent' || kind === 'connection') {
    if (kind === 'connection' && id === OWNER_CONNECTION) return { kind: 'owner', id, name: 'You', personal: null, agent: null }
    const personal = findBy(personalAgents, kind === 'connection' ? 'connection' : 'id', id)
    const name = nameOr(personal?.name, personal?.connection) || nameOr(who.name, id)
      || (personal || kind === 'personal_agent' ? FALLBACK_NAME : UNKNOWN_ASSISTANT)
    return { kind, id, name, personal, agent: null }
  }
  if (kind === 'agent') {
    const agent = findBy(roster, 'id', id)
    const name = nameOr(agent?.name, id) || nameOr(who.name, id) || (id ? humanizeId(id) : UNKNOWN_ASSISTANT)
    return { kind, id, name, personal: null, agent }
  }
  if (kind === 'team') return { kind, id, name: nameOr(who.name, id) || (id ? humanizeId(id) : 'Team'), personal: null, agent: null }
  return { kind, id, name: nameOr(who.name, id) || UNKNOWN_ASSISTANT, personal: null, agent: null }
}

/** 조용해진 쪽 — 서버의 `assistant`(실행자 → 관리 책임자 → 연결), 없으면 같은 순서로 고른다. */
export function silenceWho(alert, lists) {
  return resolveWho(alert?.assistant || alert?.executor || alert?.manager, lists)
}

/** 카드 머리 오른쪽의 조용한 시간 — `Silent 25m` */
export function silentFor(alert) {
  return `Silent ${formatSilentDuration(alert?.silent_seconds)}`
}

/** 이름 · 조용한 시간 한 줄 — 카드의 접근 이름이 쓴다. */
export function silenceMetaLine(alert, lists) {
  return `${silenceWho(alert, lists)?.name || UNKNOWN_ASSISTANT} · ${silentFor(alert)}`
}

/** 제안을 낸 쪽 — 제안을 올린 연결(`from_connection`)에 묶인 개인 에이전트. */
export function proposalFrom(handoff, lists) {
  return resolveWho({ kind: 'connection', id: handoff?.from_connection }, lists)
}

// 연결의 수신자와 Task 권한을 받는 대상은 다를 수 있다. 후자는 서버가 확인한 신원만 쓴다.
function proposalTarget(handoff) {
  switch (handoff?.handoff_type) {
    case 'transfer_manager': return handoff.target_manager
    case 'hand_off_execution': return handoff.target_executor
    case 'share_context': return handoff.target_agent ?? handoff.share_target
    default: return null
  }
}

/** 넘겨받는 쪽. 대상 없는 맥락 공유는 null 이다. */
export function proposalTo(handoff, lists) {
  const target = proposalTarget(handoff)
  if (target) return resolveWho(target, lists)
  return str(handoff?.to) ? resolveWho({ kind: 'connection', id: str(handoff.to) }, lists) : null
}

export function staleTransfer(handoff) {
  return handoff.handoff_type === 'transfer_manager' && !!handoff.current_manager_revision
    && handoff.expected_manager_revision !== handoff.current_manager_revision
}

// 같은 이름이 여러 신원에 붙었을 때만 식별자를 덧붙인다. 이름만으로 두 대상을 합치지 않는다.
function effectName(target, lists, other) {
  if (!str(target?.id) || !['agent', 'personal_agent'].includes(target.kind)) return ''
  const who = resolveWho(target, lists)
  const sameName = (kind, id, name) => name === who.name && (kind !== who.kind || id !== who.id)
  const duplicate = lists?.personalAgents?.some((a) => sameName('personal_agent', a.id, a.name))
    || lists?.roster?.some((a) => sameName('agent', a.id, a.name))
    || (other && sameName(other.kind, other.id, resolveWho(other, lists)?.name))
  return duplicate ? `${who.name} (${who.id})` : who.name
}

/** 수락 전에만 보이는 효과. Task 연결 · 권한 · 신원이 불명확한 경우 권한을 추정하지 않는다. */
export function proposalEffect(handoff, lists) {
  if (handoff?.status !== 'proposed' || !/^task_[0-9a-f]{32}$/.test(handoff.root_task_id)) return ''
  if (staleTransfer(handoff)) return 'The manager has changed. Ask for a new proposal.'
  const target = proposalTarget(handoff)
  const current = handoff.current_manager
  const name = effectName(target, lists, current)
  if (!name) return ''
  switch (handoff.handoff_type) {
    case 'share_context':
      if (handoff.access === 'read') return `${name} will receive read-only access to this task.`
      if (handoff.access === 'write') return `${name} will receive read and write access to this task.`
      return ''
    case 'transfer_manager': {
      if (current === null) return `${name} will manage this task.`
      if (current?.kind === target.kind && current.id === target.id) return ''
      const previous = effectName(current, lists, target)
      return previous
        ? `${name} will replace ${previous} as manager. ${previous} will lose participant access.`
        : `${name} will become manager. Any previous manager will lose participant access.`
    }
    case 'hand_off_execution':
      return target.kind === 'agent' ? `A child task will be created for ${name}. Starting it requires separate approval.` : ''
    default: return ''
  }
}

/** 제안 카드의 본문 한 줄 — 에이전트가 붙인 제목, 없으면 인계의 종류(`Transfer manager`). */
export function proposalTitle(handoff) {
  return stripRawTaskId(handoff?.title) || handoffTypeLabel(handoff?.handoff_type)
}

/** 카드의 접근 이름 — `Transfer manager from Dots to Hermes`(받는 쪽이 없으면 앞 둘만). */
export function proposalLabel(handoff, lists) {
  const from = proposalFrom(handoff, lists)
  const to = proposalTo(handoff, lists)
  return `${handoffTypeLabel(handoff?.handoff_type)} from ${from?.name || UNKNOWN_ASSISTANT}${to ? ` to ${to.name}` : ''}`
}

const joined = (list) => (Array.isArray(list) ? list.map((item) => stripRawTaskId(String(item ?? ''))).filter(Boolean).join('; ') : '')
const rowsOf = (pairs) => pairs.filter(([, value]) => value).map(([label, value]) => ({ label, text: value }))

/** 제안 카드의 접힌 `Details` 줄 `[{label, text}]` — 본문이 제목이면 목표가 첫 줄이다. 빈 칸은 뺀다. */
export function proposalDetails(handoff) {
  const goal = stripRawTaskId(handoff?.goal)
  return rowsOf([
    ['Goal', goal !== proposalTitle(handoff) ? goal : ''],
    ['Completed', joined(handoff?.completed)],
    ['Remaining', joined(handoff?.remaining)],
    ['Blockers', joined(handoff?.blockers)],
    ['Questions', joined(handoff?.open_questions)],
  ])
}

/** 침묵 카드의 접힌 `Details` 줄 — 최신 체크포인트의 사람 말(멈춘 자리 · 남은 일 · 막힌 일 · 질문)만. 단계 slug · 시각 · 건수는 싣지 않는다. */
export function silenceDetails(alert) {
  const cp = alert?.latest_checkpoint && typeof alert.latest_checkpoint === 'object' ? alert.latest_checkpoint : {}
  return rowsOf([
    ['Last state', stripRawTaskId(cp.current_state)],
    ['Completed', joined(cp.completed)],
    ['Remaining', joined(cp.remaining)],
    ['Blockers', joined(cp.blockers)],
    ['Questions', joined(cp.open_questions)],
  ])
}

const RAW_TASK_ID_PAREN_RE = /\s*\(task_[0-9a-f]{32}\)/gi
const RAW_TASK_ID_BARE_RE = /\btask_[0-9a-f]{32}\b/gi

function stripRawTaskId(text) {
  if (typeof text !== 'string') return ''
  return text
    .replace(RAW_TASK_ID_PAREN_RE, '')
    .replace(RAW_TASK_ID_BARE_RE, '')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/^[\s:·-]+|[\s:·-]+$/g, '')
    .trim()
}

export function cleanTaskTitle(title, fallback = 'Untitled task') {
  const cleaned = stripRawTaskId(title)
  return cleaned || fallback
}

function formatArtifacts(artifacts) {
  if (!Array.isArray(artifacts) || artifacts.length === 0) return []
  return artifacts
    .map((a) => {
      if (typeof a === 'string') return a.trim()
      if (!a || typeof a !== 'object') return ''
      if (a.title && a.url) return `${a.title} (${a.url})`
      return String(a.title || a.url || a.ref || '').trim()
    })
    .filter(Boolean)
}

function formatEarlierCheckpoint(cp) {
  if (!cp || typeof cp !== 'object') return ''
  const parts = []
  const stepTag = cp.step ? `[${cp.step}]` : 'Step'
  const atTag = cp.at ? ` (${cp.at})` : ''
  const state = typeof cp.current_state === 'string' ? cp.current_state.trim() : ''
  parts.push(`${stepTag}${atTag}${state ? `: ${state}` : ''}`)
  if (Array.isArray(cp.decisions) && cp.decisions.length > 0) {
    parts.push(`decisions: ${cp.decisions.join('; ')}`)
  }
  const arts = formatArtifacts(cp.artifacts)
  if (arts.length > 0) {
    parts.push(`artifacts: ${arts.join('; ')}`)
  }
  return parts.join(' | ')
}

export function copyPackText(pack, fallback = '') {
  const tp = pack?.task_pack
  if (tp && typeof tp === 'object' && (tp.task || tp.latest_checkpoint || tp.checkpoints?.length || tp.shared_context?.length)) {
    const lines = []
    const rawTitle = tp.task?.title || ''
    const rawGoal = tp.task?.goal || ''
    const cleanedTitle = stripRawTaskId(rawTitle)
    const cleanedGoal = stripRawTaskId(rawGoal)
    const displayTitle = cleanedTitle || cleanedGoal || (tp.task ? 'Untitled task' : '')
    if (displayTitle) lines.push(`Title: ${displayTitle}`)
    if (cleanedGoal && cleanedGoal !== displayTitle) lines.push(`Goal: ${cleanedGoal}`)
    const status = tp.task?.status || ''
    const mgr = tp.manager?.name || tp.manager?.id || 'Unassigned'
    const exe = tp.executor?.name || tp.executor?.id || 'None'
    if (status || tp.manager || tp.executor) {
      // 값은 Task 의 상태 낱말(`running` 따위)이다 - `Status: <값>` 은 화면 글 검사(test_technical_copy)에 HTTP 상태 코드 꼴로 읽혀 `State` 로 적는다
      lines.push(`State: ${status || 'unknown'} | Manager: ${mgr} | Executor: ${exe}`)
    }
    const taskContext = typeof tp.task?.context === 'string' ? stripRawTaskId(tp.task.context) : ''
    if (taskContext) lines.push(`Context: ${taskContext}`)
    if (Array.isArray(tp.task?.completion_criteria) && tp.task.completion_criteria.length > 0) {
      const criteria = tp.task.completion_criteria.map((c) => String(c || '').trim()).filter(Boolean)
      if (criteria.length > 0) lines.push(`Completion criteria: ${criteria.join('; ')}`)
    }
    const cp = tp.latest_checkpoint
    if (cp && typeof cp === 'object') {
      const stepTag = cp.step ? ` [${cp.step}]` : ''
      const atTag = cp.at ? ` (${cp.at})` : ''
      if (cp.current_state) lines.push(`Latest checkpoint${stepTag}${atTag}: ${cp.current_state}`)
      if (Array.isArray(cp.completed) && cp.completed.length > 0) lines.push(`Completed: ${cp.completed.join('; ')}`)
      if (Array.isArray(cp.decisions) && cp.decisions.length > 0) lines.push(`Decisions: ${cp.decisions.join('; ')}`)
      const arts = formatArtifacts(cp.artifacts)
      if (arts.length > 0) lines.push(`Artifacts: ${arts.join('; ')}`)
      if (Array.isArray(cp.remaining) && cp.remaining.length > 0) lines.push(`Remaining: ${cp.remaining.join('; ')}`)
    }
    if (Array.isArray(tp.checkpoints) && tp.checkpoints.length > 1) {
      const latestId = cp?.checkpoint_id
      const earlier = latestId
        ? tp.checkpoints.filter((c) => c && c.checkpoint_id !== latestId)
        : tp.checkpoints.slice(0, -1)
      const formattedEarlier = earlier.map(formatEarlierCheckpoint).filter(Boolean)
      if (formattedEarlier.length > 0) {
        lines.push(`Previous checkpoints (${formattedEarlier.length}):`)
        for (const entry of formattedEarlier) lines.push(`- ${entry}`)
      }
    }
    if (Array.isArray(tp.blockers) && tp.blockers.length > 0) lines.push(`Blockers: ${tp.blockers.join('; ')}`)
    if (Array.isArray(tp.open_questions) && tp.open_questions.length > 0) lines.push(`Open questions: ${tp.open_questions.join('; ')}`)
    if (Array.isArray(tp.shared_context) && tp.shared_context.length > 0) {
      lines.push(`Shared context (${tp.shared_context.length}): ${tp.shared_context.map((m) => m.body).filter(Boolean).join('; ')}`)
    }
    if (lines.length > 0) return lines.join('\n')
  }
  if (typeof pack?.resume_summary === 'string' && pack.resume_summary.trim()) return stripRawTaskId(pack.resume_summary)
  if (typeof pack?.task_pack?.resume_summary === 'string' && pack.task_pack.resume_summary.trim()) {
    return stripRawTaskId(pack.task_pack.resume_summary)
  }
  if (typeof pack?.handoff?.resume_summary === 'string' && pack.handoff.resume_summary.trim()) {
    return stripRawTaskId(pack.handoff.resume_summary)
  }
  return stripRawTaskId(fallback)
}

export function takeoverCounts({ alerts = [], proposals = [] } = {}) {
  const alertCount = Array.isArray(alerts) ? alerts.length : 0
  const proposalCount = Array.isArray(proposals) ? proposals.filter((p) => (p?.status || 'proposed') === 'proposed').length : 0
  return alertCount + proposalCount
}
