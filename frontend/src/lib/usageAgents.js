// 사용량 창(레일의 Usage 창)의 Agents 칸 — 순수 판정 · 서식 모듈. React 를 부르지 않는다(node 로 직접 읽는다 — tests/surface/test_footer_status_logic.py).
//
// 행마다 두 가지를 말한다:
//   · 그 에이전트의 계정 · 모델에 걸리는 한도 중 지금 쓸 수 있는 버킷의 used % — 사용량 응답의 `agents[]` 이고(서버 `usage.snapshot` 의 행 — 레일의 캐시 읽기
//     `?cached=1` 에도 실려 온다) Agent Hub 카드의 사용량 한 줄과 같은 규칙이다(`agentCard.cardUsage` - `usableNow` 의 `fixedModel`). 쿼터를 모르면(`quota.known`
//     거짓) 없다. 응답은 읽은 때의 사진이라 지금 시각으로 다시 잰다(안 그러면 읽기가 실패하는 동안 이미 리셋된 100% 가 빨간 채 남는다):
//       - 그 뒤에 리셋된 창(`resets_at` <= 지금)은 지금 한도가 아니다 - 걷는다. 걸리는 창이 전부 리셋됐으면 퍼센트 대신 모름(`--` · `Unknown, last read 6m ago`)이다.
//       - 묵음(`stale`)은 서버가 읽은 때 신선하지 않다고 했거나(`quota.fresh` 거짓) 자료의 나이가 지금 5분(`STALE_AFTER_S`, 계정 줄과 같은 문턱)을 넘은 것이다.
//         나이는 서버가 잰 그때의 나이(`quota.stale_seconds`, 없으면 `quota.as_of`)에 마지막으로 읽은 뒤 지난 시간(`at`)을 더한다 - 읽기가 실패하는 동안에도 쌓인다.
//   · 고른 기간에 쓴 만큼(`use`) — 창의 Models 가 읽은 한 벌(`GET /api/usage/summary`)의 에이전트 갈래다. Chat 과 Nabla 의 실행을 함께 센다(`agentUse`).
// 순서는 그 기간의 토큰이 많은 것부터이고, 같으면 응답의 순서(로스터 순서, Del 이 끝)다.
import { cardUsage } from './agentCard.js'
import { outerLabel } from './privateText.js'
import { formatAge, parseIsoMs, resetMs, STALE_AFTER_S, UNKNOWN_TEXT, unknownSince } from './usageBar.js'

// 서버 `usage_ledger.number` 와 같다 — 유한하고 음수가 아닌 숫자만 값이다(모르는 값은 0 과 다르다)
const isMeasure = (v) => typeof v === 'number' && Number.isFinite(v) && v >= 0
const count = (v) => (isMeasure(v) ? v : 0)
const isText = (v) => typeof v === 'string' && v.length > 0
const objectOr = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {})

/** 에이전트 하나가 그 기간에 쓴 만큼 `{ turns, tokens, unknown_token_turns, floor_turns }`(에이전트 갈래의 한 행과 같은 이름이라 `usageModel.tokensCell` 이 그대로 읽는다),
 *  쓴 적이 없으면 null. `rows` 는 요약의 `breakdown.agent` 다. 설치된 앱으로 Chat 에서 바로 쓴 턴은 그 계정의 행(`basic:<instance>`)에 서고 `agent_id` 가 에이전트를 말한다. */
export function agentUse(rows, id) {
  const mine = (Array.isArray(rows) ? rows : []).filter((r) => r && (r.id === id || r.agent_id === id))
  const sum = (key) => mine.reduce((n, r) => n + count(r[key]), 0)
  if (sum('turns') === 0) return null
  return { turns: sum('turns'), tokens: mine.some((r) => isMeasure(r.tokens)) ? sum('tokens') : null,
    unknown_token_turns: sum('unknown_token_turns'), floor_turns: sum('floor_turns') }
}

/** 쿼터 자료의 지금 나이(초) — 서버가 읽은 때의 나이(`stale_seconds`, 없으면 `as_of` 에서 잰다)에 그 응답을 읽은 뒤 지난 시간을 더한다. 모르면 null. */
export function quotaAge(quota, { now = Date.now(), at = null } = {}) {
  const q = objectOr(quota)
  const since = isMeasure(at) ? Math.max(0, (now - at) / 1000) : 0
  if (isMeasure(q.stale_seconds)) return q.stale_seconds + since
  const asOf = parseIsoMs(q.as_of)
  return asOf !== null ? Math.max(0, (now - asOf) / 1000) : null
}

/** 한 에이전트의 한도 — `cardUsage` 의 값에 `stale` · `unknown` · `note` 를 더한 것이거나 null(쿼터를 모른다).
 *  지금 시각으로 리셋된 창을 걷은 뒤에 고른다. 걸리는 창이 전부 리셋됐으면 `{ unknown: true, text: '--', note: 'Unknown, last read 6m ago' }` 이다. */
export function agentLimit(agent, { now = Date.now(), at = null } = {}) {
  const a = objectOr(agent)
  const quota = objectOr(a.quota)
  if (quota.known !== true) return null
  const windows = (Array.isArray(quota.windows) ? quota.windows : []).filter((w) => w && typeof w === 'object' && isMeasure(w.percent))
  const live = windows.filter((w) => {
    const r = resetMs(w)
    return r === null || r > now
  })
  const age = quotaAge(quota, { now, at })
  const read = formatAge(age)
  if (windows.length && !live.length) {
    return { unknown: true, text: UNKNOWN_TEXT, percent: null, severity: null, stale: true, blocked: false, suffix: '',
      note: unknownSince(age), title: `The limit reset after the last read${read ? ` ${read} ago` : ''}; usage is unknown until the next read` }
  }
  const usage = cardUsage({ ...a, quota: { ...quota, windows: live } }, now)
  if (!usage) return null
  const stale = quota.fresh !== true || (age !== null && age > STALE_AFTER_S)
  return { ...usage, unknown: false, stale, note: null, title: stale && read ? `${usage.title} · last read ${read} ago` : usage.title }
}

/** 응답의 에이전트 행 → 창의 행 `{ id, name, runtime, vendor, model, detail, limit, use }`, 그 기간의 토큰이 많은 것부터.
 *  `vendor` 는 구독 계정의 벤더(`provider_id` - 계정 줄과 같은 로고), `detail` 은 이름의 툴팁(모델 - 메일은 싣지 않는다: 레일이 여는 바깥 표면이다, D703),
 *  `limit` 은 `agentLimit`(지금 시각 `now` 와 그 응답을 읽은 시각 `at` 으로 잰 한도)이거나 null, `use` 는 `agentUse`(`used` - 요약의 에이전트 갈래)다.
 *  응답이 이상하거나 행이 없으면 []. */
export function agentRows(snapshot, { now = Date.now(), at = null, used = [] } = {}) {
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot) || !Array.isArray(snapshot.agents)) return []
  const rows = snapshot.agents.filter((a) => a && typeof a === 'object' && !Array.isArray(a) && isText(a.id)).map((a) => {
    const model = isText(a.model_id) ? a.model_id : null
    return {
      id: a.id,
      name: outerLabel(isText(a.name) ? a.name : a.id, a.id) || a.id,
      runtime: isText(a.runtime) ? a.runtime : null,
      vendor: isText(a.provider_id) ? a.provider_id : null,
      model,
      detail: a.runtime === 'platform' ? 'Platform harness · uses the selected agent' : model || '',
      limit: agentLimit(a, { now, at }),
      use: agentUse(used, a.id),
    }
  })
  const weight = ({ use }) => (use ? use.tokens ?? 0 : -1)
  return rows.sort((a, b) => weight(b) - weight(a))
}
