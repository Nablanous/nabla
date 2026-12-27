// 봇 대화 목록의 순수 판정(D587 · D595 · D654) - React · api.js 를 부르지 않아 node 에서 그대로 돈다(tests/surface/test_bot_chats_logic.py).
// 재료는 둘이다: 대화 요약(`GET /api/chat/sessions` - 봇 대화는 `operator` 칸을 든다)과 세션 상태(`GET /api/session-state` 의 `sessions['chat:<id>']`, WP22).
// 세션 상태는 봇 대화의 지시가 사람의 시작 승인을 기다리면 `Waiting` · 근거 `approval` · 까닭 `start_approval` 이고(backend/session_state.py), 서버가 차례를 돌리면
// `Running` 이다. 화면 글은 영어다(UI 문구 규칙).

const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const filled = (v) => typeof v === 'string' && v.trim() !== ''

export const WAITING = 'waiting'
export const RUNNING = 'running'
export const OTHER = 'other'
// 봇 대화의 지시가 사람의 승인을 기다린다는 세션 상태의 까닭 - 이 까닭은 봇 대화에만 선다
export const START_APPROVAL = 'start_approval'

const ORDER = { [WAITING]: 0, [RUNNING]: 1, [OTHER]: 2 }
const WORDS = { [WAITING]: 'Waiting for you', [RUNNING]: 'Running' }

/** 요약 한 줄이 봇 대화인가 - 연결이 연 대화만 `operator` 를 든다 */
export const isBotChatRow = (row) => isObject(row) && filled(row.id) && isObject(row.operator) && filled(row.operator.id)

/** 세션 상태의 한 줄 → 사람에게 볼 일 - `waiting`(승인 · 권한 요청 · 답을 기다린다) · `running` · `other` */
export function botChatState(state) {
  if (!isObject(state)) return OTHER
  if (state.state === 'Waiting') return WAITING
  if (state.state === 'Running') return RUNNING
  return OTHER
}

/** 상태 낱말 - 볼 일이 없으면 '' */
export const botChatStateWord = (state) => WORDS[state] || ''

const timeOf = (iso) => {
  const at = typeof iso === 'string' ? Date.parse(iso) : NaN
  return Number.isFinite(at) ? at : -Infinity
}

/**
 * 봇 대화 줄 - `[{ id, title, doc, agent, updatedAt, state, reason, unread }]`. `doc` 은 요약 그대로다(봇의 이름 · 얼굴은 lib/operatedChat.js 가 그것으로 푼다).
 * 기다리는 대화가 먼저, 도는 대화가 다음, 나머지는 최근 것부터다.
 *   summaries 대화 요약 배열(사람의 대화는 거른다)
 *   sessions  세션 상태의 `sessions` 지도(없으면 상태를 모른다 - 모두 `other`)
 */
export function botChatRows(summaries, sessions = null) {
  const states = isObject(sessions) ? sessions : {}
  const rows = (Array.isArray(summaries) ? summaries : []).filter(isBotChatRow).map((row) => {
    const state = Object.hasOwn(states, `chat:${row.id}`) ? states[`chat:${row.id}`] : null
    return {
      id: row.id,
      title: filled(row.title) ? row.title.trim() : '',
      doc: row,
      agent: filled(row.agent) ? row.agent : '',
      updatedAt: filled(row.updated_at) ? row.updated_at : '',
      state: botChatState(state),
      reason: isObject(state) && filled(state.reason) ? state.reason : '',
      unread: isObject(state) && state.unread === true,
    }
  })
  return rows.sort((a, b) => (ORDER[a.state] - ORDER[b.state]) || (timeOf(b.updatedAt) - timeOf(a.updatedAt)) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))
}

/** Inbox 에 서는 줄인가 - 그 대화의 지시가 사람의 승인을 기다린다. 도는 차례의 권한 요청은 Inbox 의 `Agents waiting for you` 가 이미 보인다 */
export const needsApproval = (row) => row?.state === WAITING && row.reason === START_APPROVAL

/** Inbox 의 수 알약에 더하는 값 - 봇 대화의 지시가 사람의 승인을 기다리는 대화 수. 세션 상태만으로 센다(그 까닭은 봇 대화에만 선다).
 *  권한 요청 · 사람 노드로 기다리는 차례는 세지 않는다 - 그것은 Inbox 의 `Agents waiting for you` 가 이미 센다 */
export function waitingBotChats(sessions) {
  if (!isObject(sessions)) return 0
  let n = 0
  for (const [key, row] of Object.entries(sessions)) {
    if (key.startsWith('chat:') && isObject(row) && row.state === 'Waiting' && row.reason === START_APPROVAL) n += 1
  }
  return n
}

/** 세션 상태가 바뀌어 목록을 다시 읽을 때를 가르는 지문 - 기다리거나 도는 대화의 열쇠들 */
export function busySignature(sessions) {
  if (!isObject(sessions)) return ''
  return Object.entries(sessions)
    .filter(([key, row]) => key.startsWith('chat:') && isObject(row) && (row.state === 'Waiting' || row.state === 'Running'))
    .map(([key, row]) => `${key}=${row.state}`)
    .sort()
    .join(' ')
}
