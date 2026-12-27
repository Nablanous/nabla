// 에이전트 상세의 도구 줄이 말하는 사실(D661 1 · D662 4) - 순수 모듈이다(React · api.js 를 부르지 않는다). node 시험(tests/surface/test_tool_view_logic.py)이 표로 잰다.
//   · `surfaces` - 서버가 연결 줄마다(그리고 에이전트 단에) 짓는 닿는 자리 `{runs: {reachable, reason}, chat: {reachable, reason, measured}}`(backend/app_connections.py 의
//     `surfaces` · `agent_view`). 화면은 이것을 다시 짓지 않고(D106) 읽기만 한다: `Works in: Runs · Chat` 과, 닿지 않는 자리의 까닭. Chat 길은 실제 CLI 로 재기 전에는
//     `Chat (not yet measured)` 다(D661 6 - `measured` 가 거짓인 동안).
//   · `delivery` · `chat_delivery` - 그 에이전트의 앱이 Runs · Chat 에 닿는 길의 표 한 줄(backend/app_delivery.py 의 `public` · `chat_public`). 화면은 이름 · 상태 · 잰 날 ·
//     CLI 판만 말한다 - 수단(`method` - 명령 줄의 깃발 같은 구현 낱말)은 그리지 않는다(C11).
// 모르는 꼴은 안전한 쪽으로 읽는다: 닿는다고 말하지 않으면 닿지 않는다, 쟀다고 말하지 않으면 재지 않았다.

const str = (v) => (typeof v === 'string' ? v.trim() : '')
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : null)

export const RUNS = 'Runs'
export const CHAT = 'Chat'
export const CHAT_UNMEASURED = 'Chat (not yet measured)'

/** 서버의 `surfaces` 한 벌 → `{ runs: {reachable, reason}, chat: {reachable, reason, measured} }` 또는 null(그 칸이 없는 옛 서버) */
export function surfacesOf(raw) {
  const s = obj(raw)
  if (!s) return null
  const one = (v, chat) => {
    const o = obj(v) || {}
    const reachable = o.reachable === true
    const out = { reachable, reason: reachable ? '' : str(o.reason) }
    return chat ? { ...out, measured: reachable && o.measured === true } : out
  }
  return { runs: one(s.runs, false), chat: one(s.chat, true) }
}

/**
 * `Works in` 한 줄 - `{ text, places, tone, reasons }`. `places` 는 닿는 자리의 이름(`Runs` · `Chat` 또는 `Chat (not yet measured)`), `text` 는 그 줄
 * (`Works in: Runs · Chat (not yet measured)` - 닿는 자리가 없으면 `Not usable yet`), `tone` 은 ok(어디든 닿는다) · warn(아무 데도 안 닿는다).
 * `reasons` 는 닿지 않는 자리마다 `{ place, text }` 이고, 두 자리의 까닭이 같으면 하나(`Runs and Chat`)로 모은다.
 * `known` 은 에이전트 단의 `surfaces` 다 - 주면 그 까닭과 같은 줄의 까닭은 빼고(에이전트의 까닭은 목록 머리에 한 번 선다) 그 앱만의 까닭만 남긴다. 줄이 없으면 null.
 */
export function worksIn(surfaces, known = null) {
  const s = obj(surfaces)
  if (!s || !obj(s.runs) || !obj(s.chat)) return null
  const places = []
  if (s.runs.reachable) places.push(RUNS)
  if (s.chat.reachable) places.push(s.chat.measured ? CHAT : CHAT_UNMEASURED)
  const k = obj(known)
  const own = (place, side) => {
    const reason = side.reachable ? '' : str(side.reason)
    if (!reason) return null
    const agentSide = k && obj(k[place === RUNS ? 'runs' : 'chat'])
    if (agentSide && !agentSide.reachable && str(agentSide.reason) === reason) return null
    return { place, text: reason }
  }
  let reasons = [own(RUNS, s.runs), own(CHAT, s.chat)].filter(Boolean)
  if (reasons.length === 2 && reasons[0].text === reasons[1].text) reasons = [{ place: `${RUNS} and ${CHAT}`, text: reasons[0].text }]
  return {
    places,
    text: places.length ? `Works in: ${places.join(' · ')}` : 'Not usable yet',
    tone: places.length ? 'ok' : 'warn',
    reasons,
  }
}

const STATUS_WORD = { verified: 'checked', attached: 'tools listed, not called yet', blocked: 'not available' }
// 잰 줄의 뒤 - `CLI <판> · <날>`(판을 모르면 날만)
const measuredOn = (d) => [str(d.cli) && `CLI ${str(d.cli)}`, str(d.checked)].filter(Boolean)

/** Runs 의 전달 줄(`delivery`) → `{ place, name, text, tone, title }` 또는 null. 잰 날 · CLI 판은 잰 줄에만 붙는다 */
export function deliveryView(raw) {
  const d = obj(raw)
  if (!d || !str(d.name)) return null
  const status = str(d.status)
  const reaches = status === 'verified' || status === 'attached'
  const bits = [STATUS_WORD[status] || 'not checked', ...(reaches && str(d.checked) ? measuredOn(d) : [])]
  return {
    place: RUNS, name: str(d.name), text: bits.join(' · '), tone: reaches ? 'ok' : 'warn',
    title: str(d.result) || undefined,
  }
}

// 서버의 Chat 줄 이름은 `Chat (Claude Code)` 꼴이다 - 목록 머리는 이미 `Chat` 칸 아래에 그리므로 괄호 안의 이름만 쓴다(`Chat Chat (Claude Code)` 가 되지 않게)
const chatName = (name) => name.replace(/^Chat \((.+)\)$/, '$1')

/** Chat 의 전달 줄(`chat_delivery`) → `{ place, name, text, tone, title }` 또는 null(Chat 에 닿지 않는 에이전트). 재기 전에는 `not yet measured` 다 */
export function chatDeliveryView(raw) {
  const d = obj(raw)
  if (!d || !str(d.name)) return null
  const measured = d.measured === true && str(d.checked)
  return {
    place: CHAT,
    name: chatName(str(d.name)),
    text: measured ? ['checked', ...measuredOn(d)].join(' · ') : 'not yet measured',
    tone: measured ? 'ok' : 'unknown',
    title: (measured && str(d.result)) || undefined,
  }
}
