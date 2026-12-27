// 비서가 일을 시작하기 전에 묻는가(D763) - 서버의 규칙(`backend/pa_confirmation.py` 의 `is_personal_assistant` · `normalize_permission_tier` · `covers_all_work`)의 사본이다.
// 둘이 어긋나지 않는지는 tests/surface/test_operated_chat_logic.py 가 같은 연결을 두 쪽에 넣어 잰다. React · api.js 를 부르지 않는다.
// 고를 수 있는 것은 셋이다: 비서가 제 대화에서 먼저 묻는다 · 묻지 않는다 · (비서가 아닌 이 PC 의 앱만) Nabla 의 Inbox 에서 기다린다.
// `Don't ask in chats` 는 고르는 것이 아니다 - D763 앞의 스위치로 켠 묻지 않기는 대화만 묻지 않고, 사람이 다시 고를 때까지 그렇게 남는다.
export const ASK_FIRST = 'supervised_strict'
export const DONT_ASK = 'full_access'
export const DONT_ASK_CHATS = 'chats'
export const ASK_IN_NABLA = 'nabla'

export const START_CHOICES = Object.freeze({
  [ASK_FIRST]: Object.freeze({ label: 'Ask first', title: 'Asks you in its own chat, then starts' }),
  [ASK_IN_NABLA]: Object.freeze({ label: 'Ask in Nabla', title: 'Its work waits for you in Inbox' }),
  [DONT_ASK_CHATS]: Object.freeze({ label: "Don't ask in chats", title: 'Starts chats right away and asks you before other work' }),
  [DONT_ASK]: Object.freeze({ label: "Don't ask", title: 'Starts right away' }),
})

/** 이 연결이 비서인가 - 사람이 적어 둔 값이 먼저이고, 없으면 personal 연결은 모두 비서다. 연결 문서가 없으면 클라우드 자리(`isCloud`)만 비서로 본다 */
export function isPersonalAssistant(conn, isCloud = false) {
  if (!conn) return Boolean(isCloud)
  if (typeof conn.personal_assistant === 'boolean') return conn.personal_assistant
  return conn.kind === 'personal'
}

/** 묻지 않기의 기한이 지났는가 */
function lapsed(doc, now) {
  const at = typeof doc?.full_access_expires_at === 'string' ? Date.parse(doc.full_access_expires_at) : NaN
  return Number.isFinite(at) && now >= at
}

/** 지금 고른 값. `caller` 는 PC Home 으로 온 비서의 줄이고 그것이 있으면 연결 문서는 보지 않는다 */
export function startMode(conn, { caller = null, isCloud = false, now = Date.now() } = {}) {
  if (!caller && !isPersonalAssistant(conn, isCloud)) return ASK_IN_NABLA
  const doc = caller || conn
  if (doc?.permission_tier !== DONT_ASK || lapsed(doc, now)) return ASK_FIRST
  return doc.full_access_scope?.work === 'all' ? DONT_ASK : DONT_ASK_CHATS
}

/** 사람에게 보이는 선택지. 비서는 둘이고, 비서가 아닌 앱(이 PC 의 앱 · 사람이 비서에서 뺀 연결)은 `Ask in Nabla` 까지 셋이다. 옛 `Don't ask in chats` 는 지금 그 값일 때만 선다 */
export function startChoices(conn, options = {}) {
  const only = options.caller || (isPersonalAssistant(conn, options.isCloud) && (!conn || conn.kind === 'personal'))
  const chats = startMode(conn, options) === DONT_ASK_CHATS ? [DONT_ASK_CHATS] : []
  return only ? [ASK_FIRST, ...chats, DONT_ASK] : [ASK_FIRST, ASK_IN_NABLA, ...chats, DONT_ASK]
}

/** `Don't ask` 를 고르기 전의 확인 */
export const dontAskQuestion = (name) => ({
  title: `Let ${name} start work without asking?`,
  hint: 'It can use your agents, teams and projects.',
  confirmLabel: "Don't ask",
})

/** 고른 값을 저장한다 - `api` 는 api.js 다. `hours` 는 묻지 않기의 기한이고 없으면 다시 고를 때까지다. 비서가 아니던 앱이 묻기 · 묻지 않기를 고르면 비서로도 적는다. 마지막 저장의 답(연결 문서 · 비서 줄)을 돌려준다 */
export async function saveStartMode(api, conn, mode, { caller = null, isCloud = false, hours = null } = {}) {
  const tier = { permission_tier: mode, full_access_hours: hours }
  if (caller) return api.connect.updatePcHomeCaller(caller.id, tier)
  if (mode === ASK_IN_NABLA) return api.putConnectionPaMode(conn.id, { personal_assistant: false })
  if (!isPersonalAssistant(conn, isCloud)) await api.putConnectionPaMode(conn.id, { personal_assistant: true })
  return api.putConnectionPermissionTier(conn.id, tier)
}
