// Runs 화면의 글을 정하는 순수 판정(UI8 S66) - run 을 id 대신 팀 이름과 시각으로 부르고, 합계 한 줄과 실패 한 줄을 만든다.
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_runs_audit_memory_copy_logic.py). 이름 모양 바꾸기(`displayName` 은
// document 를 쓴다)는 호출 쪽이 `nameOf` 로 넘긴다. 서버 문장은 고치지 않는다 - 한 줄로 줄이고 원문은 호출 쪽이 접힌 Details 에 그대로 둔다.
import { errorText } from './errorText.js'
import { fmtCost, fmtTokens, fmtWhen, humanizeId } from './format.js'
import { isCostApprovalText } from './spend.js'
import { tokenShort, unknownCalls } from './runOutcome.js'

const identity = (v) => v
// 오류 한 줄에 끼는 글이라 `errorText` 가 줄 전체를 버리게 만드는 글자(중괄호 · 대괄호 · 꺾쇠 · 역따옴표 · 제어 문자)를 걷고 40자에서 자른다
const tidy = (s) => {
  const t = String(s ?? '').replace(/[{}[\]<>`\u0000-\u001f\u007f]/g, '').replace(/\s+/g, ' ').trim()
  return t.length > 40 ? `${t.slice(0, 39).trimEnd()}…` : t
}

/** 팀 이름 - 저장된 이름, 없는 옛 기록은 id 를 사람 글자로 푼 것(`docs_review` -> `Docs Review`). 둘 다 없으면 빈 문자열.
 *  (화면 컴포넌트의 `teamName` prop 과 겹치지 않게 `teamLabel` 이다.) */
export function teamLabel(row, nameOf = identity) {
  const named = row?.structure_name ? String(nameOf(row.structure_name) ?? '').trim() : ''
  return named || (row?.structure_id ? humanizeId(row.structure_id) : '')
}

/** 오류 문장에 끼우는 run 의 이름 - `the Docs review run from Today 14:02`. 행을 모르면(딥링크로 온 id) `that run`. */
export function runWording(row, nameOf = identity) {
  if (!row) return 'that run'
  const team = tidy(teamLabel(row, nameOf))
  const when = fmtWhen(row.timestamp)
  if (team && when) return `the ${team} run from ${when}`
  if (team) return `the ${team} run`
  if (when) return `the run from ${when}`
  return 'that run'
}

/** 오류 한 줄 + 접힌 원문 - `{ line, detail, cost }`. 비용 승인을 기다리는 응답은 이미 사람 말인 그 문장을 그대로 두고(`cost: true` 면 호출 쪽이
 *  Inbox 단추를 붙인다 - Chat 과 같다), 나머지는 공용 `errorText` 의 한 줄이다. */
export function failure(error, doing) {
  if (isCostApprovalText(error?.message)) return { line: error.message, detail: '', cost: true }
  const { line, detail } = errorText(error, { doing })
  return { line, detail, cost: false }
}

/** 도는 중에 Nabla 가 꺼져 다음 기동이 닫은 run 의 한 줄 - 무슨 일이 있었고 `Resume` 이 무엇을 하는지 말한다. 스웜은 끝난 조각을 두고 남은 것만 하고,
 *  팀은 저장된 자리(`escalation_checkpoint`)가 있을 때만 거기서 잇는다. 없으면 처음부터 다시 돈다(`backend/run_recovery.py`). */
export function interruptedLine(run, { swarm = false } = {}) {
  const next = swarm ? 'Resume finishes the rest' : run?.escalation_checkpoint ? 'Resume goes on from the last saved step' : 'Resume starts it again'
  return `Nabla closed while this was running. ${next}.`
}

const IN_USE = /in use by another process/i

/** 지우기 실패 - 파일이 다른 프로그램에 잡혀 있다는 409(서버가 파일 이름을 붙여 보낸다)는 공용 한 줄의 `That changed or already exists` 로는
 *  틀리게 읽히므로 무엇이 막았고 어떻게 하는지를 직접 말한다. 서버 원문은 그대로 Details 로 간다. */
export function deleteFailure(error, doing = 'delete the run') {
  const made = failure(error, doing)
  if (made.cost || !IN_USE.test(String(error?.raw ?? error?.message ?? ''))) return made
  return { ...made, line: `Couldn't ${doing} — a file is in use` }
}

const count = (n, one) => `${n} ${n === 1 ? one : `${one}s`}`
const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0)
const listed = (parts) => (parts.length < 3 ? parts.join(' and ') : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`)
const spent = (part) => (num(part.cost_usd) > 0 ? fmtCost(num(part.cost_usd)) : '')

/** 한 run 의 숫자 - 목록 줄의 시각에 붙는 툴팁(`3 calls, 12.3k tokens and $0.12`). 토큰을 못 받은 호출이 있으면 하한이라고 말한다 */
export function runFacts(run) {
  const unknown = unknownCalls(run)
  const tokens = tokenShort(run?.tokens, unknown)
  const facts = listed([count(num(run?.calls), 'call'), tokens && `${tokens} tokens`, spent(run || {})].filter(Boolean))
  if (!unknown) return facts
  return tokens ? `${facts}. Some calls reported no tokens, so the real total is higher.` : `${facts}, tokens unknown`
}

/** 목록 아래의 합계 - 보이는 것은 오늘의 수 한 마디(`3 runs today`)이고 돈과 전체 합계는 툴팁이다(D769). 요약이 없거나 run 이 하나도 없으면 null. */
export function totalsParts(summary) {
  const total = summary?.total
  const today = summary?.today
  if (!total || !today || !num(total.runs)) return null
  const tokens = fmtTokens(num(total.tokens))
  const all = [count(num(total.runs), 'run'), tokens && `${tokens} tokens`, spent(total)].filter(Boolean)
  return {
    line: num(today.runs) ? `${count(num(today.runs), 'run')} today` : 'No runs today',
    tip: `${spent(today) ? `${spent(today)} spent today. ` : ''}In total ${listed(all)}.`,
  }
}
