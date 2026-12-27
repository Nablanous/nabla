// 봇 대화 입력창 아래의 `@` 안내(D596) - lib/mentions.js 가 찾은 봇 · 에이전트를 한 줄씩 말한다. 봇 줄은 닿지 않는다는 사실, 에이전트 줄은 글이 이 대화의
// 에이전트에게 간다는 말이다. 쓴 글은 바꾸지 않는다. 줄의 단추(`action`)는 부르는 쪽이 주면 선다 - 봇 대화 보기는 주지 않는다(옆 대화 · 상대 바꾸기는 Chat 화면과 함께 걷었다, D654).
import { useMemo } from 'react'
import { useLivePersonalAgents } from '../../lib/liveData.js'
import { botsFrom } from '../../lib/mentions.js'

/** 판정이 읽는 봇 목록 - 글에 `@` 가 있는 동안만 Agent Hub › Personal Agents 와 같은 개요를 읽는다(읽은 줄은 앱이 나눠 쓴다) */
export function useMentionBots(text) {
  const asked = typeof text === 'string' && text.includes('@')
  const { rows } = useLivePersonalAgents(asked)
  return useMemo(() => botsFrom(rows), [rows])
}

/** `notes` - `mentionNotes` 의 줄, `onAction(action)` - 줄의 단추(줄에 `action` 이 있을 때), `disabled` - 그 단추를 지금 누를 수 없다 */
export default function MentionNote({ notes, onAction = null, disabled = false, className = '' }) {
  if (!Array.isArray(notes) || !notes.length) return null
  return (
    <div role="status" data-testid="mention-note" className={`space-y-1 text-xs text-mut ${className}`}>
      {notes.map((n) => (
        <p key={n.key} data-testid="mention-note-line" data-kind={n.kind} className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span>{n.text}</span>
          {n.action && onAction && (
            <button type="button" className="tail-action" disabled={disabled} onClick={() => onAction(n.action)} data-testid="mention-note-action"
              data-action={n.action.kind}>{n.action.label}</button>
          )}
        </p>
      ))}
    </div>
  )
}
