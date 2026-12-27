// 실행의 대화 보기(D790) - 왼쪽에서 에이전트 하나를 고르면 오른쪽에 그의 대화가 선다. 여러 창을 동시에 늘어놓지 않는다. 고르지 않으면 지금 일하는 에이전트를 따라간다.
// 하위 에이전트는 띄운 에이전트의 아래에, 스웜(D765)이 부린 세션은 코디네이터의 아래에 선다. 좁은 자리(760px 아래)에서는 목록이 머리의 이름 단추로 들어간다.
import { useEffect, useMemo, useRef, useState } from 'react'
import EmptyState from '../EmptyState.jsx'
import HarnessLogo from '../HarnessLogo.jsx'
import RunningArc from '../RunningArc.jsx'
import ListRow, { moveListFocus } from '../layout/ListRow.jsx'
import { elapsedText } from '../../lib/chatStatus.js'
import { statusLabel } from '../../lib/format.js'
import { useLiveRegistry, useLiveRuns } from '../../lib/liveData.js'
import { crewRows, followedStep, sessionRows, sessionWork, swarmRows, timeSpent } from '../../lib/stepSessions.js'
import { stateTone } from '../../lib/statusStyle.js'
import { hasSwarm, many, swarmTick } from '../../lib/swarm.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import { useSecond, useSwarmDocs } from '../../lib/useSwarm.js'
import { nowText, workRows } from '../../lib/workRows.js'
import { SessionFace } from './SessionThread.jsx'
import SessionView from './SessionView.jsx'
import { useNodeTalk } from './useNodeTalk.js'
import { IconCheck, IconChevronRight } from '../icons.jsx'

const SHORT = 8                    // 한 묶음(하위 에이전트 · 스웜의 세션)에서 먼저 보이는 줄
const CROWD = 40                   // 스웜에서 함께 도는 세션은 이만큼까지 바로 선다
const PAGE = 200                   // 접힌 것을 펴면 한 번에 서는 줄 - 세션이 수천인 스웜(D851)에서도 화면이 멎지 않는다
const BUSY = new Set(['running', 'waiting', 'usage_limited'])      // 끝나지 않은 상태 - 끝난 것은 조용하다
const NONE = []

// 줄의 오른쪽 끝 - 도는 호와 지난 시간, 볼 일이 있으면 그 낱말, 잘 끝났으면 걸린 시간이다. 얼굴에는 아무것도 얹지 않는다
function Trail({ row, spent, now }) {
  const { state, since } = row.info
  if (state === 'waiting') return <span className="session-state text-ink">Needs you</span>
  if (stateTone(state) === 'err') return <span className="text-err">{statusLabel(state)}</span>
  if (['usage_limited', 'stopped', 'skipped'].includes(state)) return statusLabel(state)
  const from = state === 'running' ? spent?.since ?? (Date.parse(since) || now) : now
  const seconds = row.kind === 'human' ? 0 : (spent?.seconds || 0) + (now - from) / 1000
  const time = seconds >= 1 ? elapsedText(seconds) : ''
  return state === 'running' ? <span className="session-state"><RunningArc label="Working" />{time}</span> : time
}

function Step({ row, now, open, path, work, spent, live, agent, onPick }) {
  const { state } = row.info
  const running = live && state === 'running'
  const [all, setAll] = useState(false)
  const agents = row.kind === 'agent' && (open || running) ? work.subagentsOf(row.id, running).filter((sub) => open || sub.live) : NONE
  const shown = all ? agents : agents.slice(-SHORT)
  return (
    <>
      <ListRow face={<SessionFace row={row} agent={agent} size={28} />} title={row.title} current={open && !path.length}
        meta={(running && nowText(workRows(work.latest(row.id), { live: true }))) || (row.agent === row.title ? '' : row.agent)}
        trail={<Trail row={row} spent={spent.get(row.id)} now={now} />}
        onClick={() => onPick(row.id, [])} testId="session-row" data-node={row.id} data-state={state} />
      {agents.length > shown.length && <button type="button" className="work-line sessions-more" onClick={() => setAll(true)}>{agents.length - shown.length} earlier</button>}
      {shown.map((sub) => (
        <ListRow key={sub.key} data-nested="" face={<HarnessLogo agent={agent} size={16} />} title={<>{sub.verb} <span className="text-dim">{sub.target}</span></>} current={open && path[0] === sub.key}
          trail={sub.state === 'failed' ? <span className="text-err">Failed</span> : sub.live && sub.startedAt != null ? elapsedText((now - sub.startedAt) / 1000) : null}
          onClick={() => onPick(row.id, [sub.key])} testId="session-subagent" data-state={sub.state} />
      ))}
    </>
  )
}

// 접힌 줄들 - 누르면 펴지고, 길면 이백 줄씩 이어 선다. 고른 세션은 접혀 있어도 보인다
function Folded({ rows, word, shownId, step, testId }) {
  const [count, setCount] = useState(0)
  if (!rows.length) return null
  const rest = rows.length - count
  return (
    <>
      <button type="button" className="work-line sessions-rest" aria-expanded={count > 0} data-testid={testId} onClick={() => setCount((n) => (n ? 0 : PAGE))}>
        {many(rows.length)} {word}<IconChevronRight size={12} className={count ? 'work-chevron work-chevron-open' : 'work-chevron'} />
      </button>
      {rows.filter((row, i) => i < count || row.id === shownId).map(step)}
      {count > 0 && rest > 0 && <button type="button" className="work-line sessions-rest" onClick={() => setCount((n) => n + PAGE)}>Show {many(Math.min(rest, PAGE))} more</button>}
    </>
  )
}

// 스웜이 부린 세션은 수천이 될 수 있다 - 도는 것이 먼저 서고 끝난 것은 그 아래 한 줄로 접힌다. 다 끝났으면 처음 몇이 보인다
const crowdOf = (rows) => {
  const busy = rows.filter((row) => BUSY.has(row.info.state))
  const over = rows.filter((row) => !BUSY.has(row.info.state))
  return busy.length ? { first: busy.slice(0, CROWD), busy: busy.slice(CROWD), over } : { first: over.slice(0, SHORT), busy: [], over: over.slice(SHORT) }
}
function Crew({ rows, shownId, step }) {
  const { first, busy, over } = useMemo(() => crowdOf(rows), [rows])
  return (
    <>
      {first.map(step)}
      <Folded rows={busy} word="more working" shownId={shownId} step={step} testId="sessions-busy" />
      <Folded rows={over} word={BUSY.has(first[0]?.info.state) ? 'finished' : 'more'} shownId={shownId} step={step} testId="sessions-more" />
    </>
  )
}

/** `query` 는 사람이 이 실행에 맡긴 글이다 - 첫 단계의 대화가 그것으로 시작한다. 주지 않으면 run 기록이나 도는 run 의 목록에서 읽는다.
 *  `asked` 는 바깥에서 고른 단계 `{step}` 다(null 이면 따라간다) - 새 객체가 올 때마다 그리로 옮긴다. `action` 은 대화의 머리 끝에 설 단추다 */
export default function RunSessions({ structure, events = [], runDetail = null, runId = null, live = false, roster = [], query = '', asked = null, action = null }) {
  const { models } = useLiveRegistry()
  const steps = useMemo(() => sessionRows(structure, events, runDetail, roster, models), [structure, events, runDetail, roster, models])
  const swarming = useMemo(() => hasSwarm(structure, runDetail, events), [structure, runDetail, events])
  const { docs } = useSwarmDocs(runId, { live, tick: swarmTick(events), paused: !swarming })
  const crews = useMemo(() => (docs || []).map((doc) => ({ doc, key: `${doc.node}~${doc.iteration || 1}`, rows: swarmRows(doc, events, runDetail) })), [docs, events, runDetail])
  const rows = useMemo(() => [...steps, ...crews.flatMap((crew) => crew.rows)], [steps, crews])
  const work = useMemo(() => sessionWork(events), [events])
  const spent = useMemo(() => timeSpent(events, runDetail, crews.flatMap((crew) => crew.rows)), [events, runDetail, crews])
  const [picked, setPicked] = useState(null)                  // null 이면 지금 일하는 에이전트를 따라간다
  const [path, setPath] = useState([])                        // 연 하위 에이전트 - 바깥부터의 열쇠
  const [reading, setReading] = useState(false)
  const shown = useRef(null)
  const menu = useContextMenu()
  const talkTo = useNodeTalk({ runId, events })
  const has = (id) => rows.some((row) => row.id === id)
  const followed = followedStep(rows, shown.current)
  // 위로 올려 읽는 중이거나 하위 에이전트를 보는 중이면 다른 에이전트로 옮기지 않는다
  const shownId = has(picked) ? picked : (reading || path.length > 0) && has(shown.current) ? shown.current : followed
  useEffect(() => { shown.current = shownId }, [shownId])
  useEffect(() => { setPicked(asked?.step ?? null); setPath([]) }, [runId, asked])
  const liveRuns = useLiveRuns(live && !query)
  const task = query || runDetail?.query || liveRuns.find((run) => run.run_id === runId)?.query || ''
  const now = useSecond(rows.some((r) => r.info.state === 'running'))
  const row = rows.find((r) => r.id === shownId) || null
  if (!row) return <EmptyState className="h-full" title="No agents in this run" testId="sessions-empty" />
  const agentOf = (r) => roster.find((a) => a.id === (r.info.agent_id || r.node.agent_ref)) || null
  const pick = (id, next = []) => { setPicked(id === followed && !next.length ? null : id); setPath(next); setReading(false) }
  const step = (r) => <Step key={r.id} row={r} now={now} open={r.id === row.id} path={path} work={work} spent={spent} live={live} agent={agentOf(r)} onPick={pick} />
  const own = crews.filter((crew) => crew.doc.node === row.id)
  // 좁은 자리의 고르기 - 스웜이 크면 목록처럼 도는 것부터 이백까지다
  const near = rows.length > PAGE ? [...steps, ...crews.flatMap((crew) => { const { first, busy, over } = crowdOf(crew.rows); return [...first, ...busy, ...over] })].slice(0, PAGE) : rows
  const items = near.map((r) => ({ id: r.id, label: r.title, icon: r.id === row.id ? IconCheck : undefined, onSelect: () => pick(r.id) }))
  return (
    <div className="sessions" data-testid="run-sessions" data-following={picked == null ? 'true' : undefined}>
      <nav className="sessions-list" aria-label="Agents in this run" onKeyDown={moveListFocus} data-testid="session-list">
        {steps.map((r) => [step(r), ...crews.filter((crew) => crew.doc.node === r.id).map((crew) => <Crew key={crew.key} rows={crew.rows} shownId={row.id} step={step} />)])}
        {crews.filter((crew) => !steps.some((r) => r.id === crew.doc.node)).map((crew) => <Crew key={crew.key} rows={crew.rows} shownId={row.id} step={step} />)}
      </nav>
      <SessionView row={row} rows={rows} path={path} onPath={(next) => pick(row.id, next)} work={work} structure={structure} events={events} runDetail={runDetail} runId={runId} live={live} roster={roster} query={task} talk={talkTo(row.id)} action={action}
        crewOf={own.length ? (iteration) => crewRows((own.find((crew) => (crew.doc.iteration || 1) === iteration) || own.at(-1)).rows) : null}
        onPick={pick} onReading={setReading} pick={menu.buttonProps(items, 'steps', { align: 'start' })} />
      {menu.element}
    </div>
  )
}
