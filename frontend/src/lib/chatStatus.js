// Chat 턴의 한 줄 진행 글과 답 머리 · 꼬리 · 오류 줄에 쓰는 글 — 낱말 표가 사는 한 곳이다(ui-overhaul PRD §7.1 · §7.3).
// 순수 ESM 이다(React 없음, 시계 · 난수 · 네트워크 없음) — tests/surface/test_chat_status_logic.py 가 node 로 불러 사건 → 글 표로 잰다.
// 화면은 이 글을 그리기만 한다: 시계(초)는 컴포넌트가 쥐고 글은 여기서 나온다.
//
// Chat 은 대화다 — 눈에 보이는 글에 노드 id · 도구 id · 호출 수 · "run" 을 쓰지 않는다(P2). 필요한 것은 사람 말로 바꾸고, 원문은 Details 안에 둔다.
import { displayName, humanizeId, submodelLabel } from './format.js'
import { waitingNodes } from './liveState.js'
import { nodeIdName } from './nodeFamily.js'
import { writtenTitle } from './orchestration.js'
import { effortShown } from './chatModel.js'
import { tokenText, unknownCalls } from './runOutcome.js'

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const str = (v) => (typeof v === 'string' ? v.trim() : '')
const squash = (s) => String(s ?? '').replace(/\s+/g, ' ').trim()
const clip = (s, max) => (s.length > max ? `${s.slice(0, max - 1).trimEnd()}…` : s)

/* ── 시계 ─────────────────────────────────────────────────────── */

export const NAME_AFTER_SECONDS = 3       // Starting… 에 에이전트 이름이 붙는 때

/** 경과 시간 — `59s` · `5m 7s` · `3h 5m` · `1d 0h`. `compact` 면 1분부터 한 시간 아래에서 초를 뺀다(`5m`). */
export function elapsedText(seconds, options = null) {
  const raw = Number(seconds)
  const s = Number.isFinite(raw) ? Math.max(0, Math.floor(raw)) : 0
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return options?.compact ? `${m}m` : `${m}m ${s % 60}s`
  const h = Math.floor(m / 60)
  return h < 24 ? `${h}h ${m % 60}m` : `${Math.floor(h / 24)}d ${h % 24}h`
}

export function startingText(agentName, seconds = 0) {
  const name = clip(squash(agentName), 40)
  return name && seconds >= NAME_AFTER_SECONDS ? `Starting ${name} engine…` : 'Starting engine…'
}

export const RESUMING_TEXT = 'Resuming…'
export const HANDOFF_TEXT = 'Preparing the handoff…'      // 상대를 바꾼 뒤 첫 턴이 내려가는 세션의 요약을 기다린다(D555)
export const APPROVAL_TEXT = 'Waiting for your approval'
// 노드가 돌고 사건도 왔는데 보일 줄이 아직 없다(글 없는 생각 표지만 온 Claude 턴 따위) — 일반적인 `Thinking…` 은 쓰지 않는다(D639, 2026-11-13 20:13 KST 지시)
export const WORKING_TEXT = 'Working…'

/* ── 도구 한 줄 ───────────────────────────────────────────────── */

const fileNameOf = (path) => String(path ?? '').split(/[\\/]/).filter(Boolean).pop() || ''
// 파일 이름처럼 읽히는가 — 경로 구분자가 있거나 `.확장자` 로 끝난다
const FILE_LIKE = /[\\/]|\.[A-Za-z0-9]{1,8}$/

/**
 * `Editing {파일 이름}` — 폴더 없이 마지막 조각만. 대상이 없으면 `Editing files`, 여럿(쉼표로 이은 목록)이면 개수.
 * `strict` 는 종류가 write 가 아니라 **도구 이름**만 보고 쓰기로 고른 줄이다 — 그 `target` 은 명령 · 글일 수도 있어 파일 이름처럼 읽힐 때만 쓴다.
 */
export function editingText(target, strict = false) {
  const parts = String(target ?? '').split(',').map((p) => p.trim()).filter(Boolean)
  if (!parts.length || (strict && !parts.every((p) => FILE_LIKE.test(p)))) return 'Editing files'
  if (parts.length > 1) return `Editing ${parts.length} files`
  const name = fileNameOf(parts[0])
  return name ? `Editing ${clip(name, 48)}` : 'Editing files'
}

// 도구 이름 → 갈래(category). 진행 한 줄(`toolText`)과 CLI 꼴의 기록(lib/cliTranscript.js)이 이 표 하나를 같이 쓴다.
// 이름은 붙여 쓴 소문자(`read_file` · `ReadFile` · `readfile` 이 모두 `readfile`)로 맞대고, 앞 낱말(lead)이 같은 계열이면 같은 갈래다.
// 순서가 우선순위다 — 쓰기 · 고치기 → 웹 → 명령 → 찾기 · 목록 · 읽기 → 하위 에이전트 · 할 일. `search_replace` 는 고치기, `search_web` 은 웹이고
// `memory_search` 는 어디에도 없어 other 다. 앞의 네 묶음은 진행 한 줄의 낱말이 같다(아래 CATEGORY_TEXT) — 묶음 안의 순서는 갈래만 가른다.
const TOOL_CATEGORIES = [
  { category: 'write', names: ['write', 'writefile', 'createfile', 'appendfile'], lead: [] },
  { category: 'edit',
    names: ['edit', 'multiedit', 'notebookedit', 'patch', 'applypatch', 'strreplace', 'strreplaceeditor', 'strreplacefile',
      'filechange', 'fileedit', 'searchreplace', 'replaceinfile', 'insert'],
    lead: ['edit', 'write', 'patch'] },
  { category: 'fetch', names: ['webfetch', 'fetch', 'fetchurl', 'browse', 'browser', 'urlfetch', 'httprequest', 'httpget'], lead: [] },
  { category: 'web', names: ['websearch', 'searchweb', 'googlesearch'], lead: ['web'] },
  { category: 'shell',
    names: ['bash', 'bashoutput', 'shell', 'sh', 'zsh', 'powershell', 'pwsh', 'cmd', 'exec', 'execcommand', 'execute', 'executecommand',
      'command', 'commandexecution', 'run', 'runcommand', 'runshellcommand', 'runterminalcmd', 'shellcommand', 'terminal', 'killshell'],
    lead: ['bash', 'shell'] },
  { category: 'search',
    names: ['glob', 'grep', 'ripgrep', 'rg', 'find', 'findfiles', 'filesearch', 'searchfiles', 'searchfile', 'searchcode', 'searchtext',
      'codebasesearch', 'codesearch'],
    lead: ['glob', 'grep'] },
  { category: 'list', names: ['ls', 'list', 'listfiles', 'listdir', 'listdirectory', 'tree'], lead: [] },
  { category: 'read',
    names: ['read', 'readfile', 'readfiles', 'readmanyfiles', 'notebookread', 'view', 'viewfile', 'open', 'openfile', 'cat', 'getfilecontents'],
    lead: ['read'] },
  { category: 'agent', names: ['task', 'agent', 'subagent', 'spawnagent', 'spawnsubagent', 'dispatchagent', 'collab', 'delegate'], lead: [] },
  { category: 'todo', names: ['todowrite', 'todoread', 'todolist', 'todo', 'todos', 'settodolist', 'updateplan', 'updatetodos'], lead: ['todo'] },
].map((rule) => ({ ...rule, names: new Set(rule.names), lead: new Set(rule.lead) }))

// 갈래 → 진행 한 줄. 표에 없는 갈래(agent · todo · other)는 사람 말 이름의 `Using …` 이다
const CATEGORY_TEXT = {
  write: (e) => editingText(e.target, true), edit: (e) => editingText(e.target, true),
  fetch: () => 'Searching the web', web: () => 'Searching the web',
  shell: () => 'Running a command',
  search: () => 'Reading files', list: () => 'Reading files', read: () => 'Reading files',
}

/** 도구 이름 → { tokens, squashed, human }. MCP 접두(`mcp__서버__도구` · `platform__도구`)와 점 이음(`서버.도구`)은 마지막 조각만 쓴다. */
function parseToolName(raw) {
  let name = String(raw ?? '').trim()
  if (name.includes('__')) name = name.slice(name.lastIndexOf('__') + 2) || name.replace(/_+/g, ' ').trim()
  if (/^[\w.-]+$/.test(name) && name.includes('.')) name = name.slice(name.lastIndexOf('.') + 1) || name
  const tokens = name.replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)
  // 사람 말 이름은 낱말 하나로 읽히는 식별자일 때만 — 공백 · 경로가 든 긴 제목(ACP 의 도구 제목)은 그대로 보이지 않는다
  const identifier = /^[\w.-]+$/.test(name)
  const human = identifier ? tokens.join(' ') : ''
  return { tokens, squashed: tokens.join(''), human: human && human.length <= 32 ? human : '' }
}

/**
 * 도구 이름 → 갈래: `write` · `edit` · `fetch` · `web` · `shell` · `search` · `list` · `read` · `agent` · `todo` · `other`.
 * MCP 접두는 마지막 조각으로 가른다(`mcp__github__search_code` 는 search) — MCP 인지는 부르는 쪽이 이름 머리로 따로 안다.
 */
export function toolCategory(name) {
  const { tokens, squashed } = parseToolName(name)
  return TOOL_CATEGORIES.find((rule) => rule.names.has(squashed) || rule.lead.has(tokens[0]))?.category || 'other'
}

/** `node_output`(kind `tool` · `write`) 하나 → 진행 글. 날 도구 id 는 새지 않는다(폴백도 사람 말 이름이거나 `Using a tool`). */
export function toolText(event) {
  const e = isObj(event) ? event : {}
  if (str(e.kind).toLowerCase() === 'write') return editingText(e.target)
  const text = CATEGORY_TEXT[toolCategory(e.tool)]
  if (text) return text(e)
  const { human } = parseToolName(e.tool)
  return human ? `Using ${human}` : 'Using a tool'
}

/* ── 팀의 턴 ──────────────────────────────────────────────────── */

// 사람이 안 지은 듯한 노드 id(`n_7f3a` — 글자 하나 + 숫자가 섞인 16진 꼬리)는 제목으로 못 쓴다 — 에이전트 이름이 대신한다
const AUTO_ID = /^[a-z]?[_-]?(?=[0-9a-f]*\d)[0-9a-f]{3,}$/i

/** 노드의 역할 제목 — `role.title`, 없으면 id 를 사람 말로(`nodeIdName`). 자동 id 같으면 로스터의 에이전트 이름, 그것도 없으면 `Agent`. */
export function roleTitle(node, roster = []) {
  const title = str(writtenTitle(node))
  if (title) return clip(title, 60)
  const id = str(node?.id)
  const agent = (Array.isArray(roster) ? roster : []).find((a) => a && a.id === node?.agent_ref)
  if (id && !AUTO_ID.test(id.split('.').pop().split('#')[0])) {
    const human = nodeIdName(id, agent)
    if (human) return clip(human, 60)
  }
  return clip(str(agent?.name) || humanizeId(node?.agent_ref) || 'Agent', 60)
}

export function teamText(title, index, total) {
  return `${title} is working · ${index} of ${total}`
}

const baseId = (id) => String(id ?? '').split('#')[0]

/** 실행 기록의 노드 id(`worker#2` · `worker#lead_a#0` — 펼친 인스턴스)를 구조의 노드로 되짚는다 → `{ node, instance }`. 구조에 없으면 node 는 null. */
export function stepNode(nodeId, nodes = []) {
  const exact = nodes.find((n) => n.id === nodeId)
  if (exact) return { node: exact, instance: '' }
  const raw = String(nodeId ?? '')
  const cut = raw.indexOf('#')
  if (cut === -1) return { node: null, instance: '' }
  const base = raw.slice(0, cut)
  const instance = raw.slice(cut + 1)
  return { node: nodes.find((n) => n.id === base) || null, instance }
}

/** 단계(노드 실행)의 제목 — 역할 제목, 펼친 인스턴스면 번호를 뒤에 붙인다. 날 id 는 쓰지 않는다. */
export function stepTitle(nodeId, nodes = [], roster = []) {
  const { node, instance } = stepNode(nodeId, nodes)
  return `${roleTitle(node || { id: nodeId }, roster)}${node && instance ? ` ${instance}` : ''}`
}

const isStart = (e) => e && (e.event === 'node_start' || (e.event === 'node_state' && e.state === 'running'))

/** 구조(`run_start.structure`)의 노드 목록 — 없거나 모양이 틀리면 []. */
export function structureNodes(structure) {
  const nodes = structure?.graph?.nodes
  return Array.isArray(nodes) ? nodes.filter(isObj) : []
}

/**
 * 지금 턴이 무엇을 하는지 한 줄로 — `{ kind, text }`. 결정 순서(ui-overhaul §7.1):
 *  ① 사람을 기다리는 승인이 있다 → approval  ② 노드가 아직 안 시작했다 → starting · resuming
 *  ③ 노드가 둘 이상인 구조 → team(가장 최근에 시작한 노드의 제목 · 지금까지 시작한 서로 다른 노드 수 · 구조의 노드 수)
 *  ④ 혼자 도는 턴 → 마지막 출력이 도구 · 쓰기면 tool, 아니면 working(`Working…`).
 * `seconds` 는 보낸 뒤의 초다(`Starting {이름}…` 의 3초 문턱). 일반적인 `Thinking…` 은 없다(D639) — 화면의 줄은 아래 `workLine` 이 그 에이전트가 실제로
 * 하는 일(마지막 도구 호출 · 생각 줄)로 덮는다. 이 표는 그 줄이 없을 때의 바탕이다.
 */
export function turnStatus({ events = [], agentName = '', seconds = 0, pendingKind = 'starting', structure = null, roster = [], focus = '' } = {}) {
  const evs = Array.isArray(events) ? events : []
  if (waitingNodes(evs).length > 0) return { kind: 'approval', text: APPROVAL_TEXT }
  const started = evs.filter(isStart)
  if (!started.length) {
    if (pendingKind === 'handoff') return { kind: 'handoff', text: HANDOFF_TEXT }
    return pendingKind === 'resuming' ? { kind: 'resuming', text: RESUMING_TEXT } : { kind: 'starting', text: startingText(agentName, seconds) }
  }
  const nodes = structureNodes(structure).length ? structureNodes(structure) : structureNodes(evs.find((e) => e.event === 'run_start')?.structure)
  if (nodes.length >= 2) {
    // 노드 사이의 빈틈에도 마지막 팀 글을 유지한다 — 제목은 가장 최근에 **시작한** 노드의 것이다. 펼친 인스턴스(`worker#2`)는 원형 하나로 센다.
    // focus — 접힌 줄의 활동을 고른 노드(cliTranscript 의 activityOf). 주면 제목이 그 노드다 — 머리말과 줄이 한 실행을 말한다(교차 검토 3차)
    const lastId = focus && stepNode(focus, nodes).node ? focus : started[started.length - 1].node
    const title = roleTitle(stepNode(lastId, nodes).node || { id: baseId(lastId) }, roster)
    const seen = new Set(started.map((e) => baseId(e.node)))
    return { kind: 'team', text: teamText(title, Math.min(seen.size, nodes.length), nodes.length) }
  }
  let out = null
  for (let i = evs.length - 1; i >= 0; i--) {
    if (evs[i].event === 'node_output' || evs[i].event === 'node_progress') { out = evs[i]; break }
  }
  if (out && (out.kind === 'tool' || out.kind === 'write')) return { kind: 'tool', text: toolText(out) }
  return { kind: 'working', text: WORKING_TEXT }
}

/* ── 접힌 작업 줄(D639) ───────────────────────────────────────── */

export const ANSWERING_TEXT = 'Answering…'
export const WORK_TEXT = 'Thought process'          // 끝난 턴인데 걸린 시간을 아직 모른다(다시 연 대화의 턴 - 사건을 읽기 전)
// 도구 · 명령이 도는 동안의 낱말 — owner 2026-11-13 20:13 KST 지시(t2218 · #552 review gaps (1))가 이 한국어 낱말을 화면 글로 못박았다.
// 이 저장소의 언어 경계(UI 라벨은 영어)의 **예외는 이 낱말 하나**다(D639). 다른 상태 낱말은 영어 그대로다
export const RUNNING_TEXT = 'Running'

// 도구의 실제 입력에서 짧은 실행 이름만 읽는다. 인자 · 출력 · CLI 장식은 접힌 진행 줄에 얹지 않는다(전문은 펼친 기록에 남는다).
function runningCall(activity) {
  if (!str(activity?.tool)) return ''
  if (toolCategory(activity.tool) !== 'shell') {
    if (activity.pending) return 'Waiting for a tool'
    if (activity.outcome === 'failed') return 'Tool call failed'
    return activity.running ? toolText({ kind: 'tool', tool: activity.tool, target: activity.target }) : ''
  }
  const match = /^\s*(?:"([^"]+)"|'([^']+)'|([^\s;&|]+))/.exec(str(activity.target))
  const command = fileNameOf(match?.[1] || match?.[2] || match?.[3] || '').replace(/\.(exe|cmd|bat)$/i, '')
  const lead = activity.pending ? 'Queued' : activity.running ? 'Running'
    : activity.outcome === 'failed' ? 'Failed' : activity.outcome === 'completed' ? 'Ran' : ''
  return lead ? `${lead} ${/^[a-z][\w.-]{0,39}$/i.test(command) ? command : 'a command'}` : ''
}

/** 끝난 턴의 접힌 줄 — `Worked for 12s`(1초 미만도 `1s`). 시간을 모르면 `Thought process`. */
export function workedText(seconds) {
  const n = Number(seconds)
  return seconds != null && Number.isFinite(n) && n >= 0 ? `Worked for ${tailSeconds(n)}` : WORK_TEXT
}

/**
 * 턴 하나의 접힌 작업 줄 — `{ kind, text, detail, meta, spoken }`. 모든 턴 종류(로스터 에이전트 · Del · 여러 노드)가 같은 줄을 쓴다.
 * 도는 동안(`done` 거짓)은 그 에이전트가 실제로 하는 일이다(D639 — 일반적인 `Thinking…` 은 없다). 결정 순서:
 *  ① 승인 대기 · 노드가 아직 안 떴다(`Starting…` · `Resuming…` · `Preparing the handoff…`) — turnStatus 그대로
 *  ② 팀면 `{역할} is working · 2 of 4`, 지금 하는 일은 `detail`  ③ 마지막 출력이 글이면 `Answering…`
 *  ④ `activity`(lib/cliTranscript.js 의 activityOf — 그 CLI 꼴로 뽑은 가장 최근 줄)가 도는 도구면 `실행 중` + 그 줄, 아니면 그 줄 자체(kind `step`)
 *  ⑤ 보일 줄이 없으면(노드가 떴는데 출력이 아직 없다 · 글 없는 생각 표지만 왔다 · 출력을 내지 않는 어댑터) `Working…`.
 * `stateSeconds` 는 보낸 뒤의 초(`Starting {이름}…` 의 3초 문턱), `seconds` 는 보낸 뒤의 초로 `meta`(`12s`)가 된다 — meta 는 화면이 읽어 주지 않는 자리에 그린다.
 * `spoken` 은 읽어 주는 영역의 글이다 — 흐르는 출력 줄 대신 도는 도구의 호출 줄(`activity.head`)을 읽는다. 끝난 턴(`done`)은 `Worked for 12s`(meta 없음).
 */
export function workLine({ events = [], agentName = '', pendingKind = 'starting', structure = null, roster = [], stateSeconds = 0, seconds = null,
  done = false, activity = null, outcome = '' } = {}) {
  if (done) {
    const interrupted = ['stopped', 'interrupted', 'cancelled'].includes(outcome)
    const failed = outcome && !['completed', 'ok', 'success', 'done'].includes(outcome) && !interrupted
    const duration = seconds != null && Number.isFinite(Number(seconds)) && Number(seconds) >= 0 ? tailSeconds(seconds) : ''
    const text = interrupted ? `Stopped${duration ? ` after ${duration}` : ''}`
      : failed ? `${outcome === 'timeout' ? 'Timed out' : 'Failed'}${duration ? ` after ${duration}` : ''}` : workedText(seconds)
    return { kind: 'done', text, detail: '', meta: '', spoken: text }
  }
  const evs = Array.isArray(events) ? events : []
  const act = isObj(activity) && str(activity.line) ? activity : null
  const status = turnStatus({ events: evs, agentName, seconds: stateSeconds, pendingKind, structure, roster, focus: str(act?.node) })
  const meta = Number.isFinite(Number(seconds)) && Number(seconds) >= 1 ? elapsedText(seconds) : ''
  // 읽어 주는 글에서는 줄 머리표(`●` · `✻` · `·`)를 뺀다 — 낭독기가 기호 이름을 읽지 않게
  const bare = (s) => str(s).replace(/^[^\p{L}\p{N}(]{1,2}\s+/u, '')
  const line = (kind, text, detail = '', spoken = text) => ({ kind, text, detail, meta, spoken: bare(spoken) })
  if (['approval', 'starting', 'resuming', 'handoff'].includes(status.kind)) return line(status.kind, status.text)
  // 팀 — 노드마다 제 출력 글을 쓰므로 글이 흘러도 `Answering…` 이 아니다. 지금 하는 일은 detail 로
  if (status.kind === 'team') {
    const detail = act ? runningCall(act) || (act.running ? `${RUNNING_TEXT} ${bare(act.line)}` : bare(act.line)) : ''
    // 읽어 주는 글에도 고른 활동을 싣는다(교차 검토 4차 — 머리말이 그대로면 활동이 바뀌어도 읽지 않았다). 한 에이전트 턴과 같다: 도는 도구는
    // 출력 줄 대신 호출 머리(`실행 중 Bash(npm test)`)라 도구가 바뀔 때만 바뀌고, 낱말이 잇달아 바뀌면 TurnStatus 가 2초에 한 번으로 묶는다
    const said = act ? runningCall(act) || (act.running ? `${RUNNING_TEXT} ${bare(str(act.head) || act.line)}` : bare(act.line)) : ''
    return line('team', status.text, detail, said ? `${status.text} · ${said}` : status.text)
  }
  const last = evs.findLast((e) => isObj(e) && (e.event === 'node_output' || e.event === 'node_progress'))
  if (last && (last.kind === 'text' || last.kind === 'say') && String(last.text ?? '').trim()) return line('answering', ANSWERING_TEXT)
  if (act?.pending) return line('step', runningCall(act) || 'Waiting for a tool')
  if (act?.running) {
    const title = runningCall(act)
    return title ? line('running', title) : line('running', RUNNING_TEXT, bare(act.line), `${RUNNING_TEXT} ${bare(str(act.head) || act.line)}`)
  }
  if (act) return line('step', runningCall(act) || (act.kind ? bare(act.line) : act.line))
  // 마지막 출력이 도구인데 지금 하는 일이 없다 — activityOf 가 그 호출을 지금 도는 것으로 보지 않았다(끝난 실행 · 루프의 앞 회차가 남긴 호출, 교차 검토 2차).
  // 도는지 모르는 호출에 `실행 중` 을 붙이지 않는다 — 지금 도는 호출이면 activityOf 가 그 호출 줄을 준다
  return line('working', WORKING_TEXT)
}

/* ── 멈춤 · 실패 ──────────────────────────────────────────────── */

export const STOPPED_TEXT = 'Stopped'
export const UNFINISHED_TEXT = 'This turn did not finish'
export const UNVERIFIED_TEXT = 'The answer is unverified'

// 다시 이어 하기(체크포인트에서)가 되는 끝 상태 — 완료한 노드를 건너뛴다. 이름이 `Retry`(같은 질문을 새 턴으로)와 다르다
export const RESUMABLE = ['stopped', 'failed', 'verification_failed', 'usage_limited', 'aborted_budget', 'timeout']

/** 끝난 턴이 완료가 아닐 때의 한 줄 — `{ label, text, quiet }`. quiet 는 빨간 경고가 아닌 평범한 글(Stopped). */
export function failureLine(status) {
  if (status === 'stopped') return { label: '', text: STOPPED_TEXT, quiet: true }
  if (status === 'verification_failed') return { label: '', text: UNVERIFIED_TEXT, quiet: false }
  // 시간 초과 · 호출 상한은 왜 끝났는지가 더 알려 주는 말이라 앞에 둔다
  const label = status === 'timeout' ? 'Timed out' : status === 'aborted_budget' ? 'Call cap reached' : ''
  return { label, text: UNFINISHED_TEXT, quiet: false }
}

/* ── 거절의 할 일 ─────────────────────────────────────────────── */

// 오류 한 줄과 접힌 원문은 공용 `lib/errorText.js` 의 `errorText` 가 낸다(UI1). 여기는 그 줄 아래 붙는 할 일만 갖는다.

/** 서버가 모델 · 강도 때문에 턴을 거절했을 때 한 줄 아래 붙는 할 일 — `cause` 는 lib/chatModel.js 의 `refusalCause`('model' · 'effort' · 'agents').
 *  `modelRow` 는 그 턴의 모델 메뉴 첫 줄의 이름(`Auto` · `Fixed · 모델`)이다 - 고른 모델을 지우는 줄을 화면의 이름 그대로 부른다. 강도 쪽 첫 줄은 그대로 `Default` 다. */
export function refusalHintText(cause, platform = false, modelRow = '') {
  if (cause === 'agents') return 'Open Agent Hub to register an agent or sign in'
  if (cause === 'model') return `Pick ${modelRow || 'Auto'} in the model menu`
  if (cause === 'effort') return platform ? 'Pick Default in the model menu' : 'Choose another effort in the model menu'
  return ''
}

/* ── 답의 꼬리 · Details ─────────────────────────────────────── */

// 설계 턴이 실행체를 고른 이유(D115)와 그 강도가 어디서 왔나(`routing.effort_source`) — Details 팝오버의 글
export const ROUTING_MODE = { pinned: "Del's fixed model (Agent Hub › Providers)", session: 'Same model as earlier in this chat',
  explicit: 'Requested model', adaptive: 'Chosen by score for this turn' }
export const EFFORT_SOURCE = { request: 'Effort you picked', pin: "Del's fixed effort", session: 'Effort kept from this chat',
  default: "Del's default effort", none: 'This model takes no effort setting' }

const EFFORT_NAMES = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Max', minimal: 'Minimal', none: 'None' }

/** 강도 이름의 사람 말 — `xhigh` → `Extra high`. 모르는 이름은 첫 글자만 대문자. 빈 값은 빈 글. */
export function effortName(effort) {
  const e = str(effort).toLowerCase()
  if (!e) return ''
  return EFFORT_NAMES[e] || `${e.charAt(0).toUpperCase()}${e.slice(1)}`
}

/** 꼬리의 시간 — 1초 미만도 `1s`. */
export function tailSeconds(seconds) {
  const n = Number(seconds)
  return Number.isFinite(n) && n >= 0 ? elapsedText(Math.max(1, Math.round(n))) : ''
}

/** `Sonnet 5.5 · High · 12s` — 모르는 조각은 뺀다. */
export function tailText({ model = '', effort = '', seconds = null } = {}) {
  return [str(model), effortName(effort), seconds == null ? '' : tailSeconds(seconds)].filter(Boolean).join(' · ')
}

// 모델 참조 `{id, submodel}` → 사람 이름. 새 매핑 표를 만들지 않는다(모델 사실은 registry/model-catalog.json 하나 — D487): 카탈로그 행의
// `submodel_labels` 가 이름을 주면 그것, 못 맞추면 원래 이름 그대로.
function modelNameOf(ref, models) {
  const id = str(ref?.id)
  const entry = (Array.isArray(models) ? models : []).find((m) => isObj(m) && m.id === id) || null
  const slug = str(ref?.submodel)
  if (slug) return { name: submodelLabel(entry, slug), raw: slug, entry }
  return { name: id, raw: id, entry }
}

/** 모델 한 칸의 사람 말 — 카탈로그 행의 `submodel_labels` 가 이름을 주면 그것, 못 맞추면 원래 이름 그대로(없으면 ''). */
export function modelLabelOf(models, id, submodel) {
  return modelNameOf({ id, submodel }, models).name
}

/** 에이전트 id → 로스터의 이름, 없으면 id 를 낱말로 푼 이름(`my_agent` → `My Agent`). */
export function agentNameOf(roster, id) {
  const key = str(id)
  if (!key) return ''
  return str((Array.isArray(roster) ? roster : []).find((a) => a && a.id === key)?.name) || humanizeId(key)
}

/** 답한 쪽(메시지의 `speaker`) → 답 머리 줄의 이름. 에이전트는 `agentNameOf`, TUI 가 남긴 팀의 답(`team:<id>`)은 `teamName(id)`, 모르면 id 를 낱말로 푼다 —
 *  머리 줄에 id(`team:review-team` · 지운 에이전트의 id)를 그대로 보이지 않는다. 옛 저장본 이름의 HTML 엔티티는 푼다(`displayName`). */
export function speakerName(id, roster, teamName = () => '') {
  const key = str(id)
  if (!key.startsWith('team:')) return displayName(agentNameOf(roster, key))
  const team = key.slice('team:'.length)
  return displayName(str(teamName(team)) || humanizeId(team) || 'Team')
}

/** 도구 id 목록 → 사람 말(`mcp__x__web_search` → `Web search`). */
export function toolLabels(list) {
  return (Array.isArray(list) ? list : []).map((t) => str(t)).filter(Boolean).map((t) => keyLabel(t.split('__').pop()) || t)
}

/**
 * 이 턴이 도는 모델과 강도 — 설계 턴은 `routing`(서버가 고른 실행체)이, 로스터 에이전트의 턴은 끝난 기록의 마지막 호출이 말한다.
 * 반환 `{ name, raw, effort: {text, alias}, single }` — `single` 이 거짓이면 노드가 여럿(모델이 갈린다)이라 꼬리가 모델을 말하지 않는다.
 */
export function turnModelInfo({ routing = null, detail = null, models = [] } = {}) {
  const empty = { name: '', raw: '', effort: { text: '', alias: '' }, single: true }
  const sel = isObj(routing?.selected) ? routing.selected : null
  if (sel && isObj(sel.model)) {
    const { name, raw } = modelNameOf(sel.model, models)
    return { name, raw, effort: effortShown(sel, routing.effort), single: true }
  }
  const execs = (Array.isArray(detail?.node_executions) ? detail.node_executions : []).filter((x) => isObj(x) && x.model)
  if (!execs.length) return empty
  if (new Set(execs.map((x) => baseId(x.node))).size > 1) return { ...empty, single: false }
  const last = execs[execs.length - 1]
  let ref = isObj(last.model_ref) ? last.model_ref : null
  if (!ref) {
    // 옛 기록 — `model_resolution` 의 `모델id:서브모델` 에서 서브모델을 읽는다
    const label = str(detail?.model_resolution?.[last.node] || detail?.model_resolution?.[baseId(last.node)])
    const at = label.indexOf(':')
    ref = { id: str(last.model), ...(at > 0 ? { submodel: label.slice(at + 1) } : {}) }
  }
  const { name, raw, entry } = modelNameOf(ref, models)
  return { name, raw, effort: effortShown(entry, last.effort), single: true }
}

const NOTE_MAX = 280

/** 끝내 완료하지 못한 턴에서 실패한 호출의 서버 원문 해설 — Details 안에서만 보인다. 가장 최근 셋, 한 건은 280자까지. */
export function failureNotes(detail, nodes = [], roster = []) {
  if (!detail || !detail.status || detail.status === 'completed') return []
  const out = []
  for (const x of Array.isArray(detail.node_executions) ? detail.node_executions : []) {
    if (!isObj(x) || !x.status || x.status === 'ok' || x.status === 'skipped') continue
    const text = squash(x.error || x.parse_error || '')
    if (text) out.push({ who: stepTitle(x.node, nodes, roster), text: clip(text, NOTE_MAX) })
  }
  return out.slice(-3)
}

/**
 * 답의 꼬리 한 줄(`tail`)과 `Details` 팝오버의 칸(`facts`) — 머리에서 걷은 것(고른 까닭 · 모델 · 호출 수와 토큰)이 여기로 온다.
 * facts: { mode, modeText, modeNote, effort, effortText, model, modelRaw, totals, notes[] } — 모르는 칸은 빈 값이고 화면이 그리지 않는다.
 * `effort` 는 이 턴의 강도 이름 그대로(`low` · `max` — 별칭이면 실제로 도는 단계)이고, 꼬리의 `High` 같은 사람 말은 `tail` 에만 있다.
 * `withModel` 이 거짓이면(Del 의 턴 — Chat 은 Del 의 실행체를 보이지 않는다, D585) 모델 · 강도 · 고른 까닭이 꼬리에도 Details 에도 없고 합계 · 실패 해설만 남는다.
 */
export function turnFacts({ routing = null, detail = null, models = [], nodes = [], roster = [], withModel = true } = {}) {
  const info = withModel ? turnModelInfo({ routing, detail, models }) : { name: '', raw: '', effort: { text: '', alias: '' }, single: true }
  const mode = withModel ? str(routing?.mode) : ''
  const effort = info.effort.text
  const source = effort ? EFFORT_SOURCE[routing?.effort_source] || '' : ''
  const alias = effort && info.effort.alias ? `${info.effort.alias} runs as ${effort}` : ''
  const totals = isObj(detail?.totals) ? detail.totals : null
  const tokens = totals ? tokenText(totals.tokens?.total, unknownCalls(totals)) : null
  const facts = {
    mode,
    modeText: mode ? ROUTING_MODE[mode] || mode : '',
    modeNote: mode ? str(routing?.note || routing?.why) : '',
    effort,
    effortText: [source, alias].filter(Boolean).join(' · '),
    model: info.single ? info.name : '',
    modelRaw: info.single ? info.raw : '',
    totals: totals ? `${totals.calls} calls · ${totals.seconds}s${tokens ? ` · ${tokens}` : ''}` : '',
    notes: failureNotes(detail, nodes, roster),
  }
  const tail = tailText({ model: info.single ? info.name : '', effort: info.single ? effort : '', seconds: totals?.seconds ?? null })
  const hasDetails = !!(facts.mode || facts.effortText || facts.model || facts.totals || facts.notes.length)
  return { tail, facts, hasDetails }
}

/* ── 노드 출력 — JSON 을 키 · 값 목록으로 ─────────────────────── */

export const LONG_VALUE = 160      // 이 길이를 넘는 문자열 값은 말줄임 + 펼침
const MAX_LEVELS = 2               // 들여쓰기는 한 단계까지 — 더 깊은 값은 접힌 원문

/** `failed_items` · `failedItems` → `Failed items`. */
export function keyLabel(key) {
  const words = squash(String(key ?? '').replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_\-.]+/g, ' '))
  return words ? `${words.charAt(0).toUpperCase()}${words.slice(1).toLowerCase()}` : ''
}

/** 통째로 JSON 객체인 글이면 그 객체(```json 울타리는 벗긴다), 아니면 null — 잘린 미리보기 · 산문은 null. */
export function parseJsonObject(text) {
  if (typeof text !== 'string') return null
  let t = text.trim()
  const fenced = /^```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```$/i.exec(t)
  if (fenced) t = fenced[1].trim()
  if (!(t.startsWith('{') && t.endsWith('}'))) return null
  try {
    const v = JSON.parse(t)
    return isObj(v) ? v : null
  } catch { return null }
}

const primitive = (v) => v == null || ['string', 'number', 'boolean'].includes(typeof v)
const raw = (v) => ({ kind: 'raw', text: JSON.stringify(v, null, 2) })

function cellOf(v, level) {
  if (v == null) return { kind: 'text', text: 'None' }
  if (typeof v === 'boolean') return { kind: 'text', text: v ? 'Yes' : 'No' }
  if (typeof v === 'number') return { kind: 'text', text: String(v) }
  if (typeof v === 'string') return { kind: 'text', text: v, long: v.length > LONG_VALUE || v.split('\n').length > 3 }
  if (Array.isArray(v)) {
    if (!v.length) return { kind: 'text', text: 'None' }
    if (v.every(primitive)) return { kind: 'list', items: v.map((p) => cellOf(p, level)) }
    if (level + 1 >= MAX_LEVELS) return raw(v)
    return { kind: 'list', items: v.map((item) => (isObj(item) ? { kind: 'rows', rows: rowsOf(item, level + 1) } : cellOf(item, level + 1))) }
  }
  if (isObj(v)) {
    if (!Object.keys(v).length) return { kind: 'text', text: 'None' }
    if (level + 1 >= MAX_LEVELS) return raw(v)
    return { kind: 'rows', rows: rowsOf(v, level + 1) }
  }
  return { kind: 'text', text: String(v) }
}

function rowsOf(obj, level) {
  return Object.entries(obj).map(([key, value]) => ({ label: keyLabel(key) || key, cell: cellOf(value, level) }))
}

/** JSON 객체 → 화면이 그릴 키 · 값 행 — `[{ label, cell }]`, cell 은 text · list · rows · raw. 중첩은 한 단계까지, 더 깊으면 그 값만 접힌 원문(raw). */
export function outputRows(value) {
  return isObj(value) ? rowsOf(value, 0) : []
}
