// 스웜 지도의 카드들(D765) — 코디네이터(+ 줄 선 조각) · 에이전트 · 세션 타일 · 합치기, 에이전트와 그 세션을 담는 판. 사이의 선은 SwarmWires 가 그린다.
// 자리는 lib/swarmLayout.js 가, 모양은 index.css 의 `.swarm-*` 가 정한다 — 여기는 무엇을 말할지만 고른다.
//
// 색은 상태에만 쓴다: 파랑은 지금 일이 흐르는 곳(도는 세션과 그리로 가는 선), 초록 체크는 끝난 일, 빨강은 실패. 나머지는 모두 무채색이다.
// 멀리서 볼수록 이름만 크게 남는다(`data-zoom`). 카드와 타일은 모두 단추다 — Tab 으로 닿고 Enter 로 열린다. 세션이 수백을 넘으면 타일 대신 에이전트마다 점 판 하나가 선다(D851).
import { memo, useMemo, useRef } from 'react'
import AgentAvatar from '../AgentAvatar.jsx'
import { UsageBar } from '../UsageParts.jsx'
import { IconAlertCircle, IconCheckCircle, IconErrorFill, IconMerge, IconPlus } from '../icons.jsx'
import { laneNote, many, pieceState, quotaOf, said, seatName, sessionState, sessionTime, tallyText } from '../../lib/swarm.js'
import { fieldCell, fieldDots, fieldHit, QUEUE } from '../../lib/swarmLayout.js'
import { stateTone } from '../../lib/statusStyle.js'
import { useSecond } from '../../lib/useSwarm.js'

const FACE = 32
const ICON = { ok: IconCheckCircle, err: IconErrorFill, warn: IconAlertCircle, waiting: IconAlertCircle }
const same = (a, b) => a.data.sig === b.data.sig && a.data.onPick === b.data.onPick
const pickOf = (s) => ({ type: 'session', id: s.id, instance: s.instance, item: s.item.id })
// 세션 하나를 한 줄로 — 툴팁과 화면 읽기가 말한다
const spokenOf = (s, name) => [s.item.title, name, sessionState(s).word, s.mark].filter(Boolean).join(', ')

/** 상태 하나 — 도는 중은 도는 호, 끝남은 체크, 실패는 채운 느낌표, 한도는 빈 느낌표, 멈춤 · 아직은 빈 원. 색이 없어도 모양으로 갈린다. */
function Glyph({ tone }) {
  const Icon = ICON[tone]
  return (
    <span className="swarm-glyph" data-tone={tone} aria-hidden="true">
      {tone === 'live' ? (
        <svg viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="6" /><path d="M8 2a6 6 0 0 1 6 6" /></svg>
      ) : Icon ? <Icon size={16} strokeWidth={2} /> : <svg viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="5" /></svg>}
    </span>
  )
}

/** 지도의 카드 한 장 — 얼굴 · 이름 · 사실 하나. 카드를 덮는 단추 하나가 누름을 받는다. `children` 은 머리 아래에 이어진다(줄 선 조각). */
function Card({ face, name, end = null, picked, ghost = false, state, onOpen, label, testId, children = null, after = null, ...rest }) {
  return (
    <div className="swarm-card" data-state={state} data-ghost={ghost || undefined} data-picked={picked || undefined}>
      <div className="swarm-head" data-testid={testId} {...rest}>
        {face}
        <span className="min-w-0 flex-1">
          <span className="swarm-name">{name}</span>
          <span className="swarm-fact">{children}</span>
        </span>
        {end}
        <button type="button" onClick={onOpen} aria-label={label} title={label} className="absolute inset-0 rounded-[inherit]" />
      </div>
      {after}
    </div>
  )
}

// 코디네이터 — 하는 일이 있을 때만 그 일을 말하고, 아니면 무엇을 맡았는지(Orchestrator)만 말한다. 몇으로 나눴는지는 머리의 셈과 줄 선 조각이 말한다
function DeskNode({ data }) {
  const { desk, agent, state, line, plan, picked, onPick, queue } = data
  const busy = state === 'running' || state === 'failed'
  return (
    <Card state={state} picked={picked} testId="swarm-desk" name={desk?.agent_name || 'Orchestrator'} onOpen={() => onPick({ type: 'desk' })}
      label={plan ? 'Orchestrator: team settings' : 'Orchestrator: how the work was split'}
      face={<AgentAvatar agent={agent} agentRef={desk?.agent} size={FACE} />} end={busy ? <Glyph tone={stateTone(state)} /> : null}
      after={queue?.length ? <Queue {...data} /> : null}>
      <span className="truncate">{busy ? line : 'Orchestrator'}</span>
    </Card>
  )
}

// 줄 선 조각 — 코디네이터 카드의 아래쪽에 이어지는 목록. 한 줄이 조각 하나이고 누르면 그 조각이 열린다
function Queue({ queue, over, piece, onPick, onMore }) {
  const open = queue.filter((i) => i.state === 'ready' || i.state === 'waiting').length
  const rest = queue.length - QUEUE.rows
  return (
    <div className="swarm-queue" data-testid="swarm-queue" style={{ paddingBottom: QUEUE.pad }}>
      <div className="flex items-center" style={{ height: QUEUE.head }}>
        <span className="font-medium text-ink">{!open ? 'Not run' : over ? 'Not finished' : 'Up next'}</span>
        <span className="ml-auto tabular-nums">{many(open || queue.length)}</span>
      </div>
      {queue.slice(0, QUEUE.rows).map((i) => (
        <button key={i.id} type="button" onClick={() => onPick({ type: 'piece', id: i.id })} style={{ height: QUEUE.row }} data-testid="swarm-queued" data-piece={i.id} data-state={i.state}
          title={[i.title, said(i.reason) || pieceState(i, over).word].filter(Boolean).join(' · ')} aria-pressed={piece === i.id}>
          <Glyph tone={pieceState(i, over).tone} />
          <span className="truncate">{i.title}</span>
        </button>
      ))}
      {rest > 0 && <button type="button" onClick={onMore} style={{ height: QUEUE.row }}><span className="swarm-glyph" />{many(rest)} more</button>}
    </div>
  )
}

function MergeNode({ data }) {
  const { state, line, collect, plan, picked, onPick } = data
  return (
    <Card state={state} ghost={state === 'idle' && !plan} picked={picked} testId="swarm-merge" name={collect ? 'Collect results' : 'Merge results'} onOpen={() => onPick({ type: 'merge' })}
      label={plan ? 'Results: team settings' : 'How the results come together'}
      face={<span className="swarm-emblem" aria-hidden="true"><IconMerge size={16} /></span>} end={state !== 'idle' ? <Glyph tone={stateTone(state)} /> : null}>
      <span className="truncate">{line}</span>
    </Card>
  )
}

// 에이전트 — 얼굴 · 이름 · 계정에 남은 양. 끝난 스웜에서는 남은 양이 옛 수라 실제로 돈 모델(`ran`)이 선다. 몇이 도는지는 오른쪽의 타일이 말하고, 모델 · 권한 같은
// 나머지는 누르면 옆 칸이 말한다(D764 — 이름과 사실 하나)
const SeatNode = memo(function SeatNode({ data }) {
  const { seat, lane, ran, agent, modelLabel, picked, onPick } = data
  const now = useSecond(lane?.state === 'cooling')
  const quota = ran ? { percent: null, text: ran } : quotaOf(lane)
  const note = said(seat.closed) || laneNote(lane, now)?.text || ''
  return (
    <Card state={seat.error ? 'failed' : undefined} end={seat.error ? <Glyph tone="err" /> : null} picked={picked} testId="swarm-seat" data-seat={seat.id} data-active={seat.active} name={seatName(seat)}
      onOpen={() => onPick({ type: 'seat', id: seat.id })} label={[seatName(seat), modelLabel].filter(Boolean).join(' · ')}
      face={seat.loose ? null : <AgentAvatar agent={agent} agentRef={seat.agent} size={FACE} />}>
      {note ? <span className="truncate">{note}</span> : (
        <>
          {quota.percent !== null && <UsageBar percent={100 - quota.percent} mode="left" severity={quota.percent <= 10 ? 'critical' : 'normal'} track="swarm-track" className="w-12" height="h-1" />}
          <span className="truncate tabular-nums">{quota.text || modelLabel}</span>
        </>
      )}
      {seat.specialist && <span className="ml-auto shrink-0" data-testid="swarm-specialist">Specialist</span>}
    </Card>
  )
}, same)

// 세션 하나 — 조각의 이름과 지금 상태. 작은 판은 이름만 남는다(나머지는 툴팁과 옆 칸이 말한다)
const SessionNode = memo(function SessionNode({ data }) {
  const { session: s, density, name, picked, kin, onPick } = data
  const running = s.state === 'running'
  const now = useSecond(running && density === 'full')
  const look = sessionState(s)
  const title = s.item.title
  const spoken = spokenOf(s, name)
  return (
    <button type="button" className="swarm-tile" title={density === 'full' ? title : spoken} aria-label={spoken} onClick={() => onPick(pickOf(s))}
      data-testid="swarm-session" data-instance={s.instance} data-state={s.state} data-density={density} data-marked={!!s.mark || undefined} data-picked={picked || undefined} data-kin={kin || undefined}>
      <Glyph tone={look.tone} />
      <span className="min-w-0 flex-1">
        <span className="swarm-piece">{title}</span>
        {density === 'full' && s.mark && <span className="swarm-mark">{s.mark}</span>}
      </span>
      {density === 'full' && <span className="swarm-time">{s.state === 'ok' || running ? sessionTime(s, now) : look.word}</span>}
    </button>
  )
}, same)

// 점 판 — 에이전트 하나가 한 일 전부를 그림 한 장으로. 단추는 하나이고 누른 자리의 세션이 열린다(점마다 단추를 세우면 만 개에서 화면이 멎는다).
// 도는 점은 제 판에 따로 서서 숨 쉬듯 깜박인다 — 끝난 점 수천을 다시 칠하지 않는다. 글쇠판으로 열면 그 에이전트의 칸이 열리고, 거기 목록에서 찾는다
const FieldNode = memo(function FieldNode({ data }) {
  const { seat, name, sessions, cols, tile, picked, kin, onPick } = data
  const over = useRef(null)                                 // 포인터가 선 칸 — 움직일 때마다 다시 그리지 않고 직접 옮긴다
  const plates = useMemo(() => fieldDots({ sessions, cols, tile }), [sessions, cols, tile])
  const spot = (i) => { const c = fieldCell(data, i); return { left: `${c.x}px`, top: `${c.y}px`, width: `${c.w}px`, height: `${c.h}px` } }
  const under = ({ currentTarget: el, clientX, clientY }) => {
    const seen = el.getBoundingClientRect()                 // 지도를 줄여 보고 있으면 화면의 px 과 판의 px 이 다르다
    return fieldHit(data, ((clientX - seen.left) * el.offsetWidth) / seen.width, ((clientY - seen.top) * el.offsetHeight) / seen.height)
  }
  const follow = (event) => {
    const i = under(event)
    over.current.hidden = i < 0
    event.currentTarget.title = i < 0 ? '' : spokenOf(sessions[i], name)
    if (i >= 0) Object.assign(over.current.style, spot(i))
  }
  const open = (event) => {
    const i = event.detail ? under(event) : -1
    onPick(!event.detail ? { type: 'seat', id: seat.id, tab: 'overview' } : i < 0 ? null : pickOf(sessions[i]))
  }
  const marked = kin ? sessions.flatMap((s, i) => (s.item.id === kin ? [{ s, i }] : [])) : []
  const layer = (live) => plates.flatMap((plate, n) => Object.entries(plate).map(([tone, d]) => ((tone === 'live') === live ? <path key={`${n}:${tone}`} d={d} data-tone={tone} /> : null)))
  return (
    <button type="button" className="swarm-field" style={{ '--dot': tile.w }} aria-label={`${name}: ${tallyText(sessions)}`} onPointerMove={follow} onPointerLeave={() => { over.current.hidden = true }} onClick={open}
      data-testid="swarm-field" data-seat={seat.id} data-count={sessions.length}>
      <svg aria-hidden="true">{layer(false)}</svg>
      <svg aria-hidden="true" className="swarm-field-live">{layer(true)}</svg>
      <span ref={over} className="swarm-cell" hidden />
      {marked.map(({ s, i }) => <span key={s.id} className="swarm-cell" style={spot(i)} data-picked={s.id === picked || undefined} data-kin={s.id !== picked || undefined} />)}
    </button>
  )
}, (a, b) => ['name', 'cols', 'tile', 'picked', 'kin', 'onPick'].every((k) => a.data[k] === b.data[k])
  && a.data.sessions.length === b.data.sessions.length && a.data.sessions.every((s, i) => s === b.data.sessions[i]))

const LaneNode = () => <div className="swarm-lane" />

const MoreNode = ({ data }) => (
  <button type="button" onClick={data.onExpand} data-testid="swarm-more-seats" className="swarm-slot">
    {data.seats.length} more {data.seats.length === 1 ? 'agent' : 'agents'} standing by
  </button>
)

const AddNode = ({ data }) => (
  <button type="button" onClick={() => data.onPick({ type: 'add' })} data-testid="swarm-add-agent" className="swarm-slot">
    <IconPlus size={14} />Add agent
  </button>
)

export const swarmNodeTypes = { lane: LaneNode, desk: DeskNode, merge: MergeNode, seat: SeatNode, session: SessionNode, field: FieldNode, more: MoreNode, add: AddNode }
