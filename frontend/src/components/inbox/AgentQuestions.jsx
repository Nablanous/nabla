// 보고의 물음(D900). 답을 고를 때 보았던 글과 순서가 그대로인지 서버가 다시 잰다.
import { useState } from 'react'
import { api } from '../../api.js'
import { openInChat } from '../../features/engine-chat/engineStatus.js'
import { useDraft } from '../../features/workspace/drafts.js'
import { errorText } from '../../lib/errorText.js'
import { fmtWhen } from '../../lib/format.js'
import { refreshInboxCounts } from '../../lib/liveData.js'
import { Button, ErrorState } from '../ui/index.js'
import SenderFace from './SenderFace.jsx'

function Question({ card, onRemoved }) {
  const [text, setText] = useDraft(`question:${card.id}`)
  const [sending, setSending] = useState(null)
  const [error, setError] = useState(null)
  const busy = sending !== null
  const ready = !!text.trim() && Array.from(text).length <= 2000

  async function decide(action, answer) {
    if (busy) return
    setSending(action)
    setError(null)
    try {
      await api.decideQuestion(card, answer)
    } catch (e) {
      const message = typeof e.body?.detail === 'string' ? e.message : errorText(e, { doing: 'update Inbox' }).line
      setError(message)
      const latest = await refreshInboxCounts(true)
      if (latest && !latest.questions.some((row) => row.revision === card.revision)) onRemoved(message)
      setSending(null)
      return
    }
    setText('')
    await refreshInboxCounts(true)
    setSending(null)
  }

  return (
    <article className="card p-4 space-y-2 text-sm" data-testid="agent-question">
      <h3 className="font-medium whitespace-pre-wrap wrap-anywhere">{card.text}</h3>
      <div className="flex items-center gap-2 text-xs text-mut">
        <SenderFace assignee={card.from} size={20} />
        <span className="truncate">{card.from.name}</span>
        <time className="ml-auto shrink-0" dateTime={card.received_at}>{fmtWhen(card.received_at)}</time>
      </div>
      {error && <ErrorState title={error} />}
      {card.choices.length > 0 && <div className="flex flex-wrap gap-1">
        {card.choices.map((choice, i) =>
          <Button key={choice} size="sm" className="max-w-full" disabled={busy} busy={sending === i}
            onClick={() => decide(i, { choice: i + 1 })}>
            <span className="whitespace-pre-wrap wrap-anywhere">{choice}</span>
          </Button>)}
      </div>}
      <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (ready) decide('send', { text }) }}>
        <input className="input min-w-0 flex-1" aria-label="Other answer" placeholder="Other answer"
          disabled={busy} value={text} onChange={(e) => setText(Array.from(e.target.value).slice(0, 2000).join(''))} />
        <Button type="submit" size="sm" variant="primary" disabled={busy || !ready} busy={sending === 'send'}>Send</Button>
      </form>
      <div className="flex flex-wrap gap-1">
        <Button size="sm" disabled={busy} onClick={() => openInChat(card.thread_id)}>Open chat</Button>
        <Button size="sm" disabled={busy} busy={sending === 'dismiss'} onClick={() => decide('dismiss')}>Dismiss</Button>
      </div>
    </article>
  )
}

export default function AgentQuestions({ cards }) {
  // 지워진 대화의 경우 카드가 사라진 뒤에도 까닭을 보인다.
  const [removed, setRemoved] = useState(null)
  if (!cards.length && !removed) return null
  return (
    <div className="space-y-3">
      {removed && <ErrorState title={removed} action={{ label: 'Close', onClick: () => setRemoved(null) }} />}
      {cards.map((card) => <Question key={card.revision} card={card} onRemoved={setRemoved} />)}
    </div>
  )
}
