// Nabla network 의 활동 한 줄(D741) - `Sent message to [얼굴] Dots and [얼굴] Duet`. 흐린 글 한 줄 안에 작은 얼굴과 이름만 선다 - 테두리 · 면 · 알약 · 꼬리표 · 주소가 없다.
// 얼굴은 장식이라 읽기 도구에서 숨기고(이름은 옆의 글이 말한다) 줄의 글 전체를 툴팁으로 둔다. 조각은 lib/agentMessages.js 가 짓는다.
import SenderFace from '../../components/inbox/SenderFace.jsx'
import { relTime } from '../../lib/format.js'
import { lineSegments, lineText } from '../../lib/agentMessages.js'

export default function AgentMessageLine({ line, testId = 'agent-message-line' }) {
  if (!line) return null
  const text = lineText(line)
  return (
    <div className="flex min-w-0 items-center gap-2 text-xs text-dim" data-testid={testId} title={text}>
      <span className="min-w-0 truncate">
        {line.lead}
        {lineSegments(line).map((part, i) => (part.person ? (
          <span key={`p:${part.person.key}`} data-testid="agent-message-person">
            {' '}
            <span aria-hidden="true" className="inline-flex align-middle"><SenderFace agent={part.person.agent} name={part.person.name} size={16} /></span>
            {' '}
            <span className="text-mut" data-testid="agent-message-name">{part.person.name}</span>
          </span>
        ) : (
          <span key={`t:${i}`}>{part.text === ',' ? ',' : ` ${part.text}`}</span>
        )))}
      </span>
      {line.at && <span className="ml-auto shrink-0 tabular-nums">{relTime(line.at)}</span>}
    </div>
  )
}
