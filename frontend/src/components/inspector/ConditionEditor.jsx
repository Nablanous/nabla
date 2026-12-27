// 조건 줄 편집기 - 엣지의 분기 · 반복 조건을 `[Output ▾] [contains ▾] [값]` 한 줄로 짓는다(ui-overhaul §8.6 · S46). 보내는 노드가 JSON 이면 첫 칸에 그 노드의 칸들이
// 더해져 `[verdict ▾] [is not ▾] [pass ▾]` 가 된다(칸 설명이 `pass|fail` 꼴이면 값도 고르는 칸이다). 짓는 글은 백엔드 조건 문법이 받는 꼴뿐이다 - 읽고 짓는 논리는
// lib/conditionBuilder.js(순수, 백엔드 파서와 대조하는 시험이 있다).
// 편집기로 못 읽는 식(옛 데이터 · 손으로 쓴 식)은 `Expression` 글칸에 그대로 보이고 지워지지 않는다. 값이 비면 조건을 쓰지 않는다(분기는 늘 돈다, 반복은 횟수로 돈다).
// 조건 글은 한 군데 - 부모의 `value` - 에만 산다: 줄 편집기는 지금 치는 줄(draft)만 쥐고, 완성된 줄만 글로 올린다.
// 못 짓는 초안(두 따옴표를 다 품은 값 등)은 올리지 않는다 - 저장된 조건은 그대로 두고 `onProblem` 으로 까닭을 알려, 부모가 고쳐질 때까지 Save · Run 을 기다리게 한다.
// 가드(조건)가 지워지는 것은 값을 명시적으로 비웠을 때뿐이다. 열거 칸(`pass|fail`)의 선택지는 늘 글 리터럴로 짓는다(lib/conditionBuilder.js 의 enumValue).
import { useEffect, useRef, useState } from 'react'
import { Sel, Text } from './fields.jsx'
import {
  JSON_OPS, OP_LABEL, TEXT_OPS, TEXT_SUBJECT, defaultDraft, draftOutcome, enumValue, opForKind, parseCondition, subjectOptions, valueChoices,
} from '../../lib/conditionBuilder.js'

const opOptions = (isText) => (isText ? TEXT_OPS : JSON_OPS).map((op) => ({ value: op, label: OP_LABEL[op] }))

export function ConditionEditor({ value, onChange, onProblem = null, srcNode }) {
  const srcIsJson = (srcNode?.output_contract || 'prose') === 'structured_json'
  const schema = srcNode?.output_schema
  const fresh = () => parseCondition(value) || defaultDraft({ srcIsJson, schema })
  const [mode, setMode] = useState(() => (value && !parseCondition(value) ? 'expression' : 'builder'))
  const [draft, setDraft] = useState(fresh)
  const written = useRef(value)           // 마지막으로 내가 올린(또는 처음 읽은) 글 — 이것과 다른 글이 내려오면 바깥 변화(되돌리기 · 다시 하기)다
  useEffect(() => {
    if (value === written.current) return
    written.current = value
    setMode(value && !parseCondition(value) ? 'expression' : 'builder')
    setDraft(fresh())
  }, [value])

  const put = (condition) => { written.current = condition; if (condition !== value) onChange(condition) }
  const update = (patch) => {
    const next = { ...draft, ...patch }
    setDraft(next)
    const out = draftOutcome(next)
    // 올리는 것은 지을 수 있는 줄(set)과 명시적으로 비운 값(clear)뿐이다. 못 짓는 초안(hold)은 저장된 조건을 건드리지 않는다 - 예전에는 이것도 조건을 지웠다
    if (out.action === 'set') put(out.condition)
    else if (out.action === 'clear') put(undefined)
  }
  // 못 짓는 초안의 까닭(없으면 '') - 부모가 Save · Run 을 막는 근거다. 편집기가 사라지면(다른 선택 · 닫기) 초안도 사라지니 막음도 풀린다.
  const problem = mode === 'builder' ? draftOutcome(draft).problem : ''
  useEffect(() => { onProblem?.(problem) }, [problem])                // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onProblem?.(''), [])                          // eslint-disable-line react-hooks/exhaustive-deps
  const isText = draft.subject === TEXT_SUBJECT
  const changeSubject = (subject) => {
    const toText = subject === TEXT_SUBJECT
    const choices = valueChoices(schema, subject)
    update({
      subject,
      op: toText === isText ? draft.op : opForKind(draft.op, toText),
      value: choices && !choices.map(enumValue).includes(draft.value) ? '' : draft.value,       // 새 칸이 고르는 값(`pass|fail`)이면 맞지 않는 옛 값은 비운다
    })
  }

  if (mode === 'expression') {
    return (
      <div data-testid="condition-editor" data-mode="expression">
        <Text value={value || ''} aria-label="Expression" data-testid="condition-expression" placeholder="Condition" spellCheck={false}
          onChange={(v) => put(v || undefined)} />
        <button type="button" data-testid="condition-mode" className="link-btn-quiet mt-1 text-xs"
          disabled={!!value && !parseCondition(value)} title={value && !parseCondition(value) ? 'This condition can only be edited as an expression' : undefined}
          onClick={() => { setDraft(fresh()); setMode('builder') }}>
          Use the condition builder
        </button>
      </div>
    )
  }

  const choices = valueChoices(schema, draft.subject)
  const choiceValues = choices ? choices.map(enumValue) : []         // 선택지가 값 칸에 들어가는 글 - `1` · `true` · `null` 은 따옴표와 함께다(글 리터럴)
  return (
    <div data-testid="condition-editor" data-mode="builder">
      <div className="grid grid-cols-2 gap-1.5">
        <Sel value={draft.subject} aria-label="Condition subject" data-testid="condition-subject" onChange={changeSubject}
          options={subjectOptions({ srcIsJson, schema, current: draft.subject })} />
        <Sel value={draft.op} aria-label="Condition comparison" data-testid="condition-op" onChange={(op) => update({ op })}
          options={opOptions(isText)} />
        <div className="col-span-2">
          {choices
            ? <Sel value={draft.value} aria-label="Condition value" data-testid="condition-value" onChange={(v) => update({ value: v })}
                options={[{ value: '', label: 'Choose a value' },
                  // 선택지가 아닌 옛 값(손으로 쓴 식 · 따옴표 없는 `1`)은 덧붙여 보인다 - 선택지와 글이 같으면 글이 아니라는 말을 붙여 둘이 헷갈리지 않게
                  ...(draft.value && !choiceValues.includes(draft.value) ? [{ value: draft.value, label: choices.includes(draft.value) ? `${draft.value} (not text)` : draft.value }] : []),
                  ...choices.map((c, i) => ({ value: choiceValues[i], label: c }))]} />
            : <Text value={draft.value} aria-label="Condition value" data-testid="condition-value" placeholder={isText ? 'Text to look for' : 'Value'} spellCheck={false}
                onChange={(v) => update({ value: v })} />}
        </div>
      </div>
      {/* 까닭 한 줄만이다 - Save · Run 이 기다린다는 말은 막힌 두 단추의 툴팁(`Fix the condition in the inspector first`)이 한다 */}
      {problem && (
        <div role="alert" data-testid="condition-problem" className="text-xs text-err mt-1">{problem}</div>
      )}
      <button type="button" data-testid="condition-mode" onClick={() => setMode('expression')}
        className="link-btn-quiet mt-1 text-xs">Edit as an expression</button>
    </div>
  )
}
