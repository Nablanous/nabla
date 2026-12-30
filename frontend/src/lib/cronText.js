// Routines 의 일정을 사람 말로 - 다섯 칸 cron, 몇 분마다(`every_minutes`), 한 번 실행(`once_at`). Routines 의 Trigger 열 · Del 의 계획 카드 · 초안 카드가 같은 글을 쓴다.
// import 가 없는 순수 모듈이고 던지지 않는다(node 시험: tests/surface/test_traycer_extras_logic.py). 식의 뜻은 `backend/automations/schedule.py` 의
// Vixie 규칙으로 읽는다 - 날짜와 요일 칸이 둘 다 좁혀졌으면 OR, 아니면 AND. 말로 옮기면 뜻이 조금이라도 달라지는 식은 '' 이고 화면은 서버 글이나 식으로 물러난다.

const obj = (v) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {})
const str = (v) => (typeof v === 'string' ? v : '')
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k)
const pad = (n) => String(n).padStart(2, '0')
const clock = (h, m) => `${pad(h)}:${pad(m)}`
const sorted = (set) => [...set].sort((a, b) => a - b)
const and = (items) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`)
const ordinal = (n) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th'}`

// 서버의 CRON_MACROS 와 같은 표. 루틴 정의는 매크로를 받지 않지만 바깥(Hermes) 줄의 원문에는 있다
const MACROS = { '@yearly': '0 0 1 1 *', '@annually': '0 0 1 1 *', '@monthly': '0 0 1 * *', '@weekly': '0 0 * * 0',
  '@daily': '0 0 * * *', '@midnight': '0 0 * * *', '@hourly': '0 * * * *' }
const MONTH_NAMES = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 }
const DAY_NAMES = { sun: 0, mon: 1, tue: 2, wed: 3, thu: 4, fri: 5, sat: 6 }
const DAY_SHORT = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const DAY_LONG = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
const WEEK = [1, 2, 3, 4, 5, 6, 0]          // 월요일부터 - Weekdays 와 같은 순서로 늘어놓는다
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const EVERY = 'every'

function atom(token, names) {
  const t = token.toLowerCase()
  if (names && own(names, t)) return names[t]
  return /^\d+$/.test(t) ? Number(t) : null
}

// 칸 하나 -> { values, star }. star 는 서버의 restricted 를 뒤집은 것이다(`*` · `*/n` 으로 시작하면 좁히지 않았다). 못 읽으면 null
function field(spec, lo, hi, names = null) {
  const values = new Set()
  for (const part of spec.split(',')) {
    let body = part
    let step = 1
    const slash = part.indexOf('/')
    if (slash >= 0) {
      body = part.slice(0, slash)
      if (!/^\d+$/.test(part.slice(slash + 1))) return null
      step = Number(part.slice(slash + 1))
      if (step < 1 || step > hi + 1) return null
    }
    let start
    let end
    if (body === '*') { start = lo; end = hi }
    else if (body.includes('-')) {
      const ends = body.split('-')
      if (ends.length !== 2) return null
      start = atom(ends[0], names); end = atom(ends[1], names)
    } else {
      start = atom(body, names)
      end = step !== 1 ? hi : start
    }
    if (start === null || end === null || start < lo || start > end || end > hi) return null
    for (let v = start; v <= end; v += step) values.add(v)
  }
  return { values, star: spec.startsWith('*') }
}

function parse(expr) {
  let text = str(expr).trim()
  const macro = text.toLowerCase()
  if (own(MACROS, macro)) text = MACROS[macro]
  const parts = text.split(/\s+/)
  if (parts.length !== 5 || text.length > 160) return null
  const [minute, hour, dom, month, dow] = [field(parts[0], 0, 59), field(parts[1], 0, 23), field(parts[2], 1, 31),
    field(parts[3], 1, 12, MONTH_NAMES), field(parts[4], 0, 7, DAY_NAMES)]
  if (!minute || !hour || !dom || !month || !dow) return null
  if (dow.values.delete(7)) dow.values.add(0)
  return { minute, hour, dom, month, dow, hourRange: /^\d+-\d+(?:\/\d+)?$/.test(parts[1]) }
}

// 어느 날 도는가 - EVERY | { days } | { dates } | null(말로 옮길 수 없는 섞임)
function daysOf(dom, dow) {
  const allDates = dom.values.size === 31
  const allDays = dow.values.size === 7
  if (!dom.star && !dow.star) return allDates || allDays ? EVERY : null
  if (allDays) return allDates ? EVERY : { dates: sorted(dom.values) }
  return allDates ? { days: sorted(dow.values) } : null
}

// 0 에서 시작해 같은 걸음으로 한 바퀴(60 분 · 24 시)를 빈틈없이 채우면 그 걸음, 아니면 0. 값은 둘 이상이다.
// 바퀴를 나누지 않는 걸음(`*/7`)은 걸음 수 × 걸음이 바퀴가 아니라서 걸린다 - 경계에서 간격이 깨지는 식이다
function cycle(values, size) {
  const step = values[1] - values[0]
  return values.length * step === size && values.every((v, i) => v === i * step) ? step : 0
}

function dayWords(days) {
  const week = WEEK.filter((d) => days.includes(d))
  if (week.join() === '1,2,3,4,5') return 'Weekdays'
  if (week.join() === '6,0') return 'Weekends'
  return week.length === 1 ? `Every ${DAY_LONG[week[0]]}` : and(week.map((d) => DAY_SHORT[d]))
}

/** cron 식 하나를 사람 말로 - `Weekdays at 09:00` · `Every 15 minutes` · `Monthly on the 1st at 09:00`. 말로 옮길 수 없으면 ''. */
export function cronText(expr) {
  const cron = parse(expr)
  if (!cron || cron.month.values.size !== 12) return ''
  const days = daysOf(cron.dom, cron.dow)
  if (!days) return ''
  const minutes = sorted(cron.minute.values)
  const hours = sorted(cron.hour.values)
  const allHours = hours.length === 24
  const minute = minutes[0]
  if (minutes.length > 1 && allHours) {
    if (days !== EVERY) return ''
    const step = cycle(minutes, 60)
    if (step) return intervalText(step)
    return minutes.length === 2 && minutes[1] - minute === 30 ? `Every hour at minutes ${and(minutes)}` : ''
  }
  if (allHours) return days === EVERY ? `Every hour at minute ${minute}` : ''
  if (hours.length > 3 || minutes.length > 1) {
    if (days.dates || hours.length < 2) return ''
    const first = clock(hours[0], minute)
    const hourStep = hours[1] - hours[0]
    if (minutes.length === 1 && days === EVERY) {
      if (cycle(hours, 24)) return `Every ${hourStep} hours at minute ${minute}`
      if (cycle(hours.map((h) => h - hours[0]), 24)) return `Every ${hourStep} hours from ${first}`
    }
    if (!cron.hourRange) return ''
    // 분 간격은 다음 시각의 첫 실행까지 같아야 한다.
    let step = hourStep * 60
    if (minutes.length > 1) {
      step = cycle(minutes.map((m) => m - minute), 60)
      if (hourStep !== 1 || !step) return ''
    }
    const interval = intervalText(step)
    const words = days.days ? `${dayWords(days.days)}, ${interval.toLowerCase()}` : interval
    return `${words}, ${first} to ${clock(hours.at(-1), minutes.at(-1))}`
  }
  const at = and(hours.map((h) => clock(h, minute)))
  if (days === EVERY) return `Every day at ${at}`
  if (days.days) return `${dayWords(days.days)} at ${at}`
  return days.dates.length <= 3 ? `Monthly on the ${and(days.dates.map(ordinal))} at ${at}` : ''
}

/** 몇 분마다를 사람 말로 - `Every 45 minutes` · `Every 2 hours` · `Every day`. 서버의 `schedule.every_text` 와 같은 말이고, 1 이상의 정수가 아니면 ''. */
export function intervalText(minutes) {
  if (!Number.isInteger(minutes) || minutes < 1) return ''
  const [size, unit] = [[1440, 'day'], [60, 'hour'], [1, 'minute']].find(([one]) => minutes % one === 0)
  return minutes === size ? `Every ${unit}` : `Every ${minutes / size} ${unit}s`
}

const clocks = new Map()      // 시간대 이름 -> Intl.DateTimeFormat | null(모르는 시간대)

function partsIn(ms, timeZone) {
  if (!clocks.has(timeZone)) {
    const base = { year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }
    let fmt = null
    try { fmt = new Intl.DateTimeFormat('en-US', timeZone ? { ...base, timeZone } : base) } catch { /* 모르는 시간대 */ }
    clocks.set(timeZone, fmt)
  }
  const fmt = clocks.get(timeZone)
  if (!fmt) return null
  const p = {}
  for (const part of fmt.formatToParts(new Date(ms))) p[part.type] = part.value
  return { year: Number(p.year), month: Number(p.month), day: Number(p.day), hour: Number(p.hour) % 24, minute: Number(p.minute) }
}

/** 한 번 실행의 시각을 그 시간대의 날짜와 시각으로 - `Once on Nov 1 at 09:00`, 다른 해면 `Once on Jan 5, 2027 at 09:30`.
 *  시간대가 없으면 이 기계의 시간대로 읽고, 모르는 시간대면 짐작하지 않고 '' 다. 못 읽어도 ''. */
export function onceText(iso, opts) {
  try {
    const { now, timeZone } = obj(opts)
    const at = typeof iso === 'string' && iso.trim() ? Date.parse(iso) : NaN
    if (!Number.isFinite(at)) return ''
    const zone = str(timeZone).trim()
    const when = partsIn(at, zone)
    const today = partsIn(Number.isFinite(now) ? now : Date.now(), zone)
    if (!when || !today) return ''
    const date = `${MONTHS[when.month - 1]} ${when.day}`
    return `Once on ${when.year === today.year ? date : `${date}, ${when.year}`} at ${clock(when.hour, when.minute)}`
  } catch { return '' }
}

/** 일정 하나(`{ cron | every_minutes | once_at, timezone }` - 정의의 trigger · 계획의 routine.schedule · 초안의 outline)를 화면의 세 조각으로 -
 *  `{ words, raw, timezone }`. 말로 못 옮기면 words 는 `fallback`(서버 글), 그것도 없으면 식이다. raw 는 words 와 다를 때의 cron 식이고
 *  한 번 실행은 raw 가 없다(날짜와 시각이 이미 다 말한다). 몇 분마다는 시각이 없어 시간대도 없다. 스케줄러처럼 `cron` 이 맨 뒤다. */
export function scheduleText(schedule, opts) {
  const s = obj(schedule)
  const o = obj(opts)
  const timezone = str(s.timezone).trim()
  const fallback = str(o.fallback).trim()
  const every = intervalText(s.every_minutes)
  if (every) return { words: every, raw: '', timezone: '' }
  const once = str(s.once_at).trim()
  if (once) return { words: onceText(once, { now: o.now, timeZone: timezone }) || fallback || once, raw: '', timezone }
  const cron = str(s.cron).trim().split(/\s+/).join(' ')
  if (!cron) return { words: fallback, raw: '', timezone }
  const words = cronText(cron) || fallback || cron
  return { words, raw: words === cron ? '' : cron, timezone }
}
