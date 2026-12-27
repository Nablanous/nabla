// 스웜 지도의 옆 칸(D765) — 지도에서 누른 하나가 누구이고 무엇을 하는가. 세션을 하나씩 열어 보지 않아도 여기서 다 읽힌다.
//
//   세션(타일)    맡은 조각 · 결과 · 나눈 부분들(D852) · 시도 / 그 세션의 출력과 대화 / 스킬 · 도구 / 안에서 도는 하위 에이전트
//   에이전트      무엇을 하는 에이전트인가 · 계정에 남은 양과 한꺼번에 돌릴 수 · 맡았던 세션들 / 스킬 · 도구
//   코디네이터    어떻게 나눴나 / 조각 전부 / 세션 / 스킬 · 도구
//   합치기        끝났다고 볼 조건을 채웠나 · 결과를 어떻게 모으나 · 함께 남긴 파일(답에 다 싣지 못한 결과 전부, D851) / 세션
//   줄 선 조각    무엇을 할 일인가 · 무엇을 기다리나
//
// 고른 탭은 다른 카드를 눌러도 남는다 — 여러 에이전트의 같은 칸을 차례로 견주어 볼 수 있게. 값이 없는 묶음은 그리지 않는다(D764).
// 값은 장부 문서와 노드 카드(`GET …/nodes/{node}/card`)에서 온다.
import { useMemo, useState } from 'react'
import AgentAvatar from '../AgentAvatar.jsx'
import ErrorLine from '../ErrorLine.jsx'
import IconButton from '../IconButton.jsx'
import Markdown from '../Markdown.jsx'
import { ArtifactList } from '../NodePanel.jsx'
import RunningArc from '../RunningArc.jsx'
import SearchField from '../SearchField.jsx'
import SegTabs from '../SegTabs.jsx'
import { SkeletonLines } from '../Skeleton.jsx'
import StateWord from '../StateWord.jsx'
import { UsageBar } from '../UsageParts.jsx'
import { AgentCard, KitSection, NoCard, SubagentList } from '../node/AgentKit.jsx'
import { IconFile, IconX } from '../icons.jsx'
import SessionView from '../session/SessionView.jsx'
import { useNodeTalk } from '../session/useNodeTalk.js'
import { elapsedText } from '../../lib/chatStatus.js'
import { fmtResetTime, fmtTokens } from '../../lib/format.js'
import { SWARM_LIMITS } from '../../lib/orchestration.js'
import { sessionWork, swarmRows } from '../../lib/stepSessions.js'
import { stateTone } from '../../lib/statusStyle.js'
import {
  attemptState, canCancel, canRetry, cardNodeOf, deskOf, doubtOf, doubtsOf, doubtsTitle, goalOf, isJoined, isOver, itemById, laneById, laneNote, leftOut, mainSession, many, mergeOf, partsOf, pieceState, pointState, quotaOf,
  said, seatById, seatName, sentBack, sessionById, sessionsOf, sessionsOfItem, sessionsOfSeat, sessionState, sessionTime, taskBody, treeOf,
} from '../../lib/swarm.js'
import { ranLabel, swarmModelLabel } from '../../lib/swarmLabels.js'
import { useNodeCard, useSecond, useSwarmPiece } from '../../lib/useSwarm.js'

const Say = ({ children }) => <p className="text-sm text-dim">{children}</p>
const Prose = ({ children }) => <p className="whitespace-pre-wrap text-sm leading-relaxed text-mut">{children}</p>
const Written = ({ children }) => <div className="[&>.markdown]:text-sm"><Markdown skipHtml>{children}</Markdown></div>      // 코디네이터가 쓴 글
const pickSession = (s) => ({ type: 'session', id: s.id, instance: s.instance, item: s.item.id })

// 긴 글은 여섯 줄까지 — 나머지는 눌러 편다
function Fold({ text }) {
  const [open, setOpen] = useState(false)
  const long = text.length > 420 || text.split('\n').length > 6
  return (
    <div>
      <p className={`whitespace-pre-wrap text-sm leading-relaxed text-mut ${long && !open ? 'line-clamp-6' : ''}`}>{text}</p>
      {long && <button type="button" className="link-btn mt-1 text-xs" onClick={() => setOpen((o) => !o)}>{open ? 'Show less' : 'Show all'}</button>}
    </div>
  )
}

// 긴 목록 — 스물이 넘으면 찾기 칸이 서고 한 번에 이백 줄씩 선다. 조각이 수천인 스웜에서도 하나를 찾아 들어가고, 화면은 보이는 만큼만 그린다(D851). `words` 는 한 줄을 찾을 때 견주는 글이다
const [FIND_FROM, PAGE] = [20, 200]
function LongList({ rows, words, find, children, testId }) {
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(PAGE)
  const asked = query.toLowerCase().split(/\s+/).filter(Boolean)
  const found = asked.length ? rows.filter((row) => { const text = words(row).toLowerCase(); return asked.every((word) => text.includes(word)) }) : rows
  const rest = found.length - page
  return (
    <>
      {rows.length > FIND_FROM && <SearchField label={find} placeholder={find} value={query} onChange={(text) => { setQuery(text); setPage(PAGE) }} className="mb-2" data-testid="swarm-find" />}
      <div className="-mx-1.5" data-testid={testId}>{found.slice(0, page).map(children)}</div>
      {!found.length && <Say>No matches</Say>}
      {rest > 0 && <button type="button" className="link-btn mt-1 text-xs" onClick={() => setPage((n) => n + PAGE)} data-testid="swarm-list-more">Show {many(Math.min(rest, PAGE))} more of {many(rest)}</button>}
    </>
  )
}
// 서버가 처음 몇만 보낸 목록의 끝 — 몇이 더 있는지 말한다
const Beyond = ({ shown, total }) => (total > shown ? <li className="text-dim">and {many(total - shown)} more</li> : null)

function Head({ face, title, mark = '', sub = '', why = [], tone = null, line = '', note = '', onClose }) {
  return (
    <div className="flex items-start gap-3 px-4 pt-4">
      {face}
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-baseline gap-2">
          <h2 className="truncate text-base font-semibold text-ink" title={title} data-testid="swarm-panel-title">{title}</h2>
          {mark && <span className="shrink-0 text-xs text-mut" data-testid="swarm-panel-mark">{mark}</span>}
        </div>
        {sub && <div className="truncate text-xs text-dim" title={why.length ? why.join('\n') : sub} data-testid="swarm-panel-sub">{sub}</div>}
        {line && (
          <div className="mt-1 flex min-w-0 items-center gap-1.5 text-xs" data-testid="swarm-panel-state">
            <StateWord tone={tone} className="tabular-nums" title={line}>{line}</StateWord>
            {note && <span className="shrink-0 text-dim">{note}</span>}
          </div>
        )}
      </div>
      <IconButton label="Close" icon={IconX} size="md" onClick={onClose} className="shrink-0" />
    </div>
  )
}

// 이 계정이 한꺼번에 돌리는 수의 천장(D850) — 비우면 기본이고 그 수가 자리 글로 선다. 모든 스웜에 걸리고 도는 중에도 바로 바뀐다. Enter 를 누르거나 칸을 떠나면 보낸다
function AccountMost({ lane, onAccount }) {
  const [low, high] = SWARM_LIMITS.max_workers
  const saved = lane.most_chosen ? String(lane.most) : ''
  const [draft, setDraft] = useState(null)        // 사람이 친 수 — 앞에 보낸 것의 답이 늦게 와도 지우지 않는다
  const commit = async (e) => {
    const next = draft === null || e.target.validity.badInput ? saved : draft && String(Math.min(high, Math.max(low, Math.round(Number(draft)))))
    setDraft(next === saved ? null : next)
    if (next === saved) return
    await onAccount(lane.id, next ? Number(next) : null)
    setDraft((now) => (now === next ? null : now))
  }
  return (
    <label className="mt-2 flex items-center justify-between gap-3 text-xs text-mut" title="The most agents this account runs at the same time, in every swarm">Agents at once
      <input type="number" className="input w-24" min={low} max={high} value={draft ?? saved} placeholder={lane.most_chosen ? 'Default' : String(lane.most)} data-testid="swarm-account-most"
        onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} />
    </label>
  )
}

// 계정 하나를 이 스웜에서 빼고 다시 쓴다(D850) — 도는 것은 제 답을 낸다. 시험(D806)은 답마다 계정이 정해져 있어 뺄 수 없다
function AccountUse({ lane, control, busy }) {
  return (
    <button type="button" className="btn-secondary btn-sm mt-2" disabled={busy} data-testid="swarm-account-use" title={lane.aside ? undefined : 'Running pieces finish. New ones go to your other accounts.'}
      onClick={() => control(lane.aside ? 'use' : 'leave_out', { account: lane.id })}>{lane.aside ? 'Use again' : 'Leave out of this swarm'}</button>
  )
}

// 계정 — 창마다 남은 양. 되돌아오는 때는 툴팁이 말한다
function Account({ doc, lane, now, onAccount, control, busy }) {
  if (!lane) return null
  const note = laneNote(lane, now)
  const windows = lane.windows || []
  return (
    <KitSection title={lane.label || 'Account'} right={windows.length ? null : <span className="text-xs text-dim">{quotaOf(lane).text}</span>} testId="swarm-account">
      {note && <p className="text-xs text-mut">{note.text}</p>}
      {windows.map((w) => (
        <div key={w.label} className="grid grid-cols-[4rem_1fr_3.5rem] items-center gap-3 py-0.5 text-xs text-dim tabular-nums" title={w.resets_at ? `Resets ${fmtResetTime(w.resets_at)}` : undefined}>
          <span className="truncate">{w.label}</span>
          <UsageBar percent={w.used_percent || 0} mode="left" severity={(w.used_percent || 0) >= 90 ? 'critical' : 'normal'} className="w-full" height="h-1" />
          <span className="text-right">{Math.round(100 - (w.used_percent || 0))}% left</span>
        </div>
      ))}
      {onAccount && lane.most > 0 && <AccountMost key={lane.id} lane={lane} onAccount={onAccount} />}
      {doc.live && !isOver(doc) && !doc.spec?.exam && doc.lanes.length > 1 && <AccountUse lane={lane} control={control} busy={busy} />}
    </KitSection>
  )
}

const SessionLine = ({ session, name, now, onPick, picked = false }) => {
  const look = sessionState(session)
  const timed = !session.mark && ['ok', 'running'].includes(session.state)
  return (
    <button type="button" aria-current={picked || undefined} data-testid="swarm-session-line" onClick={() => onPick(pickSession(session))}
      className={`flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left text-sm hover:bg-hover ${picked ? 'bg-panel2' : ''}`}>
      <span className="min-w-0 truncate text-ink">{name}</span>
      {session.state === 'running' && <RunningArc label={look.word} className="ml-auto" />}
      {timed
        ? <span className={`${session.state === 'running' ? '' : 'ml-auto '}shrink-0 text-xs text-dim tabular-nums`}>{session.state === 'ok' && <span className="sr-only">{look.word}</span>}{sessionTime(session, now)}</span>
        : <StateWord tone={look.tone} className="ml-auto shrink-0">{session.mark || look.word}</StateWord>}
    </button>
  )
}

function PieceButtons({ doc, item, control, busy, onPick }) {
  if (!doc.live || !item || (!canCancel(item) && !canRetry(item, doc))) return null
  return (
    <div className="mt-4 flex gap-2">
      {canRetry(item, doc) && <button type="button" className="btn-secondary btn-sm" disabled={busy} data-testid="swarm-piece-retry"
        onClick={async () => { if (await control('retry', { item: item.id })) onPick({ type: 'piece', id: item.id }) }}>Run again</button>}
      {canCancel(item) && <button type="button" className="btn-secondary btn-sm" disabled={busy} data-testid="swarm-piece-cancel" onClick={() => control('cancel', { item: item.id })}>Cancel piece</button>}
    </div>
  )
}

// 다른 조각으로 가는 줄 — 끝난 것이면 그 답을 낸 세션이 열린다
function PieceLink({ doc, item, onPick }) {
  const kept = sessionsOfItem(doc, item.id).find((s) => s.kept)
  return <button type="button" className="link-btn max-w-full truncate text-left text-sm" onClick={() => onPick(kept ? pickSession(kept) : { type: 'piece', id: item.id })}>{item.title}</button>
}

// 조각 하나의 줄 — 누가 맡았고 어디까지 왔나. `deep` 만큼 안으로 들어간다
const whoDid = (doc, item) => { const s = mainSession(doc, item.id); return s ? seatName(seatById(doc, s.seat)) : '' }
function PieceRow({ doc, item, deep = 0, onPick }) {
  const name = whoDid(doc, item)
  const look = pieceState(item, isOver(doc), doc)
  return (
    <button type="button" data-piece={item.id} data-state={item.state} data-deep={deep || undefined} style={deep ? { paddingLeft: `${0.375 + deep}rem` } : undefined}
      className="flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left hover:bg-hover" onClick={() => onPick({ type: 'piece', id: item.id })}>
      <span className="min-w-0 flex-1 truncate text-sm text-ink">{item.title}</span>
      {name && <span className="max-w-[40%] shrink-0 truncate text-xs text-dim">{name}</span>}
      {look.tone === 'live' ? <RunningArc label={look.word} /> : look.tone === 'ok' ? <span className="sr-only">{look.word}</span> : <StateWord tone={look.tone} className="shrink-0">{look.word}</StateWord>}
    </button>
  )
}

// 이 조각을 나눈 부분들(D852)
function Parts({ doc, item, onPick }) {
  const parts = partsOf(doc, item.id)
  if (!parts.length) return null
  return (
    <KitSection title="Split into" count={many(parts.length)} testId="swarm-parts">
      {isJoined(item) && <p className="mb-1 text-xs text-mut">Their results are joined in this order</p>}
      <LongList rows={parts} find="Find a part" words={(i) => `${i.title} ${whoDid(doc, i)} ${pieceState(i, isOver(doc), doc).word}`}>
        {(i) => <PieceRow key={i.id} doc={doc} item={i} onPick={onPick} />}
      </LongList>
    </KitSection>
  )
}

// 조각의 과제 · 어느 조각의 부분인가 · 기다린 것 — 세션과 줄 선 조각이 같이 쓴다
function PieceTask({ doc, item, piece, title, onPick }) {
  const needs = (item.needs || []).map((id) => itemById(doc, id)).filter(Boolean)
  const whole = itemById(doc, item.parent)
  const body = taskBody(item.title, piece?.task || item.task)
  return (
    <>
      <section className="mb-4" data-testid="swarm-piece">
        {title && <h3 className="text-sm font-medium text-ink">{title}</h3>}
        {body && <div className={title ? 'mt-1.5' : ''}><Fold text={body} /></div>}
        {piece?.accept && <p className="mt-2 text-sm text-dim">{piece.accept}</p>}
      </section>
      {whole && <KitSection title="Part of" testId="swarm-part-of"><PieceLink doc={doc} item={whole} onPick={onPick} /></KitSection>}
      {needs.length > 0 && (
        <KitSection title="Builds on" count={needs.length} testId="swarm-needs">
          <ul>{needs.map((n) => <li key={n.id}><PieceLink doc={doc} item={n} onPick={onPick} /></li>)}</ul>
        </KitSection>
      )}
    </>
  )
}

function Files({ files }) {
  if (!files?.length) return null
  return (
    <KitSection title="Files" count={files.length} testId="swarm-files">
      <ul>{files.map((f) => <li key={f} className="flex min-w-0 items-center gap-2 py-0.5 text-xs"><IconFile size={12} className="shrink-0 text-dim" /><span className="truncate font-mono text-mut" title={f}>{f}</span></li>)}</ul>
    </KitSection>
  )
}

// 끝까지 돌았지만 조각의 답은 아닌 세션이 한 일
const SIDE = { check: 'Passed', resolve: 'Conflict resolved', digest: 'Shortened the long results of its parts', split: 'Split it into smaller pieces' }
// 결과 — 이 시도의 답이 쓰였으면 그 글, 아니면 왜 안 쓰였나. 도는 중이거나 까닭이 머리의 상태와 같은 말이면 묶음이 없다
function Outcome({ session, piece, error }) {
  const { item } = session
  const why = said(session.reason)
  if (session.state === 'running' || (session.state !== 'ok' && (!why || why === attemptState(session.state).word))) return null
  let body
  if (session.kept) {
    const doubt = doubtOf(item) && item.reason && <p className="mb-2 text-sm text-warn">{said(item.reason)}</p>
    body = piece?.result ? <>{doubt}<Markdown>{piece.result}</Markdown></> : error ? <ErrorLine text="Couldn't load the result" raw={error.message} /> : piece ? <Say>Empty</Say> : <SkeletonLines rows={3} label="Loading the result" />
  } else if (session.kind === 'split' && session.state === 'ok' && !why && piece?.found) body = <Markdown>{piece.found}</Markdown>       // 나누기 전에 알아낸 것
  else if (session.state === 'ok') body = sentBack(session) || (session.kind === 'split' && why) ? <Prose>{why}</Prose> : <Say>{SIDE[session.kind] || 'Another try was used'}</Say>
  else body = <p className={`text-sm ${session.state === 'failed' ? 'text-err' : 'text-mut'}`}>{why}</p>
  return <KitSection title={session.state === 'ok' ? 'Result' : 'What happened'} testId="swarm-result">{body}</KitSection>
}

function SessionOverview({ runId, doc, session, control, busy, onPick, now }) {
  const { item } = session
  const { piece, error } = useSwarmPiece(runId, doc, item.id, `${item.state}:${item.chars}`)
  const tries = sessionsOfItem(doc, item.id)
  return (
    <>
      <PieceTask doc={doc} item={item} piece={piece} title={item.title} onPick={onPick} />
      <Outcome session={session} piece={piece} error={error} />
      <Parts doc={doc} item={item} onPick={onPick} />
      {session.kept && <Files files={piece?.files || item.files} />}
      {tries.length > 1 && (
        <KitSection title="Tries" count={tries.length} testId="swarm-tries">
          <div className="-mx-1.5">{tries.map((t) => <SessionLine key={t.id} session={t} name={seatName(seatById(doc, t.seat))} now={now} onPick={onPick} picked={t.id === session.id} />)}</div>
        </KitSection>
      )}
      <PieceButtons doc={doc} item={item} control={control} busy={busy} onPick={onPick} />
    </>
  )
}

// 그 세션의 대화(D790) - 실행의 대화 보기와 같은 몸이고, 하위 에이전트도 이 자리에서 열린다. 이름은 이 칸의 머리가 이미 말한다
function SessionTab({ runId, doc, node, events, runDetail, live, roster, onPick }) {
  const rows = useMemo(() => swarmRows(doc, events, runDetail), [doc, events, runDetail])
  const work = useMemo(() => sessionWork(events), [events])
  const [path, setPath] = useState([])
  const talkTo = useNodeTalk({ runId, events })
  const row = rows.find((r) => r.id === node)
  if (!row) return <Say>Not run yet</Say>
  const open = (id) => { const s = sessionsOf(doc).findLast((one) => one.instance === id); if (s) onPick(pickSession(s)) }
  return <SessionView bare row={row} rows={rows} path={path} onPath={setPath} onPick={open} work={work} structure={null} events={events} runDetail={runDetail} runId={runId} live={live} roster={roster} query={runDetail?.query || ''} talk={talkTo(node)} />
}

function SeatOverview({ doc, seat, now, onPick, onAccount, control, busy }) {
  const rows = sessionsOfSeat(doc, seat.id)
  return (
    <>
      {(seat.closed || seat.scope) && <Prose>{said(seat.closed) || seat.scope}</Prose>}
      <Account doc={doc} lane={laneById(doc, seat.lane)} now={now} onAccount={onAccount} control={control} busy={busy} />
      {rows.length > 0 && (
        <KitSection title="Sessions" count={many(rows.length)} testId="swarm-seat-sessions">
          <LongList rows={rows} find="Find a session" words={(s) => `${s.item.title} ${sessionState(s).word} ${s.mark}`}>
            {(s) => <SessionLine key={s.id} session={s} name={s.item.title} now={now} onPick={onPick} />}
          </LongList>
        </KitSection>
      )}
    </>
  )
}

// 상한을 넘어 받지 않은 조각들 — 수와 상한을 먼저 말하고 이름은 몇 개만, 나머지는 눌러 편다
const LEFT_SHOWN = 6
function LeftOut({ left }) {
  const [open, setOpen] = useState(false)
  const titles = open ? left.titles : left.titles.slice(0, LEFT_SHOWN)
  return (
    <KitSection title="Left out" count={many(left.count)} testId="swarm-left-out">
      {left.limit && <p className="mb-1 text-sm text-mut">This swarm takes up to {many(left.limit)} pieces</p>}
      <ul className="space-y-1 text-xs text-dim">{titles.map((t, i) => <li key={i} className="truncate" title={t}>{t}</li>)}{open && <Beyond shown={titles.length} total={left.count} />}</ul>
      {left.titles.length > LEFT_SHOWN && <button type="button" className="link-btn mt-1 text-xs" onClick={() => setOpen((o) => !o)}>{open ? 'Show less' : 'Show all'}</button>}
    </KitSection>
  )
}

function PlanOverview({ doc }) {
  const { approach, shared, merge } = doc.plan || {}
  const { calls = 0, tokens = 0 } = doc.usage || {}
  const notes = doc.notes || []
  const left = leftOut(doc)
  const suggested = doc.proposals || []
  return (
    <>
      {approach && <Written>{approach}</Written>}
      {!approach && doc.phase !== 'failed' && <Say>{doc.spec?.items ? 'You listed the pieces' : 'No plan yet'}</Say>}
      {shared && <KitSection title="Told to every agent"><Written>{shared}</Written></KitSection>}
      {merge && <KitSection title="Merge"><Written>{merge}</Written></KitSection>}
      {left && <LeftOut left={left} />}
      {calls > 0 && <KitSection title="Used"><p className="text-sm text-mut tabular-nums">{[`${many(calls)} ${calls === 1 ? 'call' : 'calls'}`, tokens ? `${fmtTokens(tokens)} tokens` : ''].filter(Boolean).join(' · ')}</p></KitSection>}
      {suggested.length > 0 && (
        <KitSection title="Suggested by the agents" count={many(doc.proposals_total ?? suggested.length)}>
          <ul className="space-y-1 text-sm text-mut">{suggested.map((p, i) => <li key={i}>{p.title || p.task}</li>)}<Beyond shown={suggested.length} total={doc.proposals_total} /></ul>
        </KitSection>
      )}
      {notes.length > 0 && (
        <KitSection title="Notes" count={many(doc.notes_total ?? notes.length)}>
          <ul className="space-y-1 text-xs text-mut">{notes.map((n, i) => <li key={i}>{n}</li>)}<Beyond shown={notes.length} total={doc.notes_total} /></ul>
        </KitSection>
      )}
    </>
  )
}

/** 조각 전부 — 지도에 다 펼치지 못하는 큰 스웜에서도 하나씩 찾아 들어가는 목록이다. 부분은 제 조각 바로 아래에 안으로 들어가 선다. */
function PieceList({ doc, onPick }) {
  const rows = treeOf(doc)
  if (!rows.length) return <Say>No pieces yet</Say>
  return (
    <LongList rows={rows} find="Find a piece" words={({ item }) => `${item.title} ${whoDid(doc, item)} ${pieceState(item, isOver(doc), doc).word}`} testId="swarm-piece-list">
      {({ item, deep }) => <PieceRow key={item.id} doc={doc} item={item} deep={deep} onPick={onPick} />}
    </LongList>
  )
}

// 끝났다고 볼 조건들(D808) — 채우지 못한 것은 까닭까지 말한다
function Goal({ points }) {
  return (
    <KitSection title="Goal" count={points.length} testId="swarm-goal-points">
      <ul className="space-y-1.5 text-sm">{points.map((g) => {
        const look = pointState(g)
        return (
          <li key={g.text} data-state={g.state} className="flex min-w-0 items-baseline gap-3">
            <span className="min-w-0 flex-1"><span className="text-ink">{g.text}</span>{g.why && g.state !== 'met' && <span className="block text-xs text-mut">{said(g.why)}</span>}</span>
            <StateWord tone={look.tone} className="shrink-0">{look.word}</StateWord>
          </li>
        )
      })}</ul>
    </KitSection>
  )
}

function MergeOverview({ doc, merge, files }) {
  const { code } = doc
  const goal = goalOf(doc)
  const doubts = merge.state === 'done' ? doubtsOf(doc) : []
  const parts = merge.calls.filter((c) => c.kind !== 'merge')
  const about = doc.spec?.merge === 'collect' ? '' : doc.plan?.merge
  return (
    <>
      {goal && <Goal points={goal.points} />}
      {about && (goal ? <KitSection title="Merge"><Written>{about}</Written></KitSection> : <Written>{about}</Written>)}
      {parts.length > 0 && (
        <KitSection title="Merged in parts" count={parts.length}>
          <ul>{parts.map((c, i) => (
            <li key={i} className="flex items-center gap-2 py-0.5 text-sm text-mut">Part {i + 1}
              {stateTone(c.state) === 'live' ? <RunningArc label="Working" className="ml-auto" /> : stateTone(c.state) === 'err' ? <StateWord tone="err" className="ml-auto">Failed</StateWord>
                : <span className="ml-auto text-xs text-dim tabular-nums">{c.ended_at && c.started_at ? elapsedText(c.ended_at - c.started_at) : ''}</span>}</li>
          ))}</ul>
        </KitSection>
      )}
      {doubts.length > 0 && (
        <KitSection title={doubtsTitle(doubts)} count={many(doubts.length)} testId="swarm-doubts">
          <LongList rows={doubts} find="Find a piece" words={(i) => `${i.title} ${i.reason || ''}`}>
            {(i) => <p key={i.id} className="px-1.5 py-0.5 text-sm text-mut" title={said(i.reason) || undefined}>{i.title}</p>}
          </LongList>
        </KitSection>
      )}
      {code?.branch && <KitSection title="Branch" testId="swarm-code"><p className="break-all font-mono text-xs text-ink">{code.branch}</p></KitSection>}
      {(code?.conflicts || []).length > 0 && (
        <KitSection title="Not combined" count={many(code.conflicts.length)}>
          <LongList rows={code.conflicts} find="Find a piece" words={(c) => `${itemById(doc, c.item)?.title || c.item} ${(c.files || []).join(' ')}`}>
            {(c, i) => <p key={i} className="px-1.5 py-0.5 text-sm text-mut" title={(c.files || []).join('\n') || undefined}>{itemById(doc, c.item)?.title || c.item}</p>}
          </LongList>
        </KitSection>
      )}
      {code?.left_out_total > 0 && <KitSection title="Files left out" count={many(code.left_out_total)}><ul className="font-mono text-xs text-mut">{(code.left_out || []).map((f, i) => <li key={i} className="truncate">{f}</li>)}</ul></KitSection>}
      {files.length > 0 && <KitSection title="Files" count={many(files.length)} testId="swarm-merge-files"><ArtifactList artifacts={files} /></KitSection>}
      {!goal && !about && !parts.length && !doubts.length && !code?.branch && !files.length && <Say>{merge.state === 'idle' ? 'Starts after the last piece' : merge.line}</Say>}
    </>
  )
}

const TABS = {
  session: ['overview', 'session', 'kit', 'subagents'], seat: ['overview', 'kit'], desk: ['overview', 'pieces', 'session', 'kit'], merge: ['overview', 'session'], piece: ['overview'],
}
const TAB_NAME = { overview: 'Overview', pieces: 'Pieces', session: 'Session', kit: 'Skills & tools', subagents: 'Subagents' }

export default function SwarmPanel({ runId, doc, pick, onPick, onClose, tab, onTab, events = [], runDetail = null, live = false, runDone = false, roster = [], models = [], control, onAccount, busy = false }) {
  const session = pick.type === 'session' ? sessionById(doc, pick.id) : null
  const seat = pick.type === 'seat' ? seatById(doc, pick.id) : session ? seatById(doc, session.seat) : null
  const item = pick.type === 'piece' ? itemById(doc, pick.id) : session?.item || null
  const desk = deskOf(doc, { runDone })
  const merge = mergeOf(doc, { runDone })
  const node = cardNodeOf(doc, pick)
  const state = session?.state || (pick.type === 'desk' ? desk.state : pick.type === 'merge' ? merge.state : '')
  const running = !runDone && state === 'running'
  const { card, error } = useNodeCard(runId, node, { running, stamp: state })
  const now = useSecond(running || (doc.lanes || []).some((l) => l.state === 'cooling'))

  const names = TABS[pick.type].filter((t) => t !== 'session' || node)
  const shown = names.includes(tab) ? tab : 'overview'
  const face = (id) => <AgentAvatar agent={(roster || []).find((a) => a.id === id) || null} agentRef={id} size={36} />
  const calls = card?.subagents?.total || 0

  let head
  if (seat) {
    const look = session ? sessionState(session) : null
    head = <Head face={face(seat.agent)} title={seatName(seat)} mark={seat.specialist ? 'Specialist' : ''} sub={ranLabel(seat, session, models)} why={session ? [] : seat.why || []} onClose={onClose}
      tone={look?.tone} line={session ? [look.word, sessionTime(session, now)].filter(Boolean).join(' · ') : ''} note={session?.mark === look?.word ? '' : session?.mark} />
  } else if (pick.type === 'piece' && item) {
    const look = pieceState(item, runDone || isOver(doc), doc)
    head = <Head title={item.title} tone={look.tone} line={said(item.reason) || look.word} onClose={onClose} />
  } else if (pick.type === 'merge') {
    head = <Head face={face(doc.desk?.agent)} title={doc.spec?.merge === 'collect' ? 'Collect results' : 'Merge results'} tone={stateTone(merge.state)} line={merge.line} onClose={onClose} />
  } else {
    head = <Head face={face(doc.desk?.agent)} title={doc.desk?.agent_name || 'Orchestrator'} mark="Orchestrator" sub={swarmModelLabel(doc.desk, models)} why={doc.desk?.why || []}
      tone={stateTone(desk.state)} line={desk.line} onClose={onClose} />
  }

  const body = {
    session: () => <SessionTab key={node} runId={runId} doc={doc} node={node} events={events} runDetail={runDetail} live={live} roster={roster} onPick={onPick} />,
    kit: () => <AgentCard card={card} error={error} defined={pick.type !== 'session'} />,
    subagents: () => (card ? <SubagentList card={card} /> : <NoCard error={error} />),
    pieces: () => <PieceList doc={doc} onPick={onPick} />,
    overview: () => (session ? <SessionOverview runId={runId} doc={doc} session={session} control={control} busy={busy} onPick={onPick} now={now} />
      : seat ? <SeatOverview doc={doc} seat={seat} now={now} onPick={onPick} onAccount={doc.live && !runDone ? onAccount : null} control={control} busy={busy} />
        : pick.type === 'piece' && item ? <><PieceTask doc={doc} item={item} onPick={onPick} /><Parts doc={doc} item={item} onPick={onPick} /><PieceButtons doc={doc} item={item} control={control} busy={busy} onPick={onPick} /></>
          : pick.type === 'merge' ? <MergeOverview doc={doc} merge={merge} files={(runDetail?.artifacts || []).filter((a) => a.node === doc.node)} /> : <PlanOverview doc={doc} />),
  }
  return (
    <aside className="flex h-full min-h-0 flex-col bg-panel" aria-label="Selected part of the swarm" data-testid="swarm-panel" data-kind={pick.type}>
      {head}
      {names.length > 1 && (
        <div className="px-4 pt-3">
          <SegTabs size="sm" label="What to show" value={shown} onChange={onTab} testId="swarm-panel-tabs"
            options={names.map((t) => ({ value: t, label: t === 'subagents' && calls ? `${TAB_NAME[t]} ${calls}` : TAB_NAME[t], testId: `swarm-tab-${t}` }))} />
        </div>
      )}
      <div className={shown === 'session' ? 'swarm-session' : 'min-h-0 flex-1 overflow-y-auto px-4 pb-5 pt-4'} key={`${pick.type}:${pick.id || ''}:${shown}`}>{body[shown]()}</div>
    </aside>
  )
}
