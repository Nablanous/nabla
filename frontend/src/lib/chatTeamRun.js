// 채팅에서 부탁한 팀 실행(D655)이 대화에 서는 카드의 값(D790) - Task 와 그 실행의 기록을 작은 꼴 하나로 접는다. 순수 ESM 이다(tests/node/chat-team-run.test.mjs 가 잰다).
// 그리는 쪽은 Chat 의 런타임이고(`runtime/apps/web/src/nabla/agents/teamRun.logic.ts` 가 읽는다), 꼴은 계약 `runtime/docs/nabla/interface.md` 6절 「Native host API」의 `teamRuns` 다.
import { sessionRows, sessionWork, timeSpent } from './stepSessions.js'
import { countText } from './swarm.js'
import { nowText, workRows } from './workRows.js'

// 실행이 시작되기 전에 닫힌 까닭(`approval.reason`). 여기 없으면 사람이 거절했거나 거둔 것이다
const CLOSED = { expired: 'Expired', team_changed: 'Team changed', conditions_changed: 'Settings changed', not_started: 'Not started' }
const OVER = { completed: 'done', stopped: 'stopped' }                        // 그 밖의 끝은 실패다(backend/tasks.py 의 derive 와 같은 접기)
const UNSEEN = new Set(['idle', 'queued'])

/** 그 부탁으로 돈 마지막 실행 - 아직 시작하지 않았으면 null 이다 */
export const teamRunId = (task) => task?.runs?.at(-1)?.run_id || null

// 부탁이 지금 어디쯤인가 - 끝은 실행의 기록이 Task 보다 먼저 안다
function standing(task, record) {
  if (record && !record.live) return OVER[record.detail.status] || 'failed'
  if (task.status === 'requested') return task.approval?.state === 'pending' ? 'asked' : 'starting'
  if (task.status === 'rejected' || task.status === 'withdrawn') return 'closed'
  return OVER[task.status] || (task.status === 'failed' ? 'failed' : 'running')
}

function member(row, { work, spent, live, driverOf }) {
  const agentId = row.kind === 'agent' ? row.info.agent_id || row.node.agent_ref || null : null
  const state = !live && UNSEEN.has(row.info.state) ? 'skipped' : row.info.state
  const time = spent.get(row.id)
  const running = live && state === 'running'
  return {
    id: row.id, title: row.title, name: row.agent, agentId, driver: agentId && driverOf(agentId), state,
    now: running ? countText(row.swarm?.counts) || nowText(workRows(work.latest(row.id), { live: true })) : '',
    seconds: Math.round(time?.seconds || 0), since: running ? time?.since ?? null : null,
  }
}

/**
 * `task` 는 그 부탁(`GET /api/tasks/{id}`), `record` 는 그 실행의 기록(features/chat/teamRuns.js 의 runRecord - 아직 없으면 null)이다. `driverOf(에이전트)` 는 이름 뒤에 설 하네스를 준다.
 * `agents` 는 일하는 차례의 단계들이다. 사람의 단계는 답을 기다릴 때만 들고, 코드가 도는 단계는 들지 않는다.
 */
export function chatTeamRun(task, record = null, { roster = [], driverOf = () => null } = {}) {
  const state = standing(task, record)
  const run = {
    state, word: state === 'closed' ? CLOSED[task.approval?.reason] || 'Rejected' : '',
    team: task.run_request_view?.team_name || '', runId: record ? teamRunId(task) : null, agents: [],
  }
  if (!record) return run
  const { events, detail, live } = record
  const seen = { work: sessionWork(events), spent: timeSpent(events, detail), live, driverOf }
  run.agents = sessionRows(null, events, detail, roster)
    .filter((row) => (row.kind === 'human' ? live && row.info.state === 'waiting' : row.kind !== 'function'))
    .map((row) => member(row, seen))
  return run
}
