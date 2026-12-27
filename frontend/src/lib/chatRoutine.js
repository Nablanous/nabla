// Chat 의 에이전트가 저장한 Routine(D823)이 대화에 서는 카드의 값 - Routines 화면과 같은 줄(`agentRoutineRows`)을 작은 꼴 하나로 접는다. 순수 ESM 이다(tests/node/chat-routine.test.mjs 가 잰다).
// 그리는 쪽은 Chat 의 런타임이고(`runtime/apps/web/src/nabla/routines/routineCard.logic.ts` 가 읽는다), 꼴은 계약 `runtime/docs/nabla/interface.md` 6절 「Native host API」의 `routines` 다.
import { routineTitle, targetOf } from './routineRows.js'
import { TEAM_MODES, routineFacts, routineWhen } from './routinesCopy.js'

/**
 * `row` 는 `agentRoutineRows` 의 줄이고 나머지는 이름을 푸는 목록이다. `driverOf(에이전트)` 는 얼굴이 없을 때 설 하네스의 로고를, `modelOf(에이전트, 정의)` 는 고른 모델의 이름을 준다.
 * `facts` 는 켜는 것이 허락하는 모든 글이다 - 과제는 에이전트가 썼으므로 사람이 켜기 전에 그 전문을 볼 수 있어야 한다. 값이 없는 줄은 싣지 않는다.
 */
export function chatRoutine(row, { roster = [], teams = [], projects = [], driverOf = () => null, modelOf = () => '' } = {}) {
  const target = targetOf(row, { roster, teams })
  const { definition } = row
  const { chat } = definition
  const said = Object.fromEntries(routineFacts(row, { definition }).map(({ key, value }) => [key, value]))
  const mode = target.kind === 'team' && !chat ? TEAM_MODES[definition.mode || 'research'] : ''
  const project = definition.project_id ? projects.find((p) => p.project_id === definition.project_id)?.name || definition.project_id : ''
  const facts = [
    [target.kind === 'team' ? 'Agent team' : 'Agent', target.name],
    ['Task', said.task],
    ['Schedule', said.schedule],
    ['Mode', mode],
    ['Model', chat && target.kind === 'agent' ? modelOf(target.id, chat) : ''],
    ['Permission', said.permission],
    ['Web access', said.web],
    ['Project', [project, chat?.worktree && 'New worktree'].filter(Boolean).join(' · ')],
    ['Thread', said.thread],
    ['Report', said.report],
  ]
  return {
    name: routineTitle(row),
    owner: { kind: target.kind, id: target.id, name: target.name, driver: target.kind === 'agent' ? driverOf(target.id) : null },
    when: routineWhen(row), permission: said.permission || mode || (definition.network === true ? 'Read-only with web access' : 'Read-only'), task: said.task || '',
    on: row.enabled, running: Boolean(row.activeRun), next: row.next_run || null, threadId: row.thread || null,
    facts: facts.flatMap(([title, text]) => (text ? [{ title, text }] : [])),
  }
}
