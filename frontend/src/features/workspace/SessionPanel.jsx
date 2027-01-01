// 세션 칸(D766) - 방에서 메시지를 누르면 오른쪽에 선다. 마지막 차례와 조직 메시지를 시각 순서의 한 흐름으로 이어 보이고, 바닥의 입력칸이 그 세션에 이어 말한다. 전체 기록과 승인은 Chat 의 몫이다.
//   · 다시 묻지 않는다 - 방이 이 세션의 바뀜(상태 · 마지막 활동 · 마지막 답)을 이미 알려 주므로 그때와, 다시 보일 때, 말을 보낸 뒤에만 읽는다.
//   · 동작은 모델의 판정(`actions`)이다. 이 세션을 더 볼 수 없게 됐으면(401 · 403 · 404) 동작을 모두 내린다.
//   · 답을 모르는 보내기는 같은 열쇠로 다시 보낸다(useSessionRequest) - 엔진이 같은 말을 두 번 넣지 않는다.
import { useEffect, useMemo, useState } from 'react'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import { HarnessMark } from '../../components/AgentAvatar.jsx'
import ClampedText from '../../components/ClampedText.jsx'
import Markdown from '../../components/Markdown.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import StateWord from '../../components/StateWord.jsx'
import { IconChat, IconStop } from '../../components/icons.jsx'
import Button from '../../components/ui/Button.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { isScopedAccessLost } from '../../lib/accessLost.js'
import { extensionSlot } from '../../lib/extensions.js'
import { relTime } from '../../lib/format.js'
import { STATE_LABEL, STATE_TONE, costCell, sentLine, sessionAddress, worktreeLabel } from '../../lib/projectSessions.js'
import AgentFace from './AgentFace.jsx'
import MessageBox, { Unconfirmed } from './MessageBox.jsx'
import RoomPanel from './RoomPanel.jsx'
import { TurnMail } from './SessionMail.jsx'
import { useDraft } from './drafts.js'
import { useHostApi } from './hostApi.js'
import { useSessionRequest } from './model.js'
import { facesOf, speakerOf } from './roomModel.js'
import { buildSessionFlow } from './sessionFlow.js'
import { useStick } from './useStick.js'

const TURNS = 5                    // 서버가 싣는 차례의 수(backend/project_sessions.py 의 RUNS_SHOWN) - 다 찼으면 앞의 차례가 더 있을 수 있다
const ASKED_LINES = 3              // 루틴은 차례마다 같은 긴 지시문으로 연다 - 다 펴면 답이 그 사이에 묻힌다
const DEFAULT_FACE = facesOf()

/** 한 세션의 상세 - `mark` 가 바뀔 때마다 다시 읽는다. `{doc, mark, error, lost, retry}` - `mark` 는 `doc` 을 읽을 때의 것이다 */
function useSessionDetail(projectId, threadId, active, mark) {
  const host = useHostApi()
  const [state, setState] = useState({ doc: null, mark: null, error: '', lost: false })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!active) return undefined
    let stale = false
    host.projectSession(projectId, threadId).then((doc) => { if (!stale) setState({ doc, mark, error: '', lost: false }) })
      .catch((e) => {
        if (stale) return
        const lost = isScopedAccessLost(e)
        setState((s) => ({ doc: lost ? null : s.doc, mark: s.mark, error: (e && e.message) || String(e), lost }))
      })
    return () => { stale = true }
  }, [host, projectId, threadId, active, mark, attempt])
  return { ...state, retry: () => setAttempt((n) => n + 1) }
}

function Turn({ run, mail = null, faceOf, still }) {
  const failed = run.status === 'failed'
  return (
    <li className="room-turn" data-testid="session-turn">
      {mail ? (
        <div className="room-turn-mails">
          {mail.map((one, i) => <TurnMail key={one.id || i} mail={one} faceOf={faceOf} />)}
        </div>
      ) : (
        run.asked?.text && <div className="room-asked" data-by={run.asked.by} data-testid="session-asked"><ClampedText text={run.asked.text} lines={ASKED_LINES} className="" /></div>
      )}
      {run.finalText ? <div className="room-answered"><Markdown>{run.finalText}</Markdown></div>
        : run.completedAt ? <p className={failed ? 'text-sm text-err' : 'room-turn-meta'}>{failed ? 'This turn failed' : 'No text in this turn'}</p>
          : !still && <ActivityIndicator label="Working" className="text-sm text-dim" />}
      {run.completedAt && <time className="room-turn-meta" dateTime={run.completedAt} title={new Date(run.completedAt).toLocaleString()}>{relTime(run.completedAt)}</time>}
    </li>
  )
}

/** `row` 는 방(또는 보관함)의 Session, `faceOf` 와 `sessions` 는 방의 얼굴 표와 세션 줄들이다. `toSession` 은 다시 읽은 껍데기를 Session 으로 옮기는 모델의 판정, `replyKey` 가 참이면 답장 칸이 포커스를 받는다(누를 때마다 새 값).
 *  `still` 은 방이 사는 컴퓨터에 닿지 못해 마지막 모습을 보이는 동안이다 - 도는 중이라고 말하지 않는다. `orgId` 는 조직 프로젝트일 때만이다 - 그 세션의 조직 메시지와 허락 칸이 같은 흐름에 선다 */
export default function SessionPanel({ projectId, row, face, faceOf = DEFAULT_FACE, sessions = null, active = true, still = false, toSession, busy = false, replyKey = null, orgId = null, onClose, onOpen, onStop, onArchive, onRestore, onSend }) {
  const { useSessionOrgMessages, AgentsTalk, SessionMessages, OrgMessageStatusRow, ClaimChip } = extensionSlot('team')
  const mark = `${row.state}|${row.lastActivityAt || ''}|${row.reply?.at || ''}|${row.archived}`
  const detail = useSessionDetail(projectId, row.id, active, mark)
  const fresh = detail.doc?.session ? toSession({ ...detail.doc.session }) : null
  // 방이 알린 바뀜보다 먼저 읽은 상세는 상태를 말하지 못한다 - 새로 읽힐 때까지 방의 줄이 말한다
  const session = fresh && detail.mark === mark ? fresh : row
  const can = (a) => !detail.lost && session.actions.includes(a)
  const address = !detail.lost && orgId && SessionMessages ? sessionAddress(session) : null
  const mail = useSessionOrgMessages(orgId, address, Boolean(active && orgId && address))
  const mailError = still ? null : mail.error
  const turns = useMemo(() => (Array.isArray(detail.doc?.runs) ? detail.doc.runs : []).slice().reverse(), [detail.doc])
  const knownSessions = useMemo(() => (Array.isArray(sessions) ? [...sessions, session] : [session]), [sessions, session])
  const { items, held } = useMemo(
    () => buildSessionFlow({ turns, messages: mail.rows, address, sessions: knownSessions }),
    [turns, mail.rows, address, knownSessions],
  )
  const pending = detail.doc?.pendingRequests || 0
  const cost = costCell((fresh || row).cost)
  const request = useSessionRequest()
  const [text, setText] = useDraft(`reply:${row.id}`)
  const [sending, setSending] = useState(false)
  const [said, setSaid] = useState('')
  const [error, setError] = useState('')
  const lastTurn = turns.at(-1)
  const stickMark = `${detail.doc ? 1 : 0}|${lastTurn?.runId || ''}|${lastTurn?.completedAt || ''}|${items.length}|${held.length}`
  const stick = useStick(stickMark)

  const send = async (retry) => {
    setSending(true); setError(''); setSaid('')
    try {
      const receipt = await request.run(retry, (key) => onSend(session, text.trim(), key), 'messageId')
      setText('')
      setSaid(sentLine(receipt))
      detail.retry()
    } catch (e) {
      setError((e && e.message) || String(e))
    } finally {
      setSending(false)
    }
  }

  const { name, team, title } = speakerOf(row)
  const speaker = <span className="room-panel-who max-w-full"><AgentFace face={face} size={20} /><span className="truncate" title={name}>{name}</span><HarnessMark {...face} /></span>
  const waiting = session.state === 'waiting'
  return (
    <RoomPanel label={`Session ${row.title}`} title={title || speaker} active={active} focusHead={false} onClose={onClose} testId="session-panel" data-session-id={row.id}
      body={{ ref: stick.scroller, onScroll: stick.onScroll }}
      sub={(
        <>
          {title && speaker}
          {team && <span className="max-w-full truncate" title={team}>{team}</span>}
          {address && ClaimChip && <ClaimChip orgId={orgId} projectId={projectId} address={address} row={row} />}
          {!(still && session.state === 'working') && <StateWord tone={STATE_TONE[session.state]} data-state={session.state} data-testid="session-panel-state">{waiting && pending > 1 ? `${pending} requests waiting` : STATE_LABEL[session.state]}</StateWord>}
          {session.startedAt && <span title={new Date(session.startedAt).toLocaleString()}>Started {relTime(session.startedAt)}</span>}
          {row.worktree && <span title={`Worktree ${row.worktree}`} data-testid="session-panel-worktree">{worktreeLabel(row.worktree)}</span>}
          {cost.text !== '—' && <span className="tabular-nums" title={cost.title} data-testid="session-panel-cost">{cost.text}</span>}
        </>
      )}
      actions={(
        <>
          {can('open') && <Button size="sm" icon={IconChat} onClick={() => onOpen(session)} data-testid="session-panel-open">{waiting ? 'Answer in Chat' : 'Open in Chat'}</Button>}
          {can('stop') && <Button size="sm" icon={IconStop} disabled={busy} onClick={() => onStop(session)} data-testid="session-panel-stop">Stop</Button>}
          {can('archive') && <Button size="sm" disabled={busy} onClick={() => onArchive(session)} data-testid="session-panel-archive">Archive</Button>}
          {can('restore') && <Button size="sm" disabled={busy} onClick={() => onRestore(session)} data-testid="session-panel-restore">Restore</Button>}
        </>
      )}
      foot={can('message') && (
        <MessageBox label="Reply" placeholder="Reply to this session" value={text} busy={sending} focusKey={replyKey} testId="session-reply" retry={request.uncertain ? 'Never sends it twice' : ''}
          onChange={(value) => { request.reset(); setText(value); setError(''); setSaid('') }} onSend={() => send(request.uncertain)}
          note={request.uncertain ? <Unconfirmed line="Couldn't confirm it was sent" again="Send as new message" busy={sending} onAgain={() => send(false)} />
            : error ? <span role="alert" className="text-xs text-err" data-testid="session-reply-error">{error}</span>
            : said ? <span role="status" className="text-xs text-mut" data-testid="session-reply-sent">{said}</span> : null} />
      )}>
      <div ref={stick.flow} className="space-y-3">
        {!detail.doc && !detail.error && <SkeletonLines rows={3} label="Loading the session" />}
        {detail.error && !(still && detail.doc) && <ErrorState title="Couldn't load this session" detail={detail.error} onRetry={detail.retry} testId="session-panel-error" />}
        {mailError && <ErrorState title="Couldn't load messages" detail={mailError.message || String(mailError)} onRetry={mail.reload} testId="session-org-messages-error" />}
        {detail.doc && !items.length && !held.length && <p className="text-sm text-dim">No turns yet</p>}
        {items.length > 0 && (
          <ol className="room-turns" aria-label="Turns" data-testid="session-turns">
            {turns.length >= TURNS && can('open') && (
              <li><Button variant="ghost" size="sm" onClick={() => onOpen(session)} data-testid="session-earlier">See earlier turns in Chat</Button></li>
            )}
            {items.map((item) => (
              item.kind === 'turn' ? <Turn key={item.key} run={item.run} mail={item.mail} faceOf={faceOf} still={still} />
                : item.kind === 'agents' && AgentsTalk ? <AgentsTalk key={item.key} row={item} faceOf={faceOf} clamp plain />
                  : item.kind === 'status' && OrgMessageStatusRow ? <OrgMessageStatusRow key={item.key} msg={item.msg} to={item.to} faceOf={faceOf} />
                    : null
            ))}
          </ol>
        )}
        {address && SessionMessages && <SessionMessages held={held} ownerName={mail.ownerName} onDecided={mail.reload} />}
      </div>
    </RoomPanel>
  )
}
