// 봇 대화 보기(D587) - 연결(Grok Bot · dot …)이 MCP 로 연 대화를 사람이 지켜보고 다스리는 칸이다. Nabla 의 Chat 화면을 걷은 뒤(D651 2단계 · D654)
// Inbox 의 Bot chats 구역과 Workspace 의 방이 이 칸을 창(BotChatDialog)으로 연다 - 라우트 · 브라우저 세션 요구는 Chat 안에 있던 때와 같다.
// 대화록과 큐는 서버가 쥐고 이 화면은 읽고 · 승인하고 · 멈추고 · 닫기만 한다(화면은 이 대화를 저장하지 않는다 - 서버도 통째 저장을 409 로 막는다).
// 머리(D596): 제목 · 시작한 봇(얼굴 + 이름) · 대화 상대 에이전트(얼굴 + 이름) · 상태. 작업 폴더 · 권한은 에이전트 표지의 툴팁이고 늘 보이는 사실 줄은 없다.
// 대화록: 질문은 보낸 이(봇 이름)와 시각, 답은 에이전트 이름과 Markdown(끝나지 못한 답은 오류 · 경고 톤과 한 낱말). 그 아래 지금 도는 차례(`Running` · Stop)와 큐.
// 승인을 기다리는 첫 지시에는 카드 - 조건과 `Approve this message` · `Approve this chat` · `Reject`. 비서(D763)는 제 대화에서 묻고 곧바로 시작하므로 이 카드는 비서가 아닌
// 이 PC 의 앱이 연 대화에만 선다.
//   · 실시간은 서버의 `operated.status` 를 따라 2초(일이 남았다) · 5초(쉼) 읽기다. 이 보기가 보이고 브라우저 탭도 보이는 동안만 돌고, 닫힌 대화는 읽지 않는다. 늦게 온 답이 방금 누른 결과를 덮지 않게 차례로 거른다.
//   · 승인은 브라우저 세션만이다 - 서버가 판정하고 화면은 서버의 문장을 그대로 보인다.
//   · 화자(D593): 지시의 머리 줄은 그 지시를 보낸 봇의 얼굴(BotFace)과 이름(`Nablanous PM`), 답의 머리 줄은 에이전트의 얼굴과 이름이다(#415 의 답 머리 줄과 같은 꼴).
//     봇이 스스로 말한 이름이 연결의 이름과 다르면 승인 카드 · 이름의 툴팁이 그 연결을 밝힌다 - 신원은 봇이 말한 것이고 승인은 그 연결에 선다. 이름에 `via MCP` 를 붙이지 않는다(D596).
//   · 사람의 개입(D595): 바닥의 입력창으로 소유자가 언제든 지시를 보낸다(`Send` - 도는 차례를 기다린다 · `Send now` - 도는 차례를 끊고 먼저 돈다). 머리의 `Take over` 는
//     대화를 넘겨받아 봇의 새 지시를 막고 `Hand back` 이 돌려준다. 사람의 줄 · 차례는 프로필 얼굴과 프로필이 말하는 이름(모르면 `You`)으로 선다 - 봇의 얼굴 · 이름을 빌리지 않는다.
//   · Chat 화면에 기대던 두 길은 그 화면과 함께 걷었다(D654): 답을 옆 대화로 넘기는 `Pass to agent`(side chat)와 닫힌 대화를 사람의 새 대화로 잇는 `Continue in a new chat`.
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import AgentAvatar, { HarnessMark } from '../../components/AgentAvatar.jsx'
import Markdown from '../../components/Markdown.jsx'
import BotFace from '../../components/BotFace.jsx'
import IconButton from '../../components/IconButton.jsx'
import StateWord from '../../components/StateWord.jsx'
import { Button } from '../../components/ui/index.js'
import { IconX } from '../../components/icons.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import BotChatComposer from './BotChatComposer.jsx'
import Avatar from '../profile/Avatar.jsx'
import { catalogEntry } from '../../lib/chatModel.js'
import { friendlyModelLabel } from '../../lib/format.js'
import { activityLabel } from '../../lib/projects.js'
import { useLiveRegistry } from '../../lib/liveData.js'
import { agentFacts, answerState, approvalTarget, composerState, connectionName, controlAction, docAvatars,
  faceOf, guardOwnerName, isTakenOver, operatorIdentity, operatorName, ownerNameOf, pollDelay, queueRows, rowIdentity, speakerTitle, starterTitle,
  statusWord, transcript, viaConnection } from '../../lib/operatedChat.js'
import { mailRows, placeMail, threadAvailable } from '../../lib/networkMail.js'
import { NetworkDivider, NetworkThreadDialog } from './NetworkMail.jsx'
import { announceBotChatsChanged } from './useBotChats.js'

const NEAR_BOTTOM = 80
const FACE = 24
// 사람의 지시마다 새 이름표 - 서버가 같은 이름표의 같은 글을 한 번만 받는다(이중 클릭 · 재시도)
const newRequestId = () => (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
  ? crypto.randomUUID() : `u-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`)
const BUBBLE = 'w-fit max-w-full rounded-2xl bg-panel2 px-4 py-2.5 text-base text-ink whitespace-pre-wrap break-words'

const timeLabel = (iso, now) => {
  const at = activityLabel(iso, now)
  return at === '—' ? '' : at
}

// 머리 줄 - 얼굴(있으면) · 이름 · 덧붙임 · 시각. 얼굴이 있는 줄은 #415 의 답 머리 줄(`turn-header`)과 같은 크기 · 굵기다. `whoTitle` 은 이름의 툴팁(봇이면 연결을 밝힌다)
function Said({ who, whoTitle = '', face = null, children, when, now }) {
  const at = timeLabel(when, now)
  return (
    <div className="flex items-center gap-2 min-w-0" data-testid="operated-header">
      {face}
      {who && <span className={`truncate ${face ? 'text-sm font-medium text-ink' : 'text-xs font-medium text-ink'}`} data-testid="operated-speaker"
        title={whoTitle || undefined}>{who}</span>}
      {children}
      {at && <time className="shrink-0 text-xs text-dim" dateTime={when}>{at}</time>}
    </div>
  )
}

const botFace = (who, avatars, size = FACE) => (who ? <BotFace face={faceOf(who, avatars)} size={size} /> : null)

function Row({ message, agent, agentRef, agentOf, avatars, ownerFace, now }) {
  if (message.role === 'user') {
    // 사람의 줄은 사람의 얼굴 · 이름이다(D595) - 봇의 얼굴 · 툴팁을 달지 않는다
    return (
      <li className="space-y-1.5" data-testid="operated-message" data-role="user" data-from={message.byOwner ? 'owner' : 'bot'}>
        <Said who={message.who} whoTitle={message.byOwner ? '' : speakerTitle(message.identity)}
          face={message.byOwner ? ownerFace : botFace(message.identity, avatars)} when={message.timestamp} now={now} />
        <div className={BUBBLE}>{message.text}</div>
      </li>
    )
  }
  const state = answerState(message.status)
  const tone = state ? (state.tone === 'err' ? 'text-err' : 'text-warn') : ''
  return (
    <li className="space-y-1.5" data-testid="operated-message" data-role="assistant" data-status={message.status || undefined}>
      <Said who={agent} face={<AgentAvatar agent={agentOf(message.speaker || agentRef)} agentRef={message.speaker || agentRef} size={FACE} />}
        when={message.timestamp} now={now}>
        {state && <span className={`shrink-0 text-xs font-medium ${tone}`}>{state.word}</span>}
      </Said>
      {state ? <p className={`text-sm whitespace-pre-wrap break-words ${tone}`}>{message.text}</p> : <Markdown>{message.text}</Markdown>}
    </li>
  )
}

function ApprovalCard({ doc, item, agent, avatars, busy, onDecide }) {
  const { models } = useLiveRegistry()
  const model = doc.model?.submodel ? friendlyModelLabel(catalogEntry(models, doc.model), doc.model.submodel) : 'Default model'
  const effort = doc.effort || 'Default effort'
  const who = item.who || operatorIdentity(doc)
  const via = viaConnection(who)
  return (
    <section aria-label="Approve this instruction" className="rounded-xl border border-line2 bg-panel px-4 py-3 space-y-2" data-testid="operated-approval">
      <div className="flex items-center gap-2 min-w-0">
        {botFace(who, avatars, 20)}
        <p className="min-w-0 text-sm text-ink"><span className="font-medium" data-testid="operated-approval-who">{who?.name || operatorName(doc)}</span> wants to run this instruction.</p>
      </div>
      {via && <p className="text-xs text-mut" data-testid="operated-approval-via" title="The bot chose this name and picture">Sent {via}</p>}
      <div className={BUBBLE}>{item.text}</div>
      <p className="text-xs text-mut" data-testid="operated-approval-facts">{[agent, model, effort, doc.permission === 'edits' ? 'Can edit files' : 'Plan only',
        doc.workspace_ref || 'Scratch folder'].join(' · ')}</p>
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" size="sm" disabled={busy} onClick={() => onDecide('approve', item.id, 'message')} data-testid="operated-approve">Approve this message</Button>
        <Button variant="secondary" size="sm" disabled={busy} onClick={() => onDecide('approve', item.id, 'chat')}
          title={`Run this and the next instructions sent through ${connectionName(doc)} in this chat for ${doc.operated?.grant_hours || 24} hours`}
          data-testid="operated-approve-chat">Approve this chat</Button>
        <Button variant="secondary" size="sm" disabled={busy} onClick={() => onDecide('reject', item.id)} data-testid="operated-reject">Reject</Button>
      </div>
    </section>
  )
}

/** `sid` 는 그 대화, `initial` 은 부르는 쪽이 이미 읽은 문서(없으면 null), `active` 는 이 보기가 보이는가, `onChanged` 는 부르는 쪽의 목록을 다시 읽게 한다,
 *  `profile` 은 로그인한 사람의 프로필(`profileOf`) - 사람의 줄의 얼굴 · 이름, `onClose` 는 머리의 Close 단추(없으면 단추가 없다),
 *  `onDirtyChange(dirty)` 는 입력창에 보내지 않은 글이 있는가 - 창이 닫기 전에 묻는 데 쓴다 */
export default function BotChat({ sid, initial = null, active = true, embedded = false, onChanged, profile = null, onClose = null, onDirtyChange = null }) {
  // 답 머리 줄의 에이전트 얼굴은 로스터 문서로 고른다(#415 의 답 머리 줄과 같은 얼굴 - 하네스 id 가 아닌 에이전트 id 도 제 마크를 얻는다)
  const roster = useLiveRegistry().roster
  const [raw, setDoc] = useState(initial || null)     // 서버가 준 그대로 - 화면은 아래의 `doc`(주인 이름과 겹치는 봇 신원을 걷은 것)만 그린다
  const [readError, setReadError] = useState('')
  const [busy, setBusy] = useState(false)
  const [actError, setActError] = useState('')
  const [threadWith, setThreadWith] = useState('')    // 두 에이전트 사이 대화 창(D628) - 메일을 보낸 연결의 주소(`pa:<id>`)
  const alive = useRef(true)
  const seq = useRef(0)
  const applied = useRef(0)
  const changed = useRef(onChanged)
  changed.current = onChanged
  const scrollRef = useRef(null)
  const stick = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const apply = (mine, answer) => {
    if (!alive.current || !answer || mine < applied.current) return
    applied.current = mine
    setDoc(answer)
  }

  useEffect(() => {
    if (!active) return undefined
    let stopped = false
    let timer = 0
    const read = () => {
      clearTimeout(timer)
      if (stopped || document.visibilityState !== 'visible') return
      const mine = ++seq.current
      api.chatSession(sid).then((answer) => {
        if (stopped) return
        apply(mine, answer)
        setReadError('')
        const wait = pollDelay(answer)
        if (wait) timer = setTimeout(read, wait)
      }, (e) => {
        if (stopped) return
        setReadError((e && e.message) || String(e))
        timer = setTimeout(read, 5000)
      })
    }
    const onVisible = () => { if (document.visibilityState === 'visible') read() }
    read()
    document.addEventListener('visibilitychange', onVisible)
    return () => { stopped = true; clearTimeout(timer); document.removeEventListener('visibilitychange', onVisible) }
  }, [sid, active])  // eslint-disable-line react-hooks/exhaustive-deps

  const ownerName = ownerNameOf(profile)
  // 봇이 주인과 같은 이름을 말하면 그 봇은 연결의 이름 · 얼굴로 선다(D596) - 대화록 · 머리 · 큐 · 승인 카드 · 바닥 줄이 모두 이것을 읽는다
  const doc = useMemo(() => guardOwnerName(raw, ownerName), [raw, ownerName])
  const rows = doc ? transcript(doc, ownerName) : []
  const queue = doc ? queueRows(doc) : []
  // Nabla network(D592) - 다른 에이전트가 이 대화에 보낸 메일. 대화록의 그 시각 자리에 접히는 한 줄로 선다
  const mail = mailRows(doc?.network)
  const slots = placeMail(rows.map((m) => m.timestamp), mail)
  const signature = `${rows.length}:${doc?.running?.id || ''}:${queue.length}:${mail.length}`
  useLayoutEffect(() => {
    const el = scrollRef.current
    if (el && stick.current) el.scrollTop = el.scrollHeight
  }, [signature])
  const onScroll = () => {
    const el = scrollRef.current
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM
  }

  const act = async (work) => {
    if (busy) return false
    setBusy(true)
    setActError('')
    const mine = ++seq.current
    try {
      const answer = await work()
      apply(mine, answer)
      changed.current?.()
      return true
    } catch (e) {
      if (alive.current) setActError((e && e.message) || String(e))
      return false
    } finally {
      if (alive.current) setBusy(false)
    }
  }
  const decide = (kind, requestId, scope) => act(() => (kind === 'approve' ? api.approveChatInstruction(sid, requestId, scope) : api.rejectChatInstruction(sid, requestId)))
  const stop = (close) => act(async () => {
    const out = await api.stopOperatedChat(sid, close)
    announceBotChatsChanged()
    return out
  })
  const settle = (nextSettled) => act(async () => {
    const out = await api.settleOperatedChat(sid, nextSettled)
    announceBotChatsChanged()
    return out
  })
  const say = (message, interrupt) => act(() => api.sendOperatedChatMessage(sid, newRequestId(), message, interrupt))
  const takeOver = () => act(() => api.takeOverOperatedChat(sid))
  const handBack = () => act(() => api.handBackOperatedChat(sid))

  const closeButton = (className) => (onClose
    ? <IconButton label="Close" icon={IconX} size="md" onClick={onClose} className={className} data-testid="operated-dialog-close" />
    : null)

  if (!doc) {
    return (
      <div className="relative flex-1 flex items-start justify-center px-6 py-16" data-testid="operated-chat">
        {closeButton('absolute right-3 top-3')}
        {readError ? <ErrorState title="Couldn't load this chat" detail={readError} />
          : <ActivityIndicator label="Loading chat" className="text-sm text-dim" live />}
      </div>
    )
  }

  const now = Date.now()
  const agent = doc.operated?.agent_name || doc.agent || 'Agent'
  // 이 보기는 봇 대화다 - 연결이 보낸 묶음은 그 연결과 운영 연결 사이 대화를 연다(D628)
  const openThread = (group) => (threadAvailable(group, true) ? () => setThreadWith(group.from) : undefined)
  const agentOf = (id) => (Array.isArray(roster) ? roster.find((a) => a && a.id === id) : null) || null
  const name = operatorName(doc)
  const running = doc.running
  const starter = operatorIdentity(doc)
  const avatars = docAvatars(doc)
  const runningWho = running ? (rowIdentity(running, doc) || starter) : null
  const status = doc.operated?.status || ''
  const target = approvalTarget(doc)
  const closed = !!doc.closed
  const taken = isTakenOver(doc)
  const compose = composerState(doc)
  const drive = controlAction(doc)
  // 사람의 줄 · 차례의 얼굴은 프로필 얼굴이다(D595). 봇의 얼굴은 그 봇의 얼굴(BotFace, D593)이다
  const ownerFace = <Avatar profile={profile} size={FACE} />
  const runningByOwner = running?.author === 'owner'
  const facts = agentFacts(doc)
  const accountLabel = doc.operated?.account_label || doc.operator?.account_label || ''
  // 입력창의 `@이름`(D596) - 이 대화의 봇(연결 id 로도 찾는다)과 켜진 에이전트를 판정에 준다. 에이전트 줄은 글이 이 대화의 에이전트에게 간다는 말뿐이다(옆 대화는 걷었다)
  const mention = { current: doc.agent || '', operatorId: doc.operator?.id || '', connection: connectionName(doc), agentName: agent,
    agents: (Array.isArray(roster) ? roster : []).filter((a) => a && a.id && a.enabled !== false).map((a) => ({ id: a.id, name: a.name || a.id })) }

  return (
    <div className="flex-1 min-h-0 flex flex-col" data-testid="operated-chat" data-session-id={doc.id} data-status={status || undefined}>
      {/* 머리 - 제목 · 시작한 봇 · `with` 와 대화 상대 에이전트 · 상태. 상대는 봇의 하네스가 아니라 봇이 일을 맡긴 에이전트다(D790). 이름이 길면 각자의 칸 안에서 줄어든다 */}
      <div className={"px-5 py-3 shrink-0 flex items-center gap-3 min-w-0"} data-testid="operated-head">
        <h2 className="min-w-0 truncate text-base font-medium text-ink" title={doc.title || ''}>{doc.title || 'Untitled chat'}</h2>
        <span className="inline-flex min-w-0 max-w-[16rem] shrink-0 items-center gap-1.5 text-xs text-mut" data-testid="operated-bot" title={starterTitle(doc)}>
          {botFace(starter, avatars, 16)}
          <span className="min-w-0 truncate" data-testid="operated-bot-name">{accountLabel ? `${name} (${accountLabel})` : name}</span>
        </span>
        <span className="inline-flex min-w-0 max-w-[16rem] shrink-0 items-center gap-1.5 text-xs text-mut" data-testid="operated-agent" title={facts || undefined}>
          <span className="text-dim">with</span>
          <AgentAvatar agent={agentOf(doc.agent)} agentRef={doc.agent} size={16} /><span className="min-w-0 truncate" data-testid="operated-agent-name">{agent}</span><HarnessMark agent={agentOf(doc.agent)} agentRef={doc.agent} />
        </span>
        {statusWord(status) && <span className="shrink-0 text-xs text-mut" data-testid="operated-status">{statusWord(status)}</span>}
        {taken && !closed && (
          <StateWord tone="waiting" className="shrink-0" data-testid="operated-taken">Taken over</StateWord>
        )}
        <div className="ml-auto flex items-center gap-2 shrink-0">
          {drive && (
            <Button variant="secondary" size="sm" disabled={busy} onClick={drive.kind === 'release' ? handBack : takeOver}
              data-testid={drive.kind === 'release' ? 'operated-handback' : 'operated-takeover'}
              title={drive.kind === 'release' ? `Let ${name} send instructions again` : `Stop what ${name} has queued and take the wheel`}>{drive.label}</Button>
          )}
          {closeButton('shrink-0')}
        </div>
      </div>
      {readError && <ErrorState className="px-5 pt-2 shrink-0" title="Couldn't refresh this chat" detail={readError} />}

      <div ref={scrollRef} onScroll={onScroll} className="flex-1 min-h-0 overflow-y-auto" data-testid="operated-transcript">
        <div className="max-w-3xl mx-auto w-full px-5 py-5 space-y-5">
          {(rows.length > 0 || mail.length > 0) && (
            <ol aria-label="Messages" className="space-y-5">
              {rows.map((m, i) => (
                <Fragment key={m.id || `${m.replyTo || 'm'}-${i}`}>
                  {slots[i].map((group) => <li key={`net-${group.key}`}><NetworkDivider group={group} agentName={agent} now={now} onOpenThread={openThread(group)} /></li>)}
                  <Row message={m} agent={agent} agentRef={doc.agent} agentOf={agentOf} avatars={avatars} ownerFace={ownerFace} now={now} />
                </Fragment>
              ))}
              {slots[rows.length].map((group) => <li key={`net-${group.key}`}><NetworkDivider group={group} agentName={agent} now={now} onOpenThread={openThread(group)} /></li>)}
            </ol>
          )}
          {running && (
            <div className="space-y-1.5" data-testid="operated-running">
              <div className="flex items-center gap-2 min-w-0">
                <Said who={runningByOwner ? ownerName : (runningWho?.name || name)} whoTitle={runningByOwner ? '' : speakerTitle(runningWho)}
                  face={runningByOwner ? ownerFace : botFace(runningWho, avatars)} when={running.started_at || running.at} now={now}>
                  <ActivityIndicator label="Running" tone="live" className="shrink-0" live />
                </Said>
                <Button variant="secondary" size="sm" className="ml-auto shrink-0" onClick={() => stop(false)} disabled={busy} busy={busy}
                  data-testid="operated-stop" title="Stop this instruction">Stop</Button>
              </div>
              <div className={BUBBLE}>{running.text}</div>
            </div>
          )}
          {target && <ApprovalCard doc={doc} item={target} agent={agent} avatars={avatars} busy={busy} onDecide={decide} />}
          {queue.filter((q) => q.id !== target?.id).length > 0 && (
            <ol aria-label="Waiting instructions" className="space-y-3">
              {queue.filter((q) => q.id !== target?.id).map((q) => (
                <li key={q.id} className="space-y-1" data-testid="operated-queued">
                  <div className="flex items-center gap-1.5 min-w-0 text-xs text-mut">
                    {q.byOwner ? <Avatar profile={profile} size={16} /> : botFace(q.who, avatars, 16)}
                    <span className="truncate" title={q.byOwner ? undefined : (speakerTitle(q.who) || undefined)}>
                      {q.waiting ? 'Waiting for your approval' : 'Queued'} · {q.byOwner ? ownerName : (q.who?.name || name)}</span>
                  </div>
                  <div className="w-fit max-w-full rounded-2xl border border-dashed border-line2 px-4 py-2.5 text-sm text-mut whitespace-pre-wrap break-words">{q.text}</div>
                </li>
              ))}
            </ol>
          )}
          {actError && <p role="alert" className="text-sm text-err" data-testid="operated-error">{actError}</p>}
        </div>
      </div>

      <div className="shrink-0 border-t border-line px-5 py-3 space-y-2" data-testid="operated-footer">
        {compose.show && <BotChatComposer running={compose.interrupt} busy={busy} name={name} onSend={say} mention={mention} onDirtyChange={onDirtyChange} />}
        <div className="flex items-center justify-end gap-3">
          {closed ? (
            <Button variant="secondary" size="sm" className="shrink-0" disabled={busy} onClick={() => settle(false)} data-testid="operated-reopen"
              title="Move this thread back to active chats">Reopen</Button>
          ) : (
            <div className="flex items-center gap-1.5 shrink-0">
              {!running && queue.length === 0 && (
                <Button variant="secondary" size="sm" disabled={busy} onClick={() => settle(true)} data-testid="operated-settle"
                  title="Archive this finished thread into Settled">Settle</Button>
              )}
              <Button variant="secondary" size="sm" disabled={busy} onClick={() => stop(true)} data-testid="operated-close"
                title={`Stop it and take no more instructions from ${name}`}>Close chat</Button>
            </div>
          )}
        </div>
      </div>
      {threadWith && <NetworkThreadDialog sid={sid} withAddress={threadWith} now={now} onClose={() => setThreadWith('')} />}
    </div>
  )
}
