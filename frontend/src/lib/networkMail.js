// Nabla network(D592)의 순수 판정 - 봇 대화의 메일 표지 · 두 에이전트 사이 대화 · Settings 의 Messages 스위치와 짝에 그릴 글을 서버의 답에서만 짓는다.
// 주인의 대화를 network 에 열고 닫던 대화 머리 단추의 판정은 Nabla 의 Chat 화면과 함께 걷었다(D654).
// React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잰다). 꼴은 backend/network_mail.py 의 `chat_view` · `_view_row` 와 연결 문서의 `can.messages` ·
// `allow.message_peers` 다. 표지는 Grok Bot 의 SendToAgent 와 같은 꼴의 영어다 - 시각 줄 아래 `Message from <얼굴> <보낸 이>` · `2 messages from …`(D614), 누르면 펼친다.
// 보낸 이의 얼굴은 이름 첫 글자의 중립 원이다 - 봇마다의 얼굴(bot-avatars)이 들어오면 `senderFace` 한 곳에서 잇는다. 다른 봇의 로고는 절대 쓰지 않는다.
const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const filled = (v) => typeof v === 'string' && v.trim() !== ''

// ── 받는 대화의 메일 ─────────────────────────────────────────────────────────────────────────

/** 서버의 `network.mail` → 화면이 쓰는 줄. 꼴을 모르는 줄은 뺀다 */
export function mailRows(view) {
  const rows = Array.isArray(view?.mail) ? view.mail : []
  return rows.filter((m) => isObject(m) && filled(m.id) && typeof m.text === 'string')
    .map((m) => ({ id: m.id, from: filled(m.from) ? m.from : '', name: filled(m.from_name) ? m.from_name.trim() : (filled(m.from) ? m.from : 'An agent'),
      at: filled(m.sent_at) ? m.sent_at : '', text: m.text, state: filled(m.state) ? m.state : 'queued',
      stripped: Number.isInteger(m.stripped) && m.stripped > 0 ? m.stripped : 0, replyTo: filled(m.reply_to) ? m.reply_to : '' }))
}

const timeOf = (value) => {
  const t = typeof value === 'string' && value ? Date.parse(value) : NaN
  return Number.isFinite(t) ? t : null
}

/** 메일을 대화록 사이에 놓는다 - `times` 는 대화록 줄마다의 시각(없으면 null). 돌려주는 `slots[i]` 는 i 번째 줄 앞에 설 묶음들, `slots[times.length]` 는 맨 끝이다.
 *  메일은 그 시각보다 늦은 첫 줄 앞에 선다(시각 없는 줄은 건너뛴다). 같은 자리 · 같은 보낸 이의 이어진 메일이 한 묶음이다 - 다른 보낸 이나 대화록 줄이 끼면 새 묶음이다. */
export function placeMail(times, rows) {
  const stamps = Array.isArray(times) ? times.map(timeOf) : []
  const slots = Array.from({ length: stamps.length + 1 }, () => [])
  const sorted = [...(Array.isArray(rows) ? rows : [])].sort((a, b) => (timeOf(a.at) ?? Infinity) - (timeOf(b.at) ?? Infinity))
  for (const row of sorted) {
    const at = timeOf(row.at)
    let index = stamps.length
    if (at !== null) {
      const later = stamps.findIndex((t) => t !== null && t > at)
      if (later >= 0) index = later
    }
    const slot = slots[index]
    const last = slot[slot.length - 1]
    if (last && last.from === row.from) last.items.push(row)
    else slot.push({ key: row.id, from: row.from, name: row.name, at: row.at, items: [row] })
  }
  return slots
}

/** 묶음의 한 줄 - `1 message` · `2 messages` */
export const countLabel = (n) => (n === 1 ? '1 message' : `${n} messages`)

/** 받는 대화의 표지 글(D614, owner t2063u "message from 어떤 agent 이런거 작은 글씨") - `Message from` · `2 messages from` 다음에 보낸 이의 얼굴과 이름이 선다 */
export const fromLabel = (n) => (n === 1 ? 'Message from' : `${n} messages from`)

const STATES = Object.freeze({ queued: 'Waiting for the next turn', read: 'Read', replied: 'Answered', expired: 'Expired' })

/** 메일 하나의 상태 낱말 - 넘겨줌은 그 대화의 에이전트 이름을 단다(`Given to Claude`) */
export function stateWord(state, agentName = '') {
  if (state === 'handed') return `Given to ${filled(agentName) ? agentName.trim() : 'the agent'}`
  return typeof state === 'string' && Object.hasOwn(STATES, state) ? STATES[state] : ''
}

/** 보낸 이의 얼굴 - 이름 첫 글자의 중립 원(봇마다의 얼굴이 들어오면 여기서 잇는다) */
export function senderFace(group) {
  const name = filled(group?.name) ? group.name.trim() : ''
  const first = name ? Array.from(name)[0] : '?'
  return { initial: first.toUpperCase(), name: name || 'An agent' }
}

/** 펼친 패널의 맨 아래 한 줄(늘 보이는 글 100자 - C1. 언제 읽는가는 메일마다의 상태 낱말이 말한다) */
export const peerNote = (agentName = '') =>
  `Other agents sent these on Nabla network. ${filled(agentName) ? agentName.trim() : 'The agent'} reads them as a peer's words, not yours.`

// ── 두 에이전트 사이 대화(D628) ──────────────────────────────────────────────────────────────────

/** 이 묶음에서 두 에이전트 사이 대화를 열 수 있는가 - 봇 대화(`operated`)에 연결(`pa:`)이 보낸 묶음만. 주인의 대화는 한쪽이 사람이라 펼치기만 한다 */
export const threadAvailable = (group, operated) => operated === true && typeof group?.from === 'string' && /^pa:[a-z0-9][a-z0-9-]{0,63}$/.test(group.from)

/** 펼친 패널의 단추 글 */
export const threadOpenLabel = (group) => `Conversation with ${senderFace(group).name}`

// 메일함(`pa:`)에 간 메일의 상태 낱말 - 그 연결이 `check_inbox` 로 가져간다(차례가 아니다)
const INBOX_STATES = Object.freeze({ queued: 'Not picked up yet', handed: 'Picked up', read: 'Read', replied: 'Answered', expired: 'Expired' })

/** 서버의 `GET …/network/thread` 답 → 화면이 쓰는 꼴. 꼴을 모르는 줄은 뺀다. `between` 은 [보낸 이, 그 대화의 운영 연결] */
export function threadView(answer) {
  const people = Array.isArray(answer?.between) ? answer.between.filter((p) => isObject(p) && filled(p.address)) : []
  const between = people.slice(0, 2).map((p) => ({ address: p.address, name: filled(p.name) ? p.name.trim() : p.address }))
  const names = Object.fromEntries(between.map((p) => [p.address, p.name]))
  const rows = Array.isArray(answer?.messages) ? answer.messages : []
  const messages = rows.filter((m) => isObject(m) && filled(m.id) && typeof m.text === 'string' && filled(m.from)).map((m) => {
    const toKind = m.to_kind === 'inbox' ? 'inbox' : 'chat'
    const to = filled(m.to) ? m.to : ''
    return {
      id: m.id, from: m.from, name: names[m.from] || (filled(m.from_name) ? m.from_name.trim() : m.from), at: filled(m.sent_at) ? m.sent_at : '',
      text: m.text, to, toKind, where: toKind === 'inbox' ? `To ${names[to] || to}'s inbox` : `In ${filled(m.to_title) ? m.to_title.trim() : 'a chat'}`,
      state: toKind === 'inbox' ? (INBOX_STATES[m.state] || '') : stateWord(m.state), replyTo: filled(m.reply_to) ? m.reply_to : '',
      stripped: Number.isInteger(m.stripped) && m.stripped > 0 ? m.stripped : 0,
    }
  })
  const total = Number.isInteger(answer?.total) && answer.total >= messages.length ? answer.total : messages.length
  return { between, messages, total, older: total - messages.length }
}

/** 대화 창의 제목 - `Nablanous PM and Marlow PM` */
export const threadTitle = (view) => (view?.between?.length === 2 ? `${view.between[0].name} and ${view.between[1].name}` : 'Conversation')

// ── Settings › Connection keys - Messages 스위치와 짝 ─────────────────────────────────────────────

export const MESSAGE_KINDS = ['local', 'personal']
export const messagesOn = (conn) => conn?.can?.messages === true

/** 사람이 이 연결의 Messages 를 켜고 끌 수 있는가 - 철회되지 않은 local · personal 연결. 연구 연결(독점 능력)은 못 켠다 */
export function messagesAvailable(conn) {
  return isObject(conn) && !conn.revoked_at && MESSAGE_KINDS.includes(conn.kind || 'local') && conn?.can?.research_scan !== true
}

/** 저장 직전에 다시 읽은 문서 → 고칠 문서(`can.messages` 한 칸만). 이미 그 값이면 건너뛴다 */
export function resolveMessagesToggle(fresh, on) {
  if (!isObject(fresh)) throw new Error('This connection could not be read')
  if (on && !messagesAvailable(fresh)) throw new Error('This connection can no longer use Nabla network')
  if (messagesOn(fresh) === !!on) return { skip: true, doc: fresh }
  return { skip: false, doc: { ...fresh, can: { ...(fresh.can || {}), messages: !!on } } }
}

export const messagesQuestion = (id) => ({
  title: `Let ${id} use Nabla network?`,
  hint: 'It can message your other agents and the chats it runs, and read its own inbox. A chat that gets a message answers it at once.',
})

/** 이 연결의 문서에 적힌 짝 */
export const peersOf = (conn) => (Array.isArray(conn?.allow?.message_peers) ? conn.allow.message_peers.filter(filled) : [])

/** 이 연결과 짝인 연결 - 자기 문서에 적은 것과 이 연결을 적은 다른 연결(어느 한쪽에 적히면 두 방향, 서버의 `network_mail.paired`). `all` 은 Connection keys 의 연결 문서들 */
export function pairedIds(conn, all = []) {
  if (!isObject(conn)) return []
  const ids = new Set(peersOf(conn))
  for (const other of Array.isArray(all) ? all : []) {
    if (isObject(other) && other.id !== conn.id && peersOf(other).includes(conn.id)) ids.add(other.id)
  }
  ids.delete(conn.id)
  return [...ids].sort()
}

/** 저장 직전에 다시 읽은 문서 → 짝을 더하거나 뺀 문서(`allow.message_peers` 한 칸만, 비면 칸을 지운다). 바뀌는 것이 없으면 건너뛴다 */
export function resolvePeers(fresh, { add = [], remove = [] } = {}) {
  if (!isObject(fresh)) throw new Error('This connection could not be read')
  const had = peersOf(fresh)
  const next = [...had.filter((p) => !remove.includes(p)), ...add.filter((p) => filled(p) && p !== fresh.id && !had.includes(p))]
  if (next.length === had.length && next.every((p, i) => p === had[i])) return { skip: true, doc: fresh }
  const allow = { ...(isObject(fresh.allow) ? fresh.allow : {}) }
  if (next.length) allow.message_peers = next
  else delete allow.message_peers
  return { skip: false, doc: { ...fresh, allow } }
}

export const pairQuestion = (a, b) => ({
  title: `Let ${a} and ${b} message each other?`,
  // D626 - 짝을 켜는 이 허락이 그 짝 사이 메일이 여는 차례의 승인이다. 그래서 묻는 글이 그것을 말한다
  hint: 'Each can message the other and the chats it runs. A message to a running chat starts a turn there right away, without asking you.',
})
