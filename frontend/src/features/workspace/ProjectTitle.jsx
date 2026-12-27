// 프로젝트 머리의 제목(D747) - 이름을 누르면 그 자리에서 이름 칸이 된다. Enter 와 칸 밖으로 나가기는 저장이고 Esc 는 그대로 둔다(고친 글을 버린다).
// 사람이 고친 이름은 서버가 `managed.name_source: manual` 로 적어 첫 프롬프트의 제목 제안이 다시 덮지 않는다(PR #978 - 화면도 `default` 일 때만 제안을 보낸다).
// 제목(h1)은 화면에 들어올 때 포커스를 받는 자리라(useEntryFocus) 고치지 않는 동안 그대로 서고, 이름 단추가 그 안에 든다 - 제목의 접근 이름은 여전히 프로젝트 이름이다.
// 저장한 이름은 등록부를 다시 읽어 올 때까지 이 자리가 쥐고 보인다(목록 · 사이드바는 다시 읽기가 끝나면 따라온다).
import { useEffect, useId, useRef, useState } from 'react'
import { api } from '../../api.js'
import { refreshProjects } from '../../lib/liveData.js'
import { errorText } from '../../lib/errorText.js'
import { projectNameProblem } from '../../lib/projects.js'
import { isComposingKey } from '../../lib/shortcuts.js'
import { cleanName, nameChanged } from './managedProject.js'

const NAME_MAX = 200    // 서버의 이름 한도(projects._settings)와 같다

/** `titleRef` 는 화면이 들어올 때 포커스를 보내는 제목(h1)의 ref 다 */
export default function ProjectTitle({ project, titleRef }) {
  const current = typeof project.name === 'string' ? project.name : ''
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(current)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [kept, setKept] = useState(null)      // 저장한 이름 - 등록부가 그 이름을 돌려줄 때까지 이것을 보인다
  const inputRef = useRef(null)
  const nameRef = useRef(null)
  const phase = useRef('idle')                // 'idle' | 'editing' | 'closing' - 저장 · 버리기 뒤의 늦은 blur 가 다시 저장하지 않게 한다
  const refocus = useRef(false)               // 키(Enter · Esc)로 끝냈을 때만 이름 단추로 포커스를 돌린다 - 다른 곳을 눌러 끝냈으면 그 자리가 포커스를 가진다
  const errorId = useId()
  const shown = kept !== null && kept !== current ? kept : current

  useEffect(() => { if (kept !== null && kept === current) setKept(null) }, [kept, current])
  useEffect(() => {
    if (editing) inputRef.current?.select()
    else if (refocus.current) { refocus.current = false; nameRef.current?.focus() }
  }, [editing])

  const start = () => { phase.current = 'editing'; setText(shown); setError(''); setEditing(true) }
  const finish = (byKey) => { phase.current = 'closing'; refocus.current = byKey; setError(''); setEditing(false) }
  const save = async (byKey = false) => {
    if (phase.current !== 'editing' || busy) return
    if (!nameChanged(text, shown)) { finish(byKey); return }
    const problem = projectNameProblem(text)
    if (problem) { setError(problem); return }
    const next = cleanName(text)
    setBusy(true); setError('')
    try {
      await api.updateProject(project.project_id, { name: next })
      setKept(next)
      finish(byKey)
      refreshProjects(true).catch(() => {})
    } catch (e) {
      setError(errorText(e, { doing: 'rename this project' }).line)
    } finally {
      setBusy(false)
    }
  }
  const onKeyDown = (event) => {
    if (isComposingKey(event)) return
    if (event.key === 'Enter') { event.preventDefault(); save(true) }
    else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); finish(true) }
  }

  if (!editing) {
    return (
      <h1 ref={titleRef} tabIndex={-1} className="pane-title min-w-0" aria-current="page">
        <button ref={nameRef} type="button" className="title-edit" onClick={start} title="Rename project" data-testid="project-title">{shown}</button>
      </h1>
    )
  }
  return (
    <span className="flex items-center gap-2 min-w-0">
      <input ref={inputRef} className="input title-input" value={text} maxLength={NAME_MAX} readOnly={busy} autoComplete="off" spellCheck={false}
        aria-label="Project name" aria-invalid={error ? true : undefined} aria-describedby={error ? errorId : undefined}
        onChange={(e) => { setText(e.target.value); setError('') }} onKeyDown={onKeyDown} onBlur={() => save(false)} data-testid="project-title-input" />
      {error && <span id={errorId} role="alert" className="text-xs text-err" data-testid="project-title-error">{error}</span>}
    </span>
  )
}
