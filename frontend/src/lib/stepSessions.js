// 실행의 단계마다 대화 하나(D790) - 맡은 일, 한 일, 답의 차례로 읽히게 run 의 사건과 기록을 엮는다. 순수 ESM 이다(React · 시계 · 네트워크 없음 -
// tests/node/step-sessions.test.mjs 가 잰다). 화면은 components/session/ 이 그린다.
//
// 재료는 셋이고 새로 지어내는 것은 없다: 단계의 상태는 진행판의 줄(progressRows), 한 일은 도구 · 생각 · 글을 접은 기록(cliTranscript), 맡은 일과 답은
// run 기록(node_executions)이다. 기록이 아직 없으면(도는 run) 사건의 미리보기와 흘러온 글로 대신한다.
import { catalogEntry } from './chatModel.js'
import { parseJsonObject } from './chatStatus.js'
import { transcriptRounds, workOf } from './cliTranscript.js'
import { friendlyModelLabel } from './format.js'
import { isFunctionNode } from './functions.js'
import { computeLayers } from './graph.js'
import { foldNodeLive, indexRunEvents, isTerminalState, legacyToState, runStructure } from './liveState.js'
import { isMethodKind } from './nodeFamily.js'
import { progressRows } from './progressRows.js'
import { isoOf, isOver, said as sayWhy, seatById, seatName } from './swarm.js'
import { stepTitle } from './teamRunCard.js'
import { workRows } from './workRows.js'

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v) => (typeof v === 'string' ? v.trim() : '')
const roundNo = (v) => (Number.isInteger(v) && v > 0 ? v : 1)
const copyOf = (id) => id.split('#')[0]                    // `worker#2` → `worker` (펼친 인스턴스의 템플릿)
const blockOf = (id) => id.split('.')[0]                   // `review.critic` → `review` (조직 블록의 안쪽 단계)

function timeOf(ev) {
  const at = Date.parse(ev?.ts)
  if (Number.isFinite(at)) return at
  return Number.isFinite(ev?._t) ? ev._t : null
}

/* ── 단계의 목록 ───────────────────────────────────────────────── */

const kindOf = (node) => (node.kind === 'human' ? 'human' : isFunctionNode(node) ? 'function'
  : node.kind === 'org' || isMethodKind(node.kind) ? 'block' : 'agent')

/** 진행판의 줄을 일하는 차례로 - `[{id, kind, node, info, title, agent}]`. 안쪽 단계가 보인 조직 블록은 그 단계들이 대신하고, 펼친 인스턴스는 번호대로 선다. */
export function sessionRows(structure, events = [], runDetail = null, roster = [], models = null) {
  const graph = runStructure(structure, events, runDetail)?.graph
  const nodes = graph?.nodes || []
  const place = new Map(nodes.map((n, i) => [n.id, i]))
  const { layer } = computeLayers(nodes, graph?.edges || [])
  // 구조에 있는 단계의 id - 인스턴스는 템플릿, 안쪽 단계는 그 블록이다
  const homeOf = (id) => (place.has(id) ? id : place.has(copyOf(id)) ? copyOf(id) : blockOf(id))
  const rows = progressRows(structure, events, runDetail, roster, models)
  const opened = new Set(rows.map((r) => r.node.id).filter((id) => !place.has(id) && !place.has(copyOf(id))).map(blockOf))
  return rows
    .map((r, seen) => ({ ...r, id: r.node.id, kind: kindOf(r.node), home: homeOf(r.node.id), seen }))
    .filter((r) => !opened.has(r.id))
    .sort((a, b) => (layer[a.home] ?? Infinity) - (layer[b.home] ?? Infinity) || (place.get(a.home) ?? Infinity) - (place.get(b.home) ?? Infinity)
      || (a.id.includes('#') && copyOf(a.id) === copyOf(b.id) ? a.id.localeCompare(b.id, 'en', { numeric: true }) : a.seen - b.seen))
}

/** 단계마다의 기록 - `entriesOf(node, iteration)` 은 그 회차에 한 일, `latest(node)` 는 마지막 회차의 것, `subagentsOf(node, live)` 는 그 단계가 띄운 하위 에이전트의 줄이다(회차가 열쇠의 앞에 선다).
 *  접기는 사건 목록 하나에 한 번이고 새 사건만 이어 읽는다(transcriptRounds). */
export function sessionWork(events) {
  const rounds = new Map()
  for (const { node, iteration, entries } of transcriptRounds(events)) rounds.set(node, (rounds.get(node) || new Map()).set(iteration, entries))
  const lastOf = (node) => Math.max(0, ...(rounds.get(node)?.keys() || []))
  const entriesOf = (node, iteration) => rounds.get(node)?.get(iteration) || []
  return {
    entriesOf,
    latest: (node) => entriesOf(node, lastOf(node)),
    subagentsOf: (node, live = false) => [...(rounds.get(node) || [])].flatMap(([iteration, entries]) => workRows(entries, { live: live && iteration === lastOf(node) })
      .filter((row) => row.kind === 'agent').map((row) => ({ ...row, key: `${iteration}:${row.key}` }))),
  }
}

/** 단계마다 일한 시간 - `Map(id → {seconds, since})`. `seconds` 는 끝난 회차들의 합이고 `since` 는 아직 도는 회차가 시작한 때(ms)다. 기록이 잰 값이 사건의 시각보다 앞서고,
 *  스웜의 세션(`crew` - swarmRows 의 줄)은 장부가 잰 값이 그 둘보다 앞선다. */
export function timeSpent(events = [], runDetail = null, crew = []) {
  const theirs = new Set(crew.map((row) => row.id))
  const rounds = new Map()
  const at = (node, iteration) => {
    const key = `${node} ${roundNo(iteration)}`
    if (!rounds.has(key)) rounds.set(key, { node, from: null, to: null, seconds: null })
    return rounds.get(key)
  }
  for (const ev of events) {
    if (!ev.node || theirs.has(ev.node)) continue
    if (ev.event === 'node_start') { const r = at(ev.node, ev.iteration); r.from ??= timeOf(ev); r.to = null }
    else if (ev.event === 'node_end') at(ev.node, ev.iteration).to = timeOf(ev)
  }
  for (const record of runDetail?.node_executions || []) if (Number.isFinite(record.seconds) && !theirs.has(record.node)) at(record.node, record.iteration).seconds = record.seconds
  const out = new Map()
  for (const { node, from, to, seconds } of rounds.values()) {
    const sum = out.get(node) || { seconds: 0, since: null }
    if (seconds != null || (from != null && to != null)) sum.seconds += seconds ?? Math.max(0, (to - from) / 1000)
    else sum.since = from
    out.set(node, sum)
  }
  for (const { id, times } of crew) {
    out.set(id, { seconds: times.reduce((sum, t) => sum + (t.seconds || 0), 0), since: times.at(-1).seconds == null ? times.at(-1).startedAt : null })
  }
  return out
}

/** 연 하위 에이전트 - `path` 는 바깥부터의 열쇠다(하위 에이전트도 하위 에이전트를 띄운다). 없으면 null. */
export function subagentAt(agents, path) {
  let at = agents.find((row) => row.key === path[0]) || null
  for (const key of path.slice(1)) at = (at && workRows(at.entry.inner || [], { live: at.live }).find((row) => row.kind === 'agent' && row.key === key)) || null
  return at
}

/** 하위 에이전트 하나의 대화 - 맡은 글, 한 일, 답. 단계의 회차와 같은 모양이다. */
export function subagentThread(row) {
  const { entry, live, state, startedAt, seconds } = row
  const inner = entry.inner || []
  const work = live ? inner : workOf(inner, 'x')
  const [final, streamed] = [text(entry.result?.text), textAfter(inner, work)]
  const whole = streamed.length >= final.length ? streamed : final
  const answer = live || !whole ? null : { text: whole, data: null, clipped: whole === final && (entry.result?.lines ?? 0) > final.split('\n').length }
  return { given: [{ from: null, answer: { text: entry.task || row.target, data: null, clipped: false } }], work, answer, live, state, startedAt, seconds }
}

/* ── 스웜의 세션(D765) ─────────────────────────────────────────── */

const ATTEMPT = { running: 'running', ok: 'done', failed: 'failed', limited: 'usage_limited', cancelled: 'stopped' }
const ASIDE = { check: 'Check', hedge: 'Backup', resolve: 'Merge fix', digest: 'Summary' }
const GIVEN = { check: 'Check this piece and say what is missing', resolve: 'Fix the merge conflict', digest: 'Shorten the long results of its parts' }
const goalList = (doc) => ['Check that the answer meets every point', ...(doc.goal || []).map((point) => `- ${point.text}`)].join('\n')
// 코디네이터의 호출마다 `[제목, 받은 글]` - 처음의 계획은 run 의 물음을 그대로 받고, 목표 확인과 모자란 것의 계획은 D808 의 것이다
const CALL = {
  plan: (call) => [call.round > 1 ? `Plan round ${call.round}` : 'Plan the work', ''], mend: () => ['Plan what is missing', 'Split what is still missing into pieces'],
  judge: (call, doc) => ['Check the goal', goalList(doc)], merge: (call, doc) => ['Merge the results', doc.plan?.merge || 'Combine the results'],
}
// 코디네이터의 계정이 막혔거나 다른 눈이 확인하는 호출은 다른 에이전트가 맡는다
const callerOf = (doc, call) => (call.agent !== doc.desk?.agent && doc.seats?.find((seat) => seat.agent === call.agent)?.agent_name) || doc.desk?.agent_name || 'Orchestrator'

// 장부의 호출 하나하나를 세션으로 묶는다 - 되돌려받아 이어서 한 시도는 같은 세션의 다음 회차다
const gathered = () => {
  const out = new Map()
  const put = (id, tried, make) => { const seen = out.get(id); if (seen) seen.tries.push(tried); else out.set(id, { id, tries: [tried], ...make() }) }
  return { put, all: () => [...out.values()].map((session) => ({ ...session, start: session.tries[0].started_at || 0 })) }
}
function callsIn(doc) {
  const { put, all } = gathered()
  for (const call of doc.calls || []) {
    if (!call?.instance) continue
    const [title, asked] = CALL[call.kind]?.(call, doc) || ['Merge a part', doc.plan?.merge || 'Combine the results']
    put(call.instance, call, () => ({ seat: null, agentRef: call.agent || doc.desk?.agent || null, agent: callerOf(doc, call), plan: call.kind === 'plan', title, asked }))
  }
  return all()
}
function triesIn(doc, item) {
  const { put, all } = gathered()
  let sentBack = ''
  let split = ''                                            // 나눈 뒤의 일은 부분들을 합치는 것이다(D852)
  for (const tried of item.attempts || []) {
    if (!tried?.instance) continue
    const seat = seatById(doc, tried.worker)
    const aside = ASIDE[tried.kind]
    put(tried.instance, { ...tried, asked: sentBack || split }, () => ({ seat, item, agentRef: seat?.agent || null, agent: seatName(seat) || 'Agent', title: aside ? `${aside}: ${item.title}` : item.title,
      asked: GIVEN[tried.kind] || split || item.task || item.title }))
    sentBack = sayWhy(tried.reason)
    if (tried.kind === 'split' && !tried.reason) split = 'Combine the results of the parts'
  }
  return all()
}

// 장부가 잰 시도 하나의 시간 - 지도의 타일과 옆 칸이 말하는 값과 같다
const timed = (tried) => ({ startedAt: Number.isFinite(tried.started_at) ? tried.started_at * 1000 : null,
  seconds: Number.isFinite(tried.started_at) && Number.isFinite(tried.ended_at) ? Math.max(0, tried.ended_at - tried.started_at) : null })

/** 스웜 하나가 부린 세션들을 단계와 같은 꼴의 줄로 - 일을 나눈 호출, 조각을 맡은 에이전트, 답을 합치는 호출이다. `doc` 은 그 장부, `item` 은 맡은 조각, `asks` 는 회차마다 받은 글이고(없으면 사람이 맡긴 일)
 *  `times` 는 회차마다 걸린 시간이다. 상태와 시간은 장부의 것이고, 사람을 기다리는지만 사건이 말한다. */
export function swarmRows(doc, events = [], runDetail = null) {
  if (!doc) return []
  const index = indexRunEvents(events, runDetail)
  const over = isOver(doc)
  const rowOf = ({ id, tries, seat, item = null, agentRef, agent, plan = false, title, asked, start }) => {
    const seen = foldNodeLive(events, runDetail, id, index)
    const last = tries.at(-1)
    const state = over && last.state === 'running' ? 'stopped' : ATTEMPT[last.state] || 'idle'
    const until = isoOf(last.ended_at)
    return { id, kind: 'agent', home: id, item, title, agent, start, asks: plan ? null : tries.map((tried, i) => (i ? tried.asked || 'Try again' : asked)), times: tries.map(timed),
      node: { id, agent_ref: agentRef, model: { submodel: seat?.model || '' } },
      info: { ...seen, state: state === 'running' && seen.state === 'waiting' ? 'waiting' : state, reason: seen.reason || (state === 'done' ? null : last.reason) || null, since: isoOf(tries[0].started_at), until, agent_id: agentRef } }
  }
  // 조각의 줄은 그 조각이 바뀌었거나 그 세션에 새 사건이 왔을 때만 다시 짓는다(D851) - 조각이 수천이면 배치마다 끝난 세션을 전부 다시 접게 된다
  const keptRows = (item) => {
    if (!DRAWN.has(item)) DRAWN.set(item, triesIn(doc, item).map((session) => ({ session, seen: null })))
    return DRAWN.get(item).map((kept) => {
      const mine = index.owned.get(kept.session.id)
      const seen = { over, runDetail, events: mine?.length || 0, last: mine ? events[mine[mine.length - 1]] : null }
      if (!kept.seen || Object.keys(seen).some((key) => kept.seen[key] !== seen[key])) Object.assign(kept, { seen, row: rowOf(kept.session) })
      return kept.row
    })
  }
  return [...callsIn(doc).map(rowOf), ...(doc.items || []).flatMap(keptRows)].sort((a, b) => a.start - b.start).map((row) => ({ ...row, doc }))
}
const DRAWN = new WeakMap()        // 조각 → 지난번에 지은 줄들. 장부가 다시 와도 바뀌지 않은 조각은 같은 객체다(lib/swarm.js `layOver`)

/** 그 줄들을 코디네이터가 한 일로 - 조각을 맡긴 에이전트가 한 줄씩이다(workRows 의 하위 에이전트 줄과 같은 꼴). `open` 은 열 세션이다. 어떻게 나눴는지를 적은 글은 계획 다음에 선다. */
export function crewRows(rows) {
  const approach = text(rows[0]?.doc.plan?.approach)
  const out = rows.map(crewRow)
  return approach ? out.toSpliced(rows[0].item ? 0 : 1, 0, { kind: 'text', key: 'approach', text: approach }) : out
}

function crewRow({ id, title, agent, node, info }) {
  const [start, end] = [Date.parse(info.since), Date.parse(info.until)]
  const state = info.state === 'done' ? 'ok' : isTerminalState(info.state) ? 'failed' : 'running'
  return { kind: 'agent', key: id, open: id, icon: 'agent', state, live: state === 'running', look: false, verb: agent, target: title, code: '', title: '', agentRef: node.agent_ref,
    result: { failed: 'Failed', usage_limited: 'Usage limit', stopped: 'Stopped' }[info.state] || '', startedAt: Number.isFinite(start) ? start : null, seconds: Number.isFinite(end - start) ? Math.max(0, (end - start) / 1000) : null }
}

const RANK = { waiting: 0, running: 1 }

/** 고르지 않았을 때 보일 단계 - 사람을 기다리는 단계, 도는 단계, 마지막에 끝난 단계의 차례다. 보던 단계가 아직 같은 자리면 옮기지 않는다. */
export function followedStep(rows, current = null) {
  const kept = rows.find((r) => r.id === current) || null
  const busy = rows.filter((r) => r.info.state in RANK).sort((a, b) => RANK[a.info.state] - RANK[b.info.state])
  if (busy.length) return (kept && kept.info.state === busy[0].info.state ? kept : busy[0]).id
  const ended = rows.filter((r) => isTerminalState(r.info.state) && r.info.state !== 'skipped')
  if (!ended.length) return (kept || rows[0])?.id ?? null
  const when = (r) => Date.parse(r.info.until) || 0
  return ended.reduce((last, r) => (when(r) >= when(last) ? r : last)).id
}

/* ── 단계 하나의 대화 ──────────────────────────────────────────── */

const newRound = (iteration) => ({ iteration, index: null, startedAt: null, endedAt: null, status: null, reason: '', model: '', transport: null,
  preview: '', clipped: false, files: [], record: null })

// 사건을 한 번 훑어 이 단계의 회차와 주고받은 말, 그리고 모든 단계의 끝(앞 단계의 답을 찾는 자리)을 모은다
function scan(id, events, runDetail) {
  const rounds = new Map()
  const at = (iteration) => {
    const n = roundNo(iteration)
    if (!rounds.has(n)) rounds.set(n, newRound(n))
    return rounds.get(n)
  }
  const ends = []
  const talks = []
  events.forEach((ev, index) => {
    if (ev.event === 'node_end') ends.push({ node: ev.node, iteration: roundNo(ev.iteration), ok: ev.status === 'ok', index, preview: ev.output_preview || '', clipped: !!ev.output_truncated })
    if (ev.node !== id) return
    if (ev.event === 'node_start') {
      const r = at(ev.iteration)
      Object.assign(r, { index: r.index ?? index, startedAt: r.startedAt ?? timeOf(ev), endedAt: null, status: null, model: ev.model || r.model, transport: ev.transport || r.transport })
    } else if (ev.event === 'node_end') {
      const r = at(ev.iteration)
      Object.assign(r, { index: r.index ?? index, endedAt: timeOf(ev), status: ev.status || 'ok', reason: ev.error || '', preview: ev.output_preview || '', clipped: !!ev.output_truncated })
    } else if (ev.event === 'node_output' || ev.event === 'node_progress' || ev.event === 'approval_required') {
      const r = at(ev.iteration)
      Object.assign(r, { index: r.index ?? index, startedAt: r.startedAt ?? timeOf(ev) })
    } else if (ev.event === 'artifact') at(ev.iteration).files.push(ev)
    else if (ev.event === 'node_chat') talks.push({ kind: 'talk', index, ev })
  })
  const records = Array.isArray(runDetail?.node_executions) ? runDetail.node_executions : []
  records.forEach((record, index) => {
    if (!ends.some((e) => e.node === record.node && e.iteration === roundNo(record.iteration))) {
      ends.push({ node: record.node, iteration: roundNo(record.iteration), ok: record.status === 'ok', index: events.length + index, preview: '', clipped: false })
    }
    if (record.node === id) {
      const r = at(record.iteration)
      Object.assign(r, { record, index: r.index ?? events.length + index, status: record.status || r.status, reason: record.error || r.reason, model: record.model || r.model,
        transport: record.transport || r.transport })
    }
  })
  for (const file of runDetail?.artifacts || []) {
    if (file.node === id && ![...rounds.values()].some((r) => r.files.some((f) => f.path === file.path))) at(file.iteration ?? [...rounds.keys()].at(-1)).files.push(file)
  }
  return { rounds: [...rounds.values()].sort((a, b) => a.iteration - b.iteration), ends, talks, records }
}

const HUMAN = /^(approved|rejected)(?::\s*([\s\S]*))?$/i

// 답 하나 - 구조화된 답은 `data`, 그 밖은 글이다. `clipped` 면 앞부분뿐이다
const said = (value, raw, clipped = false) => {
  const body = text(raw)
  const data = isObj(value) ? value : clipped ? null : parseJsonObject(body)
  return data || body ? { text: data ? '' : body, data, clipped: clipped && !data } : null
}

const textAfter = (entries, work) => entries.slice(work.length).filter((e) => e.kind === 'text').map((e) => e.text).join('').trim()

// 끝난 회차의 답 - 기록의 전문, 없으면 사건의 미리보기, 미리보기가 잘렸으면 흘러온 글의 마지막 덩이다. `entriesOf` 는 그 글이 필요할 때만 부른다
function answerOf(round, entriesOf) {
  const streamed = () => { const entries = entriesOf(); return textAfter(entries, workOf(entries, 'x')) }
  if (round.record) return said(round.record.output_parsed, round.record.output_raw || streamed(), !!round.record.texts?.cut?.includes('output'))
  if (round.clipped) { const full = streamed(); if (full.length > round.preview.length) return said(null, full) }
  return said(null, round.preview || streamed(), round.clipped)
}

// 앞 단계가 그 끝에 넘긴 답
function handed(end, { records, entriesOf }) {
  const record = records.find((r) => r.node === end.node && roundNo(r.iteration) === end.iteration) || null
  return answerOf({ record, preview: end.preview, clipped: end.clipped }, () => entriesOf(end.node, end.iteration))
}

// 펼친 인스턴스의 몫 - 나눈 단계의 목록에서 그 번호의 항목 하나
function shareOf(answer, field, id) {
  const list = answer?.data?.[field]
  const item = Array.isArray(list) ? list[Number(id.slice(id.lastIndexOf('#') + 1))] : undefined
  if (item === undefined || item === null) return answer
  return isObj(item) ? { text: '', data: item, clipped: false } : { text: String(item), data: null, clipped: false }
}

/** 한 단계의 대화 - `{turns, waitsFor}`. `turns` 는 일어난 차례의 회차(`round`)와 주고받은 말(`talk`)이다.
 *  회차: `{iteration, given: [{from, answer}], sent, model, transport, state, startedAt, endedAt, seconds, work, answer, verdict, files, reason, approximate}`.
 *  `given` 은 이 회차에 새로 받은 것이다 - 앞 단계의 답(되돌린 단계의 답도), 앞 단계가 없으면 사람이 맡긴 일(`from` 이 null).
 *  아직 시작하지 않은 단계는 `waitsFor` 가 무엇을 기다리는지 이름으로 말한다. */
export function stepThread(row, { rows = [], structure = null, events = [], work = null, runDetail = null, query = '', agent = null, models = null } = {}) {
  const graph = runStructure(structure, events, runDetail)?.graph
  const nodes = graph?.nodes || []
  const edges = graph?.edges || []
  const { loops } = computeLayers(nodes, edges)
  const { rounds, ends, talks, records } = scan(row.id, events, runDetail)
  const { entriesOf } = work || sessionWork(events)
  const incoming = edges.filter((e) => e.to === row.home)
  const nodeOf = (id) => nodes.find((n) => n.id === id)
  const sourcesOf = (edge) => [edge.from, ...new Set(ends.map((e) => e.node).filter((id) => id !== edge.from && nodeOf(edge.from)?.is_template && copyOf(id) === edge.from))]

  const receivedBy = (round, before) => {
    const got = []
    for (const edge of incoming) {
      for (const id of sourcesOf(edge)) {
        const end = ends.findLast((e) => e.node === id && e.ok && e.index < round.index && e.index > (before?.index ?? -1))
        const answer = end && handed(end, { records, entriesOf })
        if (!answer) continue
        const from = rows.find((r) => r.id === id) || { id, title: stepTitle({ ...nodeOf(copyOf(id)), id }, nodeOf(copyOf(id))), node: nodeOf(copyOf(id)) }
        got.push({ from, answer: edge.spawn && row.id.includes('#') ? shareOf(answer, edge.spawn.from_field, row.id) : answer })
      }
    }
    const asked = row.asks ? row.asks[rounds.indexOf(round)] : before ? '' : query
    if (!got.length && text(asked)) got.push({ from: null, answer: { text: text(asked), data: null, clipped: false } })
    return got
  }

  const turns = rounds.map((round, i) => {
    const last = i === rounds.length - 1
    const state = last && (row.info.iteration == null || roundNo(row.info.iteration) === round.iteration) ? row.info.state : legacyToState(round.status) || 'done'
    const live = !isTerminalState(state)
    const entries = entriesOf(row.id, round.iteration)
    const answer = live ? null : answerOf(round, () => entries)
    const work = live ? entries : workOf(entries, answer ? 'x' : '')
    const given = receivedBy(round, rounds[i - 1])
    // 넘겨받은 답이 기록에 없으면 승인할 글(게이트의 미리보기)이라도 보인다 - 무엇을 승인하는지 모른 채 누르지 않게
    if (!given.length && state === 'waiting' && text(row.info.context_preview)) given.push({ from: null, answer: { text: text(row.info.context_preview), data: null, clipped: true } })
    const decided = row.kind === 'human' && !live ? HUMAN.exec(answer?.data?.decision ? [answer.data.decision, text(answer.data.comment)].filter(Boolean).join(': ') : answer?.text || '') : null
    return {
      kind: 'round', key: `round-${round.iteration}`, index: round.index, iteration: round.iteration,
      given, sent: text(round.record?.prompt_composed) ? round.record.prompt_composed : '',
      model: friendlyModelLabel(catalogEntry(models, agent || row.node.model), row.node.model?.submodel || agent?.engine?.submodel || ''), transport: round.transport,
      state, live, startedAt: row.times?.[i]?.startedAt ?? round.startedAt, endedAt: round.endedAt,
      seconds: row.times?.[i]?.seconds ?? (Number.isFinite(round.record?.seconds) ? round.record.seconds : round.startedAt != null && round.endedAt != null ? Math.max(0, (round.endedAt - round.startedAt) / 1000) : null),
      work, answer: decided ? null : answer, verdict: decided ? { approved: decided[1].toLowerCase() === 'approved', note: text(decided[2]) } : null,
      files: round.files, reason: last ? row.info.reason || round.reason : round.reason,
      approximate: !!round.record?.confidence && round.record.confidence !== 'exact',
    }
  })
  const flow = [...turns, ...talks.map((t) => ({ ...t, key: `talk-${t.index}` }))].sort((a, b) => a.index - b.index)
  const waitsFor = turns.length ? [] : [...new Set(incoming.filter((e) => !loops.has(edges.indexOf(e))).map((e) => e.from))]
    .filter((id) => rows.some((r) => r.home === id && !isTerminalState(r.info.state)))
    .map((id) => rows.find((r) => r.id === id)?.title || stepTitle(nodeOf(id) || { id }))
  return { turns: flow, waitsFor }
}

/** 도는 회차에서 지금 쓰고 있는 답 - 마지막 도구 · 생각 뒤의 글이다. 구조화된 답은 다 쓰일 때까지 글로 보이지 않는다(`writing`). */
export function answerSoFar(work) {
  const before = workOf(work, 'x')
  const body = textAfter(work, before)
  const structured = /^(?:```(?:json)?\s*)?(?:\{|\[\s*[{"])/i.test(body)
  return { work: before, text: structured ? '' : body, writing: structured }
}
