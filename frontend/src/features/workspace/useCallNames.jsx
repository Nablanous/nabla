// 글칸에서 `@` 를 치면 부를 수 있는 비서의 목록이 그 위에 선다(D911, 판정은 callNames.js). ↑ ↓ 로 옮기고 Enter 와 Tab 으로 고르며 Esc 로 닫는다. 포커스는 글칸에 남는다 -
// 목록의 자리는 `aria-activedescendant` 가 말한다. 줄은 얼굴, 이름, 마지막으로 연락한 때다: 원격 앱의 비서는 깨울 수 없어 다음에 연락할 때 읽는다.
import { useId, useLayoutEffect, useRef, useState } from 'react'
import SenderFace from '../../components/inbox/SenderFace.jsx'
import { contactInfo } from '../../lib/personalAgent.js'
import { isComposingKey } from '../../lib/shortcuts.js'
import { useEscape } from '../../lib/useEscape.js'
import { callAt, calledIn, namesFor, pickedWith, writeName } from './callNames.js'

const NONE = []

/** `input` 은 글칸의 ref, `assistants` 는 `[{id, name, service, last_contact_at}]` 다(비었으면 아무 일도 하지 않는다). `list` 는 글칸의 칸에 놓을 목록, `field` 는 글칸에 더할 속성이고
 *  `onKeyDown(e)` 은 그 키를 목록이 썼으면 참이다. `called()` 는 지금 글이 부르는 비서들의 id 다 */
export function useCallNames({ input, value, onChange, assistants }) {
  const id = useId()
  const [caret, setCaret] = useState(null)             // 글칸에 포커스가 없으면 null
  const [closed, setClosed] = useState(null)           // 골랐거나 Esc 로 닫은 `@` 의 자리와, 그 뒤가 이렇게 시작하는 동안은 다시 열지 않는다는 글
  const [cursor, setCursor] = useState(0)
  const picked = useRef({})
  const goTo = useRef(null)
  const asked = caret === null || !assistants.length ? null : callAt(value, caret)
  const shut = !!asked && closed?.at === asked.at && asked.query.startsWith(closed.until)
  const rows = asked && !shut ? namesFor(assistants, asked.query) : NONE
  const open = rows.length > 0
  const at = Math.min(cursor, rows.length - 1)

  // 고른 이름을 적은 글이 그려진 다음 커서를 그 뒤에 둔다
  useLayoutEffect(() => {
    if (goTo.current === null || !input.current) return
    input.current.focus({ preventScroll: true })
    input.current.setSelectionRange(goTo.current, goTo.current)
    goTo.current = null
  })
  useEscape(() => setClosed({ at: asked.at, until: '' }), { enabled: open, overlay: false })

  const moved = (e) => { setCaret(e.target.selectionStart); setCursor(0) }
  const pick = (one) => {
    const next = writeName(value, asked, one.name)
    picked.current = pickedWith(picked.current, one)
    goTo.current = next.caret
    setCaret(next.caret); setClosed({ at: asked.at, until: `${one.name} ` }); setCursor(0)
    onChange(next.text)
  }
  const onKeyDown = (e) => {
    if (!open || isComposingKey(e)) return false
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key]
    if (!step && !(['Enter', 'Tab'].includes(e.key) && !e.shiftKey)) return false
    e.preventDefault()
    if (step) setCursor((at + step + rows.length) % rows.length); else pick(rows[at])
    return true
  }
  const list = open && (
    <ul id={id} role="listbox" aria-label="Assistants" className="menu call-names" data-testid="call-names">
      {rows.map((one, i) => (
        <li key={one.id} id={`${id}-${i}`} role="option" aria-selected={i === at} data-active={i === at || undefined} className="menu-item" ref={i === at ? (el) => el?.scrollIntoView({ block: 'nearest' }) : null}
          onMouseDown={(e) => e.preventDefault()} onMouseMove={() => setCursor(i)} onClick={() => pick(one)}>
          <SenderFace agent={{ service: one.service }} name={one.name} size={20} />
          <span className="call-names-name">{one.name}</span>
          <span className="call-names-fact">{contactInfo(one.last_contact_at).text}</span>
        </li>
      ))}
    </ul>
  )
  const field = assistants.length ? {
    onSelect: (e) => setCaret(e.target.selectionStart), onBlur: () => setCaret(null), 'aria-autocomplete': 'list', ...(open ? { 'aria-controls': id, 'aria-activedescendant': `${id}-${at}` } : {}),
  } : {}
  return { list, field, moved, onKeyDown, called: () => calledIn(value, assistants, picked.current) }
}
