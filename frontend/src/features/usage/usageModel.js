// Usage 화면(D671)의 순수 규칙 — 기간 · 갈래 · 숫자와 빈 칸의 말. 서버(`GET /api/usage/summary`)가 센 값을 다시 더하거나 어림하지 않는다:
// 모르는 칸은 `—` 이고 왜 모르는지는 툴팁이 말한다(옛 `Unknown` 열을 갈음한다). 구독 턴은 토큰만 보이고 돈은 모델 카탈로그 단가로 센 종량 호출과
// Chat 의 Del 이 OpenRouter 에 쓴 돈(중계가 요청마다 적은 값 - 까닭 `relay`, D671 결정 11)이다.
import { friendlyModelLabel } from '../../lib/format.js'
import { outerLabel } from '../../lib/privateText.js'

export const PERIODS = [
  { value: 'today', label: 'Today' }, { value: '7d', label: '7 days' },
  { value: '30d', label: '30 days' }, { value: '90d', label: '90 days' },
]

// 갈래 — 사람(Person)은 조직 안에서만 생기는 갈래라 이 판에는 없다(조직 화면이 서면 그 슬롯이 더한다)
export const DIMENSIONS = [
  { value: 'agent', label: 'Agent' }, { value: 'model', label: 'Model' },
  { value: 'team', label: 'Team' }, { value: 'project', label: 'Project' },
]

const NONE_NAME = { agent: 'Unattributed', model: 'Unknown model', team: 'No team', project: 'No project' }

export const MISSING = '—'
export const TIPS = {
  subscription: 'Subscription turns show tokens only.',
  unpriced: 'The model catalog has no price for these calls.',
  partial: 'Some calls could not be priced, so this is a lower bound.',
  noTokens: 'These turns reported no token counts.',
  floor: 'Some turns did not report every token, so this is a lower bound.',
  spend: 'Spend is shown to the owner of this computer.',
  relay: "Del's OpenRouter cost is counted per request, and requests have no project. It shows in the No project row.",
}

// 1.2M · 640k · 342 — 정확한 수는 툴팁이 든다
export function compact(n) {
  if (typeof n !== 'number' || !Number.isFinite(n)) return MISSING
  const abs = Math.abs(n)
  if (abs >= 1e9) return `${+(n / 1e9).toFixed(1)}B`
  if (abs >= 1e6) return `${+(n / 1e6).toFixed(1)}M`
  if (abs >= 1e4) return `${Math.round(n / 1e3)}k`
  if (abs >= 1e3) return `${+(n / 1e3).toFixed(1)}k`
  return n.toLocaleString('en-US')
}

export const usd = (v) => `$${v.toFixed(v >= 1 || v === 0 ? 2 : 4)}`

// 엔진이 알린 이름과 id 는 주소일 수 있다 - 글 · 툴팁 · DOM 식별자로 내기 전에 걷는다(D703)
export const rowId = (row) => outerLabel(row.id, 'none')

// 모델의 날 id(`openai/gpt-6-luna`)는 사람 말(`GPT-6 Luna`)로 적는다 - id 는 툴팁이 든다
export function rowName(dim, row) {
  if (!row.name || (dim === 'model' && row.id === '?')) return NONE_NAME[dim]
  const name = outerLabel(row.name, outerLabel(row.id, NONE_NAME[dim]))
  return dim === 'model' ? friendlyModelLabel(null, name) : name
}

// 토큰 칸 — {text, tip}. 아무 수도 못 받았으면 `—`
export function tokensCell(row) {
  if (row.tokens == null) return { text: MISSING, tip: TIPS.noTokens }
  const notes = []
  if (row.unknown_token_turns > 0) notes.push(`${row.unknown_token_turns} ${row.unknown_token_turns === 1 ? 'turn' : 'turns'} reported no tokens.`)
  if (row.floor_turns > 0) notes.push(TIPS.floor)
  return { text: compact(row.tokens), tip: [`${row.tokens.toLocaleString('en-US')} tokens${notes.length ? '.' : ''}`, ...notes].join(' ') }
}

/** 사용량 창의 에이전트가 그 기간에 쓴 만큼 — `640k tokens`, 토큰을 모르면 `4 turns`, 쓴 적이 없으면 `Not used`. `use` 는 `usageAgents.agentUse` 다. */
export function usedLine(use) {
  if (!use) return { text: 'Not used', tip: undefined }
  const { text, tip } = tokensCell(use)
  if (text === MISSING) return { text: `${use.turns.toLocaleString('en-US')} ${use.turns === 1 ? 'turn' : 'turns'}`, tip }
  return { text: `${text} tokens`, tip }
}

// 값을 못 매긴 호출의 까닭(서버 `unpriced_reasons`, `usage_api_cost.REASONS`) — 단가가 있는데 토큰 · 시각이 없던 호출을 "단가 없음" 으로 말하지 않는다
const REASON_TIPS = {
  no_price: TIPS.unpriced,
  no_tokens: 'Some calls reported no measured tokens.',
  estimated: 'Some calls reported estimated tokens only.',
  no_time: 'Some calls have no time, and their price depends on it.',
}

function reasonText(row) {
  const keys = Object.keys(row.unpriced_reasons || {}).filter((k) => row.unpriced_reasons[k] > 0)
  if (!keys.length) return TIPS.unpriced
  return keys.map((k) => REASON_TIPS[k] || TIPS.unpriced).filter((t, i, all) => all.indexOf(t) === i).join(' ')
}

// API 비용 칸 — 구독 · 모르는 단가는 `—` 와 그 까닭, 일부만 아는 합은 수와 하한이라는 말
// 값이 없는 칸의 까닭 — 단가 없음 · 중계의 Del(그 돈은 No project 줄) · 구독
export function missingCostTip(row) {
  if (row.cost_reason === 'unpriced') return reasonText(row)
  return row.cost_reason === 'relay' ? TIPS.relay : TIPS.subscription
}

// 값에 든 Del 의 OpenRouter 몫 — 그 칸의 툴팁 꼬리
function relayNote(row) {
  return typeof row.relay_cost_usd === 'number' && row.relay_cost_usd > 0 ? ` Del's OpenRouter requests: ${usd(row.relay_cost_usd)}.` : ''
}

export function costCell(row) {
  if (row.cost_usd == null) return { text: MISSING, tip: missingCostTip(row) }
  const base = row.cost_reason === 'partial' ? `${TIPS.partial} ${reasonText(row)}` : `$${row.cost_usd.toFixed(6)}`
  return { text: usd(row.cost_usd), tip: base + relayNote(row) }
}

// "2m ago" · "3h ago" · "yesterday" · "Nov 2"
export function lastUsed(iso, now = Date.now()) {
  const at = Date.parse(iso)
  if (!Number.isFinite(at)) return MISSING
  const mins = Math.max(0, Math.round((now - at) / 60_000))
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  if (mins < 24 * 60) return `${Math.round(mins / 60)}h ago`
  if (mins < 48 * 60) return 'yesterday'
  return new Date(at).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

// 토큰 칸의 Chat · run 몫 — 엔진이 아직 보고하지 않았으면 그렇다고 말한다(0% 로 읽히지 않게). 채팅 엔진이 아예 없는 판(공개판이거나 구성하지 않았다 -
// 서버의 `engine.configured` 가 false)에는 셀 Chat 이 없으므로 센 것만 말한다. 칸이 없으면(옛 서버) 엔진이 있다고 본다
export function shareText(totals, reporting, configured = true) {
  if (!reporting) return configured === false ? 'From runs, Tasks and Routines' : 'Chat turns are not counted yet.'
  const all = (totals?.chat_tokens || 0) + (totals?.run_tokens || 0)
  if (!all) return 'Chat and runs'
  const chat = Math.round((totals.chat_tokens / all) * 100)
  return `Chat ${chat}% · runs ${100 - chat}%`
}

export function turnsText(totals, reporting) {
  if (!reporting) return 'From runs, Tasks and Routines'
  return `${(totals?.chat_turns || 0).toLocaleString('en-US')} in Chat · ${(totals?.run_turns || 0).toLocaleString('en-US')} runs`
}

export function ageText(ms) {
  if (!Number.isFinite(ms)) return null
  const mins = Math.max(0, Math.round(ms / 60_000))
  return mins < 1 ? 'Updated just now' : mins < 60 ? `Updated ${mins}m ago` : `Updated ${Math.round(mins / 60)}h ago`
}

// 기간이 비었는가 - 턴이 아직 0 이라도 Del 중계 요청(`relay_requests`)이나 API 지출(`cost_usd`)이 집계된 기간은 Breakdown · By day 를 보인다
export function isEmptyPeriod(summary) {
  if (summary == null) return false
  const t = summary.totals
  return !((t?.turns > 0) || (t?.relay_requests > 0) || (typeof t?.cost_usd === 'number' && t.cost_usd > 0))
}

// 한도 퍼센트의 글자색(사용량 창, D724) - 위험만 빨갛고 묵은 값은 흐리다
export const limitTone = (severity, stale) => (stale ? 'text-dim' : severity === 'critical' ? 'text-err' : 'text-ink')
