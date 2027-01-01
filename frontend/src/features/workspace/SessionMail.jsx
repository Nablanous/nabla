// 세션 사이의 메시지 한 통을 그리는 조각(D766 · D910) - 얼굴(`EndFace`), 원문(`SaidWords`), 차례를 연 메시지(`TurnMail`)다. 방의 옆 칸과 공유 세션의 대화록과 Chat 의 채널이 함께 쓴다.
import { useLayoutEffect, useRef, useState } from 'react'
import PersonFace from '../../components/PersonFace.jsx'
import { AssistantIconView } from '../../components/inbox/SenderFace.jsx'
import Button from '../../components/ui/Button.jsx'
import AgentFace from './AgentFace.jsx'
import { When } from './RoomTimeline.jsx'
import { linkParts } from './roomModel.js'
import { plainBody } from './sessionFlow.js'

/** 말한 이나 들은 이의 얼굴 - 사람이면 머리글자, 아는 세션이면 그 에이전트의 얼굴이다 */
export function EndFace({ end, faceOf, size }) {
  if (end.address?.startsWith('pa:')) return <AssistantIconView address={end.address} name={end.name} size={size} />
  if (end.person) return <PersonFace person={{ name: end.name, face: { initials: end.person.initials || '?', color: 'mut' } }} size={size} />
  return <AgentFace face={end.session && faceOf ? faceOf(end.session) : { agentRef: end.name }} size={size} />
}

/** 메시지의 원문 - 주소는 눌러 열지 않는다. `clamp` 이면 여섯 줄에서 접고, 넘칠 때만 `Show more` 가 선다. 넘치는지는 그려진 높이로 잰다 */
export function SaidWords({ words, label, clamp = false, testId }) {
  const ref = useRef(null)
  const [more, setMore] = useState(false)
  const [expanded, setExpanded] = useState(false)
  useLayoutEffect(() => {
    const el = ref.current
    if (!clamp || !el) { setMore(false); return undefined }
    const measure = () => { if (!expanded) setMore(el.scrollHeight > el.clientHeight + 1) }
    measure()
    if (typeof ResizeObserver === 'undefined') return undefined
    const watch = new ResizeObserver(measure)
    watch.observe(el)
    return () => watch.disconnect()
  }, [words, clamp, expanded])
  return (
    <>
      <div ref={ref} role="group" className="room-said" tabIndex={-1} data-room-title="" data-clamp={clamp && !expanded ? '' : undefined} aria-label={label} data-testid={testId}>
        {linkParts(words).map((part, i) => (part.url ? <bdi key={i}>{part.text}</bdi> : part.text))}
      </div>
      {clamp && more && (
        <span className="room-message-do">
          <Button size="sm" variant="ghost" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? 'Show less' : 'Show more'}</Button>
        </span>
      )}
    </>
  )
}

/** 차례를 연 메시지 한 통 `{id, from, body, at, fact}` - 얼굴 · 보낸 이 · 시각 아래에 원문이 선다. `faceOf` 는 세션의 얼굴의 재료(`facesOf`)다 */
export function TurnMail({ mail, faceOf }) {
  const words = plainBody(mail.body)
  const nameOnly = mail.from.address && !mail.from.address.startsWith('pa:') && !mail.from.session
  return (
    <div className="room-turn-mail" data-testid="session-asked-mail" data-message-id={mail.id || undefined}>
      {!nameOnly && <span className="room-message-face"><EndFace end={mail.from} faceOf={faceOf} size={32} /></span>}
      <div className={nameOnly ? 'min-w-0 col-span-2' : 'min-w-0'}>
        <div className="room-message-head">
          <span className="room-message-name min-w-0" title={mail.from.name}>{mail.from.name}</span>
          <span className="room-message-end">{mail.fact && <span className="room-message-meta">{mail.fact}</span>}<When at={mail.at} /></span>
        </div>
        {words && <SaidWords words={words} label={`Message from ${mail.from.name}`} clamp testId="session-asked-body" />}
      </div>
    </div>
  )
}
