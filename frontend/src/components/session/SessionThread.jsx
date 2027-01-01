// 고른 에이전트 하나의 대화(D790) - 맡은 일은 오른쪽, 한 일은 접힌 줄, 답은 왼쪽 글이다. 회차가 여럿이면 차례로 이어진다. 사람이 볼 일(승인 · 도구 허락)은 그 자리에 서고 맨 아래에서 말을 건다.
// 누구의 대화인지는 머리가 한 번 말한다. 무엇이 어느 차례로 서는지는 lib/stepSessions.js 가 정한다.
import { useEffect, useMemo, useState } from 'react'
import AgentAvatar from '../AgentAvatar.jsx'
import { UsageLimitBadge } from '../AgentStatus.jsx'
import ErrorLine from '../ErrorLine.jsx'
import GateContextNote from '../GateContextNote.jsx'
import HarnessLogo from '../HarnessLogo.jsx'
import IconButton from '../IconButton.jsx'
import Markdown from '../Markdown.jsx'
import { ApproveBox, ArtifactList } from '../NodePanel.jsx'
import { StepFace } from '../ToolIcon.jsx'
import { IconArrowLeft, IconCheck, IconChevronDown, IconCopy, IconTerminal } from '../icons.jsx'
import OpenInboxLink from '../inbox/OpenInboxLink.jsx'
import MessageBox from '../../features/workspace/MessageBox.jsx'
import { useStick } from '../../features/workspace/useStick.js'
import { statusLabel } from '../../lib/format.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { talkOfEvent } from '../../lib/nodeTalk.js'
import { isCostApprovalText } from '../../lib/spend.js'
import { answerSoFar, stepThread, subagentThread } from '../../lib/stepSessions.js'
import { plainRunReason } from '../../lib/teamRunCard.js'
import { useSecond } from '../../lib/useSwarm.js'
import SessionAnswer from './SessionAnswer.jsx'
import SessionTerminal from './SessionTerminal.jsx'
import WorkStream from './WorkStream.jsx'

const LONG = 480                   // 맡은 글이 이보다 길면 접는다
const GIVEN = 3                    // 앞 단계가 여럿이면 이만큼만 먼저 보인다
const QUIET = 8                    // 초 - 터미널로 도는 단계가 이만큼 조용하면 터미널을 권한다
const FAILED = new Set(['failed', 'timeout', 'parse_error', 'usage_limited', 'stopped', 'error', 'aborted_budget', 'verification_failed'])

/** 단계의 얼굴 - 에이전트는 제 얼굴, 사람 · 함수 · 묶음 단계는 종류의 그림이다 */
export function SessionFace({ row, agent, size }) {
  if (row.kind === 'agent') return <AgentAvatar agent={agent} agentRef={row.info.agent_id || row.node.agent_ref} size={size} />
  return <StepFace name={row.kind === 'human' ? 'person' : row.kind === 'function' ? 'function' : 'method'} size={size} />
}

function Clamp({ long, children }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <div className="session-clamp" data-clamp={(long && !open) || undefined}>{children}</div>
      {long && <button type="button" className="work-more" onClick={() => setOpen((o) => !o)}>{open ? 'Show less' : 'Show more'}</button>}
    </>
  )
}

const lengthOf = ({ text, data }) => (data ? JSON.stringify(data).length : text.length + text.split('\n').length * 60)

function Given({ given, agentOf, note = null }) {
  const [all, setAll] = useState(false)
  if (!given.length) return note
  const shown = all ? given : given.slice(0, GIVEN)
  return (
    <div className="session-given" data-testid="session-given">
      {shown.map(({ from, answer }, i) => (
        <div key={from?.id || i} className="session-passed">
          {from && <div className="session-from">{from.info && <SessionFace row={from} agent={agentOf(from)} size={16} />}{from.title}</div>}
          <div className="session-bubble">
            <Clamp long={lengthOf(answer) > LONG}>{from ? <SessionAnswer answer={answer} /> : <p className="whitespace-pre-wrap">{answer.text}</p>}</Clamp>
          </div>
        </div>
      ))}
      {given.length > shown.length && <button type="button" className="work-more" onClick={() => setAll(true)}>Show {given.length - shown.length} more</button>}
      {note}
    </div>
  )
}

function CopyAnswer({ answer }) {
  const [copied, setCopied] = useState(false)
  useEffect(() => { if (!copied) return undefined; const t = setTimeout(() => setCopied(false), 1500); return () => clearTimeout(t) }, [copied])
  const copy = () => navigator.clipboard?.writeText(answer.data ? JSON.stringify(answer.data, null, 2) : answer.text).then(() => setCopied(true), () => {})
  return <IconButton label={copied ? 'Copied' : 'Copy'} icon={copied ? IconCheck : IconCopy} size="sm" onClick={copy} className="session-copy" />
}

const Answer = ({ answer }) => (
  <div className="session-answer" data-testid="session-answer"><SessionAnswer answer={answer} /><CopyAnswer answer={answer} /></div>
)

// 맡은 글 · 한 일 · 답 - 단계의 회차와 하위 에이전트의 대화가 같이 쓴다
function Exchange({ turn, agent, agentOf, refOf = null, crew = null, note = null, onOpen, onTerminal = null }) {
  const running = turn.live && turn.state === 'running'
  const now = useSecond(running && !!onTerminal)
  const soFar = running ? answerSoFar(turn.work) : null
  const work = soFar ? soFar.work : turn.work
  const quiet = running && onTerminal && !turn.work.length && turn.startedAt != null && (now - turn.startedAt) / 1000 > QUIET
  return (
    <>
      <Given given={turn.given} agentOf={agentOf} note={note} />
      {(running || work.length > 0 || crew?.length > 0 || turn.sent) && (
        <WorkStream work={work} crew={crew} live={running} startedAt={turn.startedAt} seconds={turn.seconds} sent={turn.sent} agent={agent} agentOf={refOf} onOpen={onOpen} writing={!!(soFar?.text || soFar?.writing)} />
      )}
      {quiet && <p className="session-line">Working in its terminal <button type="button" className="work-more" onClick={onTerminal}>Open terminal</button></p>}
      {soFar?.text && <div className="session-answer" data-testid="session-answer" data-writing="true"><Markdown>{soFar.text}</Markdown></div>}
      {soFar?.writing && <p className="session-line"><span className="shimmer-text">Writing the answer</span></p>}
      {turn.answer && <Answer answer={turn.answer} />}
    </>
  )
}

function Round({ turn, many, row, agent, agentOf, refOf, crew, runId, onOpen, onPick, onTerminal }) {
  const { info } = row
  const waiting = turn.live && turn.state === 'waiting'
  const failed = !turn.live && FAILED.has(turn.state)
  // 넘겨받은 글이 잘렸으면 그 글 아래에서 전문을 연다
  const note = waiting && info.context_preview ? <GateContextNote runId={runId} node={row.id} iteration={info.gate_iteration} shown={info.context_preview.length} total={info.context_chars} /> : null
  const limit = failed && (info.usage_limit || turn.state === 'usage_limited') ? info.usage_limit || { status: 'usage_limited', reason: turn.reason } : null
  return (
    <section className="session-turn" data-testid="session-round" data-iteration={turn.iteration} data-state={turn.state}>
      {many && <h3 className="session-round">Round {turn.iteration}</h3>}
      <Exchange turn={turn} agent={agent} agentOf={agentOf} refOf={refOf} crew={crew} note={note} onOpen={(sub) => (sub.open ? onPick(sub.open) : onOpen([`${turn.iteration}:${sub.key}`]))} onTerminal={turn.transport === 'pty' ? onTerminal : null} />
      {waiting && <ApproveBox runId={runId} nodeId={row.id} prompt={info.prompt} askId={info.ask_id} approval={info.permission} />}
      {turn.verdict && (
        <div className="session-given" data-testid="session-verdict">
          <div className="session-passed"><div className="session-bubble">{turn.verdict.approved ? 'Approved' : 'Rejected'}{turn.verdict.note && `: ${turn.verdict.note}`}</div></div>
        </div>
      )}
      {turn.files.length > 0 && <ArtifactList artifacts={turn.files} />}
      {limit ? <UsageLimitBadge usageLimit={limit} email={agent?.email || agent?.account?.email || null} />
        : failed && <ErrorLine text={plainRunReason(turn.reason, turn.state) || statusLabel(turn.state)} textTestId="session-failure" />}
    </section>
  )
}

function Talk({ said }) {
  const typed = said.mode === 'typed'
  return (
    <section className="session-turn" data-testid="session-talk">
      <div className="session-given"><div className="session-passed"><div className="session-bubble whitespace-pre-wrap">{said.message}</div></div></div>
      {said.pending ? <p className="session-line"><span className="shimmer-text">Answering</span></p>
        : said.error ? <ErrorLine text={said.error} extra={isCostApprovalText(said.error) && <OpenInboxLink />} />
          : typed ? <p className="session-line">{said.delivery === 'hook_queued' ? 'Queued for its next step' : 'Sent to its terminal'}</p>
            : <Answer answer={{ text: said.answer || '', data: null }} />}
      {said.mode === 'context' && <p className="session-line" title="Its session is gone, so it answered from the run record">Answered from the record</p>}
      {(said.warnings || []).map((warning) => <p key={warning} className="session-line">{warning}</p>)}
    </section>
  )
}

function Head({ face, title, agent = '', model = '', onBack = null, back = '', pick = null, children = null }) {
  return (
    <header className="session-head">
      {onBack && <IconButton label={`Back to ${back}`} icon={IconArrowLeft} size="md" onClick={onBack} />}
      <span className="shrink-0">{face}</span>
      {pick ? <button type="button" className="session-name session-pick" title={title} {...pick}><span className="truncate">{title}</span><IconChevronDown size={14} /></button> : null}
      <h2 className={pick ? 'session-name session-named' : 'session-name'} title={title}>{title}</h2>
      <span className="session-who">{agent && agent !== title && <span className="min-w-0 truncate" title={agent}>{agent}</span>}{model && model !== agent && <span className="shrink-0 max-w-[45%] truncate" title={model}>{model}</span>}</span>
      <span className="ml-auto flex shrink-0 items-center gap-1">{children}</span>
    </header>
  )
}

function Scroll({ children, follow, mark, onReading }) {
  const { scroller, flow, away, onScroll, toLatest } = useStick(mark, { follow })
  useEffect(() => { onReading?.(away) }, [away, onReading])
  return (
    <div className="room-stage">
      <div className="room-scroll" ref={scroller} onScroll={onScroll}><div className="session-flow" ref={flow} data-testid="session-flow">{children}</div></div>
      {away && follow && <button type="button" className="room-jump" onClick={toLatest}>Jump to latest</button>}
    </div>
  )
}

/** 하위 에이전트의 대화 - 읽기만 한다. `parent` 는 부른 쪽의 이름이다 */
export function SubagentThread({ row, agent, parent, onBack, onOpen }) {
  const turn = useMemo(() => subagentThread(row), [row])
  return (
    <div className="session" data-testid="subagent-session" data-state={row.state}>
      <Head face={<HarnessLogo agent={agent} size={20} />} title={row.verb} agent={`for ${parent}`} onBack={onBack} back={parent} />
      <Scroll follow={turn.live} mark={turn.work.length}>
        <section className="session-turn">
          <Exchange turn={turn} agent={agent} agentOf={() => null} onOpen={(sub) => onOpen(sub.key)} />
          {turn.state === 'failed' && !turn.answer && <ErrorLine text="Failed" />}
        </section>
      </Scroll>
    </div>
  )
}

/** 단계 하나의 대화. `onOpen(path)` 은 하위 에이전트를, `onPick(id)` 는 스웜의 다른 세션을 열고 `onReading` 은 위로 올려 읽는 중인지 알린다. `crewOf(iteration)` 은 스웜의 코디네이터가 맡긴 세션들의 줄,
 *  `talk` 는 주고받은 말이다(useNodeTalk). `pick` 은 목록이 숨은 좁은 자리에서 단계를 고르는 단추의 속성이고 `action` 은 머리 끝에 더 설 단추다. `bare` 면 머리가 없다(놓인 칸이 이미 이름을 말한다) */
export default function SessionThread({ row, rows, structure, events, work = null, runDetail, runId, live, roster, query, talk, crewOf = null, onOpen, onPick, onReading, pick = null, action = null, bare = false }) {
  const refOf = (id) => roster.find((a) => a.id === id) || null
  const agentOf = (r) => refOf(r.info?.agent_id || r.node?.agent_ref)
  const agent = agentOf(row)
  const { models } = useLiveRegistry()
  const { turns, waitsFor } = useMemo(() => stepThread(row, { rows, structure, events, work, runDetail, query, agent, models }), [row, rows, structure, events, work, runDetail, query, agent, models])
  const [draft, setDraft] = useState('')
  const [terminal, setTerminal] = useState(false)
  const rounds = turns.filter((turn) => turn.kind === 'round')
  const last = rounds.at(-1)
  const running = live && row.info.state === 'running'
  const pty = last?.transport === 'pty'
  const screen = pty && <IconButton label={terminal ? 'Show the conversation' : 'Show the terminal'} icon={IconTerminal} size="md" aria-pressed={terminal} onClick={() => setTerminal((on) => !on)} />
  // 도는 headless 에이전트는 말을 받을 길이 없다(서버도 409 다) - 끝나면 칸이 선다
  const canTalk = !!runId && row.kind === 'agent' && !crewOf && !!last && row.info.state !== 'waiting' && (!running || pty)
  const send = () => { const message = draft.trim(); setDraft(''); talk.send(message) }
  return (
    <div className="session" data-testid="session" data-node={row.id} data-state={row.info.state}>
      {bare ? screen && <div className="flex justify-end px-3">{screen}</div>
        : <Head face={<SessionFace row={row} agent={agent} size={28} />} title={row.title} agent={row.kind === 'agent' ? row.agent : ''} model={last?.model || ''} pick={pick}>{screen}{action}</Head>}
      {terminal && pty ? <SessionTerminal runId={runId} nodeId={row.id} running={running} live={live} /> : (
        <Scroll follow={live} mark={turns.length + talk.said.length} onReading={onReading}>
          {turns.map((turn) => (turn.kind === 'talk' ? <Talk key={turn.key} said={talkOfEvent(turn.ev)} />
            : <Round key={turn.key} turn={turn} many={rounds.length > 1} row={row} agent={agent} agentOf={agentOf} refOf={refOf} crew={crewOf?.(turn.iteration)} runId={runId} onOpen={onOpen} onPick={onPick} onTerminal={() => setTerminal(true)} />))}
          {talk.said.map((said) => <Talk key={said.id} said={said} />)}
          {!turns.length && <p className="session-empty">{waitsFor.length ? `Starts after ${waitsFor.join(' and ')}` : live ? 'Not started yet' : 'Did not run'}</p>}
        </Scroll>
      )}
      {canTalk && !terminal && (
        <div className="room-foot">
          <MessageBox label={`Message ${row.agent}`} placeholder={`Message ${row.agent}`} value={draft} onChange={setDraft} onSend={send} busy={talk.busy} testId="session-message" />
        </div>
      )}
    </div>
  )
}
