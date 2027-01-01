// Build 진행판 — 실제 실행 스냅샷과 이벤트를 읽는다. 편집 중 그래프를 실행 기록으로 오인하지 않는다.
// 실행 띠(ui-overhaul §8.5)이기도 하다: 맨 윗줄이 상태 표지 · 경과 시간 · 단계 수 · 캔버스 / 대화 보기 전환(D790) · Open in Runs 다. 옛 툴바의 상태 글(run-status)이
// 여기로 왔다 - 툴바는 한 줄로 남는다.
import { useContext, useEffect, useMemo, useState } from 'react'
import { isTerminalState, runStructure } from '../lib/liveState.js'
import { progressRows } from '../lib/progressRows.js'
import { useLiveRegistry } from '../lib/liveData.js'
import { USAGE_LIMITED_LABEL_EN, statusLabel } from '../lib/format.js'
import { elapsedText } from '../lib/chatStatus.js'
import { stepDetail, stepTitle } from '../lib/teamRunCard.js'
import { countText, progressOf } from '../lib/swarm.js'
import { PaneShown } from '../lib/paneShown.js'
import NodePanel from './NodePanel.jsx'
import { stateTone } from '../lib/statusStyle.js'
import { IconChevronDown, IconChevronRight } from './icons.jsx'
import { Button } from './ui/index.js'
import Modal, { ModalHeader } from './Modal.jsx'
import SegTabs from './SegTabs.jsx'
import StateWord from './StateWord.jsx'
import GateContextNote from './GateContextNote.jsx'
import Notice from './Notice.jsx'
import ProgressBar from './ProgressBar.jsx'
import Skeleton from './Skeleton.jsx'

const LABELS = { idle: 'Not started', queued: 'Queued', running: 'Working', waiting: 'Needs review',
  done: 'Done', failed: 'Failed', usage_limited: USAGE_LIMITED_LABEL_EN, stopped: 'Stopped', skipped: 'Skipped' }

// 줄을 짓는 일은 lib/progressRows.js 에 있다(React 없이 node 시험이 잰다) - 이 파일에서 불러 쓰던 자리를 위해 그대로 다시 내보낸다
export { progressRows }

// 업무 상세 — 공용 Modal(Esc·포커스·Tab 가두기). 스펙이 배경을 `progress-detail`, 대화상자를 `Task details: …` 로 찾는다.
// Esc 는 포커스가 살아 있는 터미널(노드 패널의 Terminal 탭 xterm) 밖에 있을 때만 창을 닫는다 — TUI 안의 Esc 는 그
// TUI 의 키다(TerminalPane 과 같은 escapeWhen, V2-F-14).
const escapeOutsideTerminal = () => !document.activeElement?.closest?.('.xterm')

// 역할을 적지 않은 단계는 제목이 곧 그 에이전트의 이름이다 - 같은 이름을 두 번 적지 않는다
const doer = (row) => (row.agent === row.title ? '' : row.agent)

function ProgressDetail({ row, structure, events, runDetail, runId, live, roster, onClose, onSelect }) {
  const nodesById = new Map((structure?.graph?.nodes || []).map((n) => [n.id, n]))
  const sources = (structure?.graph?.edges || []).filter((e) => e.to === row.node.id).map((e) => e.from)
  return (
    <Modal onClose={onClose} label={`Task details: ${row.title}`} z="z-popover" testId="progress-detail"
      escapeWhen={escapeOutsideTerminal} className="w-[580px] max-w-[94vw] max-h-[85vh] overflow-y-auto">
      <ModalHeader flush title={row.title} onClose={onClose} closeLabel="Close task details" className="sticky top-0 bg-panel z-sticky">
        <span className="text-sm text-dim truncate">{doer(row)}</span>
      </ModalHeader>
      {sources.length > 0 && (
        <div className="px-4 pt-3 flex flex-wrap items-center gap-1.5 text-sm">
          <span className="text-dim">Review inputs</span>
          {[...new Set(sources)].map((id) => (
            <Button key={id} variant="ghost" size="sm" onClick={() => onSelect(id)}>
              {stepTitle(nodesById.get(id) || { id }, null, roster.find((a) => a.id === nodesById.get(id)?.agent_ref))}
            </Button>
          ))}
        </div>
      )}
      {row.info.context_preview && (
        <details className="mx-4 mt-3 text-sm text-mut border border-line rounded p-2" open>
          <summary className="cursor-pointer text-dim">Handoff preview</summary>
          <pre className="whitespace-pre-wrap break-words max-h-44 overflow-y-auto mt-2 font-sans">{row.info.context_preview}</pre>
          {/* 잘렸을 때만 "앞 2,000 / 전체 N자" 와 전문 보기(V2-F-1) — 옛 "(may be truncated)" 는 잘렸는지 말하지 못했다 */}
          <GateContextNote runId={runId} node={row.node.id} iteration={row.info.gate_iteration}
            shown={row.info.context_preview.length} total={row.info.context_chars} className="mt-1.5" />
        </details>
      )}
      <NodePanel key={row.node.id} nodeId={row.node.id} structure={structure} runDetail={runDetail}
        events={events} runId={runId} live={live} roster={roster} onClose={onClose} />
    </Modal>
  )
}

// 경과 시간 - 도는 동안은 run_start 사건의 시각에서 1초마다 다시 잰다(다시 그리는 것은 이 칸 하나뿐이고, 가려진 자리에서는 쉰다). 끝나면 멈추고 run 기록의 총 시간(totals.seconds)을 보인다.
// 시각을 모르는 때(사건이 아직 안 왔거나 옛 기록)는 아무것도 그리지 않는다.
function RunClock({ events, runDetail, live }) {
  const [now, setNow] = useState(() => Date.now())
  const shown = useContext(PaneShown)
  useEffect(() => {
    if (!live || !shown) return undefined
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [live, shown])
  let seconds = null
  if (live) {
    const started = Date.parse(events.find((e) => e.event === 'run_start')?.ts)
    if (Number.isFinite(started)) seconds = Math.max(0, Math.floor((now - started) / 1000))
  } else if (Number.isFinite(runDetail?.totals?.seconds)) seconds = Math.round(runDetail.totals.seconds)
  return seconds == null ? null : <span className="text-dim" data-testid="run-elapsed">{elapsedText(seconds)}</span>
}

const VIEWS = [
  { value: 'canvas', label: 'Canvas' },
  { value: 'map', label: 'Swarm map' },
  { value: 'sessions', label: 'Sessions', title: 'Read what each agent is doing, one conversation at a time' },
  { value: 'trace', label: 'Trace', title: 'Each step in order, with when it started and how long it took' },
]

const PLAIN_VIEWS = ['canvas', 'sessions']

/** 실행을 보는 자리 고르기 — `offered` 는 이 실행이 가진 보기들이다(스웜이 있을 때만 `map`, Runs 에서만 `trace`). */
export const RunViews = ({ value, onChange, offered = PLAIN_VIEWS }) => (
  <SegTabs size="sm" label="Run view" testId="run-view" value={value} onChange={onChange} options={VIEWS.filter((v) => offered.includes(v.value)).map((v) => ({ ...v, testId: `run-view-${v.value}` }))} />
)

export default function BuildProgress({ structure, events = [], runDetail = null, runId, live, roster = [], selectedNode, onSelect, onOpenRuns,
                                        status = '', view = 'canvas', views = PLAIN_VIEWS, onView = null, actions = null, className = '' }) {
  // 대화 보기의 목록에 같은 이름과 상태가 서 있어 단계 줄을 접어 둔다(D769 - 한 사실은 한 곳에). 펼침은 보기마다 따로 기억한다
  const [openIn, setOpenIn] = useState({ canvas: true, sessions: false })
  const expanded = openIn[view] ?? true
  const { models } = useLiveRegistry()
  const rows = useMemo(() => progressRows(structure, events, runDetail, roster, models), [structure, events, runDetail, roster, models])
  const snapshot = runStructure(structure, events, runDetail)
  // 인스턴스의 역할도 NodePanel에서 찾을 수 있게 실제 관측 노드를 붙인다.
  const detailStructure = useMemo(() => ({ ...snapshot, graph: { ...snapshot?.graph, nodes: rows.map((r) => r.node) } }), [snapshot, rows])
  const counts = rows.reduce((acc, r) => ({ ...acc, [r.info.state]: (acc[r.info.state] || 0) + 1 }), {})
  const finished = rows.filter((r) => isTerminalState(r.info.state)).length
  const waiting = rows.filter((r) => r.info.state === 'waiting')
  const selected = rows.find((r) => r.node.id === selectedNode)
  const unresolved = runDetail?.outcome?.unresolved?.length || 0
  const handoffs = rows.filter((r) => r.info.handoffNeeded)
  const runningRows = rows.filter((r) => r.info.state === 'running')
  const shownStatus = status === 'done' ? 'completed' : status
  // 팀 전체가 스웜 하나면 단계 수 대신 조각 수를 말한다 — 펼칠 줄도 없다
  const swarm = rows.length === 1 ? rows[0].swarm : null
  const share = swarm ? progressOf(swarm).value || 0 : rows.length ? finished / rows.length : 0

  // 재부착 직후 첫 스냅샷(run_start · 단계 상태)이 오기 전에 시계와 빈 단계 줄을 먼저 그리지 않는다(1.2초 안에 안 오면 그대로 보인다)
  const [attachWaited, setAttachWaited] = useState(false)
  const waitingInitial = live && !events.length && !runDetail && !attachWaited
  useEffect(() => {
    if (!live || events.length || runDetail) return undefined
    const timer = setTimeout(() => setAttachWaited(true), 1200)
    return () => clearTimeout(timer)
  }, [live, events.length, runDetail])

  if (waitingInitial) {
    return (
      <section className={`shrink-0 ${className}`} data-testid="build-progress" aria-label="Workflow progress">
        <div className="px-4 py-2 flex items-center gap-2" aria-hidden="true">
          <Skeleton className="h-7 w-48" />
        </div>
      </section>
    )
  }

  return (
    <section className={`shrink-0 ${className}`} data-testid="build-progress" aria-label="Workflow progress">
      <div className="px-4 py-2 flex items-center flex-wrap gap-x-2.5 gap-y-1.5 text-sm tabular-nums">
        {shownStatus && (
          <StateWord tone={live || shownStatus !== 'running' ? stateTone(shownStatus) : 'idle'} className="text-sm font-medium" data-testid="run-status" role="status">{statusLabel(shownStatus)}</StateWord>
        )}
        <RunClock events={events} runDetail={runDetail} live={live} />
        {/* 진행 막대는 도는 동안만 선다 - 끝난 실행은 단계 수가 말한다(D769) */}
        {live && <ProgressBar value={share} label="Finished workflow steps" className="w-20" />}
        {swarm ? <span className="text-dim">{countText(swarm.counts)}</span> : (
          <button type="button" onClick={() => setOpenIn((cur) => ({ ...cur, [view]: !expanded }))} aria-expanded={expanded} className="text-dim hover:text-ink inline-flex items-center gap-1">
            {expanded ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
            <span>{finished}/{rows.length} steps finished</span>
          </button>
        )}
        {counts.failed > 0 && <span className="text-err">{counts.failed} failed</span>}
        {waiting.length > 0 && (
          <Button variant="ghost" size="sm" onClick={() => onSelect(waiting[0].node.id)} data-testid="review-next-task">
            Review {waiting.length} request{waiting.length === 1 ? '' : 's'} <IconChevronRight size={14} />
          </Button>
        )}
        <div className="ml-auto flex items-center gap-2">
          {actions}
          {onView && <RunViews value={view} onChange={onView} offered={views} />}
          {onOpenRuns && (
            <Button variant="ghost" size="sm" onClick={() => onOpenRuns(runId)}>
              Open in Runs <IconChevronRight size={14} />
            </Button>
          )}
        </div>
      </div>
      {unresolved > 0 && <Notice surface="strip" tone="warn" title="Verification is unresolved" />}
      {handoffs.length > 0 && <Notice surface="strip" tone="warn" title="Some steps need follow-up" />}
      {!swarm && !expanded && view !== 'sessions' && runningRows.length > 0 && <div className="px-4 py-1.5 text-sm text-mut truncate">{runningRows.map((r) => [r.title, doer(r)].filter(Boolean).join(' · ')).join(', ')}</div>}
      {!swarm && expanded && (
        <div className="max-h-60 overflow-y-auto grid grid-cols-1 xl:grid-cols-2 gap-x-2 px-2 pb-2" data-testid="progress-tasks">
          {rows.map((row) => {
            const effState = (row.info.usage_limit || row.info.reason === 'usage_limited') ? 'usage_limited' : row.info.state
            const detail = row.swarm ? countText(row.swarm.counts) : stepDetail(row.info, { effState, live })
            return (
              <button key={row.node.id} type="button" onClick={() => (row.swarm && views.includes('map') ? onView('map') : onSelect(row.node.id))} data-testid="progress-task" data-node={row.node.id} data-state={row.info.state}
                className="min-w-0 rounded-lg px-2 py-1.5 text-left hover:bg-(--btn-hover) flex items-center gap-2.5" title={[`Open ${row.title} details`, doer(row)].filter(Boolean).join(' · ')}>
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline gap-2 min-w-0 text-sm">
                    <span className="shrink-0 max-w-[55%] truncate text-ink" title={row.title}>{row.title}</span>
                    {doer(row) && <span className="min-w-0 flex-1 truncate text-dim" title={doer(row)}>{doer(row)}</span>}
                  </span>
                  {detail && <span className="block text-xs text-dim truncate" title={detail}>{detail}</span>}
                </span>
                {/* 잘 끝난 단계는 조용하다 - 낱말은 숨은 글로만 남는다(D769) */}
                {row.info.handoffNeeded ? <StateWord tone="waiting" className="shrink-0">Handoff needed</StateWord>
                  : effState === 'done' ? <span className="sr-only">{LABELS.done}</span>
                    : <StateWord tone={stateTone(effState)} className="shrink-0">{LABELS[effState]}</StateWord>}
              </button>
            )
          })}
        </div>
      )}
      {selected && <ProgressDetail row={selected} structure={detailStructure} events={events} runDetail={runDetail} runId={runId}
        live={live} roster={roster} onClose={() => onSelect(null)} onSelect={onSelect} />}
    </section>
  )
}
