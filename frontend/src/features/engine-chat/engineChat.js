// 채팅 엔진(D648)을 Chat 탭의 네이티브 런타임으로 띄우는 판정 - 순수 모듈이다(React · DOM · api.js 를 부르지 않는다). 상태 응답에서 고르는 화면(`runtimeView`),
// 시작 유예와 관리 모드의 시작 중, 조용한 다시 묻기, Chat 에 맡기는 부탁의 꼴과 런타임이 청한 Nabla 자리(`readOpenMessage`)를 여기서 가르고,
// 읽기 저장소와 훅은 engineStatus.js, 화면은 features/chat/RuntimeChat.jsx 다. 둘 사이의 계약은 `runtime/docs/nabla/interface.md`(5절 · 6절 「Native host API」)다.
//
// Chat 탭은 늘 Nabla 의 React 트리 안의 런타임이다(D685 Milestone 3) - 틀(iframe) · 창 사이의 글(postMessage) · 따로 띄우는 준비 안내는 없다.
// 데스크톱 앱 · 내장 런타임(D659 · D685 M2.5)은 백엔드가 엔진을 감독하고 상태의 `managed` 칸이 그 감독의 상태다 - 화면은 그것을 따른다.

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)

/** 상태 응답이 엔진이 구성됐다고 말하는가 - 꼴이 틀린 답(빈 목록 · 글)은 구성되지 않은 것이다 */
export const isConfigured = (status) => isObj(status) && status.configured === true

/** 구성되지 않은 까닭 - 서버가 `problems`(글 목록, 계약 밖의 덧붙인 칸)로 실어 보낸 것 가운데 글만, 앞에서 다섯까지. 없으면 빈 목록 */
export function setupProblems(status) {
  const list = isObj(status) && Array.isArray(status.problems) ? status.problems : []
  return list.filter((p) => typeof p === 'string' && p.trim()).map((p) => p.trim()).slice(0, 5)
}

// 로스터 id 의 꼴 - 서버 `roster._ID_RE` 와 같다(엔진의 instance 는 `nabla-<id>` 다)
const AGENT_ID = /^[a-z][a-z0-9_-]{0,31}$/
// 팀 줄의 id 꼴 - 서버 `chat_engine_leads.TEAM_AGENT_RE` 와 같다(엔진의 instance 는 `nabla-squad--<토큰>` 다)
const TEAM_AGENT_ID = /^squad--[A-Za-z0-9_-]{1,48}$/
// 저장된 팀의 id(워크플로도 팀다) - 서버 `storage._SID_RE` 와 같다
const TEAM_ID = /^[A-Za-z0-9가-힣_.-]{1,80}$/
// 실행의 id - 서버의 `storage.valid_run_id` 와 같은 꼴이다
const RUN_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/
const ROUTINE_ID = /^[a-z][a-z0-9_-]{0,63}$/
const isListedAgentId = (value) => typeof value === 'string' && (AGENT_ID.test(value) || TEAM_AGENT_ID.test(value))
/** Chat 탭에 맡긴 부탁(에이전트 · 스레드 · 보기 열기)이 낡은 것으로 보는 나이 - 런타임이 그동안 뜨지 않았으면 나중에 갑자기 그것을 열지 않는다 */
export const OPEN_AGENT_TTL_MS = 120_000
const fresh = (at, now) => Number.isFinite(at) && now - at <= OPEN_AGENT_TTL_MS && at - now <= OPEN_AGENT_TTL_MS

// 엔진 스레드 id 의 꼴 - 서버 `chat_engine._THREAD_RE` 와 같다. Nabla 가 지은 스레드는 UUID 다
const THREAD_ID = /^[A-Za-z0-9][A-Za-z0-9_.:%-]{0,152}$/

/** 엔진 스레드 id 의 꼴인가 - Open in Chat 이 이 꼴의 id 만 맡는다 */
export const isThreadId = (value) => typeof value === 'string' && THREAD_ID.test(value)

/**
 * 팀 상세의 `Chat`(Chat 에서 그 팀의 리더와 대화한다) - `{shown, open, agentId, reason}`. 단추는 엔진이 구성된 판에만 서고(`shown`), 엔진 목록(`GET /api/engine/agents`)에
 * 그 팀의 줄(`kind: 'team'` · `teamId`)이 Chat 에 있을 때만 열린다. 아니면 짧은 까닭이다 - 줄의 거절 문장, 줄이 없으면 그 말.
 */
export function teamChatEntry(status, list, teamId) {
  const hidden = { shown: false, open: false, agentId: null, reason: '' }
  if (!isObj(status) || status.phase !== 'ready' || !isConfigured(status.status)) return hidden
  const shown = { ...hidden, shown: true }
  if (list?.phase === 'failed') return { ...shown, reason: "Couldn't check this team in Chat" }
  const row = (Array.isArray(list?.agents) ? list.agents : []).find((a) => isObj(a) && a.kind === 'team' && a.teamId === teamId)
  if (!row || !isListedAgentId(row.agentId)) return list?.phase === 'ready' ? { ...shown, reason: "Chat can't open this team yet" } : shown
  const inChat = isObj(row.eligibility) && typeof row.eligibility.inChat === 'boolean' ? row.eligibility.inChat : row.enabled === true && !isObj(row.refusal)
  if (inChat) return { ...shown, open: true, agentId: row.agentId }
  const said = isObj(row.refusal) && typeof row.refusal.message === 'string' ? row.refusal.message.trim() : ''
  return { ...shown, agentId: row.agentId, reason: said || "Chat can't run this team" }
}

// ── Inbox · Tasks 의 런타임 보기(D660 4 - 계약 6절 「Inbox and Tasks」) ───────────────────────────────────────────────

/** 런타임의 보기 둘 - 닫힌 목록이다. 탭 id 와 같다(App.jsx 의 `TABS_CHAT_VIEWS`) */
export const CHAT_VIEWS = Object.freeze(['inbox', 'tasks'])
export const isChatView = (value) => CHAT_VIEWS.includes(value)

/** 런타임 사이드바의 Inbox 수 상한 - 줄은 100 부터 `99+` 다 */
export const MAX_VIEW_COUNT = 9999

/** 런타임에 알리는 수 - 0 ~ 9999 의 정수로 자른다(셀 수 없는 값은 0) */
export function viewCount(value) {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return 0
  return Math.min(Math.floor(n), MAX_VIEW_COUNT)
}

/** 호스트의 `badges` - `inbox` 는 Inbox 에서 사람의 답을 기다리는 것의 수, `unread` 는 읽지 않은 소식이 있는가, `live` 는 도는 Task 가 있는가(참일 때만 참)
 * @param {{ inbox?: number, unread?: boolean, live?: boolean }} [badges]
 */
export const viewsBadges = ({ inbox, unread, live } = {}) => ({ inbox: { count: viewCount(inbox), unread: unread === true }, tasks: { live: live === true } })

const BUILD_PROVIDER_ID = /^[a-z][a-z0-9_-]{0,31}$/
const PROMPT_DRAFT_CONTROL_CHARACTER = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/u   // eslint-disable-line no-control-regex
/** 새 대화의 작성창에 채우는 글의 상한 - runtime/apps/web/src/nabla/openBuildDraft.ts 와 같다. 넘거나 제어 문자가 있으면 초안이 통째로 거절된다. Routine 의 보고 하나(16,000자)를 인용할 만큼이다 */
export const MAX_PROMPT_DRAFT_LENGTH = 20_000
const MAX_FOLDER_LENGTH = 1024
const cleanDraftLine = (value, max) => {
  if (typeof value !== 'string') return ''
  const text = value.trim()
  return text.length > 0 && text.length <= max && !CONTROL_CHARACTER.test(text) ? text : ''
}
const cleanPromptDraftText = (value) => {
  if (typeof value !== 'string') return ''
  const text = value.replace(/\r\n?/g, '\n').trim()
  return text.length > 0 && text.length <= MAX_PROMPT_DRAFT_LENGTH && !PROMPT_DRAFT_CONTROL_CHARACTER.test(text) ? text : ''
}

// 엔진 환경 id 의 꼴 - 런타임의 `openEnvironment`(runtime/apps/web/src/nabla/native/runtime.ts)가 받는 것과 같다: 다듬은 글 1~256자, 제어 문자 없음
const MAX_ENVIRONMENT_ID_LENGTH = 256
const MAX_ENVIRONMENT_LABEL_LENGTH = 200

/** 엔진 환경 id 의 꼴인가 - Nabla Connect 가 돌려준 `environment_id` 만 Chat 에 맡긴다 */
export const isEnvironmentId = (value) =>
  typeof value === 'string' && value.length > 0 && value.length <= MAX_ENVIRONMENT_ID_LENGTH && value === value.trim() && !CONTROL_CHARACTER.test(value)

/**
 * Chat 칸에 걸린 부탁 하나(openRequest.js) → 런타임에 맡길 일 `{kind: 'agent', agentId, environmentId?} | {kind: 'thread', threadId} | {kind: 'view', view} | {kind: 'build-agent', provider, providerLabel, model}
 * | {kind: 'environment', environmentId, label?, threadId?}`, 아니면 null. 부탁이 `OPEN_AGENT_TTL_MS` 보다 낡았거나 id 가 그 꼴이 아니면 맡기지 않는다. 꼴 `{agentId}` 의 옛 부탁은 에이전트 부탁이다.
 * PC 열기(`environment`, D684)만은 낡아도, id 가 그 꼴이 아니어도 맡긴다 - 버리면 Chat 이 이 PC 의 최근 프로젝트를 보인 채 남아 첫 메시지가 엉뚱한 PC 로 간다.
 * 꼴이 아닌 id 는 빈 id 로 맡기고, 런타임은 그 부탁에 「열 PC 를 알 수 없다」 화면(작성창 없음)을 보인다. 그 PC 의 대화(`threadId`)가 스레드 id 꼴이 아니면 그 PC 만 연다.
 * 다른 컴퓨터의 에이전트(D886)는 그 컴퓨터를 모르면 맡기지 않는다 - 같은 id 의 에이전트를 이 PC 에서 열지 않는다.
 */
export function openRequestAction(request, now = Date.now()) {
  if (!isObj(request)) return null
  if (request.kind === 'environment') {
    if (!Number.isFinite(request.at)) return null
    if (!isEnvironmentId(request.environmentId)) return { kind: 'environment', environmentId: '' }
    const label = cleanDraftLine(request.label, MAX_ENVIRONMENT_LABEL_LENGTH)
    return {
      kind: 'environment', environmentId: request.environmentId,
      ...(label ? { label } : {}), ...(isThreadId(request.threadId) ? { threadId: request.threadId } : {}),
    }
  }
  if (!fresh(request.at, now)) return null
  if (request.kind === 'thread') return isThreadId(request.threadId) ? { kind: 'thread', threadId: request.threadId } : null
  if (request.kind === 'bot-chat') {
    const sid = typeof request.sessionId === 'string' ? request.sessionId.trim() : ''
    return /^[A-Za-z0-9][A-Za-z0-9_-]{2,80}$/.test(sid) ? { kind: 'bot-chat', sessionId: sid } : null
  }
  if (request.kind === 'view') return isChatView(request.view) ? { kind: 'view', view: request.view } : null
  if (request.kind === 'build-agent') {
    const provider = cleanDraftLine(request.provider, 32).toLowerCase()
    const model = cleanDraftLine(request.model, 128)
    if (!BUILD_PROVIDER_ID.test(provider) || !model) return null
    const providerLabel = cleanDraftLine(request.providerLabel, 64) || provider
    return { kind: 'build-agent', provider, providerLabel, model }
  }
  if (request.kind === 'prompt-draft') {
    const prompt = cleanPromptDraftText(request.prompt)
    if (!prompt) return null
    const rawKind = cleanDraftLine(request.draftKind, 32).toLowerCase()
    const draftKind = BUILD_PROVIDER_ID.test(rawKind) ? rawKind : ''
    const folder = cleanDraftLine(request.folder, MAX_FOLDER_LENGTH)
    return { kind: 'prompt-draft', prompt, ...(draftKind ? { draftKind } : {}), ...(folder ? { folder } : {}) }
  }
  if (!isListedAgentId(request.agentId)) return null
  if (request.environmentId === undefined) return { kind: 'agent', agentId: request.agentId }
  return isEnvironmentId(request.environmentId) ? { kind: 'agent', agentId: request.agentId, environmentId: request.environmentId } : null
}

// ── 런타임이 청하는 Nabla 자리(`openPlace`, D670 - 계약 6절 「Open a Nabla place」) ─────────────────────────────────────
// 런타임 → 셸의 하나뿐인 청이다. 닫힌 목록의 자리 하나를 보이라는 것뿐이고, 셸은 그 청 때문에 아무것도 쓰거나 돌리거나 승인하지 않는다 - 그 자리를 열 뿐이다.
// 꼴은 런타임의 `readNablaOpenMessage`(runtime/apps/web/src/nabla/nablaOpen.ts)와 똑같이 읽는다: `type` · `place` · 그 자리의 칸 하나 밖의 열쇠, 다른 자리의 칸,
// 목록 밖의 값은 통째로 버린다. 절 목록은 셸 자신의 `openSettings` 목록(components/settings/sections.js)이다.

/** 자리 목록과 자리마다의 칸 하나(usage 는 없다). 실행 하나는 대화에서 시작한 스웜의 지도를, Routine 하나는 대화의 말을 보낸 Routine 을 여는 길이다(D808 · D823) */
export const OPEN_PLACES = Object.freeze({
  settings: 'section',
  agents: 'agentId',
  teams: 'teamId',
  usage: null,
  routines: 'routineId',
  runs: 'runId',
  studio: 'teamId',
  workspace: 'action',
})
/** workspace 의 `action` - 닫힌 목록이다 */
export const WORKSPACE_ACTIONS = Object.freeze(['create-project'])
/** `create-project` 와만 오는 `source` - 작성창의 Sources 줄(D697), 닫힌 목록이다. Create project 창의 길 id 와 같다(lib/projects.js 의 SOURCES) */
export const PROJECT_SOURCES = Object.freeze(['new', 'local', 'url', 'github'])

const plainObject = (v) => isObj(v) && (Object.getPrototypeOf(v) === Object.prototype || Object.getPrototypeOf(v) === null)

// 런타임의 `readNablaProjectCreated` · `readNablaOpenMessage` 가 받는 꼴 - 어긋나면 런타임이 통째로 버리므로 같은 규칙으로 싣는다
const ABSOLUTE_FOLDER = /^(?:\/|[A-Za-z]:[\\/])/
const CONTROL_CHARACTER = /[\u0000-\u001f\u007f]/u   // eslint-disable-line no-control-regex
const isLocalFolder = (value) => typeof value === 'string' && value.length <= 4096 && ABSOLUTE_FOLDER.test(value) && !CONTROL_CHARACTER.test(value)
const isValidProjectRequestId = (value) =>
  typeof value === 'string' && value.length > 0 && value.length <= 128 && value === value.trim() && !CONTROL_CHARACTER.test(value)

/**
 * 런타임이 청한 `{type: 'nabla:open', place, ...}` → `{place, section?, providers?, agentId?, signIn?, environmentId?, update?, teamId?, routineId?, runId?, action?, source?, requestId?}`(그 자리의 칸은 있을 때만), 아니면 null(통째로 버린다).
 * `signIn` 과 `update` 는 `agentId` 와 함께일 때만, 둘 가운데 하나만 받는다 - Chat 에서 `Sign in` · `Update` 를 누른 것이라 그 에이전트의 로그인 카드 · 갱신 칸까지 연다.
 * `environmentId` 는 `signIn` 과 함께일 때만 받는다(D883) - 대화가 도는 본인의 다른 컴퓨터이고, `agentId` 는 그 컴퓨터의 것이다. 여는 것은 Providers 의 그 계정까지이고 로그인은 사람이 거기서 시작한다.
 * `source` 와 `requestId` 는 workspace 의 `action: 'create-project'` 와 함께일 때만 받는다(D697 - 그 길로 Create project 창을 열고 같은 id 로 답한다).
 * `sections` 는 셸의 절 id 목록이다.
 */
export function readOpenMessage(data, sections) {
  if (!plainObject(data) || data.type !== 'nabla:open' || typeof data.place !== 'string') return null
  // 고정판 런타임의 팀 · Studio 이동도 같은 허용 목록과 id 검사를 거친다. 두 칸이 함께 오면 거절한다.
  const place = data.place === 'squads' ? 'teams' : data.place
  if (!Object.prototype.hasOwnProperty.call(OPEN_PLACES, place)) return null
  if (place === 'agents' && Object.hasOwn(data, 'providers')) {
    return data.providers === true && Object.keys(data).length === 3 ? { place, providers: true } : null
  }
  const field = OPEN_PLACES[place]
  const input = field === 'teamId' && Object.hasOwn(data, 'squadId') ? 'squadId' : field
  const keys = Object.keys(data)
  const isCreateProject = data.place === 'workspace' && data.action === 'create-project'
  const asks = place === 'agents' && Object.hasOwn(data, 'agentId') ? ['signIn', 'update'].filter((k) => Object.hasOwn(data, k)) : []
  const away = asks.includes('signIn') && Object.hasOwn(data, 'environmentId')
  const withSource = isCreateProject && Object.prototype.hasOwnProperty.call(data, 'source')
  const withRequestId = isCreateProject && Object.prototype.hasOwnProperty.call(data, 'requestId')
  if (keys.some((k) => k !== 'type' && k !== 'place' && k !== input && !asks.includes(k) && !(away && k === 'environmentId') && !(withSource && k === 'source') && !(withRequestId && k === 'requestId'))) return null
  if (asks.length > 1 || asks.some((k) => data[k] !== true)) return null
  if (away && !isEnvironmentId(data.environmentId)) return null
  if (withSource && !PROJECT_SOURCES.includes(data.source)) return null
  if (withRequestId && !isValidProjectRequestId(data.requestId)) return null
  const out = { place }
  if (field && Object.hasOwn(data, input)) {
    const value = data[input]
    if (field === 'section' && !(Array.isArray(sections) && sections.includes(value))) return null
    if (field === 'agentId' && !(typeof value === 'string' && AGENT_ID.test(value))) return null
    if (field === 'teamId' && !(typeof value === 'string' && TEAM_ID.test(value))) return null
    if (field === 'runId' && !(typeof value === 'string' && RUN_ID.test(value))) return null
    if (field === 'routineId' && !(typeof value === 'string' && ROUTINE_ID.test(value))) return null
    if (field === 'action' && !WORKSPACE_ACTIONS.includes(value)) return null
    out[field] = value
  }
  for (const k of asks) out[k] = true
  if (away) out.environmentId = data.environmentId
  if (withSource) out.source = data.source
  if (withRequestId) out.requestId = data.requestId
  return out
}

/**
 * Sources 줄이 연 Create project 창이 만든 프로젝트(D697) - 런타임은 그 폴더로 제 프로젝트를 찾거나 더한다(`projectCreated`).
 * id 가 런타임이 받지 않는 꼴이면 null(넘기지 않는다). 폴더는 런타임이 받는 절대 경로일 때만 싣고, 요청 id 가 있으면 그대로 돌려 보낸다.
 */
export function projectCreatedPayload(projectId, workspaceRoot, requestId) {
  const id = typeof projectId === 'string' ? projectId.trim() : ''
  if (!id || id.length > 256 || CONTROL_CHARACTER.test(id)) return null
  const root = isLocalFolder(workspaceRoot) ? workspaceRoot : ''
  const reqId = isValidProjectRequestId(requestId) ? requestId : ''
  return { projectId: id, ...(root ? { workspaceRoot: root } : {}), ...(reqId ? { requestId: reqId } : {}) }
}

// 엔진이 프로젝트의 제목으로 받지 않는 글자(계약 6a `projectTitle`) - 서버의 `engine_threads.sanitize_project_title` 과 같은 표다. 세션을 열 때 넘긴 이름과 글자 하나까지 같아야 한다
const UNSHOWN_CHARACTER = /[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/gu   // eslint-disable-line no-control-regex
const PROJECT_TITLE_MAX = 80
const projectTitle = (name) =>
  (typeof name === 'string' ? Array.from(name.replace(/[\r\n\t]/g, ' ').replace(UNSHOWN_CHARACTER, '').trim()).slice(0, PROJECT_TITLE_MAX).join('').trimEnd() : '')

/**
 * 등록부의 프로젝트(`GET /api/projects`) → Chat 의 고르기와 이름이 따르는 목록(계약 6 `projects`) `[{projectId, name, folders}]`, 읽기 전이면 null.
 * 이 PC 에 폴더가 있는 것만 싣는다 - 런타임은 제 프로젝트가 아직 없는 것을 고르기에 더하고, 이름이 바뀐 것은 제 제목을 고친다.
 */
export function chatProjects(rows) {
  if (!Array.isArray(rows)) return null
  return rows.flatMap((row) => {
    const folders = (Array.isArray(row?.clones) ? row.clones : []).map((clone) => clone?.path).filter(isLocalFolder)
    const name = projectTitle(row?.name)
    return typeof row?.project_id === 'string' && row.project_id && name && folders.length ? [{ projectId: row.project_id, name, folders }] : []
  })
}

// ── 화면의 상태 ─────────────────────────────────────────────────────────────────────────────────────

/** Chat 탭이 처음 설 때 엔진이 아직 뜨는 중일 수 있는 동안(밀리초) - 그 사이의 "닿지 않음" 은 시작 중으로 보이고 다시 묻는다 */
export const STARTUP_GRACE_MS = 20_000
/** 시작 유예 안에서 다시 묻는 간격 - 1 · 2 · 3 · 5 · 8 초(합 19 초, 마지막 물음이 유예 안에 떠난다). 그 뒤는 마지막 간격을 되풀이하되 남은 유예를 넘지 않는다 */
export const STARTUP_RETRY_MS = [1000, 2000, 3000, 5000, 8000]

/**
 * 시작 유예 - 화면의 상태(`runtimeView`)를 받아 `{view, retryIn}` 을 낸다. 엔진은 Nabla 와 같은 로그온에 함께 뜨므로 Chat 탭이 먼저 서면 잠깐 닿지 않는다.
 *   startedAt  칸이 처음 선 때(ms) · now 지금(ms)
 *   tries      유예 안에서 이미 다시 물은 수
 *   manual     사람이 Retry 를 눌렀다 - 유예가 끝난다(그 뒤의 답은 그대로 보인다)
 * 유예 안의 'unreachable' 은 중립의 'starting' 이고 `retryIn` 밀리초 뒤에 다시 묻는다(남은 유예를 넘지 않는다). 다시 묻는 중('loading')도 'starting' 이다 -
 * 화면이 읽는 중과 시작 중 사이를 깜빡이지 않게. 유예가 지나 다시 물은 답이 닿지 않음이면 그때 'unreachable'(닿지 않음과 Retry)이다. 그 밖의 상태는 그대로다.
 * @param {string} view
 * @param {{ startedAt?: number, now?: number, tries?: number, manual?: boolean }} [timing]
 */
export function startupView(view, { startedAt, now, tries = 0, manual = false } = {}) {
  if (manual) return { view, retryIn: null }
  if (view === 'loading' && tries > 0) return { view: 'starting', retryIn: null }
  const left = Number(startedAt) + STARTUP_GRACE_MS - Number(now)
  if (view !== 'unreachable' || !(left > 0)) return { view, retryIn: null }
  const delay = STARTUP_RETRY_MS[Math.min(Math.max(0, tries), STARTUP_RETRY_MS.length - 1)]
  return { view: 'starting', retryIn: Math.min(delay, left) }
}

/** 유예 밖의 닿지 않음 화면이 상태를 조용히 다시 묻는 간격(ms) - 엔진이 유예 뒤(늦은 시작 · 사람이 다시 띄움)에 떠도 새로 고침 · Retry 없이 이어진다 */
export const RECHECK_MS = 10_000

/**
 * 닿지 않음 화면이 상태를 조용히 다시 물을 때인가 - 보이는 상태(`startupView` 를 지난 것)가 'unreachable' 이고 그 까닭이 상태 읽기(실패나 `reachable: false`)일 때만이다.
 * 유예 안은 'starting' 이라 `startupView` 의 차례가 묻는다. 다시 묻는 동안 화면은 닿지 않음과 Retry 그대로다(읽기 저장소의 `quiet`).
 */
export const quietRecheck = (view, read) => view === 'unreachable' &&
  (read?.phase === 'failed' || (read?.phase === 'ready' && isConfigured(read.status) && read.status.reachable === false))

// 502 · 503 · 504 가운데 "엔진이 꺼져 있다" 는 답 - 코드가 없는 답(앞단의 프록시)도 그렇게 읽는다
const UNREACHABLE_CODES = ['engine_unreachable']

/** Nabla 가 엔진 서버를 부르지 못했다는 실패인가 - 오류가 아니라 "닿지 않는다" 화면이다 */
export const unreachableError = (e) => [502, 503, 504].includes(e?.status) && (!e.code || UNREACHABLE_CODES.includes(e.code))

// ── 관리 모드(D659 · D685 M2.5) - 백엔드가 감독하는 엔진 ──────────────────────────────────────────────
// 감독의 상태(`managed.state`)는 `starting` · `running` · `refused` · `failed` · `stopped` 이고 `code` · `message` · `hint` 는 그 까닭, `log` 는 엔진의 기록 파일이다.

/** 상태 응답의 관리 모드 칸 - 감독하는 엔진의 상태 객체. 그 밖의 판과 꼴이 틀린 답은 null */
export const managedOf = (status) => (isObj(status) && isObj(status.managed) ? status.managed : null)

/** 사람이 Chat 탭에서 다시 켤 수 있는 거절 - 끈 능력 · 거둔 열쇠(감독의 준비가 `--no-repair` 규칙으로 멈춘 것). 다시 켜는 단추는 이 둘에만 선다 */
export const REOPEN_CODES = Object.freeze(['engine_disabled', 'engine_key_revoked'])

// 사람이 칠 명령을 가리키는 서버의 문장 - Chat 칸에는 명령 줄이 없다
const COMMAND_SENTENCE = /\bnabla engine\b|serve-engine/i

/** 서버의 글에서 명령(`nabla engine setup` · `serve-engine*.ps1`)을 치라는 문장을 걷고 나머지를 다듬어 돌려준다. 글이 아니면 빈 글 */
export function withoutCommands(text) {
  if (typeof text !== 'string') return ''
  return text.trim().split(/(?<=[.!?])\s+/).filter((sentence) => sentence.trim() && !COMMAND_SENTENCE.test(sentence)).join(' ').trim()
}

/** 실패 제목에 이어 보일 할 일 한 문장 - 짧고 경로 · 설정 이름이 없는 것만이다. 그 밖의 할 일은 빈 글이고 접힌 상세에 선다 */
export const plainStep = (hint) => (typeof hint === 'string' && /^[^\\/=]{1,60}$/.test(hint) ? hint : '')

/**
 * 감독이 멈췄거나(`failed`) 엔진을 띄우지 않은(`refused`) 칸의 내용 - `{kind, lines, hint, log, action}` 또는 null.
 *   failed  까닭 한 줄, 할 일(기록 파일을 가리키기만 하는 할 일은 기록 줄과 겹쳐 뺀다), 기록 파일, Retry(`retry` - 다시 시도만 청한다)
 *   refused 서버의 문장과, 사람이 다시 켤 수 있는 거절(`REOPEN_CODES`)이면 Chat 을 다시 켜는 단추(`reopen`), 아니면 할 일과 Retry.
 *           감독은 엔진을 띄웠는데 준비 문제가 있는 판(`configured` 가 거짓 - 엔진이 도는 사이 사람이 끈 능력 · 거둔 열쇠)도 다시 켜는 칸이다
 * 사람이 칠 명령을 가리키는 문장은 걷는다(`withoutCommands`) - 다시 켜는 단추가 그 일을 한다.
 */
export function managedPanel(status) {
  const managed = managedOf(status)
  if (!managed) return null
  const text = (value) => withoutCommands(value)
  const log = typeof managed.log === 'string' && managed.log.trim() ? managed.log.trim() : null
  if (managed.state === 'failed') {
    const hint = text(managed.hint)
    return { kind: 'failed', lines: [text(managed.message) || 'The chat engine stopped before it was ready'],
             hint: hint && !(log && hint.includes(log)) ? hint : null, log, action: 'retry' }
  }
  if (managed.state === 'refused') {
    const reopen = REOPEN_CODES.includes(managed.code)
    return { kind: 'refused', lines: [text(managed.message) || 'Nabla did not start the chat engine'], hint: reopen ? null : text(managed.hint) || null,
             log: null, action: reopen ? 'reopen' : 'retry' }
  }
  if (!isConfigured(status)) {
    const lines = setupProblems(status).map(text).filter(Boolean)
    return { kind: 'refused', lines: lines.length ? lines : ['The chat engine is not set up on this computer'], hint: null, log: null, action: 'reopen' }
  }
  return null
}

/** 관리 모드의 시작 중을 다시 읽는 간격(ms) - 엔진이 선 뒤 알아차리기까지의 지연이 마지막 간격을 넘지 않게 처음에는 촘촘히 읽고 마지막 값(`MANAGED_POLL_MS`)을 되풀이한다 */
export const MANAGED_POLL_MS = 500
export const MANAGED_POLL_STEPS_MS = Object.freeze([100, 150, 200, 250, 350, MANAGED_POLL_MS])
export const MANAGED_START_MS = 60_000

/**
 * 관리 모드의 시작 중(`runtimeView` 의 'starting') - 감독이 엔진을 띄우는 동안 칸은 시작 중이고 `pollIn` 밀리초 뒤에 상태를 조용히 다시 읽는다(남은 창을 넘지 않는다).
 * `polls` 는 이 창에서 이미 다시 읽은 수다. 창이 열린 때(`since`)부터 `MANAGED_START_MS` 가 지나도 시작 중이면 닿지 않음(과 Retry)이다.
 */
export function managedStartView(view, { since, now, polls = 0 }) {
  if (view !== 'starting') return { view, pollIn: null }
  const left = Number(since) + MANAGED_START_MS - Number(now)
  if (!(left > 0)) return { view: 'unreachable', pollIn: null }
  const step = MANAGED_POLL_STEPS_MS[Math.min(Math.max(0, polls), MANAGED_POLL_STEPS_MS.length - 1)]
  return { view: 'starting', pollIn: Math.min(step, left) }
}

/**
 * 화면의 상태 - 'loading' · 'starting' · 'unreachable' · 'failed' · 'off' · 'ready'.
 *   read     상태 읽기 `{phase, status, error}`
 *   runtime  이번 시도의 런타임 `{phase: 'idle'|'loading'|'ready'|'failed', error}`(아직 없으면 null)
 * 감독의 상태가 먼저다 - 시작 중, 멈춤('failed'), 사람이 다시 켤 수 있는 거절('off')이다. 상태가 엔진이 닿지 않는다(`reachable: false`)고 하면
 * 런타임을 띄우지 않는다. 구성되지 않은 판과 상태 길이 없는 옛 서버(404)는 Chat 이 이 PC 에 없다는 'failed' 다 - 따로 띄우는 준비 화면은 없다.
 */
export function runtimeView(read, runtime) {
  if (!read || read.phase === 'idle' || read.phase === 'loading') return 'loading'
  if (read.phase === 'failed') return unreachableError(read.error) ? 'unreachable' : 'failed'
  const panel = managedPanel(read.status)
  const managed = managedOf(read.status)
  if (managed?.state === 'starting') return 'starting'
  if (panel) return panel.action === 'reopen' ? 'off' : 'failed'
  if (!isConfigured(read.status)) return 'failed'
  if (read.status.reachable === false) return 'unreachable'
  if (!runtime || runtime.phase === 'idle' || runtime.phase === 'loading') return 'loading'
  if (runtime.phase === 'failed') return unreachableError(runtime.error) ? 'unreachable' : 'failed'
  return 'ready'
}

/** 구성된 엔진의 칸이 뜨는 중인가 - 시작 중, 상태 · 런타임을 읽는 중이다. 닿지 않음 · 멈춤 · 꺼짐과 구성되지 않은 판의 읽기는 아니다 */
export const bootingView = (view, { configured = false } = {}) => view === 'starting' || (view === 'loading' && configured)
