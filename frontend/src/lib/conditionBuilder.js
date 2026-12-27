// 조건 줄 편집기의 순수 논리 - 엣지의 `condition` 글 <-> `{ subject, op, value }` 한 줄(ui-overhaul §8.6 · S46).
// `backend/safe_condition.py` 가 받는 꼴만 짓고 읽는다. 문법은 둘뿐이다(eval · 정규식 · 산술 없음):
//   text [not] contains '표지'               원문 텍스트를 본다. 표지는 따옴표 안, 비어 있지 않고, 감싼 따옴표와 같은 글자를 품지 못한다
//   output.필드[.하위…] (==|!=) 리터럴         파싱된 JSON 의 칸을 본다. 리터럴은 '글' · "글" · 정수 · 소수 · true · false · null
// 편집기가 못 짓는 식은 읽지 않는다(parseCondition -> null) - 화면은 그 식을 `Expression` 글칸에 그대로 둔다. 읽은 식을 다시 지어도 백엔드가
// 같은 뜻으로 읽는다(tests/surface/test_condition_builder_logic.py 가 백엔드 파서와 대조한다).
// 순수 모듈이다(React 없음). 텍스트 술어를 알아보는 정규식 `TEXT_COND_RE` 는 여기 두지 않는다 - 경고를 띄울지 가르는 그 리터럴은 EdgeEditor.jsx 에 남는다
// (tests/governance/test_condition_grammar_parity.py 가 그 파일에서 읽는다).
import { enumHint } from './outputFields.js'

// 원문 텍스트를 가리키는 이름 - 칸 경로가 될 수 없는 글자(`@`)를 써서 실제 JSON 칸 `text`(`output.text == 'x'`)와 겹치지 않는다
export const TEXT_SUBJECT = '@text'
export const TEXT_OPS = Object.freeze(['contains', 'not contains'])
export const JSON_OPS = Object.freeze(['==', '!='])
export const OP_LABEL = Object.freeze({ contains: 'contains', 'not contains': 'does not contain', '==': 'is', '!=': 'is not' })

export const FIELD_PATH = /^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$/
const TEXT_RE = /^\s*text\s+(not\s+)?contains\s+(?:'([^']*)'|"([^"]*)")\s*$/
const JSON_RE = /^\s*output\.([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*(==|!=)\s*(.+?)\s*$/
const NUMBER = /^-?\d+(?:\.\d+)?$/
const WORDS = new Set(['true', 'false', 'null'])

const isQuote = (c) => c === "'" || c === '"'
const wrapped = (s) => s.length >= 2 && isQuote(s[0]) && s[s.length - 1] === s[0]

/** 글을 따옴표로 감싼다 - 작은따옴표가 기본이고, 그것을 품었으면 큰따옴표다. 둘 다 품었으면 지을 수 없다(null). */
function quote(s) {
  if (s.includes("'") && s.includes('"')) return null
  const q = s.includes("'") ? '"' : "'"
  return q + s + q
}

/** 글이 따옴표 없이 쓰이면 숫자 · true · false · null 로 읽히거나 따옴표로 감싼 글처럼 읽혀서, 보이는 글에 따옴표를 붙여야 뜻이 그대로인가 */
const needsQuotes = (s) => s === '' || s !== s.trim() || NUMBER.test(s) || WORDS.has(s.toLowerCase()) || wrapped(s)

/** 리터럴 글(식의 오른쪽) -> 값 칸에 보일 글. 편집기가 못 짓는 리터럴이면 null. */
function readLiteral(raw) {
  if (wrapped(raw)) {
    const inner = raw.slice(1, -1)
    if (inner.includes("'") && inner.includes('"')) return null
    return needsQuotes(inner) ? quote(inner) : inner
  }
  const low = raw.toLowerCase()
  if (WORDS.has(low)) return low
  return NUMBER.test(raw) ? raw : null
}

/**
 * 조건 글 -> `{ subject, op, value }`. subject 는 `text`(원문 텍스트) 또는 JSON 칸 경로, op 는 TEXT_OPS | JSON_OPS, value 는 값 칸에 보일 글이다
 * (글 리터럴은 따옴표 없이, 숫자처럼 읽히는 글만 따옴표와 함께). 편집기로 못 읽는 식(없는 문법 · 빈 표지 · 두 따옴표를 다 품은 글)은 null.
 */
export function parseCondition(expr) {
  if (typeof expr !== 'string') return null
  const t = TEXT_RE.exec(expr)
  if (t) {
    const marker = t[2] ?? t[3]
    return marker ? { subject: TEXT_SUBJECT, op: t[1] ? 'not contains' : 'contains', value: marker } : null
  }
  const j = JSON_RE.exec(expr)
  if (!j) return null
  const value = readLiteral(j[3].trim())
  return value === null ? null : { subject: j[1], op: j[2], value }
}

const bad = (reason) => ({ ok: false, reason })

/**
 * `{ subject, op, value }` -> 조건 글. 돌려주는 것: `{ ok: true, condition }` 또는 `{ ok: false, reason }`.
 * reason: `empty`(값이 아직 없다 - 조건을 쓰지 않는다) · `quotes`(두 따옴표를 다 품었다) · `field`(칸 이름을 쓸 수 없다) · `op`.
 * 텍스트의 표지는 친 그대로 쓴다(앞뒤 공백도 표지다). JSON 의 값은 앞뒤 공백을 걷고, 따옴표로 감싸 쳤으면 글, 아니면 숫자 · true · false · null 로
 * 읽히는 것만 따옴표 없이 쓴다.
 */
export function buildCondition({ subject, op, value } = {}) {
  const raw = String(value ?? '')
  if (subject === TEXT_SUBJECT) {
    if (!TEXT_OPS.includes(op)) return bad('op')
    if (!raw) return bad('empty')
    const q = quote(raw)
    return q ? { ok: true, condition: `text ${op} ${q}` } : bad('quotes')
  }
  if (typeof subject !== 'string' || !FIELD_PATH.test(subject)) return bad('field')
  if (!JSON_OPS.includes(op)) return bad('op')
  const t = raw.trim()
  if (!t) return bad('empty')
  let literal
  if (wrapped(t)) literal = quote(t.slice(1, -1))
  else if (NUMBER.test(t) || WORDS.has(t)) literal = t
  else literal = quote(t)
  return literal === null ? bad('quotes') : { ok: true, condition: `output.${subject} ${op} ${literal}` }
}

/** 사람이 읽는 까닭 - 화면이 값 칸 아래에 한 줄로 보인다. `empty` 는 말하지 않는다(아직 치는 중이다). */
export const PROBLEM_TEXT = Object.freeze({
  quotes: 'A value cannot contain both kinds of quote mark',
  field: 'Field names use letters, digits and underscores',
  op: 'Choose how to compare',
})

/**
 * 줄 편집기가 칸 하나를 바꿀 때마다 할 일 - 저장된 조건을 어떻게 할지 정한다. 돌려주는 것: `{ action, condition, problem }`.
 *  - `set`   지을 수 있다: `condition` 이 새 글이다.
 *  - `clear` 값이 비었다(`empty`): 명시적으로 비웠으니 조건을 쓰지 않는다 - 분기는 늘 돈다, 반복은 횟수로 돈다. 가드를 지우는 길은 이것뿐이다.
 *  - `hold`  못 짓는 초안(두 따옴표를 다 품은 값 등): **저장된 조건을 건드리지 않는다**. `problem` 은 화면이 보일 까닭이고, 이 동안 저장 · 실행은 기다린다.
 * 예전에는 못 짓는 초안도 조건을 지웠다 - 따옴표 오류 한 줄을 남기고 엣지의 가드가 작업본에서 사라졌고 Save · Run 은 그대로 갔다.
 */
export function draftOutcome(draft) {
  const built = buildCondition(draft)
  if (built.ok) return { action: 'set', condition: built.condition, problem: '' }
  if (built.reason === 'empty') return { action: 'clear', condition: undefined, problem: '' }
  return { action: 'hold', condition: undefined, problem: PROBLEM_TEXT[built.reason] || 'This condition cannot be built' }       // hold 는 늘 까닭이 있다 - 까닭이 비면 막지 못한다
}

/**
 * 열거 선택지(`pass|fail`)를 값 칸의 글로 - 선택지는 늘 **글 리터럴**이다. 백엔드의 열거는 문자열이고 출력 파서와 JSON Schema 가 그 칸을 문자열로만 받으므로,
 * 숫자 · true · false · null 처럼 읽히는 선택지(`1` · `true` · `null`)도 따옴표와 함께여야 `output.칸 == '1'` 로 지어져 맞는 답과 같아진다.
 * 따옴표 없이 쓰면 `output.칸 == 1` 이 되어 문자열 "1" 과 영영 같지 않다(`!=` 는 맞는 답에서도 반복한다). 일반 리터럴 추론(`buildCondition`)보다 먼저 정해진다.
 */
export function enumValue(choice) {
  const s = String(choice)
  return needsQuotes(s) ? (quote(s) ?? s) : s
}

/** 종류를 바꿀 때 같은 방향의 비교로 옮긴다 - contains <-> is, does not contain <-> is not. */
export function opForKind(op, toText) {
  const negative = op === 'not contains' || op === '!='
  if (toText) return negative ? 'not contains' : 'contains'
  return negative ? '!=' : '=='
}

/** 스키마에서 조건으로 가리킬 수 있는 칸 이름들 - 문법의 칸 경로가 되는 것만(`my-field` 같은 이름은 Expression 의 몫이다). */
export const usableFields = (schema) =>
  (schema && typeof schema === 'object' && !Array.isArray(schema) ? Object.keys(schema) : []).filter((k) => FIELD_PATH.test(k))

/** 첫 칸에 보일 선택지 - 원문(`text`)이 늘 맨 앞이고, 보내는 노드가 JSON 이면 그 칸들이 뒤를 잇는다. 지금 칸이 거기 없으면(손으로 쓴 경로) 덧붙여 보인다. */
export function subjectOptions({ srcIsJson, schema, current }) {
  const fields = srcIsJson ? usableFields(schema) : []
  const out = [{ value: TEXT_SUBJECT, label: 'Output' }, ...fields.map((f) => ({ value: f, label: f }))]
  if (current && !out.some((o) => o.value === current)) out.push({ value: current, label: current })
  return out
}

/** 아직 조건이 없을 때 편집기가 보일 첫 줄 - JSON 이고 칸이 있으면 첫 칸, 아니면 원문. */
export function defaultDraft({ srcIsJson, schema }) {
  const first = srcIsJson ? usableFields(schema)[0] : null
  return first ? { subject: first, op: '==', value: '' } : { subject: TEXT_SUBJECT, op: 'contains', value: '' }
}

/** 칸 설명이 열거 힌트(`pass|fail`)면 값을 고르는 선택지들, 아니면 null. 원문(`text`)에는 없다. */
export const valueChoices = (schema, subject) =>
  subject === TEXT_SUBJECT || !schema || typeof schema !== 'object' ? null : enumHint(schema[subject])
