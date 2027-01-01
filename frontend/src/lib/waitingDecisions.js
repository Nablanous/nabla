// Inbox 의 카드 가운데 활동 주기가 세지 않던 여섯의 거르개와 수 - 하드 스톱 · 검증 기준선 · 비용 승인 · 에이전트 깨우기 · 이어받기 · 루틴 설정 요청.
// 카드와 레일의 수가 같은 거르개를 쓴다 - 사람이 결정할 카드가 서는 만큼만 센다. React · api.js 를 부르지 않는다.
import { takeoverCounts } from './handoffTakeover.js'
import { verificationBaselineRows } from './verificationBaseline.js'

const text = (value) => (typeof value === 'string' ? value : '')

/** 하드 스톱 - 서버가 준 목록에서 사람이 결정할 대기 기록만. 모양이 어긋난 줄은 그리지 않는다(결정에 쓸 `binding` 이 없다). */
export function hardStopRows(rows) {
  return (Array.isArray(rows) ? rows : []).filter((doc) => doc && typeof doc === 'object' && typeof doc.id === 'string' && doc.id
    && typeof doc.binding === 'string' && doc.binding && doc.state === 'pending' && doc.subject && typeof doc.subject === 'object')
}

/** 하드 스톱이 막은 것의 이름 */
export const hardStopTitle = (subject) => (subject.kind === 'pr' ? `Pull request #${subject.number}` : subject.kind === 'task' ? 'Protected task' : 'Protected change')

/** 비용 승인 - 열린 승인 → 사람이 볼 세 묶음. `diagnostic`(연결 시험의 일회용 승인)은 목록에 오르지 않는다.
 *  시작한 Task 의 승인(`approved` + run 이 있다)은 어느 묶음도 아니다 - 일을 하는 중이고 사람이 할 일이 없다(Task 목록이 그 일을 보인다). */
export function costBuckets(approvals) {
  const rows = (Array.isArray(approvals) ? approvals : []).filter((a) => a && typeof a === 'object' && a.approval_id && a.scope !== 'diagnostic')
  return {
    pending: rows.filter((a) => a.state === 'pending'),
    waiting: rows.filter((a) => a.scope === 'task' && a.state === 'approved' && a.not_started === true),
    budgets: rows.filter((a) => a.scope !== 'task' && a.state === 'approved'),
  }
}

/** 에이전트 깨우기 - 카드로 그리는 알림만: 처음 보는 호스트의 허락 카드와 멈춘 webhook. 모양이 어긋난 줄은 그리지 않는다(동작에 쓸 연결 · 호스트가 없다). */
export function wakeCardRows(alerts) {
  return (Array.isArray(alerts) ? alerts : []).filter((a) => a && typeof a === 'object' && text(a.connection)
    && ((a.kind === 'host' && text(a.host)) || (a.kind === 'suspended' && a.destination === 'webhook')))
}

/** 루틴 설정 요청(D894) - 서버가 준 목록에서 사람이 검토할 대기 건만. 같은 요청 id 는 한 번만 센다. */
export function routineSetupRows(rows) {
  const seen = new Set()
  return (Array.isArray(rows) ? rows : []).filter((doc) => {
    if (!doc || typeof doc !== 'object' || !text(doc.id)) return false
    if (doc.kind !== 'routine' || doc.state !== 'pending') return false
    if (!doc.after || typeof doc.after !== 'object' || !text(doc.after.id)) return false
    if (seen.has(doc.id)) return false
    seen.add(doc.id)
    return true
  })
}

/** 대화에 묻힌 계획 · 질문 카드(D912) - 모양이 맞는 줄만, 같은 itemId 는 한 번만 센다. */
export function openCardRows(rows) {
  const seen = new Set()
  return (Array.isArray(rows) ? rows : []).filter((card) => {
    if (!card || typeof card !== 'object' || !text(card.itemId) || !text(card.threadId) || !text(card.tool)) return false
    if (seen.has(card.itemId)) return false
    seen.add(card.itemId)
    return true
  })
}

/** 일곱 목록에서 사람의 결정을 기다리는 수. Task 의 비용 승인은 시작 전 Task 로 이미 세므로 뺀다. */
export function decisionCount({ approvals, hardStops, baselines, wakes, takeovers, setupRequests, openCards } = {}) {
  return costBuckets(approvals).pending.filter((a) => a.scope !== 'task').length + hardStopRows(hardStops).length
    + verificationBaselineRows(baselines).length + wakeCardRows(wakes).length + takeoverCounts(takeovers || {})
    + routineSetupRows(setupRequests).length + openCardRows(openCards).length
}
