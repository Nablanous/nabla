// 봇 대화 창(D654) - 봇 대화 보기(BotChat)를 창 하나로 띄운다. Inbox 의 Bot chats 구역과 Workspace 의 방이 같은 창을 연다.
// 승인 · 멈춤 · 닫기 · 사람의 지시 · 넘겨받기 · 돌려주기는 BotChat 이 Chat 안에 있던 때와 같은 라우트를 부르고, 브라우저 세션 요구는 서버가 판정한다.
// 보내지 않은 지시가 있으면 닫기 전에 묻는다(창 밖을 눌러서는 닫히지 않는다 - 쓰던 글을 잃지 않게). 사람의 얼굴 · 이름은 로그인한 사람의 프로필이다.
// 창이 열릴 때와 닫힐 때 그 대화를 읽음으로 둔다(세션 상태의 읽음 표지, `markBotChatSeen`) - 안 그러면 Inbox 의 줄이 늘 굵은 채 남는다.
import { useEffect, useState } from 'react'
import Modal from '../../components/Modal.jsx'
import { useAsk } from '../../components/AskBox.jsx'
import { useAccessStatus } from '../../lib/access/accessStatus.js'
import { profileOf } from '../profile/profile.js'
import BotChat from './BotChat.jsx'
import { markBotChatSeen } from './useBotChats.js'

/** `sid` 는 그 봇 대화, `onClose` 는 창을 닫는다, `onChanged` 는 사람의 동작 뒤 부르는 쪽의 목록을 다시 읽게 한다 */
export default function BotChatDialog({ sid, onClose, onChanged = null }) {
  const { status } = useAccessStatus()
  const [dirty, setDirty] = useState(false)
  const { askConfirm, askEl } = useAsk()
  useEffect(() => {
    markBotChatSeen(sid)
    return () => { markBotChatSeen(sid) }
  }, [sid])
  const requestClose = async () => {
    if (dirty && !(await askConfirm('Discard your unsent message?', { confirmLabel: 'Discard', danger: true }))) return
    onClose()
  }
  return (
    <Modal onClose={requestClose} label="Bot chat" boxTestId="bot-chat-dialog" closeOnBackdrop={false}
      className="w-[min(960px,100%)] h-[min(85vh,900px)] flex flex-col overflow-hidden">
      <BotChat sid={sid} active onChanged={onChanged} profile={profileOf(status)} onClose={requestClose} onDirtyChange={setDirty} />
      {askEl}
    </Modal>
  )
}
