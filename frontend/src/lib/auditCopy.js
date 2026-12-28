// Runs › Activity 의 글을 정하는 순수 판정(UI8 S67) - 감사 행의 열거 값(`kind` · `categories` · `decision`)과 행위자를 사람 말로 바꾼다.
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_runs_audit_memory_copy_logic.py).
// 거르기 option 의 value 는 서버가 거르는 열쇠(`GET /api/audit?kind=`)라 그대로 두고 **보이는 글만** 바꾼다. 표에 없는 종류는 키를 사람이 읽게 풀어 쓴다 -
// 새 종류가 생겨도 화면은 죽지 않고, 원래 키는 행의 접힌 Details 에 그대로 남는다.
import { cleanText } from '../features/profile/profile.js'
import { humanizeId } from './format.js'

// 키 -> 사람이 읽는 낱말(첫 글자만 대문자). `run_start` · `task.withdrawn` · `credentialUse` 모두 받는다.
const words = (key) => {
  const t = (typeof key === 'string' ? key : '')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[._:/-]+/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase()
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : ''
}

/** 거르기 목록의 value - 서버에 그대로 가는 키이고 순서가 목록 순서다(예전 화면의 목록 그대로). */
export const KIND_VALUES = Object.freeze([
  'run_start', 'run_end', 'node_start', 'node_end', 'tool', 'approval_decided', 'task_created', 'task_approved', 'task_rejected',
  'task_auto_started', 'task_started', 'task_end', 'task_expired', 'task_request_stale', 'policy_saved', 'policy_warning',
  'connection_saved', 'personal_agent_saved', 'notification_channel_saved', 'notification_sent', 'notification_failed',
  'token_rotated', 'login', 'logout',
])

// 서버가 실제로 쓰는 종류만 적는다(`backend/audit.py` 의 record · emit 호출처와 `tracking_kinds.ALIASES`). 위 거르기 목록은 전부 들어 있고, 나머지는 행의 글에만 쓴다.
const KINDS = new Map(Object.entries({
  run_start: 'Run started',
  run_end: 'Run ended',
  node_start: 'Node started',
  node_end: 'Node ended',
  tool: 'Tool used',
  approval_decided: 'Approval decided',
  task_created: 'Task created',
  task_approved: 'Task approved',
  task_rejected: 'Task rejected',
  task_auto_started: 'Task started automatically',
  task_started: 'Task started',
  task_end: 'Task ended',
  task_expired: 'Task request expired',
  task_request_stale: 'Task request out of date',
  policy_saved: 'Policy saved',
  policy_warning: 'Policy warning',
  connection_saved: 'Connection saved',
  personal_agent_saved: 'Personal agent saved',
  notification_channel_saved: 'Notification channel saved',
  notification_sent: 'Notification sent',
  notification_failed: 'Notification failed',
  token_rotated: 'Token rotated',
  login: 'Signed in',
  logout: 'Signed out',
  // 거르기 목록 밖 - 행의 글만
  task_start_refused: 'Task start refused',
  connection_key_issued: 'Connection key issued',
  connection_key_rotated: 'Connection key rotated',
  connection_key_revoked: 'Connection key revoked',
  personal_agent_removed: 'Personal agent removed',         // D634 - 등록을 지우고 그 연결을 철회했다
  // 프로젝트를 맡은 개인 에이전트(D813)
  project_manager_saved: 'Project manager saved',
  project_manager_removed: 'Project manager removed',
  project_report_received: 'Project report received',
  // Settings › Connections 의 API 키(키링) - 감사 행에는 변수 이름만 있고 값은 없다
  api_key_saved: 'API key saved',
  api_key_removed: 'API key removed',
  automation_deleted: 'Routine deleted',
  team_draft_saved: 'Team draft saved',
  team_draft_saved: 'Team draft saved',        // 옛 감사 행(D501) - 이미 쓰인 기록의 종류 이름은 고쳐 쓰지 않는다
  tracking_settings_saved: 'Tracking settings saved',
  spend_policy_saved: 'Spend policy saved',
  spend_approved: 'Cost approved',
  spend_denied: 'Cost rejected',
  spend_billing_declared: 'Billing type changed',
  spend_bound_saved: 'Output cap saved',
  spend_mismatch: 'Cost mismatch',
  spend_approval_requested: 'Cost approval requested',
  spend_overrun: 'Spend overrun',
  memory_saved: 'Memory saved',
  memory_forgotten: 'Memory deleted',
  memory_status: 'Memory status changed',
  // 잠근 기억(D785) - 요약에는 범위만 있고 이름도 이유도 없다
  memory_locked: 'Memory locked',
  memory_unlocked: 'Memory unlocked',
  memory_access_asked: 'Asked to read a locked memory',
  memory_access_decided: 'Memory request answered',
  memory_locked_read: 'Locked memory read',
  // 프로젝트 worktree(WP21) - Workspace › Worktrees 의 지우기와 `nabla worktrees remove` 가 남긴다
  'worktree.removed': 'Worktree removed',
  // 새 추적 이름(schema 2) - 기본 Activity 에 보이는 것들. 나머지는 풀어 쓴 키가 글이 된다
  'task.created': 'Task created',
  'task.started': 'Task started',
  'task.start_refused': 'Task start refused',
  'task.withdrawn': 'Task withdrawn',
  'task.rejected': 'Task rejected',
  'task.approved': 'Task approved',
  'task.ended': 'Task ended',
  'run.started': 'Run started',
  'run.ended': 'Run ended',
  'tool.call': 'Tool used',
  'approval.decided': 'Approval decided',
  'rollback.suggested': 'Rollback suggested',
  'pr.opened': 'Pull request opened',
  'pr.closed': 'Pull request closed',
  'pr.reopened': 'Pull request reopened',
  'pr.merged': 'Pull request merged',
  'review.posted': 'Review posted',
  'review.changed': 'Review changed',
  'memory.saved': 'Memory saved',
  'memory.forgotten': 'Memory deleted',
}))

/** 행과 거르기 option 에 보이는 종류 이름. 표에 없으면 키를 풀어 쓰고, 키가 없으면 `Activity`. */
export const kindLabel = (kind) => (typeof kind === 'string' && KINDS.get(kind)) || words(kind) || 'Activity'

// 서버가 요약에 열쇠와 id 만 남긴 행 - `run_end: <id>` · `node_start: <agent>`
const KEY_AND_ID = /^[a-z]+(?:[._][a-z]+)*: \S+$/

/** 행의 둘째 줄 - 요약이 종류 이름을 되풀이하거나 열쇠와 id 뿐이면 빈 글이다(종류 · 누가가 이미 말했고, 원문은 펼친 칸에 있다). */
export const summaryLine = (item) => {
  const text = typeof item?.summary === 'string' ? item.summary.trim() : ''
  return KEY_AND_ID.test(text) || text.toLowerCase() === kindLabel(item?.kind).toLowerCase() ? '' : text
}

/** 거르기 `<select>` 의 option 목록 - `{ value, label }`. */
export const KIND_OPTIONS = Object.freeze(KIND_VALUES.map((value) => Object.freeze({ value, label: kindLabel(value) })))

const CATEGORIES = new Map(Object.entries({
  delete: 'Delete',
  external_send: 'External send',
  payment: 'Payment',
  credential_use: 'Credential used',
}))

/** 승인 정책의 네 분류(`approval_policy.CATEGORIES`) - 서버에 가는 키. */
export const CATEGORY_VALUES = Object.freeze([...CATEGORIES.keys()])
export const categoryLabel = (category) => (typeof category === 'string' && CATEGORIES.get(category)) || words(category)
export const CATEGORY_OPTIONS = Object.freeze(CATEGORY_VALUES.map((value) => Object.freeze({ value, label: categoryLabel(value) })))

// `decision` - 정책이 켜 둔 분류를 기록만 했으면 tracked, 사람이 승인 카드에 답했으면 그 상태(allowed · denied · expired)
const DECISIONS = new Map(Object.entries({ tracked: 'Logged', allowed: 'Allowed', denied: 'Denied', expired: 'Expired', cancelled: 'Cancelled' }))
export const decisionLabel = (decision) => (typeof decision === 'string' && DECISIONS.get(decision)) || words(decision)

const SYSTEM_WHO = new Map(Object.entries({ cli: 'Command line' }))

/** 그 일을 한 쪽 - 에이전트면 이름(`agentName(id)` 가 아는 이름, 모르면 id 를 사람 글자로 푼 것), 사람(`member`)이면 서버가 읽을 때 붙인 표시 이름
 *  (`actor.name` - 사람 파일이 모르면 없다. 없으면 `Member`), 아니면 행위자 종류. 사람 이름은 믿지 않는 글이라 숨은 글자를 걷고 80자로 자른다.
 *  세션 id 앞 여덟 글자 같은 값은 보이지 않는다(행의 Details 에 있다). 어떤 입력에도 던지지 않는다. */
export function actorLabel(item, agentName = () => '') {
  const named = (id) => {
    let name = ''
    try { name = String(agentName(id) ?? '').trim() } catch { /* 이름을 못 찾아도 id 를 풀어 쓴다 */ }
    return name || humanizeId(id)
  }
  const agent = typeof item?.agent === 'string' ? item.agent.trim() : ''
  if (agent) return named(agent)
  const actor = item?.actor && typeof item.actor === 'object' ? item.actor : {}
  const type = typeof actor.type === 'string' ? actor.type : ''
  const id = typeof actor.id === 'string' ? actor.id.trim() : ''
  switch (type) {
    case 'agent': return id ? named(id) : 'An agent'
    case 'session': return 'Browser session'
    case 'device': return cleanText(id, 'Another computer')
    case 'token': return 'API token'
    case 'tailnet': return 'Tailscale'
    case 'connection': return id ? `Connection ${id}` : 'A connection'
    case 'member': return cleanText(typeof actor.name === 'string' ? actor.name : '', 'Member')
    case 'system': return SYSTEM_WHO.get(id) || 'Nabla'
    default: return words(type) || 'Nabla'
  }
}

/** 노드 이름 - `writer#2` -> `Writer 2`. 라운드가 있으면 ` · Round 3`. */
export function nodeLabel(node, iteration) {
  const name = typeof node === 'string' ? humanizeId(node) : ''
  if (!name) return ''
  return Number.isInteger(iteration) && iteration > 0 ? `${name} · Round ${iteration}` : name
}
