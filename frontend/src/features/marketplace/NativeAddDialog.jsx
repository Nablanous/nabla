// 에이전트 자기 설정에 앱 하나를 넣는 창 - Apps 목록(AgentAppList)의 자기 설정 줄(NativeRow)의 `Add` 가 연다. 넣는 일은 그 에이전트의 공식 길(CLI 의 `mcp add` 또는
// 문서에 적힌 설정 파일)이고, 넣은 뒤에는 그 에이전트가 어느 세션에서든(자기 TUI 에서도) 그 앱을 본다.
// 보이는 것: 앱의 마크와 `Add <앱> to <에이전트>`, 칸(고르기 · 글 · 폴더), 누르기 전에 알아야 할 것(처음 시작할 때 npm 에서 내려받는 패키지 - D618 3), 귀속 문장을 요구하는 마크(Vercel)의
// 작은 글. 실제로 돌 명령(`Runs` · `Edits` - 칸을 채우면 자리표가 그 값으로 바뀐다, 보이기만 하는 글이고 명령은 서버가 다시 짓는다)과 에이전트 · 앱의 공식 문서는 접힌 `Details` 에 있다.
// 주 단추는 넣은 뒤 로그인까지 이어지면 `Add and sign in` 이다. 쓰기는 목록이 맡는다(`onAdd` 가 실패를 돌려주고 성공이면 목록이 닫는다).
// 폴더 칸의 `Choose` 는 폴더 고르기 창(FolderPicker)을 이 창의 형제로 연다 - 이 창의 Tab 가두기에 걸리지 않고 위에 선다.
import { useEffect, useId, useRef, useState } from 'react'
import FolderPicker from '../../components/FolderPicker.jsx'
import IconButton from '../../components/IconButton.jsx'
import Modal, { ModalActions } from '../../components/Modal.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import { IconX } from '../../components/icons.jsx'
import { ErrorState } from '../../components/ui/index.js'
import AppLogo from './AppLogo.jsx'
import { TRADEMARKS, addLabel, commandLine, displayPreview, downloadsNote, initialValues, optionProblem, optionValues, optionsReady } from './nativeView.js'

function OptionField({ option, value, onChange, onPick, onEnter }) {
  const id = useId()
  const problem = optionProblem(option, value)
  if (option.kind === 'choice') {
    return (
      <div data-testid={`native-option-${option.id}`}>
        <p className="mb-1 text-xs font-medium text-mut">{option.label}</p>
        <SegTabs value={value} onChange={onChange} options={option.choices.map((c) => ({ value: c.value, label: c.label }))} label={option.label} />
      </div>
    )
  }
  return (
    <div data-testid={`native-option-${option.id}`}>
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-mut">{option.label}</label>
      <div className="flex items-center gap-2">
        <input id={id} className="input min-w-0 flex-1" value={value} autoComplete="off" spellCheck={false} aria-invalid={problem ? true : undefined}
          aria-describedby={problem ? `${id}-problem` : undefined} onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); onEnter() } }} />
        {option.kind === 'folder' && <button type="button" className="btn-secondary shrink-0" onClick={onPick}>Choose</button>}
      </div>
      {problem && <p id={`${id}-problem`} role="alert" className="mt-1 text-xs text-err">{problem}</p>}
    </div>
  )
}

/**
 * app - 카탈로그 앱(`appRow`). native - 이 에이전트의 그 앱 줄(`nativeApp`). agentName - 에이전트 이름. route - 보기의 `route`(에이전트 공식 문서).
 * locked - 이 에이전트의 다른 자기 설정 쓰기가 도는 중이다. onAdd(options) - 목록이 쓰기를 돌리고 이 창이 보일 실패(`appsFailure` 또는 한 줄)를 돌려준다(성공이면 '').
 */
export default function NativeAddDialog({ app, native, agentName, route, locked = false, onClose, onAdd }) {
  const [values, setValues] = useState(() => initialValues(native.options))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [picking, setPicking] = useState('')       // 폴더를 고르는 칸의 id
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const ready = !!native.add && optionsReady(native.options, values)
  const command = commandLine(native.add)
  const preview = displayPreview(command.text, native.options, values)
  const title = `Add ${app.name} to ${agentName}`
  const agentDocs = route.docs[0] || ''
  const appDocs = native.docs[0] || app.docsUrl
  // 누르기 전에 알아야 할 것 - 처음 시작할 때 내려받는 것, 그 에이전트가 따로 묻는 것(Cursor Agent 의 승인 - 서버의 `add.note`)
  const notes = [downloadsNote(native, agentName), native.add ? native.add.note : ''].filter(Boolean)
  const why = locked && !busy ? 'Wait until the change on this agent is saved' : undefined
  const set = (id, value) => setValues((cur) => ({ ...cur, [id]: value }))

  const submit = async () => {
    if (!ready || locked || busy) return
    setBusy(true); setError(null)
    let failure = null
    try {
      failure = await onAdd(optionValues(native.options, values))
    } finally {
      // 성공이면 목록이 이 창을 닫았다. 끝나기 전에 닫힌 창이면 실패는 목록이 그 앱의 줄에 세운다
      if (alive.current) setBusy(false)
    }
    if (alive.current && failure) setError(typeof failure === 'string' ? { title: failure } : failure)
  }

  return (
    <>
      <Modal portal onClose={onClose} label={title} size="md" padded boxTestId="native-add" className="flex max-h-[88vh] flex-col">
        <div className="mb-4 flex items-center gap-3">
          <AppLogo id={app.id} name={app.name} size={24} />
          <h2 className="min-w-0 flex-1 truncate text-base font-medium text-ink">{title}</h2>
          <IconButton label="Close" icon={IconX} size="md" onClick={onClose} className="shrink-0" />
        </div>
        <div className="min-h-0 space-y-4 overflow-y-auto" data-app={app.id}>
          {native.options.map((o) => (
            <OptionField key={o.id} option={o} value={values[o.id]} onChange={(v) => set(o.id, v)} onPick={() => setPicking(o.id)} onEnter={submit} />
          ))}
          {notes.map((note) => <p key={note} className="text-xs text-mut" data-testid="native-add-note">{note}</p>)}
          {(command.text || agentDocs || appDocs) && (
            <details className="text-xs text-mut">
              <summary className="cursor-pointer select-none hover:text-ink">Details</summary>
              {/* 줄을 바꿔 다 보인다 - 옆으로 밀리면 끝에 오는 값(폴더 · 끝점)이 가려진다 */}
              {command.text && (
                <div className="mt-2 flex items-baseline gap-3" data-testid="native-add-command">
                  <span className="shrink-0">{command.label}</span>
                  <code className="min-w-0 flex-1 whitespace-pre-wrap break-all rounded-md border border-line bg-panel2 px-2.5 py-1.5 font-mono" data-testid="native-add-preview">{preview}</code>
                </div>
              )}
              <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 empty:hidden">
                {agentDocs && <a href={agentDocs} target="_blank" rel="noreferrer" className="link-btn" data-testid="native-add-agent-docs">{route.name || agentName} docs</a>}
                {appDocs && <a href={appDocs} target="_blank" rel="noreferrer" className="link-btn" data-testid="native-add-app-docs">{app.name} docs</a>}
              </p>
            </details>
          )}
          {TRADEMARKS[app.id] && <p className="text-xs text-dim" data-testid="native-add-trademark">{TRADEMARKS[app.id]}</p>}
        </div>
        {error && <ErrorState short {...error} className="mt-3" testId="native-add-error" />}
        <ModalActions>
          <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          <button type="button" className="btn-primary btn-lg" disabled={!ready || locked || busy} aria-busy={busy || undefined} onClick={submit} title={why}
            data-testid="native-add-confirm">{error ? 'Try again' : addLabel(native)}</button>
        </ModalActions>
      </Modal>
      {picking && (
        <FolderPicker value={values[picking] || ''} title={`Choose a folder for ${app.name}`} hint="" requireGit={false} allowScratch={false}
          onSelect={(path) => { if (path) set(picking, path); setPicking('') }} onClose={() => setPicking('')} />
      )}
    </>
  )
}
