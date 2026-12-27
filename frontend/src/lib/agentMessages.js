// Nabla network 의 활동 한 줄(D741) - Agent Hub 의 에이전트 활동이 `Sent message to [얼굴] Dots and [얼굴] Duet` · `Message from [얼굴] Muse` 로 그린다.
// 서버의 `GET /api/network/activity` 항목(`sent` 는 받는 이 목록 `to`, `received` 는 보낸 이 `from` - 둘 다 `{address, kind, connection, name, service}`)을
// 화면의 조각으로 바꾸는 순수 함수다. 이름이 없는 사람은 주소 · id 로 그리지 않고 수로만 센다(`1 more` · `another agent`). 시험: frontend/tests/node/agent-messages.test.mjs.

/** 한 줄에 이름으로 그리는 사람의 최대 수 - 나머지는 `and N more` 다. */
export const SHOWN_MAX = 3

/** 사람 하나 - 서버의 신원 꼴 → `{ key, name, agent }`(agent 는 SenderFace 가 얼굴을 고르는 `{ service, connection }`). 이름이 없으면 null. */
export function person(who) {
  if (!who || typeof who !== 'object') return null
  const name = typeof who.name === 'string' ? who.name.trim() : ''
  if (!name) return null
  const connection = typeof who.connection === 'string' && who.connection ? who.connection : null
  const service = typeof who.service === 'string' && who.service ? who.service : null
  const key = typeof who.address === 'string' && who.address ? who.address : connection || name
  return { key, name, agent: { service, connection } }
}

/** 활동 항목 하나 → 한 줄 `{ key, lead, people, more, at }`. `lead` 는 `Sent message to` · `Message from`, `more` 는 이름으로 그리지 않는 사람의 수. 모르는 꼴이면 null. */
export function messageLine(item) {
  if (!item || typeof item !== 'object' || (typeof item.id !== 'string' && typeof item.id !== 'number')) return null
  const at = typeof item.at === 'string' && item.at ? item.at : null
  if (item.kind === 'sent') {
    const people = []
    const seen = new Set()
    let unnamed = 0
    for (const who of Array.isArray(item.to) ? item.to : []) {
      const one = person(who)
      if (!one) { unnamed += 1; continue }
      if (seen.has(one.key)) continue
      seen.add(one.key)
      people.push(one)
    }
    if (people.length === 0 && unnamed === 0) return null
    const shown = people.slice(0, SHOWN_MAX)
    return { key: `sent:${item.id}`, lead: 'Sent message to', people: shown, more: people.length - shown.length + unnamed, at }
  }
  if (item.kind === 'received') {
    const one = person(item.from)
    return { key: `received:${item.id}`, lead: 'Message from', people: one ? [one] : [], more: one ? 0 : 1, at }
  }
  return null
}

/** 활동 응답 → 줄 목록(최근 것부터, 서버의 차례 그대로). 꼴이 틀린 항목은 버린다. */
export function messageLines(doc) {
  const items = Array.isArray(doc?.items) ? doc.items : []
  return items.map(messageLine).filter(Boolean)
}

/** 한 줄의 조각 - `{ person }` 은 얼굴과 이름, `{ text }` 는 이음말. 이름 사이는 쉼표 · 마지막 앞은 `and`(`A, B and C`),
 *  이름으로 그리지 않는 사람은 끝의 `and N more` 다(`A, B, C and 2 more`). 쉼표 조각(`,`)은 앞 이름에 붙여 그린다. */
export function lineSegments(line) {
  const people = Array.isArray(line?.people) ? line.people : []
  const more = Number.isInteger(line?.more) && line.more > 0 ? line.more : 0
  if (people.length === 0) return [{ text: more > 1 ? `${more} other agents` : 'another agent' }]
  const parts = []
  people.forEach((one, i) => {
    if (i > 0) parts.push({ text: i === people.length - 1 && !more ? 'and' : ',' })
    parts.push({ person: one })
  })
  if (more) parts.push({ text: `and ${more} more` })
  return parts
}

/** 한 줄의 글(접근 이름 · 툴팁) - `Sent message to Dots and Duet`. */
export function lineText(line) {
  if (!line) return ''
  let out = line.lead || ''
  for (const part of lineSegments(line)) {
    if (part.person) out += ` ${part.person.name}`
    else out += part.text === ',' ? ',' : ` ${part.text}`
  }
  return out
}
