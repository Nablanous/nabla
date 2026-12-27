// Agent Hub 의 `Personal Agents` 구역 - 클라우드 개인 에이전트(`CLOUD_SERVICES`)와 등록된 줄의 순수 모델. 화면(PersonalAgents · PersonalConnect ·
// PersonalAgentDetail)은 그리기만 한다.
//
// 클라우드에서 도는 개인 에이전트는 이 PC 의 명령을 못 돌리고 공개 HTTPS 의 원격 MCP 만 붙일 수 있다. 그래서 Nabla 쪽에는 `personal` 연결 하나와 그 연결의 열쇠(D201)가 있고,
// 사람이 켠 원격 게이트웨이(`nabla mcp serve-remote`, D496 · D553)가 공개 이름 하나(`mcp.nablanous.com`)의 역방향 프록시 뒤에서 `/mcp` 하나만 낸다(기본 꺼짐 - Nabla 는 켜지 않는다).
// 그 입구는 구역(`tenant`)이 있는 연결만 받는다 - Providers 의 봇 창(connect/BotConnect.jsx)이 만드는 연결은 연결 id 를 구역으로 갖는다(클라우드 에이전트마다 기억이 갈린다).
// 이 모듈은 서버가 이미 주는 것만 읽어 카드의 상태를 만든다: 연결 문서(`GET /api/connections`), 열쇠 상태(`GET /api/connections/{id}/key` -
// 발급 · 회전 시각뿐, 원문 · 해시 없음), 개인 에이전트 개요(`GET /api/personal-agents?view=overview`). 새 라우트 · 새 저장 칸은 없다.
//
// Nabla 는 에이전트가 열쇠를 썼는지 알지 못한다(게이트웨이는 별도 프로세스이고 마지막 사용 시각이 어디에도 남지 않는다). 그래서 카드의 등(`connectionState`)은 "이 PC 쪽 설정이
// 끝났다" 이지 "방금 통신했다" 가 아니다(D634 - 새 추적을 더하지 않는다. 게이트웨이의 인증 길에 쓰기를 넣으면 신뢰 경계가 바뀐다).
// 판정은 순수 함수라 node 시험(tests/surface/test_personal_agent_card_logic.py)이 표로 잰다.
import { botService, oauthReady as botOauthReady } from '../../lib/botServices.js'
import { pictureUrl } from '../../lib/botPicture.js'
import { FALLBACK_NAME, SERVICE_LABELS, personalCard } from '../../lib/personalAgent.js'

const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

// Settings › Connections 의 봇 표(connectModel.js 의 `BOTS`)와 함께 기대는 네 값은 lib/botServices.js 한 벌이다 - 이 표의 칸 이름으로 펼친다.
const shared = (id) => {
  const bot = botService(id)
  return { id: bot.id, connection: bot.connection, connectionService: bot.service, oauth: bot.auth === 'oauth' }
}

/**
 * 연결 안내가 있는 클라우드 개인 에이전트. 순서가 화면의 순서다(D634, Gemini 는 D772). 구역에서는 이 줄들이 등록된 줄보다 먼저 선다.
 * id · connection · connectionService · oauth 는 `shared` 가 펼친 공유 값이다.
 *   connection        - 그 에이전트의 연결 id(문서 · 가이드의 관례 그대로 - 같은 id 의 연결이 이미 있으면 그것을 쓴다).
 *   connectionService - 그 연결 문서의 `service` 칸.
 *   oauth             - 로그인(OAuth)으로만 붙는 서비스 - 열쇠를 실을 수 없고, 게이트웨이 호스트에 그 연결의 OAuth 가 설정돼야 붙는다(docs/guide/remote-mcp.md 「dot」 · 「Claude Duet」).
 */
export const CLOUD_SERVICES = Object.freeze([
  { ...shared('grok-bot'), name: 'Grok Bot', maker: 'xAI' },
  { ...shared('dot'), name: 'Dots', maker: 'OpenAI' },
  { ...shared('muse'), name: 'Muse', maker: 'Meta' },
  { ...shared('claude-duet'), name: 'Duet', maker: 'Anthropic' },
  { ...shared('gemini'), name: 'Gemini', maker: 'Google' },
])

export const CLOUD_BY_ID = Object.freeze(Object.fromEntries(CLOUD_SERVICES.map((s) => [s.id, s])))
const CLOUD_BY_CONNECTION = Object.freeze(Object.fromEntries(CLOUD_SERVICES.map((s) => [s.connection, s])))
// 비서의 서비스 → 그 비서가 서는 자리(D873). ChatGPT 의 커넥터로 붙은 것은 dot 의 자리에, claude.ai 로 붙은 것은 Duet 의 자리에 선다
const PLACES = Object.freeze({ ...Object.fromEntries(CLOUD_SERVICES.flatMap((s) => [[s.connectionService, s.id], [s.id, s.id]])), claude: 'claude-duet' })
// 정적 열쇠 호환을 받지 않는 OAuth 전용 클라우드 서비스(dot · Claude Duet · Gemini) - 예전 정적 열쇠가 있어도 연결됨으로 세지 않는다
const OAUTH_ONLY_IDS = Object.freeze({ dot: true, 'claude-duet': true, gemini: true })

/** 이 연결 id 가 고정 클라우드 서비스의 것인가 - 그 줄은 읽기 상태와 상관없이 지울 수 있는 등록된 줄이 되지 않는다(D634). 서버의 `reports.FIXED_CLOUD_CONNECTIONS` 와 같은 목록이다. */
export const isCloudConnection = (id) => Boolean(own(CLOUD_BY_CONNECTION, id))

// ── 등(lamp) · 상태 ────────────────────────────────────────────────────
// 카드에는 글이 없다(D634) - 등 하나가 초록(연결됨)이거나 꺼짐이고, 그 이름(`Connected` · `Not connected`)은 등의 접근 이름 · 툴팁이다(색만으로 뜻을 전하지 않는다).
// "연결됨" 은 이 PC 의 Nabla 쪽 설정이 끝났다는 뜻이다 - 연결이 살아 있고(철회 안 됨 · 보고 켜짐), 그 연결에 personal agent 가 등록돼 있고(없으면 `get_duties` 가
// `No personal agent is set up for this connection yet` 로 답한다), 클라우드 셋이면 공개 입구가 받는 연결(구역이 있다)이고 붙을 자격이 있다(열쇠 - dot 은 그 연결의 OAuth 설정).
// 에이전트가 방금 통신했는지는 모른다.
// 상태(`state`)는 상세의 짧은 줄(`STATE_LINES`)과 카드의 `data-state` 가 쓴다: revoked · unavailable · not_connected · no_tenant · no_key · no_sign_in · unknown ·
// not_registered · reporting_off · connected. `unknown` 은 개요(등록)를 아직 못 읽었다는 뜻이다 - 그때 "등록 없음" 이라고도 "연결됨" 이라고도 말하지 않는다. 클라우드 셋은 공개 게이트웨이로만 붙으므로 구역(`tenant`)이 없는 연결은 꺼진다 - 그 입구가 구역 없는 연결을 거절한다(D553).
export const LAMP = Object.freeze({
  on: Object.freeze({ on: true, tone: 'ok', label: 'Connected' }),
  off: Object.freeze({ on: false, tone: 'unknown', label: 'Not connected' }),
})

/** 상태 → 등. `connected` 만 켜진다. */
export const lampOf = (state, cloud = false, access = null) => {
  if (state !== 'connected') return LAMP.off
  if (access?.reconnect) return { on: false, tone: 'warn', label: 'Reconnect required' }
  return cloud ? { ...LAMP.on, label: 'Configured' } : LAMP.on
}

/**
 * 게이트웨이 호스트에 이 연결의 OAuth 가 설정돼 있는가(`GET /api/connections` 의 `remote_mcp.oauth_connections` - 서버가 살아 있고 구역이 있는 연결만 싣는다).
 * 판정은 lib/botServices.js 의 `oauthReady(bot, remote)` 한 벌이고 이것은 연결 id 로 그것을 부르는 한 줄이다 - 이름은 같고 인자 순서가 반대다(이것은 remote 가 먼저).
 * 붙는 방식을 묻지 않고 연결 id 만 보는 것은 옮기기 전과 같다. `connectionState` 는 이것을 거치지 않고 서비스의 공유 줄을 공유 판정에 바로 넘긴다.
 */
export const oauthReady = (remote, connectionId) => botOauthReady({ auth: 'oauth', connection: connectionId }, remote)

/**
 * 줄 하나의 상태(D634). service - CLOUD_SERVICES 의 한 편 또는 null(등록된 줄). row - 개요의 줄(그 연결의 것, 없으면 null).
 *   connection - 연결 문서(`GET /api/connections` 의 한 편) 또는 null.   key - 열쇠 상태 `{issued_at, rotated_at}` · 없으면 null · 못 읽었으면 undefined.
 *   known - 연결 목록을 읽었는가.   remote - `remote_mcp`(dot 의 OAuth 설정을 읽는다).   rowsKnown - 개요(등록된 줄)를 읽었는가 - 못 읽었으면 등록을 모른다(`unknown`).
 * 철회가 언제나 먼저다(사람이 한 일이다). 클라우드 셋은 연결 → 구역 → 자격(열쇠 · OAuth) → 등록 → 보고 차례로 보고, 등록된 줄은 개요의 상태와 등록만 본다 - 그 줄의 에이전트는
 * 이 PC 의 `nabla mcp --connection` 이나 자기 열쇠로 붙으므로 Nabla 가 자격을 가려 볼 수 없다.
 */
export function connectionState(service, { row = null, connection = null, key, known = true, remote = null, rowsKnown = true } = {}) {
  if (row?.status === 'revoked' || connection?.revoked_at) return 'revoked'
  if (service) {
    if (!known) return 'unavailable'
    if (!connection) return 'not_connected'
    if (!connection.tenant) return 'no_tenant'
    if (service.oauth) {
      if (!botOauthReady(botService(service.id), remote) && !(!own(OAUTH_ONLY_IDS, service.id) && key)) return 'no_sign_in'
    } else if (key === undefined) return 'unavailable'
    else if (!key) return 'no_key'
  }
  if (!rowsKnown) return 'unknown'
  if (!row || row.registered === false) return 'not_registered'
  if (row.status !== 'active') return 'reporting_off'
  return 'connected'
}

/** 상세(MCP 봇 창 · 하네스 에이전트 상세)의 짧은 줄 - 그 줄이 없으면 왜 안 되는지 모르는 상태만 말한다. 나머지(연결 · 열쇠 없음)는 단추가 말한다. */
export const STATE_LINES = Object.freeze({
  revoked: 'This connection was revoked. Create a new one with the CLI under another ID.',
  unavailable: 'Nabla could not read the connections on this computer.',
  unknown: 'Nabla has not read the registered agents yet.',
  no_tenant: 'This connection has no tenant, so the public gateway refuses it.',
  no_sign_in: 'Connects with OAuth. Set up OAuth on the gateway host first.',
  not_registered: 'Not registered in Nabla yet, so it cannot fetch duties or send reports.',
  reporting_off: 'Reporting is turned off on this connection.',
})
export const stateLine = (state) => own(STATE_LINES, state) || null

/**
 * Personal Agents 구역이 그릴 줄들 - 클라우드 셋이 표의 순서로 먼저 서고(MCP 로 붙이는 고정 서비스), 그 뒤에 개요의 줄(Hermes 따위 - 사람이 하네스로 만든 에이전트,
 * 서버의 순서 그대로)이 선다(D634). 클라우드 셋은 등록된 에이전트가 없어도 늘 선다. 그 연결 id 의 에이전트가 등록돼 있으면 개요의 줄이 그 서비스 줄을 대신 채운다.
 *   rows - `personalRows()` 를 지난 개요의 줄.   live - usePersonalConnections() 의 결과(`connections` 가 null 이면 못 읽었다 = 모름) 또는 null.
 *   cloud - 거짓이면 클라우드 셋을 아직 세우지 않는다(연결을 읽는 중 - 읽기 전의 꺼진 등이 사실처럼 번쩍이지 않게). 기본은 참이다. 그동안 클라우드 셋의 연결에 묶인 개요의 줄도
 *           세우지 않는다 - 그 줄을 등록된 줄(`service: null`)로 세우면 자격을 보지 않은 초록이 켜지고 하네스 에이전트 상세의 Remove 가 고정 연결을 철회하게 된다(PR #531 검토 P1).
 *   rowsKnown - 개요를 읽었는가(기본 참). 거짓이면 등록에 기대는 판정이 `unknown` 이다(꺼진 등).
 * 반환: `[{ key, service: 서비스 | null, row, card: { key, name, face, logo, state, lamp } }]`.
 */
export function personalEntries(rows, live = null, { cloud = true, rowsKnown = true } = {}) {
  const list = Array.isArray(rows) ? rows : []
  const known = Boolean(live?.connections)
  const byConnection = new Map(list.map((r) => [r.connection, r]))
  const entries = []
  for (const service of cloud ? CLOUD_SERVICES : []) {
    const row = byConnection.get(service.connection) || null
    const connection = known ? live.connections[service.connection] || null : null
    const key = known && connection ? live.keys?.[service.connection] : null
    const state = connectionState(service, { row, connection, key, known, remote: live?.remote, rowsKnown })
    const named = row ? personalCard(row).name : FALLBACK_NAME
    entries.push({ key: service.connection, service, row,
      card: { key: service.connection, name: named !== FALLBACK_NAME ? named : service.name, face: null, logo: service.id, state, lamp: lampOf(state, true, live?.remote?.access?.[service.connection]) } })
  }
  for (const row of list) {
    if (own(CLOUD_BY_CONNECTION, row.connection)) continue            // 위의 서비스 줄이 대신 그린다 - 클라우드 셋을 아직 안 세우는 동안에는 그리지 않는다(지울 수 있는 줄이 되지 않게)
    const card = personalCard(row)
    const state = connectionState(null, { row, connection: live?.connections?.[row.connection] || null, rowsKnown })
    entries.push({ key: row.connection, service: null, row, card: { key: card.key, name: card.name, face: card.face, logo: null, state, lamp: lampOf(state, Boolean(live?.connections?.[row.connection]?.tenant), live?.remote?.access?.[row.connection]) } })
  }
  return entries
}

/**
 * PC Home 을 통해 이 PC 에 연결된 원격 봇들(`GET /api/connect/pc-home/callers`)을 Agent Hub 의 개인 에이전트 줄로 바꾼다.
 * 이미 로컬 연결 목록에 같은 id 가 있는 줄은 겹치지 않게 뺀다. `bots` 를 켜면 연결 하나를 나눠 쓰는 봇들(D775 - Grok Bot 의 봇마다)의 줄이 그 연결의 줄 바로 뒤에 선다.
 */
export function pcHomeCallerEntries(callers, existingEntries = [], { bots = false } = {}) {
  const list = Array.isArray(callers) ? callers : []
  const taken = new Set((Array.isArray(existingEntries) ? existingEntries : []).map((e) => e?.key))
  const out = []
  for (const caller of list) {
    if (!caller || typeof caller !== 'object' || typeof caller.id !== 'string' || !caller.id) continue
    if (taken.has(caller.id)) continue
    const key = `pc-caller:${caller.id}`
    const name = typeof caller.name === 'string' && caller.name.trim() ? caller.name.trim() : caller.id
    const svc = typeof caller.service === 'string' && caller.service.trim() ? caller.service.trim() : 'other'
    const entry = {
      key,
      service: null,
      row: null,
      pcCaller: caller,
      card: {
        key: caller.id,
        name,
        face: null,
        logo: svc !== 'other' ? svc : null,
        picture: pictureUrl(caller.picture),
        state: 'connected',
        lamp: LAMP.on,
      },
    }
    out.push(entry)
    for (const bot of bots && Array.isArray(caller.bots) ? caller.bots : []) {
      if (typeof bot?.id !== 'string' || typeof bot.name !== 'string' || !bot.name.trim()) continue
      out.push({ ...entry, key: `${key}:${bot.id}`, bot, card: { ...entry.card, key: `${caller.id}:${bot.id}`, name: bot.name.trim(), picture: pictureUrl(bot.picture) } })
    }
  }
  return out
}

/** 개인 에이전트의 줄 전부 - PC Home 으로 붙은 원격 봇(Duet · Cursor 등)이 먼저 서고 이 PC 의 연결이 뒤따른다. `rows` 는 개요의 줄, `live` 는 usePersonalConnections() 의 결과다 */
export function personalList(rows, live, rowsKnown) {
  const own = personalEntries(rows, live.connections ? live : null, { cloud: live.loaded, rowsKnown })
  return [...pcHomeCallerEntries(live.pcHomeCallers, own, { bots: true }), ...own]
}

/** 아직 아무도 서지 않은 고정 서비스의 자리인가 - 누르면 연결 창이 열린다 */
const isOpenPlace = ({ service, card }) => Boolean(service) && card.lamp.tone === 'unknown'
const placeOf = ({ service, pcCaller, row }) => own(PLACES, service?.id || pcCaller?.service || row?.service)

/**
 * 홈에 세울 줄들(D775, D873). 비서마다 자리는 하나이고 차례는 `CLOUD_SERVICES` 다: 붙은 비서는 그 서비스의 자리에 서고(봇이 여럿이면 나란히), 그때 그 자리의 빈 카드는
 * 세우지 않는다 - 하나 더 붙이는 길은 Providers 에 있다. 자리가 없는 앱과 하네스 에이전트는 그 뒤에 선다. 봇마다의 줄이 있는 연결은 연결 자신의 줄을 세우지 않는다 - 같은 비서가
 * 두 번 서지 않게. 철회한 연결은 다시 쓰지 못하므로 자리를 채우지 않는다. 빠진 줄도 상세로는 열린다(고르는 쪽은 줄 전부에서 찾는다).
 */
export function shownPersonal(entries) {
  const named = new Set(entries.filter((entry) => entry.bot).map((entry) => entry.pcCaller.id))
  const list = entries.filter((entry) => entry.bot || !entry.pcCaller || !named.has(entry.pcCaller.id))
  const taken = new Set(list.filter((entry) => !isOpenPlace(entry) && entry.card.state !== 'revoked').map(placeOf))
  const order = (entry) => CLOUD_SERVICES.findIndex((service) => service.id === placeOf(entry)) >>> 0      // 자리가 없으면(-1) 맨 뒤다
  return list.filter((entry) => !isOpenPlace(entry) || !taken.has(entry.service.id)).sort((a, b) => order(a) - order(b))
}

/** 이름이 말하지 않는 앱의 이름 - 제 이름으로 선 봇(`수업 PM`)이 어느 앱의 것인지 카드의 둘째 줄이 말한다. 이름에 앱의 이름이 있으면(`Claude Duet 1`) 없다 */
export function appBehindName({ pcCaller, card }) {
  const app = pcCaller && pcCaller.service !== 'other' ? own(SERVICE_LABELS, pcCaller.service) || '' : ''
  return app && !card.name.toLowerCase().includes(app.toLowerCase()) ? app : ''
}

/** 카드와 상세가 말하는 상태 - 읽지 못한 것을 `Not connected` 라고 하지 않는다 */
export const stateWord = ({ card }) => (['unknown', 'unavailable'].includes(card.state) ? 'Not verified' : card.lamp.label)

export const CONNECT = 'Connect'
/** 이어지지 않은 카드의 둘째 줄 - 누르면 연결 창이 열리는 자리는 `Connect` 다. 아직 읽는 중인 것(`unknown`)은 말하지 않는다 */
export function offWord(entry) {
  if (entry.card.state === 'unknown') return ''
  return entry.service && !['unavailable', 'revoked'].includes(entry.card.state) ? CONNECT : stateWord(entry)
}

/** 이 대화를 한 쪽(`operator.caller`)이 그 봇인가 - 봇은 id 를 나중에 정하기도 해서 이름으로도 알아본다. */
export function isBotCaller(caller, bot) {
  const key = (name) => String(name || '').trim().toLowerCase()
  return Boolean(caller) && (caller.id === bot.id || key(caller.name) === key(bot.name))
}

/**
 * 같은 봇의 여러 계정을 Agent Hub 타일 아래 보조 줄로 구분한다.
 * 명시적 account_label 이 있으면 쓰고, 같은 이름의 봇이 둘 이상이면 seat/연결 식별자로 구분한다(메일 원문은 타일에 싣지 않는다).
 */
export function personalAccountSubtitle(entry, live = null, allEntries = []) {
  const rawLabel = entry?.pcCaller?.account_label || live?.connections?.[entry?.key]?.account_label || ''
  if (typeof rawLabel === 'string' && rawLabel.trim()) return rawLabel.trim()
  const myName = String(entry?.card?.name || '').trim().toLowerCase()
  if (!myName) return ''
  const siblings = (Array.isArray(allEntries) ? allEntries : []).filter(
    (other) => String(other?.card?.name || '').trim().toLowerCase() === myName,
  )
  if (siblings.length <= 1) return ''
  const conn = live?.connections?.[entry?.key]
  if (typeof conn?.seat_of === 'string' && conn.seat_of.trim()) return conn.seat_of.trim()
  const rawId = entry?.pcCaller?.id || entry?.card?.key || ''
  return typeof rawId === 'string' ? rawId : ''
}

// ── 연결 안내 ──────────────────────────────────────────────────────────
export const MCP_URL = 'https://mcp.nablanous.com/mcp'           // 에이전트에 넣을 주소 - 원격 MCP 의 공개 이름은 하나다(owner 결정 2026-11-02, D553)

/** 이 PC 에서 도는 에이전트가 MCP 로 붙는 명령 - 하네스 에이전트(Hermes 따위)의 상세가 보인다(`reports.setup_text` 와 같은 길이다). */
export const localMcpCommand = (connectionId) => `nabla mcp --connection ${connectionId}`
