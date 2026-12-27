// 에이전트 자기 설정의 앱(`GET /api/apps/native/{agent}`)을 화면이 쓰는 꼴로 읽는 순수 모델 - React 와 api.js 를 부르지 않아 node(tests/apps-native.spec.js)에서 그대로 돈다.
// 서버 문서는 이 경계에서 한 번 읽는다. 모르는 값은 아무것도 내밀지 않는 쪽으로 읽는다: 모르는 상태는 `unavailable`, `supported` 가 참이라고 말하지 않으면 지원하지 않는다,
// 주소가 아닌 링크와 모르는 칸 종류는 버린다. 판정도 여기 모은다 - 줄 하나를 무엇으로 그리는가(`rowKind`), 보기 전체가 `Not supported` 인가(`notSupported`), 줄의 상태 글,
// Add 창의 명령 미리보기와 칸 점검. 미리보기는 보이기만 하는 글이다 - 실제 명령은 서버가 고른 값으로 다시 짓고 다시 잰다.
import { appsErrorLine, NOT_REACHABLE } from './catalogView.js'

const str = (v, fallback = '') => (typeof v === 'string' ? v : fallback)
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {})
const httpUrl = (v) => {
  try {
    const u = new URL(str(v))
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : ''
  } catch { return '' }
}
const urls = (v) => (Array.isArray(v) ? v.map(httpUrl).filter(Boolean) : [])
const humanize = (text) => {
  const t = str(text).replace(/[_-]+/g, ' ').trim()
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : ''
}

export const NATIVE_STATES = Object.freeze(['available', 'added', 'plugin', 'elsewhere', 'conflict', 'unavailable'])
const STATUSES = new Set(['connected', 'needs_auth', 'failed', 'configured', 'disabled', 'pending', 'unknown'])
const OP_KINDS = new Set(['run', 'edit', 'terminal'])
const OPTION_KINDS = new Set(['choice', 'text', 'folder'])

// ── 서버 문서 ────────────────────────────────────────────────────────────────

// 고르는 칸의 한 갈래 - 서버는 `{ id, label, value }` 로 낸다(backend/native_apps.py 의 `Option.to_json`): 보내는 값은 `id` 이고 `value` 는 그 갈래가 고르는
// 서버 주소다(Linear 의 읽기 전용 · 쓰기 끝점). `id` 없는 `{ value, label, url }` 과 글 하나(`read`)도 읽는다
function choiceOf(raw) {
  if (typeof raw === 'string') return raw ? { value: raw, label: humanize(raw), url: '' } : null
  const c = obj(raw)
  const id = str(c.id)
  const value = id || str(c.value)
  const url = httpUrl(c.url) || (id ? httpUrl(c.value) : '')
  return value ? { value, label: str(c.label) || humanize(value), url } : null
}

/** Add 창의 칸 하나 `{ id, kind, label, default, choices, pattern, required }`. 모르는 종류 · 갈래 없는 고르기는 null. 이 엔진이 못 읽는 `pattern` 은 서버에만 맡긴다. */
export function nativeOption(raw) {
  const o = obj(raw)
  const id = str(o.id)
  if (!id || !OPTION_KINDS.has(o.kind)) return null
  const choices = o.kind === 'choice' && Array.isArray(o.choices) ? o.choices.map(choiceOf).filter(Boolean) : []
  if (o.kind === 'choice' && !choices.length) return null
  let pattern = null
  if (typeof o.pattern === 'string' && o.pattern) {
    try { pattern = new RegExp(o.pattern) } catch { pattern = null }
  }
  const fallback = o.kind === 'choice' ? choices[0].value : ''
  const preset = str(o.default)
  const valid = o.kind !== 'choice' || choices.some((c) => c.value === preset)
  return { id, kind: o.kind, label: str(o.label) || humanize(id), default: preset && valid ? preset : fallback, choices, pattern, required: o.required === true }
}

const signInOf = (v) => {
  const s = obj(v)
  return s.kind === 'terminal' || s.kind === 'note' ? { kind: s.kind, preview: str(s.preview), note: str(s.note) } : null
}
const opOf = (v) => {
  const o = obj(v)
  return OP_KINDS.has(o.kind) ? { kind: o.kind, preview: str(o.preview), downloads: str(o.downloads), note: str(o.note) } : null
}
const ISOLATIONS = new Set(['strips', 'keeps'])
// Claude Code 는 플러그인이 든 서버를 `plugin:<플러그인>:<서버>` 로 부른다(backend/harness_inventory/claude.py) - 서버가 플러그인 이름을 따로 주지 않으면 그 꼴에서 읽는다
const pluginFromName = (name) => {
  const m = /^plugin:([^:]+):/.exec(name)
  return m ? m[1] : ''
}

/** 앱 한 줄. `app` 이 없으면 null. `status` 는 마지막 연결 확인의 상태가 먼저고, 없으면 설정 층의 상태다(서버가 고른다). */
export function nativeApp(raw) {
  const a = obj(raw)
  const app = str(a.app)
  if (!app) return null
  const name = str(a.name) || app
  return {
    app,
    state: NATIVE_STATES.includes(a.state) ? a.state : 'unavailable',
    name,
    reason: str(a.reason),
    signIn: signInOf(a.sign_in),
    status: STATUSES.has(a.status) ? a.status : null,
    detail: str(a.detail),
    options: (Array.isArray(a.options) ? a.options : []).map(nativeOption).filter(Boolean),
    add: opOf(a.add),
    remove: opOf(a.remove),
    docs: urls(a.docs),
    plugin: str(a.plugin) || pluginFromName(name),
  }
}

/** 에이전트 하나의 보기. `apps` 는 앱 id -> 줄(`nativeApp`)이다. */
export function nativeView(raw) {
  const v = obj(raw)
  const route = obj(v.route)
  const live = obj(v.live)
  const apps = new Map()
  for (const a of Array.isArray(v.apps) ? v.apps : []) {
    const n = nativeApp(a)
    if (n && !apps.has(n.app)) apps.set(n.app, n)
  }
  return {
    agentId: str(v.agent_id),
    supported: v.supported === true,
    family: str(v.family),
    harnessName: str(v.harness_name),
    reason: str(v.reason),
    route: { name: str(route.name), docs: urls(route.docs), checked: str(route.checked), cli: str(route.cli), where: str(route.where) },
    isolated: v.isolated === true,
    // 격리 실행이 이 앱들을 걷는가(`strips`) · 그래도 싣는가(`keeps`) · 상속 모드(null). 옛 서버는 `isolated` 만 준다
    isolation: ISOLATIONS.has(v.isolation) ? v.isolation : (v.isolated === true ? 'strips' : null),
    live: { available: live.available === true, checkedAt: str(live.checked_at) || null, error: str(live.error) },
    error: str(v.error),
    apps,
  }
}

// ── 줄 고르기 ────────────────────────────────────────────────────────────────

/**
 * 목록의 줄 하나(`agentAppSections` 의 `{ id, app, connection }`)를 무엇으로 그리는가:
 *   connection  다리로 이미 이은 앱 - 지금의 연결 줄(ConnectionRow)
 *   native      이 에이전트의 자기 설정으로 넣고 빼는 앱(NativeRow)
 *   bridge      다리가 닿는 에이전트의 다리로 잇는 앱 - `Connect` 줄(AvailableRow)
 *   none        어느 길도 없는 앱 - 흐린 `Not available` 줄
 * `nv` 가 없으면(이 판에 라우트가 없다 · 아직 못 읽었다) 오늘의 목록이다: 연결이 아닌 줄은 모두 `bridge` 이고 `Connect` 는 닿는가로 화면이 정한다.
 * `relay` 는 Chat 이 이 에이전트를 돌리고 그 Chat 에 다리의 앱을 중계로 싣는 판이다(D661 - `chatRelays`). Chat 의 특화 에이전트 세션은 그
 * 에이전트 자기 설정의 앱을 싣지 않으므로(D657 4 · D661 「대체」) 아직 넣지 않은 앱(`available`)은 다리가 닿으면 `bridge` 다 - 자기 설정의 `Add` 는 그 CLI 의 설정 파일
 * (상속 하네스면 주인의 실제 설정)에 적을 뿐 Chat 에 닿지 않는다. 이미 자기 설정에 든 앱(added · plugin · elsewhere · conflict)은 그 줄로 남아 상태와 빼기를 보인다.
 * 다리에 붙을 수 없는 앱(`needsSetting`)도 `bridge` 다 - 그 줄이 까닭을 말하고 `Connect` 를 내지 않는다(D661 5).
 */
export function rowKind(row, nv, reachable, relay = false) {
  if (row.connection) return 'connection'
  if (!nv) return 'bridge'
  const n = nv.supported ? nv.apps.get(row.id) : null
  const bridgeable = reachable && !!row.app && row.app.available
  if (relay && bridgeable && (!n || n.state === 'available')) return 'bridge'
  if (n && n.state !== 'unavailable') return 'native'
  return bridgeable ? 'bridge' : 'none'
}

/**
 * Chat 이 이 에이전트를 돌리고 그 Chat 에 다리의 앱을 싣는가(`rowKind` 의 `relay`) - 에이전트 기록(`catalogView`)의 `chatDelivery` 가 서고 *그리고* 서버의
 * `surfaces.chat.reachable` 이 참이다. `chat_delivery` 만으로는 모자란다: 서버(`chat_engine_apps.chat_reach`)는 거절을 보기 전에 기반 드라이버로 그 칸을 채우므로
 * Chat 이 거절한 특화 에이전트(`Use in chat` 꺼짐 · 구조적 거절)도 그것을 싣는다. 그런 에이전트는 Chat 이 돌리지 않으니 D583 그대로 자기 설정의 `Add` 다.
 */
export const chatRelays = (agent) => !!agent && !!agent.chatDelivery && agent.surfaces?.chat?.reachable === true

/** 보기 전체가 `Not supported` 하나인가 - 자기 설정의 길이 없고, 다리도 닿지 않고, 다리로 이은 앱도 없다. `bridge` 는 이 에이전트의 다리 기록(없으면 null). */
export const notSupported = (nv, bridge) => !!nv && !nv.supported && !(bridge && (bridge.reachable || bridge.connections.length > 0))

/** `none` 줄의 툴팁 - 그 앱의 까닭이 먼저고, 에이전트의 까닭, 다리의 까닭 차례다. */
export function unavailableReason(row, nv, bridge) {
  const n = nv && nv.supported ? nv.apps.get(row.id) : null
  if (n && n.reason) return n.reason
  if (nv && !nv.supported && nv.reason) return nv.reason
  if (row.app && !row.app.available) return row.app.unavailableReason || 'Not available yet'
  return (bridge && bridge.reason) || NOT_REACHABLE
}

// ── 상태 ─────────────────────────────────────────────────────────────────────

// Codex 는 로그인하지 않은 앱을 상태가 아니라 이 글로 알린다(backend/harness_inventory/codex.py)
const SIGNED_OUT = 'Not signed in'

/**
 * 로그인 표시 - 로그인 터미널이 0 으로 끝난 앱은 다음 연결 확인 전까지 `Signed in` 이다. 표시는 그때의 마지막 확인 시각(`live.checkedAt`)을 쥐고,
 * 그 시각이 바뀌면(여기서든 MCP & plugins 에서든 확인이 다시 돌았다) 확인의 결과가 이긴다.
 */
export const signedInMark = (marks, app, nv) => !!nv && marks.has(app) && marks.get(app) === nv.live.checkedAt && nv.apps.get(app)?.detail !== SIGNED_OUT

const STATUS_LINE = {
  disabled: ['Off', 'unknown'],
  pending: ['Waiting for approval', 'warn'],
  needs_auth: ['Sign-in needed', 'warn'],
  failed: ["Can't connect", 'err'],
}

/** 줄의 상태 점과 글 `{ label, tone }` - 아직 넣지 않은 앱은 null(상태 줄이 없다). `agentName` 은 문장 속 에이전트 이름이다. */
export function nativeStatus(n, agentName, signedIn = false) {
  if (n.state === 'plugin') return { label: n.plugin ? `Added by the ${n.plugin} plugin` : 'Added by a plugin', tone: 'info' }
  if (n.state === 'elsewhere') return { label: `Added in ${agentName} as ${n.name}`, tone: 'info' }
  if (n.state === 'conflict') return { label: `${agentName} has another server named ${n.name}`, tone: 'warn' }
  if (n.state !== 'added') return null
  if (n.status === 'disabled' || n.status === 'pending') return { label: STATUS_LINE[n.status][0], tone: STATUS_LINE[n.status][1] }
  if (n.detail === SIGNED_OUT) return { label: STATUS_LINE.needs_auth[0], tone: STATUS_LINE.needs_auth[1] }
  if (signedIn || (n.status === 'connected' && n.signIn)) return { label: 'Signed in', tone: 'ok' }
  if (n.status === 'connected') return { label: 'Added', tone: 'ok' }
  const known = STATUS_LINE[n.status]
  return known ? { label: known[0], tone: known[1] } : { label: 'Added', tone: 'info' }
}

/** `Sign in` 이 서는가 - 넣은 앱이고, 로그인 길이 있고, 연결됐다고 알려지지 않았다. */
export const canSignIn = (n, signedIn = false) => n.state === 'added' && !!n.signIn && (n.detail === SIGNED_OUT || (!signedIn && n.status !== 'connected'))

// ── Add 창 ───────────────────────────────────────────────────────────────────

/** 명령 한 줄 `{ label, text }` - 설정 파일을 고치는 길은 `Edits`, 나머지는 `Runs`. 서버 미리보기가 같은 낱말로 시작하면(`Edits ~/.kimi-code/mcp.json`) 겹치지 않게 뗀다. */
export function commandLine(op) {
  const label = op && op.kind === 'edit' ? 'Edits' : 'Runs'
  const preview = str(op && op.preview).trim()
  return { label, text: preview.startsWith(`${label} `) ? preview.slice(label.length + 1).trim() : preview }
}

/** 미리보기 속 칸의 자리표 - 서버가 아직 고르지 않은 칸을 `<folder>` · `<project ref>` 로 적는다. */
export const placeholderOf = (option) => `<${option.id.replace(/_/g, ' ')}>`

/**
 * 보이기만 하는 미리보기 - 알맞게 채운 칸의 자리표를 그 값으로 바꾸고(고르기는 갈래의 주소가 있으면 주소), 기본 갈래의 주소를 낱말 그대로 든 미리보기는 고른 갈래의
 * 주소로 바꾼다. 칸이 비었거나 틀렸으면 자리표 그대로다.
 */
export function displayPreview(preview, options, values) {
  let text = str(preview)
  for (const o of options) {
    const v = str(values[o.id]).trim()
    if (!v || optionProblem(o, v)) continue
    const picked = o.kind === 'choice' ? o.choices.find((c) => c.value === v) : null
    text = text.split(placeholderOf(o)).join(picked ? picked.url || picked.value : v)
    const base = picked ? o.choices.find((c) => c.value === o.default) : null
    if (base && base.url && picked.url) text = text.split(' ').map((t) => (t === base.url ? picked.url : t)).join(' ')
  }
  return text
}

// 서버가 폴더 칸에서 거절하는 글자(따옴표 · 셸 기호 · 제어 문자) - 화면은 같은 규칙으로 먼저 말할 뿐이고 문은 서버다
const FOLDER_SYMBOLS = /["%!^&|<>\u0000-\u001f\u007f]/

/** 칸 하나의 문제 한 줄(없으면 빈 글). 빈 칸은 문제가 아니다 - 꼭 채울 칸이 비면 `Add` 가 꺼진다(`optionsReady`). */
export function optionProblem(option, raw) {
  const v = str(raw).trim()
  if (!v) return ''
  if (option.kind === 'choice') return option.choices.some((c) => c.value === v) ? '' : 'Choose one of the options'
  if (option.kind === 'folder') {
    if (v.length > 260) return 'Use a shorter folder path'
    if (FOLDER_SYMBOLS.test(v)) return 'Remove symbols such as % or & from the folder path'
    if (/^[\\/]{2}/.test(v)) return 'Use a folder on this computer'
    if (!/^[A-Za-z]:[\\/]/.test(v) && !v.startsWith('/')) return 'Use a full path, like C:\\Projects\\notes'
    return ''
  }
  return option.pattern && !option.pattern.test(v) ? `Check the ${option.label.toLowerCase()}` : ''
}

export const initialValues = (options) => Object.fromEntries(options.map((o) => [o.id, o.default]))
export const optionsReady = (options, values) => options.every((o) => !optionProblem(o, values[o.id]) && (!o.required || str(values[o.id]).trim() !== ''))
/** `POST /api/apps/native/{agent}/{app}` 의 `options` - 채운 칸만 다듬어 싣는다. */
export const optionValues = (options, values) => Object.fromEntries(options.map((o) => [o.id, str(values[o.id]).trim()]).filter(([, v]) => v))

/** 창의 주 단추 - 넣은 뒤 이 창에서 로그인까지 이어지면 `Add and sign in`. */
export const addLabel = (n) => (n.signIn && n.signIn.kind === 'terminal' ? 'Add and sign in' : 'Add')

export const downloadsNote = (n, agentName) => (n.add && n.add.downloads ? `Downloads ${n.add.downloads} from npm the first time ${agentName} starts it.` : '')

// 쓰임마다 귀속 문장을 요구하는 마크의 공식 전문(Vercel 브랜드 지침 - 줄이지 않는다, NOTICE 와 같은 글)과 Google Drive 브랜드 지침의 예시 문장.
// 아래 넷은 2026-11-05 owner 결정(D583 의 9)으로 공식 로고를 싣는 앱이 각자의 지침에서 권하는 고지다 - NOTICE 와 같은 글이다. Slack 은 미국 밖의
// 문장(® 없이), Notion 은 예시 문장에서 허락을 받았다는 끝말("and are used here with permission")을 뺐다(받은 허락이 없다).
const VERCEL_NOTICE = 'Vercel, the Vercel design, Next.js and related marks, designs and logos are trademarks or registered trademarks of Vercel, Inc. or its affiliates in the US and other countries.'
const DRIVE_NOTICE = 'Google Drive is a trademark of Google Inc. Use of this trademark is subject to Google Permissions.'
const SLACK_NOTICE = 'Slack is a trademark and service mark of Slack Technologies, Inc., registered in the U.S. and in other countries.'
const NOTION_NOTICE = 'Notion and the Notion logo are trademarks of Notion Labs, Inc.'
const MCP_NOTICE = 'Model Context Protocol and MCP are trademarks of LF Projects, LLC.'
const PLAYWRIGHT_NOTICE = 'The Playwright logo is © Microsoft Corporation.'

/** 그 앱의 Add 창 아래에 작은 글로 서는 귀속 문장 - 로고가 크게 보이는 자리다. Filesystem 의 로고는 MCP 프로젝트의 마크다. */
export const TRADEMARKS = Object.freeze({
  vercel: VERCEL_NOTICE, 'google-drive': DRIVE_NOTICE, slack: SLACK_NOTICE, notion: NOTION_NOTICE, filesystem: MCP_NOTICE, playwright: PLAYWRIGHT_NOTICE,
})

/** 앱 창의 ⋯ 메뉴에서 `Trademark notices` 가 여는 글 - 로고가 서는 모든 앱 창의 같은 자리에서 찾는다. */
export const TRADEMARK_NOTICES = Object.freeze([
  'App logos only identify each app. They are trademarks of their owners and do not mean an endorsement or partnership.',
  VERCEL_NOTICE,
  DRIVE_NOTICE,
  SLACK_NOTICE,
  NOTION_NOTICE,
  MCP_NOTICE,
  PLAYWRIGHT_NOTICE,
])

// ── 오류 ─────────────────────────────────────────────────────────────────────

/**
 * 쓰기 실패의 한 줄. 502 는 공식 명령이 실패한 것이고 서버가 그 출력의 안전한 한 줄만 준다 - 사람이 고칠 단서라 그대로 보인다(`appsErrorLine` 은 5xx 를 일반 문구로 가린다).
 * 머리 글자는 문장 속으로 들어가며 소문자가 된다(약어 `MCP` 는 그대로).
 */
export function nativeErrorLine(e, doing) {
  const message = e && typeof e.message === 'string' ? e.message.trim() : ''
  if (e && e.status === 502 && message && !/[\r\n]/.test(message)) {
    const reason = message.length > 120 ? `${message.slice(0, 119)}…` : message
    return `Couldn't ${doing} — ${/^[A-Z][a-z]/.test(reason) ? reason.charAt(0).toLowerCase() + reason.slice(1) : reason}`
  }
  return appsErrorLine(e, doing)
}
