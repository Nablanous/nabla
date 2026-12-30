// 스킬 편집기(D157 · D769) — 상세와 같은 틀에서 고친다. 폼(이름 · 설명 · 언제 쓰는가 · 세 절)과 Markdown(파일 글 그대로) 둘이고, 드물게 고치는 칸(도구 · 꼬리표 · id)은
// 접힌 Advanced 에 있다. 폼의 글은 서버가 짓는다(정규형을 화면이 다시 짓지 않는다). 폼이 잃을 것이 있는 편(옛 꼴 · 절 밖의 글 · 칸에 없는 머리)은 Markdown 으로 열고,
// 그런 글은 폼으로 못 바꾼다(`form_ok`). 저장 전 판정과 두 모양 사이의 바꾸기는 `POST /api/skills/preview`(쓰지 않는다)가 한다. 고칠 때는 `base` 로 지금 머리를 기준
// 삼는다 — 저장이 그 머리의 모르는 칸을 남기는 것과 같은 기준이다. 초안도 저장된다 — 붙일 수만 없다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame from '../../components/DetailFrame.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { freeId } from '../../lib/freeId.js'
import { saveGate } from '../../lib/saveGate.js'
import { EMPTY_FIELDS, reasonText } from '../../lib/skills.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { FieldRow, HeadFields, SaveRow } from '../studio/EditorParts.jsx'

const VIEWS = [
  { value: 'form', label: 'Form', title: 'Fill in the parts - Nabla writes the file' },
  { value: 'markdown', label: 'Edit as Markdown', title: 'Edit the raw file' },
]
// 고칠 칸(lib/skills.js 의 statusLine) → 그 입력칸의 이름
const INPUTS = { name: 'Name', title: 'Title', description: 'Description', when_to_use: 'When to use', tools: 'Tools', tags: 'Tags', task: 'Task', procedure: 'Procedure', checks: 'Checks' }
const PARTS = [
  ['task', 'Task', 'What the agent does'],
  ['procedure', 'Procedure', '1. Read the source\n2. …'],
  ['checks', 'Checks', '- Every number has a source'],
]

/** `initial` - 고칠 편(없으면 새 스킬) · `focus` - 열자마자 고칠 칸 · `taken` - 이미 쓰인 이름 · `onCommit(글)` - 번들 초안의 구성원을 고칠 때(저장하지 않는다) */
export default function SkillEditor({ initial = null, initialTask = '', focus = null, taken = [], onSaved, onCancel, onCommit = null, onBack = null }) {
  const editorRef = useRef(null)
  const isNew = !initial
  const [view, setView] = useState(() => (!initial || (initial.form_ok && focus !== 'markdown') ? 'form' : 'markdown'))
  const [fields, applyFields] = useState(() => ({ ...EMPTY_FIELDS, tools: 'None', task: initialTask, ...(initial?.fields || {}) }))
  const [nameTouched, applyNameTouched] = useState(() => Boolean(initial?.fields?.name))
  const [content, applyContent] = useState(() => initial?.content || '')
  const [check, setCheck] = useState(null)
  const [err, setErr] = useState('')
  const [saving, setSaving] = useState(false)
  const [switching, setSwitching] = useState(false)
  // 도구 줄이 빈 편은 초안이다 - 그 칸이 접힌 채 가려지지 않게 Advanced 를 펴서 연다
  const [openAdvanced] = useState(() => Boolean(initial?.form_ok) && !String(initial.fields?.tools || '').trim())
  // 사람이 칸을 고쳤다 - 떠남 보호(D492)가 "잃을 것이 있다" 고 읽는 근거다. 폼 ↔ Markdown 바꾸기는 서버가 글을 다시 지어도 고친 것이 아니다.
  const [touched, applyTouched] = useState(Boolean(initialTask))
  // 저장의 문(lib/saveGate.js) - 저장이 도는 동안(요청 + 저장 뒤의 목록 다시 읽기 · 상세로 돌아가기)은 칸이 잠기고, 그사이의 Save 는 같은 저장을 기다린다.
  // 옛 판은 요청이 도는 동안에도 칸을 받았다: 그 글은 보낸 본문에 없는데 저장이 끝나면 편집기가 닫히며 사라졌고, 고친 표지(touched)까지 꺼져 떠남 보호도 묻지 않았다.
  // 사람이 칸을 바꾸는 길(폼 · Markdown · 이름)은 전부 아래 네 setter 를 지나므로 잠금은 여기 한 곳에서 건다 - 칸마다 따로 걸면 하나가 빠진다. 보기 바꾸기는
  // 사람의 편집이 아니라 서버가 지은 글을 받는 일이라 문 뒤가 아닌 원래 setter 로 쓰고(switchTo), 저장이 도는 동안에는 시작하지 않는다.
  const gate = useRef(null)
  if (!gate.current) gate.current = saveGate()
  const setFields = gate.current.guard(applyFields)
  const setNameTouched = gate.current.guard(applyNameTouched)
  const setContent = gate.current.guard(applyContent)
  const setTouched = gate.current.guard(applyTouched)
  // 이 편집기가 아직 화면에 있는가 - 저장 뒤의 일이 늦게 끝났을 때 부모가 묻는다(save). 닫힌 뒤(취소 · 다른 곳으로 감)에는 부모가 화면을 옮기지 않는다
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const base = onCommit ? null : initial?.name || null      // 번들의 사본은 같은 이름의 라이브러리 편을 기준으로 삼지 않는다
  const body = view === 'form' ? { fields } : { content }
  const bodyKey = JSON.stringify(body)

  // 저장 전 판정 — 입력이 멈추고 0.4초 뒤. 빈 Markdown 은 판정할 것이 없다
  useEffect(() => {
    let stale = false
    const sent = JSON.parse(bodyKey)
    const t = setTimeout(() => {
      if (sent.content !== undefined && !sent.content.trim()) { setCheck(null); return }
      api.previewSkill({ ...sent, ...(base ? { base } : {}) })
        .then((r) => { if (!stale) setCheck(r) })
        .catch(() => { if (!stale) setCheck(null) })
    }, 400)
    return () => { stale = true; clearTimeout(t) }
  }, [bodyKey, base])

  useEffect(() => {
    if (!focus) return
    // 칸을 감싼 줄(BoardRow)도 같은 이름을 갖는다 - 입력칸만 찾는다
    const label = `[aria-label="${view === 'markdown' ? 'Skill file' : INPUTS[focus] || 'Description'}"]`
    const input = editorRef.current?.querySelector(`input${label}, textarea${label}`)
    input?.closest('details')?.setAttribute('open', '')
    input?.focus(); input?.scrollIntoView?.({ block: 'center' })
  }, [focus, view])

  const put = (key, value) => { setTouched(true); setFields((f) => ({ ...f, [key]: value })) }
  const setTitle = (title) => {
    setTouched(true)
    setFields((f) => ({ ...f, title, ...(isNew && !nameTouched ? { name: title.trim() ? freeId(title, taken, { fallback: 'skill' }) : '' } : {}) }))
  }

  const switchTo = async (next) => {
    if (next === view || switching || gate.current.busy()) return
    setErr(''); setSwitching(true)
    try {
      if (next === 'markdown') {
        const r = await api.previewSkill({ fields, ...(base ? { base } : {}) })
        applyContent(r.content)
      } else if (content.trim()) {
        const r = await api.previewSkill({ content, ...(base ? { base } : {}) })
        if (!r.form_ok) { setErr({ line: "The form can't hold this text" }); return }
        applyFields({ ...EMPTY_FIELDS, ...r.fields })
      }
      setView(next)
    } catch (e) { setErr(studioError(e, { doing: 'change the view' })) }
    finally { setSwitching(false) }
  }

  // 저장했으면 true - 떠남 보호의 Save 가 이 값을 쓴다. 저장 뒤의 일(`onSaved` - 목록을 다시 읽고 상세로 돌아간다)이 끝날 때까지 기다린 뒤에야 잠금을 푼다:
  // 옛 판은 `onSaved` 를 부르기만 하고 곧바로 풀어, 목록을 다시 읽는 동안 칸이 다시 열렸고(그 글은 편집기가 닫히며 사라졌다) Save 도 다시 눌려 같은 스킬을 한 번 더 썼다.
  // 떠남 보호의 Save 도 그 끝을 기다리므로, 사람이 가려던 곳으로 간 뒤에 늦은 `onSaved` 가 화면을 되돌리지 않는다. 고친 표지는 잠금 안에서 끈다(applyTouched) -
  // 잠긴 동안은 고친 것이 있을 수 없다. `onSaved` 의 둘째 인자는 이 편집기가 아직 화면에 있는지를 묻는 함수다(alive).
  const save = () => gate.current.run(async () => {
    setErr(''); setSaving(true)
    try {
      if (onCommit) { const preview = await api.previewSkill(body); onCommit(preview.content); applyTouched(false); return true }
      const skill = isNew ? await api.createSkill(body) : await api.updateSkill(initial.name, {
        ...body, base_version: initial.version,
      })
      applyTouched(false)
      await onSaved(skill, () => alive.current)
      return true
    } catch (e) { setErr(studioError(e, { doing: 'save the skill' })); return false }
    finally { setSaving(false) }
  })

  const nameMissing = view === 'form' ? !fields.name.trim() : !content.trim()
  // 묶음 멤버의 편집(onCommit)은 묶음 초안에 넣을 뿐 저장이 아니므로 Save 를 내지 않는다 - 묶음 편집기가 자기 몫으로 적는다
  useDirtyGuard({
    label: onCommit ? `Skills · Bundle member ${initial?.name || ''}`.trim() : `Skills · ${isNew ? 'New skill' : `Skill ${initial.title || initial.name}`}`,
    dirty: touched,
    save: onCommit || nameMissing || saving || switching ? undefined : save,
  })
  const reasons = check?.reasons || []
  const heading = isNew ? 'New skill' : initial.title || initial.name
  return (
    <div ref={editorRef} className="contents">
      <DetailFrame testId="skill-editor" titleAs="h2" title={heading} outerTitle={view === 'form' ? fields.title || heading : heading} onBack={onBack} backLabel="Back to the list"
        mark="skill"
        actions={<SegTabs size="sm" label="How to edit" value={view} onChange={switchTo} options={VIEWS} />}
        fields={view === 'form' ? (
          <HeadFields nameLabel="Title" nameMax={120} name={fields.title} about={fields.description} aboutMax={200} aboutPlaceholder="What is it for?" autoFocus={isNew}
            onName={setTitle} onAbout={(value) => put('description', value)} />
        ) : null}>
        {view === 'form' ? (
          <>
            <div className="settings-group">
              <BoardRow title="When to use" text>
                <input className="input input-lg" aria-label="When to use" placeholder="When the draft has numbers in it" maxLength={300} autoComplete="off" value={fields.when_to_use} onChange={(e) => put('when_to_use', e.target.value)} />
              </BoardRow>
              {PARTS.map(([key, label, example]) => (
                <BoardRow key={key} title={label} text>
                  <textarea className="input board-input" data-tall={key === 'procedure' || undefined} aria-label={label} placeholder={example} value={fields[key]} onChange={(e) => put(key, e.target.value)} />
                </BoardRow>
              ))}
            </div>
            <CollapsibleGroup title="Advanced" defaultOpen={openAdvanced} testId="skill-editor-advanced">
              <FieldRow title="Tools">
                <input className="input" aria-label="Tools" title="What it needs. None if it needs nothing" placeholder="None" maxLength={200} value={fields.tools} onChange={(e) => put('tools', e.target.value)} />
              </FieldRow>
              <FieldRow title="Tags">
                <input className="input" aria-label="Tags" placeholder="physics, units" maxLength={200} value={fields.tags} onChange={(e) => put('tags', e.target.value)} />
              </FieldRow>
              <FieldRow title="Name">
                <input className="input font-mono" aria-label="Name" title="The ID agents and files use" maxLength={64} spellCheck={false} disabled={!isNew} value={fields.name}
                  onChange={(e) => { setNameTouched(true); put('name', e.target.value) }} />
              </FieldRow>
              <SwitchRow title="Keep internal" tip="People you share this Nabla with don't see it" checked={fields.visibility === 'internal'} onChange={(on) => put('visibility', on ? 'internal' : 'public')} />
            </CollapsibleGroup>
          </>
        ) : (
          <textarea className="input skill-file" value={content} spellCheck={false} aria-label="Skill file" onChange={(e) => { setTouched(true); setContent(e.target.value) }} />
        )}
        <StudioError error={err} surface="card" />
        <SaveRow busy={saving} disabled={switching || nameMissing} label={onCommit ? 'Done' : isNew ? 'Create' : 'Save'} onCancel={onCancel} onSave={save} testId="skill-save">
          <span className="min-w-0 flex-1 text-xs text-mut" data-testid="skill-check" role="status" title={check?.draft ? reasons.map(reasonText).join('\n') : undefined}>
            {check && !nameMissing && (check.draft ? `Saves as a draft — ${reasonText(reasons[0])}${reasons.length > 1 ? ` and ${reasons.length - 1} more` : ''}` : 'Ready')}
          </span>
        </SaveRow>
      </DetailFrame>
    </div>
  )
}
