// Agent Hub 의 `Personal Agents` 구역 - 서버의 읽기 전용 개요(`GET /api/personal-agents?view=overview`, `reports.agent_overview`)를 카드 · 상세가 그릴 모양으로 바꾼다.
// 순수 함수라 node 시험(tests/surface/test_personal_agent_card_logic.py)이 표로 잰다. 서버가 주지 않는 것(열쇠 · 담당 업무 · 폴더 경로)은 여기도 모른다.
// 표 조회는 소유 속성만 본다(`own`) - 서비스 이름은 서버가 정한 소문자 글이라 `constructor` 도 올 수 있고, 그것이 객체의 상속 속성으로 읽히면 글자 대신 함수가 그려진다.
// 카드에는 얼굴 · 이름 · 상태등 하나만 선다(D634) - 상태 · 마지막 보고 · 권한 상한의 글은 상세(PersonalAgentDetail)의 몫이고 등의 판정은 personalServices.connectionState 다.
import { fmtClock, humanizeId, relTime } from './format.js'

const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

/** 서비스 → 사람이 읽는 이름. 서버의 `reports.SERVICES` 여섯을 모두 덮고(시험이 대조한다) 연결에 적힌 서비스 이름(chatgpt · claude · gemini)도 읽는다. */
export const SERVICE_LABELS = {
  dot: 'Dots', 'grok-bot': 'Grok Bot', spark: 'Gemini Spark', 'claude-scheduled': 'Claude scheduled tasks', 'claude-duet': 'Duet', hermes: 'Hermes', other: 'Other service',
  chatgpt: 'ChatGPT', claude: 'Claude', cursor: 'Cursor', gemini: 'Gemini', muse: 'Muse',
}

// 서버가 비서에 붙이는 이름(backend/assistants.py 의 TITLES). 다른 컴퓨터의 주소는 여기서 찾을 수 없다.
export const TITLES = {
  'grok-bot': 'Grok Bot', dot: 'ChatGPT dot', muse: 'Meta Muse', 'claude-duet': 'Claude Duet',
  gemini: 'Gemini', chatgpt: 'ChatGPT', claude: 'Claude',
}

export function serviceOfName(name) {
  if (typeof name !== 'string') return null
  const base = name.trim().replace(/ \d+$/, '').toLowerCase()
  for (const table of [TITLES, SERVICE_LABELS]) {
    for (const [service, title] of Object.entries(table)) {
      if (service !== 'other' && title.toLowerCase() === base) return service
    }
  }
  return null
}

/** 얼굴(`AgentAvatar` 의 `agentRef`) - 벤더 마크가 분명한 서비스만. 나머지는 중립 마크로 그려진다(D198 - 모르는 얼굴을 지어내지 않는다). */
export const SERVICE_FACE = { hermes: 'hermes', 'claude-scheduled': 'claude', spark: 'gemini' }
/** 서비스 이름 -> 벤더 마크의 하네스 id(없으면 null). */
export const serviceFace = (service) => own(SERVICE_FACE, service) || null

/** 개요의 상태 - 서버의 `reports.OVERVIEW_STATUSES` 와 같은 셋이다. 모르는 상태의 줄은 버린다(`personalRows`). */
export const STATUSES = Object.freeze(['active', 'reporting_off', 'revoked'])

const CAP_HINT = {
  plan: 'Permission cap: plan. Teams this agent drafts, and tasks you delegate from its reports, can only read.',
  edits: 'Permission cap: edits. Teams this agent drafts, and tasks you delegate from its reports, may change files in a work folder.',
}

// 권한 상한 표지의 글(S28) — 서버 어휘(`plan` · `edits`)를 사람 말로. 풀이(CAP_HINT)는 툴팁에 그대로 둔다.
const CAP_WORD = { plan: 'Read-only', edits: 'Can edit files' }

/** 권한 상한(서버 어휘 `plan` · `edits`) → `{ text, title }`. 모르는 값이면 null. 연결 문서의 `allow.max_permission` 도 같은 어휘다. */
export function capChip(maxPermission) {
  const hint = own(CAP_HINT, maxPermission)
  return hint ? { text: own(CAP_WORD, maxPermission), title: hint } : null
}

// 이름이 비었거나 서버가 연결 id 를 대신 채웠을 때(연결 id 를 그리지 않는다 - 카드의 key 와 `data-personal-agent` 는 그대로 연결 id 다)
export const FALLBACK_NAME = 'Personal agent'

/** 그림이 없는 개인 에이전트의 머리글자 표지 - 낱말 둘의 첫 글자(`Old bot` -> `OB`), 낱말 하나면 첫 글자, 글자나 숫자가 없으면 `?`. */
export function initials(name) {
  const words = String(name ?? '').trim().split(/\s+/).map((w) => w.match(/[\p{L}\p{N}]/u)?.[0] || '').filter(Boolean)
  return words.length ? words.slice(0, 2).join('').toUpperCase() : '?'
}

/** `Personal Agents` 구역 제목의 툴팁 - 카드마다 붙던 `Personal` 표지의 풀이였다(D524 로 표지는 걷었다) */
export const SECTION_HINT = 'A personal agent runs on its own service or schedule and reports to Nabla over MCP - Nabla does not run it'

/** 응답 → 그릴 줄. 모양이 틀린 줄(연결 id 가 없거나 모르는 상태)은 버린다 - 옛 서버가 선택자를 몰라 개요 대신 문서 목록을 주면 전부 버려져 등록된 줄이 없다. */
export function personalRows(data) {
  const rows = Array.isArray(data?.personal_agents) ? data.personal_agents : []
  return rows.filter((r) => r && typeof r === 'object' && typeof r.connection === 'string' && r.connection && STATUSES.includes(r.status))
}

export const NO_CONTACT = 'No contact yet'

/** ISO 시각 가운데 유효한 가장 늦은 시각을 돌려준다(없으면 null). */
export function latestContact(...stamps) {
  let best = null
  let bestMs = -Infinity
  for (const raw of stamps) {
    if (typeof raw !== 'string' || !raw) continue
    const ms = Date.parse(raw)
    if (!Number.isFinite(ms)) continue
    if (ms > bestMs) {
      bestMs = ms
      best = raw
    }
  }
  return best
}

/** 마지막으로 Nabla 를 부른 시각 → `{ contacted, text, title, at }`. 부른 적이 없으면 `No contact yet`. */
export function contactInfo(iso, now = Date.now()) {
  const at = latestContact(iso)
  const rel = at ? relTime(at, now) : ''
  return rel
    ? { contacted: true, text: `Last contact ${rel}`, title: `Last contact ${fmtClock(at)}`, at }
    : { contacted: false, text: NO_CONTACT, title: 'This agent has not called Nabla yet', at: null }
}

/**
 * 개요의 줄 하나가 그릴 값 - 카드는 `key` · `name` · `face` · `contact` 를 쓰고 상세가 나머지(만든 곳 · 권한 상한 · 마지막 보고 · 등록 · 런타임)를 쓴다.
 * 마지막 연락(`lastContactAt`)은 보고뿐 아니라 어떤 도구든 Nabla 를 부른 시각(`last_contact_at` · `contact` · `last_report_at` 중 최신)이다.
 * `registered` 가 없는 옛 줄은 등록된 것으로 읽는다(그 칸이 생기기 전의 서버).
 */
export function personalCard(row, { contact = null, now = Date.now() } = {}) {
  // 서버는 에이전트 문서가 아직 없는 연결의 이름을 연결 id 로 채워 보낸다(`reports.agent_overview`) - 그 글은 이름이 아니라 id 이므로 빈 이름과 같게 본다
  const given = typeof row.name === 'string' ? row.name.trim() : ''
  const name = given && given !== row.connection ? given : FALLBACK_NAME
  const kind = own(SERVICE_LABELS, row.service) || (typeof row.service === 'string' && row.service ? humanizeId(row.service) : SERVICE_LABELS.other)
  const when = row.last_report_at ? relTime(row.last_report_at, now) : ''
  const lastContactAt = latestContact(row.last_contact_at, contact, row.last_report_at)
  return {
    key: row.connection,
    name,
    kind,
    face: serviceFace(row.service),
    last: when
      ? { text: when, title: `Last report received ${fmtClock(row.last_report_at)}` }
      : { text: 'No reports yet', title: 'This agent has not sent Nabla a report yet' },
    lastContactAt,
    contact: contactInfo(lastContactAt, now),
    cap: capChip(row.max_permission),
    registered: row.registered !== false,
    runtimeAgent: typeof row.runtime_agent === 'string' && row.runtime_agent ? row.runtime_agent : null,
  }
}
