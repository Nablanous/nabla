// 노드 상태 접기 — 이벤트 v2(D108: node_state · node_output · approval_required · artifact)와
// 옛 이벤트(node_start · node_end · node_skipped · node_progress)를 **한 어휘**로 모은다.
//
// 상태 어휘는 백엔드 `team_runner.NODE_STATES` 그대로다. 옛 status 토큰(ok|failed|timeout|
// parse_error|stopped)은 동결 계약이라 이름을 안 바꾸고 여기서 상태로 **번역**만 한다.
import { extractUsageLimit } from './format.js'
import { advanceStream, streamKey } from './streamBlocks.js'

export const NODE_STATES = ['idle', 'queued', 'running', 'waiting', 'done', 'failed', 'stopped', 'skipped']
const TERMINAL = new Set(['done', 'failed', 'usage_limited', 'stopped', 'skipped'])
export const isTerminalState = (s) => TERMINAL.has(s)

function _tsMs(raw) {
  if (typeof raw !== 'string' || !raw) return null
  const ms = Date.parse(raw)
  return Number.isFinite(ms) ? ms : null
}

/** 진행 중 초기 스냅샷(`runDetail.status === 'running'`)의 노드 상태 `rec` 보다
 *  마지막 라이브 상태 이벤트 `evInfo` (`{ idx, ts, iteration, state }`) 가 더 최신인가.
 *  과거 로그가 앞부분부터 재재생될 때 `done` 스냅샷이 예전 `running` 이벤트로 되돌아가지 않게 막는다. */
export function eventBeatsLiveSnapshot(evInfo, rec, snapshotNext = null) {
  if (!evInfo) return false
  if (!rec) return true
  const hasNext = Number.isInteger(snapshotNext)
  if (hasNext) {
    // `snapshotNext` 는 서버가 `node_states` 스냅샷을 뜬 시점의 이벤트 커서다(runs_api.py).
    // 커서 앞(`idx < snapshotNext`) 이벤트는 이미 스냅샷에 접힌 과거 이력이므로,
    // `waiting` 의 `started_at` 보다 늦은 `node_start` 등이 재생돼도 스냅샷을 되돌리지 않는다.
    return evInfo.idx >= snapshotNext
  }
  const evMs = _tsMs(evInfo.ts)
  const snapMs = _tsMs(rec.ended_at || rec.started_at)
  if (evMs !== null && snapMs !== null) {
    if (evMs > snapMs) return true
    if (evMs < snapMs) return false
    if (Number.isFinite(evInfo.iteration) && Number.isFinite(rec.iteration)) {
      if (evInfo.iteration > rec.iteration) return true
      if (evInfo.iteration < rec.iteration) return false
    }
    if (isTerminalState(evInfo.state) && !isTerminalState(rec.state)) return true
    return false
  }
  if (Number.isFinite(evInfo.iteration) && Number.isFinite(rec.iteration)) {
    if (evInfo.iteration > rec.iteration) return true
    if (evInfo.iteration < rec.iteration) return false
  }
  if (isTerminalState(rec.state) && !isTerminalState(evInfo.state)) return false
  return true
}

// 옛 status(node_end.status · node_executions[].status · 옛 live.status) → 상태
export const legacyToState = (st) => ({
  running: 'running', done: 'done', ok: 'done',
  failed: 'failed', timeout: 'failed', parse_error: 'failed',
  usage_limited: 'usage_limited',
  skipped: 'skipped', stopped: 'stopped',
})[st] || null

// 상태 → 옛 live.status 어휘(graph.js 의 skipped 엣지 판정 등 옛 소비자용). queued·waiting·idle 은 옛 어휘에 없다.
export const stateToStatus = (state) => ({
  running: 'running', done: 'done', failed: 'failed', usage_limited: 'usage_limited', skipped: 'skipped', stopped: 'stopped',
})[state] || null

const NON_FAIL_INNER = new Set(['idle', 'queued', 'running', 'waiting', 'done', 'skipped'])

// 중첩 팀 내부 노드의 상태 — idle · queued · waiting · usage_limited 를 뭉개지 않고 보존한다.
export function innerNodeStatus(state, rec = null) {
  if (rec && (state === 'failed' || state === 'usage_limited') && (rec.reason === 'usage_limited' || extractUsageLimit(rec))) {
    return 'usage_limited'
  }
  return stateToStatus(state) || (state === 'idle' || state === 'queued' || state === 'waiting' ? state : null)
}

export function aggregateInnerStatus(innerMap, settled) {
  const vals = Object.values(innerMap || {})
  if (!vals.length) return undefined
  const failed = vals.find((v) => !NON_FAIL_INNER.has(v))
  if (failed) return failed
  if (vals.every((v) => v === 'idle')) return 'idle'
  if (vals.every((v) => v === 'idle' || v === 'queued')) return 'queued'
  if (vals.every((v) => v === 'skipped')) return 'skipped'
  if (vals.includes('waiting')) return 'waiting'
  if (vals.includes('running') || !settled) return 'running'
  return 'done'
}

// 스폰 템플릿(`worker`)과 인스턴스(`worker#1`, `worker#2`)를 한 스냅샷으로 접을 때의 우선순위.
// 대기/실행/예약이 최우선이며, 종료 단계에서는 실패·중지가 단순 완료에 가려지지 않는다.
const SNAPSHOT_RANK = { waiting: 6, running: 5, queued: 4, failed: 3, usage_limited: 3, stopped: 2, done: 1, skipped: 0.5, idle: 0 }

export function snapshotRecordForNode(nodeStates, nodeId, liveSnapshot = false) {
  if (!nodeStates || typeof nodeStates !== 'object') return null
  const direct = Object.hasOwn(nodeStates, nodeId) && typeof nodeStates[nodeId] === 'object' ? nodeStates[nodeId] : null
  const prefix = `${nodeId}#`
  const instances = []
  for (const [nid, rec] of Object.entries(nodeStates)) {
    if (nid.startsWith(prefix) && rec && typeof rec === 'object') instances.push(rec)
  }
  if (!instances.length) return direct
  const bestInst = instances.reduce((best, cur) => (
    (SNAPSHOT_RANK[cur?.state] ?? -1) > (SNAPSHOT_RANK[best?.state] ?? -1) ? cur : best
  ), instances[0])
  if (!direct || !direct.state || direct.state === 'idle' || direct.state === 'queued') {
    return (SNAPSHOT_RANK[bestInst?.state] ?? -1) >= (SNAPSHOT_RANK[direct?.state] ?? -1) ? bestInst : direct
  }
  if (liveSnapshot && (bestInst?.state === 'waiting' || bestInst?.state === 'running' || bestInst?.state === 'queued')) {
    return bestInst
  }
  return direct
}

/** 스냅샷(`nodeStates`)과 exact-node 이벤트 상태(`evRecords`, `evMeta`)를
 *  워커(`template#N`)별로 먼저 병합한 뒤 템플릿의 최종 상태를 고른다.
 *  워커 하나가 `done` 되어도 다른 워커가 `running`/`waiting` 이면 템플릿이 `done` 으로 덮이지 않는다. */
export function resolveNodeSnapshot(nodeStates, evRecords, evMeta, nodeId, liveSnapshot = false, snapshotNext = null) {
  const merged = Object.create(null)
  const prefix = `${nodeId}#`
  const keys = new Set()
  if (nodeStates && typeof nodeStates === 'object') {
    for (const k of Object.keys(nodeStates)) {
      if (k === nodeId || k.startsWith(prefix)) keys.add(k)
    }
  }
  if (evRecords && typeof evRecords === 'object') {
    for (const k of Object.keys(evRecords)) {
      if (k === nodeId || k.startsWith(prefix)) keys.add(k)
    }
  }
  for (const k of keys) {
    const snapRec = nodeStates && Object.hasOwn(nodeStates, k) && typeof nodeStates[k] === 'object' ? nodeStates[k] : null
    const evRec = evRecords && Object.hasOwn(evRecords, k) && typeof evRecords[k] === 'object' ? evRecords[k] : null
    const meta = evMeta && Object.hasOwn(evMeta, k) ? evMeta[k] : null
    if (snapRec && (!liveSnapshot || !eventBeatsLiveSnapshot(meta, snapRec, snapshotNext))) {
      merged[k] = { ...snapRec, _fromSnapshot: true, _key: k }
    } else if (evRec) {
      merged[k] = { ...evRec, _key: k }
    }
  }
  return snapshotRecordForNode(merged, nodeId, liveSnapshot)
}

/** 스냅샷에서 빠진 실패 상세(`usage_limit` 등)를 이벤트 · 실행 기록으로 보충해도 되는가 —
 *  스냅샷 자체가 실패/한도초과이고, 스냅샷에 회차가 있으면 같은 숫자 회차일 때만 허용한다. */
export function sameSnapshotIteration(rec, source, iterKey = 'iteration') {
  if (!rec || !source) return false
  if (Number.isFinite(rec.iteration)) {
    const srcIter = iterKey in source ? source[iterKey] : source.iteration
    return Number.isFinite(srcIter) && srcIter === rec.iteration
  }
  return true
}

export function canInheritEventUsageLimit(rec, source) {
  if (!rec?._fromSnapshot || !source) return false
  if (rec.state !== 'failed' && rec.state !== 'usage_limited') return false
  if (rec.reason && rec.reason !== 'usage_limited') return false
  return sameSnapshotIteration(rec, source, '_ul_iteration')
}

export function canInheritEventReason(rec, source) {
  if (!rec?._fromSnapshot || !source) return false
  if (rec.state !== 'failed' && rec.state !== 'usage_limited') return false
  return sameSnapshotIteration(rec, source, '_reason_iteration')
}

export const TAIL_CHARS = 80

// 이 블록에 귀속되는 이벤트인가 — 스폰 인스턴스(worker#2)·조직 블록 내부(blk.inner)까지 흡수.
// ExecutionView 의 live 집계와 같은 규약(#=인스턴스 절단, .=조직 prefix).
export const belongsTo = (name, nodeId) =>
  !!name && (name === nodeId || name.split('#')[0] === nodeId || name.split('.')[0] === nodeId)

// ── 배치 색인 ──────────────────────────────────────────────────────
// 노드 하나를 접는 일(foldNodeLive)은 이벤트 전체를 여러 번 훑는다. 진행판처럼 노드 **전부**를 접는 화면이 그것을 노드마다 부르면 배치가 올 때마다
// 노드 수 × 이벤트 수만큼 훑는다(스폰이 많은 긴 run 에서 화면이 멎는다). 색인은 이벤트 한 배치를 **한 번** 훑어 "이 노드에 귀속되는 이벤트의 자리" 를
// 노드별로 모아 두고, 노드를 접을 때는 그 자리만 본다. 귀속의 뜻은 belongsTo 그대로다 - 아래 ownerIds 가 그 역이다.
const NONE = Object.freeze([])
const head = (name, mark) => { const at = name.indexOf(mark); return at < 0 ? name : name.slice(0, at) }

/** `belongsTo(name, id)` 가 참이 되는 id 전부 — 이름 그대로 · `#` 앞(스폰 인스턴스의 템플릿) · `.` 앞(조직 블록). 이름을 여럿 주면 합친다. */
function ownerIds(...names) {
  const ids = []
  for (const name of names) {
    if (!name || typeof name !== 'string') continue
    for (const id of [name, head(name, '#'), head(name, '.')]) if (!ids.includes(id)) ids.push(id)
  }
  return ids
}

const filed = (map, key, value) => { const list = map.get(key); if (list) list.push(value); else map.set(key, [value]) }

// 한 화면의 여러 셈이 같은 배치를 접는다(진행판의 줄 · 스웜의 세션) - 마지막에 만든 색인을 그 배치에 걸어 두고 함께 쓴다
const INDEXED = new WeakMap()

/** 이벤트 한 배치(와 그 사후 기록)의 색인 — `foldNodeLive` · `recordedNodeOutputs` 의 넷째 인자로 준다. 같은 배치의 노드를 여럿 접을 때만 만든다
 *  (노드 하나만 접는 화면은 색인 없이 부르는 편이 싸다). 색인은 만든 그 `events` · `runDetail` 에만 맞는다 - 다른 것과 함께 주면 쓰지 않는다(sameBatch). */
export function indexRunEvents(events = [], runDetail = null) {
  const kept = INDEXED.get(events)
  if (kept && kept.runDetail === runDetail && kept.size === events.length) return kept
  const made = { size: events.length, ...indexOf(events, runDetail) }
  INDEXED.set(events, made)
  return made
}

function indexOf(events, runDetail) {
  const owned = new Map()       // 노드 id → 그 노드에 귀속되는 이벤트의 자리(오름차순 - 접기는 도착 순서를 따른다)
  const v2Outputs = new Set()   // node_output 을 낸 노드 - 그 노드의 옛 node_progress 는 같은 출력의 사본이다
  for (let idx = 0; idx < events.length; idx += 1) {
    const ev = events[idx]
    if (ev.event === 'node_output') v2Outputs.add(ev.node)
    for (const id of ownerIds(ev.node, ev.template)) filed(owned, id, idx)
  }
  const execs = new Map()       // 노드 id → 귀속되는 node_executions(기록 순서)
  for (const ex of runDetail?.node_executions || []) for (const id of ownerIds(ex.node)) filed(execs, id, ex)
  const artifacts = new Map()   // 노드 id → 귀속되는 사후 기록의 산출물
  for (const a of runDetail?.artifacts || []) for (const id of ownerIds(a.node)) filed(artifacts, id, a)
  return { events, runDetail, owned, v2Outputs, execs, artifacts, pending: pendingPermissions(events) }
}

// 색인이 이 호출의 배치 것일 때만 쓴다 - 낡은 색인으로 접으면 조용히 틀린 상태가 나온다
const sameBatch = (index, events, runDetail) => (index && index.events === events && index.runDetail === runDetail ? index : null)

const squash = (s) => String(s || '').replace(/\s+/g, ' ').trim()

// node_output(또는 옛 node_progress) 한 조각 → 타일 꼬리 한 줄. 도구 결과(`result`, D533)는 출력 전문이 아니라 첫 줄 하나다
export function outputTail(ev) {
  const kind = ev.kind || 'text'
  if (kind === 'tool') return `⚙ ${ev.tool || ''}`.trim()
  if (kind === 'write') return `✎ ${ev.target || ''}`.trim()
  if (kind === 'think') return '… thinking'
  if (kind === 'result' || kind === 'tool_output') {
    const first = String(ev.text || '').split('\n').map(squash).find(Boolean) || (kind === 'tool_output' ? '' : ev.ok === false ? 'failed' : 'done')
    if (!first) return ''
    return `↳ ${first.length > TAIL_CHARS ? `${first.slice(0, TAIL_CHARS - 1)}…` : first}`
  }
  const t = squash(ev.text)
  return t.length > TAIL_CHARS ? '…' + t.slice(-TAIL_CHARS) : t
}

// 출력 조각을 패널용 세그먼트로 — 이어지는 text/say 는 한 덩어리로 붙이고, pty 는 화면 꼬리라
// 최신 것으로 **바꿔치기**하며, tool/write/think 는 한 줄씩 남긴다.
const OUTPUT_STREAMS = new WeakMap()
export function pushOutput(segments, ev) {
  const kind = ev.kind || 'text'
  const last = segments[segments.length - 1]
  let state = OUTPUT_STREAMS.get(segments)
  if (!state) {
    state = { blocks: new Map(), segments: new Map() }
    OUTPUT_STREAMS.set(segments, state)
  }
  if (kind === 'result') {
    const final = { ...ev, kind: 'tool_output', text_mode: 'replace', block_done: true }
    const key = streamKey(final)
    const segment = key && state.segments.get(key)
    if (segment) {
      if (!ev.text) final.text = state.blocks.get(key)?.text || ''
      advanceStream(state.blocks, final)
      segment.kind = 'result'
      segment.text = outputTail({ ...ev, text: final.text })
      return
    }
  }
  const update = advanceStream(state.blocks, ev)
  if (update) {
    let segment = state.segments.get(update.key)
    if (!segment) {
      if (!update.text) return
      segment = { kind: kind === 'say' ? 'text' : kind, iteration: ev.iteration, text: '', stream_key: update.key }
      segments.push(segment)
      state.segments.set(update.key, segment)
    }
    segment.text = ['text', 'say'].includes(kind) ? update.text : outputTail({ ...ev, text: update.text })
    return
  }
  if (kind === 'text' || kind === 'say') {
    if (last && last.kind === 'text' && !last.stream_key && last.iteration === ev.iteration) { last.text += ev.text || ''; return }
    segments.push({ kind: 'text', iteration: ev.iteration, text: ev.text || '' })
  } else if (kind === 'pty') {
    if (last && last.kind === 'pty') { last.text = ev.text || ''; return }
    segments.push({ kind: 'pty', iteration: ev.iteration, text: ev.text || '' })
  } else {
    segments.push({ kind, iteration: ev.iteration, text: outputTail(ev), tool: ev.tool, target: ev.target })
  }
}

// 실행 중 편집한 팀은 실행 스냅샷을 대신하지 않는다. 재부착도 같은 선택 규약을 쓴다.
export function runStructure(structure, events = [], runDetail = null) {
  return runDetail?.structure || [...events].reverse().find((e) => e.event === 'run_start')?.structure || structure
}

// 출력 스트림이 없는 어댑터도 node_end 미리보기와 최종 기록으로 답을 볼 수 있다.
// 미리보기는 전문처럼 표시하지 않고, 사후 기록이 오면 같은 회차의 전문으로 대체한다.
export function recordedNodeOutputs(events = [], runDetail = null, nodeId, index = null) {
  const ix = sameBatch(index, events, runDetail)
  const candidates = new Map()
  const keyOf = (node, iteration) => `${node}:${iteration || 1}`
  // 색인이 있으면 이 노드에 귀속되는 이벤트만 본다. 귀속은 template 으로도 서므로 아래의 node 판정은 그대로 둔다
  const mine = ix ? (ix.owned.get(nodeId) || NONE).map((idx) => events[idx]) : events
  for (const ev of mine) {
    if (ev.event !== 'node_end' || !belongsTo(ev.node, nodeId) || !ev.output_preview) continue
    candidates.set(keyOf(ev.node, ev.iteration), { node: ev.node, iteration: ev.iteration || 1,
      text: String(ev.output_preview), source: 'preview', truncated: !!ev.output_truncated })
  }
  for (const ex of ix ? (ix.execs.get(nodeId) || NONE) : (runDetail?.node_executions || [])) {
    if (!belongsTo(ex.node, nodeId)) continue
    const text = typeof ex.output_raw === 'string' && ex.output_raw
      ? ex.output_raw : ex.output_parsed != null ? JSON.stringify(ex.output_parsed, null, 2) : ''
    if (text) candidates.set(keyOf(ex.node, ex.iteration), { node: ex.node, iteration: ex.iteration || 1,
      text, source: 'record', truncated: false })
  }
  const v2Nodes = ix ? ix.v2Outputs : new Set(events.filter((e) => e.event === 'node_output').map((e) => e.node))
  const streamed = new Map()
  for (const ev of mine) {
    if (ev.event !== 'node_output' && (ev.event !== 'node_progress' || v2Nodes.has(ev.node))) continue
    if (!belongsTo(ev.node, nodeId) || !['text', 'say', 'pty'].includes(ev.kind || 'text')) continue
    const key = keyOf(ev.node, ev.iteration)
    const segments = streamed.get(key) || []
    pushOutput(segments, ev)
    streamed.set(key, segments)
  }
  return [...candidates.entries()].filter(([key, item]) => {
    const received = (streamed.get(key) || []).map((segment) => segment.text).join('').trim()
    return item.source === 'preview' ? !received : received !== item.text.trim()
  }).map(([key, item]) => ({ ...item, key, kind: 'text', recorded: true }))
}

export function nodeOutputHint(info, live = false) {
  if (live && info.state === 'running' && info.awaitingOutput) return 'Running · waiting for first output'
  if (live && info.state === 'waiting') return 'Waiting for your review'
  if (live && (info.state === 'idle' || info.state === 'queued')) return 'Waiting for this node to start'
  if (!info.outputs.length) return isTerminalState(info.state) ? 'No output was recorded for this node' : 'No output recorded yet'
  return null
}

/** 노드 하나의 라이브 상태 — 이벤트 + 사후 기록(run.json schema 2 의 node_states)을 접는다.
 *  `index`(indexRunEvents)를 주면 이벤트 전체 대신 이 노드에 귀속되는 것만 훑는다 - 결과는 같다(tests/node/progress-rows.test.mjs 가 잰다). */
export function foldNodeLive(events = [], runDetail = null, nodeId, index = null) {
  const ix = sameBatch(index, events, runDetail)
  const out = {
    state: 'idle', reason: null, since: null, until: null, agent_id: null, iteration: null,
    tail: '', prompt: null, context_preview: null, artifacts: [], outputs: [], permission: null,
    // 게이트 인계의 전문 크기와 그 대기의 회차(V2-F-1) — 미리보기가 잘렸는지 알리고 전문 파일을 고르는 열쇠다.
    // `context_path` 는 버린다(서버의 절대 경로 — 화면은 라우트로만 읽는다).
    context_chars: null, gate_iteration: null,
    // 그 대기 질문의 id(D575) - 결정이 본문에 실어 서버가 지나간 질문의 답을 거절하게 한다. 옛 run 의 사건에는 없다
    ask_id: null,
    lastEvent: null,
    // PTY 노드의 답 확신도(S9) — exact 는 세션 저장소에서 읽은 것, high|low|none 은 화면 스크랩의 근사
    confidence: null,
    // 실제로 돈 전송로(S10) — node_start 이벤트·사후 기록의 것. 시작 전에는 null 이라 화면이 유효 전송로(계획)를 쓴다
    transport: null,
    usage_limit: null,
  }
  const sawV2ByNode = new Set()
  const evRecords = Object.create(null)
  const evMeta = Object.create(null)
  const ensureEvRec = (key) => (evRecords[key] = evRecords[key] || {})
  const noteStateEv = (key, idx, ev, state) => {
    evMeta[key] = {
      idx,
      ts: ev.ts || null,
      iteration: Number.isFinite(ev.iteration) ? ev.iteration : null,
      state,
    }
  }
  // 출력 중복 방지(검토 3): 서버가 한동안 node_output 을 옛 node_progress 로도 복제해 보냈다.
  // 같은 노드의 node_output이 있으면 그 노드의 node_progress만 버린다. 혼합 형식도 다른 노드의 출력을 잃지 않는다.
  const v2OutputNodes = ix ? ix.v2Outputs : new Set(events.filter((e) => e.event === 'node_output').map((e) => e.node))
  // 색인이 있으면 이 노드의 자리만 돈다. `idx` 는 어느 쪽이든 이벤트 전체에서의 자리다 - 스냅샷 커서(`runDetail.next`)와 견주는 값이라 바뀌면 안 된다
  const mine = ix ? (ix.owned.get(nodeId) || NONE) : null
  const visits = mine ? mine.length : events.length
  for (let at = 0; at < visits; at += 1) {
    const idx = mine ? mine[at] : at
    const ev = events[idx]
    const n = ev.node
    if (!mine && !belongsTo(n, nodeId) && !belongsTo(ev.template, nodeId)) continue
    const top = n === nodeId || (n || '').split('#')[0] === nodeId
    switch (ev.event) {
      case 'node_state':
        if (!top) break
        sawV2ByNode.add(n)
        {
          const er = ensureEvRec(n)
          const prevIter = Number.isFinite(er.iteration) ? er.iteration : null
          const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
          const newIter = evIter !== null && prevIter !== null && evIter !== prevIter
          er.state = ev.state || er.state
          er.reason = ev.reason ?? null
          er._reason_iteration = evIter
          if (ev.agent_id) { er.agent_id = ev.agent_id; out.agent_id = ev.agent_id }
          if (ev.iteration != null) { er.iteration = ev.iteration; out.iteration = ev.iteration }
          if (
            ev.state === 'running' || ev.state === 'queued' || ev.state === 'idle'
            || newIter
            || (isTerminalState(ev.state) && ev.reason !== 'usage_limited' && !ev.usage_limit)
          ) {
            er.usage_limit = null
            er._ul_iteration = null
          }
          if (ev.state === 'running') { er.started_at = ev.ts || null; er.ended_at = null }
          else if (isTerminalState(ev.state)) er.ended_at = ev.ts || null
          if (ev.reason === 'usage_limited' || ev.usage_limit) {
            er.usage_limit = extractUsageLimit(ev) || er.usage_limit
            er._ul_iteration = evIter
          }
          noteStateEv(n, idx, ev, er.state)
        }
        break
      case 'node_start':
        if (top) {
          const er = ensureEvRec(n)
          if (!sawV2ByNode.has(n)) {
            er.state = 'running'
            er.started_at = ev.ts || null
            er.ended_at = null
            er.usage_limit = null
            er._ul_iteration = null
            er.reason = null
            er._reason_iteration = null
          }
          if (ev.agent_id) er.agent_id = ev.agent_id
          if (ev.iteration != null) er.iteration = ev.iteration
          noteStateEv(n, idx, ev, sawV2ByNode.has(n) ? er.state : 'running')
        }
        if (ev.agent_id) out.agent_id = ev.agent_id
        if (ev.iteration != null) out.iteration = ev.iteration
        if (top && ev.transport) out.transport = ev.transport
        break
      case 'node_end': {
        const evUl = extractUsageLimit(ev)
        if (top) {
          const er = ensureEvRec(n)
          const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
          const nextState = legacyToState(ev.status) || 'done'
          er.state = nextState
          er.ended_at = ev.ts || null
          if (ev.iteration != null) er.iteration = ev.iteration
          if (evUl) {
            er.usage_limit = evUl
            er._ul_iteration = evIter
            er.reason = 'usage_limited'
            er._reason_iteration = evIter
          } else {
            const keepSameIterUl = sawV2ByNode.has(n)
              && ev.status === 'failed'
              && !ev.error
              && evIter !== null
              && er._ul_iteration === evIter
              && Boolean(er.usage_limit)
            if (!keepSameIterUl) {
              er.usage_limit = null
              er._ul_iteration = null
              if (er.reason === 'usage_limited') {
                er.reason = null
                er._reason_iteration = null
              }
            }
            if (ev.error && (!er.reason || er._reason_iteration !== evIter)) {
              er.reason = ev.error
              er._reason_iteration = evIter
            }
          }
          noteStateEv(n, idx, ev, er.state)
        } else {
          if (ev.error) out.reason = out.reason || ev.error
          if (evUl) out.usage_limit = evUl
        }
        if (ev.confidence) out.confidence = ev.confidence
        break
      }
      case 'node_skipped':
        if (top) {
          const er = ensureEvRec(n)
          const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
          er.state = 'skipped'
          er.ended_at = ev.ts || null
          er.reason = ev.reason || null
          er._reason_iteration = evIter
          er.usage_limit = null
          er._ul_iteration = null
          if (ev.iteration != null) er.iteration = ev.iteration
          noteStateEv(n, idx, ev, 'skipped')
        }
        break
      case 'approval_required':
        if (top) {
          out.prompt = ev.prompt || null; out.context_preview = ev.context_preview || null
          out.context_chars = Number.isFinite(ev.context_chars) ? ev.context_chars : null
          out.gate_iteration = ev.iteration ?? null
          out.ask_id = ev.ask_id || null
          const er = ensureEvRec(n)
          if (!sawV2ByNode.has(n)) er.state = 'waiting'
          noteStateEv(n, idx, ev, sawV2ByNode.has(n) ? er.state : 'waiting')
        }
        break
      case 'permission_required':
        out.permission = ev.approval || null
        break
      case 'permission_resolved':
        if (out.permission?.id === ev.approval?.id) out.permission = null
        break
      case 'node_output':
      case 'node_progress':
        if (ev.event === 'node_progress' && v2OutputNodes.has(ev.node)) break
        pushOutput(out.outputs, ev)
        out.tail = outputTail(ev)
        break
      case 'artifact':
        out.artifacts.push({ node: ev.node, path: ev.path, kind: ev.kind, iteration: ev.iteration })
        break
      default:
        break
    }
    out.lastEvent = ev
  }
  // 사후 기록이 있으면 그것이 정본 — 상태·타임스탬프.
  // 진행 중 응답(`status === 'running'`)의 `node_states` 는 워커(`template#N`)별로 최신 이벤트를 먼저 반영한 뒤 집계한다.
  const liveSnapshot = !runDetail || runDetail.status === 'running'
  const snapshotNext = Number.isInteger(runDetail?.next) ? runDetail.next : null
  const rec = resolveNodeSnapshot(runDetail?.node_states, evRecords, evMeta, nodeId, liveSnapshot, snapshotNext)
  const execs = ix ? (ix.execs.get(nodeId) || NONE) : (runDetail?.node_executions || []).filter((e) => belongsTo(e.node, nodeId))
  if (rec) {
    const activeState = rec.state === 'running' || rec.state === 'idle' || rec.state === 'queued'
    const sameEv = rec._key ? evRecords[rec._key] : null
    out.state = rec.state || out.state
    out.reason = rec.reason ?? (canInheritEventReason(rec, sameEv) ? (sameEv?.reason ?? out.reason) : null)
    out.agent_id = rec.agent_id ?? out.agent_id
    out.iteration = rec.iteration ?? out.iteration
    out.since = rec.started_at || out.since
    out.until = rec.ended_at ?? (rec._fromSnapshot ? out.until : null)
    out.usage_limit = activeState ? null : (extractUsageLimit(rec) || (canInheritEventUsageLimit(rec, sameEv) ? extractUsageLimit(sameEv) : null) || null)
  } else if (!events.length && execs.length) {
    out.state = legacyToState(execs[execs.length - 1].status) || 'done'
  }
  // 사후 기록의 confidence 가 있으면 그것 — 이벤트 없이 열린 run 도 같은 칩을 그린다
  if (execs.length && execs[execs.length - 1].confidence) out.confidence = execs[execs.length - 1].confidence
  if (execs.length && execs[execs.length - 1].transport) out.transport = execs[execs.length - 1].transport
  if (execs.length && !liveSnapshot && !rec?._fromSnapshot) {
    const lastEx = execs[execs.length - 1]
    out.state = legacyToState(lastEx.status) || 'done'
    const exUl = extractUsageLimit(lastEx)
    out.usage_limit = exUl || null
    if (exUl) out.reason = out.reason || 'usage_limited'
    else if (out.reason === 'usage_limited') out.reason = null
  } else if (execs.length && (!rec || rec.state === 'failed' || rec.state === 'usage_limited')) {
    const targetExecs = rec?._key ? execs.filter((e) => e.node === rec._key) : execs
    const matched = rec?._fromSnapshot ? targetExecs.filter((e) => sameSnapshotIteration(rec, e)) : targetExecs
    const lastEx = matched[matched.length - 1]
    const recUl = rec ? extractUsageLimit(rec) : null
    const recIsUl = Boolean(rec?._fromSnapshot && (recUl || rec.state === 'usage_limited' || rec.reason === 'usage_limited'))
    const exUl = lastEx && (!rec?._fromSnapshot || canInheritEventUsageLimit(rec, lastEx)) ? extractUsageLimit(lastEx) : null
    if (recIsUl) {
      out.usage_limit = recUl || exUl || out.usage_limit || null
      out.reason = rec.reason || 'usage_limited'
    } else if (exUl) {
      out.usage_limit = exUl
      out.reason = out.reason || 'usage_limited'
    } else if (lastEx) {
      out.usage_limit = null
      if (out.reason === 'usage_limited') out.reason = rec?.reason ?? null
    }
  }
  for (const result of recordedNodeOutputs(events, runDetail, nodeId, ix)) {
    out.outputs.push(result)
    out.tail = outputTail(result)
  }
  out.awaitingOutput = !out.outputs.some((segment) => (segment.iteration || 1) === (out.iteration || 1) && segment.text?.trim())
  for (const a of ix ? (ix.artifacts.get(nodeId) || NONE) : (runDetail?.artifacts || [])) {
    if (belongsTo(a.node, nodeId) && !out.artifacts.some((x) => x.path === a.path)) out.artifacts.push(a)
  }
  out.permission = (ix ? ix.pending : pendingPermissions(events)).find((approval) => belongsTo(approval.node, nodeId)) || null
  return out
}

// 실행 전체에서 사람을 기다리는 노드들 — {node, prompt, context_preview, context_chars, iteration, ask_id}
export function waitingNodes(events = []) {
  const m = new Map()
  for (const ev of events) {
    if (ev.event === 'approval_required' && ev.node) {
      m.set(ev.node, { node: ev.node, prompt: ev.prompt || '', context_preview: ev.context_preview || '',
        context_chars: Number.isFinite(ev.context_chars) ? ev.context_chars : null, iteration: ev.iteration ?? null,
        ask_id: ev.ask_id || null })
    } else if (ev.event === 'permission_required' && ev.node) {
      m.delete(ev.node)
    } else if (ev.event === 'permission_resolved' && ev.node) {
      m.delete(ev.node)
    } else if (ev.event === 'node_state' && ev.node) {
      if (ev.state === 'waiting' && ev.reason !== 'awaiting_permission') {
        if (!m.has(ev.node)) m.set(ev.node, { node: ev.node, prompt: '', context_preview: '', context_chars: null, iteration: null, ask_id: null })
      }
      else if (isTerminalState(ev.state) || ev.state === 'running') m.delete(ev.node)
    } else if ((ev.event === 'node_end' || ev.event === 'node_skipped') && ev.node) m.delete(ev.node)
  }
  const permissions = pendingPermissions(events)
  return [...Array.from(m.values()).filter((item) => !permissions.some((approval) => approval.node === item.node)),
    ...permissions.map((approval) => ({ node: approval.node, approval }))]
}

export function pendingPermissions(events = []) {
  const pending = new Map()
  for (const event of events) {
    if (event.event === 'permission_required' && event.approval?.id) pending.set(event.approval.id, event.approval)
    if (event.event === 'permission_resolved') pending.delete(event.approval?.id)
    if (event.event === 'node_end' || event.event === 'node_skipped') {
      for (const [id, approval] of pending) if (approval.node === event.node) pending.delete(id)
    }
  }
  return [...pending.values()]
}

// 진행 중인 run 상세(`Runs.jsx`)의 현재 사용량 한도 — 초기 스냅샷(`sel`)을 라이브 이벤트로 최신화해,
// 429 뒤 노드가 재실행·회복되면 이전 한도 배너가 실행 종료까지 남지 않게 한다.
export function liveRunUsageLimit(runDetail, events = [], fallbackEmail = null) {
  if (!runDetail || typeof runDetail !== 'object') return null
  if (runDetail.status !== 'running') return extractUsageLimit(runDetail, fallbackEmail)
  if (runDetail.usage_limit && typeof runDetail.usage_limit === 'object') {
    return extractUsageLimit(runDetail, fallbackEmail)
  }
  const evRecords = Object.create(null)
  const lastEv = Object.create(null)
  const sawV2 = new Set()
  const ensure = (nid) => (evRecords[nid] ||= {
    state: null, reason: null, _reason_iteration: null,
    iteration: null, usage_limit: null, _ul_iteration: null,
  })
  const note = (nid, idx, ev, state) => {
    lastEv[nid] = {
      idx, ts: ev.ts || null,
      iteration: Number.isFinite(ev.iteration) ? ev.iteration : null,
      state,
    }
  }
  for (let idx = 0; idx < events.length; idx++) {
    const ev = events[idx]
    const n = ev?.node
    if (!n) continue
    if (ev.event === 'node_state') {
      sawV2.add(n)
      const er = ensure(n)
      const prevIter = Number.isFinite(er.iteration) ? er.iteration : null
      const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
      const newIter = evIter !== null && prevIter !== null && evIter !== prevIter
      er.state = ev.state || er.state
      er.reason = ev.reason ?? null
      er._reason_iteration = evIter
      if (ev.iteration != null) er.iteration = ev.iteration
      if (
        ev.state === 'running' || ev.state === 'queued' || ev.state === 'idle'
        || newIter
        || (isTerminalState(ev.state) && ev.reason !== 'usage_limited' && !ev.usage_limit)
      ) {
        er.usage_limit = null
        er._ul_iteration = null
      }
      if (ev.reason === 'usage_limited' || ev.usage_limit) {
        er.usage_limit = extractUsageLimit(ev) || er.usage_limit
        er._ul_iteration = evIter
      }
      note(n, idx, ev, er.state)
    } else if (ev.event === 'node_start') {
      const er = ensure(n)
      if (!sawV2.has(n)) {
        er.state = 'running'
        er.reason = null; er._reason_iteration = null
        er.usage_limit = null; er._ul_iteration = null
      }
      if (ev.iteration != null) er.iteration = ev.iteration
      note(n, idx, ev, sawV2.has(n) ? er.state : 'running')
    } else if (ev.event === 'node_end') {
      const er = ensure(n)
      const evUl = extractUsageLimit(ev)
      const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
      const nextState = legacyToState(ev.status) || 'done'
      er.state = nextState
      if (ev.iteration != null) er.iteration = ev.iteration
      if (evUl) {
        er.usage_limit = evUl; er._ul_iteration = evIter
        er.reason = 'usage_limited'; er._reason_iteration = evIter
      } else {
        const keepSameIterUl = sawV2.has(n) && ev.status === 'failed' && !ev.error && evIter !== null && er._ul_iteration === evIter && Boolean(er.usage_limit)
        if (!keepSameIterUl) {
          er.usage_limit = null; er._ul_iteration = null
          if (er.reason === 'usage_limited') { er.reason = null; er._reason_iteration = null }
        }
      }
      note(n, idx, ev, er.state)
    } else if (ev.event === 'node_skipped') {
      const er = ensure(n)
      const evIter = Number.isFinite(ev.iteration) ? ev.iteration : null
      er.state = 'skipped'
      er.reason = ev.reason || null; er._reason_iteration = evIter
      er.usage_limit = null; er._ul_iteration = null
      if (ev.iteration != null) er.iteration = ev.iteration
      note(n, idx, ev, 'skipped')
    }
  }
  const snapshotNext = Number.isInteger(runDetail.next) ? runDetail.next : null
  const nodeIds = new Set([
    ...Object.keys(runDetail.node_states || {}),
    ...Object.keys(evRecords),
  ])
  // 도는 스웜의 세션(`<일꾼>#<조각>`)이 걸린 한도는 스웜이 다른 계정으로 넘긴다(D765) - run 의 한도로 읽지 않는다. 어느 계정이 쉬는지는 스웜 지도가 말한다
  const swarming = events.some((ev) => ev?.event === 'swarm')
  for (const nid of nodeIds) {
    if (swarming && nid.includes('#')) continue
    const snapRec = runDetail.node_states?.[nid] && typeof runDetail.node_states[nid] === 'object'
      ? runDetail.node_states[nid]
      : null
    const evRec = evRecords[nid] || null
    const useEv = Boolean(evRec && (!snapRec || eventBeatsLiveSnapshot(lastEv[nid], snapRec, snapshotNext)))
    const rec = useEv ? evRec : snapRec
    if (!rec || rec.state === 'running' || rec.state === 'queued' || rec.state === 'idle') continue
    const ul = extractUsageLimit(rec, fallbackEmail)
      || (!useEv && canInheritEventUsageLimit({ ...snapRec, _fromSnapshot: true }, evRec)
        ? extractUsageLimit(evRec, fallbackEmail)
        : null)
    if (ul) return ul
  }
  return null
}
