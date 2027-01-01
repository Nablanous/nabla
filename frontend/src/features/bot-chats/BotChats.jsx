// Inbox 의 봇 대화 카드(D654) - 연결이 MCP 로 연 봇 대화(D587) 가운데 지시가 사람의 승인(D551)을 기다리는 것만 선다. 승인은 그 대화 안에서 한다.
// 비서(D763)는 제 대화에서 사람에게 묻고 곧바로 시작하므로 여기에 서지 않는다. 도는 대화 · 끝난 대화는 Chat 의 사이드바와 Agent Hub 에 있다.
// 봇이 부리는 에이전트의 이름은 적지 않는다(D790) - 봇의 하네스로 읽힌다. 그 이름은 승인 카드가 말한다
import { useState } from 'react'
import BotFace from '../../components/BotFace.jsx'
import ErrorNote from '../../components/inbox/ErrorNote.jsx'
import { Button } from '../../components/ui/index.js'
import { errorText } from '../../lib/errorText.js'
import { faceOf, operatorIdentity } from '../../lib/operatedChat.js'
import { openBotChatInChat } from '../engine-chat/engineStatus.js'
import BotChatDialog from './BotChatDialog.jsx'

function BotChatCard({ row, avatars, onOpen }) {
  const who = operatorIdentity(row.doc)
  return (
    <article className="card card-raised p-4 space-y-3" data-testid="inbox-bot-chat" data-session-id={row.id} data-state={row.state}>
      <header className="flex items-center gap-2.5">
        <BotFace face={faceOf(who, avatars)} size={24} />
        <div className="min-w-0">
          <h3 className="text-base font-medium text-ink break-words">{row.title || 'Untitled chat'}</h3>
          <p className="text-sm text-mut" data-testid="inbox-bot-chat-line">{who?.name}</p>
        </div>
      </header>
      <Button variant="primary" onClick={() => onOpen(row.id)}>Open chat</Button>
    </article>
  )
}

/** `rows` 는 승인을 기다리는 줄, `avatars` 는 봇들의 그림 표(D593), `error` 는 그 읽기의 실패, `onChanged` 는 사람의 동작 뒤 다시 읽는다 */
export default function BotChats({ rows, avatars, error = null, onChanged = null }) {
  const [open, setOpen] = useState(null)
  const openThread = (sid) => {
    if (!openBotChatInChat(sid)) setOpen(sid)
  }
  return (
    <>
      <ErrorNote error={error ? errorText(error, { doing: 'load the bot chats' }) : null} testId="inbox-bot-chats-error" />
      {rows.map((row) => <BotChatCard key={row.id} row={row} avatars={avatars} onOpen={openThread} />)}
      {/* 승인해 줄이 사라져도 연 창은 남는다 - 사람이 그 답을 보고 있다. Inbox 의 열은 바로 아래 자식의 폭을 묶으므로 상자 없는 칸에 둔다 */}
      {open && <div className="contents"><BotChatDialog sid={open} onClose={() => { setOpen(null); onChanged?.() }} onChanged={onChanged} /></div>}
    </>
  )
}
