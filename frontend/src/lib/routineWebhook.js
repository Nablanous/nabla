// 바깥 서비스의 요청으로 도는 Routine(webhook, D824) - 폼의 값과 저장본의 조건을 잇고, 조건과 받은 요청을 사람 말로 옮긴다.
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_routines_copy_logic.py). 조건의 규칙과 한도는 서버(`backend/automations/webhook.py`)가 본다.
import { refusedWords, skipWords } from './routineRows.js'

const obj = (v) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {})
const arr = (v) => (Array.isArray(v) ? v : [])
const str = (v) => (typeof v === 'string' ? v : '')
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k)

export const isWebhook = (trigger) => obj(trigger).kind === 'webhook'
export const FILTER_OPS = { equals: 'equals', not_equals: 'does not equal', in: 'is one of', starts_with: 'starts with', exists: 'exists' }
export const NEW_FILTER = Object.freeze({ path: '', op: 'equals', value: '' })
export const FILTERS_MAX = 16

/** 저장한 조건 → 폼의 값. 서명 비밀은 서버가 돌려주지 않는다 - 비워 두면 저장한 것이 남는다. */
export function webhookFields(trigger) {
  const { filters, signature, dedupe_key: dedupeKey, combine } = obj(trigger)
  return {
    filters: arr(filters).map((rule) => ({ path: str(rule.path), op: rule.op, value: rule.op === 'in' ? arr(rule.values).join(', ') : str(rule.value), saved: rule.values })),
    header: str(obj(signature).header), encoding: obj(signature).encoding || 'hex', prefix: signature ? str(signature.prefix) : 'sha256=', secret: '',
    dedupeKey: str(dedupeKey), combineKey: str(obj(combine).key), combineSeconds: obj(combine).seconds || 120,
  }
}

/** 폼의 값 → 보낼 조건. 비운 칸은 싣지 않는다. */
export function webhookTerms(fields) {
  const { filters, header, encoding, prefix, secret, dedupeKey, combineKey, combineSeconds } = fields
  const rules = filters.filter((rule) => rule.path.trim()).map(({ path, op, value, saved }) => ({
    path: path.trim(), op,
    // 손대지 않은 목록은 저장한 그대로다 - 쉼표가 든 값을 나누지 않게
    ...(op === 'in' ? { values: saved && saved.join(', ') === value ? saved : value.split(',').map((one) => one.trim()).filter(Boolean) }
      : op === 'exists' ? {} : { value: value.trim() }),
  }))
  return {
    ...(rules.length && { filters: rules }),
    ...(header.trim() && { signature: { header: header.trim(), encoding, prefix: prefix.trim(), ...(secret && { secret }) } }),
    ...(dedupeKey.trim() && { dedupe_key: dedupeKey.trim() }),
    ...(combineKey.trim() && { combine: { key: combineKey.trim(), seconds: combineSeconds } }),
  }
}

/** 상세의 Rules - 켜는 사람이 허락하는 조건을 한 줄씩. 조건이 없으면 빈 목록이다. */
export function webhookRules(trigger) {
  const { filters, signature, dedupe_key: dedupeKey, combine } = obj(trigger)
  return [
    ...arr(filters).map((rule) => [rule.path, FILTER_OPS[rule.op] || rule.op, ...(rule.op === 'in' ? [arr(rule.values).join(', ')] : rule.op === 'exists' ? [] : [rule.value])].join(' ')),
    signature && `Signed in ${signature.header}`,
    dedupeKey && `Skips repeats of ${dedupeKey}`,
    combine && `Combines requests with the same ${combine.key} for ${combine.seconds} seconds`,
  ].filter(Boolean)
}

// 받은 요청의 끝(`webhook.receive` · `settle` 의 `outcome`) → [말, StateWord 의 톤]
const OUTCOMES = {
  waiting: ['Waiting', 'idle'], started: ['Started a run', 'idle'], filtered: ['Filtered out', 'idle'], duplicate: ['Already received', 'idle'],
  off: ['Routine was off', 'idle'], skipped: ['Skipped', 'warn'], signature: ['Wrong signature', 'err'], busy: ['Too many waiting', 'err'],
  daily_limit: ['Daily run limit reached', 'err'], failed: ["Couldn't start", 'err'], expired: ['Waited over a day', 'err'],
}

/** 받은 요청 한 줄 - `{ text, tone }`. 까닭(걸린 조건의 자리, 못 돈 까닭)이 뒤에 붙는다. */
export function requestWords(request) {
  const r = obj(request)
  const [label, tone] = own(OUTCOMES, str(r.outcome)) ? OUTCOMES[r.outcome] : ['Received', 'unknown']
  const why = str(r.detail) || skipWords(r.reason) || refusedWords(r.reason)
  return { tone, text: why ? `${label} · ${why}` : label }
}

/** 받은 요청의 원문 - 첫 줄, 머리글, 본문. JSON 본문은 펴서 보인다. */
export function requestText(request) {
  const r = obj(request)
  let body = str(r.body)
  try { body = JSON.stringify(JSON.parse(body), null, 2) } catch { /* JSON 이 아니거나 잘린 본문은 그대로다 */ }
  return [[r.method, r.query && `?${r.query}`].filter(Boolean).join(' '), ...Object.entries(obj(r.headers)).map(([name, value]) => `${name}: ${value}`), '',
    r.cut ? `${body}\n[cut]` : body].join('\n').trim()
}
