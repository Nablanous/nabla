// Inbox 의 `Chats to approve` 구역(D654) - 연결이 MCP 로 연 봇 대화(D587) 가운데 지시가 사람의 승인(D551)을 기다리는 것만 선다. 줄을 누르면 그 대화를 연다.
// 비서(D763)는 제 대화에서 사람에게 묻고 곧바로 시작하므로 여기에 서지 않는다. 도는 대화 · 끝난 대화는 Chat 의 사이드바와 Agent Hub 에 있다.
// 줄은 캔버스의 목록 줄(`.list-row`, D701)이다 - 얼굴 · 제목 · 그 봇의 이름. 구역이 이미 "승인을 기다린다" 고 말하므로 줄마다 상태를 되풀이하지 않고,
// 봇이 부리는 에이전트의 이름은 적지 않는다(D790) - 봇의 하네스로 읽힌다. 그 이름은 승인 카드가 말한다
import { useMemo, useState } from 'react'
import BotFace from '../../components/BotFace.jsx'
import CountTitle from '../../components/CountTitle.jsx'
import ErrorNote from '../../components/inbox/ErrorNote.jsx'
import { errorText } from '../../lib/errorText.js'
import { faceOf, listAvatars, operatorIdentity } from '../../lib/operatedChat.js'
import { openBotChatInChat } from '../engine-chat/engineStatus.js'
import BotChatDialog from './BotChatDialog.jsx'
import { needsApproval } from './botChats.js'

function BotChatRow({ row, avatars, onOpen }) {
  const who = operatorIdentity(row.doc)
  const title = row.title || 'Untitled chat'
  return (
    <li>
      <button type="button" onClick={() => onOpen(row.id)} data-testid="inbox-bot-chat" data-session-id={row.id} data-state={row.state}
        title={`Open ${title}`} className="list-row">
        {who && <span className="list-row-face"><BotFace face={faceOf(who, avatars)} size={24} /></span>}
        <span className="list-row-text">
          <span className={`list-row-title${row.unread ? ' font-semibold' : ''}`}>{title}</span>
          <span className="list-row-meta" data-testid="inbox-bot-chat-line">{who?.name}</span>
        </span>
      </button>
    </li>
  )
}

/** `rows` 는 `useBotChats` 의 줄(승인을 기다리는 것만 그린다), `error` 는 그 읽기의 실패, `onChanged` 는 사람의 동작 뒤 다시 읽는다. 줄도 오류도 없으면 아무것도 그리지 않는다 */
export default function BotChats({ rows, error = null, onChanged = null }) {
  const [open, setOpen] = useState(null)
  // 봇 대화의 그림 표(D593) - 서버는 목록 응답에서 그림마다 처음 쓰는 줄에만 data: URL 을 싣는다. 받은 줄 전체에서 모은다
  const avatars = useMemo(() => listAvatars(rows.map((row) => row.doc)), [rows])
  const openThread = (sid) => {
    if (!openBotChatInChat(sid)) setOpen(sid)
  }
  const waiting = rows.filter(needsApproval)
  return (
    <>
      {(waiting.length > 0 || error) && (
        <section aria-label="Chats to approve" data-testid="inbox-bot-chats" className="space-y-1">
          <CountTitle count={waiting.length}>Chats to approve</CountTitle>
          {error && <ErrorNote error={errorText(error, { doing: 'load the bot chats' })} testId="inbox-bot-chats-error" />}
          {waiting.length > 0 && (
            <ul className="space-y-0.5" aria-label="Chats to approve">
              {waiting.map((row) => <BotChatRow key={row.id} row={row} avatars={avatars} onOpen={openThread} />)}
            </ul>
          )}
        </section>
      )}
      {/* 승인해 줄이 사라져도 연 창은 남는다 - 사람이 그 답을 보고 있다. Inbox 의 열은 바로 아래 자식의 폭을 묶으므로 상자 없는 칸에 둔다 */}
      {open && <div className="contents"><BotChatDialog sid={open} onClose={() => { setOpen(null); onChanged?.() }} onChanged={onChanged} /></div>}
    </>
  )
}
