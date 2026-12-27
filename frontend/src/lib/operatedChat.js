// 봇 대화(D587)의 순수 판정 - 연결(Grok Bot · dot …)이 MCP 로 연 Chat 대화를 Chat history 줄 · Workspace 의 방 · 봇 대화 보기에 그리는 글을 서버의 답에서만 짓는다.
// React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잴 수 있다). 꼴은 backend/sessions.py 의 봇 대화 칸과 `GET /api/chat/sessions/{sid}` 의 `operated` 덧칸이다.
// 봇의 이름은 꼬리표 없이 그 이름 그대로 선다(D596 - `via MCP` · `· MCP` 를 뗐다). 사람과 가르는 것은 서버의 자리 이름 거절(`bot_identity.RESERVED` - You · Nabla · Del …),
// 봇 얼굴(BotFace), 이름이 연결과 다를 때 연결을 밝히는 툴팁 · 승인 카드다.
// 화자 신원(D593): 연결 하나를 여러 봇이 나눠 쓰면(Grok Bot 의 Nablanous PM · Marlow PM …) 대화의 `operator.caller` 와 봇의 줄마다의 `caller`({id, name, avatar}) 가
// 그 봇이 스스로 말한 이름 · 그림의 주소다. 이름은 그것이 먼저이고, 없으면 사람이 정한 연결의 이름(`operator.name`)이다. 얼굴은 봇이 보낸 그림 > 그 연결 서비스의 기본 얼굴
// (Grok Bot · dot · Muse 의 캐릭터 사진) > 중립 얼굴이고 다른 봇의 얼굴을 빌리지 않는다. 그림은 서버가 data: URL 로 싣는다 - 목록은 그림마다 처음 쓰는 줄의
// `operator.caller.avatar_url`, 대화 하나는 `operated.avatars`(주소 → URL). 그림으로 받는 주소는 `botPicture.js` 가 정한다.
// 사람의 개입(D595): 사람의 줄은 작성자 `owner` 이고 이름은 프로필이 말하는 이름이다(모르면 `You`) - 주인의 실명은 소스에 두지 않는다.
// 봇이 말한 이름이 그 이름과 같으면 그 봇은 연결의 이름으로 선다(`guardOwnerName`, D596 - 꼬리표가 없어진 자리의 봇 행세 막기).
import { pictureUrl } from './botPicture.js'

const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const filled = (v) => typeof v === 'string' && v.trim() !== ''

export const CONN_AUTHOR = 'conn:'
export const OWNER_AUTHOR = 'owner'

/** 봇 대화인가 - 요약 · 문서에 `operator`(연결)가 있다 */
export const isOperated = (doc) => isObject(doc) && isObject(doc.operator) && doc.operator.kind === 'connection' && filled(doc.operator.id)

/** 화자 신원 칸(`caller`)의 꼴이 맞으면 그것, 아니면 null */
const callerOf = (v) => (isObject(v) && filled(v.id) && filled(v.name) ? v : null)

/** 사람이 정한 연결의 이름 - 개인 에이전트의 이름, 없으면 연결 id. 봇 대화가 아니면 '' */
export function connectionName(doc) {
  if (!isOperated(doc)) return ''
  const op = doc.operator
  return (filled(op.name) ? op.name : op.id).trim()
}

/** 화자 하나 - `{ name, avatar, service, connectionService, connectionId, connection, claimed }`. `claimed` 는 이름 · 그림이 봇이 스스로 말한 것인가(아니면 연결의 이름이다).
 *  `service` 는 얼굴을 고르는 서비스다 - 그 연결에 묶인 개인 에이전트의 서비스(서버가 읽을 때 붙인 목록 줄의 `agent_service`, 대화 하나 읽기는 `operated.agent_service`)가 먼저이고
 *  없으면 연결의 서비스다. Agent Hub › Personal Agents 카드와 같은 값이라 사람이 `grok` 으로 적은 연결도 Grok Bot 의 얼굴로 선다 */
function identity(doc, caller) {
  const op = doc.operator
  const connection = connectionName(doc)
  const connectionService = filled(op.service) ? op.service : ''
  const agentService = filled(doc.agent_service)
    ? doc.agent_service
    : filled(doc.operated?.agent_service)
      ? doc.operated.agent_service
      : filled(op.caller_service)
        ? op.caller_service
        : ''
  const base = { service: agentService || connectionService || 'other', connectionService, connectionId: op.id, connection }
  return caller
    ? { ...base, name: caller.name.trim(), avatar: filled(caller.avatar) ? caller.avatar : '', claimed: true }
    : { ...base, name: connection, avatar: '', claimed: false }
}

/** 대화를 시작한 봇의 신원 - 봇 대화가 아니면 null */
export const operatorIdentity = (doc) => (isOperated(doc) ? identity(doc, callerOf(doc.operator.caller)) : null)

/** 봇의 표시 이름 - 시작한 봇이 말한 이름, 없으면 사람이 정한 연결의 이름. 봇 대화가 아니면 '' */
export const operatorName = (doc) => operatorIdentity(doc)?.name || ''

/** 시작한 이 - `Started by Nablanous PM`(목록 줄 툴팁의 메타) */
export const startedBy = (doc) => (isOperated(doc) ? `Started by ${operatorName(doc)}` : '')

/** 봇이 스스로 말한 이름이 연결의 이름과 다를 때만 연결을 밝히는 한 마디 - `through your Grok Bot connection`. 같거나 봇 대화가 아니면 '' */
export function viaConnection(who) {
  if (!who || !who.claimed || !filled(who.connection) || who.connection.toLowerCase() === who.name.toLowerCase()) return ''
  return `through your ${who.connection} connection`
}

/** 봇 이름의 툴팁 - 이름이 연결과 다르면 그 연결을 밝힌다(`Nablanous PM, through your Grok Bot connection`). 더 말할 것이 없으면 '' */
export function speakerTitle(who) {
  const via = viaConnection(who)
  return via ? `${who.name}, ${via}` : ''
}

/** 머리 봇 표지의 툴팁 - `Nablanous PM started this chat through your Grok Bot connection`. 봇 대화가 아니면 '' */
export function starterTitle(doc) {
  const who = operatorIdentity(doc)
  if (!who) return ''
  const via = viaConnection(who)
  return `${who.name} started this chat${via ? ` ${via}` : ''}`
}

/** 질문 · 큐 · 도는 줄의 보낸 이 신원 - 그 연결이면 줄의 `caller`(없으면 연결의 이름), 다른 연결이면 이름 없는 연결, 사람이면 null */
export function rowIdentity(row, doc) {
  const author = row?.author
  if (typeof author !== 'string' || !author.startsWith(CONN_AUTHOR) || !isOperated(doc)) return null
  if (author !== CONN_AUTHOR + doc.operator.id) {
    return { name: 'A connection', avatar: '', service: 'other', connectionService: '', connectionId: '', connection: '', claimed: false }
  }
  return identity(doc, callerOf(row.caller))
}

/** 질문 줄의 보낸 이 - 그 연결이면 `Nablanous PM`(줄의 `caller`, 없으면 연결의 이름), 다른 연결이면 `A connection`, 이 PC 의 주인(`owner`)이면 프로필이 말하는 이름(`ownerName`, 모르면 `You`), 사람(`usr_…`)이면 `You`, 모르면 '' */
export function authorLabel(author, doc, caller = null, ownerName = 'You') {
  if (typeof author !== 'string') return ''
  if (author === OWNER_AUTHOR) return filled(ownerName) ? ownerName.trim() : 'You'
  if (author.startsWith(CONN_AUTHOR)) return rowIdentity({ author, caller }, doc)?.name || 'A connection'
  return author.startsWith('usr_') ? 'You' : ''
}

/** 그림 주소 → data: URL 표 - 목록 응답의 줄들(`operator.caller.avatar_url` 은 그림마다 처음 쓰는 줄에만 있다)에서 모은다. PNG · JPEG · WebP 의 data: URL 만 */
export function listAvatars(rows) {
  const out = {}
  for (const row of Array.isArray(rows) ? rows : []) {
    const caller = row?.operator?.caller
    if (isObject(caller) && filled(caller.avatar) && pictureUrl(caller.avatar_url)
      && !Object.hasOwn(out, caller.avatar)) out[caller.avatar] = caller.avatar_url
  }
  return out
}

/** 대화 하나 읽기의 그림 표(`operated.avatars`) - 꼴이 맞는 것만 */
export function docAvatars(doc) {
  const given = doc?.operated?.avatars
  const out = {}
  if (!isObject(given)) return out
  for (const [ref, url] of Object.entries(given)) if (pictureUrl(url)) out[ref] = url
  return out
}

/** 얼굴 - `{ name, service, connectionService, connectionId, url }`. `url` 은 그 신원의 그림이 표에 있을 때만이고, 없으면 그리는 쪽(BotFace)이 Agent Hub · Inbox 와
 *  같은 규칙으로 기본 얼굴을 고른다(서비스 · 연결 id 의 캐릭터 사진 > 벤더 마크 > 이름의 머리글자) */
export function faceOf(who, avatars) {
  if (!who) return null
  const url = who.avatar && isObject(avatars) && Object.hasOwn(avatars, who.avatar) ? avatars[who.avatar] : ''
  return { name: who.name, service: who.service, connectionService: who.connectionService || '', connectionId: who.connectionId || '',
    url: pictureUrl(url) }
}

const PERMISSIONS = Object.freeze({ plan: 'Plan only', edits: 'Can edit files' })

/** 권한 단의 말 - 모르는 단은 '' */
export const permissionWords = (permission) => (typeof permission === 'string' && Object.hasOwn(PERMISSIONS, permission) ? PERMISSIONS[permission] : '')

/** 머리 에이전트 표지의 툴팁 - 작업 폴더와 권한(`work · Plan only`, 모르는 칸은 뺀다). 작업 폴더는 연결이 준 이름이고 없으면 `Scratch folder`.
 *  이 사실은 늘 보이는 줄이 아니라 툴팁이다(D596) - 승인 카드는 결정에 쓰는 사실이라 그대로 늘 보인다 */
export function agentFacts(doc) {
  if (!isOperated(doc)) return ''
  const folder = filled(doc.workspace_ref) ? doc.workspace_ref : 'Scratch folder'
  return [folder, permissionWords(doc.permission)].filter(Boolean).join(' · ')
}

// 쉬는 대화(`idle`)는 할 말이 없다 - 상태는 기다리거나 도는 동안과 닫힌 뒤에만 선다
const STATUS_WORDS = Object.freeze({ pending_approval: 'Waiting for you', queued: 'Queued', running: 'Running', closed: 'Closed' })

/** 대화 상태의 한 마디 - 서버의 `operated.status` 가 정본이다. 쉬거나 모르면 '' */
export const statusWord = (status) => (typeof status === 'string' && Object.hasOwn(STATUS_WORDS, status) ? STATUS_WORDS[status] : '')

/** 지금 상시 허락(`Approve this chat`)이 살아 있는가 - 서버가 준 `operated.grant` 만 읽는다 */
export const grantActive = (doc) => isObject(doc?.operated?.grant) && doc.operated.grant.scope === 'chat'

/** 큐의 줄을 그리는 꼴 - `{ id, text, at, waiting, who }`. `waiting` 은 사람의 승인을 기다리는 줄이다(상시 허락이 살아 있으면 없다). `who` 는 보낸 봇의 신원이다 */
export function queueRows(doc) {
  const queue = Array.isArray(doc?.queue) ? doc.queue.filter((q) => isObject(q) && filled(q.id)) : []
  const granted = grantActive(doc)
  return queue.map((q, i) => ({ id: q.id, text: typeof q.text === 'string' ? q.text : '', at: q.at || '', position: i + 1,
    expiresAt: q.expires_at || '', byOwner: q.author === OWNER_AUTHOR, waiting: q.approval !== 'approved' && !granted && q.author !== OWNER_AUTHOR,
    who: q.author === OWNER_AUTHOR ? null : (rowIdentity(q, doc) || operatorIdentity(doc)) }))
}

/** 사람의 승인을 기다리는 첫 줄 - 승인 카드는 이것 하나에 선다(FIFO - 앞이 정해져야 뒤가 돈다). 없으면 null */
export function approvalTarget(doc) {
  if (isObject(doc?.closed)) return null
  return queueRows(doc).find((row) => row.waiting) || null
}

const ANSWERS = Object.freeze({
  failed: Object.freeze({ tone: 'err', word: 'Failed' }),
  stopped: Object.freeze({ tone: 'warn', word: 'Stopped' }),
  interrupted: Object.freeze({ tone: 'warn', word: 'Interrupted' }),
  rejected: Object.freeze({ tone: 'warn', word: 'Declined' }),
  withdrawn: Object.freeze({ tone: 'warn', word: 'Withdrawn' }),
})

/** 끝나지 못한 답의 표지 `{ tone, word }` - 보통의 답이면 null */
export const answerState = (status) => (typeof status === 'string' && Object.hasOwn(ANSWERS, status) ? ANSWERS[status] : null)

/** 화면이 그릴 대화록 - 질문은 보낸 이의 말(`who`)과 봇의 신원(`identity` - 사람의 줄은 null)을 달고, `byOwner` 는 이 PC 주인의 줄이다(얼굴이 프로필이다).
 *  꼴을 모르는 줄은 뺀다 */
export function transcript(doc, ownerName = 'You') {
  const rows = Array.isArray(doc?.messages) ? doc.messages : []
  return rows.filter((m) => isObject(m) && (m.role === 'user' || m.role === 'assistant') && typeof m.text === 'string')
    .map((m) => (m.role === 'user'
      ? { role: 'user', id: m.id || '', text: m.text, timestamp: m.timestamp || '', who: authorLabel(m.author, doc, m.caller, ownerName),
          identity: rowIdentity(m, doc), byOwner: m.author === OWNER_AUTHOR }
      : { role: 'assistant', replyTo: m.reply_to || '', text: m.text, timestamp: m.timestamp || '', status: m.status || '', speaker: m.speaker || '' }))
}

/** 보기의 다음 읽기까지 - 일이 남았으면 2초, 쉬면 5초(봇이 언제든 다음 지시를 보낼 수 있다), 닫혔으면 읽지 않는다(0) */
export function pollDelay(doc) {
  if (isObject(doc?.closed)) return 0
  const status = doc?.operated?.status
  return status === 'idle' ? 5000 : 2000
}

/** 누가 대화를 운전하는가 - 사람이 넘겨받았으면 `owner`, 아니면 `bot`. 서버의 `operated.control`(없으면 문서의 `control`)만 읽는다 */
export function controlOf(doc) {
  const control = isObject(doc?.operated) && 'control' in doc.operated ? doc.operated.control : doc?.control
  return isObject(control) && control.by === 'owner' ? 'owner' : 'bot'
}

/** 사람이 넘겨받았는가 */
export const isTakenOver = (doc) => controlOf(doc) === 'owner'

/** 입력창 - 닫히지 않은 봇 대화에 서고, `Send now`(도는 차례를 끊는다)는 도는 차례가 있을 때만 보인다 */
export function composerState(doc) {
  if (!isOperated(doc) || isObject(doc.closed)) return { show: false, interrupt: false }
  return { show: true, interrupt: isObject(doc.running) }
}

/** 머리의 운전석 단추 - 봇이 운전하면 `Take over`, 넘겨받았으면 `Hand back`. 닫힌 대화에는 없다 */
export function controlAction(doc) {
  if (!isOperated(doc) || isObject(doc.closed)) return null
  return isTakenOver(doc) ? { kind: 'release', label: 'Hand back' } : { kind: 'takeover', label: 'Take over' }
}

/** 사람의 프로필 → 대화록에 쓸 이름 - 프로필이 이름을 말했을 때만 그 이름, 아니면 `You` */
export const ownerNameOf = (profile) => (isObject(profile) && profile.named && filled(profile.name) ? profile.name.trim() : 'You')

// 이름 견주기의 열쇠 - NFKC · 소문자 · 글자와 숫자만이다(`Alex Kim` · `alex.kim` · `AlexKim!` 이 같다). 서버의 견주기(bot_identity.name_key)보다 넓다 -
// 더 잡혀도 그 봇이 연결의 이름으로 설 뿐이다. 글자 · 숫자가 없는 이름(`🦐`)은 공백 · 문장부호 · 결합 표시(이모지 꼴 고르개 포함)를 뺀 나머지로 견준다 -
// 열쇠가 비어 판정이 꺼지지 않게(교차 리뷰 2회차)
const nameKey = (v) => {
  if (typeof v !== 'string') return ''
  const plain = v.normalize('NFKC').toLowerCase()
  return plain.replace(/[^\p{L}\p{N}]/gu, '') || plain.replace(/[\s\p{P}\p{M}]/gu, '') || plain.trim()
}

/** 사람의 줄과 봇의 줄이 한 이름으로 서지 않게 한다(D596) - 봇이 스스로 말한 이름(`caller.name`)이 대화록에 선 주인의 이름(`ownerNameOf` - 모르면 `You`)과
 *  같으면 그 `caller` 를 뺀 문서를 돌려준다. 그 봇은 연결의 이름과 연결의 기본 얼굴로 선다(봇이 보낸 그림도 쓰지 않는다). 대화의 시작(`operator`) · 대화록 · 큐 ·
 *  도는 줄을 다 본다. 겹치는 것이 없거나 봇 대화가 아니면 받은 문서 그대로다 */
export function guardOwnerName(doc, ownerName = 'You') {
  const key = nameKey(ownerName)
  if (!isOperated(doc) || !key) return doc
  const clash = (row) => isObject(row) && isObject(row.caller) && nameKey(row.caller.name) === key
  const strip = (row) => {
    if (!clash(row)) return row
    const out = { ...row }
    delete out.caller
    return out
  }
  const rows = (list) => (Array.isArray(list) ? list.map(strip) : list)
  const guarded = { ...doc, operator: strip(doc.operator), messages: rows(doc.messages), queue: rows(doc.queue), running: strip(doc.running) }
  const same = guarded.operator === doc.operator && guarded.running === doc.running
    && ['messages', 'queue'].every((k) => !Array.isArray(doc[k]) || doc[k].every((row, i) => guarded[k][i] === row))
  return same ? doc : guarded
}
