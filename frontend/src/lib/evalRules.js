// 평가 정의가 무엇을 재는지 사람이 읽는 줄로(D769) - 평가 상세 · 번들의 구성원 · 승인을 기다리는 제안이 같은 글을 쓴다. 순수 모듈.
import { expectedValueText } from './evalValue.js'

export const EVAL_KINDS = Object.freeze({ rubric: 'Rubric eval', assertion: 'Assertion eval', reference: 'Reference eval', tasks: 'Task eval' })

const checkText = (check) => (check.op === 'json_field_equal' ? `Field ${check.target} equals ${expectedValueText(check.expected)}`
  : `Output ${check.op === 'equals' ? 'equals' : 'contains'} "${check.expected}"`)

export const firstLine = (text) => String(text ?? '').split('\n').find((line) => line.trim())?.trim() ?? ''

/** 제 채점이 없는 문제에 대어 보는 조건(D806) - 시험 문제인 평가가 함께 든 `criteria` 다 */
export const sharedPoints = (doc) => (doc?.criteria || []).map((row) => row.description).filter(Boolean)

/** 시험 문제 하나의 채점 `{ name, text }`(D806) - 정답이 있으면 그 글이고, 없으면 무엇이 확인하는가다. 아직 정하지 않았으면 null */
export function taskAnswer({ check }, shared = []) {
  if (check?.kind === 'text') return { name: 'Answer', text: check.equals.join(' or ') }
  if (check?.kind === 'number') return { name: 'Answer', text: check.within ? `${check.equals} ± ${check.within}` : String(check.equals) }
  if (check?.kind === 'tool') return { name: 'Tool checks', text: `${check.tool} gives ${expectedValueText(check.expect)}` }
  const points = check?.points ?? shared
  return points.length ? { name: 'Model checks', text: points.join('\n') } : null
}

const taskText = (task, shared) => {
  const answer = taskAnswer(task, shared)
  return [task.task, answer && `${answer.name}: ${answer.text}`, task.source && `Source: ${task.source}`].filter(Boolean).join('\n')
}

/** 정의 하나 → `{ title, rows: [{ text, note }] }`. `note` 는 점수 폭이나 견주는 방식이다. 아직 적지 않은 칸은 빈 글이다. 시험 문제는 답과 출처까지 한 글이다 - 승인할 사람이 읽을 것이 빠지지 않는다 */
export function evalRules(doc) {
  if (doc?.kind === 'assertion') return { title: 'Checks', rows: (doc.checks || []).map((check) => ({ text: checkText(check), note: '' })) }
  if (doc?.kind === 'reference') {
    const answer = doc.reference?.text || ''
    return { title: 'Answer', rows: answer ? [{ text: answer, note: doc.reference?.method === 'exact' ? 'Exact match' : 'Semantic match' }] : [] }
  }
  if (doc?.kind === 'tasks') return { title: 'Tasks', rows: (doc.tasks || []).map((task) => ({ text: taskText(task, sharedPoints(doc)), note: '' })) }
  return { title: 'Criteria', rows: (doc?.criteria || []).map((row) => ({ text: row.description || '', note: row.scale ? `Score ${row.scale.min}–${row.scale.max}` : '' })) }
}
