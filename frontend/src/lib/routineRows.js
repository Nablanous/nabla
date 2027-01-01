// Routines 한 목록(WP24)의 판정과 글. 화면(tabs/Automations · components/automations/RoutineList · components/team/TeamDetail)은
// 대상 · 조작 가능 여부 · 상태 · 시각 서식을 전부 여기서 받는다 - 눈으로는 안 보이는 경계라 `tests/surface/test_traycer_extras_logic.py` 가 node 로 부른다.
// import 가 없는 순수 모듈이고 함수는 던지지 않는다 - 이상한 입력(null · 숫자 · 빈 객체)에도 같은 꼴을 낸다.
// 입력 행은 인벤토리(`GET /api/automations`)의 한 줄이다 - 모양의 정본은 `backend/automation_sources.py` 의 `row()` 다.
//
// 화면 글에 `workflow` 낱말은 없다(한 개념, 한 목록). 기록의 옛 종류 `kind: 'workflow'` 는 `targetOf` 와 `requestedTarget` 안에서
// 대상의 종류(team)로만 읽는다 - 옛 파일은 고쳐 쓰지 않는다. 화면 글 시험이 이 모듈이 내는 글에 그 낱말이 없음을 잰다.

/** 쓰기 라우트(`/api/automations/routines/{id}/…`)가 받는 Routine id 의 꼴 - `backend/automations/store.py` 의 `ID` 와 같다. */
export const ROUTINE_ID = /^[a-z][a-z0-9_-]{0,63}$/

/** 일정을 쥔 곳(인벤토리 행의 `source`)의 이름. Owner 거름과 `Sources` 접기가 쓴다. */
export const SOURCE_NAMES = { nabla: 'Nabla', hermes: 'Hermes', hermes_gateway: 'Hermes gateway',
  windows_task_scheduler: 'Windows Task Scheduler', startup: 'Startup folder', personal: 'Bot',
  wsl: 'WSL', wsl_crontab: 'WSL crontab', wsl_systemd_timer: 'WSL timers', wsl_systemd_service: 'WSL services',
  owner_rules: 'Owner rules', owner_attribution: 'Registered agents', model_declarations: 'Agent commands' }

const obj = (v) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {})
const arr = (v) => (Array.isArray(v) ? v : [])
const str = (v) => (typeof v === 'string' ? v : '')
const words = (v) => str(v).trim()
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k)
// 날 열거 값(`aborted_budget`)은 그대로 그리지 않는다 - 밑줄을 띄어쓰기로, 첫 글자만 대문자로
const humanize = (v) => {
  const s = words(v).replace(/[_\s]+/g, ' ').toLowerCase()
  return s.charAt(0).toUpperCase() + s.slice(1)
}
const sourceName = (source) => (own(SOURCE_NAMES, source) ? SOURCE_NAMES[source] : humanize(source))
const byLabel = (a, b) => a.label.localeCompare(b.label, 'en', { sensitivity: 'base' }) || (a.value < b.value ? -1 : a.value > b.value ? 1 : 0)

/* ── 대상(Target) ─────────────────────────────────────────────── */

/** 이 줄이 일하는 대상 - `{ kind: 'agent'|'team'|'builtin'|'system'|'unassigned', id, name, inferred }`.
 *  코드 이름 그대로 읽는다(`owner`) - 이름은 화면에서 Target 이다. 에이전트 이름은 로스터, 팀 이름은 저장한 팀(`meta.name`)이 먼저다.
 *  옛 `kind: 'workflow'` 줄은 owner 가 에이전트로 적혀 있지 않으면 팀 대상으로 읽는다. */
export function targetOf(row, ctx = {}) {
  const r = obj(row)
  const owner = obj(r.owner)
  const { roster, teams } = obj(ctx)
  const id = str(owner.id) || null
  if (owner.kind === 'builtin') return { kind: 'builtin', id, name: 'Built-in', inferred: false }
  if (owner.kind === 'system') return { kind: 'system', id, name: words(owner.name) || 'Nabla', inferred: false }
  if (!id) return { kind: 'unassigned', id: null, name: 'Unassigned', inferred: false }
  const inferred = owner.confidence === 'inferred'
  if (owner.kind === 'team' || (owner.kind !== 'agent' && r.kind === 'workflow')) {
    const team = arr(teams).find((t) => obj(obj(t).meta).id === id)
    return { kind: 'team', id, name: words(obj(obj(team).meta).name) || words(owner.name) || id, inferred }
  }
  const agent = arr(roster).find((a) => obj(a).id === id)
  return { kind: 'agent', id, name: words(obj(agent).name) || words(owner.name) || id, inferred }
}

/** 서버가 적은 부른 에이전트(`by`)의 로스터 id. 기본 계정은 `basic:<엔진의 이름>`, 둘째 계정은 `basic:hub-<로스터 id>` 로 온다. 누구인지 적지 못한 것은 빈 글이다. */
export function callerId(by) {
  const said = words(by)
  if (!said.startsWith('basic:')) return said
  const instance = said.slice('basic:'.length)
  if (instance === 'unknown') return ''
  return instance === 'claudeAgent' ? 'claude' : instance.replace(/^hub-/, '')
}

/** 마지막으로 끈 에이전트는 지금 일하는 담당과 다를 수 있다. 이름은 서버가 함께 보내고, 이름을 보내지 않는 앞 판의 컴퓨터와 지워진 에이전트만 id 로 푼다. */
export function turnedOffBy(row, ctx) {
  const off = obj(obj(row).definition?.turned_off)
  if (obj(row).enabled || !words(off.by)) return null
  const id = callerId(off.by)
  const by = words(off.name) || (id ? targetOf({ owner: { kind: 'agent', id, name: humanize(id) } }, ctx).name : 'an agent')
  return { by, reason: str(off.reason), ...(off.changed === true && { changed: true }) }
}

/** 줄의 이름. 서버가 가린 Hermes 잡 이름(`job-<id>`, 프롬프트 조각일 수 있어 내지 않는다)은 id 대신 `Unnamed job` 이고,
 *  시작 폴더의 꼬리표(`startup-<해시>`)는 띄우는 파일 이름이다 - 서버가 경로째 가렸으면(`<path>`) `Startup item` 이다. */
export function routineTitle(row) {
  const r = obj(row)
  const name = words(r.name)
  const ref = str(r.source_ref)
  if (r.source === 'hermes' && name === `job-${ref.slice(ref.indexOf(':') + 1)}`) return 'Unnamed job'
  if (r.source === 'windows_task_scheduler') return name.split(/[\\/]/).filter(Boolean).pop() || 'Scheduled task'
  if (r.source === 'nabla' && name === ref && /^hermes-[0-9a-f]{24}$/.test(name)) return 'Unnamed routine'
  if (r.source === 'startup' && /^startup-[0-9a-f]+$/.test(name)) {
    const file = words(obj(r.details).target).split(/[\\/]/).pop()
    return file && !file.startsWith('<') ? file : 'Startup item'
  }
  return name || '—'
}

/* ── 줄 상세의 Where it runs: 일정을 쥔 곳 ─────────────────────── */

/** 일정을 쥔 곳 - `{ source, label }`. distro 나 profile 이 비면 그 조각만 빠지고 띄어쓰기가 겹치지 않는다. */
export function keeperOf(row) {
  const r = obj(row)
  const source = str(r.source)
  const details = obj(r.details)
  const rawProfile = words(details.profile)
  const profile = /^profile-[0-9a-f]{6,}$/i.test(rawProfile) ? '' : rawProfile
  const wsl = (kind) => ['WSL', words(details.distro), `(${kind})`].filter(Boolean).join(' ')
  const named = {
    nabla: 'Nabla', hermes: profile ? `Hermes (${profile})` : 'Hermes', hermes_gateway: 'Hermes gateway',
    windows_task_scheduler: 'Windows Task Scheduler', startup: 'Startup folder', personal: 'Bot',
    wsl_crontab: wsl('crontab'), wsl_systemd_timer: wsl('systemd timer'), wsl_systemd_service: wsl('service'),
  }
  return { source, label: own(named, source) ? named[source] : source ? sourceName(source) : 'Unknown' }
}

/* ── On / Off · Run now ───────────────────────────────────────── */

/** On / Off 와 Run now 를 누를 수 있는 줄인가 - `{ toggle, run, routineId, reason }`. 누를 수 없으면 까닭이 `reason` 이다.
 *  지금 쓰기 라우트가 아는 것은 Nabla 의 에이전트 Routine 뿐이다(`routineId` = `source_ref`). 팀 대상은 스케줄러가 아직 돌리지 않는다.
 *  `source_ref` 가 Routine id 꼴이 아니면(가려진 값) 조작을 내지 않는다. */
export function controlsOf(row, ctx) {
  const r = obj(row)
  const target = targetOf(r, ctx)
  const none = (reason) => ({ toggle: false, run: false, routineId: null, reason })
  if (target.kind === 'builtin') return none('Set in project settings')
  if (r.source === 'personal') return none('Runs on its own service')
  if (r.source === 'nabla' && !r.system) {
    const ref = str(r.source_ref)
    const runner = r.definition?.runner || runnerOf(r)
    if (target.kind === 'team') {
      if (runner === 'team' && ROUTINE_ID.test(ref)) return { toggle: true, run: true, routineId: ref, reason: '' }
      return none('Not available yet')
    }
    if (target.kind === 'agent' && ROUTINE_ID.test(ref)) return { toggle: true, run: true, routineId: ref, reason: '' }
    return none('Read-only')
  }
  return none(words(r.read_only_reason) || 'Read-only source')
}

/** 그 Routine 을 누가 짓는가 - 인벤토리 줄의 `details.runner`. 칸이 없으면(옛 정의 · 칸을 싣지 않는 서버) Hermes 가져오기다(옛 정의는 다시 쓰지 않는다). */
export const runnerOf = (row) => words(obj(obj(row).details).runner) || 'hermes_import'

/** 도는 run 이 끝날 때까지 고치거나 지울 수 없는가. Chat 의 회차(`activeChat`)는 막지 않는다 - 사람의 답을 며칠 기다릴 수 있고, 고쳐도 그 회차는 그대로 돈다(D823). */
export const locked = (row) => Boolean(obj(row).activeRun && !obj(row).activeChat)

/** 메뉴는 등록된 에이전트의 예약에만 선다. 켜진 예약은 끈 다음 지우고, Hermes 원본 cron 을 멈춘 경우 먼저 원본을 재개한다. */
export function menuOf(row, ctx) {
  const { routineId } = controlsOf(row, ctx)
  if (!routineId) return null
  const r = obj(row)
  const paused = r.definition?.source?.paused_by_nabla ?? r.details?.paused_by_nabla
  const removeWhy = locked(r) ? "It's running now. Delete it after this run."
    : paused === true ? 'Resume the original cron in Hermes Import first' : ''
  const runner = r.definition?.runner || runnerOf(r)
  return { routineId, edit: runner === 'agent' || runner === 'team', removeWhy }
}

const STATUS_WORDS = { running: 'Running', active: 'Running', stale: 'Stale', stopped: 'Stopped', inactive: 'Stopped', dead: 'Stopped', failed: 'Failed' }

/** On / Off 열의 글 - `{ on, label }`. `enabled` 를 모르는 줄(서비스 · 바깥 작업)은 `status` 를 사람 말로 읽는다. */
export function stateOf(row) {
  const r = obj(row)
  if (r.enabled === true) return { on: true, label: 'On' }
  if (r.enabled === false) return { on: false, label: 'Off' }
  const status = words(r.status).toLowerCase()
  return { on: null, label: own(STATUS_WORDS, status) ? STATUS_WORDS[status] : '—' }
}

/* ── 열 글 ────────────────────────────────────────────────────── */

const RESULT_WORDS = { ok: 'Done', completed: 'Done', success: 'Done', error: 'Failed', failed: 'Failed', parse_error: 'Failed',
  launch_failed: 'Failed', verification_failed: 'Verification failed', hard_stop_blocked: 'Blocked by hard stop',
  skipped: 'Skipped', missed: 'Missed', running: 'Running', received: 'Received', never: 'Never run' }

/** Last result 열 - `{ label, at, runId }`. 비었거나 `unknown` 이면 `—`, 낯선 값은 사람 말로 다듬어 보인다. */
export function resultOf(row) {
  const last = obj(obj(row).last_result)
  const status = words(last.status).toLowerCase()
  const label = !status || status === 'unknown' ? '—' : own(RESULT_WORDS, status) ? RESULT_WORDS[status] : humanize(status)
  return { label, at: str(last.at) || null, runId: str(last.run_id) || null }
}

/** Trigger 열 - 일정 글(없으면 `Unknown`)과 시간대. */
export function triggerOf(row) {
  const r = obj(row)
  const details = obj(r.details)
  const label = words(r.schedule) || words(details.schedule_display) || words(details.schedule_raw) || 'Unknown'
  return { label, timezone: words(details.timezone) || null }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const clocks = new Map()    // 시간대 이름 → Intl.DateTimeFormat (만드는 비용이 크다)

// 그 시간대의 달력 날짜와 24시간 시각. 날짜 비교와 서식이 같은 부품을 쓴다.
function partsIn(ms, timeZone) {
  const key = str(timeZone)
  let fmt = clocks.get(key)
  if (!fmt) {
    const base = { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }
    try { fmt = new Intl.DateTimeFormat('en-US', key ? { ...base, timeZone: key } : base) }
    catch { fmt = new Intl.DateTimeFormat('en-US', base) }      // 모르는 시간대 이름은 브라우저 시간대로 읽는다
    clocks.set(key, fmt)
  }
  const p = {}
  for (const part of fmt.formatToParts(new Date(ms))) p[part.type] = part.value
  const two = (n) => String(n).padStart(2, '0')
  return { year: Number(p.year), month: Number(p.month), day: Number(p.day), clock: `${two(Number(p.hour) % 24)}:${two(Number(p.minute))}` }
}

/** 시각 하나를 사람 말로 - 같은 날 `Today 14:02` · `Tomorrow 06:00` · `Yesterday 06:00`, 같은 해 `Oct 21 06:00`, 다른 해 `Oct 21, 2025`.
 *  날짜는 `timeZone`(없으면 브라우저 시간대)의 달력으로 견준다. 못 읽으면 ''. */
export function whenLabel(iso, opts) {
  try {
    const { now, timeZone } = obj(opts)
    const at = typeof iso === 'string' ? Date.parse(iso) : NaN
    if (!Number.isFinite(at)) return ''
    const today = partsIn(Number.isFinite(now) ? now : Date.now(), timeZone)
    const when = partsIn(at, timeZone)
    const days = Math.round((Date.UTC(when.year, when.month - 1, when.day) - Date.UTC(today.year, today.month - 1, today.day)) / 86400000)
    if (days === 0) return `Today ${when.clock}`
    if (days === 1) return `Tomorrow ${when.clock}`
    if (days === -1) return `Yesterday ${when.clock}`
    const date = `${MONTHS[when.month - 1]} ${when.day}`
    return when.year === today.year ? `${date} ${when.clock}` : `${date}, ${when.year}`
  } catch { return '' }
}

/** 줄 상세의 Next run - 서비스(늘 켜진 것) · 꺼진 줄(멈춘 잡의 `next_run` 은 멈추기 전 값이다) · 못 읽는 값은 `—`. */
export function nextRunOf(row, opts) {
  const r = obj(row)
  return r.kind === 'service' || r.enabled === false ? '—' : whenLabel(r.next_run, opts) || '—'
}

/** 지금 쉬고 있는 줄인가(D907) → `{ until, reason }` 또는 null. 꺼진 줄과 때가 지난 `rest` 는 쉬는 것이 아니다. */
export function restingOf(row, opts) {
  const r = obj(row)
  if (r.enabled !== true) return null
  const rest = obj(r.rest)
  const until = words(rest.until)
  const at = until ? Date.parse(until) : NaN
  if (!Number.isFinite(at)) return null
  const now = Number.isFinite(obj(opts).now) ? opts.now : Date.now()
  if (at <= now) return null
  return { until, reason: words(rest.reason) }
}

/* ── Run now 의 답 ────────────────────────────────────────────── */

// 스케줄러가 쏘지 않은 까닭(`backend/automations/scheduler.py` 의 `fire` 가 내는 `reason`)
const SKIPPED_WORDS = { overlap: 'Already running', daily_cap: 'Daily run limit reached', agent_missing: 'Its agent is missing',
  agent_disabled: 'Its agent is turned off', busy: 'This computer is too busy', project_busy: 'Another run is using its project', unsupported: 'Needs a newer version of Nabla',
  binding_mismatch: "Its saved setup doesn't match", agent_unavailable: "Its agent can't run unattended", model_ended: 'Its model has ended',
  read_only_unenforced: "Its agent can't be held to read-only", plan_interactive_only: "Its agent's plan is for interactive use only",
  write_isolation_unenforced: "Its team can't enforce worktree write isolation",
  team_missing: 'Its agent team is missing', team_unavailable: "Its agent team can't run unattended",
  project_missing: 'Its project is missing', project_paused: 'Its project is paused',
  autonomy_insufficient: 'Project autonomy stage is too low',
  backoff_active: 'Paused after recent failures', circuit_breaker: 'Paused after repeated failures',
  usage_limited: 'Waiting for quota reset', quota_reserved: 'Provider quota reserve reached',
  backpressure_pr_cap: 'Open autonomous PR limit reached', no_approved_proposals: 'No approved proposals waiting',
  scout_unchanged: 'No repository changes since last run', worktree_unavailable: 'Could not prepare a worktree',
  event_duplicate: 'Event already handled', event_cooldown: 'Event cooldown active',
  event_unmatched: 'Event no longer matches this routine', changed: 'Routine settings changed',
  unverified_recovery: 'Stopped before worktree verification finished',
  pr_closed: 'Its pull request is already closed', pr_head_moved: 'A person changed its pull request',
  pr_head_changed: 'Its pull request already has a newer commit', pr_not_published: 'Its pull request is not published yet',
  followup_cap: 'Pull request follow-up limit reached', followup_unapproved: 'Its pull request has no approved proposal',
  runtime_exceeded: 'Stopped at its time limit', push_failed: 'Could not push the result',
  usage_limit_reached: 'Its agent reached a usage limit', agent_signed_out: 'Its agent is signed out', provider_unreachable: "Its provider didn't answer",
  // Chat 의 회차(`backend/automations/chat_runs.py`, D823)
  engine_off: "Chat isn't running", agent_checking: "Checking its agent's sign-in", chat_deleted: 'Its thread was deleted',
  not_received: "Chat didn't receive it", not_sent: 'Nabla closed before it started' }

/** 건너뛴 까닭 하나를 사람 말로. 모르는 까닭은 ''(말을 지어내지 않는다). */
export function skipWords(reason) {
  const key = str(reason)
  return own(SKIPPED_WORDS, key) ? SKIPPED_WORDS[key] : ''
}

// 비용 문이 회차의 시작을 막은 까닭(`RunRefused.code` - 스케줄러가 완료 장부와 기록에 적는다, D320)
const REFUSED_WORDS = { needs_cost_approval: 'Waiting for a cost approval in Inbox', cost_bound_unavailable: "Nabla can't cap its cost",
  daily_cap_reached: 'Daily spending limit reached', estimate_grew: 'Its cost estimate grew; approve it again in Inbox' }

/** 시작하지 못한 까닭 하나를 사람 말로. 모르는 까닭은 ''. */
export function refusedWords(reason) {
  const key = str(reason)
  return own(REFUSED_WORDS, key) ? REFUSED_WORDS[key] : ''
}

/** 회차가 그렇게 끝났거나 시작하지 못한 까닭 한 줄(`{ reason, detail }`) - 서버가 문장(`detail`)을 주면 그 문장이다(한 문장이면 끝의 마침표를 뗀다). 모르면 ''. */
export function whyWords(ended) {
  const e = obj(ended)
  const said = words(e.detail)
  return (said.includes('. ') ? said : said.replace(/\.$/, '')) || skipWords(e.reason) || refusedWords(e.reason)
}

/** `POST …/run` 의 답을 작은 글로 - `{ text, tone, runId, threadId }`. 시작했거나 이미 도는 중이면 `mut`, 그 밖에 못 돌린 까닭은 `err`. */
export function runNotice(response, name = '') {
  const res = obj(response)
  if (res.status === 'running' || res.status === 'started') {
    return { text: name ? `Started ${name}` : 'Started', tone: 'mut', runId: str(res.run_id) || null, threadId: str(res.thread_id) || null }
  }
  const text = res.reason === 'decision_denied' ? 'Use Run now on the computer where this routine runs.'
    : res.status === 'waiting' ? 'Waiting for a decision'
      : res.status === 'skipped' ? whyWords(res) || 'Skipped'
        : res.status === 'failed' ? whyWords(res) || "The routine didn't start" : "Couldn't confirm the start"
  return { text, tone: res.status === 'skipped' && res.reason === 'overlap' ? 'mut' : 'err', runId: null, threadId: null }
}

export function routineOutcome(row) {
  const result = resultOf(row)
  if (result.label === 'Done') return { ...result, label: 'Succeeded', tone: 'ok' }
  if (result.label === 'Running') return { ...result, tone: 'live' }
  if (['Skipped', 'Missed'].includes(result.label)) return { ...result, label: 'Skipped', tone: 'warn' }
  if (result.label === 'Stopped') return { ...result, tone: 'idle' }
  if (['Unknown', 'Never run', '—'].includes(result.label)) return { ...result, tone: 'unknown' }
  return { ...result, label: 'Failed', tone: 'err' }
}

/** 기록에서 시작 · 완료를 회차의 번호(run id, Chat 이면 `round`)로 잇는다. 회차가 없던 일정 변경과 알림은 빠진다. */
export function routineRunHistory(events) {
  const runs = new Map()
  const attempts = []
  for (const entry of arr(events)) {
    const event = obj(entry)
    const id = str(event.run_id)
    const key = id || str(event.round)
    const threadId = str(event.thread_id)
    if (event.event === 'automation.fired' && key) {
      runs.set(key, { key, id, threadId, start: event.at, status: 'running' })
    } else if (event.event === 'automation.completed') {
      const run = runs.get(key)
      const result = { key: key || `attempt-${attempts.length}`, id, threadId, start: run?.start || event.at, why: whyWords(event),
        duration: run ? (Date.parse(event.at) - Date.parse(run.start)) / 1000 : null, status: event.result || 'failed' }
      if (key) runs.set(key, result)
      else attempts.push(result)
    } else if (event.event === 'automation.skipped') {
      attempts.push({ key: `attempt-${attempts.length}`, start: event.at, status: 'skipped', why: whyWords(event) })
    }
  }
  return [...runs.values(), ...attempts].sort((a, b) => Date.parse(b.start) - Date.parse(a.start))
}

/* ── 거름 ─────────────────────────────────────────────────────── */

/** Status 거름의 칸. `unknown` 은 `enabled` 를 모르는 줄(서비스 · 바깥 작업)이다. */
export const STATUS_OPTIONS = [{ value: '', label: 'All statuses' }, { value: 'on', label: 'On' }, { value: 'off', label: 'Off' },
  { value: 'unknown', label: 'Unknown' }]

const KIND_OPTIONS = [{ value: 'kind:agent', label: 'Any agent' }, { value: 'kind:team', label: 'Any agent team' },
  { value: 'kind:builtin', label: 'Built-in' }, { value: 'kind:unassigned', label: 'Unassigned' }]

/** Target 거름의 칸 - 종류 넷과 줄에 실제로 있는 에이전트 · 팀(중복 없이, 이름순).
 *  `requested`(`agent:<id>` · `team:<id>` - 다른 화면에서 열었거나 지금 고른 값)가 목록에 없으면 이름(없으면 id)으로 더한다. */
export function targetOptions(rows, ctx, requested = '') {
  const agents = new Map()
  const teams = new Map()
  for (const row of arr(rows)) {
    const t = targetOf(row, ctx)
    if (t.kind === 'agent') agents.set(t.id, t.name)
    else if (t.kind === 'team') teams.set(t.id, t.name)
  }
  const want = /^(agent|team):(.+)$/.exec(str(requested))
  if (want) {
    const [, kind, id] = want
    const pool = kind === 'agent' ? agents : teams
    if (!pool.has(id)) pool.set(id, targetOf({ owner: { id, kind } }, ctx).name)
  }
  const list = (kind, pool) => [...pool].map(([id, label]) => ({ value: `${kind}:${id}`, label })).sort(byLabel)
  return { kinds: KIND_OPTIONS.map((o) => ({ ...o })), agents: list('agent', agents), teams: list('team', teams) }
}

/** Owner 거름의 칸 - 줄에 있는 일정 주인(`source`)을 이름순으로. */
export function ownerOptions(rows) {
  const seen = new Set(arr(rows).map((row) => str(obj(row).source)).filter(Boolean))
  return [...seen].map((value) => ({ value, label: sourceName(value) })).sort(byLabel)
}

/** 거름 넷(Target · Owner · Status · 시스템 작업)을 다 지난 줄인가. 비운 거름은 통과시킨다. */
export function matches(row, filters, ctx) {
  const r = obj(row)
  const { target, owner, status, system } = obj(filters)
  if (!system && r.system) return false
  if (owner && r.source !== owner) return false
  if (status === 'on' && r.enabled !== true) return false
  if (status === 'off' && r.enabled !== false) return false
  if (status === 'unknown' && typeof r.enabled === 'boolean') return false
  if (!target) return true
  const want = /^(kind|agent|team):(.+)$/.exec(str(target))
  if (!want) return false
  const t = targetOf(r, ctx)
  return want[1] === 'kind' ? t.kind === want[2] : t.kind === want[1] && t.id === want[2]
}

/** 다른 화면이 연 요청(`{ id, kind }`)을 Target 거름 값으로. 팀(옛 `workflow` 포함)이 아니면 에이전트다. id 가 없으면 ''. */
export function requestedTarget(request) {
  const r = obj(request)
  const id = str(r.id)
  if (!id) return ''
  return `${r.kind === 'team' || r.kind === 'workflow' ? 'team' : 'agent'}:${id}`
}
