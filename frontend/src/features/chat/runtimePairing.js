// Nabla Connect(D684)의 기기 짝짓기를 Chat 의 네이티브 런타임에 맡기는 길 - 런타임 손잡이의 `connectPair` · `connectUnpair` 를 부르고 그 답을 약속으로 돌려준다.
// 순수 모듈이다(React · api.js 를 부르지 않는다): 런타임을 받는 함수(`runtime` - 선 런타임의 손잡이로 풀리는 약속)를 받아 짓는다(runtimeHost.js 가 진짜 것을 준다).
//   · 런타임이 아직 서지 않았으면 서기를 기다린다 - 그 짝짓기 열쇠가 살아 있는 동안, 길어야 `CONNECT_WAIT_MS`. 그 뒤에는 거절하고 열쇠를 붙들지 않는다.
//   · 프록시 출처는 `http://127.0.0.1:<포트>` 하나뿐이다(런타임도 같은 규칙으로 한 번 더 잰다 - runtime/apps/web/src/nabla/native/connect.ts).
//   · 같은 기기의 짝 풀기가 오면 그 기기를 기다리던 짝짓기는 걷는다.
//   · 답은 듣는 쪽(`onResult`)에도 알린다 - 요청한 환경 id(`requestedEnvironmentId`)와 함께라 Settings › Computers 가 누가 보낸 것인지 가려 실패를 한 번 알린다.

/** 런타임의 답을 기다리는 시간(ms) */
export const CONNECT_TIMEOUT_MS = 15_000
/** 런타임이 서기를 기다리는 시간의 상한(ms) - 열쇠의 남은 수명이 더 짧으면 그것이다 */
export const CONNECT_WAIT_MS = 120_000

/** `http://127.0.0.1:<port>` 만 - 경로 · 질의 · 조각 · 사용자 정보가 없다 */
export function isLoopbackProxyOrigin(origin) {
  if (typeof origin !== 'string' || !origin) return false
  let parsed
  try { parsed = new URL(origin) } catch { return false }
  if (parsed.protocol !== 'http:' || parsed.hostname !== '127.0.0.1') return false
  if (parsed.username || parsed.password || parsed.pathname !== '/' || parsed.search || parsed.hash) return false
  const port = Number(parsed.port)
  if (!parsed.port || !Number.isInteger(port) || port < 1 || port > 65535) return false
  return parsed.origin === origin
}

function expiryMs(expiresAt) {
  if (expiresAt == null || expiresAt === '') return null
  if (typeof expiresAt === 'number' && Number.isFinite(expiresAt)) return expiresAt > 1e12 ? expiresAt : expiresAt * 1000
  if (typeof expiresAt === 'string' && expiresAt.trim()) {
    const asNumber = Number(expiresAt.trim())
    if (Number.isFinite(asNumber)) return asNumber > 1e12 ? asNumber : asNumber * 1000
    const parsed = Date.parse(expiresAt.trim())
    return Number.isNaN(parsed) ? null : parsed
  }
  return null
}

/** 런타임을 기다릴 수 있는 시간 - `min(CONNECT_WAIT_MS, expiresAt - now)`, 이미 지났으면 0 */
export function pairingWaitMs(expiresAt, nowMs = Date.now()) {
  const at = expiryMs(expiresAt)
  if (at === null) return CONNECT_WAIT_MS
  const left = Math.floor(at - nowMs)
  return left <= 0 ? 0 : Math.min(CONNECT_WAIT_MS, left)
}

const text = (v, max) => (typeof v === 'string' && v.trim().length > 0 && v.length <= max ? v.trim() : null)

function codedError(localCode, message) {
  const err = new Error(message)
  err.localCode = localCode
  return err
}

function within(promise, ms, message) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(codedError('chat_timeout', message)), Math.max(0, ms))
    promise.then(resolve, reject).finally(() => clearTimeout(timer))
  })
}

/**
 * `{ pair, unpair, onResult }` - `runtime()` 은 선 런타임의 손잡이로 풀리는 약속을 돌려준다(아직 서지 못했으면 거절한다). `retryMs` 는 서지 못한 런타임을 다시 부르는 간격이다.
 */
export function connectPairing({ runtime, now = () => Date.now(), retryMs = 1000 }) {
  const listeners = new Set()
  const waiting = new Map()          // environmentId → 걷는 함수
  const tell = (result) => { for (const fn of [...listeners]) { try { fn(result) } catch { /* 듣는 쪽의 오류는 무시한다 */ } } }

  // 런타임이 설 때까지 다시 부른다 - 기한을 넘거나 걷히면 거절한다
  const ready = (waitMs, environmentId) => new Promise((resolve, reject) => {
    const deadline = now() + waitMs
    let timer = 0
    let done = false
    const finish = (fn, value) => {
      if (done) return
      done = true
      clearTimeout(timer)
      if (environmentId) waiting.delete(environmentId)
      fn(value)
    }
    if (environmentId) waiting.set(environmentId, () => finish(reject, codedError('pairing_cancelled', 'Device pairing cancelled before Chat loaded')))
    const attempt = () => {
      runtime().then((handle) => finish(resolve, handle), () => {
        if (done) return
        const left = deadline - now()
        if (left <= retryMs) finish(reject, codedError('chat_not_ready', 'Chat did not load in time for device pairing'))
        else timer = setTimeout(attempt, retryMs)
      })
    }
    timer = setTimeout(() => finish(reject, codedError('chat_not_ready', 'Chat did not load in time for device pairing')), Math.max(0, waitMs))
    attempt()
  })

  async function pair({ proxyOrigin, credential, label, environmentId, expiresAt, queueTtlMs, shouldPair } = {}) {
    const id = text(environmentId, 256)
    const secret = text(credential, 4096)
    if (!isLoopbackProxyOrigin(proxyOrigin) || !secret || !id) throw new Error('Invalid device pairing details')
    const credentialMs = expiresAt != null && expiresAt !== '' ? pairingWaitMs(expiresAt, now()) : CONNECT_WAIT_MS
    const waitMs = queueTtlMs != null ? Math.min(Number(queueTtlMs) || 0, credentialMs) : credentialMs
    if (waitMs <= 0) throw codedError('credential_expired', 'Device pairing credential has already expired')
    const handle = await ready(waitMs, id)
    // 기다리는 사이 Chat이 이미 아는 서버를 읽었거나 프록시가 바뀌었을 수 있다.
    if (shouldPair && !(await shouldPair(handle))) return
    const name = typeof label === 'string' && label.trim() ? label.trim().slice(0, 200) : id
    const answer = await within(handle.connectPair({ proxyOrigin, credential: secret, label: name, environmentId: id }),
      CONNECT_TIMEOUT_MS, 'Chat did not respond to the device pairing request')
    // 런타임도 기대한 id 로 재지만(`expectedEnvironmentId`) 다른 PC 를 짝지었다는 답은 여기서 한 번 더 막는다 - 그 id 로 Chat 을 열면 첫 메시지가 엉뚱한 PC 로 간다
    const wrongEnvironment = Boolean(answer?.ok && answer.environmentId !== id)
    const result = wrongEnvironment
      ? { ok: false, localCode: 'wrong_environment', error: 'Chat paired a different computer than the one requested' }
      : { ...answer, localCode: undefined }
    tell({ type: 'pair', ...result, requestedEnvironmentId: id })
    if (!result?.ok) {
      throw wrongEnvironment
        ? codedError('wrong_environment', result.error)
        : new Error(result?.error || 'Could not pair device with Chat')
    }
    return result
  }

  async function unpair({ environmentId, queueTtlMs } = {}) {
    const id = text(environmentId, 256)
    if (!id) throw new Error('Invalid device unpair details')
    waiting.get(id)?.()
    const handle = await ready(queueTtlMs != null ? Math.min(Number(queueTtlMs) || 0, CONNECT_WAIT_MS) : CONNECT_WAIT_MS)
    const answer = await within(handle.connectUnpair({ environmentId: id }), CONNECT_TIMEOUT_MS,
      'Chat did not respond to the device unpair request')
    const result = { ...answer, localCode: undefined }
    tell({ type: 'unpair', ...result, requestedEnvironmentId: id })
    if (!result?.ok) throw new Error(result?.error || 'Could not unpair device from Chat')
    return result
  }

  function onResult(fn) {
    if (typeof fn !== 'function') return () => {}
    listeners.add(fn)
    return () => listeners.delete(fn)
  }

  return { pair, unpair, onResult }
}
