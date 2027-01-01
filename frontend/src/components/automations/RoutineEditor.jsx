import { useId, useRef, useState } from 'react'
import { api } from '../../api.js'
import { engineRowOf, engineTeamRowOf, modelChoicesFor } from '../../features/agent-hub/engineAgent.js'
import { useEngineAgents } from '../../features/engine-chat/engineStatus.js'
import { allowedEfforts, resolvedDefault } from '../../lib/chatModel.js'
import { effortName } from '../../lib/chatStatus.js'
import { errorText } from '../../lib/errorText.js'
import { submodelLabel } from '../../lib/format.js'
import { conditionProblem } from '../../lib/routineDecision.js'
import { clampMaxFollowups, DEFAULT_MAX_FOLLOWUPS, formatAllowedPaths, teamWriteGuards } from '../../lib/routineGuards.js'
import { CHAT_PERMISSIONS, CHAT_THREADS, TEAM_MODES, TIME_LIMIT, TIME_LIMITS, chatPermissions, routineBlurb, timeLimitText } from '../../lib/routinesCopy.js'
import { isWebhook, webhookFields, webhookTerms } from '../../lib/routineWebhook.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { useAsk } from '../AskBox.jsx'
import AgentAvatar, { HarnessMark } from '../AgentAvatar.jsx'
import AgentsHeaderMenu from '../AgentsHeaderMenu.jsx'
import SavedTeamIcon from '../cards/SavedTeamIcon.jsx'
import ErrorLine from '../ErrorLine.jsx'
import Modal, { ModalActions, ModalHeader } from '../Modal.jsx'
import RoutineDecision from './RoutineDecision.jsx'
import RoutineWebhookFields from './RoutineWebhookFields.jsx'

const DESCRIPTION_MAX = 240
const SIMPLE_CRON = /^(\d{1,2}) (\d{1,2}) \* \* (\*|1-5|[0-7](?:,[0-7])*)$/
const WEEK = [['Mon', 1], ['Tue', 2], ['Wed', 3], ['Thu', 4], ['Fri', 5], ['Sat', 6], ['Sun', 0]]
const EVERY_MAX = 31 * 24 * 60     // 서버의 `schedule.EVERY_MAX`(분)와 같다
const ZONES = ['UTC', ...(Intl.supportedValuesOf?.('timeZone') || [])]
const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'

const EVENT_CHOICES = [
  { id: 'ci_failed', label: 'CI failure' },
  { id: 'issue_labeled', label: 'Labeled issue' },
  { id: 'pr_review', label: 'PR review' },
]

// 입력칸의 지역 날짜 · 시각. 일광 절약 시간 전환은 이 값과 맞는 실제 시각을 찾아 검사한다.
function localDateTime(instant, timezone) {
  if (!Number.isFinite(instant)) return ''
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  })
  const parts = Object.fromEntries(formatter.formatToParts(instant).map(({ type, value }) => [type, value]))
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`
}

function resolveOnce(value, timezone) {
  const intended = Date.parse(`${value}Z`)
  if (!Number.isFinite(intended)) throw new Error('Choose a date and time.')
  const offsets = new Set([-86400000, 0, 86400000].map((delta) => {
    const sample = intended + delta
    return Date.parse(`${localDateTime(sample, timezone)}Z`) - sample
  }))
  const matches = [...offsets].map((offset) => intended - offset)
    .filter((instant) => localDateTime(instant, timezone) === value)
  if (matches.length !== 1) throw new Error('This local time is skipped or repeated in this time zone. Choose a different time.')
  return new Date(matches[0]).toISOString()
}

export const TASK_LIMIT = 4000

function initialFields(definition, initialAgent, initialTeam, initialProject) {
  const trigger = definition?.trigger || {}
  const timezone = trigger.timezone || browserZone()
  const simple = SIMPLE_CRON.exec(trigger.cron || '')
  const dow = simple?.[3]
  const clock = (part) => part.padStart(2, '0')
  const isTeam = definition ? (definition.runner === 'team' || Boolean(definition.owner?.team_id)) : Boolean(initialTeam || initialProject)
  const guards = definition?.guards || {}
  return {
    ownerKind: isTeam ? 'team' : 'agent',
    name: definition?.name || '',
    description: definition?.description || (definition ? routineBlurb({}, definition).slice(0, DESCRIPTION_MAX) : ''),
    agent: definition?.owner?.agent_id || initialAgent || '',
    team: definition?.owner?.team_id || initialTeam || '',
    projectId: definition?.project_id || initialProject || '',
    mode: definition?.mode || 'research',
    runsIn: definition?.chat ? 'chat' : 'report',
    permission: definition?.chat?.permission || 'edits',
    conversation: definition?.chat?.conversation || 'new',
    worktree: definition?.chat?.worktree === true,
    model: definition?.chat?.model || '',
    effort: definition?.chat?.effort || '',
    task: definition?.task?.template || '',
    schedule: trigger.kind === 'on_event' || isWebhook(trigger) ? trigger.kind : trigger.every_minutes ? 'interval' : trigger.once_at ? 'once'
      : simple ? ({ '*': 'daily', '1-5': 'weekdays' }[dow] || 'days') : trigger.cron ? 'cron' : 'daily',
    everyMinutes: trigger.every_minutes || 60,
    hook: webhookFields(trigger),
    condition: definition?.condition || null,
    dailyRuns: definition?.limits?.daily_runs || 48,
    timeLimit: definition?.limits?.runtime_seconds || TIME_LIMIT,
    days: simple && !['*', '1-5'].includes(dow) ? [...new Set(dow.split(',').map((day) => Number(day) % 7))].sort() : [],
    time: simple ? `${clock(simple[2])}:${clock(simple[1])}` : '09:00',
    dateTime: trigger.once_at ? localDateTime(Date.parse(trigger.once_at), timezone) : '',
    cron: trigger.cron || '',
    timezone,
    network: definition?.network === true,
    report: definition?.notify?.when || 'changed',
    eventTypes: Array.isArray(definition?.events?.types) ? definition.events.types : [],
    eventLabels: Array.isArray(definition?.events?.labels) ? definition.events.labels.join(', ') : '',
    eventCooldown: Number.isInteger(definition?.events?.cooldown_seconds) ? definition.events.cooldown_seconds : 300,
    scoutKind: guards.scout?.kind || 'none',
    maxOpenPrs: Number.isInteger(guards.max_open_prs) ? guards.max_open_prs : 3,
    quotaReservePct: Number.isInteger(guards.quota_reserve_pct) ? guards.quota_reserve_pct : 25,
    backoffMaxFailures: Number.isInteger(guards.backoff_max_failures) ? guards.backoff_max_failures : 3,
    createDraftPr: guards.create_draft_pr !== false,
    allowedPaths: formatAllowedPaths(guards.allowed_paths),
    maxFollowups: Number.isInteger(guards.max_followups) ? clampMaxFollowups(guards.max_followups) : DEFAULT_MAX_FOLLOWUPS,
  }
}

function documentOf(fields, definition, original, newId) {
  const timezone = fields.timezone.trim()
  try { new Intl.DateTimeFormat('en-US', { timeZone: timezone }) }
  catch { throw new Error('Use an IANA time zone such as Asia/Seoul or UTC.') }
  const isTeam = fields.ownerKind === 'team'
  const inChat = fields.runsIn === 'chat'
  let trigger
  if (isTeam && fields.schedule === 'on_event') {
    trigger = { kind: 'on_event', timezone }
  } else if (fields.schedule === 'webhook') {
    trigger = { kind: 'webhook', timezone, ...webhookTerms(fields.hook) }
  } else {
    trigger = { timezone, missed: definition?.trigger?.missed || 'latest' }
    if (fields.schedule === 'once') {
      const same = original.schedule === 'once' && fields.dateTime === original.dateTime && timezone === original.timezone
      trigger.once_at = same ? definition.trigger.once_at : resolveOnce(fields.dateTime, timezone)
    } else if (fields.schedule === 'interval') {
      trigger.every_minutes = fields.everyMinutes
    } else if (fields.schedule === 'cron') {
      trigger.cron = fields.cron.trim()
    } else if (original.cron && fields.schedule === original.schedule && fields.time === original.time && sameFields(fields.days, original.days)) {
      // 시각을 그대로 두면 앞자리 0도 보존해 서버가 예약을 다시 계산하지 않게 한다.
      trigger.cron = original.cron
    } else {
      const [hour, minute] = fields.time.split(':').map(Number)
      trigger.cron = `${minute} ${hour} * * ${{ daily: '*', weekdays: '1-5', days: fields.days.join(',') }[fields.schedule]}`
    }
  }
  const body = {
    id: definition?.id || newId,
    name: fields.name.trim(),
    description: fields.description.trim(),
    owner: isTeam ? { team_id: fields.team } : { agent_id: fields.agent },
    task: { template: fields.task.trim() },
    trigger,
    network: fields.network && !inChat,
    notify: { when: fields.report },
    limits: { ...Object.fromEntries(['daily_runs', 'max_calls'].filter((key) => definition?.limits?.[key] !== undefined).map((key) => [key, definition.limits[key]])),
      runtime_seconds: fields.timeLimit },
  }
  if (fields.schedule === 'webhook') body.limits.daily_runs = fields.dailyRuns
  if (fields.condition || definition?.condition) body.condition = fields.condition
  if (fields.projectId) body.project_id = fields.projectId
  if (inChat) {
    body.chat = {
      permission: fields.permission, conversation: fields.conversation, worktree: Boolean(fields.projectId) && fields.worktree,
      ...(!isTeam && fields.model && { model: fields.model }), ...(!isTeam && fields.effort && { effort: fields.effort }),
    }
  }
  if (isTeam && !inChat) {
    body.mode = fields.mode
    const labels = fields.eventLabels.split(',').map((s) => s.trim()).filter(Boolean)
    if (fields.eventTypes.length > 0) {
      body.events = {
        types: fields.eventTypes,
        ...(labels.length ? { labels } : {}),
        cooldown_seconds: Math.max(0, Math.min(86400, Number(fields.eventCooldown) || 0)),
      }
    }
    body.guards = {
      scout: { kind: fields.projectId ? fields.scoutKind : 'none' },
      max_open_prs: Math.max(1, Math.min(20, Number(fields.maxOpenPrs) || 3)),
      quota_reserve_pct: Math.max(0, Math.min(90, Number(fields.quotaReservePct) || 0)),
      backoff_max_failures: Math.max(1, Math.min(20, Number(fields.backoffMaxFailures) || 3)),
      create_draft_pr: fields.createDraftPr === true,
      ...teamWriteGuards(fields.mode, fields.allowedPaths, fields.maxFollowups),
    }
  }
  return body
}

function sameFields(a, b) {
  return JSON.stringify(a) === JSON.stringify(b)
}

export default function RoutineEditor({ definition, initialTask = '', initialAgent, initialTeam = '', initialProject = '', roster = [], models = [], teams = [], projects = [], onSaved, onClose }) {
  const [initial] = useState(() => initialFields(definition, initialAgent, initialTeam, initialProject))
  const [fields, setFields] = useState(() => initialTask && !definition ? { ...initial, task: initialTask } : initial)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const form = useRef(null)
  const saving = useRef(false)
  const newId = useRef('')
  const zoneOptions = useId()
  const { askConfirm, askEl } = useAsk()
  const editing = Boolean(definition)
  const title = editing ? 'Edit routine' : 'New routine'
  const dirty = !sameFields(fields, initial)
  const isTeam = fields.ownerKind === 'team'
  const inChat = fields.runsIn === 'chat'
  const engineAgents = useEngineAgents(inChat).agents
  const agents = roster.filter((agent) => agent?.id).sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id))
  const teamItems = (teams || []).filter((s) => s?.meta?.id).sort((a, b) => (a.meta.name || a.meta.id).localeCompare(b.meta.name || b.meta.id))
  const projectItems = (projects || []).filter((p) => p?.project_id).sort((a, b) => (a.name || a.project_id).localeCompare(b.name || b.project_id))
  const selectedAgent = agents.find((agent) => agent.id === fields.agent)
  const selectedTeam = teamItems.find((s) => s.meta.id === fields.team)
  const hasOwner = isTeam ? Boolean(fields.team) : Boolean(fields.agent)
  const needsProject = isTeam && !inChat && (fields.mode === 'maintain' || fields.mode === 'build')
  const missing = needsProject && !fields.projectId ? 'Choose a project'
    : !hasOwner ? (isTeam ? 'Choose an agent team' : 'Choose an agent')
      : fields.schedule === 'days' && !fields.days.length ? 'Choose a day' : undefined
  const eventTriggers = isTeam && !inChat && fields.eventTypes.length > 0
  const webhook = fields.schedule === 'webhook' && !eventTriggers
  const problemWithDecision = conditionProblem(fields.condition, fields.schedule, eventTriggers)
  const canSubmit = !missing && !problemWithDecision
  // 특화 에이전트와 팀은 제 상한 안에서 제 모델과 강도로만 돈다 - 고를 것이 없는 칸은 세우지 않는다
  const special = isTeam || selectedAgent?.agent_class === 'custom'
  const inChatRow = isTeam ? engineTeamRowOf(engineAgents, fields.team) : engineRowOf(engineAgents, fields.agent)
  const permissions = chatPermissions(inChatRow?.runtimeModeCeiling)
  const permission = permissions.includes(fields.permission) ? fields.permission : 'ask'
  const { entry, choices } = modelChoicesFor(models, special ? null : selectedAgent)
  const modelOptions = fields.model && !choices.includes(fields.model) ? [fields.model, ...choices] : choices
  const effortsOf = (model) => allowedEfforts(entry, resolvedDefault(entry, selectedAgent, { mode: 'inherit', submodel: model }).submodel, 'inherit')
  const efforts = entry ? effortsOf(fields.model) : []
  const effortOptions = fields.effort && !efforts.includes(fields.effort) ? [fields.effort, ...efforts] : efforts
  const change = (key, value) => setFields((previous) => ({ ...previous, [key]: value }))
  const pickModel = (model) => setFields((previous) => ({ ...previous, model, effort: effortsOf(model).includes(previous.effort) ? previous.effort : '' }))
  // 팀은 한 칸에서 고른다: 팀 실행기의 셋이거나 Chat 이다. 프로젝트의 사건으로 도는 일정은 팀 실행기의 것이다
  const pickMode = (mode) => setFields((previous) => (mode === 'chat'
    ? { ...previous, runsIn: 'chat', schedule: previous.schedule === 'on_event' ? 'daily' : previous.schedule }
    : { ...previous, runsIn: 'report', mode }))
  const toggle = (key, item) => setFields((previous) => ({
    ...previous,
    [key]: previous[key].includes(item) ? previous[key].filter((one) => one !== item) : [...previous[key], item].sort(),
  }))

  async function save() {
    if (saving.current || !canSubmit || !form.current?.reportValidity()) return false
    saving.current = true
    setBusy(true)
    setProblem(null)
    try {
      if (!editing && !newId.current) {
        const slug = fields.name.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 43)
        const suffix = crypto.getRandomValues(new Uint32Array(1))[0].toString(16).padStart(8, '0')
        newId.current = `routine-${slug ? slug + '-' : ''}${suffix}`
      }
      const body = documentOf({ ...fields, permission }, definition, initial, newId.current)
      const saved = await (editing ? api.updateRoutine(definition.id, body) : api.createRoutine(body))
      onSaved(saved)
      return true
    } catch (error) {
      setProblem(errorText(error, { doing: editing ? 'save this routine' : 'create this routine' }))
      return false
    } finally {
      saving.current = false
      setBusy(false)
    }
  }

  const close = async () => {
    if (!saving.current && (!dirty || await askConfirm('Discard unsaved changes?', { danger: true, confirmLabel: 'Discard' }))) onClose()
  }
  useDirtyGuard({ label: `Routines · ${title}`, dirty, save: canSubmit ? save : undefined, discard: onClose })

  return <><Modal label={title} onClose={close} size="md" padded className="max-h-[90vh] overflow-auto">
    <ModalHeader title={title} onClose={busy ? undefined : close} />
    <form ref={form} onSubmit={(event) => { event.preventDefault(); save() }} className="space-y-3">
      <fieldset disabled={busy} className="space-y-3">
        {!editing && <div className="seg-tabs flex items-center w-fit" role="radiogroup" aria-label="Target type">
          <button type="button" role="radio" aria-checked={!isTeam} data-testid="routine-owner-kind-agent"
            className={`seg-tab px-3 py-1 text-xs transition-colors ${!isTeam ? 'bg-panel text-head font-medium' : 'text-mut hover:text-ink'}`}
            onClick={() => setFields((prev) => ({ ...prev, ownerKind: 'agent', schedule: prev.schedule === 'on_event' ? 'daily' : prev.schedule }))}>
            Agent
          </button>
          <button type="button" role="radio" aria-checked={isTeam} data-testid="routine-owner-kind-team"
            className={`seg-tab px-3 py-1 text-xs transition-colors ${isTeam ? 'bg-panel text-head font-medium' : 'text-mut hover:text-ink'}`}
            onClick={() => change('ownerKind', 'team')}>
            Agent team
          </button>
        </div>}
        <label className="block text-sm text-ink">
          Name
          <input className="input mt-1 block w-full" value={fields.name} maxLength={120} required
            onChange={(e) => change('name', e.target.value)} />
        </label>
        <label className="block text-sm text-ink">
          Short description
          <input className="input mt-1 block w-full" value={fields.description} maxLength={DESCRIPTION_MAX} required
            onChange={(e) => change('description', e.target.value)} placeholder="What someone should know at a glance" />
        </label>
        {isTeam ? <div className="space-y-1">
          <div className="text-sm text-ink">Agent team</div>
          <AgentsHeaderMenu testId="routine-team-menu" variant="secondary" align="left" menuLabel="Agent teams"
            label={selectedTeam?.meta?.name || fields.team || (teamItems.length ? 'Choose an agent team' : 'No saved agent teams')}
            items={teamItems.map((sq) => ({ id: sq.meta.id, label: sq.meta.name || sq.meta.id, checked: fields.team === sq.meta.id,
              leading: <SavedTeamIcon teamId={sq.meta.id} size={20} />, onSelect: () => change('team', sq.meta.id) }))} />
        </div> : <div className="space-y-1">
          <div className="text-sm text-ink">Agent</div>
          <AgentsHeaderMenu testId="routine-agent-menu" variant="secondary" align="left" menuLabel="Agents"
            label={selectedAgent?.name || fields.agent || (agents.length ? 'Choose an agent' : 'No registered agents')}
            items={agents.map((agent) => ({ id: agent.id, label: agent.name || agent.id, checked: fields.agent === agent.id,
              leading: <AgentAvatar agent={agent} size={20} />, trailing: <HarnessMark agent={agent} />,
              // 모델은 에이전트의 목록에서 고른다 - 다른 에이전트의 이름을 싣지 않는다
              onSelect: () => { if (agent.id !== fields.agent) setFields((previous) => ({ ...previous, agent: agent.id, model: '', effort: '' })) } }))} />
        </div>}
        <div className="grid gap-3 sm:grid-cols-2">
          {isTeam ? <label className="block text-sm text-ink">
            Mode
            <select className="input mt-1 block w-full" data-testid="routine-mode" value={inChat ? 'chat' : fields.mode}
              onChange={(e) => pickMode(e.target.value)}>
              {Object.entries(TEAM_MODES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              <option value="chat">Chat</option>
            </select>
          </label> : <label className="block text-sm text-ink">
            Mode
            <select className="input mt-1 block w-full" data-testid="routine-runs-in" value={fields.runsIn}
              onChange={(e) => change('runsIn', e.target.value)}>
              <option value="report">Report (read-only)</option>
              <option value="chat">Chat</option>
            </select>
          </label>}
          <label className="block text-sm text-ink">
            Project {needsProject ? '' : '(optional)'}
            <select className="input mt-1 block w-full" data-testid="routine-project" value={fields.projectId} required={needsProject}
              onChange={(e) => change('projectId', e.target.value)}>
              <option value="">{needsProject ? 'Choose a project' : 'None'}</option>
              {projectItems.map((project) => <option key={project.project_id} value={project.project_id}>
                {isTeam && !inChat ? `${project.name} (${project.autonomy?.stage || 'N1'})` : project.name}
              </option>)}
            </select>
          </label>
          {inChat && <label className="block text-sm text-ink">
            Permission
            <select className="input mt-1 block w-full" data-testid="routine-permission" value={permission}
              onChange={(e) => change('permission', e.target.value)}>
              {permissions.map((value) => <option key={value} value={value}>{CHAT_PERMISSIONS[value]}</option>)}
            </select>
          </label>}
          {inChat && <label className="block text-sm text-ink">
            Thread
            <select className="input mt-1 block w-full" data-testid="routine-thread" value={fields.conversation}
              onChange={(e) => change('conversation', e.target.value)}>
              {Object.entries(CHAT_THREADS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>}
        </div>
        {inChat && fields.projectId && <label className="flex items-center gap-2 text-sm text-ink">
          <input type="checkbox" checked={fields.worktree} onChange={(e) => change('worktree', e.target.checked)} /> Work in a new worktree
        </label>}
        <label className="block text-sm text-ink">
          Task instructions
          <textarea className="input mt-1 block w-full resize-y min-h-24" rows={4} value={fields.task} maxLength={TASK_LIMIT} required
            onChange={(e) => change('task', e.target.value)}
            placeholder={fields.schedule === 'webhook' ? 'Triage the issue {{body.issue.title}}'
              : `What should the ${isTeam ? 'team' : 'agent'} do on each run?`} />
        </label>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-sm text-ink">
            Schedule
            <select className="input mt-1 block w-full" value={fields.schedule} onChange={(e) => change('schedule', e.target.value)}>
              <option value="daily">Every day</option>
              <option value="weekdays">Weekdays</option>
              <option value="days">Chosen days</option>
              <option value="interval">Interval</option>
              <option value="once">One time</option>
              <option value="cron">Custom cron</option>
              <option value="webhook">On a webhook</option>
              {isTeam && !inChat && <option value="on_event">On events only</option>}
            </select>
          </label>
          {fields.schedule === 'interval' ? <label className="block text-sm text-ink">
            Minutes between runs
            <input type="number" min={1} max={EVERY_MAX} className="input mt-1 block w-full" value={fields.everyMinutes} required
              onChange={(e) => change('everyMinutes', e.target.value === '' ? '' : Number(e.target.value))} />
          </label> : fields.schedule === 'webhook' ? <label className="block text-sm text-ink">
            Runs per day
            <input type="number" min={1} max={1440} className="input mt-1 block w-full" value={fields.dailyRuns} required
              onChange={(e) => change('dailyRuns', e.target.value === '' ? '' : Number(e.target.value))} />
          </label> : <label className="block text-sm text-ink">
            Time zone
            <input className="input mt-1 block w-full" list={zoneOptions} value={fields.timezone} required
              onChange={(e) => change('timezone', e.target.value)} />
            <datalist id={zoneOptions}>{ZONES.map((zone) => <option key={zone} value={zone} />)}</datalist>
          </label>}
        </div>
        {fields.schedule === 'days' && <div className="space-y-1">
          <div className="text-sm text-ink">Days</div>
          <div className="seg-tabs flex w-fit max-w-full flex-wrap" role="group" aria-label="Days" data-testid="routine-days">
            {WEEK.map(([label, day]) => <button key={day} type="button" aria-pressed={fields.days.includes(day)}
              className={`seg-tab px-2.5 py-1 text-xs transition-colors ${fields.days.includes(day) ? 'bg-panel text-head font-medium' : 'text-mut hover:text-ink'}`}
              onClick={() => toggle('days', day)}>{label}</button>)}
          </div>
        </div>}
        {(webhook || fields.condition) && <RoutineDecision definition={definition} condition={fields.condition} webhook={webhook}
          problem={problemWithDecision} onChange={condition => change('condition', condition)} />}
        {fields.schedule === 'webhook' && <RoutineWebhookFields value={fields.hook} saved={definition?.trigger} onChange={(hook) => change('hook', hook)} />}
        {['on_event', 'interval', 'webhook'].includes(fields.schedule) ? null : fields.schedule === 'cron' ? <label className="block text-sm text-ink">
          Cron expression
          <input className="input mt-1 block w-full font-mono" value={fields.cron} placeholder="0 9 * * 1-5" required
            onChange={(e) => change('cron', e.target.value)} />
        </label> : fields.schedule === 'once' ? <label className="block text-sm text-ink">
          Run date and time
          <input type="datetime-local" className="input mt-1 block w-full" value={fields.dateTime} required
            onChange={(e) => change('dateTime', e.target.value)} />
        </label> : <label className="block text-sm text-ink">
          Run time
          <input type="time" className="input mt-1 block w-full" value={fields.time} required onChange={(e) => change('time', e.target.value)} />
        </label>}
        <details className="text-sm text-mut">
          <summary className="cursor-pointer">Run options</summary>
          <div className="mt-2 space-y-2">
            {inChat ? (modelOptions.length > 0 || effortOptions.length > 0) && <div className="grid gap-3 sm:grid-cols-2">
              {modelOptions.length > 0 && <label className="block text-sm text-ink">
                Model
                <select className="input mt-1 block w-full" data-testid="routine-model" value={fields.model} onChange={(e) => pickModel(e.target.value)}>
                  <option value="">Default</option>
                  {modelOptions.map((model) => <option key={model} value={model}>{submodelLabel(entry, model)}</option>)}
                </select>
              </label>}
              {effortOptions.length > 0 && <label className="block text-sm text-ink">
                Effort
                <select className="input mt-1 block w-full" data-testid="routine-effort" value={fields.effort} onChange={(e) => change('effort', e.target.value)}>
                  <option value="">Default</option>
                  {effortOptions.map((effort) => <option key={effort} value={effort}>{effortName(effort)}</option>)}
                </select>
              </label>}
            </div> : <label className="flex items-center gap-2">
              <input type="checkbox" checked={fields.network} onChange={(e) => change('network', e.target.checked)} /> Allow web access
            </label>}
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-sm text-ink">
                Time limit
                <select className="input mt-1 block w-full" data-testid="routine-time-limit" value={fields.timeLimit}
                  onChange={(e) => change('timeLimit', Number(e.target.value))}>
                  {[...new Set([...TIME_LIMITS, fields.timeLimit])].sort((a, b) => a - b).map((seconds) => <option key={seconds} value={seconds}>
                    {timeLimitText(seconds)}
                  </option>)}
                </select>
              </label>
              <label className="block text-sm text-ink">
                Report
                <select className="input mt-1 block w-full" value={fields.report} onChange={(e) => change('report', e.target.value)}>
                  <option value="changed">When the result changes</option>
                  <option value="every_run">After every run</option>
                  <option value="never">Never</option>
                </select>
              </label>
            </div>
          </div>
        </details>
        {isTeam && !inChat && <details className="text-sm text-mut" data-testid="routine-team-guardrails">
          <summary className="cursor-pointer">Event triggers and 24/7 guardrails</summary>
          <div className="mt-2 space-y-3">
            <div className="space-y-1.5">
              <div className="text-xs font-medium text-ink">Event triggers</div>
              <div className="flex flex-wrap gap-3">
                {EVENT_CHOICES.map((ev) => <label key={ev.id} className="flex items-center gap-1.5 text-ink">
                  <input type="checkbox" checked={fields.eventTypes.includes(ev.id)} onChange={() => toggle('eventTypes', ev.id)} />
                  {ev.label}
                </label>)}
              </div>
            </div>
            {fields.eventTypes.includes('issue_labeled') && <label className="block text-sm text-ink">
              Issue labels (comma-separated)
              <input className="input mt-1 block w-full" value={fields.eventLabels} placeholder="bug, autonomous"
                onChange={(e) => change('eventLabels', e.target.value)} />
            </label>}
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-sm text-ink">
                Scout pre-check
                <select className="input mt-1 block w-full" value={fields.scoutKind} disabled={!fields.projectId}
                  onChange={(e) => change('scoutKind', e.target.value)}>
                  <option value="none">Always run</option>
                  <option value="git_changed">Skip if the default branch is unchanged</option>
                </select>
              </label>
              <label className="block text-sm text-ink">
                Max open autonomous PRs
                <input type="number" min={1} max={20} className="input mt-1 block w-full" value={fields.maxOpenPrs}
                  onChange={(e) => change('maxOpenPrs', Number(e.target.value))} />
              </label>
              <label className="block text-sm text-ink">
                Quota reserve (%)
                <input type="number" min={0} max={90} className="input mt-1 block w-full" value={fields.quotaReservePct}
                  onChange={(e) => change('quotaReservePct', Number(e.target.value))} />
              </label>
              <label className="block text-sm text-ink">
                Pause after consecutive failures
                <input type="number" min={1} max={20} className="input mt-1 block w-full" value={fields.backoffMaxFailures}
                  onChange={(e) => change('backoffMaxFailures', Number(e.target.value))} />
              </label>
              {needsProject && <label className="block text-sm text-ink">
                PR follow-ups
                <input type="number" min={0} max={5} className="input mt-1 block w-full" data-testid="routine-max-followups"
                  value={fields.maxFollowups}
                  onChange={(e) => change('maxFollowups', e.target.value === '' ? '' : Number(e.target.value))} />
              </label>}
            </div>
            {needsProject && <label className="block text-sm text-ink">
              Allowed paths
              <textarea className="input mt-1 block w-full resize-y font-mono" rows={3} data-testid="routine-allowed-paths"
                value={fields.allowedPaths} placeholder={'docs/**\ntests/**/test_*.py'}
                onChange={(e) => change('allowedPaths', e.target.value)} />
              <span className="mt-1 block text-xs text-dim">One per line, blank allows any path</span>
            </label>}
            {needsProject && <label className="flex items-center gap-2 text-ink">
              <input type="checkbox" checked={fields.createDraftPr} onChange={(e) => change('createDraftPr', e.target.checked)} />
              Open a Draft PR when changes pass hard-stop checks
            </label>}
          </div>
        </details>}
      </fieldset>
      {problem && <ErrorLine text={problem.line} raw={problem.detail} />}
      <ModalActions>
        <button type="button" className="btn-secondary" disabled={busy} onClick={close}>Cancel</button>
        <button type="submit" className="btn-primary btn-lg" disabled={busy || !canSubmit} title={missing || problemWithDecision || undefined}>
          {busy ? 'Saving…' : 'Save'}
        </button>
      </ModalActions>
    </form>
  </Modal>{askEl}</>
}
