import AuditActivity from './AuditActivity.jsx'
// 노드 패널 — 캔버스에서 노드를 누르면 열리는 "이 에이전트는 지금 무엇을 하고 있나" 창(M3-B, D108).
//
// 세 단으로 쌓인다.
//   ① Current task  — 역할(제목·지시문)과, 받은 핸드오프 머리말(`[nabla:handoff] …`). scope 는 S1 에서 걷어냈다.
//   ② Live output   — `node_output` 조각을 모은 실시간 출력(옛 `node_progress` 도 같은 줄에 합친다).
//   ③ 하단 탭        — Artifacts(이 노드가 쓴 파일) · Terminal(pty 노드 — 도는 동안은 살아 있는 세션, 끝나면 세션이 닫힐 때 남긴 기록) ·
//                     Agent(무엇을 하는 에이전트인가 · 스킬 · 도구 · 안에서 부른 하위 에이전트, D765).
// 사람을 기다리는 노드(`waiting`)는 Approve / Reject 상자가 맨 위에 뜬다.
// 실행이 끝난 뒤에는 run.json 의 node_executions(프롬프트·출력 전문)이 아래에 남는다.
//
// 같은 조각(상태 칩·승인 상자·라이브 출력·산출물 목록)을 Build 인스펙터가 `LiveSection` 으로 쓴다 —
// 실행 중 노드를 누르면 편집 패널 위에 "현재 상황"이 먼저 보여야 한다(수정 루프 2).
import { useContext, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api.js'
import { PaneShown } from '../lib/paneShown.js'
import { IconFile, IconX } from './icons.jsx'
import { humanizeId, reasonLabel, statusLabel, statusLine, displayName, fmtDuration, extractUsageLimit, USAGE_LIMITED_LABEL_EN } from '../lib/format.js'
import { agentNameOf, stepTitle, structureNodes } from '../lib/chatStatus.js'
import { belongsTo, foldNodeLive, isTerminalState, nodeOutputHint, runStructure } from '../lib/liveState.js'
import { shownModel } from '../lib/chatModel.js'
import { useLiveRegistry } from '../lib/liveData.js'
import { effectiveTransport } from '../lib/nodeFamily.js'
import { functionLine, functionSpec, isFunctionNode } from '../lib/functions.js'
import AgentAvatar from './AgentAvatar.jsx'
import IconButton from './IconButton.jsx'
import StateWord from './StateWord.jsx'
import { UsageLimitBadge } from './AgentStatus.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import SegTabs from './SegTabs.jsx'
import { stateTone } from '../lib/statusStyle.js'
import { useNodeDecision, useSendingDecision } from '../lib/useNodeDecision.js'
import { useWholeCall } from '../lib/callTexts.js'
import TerminalView from './TerminalView.jsx'
import ConnectionOverlay from './console/ConnectionOverlay.jsx'
import { NodeTerminalLog } from './console/TerminalLog.jsx'
import { useNodeTerminalSession, useTerminalAttachment } from './console/useTerminalSessions.js'
import ExecRecord, { ExecRecords, SentText, TechnicalDetails, runsInWord } from './ExecRecord.jsx'
import NodeTranscript from './NodeTranscript.jsx'
import GateContextNote from './GateContextNote.jsx'
import PermissionCard from './PermissionCard.jsx'
import ApprovalActions from './ui/ApprovalActions.jsx'
import OpenInboxLink from './inbox/OpenInboxLink.jsx'
import { isCostApprovalText } from '../lib/spend.js'
import { askNode, talkOfEvent, unlogged } from '../lib/nodeTalk.js'
import ErrorLine from './ErrorLine.jsx'
import { AgentCard } from './node/AgentKit.jsx'
import { useNodeCard } from '../lib/useSwarm.js'

// 상태 → 색은 lib/statusStyle.js 한 벌이다(타일의 링·대화 보기·타임라인과 같은 언어, D118).

function Section({ title, children }) {
  return (
    <div className="mt-3">
      <div className="group-label mb-1">{title}</div>
      {children}
    </div>
  )
}

// 라이브 이벤트 한 줄 — 블록이 문맥이므로 블록 이름은 생략하고 무슨 일이 일어났는지만.
function liveLine(e) {
  if (e.event === 'node_start') return `Start${e.model ? ` · ${e.model}` : ''}${e.iteration > 1 ? ` (round ${e.iteration})` : ''}`
  if (e.event === 'node_end') {
    const ul = extractUsageLimit(e)
    return `${e.status === 'ok' ? 'Done' : ul ? USAGE_LIMITED_LABEL_EN : statusLine(e.status, e.error)}${e.iteration > 1 ? ` (round ${e.iteration})` : ''}`
  }
  if (e.event === 'node_state') {
    if (e.state === 'running' || e.state === 'done') return null
    const ul = extractUsageLimit(e)
    return ul ? USAGE_LIMITED_LABEL_EN : statusLine(e.state, e.reason)
  }
  if (e.event === 'node_skipped') return statusLine('skipped', e.reason)
  if (e.event === 'spawn') return `Spawn ×${e.instances} — tasks split across workers`
  if (e.event === 'branch') {
    const taken = (e.taken || []).map(humanizeId).join(', ') || 'none'
    return `Branch → ${taken}${(e.pruned || []).length ? ` (pruned ${e.pruned.map(humanizeId).join(', ')})` : ''}`
  }
  if (e.event === 'model_fallback') return 'Switched to another model'
  if (e.event === 'session_downgrade') return 'Started a new session'
  if (e.event === 'network_notice') return `Network ${e.requested ? 'allowed' : 'denied'} — ${e.note || ''}`
  if (e.event === 'permission_notice') return `Read-only — ${e.note || ''}`
  if (e.event === 'budget_abort') return 'Call cap reached'
  if (e.event === 'approval_required') return 'Waiting for your approval'
  if (e.event === 'artifact') return `Wrote ${e.kind || 'file'} · ${(e.path || '').split(/[\\/]/).pop()}`
  if (e.event === 'node_chat') return `Answered your message${e.ok === false ? ' — failed' : ''}${Array.isArray(e.warnings) && e.warnings.length ? ` — warning: ${e.warnings.join('; ')}` : ''}`   // 노드 대화(S11)
  return null
}

// 핸드오프 머리말 — 프롬프트 본문에서 `[nabla:handoff]` 블록만 잘라낸다(Inputs 앞까지).
function handoffHeader(prompt) {
  if (!prompt) return null
  const i = prompt.indexOf('[nabla:handoff]')
  if (i < 0) return null
  const rest = prompt.slice(i)
  const j = rest.search(/\n\s*Inputs?:/)
  return (j > 0 ? rest.slice(0, j) : rest.slice(0, 800)).trim()
}

const firstLines = (s, n = 6) => {
  const lines = String(s || '').split('\n')
  return { text: lines.slice(0, n).join('\n'), more: lines.length > n }
}

// 경과 — since 부터 until(없으면 지금)까지. 표기는 lib/format.js 의 fmtDuration 한 곳(D118 R10)
const fmtElapsed = (since, until) => {
  if (!since) return null
  const a = Date.parse(since); const b = until ? Date.parse(until) : Date.now()
  if (Number.isNaN(a) || Number.isNaN(b)) return null
  return fmtDuration(Math.max(0, b - a))
}

/* ── 조각들 — NodePanel 과 LiveSection 이 같이 쓴다 ── */

// 상태 한 낱말(D786) - 지난 기록의 `running` 은 지금 도는 것이 아니다
function StateChip({ state, pulsing = false }) {
  return <StateWord tone={pulsing || state !== 'running' ? stateTone(state) : 'idle'} className="shrink-0 font-normal">{statusLabel(state)}</StateWord>
}

// 사람이 필요한 상태 — Approve / Reject. 상태는 서버 이벤트로만 바뀐다(승인 뒤 화면이 앞서가지 않는다).
// 보내는 중인 결정은 같은 노드의 다른 승인 칸(승인 띠 · 인스펙터 · 업무 상세 · 대화 보기)과 나눠 쓴다(D574) - 어느 쪽에서 눌렀든 응답이 올 때까지 모두 잠긴다.
export function ApproveBox({ runId, nodeId, prompt, askId = null, approval = null }) {
  const [answer, setAnswer] = useState('')
  const { decide: decideNode, err: decideErr } = useNodeDecision(runId)
  const decision = useSendingDecision(runId, nodeId)
  const locked = !!decision || !runId
  const decide = async (kind) => { if (await decideNode(nodeId, kind, answer, askId)) setAnswer('') }
  if (approval) return <PermissionCard key={approval.id} approval={approval} />
  return (
    <div className="card card-raised space-y-3 p-4 text-sm" data-testid="approve-box">
      <p className="whitespace-pre-wrap break-words font-medium text-ink">{prompt || 'Approve to continue?'}</p>
      <input value={answer} onChange={(e) => setAnswer(e.target.value)} disabled={!!decision} aria-label="Approval note" placeholder="Add a note (optional)" className="input" />
      <ApprovalActions approve={{ disabled: locked, busy: decision === 'approve', onClick: () => decide('approve') }}
        reject={{ disabled: locked, busy: decision === 'reject', onClick: () => decide('reject') }} />
      {decideErr && <ErrorLine text={decideErr} />}
    </div>
  )
}

// 라이브 출력 — 이벤트 줄과 출력 조각을 시간 순으로. 사용자가 위로 올려 읽는 중이면 안 붙잡는다.
// 노드 패널의 전체 판은 출력 조각을 도구 호출 · 결과로 접어 펼칠 수 있게 그린다(NodeTranscript) — PTY 화면 꼬리와 사후 기록은 아래에 그대로다.
export function LiveOutput({ events = [], outputs = [], isRunning = false, live = false, hint = null, maxH = 'max-h-72', tailLines = null }) {
  const outRef = useRef(null)
  const stickRef = useRef(true)
  useEffect(() => {
    const el = outRef.current
    if (!el || !stickRef.current) return
    el.scrollTop = el.scrollHeight
  }, [outputs.length, outputs[outputs.length - 1]?.text, events.length])
  const t0 = events.length ? (events[0]._t || Date.parse(events[0].ts) || 0) : 0
  const tOf = (e) => e._t || (e.ts ? Date.parse(e.ts) : 0)
  // 인스펙터의 축약판(tailLines) — 텍스트 조각은 마지막 n 줄만
  const shown = tailLines
    ? outputs.map((s) => (s.kind === 'text' || s.kind === 'pty')
      ? { ...s, text: s.text.split('\n').slice(-tailLines).join('\n') } : s).slice(-Math.max(4, tailLines))
    : outputs.filter((s) => s.kind === 'pty' || s.recorded)
  return (
    <div ref={outRef}
      onScroll={(e) => { const el = e.currentTarget; stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24 }}
      className={`term-log border border-line rounded-md bg-bg/40 px-2.5 py-2 ${maxH} overflow-y-auto`} data-testid="live-output">
      {events.length === 0 && outputs.length === 0 && !hint && (
        <div className="text-dim">{live ? 'Nothing yet — waiting for this node to start' : 'No live output recorded for this node'}</div>
      )}
      {!tailLines && events.map((e, i) => {
        if (e.event === 'node_output' || e.event === 'node_progress') return null
        const line = liveLine(e)
        // 노드의 끝은 node_end 와 node_state 로 두 번 온다 - 같은 글이면 한 줄이다
        if (!line || (e.event === 'node_state' && i > 0 && line === liveLine(events[i - 1]))) return null
        const dt = t0 && tOf(e) ? `+${((tOf(e) - t0) / 1000).toFixed(1)}s` : ''
        return (
          <div key={'ev' + i} className="text-dim">
            {line}
            {dt && <span className="text-dim/70 ml-1.5 tabular-nums">{dt}</span>}
          </div>
        )
      })}
      {!tailLines && <NodeTranscript events={events} live={isRunning} />}
      {shown.map((s, i) => (
        s.kind === 'text' || s.kind === 'pty'
          ? <div key={'o' + i}>
            {s.recorded && <div className="text-xs text-dim mt-2">{s.source === 'record' ? 'Recorded output' : s.truncated ? 'Output preview (truncated)' : 'Output preview'}</div>}
            <pre className="whitespace-pre-wrap text-ink font-mono text-xs leading-relaxed my-1">{s.text}</pre>
          </div>
          : <div key={'o' + i} className="text-dim">{s.text}</div>
      ))}
      {hint && <div className="text-dim" data-testid="output-status">{hint}</div>}
      {isRunning && <ActivityIndicator tone="live" className="mt-1" />}
    </div>
  )
}

// 산출물 목록 — 누르면 경로 복사. 파일이 아닌 종류만 이름 뒤에 흐린 글로 말한다
export function ArtifactList({ artifacts = [] }) {
  const [copied, setCopied] = useState(null)
  const copyPath = async (p) => {
    try { await navigator.clipboard.writeText(p); setCopied(p); setTimeout(() => setCopied(null), 1200) } catch { /* 클립보드 권한 없음 */ }
  }
  if (!artifacts.length) return <div className="text-dim">No artifacts</div>
  return (
    <div className="-mx-2">
      {artifacts.map((a, i) => (
        <button key={i} onClick={() => copyPath(a.path)} title={`${a.path}\nClick to copy the path`}
          className="flex w-full items-center gap-2 rounded-lg px-2 py-1 text-left text-sm hover:bg-panel2">
          <IconFile size={16} className="shrink-0 text-dim" />
          <span className="truncate text-ink">{a.rel || (a.path || '').split(/[\\/]/).pop()}</span>
          {a.kind && a.kind !== 'file' && <span className="shrink-0 text-xs text-dim">{a.kind}</span>}
          {copied === a.path && <span className="ml-auto shrink-0 text-xs text-dim">Copied</span>}
        </button>
      ))}
    </div>
  )
}

/**
 * Build 인스펙터 상단의 "현재 상황" — 실행이 있을 때만 그린다.
 * 상태 칩 · 경과 · 출력 꼬리(마지막 ~12줄) · 산출물 · waiting 이면 Approve/Reject.
 */
// 오래 조용한 호출에는 실제로 받은 출력이 없다는 사실만 알려 준다.
const QUIET_HINT_MS = 5000

// ── 노드 대화(S11) — 세 국면(typed · busy · resume · context)의 판정은 서버가 한다(`node_chat.decide`); 여기는 라벨만 미리 말한다.
//    runId 가 없으면(Build, 실행 전) 그 노드의 역할·모델을 실은 노드 하나 run 을 띄우고 답을 폴링한다(`POST /api/runs` 의 `agent`, D651 3단계).
//    끝난 run 의 `events` 는 마운트 때의 스냅샷이라 이번 세션의 교환은 낙관적 항목(`items`)이 보여 준다.
const SOLO_POLL_MS = 2000
const SOLO_POLL_MAX = 300
// `network` 는 거짓(차단)도 요청이다 - 위의 참값 거름에 넣으면 Deny 가 사라져 노드의 차단을 버린 채 도는 호출이 된다(D406). 불린일 때만 싣는다.
// 노드가 정하지 않은 `permission` · `network` 는 팀의 policy 를 따른다 - 팀 실행이 그렇게 돌고 노드 편집기의 Network 칸이 "Default — team setting" 이라 말한다(D406).
// 안 따르면 조사 팀의 노드에 미리 말을 걸 때 쓰기 권한과 벤더 기본 네트워크로 돈다. 권한은 좁히는 값(plan · research)만 싣는다 - 요청의 권한은 노드에도 명시로 적혀서
// edits · full 을 싣으면 상속 에이전트의 기본(edits)을 넘어 넓어진다.
const soloFields = (spec, policy) => ({
  ...Object.fromEntries(
    ['role_prompt', 'role_file', 'harness_mode', 'model', 'effort', 'permission'].filter((k) => spec && spec[k]).map((k) => [k, spec[k]])),
  ...(!(spec && spec.permission) && policy && (policy.permission === 'plan' || policy.permission === 'research') ? { permission: policy.permission } : {}),
  ...(spec && typeof spec.network === 'boolean' ? { network: spec.network }
    : policy && typeof policy.network === 'boolean' ? { network: policy.network } : {}),
})

// "Ask with this role" 의 요청 몸 - 노드 하나 run(`POST /api/runs` 의 `agent`, D651 3단계). 노드의 칸은 `agent` 에, run 의 칸(권한 · 팀 policy 의 네트워크)은 몸에 싣는다 -
// 서버는 `agent` 안의 모르는 칸을 422 로 거절한다. 노드가 정한 네트워크는 노드의 칸이고, 노드가 조용할 때의 팀 기본은 run 의 칸이다(팀 run 처럼 러너가 조용한
// 노드에 얹는다). 모드를 싣지 않으면 서버가 로스터 에이전트와의 직접 대화(`chat`)로 돌린다
const soloRequest = (query, agentRef, spec, policy) => {
  const { permission, network, ...node } = soloFields(spec, policy)
  const nodeNetwork = !!spec && typeof spec.network === 'boolean'
  return {
    query,
    agent: { id: agentRef, ...node, ...(nodeNetwork ? { network } : {}) },
    ...(permission ? { permission } : {}),
    ...(!nodeNetwork && typeof network === 'boolean' ? { network } : {}),
  }
}

// 솔로 호출이 시작한 run 의 이벤트에서 어댑터가 걸지 못한 것을 모은다 - 러너가 노드 시작 때 낸 `network_notice` · `permission_notice` 이고, 노드 대화(`node_chat`)의
// `warnings` 와 같은 글이다(D406). 같은 글은 한 번만(폴백 뒤 다시 나는 안내 포함).
const soloNotices = (events) => {
  const out = []
  for (const e of Array.isArray(events) ? events : []) {
    if (e && e.event === 'network_notice') out.push(`network ${e.requested ? 'allowed' : 'denied'} — ${e.note || ''}`)
    else if (e && e.event === 'permission_notice') out.push(`read-only — ${e.note || ''}`)
  }
  return [...new Set(out)]
}

// 끝난 run 의 이벤트 로그(`/api/runs/{id}/events`)는 한 번에 2,000개까지만 준다 - 응답의 `next` 를 따라 끝까지 읽는다. 출력 이벤트가 그만큼 쌓인 뒤 폴백으로 갈아타며 난 안내는 첫 쪽 밖에 있다.
// 쪽 수의 상한은 서버가 커서를 못 올리는 고장에서 영원히 도는 것을 막는 안전장치일 뿐이다. 도중에 읽기가 실패해도 거기까지 모은 안내는 돌려준다.
const SOLO_LOG_PAGES_MAX = 100
const soloLogNotices = async (client, runId) => {
  const out = []
  try {
    let cursor = 0
    for (let i = 0; i < SOLO_LOG_PAGES_MAX; i++) {
      const page = await client.runEvents(runId, cursor)
      out.push(...soloNotices(page?.events))
      if (!Number.isInteger(page?.next) || page.next <= cursor) break
      cursor = page.next
    }
  } catch { /* 로그를 못 읽어도 답과 이미 모은 안내는 남는다 */ }
  return out
}

// 솔로 호출 한 번(`POST /api/runs` → 폴링 → 끝난 run) - 답과 러너의 안내를 모은다. `NodeTalk.send` 와 시험이 같은 함수를 부른다(D406).
// 안내는 두 곳에서 모은다: 도는 동안 폴링 응답이 싣는 이벤트(로그를 못 읽어도 남는다)와 끝난 run 의 이벤트 로그(마지막 폴링 뒤에 난 것 · 첫 폴링 전에 끝난 run). 같은 글은 한 번이다.
const askSolo = async (client, body, { alive = () => true, sleep = (ms) => new Promise((res) => setTimeout(res, ms)) } = {}) => {
  const { run_id } = await client.createRun(body)
  const notices = []
  let final = null
  let since = 0
  for (let i = 0; i < SOLO_POLL_MAX && alive(); i++) {
    await sleep(SOLO_POLL_MS)
    // 도는 중엔 {status: 'running', events, next}, 끝나면 run.json. 커서를 앞으로 옮겨 이벤트를 한 번씩만 받고 안내만 챙긴다 —
    // 옛 판은 since 없이 불러 2초마다 이벤트 전량을 받았다(useRun 폴백과 같은 커서 규칙, 서버 2차 감사 보고).
    const d = await client.run(run_id, since)
    if (Number.isInteger(d?.next)) since = d.next
    notices.push(...soloNotices(d?.events))
    if (d?.status && d.status !== 'running') { final = d; break }
  }
  if (final) notices.push(...(await soloLogNotices(client, run_id)))
  const warnings = [...new Set(notices)]
  return { runId: run_id, final, warnings: warnings.length ? warnings : null }
}

export function NodeTalk({ runId = null, nodeId, spec = null, agentRef = null, state = null, live = false, events = [], transport = null, policy = null }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [items, setItems] = useState([])        // 이번 세션의 항목 — 응답이 오면 교체
  const aliveRef = useRef(true)                  // solo 폴링(최대 300×2s)이 언마운트 뒤 죽은 컴포넌트에 setState 하지 않게
  // StrictMode(dev)는 마운트 직후 cleanup 을 한 번 돌리므로 effect 본문에서 다시 true 로 — 안 그러면 첫 마운트부터 죽은 것으로 본다
  useEffect(() => { aliveRef.current = true; return () => { aliveRef.current = false } }, [])
  const logged = useMemo(() => events.filter((e) => e.event === 'node_chat' && e.node === nodeId), [events, nodeId])
  const running = live && state === 'running'
  const isPty = transport === 'pty'
  const blocked = running && !isPty                 // 도는 headless 노드 — 서버도 409 로 말한다
  const label = !runId ? 'Ask with this role' : (running && isPty) ? 'Send feedback' : 'Ask'
  const send = async () => {
    const msg = text.trim()
    if (!msg || busy || blocked) return
    setBusy(true); setText('')
    const pending = { id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, message: msg, answer: null, mode: null, error: null, pending: true }
    setItems((xs) => [...xs, pending])
    const settle = (patch) => { if (aliveRef.current) setItems((xs) => xs.map((x) => (x === pending ? { ...x, ...patch, pending: false } : x))) }
    try {
      if (runId) settle(await askNode(api, runId, nodeId, msg))
      else {
        const { runId: soloRunId, final, warnings } = await askSolo(
          api, soloRequest(msg, agentRef, spec, policy), { alive: () => aliveRef.current })
        settle({ answer: final?.final_output ?? null, mode: 'solo', runId: soloRunId, warnings,
          error: final ? (final.status === 'completed' ? null : statusLabel(final.status)) : 'timed out waiting for the answer' })
      }
    } catch (e) { settle({ error: e.message }) }
    finally { if (aliveRef.current) setBusy(false) }
  }
  const all = [...logged.map(talkOfEvent), ...unlogged(logged, items)]
  return (
    <div className="mt-1" data-testid="node-talk">
      {all.length > 0 && (
        <div className="space-y-1.5 mb-2 max-h-56 overflow-y-auto">
          {all.map((it, i) => (
            <div key={it.id ?? `log-${i}`} className="text-sm" data-testid="node-talk-item">
              <div className="text-mut border-l-2 border-line2 pl-2">{it.message}</div>
              {it.pending ? <ActivityIndicator label="Asking" className="text-xs text-dim" />
                : it.error ? <ErrorLine text={it.error} extra={isCostApprovalText(it.error) && <OpenInboxLink />} />
                : it.mode === 'typed' ? <div className="text-dim">{it.delivery === 'hook_queued' ? 'feedback queued — see the terminal' : 'typed — see the terminal'}</div>
                : (
                  <div className="text-ink whitespace-pre-wrap leading-relaxed">
                    {it.answer}
                    {/* 기록으로 답했다는 표시는 칩 상자 없이 흐린 글 한 마디다 */}
                    {it.mode === 'context' && (
                      <span className="ml-1.5 text-xs text-dim" title="No session to resume — answered from the recorded exchange">from the record</span>
                    )}
                  </div>
                )}
              {/* 어댑터가 완전히 걸지 못한 읽기 전용 · 네트워크 요청(D406) - 답이 평범하게 성공한 것처럼 보이지 않게 한다. */}
              {!it.pending && Array.isArray(it.warnings) && it.warnings.length > 0 && (
                <ul className="text-xs text-mut mt-0.5" data-testid="node-talk-warnings">
                  {it.warnings.map((w) => (
                    <li key={w}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </div>
      )}
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2}
        placeholder={runId ? 'Ask this agent about its work…' : "Ask this agent, carrying this node's role…"}
        aria-label="Message to this agent"
        className="input text-sm" data-testid="node-talk-input"
        onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send() } }} />
      <div className="flex items-center gap-2 mt-1.5">
        <button onClick={send} disabled={busy || !text.trim() || blocked} className="btn-primary btn-sm" data-testid="node-talk-send"
          title={blocked ? 'busy — wait for the node to finish'
            : runId ? "Continues this node's own session; falls back to the recorded exchange when there is none"
              : "A fresh solo call carrying this node's role — costs one model call"}>
          {busy ? 'Asking…' : label}
        </button>
        {blocked && <span className="text-xs text-dim">busy — wait for the node to finish</span>}
      </div>
    </div>
  )
}

export function LiveSection({ nodeId, events = [], runDetail = null, runId = null, live = false, roster = null, structure = null }) {
  const info = useMemo(() => foldNodeLive(events, runDetail, nodeId), [events, runDetail, nodeId])
  const myEvents = useMemo(() => events.filter((e) => belongsTo(e.node, nodeId) || belongsTo(e.template, nodeId)), [events, nodeId])
  const isRunning = live && info.state === 'running'
  const isWaiting = live && info.state === 'waiting'
  const [tick, setTick] = useState(0)
  const shown = useContext(PaneShown)
  useEffect(() => { if (!isRunning || !shown) return undefined; const t = setInterval(() => setTick((n) => n + 1), 1000); return () => clearInterval(t) }, [isRunning, shown])
  void tick
  if (info.state === 'idle' && !myEvents.length) return null
  const elapsed = fmtElapsed(info.since, info.until)
  // 출력이 없는 running은 멈춤으로 오해되기 쉽다. 지원 형식을 보고 수신 여부를 추측하지 않는다.
  const liveSpec = (runStructure(structure, events, runDetail)?.graph?.nodes || []).find((n) => n.id === nodeId)
    || structure?.graph?.nodes?.find((n) => n.id === nodeId) || null
  const liveAgent = (roster || []).find((a) => a.id === (info.agent_id || liveSpec?.agent_ref)) || null
  const liveEmail = liveAgent?.email || liveAgent?.account?.email || null
  const liveUl = info.usage_limit || (info.reason === 'usage_limited' ? extractUsageLimit({ status: 'usage_limited', reason: info.reason }, liveEmail) : null)
  const sinceMs = info.since ? Date.now() - new Date(info.since).getTime() : 0
  const quietHint = isRunning && info.awaitingOutput && sinceMs > QUIET_HINT_MS
  return (
    <div className="mb-3 border border-line rounded-md p-2.5 bg-bg/30 text-sm" data-testid="live-section">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="group-label">Live</span>
        {liveUl ? <UsageLimitBadge usageLimit={liveUl} email={liveEmail} /> : <StateChip state={info.state} pulsing={isRunning || isWaiting} />}
        {info.agent_id && <span className="text-dim text-xs">{displayName(agentNameOf(roster, info.agent_id))}</span>}
        {info.iteration > 1 && <span className="text-dim text-xs">Round {info.iteration}</span>}
        {elapsed && <span className="text-dim tabular-nums text-xs ml-auto">{elapsed}</span>}
        {!liveUl && reasonLabel(info.reason) && <span className="text-mut text-xs">· {reasonLabel(info.reason)}</span>}
      </div>
      {isWaiting && <div className="mt-3"><ApproveBox runId={runId} nodeId={nodeId} prompt={info.prompt} askId={info.ask_id} approval={info.permission} /></div>}
      {/* 조용한 호출은 사실 한 줄만 - 왜 그럴 수 있는지는 툴팁이다 */}
      {quietHint && (
        <div className="mt-2 text-xs text-dim" data-testid="live-quiet-hint" title="Some agents report only when the call finishes">
          No output from this agent yet
        </div>
      )}
      <div className="mt-2">
        <LiveOutput events={myEvents} outputs={info.outputs} isRunning={isRunning} live={live} hint={nodeOutputHint(info, live)} maxH="max-h-44" tailLines={12} />
      </div>
      {info.artifacts.length > 0 && (
        <div className="mt-2">
          <div className="group-label mb-1">Artifacts</div>
          <ArtifactList artifacts={info.artifacts} />
        </div>
      )}
      {/* 노드 대화(S11) — run 이 붙어 있는 에이전트 노드만. spec 은 구조의 노드(전송로 판정은 실제 → 유효 순) */}
      {runId && liveSpec?.agent_ref && (
        <div className="mt-2">
          <div className="group-label mb-1">Talk to this agent</div>
          <NodeTalk key={`${runId}:${nodeId}`} runId={runId} nodeId={nodeId} spec={liveSpec} agentRef={liveSpec.agent_ref} state={info.state} live={live} events={myEvents}
            transport={info.transport || effectiveTransport(liveSpec, (roster || []).find((a) => a.id === liveSpec.agent_ref) || null)} />
        </div>
      )}
    </div>
  )
}

export default function NodePanel({ nodeId, structure, runDetail, onClose, events = [], runId = null, live = false, roster = null, auditEnabled = false }) {
  const snapshotNodes = runStructure(structure, events, runDetail)?.graph?.nodes || []
  const spec = snapshotNodes.find((n) => n.id === nodeId)
    || structure?.graph?.nodes?.find((n) => n.id === nodeId)
    || (nodeId.includes('#') ? snapshotNodes.find((n) => n.id === nodeId.split('#')[0]) : null)
  const info = useMemo(() => foldNodeLive(events, runDetail, nodeId), [events, runDetail, nodeId])
  const execs = (runDetail?.node_executions || []).filter((e) => belongsTo(e.node, nodeId))
  const lastExec = useWholeCall(execs.at(-1), runId)
  const myEvents = events.filter((e) => belongsTo(e.node, nodeId) || belongsTo(e.template, nodeId))
  const isRunning = live && info.state === 'running'
  const isWaiting = live && info.state === 'waiting'
  const { models } = useLiveRegistry()
  const [tab, setTab] = useState('artifacts')
  const [showAllRole, setShowAllRole] = useState(false)
  useEffect(() => { setTab('artifacts'); setShowAllRole(false) }, [runId, nodeId])
  // 이 패널이 live 로 본 마지막 run — 그 run 이 지금 끝났으면 run 끝에 닫힌 세션의 기록은 닫는 스레드가 곧 쓰므로 Terminal 탭이 다시 묻는다
  const [watchedRun, setWatchedRun] = useState(live ? runId : null)
  useEffect(() => { if (live) setWatchedRun(runId) }, [live, runId])

  if (!spec) return null
  // 단계 이름은 역할 제목, 없으면 id 를 낱말로 푼 것(펼친 인스턴스는 번호를 붙인다) - 날 id 는 머리에 두지 않는다(P2). Chat 의 Steps 와 같은 규칙(`stepTitle`)
  const titleNodes = [spec, ...(snapshotNodes.length ? snapshotNodes : structureNodes(structure))]
  const title = stepTitle(nodeId, titleNodes, roster)
  const recordedHandoff = handoffHeader(lastExec?.prompt_composed)
  // 기다리는 중이면 게이트의 미리보기(앞 2,000자) — 잘렸으면 아래에 전문 보기가 붙는다(V2-F-1)
  const gatePreview = !recordedHandoff && isWaiting ? info.context_preview : null
  const handoff = recordedHandoff || gatePreview
  // 결정론 노드(D132)에는 역할 지시가 없다 — 그 자리에 어떤 함수가 무엇을 하는지를 적는다
  const isFn = isFunctionNode(spec)
  const roleText = isFn ? [functionLine(spec), functionSpec(spec.function?.name)?.summary].filter(Boolean).join(' — ')
    : spec.kind === 'human' ? (spec.prompt || spec.role_prompt || '') : (spec.role_prompt || '')
  const roleShown = showAllRole ? { text: roleText, more: false } : firstLines(roleText)
  // pty 판정(S10) — 실제 전송로(node_start·기록)가 있으면 그것, 없으면 유효 전송로(노드 → 로스터 파생 칸)
  const rosterAgent = (roster || []).find((a) => a.id === spec.agent_ref) || null
  const agentEmail = rosterAgent?.email || rosterAgent?.account?.email || null
  const nodeUl = info.usage_limit || null
  const isPty = !isFn && (info.transport ? info.transport === 'pty' : effectiveTransport(spec, rosterAgent) === 'pty')
  // 머리의 둘째 줄은 누가 하는 일인가 - 에이전트의 이름(사람 · 함수 노드는 You · Function)과 회차. id · 모델 · 실행 방식은 접힌 Technical details 에 있다(S41 · C11)
  const who = spec.kind === 'human' ? 'You' : isFn ? 'Function'
    : spec.agent_ref ? displayName(agentNameOf(roster, spec.agent_ref)) : (shownModel(models, spec.model, spec.model?.submodel) || spec.model?.id || '')
  const subline = [who === title ? '' : who, info.iteration > 1 ? `Round ${info.iteration}` : ''].filter(Boolean).join(' · ')
  const technical = [
    ['Step ID', nodeId],
    ['Agent ID', spec.agent_ref],
    ['Model', [spec.model?.id, spec.model?.submodel].filter(Boolean).join(' · ')],
    ['Runs in', spec.agent_ref ? runsInWord(isPty ? 'pty' : 'headless') : null, true],
  ]

  return (
    <div className="h-full overflow-y-auto p-4 text-sm bg-panel" data-testid="node-panel">
      {/* 머리 — 얼굴·역할 제목·상태 칩 */}
      <div className="flex justify-between items-start gap-2">
        <div className="flex items-center gap-2.5 min-w-0">
          {spec.agent_ref ? <AgentAvatar agent={rosterAgent} agentRef={spec.agent_ref} size={28} /> : null}
          <div className="min-w-0">
            <div className="font-medium text-base text-ink truncate flex items-center gap-2 flex-wrap">
              <span className="truncate">{title}</span>
              {nodeUl ? <UsageLimitBadge usageLimit={nodeUl} email={agentEmail} /> : <StateChip state={info.state} pulsing={isRunning || isWaiting} />}
            </div>
            {subline && <div className="text-xs text-dim truncate" data-testid="node-panel-who">{subline}</div>}
          </div>
        </div>
        <IconButton label="Close" icon={IconX} size={15} onClick={onClose} className="shrink-0" />
      </div>
      <TechnicalDetails className="mt-1.5" rows={technical} testId="node-technical-details" />

      {/* 사람이 필요한 상태 — 맨 위 */}
      {isWaiting && <div className="mt-3"><ApproveBox runId={runId} nodeId={nodeId} prompt={info.prompt} askId={info.ask_id} approval={info.permission} /></div>}

      {/* ① 현재 업무 */}
      <Section title="Current task">
        {roleText ? (
          <div className="text-mut whitespace-pre-wrap leading-relaxed">
            {roleShown.text}
            {roleShown.more && (
              <button onClick={() => setShowAllRole(true)} className="link-btn ml-1">… more</button>
            )}
          </div>
        ) : <div className="text-dim">No instructions on this node</div>}
        {handoff && (
          <div className="mt-2 border border-line rounded-md px-2.5 py-2 bg-bg/40" data-testid="node-handoff">
            <div className="text-xs text-dim mb-1">Received handoff</div>
            {/* 기록된 인계는 보낸 그대로의 글이라 접어 둔다. 게이트가 사람에게 보여 주는 미리보기는 검토할 내용이므로 펼쳐 둔다 */}
            {recordedHandoff
              ? <SentText text={handoff} testId="node-handoff-sent" />
              : <pre className="whitespace-pre-wrap text-xs text-mut font-mono max-h-40 overflow-y-auto">{handoff}</pre>}
            {gatePreview && (
              <GateContextNote runId={runId} node={nodeId} iteration={info.gate_iteration}
                shown={gatePreview.length} total={info.context_chars} className="mt-1" />
            )}
          </div>
        )}
      </Section>

      {/* ② 라이브 출력 */}
      <Section title="Live output">
        <LiveOutput events={myEvents} outputs={info.outputs} isRunning={isRunning} live={live} hint={nodeOutputHint(info, live)} />
      </Section>

      {/* ②' 노드 대화(S11) — 도는 중이면 pty 는 타이핑·headless 는 busy, 끝난 뒤엔 자기 세션 재개 또는 기록 맥락 */}
      {spec.agent_ref && (
        <Section title="Talk to this agent">
          <NodeTalk key={`${runId}:${nodeId}`} runId={runId} nodeId={nodeId} spec={spec} agentRef={spec.agent_ref} state={info.state} live={live} events={myEvents}
            transport={isPty ? 'pty' : 'headless'} />
        </Section>
      )}

      {/* ③ 하단 탭 */}
      <div className="mt-4 space-y-2">
        <SegTabs size="sm" label="Record of this step" value={tab} onChange={setTab} options={[
          { value: 'artifacts', label: <>Artifacts{info.artifacts.length > 0 && <span className="font-normal tabular-nums text-dim">&nbsp;{info.artifacts.length}</span>}</> },
          { value: 'terminal', label: 'Terminal' },
          ...(runId && spec.agent_ref ? [{ value: 'agent', label: 'Agent' }] : []),
          ...(auditEnabled ? [{ value: 'activity', label: 'Activity' }] : []),
        ]} />
        <div>
          {tab === 'activity' && <AuditActivity active={auditEnabled} runId={runId} nodeId={nodeId} />}
          {tab === 'artifacts' && <ArtifactList artifacts={info.artifacts} />}
          {tab === 'agent' && <AgentTab runId={runId} nodeId={nodeId} running={isRunning} state={info.state} />}
          {tab === 'terminal' && (
            isPty && isRunning && spec.agent_ref
              ? <NodeTerminal runId={runId} nodeId={nodeId} />
              : isPty && runId && isTerminalState(info.state)
                ? <NodeTerminalLog runId={runId} nodeId={nodeId} live={live} justEnded={!live && watchedRun === runId} />
                : <div className="text-dim">{isPty ? 'Terminal is attached while this node is running' : 'Runs in the background, so there is no terminal'}</div>
          )}
        </div>
      </div>

      {/* 실행 기록 — 끝난 뒤(또는 회차가 쌓인 뒤) 프롬프트·출력 전문. 스펙이 노드 · 회차로 한 칸씩 고른다(node-exec) */}
      <ExecRecords key={`${runId}:${nodeId}`} execs={execs} row={(ex, last) => (
        <ExecRecord ex={ex} runId={runId} last={last} agentEmail={agentEmail}
          title={stepTitle(ex.node, titleNodes, roster)} agentName={ex.agent_id ? displayName(agentNameOf(roster, ex.agent_id)) : null} />
      )} />
    </div>
  )
}

// 이 단계를 맡은 에이전트의 카드 — 탭을 열 때 읽고, 도는 동안만 다시 읽는다
function AgentTab({ runId, nodeId, running, state }) {
  const { card, error } = useNodeCard(runId, nodeId, { running, stamp: state })
  return <AgentCard card={card} error={error} defined calls />
}

// pty 노드의 살아 있는 터미널 — 러너가 연 세션을 찾아 **붙기만** 한다(회수는 run 몫).
// 세션은 이 run 에서 이 노드가 턴을 보낸 세션이다(`lib/terminalMatch.js`) — 같은 에이전트가 두 노드에 있어도, 사람이 같은
// 에이전트의 셸을 열어 두어도 그 노드의 것만 고른다.
export function NodeTerminal({ runId = null, nodeId = null }) {
  const { sessionId: sid, error: err } = useNodeTerminalSession({ runId, nodeId })
  // 스트림 상태(V2-F-3) — 옛 판은 받지 않아 스트림이 닫히면 아무 표시 없이 굳었다. 대화 보기의 터미널과 같은 덮개를 쓴다.
  const { termState, setTermState, attachNonce, reconnect: reattach } = useTerminalAttachment()
  if (err) return <div role="alert" className="text-err">{err}</div>
  if (!sid) return <div className="text-dim">No live terminal for this node yet</div>
  return (
    <div className="h-64 relative">
      <TerminalView key={`${sid}:${attachNonce}`} sessionId={sid} onState={setTermState} className="h-full" />
      {(termState === 'disconnected' || termState === 'error') && (
        <ConnectionOverlay state="lost" testId="node-terminal-overlay" onReconnect={reattach} />
      )}
      {termState === 'exited' && <ConnectionOverlay state="ended" testId="node-terminal-overlay" onReconnect={reattach} />}
    </div>
  )
}
