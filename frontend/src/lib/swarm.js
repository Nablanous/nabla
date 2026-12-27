// 스웜(D765)의 화면 말과 셈 — 서버의 장부 문서(`backend/swarm_view.public`)와 노드 카드(`backend/node_card.card`)를 지도 · 패널이 쓰는 꼴로 고른다.
// 순수 함수만 둔다(React · fetch 없음 — tests/node/swarm.test.mjs). 자리 계산은 lib/swarmLayout.js, 읽기는 lib/useSwarm.js 다.
//
// 낱말: 조각(item) = 나눈 일 하나, 시도(attempt) = 조각을 한 번 맡긴 것 = 에이전트 세션 하나, 자리(seat) = 일꾼으로 선 에이전트, 차선(lane) = 계정 하나.
import { elapsedText, roleTitle } from './chatStatus.js'
import { conductorOf, isSwarm, poolMembers, specialistsOf, SWARM_DEFAULTS, swarmSettings } from './orchestration.js'

const OVER = new Set(['done', 'failed', 'stopped'])
const WAITS = new Set(['waiting', 'ready'])
const LOST = new Set(['failed', 'blocked', 'cancelled'])
const NUMBER = new Intl.NumberFormat('en-US')
/** 셈을 읽는 글로 — `12,480`. */
export const many = (n) => NUMBER.format(n || 0)

// 장부 문서와 그 조각은 고치지 않고 새것으로 바꾸므로(`layOver`) 하나에서 뽑은 것은 한 번만 셈한다 — 조각이 수천이면 그림 한 장에 전부를 열 번 넘게 훑는다(D851)
const once = (make) => {
  const made = new WeakMap()
  return (from) => {
    if (!from) return make(from)
    if (!made.has(from)) made.set(from, make(from))
    return made.get(from)
  }
}

/** 팀을 저장하지 않고 바로 시작한 스웜의 구조 id(`backend/swarm.py` `ad_hoc`) — 열어 볼 팀이 없다. */
export const AD_HOC_SWARM = 'swarm_adhoc'

/** 이 구조의 스웜 노드(코디네이터) id 들 — 노드가 `swarm` 칸을 든다(backend/swarm.py `is_swarm` 의 거울). */
export const swarmNodeIds = (structure) => (structure?.graph?.nodes || [])
  .filter((n) => n && n.swarm && typeof n.swarm === 'object' && !Array.isArray(n.swarm)).map((n) => n.id)

/** 이 실행에 스웜이 있나 — 구조 · 저장된 기록(run.json `swarms`) · 도는 동안의 사건 가운데 하나라도 말하면 그렇다(조직 블록 안의 스웜은 구조에 안 보인다). */
export const hasSwarm = (structure, run = null, events = []) => swarmNodeIds(structure).length > 0
  || (Array.isArray(run?.swarms) && run.swarms.length > 0) || (events || []).some((e) => e?.event === 'swarm')

export const swarmKey = (doc) => `${doc?.node}~${doc?.iteration || 1}`
export const isOver = (doc) => OVER.has(doc?.phase)

const PHASE = {
  starting: 'Getting ready', measuring: 'Checking your accounts', waiting: 'Waiting for memory', planning: 'Splitting the work', working: 'Working', merging: 'Merging the results',
  judging: 'Checking the goal', done: 'Done', failed: 'Failed', stopped: 'Stopped',
}

/** 지금 무엇을 하고 있나 `{ label, tone }` — tone 은 StateWord 의 것이다. `runDone` 은 run 이 끝났다는 뜻 — 그런데 장부가 도는 중이면 도중에 끊긴 스웜이다.
 *  `cut` 은 Nabla 가 꺼져 끊긴 run(run.json `recovered`)이다: 사람이 멈춘 것과 다른 말을 쓴다. */
export function phaseOf(doc, { runDone = false, cut = false } = {}) {
  const phase = doc?.phase
  // 끝까지 돌았어도 목표를 다 채우지 못했으면 살펴볼 것이 남은 끝이다
  if (phase === 'done') return goalOf(doc)?.left ? { label: 'Finished', tone: 'warn' } : { label: PHASE.done, tone: 'ok' }
  if (phase === 'failed') return { label: PHASE.failed, tone: 'err' }
  if (phase === 'stopped' || (runDone && !isOver(doc))) return cut ? { label: 'Interrupted', tone: 'warn' } : { label: PHASE.stopped, tone: 'idle' }
  if (doc?.paused) return { label: 'Paused', tone: 'warn' }
  if (doc?.finishing && phase === 'working') return { label: 'Wrapping up', tone: 'live' }
  return { label: PHASE[phase] || 'Getting ready', tone: 'live' }
}

/** 끝난 스웜의 낱말(`label`)과 걸린 초(`seconds`) 가운데 화면의 머리가 이미 말한 것 `{ word, took }` — `said` 는 그 머리의 run `{ word, seconds }` 다. 팀의 한
 *  단계로 돈 스웜은 제 시간이 run 의 시간과 달라 그대로 남는다. */
export function toldAbove(said, { label, seconds }) {
  return {
    word: !!said && (label === said.word || (label === PHASE.done && said.word === 'Completed')),
    took: Number.isFinite(said?.seconds) && Number.isFinite(seconds) && Math.abs(said.seconds - seconds) <= Math.max(2, said.seconds * 0.02),
  }
}

/** 몇 조각이 닫혔나 `{ settled, total, value }` — 막대의 값. 아직 나누지 않았으면 value 가 null(길이를 모른다). */
export function progressOf(doc) {
  const c = doc?.counts || {}
  const total = c.total || 0
  const settled = (c.done || 0) + (c.failed || 0) + (c.blocked || 0) + (c.cancelled || 0)
  return { settled, total, value: total ? settled / total : isOver(doc) ? 1 : null }
}

/** 셈의 글 — `12 of 24 pieces`. 아직 나누지 않았으면 빈 글. 몇이 도는지는 그 옆의 한 줄(`limits.line`)이 말한다. */
export function countText(counts) {
  const c = counts || {}
  return c.total ? `${many(c.done)} of ${many(c.total)} ${c.total === 1 ? 'piece' : 'pieces'}` : ''
}
/** 도는 run 의 줄 끝에 서는 짧은 셈 — `3/24`. 스웜이 없거나 아직 나누지 않았으면 null. */
export function swarmShare(swarms) {
  const c = (swarms || [])[(swarms || []).length - 1]?.counts
  return c?.total ? `${many(c.done)}/${many(c.total)}` : null
}
/** 끝났다고 볼 조건들(D808) `{ points, left, text }` — `left` 는 아직 채우지 못한 수, `text` 는 한 줄의 셈이고 누가 확인하기 전에는 비었다. 조건을 적지 않은 스웜이면 null. */
export function goalOf(doc) {
  const points = (doc?.goal || []).filter((g) => g?.text)
  if (!points.length) return null
  const met = points.filter((g) => g.state === 'met').length
  const seen = points.some((g) => (g.state || 'unchecked') !== 'unchecked')
  const text = seen ? `${met} of ${points.length} ${points.length === 1 ? 'goal' : 'goals'} met` : isOver(doc) ? 'Goal not checked' : ''
  return { points, left: points.length - met, text }
}
/** 끝난 스웜이 바꾼 것이 있는 자리 `{ branch, base, commit }` - 도는 동안이거나 바꾼 것이 없으면 null. 끊긴 실행도 null 이다: 거기서는 `Resume` 이 다음 일이다 */
export function changesOf(doc) {
  const { branch, base, commit } = doc?.code || {}
  return isOver(doc) && branch && commit && commit !== base ? { branch, base, commit } : null
}

/** 그 변경을 보고 들이는 일을 새 대화에 맡길 때 입력창에 채울 글. 대화가 다른 프로젝트에서 열릴 수 있어 폴더를 적고, 스웜이 시작할 때 커밋하지 않은 변경도 담았으므로 브랜치가 아니라 차이를 들인다 */
export const reviewChanges = ({ branch, base, commit }, folder) => `A Nabla swarm changed files of the repository in ${folder}. The changes are on the branch ${branch}, and this shows all of them:

git diff ${base.slice(0, 12)} ${commit.slice(0, 12)}

Show me what changed. When I agree, apply that diff to the folder.`

const POINT = { met: { word: 'Met', tone: 'ok' }, unmet: { word: 'Not met', tone: 'err' }, unsure: { word: 'Not sure', tone: 'warn' } }
/** 조건 하나의 상태 — 확인하지 않았거나 못 했으면 `Not checked`. */
export const pointState = (point) => POINT[point?.state] || { word: 'Not checked', tone: 'unknown' }
/** 결과를 못 낸 조각의 수(실패 · 막힘) — 0 이면 말하지 않는다. */
export const lostCount = (counts) => (counts?.failed || 0) + (counts?.blocked || 0)
/** 조각 수의 상한을 넘어 받지 않은 조각들 `{ count, titles, limit }` — 없으면 null. 조용히 버리지 않는다. */
export function leftOut(doc) {
  const rows = doc?.overflow || []
  return rows.length ? { count: doc.overflow_total ?? rows.length, titles: rows.map((o) => o.title || 'Untitled piece'), limit: doc.limits?.max_items || doc.spec?.max_items || null } : null
}

// ── 다시 읽기(D851) ──
function laid(had, fresh) {
  if (!fresh.length) return had
  const rows = new Map(had.map((i) => [i.id, i]))
  for (const i of fresh) rows.set(i.id, i)
  return rows.size > had.length ? [...rows.values()].sort((a, b) => a.order - b.order) : [...rows.values()]
}
/** 앞서 받은 지도들에 새로 온 것을 얹는다 — `partial` 인 스웜에는 그 사이 바뀐 조각만 들었고, 나머지는 앞의 것 그대로다. 얹을 지도를 들고 있지 않으면 null — 처음부터 다시 받아야 한다. */
export function layOver(had, got) {
  const before = new Map((had || []).map((d) => [swarmKey(d), d]))
  if ((got || []).some((d) => d.partial && !before.has(swarmKey(d)))) return null
  return (got || []).map((d) => (d.partial ? { ...d, items: laid(before.get(swarmKey(d)).items || [], d.items || []) } : d))
}

// ── 돌기 전의 팀(Studio) ──
export const PLAN = 'plan'
/** 스웜 팀의 설계도 — 장부와 같은 꼴이라 지도가 그대로 그린다: 코디네이터 → 에이전트 → 합치기. 계정의 남은 양은 `survey`(`GET /api/swarm/workers`)에서 온다.
 *  `loose` 는 스웜이 쓰지 않는 노드(함수 · 사람 · 중첩 팀) — 고르고 지울 수 있게 선 없이 세운다. 스웜 팀이 아니거나 노드가 없으면 null. */
export function planOf(team, { roster = [], survey = null, errors = new Set() } = {}) {
  const nodes = team?.graph?.nodes || []
  if (!isSwarm(team) || !nodes.length) return null
  const agents = new Map(roster.map((a) => [a.id, a]))
  const rows = new Map((survey?.workers || []).map((r) => [r.id, r]))
  const members = poolMembers(team)
  const special = new Set(specialistsOf(team))
  const seatOf = (n, more) => ({ id: n.id, title: n.role?.title || n.id, active: 0, done: 0, error: errors.has(n.id), ...more })
  const seats = members.map((n) => {
    const row = rows.get(n.agent_ref)
    const agent = agents.get(n.agent_ref)
    const empty = !n.agent_ref && !n.model?.id && !n.model?.tier
    return seatOf(n, { agent: n.agent_ref || null, agent_name: agent?.name || n.agent_ref || '', lane: n.agent_ref || null, specialist: special.has(n.id),
      model: [n.model?.id || agent?.engine?.model_id, n.model?.submodel || agent?.engine?.submodel].filter(Boolean).join(':'),
      closed: empty ? 'Choose an agent' : row?.why || row?.held || null })
  })
  const lead = seats.find((s) => s.id === conductorOf(team, roster))
  const settings = { ...SWARM_DEFAULTS, merge: 'synthesize', ...swarmSettings(team) }
  return {
    node: PLAN, phase: PLAN, spec: settings, counts: {}, calls: [], items: [], desk: lead ? { agent: lead.agent, agent_name: lead.agent_name } : null,
    seats: [...seats, ...nodes.filter((n) => !members.includes(n)).map((n) => seatOf(n, { loose: true, error: true, closed: 'Not used in a swarm' }))],
    lanes: [...rows.values()].map((r) => ({ id: r.id, state: 'open', remaining: r.remaining, metered: r.metered })),
  }
}

// ── 동시 수(D850) ──
// 아무도 정하지 않으면 자원이 정한다(Auto). 사람이 단추로 거는 수는 클수록 크게 걷고 그 걸음의 배수에 선다 — 1,000 에서 1 까지도 몇 번이면 간다
const paceOf = (n) => (n < 20 ? 1 : n < 100 ? 5 : n < 500 ? 25 : 100)
export function nextAtOnce(n, more, [low, high]) {
  const by = paceOf(more ? n : n - 1)
  return Math.min(high, Math.max(low, (more ? Math.floor(n / by) + 1 : Math.ceil(n / by) - 1) * by))
}
const FIRST_LIMIT = 16                                       // 아직 아무도 일하지 않을 때 처음 거는 수의 바로 위
/** Auto 에서 처음 줄일 때 어디서부터 세나 — 지금 도는 수. */
export const runningNow = (doc) => (doc?.phase === 'working' ? doc.limits?.active || 0 : FIRST_LIMIT)
/** 지금 한 계정이 붙잡고 있으면 그 계정을 쓰는 첫 자리 — 그 한 줄을 누르면 열린다. 아니면 null. */
export const heldSeat = (doc) => (doc?.limits?.lane && (doc.seats || []).find((s) => s.lane === doc.limits.lane)) || null

// ── 자리와 계정 ──
export const seatById = (doc, id) => (doc?.seats || []).find((s) => s.id === id) || null
export const laneById = (doc, id) => (doc?.lanes || []).find((l) => l.id === id) || null
const itemsOf = once((doc) => new Map((doc?.items || []).map((i) => [i.id, i])))
export const itemById = (doc, id) => itemsOf(doc).get(id) || null

// ── 나뉜 조각(D852) ──
// 맡은 에이전트가 제 조각을 더 나누면 그 부분들도 조각이고 `parent` 가 나온 조각을 가리킨다. 나뉜 조각은 부분이 모두 닫히기를 기다렸다가 하나로 합친다
const partsBy = once((doc) => {
  const out = new Map()
  for (const i of doc?.items || []) if (i.parent) { if (out.has(i.parent)) out.get(i.parent).push(i); else out.set(i.parent, [i]) }
  return out
})
const NONE = []
/** 이 조각을 나눈 부분들 — 적힌 차례대로. */
export const partsOf = (doc, id) => partsBy(doc).get(id) || NONE
/** 조각 전부를 적힌 차례대로, 부분은 제 조각 바로 아래에 `{ item, deep }` — `deep` 은 몇 번째 안쪽인가다. */
export const treeOf = once((doc) => {
  const out = []
  const walk = (item, deep) => { out.push({ item, deep }); for (const part of partsOf(doc, item.id)) walk(part, deep + 1) }
  for (const item of doc?.items || []) if (!itemById(doc, item.parent)) walk(item, 0)
  return out
})
/** 부분들을 기다리는 조각인가 — 줄을 선 것도 막힌 것도 아니고 부분으로 도는 중이다. */
const inParts = (doc, item) => item?.state === 'waiting' && partsOf(doc, item.id).length > 0
const slugOf = (value) => String(value || '').toLowerCase().replace(/[^a-z0-9]+/g, '-')
/** 자리의 이름 — 팀이 붙인 역할, 없으면 사람이 지은 노드 이름, 그것도 없으면 에이전트 이름. 에이전트에서 온 id(`claude` · `claude-2`)는 지은 이름이 아니다. */
export function seatName(seat) {
  if (!seat) return ''
  if (seat.title && seat.title !== seat.id) return seat.title
  if (seat.agent_name && slugOf(seat.id).replace(/-\d+$/, '') === slugOf(seat.agent)) return seat.agent_name
  return roleTitle({ id: seat.id, agent_ref: seat.agent }, [{ id: seat.agent, name: seat.agent_name }])
}
/** 팀의 노드 → 그 자리의 이름(팀 설정의 코디네이터 고르기가 쓴다). */
export const memberName = (node, roster = []) => seatName({ id: node.id, title: node.role?.title, agent: node.agent_ref, agent_name: roster.find((a) => a.id === node.agent_ref)?.name })

/** 계정의 남은 양 `{ percent, text }` — 종량이면 `Pay per use`, 모르면 `Usage unknown`(percent null — 막대를 그리지 않는다). */
export function quotaOf(lane) {
  if (!lane) return { percent: null, text: '' }
  if (lane.metered) return { percent: null, text: 'Pay per use' }
  if (typeof lane.remaining !== 'number') return { percent: null, text: 'Usage unknown' }
  const left = Math.max(0, Math.min(100, lane.remaining))
  return { percent: left, text: `${Math.round(left)}% left` }
}

/** 계정이 왜 덜 쓰이나 — 사람이 뺐다 · 쉬는 중 · 닫힘. 열려 있으면 null. */
export function laneNote(lane, now = Date.now()) {
  if (!lane || lane.state === 'open') return null
  if (lane.aside) return { tone: 'idle', text: lane.active ? `Left out · ${many(lane.active)} still finishing` : 'Left out' }
  if (lane.state === 'cooling') {
    const wait = lane.reopens_at ? Math.max(0, Math.round(lane.reopens_at - now / 1000)) : 0
    if (lane.reason) return { tone: 'warn', text: wait ? `${said(lane.reason)} · trying again in ${elapsedText(wait)}` : said(lane.reason) }
    return { tone: 'warn', text: wait ? `Rate limited · back in ${elapsedText(wait)}` : 'Rate limited · slowing down' }
  }
  return { tone: 'warn', text: said(lane.reason) || 'Not available right now' }
}

// ── 시도(세션) ──
const ATTEMPT = {
  running: { word: 'Working', tone: 'live' }, ok: { word: 'Done', tone: 'ok' }, failed: { word: 'Failed', tone: 'err' },
  limited: { word: 'Usage limit', tone: 'warn' }, cancelled: { word: 'Stopped', tone: 'idle' },
}
export const attemptState = (state) => ATTEMPT[state] || { word: '', tone: 'unknown' }

const DOUBT = { fail: 'Check failed', skipped: 'Not checked', wrong: 'Wrong answer', unsure: 'Not graded' }
/** 확인을 켰는데 지나지 못한 채 쓰인 조각의 말 — 지났거나 확인을 켜지 않았으면 빈 글. 끝났어도 초록 체크를 주지 않는다. 시험(D806)의 조각은 답이라 채점을 말한다. */
export const doubtOf = (item) => (item?.state === 'done' && DOUBT[item.checked]) || ''
export const doubtsOf = (doc) => (doc?.items || []).filter(doubtOf)
/** 그 조각들의 묶음 이름. */
export const doubtsTitle = (items) => (items.some(({ checked }) => checked === 'wrong' || checked === 'unsure') ? 'Not right' : 'Used without passing a check')
/** 세션들의 셈을 읽는 글로 — `200 working, 4,812 done, 3 failed`. 점 판의 이름이 이것으로 말한다. */
export function tallyText(sessions) {
  const n = {}
  for (const s of sessions) n[s.state] = (n[s.state] || 0) + 1
  return Object.keys(ATTEMPT).filter((state) => n[state]).map((state) => `${many(n[state])} ${ATTEMPT[state].word.toLowerCase()}`).join(', ')
}
/** 나눠 달라고 한 시도(D852)의 말 — 까닭이 있으면 받아 주지 못한 것이다. */
const splitWord = (attempt) => (attempt.reason ? 'Not split' : 'Split')
const asked = (attempt) => attempt?.kind === 'split' && attempt.state === 'ok'
/** 세션의 상태 — 그 답이 쓰였는데 확인을 지나지 못했으면 끝난 것이지만 살펴볼 것이다. 일하지 않고 나눈 세션은 나눴다고 말한다. */
export const sessionState = (session) => (asked(session) ? { word: splitWord(session), tone: session.reason ? 'idle' : 'ok' }
  : session?.kept && doubtOf(session.item) ? { ...ATTEMPT.ok, tone: 'warn' } : attemptState(session?.state))

const ORDINAL = ['', '1st', '2nd', '3rd']
/** 이 시도가 보통 일이 아니면 그 이름 — 확인 · 예비 · 충돌 풀이 · 부분들의 긴 결과를 줄이기 · 몇 번째 시도. */
export function attemptMark(kind, nth = 1) {
  if (kind === 'check') return 'Check'
  if (kind === 'hedge') return 'Backup'
  if (kind === 'resolve') return 'Merge fix'
  if (kind === 'digest') return 'Summary'
  return nth > 1 ? `${ORDINAL[nth] || `${nth}th`} try` : ''
}

/** 끝까지 돌고 조각을 되돌려 보낸 확인인가 — 짚은 문제가 `reason` 에 있다. */
export const sentBack = (attempt) => attempt?.kind === 'check' && attempt.state === 'ok' && !!attempt.reason

/** 부분들의 결과를 차례대로 이은 것이 그대로 결과인 조각인가(D852) — 합친 세션이 따로 없어 결과를 낸 이가 비어 있다. 그 결과는 나눈 세션에서 읽는다. */
export const isJoined = (item) => item?.state === 'done' && !item.done_by

export const sessionId = (instance, n) => `run:${instance}@${n}`

const inTurn = (a, b) => a.start - b.start || a.item.order - b.item.order || a.n - b.n
// 조각 하나의 시도들을 시작한 순서로
const triesOf = once((item) => {
  const out = []
  let works = 0
  let split = false                                          // 이 뒤의 일은 부분들을 합치는 것이다
  for (const a of item?.attempts || []) {
    if (!a?.instance) continue
    if (a.kind === 'work') works += 1
    const kept = a.state === 'ok' && (a.kind === 'split' ? isJoined(item) && !a.reason : item.done_by === a.instance)       // 나눈 대화가 이어서 합치기도 한다 — 답은 합친 쪽의 것이다
    out.push({
      id: sessionId(a.instance, a.n), instance: a.instance, n: a.n, item, seat: a.worker, lane: a.lane, kind: a.kind, state: a.state, reason: a.reason || null,
      start: a.started_at || 0, end: a.ended_at ?? null, seconds: a.seconds ?? null, kept,
      mark: asked(a) ? splitWord(a) : sentBack(a) ? 'Sent back' : (kept && doubtOf(item)) || attemptMark(a.kind, works) || (split ? 'Combine' : ''),
      submodel: a.submodel || null, effort: a.effort || null,
    })
    split ||= asked(a) && !a.reason
  }
  return out.sort(inTurn)
})

/** 장부의 시도 전부를 시작한 순서로 — 지도의 타일 하나가 이 한 줄이다. 받은 목록은 읽기만 한다. */
export const sessionsOf = once((doc) => (doc?.items || []).flatMap((item) => triesOf(item)).sort(inTurn))
const sessionsById = once((doc) => new Map(sessionsOf(doc).map((s) => [s.id, s])))
export const sessionById = (doc, id) => sessionsById(doc).get(id) || null
/** 자리마다 맡은 세션들 `Map(자리 → 시작한 순서의 세션들)`. */
export const sessionsBySeat = once((doc) => Map.groupBy ? Map.groupBy(sessionsOf(doc), (s) => s.seat)
  : sessionsOf(doc).reduce((out, s) => { if (out.has(s.seat)) out.get(s.seat).push(s); else out.set(s.seat, [s]); return out }, new Map()))

// ── 줄 선 조각 ──
const QUEUE_RANK = { ready: 0, waiting: 1, blocked: 2, failed: 2, cancelled: 3, done: 4 }
/** 타일이 없는 조각 — 아직 시작하지 않은 것(다시 줄 선 것 포함), 그리고 한 번도 맡기지 못한 채 닫힌 것. 어떤 조각도 지도에서 빠지지 않는다: 부분을 기다리는 조각에는 나눈 세션의 타일이 있다. */
export const queueOf = once((doc) => (doc?.items || []).filter((i) => (WAITS.has(i.state) && !inParts(doc, i)) || !(i.attempts || []).length)
  .sort((a, b) => (QUEUE_RANK[a.state] ?? 5) - (QUEUE_RANK[b.state] ?? 5) || a.order - b.order))

const PIECE = {
  waiting: { word: 'Waiting for other pieces', tone: 'unknown' }, ready: { word: 'In the queue', tone: 'unknown' }, running: { word: 'Working', tone: 'live' },
  done: { word: 'Done', tone: 'ok' }, failed: { word: 'Failed', tone: 'err' }, blocked: { word: 'Blocked', tone: 'err' }, cancelled: { word: 'Cancelled', tone: 'idle' },
}
/** `over` 는 스웜이 끝났다는 뜻 — 남은 조각은 줄을 선 것이 아니라 끝을 못 본 것이다. 부분을 기다리는 조각이면 `doc` 에서 몇이 끝났는지 센다. */
export function pieceState(item, over = false, doc = null) {
  if (over && WAITS.has(item?.state)) return { word: 'Not finished', tone: 'idle' }
  if (doc && inParts(doc, item)) { const parts = partsOf(doc, item.id); return { word: `${many(parts.filter((p) => p.state === 'done').length)} of ${many(parts.length)} parts done`, tone: 'live' } }
  const doubt = doubtOf(item)
  return doubt ? { word: doubt, tone: 'warn' } : PIECE[item?.state] || { word: '', tone: 'unknown' }
}
/** 엔진이 적은 까닭(`usage limit` · `left out when you wrapped up early`)을 화면의 글로 — 첫 글자를 세운다. */
export const said = (reason) => { const text = String(reason || '').trim(); return text ? text[0].toUpperCase() + text.slice(1) : '' }
/** 과제 글에서 제목을 되풀이한 첫 줄을 걷는다 — 제목은 바로 위에 이미 서 있다. 한 줄로 적은 조각이면 남는 것이 없다(빈 글). */
export function taskBody(title, task) {
  const text = String(task || '').trim()
  const name = String(title || '').trim().replace(/[.:]+$/, '')
  if (!name || !text.toLowerCase().startsWith(name.toLowerCase())) return text
  const rest = text.slice(name.length)
  return /^[.:]?\s*(\n|$)/.test(rest) ? rest.replace(/^[.:]?\s*/, '') : text
}
export const canCancel = (item) => WAITS.has(item?.state) || item?.state === 'running'
/** 다시 시킬 수 있나 — 여기까지로 끝내는 중(`finishing`)이면 새 일을 받지 않는다(엔진의 판정과 같다). */
export const canRetry = (item, doc = null) => LOST.has(item?.state) && !doc?.finishing

// ── 합치기 ──
const callsOf = (doc, ...kinds) => (doc?.calls || []).filter((c) => kinds.includes(c.kind))
const isRunning = (call) => call.state === 'running'
/** 합치는 일의 상태 `{ state, line, call }` — state 는 노드 상태의 말(idle · running · done · failed · stopped). 합친 답이 목표를 채웠는지 보는 일(D808)도 여기 선다. */
export function mergeOf(doc, { runDone = false } = {}) {
  if (doc?.phase === PLAN) return { state: 'idle', line: doc.spec.merge === 'collect' ? 'Every result in one list' : 'One combined answer', call: null, calls: [] }
  const calls = (doc?.calls || []).filter((c) => c.kind === 'merge' || String(c.kind).startsWith('digest'))
  const last = callsOf(doc, 'merge').pop() || null
  const found = doc?.counts?.done || 0
  const results = `${many(found)} ${found === 1 ? 'result' : 'results'}`
  if (doc?.phase === 'done') return { state: 'done', line: last ? `Merged ${results}` : `Collected ${results}`, call: last, calls }
  if (doc?.phase === 'failed') return { state: 'failed', line: 'No final result', call: last, calls }
  if (doc?.phase === 'stopped' || runDone) return { state: 'stopped', line: 'Stopped before the merge', call: last, calls }
  const judge = callsOf(doc, 'judge').pop()
  if (doc?.phase === 'judging' && !callsOf(doc, 'mend').some(isRunning)) return { state: 'running', line: PHASE.judging, call: judge || last, calls }
  if (doc?.phase === 'merging') return { state: 'running', line: `Combining ${results}`, call: last || calls[calls.length - 1] || null, calls }
  return { state: 'idle', line: goalOf(doc)?.text || 'Not started', call: judge || null, calls }
}

/** 코디네이터의 지금 `{ state, line }`. */
export function deskOf(doc, { runDone = false } = {}) {
  const phase = doc?.phase
  if (phase === PLAN) return { state: 'idle', line: doc.spec.max_workers ? `Up to ${doc.spec.max_workers} at once` : 'As many at once as will fit' }
  if (!runDone && ['starting', 'measuring', 'waiting', 'planning'].includes(phase)) return { state: 'running', line: PHASE[phase] }
  if (!runDone && !isOver(doc) && callsOf(doc, 'plan', 'mend').some(isRunning)) return { state: 'running', line: 'Planning the next round' }
  const rounds = doc?.round > 1 ? ` · round ${doc.round}` : ''
  const total = doc?.counts?.total || 0
  if (total) return { state: 'done', line: `Split into ${many(total)} ${total === 1 ? 'piece' : 'pieces'}${rounds}` }
  return { state: phase === 'failed' ? 'failed' : 'idle', line: phase === 'failed' ? 'Could not split the work' : 'Orchestrator' }
}

/** 고른 것 → 노드 카드를 물을 이름. 줄 선 조각에는 세션이 없다. 코디네이터는 마지막 계획 호출, 합치기는 합치는 호출이다(없으면 노드 자체). */
export function cardNodeOf(doc, pick) {
  if (!doc || !pick) return null
  if (pick.type === 'session') return pick.instance
  if (pick.type === 'seat') return pick.id
  if (pick.type === 'desk') return callsOf(doc, 'plan', 'mend').pop()?.instance || doc.node
  if (pick.type === 'merge') return mergeOf(doc).call?.instance || null
  return null
}

/** 지도에서 고른 것이 지금 문서에도 있나 — 재개 · 다른 스웜으로 갈아타면 사라질 수 있다. */
export function pickExists(doc, pick) {
  if (!doc || !pick) return false
  if (pick.type === 'desk' || pick.type === 'merge') return true
  if (pick.type === 'seat') return !!seatById(doc, pick.id)
  if (pick.type === 'piece') return !!itemById(doc, pick.id)
  return !!sessionById(doc, pick.id)
}

/** 고른 것의 지금 모습 — 없어졌으면 null. 줄 서 있던 조각은 일이 시작되면 그 세션이 된다: 결과를 낸 시도, 없으면 마지막으로 맡긴 것. */
export function pickNow(doc, pick) {
  if (!pickExists(doc, pick)) return null
  if (pick.type !== 'piece' || WAITS.has(itemById(doc, pick.id).state)) return pick
  const s = mainSession(doc, pick.id)
  return s ? { type: 'session', id: s.id, instance: s.instance, item: s.item.id } : pick
}

/** 이 자리가 맡았던 세션 — 새것부터. 자리 패널의 목록이다. */
export const sessionsOfSeat = (doc, seatId) => (sessionsBySeat(doc).get(seatId) || []).toReversed()

/** 조각의 시도들 — 오래된 것부터. */
export const sessionsOfItem = (doc, itemId) => triesOf(itemById(doc, itemId))
/** 그 조각을 말해 줄 세션 하나 — 결과를 낸 시도, 없으면 마지막으로 맡긴 것. 아직 아무도 맡지 않았으면 null. */
export function mainSession(doc, itemId) {
  const tries = sessionsOfItem(doc, itemId)
  return tries.find((t) => t.kept) || tries.findLast((t) => t.kind === 'work') || tries.at(-1) || null
}
/** 그 조각을 나눈 세션 — 나뉘지 않았으면 null. */
export const splitSession = (doc, itemId) => sessionsOfItem(doc, itemId).findLast((t) => asked(t) && !t.reason) || null

/** 걸린 시간의 글 — 끝났으면 잰 초, 도는 중이면 지금까지. */
export function sessionTime(session, now = Date.now()) {
  if (session.seconds != null) return elapsedText(session.seconds)
  if (!session.start) return ''
  return elapsedText((session.end ?? now / 1000) - session.start)
}

/** 장부의 epoch 초 → ISO(카드의 시각과 같은 꼴). */
export const isoOf = (epoch) => (typeof epoch === 'number' && epoch > 0 ? new Date(epoch * 1000).toISOString() : null)

/** 새로 읽을 때를 알리는 수 — 스웜 · 노드 상태 사건의 개수. 같은 수면 다시 묻지 않는다. */
export const swarmTick = (events) => (events || []).reduce((n, e) => n + (e?.event === 'swarm' || e?.event === 'node_state' || e?.event === 'node_end' ? 1 : 0), 0)

// ── 즉석 스웜 ──
/** `GET /api/swarm/workers` 의 줄에서 처음에 켜 둘 에이전트들. */
export const defaultWorkers = (rows) => (rows || []).filter((r) => r.usable && r.default).map((r) => r.id)

/** 다시 읽은 줄에서 고른 것 — 사람이 고른 그대로 두고, 그사이 일할 수 있게 된 에이전트만 더한다. */
export function keepWorkers(picked, before, after) {
  const able = (rows) => new Set((rows || []).filter((r) => r.usable).map((r) => r.id))
  const [was, now] = [able(before), able(after)]
  return [...picked.filter((id) => now.has(id)), ...defaultWorkers(after).filter((id) => !was.has(id))]
}

/** 과금을 물을 계정들 `[{ agent_id, name }]` — 같은 계정으로 도는 에이전트가 여럿이어도 한 번만 묻고, 답해도 스스로 끼지 않을 것(`held`)은 묻지 않는다(D863). */
export const billingAsks = (rows) => [...new Set((rows || []).filter((r) => !r.held).map((r) => r.ask).filter(Boolean))]
  .map((id) => ({ agent_id: id, name: rows.find((r) => r.id === id)?.name ?? id }))

/** 시작 요청의 `swarm` 칸 — 기본값과 같은 설정은 싣지 않는다(서버의 기본이 바뀌면 따라간다). `coordinator` 는 사람이 고른 것만이다: 안 골랐으면 서버가 그 일에 가장 나은 에이전트를 고른다. */
export function swarmRequest({ agents, coordinator, settings = {} }, survey) {
  const base = survey?.defaults || {}
  const changed = Object.fromEntries(Object.entries(settings).filter(([k, v]) => v !== undefined && v !== null && v !== '' && v !== base[k]))
  return { agents: [...agents], ...(coordinator ? { coordinator } : {}), ...changed }
}

/** `POST /api/swarm/suggest` 의 본문 — 시작 요청과 같은 고른 것들이다. */
export const suggestRequest = ({ task, agents, coordinator, items = [], models }) => ({
  task: String(task || '').trim(), agents: [...agents], ...(coordinator ? { coordinator } : {}), ...(items.length ? { items } : {}), ...(models ? { models } : {}),
})
