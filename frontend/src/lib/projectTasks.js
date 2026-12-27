// Workspace 프로젝트 화면의 Tasks 보기(D612, owner t2067u 5번 "공동 Task: 담당 · 진행 · 막힘 · 결과") - 공통 Tasks 계약(`nabla.task_board/1`, D597 · D601)의
// 줄을 사람 말로 옮긴다. 새 판정을 짓지 않는다 - 막힘(`blocked`) · 지금 단계(`step`) · 결과(`result`)는 서버가 정한 값이고 여기는 글로만 바꾼다(node 로 잰다 -
// tests/surface/test_project_tasks_logic.py). 상태 낱말 · 묶음은 Tasks 탭과 같은 `lib/taskBoard.js` 를 쓴다.
import { splitByProgress } from './taskBoard.js'

const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {})
const str = (v) => (typeof v === 'string' ? v.trim() : '')

/** 막혔는가 - 사람이 무엇을 해야 일이 움직인다(`blocked.needs: person`) */
export const isBlocked = (item) => !!obj(item).blocked && obj(obj(item).blocked).needs === 'person'

/** 막힘을 상태 낱말이 다 말하지 않을 때만 한 줄 - 시작하지 못한 위임 Task(`start_error`). 기다림의 종류는 상태 낱말(`Waiting for you · Approval`)이 이미 말한다.
 *  멤버의 판에서는 그 사람의 몫이 아니다(승인 · 다시 시작은 PC 주인만) */
export function blockedNote(item, { member = false } = {}) {
  if (!isBlocked(item) || obj(obj(item).blocked).reason !== 'start_error') return ''
  return member ? "Couldn't start. The owner can try again." : "Couldn't start. Open it in Tasks to try again."
}

const STEP_STATE = { running: 'Now', waiting: 'Waiting at' }

/** 진행의 지금 단계 - 도는 run 의 노드(역할이 있으면 역할 이름). 끝났거나 모르면 '' */
export function stepLine(item) {
  const step = obj(obj(item).step)
  const who = str(step.role) || str(step.node)
  return who && STEP_STATE[step.state] ? `${STEP_STATE[step.state]}: ${who}` : ''
}

/** 결과 한 줄 - 미리보기 첫 줄(멤버의 판은 미리보기가 걷혀 `Result ready` 만). 결과가 없으면 '' */
export function resultLine(item) {
  const result = obj(obj(item).result)
  if (!result.available) return ''
  const first = str(result.preview).split('\n').map((line) => line.trim()).find(Boolean) || ''
  return first ? `Result: ${first}` : 'Result ready'
}

/** 두 묶음과 수 - 막힌 일의 수는 In progress 안에서 센다 */
export function projectTaskGroups(items) {
  const { active, past } = splitByProgress(Array.isArray(items) ? items : [])
  return { active, past, total: active.length + past.length, blocked: active.filter(isBlocked).length }
}
