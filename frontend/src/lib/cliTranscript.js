// 에이전트의 CLI 가 터미널에 그리는 꼴로 Chat 의 한 턴의 작업을 그린다(D533, 설계 chat-cli-parity §2 · §7 — 자리는 D639 이 바꿨다).
// 순수 ESM 이다 — React · 시계 · 네트워크 없음. tests/surface/test_cli_transcript_logic.py 가 node 로 불러 잰다.
//
// 두 단계다. ① transcriptOf — 한 노드 턴의 node_output 을 꼴과 무관한 기록 항목(글 · 생각 · 도구+결과 · 상태)으로 접는다.
// ② cliRows — 기록을 꼴 표(STYLES)로 화면 줄로 바꾼다. CLI 마다 다른 것(머리표 · 동사 · 결과 줄 · 묶음)은 전부
// 그 표의 값이고 꼴 이름으로 가르는 코드가 없다. 표의 꼴은 2026-10-30 에 이 PC 의 CLI 를 ConPTY 로 띄워 잰 것이다(설계 §2).
// 그 줄은 Chat 턴의 접힌 작업 덩이를 펼친 칸에만 선다(D639) — 접힌 줄의 글(지금 하는 일 · `Worked for 12s`)은 chatStatus 의 workLine 이 정하고,
// 최종 답은 답 칸이 그린다. 팀의 노드 패널은 같은 기록을 ①' 로 받는다 — 회차마다 접고(transcriptRounds) 도구 호출 하나를 펼친 칸으로 푼다(callDetail).
import { elapsedText, toolCategory, toolText } from './chatStatus.js'
import { clipText, feedLine, lineText, newLine, printable, scrubTerminal } from './terminalText.js'

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const str = (v) => (typeof v === 'string' ? v : v == null ? '' : String(v))
const squash = (v) => str(v).replace(/\s+/g, ' ').trim()
// 자르기는 글자 묶음 경계에서(terminalText 의 clipText) — 대리 문자 짝 · ZWJ 이모지 열을 가르지 않는다(교차 검토 3차)
const clip = (s, max) => clipText(s, max)
const count = (v) => (Number.isInteger(v) && v >= 0 ? v : null)
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`
const fill = (template, values) => str(template).replace(/\{(\w+)\}/g, (_, k) => str(values[k]))

/* ── 글 씻기(D639, 교차 검토 2 · 3차) ─────────────────────────────────── */

// 씻기 자체는 lib/terminalText.js 한 곳이다(제어 열을 상태 기계로 읽는다). 이 파일은 원천 칸(도구 이름 · 대상 · 설명 · 결과 글 · 생각 글 · 알림 글 ·
// 답 글)을 기록 항목을 마칠 때(finish) 한 번 씻고, 그 뒤에 꼴을 짓고, 마지막에 자른다 — 씻기 앞에 자르는 곳이 없다.
// 보이는 글자가 없다 — 공백 · 서식 문자(Cf, ZWJ 포함) · 이음 표지(M, 이체 선택자 포함) · 한글 채움 문자 · 빈 점자 칸뿐
const BLANK = /^[\s\p{Cf}\p{M}\u115f\u1160\u3164\uffa0\u2800]*$/u

// 한 줄 — 씻고 공백을 편다. 보이는 글자가 없으면 ''
function cleanLine(text) {
  const line = printable(text).replace(/\s+/g, ' ').trim()
  return BLANK.test(line) ? '' : line
}

const ARG_MAX = 160       // 머리 줄 인자(경로 · 명령 · 패턴)
const LINE_MAX = 200      // 결과 한 줄
const NAMES_MAX = 3       // 묶음 머리에 이름을 늘어놓는 수(Antigravity 의 `Explored 2 files (a, b)`)
// 생각은 전문이다 — 어댑터가 생각 블록 전부를 싣고(D588, 8,000자 상한) 펼친 칸이 그것을 그대로 보인다(D639 이 옛 200자 발췌를 걷었다)

/* ── ① 사건 → 기록 ─────────────────────────────────────────────── */

// 사건의 시각(ms) — 서버의 `ts` 가 먼저, 없으면 화면이 받은 때(`_t`)
function timeOf(ev) {
  const t = Date.parse(ev.ts)
  if (Number.isFinite(t)) return t
  return Number.isFinite(ev._t) ? ev._t : null
}

// MCP 도구 이름 — Claude 꼴 `mcp__서버__도구` 와 Codex 꼴 `서버.도구`
const MCP_NAME = [/^mcp__(.+?)__(.+)$/, /^([A-Za-z0-9_-]+)\.([A-Za-z0-9_.-]+)$/]

// id 있는 호출은 결과가 올 때까지 open 에 있다(접힌 줄이 결과를 기다리는 호출을 기록 전체를 훑지 않고 찾는다)
function newCall(f, id, at) {
  const call = { kind: 'tool', call: id, tool: '', target: '', raw: '', input: '', desc: '', added: null, removed: null, write: false, result: null, start: at }
  f.entries.push(call)
  if (id) {
    f.calls.set(id, call)
    f.open.add(call)
  }
  return call
}

// 같은 호출의 조각이 여러 번 온다(Codex 의 파일 바꿈 · ACP 의 늦은 대상) — 뒤에 온 칸이 이기고, 빈 칸은 앞의 값을 지우지 않는다
function mergeCall(call, ev, write) {
  for (const k of ['tool', 'target', 'desc', 'agent']) {
    const v = squash(ev[k])
    if (v) call[k] = v
  }
  // 줄로 그리는 대상은 공백을 편 것이고, 노드 패널의 펼친 칸은 기록된 원문을 보인다(따옴표 안의 공백 · 줄바꿈이 명령의 뜻이다)
  if (str(ev.target).trim()) call.raw = str(ev.target)
  if (str(ev.task).trim()) call.task = str(ev.task).trim()               // 하위 에이전트에게 맡긴 글의 전문
  // API 에이전트(openai_compat)는 대상 칸 없이 `text` 에 "도구 이름 + 가린 인자(160자)" 를 싣는다 — 호출 조각의 글이지 결과가 아니다
  if ((ev.kind === 'tool' || ev.kind === 'write') && str(ev.text).trim()) call.input = str(ev.text)
  for (const k of ['added', 'removed']) {
    if (count(ev[k]) != null) call[k] = count(ev[k])
  }
  call.write = call.write || write
  if (['pending', 'running'].includes(ev.tool_status)) call.status = ev.tool_status
}

function mergeResult(prev, ev) {
  return {
    ok: typeof ev.ok === 'boolean' ? ev.ok : prev?.ok ?? null,
    text: ev.text != null ? str(ev.text) : prev?.text ?? '',
    lines: count(ev.lines) ?? prev?.lines ?? null,
    exitCode: Number.isInteger(ev.exit_code) ? ev.exit_code : prev?.exitCode ?? null,
  }
}

// call_id 가 없는 결과는 아직 결과가 없는 가장 최근 호출의 것이다
const openCall = (entries) => entries.findLast((e) => e.kind === 'tool' && !e.result)

function fold(f, ev, before, at) {
  const { entries, calls } = f
  const kind = str(ev.kind) || 'text'
  const last = entries[entries.length - 1]
  const id = str(ev.call_id)
  // Native providers send deltas or repeated snapshots for one exposed block.
  // Scope by node/round as well as the provider id; old unkeyed records keep their folding rules.
  if (str(ev.block_id) && ['append', 'replace'].includes(ev.text_mode) && ['think', 'text', 'say'].includes(kind)) {
    const key = JSON.stringify([str(ev.node), roundOf(ev), str(ev.block_id), kind === 'think' ? 'think' : 'text'])
    let block = f.blocks.get(key)
    if (block?.blockDone && !ev.block_done) return null
    const text = str(ev.text)
    if (!block) {
      if (!text) return null
      block = { kind: kind === 'think' ? 'think' : 'text', text: '', start: at ?? before, end: at }
      entries.push(block)
      f.blocks.set(key, block)
    }
    block.text = ev.text_mode === 'replace' ? text : block.text + text
    block.end = at ?? block.end
    block.blockDone = ev.block_done === true
    return block
  }
  if (kind === 'text' || kind === 'say') {
    const text = str(ev.text)
    if (!text) return null
    if (last?.kind === 'text' && !Object.hasOwn(last, 'blockDone')) {
      last.text += text
      return last
    }
    entries.push({ kind: 'text', text })
  } else if (kind === 'think') {
    // 생각 블록의 줄바꿈은 지킨다(펼친 칸이 전문을 그 꼴 그대로 보인다) — 잇달아 온 블록은 빈 줄로 잇는다
    const text = str(ev.text).replace(/\r/g, '').trim()
    if (last?.kind === 'think' && !Object.hasOwn(last, 'blockDone')) {
      last.text = [last.text, text].filter(Boolean).join('\n\n')
      last.end = at ?? last.end
      return last
    }
    entries.push({ kind: 'think', text, start: before, end: at })
  } else if (kind === 'tool' || kind === 'write') {
    const call = (id && calls.get(id)) || newCall(f, id, at)
    mergeCall(call, ev, kind === 'write')
    return call
  } else if (kind === 'tool_output') {
    const call = (id && calls.get(id)) || (!id && openCall(entries)) || newCall(f, id, at)
    if (call.result) return null
    mergeCall(call, ev, false)
    call.preview = mergeResult(call.preview, { ...ev,
      text: ev.text_mode === 'append' ? str(call.preview?.text) + str(ev.text) : ev.text })
    return call
  } else if (kind === 'result') {
    let call = id ? calls.get(id) : openCall(entries)
    if (!call) {
      call = newCall(f, id, at)
      mergeCall(call, ev, false)
    }
    call.result = mergeResult(call.result, ev)
    call.end = at
    f.open.delete(call)
    return call
  } else if (kind === 'status') {
    const text = squash(ev.text)
    if (!text) return null
    entries.push({ kind: 'status', text })
  } else return null
  return entries[entries.length - 1]
}

// 항목을 마친다 — 원천 칸을 여기서 한 번 씻는다(교차 검토 3차: 씻기 → 꼴 → 자르기). 조각이 이어 붙은 뒤라 조각 사이에 걸친 제어 열도 통째로 버린다.
// 씻은 뒤 보이는 글자가 없는 알림 · 글은 항목이 아니다(null). 노드 패널이 보이는 기록된 명령(`raw`) · API 에이전트의 인자 글(`input`)은 원문 그대로 둔다(callDetail)
function finish(entry) {
  if (entry.kind === 'think') {
    const { start, end, ...rest } = entry
    return { ...rest, text: printable(rest.text).replace(/\r/g, '').trim(), seconds: start != null && end != null && end >= start ? (end - start) / 1000 : null }
  }
  if (entry.kind === 'text') {
    const text = printable(entry.text)
    return text.trim() ? { ...entry, text } : null
  }
  if (entry.kind === 'status') {
    const text = cleanLine(entry.text)
    return text ? { ...entry, text } : null
  }
  if (entry.kind !== 'tool') return entry
  const { start, end, inner, ...rest } = entry
  entry = { ...rest, ...(start != null ? { startedAt: start, seconds: end != null && end >= start ? (end - start) / 1000 : null } : {}), ...(inner ? { inner: viewOf(inner) } : {}) }
  const tool = squash(printable(entry.tool))
  const target = squash(printable(entry.target))
  const desc = squash(printable(entry.desc))
  entry = { ...entry, tool, target, desc, result: entry.result && { ...entry.result, text: printable(entry.result.text) },
    ...(entry.preview ? { preview: { ...entry.preview, text: printable(entry.preview.text) } } : {}) }
  const named = MCP_NAME.map((re) => re.exec(entry.tool)).find(Boolean)
  const base = toolCategory(entry.tool)
  const category = named ? 'mcp' : entry.write ? (base === 'write' ? 'write' : 'edit') : base
  const result = entry.result && { ...entry.result,
    ok: entry.result.ok ?? (entry.result.exitCode != null ? entry.result.exitCode === 0 : null) }
  return { ...entry, category, mcp: named ? { server: named[1], tool: named[2] } : null, result }
}

/**
 * 한 노드 턴의 사건 → 기록 항목(차례대로). 꼴과 무관하다.
 *   {kind:'text', text} — 이어지는 say · text 조각을 하나로 잇는다(긴 글은 400자 이하 조각 여럿으로 온다)
 *   {kind:'think', text, seconds} — 이어지는 생각 블록을 하나로(줄바꿈은 그대로, 블록 사이는 빈 줄). seconds 는 앞 사건부터 마지막 블록까지(시각을 모르면 null)
 *   {kind:'tool', call, tool, category, mcp, target, desc, added, removed, write, result} — 호출 하나. result 는
 *     {ok, text, lines, exitCode} 또는 null(아직 오지 않았거나 이 어댑터가 결과를 내지 않는다). 시각을 알면 startedAt · seconds 가 붙는다.
 *     하위 에이전트를 띄운 호출이면 `agent` 가 그 이름, `task` 가 맡긴 글, `inner` 가 그 에이전트의 기록이다 - 그가 한 말 · 쓴 도구는 부른 쪽의 기록에 섞이지 않는다(D790)
 *   {kind:'status', text} — 알림 한 줄
 * 결과는 call_id 로, 없으면 결과가 없는 가장 최근 호출에 잇는다. 옛 기록(call_id · result 없음)도 그대로 접힌다.
 * 옛 서버의 node_progress 는 같은 노드의 node_output 이 없을 때만 읽는다(liveState 와 같은 규약).
 */
export function transcriptOf(events) {
  return viewOf(readingOf(events).all)
}

/** Streamed answer blocks, reconciled with their final snapshots instead of duplicated. */
export function streamedTextOf(events) {
  return transcriptOf(events).filter((entry) => entry.kind === 'text').map((entry) => entry.text).join('')
}

const roundOf = (ev) => (Number.isInteger(ev.iteration) && ev.iteration > 0 ? ev.iteration : 1)

/* ── 사건 읽기 — 한 run 의 사건을 앞에서부터 한 번만 읽는다(교차 검토 5차) ──────────────────────
 * 사건 목록은 뒤에만 붙는다(useRun 이 concat 으로 새 목록을 만들고 앞 사건 객체는 그대로 둔다). 읽은 것(reading)을 목록의 마지막 사건 객체에
 * 걸어 두고, 다음 그리기는 그 자리부터 새 사건만 읽는다 — 갱신마다 기록 전체를 다시 훑지 않는다. 앞 사건이 바뀐 목록(mergeRunEvents 가 고친 목록 ·
 * 다른 run · 노드 패널의 거른 목록)은 맞는 읽기가 없어 처음부터 읽는다. 결과는 사건 차례와 글에만 달려 처음부터 읽은 것과 같다.
 * 접기(fold) 셋을 같은 사건으로 함께 키운다 — all(transcriptOf), 회차 묶음(transcriptRounds — 그 (노드, 회차)의 출력만),
 * 실행(activityOf — 그 (노드, 회차)의 모든 사건, 생각 시간의 앞 시각에 node_start 가 든다). 셋의 규칙은 예전 그대로다.
 */

// 접기 하나 — entries 는 짓는 중인 항목, at 은 항목의 자리, moved 는 항목마다 마지막으로 움직인 사건의 자리, open 은 결과를 기다리는 id 있는 호출,
// log 는 움직인 항목의 차례(잇달아 같은 항목이면 한 번). done 은 자리마다 마친 항목(finish, 보이는 글자가 없으면 null)이고 stale 은 움직인 뒤
// 아직 다시 씻지 않은 자리, view 는 마친 기록(움직이면 버린다)
// 하위 에이전트의 줄(`parent_id`)은 그를 띄운 호출 안의 접기에 쌓인다 — `outer` · `host` 는 그 접기를 품은 접기와 호출, `inside` 는 호출 id → 그 호출이 선 접기(바깥 접기 하나가 든다)
const newFold = (outer = null, host = null) => ({ entries: [], at: new Map(), moved: new Map(), open: new Set(), calls: new Map(), blocks: new Map(), log: [], before: null,
  done: [], stale: new Set(), view: null, outer, host, inside: outer ? outer.inside : new Map() })

// 이 줄이 쌓일 접기 — 띄운 호출을 모르는 하위 에이전트의 줄은 바깥에 그대로 선다. 누구의 것인지 말하지 않는 결과(뒤에서 돌던 일의 끝)는 그 호출이 선 접기로 간다
function homeOf(f, ev) {
  const parent = str(ev.parent_id)
  const at = parent && f.inside.get(parent)
  if (!at) return (!parent && f.inside.get(str(ev.call_id))) || f
  const host = at.calls.get(parent)
  return host.inner ??= newFold(at, host)
}

function foldEvent(f, ev, n, output) {
  const at = timeOf(ev)
  if (output) {
    let home = homeOf(f, ev)
    let hit = fold(home, ev, home.before, at)
    if (at != null) home.before = at
    if (hit?.kind === 'tool' && hit.call) f.inside.set(hit.call, home)
    for (; hit; hit = home.host, home = home.outer) {           // 안쪽이 움직이면 그것을 품은 호출도 다시 마친다
      if (!home.at.has(hit)) home.at.set(hit, home.entries.length - 1)   // 새 항목은 늘 끝에 선다
      home.stale.add(home.at.get(hit))
      home.moved.set(hit, n)
      if (home.log[home.log.length - 1] !== hit) home.log.push(hit)
      home.view = null
      if (!home.outer) break
    }
  }
  if (at != null) f.before = at
}

// 마친 항목 — 마지막으로 움직인 뒤 한 번만 씻는다
function finished(f, raw) {
  const i = f.at.get(raw)
  if (f.stale.delete(i)) f.done[i] = finish(raw)
  return f.done[i]
}

// 그 접기의 기록 — 보이는 글자가 없는 항목은 뺀다
function viewOf(f) {
  if (!f.view) {
    for (const i of f.stale) f.done[i] = finish(f.entries[i])
    f.stale.clear()
    f.view = f.done.filter(Boolean)
  }
  return f.view
}

// 그 접기의 마지막 마친 항목 `{ raw, e }` — 뒤에서부터 보이는 글자가 있는 항목까지만 본다
function lastOf(f) {
  for (let i = f.entries.length - 1; i >= 0; i--) {
    const e = finished(f, f.entries[i])
    if (e) return { raw: f.entries[i], e }
  }
  return null
}

function newReading(evs) {
  // 옛 서버의 node_progress 는 같은 노드의 node_output 이 없을 때만 읽는다 — 처음 읽을 때 목록 전체에서 node_output 을 낸 노드를 센다
  const v2 = new Set(evs.filter((e) => isObj(e) && e.event === 'node_output').map((e) => e.node))
  return { evs, n: 0, v2, progress: new Set(), stale: false, ended: false, life: new Map(),
    all: newFold(), rounds: new Map(), lastRound: null, runs: new Map() }
}

function readEvent(r, ev, n) {
  if (!isObj(ev)) return
  if (ev.event === 'node_output') {
    if (r.progress.has(ev.node)) r.stale = true              // 앞서 읽은 그 노드의 node_progress 를 버려야 한다 — 처음부터 다시 읽는다
    r.v2.add(ev.node)
  }
  const output = ev.event === 'node_output' || (ev.event === 'node_progress' && !r.v2.has(ev.node))
  if (output && ev.event === 'node_progress') r.progress.add(ev.node)
  if (ev.event === 'run_end' || ev.event === 'result') r.ended = true
  const node = str(ev.node)
  const iteration = roundOf(ev)
  // 노드마다의 수명 — 수명 사건(node_start · node_state · node_end)과 출력 가운데 가장 큰 회차, 마지막 수명 사건 뒤에 도는가(없으면 null)
  const running = runningAfter(ev)
  if (running !== undefined || output) {
    const at = r.life.get(node) || { iteration: 0, running: null }
    r.life.set(node, { iteration: Math.max(at.iteration, iteration), running: running ?? at.running })
  }
  foldEvent(r.all, ev, n, output)
  if (output) {
    const key = JSON.stringify([node, iteration])
    if (!r.rounds.has(key)) r.rounds.set(key, { node, iteration, fold: newFold() })
    foldEvent(r.rounds.get(key).fold, ev, n, true)
    r.lastRound = key
  }
  const k = `${iteration}:${node}`                          // 회차는 숫자라 첫 `:` 가 둘을 가른다
  if (!r.runs.has(k)) r.runs.set(k, { node, iteration, last: -1, pty: false, fold: newFold(), stream: null })
  const x = r.runs.get(k)
  foldEvent(x.fold, ev, n, output)
  if (output) {
    x.last = n
    x.pty = ev.kind === 'pty'
    if (x.pty) feedStream(x.stream ??= newStream(), ev.text)
  }
}

// 사건 객체 → 그 사건까지 읽은 것들. 한 사건이 여러 목록의 끝일 수 있어(run 의 목록 · 노드 패널의 거른 목록) 몇 개를 함께 둔다
const READ_AT = new WeakMap()
const READINGS_PER_EVENT = 4

// 그 읽기가 읽은 목록(read)이 이 목록의 앞부분인가 — 사건 객체가 하나하나 같은가. 첫 · 끝 사건과 길이만 같은 다른 부분 목록이 있어 끝까지 잰다
// (포인터 비교라 글을 다시 씻지 않는다)
function samePrefix(read, evs) {
  for (let i = read.length - 1; i >= 0; i--) if (read[i] !== evs[i]) return false
  return true
}

function readingOf(events) {
  const evs = Array.isArray(events) ? events : []
  let r = null
  for (let k = evs.length - 1; k >= 0 && !r; k--) {
    const kept = isObj(evs[k]) && READ_AT.get(evs[k])
    if (kept) r = kept.find((x) => x.n === k + 1 && !x.stale && samePrefix(x.evs, evs)) || null
  }
  for (let k = r ? r.n : 0; r && k < evs.length && !r.stale; k++) {
    readEvent(r, evs[k], k)
    r.n = k + 1
  }
  if (r) r.evs = evs
  if (!r || r.stale) {
    r = newReading(evs)
    evs.forEach((ev, k) => readEvent(r, ev, k))
    r.n = evs.length
  }
  const end = evs[evs.length - 1]
  if (isObj(end)) {
    const kept = READ_AT.get(end) || []
    if (!kept.includes(r)) READ_AT.set(end, [...kept, r].slice(-READINGS_PER_EVENT))
  }
  return r
}

/**
 * 끝난 턴의 일 — 마지막 도구 · 생각 · 상태 뒤의 글(답 칸이 전문을 그리는 최종 답)을 뺀다. 최종 답이 비었으면 빼지 않는다(멈춘 턴의 글을 잃지 않게).
 * 글 없는 생각 표지는 경계가 아니다 — 답 뒤에 빈 표지가 와도 최종 답이 칸에 두 번 서지 않는다(표지는 어차피 줄이 없다).
 */
export function workOf(entries, finalText = '') {
  const list = Array.isArray(entries) ? entries : []
  if (!str(finalText).trim()) return list
  const blank = (e) => e.kind === 'think' && !str(e.text).trim()
  let end = list.length
  while (end > 0 && blank(list[end - 1])) end--
  while (end > 0 && list[end - 1].kind === 'text') end--
  return list.slice(0, end)
}

/* ── ①' 노드 패널의 접기 — 회차마다의 기록과 도구 호출 하나의 펼친 칸 ─────────────────── */

/**
 * 노드 하나의 사건 → (노드, 회차)마다의 기록 `[{node, iteration, last, current, entries}]`, 처음 나온 차례대로. 회차가 바뀌면 글을 이어 붙이지 않는다 —
 * 루프의 두 회차가 한 글이 되지 않게. 패널 하나에 모이는 조직 블록의 안쪽 노드(`blk.writer`)와 펼친 인스턴스(`worker#2`)는 회차 번호를 따로 세므로
 * 노드까지 짝으로 묶는다(회차만으로 묶으면 뒤에 온 노드의 1회차가 앞 묶음으로 끌려 올라간다). 옛 서버의 node_progress 는 같은 노드의 node_output 이
 * 없을 때만 읽는다(transcriptOf 와 같은 규약).
 *
 * current — 그 노드가 아직 이 회차에 있다. 회차는 그 노드의 수명 사건(node_start · node_state · node_end)과 출력 가운데 가장 큰 것이고, 그 노드의
 * 마지막 수명 사건이 끝이나 기다림이면 어느 회차도 지금이 아니다. 패널 하나의 회차 숫자로 재면 다른 노드의 회차가 섞인다. 수명 사건이 없는 노드는
 * 마지막 출력 회차가 지금이다.
 */
export function transcriptRounds(events) {
  const r = readingOf(events)
  // last — 마지막 사건이 든 묶음. call_id 를 주지 않는 어댑터의 도는 중 판정(가장 최근 호출)은 이 묶음의 끝에만 준다
  return [...r.rounds].map(([key, { node, iteration, fold: f }]) =>
    ({ node, iteration, last: key === r.lastRound, current: isCurrent(r.life, node, iteration), entries: viewOf(f) }))
}

// 그 (노드, 회차)가 지금인가 — 그 노드의 가장 큰 회차이고 마지막 수명 사건이 끝 · 기다림이 아니다(수명 사건이 없는 노드는 마지막 출력 회차가 지금이다)
function isCurrent(life, node, iteration) {
  const at = life.get(node)
  return !!at && iteration === at.iteration && at.running !== false
}

// 수명 사건 뒤에 그 노드가 도는가 — node_state 는 running 일 때만 돈다(waiting 은 사람을 기다리고 나머지는 끝이다). 수명 사건이 아니면 undefined
function runningAfter(ev) {
  if (ev.event === 'node_start') return true
  if (ev.event === 'node_end') return false
  if (ev.event === 'node_state') return ev.state === 'running'
  return undefined
}

// 셸 감싸개만 벗기고 안쪽 명령의 공백 · 줄바꿈은 그대로 둔다 — 펼친 칸은 기록된 명령의 뜻을 바꾸지 않는다(shellCommand 는 줄로 그리려고 편다)
function shellInner(command) {
  const raw = str(command).trim()
  for (const re of SHELL_WRAPPERS) {
    const m = re.exec(raw)
    if (m) return unquote(m[1].trim())
  }
  return raw
}

// 펼친 칸에서 대상의 이름 — 그 갈래의 도구가 무엇을 받았나
const TARGET_FIELD = { read: 'File', list: 'Path', search: 'Pattern', shell: 'Command', edit: 'File', write: 'File',
  fetch: 'URL', web: 'Query', agent: 'Task' }
const CALL_STATUS = { running: 'Running', ok: 'Succeeded', failed: 'Failed', done: 'Finished', none: 'No result recorded' }

/**
 * 노드 패널의 도구 행 하나(transcriptOf 의 `tool` 항목) → 접힌 머리와 펼친 칸.
 *   {state, status, title, summary, badge, fields: [[이름, 값]], output: {text, shown, total, more} | null}
 *   state: running(결과 없이 도는 중) · ok · failed · done(결과는 왔는데 성공 여부를 모른다) · none(결과가 기록되지 않았다)
 * 값은 run 기록이 싣는 그대로다 — 대상 · 설명은 120자, 결과는 어댑터가 앞 12줄 · 러너가 400자까지(설계 chat-cli-parity §3). 날 인자는 감사 기록에만 있다.
 */
export function callDetail(call, { running = false } = {}) {
  const c = isObj(call) ? call : {}
  const r = isObj(c.result) ? c.result : null
  const state = !r ? (running ? 'running' : 'none') : r.ok === false ? 'failed' : r.ok === true ? 'ok' : 'done'
  const target = str(c.raw).trim() ? str(c.raw) : str(c.target)
  const shown = c.category === 'shell' ? shellInner(target) : target
  // 대상이 없는 호출(API 에이전트)은 조각의 글이 인자다 — 앞의 도구 이름은 머리에 이미 있다
  const said = str(c.input).trim()
  const input = shown.trim() ? '' : c.tool && said.startsWith(`${c.tool} `) ? said.slice(c.tool.length + 1).trim() : said
  const counts = c.added != null || c.removed != null ? `+${c.added ?? 0} -${c.removed ?? 0}` : ''
  const body = r ? outputLines(r.text) : []
  const total = r ? Math.max(count(r.lines) ?? 0, body.length) : 0
  const fields = [
    [TARGET_FIELD[c.category] || 'Input', shown],
    ['Input', input],
    ['As run', shown !== target.trim() ? target : ''],
    ['Description', str(c.desc)],
    ['Changes', counts],
    ['Result', CALL_STATUS[state]],
  ].filter(([, value]) => value)
  const badge = state === 'failed' ? 'failed' : counts || (total ? plural(total, 'line', 'lines') : '')
  return {
    state, status: CALL_STATUS[state], badge, fields,
    title: c.mcp ? `${c.mcp.server}.${c.mcp.tool}` : str(c.tool) || 'Tool',
    summary: squash(shown || input) || str(c.desc),
    output: body.length ? { text: body.join('\n'), shown: body.length, total, more: total > body.length } : null,
  }
}

/* ── ② 꼴 표 ──────────────────────────────────────────────────── */

const CATEGORIES = ['read', 'search', 'list', 'shell', 'edit', 'write', 'fetch', 'web', 'agent', 'todo', 'mcp', 'other']
const every = (head) => Object.fromEntries(CATEGORIES.map((c) => [c, head]))

// 머리 줄 인자의 꼴 — 값이 비면 인자 없이 제목만
const ARGS = {
  paren: (v) => `(${v})`,
  space: (v) => ` ${v}`,
  spaced: (v) => ` (${v})`,
  quoted: (v) => `("${v}")`,
  pattern: (v) => `(pattern: "${v}")`,
}

// 셸 감싸개를 벗긴 명령 — `bash -lc '…'` · `powershell.exe -Command …` · `cmd /c …` 의 안쪽
const SHELL_WRAPPERS = [
  /^"?(?:[^"\s]*[\\/])?(?:ba|z)?sh(?:\.exe)?"?\s+(?:-\w+\s+)*-l?c\s+([\s\S]+)$/i,
  /^"?(?:[^"]*[\\/])?(?:powershell|pwsh)(?:\.exe)?"?\s+(?:-\w+\s+)*?-(?:Command|c)\s+([\s\S]+)$/i,
  /^"?(?:[^"\s]*[\\/])?cmd(?:\.exe)?"?\s+(?:\/\w+\s+)*\/c\s+([\s\S]+)$/i,
]
const unquote = (s) => (/^(['"])[\s\S]*\1$/.test(s) && s.length > 1 ? s.slice(1, -1) : s)

function shellCommand(command) {
  const raw = squash(command)
  for (const re of SHELL_WRAPPERS) {
    const m = re.exec(raw)
    if (m) return unquote(m[1].trim())
  }
  return raw
}

const callName = (c) => (c.mcp ? `${c.mcp.server}.${c.mcp.tool}` : c.tool || 'tool')

const VALUES = {
  target: (c) => c.target,
  command: (c) => shellCommand(c.target),
  desc: (c) => c.desc || c.target,
  run: (c) => c.desc || shellCommand(c.target),
  call: (c) => (c.target ? `${callName(c)}(${c.target})` : callName(c)),
}

// 제목의 자리표 — {tool} 도구 이름 · {mcp} Claude 의 MCP 표기 · {text} 공용 꼴의 진행 글(chatStatus 의 toolText)
const titleValues = (c) => ({
  tool: c.mcp ? c.mcp.tool : c.tool || 'Tool',
  mcp: c.mcp ? `${c.mcp.server} - ${c.mcp.tool} (MCP)` : c.tool,
  text: toolText({ kind: c.write ? 'write' : 'tool', tool: c.tool, target: c.target }),
})

const editSummary = (c) => {
  const parts = [c.added ? plural(c.added, 'addition', 'additions') : '', c.removed ? plural(c.removed, 'removal', 'removals') : ''].filter(Boolean)
  return parts.length ? `Updated ${c.target} with ${parts.join(' and ')}` : c.target ? `Updated ${c.target}` : ''
}

/*
 * 꼴 하나 = CLI 하나가 터미널에 그리는 꼴.
 *   text    답 글 — glyph 머리표, gutter 머리표 칸을 두는가(Antigravity 는 빈 칸으로 두 칸 들여 쓴다). 흘러온 글과 최종 답이 같은 꼴이다 —
 *           재어 본 다섯 CLI 모두 최종 답을 앞의 글 블록과 같은 머리표 · 들여쓰기로 그린다(docs/research/cli-transcript-formats-2026-10-30.md)
 *   think   생각 — label({thought} = 생각한 시간), excerpt shown(글을 보인다) · expand(눌러 펼친다). 글이 빈 생각(벤더가 비워 보낸 표지)은 줄이 없다
 *   call    도구 줄 — heads 갈래마다 {title, live(도는 동안의 제목), args(인자 꼴), arg(인자 값), counts(+A -R)}, plain 제목을 굵게 쓰지 않는다
 *           result {place lines(늘 보인다) · expand(눌러 펼친다), lead 첫 줄 머리, max 보이는 줄 수, running 도는 줄, summary 갈래별 한 줄 요약,
 *                   empty 빈 출력의 글, only 결과 줄을 보이는 갈래, error 실패 줄의 머리 · 줄 수, more 거짓이면 `… +N lines` 를 달지 않는다}
 *   group   잇달아 온 같은 계열 호출을 한 줄로 — categories, title · live({count}), noun, children(Codex 의 └ 아래 줄) · names(이름 목록)
 * 옛 판의 진행 줄(`✻ Reading… (12s · esc to interrupt)`) · 끝 줄(`✻ Worked for 9s`) · Claude 의 끝난 턴 한 줄 요약은 D639 이 걷었다 —
 * 접힌 작업 줄 하나(chatStatus 의 workLine)가 모든 턴에서 그 자리를 맡고, 펼친 칸은 이미 펼친 것이라 다시 접지 않는다.
 */
const STYLES = {
  claude: {
    text: { glyph: '●', gutter: true },
    think: { glyph: '✻', label: '', excerpt: 'shown' },
    status: { glyph: '✻' },
    call: {
      glyph: '●',
      heads: { ...every({ title: '{tool}', args: 'paren' }),
        read: { title: 'Read', args: 'paren' }, list: { title: 'List', args: 'paren' }, search: { title: 'Search', args: 'pattern' },
        edit: { title: 'Update', args: 'paren' }, write: { title: 'Write', args: 'paren' }, fetch: { title: 'Fetch', args: 'paren' },
        web: { title: 'Web Search', args: 'quoted' }, agent: { title: 'Task', args: 'paren', arg: 'desc' }, todo: { title: 'Update Todos' },
        mcp: { title: '{mcp}', args: 'paren' } },
      result: { place: 'lines', lead: '⎿', max: 4, running: 'Running…', empty: { shell: '(No content)' }, error: { prefix: 'Error: ', max: 1 },
        summary: {
          read: (c, r) => (r.lines != null ? `Read ${plural(r.lines, 'line', 'lines')}` : ''),
          edit: editSummary,
          write: (c) => (c.added != null ? `Wrote ${plural(c.added, 'line', 'lines')} to ${c.target}` : ''),
        } },
    },
    group: null,
  },
  codex: {
    text: { glyph: '•', gutter: true },
    think: { glyph: '•', label: '', excerpt: 'shown' },
    status: { glyph: '•' },
    call: {
      glyph: '•',
      heads: { ...every({ title: 'Called', args: 'space', arg: 'call' }),
        read: { title: 'Read', args: 'space' }, list: { title: 'List', args: 'space' }, search: { title: 'Search', args: 'space' },
        shell: { title: 'Ran', live: 'Running', args: 'space', arg: 'command' },
        edit: { title: 'Edited', args: 'space', counts: true }, write: { title: 'Edited', args: 'space', counts: true },
        web: { title: 'Searched', args: 'space' }, fetch: { title: 'Searched', args: 'space' }, todo: { title: 'Updated Plan' } },
      result: { place: 'lines', lead: '└', max: 4, empty: { shell: '(no output)' }, only: ['shell', 'agent', 'todo', 'mcp', 'other'] },
    },
    group: { categories: ['read', 'search', 'list'], title: 'Explored', live: 'Exploring', children: true },
  },
  grok: {
    text: { glyph: '', gutter: false },
    think: { glyph: '♦', label: 'Thought for {thought}', fallback: 'Thought', excerpt: 'expand' },
    status: { glyph: '♦' },
    call: {
      glyph: '♦',
      heads: { ...every({ title: '{tool}', args: 'space' }),
        read: { title: 'Read', args: 'space' }, list: { title: 'List', args: 'space' }, search: { title: 'Search', args: 'space' },
        shell: { title: 'Run', args: 'space', arg: 'run' }, edit: { title: 'Edit', args: 'space' }, write: { title: 'Write', args: 'space' },
        web: { title: 'Web search', args: 'space' }, fetch: { title: 'Fetch', args: 'space' } },
      result: { place: 'expand', lead: '', max: 4 },
    },
    group: { categories: ['read'], title: 'Read {count}', live: 'Reading {count}', noun: ['file', 'files'] },
  },
  antigravity: {
    text: { glyph: '', gutter: true },
    think: { glyph: '', label: '', excerpt: 'shown' },
    status: { glyph: '' },
    call: {
      glyph: '●',
      heads: { ...every({ title: '{tool}', args: 'spaced' }),
        read: { title: 'Read', args: 'spaced' }, list: { title: 'Listed', args: 'spaced' }, search: { title: 'Searched', args: 'spaced' },
        shell: { title: 'Ran', args: 'spaced', arg: 'command' }, edit: { title: 'Edited', args: 'spaced' }, write: { title: 'Edited', args: 'spaced' },
        web: { title: 'Searched', args: 'spaced' }, fetch: { title: 'Fetched', args: 'spaced' } },
      result: { place: 'expand', lead: '', max: 4 },
    },
    group: { categories: ['read'], title: 'Explored {count}', noun: ['file', 'files'], names: true },
  },
  generic: {
    text: { glyph: '', gutter: false },
    think: { glyph: '·', label: '', excerpt: 'shown' },
    status: { glyph: '·' },
    call: {
      glyph: '·',
      plain: true,
      heads: { ...every({ title: '{text}', args: 'space' }), edit: { title: '{text}' }, write: { title: '{text}' } },
      result: { place: 'lines', lead: '↳', max: 1, more: false },
    },
    group: null,
  },
}

// 다른 이름의 하네스가 같은 CLI 를 띄우는 경우 — Claude Agent Teams 는 아래가 Claude Code 다
const SAME_CLI = { 'claude-agent-teams': 'claude' }

const styleOf = (key) => (Object.hasOwn(STYLES, key) ? STYLES[key] : STYLES.generic)

/** 에이전트 → 꼴 이름. 하네스 id 가 claude(· claude-agent-teams) · codex · grok · antigravity 면 그 꼴, 나머지(Kimi · Hermes · OpenCode · API 에이전트 …)는 generic. */
export function styleKeyOf(agent) {
  const id = str(agent?.harness_id)
  const key = Object.hasOwn(SAME_CLI, id) ? SAME_CLI[id] : id
  return Object.hasOwn(STYLES, key) ? key : 'generic'
}

/** 최종 답이 서는 꼴 — `{glyph, gutter}`. 그 CLI 의 글 블록과 같다(Claude `● 답`, Codex `• 답`, Antigravity 두 칸 들여쓰기, Grok · 공용은 그대로). */
export function answerOf(key) {
  const { glyph, gutter } = styleOf(key).text
  return { glyph, gutter }
}

/* ── ② 기록 → 줄 ──────────────────────────────────────────────── */

/*
 * 줄(row) — 화면(components/chat/CliTranscript.jsx)이 그리기만 한다.
 *   {kind:'text', key, glyph, gutter, text}                         답 글(Markdown)
 *   {kind:'think', key, glyph, label, text, expand}                 생각 전문 — expand 면 글은 눌러야 보인다(Grok)
 *   {kind:'call', key, glyph, tone, title, args, lines, expand, plain}  도구 — lines 는 늘 보이는 결과 줄, expand 는 눌러 펼치는 줄(없으면 null)
 *   {kind:'status', key, glyph, text}                               알림
 * tone: run(도는 중) · ok · err · none(결과를 모른다). 줄 {lead, text, tone(dim · err)}.
 */

const line = (lead, text, tone = 'dim') => ({ lead, text: clip(str(text), LINE_MAX), tone })
const failed = (r) => !!r && r.ok === false
const toneOf = (c, running) => (running ? (c.status === 'pending' ? 'none' : 'run') : !c.result ? 'none' : failed(c.result) ? 'err' : c.result.ok === true ? 'ok' : 'none')

function outputLines(text) {
  const lines = str(text).replace(/\r/g, '').split('\n').map((t) => t.trimEnd())
  while (lines.length && !lines[0]) lines.shift()
  while (lines.length && !lines[lines.length - 1]) lines.pop()
  return lines
}

function resultLines(c, policy, running) {
  const r = c.result || c.preview
  if (running && !c.preview) return policy.running && c.status !== 'pending' ? [line(policy.lead, policy.running)] : []
  if (!r) return []
  const body = outputLines(r.text)
  if (failed(r)) {
    if (!body.length) return [line(policy.lead, 'Failed', 'err')]
    const shown = body.slice(0, policy.error?.max ?? policy.max)
    return shown.map((t, k) => line(k ? '' : policy.lead, k ? t : `${policy.error?.prefix || ''}${t}`, 'err'))
  }
  if (policy.only && !policy.only.includes(c.category)) return []
  const summary = policy.summary?.[c.category]
  if (summary) {
    const text = summary(c, r)
    return text ? [line(policy.lead, text)] : []
  }
  if (!body.length) return policy.empty?.[c.category] ? [line(policy.lead, policy.empty[c.category])] : []
  const shown = body.slice(0, policy.max)
  const more = Math.max(r.lines ?? 0, body.length) - shown.length
  return [...shown.map((t, k) => line(k ? '' : policy.lead, t)), ...(more > 0 && policy.more !== false ? [line('', `… +${plural(more, 'line', 'lines')}`)] : [])]
}

function headOf(c, style, running) {
  const head = style.call.heads[c.category] || style.call.heads.other
  const value = clip(VALUES[head.arg || 'target'](c), ARG_MAX)
  const counts = head.counts && (c.added != null || c.removed != null) ? ` (+${c.added ?? 0} -${c.removed ?? 0})` : ''
  return { title: fill(running && head.live ? head.live : head.title, titleValues(c)), args: (head.args && value ? ARGS[head.args](value) : '') + counts }
}

function callRow(c, style, running, key) {
  const lines = resultLines(c, style.call.result, running)
  const expand = style.call.result.place === 'expand'
  const head = running && c.status === 'pending'
    ? { ...headOf(c, style, false), title: c.category === 'shell' ? 'Queued command' : 'Queued tool call' }
    : headOf(c, style, running)
  return { kind: 'call', key, glyph: style.call.glyph, plain: !!style.call.plain, tone: toneOf(c, running), ...head,
    lines: expand ? [] : lines, expand: expand && lines.length ? lines : null }
}

function groupRow(calls, style, active, key) {
  const g = style.group
  const n = calls.length
  const queued = active && calls.filter((c) => !c.result).every((c) => c.status === 'pending')
  const title = queued ? 'Queued tool calls' : fill(active && g.live ? g.live : g.title, { count: g.noun ? plural(n, g.noun[0], g.noun[1]) : n })
  const tone = active ? queued ? 'none' : 'run' : calls.some((c) => failed(c.result)) ? 'err' : calls.every((c) => c.result?.ok === true) ? 'ok' : 'none'
  const names = [...new Set(calls.map((c) => c.target.split(/[\\/]/).filter(Boolean).pop() || c.target).filter(Boolean))]
  const args = g.names && names.length
    ? ARGS.spaced(names.length > NAMES_MAX ? `${names.slice(0, NAMES_MAX).join(', ')}, …` : names.join(', ')) : ''
  // 줄마다 그 호출의 차례(`call`)를 단다 — 펼친 칸이 아주 큰 묶음을 자를 때 호출과 그 실패 까닭을 한 덩이로 남긴다(TurnWork.jsx 의 줄 상한)
  const each = calls.flatMap((c, k) => {
    const head = headOf(c, style, false)
    const own = { ...line(k ? '' : style.call.result.lead, g.children ? `${head.title}${head.args}` : c.target, failed(c.result) ? 'err' : 'dim'), call: k }
    // 묶음 안에서도 실패한 호출은 까닭을 잃지 않는다 — 결과 글의 앞 줄을 그 호출 줄 바로 아래에 싣는다
    return [own, ...(failed(c.result) ? resultLines(c, style.call.result, false).map((l) => ({ ...l, lead: '', call: k })) : [])]
  })
  return { kind: 'call', key, glyph: style.call.glyph, tone, title, args,
    lines: g.children ? each : [], expand: g.children ? null : each.map((l) => ({ ...l, lead: '' })) }
}

const inGroup = (style, e) => !!style.group && e.kind === 'tool' && style.group.categories.includes(e.category)

function rowOf(e, style, running, key) {
  if (e.kind === 'text') {
    const text = e.text.trim()
    return text ? { kind: 'text', key, glyph: style.text.glyph, gutter: style.text.gutter, text } : null
  }
  if (e.kind === 'think') {
    // 글이 빈 생각(Claude 가 자주 비워 보내는 표지)은 줄이 아니다 — 보일 생각이 없다(D639 결정 5)
    if (!e.text) return null
    const t = style.think
    const label = e.seconds != null || !t.fallback ? fill(t.label, { thought: preciseSeconds(e.seconds) }) : t.fallback
    return { kind: 'think', key, glyph: t.glyph, label, text: e.text, expand: t.excerpt === 'expand' }
  }
  if (e.kind === 'status') return { kind: 'status', key, glyph: style.status.glyph, text: e.text }
  return callRow(e, style, running, key)
}

// 마친 항목(묶음은 그 첫 항목) → 마지막으로 지은 줄. 자리 · 묶인 항목들 · 꼴 · 도는가가 같으면 다시 쓴다 — 갱신마다 모든 줄을 다시 짓지 않는다.
// 마친 항목은 움직일 때만 새 객체다(사건 읽기의 finished)
const BUILT = new WeakMap()
function builtRow(entries, i, j, style, running, build) {
  const kept = BUILT.get(entries[i])
  if (kept && kept.at === i && kept.count === j - i + 1 && kept.style === style && kept.running === running
    && kept.calls.every((e, k) => e === entries[i + 1 + k])) return kept.row
  const row = build()
  BUILT.set(entries[i], { at: i, count: j - i + 1, calls: j > i ? entries.slice(i + 1, j + 1) : [], style, running, row })
  return row
}

function rowsOf(entries, style, live) {
  const rows = []
  for (let i = 0; i < entries.length; i++) {
    if (inGroup(style, entries[i])) {
      let j = i
      while (j + 1 < entries.length && inGroup(style, entries[j + 1])) j++
      const active = live && entries.slice(i, j + 1).some((call) => !call.result && (call.call || j === entries.length - 1))
      rows.push(builtRow(entries, i, j, style, active, () => groupRow(entries.slice(i, j + 1), style, active, `g${i}`)))
      i = j
      continue
    }
    const e = entries[i]
    // 결과가 없는 호출이 도는 중인가 — call_id 를 주는 어댑터는 결과를 낸다. 옛 기록(id 없음)은 마지막 호출만 도는 중이다
    const running = live && e.kind === 'tool' && !e.result && (!!e.call || i === entries.length - 1)
    const row = builtRow(entries, i, i, style, running, () => rowOf(e, style, running, `e${i}`))
    if (row) rows.push(row)
  }
  return rows
}

/**
 * 기록 → 접힌 작업 덩이를 펼친 칸의 줄(D639) — 그 에이전트의 생각 과정만: 생각 전문 · 도구 호출과 결과 · 알림, 그 CLI 의 꼴로.
 * 도는 동안(live)은 흘러오는 글(say · text)을 뺀다 — 그 글은 답 칸이 흐르는 대로 그린다(두 번 그리지 않는다). 끝난 턴은 최종 답(finalText —
 * 비지 않았으면 마지막 도구 · 생각 · 알림 뒤의 글)을 뺀 나머지를 그대로 그린다 — 답 앞에 한 말은 일의 일부로 남는다. 남는 것이 없으면 빈 목록이다(접힌 줄에 화살표가 없다).
 */
export function cliRows(entries, key, { live = false, finalText = '' } = {}) {
  const style = styleOf(key)
  const list = Array.isArray(entries) ? entries : []
  // 줄의 글은 이미 씻긴 원천 칸(transcriptOf 의 finish)과 꼴 표의 글로만 짓는다 — 여기서 다시 씻지 않는다
  if (live) return rowsOf(list, style, true).filter((row) => row.kind !== 'text')
  return rowsOf(workOf(list, finalText), style, false)
}

/**
 * 한 턴의 사건 → 펼친 칸의 묶음 `[{ key, node, iteration, live, styleKey, rows }]`(D639). 줄이 하나도 없는 묶음은 없다 — 다 비면 빈 목록이고 접힌 줄에 화살표가 없다.
 * 출력을 낸 (노드, 회차)가 하나면 묶음 하나다(노드 머리 없음). 여럿이면 (노드, 회차)마다 처음 출력이 온 차례대로다(transcriptRounds) —
 * 병렬 노드의 사건이 섞여 와도 묶음 자리는 바뀌지 않고, 새 사건은 제 묶음 안에만 붙는다. 묶음이 몇 개든 노드마다의 꼴 · 끝남 · 출력 글 처리는 같다
 * (교차 검토 1차 P2 — 묶음 하나일 때 팀 첫 노드의 꼴과 끝남을 무시했다).
 *   live — 턴이 도는가. 그 묶음의 노드가 아직 이 회차에 있을 때만 도는 꼴이다(끝난 노드의 결과 없는 호출을 `Running…` 으로 그리지 않는다).
 *   style · styles — 꼴 이름(`styles[노드]`, 펼친 인스턴스 `worker#2` 는 원형 `worker` 의 것이 먼저). finalText — 노드 하나인 턴의 최종 답.
 *   finals — `노드#회차` → 그 단계의 출력 글. 그 글이 다른 자리(Steps · 답 칸)에 보일 때만 준다 — 주면 그 회차의 끝 글을 칸에서 뺀다.
 */
export function workGroups(events, { live = false, style = 'generic', styles = {}, finalText = '', finals = {} } = {}) {
  const r = readingOf(events)
  const rounds = [...r.rounds.values()]
  const current = (x) => isCurrent(r.life, x.node, x.iteration)
  const base = styleOf(style) === STYLES.generic && style !== 'generic' ? 'generic' : style
  const named = isObj(styles) ? styles : {}
  const outs = isObj(finals) ? finals : {}
  const styleFor = (node) => {
    const own = [node, node.split('#')[0]].find((id) => Object.hasOwn(named, id) && Object.hasOwn(STYLES, named[id]))
    return own ? named[own] : base
  }
  if (rounds.length <= 1) {
    // 묶음 하나 — 앞 사건(노드 시작)의 시각까지 쓰려고 사건 전부로 접는다. 꼴 · 끝남 · 끝 글은 그 노드의 것이다
    const only = rounds[0]
    const styleKey = only ? styleFor(only.node) : base
    const on = !!live && (only ? current(only) : true)
    const own = only ? str(outs[`${only.node}#${only.iteration}`]) : ''
    const rows = cliRows(viewOf(r.all), styleKey, { live: on, finalText: on ? '' : own || finalText })
    return rows.length ? [{ key: 'turn', node: only?.node ?? '', iteration: only?.iteration ?? 1, live: on, styleKey, rows }] : []
  }
  return rounds.flatMap((x) => {
    const on = !!live && current(x)
    const key = `${x.node}#${x.iteration}`
    const styleKey = styleFor(x.node)
    const rows = cliRows(viewOf(x.fold), styleKey, { live: on, finalText: on ? '' : str(outs[key]) })
    return rows.length ? [{ key, node: x.node, iteration: x.iteration, live: on, styleKey, rows }] : []
  })
}

/* ── 접힌 줄의 지금 하는 일(D639) ─────────────────────────────────── */

const ACTIVITY_MAX = 160

// Summarize only reasoning actually exposed by the provider; its full text stays in the disclosure.
function thoughtSummary(text) {
  const source = str(text).trim()
  const heading = /^(?:#{1,6}\s+([^\n]+)|\*\*([^\n]+?)\*\*)/.exec(source)
  const first = heading ? heading[1] || heading[2] : source.split(/\n\s*\n/)[0]
  const plain = cleanLine(first.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/[`*_]/g, ''))
  return heading ? plain : plain.match(/^.+?[.!?](?=\s|$)/)?.[0] || plain
}

/* ── 터미널 조각의 줄(교차 검토 4 · 5차) ──────────────────────────────
 * 한 실행의 터미널 조각(`pty`)은 한 흐름이다 — 덩이를 어떻게 갈라 보내도 이어 붙인 흐름과 같은 줄을 그린다(성질 시험 「덩이 가름에 무관」).
 * 흐름은 실행마다 `{ scrub, line, last }` 하나 — scrub 은 terminalText 의 이음(덜 끝난 제어 열 · 앞 글자 · 대리 쌍 앞쪽 반), line 은 줄 모형의 지금 줄
 * (terminalText 의 feedLine — 화면 칸이 아니다), last 는 맺은 줄 가운데 보이는 글자가 있는 마지막 줄이다. 지금 줄의 상한은 LINE_CAP 이다.
 * 사건 읽기(readEvent)가 실행마다 새 조각만 이어 먹인다.
 */
const LINE_CAP = 4096
const newStream = () => ({ scrub: null, line: newLine(), last: '' })

function feedStream(st, text, lines = null) {
  const done = scrubTerminal(text, st.scrub)
  st.scrub = done.state
  feedLine(st.line, done.text, (text) => {
    const line = cleanLine(text)
    if (lines) lines.push(line)
    if (line) st.last = line
  }, LINE_CAP)
  return st
}

// 지금 그릴 줄 — 지금 줄에 보이는 글자가 있으면 그 줄, 없으면 맺은 줄 가운데 마지막
const streamLine = (st) => cleanLine(lineText(st.line)) || st.last

/**
 * 터미널 글 조각들(한 흐름) → `{ line, lines }`. line 은 접힌 줄이 고를 줄(지금 줄, 비었으면 마지막으로 맺은 보이는 줄), lines 는 맺은 줄마다 씻은 글과
 * 지금 줄이다. 성질 시험이 이 함수로 덩이 가름을 잰다.
 */
export function ptyLines(texts) {
  const lines = []
  const st = newStream()
  for (const t of Array.isArray(texts) ? texts : [texts]) feedStream(st, t, lines)
  return { line: streamLine(st), lines: [...lines, cleanLine(lineText(st.line))] }
}

// 접힌 줄 · 읽어 주는 글의 한 줄 — 모든 갈래가 여기를 지난다(교차 검토 2차). 씻고, 보이는 글자가 없으면 ''(다음 후보로), 있으면 마지막에 한 번 자른다
const activityLine = (text) => clip(cleanLine(text), ACTIVITY_MAX)
const withGlyph = (glyph, text) => (glyph ? `${glyph} ${text}` : text)

/**
 * 도는 턴의 접힌 줄이 보일 "지금 하는 일" — 그 CLI 의 꼴로 뽑은 줄 `{ running, line, head, node, iteration }`, 보일 줄이 없으면 null.
 * node · iteration 은 그 줄을 고른 실행이다 — 팀 머리말(chatStatus 의 workLine)이 이 노드를 써서 머리말과 줄이 한 실행을 말한다(교차 검토 3차).
 * 이미 받은 사건만 쓴다(펼친 칸과 같은 사건 — 새로 저장 · 기록하지 않는다). 고르기는 지금 도는 실행(노드 · 회차, 펼친 칸과 같은 수명 규칙 —
 * transcriptRounds 의 current) 전체에서 한다. run 이 끝난 사건이 있으면 아무것도 돌지 않는다.
 *   ① 지금 도는 실행들 어디서든 결과를 기다리는 호출이 있으면 그 가운데 가장 최근에 움직인 것 → running, 그 호출 줄(`● Bash(npm test)` — 공용 꼴은
 *      날 도구 이름 `Bash npm test`). 결과를 기다리는 호출은 call_id 가 있는 것이다(없는 옛 기록은 그 실행의 마지막 항목일 때만 — 펼친 칸과 같다).
 *      하나가 먼저 끝나도 도는 쪽이 `실행 중` 이다(도구가 도는 동안은 실행 중 — t2218).
 *   ② 도는 호출이 없으면 지금 도는 실행 가운데 가장 최근에 말한 것의 가장 최근에 움직인 항목 — 생긴 차례가 아니라 결과 · 조각이 온 차례다.
 *      결과가 온 도구 → 호출 줄과 첫 결과 줄(`● Read(notes.txt)  ⎿ Read 3 lines`), 결과 없이 끝난 도구 → 호출 줄. 생각 → 그 글의 마지막 줄(`**` 표지는
 *      벗긴다). 알림 → 그 글. 터미널 조각(`pty`)이 마지막 출력인 실행 → 그 흐름의 줄(ptyLines — 조각 사이로 제어 열 · 줄 모형의 지금 줄을 잇는다).
 *   ③ 지금 도는 실행이 말한 적이 없고(다른 노드 · 같은 노드의 다음 회차가 조용히 돈다) → null — 머리말이 그 노드를 말한다.
 *      도는 실행이 하나도 없으면(노드 사이의 빈틈 · 끝난 run) 마지막으로 말한 실행의 마지막 줄, `실행 중` 아님.
 * 흐르는 글과 글 없는 생각 표지는 건너뛴다. 원천 칸은 기록을 마칠 때 씻겼고(finish), 줄은 activityLine 을 지나 보이는 글자를 재고 마지막에 한 번
 * 160자에서 잘린다 — 보이는 글자가 없으면 다음 후보다. 읽어 주는 글(workLine 의 spoken)도 이 줄이다.
 * styles — 노드 id → 꼴 이름(팀, 펼친 인스턴스는 원형의 것).
 */
export function activityOf(events, key = 'generic', styles = {}) {
  const r = readingOf(events)
  // 실행(노드 · 회차)마다의 접기 · 마지막 출력의 자리 · 터미널 흐름은 사건 읽기가 이어 키운다. 출력을 낸 실행만 고른다
  const all = [...r.runs.values()].filter((x) => x.last >= 0)
  if (!all.length) return null
  const named = isObj(styles) ? styles : {}
  const styleKeyOf = (node) => {
    const own = [node, node.split('#')[0]].find((id) => Object.hasOwn(named, id) && Object.hasOwn(STYLES, named[id]))
    return own ? named[own] : key
  }
  const now = (x) => !r.ended && isCurrent(r.life, x.node, x.iteration)
  const latest = (list) => list.reduce((a, b) => (b.last > a.last ? b : a))
  const live = all.filter(now)
  if (!live.length && !r.ended && [...r.life.values()].some((at) => at.running === true)) return null
  const styleFor = (x) => styleOf(styleKeyOf(x.node))
  // 공용 꼴의 제목은 사람 말 동사(`Running a command`)다 — 접힌 줄은 날 도구 이름과 대상을 쓴다
  const headLine = (style, e, running) => {
    const h = style === STYLES.generic ? { title: callName(e), args: e.target ? ` ${clip(e.target, ARG_MAX)}` : '' } : headOf(e, style, running)
    return activityLine(withGlyph(style.call.glyph, `${h.title}${h.args}`))
  }
  const tag = (x, line) => (line ? { ...line, node: x.node, iteration: x.iteration } : null)
  // ① 지금 도는 실행들의 결과를 기다리는 호출(id 있는 열린 호출, id 없는 옛 기록은 그 실행의 마지막 항목일 때만) — 가장 최근에 움직인 것
  let wait = null
  for (const x of live) {
    const f = x.fold
    const tail = lastOf(f)
    const raws = tail && !f.open.has(tail.raw) ? [...f.open, tail.raw] : f.open
    for (const raw of raws) {
      const e = finished(f, raw)
      if (!e || e.kind !== 'tool' || e.result || !(e.call || raw === tail?.raw)) continue
      const at = f.moved.get(raw)
      if (!wait || at > wait.at) wait = { x, e, at }
    }
  }
  if (wait) {
    const head = headLine(styleFor(wait.x), wait.e, true)
    if (head) return tag(wait.x, { running: wait.e.status !== 'pending', ...(wait.e.status === 'pending' ? { pending: true } : {}),
      line: head, head, kind: 'tool', tool: wait.e.tool, target: wait.e.target })
  }
  // ② 지금 도는 실행 가운데 가장 최근에 말한 것 — 없으면(빈틈 · 끝난 run) 마지막으로 말한 실행
  const pick = live.length ? latest(live) : latest(all)
  if (pick.pty) {
    const line = activityLine(streamLine(pick.stream))
    return line ? tag(pick, { running: false, line, head: '', kind: 'terminal' }) : null
  }
  const style = styleFor(pick)
  // 가장 최근에 움직인 항목부터 — 움직인 차례(log)를 뒤에서부터 읽고 이미 본 항목은 건너뛴다
  const f = pick.fold
  const seen = new Set()
  for (let i = f.log.length - 1; i >= 0; i--) {
    const raw = f.log[i]
    if (seen.has(raw)) continue
    seen.add(raw)
    const e = finished(f, raw)
    if (!e || e.kind === 'text') continue
    if (e.kind === 'think') {
      const text = thoughtSummary(e.text)
      if (text) return tag(pick, { running: false, line: activityLine(withGlyph(style.think.glyph, text)), head: '', kind: 'think' })
      continue
    }
    if (e.kind === 'status') {
      const text = cleanLine(e.text)
      if (text) return tag(pick, { running: false, line: activityLine(withGlyph(style.status.glyph, text)), head: '', kind: 'status' })
      continue
    }
    const head = headLine(style, e, false)
    if (!head) continue
    const [first] = e.result ? resultLines(e, style.call.result, false) : []
    const body = first ? cleanLine(first.text) : ''
    const tail = body ? `${first.lead ? `${first.lead} ` : ''}${body}` : ''
    // 머리와 꼬리는 이미 씻었다 — 둘 사이의 두 칸을 지키려고 마지막에 자르기만 한다
    return tag(pick, { running: false, line: clip(tail ? `${head}  ${tail}` : head, ACTIVITY_MAX), head, kind: 'tool', tool: e.tool, target: e.target,
      ...(e.result?.ok === false ? { outcome: 'failed' } : e.result?.ok === true ? { outcome: 'completed' } : {}) })
  }
  return null
}

/** 9.7 → `9.7s`(Grok 의 소수 한 자리), 1분부터는 `1m 5s`. */
function preciseSeconds(seconds) {
  const s = Number(seconds)
  if (!Number.isFinite(s) || s < 0) return ''
  return s < 60 ? `${Number(s.toFixed(1))}s` : elapsedText(s)
}
