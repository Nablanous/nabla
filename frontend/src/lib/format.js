import { plainErrorLine } from './plainText.js'

// 토큰 수 표기: 950 → "950", 12345 → "12.3k", 1234567 → "1.23M"
export function fmtTokens(n) {
  if (n == null || !(n > 0)) return null
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(2) + 'M'
  if (n >= 1_000) return (n / 1_000).toFixed(1) + 'k'
  return String(n)
}

// submodel 미지정 노드가 '실제로 도는' 모델명 — CLI 는 cli_model, API 는 api.model.
// submodels[0] 이 아니다: 기본 모델이 목록 첫 항목과 다른 엔트리가 있다(2026-10-19: claude-api 는 api.model=claude-sonnet-5,
// 첫 항목=claude-fable-5-1). 첫 항목을 기본으로 표시하면 UI 와 실행이 어긋난다(비싼 모델인 줄 알고 싼 모델을 돌린다).
export const defaultModelName = (m) =>
  m?.cli_model || m?.api?.model || (m?.submodels || [])[0] || ''

// 이름에 계열과 판이 다 있는 모델(`gpt-6.4-astra` · `claude-opus-5-7`) - 라벨이 없어도 사람 말로 부를 수 있다. 제공자 길이 붙은 이름(`openai/…`)은
// 같은 모델이 둘일 수 있어 여기 들지 않는다.
const SPOKEN_MODEL = /^(?:claude-[a-z]+|gpt|gemini|grok|composer)-\d[\w.-]*$/

// submodel 표시명 — registry entry.submodel_labels 의 라벨 우선. 라벨이 slug 와 대소문자만 다르면(새로 발견한 Codex 모델의 "GPT-6.4-Astra") 라벨이 없는 것과 같다.
// 목록에서 내려간 옛 모델은 라벨도 없지만 저장한 에이전트에는 남는다 - 이름으로 푼다.
export function submodelLabel(entry, slug) {
  const label = entry?.submodel_labels?.[slug]
  if (typeof label === 'string' && label.toLowerCase() !== String(slug).toLowerCase()) return label
  return entry?.superseded_by?.[slug] || SPOKEN_MODEL.test(slug) ? friendlyModelLabel(entry, slug) : slug
}

// 좁은 자리의 모델 이름 - 라벨이 있으면 그것(D814: 벤더가 지금 부르는 이름), 없으면 제공자 접두를 뗀 slug
export function shortModelLabel(entry, slug) {
  const name = typeof slug === 'string' ? slug : ''
  const label = submodelLabel(entry, name)
  return label === name ? name.split('/').pop() : label
}

// 화면에 날 모델 id(`claude-sonnet-4-6` · `anthropic/claude-sonnet-5-5` · `agent-default`)를 그대로 찍지 않기 위한 사람 말 변환.
const MODEL_BRAND = Object.freeze({
  claude: 'Claude', gpt: 'GPT', o1: 'o1', o3: 'o3', o4: 'o4', gemini: 'Gemini', grok: 'Grok',
  kimi: 'Kimi', deepseek: 'DeepSeek', hermes: 'Hermes', llama: 'Llama', qwen: 'Qwen', mistral: 'Mistral',
})
export function friendlyModelLabel(entry, slug) {
  const raw = typeof slug === 'string' ? slug.trim() : ''
  if (!raw) return ''
  const custom = entry?.submodel_labels?.[raw]
  if (typeof custom === 'string' && custom.trim() && custom.trim().toLowerCase() !== raw.toLowerCase()) return custom.trim()
  const bare = raw.includes('/') ? raw.slice(raw.lastIndexOf('/') + 1) : raw
  if (bare === 'agent-default') return 'Default model'
  // 꼬리의 날짜 도장(`-20250929`)과 Labs 의 판(`@r3`)을 벗기고, 인접한 숫자 조각(`4-6` -> `4.6`)을 판 번호로 잇는다
  const clean = bare.replace(/@r\d+$/, '').replace(/-\d{8}$/, '')
  const parts = clean.split(/[-_]+/).filter(Boolean)
  if (!parts.length) return raw
  const words = []
  for (let i = 0; i < parts.length; i += 1) {
    const part = parts[i]
    const low = part.toLowerCase()
    if (/^\d+$/.test(part) && i + 1 < parts.length && /^\d+$/.test(parts[i + 1])) {
      words.push(`${part}.${parts[i + 1]}`)
      i += 1
    } else if (Object.prototype.hasOwnProperty.call(MODEL_BRAND, low)) {
      words.push(MODEL_BRAND[low])
    } else if (/^\d+[a-z]$/i.test(part)) {
      words.push(part.toUpperCase())
    } else {
      words.push(part.charAt(0).toUpperCase() + part.slice(1))
    }
  }
  return words.join(' ').replace(/^GPT (?=\d)/, 'GPT-')          // OpenAI 가 부르는 모양이다: `GPT-6.4 Astra`
}

export const USAGE_LIMITED_STATUS = 'usage_limited'
// 한도 초과의 화면 글은 영어 한 벌이다(ui-overhaul C13 · S26). 서버가 `usage_limit.label` 에 실어 보내는 한국어 문구는 읽지 않는다 - 화면은 이 글을 그린다.
// 이름의 `_EN` 은 옛 한국어 짝(`_KO`)을 걷고도 남겼다: `features/agent-hub/teamCard.js` 가 이 이름으로 읽는다.
export const USAGE_LIMITED_LABEL_EN = 'Usage limit reached'

// 실행/노드 상태 → 한눈에 읽히는 영문 라벨 (run 상태 + 노드 상태 공용)
const STATUS_LABEL = {
  completed: 'Completed', done: 'Completed', ok: 'OK', running: 'Running',
  failed: 'Failed', timeout: 'Timed out', parse_error: 'Bad format',
  aborted_budget: 'Call cap reached', verification_failed: 'Verification failed', stopped: 'Stopped', error: 'Error',
  skipped: 'Skipped',
  usage_limited: USAGE_LIMITED_LABEL_EN,
  // 이벤트 v2 노드 상태(D108) — waiting 은 '사람이 필요하다'는 뜻이라 그 말로 쓴다
  idle: 'Idle', queued: 'Queued', waiting: 'Needs you',
}
export const statusLabel = (s) => STATUS_LABEL[s] || s || ''

// 서버가 상태에 붙인 까닭 - 여기 없는 코드는 상태가 이미 한 말이라 비우고, 오류 글은 사람이 읽는 한 줄로 바꾼다(D736)
const REASON_LABEL = {
  awaiting_permission: 'needs your approval', awaiting_input: 'needs your answer', rejected: 'not approved', permission_denied: 'not approved',
  approval_hook_missing: 'could not ask for approval', needs_cost_approval: 'needs a cost approval', cost_bound_unavailable: 'cost could not be capped',
  spend_limit_reached: 'spend limit reached', usage_limited: 'usage limit reached', aborted_budget: 'call cap reached', timeout: 'timed out',
  parse_error: 'bad format', branch: 'branch not taken', resume: 'done earlier', no_items: 'nothing to do',
}
export function reasonLabel(reason) {
  const text = String(reason || '').replace(/^errored(?:: |$)/, '')
  return REASON_LABEL[text] || (/^[a-z]+(?:_[a-z]+)*$/.test(text) ? '' : plainErrorLine(text, ''))
}

/** `Skipped · branch not taken` */
export const statusLine = (status, reason) => [statusLabel(status), reason !== status && reasonLabel(reason)].filter(Boolean).join(' · ')

// 노드 id → 사람이 읽는 제목. role.title 이 없는 노드(옛 팀·펼친 패턴)의 폴백이다.
// `debater_a` → "Debater A", `blk.final_critic` → "Final Critic", `worker#2` → "Worker 2".
export function humanizeId(id) {
  const base = String(id || '').split('.').pop().replace('#', ' ')
  return base.replace(/[_-]+/g, ' ').trim().replace(/\b\w/g, (c) => c.toUpperCase())
}

/** 기계 이름을 사람이 읽는 한 마디로 - `create_new_sketch` · `readFile` → `Create new sketch` · `Read file` */
export const spokenName = (name) => String(name || '').replace(/([a-z0-9])([A-Z])(?=[a-z])/g, (_, before, letter) => `${before} ${letter.toLowerCase()}`)
  .replace(/[_.:/-]+/g, ' ').trim().replace(/^./, (letter) => letter.toUpperCase())

// 모델 · 팀 id → 화면 이름. 노드 id 와 달리 점 앞도 이름이다(`alpha-5.1` → "Alpha 5.1"). `ids` 에 같은 이름이 되는 다른 id 가 있으면 id 그대로 둔다.
const idWords = (id) => String(id || '').replace(/[_-]+/g, ' ').trim().replace(/(^| )\w/g, (c) => c.toUpperCase())
export function nameFromId(id, ids = []) {
  return ids.some((other) => other !== id && idWords(other) === idWords(id)) ? id : idWords(id)
}

// 날짜 한 마디: "Jan 2", 올해가 아니면 "Jan 2, 2025"(브라우저 시간대)
export function fmtDay(at, now = Date.now()) {
  const d = new Date(at)
  const year = d.getFullYear() === new Date(now).getFullYear() ? {} : { year: 'numeric' }
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...year })
}

// 상대 시간: "just now" · "5m ago" · "3h ago" · "2d ago" · 그 이상은 날짜(fmtDay)
export function relTime(iso, now = Date.now()) {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, (now - t) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  if (s < 86400 * 7) return `${Math.floor(s / 86400)}d ago`
  return fmtDay(t, now)
}

// ── 시간 표기(D118 R10) — 화면마다 따로 적던 셋을 여기 한 곳에 ──

// 시각 — "9/25, 14:02"(브라우저 시간대). 화면의 시각은 모두 24시간제이고 로캘을 타지 않는다: Chat 도 같다(`pinnedClientSettings.ts`)
export const fmtClock = (iso) => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-US', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
}

// 사용량 한도 리셋 시각 — 파싱 가능한 시각만 로컬 시각으로 표기하고, 모르면 null(생략)
export const fmtResetTime = (iso) => {
  if (!iso || typeof iso !== 'string') return null
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return fmtClock(iso)
}

const USAGE_LIMIT_RE = /\b429\b|too many requests|rate[ _-]?limit|usage[ _-]?limit|quota[ _-]?exceeded|insufficient[ _-]?quota|resource[ _-]?exhausted|5[ -]?hour[ _-]?limit|weekly[ _-]?limit|usage[ _-]?cap|credit balance is too low|billing[ _-]?hard[ _-]?limit|exceeded your current quota|reached your (?:usage|rate|spend|spending) limit|hit your (?:usage|rate)? ?limit|out of (?:extra )?usage|rate_limit_error/i

function normalizeUsageLimit(ul, fallbackEmail = null) {
  if (!ul || typeof ul !== 'object') return null
  // 서버의 `label`(한국어) · `label_en` 은 옮겨 담지 않는다 - 화면이 읽는 칸이 아니고, 글은 USAGE_LIMITED_LABEL_EN 하나다
  return {
    status: USAGE_LIMITED_STATUS,
    email: ul.email || fallbackEmail || null,
    resets_at: ul.resets_at || null,
    reason: ul.reason || null,
    provider: ul.provider || null,
  }
}

export function extractUsageLimit(record, fallbackEmail = null) {
  if (!record || typeof record !== 'object') return null
  const email = fallbackEmail || record.email || record.account?.email || null
  if (record.usage_limit && typeof record.usage_limit === 'object') {
    return normalizeUsageLimit(record.usage_limit, email)
  }
  // 검증 미통과 run(D413)은 백엔드가 한도 초과 여부를 이미 가렸다 — 끝내 판정하지 못한 판정자의 마지막 호출만 원인 후보다(`_run_usage_limit`).
  // 최상위 `usage_limit` 이 없다는 것이 "한도 때문이 아니다" 는 답이라 노드 기록을 다시 훑지 않는다: 앞 회차에 회복한 429 가 남아 있어도 검증 실패를 가리지 않는다
  if (record.status === 'verification_failed') return null
  // 스웜이 든 run(D765)도 같다 - 일꾼이 걸린 한도는 그 조각을 다른 계정이 메우므로 run 의 한도가 아니고, 스웜을 멈춘 한도만 서버가 최상위 칸에 적는다
  if (Array.isArray(record.swarms) && record.swarms.length) return null
  if (record.last_probe && typeof record.last_probe === 'object') {
    const fromProbe = extractUsageLimit(record.last_probe, email)
    if (fromProbe) return fromProbe
  }
  if (Array.isArray(record.executions)) {
    for (let i = record.executions.length - 1; i >= 0; i--) {
      const fromExec = extractUsageLimit(record.executions[i], email)
      if (fromExec) return fromExec
    }
  }
  if (Array.isArray(record.node_executions)) {
    for (let i = record.node_executions.length - 1; i >= 0; i--) {
      const fromExec = extractUsageLimit(record.node_executions[i], email)
      if (fromExec) return fromExec
    }
  }
  if (record.node_states && typeof record.node_states === 'object') {
    for (const st of Object.values(record.node_states)) {
      if (st?.reason === USAGE_LIMITED_STATUS || st?.state === USAGE_LIMITED_STATUS || st?.usage_limit) {
        return normalizeUsageLimit(st.usage_limit || { reason: st.reason }, email)
      }
    }
  }
  if (
    record.status === USAGE_LIMITED_STATUS ||
    record.status_detail === USAGE_LIMITED_STATUS ||
    record.state === USAGE_LIMITED_STATUS ||
    record.reason === USAGE_LIMITED_STATUS ||
    record.last_result === USAGE_LIMITED_STATUS
  ) {
    return normalizeUsageLimit(
      record.usage_limit || { resets_at: record.resets_at || null, reason: record.reason || record.error || null },
      email,
    )
  }
  const isFailure =
    record.ok === false ||
    ['failed', 'error', 'backoff', 'usage_limited'].includes(record.status) ||
    ['failed', 'error', 'backoff', 'usage_limited'].includes(record.state) ||
    ['failed', 'error', 'backoff', 'usage_limited'].includes(record.last_result)
  if (isFailure) {
    const text = [record.reason, record.error, record.backoff_reason, record.stderr, record.output_preview, record.output_raw]
      .filter((x) => typeof x === 'string' && x)
      .join('\n')
    if (text && USAGE_LIMIT_RE.test(text)) {
      return normalizeUsageLimit({ reason: text, resets_at: record.resets_at || record.backoff_until || null }, email)
    }
  }
  return null
}

export function effectiveStatus(record) {
  if (!record) return ''
  if (typeof record === 'string') return record
  if (extractUsageLimit(record)) return USAGE_LIMITED_STATUS
  return record.status_detail || record.status || record.state || ''
}

export function resolveRunAccountEmail(record, roster = []) {
  if (!record || typeof record !== 'object') return null
  const ul = extractUsageLimit(record)
  if (ul?.email) return ul.email
  const list = Array.isArray(roster) ? roster : []
  const byId = new Map(list.map((a) => [a.id, a]))
  const candidates = [
    record.agent_id,
    record.agent_ref,
    record.owner_agent_id,
    record.model,
    ...(Array.isArray(record.executions) ? record.executions.map((e) => e.agent_id || e.model) : []),
    ...(Array.isArray(record.node_executions) ? record.node_executions.map((e) => e.agent_id || e.model) : []),
    ...(record.node_states && typeof record.node_states === 'object' ? Object.values(record.node_states).map((s) => s?.agent_id) : []),
  ].filter(Boolean)
  for (const raw of candidates) {
    const key = String(raw).replace(/^roster:/, '')
    const agent = byId.get(key) || list.find((a) => a.engine?.model_id === key || a.harness_id === key)
    const email = agent?.email || agent?.account?.email || agent?.usage_limit?.email || agent?.last_probe?.usage_limit?.email
    if (email) return email
  }
  return null
}

// 걸린 시간 — "4.2s" · "37s" · "2m 5s"(ms 를 받는다). 타임라인 막대·노드 경과
export const fmtDuration = (ms) => {
  if (!(ms >= 0)) return ''
  const s = ms / 1000
  if (s < 10) return `${s.toFixed(1)}s`
  if (s < 90) return `${Math.round(s)}s`
  const m = Math.floor(s / 60)
  return `${m}m ${Math.round(s - m * 60)}s`
}

// 기록 시각의 짧은 꼴 — "09-25 14:02". 서버가 적은 ISO 문자열을 그대로 자른다(시간대 변환 없음 — 기록에 적힌 시각)
export const fmtStamp = (iso, now = Date.now()) => {
  if (!iso) return ''
  const age = now - Date.parse(iso)
  return String(iso).slice(age >= 180 * 86400_000 ? 0 : 5, 16).replace('T', ' ')
}

// 사람 말 시각(ui-overhaul C12) — "Today 14:02" · "Yesterday 09:15" · "Oct 21" · "Oct 21, 2025". 브라우저 시간대의 24시간제이고 로캘을 타지 않는다.
// run id · 해시 대신 쓰는 날짜 말이다. 읽을 수 없는 값은 빈 문자열이라 부른 쪽이 그 조각을 감춘다. 시각이 없는 옛 기록도 날짜는 나온다.
const MONTH_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export const fmtWhen = (iso, now = Date.now()) => {
  if (iso === null || iso === undefined || iso === '') return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const n = new Date(now)
  const dayStart = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const ago = Math.round((dayStart(n) - dayStart(d)) / 86400_000)      // 서머타임이 낀 날도 정수로
  const pad = (v) => String(v).padStart(2, '0')
  const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  if (ago === 0) return `Today ${clock}`
  if (ago === 1) return `Yesterday ${clock}`
  const day = `${MONTH_SHORT[d.getMonth()]} ${d.getDate()}`
  return d.getFullYear() === n.getFullYear() ? day : `${day}, ${d.getFullYear()}`
}

// 목록 줄 끝의 시각(D900) — 오늘이면 "14:02", 아니면 날짜 "Dec 29" 다. 온전한 시각은 툴팁(`fullWhen`)과 연 보고가 말한다
export const fmtRowTime = (iso, now = Date.now()) => {
  const when = fmtWhen(iso, now)
  return when.startsWith('Today') ? when.slice(6) : when && fmtDay(iso, now)
}

// 통화는 센트까지, 1센트 미만은 소액이 0으로 사라지지 않게 네 자리까지 보인다.
export const fmtCost = (value) => typeof value === 'number' && Number.isFinite(value)
  ? `$${value.toFixed(Math.abs(value) > 0 && Math.abs(value) < 0.01 ? 4 : 2)}` : '—'

// 옛 저장본의 표시 이름도 풀어 보인다. 엔티티 하나만 파싱해 이름 속 태그를 HTML로 실행하지 않는다.
export function displayName(value) {
  if (typeof value !== 'string') return value
  return value.replace(/&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);/g, (entity) => {
    const decoder = document.createElement('textarea')
    decoder.innerHTML = entity
    return decoder.value
  })
}
