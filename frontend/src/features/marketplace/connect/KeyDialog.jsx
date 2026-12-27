// 키 창 - 사람이 승인한 뒤 서버가 `{ kind: "key" }` 로 답하면 키(토큰) 하나를, `{ kind: "client" }` 로 답하면 사람이 만든 OAuth 앱의 client ID · secret 을 붙여 넣는다
// (agent-apps-gallery PRD §3.3 · §6.1; client 는 Slack · Google - 그 앱들은 제공자가 정한 등록을 사람이 먼저 해야 한다). 값은 화면 · 저장소 · 주소 어디에도 남지 않는다:
//   · 입력은 늘 비제어 `type="password"` 다(MaskedInput) - 값이 React 상태에 오르지 않고 `value` 속성으로 직렬화되지도 않는다. 값을 읽는 길은 `input` 참조뿐이고 저장하는 순간에만 읽는다.
//   · 성공하면 입력칸을 비우고 창이 닫힌다. 실패하면 창이 열린 채 오류 한 줄이 선다(값은 그대로 두어 다시 시도할 수 있다 - 세션이 없어 잠금 해제가 열렸다 돌아와도 다시 붙여 넣지 않는다).
//   · `<form>` 을 쓰지 않는다 - 비밀번호 관리자가 이 칸을 "새 비밀번호 저장" 으로 읽지 않게. Enter 는 이 칸들의 핸들러가 받는다.
//   · 값을 다시 보이는 단추가 없다(넣은 직후에도). client ID 도 같은 가린 칸이다 - 값을 화면에 두지 않는다는 규칙에 예외를 만들지 않는다.
// `onSubmit(values)` 는 `{ ok: true }` 또는 `{ error: { line, detail } }` 로 답하는 약속이다 - `key` 는 키 글자 하나를, `client` 는 `{ clientId, clientSecret }` 를 받는다.
// 창을 닫는 것은 부른 쪽이다(성공하면 이 창을 내린다).
import { useEffect, useRef, useState } from 'react'
import ErrorNote from '../../../components/inbox/ErrorNote.jsx'
import Modal, { ModalActions, ModalHeader } from '../../../components/Modal.jsx'
import MaskedInput from '../MaskedInput.jsx'

export default function KeyDialog({ kind = 'key', appName, agentName, hint = '', onSubmit, onClose }) {
  const client = kind === 'client'
  const input = useRef(null)          // 키 또는 client ID
  const secret = useRef(null)         // client secret
  const alive = useRef(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [empty, setEmpty] = useState('')       // 비어 있는 채로 저장을 시도한 칸의 이름(`first` · `secret`)
  useEffect(() => {
    alive.current = true
    if (input.current) input.current.focus()
    return () => { alive.current = false }
  }, [])

  const save = async () => {
    if (busy) return
    // 붙여 넣은 값의 앞뒤 공백 · 줄 끝은 값이 아니다
    const first = input.current ? input.current.value.trim() : ''
    const second = client && secret.current ? secret.current.value.trim() : ''
    if (!first) { setEmpty('first'); if (input.current) input.current.focus(); return }
    if (client && !second) { setEmpty('secret'); if (secret.current) secret.current.focus(); return }
    setBusy(true); setError(null); setEmpty('')
    const result = await onSubmit(client ? { clientId: first, clientSecret: second } : first)
    if (!alive.current) return
    if (result && result.ok) {
      for (const field of [input.current, secret.current]) if (field) field.value = ''
      return
    }
    setBusy(false)
    setError(result && result.error ? result.error : { line: client ? "Couldn't save the sign-in client" : "Couldn't save the key", detail: '' })
  }

  const title = client ? `Sign-in client for ${appName}` : `Paste key for ${appName}`
  const clear = (which) => () => { if (empty === which) setEmpty('') }
  return (
    <Modal portal onClose={onClose} label={title} size="sm" padded boxTestId="key-dialog">
      <ModalHeader title={title} onClose={onClose} />
      <div className="space-y-3" onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); save() } }}>
        {hint
          ? <p className="text-sm text-mut break-words" data-testid="key-hint">{hint}</p>
          : client && <p className="text-sm text-mut">Paste the client ID and secret of the app you made at the maker's site.</p>}
        <MaskedInput id="key-dialog-input" inputRef={input} label={client ? `Client ID for ${appName}` : `Key for ${appName}`}
          placeholder={client ? 'Paste the client ID' : 'Paste the key here'} className="w-full"
          invalid={empty === 'first'} describedBy={empty === 'first' ? 'key-dialog-empty' : undefined} onInput={clear('first')} />
        {client && (
          <MaskedInput id="key-dialog-secret" inputRef={secret} label={`Client secret for ${appName}`} placeholder="Paste the client secret" className="w-full"
            invalid={empty === 'secret'} describedBy={empty === 'secret' ? 'key-dialog-empty' : undefined} onInput={clear('secret')} />
        )}
        {empty && <p id="key-dialog-empty" role="alert" className="text-xs text-err" data-testid="key-empty">{client ? 'Paste the client ID and the secret to continue' : 'Paste a key to continue'}</p>}
        <p className="text-xs text-dim">Saved in this computer's secure storage{client ? '' : ` for ${agentName} only`}.</p>
        <ErrorNote error={error} testId="key-error" textTestId="key-error-text" />
      </div>
      <ModalActions>
        <button type="button" className="btn-secondary" onClick={onClose} data-testid="key-cancel">Cancel</button>
        <button type="button" className="btn-primary btn-lg" disabled={busy} aria-busy={busy || undefined} onClick={save} data-testid="key-save">
          {client ? 'Save and continue' : 'Save key'}
        </button>
      </ModalActions>
    </Modal>
  )
}
