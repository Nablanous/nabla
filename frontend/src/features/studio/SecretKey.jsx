// 비밀 변수 하나(D769) - 이름과 저장 여부, 그리고 값을 넣는 칸. 값은 이 PC 의 키링에만 있고 화면에는 돌아오지 않는다(칸은 비제어라 값이 화면 상태에도 오르지 않는다).
// Studio 의 MCP 서버와 번들이 싣는 서버가 같이 쓴다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { Button } from '../../components/ui/index.js'
import { studioError } from '../../lib/studioError.js'
import { keyProblem } from '../agent-hub/connect/connectModel.js'
import MaskedInput from '../marketplace/MaskedInput.jsx'

/** `secret` - `{ env, configured }` · `onSaved()` - 저장한 뒤 목록을 다시 읽는다 */
export default function SecretKey({ secret, onSaved }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const input = useRef(null)
  const opener = useRef(null)
  const turned = useRef(false)
  // 단추와 칸이 서로 자리를 바꾸므로 키보드 초점도 따라 옮긴다
  const turn = (next) => { turned.current = true; setProblem(''); setOpen(next) }
  useEffect(() => { if (turned.current) (open ? input : opener).current?.focus() }, [open])
  const save = async (event) => {
    event.preventDefault()
    const value = input.current.value.trim()
    const why = keyProblem(value, { mcp: true })
    if (why) { setProblem(why); return }
    setBusy(true); setProblem('')
    try { await api.saveSecureKey(secret.env, value); await onSaved(); turn(false) } catch (err) { setProblem(studioError(err, { doing: 'save the key' }).line) } finally { setBusy(false) }
  }
  return (
    <div className="flex flex-col gap-1.5" data-secret={secret.env}>
      <div className="flex min-h-7 items-center gap-3">
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-ink">{secret.env}</span>
        <span className={`text-xs ${secret.configured ? 'text-mut' : 'text-err'}`}>{secret.configured ? 'Saved' : 'Missing'}</span>
        {!open && <Button ref={opener} size="sm" onClick={() => turn(true)}>{secret.configured ? 'Replace' : 'Add'}</Button>}
      </div>
      {open && (
        <form className="flex items-center gap-2" onSubmit={save}>
          <MaskedInput inputRef={input} className="flex-1" label={`${secret.env} value`} placeholder="Paste the key" invalid={!!problem} />
          <Button onClick={() => turn(false)} disabled={busy}>Cancel</Button>
          <Button variant="primary" type="submit" busy={busy}>Save</Button>
        </form>
      )}
      {problem && <p role="alert" className="text-xs text-err">{problem}</p>}
    </div>
  )
}
