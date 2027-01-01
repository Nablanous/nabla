// Inbox 의 루틴 설정 요청 카드(D894 · D900)의 순수 판정과 문구. React · api.js 를 부르지 않는다.
// 문구 표(`ROUTINE_SETUP_COPY`)는 Chat 카드(`runtime/apps/web/src/nabla/inlineCard/inlineCardCopy.ts` 의 `en.routine.setup`)와 같은 값을 쓴다(tests/node/routine-setup.test.mjs 가 잰다).
import { humanizeId } from './format.js'
import { callerId } from './routineRows.js'

export const ROUTINE_SETUP_COPY = Object.freeze({
  approve: 'Approve',
  approveOn: 'Approve and turn on',
  decline: 'Decline',
  approving: 'Approving…',
  declining: 'Declining…',
  declined: 'Declined',
  expired: 'Request expired',
  replaced: 'Replaced by a newer request',
  changed: 'Settings changed. Review again',
  raised: 'Increased access',
  none: 'None',
  removed: 'Removed',
  before: 'Before',
  after: 'After',
  fields: Object.freeze({
    name: 'Name',
    description: 'Description',
    owner: 'Run by',
    task: 'Task',
    schedule: 'Schedule',
    permission: 'Permission',
    time_limit: 'Time limit',
    web: 'Web access',
    webhook: 'Webhook',
    condition: 'Decision',
    sends: 'Sends',
    fixed_text: 'Fixed text',
    equals: 'Equals',
    missed: 'Missed runs',
    project: 'Project',
    worktree: 'Workspace',
    model: 'Model',
    thread: 'Thread',
    report: 'Report',
    daily_runs: 'Runs per day',
    max_calls: 'Calls per run',
    events: 'Events',
    guards: 'Guardrails',
    enabled: 'Routine',
  }),
})

// 새로 만들 때 첫 화면에 보이는 핵심 칸(나머지는 접힌 `All settings` 에 둔다).
const CREATE_PRIMARY_FIELDS = new Set(['owner', 'task', 'schedule', 'permission', 'time_limit', 'web', 'webhook', 'condition', 'sends', 'project', 'worktree'])

/** 요청을 승인하면 꺼져 있던 루틴이 켜지는가. `chatSetup` 의 `turnsOn` 과 같은 기준이다. */
export const routineTurnsOn = (doc) => !doc?.before?.enabled && Boolean(doc?.after?.enabled ?? doc?.turns_on)

/** `Needs you` 줄의 제목: 켜질 때 `Turn on <이름>?`, 만들기만 할 때 `Create <이름>?`, 그 밖 `Change <이름>?`. */
export function routineNeedTitle(doc) {
  const name = String(doc?.after?.name || '').trim() || humanizeId(doc?.after?.id) || 'routine'
  if (routineTurnsOn(doc)) return `Turn on ${name}?`
  if (doc?.change === 'create' || !doc?.before) return `Create ${name}?`
  return `Change ${name}?`
}

/** 설정을 청한 에이전트의 이름. 서버가 보낸 이름(`by_name`)이 먼저고, 없으면 `by`(로스터 id 또는 `basic:<instanceId>`)를 지금 등록된 에이전트 이름으로 푼다. */
export function setupRequesterName(request, by) {
  if (request?.by_name) return request.by_name
  const id = callerId(request?.by)
  if (!id) return ''
  const roster = by?.lists?.roster
  if (id === 'antigravity' && Array.isArray(roster)) {
    const agy = roster.find((agent) => agent && (agent.id === 'agy' || agent.harness_id === 'antigravity'))
    if (agy?.name) return agy.name
    return 'Antigravity'
  }
  return by?.agent ? by.agent(id) : humanizeId(id)
}

/** 카드가 고를 수 있게 준 값인지 확인한다. */
export function offeredChoice(choices, key, value) {
  const field = key === 'runtime_seconds' ? choices?.time_limit : key === 'permission' && choices?.permission
  return Boolean(field?.options?.some((option) => option.value === value))
}

/** 상세를 읽기 전에 고르개가 설 칸을 미리 가른다. 이미 끝났거나 문제가 있으면 글로 둔다. */
export function pendingChoiceFields(view, { loading = false, closed = false, problem = false } = {}) {
  const keys = new Set()
  if (!loading || closed || problem || !view?.after) return keys
  keys.add('time_limit')
  if (view.after.chat && view.after.chat.permission !== 'full') keys.add('permission')
  return keys
}

/** `chatSetup` 의 `fields` 를 첫 화면(`main`)과 접힌 `All settings`(`rest`)로 나눈다. 권한·한도가 넓어지는 칸(`raised`)이 맨 앞이다. */
export function partitionSetupFields(review, pendingChoices = null) {
  if (!review || !Array.isArray(review.fields)) return { main: [], rest: [] }
  const raised = []
  const other = []
  const rest = []
  const newCondition = review.fields.some(({ key, raised }) => key === 'condition' && raised)
  for (const field of review.fields) {
    if (field.key === 'fixed_text' || field.key === 'equals') {
      rest.push(field)
      continue
    }
    // 제목과 같은 이름 줄은 되풀이하지 않는다(바뀔 때만 보인다).
    if (field.key === 'name' && (review.create || field.before === field.after)) continue
    const hasChoice = Boolean((field.key === 'permission' || field.key === 'time_limit') && (review.choices?.[field.key] || pendingChoices?.has(field.key)))
    const besideCondition = newCondition && field.key === 'sends'
    const primary = field.raised || besideCondition
      || (review.turnsOn && (field.key === 'condition' || field.key === 'sends'))
      || hasChoice
      || (review.create ? CREATE_PRIMARY_FIELDS.has(field.key) : field.before !== field.after)
    if (!primary) rest.push(field)
    else if (field.raised || besideCondition) raised.push(field)
    else other.push(field)
  }
  return { main: [...raised, ...other], rest }
}
