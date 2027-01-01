// 글을 보내는 칸(D766) - 방의 입력칸, 세션 칸의 답장, 공유 세션의 다음 요청이 한 꼴을 쓴다. Enter 는 보내기, Shift+Enter 는 줄바꿈이고 입력기의 조합 중 Enter 는 입력기의 몫이다.
// 글칸은 글만큼 자란다. `bar` 를 주면 글칸 아래에 줄이 서고 그 오른쪽 끝이 보내기다(왼쪽은 부르는 쪽의 고르기). 없으면 보내기가 글칸 옆에 선다. `note` 는 맨 아래의 한 줄이다.
// 앞서 보낸 것이 닿았는지 모르면(`retry`) 보내기 자리에 화살표 대신 `Retry` 가 글자로 선다 - 누르면 무슨 일이 되는지 보여야 한다.
// 채널에서는(`assistants`) `@` 로 비서를 부른다(D911, useCallNames.jsx).
import { useEffect, useId, useRef } from 'react'
import IconButton from '../../components/IconButton.jsx'
import { IconArrowUp } from '../../components/icons.jsx'
import Button from '../../components/ui/Button.jsx'
import { isComposingKey } from '../../lib/shortcuts.js'
import { useCallNames } from './useCallNames.jsx'

const NONE = []

/** `note` 로 서는 한 줄 - 앞서 보낸 것이 닿았는지 모른다(`line`). `again` 은 그래도 새것으로 보내는 단추의 글이다 */
export function Unconfirmed({ line, again, busy, onAgain }) {
  return (
    <span role="alert" className="flex items-center gap-2 text-xs text-mut">
      <span className="min-w-0 flex-1">{line}</span>
      <Button variant="ghost" size="sm" disabled={busy} onClick={onAgain}>{again}</Button>
    </span>
  )
}

/** `focusKey` 가 참인 값으로 바뀔 때마다 글칸이 포커스를 받는다. `ready` 는 글 말고 갖춰야 할 것이 갖춰졌나다. 보내는 동안(`busy`)은 글을 고칠 수 없다.
 *  `retry` 는 다시 보내도 되는 까닭 한 줄이다(`Retry` 의 툴팁). `assistants` 는 이 글에서 부를 수 있는 비서이고 `onSend(ids)` 는 글이 부른 비서들의 id 를 받는다 */
export default function MessageBox({ label, placeholder, value, onChange, onSend, onFocus, ready = true, busy = false, focusKey = null, retry = '', bar = null, note = null, assistants = NONE, testId }) {
  const field = useId()
  const input = useRef(null)
  const names = useCallNames({ input, value, onChange, assistants })
  useEffect(() => { if (focusKey) input.current?.focus({ preventScroll: true }) }, [focusKey])
  // 보내기를 눌렀으면 그 단추는 보내는 동안 꺼지고 `Retry` 로 바뀌기도 한다 - 끝난 뒤 포커스가 갈 곳을 잃었으면 글칸이 받는다
  const sending = useRef(false)
  useEffect(() => {
    const box = input.current
    if (sending.current && !busy && box) {
      const at = box.ownerDocument.activeElement
      if (!at || at === box.ownerDocument.body || at.disabled) box.focus({ preventScroll: true })
    }
    sending.current = busy
  }, [busy])
  const can = ready && !busy && value.trim() !== ''
  const send = (e) => { e.preventDefault(); if (can) onSend(names.called()) }
  const onKeyDown = (e) => { if (!names.onKeyDown(e) && e.key === 'Enter' && !e.shiftKey && !isComposingKey(e)) send(e) }
  const button = retry ? <Button type="submit" size="sm" title={retry} disabled={!can} busy={busy} data-testid={`${testId}-send`}>Retry</Button>
    : <IconButton type="submit" label="Send" icon={IconArrowUp} size="md" disabled={!can} aria-busy={busy || undefined} data-testid={`${testId}-send`} />
  return (
    <form className="composer" onSubmit={send} aria-label={label} data-testid={testId}>
      {names.list}
      <div className="composer-line">
        <label htmlFor={field} className="sr-only">{label}</label>
        <textarea id={field} ref={input} rows={1} className="composer-input" value={value} readOnly={busy} placeholder={placeholder}
          {...names.field} onChange={(e) => { names.moved(e); onChange(e.target.value) }} onFocus={onFocus} onKeyDown={onKeyDown} data-testid={`${testId}-input`} />
        {!bar && button}
      </div>
      {bar && <div className="composer-bar"><div className="composer-picks">{bar}</div>{button}</div>}
      {note && <div className="composer-note">{note}</div>}
    </form>
  )
}
