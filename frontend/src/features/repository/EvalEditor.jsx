// 평가 편집기(D177 · D769) - 상세와 같은 틀에서 고친다. 재는 방법은 넷이다: 점수를 매기는 채점표(Rubric), 꼭 맞아야 하는 검사(Checks), 모범 답과 견주기(Answer), 에이전트에게 풀게 할 문제(Tasks, D806).
// 저장 전 판정은 서버가 한다(`POST /api/evals/preview`). id · 꼬리표는 접힌 Advanced 에 있고, 새 평가의 id 는 이름을 따라간다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame from '../../components/DetailFrame.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import { SwitchRow } from '../../components/Switch.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconPlus, IconX } from '../../components/icons.jsx'
import { Button, IconButton } from '../../components/ui/index.js'
import { errorText } from '../../lib/errorText.js'
import { sharedPoints } from '../../lib/evalRules.js'
import { MAX_TASKS, blankTask, taskDefs, taskRow } from '../../lib/evalTasks.js'
import { valueField, fieldValue } from '../../lib/evalValue.js'
import { freeId } from '../../lib/freeId.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import { FieldRow, HeadFields, SaveRow } from '../studio/EditorParts.jsx'
import EvalTaskField from './EvalTaskField.jsx'
import EvalValueField from './EvalValueField.jsx'

const KINDS = [
  { value: 'rubric', label: 'Rubric', title: 'Scores each criterion' },
  { value: 'assertion', label: 'Checks', title: 'Every check must pass' },
  { value: 'reference', label: 'Answer', title: 'Compares with the right answer' },
  { value: 'tasks', label: 'Tasks', title: 'Agents answer them and are graded' },
]
const METHODS = [{ value: 'semantic', label: 'Same meaning' }, { value: 'exact', label: 'Exact match' }]
const OPERATORS = [['contains', 'Output contains'], ['equals', 'Output equals'], ['json_field_equal', 'Output field equals']]

function toEvalSlug(value) {
  return String(value || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 64)
}

export const DESCRIPTION_LIMIT = 1000

const blankCriterion = (n) => ({ id: `criterion_${n}`, description: '', min: 1, max: 5 })
const blankCheck = () => ({ op: 'contains', target: 'output', expected: '' })

function initCriteria(list) {
  if (!Array.isArray(list) || !list.length) return [blankCriterion(1)]
  return list.map((c, idx) => ({ id: c.id || `criterion_${idx + 1}`, description: c.description || '', min: c.scale?.min ?? '', max: c.scale?.max ?? '' }))
}

function initChecks(list) {
  if (!Array.isArray(list) || !list.length) return [blankCheck()]
  return list.map((c) => ({
    op: c.op || 'contains',
    target: c.target || (c.op === 'json_field_equal' ? '' : 'output'),
    expected: c.op === 'json_field_equal' ? valueField(c.expected) : c.expected,
  }))
}

/** `initial` - 고칠 평가(`definition` · `base_version`, 없으면 새 평가) · `taken` - 이미 쓰인 id · `onCommit(글)` - 번들 초안의 구성원을 고칠 때(저장하지 않는다) */
export default function EvalEditor({ initial = null, initialDescription = '', taken = [], onSaved, onCancel, onCommit = null, onBack = null }) {
  const from = initial?.definition || {}
  const [doc, setDoc] = useState(() => ({
    id: from.id || '',
    display_name: from.display_name || '',
    description: from.description || initialDescription,
    kind: from.kind || 'rubric',
    applies_to: from.applies_to || 'node_output',
    version: from.version ?? 0,
    visibility: from.visibility || 'public',
  }))
  const [tagsText, setTagsText] = useState(() => (from.tags || []).join(', '))
  const [idTouched, setIdTouched] = useState(() => Boolean(initial))
  const [criteria, setCriteria] = useState(() => initCriteria(from.criteria))
  const [checks, setChecks] = useState(() => initChecks(from.checks))
  const [reference, setReference] = useState(() => ({ method: from.reference?.method === 'exact' ? 'exact' : 'semantic', text: from.reference?.expected ?? from.reference?.text ?? '' }))
  const shared = from.kind === 'tasks' ? sharedPoints(from) : []
  const [tasks, setTasks] = useState(() => (from.tasks?.length ? from.tasks.map((task) => taskRow(task, shared.length > 0)) : [blankTask()]))
  const [error, setError] = useState('')
  const [check, setCheck] = useState(null)
  const [saving, setSaving] = useState(false)

  const buildDefinition = () => {
    const tags = tagsText.split(',').map((s) => s.trim()).filter(Boolean)
    const base = {
      schema_version: 1,
      id: doc.id.trim(),
      display_name: doc.display_name.trim(),
      description: doc.description.trim(),
      kind: doc.kind,
      applies_to: doc.applies_to || 'node_output',
      version: doc.version ?? 0,
      ...(tags.length ? { tags } : {}),
      visibility: doc.visibility || 'public',
    }
    if (doc.kind === 'rubric') {
      const usedIds = new Set()
      base.criteria = criteria.map((c, idx) => {
        let cid = toEvalSlug(c.id) || toEvalSlug(c.description) || `criterion_${idx + 1}`
        if (usedIds.has(cid)) cid = `${cid}_${idx + 1}`.slice(0, 64)
        usedIds.add(cid)
        const hasScale = c.min !== '' || c.max !== ''
        if (hasScale && (c.min === '' || c.max === '' || !Number.isFinite(Number(c.min)) || !Number.isFinite(Number(c.max)))) {
          throw new Error('Enter both minimum and maximum scores')
        }
        return { id: cid, description: c.description.trim(), ...(hasScale ? { scale: { min: Number(c.min), max: Number(c.max) } } : {}) }
      })
    } else if (doc.kind === 'assertion') {
      base.checks = checks.map((c) => ({
        op: c.op,
        target: c.op === 'json_field_equal' ? c.target.trim() : 'output',
        expected: c.op === 'json_field_equal' ? fieldValue(c.expected) : c.expected,
      }))
    } else if (doc.kind === 'reference') {
      base.reference = { method: reference.method, text: reference.text }
    } else if (doc.kind === 'tasks') {
      base.tasks = taskDefs(tasks)
      if (from.kind === 'tasks' && from.criteria) base.criteria = from.criteria
    }
    return base
  }

  let content = '', valueError = ''
  try { content = JSON.stringify(buildDefinition(), null, 2) }
  catch (e) { valueError = errorText(e).line }
  const snapshot = JSON.stringify([doc, tagsText, criteria, checks, reference, tasks])
  // 열 때의 값 - 지금 값과 다르면 저장하지 않은 편집이다(떠남 보호, D492)
  const [opened, setOpened] = useState(() => initialDescription
    ? JSON.stringify([{ ...doc, description: '' }, tagsText, criteria, checks, reference, tasks])
    : snapshot)

  useEffect(() => {
    if (valueError) { setCheck({ reasons: [valueError] }); return undefined }
    let stale = false
    const timer = setTimeout(() => {
      api.previewEval({ content })
        .then((r) => { if (!stale) setCheck(r) })
        .catch((e) => { if (!stale) setCheck({ reasons: [studioError(e, { doing: 'check the eval' }).line] }) })
    }, 400)
    return () => { stale = true; clearTimeout(timer) }
  }, [content, valueError])

  const patch = (next) => setDoc((d) => ({ ...d, ...next }))
  const setName = (value) => patch({ display_name: value, ...(!initial && !idTouched ? { id: value.trim() ? freeId(value, taken, { fallback: 'eval' }) : '' } : {}) })

  // 저장했으면 true - 떠남 보호의 Save 가 이 값을 쓴다
  const save = async () => {
    if (valueError) { setError({ line: valueError }); return false }
    setError(''); setSaving(true)
    try {
      if (onCommit) {
        await api.previewEval({ content })
        onCommit(content)
        setOpened(snapshot)
        return true
      }
      const body = { content, ...(initial ? { base_version: initial.base_version } : {}) }
      const row = initial ? await api.updateEval(doc.id, body) : await api.createEval(body)
      setOpened(snapshot)
      onSaved(row)
      return true
    } catch (e) {
      setError(studioError(e, { doing: 'save the eval' }))
      return false
    } finally {
      setSaving(false)
    }
  }

  const idMissing = !doc.id.trim()
  // 묶음 멤버의 편집(onCommit)은 묶음 초안에 넣을 뿐 저장이 아니므로 Save 를 내지 않는다
  useDirtyGuard({
    label: onCommit ? `Skills · Bundle member ${doc.id}`.trim() : `Skills · ${initial ? `Eval ${doc.display_name || doc.id}` : 'New eval'}`,
    dirty: snapshot !== opened,
    save: onCommit || saving || valueError || idMissing ? undefined : save,
  })

  const updateCriterion = (idx, next) => setCriteria((prev) => prev.map((c, i) => (i === idx ? { ...c, ...next } : c)))
  const updateCheck = (idx, next) => setChecks((prev) => prev.map((c, i) => (i === idx ? { ...c, ...next } : c)))
  const changeOperator = (idx, c, op) => updateCheck(idx, {
    op,
    target: op === 'json_field_equal' ? (c.target === 'output' ? '' : c.target) : 'output',
    expected: op === 'json_field_equal'
      ? (c.op === 'json_field_equal' ? c.expected : valueField(c.expected))
      : (c.op === 'json_field_equal' ? (c.expected.type === 'string' ? c.expected.value : '') : c.expected),
  })
  const heading = initial ? 'Edit eval' : 'New eval'

  return (
    <DetailFrame testId="eval-editor" outerTitle={doc.display_name || heading} aria-label={heading} onBack={onBack} backLabel="Back to the list"
      mark="eval"
      fields={<HeadFields nameLabel="Eval name" nameMax={120} name={doc.display_name} aboutLabel="Eval description" about={doc.description} aboutMax={DESCRIPTION_LIMIT} multiline aboutPlaceholder="What does it check?"
        autoFocus={!initial} onName={setName} onAbout={(description) => patch({ description })} />}>
      <div className="settings-group">
        <BoardRow title="Type" text>
          <SegTabs label="Eval kind" value={doc.kind} onChange={(kind) => patch({ kind })} options={KINDS} testId="eval-kind" />
        </BoardRow>
        {doc.kind === 'rubric' && (
          <BoardRow title="Criteria" text>
            {criteria.map((c, idx) => (
              <div key={idx} className="flex items-start gap-2" data-testid="eval-criterion">
                <textarea className="input board-line" rows={1} placeholder="What a good answer has" aria-label="Criterion description" value={c.description} onChange={(e) => updateCriterion(idx, { description: e.target.value })} />
                <span className="flex shrink-0 items-center gap-1.5 text-xs text-dim">
                  Score
                  <input className="input w-14 text-center" type="number" aria-label="Minimum score" value={c.min} onChange={(e) => updateCriterion(idx, { min: e.target.value })} />
                  –
                  <input className="input w-14 text-center" type="number" aria-label="Maximum score" value={c.max} onChange={(e) => updateCriterion(idx, { max: e.target.value })} />
                </span>
                <IconButton label="Remove criterion" icon={IconX} onClick={() => setCriteria((prev) => prev.filter((_, i) => i !== idx))} className="mt-0.5" />
              </div>
            ))}
            <div><Button size="sm" icon={IconPlus} className="-ml-1.5" onClick={() => setCriteria((prev) => [...prev, blankCriterion(prev.length + 1)])}>Add criterion</Button></div>
          </BoardRow>
        )}
        {doc.kind === 'assertion' && (
          <BoardRow title="Checks" text>
            {checks.map((c, idx) => (
              <div key={idx} className="flex items-start gap-2" data-testid="eval-check">
                <div className="flex min-w-0 flex-1 flex-col gap-2">
                  <div className="flex items-start gap-2">
                    <select className="input w-44 shrink-0" aria-label="Check operator" value={c.op} onChange={(e) => changeOperator(idx, c, e.target.value)}>
                      {OPERATORS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                    {c.op === 'json_field_equal'
                      ? <input className="input font-mono" placeholder="result.total" aria-label="Target field" spellCheck={false} value={c.target} onChange={(e) => updateCheck(idx, { target: e.target.value })} />
                      : <textarea className="input board-line" rows={1} aria-label="Expected value" value={c.expected} onChange={(e) => updateCheck(idx, { expected: e.target.value })} />}
                  </div>
                  {c.op === 'json_field_equal' && <EvalValueField field={c.expected} onChange={(expected) => updateCheck(idx, { expected })} />}
                </div>
                <IconButton label="Remove check" icon={IconX} onClick={() => setChecks((prev) => prev.filter((_, i) => i !== idx))} className="mt-0.5" />
              </div>
            ))}
            <div><Button size="sm" icon={IconPlus} className="-ml-1.5" onClick={() => setChecks((prev) => [...prev, blankCheck()])}>Add check</Button></div>
          </BoardRow>
        )}
        {doc.kind === 'reference' && (
          <BoardRow title="Answer" text>
            <textarea className="input board-input" aria-label="Reference answer" placeholder="The right answer" value={reference.text} onChange={(e) => setReference((prev) => ({ ...prev, text: e.target.value }))} />
            <SegTabs size="sm" label="Comparison method" value={reference.method} onChange={(method) => setReference((prev) => ({ ...prev, method }))} options={METHODS} />
          </BoardRow>
        )}
        {doc.kind === 'tasks' && (
          <BoardRow title="Tasks" text>
            {tasks.map((task, idx) => (
              <EvalTaskField key={idx} task={task} shared={shared} onChange={(next) => setTasks((prev) => prev.map((row, i) => (i === idx ? next : row)))}
                onRemove={() => setTasks((prev) => prev.filter((_, i) => i !== idx))} />
            ))}
            <div><Button size="sm" icon={IconPlus} className="-ml-1.5" disabled={tasks.length >= MAX_TASKS} onClick={() => setTasks((prev) => [...prev, blankTask(shared.length > 0)])}>Add task</Button></div>
          </BoardRow>
        )}
      </div>
      <CollapsibleGroup title="Advanced" testId="eval-editor-advanced">
        <FieldRow title="Tags"><input className="input" aria-label="Eval tags" placeholder="writing, numbers" value={tagsText} onChange={(e) => setTagsText(e.target.value)} /></FieldRow>
        <FieldRow title="Eval ID">
          <input className="input font-mono" aria-label="Eval ID" maxLength={64} spellCheck={false} disabled={!!initial} value={doc.id} onChange={(e) => { setIdTouched(true); patch({ id: e.target.value }) }} />
        </FieldRow>
        <SwitchRow title="Keep internal" tip="People you share this Nabla with don't see it" checked={doc.visibility === 'internal'} onChange={(on) => patch({ visibility: on ? 'internal' : 'public' })} />
      </CollapsibleGroup>
      <StudioError error={error} surface="card" />
      <SaveRow busy={saving} disabled={!!valueError || idMissing} label={onCommit ? 'Done' : initial ? 'Save' : 'Create'} onCancel={onCancel} onSave={save} testId="eval-save">
        <span className="min-w-0 flex-1 text-xs text-mut" role="status" data-testid="eval-check-status">{!idMissing && (check?.reasons?.[0] || (check ? 'Ready' : ''))}</span>
      </SaveRow>
    </DetailFrame>
  )
}
