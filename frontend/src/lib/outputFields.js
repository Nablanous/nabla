// 출력 칸 줄 편집기의 순수 논리 - 노드의 `output_schema`(`{ 이름: 설명 }`)를 줄 목록으로 읽고 되쓴다(ui-overhaul §8.6 · S43).
// 저장 꼴은 그대로다: 객체 하나, 키 = 칸 이름, 값 = 설명 글. 스키마에서 이 자리는 일부러 열린 자리라(값의 모양을 사용자가 정한다) 글이 아닌 값
// (중첩 객체 · 숫자)이 든 옛 문서도 있을 수 있다 - 그런 줄은 설명 칸에 JSON 글로 보이고, 사람이 그 글을 건드리지 않으면 원래 값 그대로 되쓴다.
// 순수 모듈이다(React 없음) - tests/surface/test_output_fields_logic.py 가 node 로 불러 잰다.

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)

/** 스키마 -> 줄 목록. 객체가 아니면(없음 · 배열 · 글) 빈 목록이다. 줄: `{ name, description, raw?, rawText? }` - raw 는 글이 아니던 원래 값이다. */
export function rowsOf(schema) {
  if (!isObj(schema)) return []
  return Object.entries(schema).map(([name, value]) => {
    if (typeof value === 'string') return { name, description: value }
    const rawText = value === undefined ? '' : JSON.stringify(value)
    return { name, description: rawText, raw: value, rawText }
  })
}

const nameOf = (row) => String(row?.name ?? '').trim()

/** 줄 하나가 어긋났으면 이유(`empty` | `duplicate`), 아니면 ''. 같은 이름은 첫 줄만 정상이고 뒤의 줄이 어긋난다. */
export function rowProblems(rows) {
  const seen = new Set()
  return (rows || []).map((row) => {
    const name = nameOf(row)
    if (!name) return 'empty'
    if (seen.has(name)) return 'duplicate'
    seen.add(name)
    return ''
  })
}

/** 어긋난 줄을 뺀 줄 목록 -> 스키마. 이름은 앞뒤 공백을 걷고, 글이 아니던 값은 설명을 건드리지 않았을 때만 원래 값으로 돌려준다. */
export function schemaOf(rows) {
  const bad = rowProblems(rows)
  const out = {}
  ;(rows || []).forEach((row, i) => {
    if (bad[i]) return
    out[nameOf(row)] = row.raw !== undefined && row.description === row.rawText ? row.raw : String(row.description ?? '')
  })
  return out
}

/** 두 스키마가 같은 내용인가(키 순서까지) - 바깥 변화(프리셋 · 되돌리기)와 내가 쓴 값을 가르는 데 쓴다. */
export const sameSchema = (a, b) => JSON.stringify(isObj(a) ? a : {}) === JSON.stringify(isObj(b) ? b : {})

/**
 * 열거 힌트 - `pass|fail` 처럼 첫 낱말에 `|` 로 대안이 든 설명이면 대안 목록, 아니면 null. 서버 `output_parser.enum_values` 의 거울이다
 * (파서가 그 밖의 값을 거절하므로 조건 편집기가 값을 고르는 칸으로 바꾼다).
 */
export function enumHint(description) {
  if (typeof description !== 'string') return null
  const text = description.trim()
  const head = text ? text.split(/\s+/, 1)[0] : ''
  if (!head.includes('|')) return null
  const alts = head.split('|').map((a) => a.trim())
  return alts.length >= 2 && alts.every((a) => a && /^[A-Za-z0-9_.-]+$/.test(a)) ? alts : null
}
