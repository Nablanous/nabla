// 방의 흐름(D766) - 이 프로젝트에서 벌어지는 일을 채널처럼 위에서 아래로 읽는다. 세션 하나가 메시지 하나다: 얼굴과 이름, 사실 하나, 오른쪽 끝의 시각(D764), 제목, 마지막 답 여섯 줄.
// 팀의 방에는 사람이 한 말(D780)도 같은 줄기에 선다: 얼굴 · 이름 · 시각 · 글이고, 이어서 한 말은 얼굴을 되풀이하지 않는다. 자기 말은 지울 수 있고 못 보낸 말은 그 자리에서 다시 보낸다.
// 주인이 `@` 로 부른 비서(D911)는 그 말 밑에 읽었는지가 서고, 답하면 그 비서의 얼굴로 답이 선다.
// 상태는 볼 일이 있을 때만 시각 앞의 낱말로 말한다(도는 중 · 나를 기다림 · 실패 · 멈춤, D786). 메시지를 누르면 옆 칸에 그 세션이 열리고 더 있는 사실은 거기 있다. 봇이 연 대화는 그 봇의 얼굴과 이름으로
// 선다(D593 · D596 - 꼬리표는 없다).
// 이 프로젝트를 맡은 개인 에이전트의 보고(D813)도 그 에이전트의 얼굴로 선다 - 누르면 옆 칸에 글과 사실이 열리고 Reply 는 그 에이전트가 다음 점검에서 읽을 말을 남긴다.
//   · 차례는 마지막 활동이고 늦은 것이 아래다 - 차례가 끝난 세션이 입력칸 바로 위로 온다. 포인터 · 키보드 포커스 · 메뉴가 흐름 안에 있는 동안은 차례를 붙잡는다
//     (`flowSlots` - 누르려던 메시지가 다른 메시지로 바뀌지 않게). 새 메시지는 그동안에도 맨 아래에 선다. 포인터를 흐름 위에 둔 채 다른 칸에서 글을 쓰면 놓는다.
//   · 맨 아래를 보고 있으면 새 메시지를 따라 내려가고, 위로 올려 읽는 중이면 그대로 두고 `Jump to latest` 가 선다.
//   · 메시지에 포인터가 오면 Reply · Open in Chat · Stop · ⋯ 이 선다. 오른쪽 누름과 Shift+F10 이 같은 메뉴다. ↑ ↓ 가 메시지를 오간다.
//   · 긴 방은 늦은 것 `PAGE` 개만 그리고 위의 `Show earlier` 가 그만큼씩 더 편다 - 편 뒤에도 읽던 자리가 그대로다.
import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { HarnessMark } from '../../components/AgentAvatar.jsx'
import BotFace from '../../components/BotFace.jsx'
import IconButton from '../../components/IconButton.jsx'
import Markdown from '../../components/Markdown.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import Button from '../../components/ui/Button.jsx'
import PersonFace from '../../components/PersonFace.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import StateWord from '../../components/StateWord.jsx'
import SenderFace from '../../components/inbox/SenderFace.jsx'
import { IconArrowDownCircle, IconChat, IconMore, IconReply, IconStop, IconTrash } from '../../components/icons.jsx'
import { errorText } from '../../lib/errorText.js'
import { extensionSlot } from '../../lib/extensions.js'
import { speakerTitle } from '../../lib/operatedChat.js'
import { STATE_LABEL, STATE_TONE, sessionAddress, worktreeLabel } from '../../lib/projectSessions.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import AgentFace from './AgentFace.jsx'
import { callParts } from './callNames.js'
import { clockLabel, dayLabel, flowSlots, linkParts, previewText, speakerOf, withDays, withEvents } from './roomModel.js'
import { useStick } from './useStick.js'

const movable = (row) => row.source === 'chat' || row.source === 'shared'
const FACE = 32
const PAGE = 40
const NONE = []
const SAID = new Set(['working', 'waiting', 'failed', 'stopped'])
const KIND = { task: 'Task', bot: 'Bot chat', legacy: 'Older chat', report: 'Report' }
const IN_CHAT = new Set(['chat', 'task'])        // Chat 이 여는 세션 - 옛 대화 · 봇 대화 · 공유 세션은 Chat 에서 답할 수 없다

/** 이름 옆의 사실 하나 - 함께하는 이(봇이 부른 에이전트 · 공유 세션의 사람)가 먼저이고, 없으면 어디서 온 세션인가, 그것도 없으면 worktree 다. 없으면 null */
function Fact({ row, agent, bot, team }) {
  if (bot) return <span className="room-message-with" data-testid="room-message-agent"><AgentFace face={agent} size={16} /><span className="truncate">{row.agent.name}</span><HarnessMark {...agent} /></span>
  if (team) return <span className="room-message-meta truncate" title={team}>{team}</span>
  if (row.person?.isYou) return null
  if (row.person) return <span className="room-message-with" data-testid="room-message-person"><PersonFace person={row.person} size={16} /><span className="truncate">{row.person.name}</span></span>
  if (KIND[row.source]) return <span className="room-message-meta">{KIND[row.source]}</span>
  return row.worktree ? <span className="room-message-meta truncate" title={`Worktree ${row.worktree}`} data-testid="room-message-worktree">{worktreeLabel(row.worktree)}</span> : null
}

/** 상태 한 낱말. `still` 은 닿지 못하는 컴퓨터의 마지막 모습이다 - 지금 돈다고 말하지 않는다 */
const State = ({ of, still }) => (SAID.has(of) && !(still && of === 'working') ? <StateWord tone={STATE_TONE[of]} data-state={of} data-testid="room-state">{STATE_LABEL[of]}</StateWord> : null)
export const When = ({ at }) => (at ? <time className="room-message-time tabular-nums" dateTime={at} title={new Date(at).toLocaleString()}>{clockLabel(at)}</time> : null)

/** 부른 비서마다 그 말을 읽었는가 - 답하면 사라진다(답이 아래에 선다). 비서가 하나면 이름은 글에 이미 있다 */
function Called({ calls, at }) {
  const open = calls.filter((call) => call.state !== 'answered')
  const read = (when) => `Read ${dayLabel(when) === dayLabel(at) ? '' : `${dayLabel(when)} `}${clockLabel(when)}`
  return open.length > 0 && (
    <div className="room-calls" data-testid="room-calls">
      {open.map((call) => (
        <span key={call.id} className="room-call" data-state={call.state}>
          <SenderFace agent={{ service: call.service }} name={call.name} size={16} />
          <span className={calls.length > 1 ? undefined : 'sr-only'}>{call.name}</span>
          <span className="room-call-state">{call.state === 'read' ? read(call.readAt) : 'Not read yet'}</span>
        </span>
      ))}
    </div>
  )
}

/** 사람이 쓴 글 - 주소는 링크이고 부른 비서의 이름은 도드라진다 */
const Said = ({ text, names }) => linkParts(text).map((part, i) => (part.url ? <a key={i} href={part.url} target="_blank" rel="noopener noreferrer">{part.text}</a>
  : callParts(part.text, names).map((one, n) => (one.name ? <span key={`${i}-${n}`} className="room-called">{one.text}</span> : one.text))))

/** 사람이 한 말 하나(D780) - 누를 것이 없어 글을 끌어 고를 수 있다. `cont` 는 앞의 말에 이어서 한 말이라 얼굴 자리에 시각만 선다(포인터가 왔을 때). Chat 의 채널(D910)에서는 내 말이 말풍선이다.
 *  불린 비서의 답(D911)도 여기에 선다 - 비서의 얼굴에 Markdown 이고, 바로 위에 없는 말의 답이면 그 말(`quote`)이 한 줄로 선다 */
export const SaidMessage = memo(function SaidMessage({ row, cont, quote = null, on }) {
  const name = row.person?.name || 'Teammate'
  return (
    <li className="room-message" data-testid="room-said" data-said="" data-mine={row.person?.isYou || undefined} data-cont={cont || undefined} data-sending={row.sending || undefined} data-message-id={row.id}>
      <span className="room-message-face">{cont ? <When at={row.lastActivityAt} /> : row.service ? <SenderFace agent={{ service: row.service }} name={name} size={FACE} /> : <PersonFace person={row.person} size={FACE} />}</span>
      <div className="min-w-0">
        {cont ? <span className="sr-only">{name}</span> : <div className="room-message-head"><span className="room-message-name" title={name}>{name}</span><span className="room-message-end"><When at={row.lastActivityAt} /></span></div>}
        {quote && <p className="room-quote" title={quote.text} data-testid="room-quote">{quote.person?.name || 'Teammate'}: {quote.text}</p>}
        {row.service ? <div className="room-said" data-answer="" data-room-title="" tabIndex={-1}><Markdown skipHtml>{row.text}</Markdown></div>
          : <p className="room-said" data-room-title="" tabIndex={-1}><Said text={row.text} names={row.calls.map((call) => call.name)} /></p>}
        <Called calls={row.calls} at={row.lastActivityAt} />
        {row.failed && (
          <div role="alert" className="room-unsent" data-testid="room-said-failed">
            <span className="min-w-0">{row.failed}</span>
            <Button size="sm" onClick={() => on.resend(row)} data-testid="room-said-retry">Retry</Button>
            <Button size="sm" variant="ghost" onClick={() => on.discard(row)} data-testid="room-said-discard">Delete</Button>
          </div>
        )}
      </div>
      {row.canDelete && !row.failed && <div className="room-message-actions"><IconButton label="Delete" icon={IconTrash} size="md" onClick={() => on.unsay(row)} data-testid="room-said-delete" /></div>}
    </li>
  )
})

/** 말 지우기는 모두의 방에서 지우고 되돌릴 수 없다 - 그래서 묻는다 */
export function DeleteMessage({ row, onDelete, onClose }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const remove = async () => {
    setBusy(true); setError('')
    try { await onDelete(row); onClose() } catch (e) { setError(errorText(e, { doing: 'delete this message' }).line); setBusy(false) }
  }
  return (
    <Modal portal size="sm" padded label="Delete this message?" onClose={onClose} boxTestId="room-delete-message">
      <ModalHeader title="Delete this message?" onClose={onClose} />
      <p className="text-sm text-mut line-clamp-3 break-words">{row.text}</p>
      {error && <p role="alert" className="mt-2 text-sm text-err">{error}</p>}
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="danger" size="lg" busy={busy} onClick={remove} data-testid="room-delete-confirm">Delete</Button>
      </ModalActions>
    </Modal>
  )
}

// 줄바꿈은 폭에도 달렸다. 실제 여섯 줄을 넘는 글만 펼칠 수 있다.
function Answer({ text, prompt = false }) {
  const ref = useRef(null)
  const [more, setMore] = useState(false)
  const [expanded, setExpanded] = useState(false)
  useLayoutEffect(() => {
    const el = ref.current
    const measure = () => { if (!expanded) setMore(el.scrollHeight > el.clientHeight + 1) }
    const watch = new ResizeObserver(measure)
    watch.observe(el)
    return () => watch.disconnect()
  }, [text, expanded])
  return (
    <>
      <p ref={ref} className="room-message-text" data-prompt={prompt || undefined} data-expanded={expanded || undefined} data-testid={prompt ? 'room-prompt' : 'room-reply'}>{text}</p>
      {more && <Button size="sm" variant="ghost" aria-expanded={expanded} onClick={(e) => { e.stopPropagation(); setExpanded(!expanded) }}>{expanded ? 'Show less' : 'Show more'}</Button>}
    </>
  )
}

// 날짜 줄과 함께 새로 짜이는 칸이 아니라 그 안의 값만 받는다 - 바뀌지 않은 세션의 줄은 같은 객체라(모델의 `room`) 다시 그리지 않는다
const RoomMessage = memo(function RoomMessage({ row, prompt, slotKey, gone, still, face, selected, busy, canMove, menuOpen, waiting, on }) {
  const { name, team, title } = speakerOf(row)
  const asked = !row.reply && prompt && prompt !== name && prompt !== row.agent.name && prompt
  const heading = asked ? '' : title
  const can = (a) => !gone && row.actions.includes(a)
  const text = useMemo(() => previewText(row.reply?.text, Infinity, true), [row.reply])
  const { bot, sender, ...agent } = face
  return (
    <li className="room-message" data-testid="room-message" data-session-id={row.id} data-source={row.source} data-state={row.state} data-gone={gone || undefined}
      aria-current={selected || undefined} aria-busy={busy || undefined}
      onClick={() => { if (!gone) on.select(row) }} onContextMenu={(e) => { if (!gone) on.menu(row).onContextMenu(e) }} onKeyDown={(e) => { if (!gone) on.menu(row).onKeyDown(e) }}>
      <span className="room-message-face">{sender ? <SenderFace {...sender} size={FACE} /> : bot ? <BotFace face={bot} size={FACE} /> : <AgentFace face={agent} size={FACE} />}</span>
      <div className="min-w-0">
        <div className="room-message-head">
          {heading
            ? <span className="room-message-name" title={(bot && speakerTitle(row.bot)) || name}>{name}</span>
            : <button type="button" className="room-message-name" disabled={gone} data-room-title="" title={row.title}>{name}</button>}
          <Fact row={row} agent={agent} bot={bot} team={team} />
          <span className="room-message-end"><State of={row.state} still={still} /><When at={row.lastActivityAt} /></span>
        </div>
        {heading && <button type="button" className="room-message-title" disabled={gone} data-room-title="" title={title}>{title}</button>}
        {asked && <Answer prompt text={asked} />}
        {text && <Answer text={text} />}
        {row.state === 'waiting' && IN_CHAT.has(row.source) && (
          <span className="room-message-do"><Button variant="primary" size="sm" onClick={(e) => { e.stopPropagation(); on.open(row) }} data-testid="room-answer">Answer in Chat</Button></span>
        )}
        {waiting > 0 && <StateWord tone="waiting" data-testid="claim-waiting">{waiting} waiting</StateWord>}
      </div>
      {!gone && (
        <div className="room-message-actions" onClick={(e) => e.stopPropagation()} data-open={menuOpen || undefined}>
          {can('message') && <IconButton label="Reply" icon={IconReply} size="md" onClick={() => on.reply(row)} data-testid="room-message-reply" />}
          {IN_CHAT.has(row.source) && can('open') && <IconButton label="Open in Chat" icon={IconChat} size="md" onClick={() => on.open(row)} data-testid="room-message-open" />}
          {can('stop') && <IconButton label="Stop" icon={IconStop} size="md" disabled={busy} onClick={() => on.stop(row)} data-testid="room-message-stop" />}
          {(can('archive') || canMove) && <IconButton label="More actions for this session" icon={IconMore} size="md" {...on.button(row, slotKey)} aria-expanded={menuOpen} data-testid="room-message-more" />}
        </div>
      )}
    </li>
  )
})

function ProjectNotice({ project, tree }) {
  return (
    <li className="flex items-center gap-2 px-3 py-1 text-sm text-mut">
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{project.created_by.agent_name} made the project {project.name}</span>
      {tree?.writable && <Button size="sm" onClick={() => tree.remove(project)}>Undo</Button>}
    </li>
  )
}

/** `rows` 는 오래된 것부터 선 Session 과 사람의 말(`roomFlow`), `faceOf(row)` 는 그 얼굴의 재료(`facesOf`), `news` 는 이 방을 못 본 동안
 *  `{since, until}` - 그 사이의 첫 메시지 앞에 `New` 줄이 선다. `on` 은 세션의 `{select, reply, open, stop, archive}` 와 말의 `{unsay, resend, discard}`(`unsay` 는 실패하면 던진다)다.
 *  `jumpKey` 가 새 값이 되면 맨 아래로 내려간다(방금 보낸 글이 보이게).
 *  `dropped` 는 사람이 방금 여기서 보관한 세션의 열쇠들이다 - 붙잡은 차례에서도, 다음 읽기가 오기 전에도 빠진다. `older` 는 서버가 다 싣지 못했을 때 맨 위에 서는 한 줄이다.
 *  `still` 은 방이 사는 컴퓨터에 닿지 못해 마지막 모습을 보이는 동안이다. `children` 은 흐름이 비었을 때 가운데에 선다 */
export default function RoomTimeline({ prompts, tree, label, rows: sessions, active = true, roomId, loading = false, still = false, older: olderNote = '', faceOf, selectedKey = null, busy = NONE, dropped = NONE, orgId = null, projectId, news = null, jumpKey = null, on, children = null }) {
  const { useChannelMessages, ChannelMessage } = extensionSlot('team')
  const split = roomId !== projectId || tree?.children?.some((p) => p.parent_id === projectId) || tree?.deleted?.some((p) => p.parent_id === projectId)
  const mail = useChannelMessages(orgId, projectId, active && !still && !loading, sessions, split)
  const rows = useMemo(() => withEvents(sessions, mail?.events), [sessions, mail?.events])
  const { scroller, flow, away, onScroll, toLatest } = useStick(rows)
  const [held, setHeld] = useState(null)
  const reasons = useRef({ pointer: false, focus: false, menu: false })
  const slots = useMemo(() => flowSlots(rows, held).filter((slot) => !dropped.includes(slot.key)), [rows, held, dropped])
  const latest = useRef(slots)
  latest.current = slots
  const [limit, setLimit] = useState(PAGE)
  const [deleting, setDeleting] = useState(null)         // 지울지 묻는 말
  const items = withDays(slots.slice(-limit), Date.now(), news)
  const older = Math.max(0, slots.length - limit)
  const menu = useContextMenu()

  const hold = (why, value) => {
    if (reasons.current[why] === value) return
    reasons.current[why] = value
    const any = Object.values(reasons.current).some(Boolean)
    setHeld((h) => (any ? h || latest.current : null))
  }
  useEffect(() => { hold('menu', menu.open) }, [menu.open])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!held) return undefined
    const typing = (e) => { if (!flow.current?.contains(e.target)) hold('pointer', false) }
    document.addEventListener('keydown', typing)
    return () => document.removeEventListener('keydown', typing)
  }, [held])  // eslint-disable-line react-hooks/exhaustive-deps
  // 붙잡은 동안 온 새 메시지도 온 차례에 붙잡는다
  useLayoutEffect(() => { if (held && slots.length !== held.length) setHeld(slots) }, [held, slots])
  // 포커스를 가진 메시지가 사라지면 blur 가 오지 않을 수 있다
  useLayoutEffect(() => { if (reasons.current.focus && !flow.current?.contains(document.activeElement)) hold('focus', false) })

  useEffect(() => { if (jumpKey) toLatest() }, [jumpKey])  // eslint-disable-line react-hooks/exhaustive-deps

  // 위로 더 편다 - 맨 아래까지의 거리를 지켜 읽던 메시지가 그 자리에 남고, 포커스는 새로 선 첫 메시지로 간다(누른 단추가 사라질 수 있다)
  const below = useRef(null)
  const showEarlier = () => { const el = scroller.current; below.current = el.scrollHeight - el.scrollTop; setLimit((n) => n + PAGE) }
  useLayoutEffect(() => {
    if (below.current === null) return
    const el = scroller.current
    el.scrollTop = el.scrollHeight - below.current
    below.current = null
    flow.current?.querySelector('[data-room-title]')?.focus({ preventScroll: true })
  }, [limit])  // eslint-disable-line react-hooks/exhaustive-deps

  // 메시지는 memo 라 같은 함수를 받는다 - 지금의 동작은 ref 로 읽는다
  const live = useRef(null)
  const itemsOf = (row) => [
    on.move && movable(row) && { id: 'move', label: 'Move to', onSelect: () => on.move(row) },
    row.actions.includes('message') && { id: 'reply', label: 'Reply', icon: IconReply, onSelect: () => on.reply(row) },
    IN_CHAT.has(row.source) && row.actions.includes('open') && { id: 'open', label: 'Open in Chat', icon: IconChat, onSelect: () => on.open(row) },
    row.actions.includes('stop') && { id: 'stop', label: 'Stop', icon: IconStop, disabled: busy.includes(row.id), onSelect: () => on.stop(row) },
    row.actions.includes('archive') && { type: 'sep' },
    row.actions.includes('archive') && { id: 'archive', label: 'Archive', disabled: busy.includes(row.id), onSelect: () => on.archive(row) },
  ].filter(Boolean)
  live.current = { on, menu, itemsOf }
  const calls = useMemo(() => ({
    select: (row) => live.current.on.select(row), reply: (row) => live.current.on.reply(row), open: (row) => live.current.on.open(row), stop: (row) => live.current.on.stop(row),
    unsay: setDeleting, resend: (row) => live.current.on.resend(row), discard: (row) => live.current.on.discard(row),
    menu: (row) => live.current.menu.rowProps(live.current.itemsOf(row)),
    button: (row, key) => ({ 'aria-haspopup': 'menu', onClick: (e) => live.current.menu.buttonProps(live.current.itemsOf(row), key).onClick(e) }),
  }), [])

  const onKeyDown = (e) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
    const titles = [...(flow.current?.querySelectorAll('[data-room-title]:not(:disabled)') || [])]
    const at = titles.indexOf(document.activeElement)
    if (at < 0) return
    e.preventDefault()
    titles[Math.min(titles.length - 1, Math.max(0, at + (e.key === 'ArrowDown' ? 1 : -1)))]?.focus()
  }

  return (
    <div className="room-stage">
      {mail?.error && <ErrorState short title="Couldn't load agent messages" onRetry={mail.reload} />}
      <div ref={scroller} className="room-scroll" onScroll={onScroll} data-testid="room-scroll">
        <div ref={flow} className="room-flow">
          {loading && !slots.length ? <SkeletonLines rows={5} label="Loading the channel" className="px-3 py-4" testId="room-loading" />
            : !slots.length ? children
              : (
                <>
                  {older > 0 ? <Button variant="ghost" size="sm" className="self-center" onClick={showEarlier} data-testid="room-earlier">Show earlier ({older})</Button>
                    : olderNote && <p className="room-line text-center" data-testid="room-truncated">{olderNote}</p>}
                  <ol className="room-list" aria-label={label} data-testid="room-list"
                    onPointerMove={(e) => { if (e.pointerType !== 'touch') hold('pointer', true) }} onPointerLeave={() => hold('pointer', false)}
                    onFocus={(e) => { if (e.target.matches(':focus-visible')) hold('focus', true) }}
                    onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) hold('focus', false) }} onKeyDown={onKeyDown}>
                    {items.map((item) => (item.type !== 'message'
                      ? <li key={item.key} role="separator" className="room-day" data-new={item.type === 'new' || undefined} data-testid={item.type === 'new' ? 'room-new' : 'room-day'}>{item.label}</li>
                      : item.row.source === 'mail' ? <ChannelMessage key={item.key} row={item.row} faceOf={faceOf} />
                      : item.row.source === 'project' ? <ProjectNotice key={item.key} project={item.row.project} tree={tree} />
                      : item.row.source === 'said' ? <SaidMessage key={item.key} row={item.row} cont={item.cont} quote={item.quote} on={calls} />
                      : <RoomMessage prompt={prompts?.get(sessionAddress(item.row))} canMove={!!on.move && movable(item.row)} key={item.key} row={item.row} slotKey={item.key} gone={item.gone} still={still} face={faceOf(item.row)} selected={selectedKey === item.key} busy={busy.includes(item.row.id)}
                        menuOpen={menu.buttonProps(null, item.key)['aria-expanded'] === true} waiting={mail?.waiting.get(sessionAddress(item.row))} on={calls} />))}
                  </ol>
                </>
              )}
        </div>
      </div>
      {away && slots.length > 0 && (
        <button type="button" className="room-jump" onClick={toLatest} data-testid="room-jump"><IconArrowDownCircle size={14} /> Jump to latest</button>
      )}
      {menu.element}
      {deleting && <DeleteMessage row={deleting} onDelete={on.unsay} onClose={() => setDeleting(null)} />}
    </div>
  )
}
