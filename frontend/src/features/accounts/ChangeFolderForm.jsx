// 계정의 폴더를 **이미 로그인된 다른 폴더**에 다시 잇는 줄 안 폼(Settings 계정 줄 · Usage 카드 공용).
// 폴더 경로 하나만 받는다. 자격 값은 받지 않고 Nabla 는 그 폴더의 로그인을 읽지도 복사하지도 옮기지도 않으며 옛 폴더도 건드리지 않는다.
// 검증은 서버가 한다(절대 로컬 경로 · 있는 폴더 · 다른 등록이 안 쓰는 폴더) - 거절 사유는 그대로 이 폼 안에 보인다.
// `onSubmit(body)` 는 실패하면 던져야 한다(메시지가 폼의 오류 글이 된다). 성공하면 부른 쪽이 폼을 닫는다.
// 폴더 칸은 PrivateInput 이다 - 친 경로에 메일이 들면 접히거나 숨는 그 자리에서 칸이 닫혀 가린 글로 서고, 초안은 그대로 남는다(D703).
// `onDirtyChange(dirty)` - 보내지 않은 폴더 초안이 있는가(AddAccountForm 과 같은 약속). 폼을 띄운 쪽이 그것을 미저장 등록부에 올린다(D492 · D746). 폼이 내려가면 false
import { useEffect, useRef, useState } from 'react'
import { PrivateInline, PrivateInput } from '../../components/PrivateText.jsx'

export default function ChangeFolderForm({ id, name, envName, busy = false, onSubmit, onCancel, onDirtyChange = null }) {
  const [dir, setDir] = useState('')
  const [err, setErr] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const input = useRef(null)
  const disabled = busy || submitting
  const dirty = Boolean(dir.trim())
  const tellDirty = useRef(onDirtyChange)
  tellDirty.current = onDirtyChange
  useEffect(() => { tellDirty.current?.(dirty) }, [dirty])
  useEffect(() => () => tellDirty.current?.(false), [])
  // 제출 중에는 입력칸이 잠겨 포커스를 잃는다 - 거절되면 고칠 수 있게 돌려준다
  useEffect(() => { if (err) input.current?.focus() }, [err])

  const submit = async (e) => {
    e.preventDefault()
    const next = dir.trim()
    if (!next) { setErr('Enter the folder you are signed in with'); return }
    setErr('')
    setSubmitting(true)
    try { await onSubmit({ config_dir: next, existing: true }) }
    catch (ex) { setErr(ex?.message || String(ex)) }
    finally { setSubmitting(false) }
  }

  return (
    <form className="space-y-1.5 pt-1" onSubmit={submit} data-testid={`account-relink-${id}`}>
      <label className="text-xs text-dim block">New folder
        <PrivateInput className="input w-full text-sm font-mono" aria-label={`New folder for ${name}`} editLabel="Edit the new folder" mono
          maxLength={1024} autoFocus ref={input} value={dir} disabled={disabled} placeholder="Folder that is already signed in"
          onChange={(e) => setDir(e.target.value)} />
      </label>
      <p className="text-xs text-mut font-mono break-all">{envName}=<PrivateInline text={dir.trim() || '<folder>'} /></p>
      <p className="text-xs text-dim">
        The old folder stays as it is
      </p>
      {err && <div role="alert" className="text-xs text-err" data-testid={`account-relink-error-${id}`}><PrivateInline text={err} /></div>}
      <div className="flex items-center gap-2">
        <button className="btn-primary btn-sm" type="submit" disabled={disabled}>{submitting ? 'Saving…' : 'Save folder'}</button>
        <button className="btn-secondary btn-sm" type="button" disabled={submitting} onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}
