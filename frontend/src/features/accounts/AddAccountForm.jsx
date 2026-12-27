// Claude Code · Codex · Kimi Code 계정 등록 공용 폼(D173 · D187 · D198 · D721).
// Settings › Agents 와 Agents › Add agent 의 행이 같은 폼을 쓴다. 자격 값은 받지 않고 폴더 경로만 저장한다.
// 기본은 **새 폴더**다 — 비어 있지 않은 기존 폴더는 서버가 거절한다(쓰던 프로필 `~/.claude-personal` 같은 폴더에 Login 이 덮어쓰지
// 않게). 이미 로그인된 폴더를 그대로 쓰려면 `Use an existing folder` 를 켠다 — 그때는 제안 폴더를 채우지 않고 `existing: true` 를 보낸다.
// D640 — 묻는 것은 이름(Account label) 하나다. 아이디와 새 폴더는 그 이름에서 짓고(`accountDraft.js` - 서버 `setup_hint` 의 머리), 폴더 · 기존 폴더 쓰기 ·
// 아이디 · 환경 변수 이름은 `Advanced` 아래에 접어 둔다. 손대지 않은 칸은 **보내는 순간** 다시 짓는다 - 목록을 늦게 읽어 처음 지은 아이디가 이미 쓰인 경우.
// 서버가 폴더 · 아이디 때문에 거절하면 Advanced 를 펴서 그 칸을 보인다. 덮어쓰기는 서버가 같은 잠금 안에서 거절한다(이미 있는 아이디 · 같은 폴더 ·
// 비어 있지 않은 폴더) - 화면은 겹친 누름만 막는다.
// 세 칸은 PrivateInput 이다 - 이름표 · 폴더 · 아이디에 메일을 쳐 넣으면 접히거나 숨는 그 자리에서 칸이 닫혀 가린 글로 서고, 초안은 이 폼의 상태로 남는다(D703)
import { useEffect, useRef, useState } from 'react'
import { PrivateInline, PrivateInput } from '../../components/PrivateText.jsx'
import { useLiveRegistry } from '../../lib/liveData.js'
import { ACCOUNT_ID_RE, accountEnvName, suggestAccountId, suggestConfigDir } from './accountDraft.js'

// 서버 문장 가운데 Advanced 의 칸을 고쳐야 하는 것 - 폴더 · 아이디
const NEEDS_ADVANCED = /folder|directory|account id|agent id/i

/** `onDirtyChange(dirty)` - 보내지 않은 초안(이름표 · 손댄 폴더 · 아이디)이 있는가. 폼을 칸으로 띄운 쪽이 다른 칸으로 옮기기 전에 묻는다(D492). 폼이 내려가면 false */
export default function AddAccountForm({ vendor, vendorName, setup = null, busy = false, onSubmit, onCancel = null, onDirtyChange = null }) {
  const { roster } = useLiveRegistry()
  const [label, setLabel] = useState('')
  const [directory, setDirectory] = useState('')
  const [id, setId] = useState('')
  const [dirTouched, setDirTouched] = useState(false)
  const [idTouched, setIdTouched] = useState(false)
  const [existing, setExisting] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const [err, setErr] = useState('')
  const inFlight = useRef(false)           // 같은 틱의 두 번째 누름 - 상태는 다음 그림에서야 단추를 끈다
  const dirty = Boolean(label.trim() || (dirTouched && directory.trim()) || (idTouched && id.trim()))
  const tellDirty = useRef(onDirtyChange)
  tellDirty.current = onDirtyChange
  useEffect(() => { tellDirty.current?.(dirty) }, [dirty])
  useEffect(() => () => tellDirty.current?.(false), [])

  const takenIds = (roster || []).map((a) => a.id)
  const env = setup?.env || accountEnvName(vendor)
  const disabled = busy || submitting
  const draftDir = (text, useExisting = existing) => (useExisting ? '' : suggestConfigDir(setup?.dir_prefix, text))

  const onLabelChange = (e) => {
    const val = e.target.value
    setLabel(val)
    if (!dirTouched) setDirectory(draftDir(val))
    if (!idTouched) setId(suggestAccountId(vendor, val, takenIds))
  }

  const onExistingChange = (e) => {
    const on = e.target.checked
    setExisting(on)
    // 켜면 제안 폴더를 지운다(기존 폴더는 사람이 고른다), 끄면 손대지 않은 칸만 다시 제안한다
    if (!dirTouched) setDirectory(draftDir(label, on))
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    if (inFlight.current || disabled) return
    // 손대지 않은 칸은 지금의 목록 · 이름으로 다시 짓는다
    const finalId = idTouched ? id.trim() : suggestAccountId(vendor, label, takenIds)
    const finalDir = dirTouched ? directory.trim() : draftDir(label)
    if (!idTouched) setId(finalId)
    if (!dirTouched) setDirectory(finalDir)
    // 접힌 칸에는 브라우저의 required · pattern 검사를 걸지 않는다(접힌 칸을 가리키며 조용히 멈춘다) - 여기서 재고 그 칸을 편다
    if (!finalDir || !ACCOUNT_ID_RE.test(finalId)) {
      setErr(!finalDir ? (existing ? 'Choose the folder that is already signed in.' : 'Choose a folder for this account.')
        : 'Account ID must start with a letter and use only a-z, 0-9, - or _ (up to 32 characters).')
      setAdvanced(true)
      return
    }
    inFlight.current = true
    setErr('')
    setSubmitting(true)
    try {
      const ok = await onSubmit({
        id: finalId,
        label: label.trim(),
        config_dir: finalDir,
        ...(existing ? { existing: true } : {}),
      })
      if (ok) {
        setLabel('')
        setDirectory('')
        setId('')
        setDirTouched(false)
        setIdTouched(false)
        setExisting(false)
        setAdvanced(false)
      }
    } catch (ex) {
      const message = ex?.message || String(ex)
      setErr(message)
      if (NEEDS_ADVANCED.test(message)) setAdvanced(true)
    } finally {
      inFlight.current = false
      setSubmitting(false)
    }
  }

  return (
    <form className="space-y-2" onSubmit={handleSubmit}>
      <label className="text-xs text-dim block">Account label
        {/* 폼은 Add account 를 눌렀을 때만 펼쳐진다(Settings · Add agent 둘 다) — 펼치면 곧 칠 칸으로 간다: Enter 로 열고, 이름을 치고, Enter 로 등록(D518) */}
        <PrivateInput className="input w-full text-sm" aria-label="Account label" editLabel="Edit the label" required maxLength={80} autoFocus
          value={label} onChange={onLabelChange} placeholder={vendorName ? `${vendorName} account label (e.g. Work)` : 'Work'} />
      </label>
      <details open={advanced} onToggle={(e) => setAdvanced(e.currentTarget.open)} data-testid="account-form-advanced">
        <summary className="cursor-pointer select-none text-xs text-mut hover:text-ink">Advanced</summary>
        <div className="space-y-2 pt-2">
          <label className="text-xs text-dim block">Config directory
            <PrivateInput className="input w-full text-sm font-mono" aria-label="Config directory" editLabel="Edit the folder" mono maxLength={1024}
              value={directory} placeholder={existing ? 'Folder that is already signed in' : undefined}
              onChange={(e) => { setDirTouched(true); setDirectory(e.target.value) }} />
          </label>
          <label className="text-xs text-dim flex items-center gap-1.5">
            <input type="checkbox" checked={existing} disabled={disabled}
              aria-label="Use an existing folder that is already signed in" onChange={onExistingChange} />
            Use an existing folder that is already signed in
          </label>
          <label className="text-xs text-dim block">Account ID
            <PrivateInput className="input w-full text-sm font-mono" aria-label="Account ID" editLabel="Edit the ID" mono
              value={id} onChange={(e) => { setIdTouched(true); setId(e.target.value) }} />
          </label>
          <p className="text-xs text-mut font-mono break-all">{env}=<PrivateInline text={directory || '<folder>'} /></p>
        </div>
      </details>
      <p className="text-xs text-dim" data-testid="account-form-hint">
        {existing
          ? "Nabla saves only this folder path and keeps the sign-in that is already there. It never reads, copies or stores it."
          : 'Nabla creates a new empty folder and saves only its path. It never saves what you type.'}
      </p>
      {err && <div role="alert" className="text-xs text-err"><PrivateInline text={err} /></div>}
      <div className="flex items-center gap-2">
        <button className="btn-primary btn-sm" disabled={disabled} type="submit">
          {submitting ? 'Registering…' : 'Register account'}
        </button>
        {onCancel && (
          <button className="btn-secondary btn-sm" disabled={disabled} type="button" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  )
}
