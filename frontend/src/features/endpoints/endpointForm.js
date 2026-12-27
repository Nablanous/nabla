// Provider endpoint 폼의 순수 로직 — 화면(`EndpointPanel.jsx`)과 시험(node)이 같은 함수를 쓴다.
//
// 서버(`backend/model_catalog.build_registration`)가 판정의 주인이다. 여기는 같은 규칙으로 **미리** 알려 주는 것뿐이다 — 키 값을
// 붙여 넣은 사람에게 서버까지 가기 전에 "이름만 적는 칸" 이라고 말하고, 값은 이 폼을 한 글자도 지나지 않게 한다(`toRequest` 는 변수 이름만 싣는다).

export const ID_RE = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/
// Windows 가 폴더 이름으로 못 쓰는 장치 이름 - 서버 `model_catalog.RESERVED_IDS` 와 같다
const RESERVED_IDS = new Set(['con', 'prn', 'aux', 'nul', ...Array.from({ length: 9 }, (_, i) => `com${i + 1}`), ...Array.from({ length: 9 }, (_, i) => `lpt${i + 1}`)])
export const KEY_NAME_RE = /^[A-Z][A-Z0-9_]{1,63}$/
const LOOPBACK = new Set(['localhost', '127.0.0.1', '::1', '[::1]'])

export const emptyModel = () => ({ model: '', label: '', context: '', input: '', cached_input: '', output: '' })
export const emptyForm = (harness = '') => ({ harness, label: '', id: '', idTouched: false, base_url: '', api_key_env: '', models: [emptyModel()] })

/** 사람이 칸에 무엇이든 적었는가 — 이름 · id · 주소 · 키 이름 · 모델 칸만 본다(하네스 고르기와 빈 모델 줄은 잃을 것이 아니다).
 *  Studio 의 Back · Studio · Close 가 떠나기 전에 묻는 근거다(D532). */
export function formTouched(form) {
  const filled = (v) => String(v ?? '').trim() !== ''
  return ['label', 'id', 'base_url', 'api_key_env'].some((k) => filled(form?.[k]))
    || (form?.models || []).some((m) => Object.values(m || {}).some(filled))
}

/** 이름(라벨)에서 id 제안 — 소문자 · 숫자 · 하이픈, 글자로 시작. */
export function suggestId(label) {
  const base = String(label || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^[^a-z]+/, '').replace(/-+$/, '').slice(0, 40)
  return base
}

/** 주소가 이 컴퓨터(루프백)인가 — 키 이름 없이 등록할 수 있는 유일한 경우다. */
export function isLoopback(url) {
  try {
    const host = new URL(String(url).trim()).hostname.toLowerCase()
    return LOOPBACK.has(host)
  } catch { return false }
}

/** 끝점 주소의 사유(영어, 화면에 뜬다). 괜찮으면 ''. 서버 `model_catalog.url_problem` 과 같은 규칙이다 - 주소에 키가 실리거나(`user:key@host` · 쿼리 · 조각)
 *  이 컴퓨터가 아닌 주소에 http 로 키가 나가는 모양을 미리 막는다. */
export function urlProblem(value) {
  const url = String(value ?? '').trim()
  if (!/^https?:\/\//i.test(url) || url.length > 500) return 'Base URL must start with http:// or https://'
  if (/[\s\x00-\x1f]/.test(url)) return 'Base URL must not contain spaces or control characters'
  if (!/^https?:\/\/[^/?#]/i.test(url)) return 'Base URL needs a host name'          // `https:///x` 는 WHATWG 파서가 슬래시를 삼켜 호스트가 있는 것처럼 읽는다
  let parts
  try { parts = new URL(url) } catch { return 'Base URL is not a valid address' }
  if (!parts.hostname) return 'Base URL needs a host name'
  if (parts.username || parts.password || /^[^/?#]*@/.test(url.replace(/^https?:\/\//i, ''))) {
    return 'Base URL must not contain credentials - put the key in the environment variable named by the key name'
  }
  if (parts.search || parts.hash || url.includes('?') || url.includes('#')) {
    return 'Base URL must not contain a query string or a fragment - put the key in the environment variable named by the key name'
  }
  if (parts.protocol === 'http:' && !isLoopback(url)) return 'An address that is not on this computer must use https:// - the key would be sent unencrypted'
  return ''
}

// 서버가 아직 규칙을 안 줬을 때(첫 읽기 전 · 옛 서버)의 최소 규칙 - 서버 판정이 정본이고 이 값은 더 엄격해도 된다
const FALLBACK_RULES = { prefixes: ['NOTIFY_', 'WAKE_', 'NABLA_', 'ANTHROPIC_', 'CLAUDE_'], names: [], python: true }
const PYTHON_RE = /^PYTHON(?:[A-Z0-9]*|_[A-Z0-9_]*)$/

/** 키 변수 **이름**에 대한 사유(영어, 화면에 뜬다). 괜찮으면 ''. 값처럼 보이는 글자(`sk-…`, 소문자, 하이픈)는 이름 규칙에서 걸린다. `rules` 는 서버가
 *  `GET /api/registry/model-catalog` 의 `key_name_rules` 로 주는 표(시스템 · Nabla · 다른 서비스의 이름) - 서버 `model_catalog.user_key_name_problem` 과 같은 판정이다. */
export function keyNameProblem(value, rules = null) {
  const v = String(value || '').trim()
  if (!v) return ''
  if (!KEY_NAME_RE.test(v)) return 'This is not a variable NAME. Write a name such as MY_GATEWAY_KEY (capital letters, digits, _) and put the key itself in your .env'
  const r = rules || FALLBACK_RULES
  if ((r.prefixes || []).some((pre) => v.toUpperCase().startsWith(pre)) || (r.names || []).includes(v) || (r.python && PYTHON_RE.test(v))) {
    return `${v} is reserved for the system, Nabla or another service's credentials - use a variable of its own for this provider's key`
  }
  return ''
}

/** 알려진 제공자의 키 변수를 그 제공자의 것이 아닌 주소에 쓰려 하는가 - 서버 `model_catalog.key_host_problem` 과 같은 판정. `keyHosts` 는 `{이름: [호스트…]}`. */
export function keyHostProblem(name, url, keyHosts = null) {
  const hosts = (keyHosts || {})[String(name || '').trim()]
  if (!hosts || !hosts.length) return ''
  let host = ''
  try { host = new URL(String(url).trim()).hostname.toLowerCase() } catch { /* 주소 문제는 urlProblem 이 말한다 */ }
  return hosts.includes(host) ? '' : `${name} holds the key of ${hosts.join(', ')}, which would be sent to ${host || 'this address'} - use a variable of its own for this endpoint's key`
}

const num = (v) => {
  const s = String(v ?? '').trim()
  if (!s) return null
  const n = Number(s)
  return Number.isFinite(n) ? n : NaN
}

/** 폼의 문제 목록(영어). 비어 있으면 보낼 수 있다. `takenIds` 는 **바꿀 수 없는** 끝점 id(내장) - 내 끝점의 id 는 다시 등록하면 교체다. */
export function formProblems(form, { takenIds = [], rules = null, keyHosts = null } = {}) {
  const out = []
  if (!form.harness) out.push('Pick a harness')
  if (!form.id) out.push('id is required')
  else if (!ID_RE.test(form.id)) out.push('id: lowercase letters, digits and - only, starting with a letter')
  else if (RESERVED_IDS.has(form.id)) out.push(`id '${form.id}' is a reserved device name on Windows - pick another id`)
  else if (takenIds.includes(form.id)) out.push(`id '${form.id}' is already taken`)
  const url = String(form.base_url || '').trim()
  const urlIssue = urlProblem(url)
  if (urlIssue) out.push(urlIssue)
  const keyProblem = keyNameProblem(form.api_key_env, rules)
  if (keyProblem) out.push(keyProblem)
  else if (!urlIssue) {
    const hostIssue = keyHostProblem(form.api_key_env, url, keyHosts)
    if (hostIssue) out.push(hostIssue)
  }
  if (!String(form.api_key_env || '').trim() && !isLoopback(url)) {
    out.push('A key variable name is required unless the address is on this computer (localhost)')
  }
  const names = form.models.map((m) => String(m.model || '').trim()).filter(Boolean)
  if (!names.length) out.push('Add at least one model')
  if (new Set(names).size !== names.length) out.push('Two models share a name')
  form.models.forEach((m, i) => {
    if (!String(m.model || '').trim()) {
      if (['label', 'context', 'input', 'cached_input', 'output'].some((k) => String(m[k] || '').trim())) out.push(`Model ${i + 1} has details but no name`)
      return
    }
    for (const k of ['input', 'cached_input', 'output']) {
      const n = num(m[k])
      if (Number.isNaN(n) || (n !== null && n < 0)) out.push(`Model ${m.model}: ${k.replace('_', ' ')} price must be a number of USD per 1M tokens, or empty`)
    }
    const c = num(m.context)
    if (Number.isNaN(c) || (c !== null && (c <= 0 || !Number.isInteger(c)))) out.push(`Model ${m.model}: context must be a whole number of tokens, or empty`)
    if ((num(m.input) === null) !== (num(m.output) === null)) out.push(`Model ${m.model}: give both input and output prices, or neither`)
  })
  return out
}

/** 서버로 보낼 본문 — 변수 **이름**만 싣는다(키 값은 이 폼에 칸이 없다). 빈 모델 줄은 뺀다. */
export function toRequest(form) {
  const models = form.models.filter((m) => String(m.model || '').trim()).map((m) => {
    const price = {}
    let any = false
    for (const k of ['input', 'cached_input', 'output']) {
      const n = num(m[k])
      price[k] = n
      if (n !== null) any = true
    }
    const ctx = num(m.context)
    return {
      model: String(m.model).trim(),
      ...(String(m.label || '').trim() ? { label: String(m.label).trim() } : {}),
      ...(ctx !== null ? { context: ctx } : {}),
      ...(any ? { price } : {}),
    }
  })
  const key = String(form.api_key_env || '').trim()
  return {
    harness: form.harness,
    id: form.id,
    label: String(form.label || '').trim() || form.id,
    base_url: String(form.base_url).trim(),
    ...(key ? { api_key_env: key } : {}),
    models,
  }
}
