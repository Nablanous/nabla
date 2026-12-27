// Inbox 의 `Agents waiting for you`(TB4, D617)의 순수 판정 - React 를 부르지 않는다(node 로 직접 읽는다: tests/surface/test_agents_waiting_logic.py).
// 재료는 공용 활동 저장소 하나다 - 도는 run 의 기다리는 노드(`waitingRuns`, 질문은 서버의 `asks` 칸)와 승인 대기열(`approvals`, 권한 요청).
// 사람 노드의 질문 · 엣지 게이트의 검토는 기존 승인 라우트(`approveNode` · `rejectNode`, 그 질문의 `ask_id`)로 답하고, 권한 요청은 그 카드(`PermissionCard`)의
// Allow · Deny 다. 셈은 레일의 Needs you(`railStatus.needsYou`)와 같은 규칙이다 - 권한 요청은 대기열이 정본이라 기다리는 노드 쪽에서는 빼고 한 번만 센다.
// 엔진 줄(D651 3단계 - 설계 §4.8)은 Nabla 가 만든 채팅 엔진 스레드(위임 Task · 터미널 대화)에서 사람의 답을 기다리는 요청이다(`GET /api/engine/requests` 의 줄 그대로를
// `engineRequestRows` 가 읽는다). 승인류(`answer: approve`)는 카드에서 Allow once · Deny 로 답하고(`POST /api/engine/threads/{thread}/requests/{request}`), 글 답이
// 필요한 것과 엔진 화면에서만 답하는 것(`none`)은 `Open in Chat` 만 낸다. 레일의 Needs you 는 엔진 줄을 `N chat requests to answer` 한 줄로 센다.

/** 기다림 한 줄의 종류 - `question`(사람 노드가 청한 답) · `review`(엣지 게이트의 인계 검토) · `escalation`(반복 검증 실패 개입) · `permission`(에이전트의 행동 허락) · `waiting`(질문을 아직 못 읽음) */
export const WAITING_KIND_WORD = { question: 'Question', review: 'Review', escalation: 'Escalation', permission: 'Permission', waiting: 'Waiting' }

const str = (v) => (typeof v === 'string' ? v.trim() : '')
const obj = (v) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {})
const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)
// 엔진 id 의 꼴 - 서버 `chat_engine._THREAD_RE` · `_RUN_RE` 와 같다(요청 id 는 `:` · `%` 를 품을 수 있어 경로에 실을 때 부호화한다)
const THREAD_ID = /^[A-Za-z0-9][A-Za-z0-9_.:%-]{0,152}$/
const REQUEST_ID = /^[A-Za-z0-9][A-Za-z0-9_.:%-]{0,511}$/
const ENGINE_ANSWERS = ['approve', 'questions', 'none']

/** 엔진 요청의 종류(엔진의 낱말 그대로 - 계약 6a) → 카드의 낱말. 모르는 종류는 `Request` */
export const ENGINE_KIND_WORD = {
  command: 'Command', 'file-read': 'File read', 'file-change': 'File change', 'mcp-elicitation': 'Tool input', permission: 'Permission',
  user_input: 'Question', dynamic_tool_call: 'Tool call', auth_refresh: 'Sign-in',
}
export const engineKindWord = (kind) => own(ENGINE_KIND_WORD, kind) || 'Request'

// 같은 요청이 Chat 에 서는 카드(`runtime/apps/web/src/nabla/NablaApprovalCard.tsx`)와 같은 물음이다(D845)
const ENGINE_ASK = { command: 'Run this?', 'file-change': 'Edit files?', 'file-read': 'Read files?', permission: 'Use this app?', 'mcp-elicitation': 'Use this app?' }
const WEB_ADDRESS = /^https?:\/\/\S+$/i

/** 엔진 줄 카드의 제목과 본문. Nabla 자신의 도구는 요청 글의 첫 줄이 곧 하려는 일이라 그 줄이 제목이 된다. */
export function engineAsk({ answer, kind, title, detail, appName }) {
  if (answer !== 'approve') return { title: title || engineKindWord(kind), detail }
  const [action, ...rest] = appName === 'Nabla' ? detail.split('\n') : []
  if (action) return { title: `${action}?`, detail: rest.join('\n') }
  if (appName) return { title: `Use ${appName}?`, detail }
  if (kind === 'command' && WEB_ADDRESS.test(detail.split('\n')[0])) return { title: 'Open this page?', detail }
  return { title: own(ENGINE_ASK, kind) || title || engineKindWord(kind), detail }
}

/**
 * `GET /api/engine/requests` 의 `requests` 줄들 → 엔진 줄들(`kind: 'engine'`, 열쇠 `engine:<스레드>:<요청>`). 스레드 · 요청 id 가 엔진 id 꼴이 아니거나 같은 열쇠가 또 오면
 * 버린다. 엔진의 run id 는 Nabla 의 run 이 아니라 `run_id` 에 싣지 않는다(`Open run` · 보드 ref 가 서지 않는다). Task 의 스레드는 `task_id` 가 그 Task 다(`Open in Tasks`).
 * 요청 글(`detail` - 명령 줄 · 파일 경로 · 질문 글)은 서버가 비밀 꼴을 가린 화면용 글이다 - 저장하지 않는다.
 */
export function engineRequestRows(rows) {
  const out = []
  const seen = new Set()
  for (const raw of Array.isArray(rows) ? rows : []) {
    const r = obj(raw)
    if (typeof r.threadId !== 'string' || !THREAD_ID.test(r.threadId) || typeof r.requestId !== 'string' || !REQUEST_ID.test(r.requestId)) continue
    const key = `engine:${r.threadId}:${r.requestId}`
    if (seen.has(key)) continue
    seen.add(key)
    const caller = obj(r.caller)
    const callerKind = own(CALLER_WORD, caller.kind) ? caller.kind : null
    out.push({
      key, kind: 'engine', run_id: null, node: null, name: str(obj(r.agent).name) || 'Agent',
      task_id: callerKind === 'task' && str(caller.key) ? str(caller.key) : null, chat_session_id: null,
      engine: { threadId: r.threadId, requestId: r.requestId, kind: str(r.kind), title: str(r.title), appName: str(r.appName), detail: typeof r.detail === 'string' ? r.detail : '',
        answer: ENGINE_ANSWERS.includes(r.answer) ? r.answer : 'none', undelivered: r.status === 'undelivered', questions: Array.isArray(r.questions) ? r.questions : [],
        caller: { kind: callerKind, label: str(caller.label) } },
    })
  }
  return out
}

/** 사람의 답을 기다리는 엔진 요청의 수 - 레일의 Needs you 가 센다 */
export const engineRequestCount = (rows) => engineRequestRows(rows).length

const CALLER_WORD = { task: 'Task', tui: 'Terminal chat', routine: 'Routine' }

/** 엔진 줄 카드의 둘째 줄 - 어디서 온 요청인가(`Task · <제목>` · `Terminal chat · <제목>` · `Routine · <이름>`). 이름이 머리말과 같으면 한 번만 말한다 */
export function engineCallerLine(engine) {
  const caller = obj(obj(engine).caller)
  const head = own(CALLER_WORD, caller.kind) || 'Chat'
  const label = str(caller.label)
  return label && label.toLowerCase() !== head.toLowerCase() ? `${head} · ${label}` : head
}

// 추천은 프로토콜에 칸이 없고 답의 글 끝에 붙어 온다(클로드 코드의 질문 도구가 그렇게 적게 한다)
const RECOMMENDED = /\s*\((?:recommended|추천|권장)\)$/i

export const engineChoices = (question) => question.options
  .map(({ value, label, description }) => ({ value, label: label.replace(RECOMMENDED, ''), recommended: RECOMMENDED.test(label), note: description === label ? '' : description }))
  .sort((a, b) => b.recommended - a.recommended)

export const engineAnsweredText = (questions, answers) => `Answered: ${questions
  .flatMap((question) => engineChoices(question).filter(({ value }) => [answers[question.id]].flat().includes(value)).map(({ label }) => label)).join(', ')}`

const DONE_TEXT = {
  accept: 'Allowed. The agent goes on.',
  decline: 'Denied. The agent decides what to do next.',
  gone: 'This was already answered.',
}

/** 답한 뒤 카드가 사라지기 전의 한 줄 - `accept` · `decline` · `gone`(엔진 화면에서 먼저 답했다 - 늦은 답의 409) */
export const engineDoneText = (done) => own(DONE_TEXT, done) || ''

/** 그 기다림이 든 일의 보드 ref - 보드가 run 을 품은 일(위임 Task · 대화 · 재개 사슬)로 푼다(`task_board.resolve_ref`). 위임 Task 는 Task id 가 곧 그 일이다 */
export function boardRef(row) {
  if (row?.task_id) return row.task_id
  const rid = row?.run_id || row?.cli_run_id
  return rid ? `run-${rid}` : null
}

/** `{ waitingRuns, approvals, engineRequests }` -> 화면의 줄들. 질문 · 검토가 먼저(질문을 읽은 것), 그 뒤 권한 요청, 엔진 줄(`engineRequests` 는 서버 줄 그대로 -
 *  `engineRequestRows`), 끝에 질문을 아직 못 읽은 기다림. 같은 줄의 열쇠는 `key` */
export function waitingRows({ waitingRuns, approvals, engineRequests } = {}) {
  const pending = (Array.isArray(approvals) ? approvals : []).filter((a) => a && a.id)
  const asked = []
  const unread = []
  for (const w of Array.isArray(waitingRuns) ? waitingRuns : []) {
    if (!w || !w.run_id || !w.node) continue
    // 권한 요청은 대기열의 줄이 정본이다 - 같은 run · 노드의 대기열 줄이 있으면 여기서 세지 않는다(레일 Needs you 와 같다)
    if (w.reason === 'awaiting_permission' || pending.some((a) => (a.run_id || a.cli_run_id) === w.run_id && a.node === w.node)) continue
    const base = { run_id: w.run_id, node: w.node, name: w.name || 'Agent', task_id: w.task_id || null, chat_session_id: w.chat_session_id || null }
    if (w.ask && w.ask.ask_id) {
      const kind = w.ask.kind === 'escalation' ? 'escalation' : w.ask.kind === 'review' ? 'review' : 'question'
      asked.push({ ...base, key: `ask:${w.run_id}:${w.node}:${w.ask.ask_id}`, kind, ask: w.ask })
    }
    else unread.push({ ...base, key: `wait:${w.run_id}:${w.node}`, kind: 'waiting', ask: null })
  }
  const permissions = pending.map((a) => ({ key: `perm:${a.id}`, kind: 'permission', run_id: a.run_id || a.cli_run_id || null, node: a.node || null,
    name: a.agent || 'Agent', task_id: null, chat_session_id: null, approval: a }))
  return [...asked, ...permissions, ...engineRequestRows(engineRequests), ...unread]
}

/** Inbox 의 수(엔진 사이드바의 Inbox 줄 · D660)에 더하는 수(PRD §13 Q4 권고) - 사람을 기다리는 에이전트의 줄 수. */
export const waitingCount = (input) => waitingRows(input).length

/** 카드의 제목 - 역할 이름이 있으면 그것, 없으면 노드 id 를 사람 말로 */
export function askTitle(row, humanize = (s) => s) {
  return row?.ask?.role || (row?.node ? humanize(row.node) : 'Agent')
}

/** 에스컬레이션 카드의 한 줄 요약 - 연속 실패 횟수와 총 시도 횟수 */
export function escalationSummaryLine(escalation) {
  const esc = obj(escalation)
  const failed = Number.isInteger(esc.consecutive_failures) && esc.consecutive_failures > 0 ? esc.consecutive_failures : 0
  const attempts = Number.isInteger(esc.attempts) && esc.attempts > 0 ? esc.attempts : failed
  const head = failed > 0 ? `Failed ${failed} ${failed === 1 ? 'time' : 'times'} in a row` : 'Repeated check failures'
  return attempts > failed ? `${head} · ${attempts} attempts` : head
}

const ESCALATION_DONE_TEXT = {
  resume: 'Resumed. The run continues.',
  redirect: 'Direction sent. The run continues.',
  stop: 'Stopped. The run is closing.',
}

/** 에스컬레이션 결정을 보낸 뒤 카드가 사라지기 전의 한 줄 */
export const escalationDoneText = (action) => own(ESCALATION_DONE_TEXT, action) || ''
