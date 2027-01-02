// Chat 의 에이전트가 저장한 Routine(D823)이 대화에 서는 카드의 값 - Routines 화면과 같은 줄(`agentRoutineRows`)을 작은 꼴 하나로 접는다. 순수 ESM 이다(tests/node/chat-routine.test.mjs 가 잰다).
// 그리는 쪽은 Chat 의 런타임이고(`runtime/apps/web/src/nabla/routines/routineCard.logic.ts` 가 읽는다), 꼴은 계약 `runtime/docs/nabla/interface.md` 6절 「Native host API」의 `routines` 다.
import { clonePath } from './projects.js'
import { isWebhook, webhookRules } from './routineWebhook.js'
import { routineTitle, targetOf, turnedOffBy } from './routineRows.js'
import { formatAllowedPaths } from './routineGuards.js'
import { CHAT_PERMISSIONS, EVENT_LABELS, TEAM_MODES, TIME_LIMIT, routineFacts, routineWhen, timeLimitText } from './routinesCopy.js'

/**
 * `row` 는 `agentRoutineRows` 의 줄이고 나머지는 이름을 푸는 목록이다. `driverOf(에이전트)` 는 얼굴이 없을 때 설 하네스의 로고를, `modelOf(에이전트, 정의)` 는 고른 모델의 이름을 준다.
 * `facts` 는 켜는 것이 허락하는 모든 글이다 - 과제는 에이전트가 썼으므로 사람이 켜기 전에 그 전문을 볼 수 있어야 한다. 값이 없는 줄은 싣지 않는다.
 */
function routineValues(row, { roster = [], teams = [], projects = [], driverOf = () => null, modelOf = () => '' } = {}) {
  const target = targetOf(row, { roster, teams })
  const { definition } = row
  const { chat } = definition
  const said = Object.fromEntries(routineFacts(row, { definition }).map(({ key, value }) => [key, value]))
  const mode = target.kind === 'team' && !chat ? TEAM_MODES[definition.mode || 'research'] : ''
  const record = definition.project_id && projects.find((p) => p.project_id === definition.project_id)
  const project = record?.name || definition.project_id || ''
  const model = chat && target.kind === 'agent' ? modelOf(target.id, chat) : ''
  const owner = { kind: target.kind, id: target.id, name: target.name, driver: target.kind === 'agent' ? driverOf(target.id) : null }
  return { owner, said, project, folder: clonePath(record), mode, model }
}

function decisionFields({ condition, condition_display: tool }) {
  return {
    condition: tool?.name || condition?.tool,
    sends: condition && `${condition.path || 'Fixed text'} → ${tool?.destination || 'Unavailable'}`,
    fixed_text: condition?.text,
    equals: condition?.equals,
  }
}

export function chatRoutine(row, names) {
  const { owner, said, project, mode, model } = routineValues(row, names)
  const { definition } = row
  const { chat } = definition
  const { condition, sends, fixed_text, equals } = decisionFields(definition)
  const facts = [
    [owner.kind === 'team' ? 'Agent team' : 'Agent', owner.name],
    ['Task', said.task],
    ['Schedule', said.schedule],
    ['Decision', condition],
    ['Sends', sends],
    ['Fixed text', fixed_text],
    ['Equals', equals],
    ['Mode', mode],
    ['Model', model],
    ['Permission', said.permission],
    ['Web access', said.web],
    ['Project', [project, chat?.worktree && 'New worktree'].filter(Boolean).join(' · ')],
    ['Thread', said.thread],
    ['Time limit', timeLimitText(definition.limits?.runtime_seconds ?? TIME_LIMIT)],
    ['Runs per day', definition.limits?.daily_runs?.toString()],
    ['Calls per run', definition.limits?.max_calls?.toString()],
    ['Report', said.report],
  ]
  return {
    name: routineTitle(row),
    owner,
    when: routineWhen(row), permission: said.permission || mode || (definition.network === true ? 'Read-only with web access' : 'Read-only'), task: said.task || '',
    ...(condition && { condition, sends }),
    turnedOff: turnedOffBy(row, names),
    on: row.enabled, running: Boolean(row.activeRun), next: row.next_run || null, threadId: row.thread || null,
    facts: facts.flatMap(([title, text]) => (text ? [{ title, text }] : [])),
  }
}

// D894. 바뀔 수 있는 설정만 뽑는다. 주소의 이름, 동의 지문, 실행 상태는 카드로 보내지 않는다.
function settings(row, values) {
  const { definition: def } = row
  const { trigger, limits, chat, guards, events } = def
  const { owner, said, project, mode, model } = values
  const signature = trigger.signature
  const rules = isWebhook(trigger) ? webhookRules(trigger) : []
  if (signature) rules.push([signature.encoding, signature.prefix].filter(Boolean).join(' · '))
  const when = routineWhen(row)
  const schedule = [when === 'Custom schedule' && trigger.cron ? trigger.cron : when, trigger.timezone].filter(Boolean).join(' · ')
  return {
    name: routineTitle(row), description: def.description, owner: owner.name,
    task: said.task, schedule, permission: said.permission || mode || 'Read-only',
    time_limit: timeLimitText(limits?.runtime_seconds ?? TIME_LIMIT),
    web: said.web,
    ...decisionFields(def),
    webhook: isWebhook(trigger) ? rules.join('\n') || 'All requests' : '',
    missed: trigger.kind === 'schedule' ? (trigger.missed === 'skip' ? 'Skip' : 'Run the latest') : '',
    project: [project, values.folder || (project !== def.project_id && def.project_id)].filter(Boolean).join(' · '),
    worktree: chat ? (chat.worktree ? 'New worktree' : project ? 'Project folder' : 'Empty folder') : '',
    model, thread: said.thread, report: said.report,
    daily_runs: limits?.daily_runs?.toString(), max_calls: limits?.max_calls?.toString(),
    events: events && [events.types.map((id) => EVENT_LABELS[id] || id).join(', '),
      events.labels?.join(', '), `${events.cooldown_seconds}s cooldown`].filter(Boolean).join('\n'),
    guards: guards && [
      `Max ${guards.max_open_prs} open PRs`, `${guards.quota_reserve_pct}% quota reserve`,
      guards.scout?.kind === 'git_changed' ? 'Git change scout on' : 'Always run',
      `Back off after ${guards.backoff_max_failures} failures`, guards.create_draft_pr ? 'Draft PR' : 'Local branch only',
      `Max ${guards.max_followups} follow-ups`, formatAllowedPaths(guards.allowed_paths) || 'All paths',
    ].join('\n'),
    enabled: row.enabled ? 'On' : 'Off',
  }
}

// 고를 수 있는 범위는 이 요청의 답에서만 온다. 지금 값이 목록에 없는 칸은 글로 둔다.
function setupChoices({ chat, limits }, choices) {
  if (!choices) return null
  const result = {}
  const permissions = choices.permission
  if (chat && Array.isArray(permissions) && permissions.includes(chat.permission) &&
    permissions.every((value) => typeof value === 'string' && Object.hasOwn(CHAT_PERMISSIONS, value) && value !== 'full')) {
    result.permission = { value: chat.permission, options: permissions.map((value) => ({ value, label: CHAT_PERMISSIONS[value] })) }
  }
  const times = choices.runtime_seconds
  const seconds = limits?.runtime_seconds ?? TIME_LIMIT
  if (Array.isArray(times) && times.includes(seconds) && times.every((value) => Number.isSafeInteger(value) && value > 0)) {
    result.time_limit = { value: seconds, options: times.map((value) => ({ value, label: timeLimitText(value) })) }
  }
  return Object.keys(result).length ? result : null
}

/** 요청은 한 벌로 읽는다. 앞뒤가 같은 칸도 이름을 눌러 전문을 볼 수 있게 남긴다. */
export function chatSetup(before, after, raises, names, choices) {
  const previous = before && routineValues(before, names)
  const was = before && settings(before, previous)
  const values = routineValues(after, names)
  const next = settings(after, values)
  // 보고서의 웹 제한은 Chat 으로 넘어가지 않는다. 두 실행 방식을 견줄 때만 Chat 쪽도 적는다.
  if (was && Boolean(before.definition.chat) !== Boolean(after.definition.chat)) {
    if (after.definition.chat) next.web = 'As in Chat'
    else was.web = 'As in Chat'
  }
  // 같은 이름의 두 담당이나 같은 경로의 두 프로젝트도 구분한다.
  if (was && was.owner === next.owner) {
    const old = previous.owner
    const owner = values.owner
    if (old.kind !== owner.kind || old.id !== owner.id) {
      // 이름 뒤에는 둘을 가르는 것 하나만 둔다.
      const label = ({ kind, name, id }) =>
        [name, old.kind !== owner.kind ? (kind === 'team' ? 'Agent team' : 'Agent') : name !== id && id].filter(Boolean).join(' · ')
      was.owner = label(old)
      next.owner = label(owner)
    }
  }
  if (was?.project && was.project === next.project && before.definition.project_id !== after.definition.project_id) {
    was.project += ' · ' + before.definition.project_id
    next.project += ' · ' + after.definition.project_id
  }
  const fields = Object.entries(next).flatMap(([key, value]) => {
    const old = was?.[key] || null
    if (!old && !value) return []
    return [{ key, before: old, after: value || null, raised: raises.includes(key) }]
  })
  const routine = { name: next.name, owner: values.owner, when: routineWhen(after), task: next.task }
  return { routine, fields, choices: setupChoices(after.definition, choices), create: !before, turnsOn: !before?.enabled && after.enabled }
}
