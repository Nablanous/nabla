// Tasks 보드(D590 · D597)의 화면 판정 - 순수 모듈이다(화면은 Playwright `tasks-tab.spec.js` · `tasks-scopes.spec.js` 가 잰다. Needs you 단추의 판정 `waitingGo` 와
// 맡긴 쪽 한 줄 `requesterLine` 은 node 로 `tests/surface/test_task_board_logic.py` 가 잰다).
// 서버(`backend/task_board.py`)가 묶음 · 상태 · 귀속 · 범위를 정하고, 여기는 그 값을 사람 말로 옮기고 묶음으로 나눈다. 새 판정을 짓지 않는다 - 상태 낱말 · 급한 차례는
// 서버의 표와 같고(세션 상태 D169 와 같은 차례), 묶음은 서버가 준 `phase`, 결말은 `outcome` 이다(Done 묶음의 실패 · 멈춤은 성공이 아니다).
import { engineSource } from './inboxCopy.js'

const own = (o, k) => !!o && Object.prototype.hasOwnProperty.call(o, k)
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {})
const str = (v) => (typeof v === 'string' ? v.trim() : '')

export const NO_PROJECT = 'none'

// 상태 낱말 - `backend/task_board.STATUSES` 와 같은 여덟이다
export const STATUS_WORD = {
  waiting: 'Waiting for you', running: 'Running', failed: 'Failed', stopped: 'Stopped', done: 'Done',
  not_started: 'Not started', declined: 'Declined', withdrawn: 'Withdrawn',
}
export const WAITING_WORD = { approval: 'Approval', cost_approval: 'Cost approval', run_request: 'Run request', permission: 'Permission', review: 'Review' }
export const MEMBER_WAITING_WORD = 'Waiting for the owner'
// 급한 차례 - 큰 값이 먼저다(서버의 `URGENCY` 와 같다)
export const URGENCY = { waiting: 7, failed: 6, running: 5, not_started: 4, done: 3, stopped: 2, declined: 1, withdrawn: 1 }
export const IN_PROGRESS = new Set(['waiting', 'running', 'not_started'])
export const HISTORY_WORD = { initial: 'First run', retry: 'Retry', follow_up: 'Follow-up', turn: 'Turn', run: 'Run' }
const STEP_WORD = { done: 'Done', failed: 'Failed', stopped: 'Stopped', skipped: 'Skipped', queued: 'Not run yet', running: 'Running', waiting: 'Waiting for you' }

/** 상태 → 상태 낱말(StateWord)의 tone */
export function statusTone(status) {
  if (status === 'waiting') return 'waiting'
  if (status === 'failed') return 'err'
  if (status === 'running') return 'live'
  if (status === 'done') return 'ok'
  return 'idle'
}

/** 카드 · 줄 · 상세의 상태 낱말 - 기다리면 무엇을 기다리는지 한 낱말이 붙는다(`Waiting for you · Approval`). 만료로 닫힌 요청은 `Expired`(계약의 `outcome` 또는 상세의 승인 까닭) */
export function statusWord(item, { member = false } = {}) {
  const it = obj(item)
  // 멤버의 판(D601)에서 기다림은 그 사람의 몫이 아니다 - 승인 · 검토 · 권한은 PC 주인만 한다(멤버의 화면은 읽기만)
  const word = member && it.status === 'waiting' ? MEMBER_WAITING_WORD
    : own(STATUS_WORD, it.status) ? STATUS_WORD[it.status] : (str(it.status) || 'Unknown')
  if (it.status === 'withdrawn' && (it.outcome === 'expired' || obj(obj(it.task).approval).reason === 'expired')) return 'Expired'
  const waiting = it.status === 'waiting' && own(WAITING_WORD, it.waiting_on) ? WAITING_WORD[it.waiting_on] : ''
  return waiting ? `${word} · ${waiting}` : word
}

export const stepWord = (status, { member = false } = {}) => (member && status === 'waiting' ? MEMBER_WAITING_WORD
  : own(STEP_WORD, status) ? STEP_WORD[status] : (str(status) || 'Unknown'))       // 멤버의 판의 기다리는 단계도 주인의 몫이다(statusWord 와 같다)

/** 맡은 쪽 한 줄 - 에이전트와 팀의 이름. 팀인지는 줄 앞의 얼굴이 말한다(D764) */
export function assigneeLine(item) {
  const who = obj(obj(item).assignee)
  return str(who.name) || str(who.id) || 'Unknown'
}

/** 맡긴 쪽 한 줄 - `From you` · `From the owner`(멤버의 판) · `From <연결 · 봇>` · `From <엔진 에이전트> in Chat, in “<스레드 제목>”` · `Routine` · `CLI` */
export function requesterLine(item) {
  const who = obj(obj(item).requester)
  if (who.kind === 'routine') return 'Routine'
  if (who.kind === 'owner') return 'From the owner'          // 멤버의 판(D601) - 주인이 맡긴 일(서버가 `you` 를 `owner` 로 적는다). 그 판의 '나' 는 주인이 아니다
  // 채팅 엔진의 실행 요청(D655) - 엔진 연결이 아니라 요청한 엔진 에이전트와 그 스레드의 제목이다(D657). 줄이 Task 의 요청자 칸과 같은 칸을 실어 Inbox 카드 · 승인 창 ·
  // TaskFacts 와 같은 글이 된다(제목이 없으면 `an engine thread`)
  if (who.kind === 'engine') return `From ${engineSource(item)}`
  if (who.kind === 'connection') return `From ${str(who.name) || str(who.id) || 'a connection'}`
  if (str(who.name) === 'CLI') return 'From the CLI'
  return 'From you'
}

/** 저장한 팀이 맡은 줄인가 - 스웜과 에이전트 하나짜리 Routine 도 팀의 꼴로 오지만 열 팀이 없다(서버가 `links.team_id` 를 비운다) */
export const bySavedTeam = (item) => obj(obj(item).assignee).kind === 'team' && (!obj(item).links || !!str(item.links.team_id))

/** 카드의 얼굴 입력 - 대화 기록 행과 같은 판정(`lib/sessionFace.js`)에 넘길 꼴. 팀은 `structure`, 저장한 팀이 없으면 실제로 일한 에이전트들(`crew`), 에이전트는 `agent`, 모델은 `model` */
export function faceInput(item) {
  const who = obj(obj(item).assignee)
  if (bySavedTeam(item)) return { structure: str(who.id) || 'team' }
  if (who.kind === 'team') {
    const agents = obj(obj(item).executor).agents
    return { crew: (Array.isArray(agents) ? agents : []).map((a) => str(obj(a).id)).filter(Boolean) }
  }
  if (who.kind === 'agent' && str(who.id)) return { agent: who.id }
  if (who.kind === 'model' && str(who.id)) return { model: { id: who.id } }
  return {}
}

const sortKey = (item) => {
  const at = Date.parse(str(obj(item).updated_at)) || 0
  return [URGENCY[obj(item).status] || 0, at]
}

/** 구역 안의 차례 - 급한 것이 먼저(기다림 → 실패 → 도는 중 → …), 같으면 최근 것이 먼저 */
export function sortCards(items) {
  return [...(Array.isArray(items) ? items : [])].sort((a, b) => {
    const [ua, ta] = sortKey(a)
    const [ub, tb] = sortKey(b)
    return ub - ua || tb - ta
  })
}

/** 판의 프로젝트 목록 줄 - `All tasks` 다음에 facets 의 프로젝트(수 · 가장 급한 상태) */
export function projectIndexRows(facets, total = 0) {
  const rows = (Array.isArray(obj(facets).projects) ? facets.projects : []).map((p) => ({
    id: str(obj(p).id) || NO_PROJECT, name: str(obj(p).name) || 'No project', count: Number(obj(p).count) || 0, state: str(obj(p).state) || null,
  }))
  return [{ id: 'all', name: 'All tasks', count: Number(total) || rows.reduce((n, r) => n + r.count, 0), state: null }, ...rows]
}

/** 묶음 - 서버가 준 `phase`(D597), 옛 응답이면 상태 낱말로 같은 판정(`IN_PROGRESS`) */
export function phaseOf(item) {
  const it = obj(item)
  if (it.phase === 'in_progress' || it.phase === 'done') return it.phase
  return IN_PROGRESS.has(it.status) ? 'in_progress' : 'done'
}

/** 두 묶음 - `In progress`(기다림 · 도는 중 · 시작 전)와 `Done`(나머지 - 결말은 줄마다 그대로). Tasks 본문 · 팀 상세가 같이 쓴다 */
export function splitByProgress(items) {
  const active = []
  const past = []
  for (const item of sortCards(items)) (phaseOf(item) === 'in_progress' ? active : past).push(item)
  return { active, past }
}

// ── 범위(D597) ────────────────────────────────────────────────────────
export const SCOPE_OPTIONS = [
  { value: 'personal', label: 'Personal' },
  { value: 'workspace', label: 'Organization' },
]

/** 줄의 범위 이름 - `Personal` · 조직 이름 · 배정을 모르면 `Unknown scope` */
export function scopeName(item) {
  const sc = obj(obj(item).scope)
  if (sc.kind === 'workspace') return str(obj(sc.org).name) || 'Organization'
  if (sc.kind === 'unresolved') return 'Unknown scope'
  return 'Personal'
}

/** 줄의 프로젝트 칸 - 프로젝트 이름, 여러 조직을 함께 볼 때는 그 앞에 조직 이름. 말할 것이 없으면 '' */
export const whereLine = (item, showScope = false) => [showScope ? scopeName(item) : '', str(obj(obj(item).project).name)].filter(Boolean).join(' · ')

/** 범위의 조직들(`facets.scopes.organizations` - 일이 없는 조직도 선다) */
export function scopeOrganizations(facets) {
  const rows = obj(obj(facets).scopes).organizations
  return (Array.isArray(rows) ? rows : []).filter((o) => !!o && typeof o.id === 'string')
    .map((o) => ({ id: o.id, name: str(o.name) || o.id, total: Number(o.total) || 0, inProgress: Number(o.in_progress) || 0 }))
}

/**
 * Organization 이 빈 까닭 - 조직이 없거나 쓸 수 없을 때의 제목과 다음 행동(`next`: `upgrade` · `retry` · `workspace`, 없으면 null). 조직이 있으면 null.
 * 서버의 `facets.scopes.reason`: `pro_required`(활성 멤버가 Free 의 한 자리를 넘었다, D702) · `unreadable`(조직 파일이나 활성 멤버 수) · `unavailable`(판정 없음) ·
 * `none`(조직이 없는 판).
 */
export function organizationBlank(facets) {
  const scopes = obj(obj(facets).scopes)
  if (scopeOrganizations(facets).length) return null
  if (scopes.reason === 'pro_required') return { title: 'Organizations with more than one member need Nabla Pro', next: 'upgrade' }
  if (scopes.reason === 'unreadable' || scopes.reason === 'unavailable') return { title: "Organizations can't be read", next: 'retry' }
  return { title: 'No organization yet', next: scopes.enabled ? 'workspace' : null }
}

/**
 * 두 범위 어디에도 넣지 않은 일의 한 줄 - 까닭마다(`facets.scopes.unresolved_reasons`). 조직 파일을 못 읽으면 프로젝트의 일이, 프로젝트 등록부를 못 읽으면 폴더가 있는
 * 일이, 다른 프로세스에서 도는 CLI run 은 작업 폴더를 끝날 때까지 몰라 빠진다(조직이 있을 수 있는 판에서만). 빈 글이면 줄을 세우지 않는다
 */
export function unresolvedNotice(facets) {
  const scopes = obj(obj(facets).scopes)
  const reasons = obj(scopes.unresolved_reasons)
  const total = Number(scopes.unresolved) || 0
  if (!total) return ''
  const unknown = Number(reasons.workspace_unknown) || 0
  const noProjects = Number(reasons.projects_unreadable) || 0
  const unreadable = total - unknown - noProjects
  const parts = []
  if (unreadable > 0) parts.push(`${unreadable === 1 ? "1 task in a project isn't" : `${unreadable} tasks in projects aren't`} shown because organizations can't be read.`)
  if (noProjects > 0) parts.push(`${noProjects === 1 ? "1 task in a folder isn't" : `${noProjects} tasks in folders aren't`} shown because the project list can't be read.`)
  if (unknown > 0) parts.push(`${unknown === 1 ? '1 task running from the CLI shows' : `${unknown} tasks running from the CLI show`} up when ${unknown === 1 ? 'it ends' : 'they end'}.`)
  return parts.join(' ')
}

/** Done 묶음 머리의 덧말 - 성공이 아닌 결말만 센다(`2 failed · 1 stopped`). 다 성공이면 빈 글 */
export function doneSummary(items) {
  const counts = {}
  for (const item of Array.isArray(items) ? items : []) {
    const it = obj(item)
    const outcome = it.outcome || (it.status === 'done' ? 'succeeded' : it.status)
    if (outcome && outcome !== 'succeeded') counts[outcome] = (counts[outcome] || 0) + 1
  }
  const order = ['failed', 'stopped', 'declined', 'withdrawn', 'expired']
  return order.filter((k) => counts[k]).map((k) => `${counts[k]} ${k}`).join(' · ')
}

/**
 * 상세의 Needs you 단추 - `{label, open, args}` 또는 null(단추를 그리지 않는다). `can` 은 그 화면이 가진 여는 길(`inbox` · `team` · `chat` · `run`, 참이면 있다)이다.
 * 이름과 누름을 한 판정이 정한다 - 그려지는 단추는 늘 그 화면이 열 수 있는 자리다(옛 판은 이름과 누름을 따로 지어 누를 수 없는 `Open chat` 이 그려졌다).
 * 서버의 `waiting.where`(`backend/task_board.py` 의 `_waiting_detail` - `nabla.task_board/1` 계약이라 바꾸지 않는다)가 말한 자리를 열 길이 없으면 다음 자리로 간다:
 * 대화의 기다림(`chat` - 봇 대화의 권한 요청 · 사람 노드의 물음)은 그 결정이 서는 Inbox 의 Agents waiting for you(D654 5 - Nabla 의 Chat 화면은 걷었다), 그다음은 그 run.
 * 엔진 스레드에서 도는 위임 Task 의 기다림(`engine`, D651 3단계)은 엔진의 승인 · 질문이다 - 승인은 Inbox 의 Agents waiting for you 의 엔진 줄에서 답한다(글 답은 그 스레드를 Chat 에서 연다).
 */
export function waitingGo(doc, can = {}) {
  const d = obj(doc)
  const where = str(obj(d.waiting).where)
  const links = obj(d.links)
  const allowed = obj(can)
  const go = (open, label, ...args) => (allowed[open] ? { label, open, args } : null)
  const [teamId, chatId, runId] = [str(links.team_id), str(links.chat_id), str(links.run_id)]
  const run = runId ? go('run', 'Open in Runs', runId) : null
  if (where === 'inbox' || where === 'engine') return go('inbox', 'Open in Inbox') || run
  if (where === 'team') return (teamId ? go('team', 'Review in team', teamId) : null) || run
  if (where === 'chat') return (chatId ? go('chat', 'Open chat', chatId) : null) || go('inbox', 'Open in Inbox') || run
  if (where === 'runs') return run
  return null
}

// 실행 자리(D651 3단계) - 에이전트 하나에게 맡긴 일은 요청 때 정한 자리에서만 돈다. 엔진이면 사람이 Chat 에서 그 대화를 지켜보고 끼어든다
export const RUNS_IN_CHAT = 'Runs in Chat'
export const RUNS_IN_NABLA = 'Runs in Nabla'
export const CHAT_REASON = 'The chat engine runs this agent. You can watch the work and join in from Chat.'
export const NABLA_REASON = 'Nabla runs this agent on its own runner.'

/**
 * 서버의 실행 자리(`start_view.runner` · 상세의 `task.runner` - `{kind: 'engine' | 'nabla', reason}`) → `{kind, label, reason}`(그릴 글). 팀 · 옛 응답이면 null.
 * 엔진이 아닌 까닭은 서버의 한 문장이다(엔진이 꺼짐 · 계정 불일치 · 엔진이 못 돌리는 CLI …) - 없으면 짧은 기본 문장이다.
 */
export function runnerLine(runner) {
  const r = obj(runner)
  if (r.kind === 'engine') return { kind: 'engine', label: RUNS_IN_CHAT, reason: CHAT_REASON }
  if (r.kind === 'nabla') return { kind: 'nabla', label: RUNS_IN_NABLA, reason: str(r.reason) || NABLA_REASON }
  return null
}
