// Routines 목록과 Hermes 가져오기 화면의 글을 정하는 순수 판정(ui-overhaul UI8 · S63 · S64).
//   · 목록 줄 - `routineWhen`(일정 한 줄) · `routineBlurb`(작업 설명 한 줄). 줄에는 이 둘과 담당 얼굴, 스위치 하나만 서고 나머지는 상세에 있다
//   · 목록 줄 상세 -`routineFacts`(사실 표 넷) · `routineTechnical`(접힌 Technical details 의 줄: 원 참조 · 남은 원문 칸)
//   · Sources 접기 - `sourcesHeading` · `sourceSummary`(원문 status 열거 값을 사람 말로)
//   · Hermes 가져오기 - 단계 · 프로필 줄 · 일정 말 · 사건 한 줄 · 작업의 Technical details
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_routines_copy_logic.py). 서버 값은 고치지 않는다: 사람 말로 바꾸거나
// 접힌 Technical details 에 그대로 남긴다(지우지 않는다 - 감사 · 디버그에 필요하다).
// 시각은 목록의 열이 쓰는 `whenLabel` 하나다 - 같은 줄의 열과 상세가 같은 시각을 같은 글로 말해야 하고, 시간대와 `Tomorrow` 도 거기 있다.
// 일정의 말은 `cronText.js` 하나다 - Trigger 열 · 줄 상세 · Del 의 카드가 같은 식을 같은 말로 읽는다.
import { cronText, intervalText, onceText, scheduleText } from './cronText.js'
import { plainErrorLine } from './plainText.js'
import { ROUTINE_ID, SOURCE_NAMES, keeperOf, nextRunOf, refusedWords, resultOf, routineTitle, skipWords, triggerOf, whenLabel, whyWords } from './routineRows.js'

const obj = (v) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {})
const arr = (v) => (Array.isArray(v) ? v : [])
const str = (v) => (typeof v === 'string' ? v : '')
const words = (v) => str(v).trim()
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k)
const pad = (v) => String(Number(v)).padStart(2, '0')
// `unit_file_state` -> `Unit file state`
const humanKey = (k) => {
  const s = str(k).replace(/[_.\s-]+/g, ' ').trim().toLowerCase()
  return s.charAt(0).toUpperCase() + s.slice(1)
}

/** 시각 하나를 사람 말로 - 못 읽으면 원문 그대로, 원문도 없으면 fallback. 서버가 준 시각이 낯선 꼴이어도 줄이 비지 않게 한다. */
export function whenOr(iso, fallback = '', opts) {
  return whenLabel(iso, opts) || words(iso) || fallback
}

/** 문장 가운데에 서는 시각 - `Next run tomorrow 08:30`. 달의 이름은 큰 글자 그대로다. */
export function whenInside(iso, fallback = '', opts) {
  return whenOr(iso, fallback, opts).replace(/^(Today|Tomorrow|Yesterday) /, (day) => day.toLowerCase())
}

/* ── Routines 목록: Trigger 열과 줄 상세 ─────────────────────────── */

// 보고를 알리는 때(`notify.when`) - 줄 상세와 Del 의 초안 카드가 같은 말을 쓴다
const REPORT_WORDS = { changed: 'When the result changes', every_run: 'After every run', never: 'Never' }
export const reportWords = (when) => (own(REPORT_WORDS, str(when)) ? REPORT_WORDS[str(when)] : '')

// Chat 에서 도는 Routine(D823)의 칸 - 권한의 이름은 Chat 입력창과 같고 좁은 것부터다
export const CHAT_PERMISSIONS = { plan: 'Plan', ask: 'Supervised', edits: 'Auto-accept edits', auto: 'Auto', full: 'Full access' }
export const EVENT_LABELS = {
  ci_failed: 'CI failure',
  issue_labeled: 'Labeled issue',
  pr_review: 'PR review',
  memory_dream: 'Memory update',
  proposal_approved: 'Proposal approved',
  custom: 'Custom event',
}

export const TEAM_MODES = { research: 'Research (read-only)', maintain: 'Maintain (worktree and Draft PR)', build: 'Build (approved proposals)' }
export const CHAT_THREADS = { new: 'New thread each run', same: 'Same thread', fresh: 'Same thread, fresh session' }
const CEILINGS = { 'approval-required': 2, 'auto-accept-edits': 3, auto: 4 }

/** 한 회차의 시간 제한(초) - 고를 수 있는 것과, 정하지 않았을 때의 것(`backend/automations/store.py` 의 `RUNTIME_SECONDS`) */
export const TIME_LIMITS = [900, 1800, 3600, 7200, 14400, 28800]
export const TIME_LIMIT = 3600
export function timeLimitText(seconds) {
  const [count, unit] = seconds % 3600 === 0 ? [seconds / 3600, 'hour'] : seconds % 60 === 0 ? [seconds / 60, 'minute'] : [seconds, 'second']
  return `${count} ${unit}${count === 1 ? '' : 's'}`
}

/** 그 에이전트가 Chat 의 Routine 에서 가질 수 있는 권한 - 특화 에이전트는 엔진 목록의 상한(`runtimeModeCeiling`)까지다. */
export const chatPermissions = (ceiling) => Object.keys(CHAT_PERMISSIONS).slice(0, own(CEILINGS, str(ceiling)) ? CEILINGS[ceiling] : undefined)

/** `GET /api/automations/routines` 의 답 → Nabla 가 관리하는 Routine(에이전트 · 팀)만 id → 정의. */
export function delDefinitions(response) {
  return Object.fromEntries(arr(obj(response).routines)
    .filter((r) => (obj(r).runner === 'agent' || obj(r).runner === 'team') && words(obj(r).id))
    .map((r) => [r.id, r]))
}

/** 에이전트 · 팀 정의와 현재 상태를 같은 응답에서 읽어 기존 일정·결과 표에 맞춘다. */
export function agentRoutineRows(definitions) {
  return arr(definitions).filter((r) => {
    if (r?.kind !== 'routine' || typeof r.id !== 'string' || !ROUTINE_ID.test(r.id)) return false
    if (r.runner === 'agent' || isImportedRoutine(r)) {
      return Boolean(words(r.owner?.agent_id) && !r.owner?.team_id)
    }
    if (r.runner === 'team') {
      return Boolean(words(r.owner?.team_id) && !r.owner?.agent_id)
    }
    return false
  }).map((r) => {
    const isTeam = r.runner === 'team'
    const activeChat = r.status?.active ? r.status.active_chat || null : null
    const rawRest = r.status?.rest && typeof r.status.rest === 'object' ? r.status.rest : null
    const rest = rawRest && typeof rawRest.until === 'string' && rawRest.until.trim()
      ? { until: rawRest.until.trim(), reason: str(rawRest.reason).trim() }
      : null
    const schedule = r.trigger?.cron || r.trigger?.once_at || intervalText(r.trigger?.every_minutes) || null
    return {
      id: r.id, name: r.name, kind: r.kind, source: 'nabla', source_ref: r.id, schedule,
      owner: isTeam
        ? { kind: 'team', id: r.owner.team_id, name: r.owner.team_id }
        : { kind: 'agent', id: r.owner.agent_id, name: r.owner.agent_id },
      enabled: r.enabled === true, next_run: r.status?.next_run, rest,
      activeRun: r.status?.active,
      activeChat,
      // 지금 도는 회차의 대화, 아니면 마지막 회차의 것
      thread: activeChat?.thread_id || r.status?.last_thread || null,
      pendingProposals: Number.isInteger(r.pending_proposals) ? r.pending_proposals
        : Number.isInteger(r.pending_requests) ? r.pending_requests : 0,
      last_result: {
        status: r.status?.completion?.result || (r.status?.unavailable ? 'unknown' : 'never'),
        at: r.status?.completion?.at,
        run_id: r.status?.completion?.run_id,
        reason: r.status?.completion?.reason,
        detail: r.status?.completion?.detail,
      },
      details: {
        runner: r.runner || 'hermes_import',
        schedule_raw: r.trigger?.once_at || r.trigger?.cron,
        timezone: r.trigger?.timezone,
        ...(isTeam ? { ...(!r.chat && { mode: r.mode || 'research' }), project_id: r.project_id || null } : {}),
      },
      definition: r,
      imported: isImportedRoutine(r),
    }
  })
}

// 가져온 정의에는 runner 가 없고 Hermes 상태 API 가 원본 잡과 실행 프로필 정보를 붙인다. 다른 컴퓨터 목록(D919)은 `imported: true` 만 싣는다.
const isImportedRoutine = (routine) => routine?.imported === true ||
  ((!routine.runner || routine.runner === 'hermes_import') && Boolean(words(routine.source?.job_id) && routine.run))

const ISO_TIME = /^\d{4}-\d{2}-\d{2}T/

/** Trigger 열의 글 - `{ words, raw, timezone }`(`cronText.scheduleText`). 줄의 원문(`details.schedule_raw` - cron 식이나 한 번 실행의 시각)을
 *  말로 옮기고, 옮기지 못하면 서버 글(`schedule`, 그것도 없으면 `Unknown`)이다. 원문이 없는 바깥 줄은 서버 글 그대로다. 몇 분마다는 정의에서 읽는다. */
export function triggerText(row, opts) {
  const trigger = triggerOf(row)
  const saved = obj(obj(obj(row).definition).trigger)
  if (saved.kind === 'on_event') {
    return { words: 'On project events', raw: 'on_event', timezone: trigger.timezone || '' }
  }
  if (saved.kind === 'webhook') return { words: 'On a webhook', raw: 'webhook', timezone: '' }
  if (intervalText(saved.every_minutes)) return scheduleText(saved)
  const raw = words(obj(obj(row).details).schedule_raw)
  return scheduleText({ [ISO_TIME.test(raw) ? 'once_at' : 'cron']: raw, timezone: trigger.timezone || '' }, { now: obj(opts).now, fallback: trigger.label })
}

// cron 의 한 칸(`*/5` · `1-5` · `mon-fri` · `MON#1` · `15W`)과, 첫 두 칸(분 · 시)은 숫자 꼴이어야 한다 - 영어 문장이 cron 으로 읽히지 않게.
// 칸의 글자는 서버의 `CRON_EXPR_RE`(backend/automations/schedule.py `_CRON_ATOM`)와 같다 - 숫자 · `* ? # / , - L W`(대소문자 무관)와 달 · 요일 약어. 서버가 cron 으로
// 실은 식을 줄이 원문으로 내보내지 않게 두 판정을 맞춘다(#381 Codex P2 의 뿌리였다). 칸은 5 ~ 7 개다(초 · 해 칸이 붙은 식도 서버는 싣는다 - `cronText` 는 5칸만 말로 옮긴다)
const CRON_FIELD = /^(?:[0-9*?#/,LW-]|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|sun|mon|tue|wed|thu|fri|sat)+$/i
const CRON_NUMERIC = /^[0-9*?][0-9*?,/-]*$/
const ISO_STAMP = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/

function looksLikeCron(text) {
  if (/^@[A-Za-z]+$/.test(text)) return true
  const parts = text.split(/\s+/)
  return parts.length >= 5 && parts.length <= 7 && parts.every((p) => CRON_FIELD.test(p)) && CRON_NUMERIC.test(parts[0]) && CRON_NUMERIC.test(parts[1])
}

// 서버가 사람 말 대신 싣는 표지(`backend/automation_sources.py` · `backend/automations/inventory/sources/wsl.py`)
const SERVER_WORDS = { 'at boot': 'At startup', 'On trigger': 'No schedule', 'Unknown schedule': 'Custom schedule',
  'cron (unrecognized expression)': 'Custom schedule' }
// 서비스 줄의 일정 글 - 켜지지 않은 systemd 서비스는 `manual`, crontab 의 `@reboot` 줄은 서비스 종류로 오고 `at boot` 다(`wsl.py`). 그 밖은 늘 켜져 있다
const SERVICE_WORDS = { manual: 'Starts manually', 'at boot': 'At startup' }

// 트리거가 여럿이면 첫 트리거의 말에 나머지 수를 붙인다 - 원문은 상세의 Technical details(Original schedule)에 그대로 있다
const firstOf = (parts, say) => (parts.length > 1 ? `${say(parts[0])} and ${parts.length - 1} more` : say(parts[0]))

// ISO 8601 기간(`PT1H` · `PT30M` · `P1D`) -> `Every hour` · `Every 30 minutes` · `Every day`. 단위가 둘 이상이거나 못 읽으면 ''
function everyText(span) {
  const m = /^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$/.exec(words(span))
  const units = m ? [[m[1], 'day'], [m[2], 'hour'], [m[3], 'minute'], [m[4], 'second']].filter(([n]) => Number(n) > 0) : []
  if (units.length !== 1) return ''
  const [n, unit] = units[0]
  return Number(n) === 1 ? `Every ${unit}` : `Every ${Number(n)} ${unit}s`
}

// Windows 작업 스케줄러의 트리거 하나 - 서버는 `<종류> <시작 시각>[ / <반복 간격>]` 이나 `At sign-in` 을 싣는다. 시작 시각은 그 PC 의 시계라
// 그 자리의 시:분을 그대로 읽고, 한 번 실행(`Time`)은 이 브라우저의 시계로 날짜를 말한다. 반복 간격이 있으면 한 줄에는 그 간격만 말한다
// (`Daily … / PT30M` 은 `Every 30 minutes` - 하루 중 반복하는 창은 줄이 아니라 Original schedule 이 말한다)
const WINDOWS_REPEATS = { Daily: 'Every day', Weekly: 'Every week', Monthly: 'Every month', MonthlyDOW: 'Every month' }
const WINDOWS_EVENTS = { Boot: 'At startup', Idle: 'When the PC is idle', Event: 'On a system event', Registration: 'When the task is created',
  SessionStateChange: 'When a session changes' }
function windowsTrigger(text, opts) {
  if (text === 'At sign-in') return text
  const [head, interval] = text.split(' / ')
  const [kind, start = ''] = head.split(' ')
  if (interval) return everyText(interval) || 'Custom schedule'
  if (own(WINDOWS_EVENTS, kind)) return WINDOWS_EVENTS[kind]
  if (kind === 'Time') return onceText(start, { now: obj(opts).now }) || 'One-time run'
  const clock = /T(\d{2}):(\d{2})/.exec(start)
  if (!own(WINDOWS_REPEATS, kind)) return 'Custom schedule'
  return clock ? `${WINDOWS_REPEATS[kind]} at ${clock[1]}:${clock[2]}` : WINDOWS_REPEATS[kind]
}

// systemd 타이머의 조각 하나(`OnCalendar=daily` · `OnCalendar=*-*-* 04:00:00` · `OnBootSec=5min`)
const TIMER_WORDS = { minutely: 'Every minute', hourly: 'Every hour', daily: 'Every day', weekly: 'Every week', monthly: 'Every month',
  yearly: 'Every year', annually: 'Every year' }
function timerPart(text) {
  const [key, value = ''] = text.split('=')
  if (key === 'OnBootSec' || key === 'OnStartupSec') return 'After startup'
  const v = words(value).toLowerCase()
  if (key !== 'OnCalendar') return 'Custom schedule'
  if (own(TIMER_WORDS, v)) return TIMER_WORDS[v]
  const daily = /^\*-\*-\* (\d{1,2}):(\d{2})(?::\d{2})?$/.exec(v)
  return daily && Number(daily[1]) < 24 ? `Every day at ${pad(daily[1])}:${daily[2]}` : 'Custom schedule'
}

/** 목록 줄의 일정 한 줄 - `Every day at 09:00` · `Every 5 minutes` · `Weekdays at 09:00` · `Once on Nov 1 at 09:00`.
 *  cron 식 · 매크로 · 시간대 · 시각 도장은 싣지 않는다(상세의 Schedule 과 Technical details 에 있다). 소스마다 서버 글의 꼴이 달라 꼴마다 읽는다:
 *  Nabla · Hermes 는 원문(`schedule_raw`)을 `cronText` 가, WSL crontab 의 `cron <식>` 도 `cronText` 가, Windows 트리거와 systemd 타이머는 이 모듈이 옮긴다.
 *  말로 못 옮기면 `Custom schedule`, 켜진 서비스는 `Always running`(켜지지 않은 서비스는 `Starts manually`), 일정이 없으면 `No schedule`,
 *  시각을 못 읽는 한 번 실행은 `One-time run` 이다. 그 밖의 사람 말(`Reports daily at 09:00` · `At sign-in`)은 그대로 낸다. */
export function routineWhen(row, opts) {
  const r = obj(row)
  if (r.kind === 'service') return own(SERVICE_WORDS, words(r.schedule)) ? SERVICE_WORDS[words(r.schedule)] : 'Always running'
  const raw = words(obj(r.details).schedule_raw)
  if (/^@reboot$/i.test(raw)) return 'At startup'
  const text = words(triggerText(r, opts).words)
  if (!text || text === 'Unknown') return raw ? 'Custom schedule' : 'No schedule'
  if (own(SERVER_WORDS, text)) return SERVER_WORDS[text]
  if (r.source === 'windows_task_scheduler') return firstOf(text.split('; '), (part) => windowsTrigger(part, opts))
  if (/^On\w*=/.test(text)) return firstOf(text.split('; '), timerPart)
  if (ISO_STAMP.test(text)) return 'One-time run'
  // `cron <식>` 은 서버가 식을 실었다는 표지다 - 줄의 모양 판정(looksLikeCron)을 못 지나는 식(`MON#1` · 소문자 `l`)도 원문 대신 cron 으로 읽는다
  const cron = text.replace(/^cron\s+/i, '')
  if (cron !== text || cron === raw || looksLikeCron(cron)) return cronText(cron) || 'Custom schedule'
  return text
}

// 이름이 이 글이면 이름이 아니라 자리표시다 - 설명 줄에 한 번 더 쓰지 않는다
const PLACEHOLDER_TITLES = new Set(['—', 'Unnamed job', 'Unnamed routine', 'Startup item', 'Scheduled task'])
const BLURB_FALLBACK = { hermes: 'Runs a scheduled task in Hermes.', nabla: 'Runs its assigned task on schedule.',
  personal: 'Checks for work on its own schedule.', startup: 'Starts an app when you sign in.',
  windows_task_scheduler: 'Runs a Windows scheduled task.', wsl_crontab: 'Runs a scheduled Linux task.',
  wsl_systemd_timer: 'Runs a Linux task on its timer.' }

/** 목록 줄의 작업 설명 한 줄. Del 이 지은 Routine 은 과제(`definition.task.template`)의 첫 줄, 아니면 서버가 가린 요약(`row.summary`),
 *  아니면 이름, 이름이 자리표시면 소스별 문장이다. id 는 싣지 않는다. */
export function routineBlurb(row, definition) {
  const made = obj(definition)
  if (made.runner === 'agent' || made.runner === 'team') {
    const description = words(made.description).replace(/\s+/g, ' ')
    if (description) return description
    const lines = str(obj(made.task).template).split(/\r?\n/).map((line) => line.replace(/\s+/g, ' ').trim())
    const first = lines.find((line) => line && !/^#{1,6}\s|^(?:-{3,}|\x60{3,})$/.test(line)) || lines.find(Boolean)?.replace(/^#{1,6}\s+/, '')
    if (first) return first
  }
  const summary = words(obj(row).summary)
  if (summary) return summary
  const title = routineTitle(row)
  if (!PLACEHOLDER_TITLES.has(title)) return title
  const r = obj(row)
  if (r.kind === 'service') return 'Keeps its background service running.'
  return own(BLURB_FALLBACK, r.source) ? BLURB_FALLBACK[r.source] : 'Runs its assigned task automatically.'
}

/** 줄 상세의 사실 표 - `[{ key, label, value }]`. 값이 없으면 빈 문자열이고 그리는 쪽이 대시를 보인다.
 *  Where it runs 는 Owner 열과 같은 글(일정을 쥔 곳)이다 - 열을 훑지 않고 이 표 하나로 읽히게 한다. 줄에 만든 사람 칸은 없다.
 *  건너뛴 · 시작하지 못한 결과에 스케줄러의 까닭(`last_result.reason`)이 실려 오면 Last result 에 붙인다 - 열은 짧게 `Skipped` · `Failed` 만 둔다.
 *  `opts.definition` 이 Del 이 지은 정의(`delDefinitions`)면 일정 뒤에 Task · Web access · Report 를 싣는다 - 승인은 과제 글을 묶지 않으므로
 *  사람이 켜기 전에 여기서 본다. Task 는 긴 글이라 `long` 이다(그리는 쪽이 높이를 묶는다). Chat 에서 도는 것은 Web access 대신 권한과 대화를 싣는다 -
 *  켜는 것은 그것까지의 허락이다(D823). */
export function routineFacts(row, opts) {
  const keeper = keeperOf(row)
  const trigger = triggerText(row, opts)
  const result = resultOf(row)
  const why = result.label === 'Done' ? '' : whyWords(obj(row).last_result)
  const made = obj(obj(opts).definition)
  const chat = obj(made.chat)
  const next = nextRunOf(row, opts)
  return [
    { key: 'where', label: 'Where it runs', value: keeper.label },
    // 줄과 같은 사람 말에 시간대를 붙인다 - 원문(식 · 서버 글)은 Technical details 에 있다
    { key: 'schedule', label: 'Schedule', value: trigger.timezone ? `${routineWhen(row, opts)} · ${trigger.timezone}` : routineWhen(row, opts) },
    ...(made.runner === 'agent' || made.runner === 'team' || isImportedRoutine(made) ? [
      { key: 'task', label: 'Task', value: words(obj(made.task).template), long: true },
      ...(made.chat ? [
        { key: 'permission', label: 'Permission', value: own(CHAT_PERMISSIONS, chat.permission) ? CHAT_PERMISSIONS[chat.permission] : '' },
        { key: 'thread', label: 'Thread', value: own(CHAT_THREADS, chat.conversation) ? CHAT_THREADS[chat.conversation] : '' },
      ] : [{ key: 'web', label: 'Web access', value: made.network === true ? 'Allowed' : 'Not allowed' }]),
      { key: 'report', label: 'Report', value: reportWords(obj(made.notify).when) },
    ] : []),
    { key: 'next-run', label: 'Next run', value: next === '—' ? '' : next },
    { key: 'last-run', label: 'Last run', value: result.at ? whenLabel(result.at, opts) : '' },
    { key: 'last-result', label: 'Last result', value: result.label === '—' ? '' : why ? `${result.label} · ${why}` : result.label },
  ]
}

// 인벤토리 `details` 의 칸 이름 -> 사람이 읽는 라벨. 모르는 칸은 `humanKey` 로 읽는다 - 새 칸이 생겨도 줄이 사라지지 않는다.
const TECH_LABELS = {
  distro: 'Linux environment', distro_ref: 'Environment tag', unit: 'Service unit', activates: 'Starts', unit_file_state: 'Unit file state',
  location: 'Location', target: 'Launches', actions: 'Runs', profile: 'Hermes profile', schedule_raw: 'Original schedule', shadow: 'Shadow mode',
  paused_by_nabla: 'Original paused by Nabla', source_profile: 'Source profile', run_profile: 'Run profile', service: 'Service',
  expected_at: 'Expected at', note: 'Note', paired_automation: 'Paired Routine', paired_automations: 'Paired Routines',
}

// 값 하나를 줄 글로 - JSON 으로 그리지 않는다. 배열은 줄마다, 객체는 `칸: 값` 쉼표 이음, Windows 작업의 실행(`execute` + `arguments`)은 명령 한 줄이다.
function rawText(v, depth = 0) {
  if (v === null || v === undefined || depth > 3) return ''
  if (typeof v === 'string') return v.trim()
  if (typeof v === 'number') return Number.isFinite(v) ? String(v) : ''
  if (typeof v === 'boolean') return v ? 'Yes' : 'No'
  if (Array.isArray(v)) return v.map((x) => rawText(x, depth + 1)).filter(Boolean).join('\n')
  if (typeof v === 'object') {
    if (own(v, 'execute')) return [rawText(v.execute, depth + 1), rawText(v.arguments, depth + 1)].filter(Boolean).join(' ')
    return Object.entries(v).map(([k, x]) => { const t = rawText(x, depth + 1); return t ? `${k}: ${t}` : '' }).filter(Boolean).join(', ')
  }
  return ''
}

/** 줄 상세의 접힌 Technical details - 원 참조(`Ubuntu:crontab:3`) · run id · 인벤토리 `details` 의 남은 칸. `[{ key, label, value }]`.
 *  시간대는 Schedule 사실에 이미 있어 뺀다. 값이 빈 칸은 줄을 만들지 않는다. 종료 코드는 성공 · 실패를 정할 때만 쓴다(D736). */
export function routineTechnical(row) {
  const r = obj(row)
  const last = obj(r.last_result)
  const out = []
  const add = (key, label, value) => { const text = rawText(value); if (text) out.push({ key, label, value: text }) }
  add('source-ref', 'Source reference', r.source_ref)
  add('run-id', 'Run ID', last.run_id)
  if (r.definition) add('timezone', 'Time zone', r.details?.timezone)
  if (r.imported) {
    add('source-profile', 'Source profile', r.definition?.source?.profile)
    add('run-profile', 'Run profile', r.definition?.run?.profile)
  }
  // 원문 식(`schedule_raw`)이 없는 소스(crontab · Windows · 타이머)는 서버의 일정 글이 원문이다 - 사람 말과 다를 때만 싣는다
  if (!words(obj(r.details).schedule_raw) && words(r.schedule) !== routineWhen(r)) add('schedule', 'Original schedule', r.schedule)
  for (const [k, v] of Object.entries(obj(r.details))) {
    if (k !== 'timezone') add(`detail-${k}`, own(TECH_LABELS, k) ? TECH_LABELS[k] : humanKey(k), v)
  }
  return out
}

/* ── Routines 목록: Places checked(옛 Sources) ──────────────────── */

/** 접기 머리 - 못 읽은 곳이 있으면 접힌 채로도 보이게 수를 붙인다. */
export function sourcesHeading(sources) {
  const failed = arr(sources).filter((s) => words(obj(s).status).toLowerCase() === 'error').length
  return failed ? `Places checked · ${failed} could not be read` : 'Places checked'
}

/** 읽은 곳 하나 - `{ name, text, failed, errors }`. 원문 status(`ok` · `not_detected` · `error`)를 사람 말로 바꾼다. 서버가 준 오류는 사람이 읽는 한 줄로 `errors` 에 둔다. */
export function sourceSummary(source) {
  const s = obj(source)
  const id = str(s.source)
  const status = words(s.status).toLowerCase()
  const count = Number.isFinite(s.count) ? s.count : 0
  let text
  if (status === 'ok') text = count > 0 ? `${count} found` : 'Nothing found'
  else if (status === 'not_detected') text = 'Nothing found'
  else if (status === 'error') text = count > 0 ? `${count} found, some could not be read` : "Couldn't read"
  else text = humanKey(status) || 'Unknown'
  return {
    name: own(SOURCE_NAMES, id) ? SOURCE_NAMES[id] : humanKey(id) || 'Unknown',
    text,
    failed: status === 'error',
    errors: arr(s.errors).map((e) => (typeof e === 'string' ? e.trim() : words(obj(e).message))).filter(Boolean).map((e) => plainErrorLine(e)),
  }
}

/* ── Hermes 가져오기 ────────────────────────────────────────────── */

/** 가져오기의 세 단계 - 찾고, 고르고, 가져온다. */
export const HERMES_STEPS = ['Find Hermes', 'Choose jobs', 'Import']

/** 지금 단계(1 ~ 3) - 프로필을 찾기 전은 1, 찾은 뒤 고르는 동안은 2, 고른 작업이 하나라도 있으면 3. */
export function hermesStep(state) {
  const { detected, preview, selected } = obj(state)
  if (!arr(obj(detected).profiles).length) return 1
  if (!preview) return 2
  return arr(selected).length ? 3 : 2
}

/** 프로필이 어디에 있는가 - `native` 는 이 PC, `wsl` 은 그 Linux 환경. 줄은 `{프로필} {여기} · 작업 수` 로 읽힌다. */
export function hermesWhere(profile) {
  const p = obj(profile)
  if (p.host === 'wsl') return words(p.distro) ? `in ${words(p.distro)} (WSL)` : 'in WSL'
  return 'on this computer'
}

/** `1 job` · `3 jobs` - 숫자가 아니면 0. */
export function jobsLabel(n) {
  const count = Number.isFinite(n) ? n : 0
  return `${count} ${count === 1 ? 'job' : 'jobs'}`
}

const DAILY = /^(\d{1,2}) (\d{1,2}) \* \* \*$/
const HOURLY = /^(\d{1,2}) \* \* \* \*$/

/** 미리보기 작업의 일정을 사람 말로. 백엔드 인벤토리가 말로 바꾸는 두 꼴(매일 · 매시)과 한 번짜리만 읽고, 나머지 cron 은 `Custom schedule` 이다 -
 *  식 그대로는 접힌 Technical details(`hermesJobTechnical`)에 있다. cron 해석기를 새로 짓지 않는다. */
export function hermesSchedule(trigger, opts) {
  const t = obj(trigger)
  const cron = words(t.cron)
  if (cron) {
    const daily = DAILY.exec(cron)
    if (daily && Number(daily[1]) < 60 && Number(daily[2]) < 24) return `Every day at ${pad(daily[2])}:${pad(daily[1])}`
    const hourly = HOURLY.exec(cron)
    if (hourly && Number(hourly[1]) < 60) return `Every hour at minute ${Number(hourly[1])}`
    return 'Custom schedule'
  }
  const once = words(t.once_at)
  if (once) {
    const when = whenLabel(once, { ...obj(opts), timeZone: words(t.timezone) || undefined })
    return when ? `Once on ${when}` : 'One-time reminder'
  }
  return 'Unsupported schedule'
}

/** 미리보기 작업의 접힌 Technical details - 원래 cron 식 또는 한 번짜리 시각. `[{ label, value }]`, 없으면 빈 배열. */
export function hermesJobTechnical(trigger) {
  const t = obj(trigger)
  const out = []
  if (words(t.cron)) out.push({ label: 'Cron expression', value: words(t.cron) })
  if (words(t.once_at)) out.push({ label: 'Run once at', value: words(t.once_at) })
  return out
}

/** Routine 기록(`events`)의 사건 한 줄을 사람 말로. 모르는 이름은 점과 밑줄을 띄어쓰기로 다듬어 보인다 - 원문은 접힌 Technical details 에 그대로 있다. */
export function hermesEventText(event) {
  const e = obj(event)
  const kind = words(e.event)
  switch (kind) {
    case 'automation.fired': return 'Run started'
    case 'automation.completed': {
      const label = resultOf({ last_result: { status: e.result } }).label
      const base = label === 'Done' ? 'Run finished' : label === '—' ? 'Run ended' : `Run ended · ${label}`
      if (e.reason === 'recovered') return `${base} · recovered after a restart`
      const refused = refusedWords(e.reason)
      return refused ? `${base} · ${refused}` : base
    }
    case 'automation.skipped': {
      const why = skipWords(e.reason)
      return why ? `Skipped · ${why}` : 'Skipped'
    }
    case 'automation.missed': return 'Missed a scheduled time'
    case 'automation.resting': return words(e.reason) ? `Resting · ${words(e.reason)}` : 'Resting'
    case 'automation.rest_ended':
      if (e.reason === 'turn') return 'Rest ended · new chat turn'
      if (e.reason === 'todo') return 'Rest ended · to-do changed'
      return 'Rest ended'
    case 'automation.changed':
      if (e.deleted) return 'Routine deleted'
      // Del · 채팅 에이전트 · MCP 연결(`backend/automations/authoring.py` 의 create · update · restore)이 남기는 표지
      if (e.created) return e.by === 'del' ? 'Created by Del' : e.by && e.by !== 'user' ? `Created by ${e.by}` : 'Created'
      if (e.updated) return e.by === 'del' ? 'Changed by Del' : e.by && e.by !== 'user' ? `Changed by ${e.by}` : 'Settings changed'
      if (e.restored) return 'Change undone'
      if (e.address) return 'New webhook address'
      if (typeof e.enabled === 'boolean') return e.enabled ? 'Turned on' : 'Turned off'
      if (e.original === 'pause') return 'Original cron paused'
      if (e.original === 'resume') return 'Original cron resumed'
      return 'Settings changed'
    case 'automation.hard_stop_blocked': return 'Blocked by hard stop'
    case 'automation.proposals_created': return e.count === 1 ? 'Created 1 proposal' : `Created ${e.count || 0} proposals`
    case 'automation.proposal_decided': return e.decision === 'approve' ? 'Proposal approved' : 'Proposal rejected'
    case 'notify.sent': return 'Report saved in Nabla'
    case 'notify.suppressed': return 'Report unchanged'
    case 'alert.sent': return 'Alert sent'
    case 'alert.failed': return 'Alert failed'
    case 'alert.suppressed': return 'Alert skipped'
    default: return humanKey(kind) || 'Event'
  }
}

/** Routines 의 History 창 - Routine 기록(`GET …/events` 의 `events`, 오래된 것부터)을 새것이 위인 줄로. `[{ key, when, text }]` */
export function historyLines(events, opts) {
  return arr(events).map((event, key) => ({ key, when: whenOr(obj(event).at, '', opts), text: hermesEventText(event) })).reverse()
}
