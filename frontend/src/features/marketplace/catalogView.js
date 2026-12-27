// Apps 화면(Agent Hub 의 에이전트 상세 › Apps)의 순수 모델 - React 와 api.js 를 부르지 않아 node(Playwright 의 단위 스펙, tests/apps-view.spec.js)에서 그대로 돈다.
// 서버가 주는 문서(카탈로그 · 에이전트별 기록)를 화면이 쓰는 꼴로 고르고, 분류 · 찾기 · 에이전트 한 명의 목록 · 닿는가 · 상태 · 범위 · Custom MCP 본문 같은 판정을 한 곳에 둔다.
// 서버 문서는 어떤 칸이 빠져도 던지지 않게 읽는다. 모르는 칸은 안전한 쪽으로 읽는다: 닿지 않는다 · 자격이 필요하다 · 꺼져 있다.
// Custom MCP 의 설정 값(명령 · 인자 · env 값 · URL · 머리 값)은 모두 비밀이고 이 모듈은 그 값을 들지 않는다 - 점검(`checkCustom`)과 본문(`customBody`)은
// 부를 때 받은 값만 쓰고 돌려주며, 점검 문구는 값을 되풀이하지 않는 고정 글이다(PRD §3.1 · §6.1 의 1).
import { errorText } from '../../lib/errorText.js'
import { surfacesOf } from './toolView.js'

const str =(v, fallback = '') => (typeof v === 'string' ? v : fallback)
const list = (v) => (Array.isArray(v) ? v.filter((x) => typeof x === 'string' && x) : [])
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {})
const rows = (doc, key) => (Array.isArray(doc) ? doc : Array.isArray(obj(doc)[key]) ? obj(doc)[key] : [])

// ── 분류 ─────────────────────────────────────────────────────────────────────

/** 묶음의 차례 - 많은 사람이 날마다 쓰는 것부터다(D859). Connect Apps 와 에이전트 상세의 Apps 가 같은 차례다 */
export const CATEGORY_TABS = Object.freeze([
  { value: 'all', label: 'All' },
  { value: 'productivity', label: 'Productivity' },
  { value: 'developer', label: 'Developer' },
  { value: 'design', label: 'Design' },
  { value: 'media', label: 'Media' },
  { value: 'business', label: 'Business' },
  { value: 'data', label: 'Data' },
  { value: 'browser-files', label: 'Browser & files' },
])

/** 서버의 분류 글(`Browser & files`)을 탭 값(`browser-files`)으로. 모르는 글도 값이 된다 - 탭에 없으면 `All` 에서만 보인다. */
export function categoryId(label) {
  const slug = str(label).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
  return slug || 'other'
}

// ── 카탈로그 ─────────────────────────────────────────────────────────────────

const httpUrl = (v) => {
  try {
    const u = new URL(str(v))
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : ''
  } catch { return '' }
}

/** 카탈로그 항목 하나. `id` 가 없으면 null. `credential` 은 `none` 이 아니면 로그인이 필요한 앱이다(모르는 값도 필요한 쪽). */
export function appRow(raw) {
  const a = obj(raw)
  const id = str(a.id)
  if (!id) return null
  const safety = obj(a.safety)
  const credential = str(a.credential, 'none') || 'none'
  const transport = a.transport === 'stdio' ? 'stdio' : 'http'
  return {
    id,
    name: str(a.name, id) || id,
    description: str(a.description),
    category: str(a.category),
    categoryId: categoryId(a.category),
    docsUrl: httpUrl(a.docs_url),
    verifiedAt: str(a.verified_at),
    transport,
    local: transport === 'stdio',
    credential,
    needsSignIn: credential !== 'none',
    scopes: list(a.scopes),
    defaultScopes: list(a.default_scopes),
    readOnly: safety.read_only === true,
    preview: safety.developer_preview === true,
    paid: safety.paid === true,
    needs: str(safety.needs_credentials),
    notes: list(safety.notes),
    available: a.available !== false,
    unavailableReason: str(a.unavailable_reason),
    installCommand: str(a.install_command),
    // 다리에 붙을 수 없는 까닭(D661 5 - Supabase 의 프로젝트 설정) - 서면 그 앱에 `Connect` 를 내지 않는다(자기 설정의 길은 그대로다)
    needsSetting: str(a.needs_setting),
    // 특화 에이전트는 이 앱을 읽기만 하고(D861), 그때 하는 일이 `reads` 다 - 설치된 에이전트의 자기 설정으로 이으면 그 앱이 주는 대로다
    readsOnly: a.reads_only === true,
    reads: str(a.reads),
    capabilities: list(a.capabilities),
    // 찾는 칸이 함께 읽는 말 - 한국어 이름(`노션`)과 하는 일(`회계`). 화면에는 그리지 않는다
    said: str(a.said),
  }
}
export const appRows = (doc) => rows(doc, 'apps').map(appRow).filter(Boolean)

// 한글은 자모로 풀어 견준다 - `노션` 을 치는 동안의 `노셔` 도 `노션` 에서 찾힌다
const spell = (text) => text.toLowerCase().normalize('NFKD')
// 띄어 적는 이름은 붙여 적어도 찾힌다(`구글드라이브`, `서클CI`)
const joined = (said) => said.replace(/([\uac00-\ud7a3]) | (?=[\uac00-\ud7a3])/g, '$1')
const searchText = (a) => spell([a.id, a.name, a.name.replace(/\s/g, ''), a.description, a.category, ...a.capabilities, a.said, joined(a.said)].join(' '))

// 이름이 그 말인 앱, 이름이 그 말로 시작하는 앱, 이름의 낱말이 그 말로 시작하는 앱, 하는 일이 맞는 앱 차례다. `make` 를 적으면 영상을 만드는 앱보다 Make 가 먼저다
function nameRank(a, text) {
  const name = spell(a.name)
  if (name === text) return 0
  if (name.startsWith(text)) return 1
  return name.split(/[^\p{L}\p{N}]+/u).some((word) => word.startsWith(text)) ? 2 : 3
}

/** 앱 찾기 - 이름, 하는 일, 한국어로 부르는 말(`said`). 적은 낱말이 모두 있는 앱을 이름이 맞는 것부터 준다. 빈 말이면 모두다 */
export function searchApps(apps, query) {
  const find = (text) => {
    const words = text.split(/\s+/)
    return apps.filter((a) => words.every((word) => searchText(a).includes(word))).sort((a, b) => nameRank(a, text) - nameRank(b, text))
  }
  const text = spell(str(query).trim())
  if (!text) return apps
  const found = find(text)
  // 치는 동안에는 다음 글자의 첫소리가 받침으로 먼저 붙는다(`노션` 은 `놋` 을 지난다)
  return found.length ? found : find(text.replace(/[\u11a8-\u11c2]$/, ''))
}

export const filterApps = (apps, { category = 'all', query = '' } = {}) => (
  searchApps(category === 'all' ? apps : apps.filter((a) => a.categoryId === category), query)
)

export const indexById = (apps) => new Map(apps.map((a) => [a.id, a]))

/** 목록의 분류 구역 - 분류 순서(`CATEGORY_TABS`)대로 `{ id, label, apps }`. 그 순서에 없는 분류는 `Other` 하나로 맨 뒤에 모은다. 앱 순서는 서버 순서를 지킨다. 빈 구역은 없다. */
export function groupByCategory(apps) {
  const order = CATEGORY_TABS.filter((t) => t.value !== 'all')
  const known = new Set(order.map((t) => t.value))
  const sections = order.map((t) => ({ id: t.value, label: t.label, apps: apps.filter((a) => categoryId(a.category) === t.value) })).filter((s) => s.apps.length)
  const rest = apps.filter((a) => !known.has(categoryId(a.category)))
  return rest.length ? [...sections, { id: 'other', label: 'Other', apps: rest }] : sections
}

/** 주소의 호스트(`github.com`) - 링크 글자로 쓴다. 주소가 아니면 빈 글. */
export function hostOf(url) {
  try { return new URL(str(url)).hostname.replace(/^www\./, '') } catch { return '' }
}

/** 잇기 창에 보이는 접근 칩 - 기본 범위가 있으면 그 이름, 없고 읽기 전용이 기본이면 `Read-only`. */
export function accessChips(app) {
  const chips = app.defaultScopes.map(scopeLabel)
  return !chips.length && app.readOnly ? ['Read-only'] : chips
}

// ── 에이전트별 기록 ──────────────────────────────────────────────────────────

/** 에이전트 연결 한 건. 서버의 `state` 는 열린 어휘라 모르는 값도 그대로 든다. */
export function connectionRow(raw) {
  const c = obj(raw)
  const app = str(c.app)
  if (!app) return null
  return {
    app,
    source: c.source === 'custom' ? 'custom' : 'catalog',
    name: str(c.name),
    enabled: c.enabled === true,
    scopes: list(c.scopes),
    state: str(c.state, 'unknown') || 'unknown',
    credential: str(c.credential, 'none') || 'none',
    // 닿는 자리(D661 1) - 서버가 짓는다. 없는 옛 서버면 null 이고 줄은 `Works in` 을 그리지 않는다
    surfaces: surfacesOf(c.surfaces),
  }
}

/** 에이전트 하나의 보기. `reachable` 이 참이라고 말하지 않으면 닿지 않는 것으로 읽는다. */
export function agentRow(raw) {
  const a = obj(raw)
  const id = str(a.agent_id) || str(a.id)
  if (!id) return null
  return {
    id,
    name: str(a.name, id) || id,
    revision: Number.isInteger(a.revision) ? a.revision : 0,
    reachable: a.reachable === true,
    reason: str(a.reason),
    warnings: list(a.warnings),
    connections: (Array.isArray(a.connections) ? a.connections : []).map(connectionRow).filter(Boolean),
    registeredMcp: list(a.registered_mcp),
    canRestore: a.can_restore === true,
    // 앱이 닿는 길(D513 · D661 1) - Runs 의 러너 줄과 Chat 의 줄, 그리고 아직 더하지 않은 앱이 읽는 에이전트 단의 닿는 자리. 화면이 그린다(toolView.js)
    delivery: Object.keys(obj(a.delivery)).length ? { ...a.delivery } : null,
    chatDelivery: Object.keys(obj(a.chat_delivery)).length ? { ...a.chat_delivery } : null,
    surfaces: surfacesOf(a.surfaces),
    agentClass: str(a.agent_class),
    unusable: obj(a.unusable),
  }
}
export const agentRows = (doc) => rows(doc, 'agents').map(agentRow).filter(Boolean)

export const NOT_REACHABLE = 'Not available for this agent'
export const reasonOf = (agent) => agent.reason || NOT_REACHABLE

/**
 * 에이전트 상세 › Apps 의 목록 - 카탈로그의 앱마다 한 줄이고 분류 구역(`groupByCategory`)으로 묶는다. 줄은 `{ id, app, connection, shown }` 이다: 그 에이전트에
 * 더해진 앱이면 `connection` 이 그 연결이고(줄이 상태와 관리 단추를 그린다), 아니면 null 이다(줄이 `Connect` 를 그린다). 같은 앱은 한 번만 나온다.
 * 카탈로그에 없는 연결(직접 만든 Custom 앱 · 카탈로그에서 빠진 앱)은 맨 뒤 구역 하나(id `custom`, 줄의 `app` 이 null)에 모은다 - 끄고 지울 수 있게 늘 있다.
 * 그 구역의 이름은 모두 Custom 이면 `Custom`, 아니면 `Other apps` 다.
 * `query` 는 줄을 빼지 않고 `shown` 만 정한다(카탈로그 앱은 `filterApps` 처럼, 카탈로그 밖 연결은 id 와 이름으로) - 구역은 보이는 줄이 하나라도 있으면 `shown` 이다.
 * 화면은 안 보이는 줄도 마운트된 채 숨긴다: 줄이 쥔 진행 중인 로그인(SignInFlow 의 요청 추적 · 끝난 뒤 다시 읽기)과 목록의 쓰기 잠금이 검색 한 번에 끊기면 안 된다.
 * 닿지 않는 에이전트도 같은 목록이다 - `Connect` 를 그리지 않는 것은 화면(AgentAppList 의 `connectable`)의 일이다. 줄이 없는 구역은 없다.
 */
export function agentAppSections(apps, agent, { query = '' } = {}) {
  const catalog = Array.isArray(apps) ? apps : []
  const connections = Array.isArray(obj(agent).connections) ? agent.connections : []
  const known = new Set(catalog.map((a) => a.id))
  const onAgent = new Map(connections.filter((c) => c.source !== 'custom').map((c) => [c.app, c]))
  const matching = new Set(filterApps(catalog, { query }).map((a) => a.id))
  const sections = groupByCategory(catalog)
    .map((s) => ({ id: s.id, label: s.label,
      rows: s.apps.map((app) => ({ id: app.id, app, connection: onAgent.get(app.id) || null, shown: matching.has(app.id) })) }))
    .filter((s) => s.rows.length)
  const needle = str(query).trim().toLowerCase()
  const extra = connections.filter((c) => c.source === 'custom' || !known.has(c.app))
  if (extra.length) {
    sections.push({ id: 'custom', label: extra.every((c) => c.source === 'custom') ? 'Custom' : 'Other apps',
      rows: extra.map((connection) => ({ id: connection.app, app: null, connection,
        shown: !needle || [connection.app, connection.name].some((text) => str(text).toLowerCase().includes(needle)) })) })
  }
  return sections.map((s) => ({ ...s, shown: s.rows.some((r) => r.shown) }))
}

/** 연결의 화면 이름 - 직접 만든 앱은 만든 이름, 카탈로그 앱은 카탈로그의 이름. */
export const connectionTitle = (conn, byId) => (conn.source === 'custom'
  ? (conn.name || conn.app) : (byId.get(conn.app)?.name || conn.name || conn.app))

// ── 상태 ─────────────────────────────────────────────────────────────────────

const STATES = {
  connected: ['Connected', 'ok'],
  sign_in_needed: ['Sign-in needed', 'warn'],
  sign_in_failed: ['Sign-in failed', 'err'],
  sign_in_expired: ['Sign-in expired', 'warn'],
  expired: ['Sign-in expired', 'warn'],
  not_installed: ['Not installed', 'warn'],
  error: ['Error', 'err'],
}
const SIGN_IN_STATES = new Set(['sign_in_needed', 'sign_in_failed', 'sign_in_expired', 'expired'])

const humanize = (text) => {
  const t = str(text).replace(/[_-]+/g, ' ').trim()
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : 'Unknown'
}

/** 줄의 상태 점과 글. 꺼진 연결은 상태와 상관없이 `Off` 다(로그인 단추는 상태를 따로 본다). */
export function stateView(conn) {
  if (!conn.enabled) return { label: 'Off', tone: 'unknown' }
  const known = STATES[conn.state]
  return known ? { label: known[0], tone: known[1] } : { label: humanize(conn.state), tone: 'unknown' }
}
export const needsSignIn = (conn) => conn.credential !== 'none' && SIGN_IN_STATES.has(conn.state)
export const canDisconnect = (conn) => conn.credential !== 'none' && conn.state === 'connected'
export const canTest = (conn) => conn.enabled && conn.state === 'connected'

export const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`

/**
 * 쓰기 실패의 한 줄 - `errorText` 의 한 줄이 기본이다. 한 가지 예외: 서버가 사람에게 보이라고 쓴 503 문장은 그대로 보인다. MK1 은 키링을 못 쓸 때
 * 503 으로 `Secure storage is not available on this computer` 를 주는데(PRD §6.2 가 보이라고 한 글), `errorText` 는 5xx 를 늘 일반 문구로 바꿔 가린다.
 */
export function appsErrorLine(e, doing) {
  const message = e && typeof e.message === 'string' ? e.message.trim() : ''
  // 한 문장으로 읽히는 것만: 대문자로 시작하고 80자 안이며 낱말이 넷 이상이다(`Service Unavailable` 같은 상태 이름은 문장이 아니다)
  if (e && e.status === 503 && /^[A-Z][^\r\n]{8,80}[A-Za-z.]$/.test(message) && message.split(/\s+/).length >= 4) {
    const sentence = message.replace(/\.$/, '')
    return `Couldn't ${doing} — ${sentence.charAt(0).toLowerCase()}${sentence.slice(1)}`
  }
  return errorText(e, { doing }).line
}

/** 화면에 세우는 실패(`ErrorState` 의 `{ title, detail }`) - 서버 쪽에서 난 실패의 원문(명령의 출력 · 상태 번호)은 접힌 `detail` 에만 둔다 */
export function appsFailure(e, doing) {
  const text = errorText(e, { doing })
  const line = appsErrorLine(e, doing)
  return { title: text.kind === 'server' && line === text.line ? `Couldn't ${doing}` : line, detail: text.detail }
}

/** 통과한 `Test` 의 한 줄 - 서버는 `{ ok, tool_count, error }` 를 준다. */
export const testLine = (result) => `Works · ${plural(Number.isInteger(result.tool_count) ? result.tool_count : 0, 'tool')}`

// ── 더할 자리 · 잇기 ─────────────────────────────────────────────────────────

/**
 * Custom MCP 창이 더할 자리 - 그 창을 연 에이전트 하나다(D517 결정 7: 여러 에이전트에 한 번에 더하지 않는다). `ready` 면 더할 수 있고, `added` 면 이 이름의
 * 앱(id)이 이미 그 에이전트에 있어 더하지 못하며 그 연결의 상태(`state` - Connected · Sign-in needed · Off …)를 말하고, `blocked` 면 닿지 않아 더하지 못하고 이유가 있다.
 */
export function customTarget(appId, agent) {
  const connection = appId ? agent.connections.find((c) => c.app === appId) || null : null
  const status = connection ? 'added' : agent.reachable ? 'ready' : 'blocked'
  return { status, reason: status === 'blocked' ? reasonOf(agent) : '', state: connection ? stateView(connection) : null }
}

// 로그인 규격(OpenID Connect)이 정한 범위 - 어느 앱에서나 뜻이 같다
const ACCOUNT_SCOPES = new Map([['openid', 'Your account'], ['profile', 'Name and picture'], ['email', 'Email address'], ['offline_access', 'Stay signed in']])

/** 범위 이름 - 로그인 규격의 범위는 사람 말로, 주소꼴(`.../auth/drive.readonly`)은 마지막 조각만 보인다. */
export function scopeLabel(scope) {
  const s = str(scope)
  if (ACCOUNT_SCOPES.has(s)) return ACCOUNT_SCOPES.get(s)
  if (!/^https?:\/\//i.test(s)) return s
  try { return new URL(s).pathname.split('/').filter(Boolean).pop() || s } catch { return s }
}

/** 범위를 켜고 끈 새 목록 - 카탈로그가 선언한 순서를 지킨다. */
export function toggleScope(app, picked, scope) {
  const next = picked.includes(scope) ? picked.filter((s) => s !== scope) : [...picked, scope]
  return app.scopes.filter((s) => next.includes(s))
}
export const scopesOk = (app, picked) => app.scopes.length === 0 || picked.length > 0

/** `POST /api/apps/connections` 본문 - 범위가 선언된 앱만 `scopes` 를 싣는다(없으면 서버가 기본값). */
export function addBody(app, agentIds, scopes) {
  const body = { app: app.id, agents: [...agentIds] }
  if (app.scopes.length) body.scopes = [...scopes]
  return body
}

// ── Custom MCP ───────────────────────────────────────────────────────────────

/** 이름으로 앱 id 를 만든다: `custom-` + 이름의 소문자 조각. 서버의 id 꼴(소문자로 시작, 64자 안)을 지킨다. 쓸 글자가 없으면 빈 글. */
export function customId(name) {
  const slug = str(name).toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 56).replace(/-+$/g, '')
  return slug ? `custom-${slug}` : ''
}

const DOWNLOADERS = new Set(['npx', 'npm', 'pnpm', 'yarn', 'bunx', 'uvx', 'uv', 'pip', 'pipx', 'docker', 'podman'])
/** 이 명령은 실행할 때 소프트웨어를 내려받을 수 있다(`npx -y` · `uvx` · `docker run` 따위) - 첫 낱말의 이름만 본다. */
export function downloadsAtRuntime(command) {
  const first = str(command).trim().split(/\s+/)[0] || ''
  const stem = (first.split(/[\\/]/).pop() || '').replace(/\.(exe|cmd|bat|ps1)$/i, '').toLowerCase()
  return DOWNLOADERS.has(stem)
}

// 값을 무늬로 거르지 않는다 - 비밀인지 고르는 칸이 없고 값은 모두 키링으로 가므로(PRD §3.1 · §6.1 의 1) 무늬 판정은 막을 것이 없고, 무늬에 안 걸리는
// 불투명한 값(세션 열쇠 · 웹훅 경로)을 안전하다고 오해하게 할 뿐이다. 남은 것은 이름의 글자 규칙과 값이 있는가뿐이다.
const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/

/** 값에 기대는 줄 문제 - 값 칸은 가려져 있어 사람이 아직 쓰는 중일 수 있으므로 화면은 첫 제출을 시도한 뒤에만 보인다(이름 규칙은 바로 보인다). */
export const VALUE_PROBLEMS = Object.freeze(['Enter a value', 'Add a name'])

/**
 * env 나 머리 줄 하나의 문제 한 줄(없으면 빈 글). 줄은 `{ id, name, value }` 이고 `siblings` 는 같은 목록의 줄들이다. 이름도 값도 없는 줄은 없는 줄이다.
 * 이름 규칙(글자 · 겹침)을 먼저 보고 그다음 값이 있는가를 본다 - 공백만 든 값도 값이다(쓴 그대로 보낸다).
 */
export function rowProblem(row, kind, siblings = []) {
  const name = str(row.name).trim()
  const filled = str(row.value) !== ''
  if (!name && !filled) return ''
  if (!name) return 'Add a name'
  const header = kind === 'header'
  if (!(header ? HEADER_NAME : ENV_NAME).test(name)) return header ? 'Use letters, digits and dashes in the name' : 'Use letters, digits and underscores in the name'
  const key = (text) => (header ? str(text).trim().toLowerCase() : str(text).trim())
  if (siblings.some((s) => s !== row && key(s.name) === key(name))) return 'Each name can appear once'
  return filled ? '' : 'Enter a value'
}

/**
 * 원격 주소의 문제 한 줄. https 만 받고 http 는 자기 PC 의 루프백(127.0.0.1 · [::1])만이다. 주소 안의 사용자 정보(`user:pass@`)와 `#` 뒤(fragment)는 거절한다.
 * 경로와 쿼리는 받는다 - 웹훅처럼 열쇠를 주소에 싣는 서버가 있고, 주소는 통째로 키링으로 간다(PRD §3.1 · §5.1). 문구는 주소를 되풀이하지 않는다.
 */
export function urlProblem(raw) {
  const text = str(raw).trim()
  if (!text) return 'Enter the server URL'
  let u
  try { u = new URL(text) } catch { return 'Enter a full URL, like https://example.com/mcp' }
  if (u.protocol !== 'https:' && u.protocol !== 'http:') return 'Use an https:// URL'
  // 빈 사용자 정보(`https://@host`)는 URL 이 지워 버리므로 쓴 글의 권한 부분도 본다
  const authority = text.replace(/^[A-Za-z][A-Za-z0-9+.-]*:\/\//, '').split(/[/?#]/)[0]
  if (u.username || u.password || authority.includes('@')) return 'Remove the user name and password from the URL'
  // 빈 fragment(`...#`)는 `hash` 도 비므로 쓴 글을 본다 - 주소의 `#` 는 늘 fragment 의 시작이다
  if (text.includes('#')) return 'Remove the part after # from the URL'
  if (u.protocol === 'https:') return ''
  if (u.hostname === '127.0.0.1' || u.hostname === '[::1]') return ''
  return 'Use an https:// URL'
}

// env · 머리 줄 목록 - 빠졌거나 줄이 아닌 것은 버린다
const pairRows = (v) => (Array.isArray(v) ? v.filter((r) => r && typeof r === 'object') : [])

/**
 * 폼 전체의 문제 모음. 입력은 그 순간 칸에서 읽은 값이다: `{ name, transport, command, args, url, env, headers }`(줄은 `{ id, name, value }`).
 * 결과는 칸 · 줄마다의 고정 문구와 `ok` 뿐이고 값을 담지 않는다. 고르지 않은 전송 쪽은 보지 않는다(보내지도 않는다).
 */
export function checkCustom(form) {
  const f = obj(form)
  const out = { name: '', command: '', url: '', env: {}, headers: {}, ok: true }
  if (!str(f.name).trim()) out.name = 'Enter a name'
  else if (!customId(f.name)) out.name = 'Use letters or digits in the name'
  if (f.transport === 'stdio') {
    if (!str(f.command).trim()) out.command = 'Enter the command'
    const env = pairRows(f.env)
    for (const row of env) out.env[row.id] = rowProblem(row, 'env', env)
  } else {
    out.url = urlProblem(f.url)
    const headers = pairRows(f.headers)
    for (const row of headers) out.headers[row.id] = rowProblem(row, 'header', headers)
  }
  out.ok = !out.name && !out.command && !out.url
    && Object.values(out.env).every((m) => !m) && Object.values(out.headers).every((m) => !m)
  return out
}

// 줄들을 이름 -> 값으로. 이름은 앞뒤 공백을 다듬고 값은 쓴 그대로 싣는다. 이름이 빈 줄은 싣지 않는다(이름 없이 값만 든 줄은 점검이 먼저 막는다)
function pairValues(rowsIn) {
  const out = {}
  for (const row of pairRows(rowsIn)) {
    const name = str(row.name).trim()
    if (name) out[name] = str(row.value)
  }
  return out
}

/**
 * `POST /api/apps/connections` 의 Custom 본문 `{ app, agents, custom: { name, description?, server } }`. `server` 는 고른 전송의 정의 전체다 - stdio 는
 * `{ transport, command, args?, env? }`, HTTP 는 `{ transport, url, headers? }` 이고 비밀을 표시하는 칸은 없다: 서버가 정의 전체를 OS 키링의 한 칸에 두고
 * 연결 기록에는 서버가 지은 요약(실행 파일 이름 또는 호스트 · 개수)만 남긴다(PRD §3.1 · §5.1). 명령과 URL 만 앞뒤 공백을 다듬고 인자 · env 값 · 머리 값은
 * 쓴 그대로 싣는다. 빈 인자와 이름도 값도 없는 줄은 싣지 않는다. 이 본문은 로그 · 저장소 · URL 에 두지 않는다 - 보내고 버린다.
 */
export function customBody(form, agentIds) {
  const f = obj(form)
  const server = f.transport === 'stdio'
    ? { transport: 'stdio', command: str(f.command).trim() }
    : { transport: 'http', url: str(f.url).trim() }
  if (server.transport === 'stdio') {
    const args = list(f.args)
    if (args.length) server.args = args
    const env = pairValues(f.env)
    if (Object.keys(env).length) server.env = env
  } else {
    const headers = pairValues(f.headers)
    if (Object.keys(headers).length) server.headers = headers
  }
  const custom = { name: str(f.name).trim(), server }
  if (str(f.description).trim()) custom.description = str(f.description).trim()
  return { app: customId(f.name), agents: [...agentIds], custom }
}

// ── 로고 글자 표지 ───────────────────────────────────────────────────────────

/** 공식 로고를 쓸 수 없는 앱의 글자 표지: 이름의 대문자 둘(`GitHub` -> `GH`), 하나뿐이면 첫 글자. */
export function monogram(name) {
  const text = str(name).trim()
  const caps = text.match(/[A-Z]/g) || []
  if (caps.length >= 2) return caps.slice(0, 2).join('')
  const first = text.match(/[A-Za-z0-9]/)
  return first ? first[0].toUpperCase() : '?'
}

// ── 에이전트가 낸 요청 ───────────────────────────────────────────────────────

const REQUEST_STATES = { pending: 'Waiting for you', approved: 'Approved', connected: 'Connected', failed: 'Failed', denied: 'Denied', expired: 'Expired' }

/**
 * 요청을 **낸** 쪽 - `{ kind: 'connection' | 'agent' | 'person' | 'unknown', id }`. 요청 기록의 `agent_id` 는 낸 쪽이 아니라 **대상**(앱이 켜질 에이전트)이다: 개인 연결(dot 따위)은
 * 다른 에이전트를 위해 요청하고 자기 자신을 대상으로 삼지 않으므로(PRD §5.1 의 요청자 표 · O3) `agent_id` 를 요청자로 읽는 길은 없다.
 * 구조화 칸 `origin` 이 먼저다: 연결 출처면 그 연결이고, 사람이 Apps 탭에서 한 것(`apps_tab`)은 `person` 이다. 그 밖에는 `requested_by` 글을 읽는다 -
 * `connection:<id>` · `agent:<id>` · 접두 없는 글은 에이전트 id. `requested_by` 의 정확한 철자는 요청 기록을 짓는 MK3 가 정하므로(PRD 는 칸 이름만 적었다)
 * 모르는 모양은 `unknown` 이고 어느 에이전트 보기에도 올리지 않는다(기록 자체는 Inbox 가 보인다).
 */
export function requesterOf(raw) {
  const r = obj(raw)
  const origin = obj(r.origin)
  const connectionId = str(origin.connection_id).trim()
  if (origin.kind === 'connection' && connectionId) return { kind: 'connection', id: connectionId }
  if (origin.kind === 'apps_tab') return { kind: 'person', id: '' }
  const by = str(r.requested_by).trim()
  const colon = by.indexOf(':')
  const kind = colon < 0 ? 'agent' : by.slice(0, colon)
  const id = (colon < 0 ? by : by.slice(colon + 1)).trim()
  return id && (kind === 'agent' || kind === 'connection') ? { kind, id } : { kind: 'unknown', id: '' }
}

/** 요청 한 건. `id` 가 없으면 null. `target` 은 앱이 켜질 에이전트(기록의 `agent_id`)이고 낸 쪽은 `requester` 다 - 둘을 섞지 않는다. `origin.id` 는 출처 종류의 id(연결 · 대화 · run)다. */
export function requestRow(raw) {
  const r = obj(raw)
  const id = str(r.id)
  if (!id) return null
  const origin = obj(r.origin)
  return {
    id,
    target: str(r.agent_id),
    app: str(r.app),
    state: str(r.state),
    label: REQUEST_STATES[str(r.state)] || humanize(r.state),
    origin: { kind: str(origin.kind), id: str(origin.connection_id) || str(origin.chat_id) || str(origin.run_id) },
    requestedBy: str(r.requested_by),
    requester: requesterOf(r),
  }
}

/**
 * 요청 목록(`GET /api/apps/requests`)의 모든 줄 - 줄마다 대상(`target`)과 낸 쪽(`requester`)이 따로 있다. 어느 에이전트의 줄인지는 대상이 아니라 **낸 쪽**으로 거른다:
 * 아래의 `requestsFromAgent` · `requestsFromConnection`(대상으로 거르는 길은 일부러 두지 않았다). 라우트가 없는 판은 빈 목록이다.
 */
export const requestRows = (doc) => rows(doc, 'requests').map(requestRow).filter(Boolean)

/** 로스터 에이전트가 낸 요청 - 요청자가 그 에이전트인 줄. 대상이 다른 에이전트여도 낸 쪽의 목록에 오른다(`requestTarget` 이 `for <대상>` 을 말한다). */
export const requestsFromAgent = (requests, agentId) => requests.filter((r) => r.requester.kind === 'agent' && r.requester.id === agentId)

/** 개인 연결(dot · Grok Bot · Muse · Jason 의 연결 id)이 낸 요청. 연결 id 와 에이전트 id 는 이름공간이 다르다 - 같은 글이어도 서로의 줄을 가져오지 않는다. */
export const requestsFromConnection = (requests, connectionId) => requests.filter((r) => r.requester.kind === 'connection' && r.requester.id === connectionId)

/** `<앱> for <대상>` 의 대상 이름. 낸 쪽이 자기 자신을 위해 낸 요청(같은 에이전트)이거나 대상을 모르면 빈 글이다. `nameOf` 는 에이전트 id -> 이름(모르면 id 그대로). */
export function requestTarget(row, nameOf = (id) => id) {
  if (!row.target || (row.requester.kind === 'agent' && row.requester.id === row.target)) return ''
  return nameOf(row.target)
}
