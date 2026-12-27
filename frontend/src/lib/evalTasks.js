// 평가 편집기의 시험 문제(D806) - 정의의 문제와 폼의 줄을 서로 옮긴다. 손대지 않은 채점은 있던 그대로 되돌려 적는다 - 폼이 그리지 못하는 것(만든 도구)도 잃지 않는다. 순수 모듈.
export const MAX_TASKS = 40                         // backend/schema/eval.schema.json 의 상한

const linesOf = (text) => text.split('\n').map((line) => line.replace(/\s+/g, ' ').trim()).filter(Boolean)
const inLines = (texts) => texts.flatMap(linesOf).join('\n')

/** 브라우저를 지나며 뒤가 잘린 정수가 있는가 - 그대로 저장하면 정답이 조용히 바뀐다 */
const lostDigits = (value) => (typeof value === 'number' ? Number.isInteger(value) && !Number.isSafeInteger(value)
  : Boolean(value) && typeof value === 'object' && Object.values(value).some(lostDigits))

/** 빈 줄. `shared` 는 제 채점이 없는 문제를 평가의 `criteria` 로 보는가다 */
export const blankTask = (shared = false) => ({ id: '', task: '', source: '', way: shared ? 'shared' : 'text', answer: '', within: '', check: null })

/** 정의의 문제 → 폼의 줄 */
export function taskRow({ id, task, source = '', check = null }, shared = false) {
  const way = check?.kind ?? blankTask(shared).way
  const answer = { text: () => inLines(check?.equals ?? []), number: () => String(check.equals), points: () => inLines(check.points) }[way]?.() ?? ''
  return { ...blankTask(), id, task, source, way, answer, within: way === 'number' ? String(check.within ?? '') : '', check }
}

/** 채점을 고친 줄 - 있던 채점은 더 쓰지 않는다 */
export const regraded = (row, patch) => ({ ...row, ...patch, check: null })

const numberIn = (text) => {
  const value = Number(text)
  if (!text.trim() || !Number.isFinite(value)) throw new Error('Enter a valid number')
  return value
}

function checkOf({ way, answer, within, check }) {
  if (check) return check
  if (way === 'number') return answer.trim() ? { kind: 'number', equals: numberIn(answer), ...(within.trim() ? { within: numberIn(within) } : {}) } : null
  const lines = linesOf(answer)
  if (!lines.length || way === 'shared') return null
  return way === 'points' ? { kind: 'points', points: lines } : { kind: 'text', equals: lines }
}

/** 폼의 줄들 → 정의의 문제들. 답을 아직 적지 않은 줄은 채점 없이 적힌다(초안이다) */
export function taskDefs(rows) {
  const taken = new Set(rows.map((row) => row.id))
  let next = 0
  const fresh = () => {
    do next += 1; while (taken.has(`task_${next}`))
    return `task_${next}`
  }
  return rows.map((row) => {
    const check = checkOf(row)
    if (!check?.within && lostDigits(check)) throw new Error('A number this long loses digits. Check it as text')
    return { id: row.id || fresh(), task: row.task, ...(row.source.trim() ? { source: row.source } : {}), ...(check ? { check } : {}) }
  })
}
