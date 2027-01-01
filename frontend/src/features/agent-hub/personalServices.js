// Agent Hub 의 `Personal Agents` 구역 - 클라우드 개인 에이전트(`CLOUD_SERVICES`)와 등록된 줄의 순수 모델. 화면(PersonalAgents · PersonalConnect ·
// PersonalAgentDetail)은 그리기만 한다.
//
// 클라우드에서 도는 개인 에이전트는 이 PC 의 명령을 못 돌리고 공개 HTTPS 의 원격 MCP 만 붙일 수 있다. 그래서 Nabla 쪽에는 `personal` 연결 하나와 그 연결의 열쇠(D201)가 있고,
// 사람이 켠 원격 게이트웨이(`nabla mcp serve-remote`, D496 · D553)가 공개 이름 하나(`mcp.nablanous.com`)의 역방향 프록시 뒤에서 `/mcp` 하나만 낸다(기본 꺼짐 - Nabla 는 켜지 않는다).
// 그 입구는 구역(`tenant`)이 있는 연결만 받는다 - Providers 의 봇 창(connect/BotConnect.jsx)이 만드는 연결은 연결 id 를 구역으로 갖는다(클라우드 에이전트마다 기억이 갈린다).
// 이 모듈은 서버가 주는 연결 · 열쇠 · 마지막 연락 · 개요(`GET /api/connections`, `GET /api/connections/{id}/key`,
// `GET /api/personal-agents?view=overview`, `GET /api/connect/pc-home/callers`)로 카드와 연결 창의 상태를 만든다.
// 설정이 끝난 것만으로는 `Connected` 로 세지 않고, 비서가 실제로 Nabla 를 한 번 이상 부른 시각(`lastContactAt`)이 있을 때만 이어졌다고 말한다.
// 판정은 순수 함수라 node 시험(tests/surface/test_personal_agent_card_logic.py · frontend/tests/node/personal-contact.test.mjs)이 표로 잰다.
import { CHECKS_STOPPED_LABEL, assistantCheckState, hasCheckFields } from '../../lib/assistantChecks.js'
import { botService, oauthReady as botOauthReady } from '../../lib/botServices.js'
import { pictureUrl } from '../../lib/botPicture.js'
import { FALLBACK_NAME, NO_CONTACT, SERVICE_LABELS, contactInfo, latestContact, personalCard } from '../../lib/personalAgent.js'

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

// ── 등(lamp) · 상태 · 마지막 연락 ───────────────────────────────────────
// `Connected` 는 이 PC 쪽 설정이 끝났고 비서가 실제로 Nabla 를 한 번 이상 부른 뒤에만 켜진다. 설정은 끝났지만 아직 호출이 없으면 `No contact yet` 이다.
// 상태(`state`)는 상세의 짧은 줄(`STATE_LINES`)과 카드의 `data-state` 가 쓴다: revoked · unavailable · not_connected · no_tenant · no_key · no_sign_in · unknown ·
// not_registered · reporting_off · connected. `unknown` 은 개요(등록)를 아직 못 읽었다는 뜻이다 - 그때 "등록 없음" 이라고도 "연결됨" 이라고도 말하지 않는다. 클라우드 셋은 공개 게이트웨이로만 붙으므로 구역(`tenant`)이 없는 연결은 꺼진다 - 그 입구가 구역 없는 연결을 거절한다(D553).
export const LAMP = Object.freeze({
  on: Object.freeze({ on: true, tone: 'ok', label: 'Connected' }),
  waiting: Object.freeze({ on: false, tone: 'idle', label: NO_CONTACT }),
  off: Object.freeze({ on: false, tone: 'unknown', label: 'Not connected' }),
})

/** 마지막 연락 시각 → 화면 한 줄(`Last contact 5m ago` · `No contact yet`). */
export const contactWord = (iso, now = Date.now()) => contactInfo(iso, now).text

/** PC Home 원격 호출자 목록 가운데 이 고정 서비스 자리에 속하는 비서의 가장 늦은 연락 시각(없으면 null). */
export function matchingCallerContact(serviceId, callers) {
  if (!serviceId || !Array.isArray(callers)) return null
  const stamps = []
  for (const caller of callers) {
    if (!caller || typeof caller !== 'object') continue
    const place = own(PLACES, caller.service) || caller.id
    if (place !== serviceId && caller.id !== serviceId) continue
    stamps.push(caller.last_seen_at)
    if (Array.isArray(caller.bots)) {
      for (const bot of caller.bots) stamps.push(bot?.last_seen_at)
    }
  }
  return latestContact(...stamps)
}

/** 호스팅 주소로 부른 비서(PC Home 의 호출자)의 마지막 연락 시각 — 이 PC 에 연결 문서가 없어도 실제로 이어져 있다. */
export function hostedContactOf({ row = null, service = null, live = null, matchService = false } = {}) {
  const connId = row?.connection || service?.connection || null
  const direct = connId && Array.isArray(live?.pcHomeCallers)
    ? live.pcHomeCallers.find((caller) => caller?.id === connId)
    : null
  const directAt = direct
    ? latestContact(direct.last_seen_at, ...(Array.isArray(direct.bots) ? direct.bots.map((b) => b?.last_seen_at) : []))
    : null
  return latestContact(directAt, matchService && service?.id ? matchingCallerContact(service.id, live?.pcHomeCallers) : null)
}

/** 비서 줄 하나의 마지막 연락 시각 — 개요 · 연결 연락표 · PC Home 호출자 가운데 가장 늦은 유효 시각. */
export function lastContactOf({ row = null, service = null, live = null, pcCaller = null, bot = null, matchService = false } = {}) {
  if (pcCaller) return latestContact(bot ? bot.last_seen_at : pcCaller.last_seen_at)
  const connId = row?.connection || service?.connection || null
  return latestContact(row?.last_contact_at, row?.last_report_at, connId ? live?.contacts?.[connId] : null, hostedContactOf({ row, service, live, matchService }))
}

/** 여러 출처(개요 · 연결 확인표 · PC Home 호출자)의 정기 확인 정보에서 최신 값을 추린다. */
function pickLatestCheck(candidates) {
  let supported = false
  let lastCheckAt = null
  let bestMs = -Infinity
  let checksEverySeconds = null
  for (const item of candidates) {
    if (!item || typeof item !== 'object') continue
    if (item.supported) supported = true
    const raw = item.lastCheckAt
    const ms = typeof raw === 'string' && raw ? Date.parse(raw) : NaN
    const every = typeof item.checksEverySeconds === 'number' && Number.isFinite(item.checksEverySeconds) && item.checksEverySeconds > 0
      ? item.checksEverySeconds : null
    if (Number.isFinite(ms)) {
      if (ms > bestMs) {
        bestMs = ms
        lastCheckAt = raw
        checksEverySeconds = every
      } else if (ms === bestMs && checksEverySeconds === null && every !== null) {
        checksEverySeconds = every
      }
    }
  }
  return { supported, lastCheckAt, checksEverySeconds }
}

/** 호스팅 주소로 부른 PC Home 호출자 가운데 이 비서에 해당하는 정기 확인 정보. */
function hostedCheckOf({ row = null, service = null, live = null, matchService = false } = {}) {
  const callers = Array.isArray(live?.pcHomeCallers) ? live.pcHomeCallers : []
  if (!callers.length) return { supported: false, lastCheckAt: null, checksEverySeconds: null }
  const connId = row?.connection || service?.connection || null
  const matched = []
  for (const caller of callers) {
    if (!caller || typeof caller !== 'object') continue
    const direct = Boolean(connId && caller.id === connId)
    const byService = Boolean(matchService && service?.id && ((own(PLACES, caller.service) || caller.id) === service.id || caller.id === service.id))
    if (!direct && !byService) continue
    matched.push({
      supported: hasCheckFields(caller),
      lastCheckAt: caller.last_check_at ?? null,
      checksEverySeconds: caller.checks_every_seconds ?? null,
    })
  }
  return pickLatestCheck(matched)
}

/** 비서 줄 하나의 정기 확인 원자료(`supported` · `lastContactAt` · `lastCheckAt` · `checksEverySeconds`). 옛 서버는 `supported: false` 다. */
export function checkDataOf({ row = null, service = null, live = null, pcCaller = null, bot = null, matchService = false } = {}) {
  const lastContactAt = lastContactOf({ row, service, live, pcCaller, bot, matchService })
  if (pcCaller) {
    const botHas = hasCheckFields(bot)
    const callerHas = hasCheckFields(pcCaller)
    return {
      supported: botHas || callerHas,
      lastContactAt,
      lastCheckAt: botHas ? (bot.last_check_at ?? null) : (callerHas ? (pcCaller.last_check_at ?? null) : null),
      checksEverySeconds: botHas ? (bot.checks_every_seconds ?? null) : (callerHas ? (pcCaller.checks_every_seconds ?? null) : null),
    }
  }
  const connId = row?.connection || service?.connection || null
  const checksMap = live?.checks && typeof live.checks === 'object' ? live.checks : null
  const connCheck = checksMap && connId ? own(checksMap, connId) : null
  const picked = pickLatestCheck([
    row ? { supported: hasCheckFields(row), lastCheckAt: row.last_check_at ?? null, checksEverySeconds: row.checks_every_seconds ?? null } : null,
    checksMap ? { supported: true, lastCheckAt: connCheck?.last_check_at ?? null, checksEverySeconds: connCheck?.checks_every_seconds ?? null } : null,
    hostedCheckOf({ row, service, live, matchService }),
  ])
  return { ...picked, lastContactAt }
}

/** 상태 · 실제 호출 · 정기 확인 끊김 여부 → 등. `connected` 이고 실제로 Nabla 를 부른(`contacted`) 때만 켜지며, 정기 확인이 끊겼을 때만 경고(`Checks stopped`)가 선다. */
export const lampOf = (state, cloud = false, access = null, contacted = false, checksStopped = false) => {
  if (state !== 'connected') return LAMP.off
  if (access?.reconnect) return { on: false, tone: 'warn', label: 'Reconnect required' }
  if (!contacted) return LAMP.waiting
  if (checksStopped) return { on: true, tone: 'warn', label: CHECKS_STOPPED_LABEL }
  return LAMP.on
}

/**
 * 연결 확인 창의 단계:
 *   revoked   — 철회된 연결
 *   reconnect — OAuth 재연결이 필요함
 *   connected — 실제로 Nabla 를 한 번 이상 불렀고 지금도 부를 수 있음: 이 PC 의 연결이 `connected` 이거나 호스팅 주소로 불렀다(`hosted`).
 *               보고를 껐거나 로그인 설정이 없는 연결은 옛 기록이 있어도 이어진 것이 아니다
 *   waiting   — 설정이 끝났거나 사용자가 연결을 시작해 첫 호출을 기다리는 중
 *   idle      — 아직 연결을 시작하지 않았고 호출도 없음
 */
export function connectPhase({ state = 'not_connected', lastContactAt = null, hosted = false, started = false, revoked = false, reconnect = false } = {}) {
  if (revoked || state === 'revoked') return 'revoked'
  if (reconnect) return started ? 'waiting' : 'reconnect'
  if (latestContact(lastContactAt) && (state === 'connected' || hosted)) return 'connected'
  if (state === 'connected' || started) return 'waiting'
  return 'idle'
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
export function personalEntries(rows, live = null, { cloud = true, rowsKnown = true, now = Date.now() } = {}) {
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
    const check = checkDataOf({ row, service, live })
    const { lastContactAt } = check
    const stopped = assistantCheckState(check, now).stopped
    entries.push({ key: service.connection, service, row, check,
      card: { key: service.connection, name: named !== FALLBACK_NAME ? named : service.name, face: null, logo: service.id, state, lastContactAt,
        lamp: lampOf(state, true, live?.remote?.access?.[service.connection], Boolean(lastContactAt), stopped) } })
  }
  for (const row of list) {
    if (own(CLOUD_BY_CONNECTION, row.connection)) continue            // 위의 서비스 줄이 대신 그린다 - 클라우드 셋을 아직 안 세우는 동안에는 그리지 않는다(지울 수 있는 줄이 되지 않게)
    const card = personalCard(row)
    const state = connectionState(null, { row, connection: live?.connections?.[row.connection] || null, rowsKnown })
    const check = checkDataOf({ row, live })
    const { lastContactAt } = check
    const stopped = assistantCheckState(check, now).stopped
    entries.push({ key: row.connection, service: null, row, check, card: { key: card.key, name: card.name, face: card.face, logo: null, state, lastContactAt,
      lamp: lampOf(state, Boolean(live?.connections?.[row.connection]?.tenant), live?.remote?.access?.[row.connection], Boolean(lastContactAt), stopped) } })
  }
  return entries
}

/**
 * PC Home 을 통해 이 PC 에 연결된 원격 봇들(`GET /api/connect/pc-home/callers`)을 Agent Hub 의 개인 에이전트 줄로 바꾼다.
 * 이미 로컬 연결 목록에 같은 id 가 있는 줄은 겹치지 않게 뺀다. `bots` 를 켜면 연결 하나를 나눠 쓰는 봇들(D775 - Grok Bot 의 봇마다)의 줄이 그 연결의 줄 바로 뒤에 선다.
 */
export function pcHomeCallerEntries(callers, existingEntries = [], { bots = false, now = Date.now() } = {}) {
  const list = Array.isArray(callers) ? callers : []
  const taken = new Set((Array.isArray(existingEntries) ? existingEntries : []).map((e) => e?.key))
  const out = []
  for (const caller of list) {
    if (!caller || typeof caller !== 'object' || typeof caller.id !== 'string' || !caller.id) continue
    if (taken.has(caller.id)) continue
    const key = `pc-caller:${caller.id}`
    const name = typeof caller.name === 'string' && caller.name.trim() ? caller.name.trim() : caller.id
    const svc = typeof caller.service === 'string' && caller.service.trim() ? caller.service.trim() : 'other'
    const check = checkDataOf({ pcCaller: caller })
    const { lastContactAt } = check
    const stopped = assistantCheckState(check, now).stopped
    const entry = {
      key,
      service: null,
      row: null,
      pcCaller: caller,
      check,
      card: {
        key: caller.id,
        name,
        face: null,
        logo: svc !== 'other' ? svc : null,
        picture: pictureUrl(caller.picture),
        state: 'connected',
        lastContactAt,
        lamp: lampOf('connected', true, null, Boolean(lastContactAt), stopped),
      },
    }
    out.push(entry)
    for (const bot of bots && Array.isArray(caller.bots) ? caller.bots : []) {
      if (typeof bot?.id !== 'string' || typeof bot.name !== 'string' || !bot.name.trim()) continue
      const botCheck = checkDataOf({ pcCaller: caller, bot })
      const botContactAt = botCheck.lastContactAt
      const botStopped = assistantCheckState(botCheck, now).stopped
      out.push({ ...entry, key: `${key}:${bot.id}`, bot, check: botCheck,
        card: { ...entry.card, key: `${caller.id}:${bot.id}`, name: bot.name.trim(), picture: pictureUrl(bot.picture), lastContactAt: botContactAt,
          lamp: lampOf('connected', true, null, Boolean(botContactAt), botStopped) } })
    }
  }
  return out
}

/** 개인 에이전트의 줄 전부 - PC Home 으로 붙은 원격 봇(Duet · Cursor 등)이 먼저 서고 이 PC 의 연결이 뒤따른다. `rows` 는 개요의 줄, `live` 는 usePersonalConnections() 의 결과다 */
export function personalList(rows, live, rowsKnown, { now = Date.now() } = {}) {
  const own = personalEntries(rows, live.connections ? live : null, { cloud: live.loaded, rowsKnown, now })
  return [...pcHomeCallerEntries(live.pcHomeCallers, own, { bots: true, now }), ...own]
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
