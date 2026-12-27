// 봇 대화의 입력창(D595) - 사람의 지시. Enter 로 보내고(Shift+Enter 는 줄바꿈) `Send now` 는 도는 차례를 끊고 곧바로 보낸다 - 도는 차례가 있을 때만 서고, 보낸 지시는 봇의 지시 앞에 선다.
// 글 상자는 보내기가 성공해야 비워진다 - 서버가 거절하면(닫힘 · 큐 가득 · 세션 만료) 쓴 글이 남는다. `onSend(message, interrupt)` 는 성공하면 참을 돌려주는 약속이다.
// `@이름`(D596) - lib/mentions.js 의 판정에 `where: 'bot'` 을 준다. 이 대화의 봇은 알림이 가지 않고 다음에 대화를 읽을 때 본다는 한 줄, 다른 봇은 닿지 않는다는 한 줄,
// 에이전트는 글이 이 대화의 에이전트에게 간다는 한 줄이다. 그 줄의 옛 단추(`Pass to …` - 옆 대화)는 Chat 화면과 함께 걷었다(D654). 쓴 글은 바꾸지 않는다.
// 보내지 않은 글은 잃을 것이다(D492) - 등록부(`useDirtyGuard`)에 오르고(Save 는 없다 - 보내기는 사람이 Send 를 누르는 일이다), 창이 닫기 전에 묻도록 `onDirtyChange` 로 알린다.
import { useEffect, useRef, useState } from 'react'
import MentionNote, { useMentionBots } from './MentionNote.jsx'
import { botsWithHost, findMentions, mentionNotes } from '../../lib/mentions.js'
import { isComposingKey } from '../../lib/shortcuts.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'

/** `mention` - `{ agents, current, operatorId, connection, agentName }`(없으면 `@` 안내가 없다), `onDirtyChange(dirty)` - 보내지 않은 글이 있는가 */
export default function BotChatComposer({ running = false, busy = false, name = 'The bot', onSend, mention = null, onDirtyChange = null }) {
  const [text, setText] = useState('')
  const box = useRef(null)
  const message = text.trim()
  const dirty = message !== ''
  useDirtyGuard({ label: `Bot chat · message to ${name}`, dirty, discard: () => setText('') })
  const reported = useRef(onDirtyChange)
  reported.current = onDirtyChange
  useEffect(() => { reported.current?.(dirty) }, [dirty])
  useEffect(() => () => reported.current?.(false), [])
  const listed = useMentionBots(text)
  // 이 대화의 봇이 후보의 맨 앞이다 - 봇이 말한 이름(`@nablanouspm`)으로도, 연결의 이름(`@grokbot`)으로도 그 봇이 걸린다
  const bots = mention ? botsWithHost(listed, { id: mention.operatorId, name, aliases: [mention.connection] }) : listed
  const notes = mention
    ? mentionNotes(findMentions(text, { bots, agents: mention.agents, current: mention.current }),
      { where: 'bot', operator: name, operatorId: mention.operatorId, agentName: mention.agentName }).map((n) => ({ ...n, action: null }))
    : []
  const send = async (interrupt) => {
    if (busy || !message) return
    const sent = message
    if (await onSend(sent, interrupt)) {
      // 보내는 동안 고쳐 쓴 글은 지우지 않는다 - 보낸 글 그대로일 때만 비운다(교차 리뷰 2회차)
      setText((now) => (now.trim() === sent ? '' : now))
      box.current?.focus()
    }
  }
  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !isComposingKey(e)) {
      e.preventDefault()
      send(false)
    }
  }
  return (
    <div data-testid="operated-composer">
      <div className="flex items-end gap-2">
        <textarea ref={box} value={text} rows={1} onChange={(e) => setText(e.target.value)} onKeyDown={onKeyDown}
          placeholder={`Message this chat. ${name} can read it.`} aria-label="Message this chat" maxLength={16000}
          className="input flex-1 min-h-[40px] max-h-40 resize-none py-2" data-testid="operated-composer-input" />
        <div className="flex shrink-0 gap-2">
          {running && (
            <button type="button" className="btn-secondary btn-sm" disabled={busy || !message} onClick={() => send(true)} data-testid="operated-send-now"
              title="Stop the running turn and send this first">Send now</button>
          )}
          <button type="button" className="btn-primary btn-sm" disabled={busy || !message} onClick={() => send(false)} data-testid="operated-send"
            title={running ? 'Send after the running turn finishes' : 'Send'}>Send</button>
        </div>
      </div>
      <MentionNote notes={notes} className="mt-1.5" />
    </div>
  )
}
