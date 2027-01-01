// Workspace 프로젝트 화면의 세션 판정(D669) - 엔진 스레드 껍데기(`GET /api/projects/{id}/sessions`, 포크 계약 6a)와 Nabla 의 공유 세션 · 옛 대화 줄을 한 모델
// (features/workspace/model.js 의 Session 꼴, platform.md 2.1)로 옮긴다. React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잰다).
//
// 상태 낱말은 엔진의 낱말(계약 6a 「Status words」)을 Nabla 의 여섯으로 접는다: preparing · queued · starting · running · waiting 은 Working(waiting 은 답을 다 하고
// 체크포인트나 뒤에서 도는 일을 마무리하는 중이다 - 사람에게 묻지 않는다), 기다리는 요청이 있으면 Waiting for you, run 이 없으면 Idle, completed 는 Done,
// failed · rolled_back 은 Failed, interrupted · cancelled 는 Stopped 다. 비용은 엔진이 보고한 차례의 쓰임
// (계약 4.3b)이 있을 때만 - 달러가 적힌 차례는 달러(토큰은 툴팁), 그 밖은 토큰이다. 요금 종류는 원장이 말할 때만 붙인다(엔진의 보고는 비용 · 요금 종류를
// 싣지 않는다 - 토큰만 있는 차례를 구독이라 부르지 않는다). 없으면 `—` 와 `Not counted yet` 이다(지어내지 않는다).
import { operatorIdentity } from './operatedChat.js'

export const STATES = Object.freeze(['working', 'waiting', 'idle', 'done', 'failed', 'stopped'])
export const STATE_LABEL = Object.freeze({
  working: 'Working', waiting: 'Waiting for you', idle: 'Idle', done: 'Done', failed: 'Failed', stopped: 'Stopped',
})
// 상태 낱말(StateWord)의 tone
export const STATE_TONE = Object.freeze({
  working: 'live', waiting: 'waiting', idle: 'idle', done: 'ok', failed: 'err', stopped: 'idle',
})
const WORKING = new Set(['preparing', 'queued', 'starting', 'running', 'waiting'])
const FAILED = new Set(['failed', 'rolled_back'])
const STOPPED = new Set(['interrupted', 'cancelled'])
export const NOT_COUNTED = 'Not counted yet'
export const NONE = '—'

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v) => (typeof v === 'string' && v.trim() ? v.trim() : '')

/** 엔진의 낱말(+ 기다리는 요청) → working · waiting · idle · done · failed · stopped */
export function stateOf(status, pendingRequest = false) {
  if (pendingRequest) return 'waiting'
  if (WORKING.has(status)) return 'working'
  if (status === 'completed') return 'done'
  if (FAILED.has(status)) return 'failed'
  if (STOPPED.has(status)) return 'stopped'
  return 'idle'
}

/** 1234 → `1.2k`, 41000 → `41k`, 1200000 → `1.2M` */
export function tokenText(n) {
  if (typeof n !== 'number' || !Number.isFinite(n) || n < 0) return ''
  if (n < 1000) return `${Math.round(n)}`
  if (n < 1_000_000) return `${n < 10_000 ? (n / 1000).toFixed(1).replace(/\.0$/, '') : Math.round(n / 1000)}k`
  return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
}

/** 비용 칸 `{text, title, billing}` - 달러가 있으면 달러(토큰은 툴팁) · Metered, 토큰만 있으면 토큰(요금 종류는 `cost.billing` 이 말할 때만), 모르면 `—` · `Not counted yet` */
export function costCell(cost) {
  if (!isObj(cost) || (cost.tokens == null && cost.usd == null)) return { text: NONE, title: NOT_COUNTED, billing: null }
  const tokens = typeof cost.tokens === 'number' ? `${tokenText(cost.tokens)} tokens` : ''
  if (typeof cost.usd === 'number' && cost.usd > 0) {
    return { text: `$${cost.usd < 0.01 ? cost.usd.toFixed(3) : cost.usd.toFixed(2)}`, title: tokens ? `${tokens} · Metered` : 'Metered', billing: 'Metered' }
  }
  if (!tokens) return { text: NONE, title: NOT_COUNTED, billing: null }
  return cost.billing === 'subscription' ? { text: tokens, title: `${tokens} · Subscription`, billing: 'Subscription' } : { text: tokens, title: tokens, billing: null }
}

// 엔진은 worktree 의 폴더를 `<가지>-<16자리>` 로 짓는다. 사람이 짓지 않은 가지는 그 앞도 기계의 이름이다(`nabla-engine-7cd53ef7`)
const FOLDER_MARK = /-[0-9a-f]{16}(?:-\d+)?$/
const MADE_UP = /^(?:nabla-engine|t3|t3code)[-/][0-9a-f]{8}$/

/** worktree 를 부르는 말 - 가지의 이름이고, 사람이 지은 이름이 아니면 `Worktree` 다(폴더의 온 이름은 툴팁이 든다) */
export function worktreeLabel(folder) {
  const name = text(folder).replace(FOLDER_MARK, '')
  return MADE_UP.test(name) ? 'Worktree' : name
}

const flat = (name) => text(name).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-')

/** 가지의 이름 곁에 따로 적을 폴더의 이름 - 가지가 이미 말한 이름이나 기계가 지은 이름이면 '' 다 */
export function folderBeside(folder, branch) {
  const label = worktreeLabel(folder)
  return !text(branch) || label === 'Worktree' || flat(branch).includes(flat(label)) ? '' : label
}

/** 엔진 스레드 껍데기 한 줄 → Session(코어 모델의 판정 - 화면은 `actions` 만 본다). `madeBy` 는 Nabla 가 만든 스레드(tui · task)의 호출자다 - Task 의 스레드에는
 *  Message · Archive · Restore 가 없다(Chat 에서 잇는다 - 엔진에서만 보관하면 그 Task 의 다음 걸음이 까닭 없이 409 로 깨진다) */
export function engineSession(row) {
  if (!isObj(row) || !text(row.threadId)) return null
  const state = stateOf(row.status, row.pendingRequest === true)
  const archived = row.archived === true
  const live = state === 'working' || state === 'waiting'
  const task = row.madeBy === 'task'
  const lead = text(row.teamId) && text(row.lead?.id) && text(row.lead?.name)
    ? { id: text(row.lead.id), name: text(row.lead.name) } : null
  const actions = archived ? ['open', ...(task ? [] : ['restore'])] : ['open', ...(live ? ['stop'] : []), ...(task ? [] : ['message', 'archive'])]
  return {
    id: row.threadId, title: text(row.title) || 'New conversation', source: row.madeBy === 'task' ? 'task' : 'chat', person: null,
    agent: { id: text(row.agentId) || text(row.instanceId) || '', name: text(row.agentName) || 'An agent', base: text(row.driver) || null, logo: text(row.driver) || null,
      ...(text(row.teamId) ? { teamId: text(row.teamId) } : {}) },
    ...(lead ? { lead } : {}),
    state, lastActivityAt: text(row.lastActivityAt) || text(row.createdAt) || null, startedAt: text(row.createdAt) || null,
    cost: isObj(row.usage) ? { tokens: row.usage.tokens ?? null, usd: row.usage.usd ?? null, billing: row.usage.billing ?? null } : null,
    // 방(D766)의 줄에는 폴더 경로가 없다 - 프로젝트 폴더가 아니면 그 worktree 의 폴더 이름만 온다. 마지막 답(`reply`)도 방만 싣는다
    worktree: text(row.worktree) || null, workspacePath: text(row.workspacePath) || null, reply: replyOf(row.reply), archived, actions,
  }
}

/** 방이 싣는 마지막 답 `{text, at}` - 없거나 비었으면 null */
function replyOf(reply) {
  return isObj(reply) && text(reply.text) ? { text: text(reply.text), at: text(reply.at) || null } : null
}

/** 이름 → 얼굴의 머리글자(둘까지, 대문자). `Paul Kim` → `PK`, `mina` → `M`, 모르면 `?` */
export function initialsOf(name) {
  const words = text(name).split(/[ \t@._-]+/).filter(Boolean)
  const letters = (words.length > 1 ? [words[0], words[words.length - 1]] : words).map((w) => [...w][0] || '').join('')
  return letters ? letters.toUpperCase().slice(0, 3) : '?'
}

// 얼굴의 색 - id 에서 정한다(같은 사람은 늘 같은 색). 값은 색 토큰 이름이다(그리는 쪽이 칸의 클래스로 옮긴다)
const FACE_TONES = Object.freeze(['acc', 'ok', 'warn', 'mut'])

/** 사람 참조(`{id, name}` - 서버가 메일 없이 준다) → Person(platform.md 2.1). `you` 는 보는 사람의 id 다(같으면 이름이 `You` 다). 모르면 null */
export function personOf(ref, you = '') {
  if (!isObj(ref) || !text(ref.id)) return null
  const name = text(ref.name) || 'Teammate'
  const isYou = !!you && ref.id === you
  let hash = 0
  for (const ch of ref.id) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
  return { id: ref.id, name: isYou ? 'You' : name, face: { initials: initialsOf(name), color: FACE_TONES[hash % FACE_TONES.length] }, isYou }
}

/** 공유 세션(D582, `team` 슬롯) 한 줄 → Session. 상세는 Nabla 의 공유 세션 화면이 연다. 사람은 그 세션을 연 사람(`owner` - 서버가 이름만 준다)이다 */
export function sharedSession(s, title = 'Untitled session', you = '') {
  if (!isObj(s) || !text(s.id)) return null
  const running = s.running || s.status === 'running' || s.status === 'queued'
  return {
    id: s.id, title, source: 'shared', person: personOf(s.owner, you), agent: {
      id: text(s.agent_id) || text(s.agent?.id) || '', name: text(s.agent_name) || text(s.agent?.name) || text(s.agent_id) || text(s.agent?.id) || 'An agent', base: null, logo: null,
    },
    state: running ? 'working' : s.status === 'failed' || s.reply?.status === 'failed' ? 'failed' : 'idle', lastActivityAt: text(s.updated_at) || text(s.created_at) || null,
    startedAt: text(s.running?.since) || text(s.created_at) || null, cost: null, worktree: null, workspacePath: null, reply: replyOf(s.reply), archived: false, actions: ['open'],
  }
}

/** 방에서 사람이 한 말(D780, `team` 슬롯의 useTeamRoom) → 흐름의 줄. 세션이 아니다 - 제목 · 에이전트 · 상태가 없고 여는 곳도 없다. 보내는 중(`sending`)이거나 못 보낸(`failed` 가 그 까닭)
 *  내 말도 같은 꼴이다. `you` 는 보는 사람의 id 다. 불린 비서의 답(D911)도 그 비서가 한 말이다 - `service` 가 그 얼굴이고 `replyTo` 가 부른 말이다. `calls` 는 그 말이 부른 비서들
 *  `[{id, name, service, state, readAt}]`(`state` 는 waiting · read · answered)이다 */
export function saidRow(m, you = '') {
  if (!isObj(m) || !text(m.id) || !text(m.text)) return null
  const failed = text(m.failed)
  return {
    id: m.id, source: 'said', person: personOf(m.author, m.mine === true ? m.author?.id : you), text: m.text, lastActivityAt: text(m.at) || null,
    sending: m.sending === true, failed, canDelete: !!failed || m.can_delete === true, actions: [], service: text(m.author?.service), replyTo: text(m.reply_to),
    calls: (Array.isArray(m.calls) ? m.calls : []).filter((one) => isObj(one) && text(one.name)).map((one) => ({ id: one.id, name: one.name, service: text(one.service), state: one.state, readAt: text(one.read_at) || null })),
  }
}

/** 이 프로젝트를 맡은 개인 에이전트의 보고(D813 - 방의 `reports`) → 흐름의 줄. 세션이 아니지만 얼굴 · 제목 · 글이 있어 같은 꼴로 선다. 메모는 그 에이전트가 다음 점검에서 읽는다 */
export function reportRow(r) {
  if (!isObj(r) || !text(r.id)) return null
  return {
    id: r.id, title: text(r.title) || 'Report', source: 'report', person: null, agent: { id: '', name: text(r.by?.name) || 'Personal agent', base: null, logo: null }, service: text(r.by?.service) || 'other',
    state: 'idle', lastActivityAt: text(r.at) || null, startedAt: null, cost: null, worktree: null, workspacePath: null, reply: replyOf(r), archived: false, actions: ['message'],
  }
}

/** 옛 Nabla 대화 · 봇 대화(`projectChats` 의 줄) → Session. 봇 대화는 그 창을, 옛 대화는 마지막 run 을 연다. 봇 대화에는 시작한 봇의 신원(`bot` - D593)이 붙는다 */
export function chatSession(chat, agentName = (id) => id) {
  if (!isObj(chat) || !text(chat.id)) return null
  const raw = isObj(chat.session) && typeof chat.session.state === 'string' ? chat.session.state.toLowerCase() : null
  const state = raw === 'running' ? 'working' : raw === 'waiting' ? 'waiting' : raw === 'failed' ? 'failed' : raw === 'stopped' ? 'stopped' : 'idle'
  const bot = operatorIdentity(chat)
  return {
    id: chat.id, title: text(chat.title) || 'Untitled chat', source: chat.operator ? 'bot' : 'legacy', person: null, ...(bot ? { bot } : {}),
    agent: { id: text(chat.agent) || '', name: chat.agent ? agentName(chat.agent) : 'An agent', base: null, logo: null },
    state, lastActivityAt: text(chat.updatedAt) || null, startedAt: null, cost: null,
    worktree: isObj(chat.checkout) ? (chat.checkout.branch || chat.checkout.name || null) : null, workspacePath: null, reply: null, archived: false, actions: ['open'],
  }
}

const timeOf = (iso) => { const t = typeof iso === 'string' ? Date.parse(iso) : NaN; return Number.isNaN(t) ? null : t }

/** 마지막 활동이 늦은 것부터(시각을 모르면 뒤로, 같으면 들어온 차례) */
export function byActivity(rows) {
  return rows.map((row, i) => ({ row, i, t: timeOf(row.lastActivityAt) }))
    .sort((a, b) => (b.t ?? -Infinity) - (a.t ?? -Infinity) || a.i - b.i)
    .map(({ row }) => row)
}

// Task 로 바뀌어도 같은 엔진 스레드다. 공유 세션 · 봇 대화 등은 같은 id 여도 구별한다.
export const sessionKey = (row) => `${row.source === 'task' ? 'chat' : row.source}:${row.id}`

/** 세션의 주소(D676 - 서버의 `people_org_context.parse_address` 와 같은 꼴) - 엔진 스레드 `thread:<id>`, 공유 세션 `shared:<sid>`.
 *  위임된 Task 의 스레드 · 봇 대화 · 옛 대화는 조직 세션이 아니라 null 이다 */
export function sessionAddress(session) {
  if (!isObj(session) || !text(session.id)) return null
  if (session.source === 'chat') return `thread:${session.id}`
  if (session.source === 'shared') return `shared:${session.id}`
  return null
}

/** 엔진 스레드 껍데기들 → Session[](읽지 못한 줄은 빠진다) - 코어 모델의 `room` · `sessions` 가 부른다 */
export function engineSessions(rows) {
  return (Array.isArray(rows) ? rows : []).map(engineSession).filter(Boolean)
}

/** 표의 줄 - 모델의 엔진 Session · 공유 세션 · 옛 대화를 한 목록으로. 보관된 엔진 Session 은 따로(`Archived sessions`). 엔진 줄은 이미 Session 이다(동작은 모델이 정했다) */
export function sessionTable({ engine = [], archived = [], shared = [], chats = [], sharedTitle = () => 'Untitled session', agentName, you = '' } = {}) {
  const rows = [
    ...(Array.isArray(engine) ? engine : []),
    ...(Array.isArray(shared) ? shared : []).map((s) => sharedSession(s, sharedTitle(s), you)),
    ...(Array.isArray(chats) ? chats : []).map((c) => chatSession(c, agentName)),
  ].filter(Boolean)
  return { rows: byActivity(rows), archived: byActivity((Array.isArray(archived) ? archived : []).filter(isObj)) }
}

/** 폴링한 상태는 전송 중에도 바뀐다. 이번 명령을 처리한 엔진 영수증만 읽는다. */
export function sentLine(receipt) {
  if (receipt?.replayed === true) return 'Already sent. No duplicate message.'
  if (receipt?.delivery === 'queued') return 'Queued for the next turn.'
  if (receipt?.delivery === 'started') return 'Turn started.'
  return 'Sent.'
}

// 본인의 다른 컴퓨터가 부탁을 받기 전에 끝난 실패(backend/connect_own.py) - 이번에 보낸 것은 아무 일도 하지 않았다
const NOT_DELIVERED = new Set(['computer_offline', 'unreachable', 'not_connected', 'update_needed', 'remote_access_needed', 'client_not_approved', 'busy'])

/** 네트워크 단절 · 읽지 못한 답 · 시간 초과 · 서버 오류는 저장 여부를 모른다. 명시적 거절에는 재시도 키를 남기지 않는다.
 *  `before` 는 같은 키로 앞서 보낸 것의 답을 모르는가다 - 이번 것이 닿지도 않았으면 앞의 것은 여전히 모른다 */
export function uncertainDelivery(error, before = false) {
  if (NOT_DELIVERED.has(error?.code)) return before
  const status = error?.status
  return !status || status === 408 || status >= 500
}

/** Chat 이 없는 까닭 한 마디 - 서 있거나 읽기가 실패한 것뿐이면 ''. `computer` 는 그 Chat 이 본인의 다른 컴퓨터의 것일 때 그 이름이다 */
export function engineOut(state, computer = '') {
  if (state === 'off') return `Chat is not set up on ${computer || 'this computer'}`
  if (state === 'unreachable') return computer ? `Chat isn't running on ${computer}` : "Chat isn't running"
  return ''
}

// ── 활동 ────────────────────────────────────────────────────────────────────────
export const ACTIVITY_KINDS = Object.freeze([
  { value: 'session', label: 'Sessions' }, { value: 'message', label: 'Messages' }, { value: 'task', label: 'Tasks' }, { value: 'other', label: 'Other' },
])

/** 이 프로젝트의 Task(공통 Tasks 계약의 줄)를 활동 줄로 - 만든 때와 마지막으로 바뀐 때 */
export function taskActivity(items) {
  const out = []
  for (const item of Array.isArray(items) ? items : []) {
    if (!isObj(item) || !text(item.ref)) continue
    const title = text(item.title) || 'Untitled task'
    const agent = isObj(item.assignee) ? text(item.assignee.name) || text(item.assignee.agent_id) || null : null
    if (text(item.created_at)) out.push({ id: `task:${item.ref}:created`, at: item.created_at, kind: 'task', text: `Task created: ${title}`, agent, person: null, taskId: item.ref })
    const changed = text(item.updated_at)
    if (changed && changed !== text(item.created_at)) {
      const word = text(item.status) ? item.status.replace(/_/g, ' ') : 'updated'
      out.push({ id: `task:${item.ref}:updated`, at: changed, kind: 'task', text: `Task ${word}: ${title}`, agent, person: null, taskId: item.ref })
    }
  }
  return out
}

/** 활동 줄을 모아 새로운 것부터, 같은 id 는 한 번 */
export function activityRows(...lists) {
  const seen = new Map()
  for (const list of lists) for (const row of Array.isArray(list) ? list : []) if (isObj(row) && text(row.id) && !seen.has(row.id)) seen.set(row.id, row)
  return [...seen.values()].sort((a, b) => (timeOf(b.at) ?? -Infinity) - (timeOf(a.at) ?? -Infinity))
}

/** 거름 - 사람 · 에이전트 · 종류(`any` 면 그대로) */
export function filterActivity(rows, { person = 'any', agent = 'any', kind = 'any' } = {}) {
  return rows.filter((row) => (kind === 'any' || row.kind === kind)
    && (agent === 'any' || (row.agent || '') === agent)
    && (person === 'any' || ((row.person && row.person.name) || '') === person))
}

/** 거름의 고를 거리 - 줄에 나온 에이전트 · 사람 이름(가나다순) */
export function activityChoices(rows) {
  const agents = [...new Set(rows.map((r) => r.agent).filter(Boolean))].sort()
  const people = [...new Set(rows.map((r) => r.person && r.person.name).filter(Boolean))].sort()
  return { agents, people }
}

/** 지난 7일의 쓰임 - `$1.20 · 41k tokens` 꼴, 모르면 `—` */
export function spendLine(spend) {
  if (!isObj(spend) || (spend.tokens == null && spend.usd == null)) return NONE
  return [typeof spend.usd === 'number' && spend.usd > 0 ? `$${spend.usd.toFixed(2)}` : '', typeof spend.tokens === 'number' ? `${tokenText(spend.tokens)} tokens` : '']
    .filter(Boolean).join(' · ') || NONE
}
