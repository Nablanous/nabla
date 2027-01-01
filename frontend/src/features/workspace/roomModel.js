// Workspace 의 방(D766) 의 순수 판정 - 흐름의 차례와 날짜 줄 · 이어서 한 말 · 글 속의 주소 · 마지막 답의 미리보기 · 안 본 일 · 처음 열 방.
// React · api.js · 브라우저 전역을 쓰지 않는다(node 가 그대로 불러 잰다 - tests/surface/test_project_room_logic.py).
//
// 방은 세션 하나를 메시지 하나로 그린다. 차례는 마지막 활동이고 늦은 것이 아래다 - 끝난 세션은 맨 아래, 입력칸 바로 위로 온다. 팀의 방이면 사람이 한 말(D780)도 그 사이에 선다.
import { elapsedText } from '../../lib/chatStatus.js'
import { faceOf as botFaceOf } from '../../lib/operatedChat.js'
import { byActivity, reportRow, saidRow, sessionKey, sessionTable } from '../../lib/projectSessions.js'

const DAY = 86_400_000
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export const PREVIEW_MAX = 280
export const OLDER_MESSAGES = "Older messages aren't shown"
const CONT_MS = 5 * 60_000         // 같은 사람이 이 안에 이어서 한 말은 얼굴과 이름을 되풀이하지 않는다

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const timeOf = (iso) => { const t = typeof iso === 'string' ? Date.parse(iso) : NaN; return Number.isNaN(t) ? null : t }
const dayStart = (ms) => { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() }

/** 방의 흐름 - 세션 · 공유 세션 · 옛 대화 · 맡은 개인 에이전트의 보고(`reports`)와 사람이 한 말(`said`)을 한 줄로 세우고 늦은 것을 아래에 둔다. 보내는 중이거나 못 보낸 내 말은 늘 맨 아래다(입력칸 곁 - 다른 PC 의 시계와 견주지
 *  않는다). `before` 는 앞서 그린 흐름이다: 내용이 그대로인 줄은 그 객체를 다시 쓰고, 모두 그대로면 배열도 앞의 것이다 - 메시지는 memo 라 바뀐 것만 다시 그린다 */
export function roomFlow(sources, before = []) {
  const known = new Map(before.map((row) => [sessionKey(row), row]))
  const said = (Array.isArray(sources.said) ? sources.said : []).map((m) => saidRow(m, sources.you)).filter(Boolean)
  const waiting = said.filter((row) => row.sending || row.failed)
  // 같은 초에 한 말은 들어온 차례다 - `byActivity` 는 늦은 것부터라 거꾸로 넣고 거꾸로 꺼낸다
  const sent = said.filter((row) => !waiting.includes(row)).reverse()
  const reports = (sources.reports || []).map(reportRow).filter(Boolean)
  const events = (sources.projects || []).filter((p) => p.parent_id === sources.roomId && p.created_by?.agent_name)
    .map((project) => ({ source: 'project', id: project.id, lastActivityAt: project.created_at, project }))
  const rows = [...byActivity([...sessionTable(sources).rows, ...reports, ...sent, ...events]).reverse(), ...waiting].map((row) => {
    const old = known.get(sessionKey(row))
    return old && JSON.stringify(old) === JSON.stringify(row) ? old : row
  })
  return rows.length === before.length && rows.every((row, i) => row === before[i]) ? before : rows
}

// 보낼 때는 아직 사람의 말이 맨 아래다. 나머지는 첫 말에 달린 마지막 답까지 포함한 시각순이다.
export function withEvents(rows, events) {
  if (!events?.length) return rows
  const pending = rows.findIndex((row) => row.sending || row.failed)
  const sent = pending < 0 ? rows : rows.slice(0, pending)
  const sorted = byActivity([...sent, ...events].reverse()).reverse()
  return pending < 0 ? sorted : sorted.concat(rows.slice(pending))
}

// 옆 칸에서 열 수 있는 세션만. 같은 에이전트의 여러 일도 하나씩 열 수 있다.
export function workingNow(rows) {
  return rows.filter((row) => row.state === 'working' && ['chat', 'task', 'shared'].includes(row.source)).reverse()
}

export function workLabel(row) {
  const { name, title } = speakerOf(row)
  if (!title) return name + ' is working'
  if (/^write /i.test(title)) return name + ' is writing ' + title.slice(6)
  return name + ' is working on ' + title
}

/** 일하는 세션의 경과 시간 — 1분부터 한 시간 아래는 초를 뺀다(`5m`), 시작 시각을 모르거나 잘못된 값이면 빈 글이다. */
export function workElapsed(since, now = Date.now()) {
  const start = timeOf(since)
  if (start === null || !Number.isFinite(now)) return ''
  return elapsedText((now - start) / 1000, { compact: true })
}

export function roomAgents(rows) {
  const seen = new Set()
  const agents = []
  for (const row of [...workingNow(rows), ...[...rows].reverse()]) {
    if (!['chat', 'task', 'shared'].includes(row.source)) continue
    const key = row.lead?.id || row.agent.id || row.agent.name
    if (seen.has(key)) continue
    seen.add(key)
    agents.push(row)
    if (agents.length === 3) break
  }
  return agents
}

/** 흐름과 옆 칸에서 같은 이름을 한 번만 적는다. 원래 제목과 팀은 열기와 다른 화면을 위해 그대로 둔다. */
export function speakerOf({ agent, lead, bot, title, source }) {
  const name = bot?.name || lead?.name || agent.name
  const folded = (value) => value.trim().toLowerCase()
  const team = lead && !folded(name).includes(folded(agent.name)) ? agent.name : ''
  const repeated = source !== 'report' && [name, agent.name].some((n) => folded(n) === folded(title))
  return { name, team, title: repeated ? '' : title }
}

/** 세션의 에이전트가 쓸 얼굴의 재료(`AgentFace`) - 리드가 없는 팀이면 그 팀(`{team}`), 로스터에 있으면 그 줄(`{agent}`), 없으면 하네스나 id(`{agentRef}`)다. 봇 대화는 시작한 봇의 얼굴(`bot` - `BotFace` 의 재료)도 지닌다.
 *  본인의 다른 컴퓨터의 방은 그곳의 팀들(`teams` - 이름의 멤버, hubFaces.js)을 준다. 그 팀은 이 PC 의 목록에서 찾지 않는다(`{members}`).
 *  `avatars` 는 봇이 보낸 그림의 표(`listAvatars`)다. 보고(`service`)는 개인 에이전트의 얼굴(`sender` - `SenderFace` 의 재료)이다. 같은 에이전트에는 늘 같은 객체를 준다(메시지가 memo 다) */
export function facesOf(roster = [], avatars = null, teams = null) {
  const known = new Map((Array.isArray(roster) ? roster : []).filter((a) => isObj(a) && a.id).map((a) => [a.id, a]))
  const made = new Map()
  return ({ agent, lead, bot = null, service = null }) => {
    const { id, name, base } = lead || agent
    // 지운 팀은 서버에 이름을 복원할 id 만 남는다. 같은 id 의 에이전트가 있으면 그 얼굴이 먼저다.
    const teamId = lead ? null : agent.teamId || (!known.has(id) && /^(?:nabla-)?(?:team|squad)--(.+)$/.exec(id)?.[1]) || null
    const key = JSON.stringify([id, base, teamId, bot, (service || (teams && teamId)) && [service, name]])
    const who = () => (teamId ? (teams ? { members: teams.get(name) || [] } : { team: teamId }) : known.has(id) ? { agent: known.get(id) } : { agentRef: base || id })
    if (!made.has(key)) made.set(key, service ? { sender: { agent: { service }, name } } : { ...who(), ...(bot ? { bot: botFaceOf(bot, avatars) } : {}) })
    return made.get(key)
  }
}

/** 날짜 줄의 글 - `Today` · `Yesterday` · 엿새 안은 요일 · 올해는 `Dec 3` · 그 전은 `Dec 3, 2025`. 앞선 시각은 오늘로 읽는다(시계가 어긋난 기기). 모르면 '' */
export function dayLabel(iso, now = Date.now()) {
  const t = timeOf(iso)
  if (t === null) return ''
  const days = Math.round((dayStart(now) - dayStart(t)) / DAY)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  const date = new Date(t)
  if (days < 7) return WEEKDAYS[date.getDay()]
  const label = `${MONTHS[date.getMonth()]} ${date.getDate()}`
  return date.getFullYear() === new Date(now).getFullYear() ? label : `${label}, ${date.getFullYear()}`
}

/** 메시지의 시각 - `14:02`. 날짜는 날짜 줄이 말한다. 모르면 '' */
export function clockLabel(iso) {
  const t = timeOf(iso)
  if (t === null) return ''
  const date = new Date(t)
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

/** 흐름을 그릴 칸들 `[{key, row, at, gone}]`. `held` 는 포인터나 포커스가 흐름 안에 들어온 때의 칸들이다 - 그동안은 차례와 날짜를 그대로 두고(누르려던 메시지가
 *  다른 메시지로 바뀌지 않게) 새 메시지만 맨 아래에 더한다. 그 사이 사라진 세션은 마지막 모습으로 자리를 지키되 누를 수 없다(`gone`). 사람이 지운 말은 곧바로 빠진다 */
export function flowSlots(rows, held = null) {
  if (!held || !held.length) return rows.map((row) => ({ key: sessionKey(row), row, at: row.lastActivityAt, gone: false }))
  const latest = new Map(rows.map((row) => [sessionKey(row), row]))
  const slots = held.map((slot) => {
    const row = latest.get(slot.key)
    latest.delete(slot.key)
    return row ? { ...slot, row, gone: false } : { ...slot, gone: true }
  }).filter((slot) => !slot.gone || (slot.row.source !== 'mail' && slot.row.source !== 'said' && slot.row.source !== 'project'))
  for (const [key, row] of latest) slots.push({ key, row, at: row.lastActivityAt, gone: false })
  return slots
}

/** 앞의 칸에 이어서 한 말인가 - 같은 사람이 몇 분 안에 한 말이고 그 사이에 아무것도 없다 */
const continues = (before, slot) => !!before && before.row.source === 'said' && slot.row.source === 'said' && !!slot.row.person && before.row.person?.id === slot.row.person.id
  && Math.abs((timeOf(slot.at) ?? 0) - (timeOf(before.at) ?? 0)) < CONT_MS

/** 칸 사이에 날짜 줄을 세운다 - `{type: 'day' | 'new', key, label}` · `{type: 'message', cont, quote, ...칸}`(`cont` 는 앞의 말에 이어서 한 말, `quote` 는 비서의 답이 바로 위에 없는 말에 하는 답일 때 그 말의 줄이다 - D911). 날짜 줄의 열쇠는 그 아래 첫 메시지의 것이다(차례를 붙잡은 동안에는 같은 날이 두 번
 *  설 수 있다). 시각을 모르는 메시지는 날짜 줄을 바꾸지 않는다. `news` 는 못 본 동안 `{since, until}`(마지막으로 본 때 · 다시 들어온 때)이고 그 사이의 첫 메시지 앞에 `New` 줄이 하나
 *  선다 - 그 앞에 이미 본 메시지가 있을 때만이다(처음부터 다 새것이면 나눌 것이 없다). 보는 동안 온 메시지와 내가 한 말은 새것이 아니다 */
export function withDays(slots, now = Date.now(), news = null) {
  const out = []
  let shown = ''
  let marked = false
  let before = null
  const asked = (row) => (row.replyTo ? slots.find((slot) => slot.row.source === 'said' && slot.row.id === row.replyTo)?.row || null : null)
  for (const slot of slots) {
    const label = dayLabel(slot.at, now)
    // 아직 보내지 못한 말은 언제 썼든 맨 아래다 - 거기에 앞선 날의 줄을 세우지 않는다
    if (label && label !== shown && !(shown && (slot.row.sending || slot.row.failed))) {
      out.push({ type: 'day', key: `day:${slot.key}`, label })
      shown = label
      before = null
    }
    if (!marked && news && !(slot.row.source === 'said' && slot.row.person?.isYou) && isUnseen(slot.at, news.since) && !isUnseen(slot.at, news.until)) {
      if (slot !== slots[0]) { out.push({ type: 'new', key: 'new', label: 'New' }); before = null }
      marked = true
    }
    const quote = asked(slot.row)
    out.push({ type: 'message', cont: continues(before, slot), quote: quote && before?.row !== quote && before?.row.replyTo !== quote.id ? quote : null, ...slot })
    before = slot
  }
  return out
}

const LINK = /https?:\/\/[^\s<>"'`]+/gi

/** 사람이 쓴 글을 주소와 나머지로 가른다 - `[{text, url}]`(`url` 은 웹 주소일 때만). 문장 끝의 부호와 짝 없는 닫는 괄호는 주소에 들지 않는다 */
export function linkParts(text) {
  const parts = []
  let from = 0
  for (const found of text.matchAll(LINK)) {
    let url = found[0]
    while (/[.,;:!?)\]}。，、]$/.test(url) && !(url.endsWith(')') && url.includes('('))) url = url.slice(0, -1)
    if (!/^https?:\/\/[^/?#]/i.test(url)) continue
    if (found.index > from) parts.push({ text: text.slice(from, found.index), url: '' })
    parts.push({ text: url, url })
    from = found.index + url.length
  }
  if (from < text.length) parts.push({ text: text.slice(from), url: '' })
  return parts
}

const FENCE = /^[ \t]*(?:`{3,}|~{3,})/
const RULE = /^[ \t]*(?:\|?(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*:?-*:?|(?:[-*_][ \t]*){3,})[ \t]*$/        // 표의 나눔 줄 · 가로줄
const HEAD = /^[ \t]*#{1,6}[ \t]+/
const ITEM = /^[ \t]*(?:[-*+]|(\d{1,3}[.)]))[ \t]+(?:\[[ xX]\][ \t]+)?/
const QUOTE = /^[ \t]*(?:>[ \t]?)+/
// 미리보기는 일반 텍스트다. 안쪽 태그를 빼고 나서 양옆의 글자가 다시 태그가 되는 경우도 한 번에 걷는다.
function withoutTags(line) {
  if (!line.includes('<')) return line
  const text = []
  const starts = []
  for (const ch of line) {
    if (ch === '<') starts.push(text.length)
    if (ch === '>' && starts.length) {
      const start = starts.pop()
      const name = text[start + 1] === '/' ? start + 2 : start + 1
      if (name < text.length && /[a-z]/i.test(text[name])) {
        text.length = start
        continue
      }
    }
    text.push(ch)
  }
  return text.join('')
}

const bare = (line) => withoutTags(line
  .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
  .replace(/(\*\*|__|~~)(?=\S)(.*?\S)\1/g, '$2')
  .replace(/(^|[^\w*])\*(?=\S)([^*]*?\S)\*(?![\w*])/g, '$1$2')
  .replace(/`([^`]+)`/g, '$1')
  .replace(/[ \t]*\|[ \t]*/g, ' '))

/** 마지막 답의 미리보기 - Markdown 의 표시를 걷은 글이다. 문단 안의 줄바꿈은 빈칸으로 잇고, 문단 · 제목 · 목록의 항목(`•` · 번호) · 인용 · 표의 줄 · 코드의 줄은 저마다 새 줄에 선다 -
 *  접어 보이는 자리라 어디서 다음 말이 시작하는지 읽혀야 한다 */
export function previewText(markdown, max = PREVIEW_MAX, keepLines = false) {
  if (typeof markdown !== 'string') return ''
  const lines = []                 // [글, 코드인가]
  let code = false
  let open = false                 // 앞줄의 문단이나 항목이 이어질 수 있다
  for (const line of markdown.split(/\r\n?|\n/)) {
    if (FENCE.test(line)) { code = !code; open = false; continue }
    if (!line.trim() || (!code && RULE.test(line))) { open = false; continue }
    const item = !code && ITEM.exec(line)
    const head = !code && HEAD.test(line)
    const row = !code && /^[ \t]*\|/.test(line)
    const said = code ? line : item ? `${item[1] || '•'} ${line.slice(item[0].length)}` : line.replace(HEAD, '').replace(QUOTE, '')
    if (!keepLines && open && !item && !head && !row) lines[lines.length - 1][0] += ` ${said}`
    else lines.push([said, code])
    open = !code && !head && !row
  }
  const plain = lines.map(([said, raw]) => (raw ? said : bare(said)).replace(/\s+/g, ' ').trim()).filter(Boolean).join('\n')
  if (plain.length <= max) return plain
  const chars = [...plain]
  return chars.length > max ? `${chars.slice(0, max).join('').trimEnd()}…` : plain
}

/** 안 본 일이 있는가 - 마지막 활동이 마지막으로 본 때보다 뒤다. 둘 가운데 하나라도 모르면 아니다 */
export function isUnseen(lastActivityAt, seenAt) {
  const last = timeOf(lastActivityAt)
  const seen = timeOf(seenAt)
  return last !== null && seen !== null && last > seen
}

/** 저장된 기억(`{_since, [방]: 때}`)을 읽는다 - 깨졌거나 처음이면 지금부터다(처음 켠 사람에게 모든 방이 새 일로 보이지 않게) */
export function seenDoc(raw, now = new Date().toISOString()) {
  let doc = null
  try { doc = JSON.parse(raw) } catch { doc = null }
  return isObj(doc) && timeOf(doc._since) !== null ? doc : { _since: now }
}

export const seenAt = (doc, projectId) => (typeof doc[projectId] === 'string' ? doc[projectId] : doc._since)

/** 처음 여는 방의 id - 이 자리에서 마지막에 보던 방, 없으면 가장 최근에 일이 있던 방, 그것도 모르면 첫 줄. 방이 없으면 null */
export function firstRoom(rows, { last = '', activity = {} } = {}) {
  if (!rows.length) return null
  if (last && rows.some((p) => p.project_id === last)) return last
  let best = rows[0]
  let bestAt = -Infinity
  for (const p of rows) {
    const at = Math.max(timeOf(activity[p.project_id]?.lastActivityAt) ?? -Infinity, timeOf(p.last_activity_at) ?? -Infinity)
    if (at > bestAt) { best = p; bestAt = at }
  }
  return best.project_id
}

/** 사이드바 줄의 끝 - 나를 기다리는 세션이 있으면 그 수, 없고 도는 세션이 있으면 도는 중(`waiting` 이 0)이다. 둘 다 없으면 null */
export function roomEnd(counts) {
  if (!isObj(counts)) return null
  if (counts.waiting > 0) return { waiting: counts.waiting, label: `${counts.waiting} waiting for you` }
  if (counts.working > 0) return { waiting: 0, label: `${counts.working} working` }
  return null
}
