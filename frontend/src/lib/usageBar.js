// 상류 고지 — Orca (https://github.com/stablyai/orca), MIT License, Copyright (c) 2026 Lovecast Inc. ·
// Traycer (https://github.com/traycerai/traycer), MIT License, Copyright (c) 2026 Traycer AI.
// 가져온 상류 파일 · 커밋 · 라이선스 전문은 THIRD_PARTY_LICENSES.md 의 두 절에 있고, 이 파일은 NOTICE 에도 적혀 있다.
//
// 사이드바 사용률 — 순수 서식 · 규칙 모듈. React 를 부르지 않는다(node 로 직접 읽는다 — tests/surface/test_usage_bar.py).
//
// 이 파일의 일부는 Orca(MIT)와 Traycer(MIT)의 순수 함수를 JS 로 다시 쓴 것이다. Orca 에서 온 것은 `clampUsedPercent` · `displayedPercent` ·
// `formatResetDuration` · `formatResetCountdown` · `resetCountdownNextTickDelay` · `formatWindowLabel` · `windowChipLabel` 과 `rowState` 의 뼈대
// (행 종류와 판정 순서)이고, Traycer 에서 온 것은 `isTighterWindow` · `tightestWindow` 와 `percentText` 의 보수 규칙이다. 출처 파일 · 커밋 · 전문은
// 레포 루트 THIRD_PARTY_LICENSES.md 의 새 커밋 소절에 있다. 나머지(창 선택 · 버킷 · 행 조립 · 계정 · 서버 규칙과의 정합)는 Nabla 의 것이다.
//
// ⚠️ "가장 빡빡한 창" 의 규칙은 서버 `usage._quota` 와 **같아야** 한다 — 사이드바의 숫자가 Usage 탭 표의 `Account quota left`
// (= 100 - 가장 높은 사용률)와 어긋나면 한 화면이 두 말을 한다. `windowsOf` · `liveWindows` · `severityOf` 가 서버의
// `_windows_of` · `_quota` · `_severity_of` 와 같은 입력에 같은 답을 내는지 테스트가 파이썬과 나란히 잰다.
// 예외 하나(D198): 사이드바 줄은 **지금 쓸 수 있는 버킷**(`usableNow`)을 보인다 — 다 찬 범위 버킷(Cursor 의 API 풀 같은)이 있을 때만
// 가장 빡빡한 창과 갈리고, 그 갈림을 줄의 툴팁과 팝오버가 말한다. 다 찬 버킷이 없으면 둘은 같다.
//
// 계정(ux 개편 2026-10-10) — 응답의 `accounts[]` 는 계정마다 한 칸이다(벤더마다 이 기계의 CLI 로그인인 기본 계정 하나 + Settings 에서
// 더한 계정). 행은 계정 단위로 만들고(`accountRows`) 벤더로 묶는 것은 화면이 한다(`groupByVendor`). 기본 계정의 id 는 벤더 id 와
// 같아 옛 행 id(`claude`)가 그대로다. 계정 칸이 없는 옛 응답(옛 서버 · 스텁)은 프로바이더마다 기본 계정 하나로 읽는다 — 그때의 행은
// `providerRows` 와 같다.
import { hasEmail, outerLabel } from './privateText.js'

/* ── 상수 ─────────────────────────────────────────────────────── */

/** 이 나이(초)를 넘은 값은 묵음으로 보인다. warm_usage 60초 · 서버 TTL 60초 · 읽기 주기 60초가 겹친 정상 지연(최대 약 2분)에
 *  여유를 둔 설계 추정이다. */
export const STALE_AFTER_S = 300
/** 서버 `usage._severity_of` 의 문턱 — 화면이 다른 문턱을 쓰면 같은 숫자가 두 색이 된다. */
export const SEVERITY_WARN = 70
export const SEVERITY_CRIT = 90
/** 접힌 사이드바에 올리는 줄의 최대 수. 넘치면 `+N`. */
export const MAX_LINES = 4

/** 알려진 프로바이더 — 순서가 곧 기본 정렬이다(퍼센트가 같거나 모를 때). `id` 는 카탈로그 하네스 id 와 같다. `retired` 는 다른 CLI 로 이어진 것이다 -
 *  쓰던 사람에게만 보인다(D862). */
export const PROVIDERS = [
  { id: 'claude', name: 'Claude' },
  { id: 'codex', name: 'Codex' },
  { id: 'kimi', name: 'Kimi' },
  { id: 'grok', name: 'Grok Build' },
  { id: 'antigravity', name: 'Antigravity' },
  { id: 'gemini', name: 'Gemini CLI' },
  { id: 'cursor', name: 'Cursor', retired: true },
]

const SEVERITIES = ['normal', 'warning', 'critical']
const MINUTE_MS = 60_000
const HOUR_MS = 60 * MINUTE_MS
const DAY_MS = 24 * HOUR_MS

/* ── 퍼센트 서식 ──────────────────────────────────────────────── */

/** 사용률을 0-100 정수로 가둔다. 숫자가 아니면 0. */
export function clampUsedPercent(used) {
  if (typeof used !== 'number' || !Number.isFinite(used)) return 0
  return Math.max(0, Math.min(100, Math.round(used)))
}

/** 보이는 숫자. `left` 는 **반올림한 사용률의 보수**다 — 33.4% 사용이 `33%` 와 `67%` 로 합이 맞는다(보수를 반올림하면 .5 에서
 *  1% 어긋난다). 숫자가 아니면 두 모드 모두 0 이다: 잘못된 값을 "100% 남음" 으로 보이지 않는다. */
export function displayedPercent(used, mode) {
  if (typeof used !== 'number' || !Number.isFinite(used)) return 0
  const rounded = Math.round(Math.min(100, Math.max(0, used)))
  return mode === 'left' ? 100 - rounded : rounded
}

export function percentText(used, mode) {
  return `${displayedPercent(used, mode)}%`
}

const dollars = (n) => `$${n.toFixed(2)}`

/** 금액 창(`unit: 'usd'` — Del 의 월간 한도, D581)의 쓴 금액 대 남은 금액: `$8.00 of $20.00 spent · $12.00 left`. 금액 창이 아니거나 수를 모르면 null.
 *  사용량 상세 · 레일 창 · Agent Hub 카드가 같은 문구를 쓴다. */
export function spendText(w) {
  if (!w || w.unit !== 'usd' || !isMeasure(w.used) || !isMeasure(w.limit)) return null
  const left = isMeasure(w.remaining) ? w.remaining : Math.max(0, w.limit - w.used)
  return `${dollars(w.used)} of ${dollars(w.limit)} spent · ${dollars(left)} left`
}

/* ── 리셋 카운트다운 ──────────────────────────────────────────── */

/** `47m` · `3h 54m` · `6d 7h`. 0 이하는 `now`(호출자가 "이미 리셋" 문구를 따로 쓴다). 단위는 내림이다. */
export function formatResetDuration(ms) {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms <= 0) return 'now'
  const totalMins = Math.floor(ms / MINUTE_MS)
  if (totalMins < 60) return `${totalMins}m`
  const hours = Math.floor(totalMins / 60)
  const mins = totalMins % 60
  if (hours >= 24) {
    const days = Math.floor(hours / 24)
    const remHours = hours % 24
    return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`
  }
  return mins > 0 ? `${hours}h ${mins}m` : `${hours}h`
}

/** `Resets in 3h 54m` / `Resets now`. */
export function formatResetCountdown(ms) {
  const duration = formatResetDuration(ms)
  return duration === 'now' ? 'Resets now' : `Resets in ${duration}`
}

/** 가장 이른 카운트다운 라벨이 바뀔 때까지의 지연(ms). 미래의 리셋이 없으면 null. 라벨은 분(하루 이상이면 시간) 단위로 내림하므로
 *  초마다 깨어날 필요 없이 다음 경계 바로 뒤에 한 번만 자면 된다(+1ms). */
export function resetCountdownNextTickDelay(now, resetTimes) {
  let next = null
  for (const at of resetTimes || []) {
    if (typeof at !== 'number' || !Number.isFinite(at) || at <= now) continue
    const remaining = at - now
    const unit = remaining >= DAY_MS ? HOUR_MS : MINUTE_MS
    const delay = (remaining % unit) + 1
    next = next === null ? delay : Math.min(next, delay)
  }
  return next
}

/** 창 길이(분) → 짧은 라벨. 10080 → `wk`, 300 → `5h`. */
export function formatWindowLabel(windowMinutes) {
  const m = windowMinutes
  if (typeof m !== 'number' || !Number.isFinite(m) || m <= 0) return ''
  if (m === 10080) return 'wk'
  if (m === 300) return '5h'
  if (m === 60) return '1h'
  if (m < 60) return `${m}m`
  if (m % (60 * 24 * 7) === 0) return `${m / (60 * 24 * 7)}wk`
  if (m % (60 * 24) === 0) return `${m / (60 * 24)}d`
  if (m % 60 === 0) return `${m / 60}h`
  return `${m}m`
}

/** 창의 칩 라벨 — 리셋 시각을 알면 남은 시간이 라벨이고(`3d 4h`), 모르면 창 길이다. `resetsAt` 은 ms. */
export function windowChipLabel({ windowMinutes = null, resetsAt = null } = {}, now = Date.now()) {
  if (typeof resetsAt === 'number' && Number.isFinite(resetsAt)) return formatResetDuration(resetsAt - now)
  return formatWindowLabel(windowMinutes)
}

/** 나이(초) → `40s` · `12m` · `3h` · `2d`. */
export function formatAge(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return ''
  if (seconds < 60) return `${Math.floor(seconds)}s`
  return formatResetDuration(seconds * 1000).split(' ')[0]
}

/** 퍼센트 자리에 서는 "모름" 표시 — 한도가 마지막 읽기 뒤에 리셋돼 옛 퍼센트를 지금 값으로 보일 수 없을 때. */
export const UNKNOWN_TEXT = '--'

/** 그때의 한 마디 — `Unknown, last read 6m ago`. 나이(초)를 모르면 `Unknown, not read since the reset`. */
export function unknownSince(ageSeconds) {
  const age = formatAge(ageSeconds)
  return age ? `Unknown, last read ${age} ago` : 'Unknown, not read since the reset'
}

/* ── 창 선택 (서버 `_windows_of` · `_quota` · `_severity_of` 와 같은 규칙) ── */

// 서버 `usage_ledger.number` — 유한하고 음수가 아닌 비불리언 숫자. 모르는 값(None)은 실제 0 과 다르다.
const isMeasure = (v) => typeof v === 'number' && Number.isFinite(v) && v >= 0

/** ISO 문자열 → ms. 시간대 표기가 없으면 UTC 로 본다(서버 `_parse_ts` 와 같다). 읽을 수 없으면 null. */
export function parseIsoMs(value) {
  if (typeof value !== 'string' || !value) return null
  const text = /(Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`
  const ms = Date.parse(text)
  return Number.isFinite(ms) ? ms : null
}

/** 프로바이더의 지금 창 — 계정 쿼터가 ok 면 `account.windows`, 아니면 `windows`(kimi 는 창이 `account` 아래에 있다).
 *  `last_ok` 는 이 자리가 아니다. */
export function windowsOf(provider) {
  const p = provider && typeof provider === 'object' ? provider : {}
  const account = p.account && typeof p.account === 'object' ? p.account : {}
  const list = account.status === 'ok' ? account.windows : p.windows
  return Array.isArray(list) ? list.filter((w) => w && typeof w === 'object') : []
}

/** `percent` 가 숫자이고 리셋이 없거나 `now` 보다 뒤인 창 — 이미 리셋된 창의 묵은 퍼센트는 지금 한도가 아니다. */
export function liveWindows(provider, now = Date.now()) {
  return windowsOf(provider).filter((w) => {
    if (!isMeasure(w.percent)) return false
    const at = parseIsoMs(w.resets_at)
    return at === null || at > now
  })
}

/** 창의 리셋 시각(ms) 또는 null. */
export const resetMs = (w) => parseIsoMs(w && w.resets_at)

/** `a` 가 `b` 보다 더 빡빡한가 — 높은 사용률, 같으면 더 빠른 리셋, 리셋을 모르는 쪽이 진다("가장 빠른" 은 모르는 쪽이 답할 수
 *  없다 - 답할 수 있는 창이 정보가 많다). */
export function isTighterWindow(a, b) {
  if (a.percent !== b.percent) return a.percent > b.percent
  const ra = resetMs(a)
  const rb = resetMs(b)
  if (ra === null) return false
  if (rb === null) return true
  return ra < rb
}

export function tightestWindow(windows) {
  let best = null
  for (const w of windows || []) if (best === null || isTighterWindow(w, best)) best = w
  return best
}

/** 최악순 정렬 키 — 가장 높은 사용률(없으면 -1). */
export function providerMaxUsed(windows) {
  let max = -1
  for (const w of windows || []) if (isMeasure(w.percent) && w.percent > max) max = w.percent
  return max
}

/** 가장 이른 리셋(ms) 또는 null. */
export function soonestReset(windows) {
  let soon = null
  for (const w of windows || []) {
    const at = resetMs(w)
    if (at !== null && (soon === null || at < soon)) soon = at
  }
  return soon
}

/* ── 지금 쓸 수 있는 버킷 (사이드바 줄 · Agents 카드는 `fixedModel`, D198) ───────────────
 * 사이드바의 한 줄은 "지금 이 공급자를 쓸 수 있는가" 를 말한다 — 다 찬 버킷이 있어도 다른 버킷으로 일할 수 있으면 그 버킷을 보인다.
 * 갈아탈 수 있는가는 창의 범위가 정한다(서버 `usage.window_applies(w, None)` 과 같은 판정): 범위 칸(`scope_families` · `scope_model`)이
 * 없고 `account_only` 가 아닌 **공통 창**은 모든 모델에 걸리는 한도라(Claude 의 5시간 · 주간) 하나라도 다 차면 그 공급자는 지금 못
 * 쓴다. 범위가 있는 창(Cursor 의 API · Auto 풀, 모델별 주간 한도)과 `account_only` 창(Cursor 의 on-demand)은 그것만 막는다.
 * Usage 탭은 이 규칙을 쓰지 않는다 — 창을 전부 그대로 보인다. */

/** 이 사용률(%)부터 다 찬 버킷이다. */
export const EXHAUSTED_AT = 100

export const isExhausted = (w) => !!w && isMeasure(w.percent) && w.percent >= EXHAUSTED_AT

/** 모든 모델에 걸리는 공통 창인가 — 다 차면 공급자 전체가 막힌다. */
export function isCommonWindow(w) {
  if (!w || w.account_only === true) return false
  if (Array.isArray(w.scope_families) && w.scope_families.length) return false
  return !(typeof w.scope_model === 'string' && w.scope_model)
}

function latestReset(windows) {
  let late = null
  for (const w of windows) {
    const at = resetMs(w)
    if (at === null) return null          // 하나라도 모르면 언제 풀리는지 모른다
    if (late === null || at > late) late = at
  }
  return late
}

/** 지금 쓸 수 있는 버킷 — `{ window, exhausted, blocked, usableAt }`, 창이 없으면 null.
 *  - 공통 창이 하나라도 다 찼으면 막힘(`blocked`) — 그 공통 창들이 모두 풀리는 시각(가장 늦은 리셋)이 `usableAt` 이다.
 *  - 아니면 다 차지 않은 창 중 가장 빡빡한 것(`tightestWindow` 규칙)이고, 다 찬 범위 창은 `exhausted` 로 접힌다.
 *  - 창이 전부 다 찼으면 막힘 — 가장 먼저 풀리는 창의 시각이 `usableAt` 이다.
 *  `fixedModel` 이면 다 찬 창은 범위와 상관없이 모두 막는다 — 창 목록이 이미 한 모델에 걸리는 것만 남았고(에이전트 행 — 서버
 *  `usage._quota` 의 `window_applies(w, submodel)`) 그 모델은 다른 버킷으로 갈아탈 수 없다. 그때 `usableAt` 은 다 찬 창이 모두 풀리는 때다.
 *  막혔을 때의 `window` 는 그 리셋을 가진 창이고 퍼센트는 100 으로 둔다(한 줄 · 한 막대). */
export function usableNow(windows, { fixedModel = false } = {}) {
  const list = (windows || []).filter((w) => w && typeof w === 'object' && isMeasure(w.percent))
  if (!list.length) return null
  const exhausted = list.filter(isExhausted)
  const blockers = fixedModel ? exhausted : exhausted.filter(isCommonWindow)
  const blocked = (pool, usableAt) => {
    const pick = pool.find((w) => resetMs(w) === usableAt) || pool[0]
    return { window: { ...pick, percent: Math.max(EXHAUSTED_AT, pick.percent) }, exhausted, blocked: true, usableAt }
  }
  if (blockers.length) return blocked(blockers, latestReset(blockers))
  const open = list.filter((w) => !isExhausted(w))
  if (!open.length) return blocked(exhausted, soonestReset(exhausted))
  return { window: tightestWindow(open), exhausted, blocked: false, usableAt: null }
}

/** 색 단계 — 서버가 준 `severity` 가 세 값 중 하나면 그것, 아니면 같은 70 / 90 으로 계산한다. */
export function severityOf(w) {
  if (w && SEVERITIES.includes(w.severity)) return w.severity
  const p = w && w.percent
  if (!isMeasure(p)) return 'normal'
  return p >= SEVERITY_CRIT ? 'critical' : p >= SEVERITY_WARN ? 'warning' : 'normal'
}

/* ── 행 상태와 행 조립 ────────────────────────────────────────── */

/** 계정이 막혔을 때의 이름(D483) - 사이드바 줄(`rowState`) · Usage 카드 · Providers · Agent Hub 가 **같은 낱말**을 쓴다(아래 `accountProblem`). */
export const PROBLEM_LABEL = {
  'not-connected': 'Not connected',
  'login-expired': 'Login expired',
  'plan-inactive': 'Plan inactive',
  refused: 'Access refused',
  'limit-reached': 'Limit reached',
  unavailable: 'Usage unavailable',
}

/** 쉬던 계정(`failure_kind: 'idle-token'`)의 까닭 - 로그인은 그대로이고 CLI 가 다음에 돌 때 토큰을 새로 받는다. 막힘이 아니다. */
export const IDLE_HINT = 'Updates the next time this account runs'

/** 회사별 결제 설정 주소 표 — 아는 주소가 있는 회사만 `Open billing` 단추를 단다. */
export const BILLING_URL = Object.freeze({
  claude: 'https://claude.ai/settings/billing',
})

/** 벤더의 결제 설정 주소, 없으면 null. */
export const billingUrl = (vendor) => (typeof vendor === 'string' && Object.hasOwn(BILLING_URL, vendor) ? BILLING_URL[vendor] : null)

// 로그인 만료 · 계정 막힘이 아닌 실패의 구체 사유 - 이름은 `Usage unavailable` 이고 이 글은 보조 설명이다
const FAILURE_REASON = {
  network: 'Network error',
  server: 'Server error',
  parse: 'Unreadable response',
}

function closedOf(p) {
  const c = p && p.closed
  if (!c || typeof c !== 'object' || Array.isArray(c)) return null
  if (c.why !== 'limit' && c.why !== 'refused') return null
  return {
    why: c.why,
    until: typeof c.until === 'string' && c.until ? c.until : null,
    because: c.because === 'plan' ? 'plan' : null,
  }
}

function resetReason(iso, now) {
  const at = parseIsoMs(iso)
  if (at === null || at <= now) return null
  return at - now < MINUTE_MS ? 'Resets soon' : `Resets in ${formatResetDuration(at - now)}`
}

/** 조회 실패 · 엔진 닫힘 하나의 **이름과 사유** - 분류는 이 한 곳이다(사이드바 `rowState` · 계정 막힘 `accountProblem` · `failureLabel` 이 같이 쓴다).
 *  우선순위: 분명한 조회 까닭(plan-inactive · 401) → 엔진의 거절 닫힘(`closed.why === 'refused'`, ok 가 아닐 때) → 모르는 403(`refused`) →
 *  창이 없을 때의 엔진 한도 닫힘(`closed.why === 'limit'`) → 잠깐의 조회 실패(429 · 네트워크 · 서버 · 파싱 · 일반 error). */
function failureOf(p, now, { hasWindows = false } = {}) {
  const kind = p.failure_kind
  const closed = closedOf(p)
  if (kind === 'plan-inactive') return { kind: 'plan-inactive', reason: null }
  if (kind === 'stale-token' || p.status === 'auth_expired') return { kind: 'login-expired', reason: null }
  if (p.status !== 'ok' && closed && closed.why === 'refused') {
    return { kind: closed.because === 'plan' ? 'plan-inactive' : 'refused', reason: null }
  }
  if (kind === 'refused') return { kind: 'refused', reason: null }
  if (!hasWindows && closed && closed.why === 'limit') {
    return { kind: 'limit-reached', reason: resetReason(closed.until, now) }
  }
  if (kind === 'rate-limited') {
    const at = parseIsoMs(p.retry_at)
    return at !== null && at > now ? { kind: 'unavailable', reason: at - now < MINUTE_MS ? 'Next check soon' : `Next check in ${formatResetDuration(at - now)}`, waits: true }
      : { kind: 'unavailable', reason: 'Checked too often' }
  }
  if (FAILURE_REASON[kind]) return { kind: 'unavailable', reason: FAILURE_REASON[kind] }
  if (p.status === 'error') return { kind: 'unavailable', reason: 'Lookup failed' }
  return null
}

/** 실패의 한 마디. 실패가 아니면 null. `PROBLEM_LABEL` 과 같은 낱말을 쓰고, `unavailable` 은 구체 사유다(`retry_at` 이 미래면 `Next check in 12m`). */
export function failureLabel(provider, now = Date.now()) {
  const p = provider || {}
  const failure = failureOf(p, now, { hasWindows: liveWindows(p, now).length > 0 })
  if (!failure) return null
  return failure.kind === 'unavailable' ? failure.reason : PROBLEM_LABEL[failure.kind]
}

/** 프로바이더 하나의 행 상태 — `{ kind, label, note, reason, age }`.
 *  kind: `usage`(창이 있다 - 지금 값이거나 `last_ok`) · `sign-in` · `error` · `waiting`(다시 묻는 때를 안다 - 사람이 고칠 것이 없다) · `unavailable` · `empty`.
 *  `label` 은 실패 · 빈 사유의 **이름**이다 - 실패면 `PROBLEM_LABEL` 중 하나다.
 *  `reason` 은 `Usage unavailable` 의 구체 사유(`Network error` · `Server error` · `Next check in 12m` …) 또는 `Limit reached` 의 리셋 시각(`Resets in …`)이다. */
export function rowState(provider, { hasWindows = false, fromLastOk = false, lastOkAgeS = null, now = Date.now() } = {}) {
  const p = provider || {}
  if (hasWindows && !fromLastOk) return { kind: 'usage', label: null, note: null, reason: null }
  if (hasWindows) {
    const age = formatAge(lastOkAgeS)
    const failure = failureOf(p, now, { hasWindows: true })
    return { kind: 'usage', label: failure ? PROBLEM_LABEL[failure.kind] : null, reason: failure ? failure.reason : null,
             note: age ? `Showing data from ${age} ago` : 'Showing earlier data', ...(age ? { age: `${age} ago` } : {}) }
  }
  if (p.status === 'no_auth' || p.failure_kind === 'missing-credentials') return { kind: 'sign-in', label: PROBLEM_LABEL['not-connected'], note: null, reason: null }
  const failure = failureOf(p, now, { hasWindows: false })
  if (failure) return { kind: failure.waits ? 'waiting' : 'error', label: PROBLEM_LABEL[failure.kind], note: null, reason: failure.reason }
  if (p.status === 'unavailable') return { kind: 'unavailable', label: PROBLEM_LABEL.unavailable, note: null, reason: null }
  if (p.status === 'unknown') return { kind: 'empty', label: 'Quota unknown', note: null, reason: null }
  if (p.status === 'ok') return { kind: 'empty', label: 'No account quota', note: null, reason: null }
  return { kind: 'empty', label: 'No usage data yet', note: null, reason: null }
}

// 막힘마다 풀 수 있는 길 - 화면이 가진 것만 보인다(로그인 창이 없는 표시 전용 계정은 `login` 을 못 연다)
const PROBLEM_FIXES = {
  'not-connected': ['login', 'change-folder'],
  'login-expired': ['login', 'change-folder'],
  'plan-inactive': ['billing', 'retry'],
  refused: ['billing', 'login', 'change-folder', 'retry'],
  'limit-reached': [],
  unavailable: ['retry'],
}
export const PROBLEM_HINT = {
  'not-connected': 'No saved sign-in was found in this account folder',
  'login-expired': 'The saved login was rejected. Log in again, or point this account at the folder you are signed in with',
  'plan-inactive': 'The plan may have ended, or a payment is past due. Signing in again does not change this',
  refused: 'The provider turned this account away. Check its plan, or sign in again',
  'limit-reached': 'This account reached its usage limit',
  unavailable: 'The usage lookup failed. Try again in a moment',
}

/** 계정 하나가 지금 막혔는가 - `{ kind, label, reason, hint, fixes }` 또는 null(막히지 않았다).
 *  `rowState` 와 같은 낱말(`PROBLEM_LABEL`)을 쓴다 - 창이 `last_ok` 로 보이는 동안에도 막힘은 막힘이다. */
export function accountProblem(account, { now = Date.now() } = {}) {
  const a = account && typeof account === 'object' && !Array.isArray(account) ? account : null
  if (!a) return null
  const hasLive = liveWindows(a, now).length > 0
  if (a.status === 'ok') {
    const closed = closedOf(a)
    if (!hasLive && closed && closed.why === 'limit') {
      return { kind: 'limit-reached', label: PROBLEM_LABEL['limit-reached'], reason: resetReason(closed.until, now),
        hint: PROBLEM_HINT['limit-reached'], fixes: [] }
    }
    return null
  }
  let kind = null
  let reason = null
  let waits = false
  if (a.status === 'no_auth' || a.failure_kind === 'missing-credentials') kind = 'not-connected'
  else {
    const failure = failureOf(a, now, { hasWindows: hasLive })          // 실패의 분류는 사이드바(`rowState`)와 같은 한 곳이다
    if (failure) ({ kind, reason, waits = false } = failure)
    else if (a.status === 'unavailable') kind = 'unavailable'
  }
  if (!kind) return null
  if (waits) return { kind, label: PROBLEM_LABEL[kind], reason, hint: 'Checked too often. Nabla asks again by itself', fixes: [] }
  return { kind, label: PROBLEM_LABEL[kind], reason, hint: PROBLEM_HINT[kind], fixes: [...PROBLEM_FIXES[kind]] }
}

function lastOkWindows(provider, now) {
  const ok = provider && provider.last_ok
  if (!ok || typeof ok !== 'object') return []
  return liveWindows({ windows: ok.windows }, now)
}

/** 벤더 id → 표시 이름. 모르는 id 는 첫 글자만 대문자로. */
export function vendorName(id) {
  const known = PROVIDERS.find((x) => x.id === id)
  if (known) return known.name
  return typeof id === 'string' && id ? id.charAt(0).toUpperCase() + id.slice(1) : 'Unknown'
}

export function rowFor(id, provider, now = Date.now(), fetchedAt = null, vendor = id) {
  const p = provider && typeof provider === 'object' ? provider : {}
  const current = liveWindows(p, now)
  const earlier = current.length ? [] : lastOkWindows(p, now)
  const windows = current.length ? current : earlier
  const fromLastOk = !current.length && earlier.length > 0
  const tightest = tightestWindow(windows)
  // 줄에 오르는 창 — 지금 쓸 수 있는 버킷(위 `usableNow`). 다 찬 버킷이 없으면 `tightest` 와 같다(서버 parity 는 그대로다).
  const usable = usableNow(windows)
  const shown = usable ? usable.window : null
  const fetchedAge = typeof fetchedAt === 'number' && Number.isFinite(fetchedAt) ? Math.max(0, (now - fetchedAt) / 1000) : 0
  const cacheAge = isMeasure(p.cache_age_seconds) ? p.cache_age_seconds : 0
  const ageSeconds = cacheAge + fetchedAge
  const okAt = fromLastOk ? parseIsoMs(p.last_ok.as_of) : null
  const lastOkAgeS = okAt !== null ? Math.max(0, (now - okAt) / 1000) : null
  // 마지막 읽기에는 퍼센트가 있었는데 그 창이 전부 그 뒤에 리셋됐다 — 읽기가 실패하거나 묵은 동안 시계만 지나간 것이다. 옛 퍼센트는 지금 한도가 아니고(위
  // `liveWindows` 가 이미 걷었다) "계정 한도 없음" 도 아니다: 사용량을 모른다(`expired`). 나이는 그 창을 읽은 때 - 지금 창이면 응답의 나이, 마지막 성공값이면 그 시각이다
  const measured = (list) => list.filter((w) => isMeasure(w.percent))
  const readNow = measured(windowsOf(p))
  const readOk = p.last_ok && typeof p.last_ok === 'object' ? measured(windowsOf({ windows: p.last_ok.windows })) : []
  const expired = !windows.length && !closedOf(p) && (readNow.length > 0 || readOk.length > 0)
  const okRead = readNow.length ? null : parseIsoMs(p.last_ok && p.last_ok.as_of)
  const readAgeS = okRead !== null ? Math.max(0, (now - okRead) / 1000) : ageSeconds
  const name = vendorName(vendor)
  return {
    id,
    name,
    title: name,
    plan: (fromLastOk ? p.last_ok.plan : p.plan) || null,
    windows,
    tightest,
    shown,
    exhausted: usable ? usable.exhausted : [],
    blocked: !!(usable && usable.blocked),
    usableAt: usable ? usable.usableAt : null,
    percent: shown ? shown.percent : null,
    severity: shown ? (usable.blocked ? 'critical' : severityOf(shown)) : null,
    state: expired
      ? { kind: 'expired', label: unknownSince(readAgeS), note: failureLabel(p, now) }
      : rowState(p, { hasWindows: windows.length > 0, fromLastOk, lastOkAgeS, now }),
    expired,
    fromLastOk,
    ageSeconds,
    // 이 줄의 값을 관측한 때(ms) - 줄에 오른 창이 제 시각(`as_of`)을 가지면 그것이다(Claude 의 statusLine 피드는 감싸는 `as_of` 를 새로 바꾸지만
    // 피드에 없는 OAuth 창은 옛 관측 시각을 지닌 채 남는다 - 서버 `_merge_claude_feed`). 없으면 지금 창의 응답 `as_of`(Codex 는 세션 로그의 시각이라
    // 조회보다 훨씬 오래될 수 있다), 마지막 성공값이면 그 시각. 모르면 null
    observedAt: parseIsoMs(shown && shown.as_of) ?? (fromLastOk ? okAt : parseIsoMs(p.as_of)),
    stale: fromLastOk || ageSeconds > STALE_AFTER_S,
    retryAt: parseIsoMs(p.retry_at),
    line: shown !== null,
  }
}

/** 로스터에 연결된 프로바이더 id — 응답의 `agents[].provider_id`. 로스터 정보가 없으면 null(호출자가 창이 있는 것만 보인다). */
function linkedIds(snapshot) {
  if (!Array.isArray(snapshot.agents)) return null
  const ids = new Set()
  for (const a of snapshot.agents) if (a && typeof a.provider_id === 'string' && a.provider_id) ids.add(a.provider_id)
  return ids.size ? ids : null
}

const providerOrder = (providers) =>
  [...PROVIDERS.map((x) => x.id), ...Object.keys(providers).filter((id) => !PROVIDERS.some((x) => x.id === id))]

// 안정 정렬: 줄이 있는 행(최악순)이 먼저, 나머지는 원래 순서
const worstFirst = (rows) => rows
  .map((row, i) => ({ row, i }))
  .sort((a, b) => (b.row.line - a.row.line) || (b.row.percent ?? -1) - (a.row.percent ?? -1) || a.i - b.i)
  .map((x) => x.row)

/** 사이드바와 팝오버가 읽는 정규화된 행 — 최악순(퍼센트가 있는 행이 먼저, 사용률 내림차순, 그다음 PROVIDERS 순서).
 *  어느 프로바이더가 나오는가: 로스터에 연결된 것만. 로스터 정보가 응답에 없으면(옛 서버 · 스텁) 창이 있는 것만. 응답이 이상하면 [].
 *  `at` 은 이 응답을 읽은 시각(ms) — 읽기가 실패해 낡아가는 동안에도 나이가 쌓이게 한다. */
export function providerRows(snapshot, { now = Date.now(), at = null } = {}) {
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) return []
  const providers = snapshot.providers
  if (!providers || typeof providers !== 'object' || Array.isArray(providers)) return []
  const linked = linkedIds(snapshot)
  const rows = []
  for (const id of providerOrder(providers)) {
    if (!(id in providers)) continue
    const row = rowFor(id, providers[id], now, at)
    if (linked ? !linked.has(id) : !row.line) continue
    rows.push(row)
  }
  return worstFirst(rows)
}

/* ── 계정 ─────────────────────────────────────────────────────── */

const isText = (v) => typeof v === 'string' && v.length > 0

// 옛 응답의 프로바이더 하나 → 기본 계정 하나. 메일은 모른다(null). 창은 서버 `_windows_of` 와 같은 자리에서 옮긴다
function providerAccount(id, provider) {
  const p = provider && typeof provider === 'object' && !Array.isArray(provider) ? provider : {}
  const out = { ...p, id, vendor: id, label: null, default: true, email: null, windows: windowsOf(p) }
  delete out.account
  return out
}

/** 응답의 계정 목록 — 계정 칸(`accounts[]`)이 있으면 그것(서버가 벤더 순서 · 기본 계정 먼저로 준다), 없거나 비었으면 프로바이더마다
 *  기본 계정 하나. id · vendor 가 없는 칸은 버린다. 응답이 이상하면 []. */
export function accountsOf(snapshot) {
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) return []
  const list = Array.isArray(snapshot.accounts)
    ? snapshot.accounts.filter((a) => a && typeof a === 'object' && !Array.isArray(a) && isText(a.id) && isText(a.vendor))
    : []
  if (list.length) return list
  const providers = snapshot.providers
  if (!providers || typeof providers !== 'object' || Array.isArray(providers)) return []
  return providerOrder(providers).filter((id) => id in providers).map((id) => providerAccount(id, providers[id]))
}

/** 같은 벤더의 계정이 둘 이상 보일 때 행을 가르는 짧은 꼬리(D703) — 이름표, 기본 계정이면 `default`, 그 밖은 순번(`extra` - 이름표 없는 추가 계정을 id 차례로 2 부터 센다).
 *  메일은 꼬리가 되지 않는다 - 꼬리는 레일 툴팁 · 사용량 창 · 접근 이름에 실리는데 그 셋은 바깥 표면이다. */
function accountTag(row, extra) {
  if (row.label) return row.label
  return row.isDefault ? 'default' : String(extra)
}

/** 계정 행 — `providerRows` 의 행에 `vendor` · `email` · `label` · `isDefault` · `tag` 를 더한다. 최악순.
 *  어느 계정이 나오는가: 기본 계정은 로스터에 연결된 벤더의 것만(로스터 정보가 없으면 창이 있는 것만), Settings 에서 더한 계정은
 *  늘(사용자가 일부러 더했다). 같은 벤더의 계정이 둘 이상 보이면 행마다 `tag` 가 붙고 `title` 은 `Claude (work)` 꼴이다. */
export function accountRows(snapshot, { now = Date.now(), at = null } = {}) {
  const accounts = accountsOf(snapshot)
  if (!accounts.length) return []
  const linked = linkedIds(snapshot)
  const rows = []
  for (const a of accounts) {
    const row = {
      ...rowFor(a.id, a, now, at, a.vendor),
      vendor: a.vendor,
      email: isText(a.email) ? a.email : null,
      // 이 행은 레일 · 툴팁 · 사용량 창이 그린다(바깥 표면, D703) - Settings 에서 메일을 이름표로 적었으면 이름표가 없는 것으로 본다
      label: isText(a.label) && !hasEmail(a.label) ? a.label : null,
      isDefault: a.default !== false,
      tag: null,
    }
    if (row.isDefault && (linked ? !linked.has(row.vendor) : !row.line)) continue
    rows.push(row)
  }
  return worstFirst(tagVendors(rows))
}

// 같은 벤더의 행이 둘 이상이면 행마다 꼬리(`tag`)를 달고 `title` 을 `Claude (work)` 꼴로, 하나면 꼬리를 뗀다 - 행을 합친 뒤에도 다시 부른다.
// 순번은 행의 차례(최악순 - 사용량이 바뀌면 바뀐다)가 아니라 id 차례라 같은 계정은 늘 같은 순번이다
function tagVendors(rows) {
  const byVendor = new Map()
  for (const r of rows) {
    if (!byVendor.has(r.vendor)) byVendor.set(r.vendor, [])
    byVendor.get(r.vendor).push(r)
  }
  for (const members of byVendor.values()) {
    if (members.length < 2) {
      for (const r of members) {
        r.tag = null
        r.title = r.name
      }
      continue
    }
    const extras = members.filter((r) => !r.label && !r.isDefault).sort((a, b) => a.id.localeCompare(b.id))
    for (const r of members) {
      r.tag = accountTag(r, extras.indexOf(r) + 2)
      r.title = `${r.name} (${r.tag})`
    }
  }
  return rows
}

// 같은 구독인지 가르는 값 - 메일 · 플랜은 앞뒤 공백 · 대소문자를 가리지 않는다
const identityOf = (value) => (isText(value) && value.trim() ? value.trim().toLowerCase() : null)
// 묶음의 대표 읽기 - 지금 줄이 있는 것, 관측이 가장 새로운 것(관측 시각을 모르면 조회한 때 - 지금에서 나이를 뺀 것 - 로 대신 잰다), 묵지 않은 것,
// 조회가 젊은 것, id 차례. 조회 나이만 재면 어제 관측을 방금 다시 읽은 폴더가 1분 전 관측을 10초 전에 읽은 폴더를 이긴다
const readingAt = (r, now) => (isMeasure(r.observedAt) ? r.observedAt : now - (isMeasure(r.ageSeconds) ? r.ageSeconds : Infinity) * 1000)
const fresherFirst = (now) => (a, b) => (Number(b.line) - Number(a.line)) || (readingAt(b, now) - readingAt(a, now))
  || (Number(a.stale) - Number(b.stale))
  || ((isMeasure(a.ageSeconds) ? a.ageSeconds : Infinity) - (isMeasure(b.ageSeconds) ? b.ageSeconds : Infinity))
  || a.id.localeCompare(b.id)
// 묶음의 자리 - 기본 계정, 없으면 id 차례의 첫 행. 읽기가 바뀌어도 칸의 id 와 자리가 움직이지 않는다
const anchorFirst = (a, b) => (Number(b.isDefault) - Number(a.isDefault)) || a.id.localeCompare(b.id)

/** 같은 벤더 · 메일의 행을 좌석(한도)마다 나눈다 - 아는 플랜마다 한 묶음이고, 플랜을 모르는 행은 아는 플랜이 꼭 하나일 때만 그 묶음에 든다(아는 플랜이 없으면
 *  모르는 것끼리 한 묶음). 아는 플랜이 둘 이상이면 어느 좌석의 것인지 몰라 하나씩 따로 선다. 행의 차례(최악순 - 사용량이 바뀌면 바뀐다)와 상관없이 같은 답이다. */
function seatsOf(members) {
  const known = new Map()
  const unknown = []
  for (const row of members) {
    const plan = identityOf(row.plan)
    if (!plan) unknown.push(row)
    else if (known.has(plan)) known.get(plan).push(row)
    else known.set(plan, [row])
  }
  const seats = [...known.values()]
  if (seats.length === 0) return [unknown]
  if (seats.length === 1) return [[...seats[0], ...unknown]]
  return [...seats, ...unknown.map((row) => [row])]
}

/** 레일의 계정 행을 구독 계정 하나에 한 행으로 합친다(owner 요청, 2026-11-06). `accountRows` 의 행은 응답의 `accounts[]` 하나 - 서버가 자격 폴더마다
 *  하나씩 주는 것(벤더의 기본 홈, 폴더를 따로 가진 에이전트마다 `<vendor>:agent-<에이전트 id>`, Settings 에서 더한 계정) - 라서, 같은 구독에 로그인한 폴더 둘이
 *  두 칸으로 섰다(사실상 에이전트별). 응답이 주는 구독의 신원은 메일뿐이므로(조직 · 계정 id 는 없다) **벤더와 메일**(대소문자 무시)이 같은 행을 한 행으로 묶되,
 *  같은 메일에 다른 플랜(개인 · 팀 좌석처럼 다른 한도)이 보이면 `seatsOf` 가 좌석마다 나눈다. 메일을 모르는 행은 신원을 몰라 묶지 않는다.
 *  묶은 행의 숫자 · 창 · 상태는 관측이 가장 새로운 읽기(`fresherFirst`)의 것이고 id · 기본 여부 · 자리는 `anchorFirst` 의 첫 행이 정한다. 행에는 묶인 계정 id(`accounts`)와
 *  그 계정을 쓰는 에이전트 이름(`agents` - 응답의 `agents[].account_id` 가 가리키는 것만, 로스터 차례)이 붙는다. 둘 이상 묶인 행은 이름표를 떼고(이름표는 폴더 하나 -
 *  대개 에이전트 하나 - 의 것이다) `default` 나 순번으로 꼬리를 단다(D703 - 메일은 꼬리가 아니다). 최악순으로 돌려준다. `now` 는 관측 시각을 모르는 읽기의 조회 시각을 재는 지금(ms)이다.
 *  Usage 탭은 이 함수를 쓰지 않는다 - 거기서는 폴더마다의 칸이 그대로다. */
export function subscriptionRows(rows, snapshot = null, { now = Date.now() } = {}) {
  const list = (Array.isArray(rows) ? rows : []).filter((r) => r && typeof r === 'object' && isText(r.id) && isText(r.vendor))
  const order = new Map(list.map((row, i) => [row, i]))
  const buckets = new Map()
  const groups = []
  for (const row of list) {
    const email = identityOf(row.email)
    if (!email) {
      groups.push([row])
      continue
    }
    const key = `${row.vendor}\n${email}`
    if (!buckets.has(key)) buckets.set(key, [])
    buckets.get(key).push(row)
  }
  for (const members of buckets.values()) groups.push(...seatsOf(members))
  // 묶음의 차례는 그 묶음의 첫 행이 들어온 차례 - 아래 최악순 정렬의 같은 값 사이 차례가 들어온 차례를 따른다
  groups.sort((a, b) => Math.min(...a.map((r) => order.get(r))) - Math.min(...b.map((r) => order.get(r))))
  const agents = snapshot && typeof snapshot === 'object' && Array.isArray(snapshot.agents)
    ? snapshot.agents.filter((a) => a && typeof a === 'object' && isText(a.account_id)) : []
  const merged = groups.map((members) => {
    const anchor = members.slice().sort(anchorFirst)[0]
    const best = members.slice().sort(fresherFirst(now))[0]
    const ids = members.map((r) => r.id)
    const seenIds = new Set()
    const entries = []
    for (const a of agents) {
      if (!ids.includes(a.account_id)) continue
      const agentId = isText(a.id) ? a.id.trim() : ''
      const raw = isText(a.name) ? a.name : agentId || null
      const base = raw ? outerLabel(raw, agentId) : null
      if (!base) continue
      const dedupeKey = agentId || base
      if (seenIds.has(dedupeKey)) continue
      seenIds.add(dedupeKey)
      entries.push({ id: agentId, name: base })
    }
    // 메일을 걷은 뒤 서로 다른 에이전트가 같은 표시 이름으로 겹치면(예: `Claude` 와 `Claude · a@b.com`), 에이전트 id 기준의 고유한 이름표로 구분해 `Shared by` 가 사라지지 않게 한다(D703)
    const counts = new Map()
    for (const e of entries) counts.set(e.name, (counts.get(e.name) || 0) + 1)
    const occ = new Map()
    const users = entries.map((e) => {
      if ((counts.get(e.name) || 0) <= 1) return e.name
      const n = (occ.get(e.name) || 0) + 1
      occ.set(e.name, n)
      const safeId = e.id && !hasEmail(e.id) ? e.id : ''
      if (n === 1 && safeId && safeId.toLowerCase() === e.name.toLowerCase()) return e.name
      const suffix = safeId && safeId.toLowerCase() !== e.name.toLowerCase() ? safeId : n
      return `${e.name} (${suffix})`
    })
    return {
      ...best,
      id: anchor.id,
      email: anchor.email || best.email,
      label: members.length > 1 ? null : anchor.label,
      isDefault: anchor.isDefault,
      accounts: [anchor.id, ...ids.filter((id) => id !== anchor.id).sort()],
      agents: users,
    }
  })
  return worstFirst(tagVendors(merged))
}

/** 행(또는 계정)을 벤더로 묶는다 — 묶음의 순서는 처음 나온 순서(행이 최악순이면 가장 나쁜 계정의 벤더가 먼저), 묶음 안은 들어온 순서. */
export function groupByVendor(items) {
  const groups = []
  const byVendor = new Map()
  for (const item of items || []) {
    if (!item || !isText(item.vendor)) continue
    let g = byVendor.get(item.vendor)
    if (!g) {
      g = { vendor: item.vendor, name: vendorName(item.vendor), items: [] }
      byVendor.set(item.vendor, g)
      groups.push(g)
    }
    g.items.push(item)
  }
  return groups
}

/** 접힌 사이드바에 올릴 줄과 넘친 수. */
export function sidebarLines(rows, max = MAX_LINES) {
  const withLine = (rows || []).filter((r) => r.line)
  return { lines: withLine.slice(0, max), more: Math.max(0, withLine.length - max) }
}

/** 트리거의 접근 이름 꼬리 — `Claude 34% used, Codex 13% used`(같은 벤더의 계정이 여럿이면 `Claude (work) 34% used`).
 *  줄이 없으면 `no usage data yet`. */
export function summaryText(rows, mode) {
  const parts = (rows || []).filter((r) => r.line).map((r) => `${r.title || r.name} ${percentText(r.percent, mode)} ${mode === 'left' ? 'left' : 'used'}`)
  return parts.length ? parts.join(', ') : 'no usage data yet'
}
