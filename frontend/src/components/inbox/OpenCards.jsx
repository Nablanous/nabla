// 답을 받지 못한 계획 · 질문 카드(D912) - Inbox 오른쪽에 Chat 의 카드 그 자체를 런타임 페이지(`/nabla/card/…`)로 세운다. 답도 그 카드에서 한다.
// 카드가 저장하는 손은 RuntimeChat.jsx 가 놓으므로(`provideRuntimeBuilder`), Chat 을 열지 않은 창에서도 저장할 수 있게 그 모듈을 먼저 읽는다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import RuntimePage from '../../features/chat/RuntimePage.jsx'
import { canOpenInChatThread, openInChat } from '../../features/engine-chat/engineStatus.js'
import { errorText } from '../../lib/errorText.js'
import { fmtWhen } from '../../lib/format.js'
import { fullWhen } from '../../lib/fullWhen.js'
import { refreshInbox, refreshOpenCards } from '../../lib/liveData.js'
import { cardSender } from '../../lib/needsYou.js'
import { intervalWhileVisible } from '../../lib/visiblePoll.js'
import { openCardRows } from '../../lib/waitingDecisions.js'
import ActivityIndicator from '../ActivityIndicator.jsx'
import { Button } from '../ui/index.js'
import ErrorNote, { DecisionError } from './ErrorNote.jsx'
import SenderFace from './SenderFace.jsx'

const WATCH_MS = 3000
const PAGE = 'min-h-[160px] w-full min-w-0'

let builder = null
const readBuilder = () => {
  builder ??= import('../../features/chat/RuntimeChat.jsx').catch(() => { builder = null })
  return builder
}

function OpenCard({ card, onOpenChat }) {
  const [ready, setReady] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  useEffect(() => {
    let live = true
    readBuilder().then(() => { if (live) setReady(true) })
    return () => { live = false }
  }, [])

  const { name, face } = cardSender(card)
  const when = fmtWhen(card.shownAt)
  const path = `/nabla/card/${encodeURIComponent(card.threadId)}/${encodeURIComponent(card.itemId)}`
  const dismiss = async () => {
    setBusy(true)
    setProblem(null)
    try {
      await api.engine.dismissOpenCard(card.itemId)
      await refreshInbox(true)
    } catch (error) {
      setProblem(errorText(error, { doing: 'dismiss this card' }))
    } finally {
      setBusy(false)
    }
  }

  return (
    <article className="min-w-0 space-y-3 text-sm" data-testid="open-card" data-item-id={card.itemId} data-thread-id={card.threadId}>
      <header className="flex min-w-0 flex-wrap items-start justify-between gap-x-3 gap-y-2">
        <div className="flex min-w-0 grow basis-64 items-start gap-3">
          <SenderFace assignee={face} rosterAgentId={face.agent_id} size={32} />
          <div className="min-w-0 flex-1 space-y-0.5">
            <h3 className="text-sm font-medium text-ink break-words" data-testid="open-card-sender">{name || 'Agent'}</h3>
            <p className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-xs text-mut">
              {card.threadTitle && <span className="min-w-0 break-words" data-testid="open-card-thread">{card.threadTitle}</span>}
              {when && <time className="shrink-0 tabular-nums text-dim" dateTime={card.shownAt} title={fullWhen(card.shownAt)} data-testid="open-card-when">{when}</time>}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-1">
          {canOpenInChatThread(card.threadId)
            && <Button variant="ghost" size="sm" data-testid="open-card-open-chat" onClick={() => openInChat(card.threadId)}>Open in Chat</Button>}
          <Button variant="ghost" size="sm" busy={busy} data-testid="open-card-dismiss" onClick={dismiss}>Dismiss</Button>
        </div>
      </header>
      {card.wroteAfter && <p className="text-xs text-mut" data-testid="open-card-wrote-after">You wrote in this chat after this card.</p>}
      <DecisionError error={problem} testId="open-card-error" textTestId="open-card-error-text" />
      {ready
        ? <RuntimePage key={path} path={path} name="card" title={card.threadTitle || 'Chat card'} className={PAGE}
          away="This card is available while Chat is running." doing="open this card" onOpenChat={onOpenChat} />
        : <div className={`flex items-center justify-center ${PAGE}`}><ActivityIndicator label="Loading" className="text-sm text-dim" /></div>}
    </article>
  )
}

export default function OpenCards({ rows, error = null, active = true, onOpenChat = null }) {
  const [card] = openCardRows(rows)
  // 카드 안의 답은 엔진만 안다. 고른 것이 카드인 동안과 목록을 못 읽은 동안에만 3초마다 다시 읽는다
  const watching = active && Boolean(card || error)
  useEffect(() => (watching ? intervalWhileVisible(() => { refreshOpenCards() }, WATCH_MS) : undefined), [watching])
  if (!card && !error) return null
  return (
    <section aria-label="Chat card" data-testid="inbox-open-cards" className="space-y-3">
      <ErrorNote error={error ? errorText(error, { doing: 'read the cards waiting in Chat' }) : null} testId="open-cards-error" textTestId="open-cards-error-text" />
      {card && <OpenCard key={card.itemId} card={card} onOpenChat={onOpenChat} />}
    </section>
  )
}
