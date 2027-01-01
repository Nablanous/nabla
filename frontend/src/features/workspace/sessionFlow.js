// 세션 옆 칸의 흐름(D766 · D677) - 차례(`Turn`)와 조직 메시지를 시각 순서의 한 흐름으로 세우고, 차례를 연 말이 조직 메시지의 겉글이면 그 본문과 보낸 이를 꺼낸다.
// React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잰다 - frontend/tests/node/panel-messages.test.mjs).
import { sessionAddress } from '../../lib/projectSessions.js'
import { clockLabel, speakerOf } from './roomModel.js'

const HEADER_PREFIX = '## Nabla 조직 메시지 - '
// `backend/people_org_messages.py` 의 `render_frame` 이 짓는 겉글 머리(안내 0~8줄)와 메타 줄이다. `hop=` 뒤에는 `reply_to=` 같은 칸이 더 설 수 있다.
const HEADER_AND_META_RE = /^## Nabla 조직 메시지 - [^\n]*\n(?:[^\n]*\n){0,8}?\[(\d+)\/(\d+)\] id=(om_\S+) from=(\S+) agent=(.+?) project=([^\n]*?) hop=\d+(?: [^\n]*)?(?:\n|$)/u
const NEXT_META_RE = /^\[(\d+)\/(\d+)\] id=(om_\S+) from=(\S+) agent=(.+?) project=([^\n]*?) hop=\d+(?: [^\n]*)?(?:\n|$)/u
const TRUNCATED_HEADER_META_RE = /^## Nabla 조직 메시지 - [^\n]*\n(?:[^\n]*\n){0,8}?\[(\d+)\/(\d+)\] id=(om_\S+)\b/u
const TRUNCATED_NEXT_META_RE = /^\[(\d+)\/(\d+)\] id=(om_\S+)\b/u
const OPEN_FENCE_RE = /^<<<NABLA-UNTRUSTED:([0-9a-f]{16})>>>\n/u
const SENT_RE = /(?:^|\s)sent=(\S+)$/
const META_CONTROL_RE = /[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]/gu
const BODY_CONTROL_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/gu

const parseTime = (iso) => {
  const t = typeof iso === 'string' ? Date.parse(iso) : NaN
  return Number.isNaN(t) ? null : t
}

/** 이름 · 제목 같은 한 줄 메타에서 제어 · 양방향 글자를 걷고 공백을 접는다. */
export function cleanMetaText(value, max = 120, fallback = '') {
  if (typeof value !== 'string') return fallback
  const cleaned = value.replace(META_CONTROL_RE, ' ').replace(/\s+/g, ' ').trim()
  if (!cleaned) return fallback
  const sliced = [...cleaned].slice(0, max).join('').trim()
  return sliced || fallback
}

/** 일반 텍스트 본문에서 보이지 않는 제어 · 양방향 글자만 걷는다(줄바꿈과 탭은 남긴다). */
export function plainBody(body) {
  if (typeof body !== 'string') return ''
  return body.replace(BODY_CONTROL_RE, '')
}

/** 조직 메시지의 보낸 이나 받는 이 → `{ name, session?, person? }` (`ChannelMessage` · `AgentsTalk` 와 같은 꼴). */
export function endOfMessage(end, sessions = null) {
  if (end?.kind === 'person') {
    const name = end.you ? 'You' : cleanMetaText(end.person?.name, 60, 'Teammate')
    return { name, person: end.person || { name, initials: '?' } }
  }
  const session = (end?.address && sessions?.get(end.address)) || null
  const name = session ? speakerOf(session).name : cleanMetaText(end?.agent, 120, 'Agent')
  const owner = end?.person || end?.owner
  const person = !end?.you && cleanMetaText(owner?.name, 60)
  return { name: person ? `${person}'s ${name}` : name, session }
}

/** 질문(`ask`, D915)의 기한 한 사실 - 이 컴퓨터의 시각 `Answer by 14:20`. 기한이 없으면 빈 글이다 */
export function deadlineFact(msg) {
  const at = msg?.kind === 'ask' ? clockLabel(msg.deadline_at) : ''
  return at ? `Answer by ${at}` : ''
}

/** 메시지 옆에 서는 한 사실(D764 · D915) - 받는 세션이 아직 읽지 않은 것은 `Unread`, 답이 오지 않은 질문은 기한이다 */
const factOf = (msg, answered) => (msg.state === 'waiting' ? 'Unread' : answered.has(msg.id) ? '' : deadlineFact(msg))

/** 답이 온 질문의 id 들 - 되묻는 질문은 답이 아니다 */
const answeredIn = (messages) => new Set(messages.filter((msg) => msg?.reply_to && msg.kind !== 'ask' && (msg.state === 'delivered' || msg.state === 'waiting')).map((msg) => msg.reply_to))

function fallbackSender(fromAddr, agent, sessions) {
  if (fromAddr === 'person') {
    return { name: 'Teammate', person: { name: 'Teammate', initials: '?' } }
  }
  const session = (fromAddr && sessions?.get(fromAddr)) || null
  if (session) {
    const base = speakerOf(session).name
    const owner = session.person && !session.person.isYou ? cleanMetaText(session.person.name, 60) : ''
    return { name: owner ? `${owner}'s ${base}` : base, session }
  }
  const name = cleanMetaText(agent === 'none' ? '' : agent, 120, 'Agent')
  return { name, session: null }
}

function fromListed(listed, fallbackBody, fallbackSent, sessions) {
  const body = typeof listed.body === 'string' && listed.body.length > 0 ? listed.body : (fallbackBody || '')
  return {
    id: listed.id,
    from: endOfMessage(listed.from, sessions),
    to: listed.to ? endOfMessage(listed.to, sessions) : null,
    body,
    at: listed.delivered_at || listed.created_at || fallbackSent || null,
    listed: true,
  }
}

/** 차례를 연 말(`run.asked`)이 Nabla 조직 메시지 겉글이면 그 안의 말들을 꺼낸다(여러 통이 함께 올 수 있다).
 *  겉글 안의 `id=om_…` 로 `messagesById` 에서 먼저 찾고(잘린 `…` 겉글도 목록에 있으면 온전한 본문을 돌려준다),
 *  목록에 없으면 표지(`<<<NABLA-UNTRUSTED:…>>>` 와 같은 토큰의 닫는 표지)가 온전할 때만 `agent=` 와 본문을 꺼낸다.
 *  사람이 겉글 조각을 붙여 넣은 경우(`id=om_` 이 목록에 없고 표지도 온전하지 않다)에는 null 을 돌려주어 사람의 말로 둔다. */
export function parseOrgAsked(asked, messagesById = null, sessions = null) {
  if (!asked || typeof asked.text !== 'string') return null
  const raw = asked.text.replace(/\r\n?/g, '\n').trim()
  if (!raw.startsWith(HEADER_PREFIX)) return null

  const byId = messagesById instanceof Map ? messagesById : new Map()
  const truncated = raw.endsWith('…')
  const out = []
  let pos = 0

  while (pos < raw.length) {
    while (pos < raw.length && /\s/.test(raw[pos])) pos += 1
    if (pos >= raw.length) break
    const rest = raw.slice(pos)

    const match = HEADER_AND_META_RE.exec(rest) || (out.length > 0 ? NEXT_META_RE.exec(rest) : null)
    if (!match) {
      if (truncated) {
        const cut = TRUNCATED_HEADER_META_RE.exec(rest) || (out.length > 0 ? TRUNCATED_NEXT_META_RE.exec(rest) : null)
        if (cut && byId.has(cut[3])) {
          out.push(fromListed(byId.get(cut[3]), '', null, sessions))
          break
        }
        // 앞 통을 이미 목록에서 확인했고 다음 통의 겉글 머리에서 잘렸으면 겉글 조각을 흘리지 않는다.
        if (out.length > 0 && out.every((item) => item.listed) && rest.startsWith(HEADER_PREFIX)) {
          break
        }
      }
      return null
    }

    const id = match[3]
    const fromAddr = match[4]
    const agent = match[5]
    const sentMatch = SENT_RE.exec(match[6] || '')
    const sent = sentMatch ? sentMatch[1] : null
    pos += match[0].length

    const afterMeta = raw.slice(pos)
    const openMatch = OPEN_FENCE_RE.exec(afterMeta)
    const listed = byId.get(id) || null

    if (!openMatch) {
      if (truncated && listed) {
        out.push(fromListed(listed, '', sent, sessions))
        break
      }
      return null
    }

    const token = openMatch[1]
    const bodyStart = pos + openMatch[0].length
    const closeMarker = `\n<<</NABLA-UNTRUSTED:${token}>>>`
    const closeIdx = raw.indexOf(closeMarker, bodyStart)

    if (closeIdx < 0) {
      if (truncated && listed) {
        const partial = raw.slice(bodyStart).replace(/\n<<<\/NABLA-UNTRUSTED:[^\n]*$/u, '')
        out.push(fromListed(listed, partial, sent, sessions))
        break
      }
      return null
    }

    const afterClose = closeIdx + closeMarker.length
    if (afterClose < raw.length && raw[afterClose] !== '\n') return null

    const body = raw.slice(bodyStart, closeIdx)
    pos = afterClose

    if (listed) {
      out.push(fromListed(listed, body, sent, sessions))
    } else {
      if (!body) return null
      out.push({
        id,
        from: fallbackSender(fromAddr, agent, sessions),
        to: null,
        body,
        at: sent,
        listed: false,
      })
    }
  }

  return out.length > 0 ? out : null
}

/** 서버가 겉글을 벗긴 네트워크 메시지다. 그 안에 인용한 조직 메시지는 다시 풀지 않는다. */
function turnMail(run, messagesById, sessions) {
  const asked = run?.asked
  const address = asked?.from?.address
  if (asked?.by !== 'agent' || typeof address !== 'string' || !address) return parseOrgAsked(asked, messagesById, sessions)
  const from = endOfMessage({ address, agent: asked.from.name }, sessions)
  return [{ from: { ...from, address }, body: asked.text, at: run.startedAt || null }]
}

/** 세션 옆 칸의 한 흐름 `{ items, held }` 를 짓는다.
 *  - `turns` 는 오래된 것부터 선 차례 배열(`detail.doc.runs` 를 뒤집은 것)이다.
 *  - `messages` 는 서버가 준 조직 메시지 목록(최신순)이다.
 *  - 차례에 붙은 전달 메시지는 접은 줄에 두 번 세지 않는다.
 *  - 이 세션인 끝에는 `here` 를 단다. 여기 선 말은 모두 이 세션이 했거나 들은 말이라 화면은 상대만 부른다.
 *  - 이어진 전달 메시지는 하나뿐이어도 `kind: 'agents'` 로 접는다.
 *  - 받는 세션의 다음 차례를 기다리는 메시지(`waiting`)도 함께 선다. 새 알림이 대신한 것(`replaced`)은 세우지 않는다 - 새것이 서 있다.
 *  - 이 세션이 보낸 보류 · 거절 · 만료 메시지는 `kind: 'status'` 한 줄로 시각 자리에 세운다.
 *  - 이 세션으로 들어와 허락을 기다리는 메시지는 접지 않고 `held` 로 떼어 맨 아래(입력칸 위)에 둔다. */
export function buildSessionFlow({ turns = [], messages = [], address = null, sessions = [] } = {}) {
  const sessionMap = new Map()
  for (const row of sessions || []) {
    const addr = sessionAddress(row)
    if (addr && !sessionMap.has(addr)) sessionMap.set(addr, row)
  }

  const msgList = Array.isArray(messages) ? messages : []
  const messagesById = new Map()
  for (const msg of msgList) {
    if (msg?.id && !messagesById.has(msg.id)) messagesById.set(msg.id, msg)
  }

  const endOf = (end) => ({ ...endOfMessage(end, sessionMap), here: Boolean(address) && end?.address === address })
  const answered = answeredIn(msgList)
  const attachedIds = new Set()
  const turnItems = (Array.isArray(turns) ? turns : []).map((run, idx) => {
    const mail = turnMail(run, messagesById, sessionMap)
    if (mail) {
      for (const one of mail) if (one.id) { attachedIds.add(one.id); one.fact = messagesById.has(one.id) ? factOf(messagesById.get(one.id), answered) : '' }
    }
    const at = run?.completedAt || run?.startedAt || null
    return {
      kind: 'turn',
      key: `turn:${run?.runId || run?.startedAt || idx}`,
      run,
      mail,
      at,
      ts: parseTime(at),
      order: idx,
      tie: 1,
    }
  })

  const held = []
  const standalone = []
  const seen = new Set()
  let seq = 0

  for (const msg of [...msgList].reverse()) {
    if (!msg?.id || seen.has(msg.id)) continue
    seen.add(msg.id)
    const incomingHeld = msg.state === 'held' && Boolean(address) && msg.to?.address === address && (msg.can_decide || msg.needs_local_computer)
    if (incomingHeld) {
      held.push(msg)
      continue
    }
    if (msg.state === 'replaced') continue
    if (msg.state === 'delivered' || msg.state === 'waiting') {
      if (attachedIds.has(msg.id)) continue
      // 보낸 말은 보낸 때에, 들은 말은 읽힌 때에 선다 - 알림은 받는 세션의 다음 차례까지 기다린다
      const at = (msg.from?.address !== address && msg.delivered_at) || msg.created_at || null
      standalone.push({
        kind: 'mail',
        key: `mail:${msg.id}`,
        id: msg.id,
        source: 'mail',
        msg,
        from: endOf(msg.from),
        to: endOf(msg.to),
        at,
        lastActivityAt: at,
        fact: factOf(msg, answered),
        replies: [],
        ts: parseTime(at),
        order: seq++,
        tie: 0,
      })
      continue
    }
    if (address && msg.from?.address === address) {
      const at = msg.created_at || null
      standalone.push({
        kind: 'status',
        key: `status:${msg.id}`,
        msg,
        to: endOfMessage(msg.to, sessionMap),
        at,
        ts: parseTime(at),
        order: seq++,
        tie: 0,
      })
    }
  }

  held.sort((a, b) => (parseTime(a.created_at) ?? -Infinity) - (parseTime(b.created_at) ?? -Infinity))

  const combined = [...standalone, ...turnItems].sort((a, b) =>
    (a.ts ?? -Infinity) - (b.ts ?? -Infinity) || a.tie - b.tie || a.order - b.order
  )

  const items = []
  for (const entry of combined) {
    if (entry.kind === 'mail') {
      const open = items.at(-1)
      if (open?.kind === 'agents') {
        open.messages.push(entry)
        if (entry.at) open.lastActivityAt = entry.at
      } else {
        items.push({
          kind: 'agents',
          key: `agents:${entry.id}`,
          id: entry.id,
          source: 'agents',
          lastActivityAt: entry.at,
          messages: [entry],
        })
      }
    } else {
      items.push(entry)
    }
  }

  return { items, held }
}
