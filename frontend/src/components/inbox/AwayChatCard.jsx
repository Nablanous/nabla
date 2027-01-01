// 다른 컴퓨터의 대화에서 기다리는 카드 · 엔진 요청(D919) - 줄을 누르면 곧바로 그 컴퓨터의 Chat 으로 열리고, Inbox 가 처음 고른 자리에서는 여기서도 열 수 있다.
import { openEnvironmentInChat } from '../../features/engine-chat/engineStatus.js'
import { engineKindWord } from '../../lib/agentsWaiting.js'
import { fmtWhen } from '../../lib/format.js'
import { fullWhen } from '../../lib/fullWhen.js'
import { cardSender, openCardTitle } from '../../lib/needsYou.js'
import AgentAvatar, { OtherPictures } from '../AgentAvatar.jsx'
import TeamIcon from '../cards/TeamIcon.jsx'
import { Button } from '../ui/index.js'

const EMPTY_PICTURES = new Map()

export default function AwayChatCard({ row }) {
  if (!row || (row.kind !== 'awayCard' && row.kind !== 'awayRequest')) return null
  const { item } = row
  const isCard = row.kind === 'awayCard'
  const card = isCard ? item.card : null
  const request = isCard ? null : item.request
  const title = isCard ? openCardTitle(card) : (request.title || engineKindWord(request.kind))
  const sender = isCard ? cardSender(card) : { name: request.agent?.name || '', face: { agent_id: request.agent?.rosterAgent || null } }
  const whenRaw = isCard ? card.shownAt : request.createdAt
  const when = fmtWhen(whenRaw)
  const sub = [sender.name, item.computer].filter(Boolean).join(' · ')
  const canOpen = Boolean(item.environmentId && item.threadId)

  return (
    <article
      className="card card-raised min-w-0 p-4 space-y-4 text-sm"
      data-testid="away-chat-card"
      data-device-id={item.deviceId}
      data-thread-id={item.threadId}
      data-kind={row.kind}
    >
      <header className="flex items-start gap-3 min-w-0">
        <OtherPictures.Provider value={EMPTY_PICTURES}>
          {sender.face?.team_id ? <TeamIcon members={[]} size={32} /> : <AgentAvatar agentRef={sender.face?.agent_id || null} size={32} />}
        </OtherPictures.Provider>
        <div className="min-w-0 flex-1 space-y-0.5">
          <h3 className="text-base font-medium text-ink break-words" data-testid="away-chat-title">{title}</h3>
          <p className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-xs text-mut">
            <span className="min-w-0 break-words" data-testid="away-chat-who">{sub}</span>
            {when && <time className="shrink-0 tabular-nums text-dim" dateTime={whenRaw} title={fullWhen(whenRaw)}>{when}</time>}
          </p>
          {card?.threadTitle && <p className="text-xs text-dim break-words" data-testid="away-chat-thread">{card.threadTitle}</p>}
        </div>
      </header>
      {canOpen && (
        <div className="flex items-center justify-end">
          <Button
            variant="primary"
            data-testid="away-open-chat"
            onClick={() => openEnvironmentInChat(item.environmentId, { label: item.computer, threadId: item.threadId })}
          >
            Open in Chat
          </Button>
        </div>
      )}
    </article>
  )
}
