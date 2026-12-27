// 연결 카드의 순수 모델 - React 와 api.js 를 부르지 않아 node(Playwright 의 단위 스펙, tests/apps-connect-model.spec.js)에서 그대로 돈다.
// 서버가 주는 요청 기록(PRD §5.1)을 카드가 쓰는 꼴로 고르고, 어느 요청이 어느 대화 턴 · Inbox 에 그려지는가 · 요청이 어느 단계인가 · 로그인을 어떻게 시작하는가를 한 곳에 둔다.
// 서버 문서는 어떤 칸이 빠져도 던지지 않게 읽는다. 모르는 칸은 안전한 쪽으로 읽는다: 읽기 전용이 아닌 것으로 보이지 않고(`access` 가 `read` 일 때만 읽기 전용이다),
// 모르는 상태는 단추가 없는 한 줄이다.
// 로그인 주소와 키 본문의 꼴(`signInStart` · `keyBody` · `denyBody`)도 여기 한 곳에 모았다 - 요청 · 승인 · 로그인 라우트를 짓는 쪽(MK3)과 맞출 자리가 이 파일 하나다.
import { requestExpired } from '../../../lib/appRequests.js'
import { accessChips, requestRow, scopeLabel } from '../catalogView.js'

const str = (v, fallback = '') => (typeof v === 'string' ? v : fallback)
const list = (v) => (Array.isArray(v) ? v.filter((x) => typeof x === 'string' && x) : [])
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {})

/** 거절 사유의 글자 수 상한 - 사람이 에이전트에게 돌려보내는 짧은 글이다. */
export const DENY_CHARS = 500
/** 에이전트가 쓴 사유가 이보다 길면 접어 보인다(서버의 상한은 2,000 자). */
export const REASON_PREVIEW = 240
/** 제공자의 창에서 로그인을 마치길 기다리는 시간 - OAuth `state` 가 10 분 동안만 산다(PRD §6.2). 이후는 다시 시작하게 한다. */
export const SIGN_IN_WAIT_MS = 10 * 60_000

// ── 요청 기록 ────────────────────────────────────────────────────────────────

/**
 * 요청 한 건. `id` 가 없으면 null. 대상(`target`)은 앱이 켜질 에이전트이고 낸 쪽(`requester`)은 따로다 - 둘을 섞지 않는다(catalogView.requestRow).
 * `origin` 은 카드가 그려질 자리를 정한다: 대화(`chatId`) · run(`runId` · `node`) · 개인 연결(`connectionId`) · 사람이 Apps 탭에서 한 것.
 */
export function connectRow(raw) {
  const base = requestRow(raw)
  if (!base) return null
  const r = obj(raw)
  const o = obj(r.origin)
  return {
    ...base,
    origin: { kind: str(o.kind), chatId: str(o.chat_id), runId: str(o.run_id), node: str(o.node), connectionId: str(o.connection_id) },
    scopes: list(r.scopes),
    readOnly: r.access === 'read',
    reason: str(r.reason),
    expiresAt: str(r.expires_at),
    createdAt: str(r.created_at),
    failure: str(r.failure),          // 로그인이 실패했거나 취소됐을 때의 짧은 사유 코드(값이 아니다)
  }
}

/** 목록(`GET /api/apps/requests`)의 모든 줄 - 배열이거나 `{ requests }` 이고 그 밖은 비어 있다. */
export const connectRows = (doc) => (Array.isArray(doc) ? doc : Array.isArray(obj(doc).requests) ? obj(doc).requests : []).map(connectRow).filter(Boolean)

// ── 단계 ─────────────────────────────────────────────────────────────────────

/**
 * 카드가 보이는 단계. 서버의 상태(`pending` → `approved` → `connected` · `failed`, 또는 `denied` · `expired` · `cancelled`)에서 하나로 정한다 -
 * 대기인데 만료 시각이 지났으면 `expired` 이고, `approved` 는 로그인을 마치길 기다리는 `signing-in` 이다. 모르는 상태는 `unknown` 이다.
 */
export function stageOf(row, now = Date.now()) {
  switch (row.state) {
    case 'pending': return requestExpired({ expires_at: row.expiresAt }, now) ? 'expired' : 'pending'
    case 'approved': return 'signing-in'
    case 'connected': return 'connected'
    case 'failed': return 'failed'
    case 'denied': return 'denied'
    case 'expired': return 'expired'
    case 'cancelled': return 'cancelled'
    default: return 'unknown'
  }
}

/** 사람이 아직 할 일이 있는 단계 - Inbox 에 남는다(결정 대기 · 로그인 중 · 로그인 실패). */
export const isOpenStage = (stage) => stage === 'pending' || stage === 'signing-in' || stage === 'failed'

// 로그인 실패의 사유 코드(서버의 `request.failure` - app_oauth 의 짧은 코드, 값이 아니다) -> 사람 말. 모르는 코드는 일반 문구다
const FAILURES = {
  access_denied: (app) => `Access to ${app} was refused on its sign-in page.`,
  state_expired: (app) => `The sign-in to ${app} took too long.`,
  redirect_mismatch: (app) => `The sign-in page for ${app} came back to the wrong address.`,
  no_client: (app) => `${app} needs its sign-in client set up first.`,
  registration_unsupported: (app) => `${app} does not accept new sign-in clients.`,
  discovery_failed: (app) => `Nabla could not reach ${app}'s sign-in service.`,
  network: (app) => `Nabla could not reach ${app}.`,
}
/** 실패한 카드의 한 줄. */
export function failureLine(code, appName) {
  const key = str(code)
  const say = Object.hasOwn(FAILURES, key) ? FAILURES[key] : (app) => `Something went wrong while signing in to ${app}.`
  return say(appName)
}

// ── 어느 요청이 어디에 그려지는가 ────────────────────────────────────────────

const byAge = (a, b) => (a.createdAt < b.createdAt ? -1 : a.createdAt > b.createdAt ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0)

/**
 * Inbox 에 그려지는 요청 - 사람이 아직 할 일이 있는 것(결정 대기 · 로그인 중 · 로그인 실패)이고 사람이 Apps 탭에서 한 `+ Add` 는 아니다
 * (그 로그인 줄은 Installed 에 있다). 오래된 것이 앞이다. 대화가 닫혔거나 개인 에이전트 · 오케스트레이터가 낸 요청은 여기가 유일한 자리다.
 */
export function inboxRequests(rows, now = Date.now()) {
  return rows.filter((r) => r.origin.kind !== 'apps_tab' && isOpenStage(stageOf(r, now))).sort(byAge)
}

// ── 카드의 글 ────────────────────────────────────────────────────────────────

const SCOPE_WORDS = { read: 'Read', write: 'Write' }
const scopeWord = (scope) => SCOPE_WORDS[scope] || scopeLabel(scope)

/**
 * 범위 줄. 읽기 전용 호출이 낸 요청(`access` 가 `read`)은 늘 `Read-only` 로 고정이다(PRD §5.3) - 서버가 범위도 `["read"]` 로 고정하고 화면도 같은 말을 한다.
 * 그 밖에는 요청이 청한 범위, 없으면 앱의 기본 접근(카탈로그), 그것도 없으면 `Default access` 다.
 */
export function scopeSummary(row, app) {
  if (row.readOnly) return 'Read-only'
  if (row.scopes.length) return row.scopes.map(scopeWord).join(', ')
  const chips = app ? accessChips(app) : []
  return chips.length ? chips.join(', ') : 'Default access'
}

/** "Expires in 23 h 12 min" - 지났으면 "Expired", 시각을 못 읽으면 null. */
export function expiryLine(iso, now = Date.now()) {
  const at = Date.parse(str(iso))
  if (!Number.isFinite(at)) return null
  if (at <= now) return 'Expired'
  const minutes = Math.floor((at - now) / 60_000)
  if (minutes < 1) return 'Expires in under a minute'
  if (minutes < 60) return `Expires in ${minutes} min`
  return `Expires in ${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

/** 에이전트가 쓴 사유 - 길면 앞부분만 보이고(`more`) 펼치면 전부다. 코드 포인트 단위로 자른다(글자 쌍을 가르지 않는다). 글로만 그린다. */
export function reasonView(reason, expanded = false, limit = REASON_PREVIEW) {
  const text = str(reason).trim()
  const points = [...text]
  if (expanded || points.length <= limit) return { text, more: false, long: points.length > limit }
  return { text: `${points.slice(0, limit).join('').trimEnd()}…`, more: true, long: true }
}

/**
 * 누가 청했나 - `requester`(catalogView.requesterOf)를 이름으로. `agentName` 은 에이전트 id → 이름, `connectionName` 은 개인 연결 id → 이름(모르면 id 그대로).
 * 사람이 한 것은 `You`, 모르는 모양은 빈 글이다. 에이전트가 자기 자신을 위해 낸 요청이면 `self` 가 참이다.
 */
export function requesterLine(row, { agentName = (id) => id, connectionName = (id) => id } = {}) {
  const r = row.requester
  if (r.kind === 'agent') return { name: agentName(r.id), self: r.id === row.target }
  if (r.kind === 'connection') return { name: connectionName(r.id), self: false }
  if (r.kind === 'person') return { name: 'You', self: false }
  return { name: '', self: false }
}

/** 출처의 사람 말 - `in a chat` · `in a run`. 개인 연결과 사람이 한 것은 이름이 이미 말하므로 빈 글이다. */
export const originWords = (origin) => (origin.kind === 'chat' ? 'in a chat' : origin.kind === 'run' ? 'in a run' : '')

// ── 로그인 시작 · 키 · 거절 본문 ─────────────────────────────────────────────

/**
 * 서버 계약과 같이 HTTPS 로그인 주소만 연다. 주소 안의 사용자 정보는 거절한다.
 * 그 밖의 글(`javascript:` 따위)은 빈 글이고 창을 열지 않는다. 열린 주소는 메모리에만 두고 저장소 · 화면의 속성에 쓰지 않는다.
 */
export function signInUrl(raw) {
  const text = str(raw)
  let u
  try { u = new URL(text) } catch { return '' }
  // 빈 사용자 정보(`https://@host`)는 URL 이 지워 버리므로 쓴 글의 권한 부분도 본다
  if (u.username || u.password || text.replace(/^[A-Za-z][A-Za-z0-9+.-]*:\/\//, '').split(/[/?#]/)[0].includes('@')) return ''
  if (u.protocol === 'https:') return u.href
  return ''
}

/**
 * 승인(`POST /api/apps/requests/{id}/approve`)과 Installed 의 `Sign in`(`POST .../connections/{app}/sign-in`)이 같은 꼴로 답한다:
 * `{ request, sign_in }`. `sign_in` 은 로그인을 시작하는 방법이다.
 *   · `{ kind: "oauth", url }`  제공자의 창을 연다           · `{ kind: "key" }`     키를 붙여 넣는다
 *   · `{ kind: "client" }`      client ID · secret 을 먼저 받는다(Slack · Google - 사람이 만든 OAuth 앱의 자격)
 *   · `{ kind: "values" }`      Custom 이 키링의 값을 잃었다(정의를 다시 넣어야 한다)
 *   · `null`                    로그인할 것이 없어 이미 연결됐다
 * 돌려주는 값은 `{ kind, requestId, url? }` - `connected`(null) · `oauth` · `key` · `client` · `values`. 주소가 열 수 없는 꼴이거나 모르는 종류거나 `sign_in` 칸이 아예 없으면
 * null - 호출한 쪽이 한 줄로 알린다. `requestId` 는 키를 넣을 때 본문에 실어 그 요청을 닫는다.
 */
export function signInStart(doc) {
  const d = obj(doc)
  if (!('sign_in' in d)) return null
  const requestId = str(obj(d.request).id)
  if (d.sign_in === null) return { kind: 'connected', requestId }
  const s = obj(d.sign_in)
  if (s.kind === 'oauth') {
    const url = signInUrl(s.url)
    return url ? { kind: 'oauth', url, requestId } : null
  }
  return s.kind === 'key' || s.kind === 'client' || s.kind === 'values' ? { kind: s.kind, requestId } : null
}

/**
 * `POST /api/apps/agents/{agent}/connections/{app}/key` 의 본문(키 넣기) - 값은 본문으로만 가고 어디에도 되돌아오지 않는다. `request_id` 를 실어야 서버가 그 요청을
 * `connected` 로 닫는다(없으면 키만 저장되고 요청은 로그인 중으로 남는다).
 */
export function keyBody(value, requestId = '') {
  const body = { value: String(value) }
  if (requestId) body.request_id = requestId
  return body
}

/** 같은 라우트의 다른 본문 - 사람이 만든 OAuth 앱의 client 자격(Slack · Google). secret 이 비면 싣지 않는다. */
export function clientBody(clientId, clientSecret = '') {
  const body = { client_id: String(clientId) }
  if (clientSecret) body.client_secret = String(clientSecret)
  return body
}

/** `POST /api/apps/requests/{id}/deny` 의 본문 - 사유(`note`)가 없으면 빈 객체다. */
export function denyBody(note) {
  const text = str(note).trim()
  return text ? { note: [...text].slice(0, DENY_CHARS).join('') } : {}
}
