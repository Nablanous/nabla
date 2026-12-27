// 출력 칸 줄 편집기 - 노드의 `output_schema`(`{ 이름: 설명 }`)를 줄마다 이름 · 설명 · 지우기로 고친다(ui-overhaul §8.6 · S43). 저장 꼴은 그대로 객체 하나다.
// 줄을 치는 동안은 이름이 비거나 겹칠 수 있다 - 어긋난 줄은 그 자리에 이유를 보이고 저장 값에서는 빼며(고치는 순간 들어간다), 어긋나지 않은 줄의 고침은 막지 않는다.
// 읽고 쓰는 논리는 lib/outputFields.js(순수, 시험 있음)다.
import { useEffect, useRef, useState } from 'react'
import { IconPlus, IconX } from '../icons.jsx'
import IconButton from '../IconButton.jsx'
import { rowProblems, rowsOf, sameSchema, schemaOf } from '../../lib/outputFields.js'

const PROBLEM_TEXT = { empty: 'Name this field', duplicate: 'Another field already has this name' }

export function OutputFieldsEditor({ schema, onChange }) {
  const [rows, setRows] = useState(() => rowsOf(schema))
  const written = useRef(schema)          // 마지막으로 내가 쓴(또는 처음 읽은) 값 — 이것과 다른 값이 들어오면 바깥 변화다
  const focusLast = useRef(false)
  const lastName = useRef(null)
  // 바깥에서 칸 목록이 바뀌면(역할 프리셋 · 되돌리기 · 다시 하기) 줄을 다시 맞춘다. 내가 쓴 값이 돌아오는 것은 건드리지 않는다 — 이름 없는 새 줄이 지워지면 안 된다.
  useEffect(() => {
    if (sameSchema(schema, written.current)) return
    written.current = schema
    setRows(rowsOf(schema))
  }, [schema])
  useEffect(() => {
    if (!focusLast.current) return
    focusLast.current = false
    lastName.current?.focus()
  })

  const problems = rowProblems(rows)
  const commit = (next) => {
    setRows(next)
    const out = schemaOf(next)
    if (sameSchema(out, schema)) return
    written.current = out
    onChange(out)
  }
  const edit = (i, patch) => commit(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  const remove = (i) => commit(rows.filter((_, j) => j !== i))
  const add = () => { focusLast.current = true; commit([...rows, { name: '', description: '' }]) }

  return (
    <div data-testid="output-fields">
      {rows.length === 0 && <div className="text-xs text-dim mb-1.5">No fields yet</div>}
      {rows.map((row, i) => (
        <div key={i} className="mb-1.5" data-testid="output-field-row">
          <div className="flex items-center gap-1.5">
            <input className="input w-2/5 min-w-0 font-medium" aria-label="Field name" value={row.name} placeholder="Name" spellCheck={false}
              ref={i === rows.length - 1 ? lastName : undefined} onChange={(e) => edit(i, { name: e.target.value })} />
            <input className="input min-w-0 flex-1" aria-label="Field description" value={row.description} placeholder="What it holds" spellCheck={false}
              onChange={(e) => edit(i, { description: e.target.value })} />
            <IconButton label={`Remove ${row.name.trim() || 'field'}`} icon={IconX} size={14} className="shrink-0" onClick={() => remove(i)} />
          </div>
          {problems[i] && <div role="alert" className="text-xs text-err mt-0.5">{PROBLEM_TEXT[problems[i]]}</div>}
        </div>
      ))}
      <button type="button" className="btn-secondary btn-sm" onClick={add}><IconPlus size={12} /> Add field</button>
    </div>
  )
}
