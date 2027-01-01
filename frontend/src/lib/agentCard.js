// 에이전트 카드의 상태 한 줄과 활동 표지(2026-10-15) — 라벨 없는 점 셋(installed · login · key) 대신 막힌 것만 글로 말한다.
// 순수 함수라 node 시험(tests/surface/test_agent_card_logic.py)이 표로 잰다.
// D198 — 점이 하나 돌아왔다. 셋을 늘어놓던 옛 점이 아니라 서버 readiness 하나의 요약이다(초록 일 맡길 수 있음 · 빨강 대화 실패 ·
// 회색 연결 안 됨). 사용량 한 줄은 그 에이전트 모델에 걸리는 창으로 읽은 지금 쓸 수 있는 버킷이다(`usageBar.usableNow` 의 `fixedModel` —
// 걸리는 창이 하나라도 다 차면 막힌 한 줄이다).
// UI5 — 카드 · 행 · 점 · 상세 머리는 서버 문장이 아니라 **상태 낱말**(C5: Ready · Signed out · Key missing · Not installed · Can't connect ·
// Not checked yet)을 쓴다. 서버의 원문(`readiness.reason`)은 지우지 않고 `readinessDot().reason` 에 그대로 두어 상세의 Technical details 가 보인다.
// D769 — Agent Hub 의 카드는 얼굴 · 이름 · 하네스와 모델뿐이고, 막힌 모양의 점만 얼굴 모서리에 선다. 이 파일의 상태 한 줄 · 사용량 · 활동 표지는 상세와
// Providers 가 쓴다.
import { outerLabel } from './privateText.js'
import { accountProblem, formatResetDuration, percentText, resetMs, severityOf, spendText, usableNow } from './usageBar.js'

/** Agent Hub 바깥 줄 · 툴팁에 올릴 에이전트 이름(D703) - 계정 이름표로 적은 메일이 이름에 섞여 있어도 바깥 표면에서는 걷는다. */
export const agentOuterName = (name, fallback = '') => outerLabel(name, fallback) || fallback

// 같은 Hermes 프로필을 가리키는 중복 카드(`hermes` + 가져오기가 만든 `hermes-<24hex>`)를 한 장으로 합친다.
// 켜진 편 · Chat 에 이어진 편 · `id === 'hermes'` 순으로 대표 한 장을 남긴다.
export function isHermesRosterAgent(a) {
  return Boolean(a && (a.harness_id === 'hermes' || a.id === 'hermes' || /^hermes-[0-9a-f]{16,}$/i.test(String(a.id || ''))))
}

export function dedupeHermesBaseAgents(agents, { nameOf = (a) => a?.name || a?.id || '', inChat = () => false, excludeNames = null } = {}) {
  const list = Array.isArray(agents) ? agents : []
  const excluded = excludeNames instanceof Set ? excludeNames : new Set()
  const keyOf = (a) => String(nameOf(a) || '').trim().toLowerCase()
  const score = (a) => (a.enabled !== false ? 8 : 0) + (inChat(a) ? 4 : 0) + (a.id === 'hermes' ? 2 : 0)
  const best = new Map()
  for (const a of list) {
    if (!isHermesRosterAgent(a)) continue
    const k = keyOf(a)
    if (!k || excluded.has(k)) continue
    const prev = best.get(k)
    if (!prev || score(a) > score(prev)) best.set(k, a)
  }
  const seen = new Set()
  return list.filter((a) => {
    if (!isHermesRosterAgent(a)) return true
    const k = keyOf(a)
    if (!k) return true
    if (excluded.has(k)) return false
    if (best.get(k) !== a || seen.has(k)) return false
    seen.add(k)
    return true
  })
}

/** 홈 카드의 툴팁(D703 · D708) - 이름 뒤에 카드가 말하지 않는 것(메타 · 상태 낱말)을 겹치지 않게 ` · ` 로 잇는다. 조각마다 바깥 이름으로 거르므로
 *  사람이 지은 모델 이름 · 계정 이름표 · 엔진 꼬리표에 든 주소는 툴팁에 실리지 않는다(그 조각의 주소만 걷고, 남는 글이 없으면 조각째 빠진다) */
export const cardTip = (...parts) => [...new Set(parts.filter((part) => typeof part === 'string').map((part) => outerLabel(part)).filter(Boolean))].join(' · ')

// 상세 머리의 설명 - 사람이 쓴 설명만 보인다. 카탈로그 등록이 지어 낸 문장(`<이름> on this machine (<경로>).`, backend/harness_catalog.py)은 이름을 되풀이할 뿐이고 경로는 Technical details 에 있다.
// 같은 끝말을 쓴 사람의 설명(`Runs nightly on this machine.`)은 남긴다 - 등록 출처가 카탈로그인 문서만 거른다
const GENERATED_BLURB = /^.+ on this machine(?: \(.*\))?\.$/
export const agentBlurb = (agent) => {
  const text = typeof agent?.description === 'string' ? agent.description.trim() : ''
  return agent?.provenance?.source === 'harness-catalog' && GENERATED_BLURB.test(text) ? '' : text
}

/** 로그인이 아니라 키로 도는 에이전트(모델 카탈로그의 끝점, Nabla 가 키를 넘겨 띄우는 하네스 - D880)인가 - 이 편의 `logged_in: false` 는 키가 없다는 뜻이라 로그인을 권하지 않는다. */
export const runsOnEndpointKey = (status) => ['endpoint_key', 'harness_key'].includes(status?.snapshot?.auth?.source)
// 모델이 막은 까닭(`readiness.reason_code`) → 낱말. 꺼 둔 모델, 공급자가 끝낸 모델, 이 PC 의 서버에서 지금 찾지 못한 모델(D768)이다
const MODEL_WORD = { model_disabled: 'Model disabled', model_ended: 'Model ended', model_unavailable: 'Model unavailable' }

// 에이전트 카드 · 상세에서 `Ready` 대신 막힘 낱말로 세울 계정 막힘 종류(일시적 조회 실패 `unavailable` 은 빼고 실제로 막힌 것만)
const ACCOUNT_BLOCK_KINDS = new Set(['plan-inactive', 'refused', 'login-expired', 'limit-reached'])

/** 사용량 계정 행이 실제로 막혔으면 `{ kind, label, reason, hint, fixes }`, 아니면 null. */
export function accountBlockProblem(account, now = Date.now()) {
  const problem = accountProblem(account, { now })
  return problem && ACCOUNT_BLOCK_KINDS.has(problem.kind) ? problem : null
}

/** 상태 낱말 하나 — `{ word, tone }`. 막힌 것이 앞선다: 상태 없음 → 조회 실패 → 모델 막힘 → 안 깔림 → 키 없음 → 확인 중/중복 → 로그아웃 → 계정 막힘 → 대화 실패 → 준비됨 → 그 밖(아직 안 쟀다).
 *  tone 은 글 색의 말이다: ok · warn · dim · unknown(상태를 아직 못 받음 · 조회 실패). */
export function statusWord(status, account = null, { now = Date.now() } = {}) {
  if (status == null) return { word: 'Checking…', tone: 'unknown' }
  if (status.error) return { word: 'Unknown', tone: 'unknown' }
  if (MODEL_WORD[status.readiness?.reason_code]) return { word: MODEL_WORD[status.readiness.reason_code], tone: 'warn' }
  if (status.installed === false) return { word: 'Not installed', tone: 'warn' }
  if (status.key !== 'missing' && status.logged_in !== false && status.uniqueness_verified !== false && !status.duplicate_of) {
    const block = accountBlockProblem(account, now)
    if (block) return { word: block.label, tone: 'warn' }
  }
  if (status.readiness?.state === 'failing') return { word: "Can't connect", tone: 'warn' }
  if (status.key === 'missing' || (status.logged_in === false && runsOnEndpointKey(status))) return { word: 'Key missing', tone: 'warn' }
  if (status.uniqueness_verified === false) return { word: 'Checking sign-in', tone: 'dim' }
  if (status.duplicate_of) return { word: 'Already connected', tone: 'dim' }
  if (status.logged_in === false) return { word: 'Signed out', tone: 'dim' }
  if (status.readiness?.state === 'ready') return { word: 'Ready', tone: 'ok' }
  return { word: 'Not checked yet', tone: 'dim' }
}

/** 카드 글의 색 말(`statusWord` 의 tone) → 화면 상태 낱말(StateWord)의 tone. dim 은 막힌 것이 아니라 모르는 것이다. */
export const WORD_DOT_TONE = { ok: 'ok', warn: 'warn', dim: 'unknown', unknown: 'unknown' }

export function cardActivity(act) {
  if (act === 'waiting') return { text: 'Needs approval', tone: 'waiting', title: 'Waiting for your approval in a run' }
  if (act === 'busy') return { text: 'Working', tone: 'live', title: 'Working in a run now' }
  return null
}

// readiness.state → 상태 낱말(StateWord)의 tone - 실패만 붉다
export const READINESS_TONE = { ready: 'ok', failing: 'err', offline: 'unknown' }

/** 카드의 점 하나 — `{ state, tone, reason, label }`. `label` 은 상태 낱말(점의 이름 · 툴팁), `reason` 은 서버의 원문 그대로다(상세의 Technical details 가 보인다).
 *  서버가 아직 답하지 않았으면 회색(`Checking…`). */
export function readinessDot(status, account = null, { now = Date.now() } = {}) {
  const r = status && status.readiness
  const label = statusWord(status, account, { now }).word
  if (status?.uniqueness_verified === false || status?.duplicate_of) return { state: 'offline', tone: 'unknown', reason: label, label }
  if (status && !status.error && status.installed !== false && status.key !== 'missing' && status.logged_in !== false && !MODEL_WORD[r?.reason_code]) {
    const block = accountBlockProblem(account, now)
    if (block) return { state: 'offline', tone: 'warn', reason: block.hint || label, label: block.label }
  }
  if (r && READINESS_TONE[r.state]) return { state: r.state, tone: READINESS_TONE[r.state], reason: String(r.reason || ''), label }
  return { state: 'unknown', tone: 'unknown', reason: status ? 'Status unknown' : 'Checking…', label }
}

/** 카드의 사용량 한 줄 — 사용량 응답의 에이전트 행(`agents[]`)이 가진 그 계정 · 모델의 창 중 지금 쓸 수 있는 버킷.
 *  행의 창은 서버가 그 에이전트 모델에 걸리는 것만 남겼다(`usage._quota` 의 `window_applies(w, submodel)`). 모델이 고정이라 다른 버킷으로
 *  갈아탈 수 없으니 다 찬 창은 범위 창(모델별 주간 같은)이어도 그 에이전트를 막는다 — 사이드바처럼 접지 않는다(`fixedModel`).
 *  쿼터를 모르면(`quota.known` 거짓) null 이다 — 칸은 비고 높이는 그대로다. */
export function cardUsage(row, now = Date.now()) {
  const quota = row && row.quota
  if (!quota || quota.known !== true) return null
  const u = usableNow(Array.isArray(quota.windows) ? quota.windows : [], { fixedModel: true })
  if (!u) return null
  const w = u.window
  const at = u.blocked ? u.usableAt : resetMs(w)
  const suffix = typeof at === 'number' && at > now ? formatResetDuration(at - now) : ''
  const name = (x) => x.label || x.id || 'Limit'
  const spend = spendText(w)
  const title = (u.blocked
    ? `${u.exhausted.map(name).join(', ')} used up${suffix ? ` — usable again in ${suffix}` : ''}`
    : `${name(w)} · ${percentText(w.percent, 'used')} used${suffix ? ` · resets in ${suffix}` : ''}`) + (spend ? ` · ${spend}` : '')
  return { percent: w.percent, severity: u.blocked ? 'critical' : severityOf(w), text: percentText(w.percent, 'used'),
           suffix, title, blocked: u.blocked, ...(spend ? { spend } : {}) }
}

/** 사람이 역할을 주어 지은 에이전트인가 - 서버의 판정(`specialized`, D769 `roster.is_specialized`) 그대로다. 그 칸이 없는 답에서는 커스텀 편이다 */
export const isSpecialized = (agent) => agent?.specialized === true || agent?.agent_class === 'custom'

// ── 특화 에이전트의 한 줄(D662 4 → D699 - 명세 3.2 의 `On {기반}`) ─────────────────────────────────────
// 특화인가는 로스터 응답의 `agent_class`(D705, `roster.DERIVED_KEYS`)가 말하고, 기반은 엔진 목록(`GET /api/engine/agents`, 계약 4.1 의 줄)의 그 줄의 `baseDriver` 다.
// 화면은 드라이버 id 가 아니라 기반 에이전트의 이름을 말한다(C11 - 구현 낱말 없이). 모르는 드라이버는 이름 없이 `Specialized` 뿐이다
export const BASE_DRIVER_NAME = Object.freeze({ claudeAgent: 'Claude Code', codex: 'Codex', antigravity: 'Antigravity', localModel: 'this computer' })
// Nabla 가 스스로 띄우는 하네스(D880)는 모두 한 드라이버(`acpRegistry`)로 돈다 - 어느 것인지는 줄의 `harness` 가 말한다
const HARNESS_NAME = Object.freeze({ dsh: 'DeepSeek' })
/** Nabla 가 스스로 띄우는 하네스인가 - 권한은 하네스가 아니라 대화가 정한 것을 지킨다 */
export const startedByNabla = (harness) => Object.hasOwn(HARNESS_NAME, harness ?? '')
// Labs 의 모델 - 엔진이 부르는 이름(`ep_<id>`)이거나 모델 행의 주소(`…/serve/ep_<id>@r<판>/v1`)다
const LABS_MODEL = /(?:^|[/:])ep_[0-9a-f]{16}(?:[@/]|$)/

/** 로컬 모델로 도는 에이전트가 말하는 자리. Labs 의 모델은 사람이 더한 다른 컴퓨터에서도 돌아(D811) 파일만 읽는 목록은 `Labs` 까지만 말하고, 어느 컴퓨터인지는
 *  상세가 지금 물어 말한다(`localModels.js` 의 `computerOf`) */
export const localPlace = (model) => (LABS_MODEL.test(String(model || '')) ? 'Labs' : BASE_DRIVER_NAME.localModel)
/** 엔진 목록의 줄이 말하는 기반의 이름. 모르는 드라이버는 '' */
export const baseName = (row) => (row.baseDriver === 'localModel' ? localPlace(row.model) : HARNESS_NAME[row.harness] || BASE_DRIVER_NAME[row.baseDriver] || '')

/** 엔진 목록의 줄 → `{ text, title }` 또는 null(목록에 없는 기본 에이전트). `text` 는 카드 · 상세 머리의 한 줄, `title` 은 툴팁(모델을 알면 덧붙인다). `computer` 는 그 모델이
 *  지금 도는 컴퓨터의 이름이다(아는 자리만) */
export function specializedLine(row, computer = '') {
  if (!row || typeof row !== 'object' || typeof row.agentId !== 'string') return null
  const base = computer || baseName(row)
  const text = base ? `On ${base}` : 'Custom agent'
  const model = [row.modelLabel, row.model].find((name) => typeof name === 'string' && name) || ''
  return { text, title: model ? `${text} · ${model}` : text }
}
