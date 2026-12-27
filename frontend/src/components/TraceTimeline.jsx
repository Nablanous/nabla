// run 하나의 작업 기록(Trace, D588) — 접힌 한 줄. 아래 화살표를 누르면 그 run 의 단계가 시간 순서로 선다:
// 턴 시작 기준 시각 · 종류 표지 · 제목과 대상 · 결과 · 걸린 시간 배지 · 턴 길이에 대한 막대. 가장 느린 셋은 배지가 경고 톤이다.
// 자리는 Runs 의 run 상세다(`Trace` 보기, tabs/Runs.jsx) — Chat 의 답 칸에서는 D639 이 걷었고, 답 꼬리의 Open in Runs 가 이 부품을 펼쳐 연다(`defaultOpen`).
// 계산은 전부 서버가 한다(`GET /api/runs/{id}/trace`, backend/turn_trace.py) — 이 부품은 그 JSON 을 그리기만 한다(JS 사본이 없어 두 벌이 갈라지지 않는다).
// 처음 펼칠 때 읽고, 도는 턴은 펼친 동안 새 사건이 오면(`liveTick`) 1.5초에 한 번까지 다시 읽는다. 열린 단계의 길이는 화면 시계로 자란다.
// testid 는 스펙과의 약속이다: trace-timeline(data-open · data-live) · trace-toggle · trace-summary · trace-live · trace-body · trace-turn · trace-coverage ·
// trace-step(data-kind · data-status · data-slow) · trace-step-time · trace-step-duration · trace-step-result · trace-step-details · trace-retry
import { useEffect, useId, useRef, useState } from 'react'
import { api } from '../api.js'
import { createTraceReader } from '../lib/runEvents.js'
import { durationText, offsetText } from '../lib/traceFormat.js'
import {
  IconActivity, IconAlertCircle, IconBook, IconChat, IconCheck, IconChevronDown, IconDiamond, IconInfo, IconListPlus, IconPencil,
  IconPlay, IconSearch, IconServer, IconStop, IconTerminal, IconUsers, IconWrench,
} from './icons.jsx'

const REFRESH_MS = 1500      // 도는 턴을 다시 읽는 간격의 하한


const KIND_ICON = { start: IconPlay, thinking: IconDiamond, message: IconChat, model: IconActivity, approval: IconAlertCircle,
  note: IconInfo, answer: IconCheck, finish: IconStop }
const CATEGORY_ICON = { read: IconBook, search: IconSearch, list: IconSearch, shell: IconTerminal, edit: IconPencil, write: IconPencil,
  fetch: IconSearch, web: IconSearch, agent: IconUsers, todo: IconListPlus, mcp: IconServer, other: IconWrench }
const TONE = { ok: 'chip', err: 'chip chip-err', live: 'chip chip-info', dim: 'text-dim' }
const APPROVAL = { allowed: 'Allowed', denied: 'Denied', expired: 'Expired', cancelled: 'Cancelled', pending: 'Waiting', resolved: 'Resolved',
  unknown: 'No answer recorded' }
// 사람이 일부러 멈춘 것(cancelled)이나 상태가 적히지 않은 것(resolved)은 경고색이 아니다 — 거절 · 만료 · 답 없음만 경고다
const APPROVAL_TONE = { allowed: 'ok', pending: 'live', cancelled: 'dim', resolved: 'dim' }

// 결과 표지 — 실패(종료 코드 · failed) · 도는 중 · 결과 없음 · 바뀐 줄 수 · 승인의 답
function resultOf(step) {
  if (step.kind === 'tool') {
    const r = step.result || {}
    if (step.status === 'failed' || r.exit_code) return { text: 'Failed', tone: 'err' }
    if (step.status === 'running') return { text: 'Running', tone: 'live' }
    if (step.status === 'unknown') return { text: 'No result', tone: 'dim' }
    if (step.changes) return { text: `+${step.changes.added} -${step.changes.removed}`, tone: 'dim' }
    return null
  }
  if (step.kind === 'approval') {
    return { text: APPROVAL[step.status] || 'Resolved', tone: APPROVAL_TONE[step.status] || 'err' }
  }
  return step.status === 'running' ? { text: 'Running', tone: 'live' } : null
}

// 펼친 칸 — 생각 · 글은 남은 전문, 도구는 대상 원문 · 설명 · 결과 머리 · 바뀐 줄 수, 승인은 가린 동작 요약
function detailsOf(step) {
  if (step.kind === 'thinking' || step.kind === 'message') return step.text ? [{ text: step.text }] : []
  if (step.kind === 'approval') return step.detail ? [{ label: 'Action', value: step.detail, mono: true }] : []
  if (step.kind !== 'tool') return []
  const r = step.result || {}
  return [
    step.target && { label: 'Target', value: step.target, mono: true },
    step.desc && { label: 'Description', value: step.desc },
    step.changes && { label: 'Changes', value: `+${step.changes.added} -${step.changes.removed}` },
    r.text && { label: r.lines > 12 ? `Output (first 12 of ${r.lines} lines)` : 'Output', value: r.text, mono: true, block: true },
  ].filter(Boolean)
}

function Details({ items, id }) {
  return (
    <div id={id} data-testid="trace-step-details" className="mt-1 mb-1.5 ml-[4.75rem] space-y-1 text-mut">
      {items.map((item, i) => item.label ? (
        <div key={i} className={item.block ? '' : 'flex gap-2'}>
          <span className="shrink-0 text-dim">{item.label}</span>
          <span className={`min-w-0 break-words ${item.mono ? 'font-mono' : ''} ${item.block ? 'block mt-0.5 whitespace-pre-wrap' : ''}`}>{item.value}</span>
        </div>
      ) : (
        <p key={i} className="whitespace-pre-wrap break-words italic">{item.text}</p>
      ))}
    </div>
  )
}

function StepRow({ step, slow, turnSeconds, fetchedAt }) {
  const [open, setOpen] = useState(false)
  const detailsId = useId()
  const items = detailsOf(step)
  const Icon = step.kind === 'tool' ? (CATEGORY_ICON[step.category] || IconWrench) : (KIND_ICON[step.kind] || IconInfo)
  // 열린 단계는 서버가 잰 데까지(`generated_at`)에 받은 뒤 흐른 시간을 더한다
  const running = step.status === 'running' || step.status === 'pending'
  const seconds = running && Number.isFinite(step.seconds) ? step.seconds + Math.max(0, (Date.now() - fetchedAt) / 1000) : step.seconds
  const share = turnSeconds > 0 && Number.isFinite(seconds) ? Math.min(100, (seconds / turnSeconds) * 100) : 0
  const result = resultOf(step)
  const toggle = items.length ? () => setOpen((o) => !o) : null
  const Head = toggle ? 'button' : 'div'
  return (
    <li data-testid="trace-step" data-kind={step.kind} data-status={step.status} data-slow={slow ? 'true' : 'false'}>
      <Head type={toggle ? 'button' : undefined} aria-expanded={toggle ? open : undefined} aria-controls={toggle && open ? detailsId : undefined}
        onClick={toggle || undefined}
        className={`grid w-full grid-cols-[3.5rem_0.875rem_minmax(0,1fr)_auto] items-center gap-2 rounded-md px-1 py-0.5 text-left${toggle ? ' hover:bg-hover' : ''}`}>
        <span data-testid="trace-step-time" className="tabular-nums text-dim">{offsetText(step.offset)}</span>
        <Icon size={13} className={step.status === 'failed' ? 'text-err' : running ? 'text-live motion-safe:animate-pulse' : 'text-dim'} />
        <span className="min-w-0 truncate">
          <span className={step.kind === 'tool' ? 'font-mono text-ink' : 'text-ink'}>{step.title}</span>
          {step.detail && <span className={`text-mut${step.kind === 'tool' ? ' font-mono' : ''}`}> {step.detail}</span>}
        </span>
        <span className="flex items-center gap-1.5">
          {result && <span data-testid="trace-step-result" className={TONE[result.tone]}>{result.text}</span>}
          <span data-testid="trace-step-duration" className={`tabular-nums ${slow ? 'chip chip-warn' : 'text-dim'}`}
            title={slow ? 'One of the slowest steps of this turn' : undefined}>{durationText(seconds)}</span>
        </span>
      </Head>
      {share > 0 && (
        <div aria-hidden="true" className="ml-[4.75rem] h-0.5 bg-line">
          <div className={`h-full ${slow ? 'bg-warn' : 'bg-edge'}`} style={{ width: `${Math.max(share, 1)}%` }} />
        </div>
      )}
      {open && toggle && <Details items={items} id={detailsId} />}
    </li>
  )
}

function TurnBlock({ turn, many, fetchedAt }) {
  const slow = new Set(turn.slowest || [])
  const coverage = turn.coverage || {}
  return (
    <section data-testid="trace-turn" data-node={turn.node} className="space-y-1">
      {many && (
        <h4 className="text-ink">
          <span className="font-medium">{turn.node}{turn.iteration > 1 ? ` #${turn.iteration}` : ''}</span>
          <span className="text-dim"> · {turn.harness} · {durationText(turn.seconds)}</span>
        </h4>
      )}
      <p data-testid="trace-coverage" className="text-dim">
        {coverage.thinking_label}{coverage.note ? ` · ${coverage.note}` : ''}
      </p>
      {turn.steps?.length ? (
        <ol className="space-y-0.5">
          {turn.steps.map((step) => (
            <StepRow key={step.id} step={step} slow={slow.has(step.id)} turnSeconds={turn.seconds} fetchedAt={fetchedAt} />
          ))}
        </ol>
      ) : (
        <p className="text-dim">No steps were recorded for this turn</p>
      )}
    </section>
  )
}

// 접힌 줄의 요약 — `5 steps · 15.5s · slowest Bash 5.0s`(여러 노드면 합친다). run 의 길이를 모르면(시작 · 끝 사건이 없는 옛 기록) 가장 긴 턴의 길이다
function summaryOf(trace) {
  const turns = Array.isArray(trace?.turns) ? trace.turns : []
  const steps = turns.flatMap((t) => t.steps || [])
  const slowest = turns.flatMap((t) => (t.slowest || []).map((id) => (t.steps || []).find((s) => s.id === id)).filter(Boolean))
    .sort((a, b) => (b.seconds || 0) - (a.seconds || 0))[0]
  const known = turns.map((t) => t.seconds).filter((s) => Number.isFinite(s))
  const seconds = Number.isFinite(trace?.seconds) ? trace.seconds : known.length ? Math.max(...known) : null
  const parts = [`${steps.length} ${steps.length === 1 ? 'step' : 'steps'}`, durationText(seconds)]
  if (slowest) parts.push(`slowest ${slowest.title} ${durationText(slowest.seconds)}`)
  return parts.join(' · ')
}

/**
 * 턴 하나의 Trace — runId 는 그 턴의 run, live 는 그 턴이 지금 도는가, liveTick 은 받은 사건 수(바뀌면 펼친 동안 다시 읽는다), defaultOpen 은 처음부터 펼친다.
 * paused — 이 부품이 가려졌다(Runs 탭이 숨었다). 펼친 상태는 그대로 두고 읽기 · 다시 읽기 · 화면 시계를 멈춘다(교차 검토 1차 P2 — 가린 뒤에도 사건이 오면 다시 읽었다).
 */
export default function TraceTimeline({ runId, live = false, liveTick = 0, defaultOpen = false, paused = false, className = '' }) {
  const [open, setOpen] = useState(defaultOpen)
  const [state, setState] = useState({ status: 'idle', trace: null, at: 0 })
  const [, setClock] = useState(0)
  const reader = useRef(null)
  const lastRead = useRef(0)
  const bodyId = useId()
  const load = () => reader.current?.load()

  useEffect(() => {
    if (!runId || !open || paused) return undefined
    const current = createTraceReader(async (alive) => {
      lastRead.current = Date.now()
      setState((s) => ({ ...s, status: s.trace ? 'refreshing' : 'loading' }))
      try {
        const trace = await api.runTrace(runId)
        if (alive()) setState({ status: 'done', trace, at: Date.now() })
      } catch {
        if (alive()) setState((s) => ({ ...s, status: 'error' }))
      }
    })
    reader.current = current
    current.load()
    return () => { current.dispose(); reader.current = null }
  }, [runId, open, paused])

  const traceLive = !!state.trace?.live
  const previous = useRef({ live, liveTick })
  useEffect(() => {
    const changed = previous.current.live !== live || previous.current.liveTick !== liveTick
    previous.current = { live, liveTick }
    if (!changed || paused || !open) return undefined
    const timer = setTimeout(load, Math.max(0, REFRESH_MS - (Date.now() - lastRead.current)))
    return () => clearTimeout(timer)
  }, [open, live, liveTick, paused, runId])
  // 열린 단계의 길이는 화면 시계로 자란다 — 펼쳐 있고 도는 동안 · 보이는 동안만 1초에 한 번 다시 그린다
  useEffect(() => {
    if (paused || !open || !traceLive) return undefined
    const timer = setInterval(() => setClock((n) => n + 1), 1000)
    return () => clearInterval(timer)
  }, [open, traceLive, paused])

  if (!runId) return null
  const trace = state.trace
  const turns = Array.isArray(trace?.turns) ? trace.turns : []
  const showLive = live || traceLive
  return (
    <div data-testid="trace-timeline" data-open={open ? 'true' : 'false'} data-live={showLive ? 'true' : 'false'} className={`text-xs ${className}`}>
      <button type="button" data-testid="trace-toggle" aria-expanded={open} aria-controls={open ? bodyId : undefined}
        onClick={() => setOpen((o) => !o)} className="tail-action gap-1.5 -ml-1.5"
        title={open ? 'Hide the steps of this turn' : 'Show the steps of this turn in order, with how long each took'}>
        <IconChevronDown size={12} className={`shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} />
        <span className="font-medium">Trace</span>
        {trace && <span data-testid="trace-summary" className="text-dim tabular-nums">{summaryOf(trace)}</span>}
        {showLive && <span data-testid="trace-live" className="chip chip-info">Live</span>}
      </button>
      {open && (
        <div id={bodyId} data-testid="trace-body" className="mt-1 space-y-3 rounded-lg border border-line p-2">
          {state.status === 'loading' && <p className="text-dim" role="status">Loading the steps…</p>}
          {state.status === 'error' && !trace && (
            <p role="alert" className="flex items-center gap-2 text-err">
              <span>Couldn't load the trace</span>
              <button type="button" data-testid="trace-retry" className="btn-ghost btn-sm" onClick={load}>Retry</button>
            </p>
          )}
          {trace && turns.map((turn) => (
            <TurnBlock key={`${turn.node}#${turn.iteration}`} turn={turn} many={turns.length > 1} fetchedAt={state.at} />
          ))}
          {trace && !turns.length && <p className="text-dim">No steps were recorded for this turn</p>}
          {trace && <p className="text-dim">Times are when Nabla received each event</p>}
        </div>
      )}
    </div>
  )
}
