// 입력창의 `@이름` 판정(D596) - 쓴 글이 부른 봇 · 에이전트를 찾고, 화면이 그 사실을 말할 한 줄을 짓는다. 순수 ESM 이다(React · api.js 없음 - node 가 그대로 불러 잰다).
// 부른다고 닿지 않는다. Nabla 에는 봇을 깨울 길이 없다 - 개인 에이전트 깨우기(D497 · D499)의 사건은 그 봇의 읽기 피드(보고의 메모 · Task · 실행 요청)에서만 나오고
// 대화의 글은 그 피드에 없다. 봇은 스스로 Nabla 를 부를 때만 읽는다. 대화의 상대도 고른 에이전트 하나다. 그래서 이 판정은 글을 바꾸지 않고 `@이름` 을 칩으로 꾸미지도 않는다 -
// 부른 것처럼 보이게 하지 않고, 닿지 않는다는 사실과 실제로 있는 길(에이전트 바꾸기 · Pass to agent)만 보인다.
const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const filled = (v) => typeof v === 'string' && v.trim() !== ''

/** 비교 열쇠 - NFKC · 소문자 · 글자와 숫자만이다(`Grok Bot` · `@grok-bot` · `grokbot` 이 같다) */
export const mentionKey = (v) => (typeof v === 'string' ? v.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '') : '')

// `@` 앞이 글자 · 숫자 · `_` · `.` · `@` 이면 언급이 아니다(메일 주소 `a@b.com`). 낱말 끝의 `.` `-` `_` 는 문장 부호로 본다
const TOKEN = /(^|[^\p{L}\p{N}_.@])@([\p{L}\p{N}][\p{L}\p{N}_.-]*)/gu
// 이름 앞부분만 쓴 봇(`@nablanous` → Nablanous PM)은 넉 자부터 받는다 - 짧은 앞부분은 다른 낱말과 겹친다
const PREFIX_MIN = 4
const ANY_BOT = new Set(['bot', 'bots'])

/** 글 속 `@낱말` 의 열쇠 - 나온 순서, 겹침 없음 */
export function mentionKeys(text) {
  if (typeof text !== 'string' || !text.includes('@')) return []
  const out = []
  for (const m of text.matchAll(TOKEN)) {
    const key = mentionKey(m[2].replace(/[._-]+$/u, ''))
    if (key && !out.includes(key)) out.push(key)
  }
  return out
}

/** Agent Hub › Personal Agents 의 줄(`GET /api/personal-agents?view=overview` 의 `personal_agents`) → 판정이 읽는 봇 `{ id, name, aliases }`.
 *  이름이 없거나 연결 id 와 같으면(서버가 id 로 채운 자리) 서비스 이름을 이름으로 쓴다. 별칭은 연결 id 와 서비스 id 다(`@grokbot` 이 `grok-bot` 에 걸린다) */
export function botsFrom(rows) {
  const out = []
  for (const row of Array.isArray(rows) ? rows : []) {
    if (!isObject(row) || !filled(row.connection)) continue
    const given = filled(row.name) && row.name.trim() !== row.connection ? row.name.trim() : ''
    const service = filled(row.service) ? row.service.trim() : ''
    out.push({ id: row.connection, name: given || service || row.connection, aliases: [row.connection, service].filter(Boolean) })
  }
  return out
}

const keysOf = (item) => [item.name, item.id, ...(Array.isArray(item.aliases) ? item.aliases : [])].map(mentionKey).filter(Boolean)

/** 봇 대화의 판정 후보 - 그 대화의 봇(`host` - `{ id: 연결 id, name: 봇이 말한 이름, aliases }`)을 맨 앞에 두고 같은 연결의 개요 줄은 그 별칭으로 합친다.
 *  봇이 스스로 말한 이름(D593 - Agent Hub › Personal Agents 에 없는 이름)으로 불러도, 같은 이름의 다른 연결보다 먼저 그 대화의 봇이 걸린다 */
export function botsWithHost(bots, host) {
  const list = (Array.isArray(bots) ? bots : []).filter((b) => isObject(b) && filled(b.id))
  if (!isObject(host) || !filled(host.id) || !filled(host.name)) return list
  const same = list.filter((b) => b.id === host.id)
  const aliases = [...(Array.isArray(host.aliases) ? host.aliases : []), ...same.flatMap((b) => [b.name, ...(Array.isArray(b.aliases) ? b.aliases : [])])]
    .filter(filled)
  return [{ id: host.id, name: host.name.trim(), aliases }, ...list.filter((b) => b.id !== host.id)]
}

/** 글이 부른 봇과 에이전트 - `{ bots: [{ id, name }], agents: [{ id, name }], anyBot }`. `agents` · `bots` 는 `{ id, name, aliases? }` 목록이다.
 *  에이전트가 먼저다(`@grok` 은 Grok CLI 에이전트가 있으면 그것이다). 에이전트는 id · 이름과 열쇠가 같을 때만, 봇은 이름 · 별칭과 같거나 이름이 그 열쇠로 시작할 때 걸린다.
 *  `current` 는 지금 대화의 상대라 부를 까닭이 없어 빠진다. `@bot` · `@bots` 는 어느 봇이든이다(`anyBot`) */
export function findMentions(text, { bots = [], agents = [], current = '' } = {}) {
  const found = { bots: [], agents: [], anyBot: false }
  const agentList = (Array.isArray(agents) ? agents : []).filter((a) => isObject(a) && filled(a.id))
  const botList = (Array.isArray(bots) ? bots : []).filter((b) => isObject(b) && filled(b.id))
  for (const key of mentionKeys(text)) {
    const agent = agentList.find((a) => keysOf(a).includes(key))
    if (agent) {
      if (agent.id !== current && !found.agents.some((a) => a.id === agent.id)) found.agents.push({ id: agent.id, name: filled(agent.name) ? agent.name.trim() : agent.id })
      continue
    }
    const bot = botList.find((b) => keysOf(b).includes(key))
      || (key.length >= PREFIX_MIN ? botList.find((b) => mentionKey(b.name).startsWith(key)) : null)
    if (bot) {
      if (!found.bots.some((b) => b.id === bot.id)) found.bots.push({ id: bot.id, name: bot.name })
      continue
    }
    if (ANY_BOT.has(key)) found.anyBot = true
  }
  return found
}

const listed = (names) => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`)

/** 입력창 아래의 줄 - `[{ key, kind, text, action }]`(부른 것이 없으면 빈 목록). `kind` 는 `bot` · `agent` 이고 `action` 은 에이전트 줄에만 있다.
 *  `where` 는 `chat`(사람의 대화 - 에이전트 줄의 길은 그 에이전트로 바꾸기 `switch`) · `bot`(봇 대화 - 상대가 고정이라 옆 대화 `pass`).
 *  `operator` 는 봇 대화의 그 봇 이름이고, `operatorId` 는 그 봇의 연결 id 다 - 알면 그 봇은 id 로만 가린다(봇이 연결과 다른 이름을 말해도(D593) 그 연결이면
 *  그 봇이고, 이름이 같아도 다른 연결이면 다른 봇이다). 모르면 이름으로 견준다. `agentName` 은 지금 상대의 이름이다. 에이전트는 처음 부른 하나만 줄이 선다 */
export function mentionNotes(found, { where = 'chat', operator = '', operatorId = '', agentName = '' } = {}) {
  if (!isObject(found)) return []
  const notes = []
  const bots = Array.isArray(found.bots) ? found.bots : []
  const host = where === 'bot' && filled(operator) ? operator.trim() : ''
  const isHost = (b) => !!host && (filled(operatorId) ? b.id === operatorId : mentionKey(b.name) === mentionKey(host))
  const hostCalled = !!host && (found.anyBot || bots.some(isHost))
  const others = bots.filter((b) => !isHost(b)).map((b) => b.name)
  if (hostCalled) {
    notes.push({ key: 'bot-host', kind: 'bot', text: `${host} won't be notified. It sees your message the next time it reads this chat.`, action: null })
  }
  if (others.length || (found.anyBot && !host)) {
    const who = others.length ? listed(others) : 'Bots'
    notes.push({ key: 'bot-other', kind: 'bot', text: `${who} won't see this. Nabla can't call a bot from a chat.`, action: null })
  }
  const agent = Array.isArray(found.agents) ? found.agents[0] : null
  if (agent) {
    const goes = filled(agentName) ? `This message goes to ${agentName.trim()}.` : 'This message goes to the agent of this chat.'
    notes.push({ key: `agent-${agent.id}`, kind: 'agent', text: goes,
      action: where === 'bot' ? { kind: 'pass', id: agent.id, label: `Pass to ${agent.name}` } : { kind: 'switch', id: agent.id, label: `Switch to ${agent.name}` } })
  }
  return notes
}
