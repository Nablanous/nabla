// Inbox · 승인 카드의 글을 정하는 순수 판정(UI8) - 상태 낱말 · 권한 낱말 · 담당자 · 폴더 · 도구 문구 · 비용 승인의 짝 이름.
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_inbox_copy_logic.py). 서버 문장은 고치지 않는다(백엔드 변경 0):
// 화면이 사람 말로 바꾸고, 원문(id · 해시 · 날 도구 이름 · 서버 id)은 호출 쪽이 접힌 `Technical details` 안에 그대로 둔다.
// 이름을 푸는 일은 Chat 의 것을 그대로 쓴다(`agentNameOf` · `modelLabelOf` · `effortName`) - 새 이름표를 짓지 않는다.
import { fmtWhen, humanizeId } from './format.js'
import { agentNameOf, effortName, modelLabelOf } from './chatStatus.js'
import { SERVICE_LABELS } from './personalAgent.js'
import { errorText } from './errorText.js'
import { isCostWaiting, usd } from './spend.js'

const str = (v) => (typeof v === 'string' ? v.trim() : '')
const obj = (v) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {})
const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

/* ── 상태 낱말 ────────────────────────────────────────────────── */

const REPORT_WORD = { unread: 'Unread', read: 'Read', archived: 'Archived' }

/** 보고 상태 셋 - 거름 칸(보고 목록)과 보고 상세의 상태 칸이 이 순서로 늘어놓는다. */
export const REPORT_STATES = Object.keys(REPORT_WORD)

/** 보고 상태(`unread` · `read` · `archived`) → 낱말. 모르는 값은 낱말로 푼다. */
export const reportStateWord = (state) => own(REPORT_WORD, str(state)) || humanizeId(state)

const TASK_WORD = { rejected: 'Rejected', running: 'Running', waiting: 'Waiting', completed: 'Done', failed: 'Failed', stopped: 'Stopped' }

/**
 * Task 한 건의 상태 낱말. 서버의 `STATUSES`(requested · rejected · withdrawn · running · waiting · completed · failed · stopped)를 C5 의 낱말로 -
 * 새 상태를 짓지 않는다. 시작 전(`requested`)은 까닭으로 셋이다: 사람의 승인을 기다리는 팀 실행 요청 · 비용 승인을 기다리는 Task · 그 밖(거절된 시작 · 옛 대기 기록).
 * 승인 없이 기한이 지나 닫힌 요청(`approval.reason: expired`)은 `Expired` 다.
 */
export function taskStatusWord(task) {
  const t = obj(task)
  const status = str(t.status)
  if (status === 'requested') {
    if (obj(t.source).kind === 'run_request' && obj(t.approval).state === 'pending') return 'Waiting for approval'
    return isCostWaiting(t) ? 'Waiting for cost approval' : 'Not started'
  }
  if (status === 'withdrawn') return obj(t.approval).reason === 'expired' ? 'Expired' : 'Withdrawn'
  return own(TASK_WORD, status) || humanizeId(status)
}

/** 사람이 아닌 까닭으로 닫힌 요청의 한 줄(`approval.reason`) - Inbox 의 TaskFacts · Handled 줄과 Tasks 의 상세가 같은 문장을 쓴다(D590) */
export const CLOSED_REASON = {
  expired: 'This request expired before anyone approved it.',
  team_changed: 'The team changed after this was requested, so the request was closed.',
  conditions_changed: 'The settings of this task changed after it was requested, so it did not start.',
  not_started: 'You allowed this, but it could not start.',
}

/* ── 권한 · 폴더 · 담당자 ─────────────────────────────────────── */

const PERMISSION_WORD = { plan: 'Read-only', edits: 'Can edit files', full: 'Full access', research: 'Read-only, delivers findings' }

/** 권한 값(`plan` · `edits` · `full` · `research`) → 사람 말. */
export const permissionWord = (value) => own(PERMISSION_WORD, str(value)) || humanizeId(value)

/** 폴더 한 칸 - 별칭(`workspace_ref`)은 이름 그대로, 절대 경로는 마지막 조각을 이름으로 하고 전체 경로는 `title`(툴팁)로. 둘 다 없으면 스크래치 폴더. */
export function folderLabel(ref, path) {
  const alias = str(ref)
  if (alias) return { name: alias, title: '' }
  const full = str(path)
  if (!full) return { name: 'Scratch folder', title: '' }
  const last = full.split(/[\\/]+/).filter(Boolean).pop()
  return { name: last || full, title: full }
}

/** 승인 카드의 `in …` 에 설 폴더. 스크래치(`<scratch>/…`)의 마지막 조각은 실행 번호라 이름이 되지 못한다. 폴더가 없으면 null. */
export function askedFolder(workspace) {
  const path = str(workspace)
  if (!path) return null
  return path.startsWith('<scratch>') ? { name: 'a scratch folder', title: '' } : folderLabel(null, path)
}

/** 연결이 속한 서비스의 이름 - `other` · 빈 값은 말할 것이 없으니 빈 글. */
export function serviceName(service) {
  const key = str(service)
  if (!key || key === 'other') return ''
  return own(SERVICE_LABELS, key) || humanizeId(key)
}

/**
 * 채팅 엔진의 팀 실행 요청(D655)이면 요청한 쪽의 한 줄 - `<에이전트 이름> in Chat`. 이름은 서버가 요청 때 적은 것(`requester.agent_name`)이고 없으면 호출자 id 를
 * 낱말로 푼다(`basic:` 앞글자는 뗀다). 엔진의 요청이 아니면 빈 글 - 부르는 쪽이 개인 에이전트 이름 · 연결 이름으로 넘어간다. 바깥 에이전트가 지은 이름이라 글로만 그린다.
 */
export function engineRequester(task) {
  const r = obj(obj(task).requester)
  if (r.kind !== 'engine') return ''
  const name = str(r.agent_name) || humanizeId(str(r.agent).replace(/^basic:/, ''))
  return `${name || 'An agent'} in Chat`
}

/**
 * 채팅 엔진의 실행 요청(D655)이 나온 스레드 - 백엔드가 요청 때 적은 그 스레드의 제목(`requester.thread_title`, D657 - 엔진이 몸의 `threadTitle` 로 보낸 것을 요청자 칸의
 * `agent_name` 과 같은 꼴로 적는다)을 따옴표로, 없으면(null · 옛 요청) `an engine thread` 다. 스레드 id(UUID)는 쓰지 않는다 - 카드의 Technical details 몫이다. 엔진의 요청이
 * 아니면 빈 글. 엔진 스레드의 제목은 바깥에서 지은 글이라 글로만 그린다.
 */
export function engineThread(task) {
  const r = obj(obj(task).requester)
  if (r.kind !== 'engine') return ''
  const title = str(r.thread_title)
  return title ? `“${title}”` : 'an engine thread'
}

/** 엔진의 요청이 어디서 왔는가 한 줄 - `Claude in Chat, in “Fix the login redirect”`(제목이 없으면 `…, in an engine thread`). 엔진의 요청이 아니면 빈 글 */
export function engineSource(task) {
  const who = engineRequester(task)
  return who ? `${who}, in ${engineThread(task)}` : ''
}

// 승인한 앱의 콜백 호스트와 위임을 표시한다. 앱이 스스로 붙인 이름은 신원으로 쓰지 않는다.
export function remoteRequester(task) {
  const source = obj(obj(task).source)
  if (source.kind !== 'remote_mcp') return ''
  return ['Remote MCP', str(source.app), source.client && `app ${str(source.client)}`,
    source.delegation && `link ${str(source.delegation)}`].filter(Boolean).join(' · ')
}

/** `Connection` 줄 - 연결 이름 + 서비스 이름(연결 이름이 서비스 이름과 같으면 한 번만). */
export function connectionLabel(task) {
  const t = obj(task)
  const name = str(t.connection)
  const remote = remoteRequester(t)
  if (remote) return [remote, name].filter(Boolean).join(' · ')
  const service = serviceName(t.service)
  if (name && service && name.toLowerCase() !== service.toLowerCase()) return `${name} · ${service}`
  return name || service
}

/** 담당자 줄 - 에이전트는 로스터의 이름, 팀은 (알면) 팀 이름 아니면 id 를 낱말로 푼 것. `id` 는 접힌 Technical details 의 몫. */
export function assigneeLabel(task, roster = [], teamName = '') {
  const a = obj(obj(task).assignee)
  const agent = str(a.agent_id)
  if (agent) return { text: agentNameOf(roster, agent), id: agent, idLabel: 'Agent ID' }
  const team = str(a.team_id)
  if (team) return { text: str(teamName) || humanizeId(team), id: team, idLabel: 'Team ID' }
  return { text: 'Unknown', id: '', idLabel: '' }
}

/** 실행 요청 노드 표 - 노드 칸은 역할 제목(없으면 id 를 낱말로), 에이전트 칸은 이름들. 사람 노드는 `Person`. */
export const nodeLabel = (node) => str(obj(node).role) || humanizeId(obj(node).id)

export function nodeAgents(node, roster = []) {
  const n = obj(node)
  const ids = (str(n.agent) ? [n.agent] : Array.isArray(n.pool) ? n.pool : []).map(str).filter(Boolean)
  if (ids.length) return ids.map((id) => agentNameOf(roster, id)).join(', ')
  return n.kind === 'human' ? 'Person' : '—'
}

/** 서버의 권한 안내 한 줄에서 날 이름(`unenforced_nodes`)만 말로 바꾼다 - 문장의 나머지는 서버의 것 그대로다. */
export function plainPermissionNote(note) {
  return str(note)
    .replace(/\bthe nodes in unenforced_nodes\b/g, 'some nodes of this team')
    .replace(/\bunenforced_nodes\b/g, 'unenforced nodes')
}

/* ── 열린 일: Open run 단추 ──────────────────────────────────── */

/** Task 의 run 단추 글 - 하나면 `Open run`, 여럿이면 시작 시각으로 가른다(run id 는 글에 쓰지 않는다). */
export function openRunLabel(run, count = 1) {
  const when = count > 1 ? fmtWhen(obj(run).started_at) : ''
  return when ? `Open run · ${when}` : 'Open run'
}

/* ── 도구 승인 카드 ───────────────────────────────────────────── */

const NODE_START = { full: 'Start with full access', edits: 'Start with permission to edit files', plan: 'Start in read-only mode' }

// 벤더 도구의 이름(공백 · 밑줄 · 하이픈을 뺀 소문자) -> 사람 말. 낱말로 풀면 이미 읽히는 이름(`delete_file` -> `Delete file`)은 표에 없다 - 표는 `Bash` · `Glob` 처럼 안 읽히는 이름의 몫이다.
// MCP 도구는 이 표를 거치지 않는다(서버 이름이 있으면 그 도구의 이름이 문장이 된다).
const BUILT_IN = {
  'Run a command': ['bash', 'powershell', 'pwsh', 'shell', 'sh', 'zsh', 'cmd', 'exec', 'execute', 'terminal', 'runcommand'],
  'Edit files': ['write', 'edit', 'multiedit', 'notebookedit', 'patch', 'applypatch', 'strreplace'],
  'Read files': ['read', 'view', 'cat'],
  'Search files': ['glob', 'grep', 'ls', 'list', 'find', 'search'],
  'Delete files': ['delete', 'remove', 'rm', 'unlink'],
  'Open a web page': ['webfetch', 'fetch'],
  'Search the web': ['websearch'],
  'Start a subagent': ['task', 'agent'],
  'Use a skill': ['skill'],
}
const BUILT_IN_BY_NAME = new Map(Object.entries(BUILT_IN).flatMap(([phrase, names]) => names.map((name) => [name, phrase])))

// ACP 의 도구 종류(`kind`) - 도구 이름이 비었을 때만 쓴다(제목이 있으면 제목이 더 구체적이다)
const KIND_PHRASE = { read: 'Read files', edit: 'Edit files', delete: 'Delete files', move: 'Move files', search: 'Search files',
  execute: 'Run a command', fetch: 'Open a web page' }

/** `delete_file` · `deleteFile` · `delete-file` -> `Delete file` */
function sentence(name) {
  const t = str(name).replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_\-.]+/g, ' ').replace(/\s+/g, ' ').trim()
  return t ? t.charAt(0).toUpperCase() + t.slice(1).toLowerCase() : ''
}

/**
 * 승인 카드의 머리 문장 - `{ text, via }`. `via` 는 MCP 서버의 읽을 수 있는 이름(없으면 빈 글).
 * 노드 시작은 권한을 문장에 싣는다(`Start with full access`). 이미 문장인 이름(공백이 있다 - ACP 의 제목 · `Delete file`)은 그대로 둔다.
 * 서버 id 와 날 도구 이름은 여기서 나오지 않는다 - `actionFacts` 가 접힌 Technical details 용으로 따로 낸다.
 */
export function describeAction(action, categories = []) {
  const a = obj(action)
  const tool = str(a.tool)
  const kind = str(a.kind)
  let server = str(a.server)
  const cats = Array.isArray(categories) ? categories : []
  if (a.source === 'node' || cats.includes('node_start')) return { text: own(NODE_START, str(a.permission)) || 'Start this agent', via: '' }
  if (/\s/.test(tool)) return { text: tool, via: '' }
  let name = tool
  const wrapped = /^mcp__([^_].*?)__(.+)$/.exec(name)         // 벤더가 `mcp__서버__도구` 로 준 것
  const dotted = /^([A-Za-z0-9_-]+)\.([A-Za-z0-9_.-]+)$/.exec(name)       // codex 가 `서버.도구` 로 준 것
  if (!server && (wrapped || dotted)) [, server, name] = wrapped || dotted
  if (!server) {
    const phrase = BUILT_IN_BY_NAME.get(name.toLowerCase().replace(/[\s_-]+/g, ''))
    if (phrase) return { text: phrase, via: '' }
  }
  if (name) return { text: sentence(name) || 'Action', via: server ? humanizeId(server) : '' }
  return { text: own(KIND_PHRASE, kind) || sentence(kind) || 'Action', via: '' }
}

/**
 * 허락하면 앱의 도구에 갈 것(시작 승인이면 맡길 일)의 줄들 `[[이름, 값], …]`. 이름은 낱말로 푼다(`customer_email` -> `Customer email`). 값은 서버가 풀어 보낸
 * 글 그대로다(`backend/approval_text.py` 의 `asked_rows`) - 한 칸이 다른 칸인 척하지 못하게 줄마다 따로 온다.
 */
export function askedRows(action) {
  const rows = obj(action).arguments
  return (Array.isArray(rows) ? rows : []).filter((row) => Array.isArray(row) && str(row[1])).map(([name, value]) => [sentence(name) || str(name), value])
}

/** 접힌 Technical details 의 줄들 `[[이름, 값], …]` - 화면에 문장으로 풀어 낸 값의 날 원문(도구 이름 · 서버 id · 권한 값 · 종류 · 출처). 빈 값은 없다. */
export function actionFacts(action, shown = '') {
  const a = obj(action)
  const rows = []
  const add = (label, value) => { const v = str(value); if (v) rows.push([label, v]) }
  if (str(a.tool) !== str(shown)) add('Tool', a.tool)
  add('Server', a.server)
  add('Permission', a.permission)
  add('Kind', a.kind)
  add('Source', a.source)
  return rows
}

/* ── 비용 승인 ────────────────────────────────────────────────── */

/** 허락한 종량 짝 한 줄 - `에이전트 이름 · 모델 이름 · 강도`. 이름을 못 풀면 있는 조각만. */
export function pairLabel(pair, roster = [], models = []) {
  const p = obj(pair)
  const agent = str(p.agent_id) ? agentNameOf(roster, p.agent_id) : ''
  const model = str(p.model) ? (str(p.harness) ? modelLabelOf(models, p.harness, p.model) : str(p.model)) : ''
  const effort = /^[a-z]/i.test(str(p.effort)) ? effortName(p.effort) : ''
  return [agent, model, effort].filter(Boolean).join(' · ') || 'Paid model'
}

/** 같은 짝의 날 원문 `agent_id / harness / model / effort` - 접힌 Technical details 용(D320: 승인이 묶인 정확한 짝). */
export const pairRaw = (pair) => ['agent_id', 'harness', 'model', 'effort'].map((k) => str(obj(pair)[k])).filter(Boolean).join(' / ')

/**
 * 비용 승인 결정이 실패했을 때의 한 줄과 원문. 서버 문장이 읽을 만하면 그것이 한 줄이다(`errorText`) - 하루 상한 거절은 응답의 `daily` 로 남은 몫을 덧붙인다.
 * 100자를 넘으면 덧붙이지 않는다.
 */
export function costDecisionError(err) {
  const out = errorText(err)
  const left = obj(obj(err).body).daily
  const remaining = obj(left).remaining_usd
  if (obj(err).code === 'daily_cap_reached' && remaining != null && Number.isFinite(Number(remaining))) {
    const line = `${out.line} (${usd(remaining)} left today)`
    if (line.length <= 100) return { ...out, line }
  }
  return out
}
