// 개인 비서의 정기 확인(D926) 순수 판정 · 문구 · 앱별 주의 표 · 작성자 이름 추출.
// React · DOM 에 기대지 않으며 시각(`now`)을 주입받아 node 시험(`tests/node/assistant-checks.test.mjs`)이 그대로 잰다.
import { relTime } from './format.js'

const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

export const SETUP_CHECK_PROMPT = 'Open Nabla and set up your regular check'
export const SETUP_CHECK_SAY = `Say “${SETUP_CHECK_PROMPT}”`
export const CHECKS_STOPPED_LABEL = 'Checks stopped'
export const DEFAULT_STALE_SECONDS = 48 * 3600
export const OVERDUE_FACTOR = 3

// 앱마다 정기 확인에 얽힌 짧은 사실 하나(해당 없는 앱은 없다).
// PC Home 호출자와 연결 문서는 dot 의 서비스로 `chatgpt` 를 쓰므로 둘 다 같은 줄을 본다.
export const APP_CHECK_NOTES = Object.freeze({
  'grok-bot': "In Grok, set Nabla's tools to Always allow",
  dot: 'ChatGPT may not run Nabla inside a scheduled task',
  chatgpt: 'ChatGPT may not run Nabla inside a scheduled task',
  gemini: 'Gemini asks you before each change',
})

/** 앱 id 또는 서비스 이름 → 정기 확인 옆에 둘 짧은 사실(없으면 null). */
export const appCheckNote = (serviceId) => own(APP_CHECK_NOTES, serviceId) || null

const validStampMs = (value) => {
  if (typeof value !== 'string' || !value) return null
  const ms = Date.parse(value)
  return Number.isFinite(ms) ? ms : null
}

const validInterval = (seconds) => (typeof seconds === 'number' && Number.isFinite(seconds) && seconds > 0 ? seconds : null)

/** 서버 응답 조각에 정기 확인 칸(`last_check_at` · `checks_every_seconds`)이 실렸는가(옛 서버 구분). */
export function hasCheckFields(source) {
  if (!source || typeof source !== 'object') return false
  return Object.prototype.hasOwnProperty.call(source, 'last_check_at')
    || Object.prototype.hasOwnProperty.call(source, 'checks_every_seconds')
    || Object.prototype.hasOwnProperty.call(source, 'lastCheckAt')
    || Object.prototype.hasOwnProperty.call(source, 'checksEverySeconds')
}

/**
 * 확인 간격(초) → 화면 문구.
 * 1시간 미만은 가까운 5분 단위로, 1시간 이상은 가까운 시간 단위로 반올림한다.
 */
export function formatCheckInterval(seconds) {
  const sec = validInterval(seconds)
  if (sec === null) return null
  if (sec < 3600) {
    const mins = Math.max(5, Math.round(sec / 300) * 5)
    return mins >= 60 ? 'Every hour' : `Every ${mins} minutes`
  }
  const hours = Math.max(1, Math.round(sec / 3600))
  if (hours === 1) return 'Every hour'
  if (hours === 24) return 'Every day'
  if (hours > 24 && hours % 24 === 0) return `Every ${hours / 24} days`
  return `Every ${hours} hours`
}

/** 마지막 정기 확인이 끊겼는가(간격의 3배 초과, 간격을 모르면 48시간 초과). */
export function isCheckOverdue(lastCheckAt, checksEverySeconds = null, now = Date.now()) {
  const at = validStampMs(lastCheckAt)
  if (at === null) return false
  const interval = validInterval(checksEverySeconds)
  const limitSeconds = interval !== null ? interval * OVERDUE_FACTOR : DEFAULT_STALE_SECONDS
  return (now - at) / 1000 > limitSeconds
}

/**
 * 정기 확인 상태 판정:
 *   unsupported — 옛 서버(정기 확인 칸을 보내지 않음): 새 UI 를 그리지 않는다
 *   no_contact  — 비서가 아직 Nabla 를 부른 적이 없다: 묶음을 그리지 않는다
 *   never       — 부른 적은 있으나 정기 확인이 아직 없다
 *   stopped     — 정기 확인이 끊겼다(경고 톤)
 *   one         — 정기 확인이 한 번 왔다(간격 미상, 끊기지 않음)
 *   regular     — 정기 확인이 주기적으로 온다
 */
export function assistantCheckState(input, now = Date.now()) {
  const src = input && typeof input === 'object' ? input : {}
  const lastCheckRaw = src.lastCheckAt !== undefined ? src.lastCheckAt : src.last_check_at
  const everyRaw = src.checksEverySeconds !== undefined ? src.checksEverySeconds : src.checks_every_seconds
  const lastContactRaw = src.lastContactAt !== undefined ? src.lastContactAt : src.last_contact_at
  const supported = typeof src.supported === 'boolean'
    ? src.supported
    : (lastCheckRaw !== undefined || everyRaw !== undefined)

  if (!supported) {
    return {
      status: 'unsupported',
      supported: false,
      show: false,
      stopped: false,
      needsSetup: false,
      tone: 'idle',
      label: '',
      interval: null,
      last: null,
      lastCheckAt: null,
      connectLine: null,
      sentence: null,
      prompt: null,
    }
  }

  const lastCheckAt = validStampMs(lastCheckRaw) !== null ? lastCheckRaw : null
  const lastContactAt = validStampMs(lastContactRaw) !== null ? lastContactRaw : null

  if (!lastCheckAt) {
    if (!lastContactAt) {
      return {
        status: 'no_contact',
        supported: true,
        show: false,
        stopped: false,
        needsSetup: false,
        tone: 'idle',
        label: '',
        interval: null,
        last: null,
        lastCheckAt: null,
        connectLine: null,
        sentence: null,
        prompt: null,
      }
    }
    return {
      status: 'never',
      supported: true,
      show: true,
      stopped: false,
      needsSetup: true,
      tone: 'idle',
      label: 'No regular check yet',
      interval: null,
      last: null,
      lastCheckAt: null,
      connectLine: null,
      sentence: SETUP_CHECK_SAY,
      prompt: SETUP_CHECK_PROMPT,
    }
  }

  const rel = relTime(lastCheckAt, now)
  const lastWord = rel === 'just now' ? 'just now' : `last ${rel}`
  const interval = formatCheckInterval(everyRaw)

  if (isCheckOverdue(lastCheckAt, everyRaw, now)) {
    return {
      status: 'stopped',
      supported: true,
      show: true,
      stopped: true,
      needsSetup: true,
      tone: 'warn',
      label: `Last check ${rel}`,
      interval,
      last: lastWord,
      lastCheckAt,
      connectLine: null,
      sentence: SETUP_CHECK_SAY,
      prompt: SETUP_CHECK_PROMPT,
    }
  }

  if (interval) {
    return {
      status: 'regular',
      supported: true,
      show: true,
      stopped: false,
      needsSetup: false,
      tone: 'ok',
      label: interval,
      interval,
      last: lastWord,
      lastCheckAt,
      connectLine: `Checks Nabla ${interval.toLowerCase()}`,
      sentence: null,
      prompt: null,
    }
  }

  return {
    status: 'one',
    supported: true,
    show: true,
    stopped: false,
    needsSetup: false,
    tone: 'ok',
    label: `Last check ${rel}`,
    interval: null,
    last: lastWord,
    lastCheckAt,
    connectLine: 'First check received',
    sentence: null,
    prompt: null,
  }
}

/** 비서가 만든 에이전트 · 팀의 `created_by` / `createdBy` 표지에서 비서 이름을 꺼낸다(사람이 만든 것이면 ''). */
export function assistantCreatorName(createdBy) {
  if (!createdBy || typeof createdBy !== 'object' || Array.isArray(createdBy)) return ''
  if (typeof createdBy.person_id === 'string' && createdBy.person_id) return ''
  const name = typeof createdBy.name === 'string' ? createdBy.name.trim() : ''
  return name
}
