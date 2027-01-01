// 화면이 마지막으로 본 답을 메모리에만 쥐는 작은 저장소(D927).
// React · DOM · api 를 부르지 않아 노드 시험이 그대로 잰다. 저장소·파일에는 절대 적지 않고, 로그아웃·사용자 전환·접근 상실 때 비운다.

const EMPTY_SNAPSHOT = Object.freeze({ has: false, value: undefined, updatedAt: 0, loading: false, error: null })

function normalizeScopes(scopes) {
  if (!scopes) return []
  const list = Array.isArray(scopes) ? scopes : [scopes]
  const out = []
  for (const item of list) {
    if (typeof item === 'string' && item && !out.includes(item)) out.push(item)
  }
  return out
}

/**
 * 한도 있는 메모리 SWR 저장소 하나를 만든다(D927).
 * 키마다 진행 중인 읽기는 하나만 두고, 비운 뒤 늦게 돌아온 옛 답은 받지 않는다.
 */
export function createLastSeenStore({ maxEntries = 200, now = () => Date.now() } = {}) {
  const limit = Math.max(1, Number(maxEntries) || 200)
  const entries = new Map()          // key -> { value, updatedAt, scopes: Set<string> }
  const errors = new Map()           // key -> { error, scopes: Set<string> }
  const inflight = new Map()         // key -> { promise, seq, scopes: Set<string> }
  const snapshots = new Map()        // key -> frozen snapshot object
  const subs = new Map()             // key -> Set<fn>
  const forgetListeners = new Set()  // Set<fn>
  const keyFloors = new Map()        // key -> seq
  const scopeFloors = new Map()      // scope -> seq
  const latestWrite = new Map()      // key -> seq
  let clock = 0
  let allFloor = 0

  function isForgotten(key, scopeList, seq) {
    if (seq <= allFloor) return true
    if (seq <= (keyFloors.get(key) || 0)) return true
    for (const scope of scopeList) {
      if (seq <= (scopeFloors.get(scope) || 0)) return true
    }
    return false
  }

  function buildSnapshot(key) {
    const entry = entries.get(key)
    const errRec = errors.get(key)
    const active = inflight.has(key)
    if (!entry && !errRec && !active) {
      snapshots.delete(key)
      return EMPTY_SNAPSHOT
    }
    const prev = snapshots.get(key)
    const has = Boolean(entry)
    const value = entry ? entry.value : undefined
    const updatedAt = entry ? entry.updatedAt : 0
    const error = errRec ? errRec.error : null
    if (
      prev &&
      prev.has === has &&
      Object.is(prev.value, value) &&
      prev.updatedAt === updatedAt &&
      prev.loading === active &&
      Object.is(prev.error, error)
    ) {
      return prev
    }
    const next = Object.freeze({ has, value, updatedAt, loading: active, error })
    snapshots.set(key, next)
    return next
  }

  function emitKey(key) {
    buildSnapshot(key)
    const listeners = subs.get(key)
    if (!listeners || listeners.size === 0) return
    for (const fn of [...listeners]) fn()
  }

  function emitForget(event) {
    for (const fn of [...forgetListeners]) {
      try { fn(event) } catch { /* ignore listener errors */ }
    }
  }

  function touchLru(key, entry) {
    entries.delete(key)
    entries.set(key, entry)
    while (entries.size > limit) {
      const oldest = entries.keys().next().value
      if (oldest === undefined) break
      entries.delete(oldest)
      errors.delete(oldest)
      if (!inflight.has(oldest)) emitKey(oldest)
    }
  }

  function has(key) {
    return Boolean(key) && entries.has(key)
  }

  function get(key) {
    if (!key) return undefined
    const entry = entries.get(key)
    if (!entry) return undefined
    entries.delete(key)
    entries.set(key, entry)
    return entry.value
  }

  function peek(key) {
    if (!key) return undefined
    return entries.get(key)?.value
  }

  function updatedAt(key) {
    if (!key) return 0
    return entries.get(key)?.updatedAt || 0
  }

  function snapshot(key) {
    if (!key) return EMPTY_SNAPSHOT
    return snapshots.get(key) || buildSnapshot(key)
  }

  function set(key, value, { scopes } = {}) {
    if (!key) return value
    const prev = entries.get(key)
    const mergedScopes = new Set(prev ? prev.scopes : [])
    for (const scope of normalizeScopes(scopes)) mergedScopes.add(scope)
    latestWrite.set(key, ++clock)
    errors.delete(key)
    touchLru(key, { value, updatedAt: now(), scopes: mergedScopes })
    emitKey(key)
    return value
  }

  function patch(key, updater, { scopes, create = false } = {}) {
    if (!key || typeof updater !== 'function') return undefined
    const had = entries.has(key)
    if (!had && !create) return undefined
    const next = updater(had ? entries.get(key).value : undefined)
    if (next === undefined) return undefined
    return set(key, next, { scopes })
  }

  function read(key, reader, { scopes, force = false, maxAgeMs = 0, shouldDrop = null } = {}) {
    if (!key || typeof reader !== 'function') return Promise.resolve(undefined)
    const scopeList = normalizeScopes(scopes)
    const existing = entries.get(key)
    if (!force && maxAgeMs > 0 && existing && now() - existing.updatedAt < maxAgeMs) {
      return Promise.resolve(existing.value)
    }
    const active = inflight.get(key)
    if (!force && active) {
      for (const scope of scopeList) active.scopes.add(scope)
      return active.promise
    }
    const seq = ++clock
    const scopeSet = new Set(scopeList)
    if (existing) for (const scope of existing.scopes) scopeSet.add(scope)
    const record = { promise: null, seq, scopes: scopeSet }
    let rawPromise
    try {
      rawPromise = Promise.resolve(reader())
    } catch (syncErr) {
      rawPromise = Promise.reject(syncErr)
    }
    const promise = rawPromise
      .then((value) => {
        if (inflight.get(key) === record) inflight.delete(key)
        const allScopes = [...record.scopes]
        if (isForgotten(key, allScopes, seq)) {
          emitKey(key)
          return value
        }
        if (seq < (latestWrite.get(key) || 0)) {
          emitKey(key)
          return entries.get(key)?.value ?? value
        }
        latestWrite.set(key, seq)
        errors.delete(key)
        touchLru(key, { value, updatedAt: now(), scopes: new Set(allScopes) })
        emitKey(key)
        return value
      })
      .catch((err) => {
        if (inflight.get(key) === record) inflight.delete(key)
        const allScopes = [...record.scopes]
        if (isForgotten(key, allScopes, seq)) {
          emitKey(key)
          throw err
        }
        const drop = typeof shouldDrop === 'function' ? shouldDrop(err) : false
        if (typeof drop === 'string' && drop) {
          forgetScope(drop)
        } else if (drop) {
          entries.delete(key)
        }
        errors.set(key, { error: err, scopes: new Set(allScopes) })
        emitKey(key)
        throw err
      })
    record.promise = promise
    inflight.set(key, record)
    emitKey(key)
    return promise
  }

  function forgetKey(key) {
    if (!key) return
    keyFloors.set(key, ++clock)
    entries.delete(key)
    errors.delete(key)
    inflight.delete(key)
    emitKey(key)
    emitForget({ type: 'key', key })
  }

  function forgetScope(scope) {
    if (!scope) return
    scopeFloors.set(scope, ++clock)
    const affected = new Set()
    for (const [key, entry] of [...entries]) {
      if (entry.scopes.has(scope)) { entries.delete(key); affected.add(key) }
    }
    for (const [key, errRec] of [...errors]) {
      if (errRec.scopes.has(scope)) { errors.delete(key); affected.add(key) }
    }
    for (const [key, active] of [...inflight]) {
      if (active.scopes.has(scope)) { inflight.delete(key); affected.add(key) }
    }
    for (const key of affected) emitKey(key)
    emitForget({ type: 'scope', scope })
  }

  function forgetPrefix(prefix) {
    if (!prefix) return
    const floor = ++clock
    const affected = new Set()
    for (const key of [...entries.keys()]) {
      if (key.startsWith(prefix)) { entries.delete(key); keyFloors.set(key, floor); affected.add(key) }
    }
    for (const key of [...errors.keys()]) {
      if (key.startsWith(prefix)) { errors.delete(key); keyFloors.set(key, floor); affected.add(key) }
    }
    for (const key of [...inflight.keys()]) {
      if (key.startsWith(prefix)) { inflight.delete(key); keyFloors.set(key, floor); affected.add(key) }
    }
    for (const key of affected) emitKey(key)
    emitForget({ type: 'prefix', prefix })
  }

  function forgetAll() {
    allFloor = ++clock
    const affected = new Set([
      ...entries.keys(),
      ...errors.keys(),
      ...inflight.keys(),
      ...subs.keys(),
    ])
    entries.clear()
    errors.clear()
    inflight.clear()
    latestWrite.clear()
    keyFloors.clear()
    scopeFloors.clear()
    for (const key of affected) emitKey(key)
    emitForget({ type: 'all' })
  }

  function subscribe(key, fn) {
    if (!key || typeof fn !== 'function') return () => {}
    let setForKey = subs.get(key)
    if (!setForKey) {
      setForKey = new Set()
      subs.set(key, setForKey)
    }
    setForKey.add(fn)
    return () => {
      setForKey.delete(fn)
      if (setForKey.size === 0) subs.delete(key)
    }
  }

  function onForget(fn) {
    if (typeof fn !== 'function') return () => {}
    forgetListeners.add(fn)
    return () => forgetListeners.delete(fn)
  }

  return {
    has,
    get,
    peek,
    updatedAt,
    snapshot,
    set,
    patch,
    read,
    forgetKey,
    forgetScope,
    forgetPrefix,
    forgetAll,
    subscribe,
    onForget,
    size: () => entries.size,
    keys: () => [...entries.keys()],
    inFlightCount: () => inflight.size,
  }
}

export const lastSeen = createLastSeenStore({ maxEntries: 200 })

export const forgetAllLastSeen = () => lastSeen.forgetAll()
export const forgetLastSeenScope = (scope) => lastSeen.forgetScope(scope)
export const forgetLastSeenKey = (key) => lastSeen.forgetKey(key)
export const forgetLastSeenPrefix = (prefix) => lastSeen.forgetPrefix(prefix)
export const onForgetLastSeen = (fn) => lastSeen.onForget(fn)

/** 브라우저 인증·접근 이벤트를 저장소 비우기에 한 자리로 묶는다(D927). */
export function bindLastSeenEvents(store = lastSeen, target = typeof window !== 'undefined' ? window : null) {
  if (!target || typeof target.addEventListener !== 'function') return () => {}
  const onAuthRequired = () => store.forgetAll()
  const onConnectAuth = () => store.forgetScope('remote')
  const onAccessVersion = () => store.forgetScope('org')
  const onAccessLost = (event) => {
    const detail = event?.detail || {}
    if (detail.deviceId) store.forgetScope(`computer:${detail.deviceId}`)
    if (detail.orgId) store.forgetScope(`org:${detail.orgId}`)
    if (!detail.deviceId && !detail.orgId) store.forgetScope('org')
  }
  target.addEventListener('nabla:auth-required', onAuthRequired)
  target.addEventListener('nabla:connect-auth-changed', onConnectAuth)
  target.addEventListener('nabla:access-lost', onAccessLost)
  target.addEventListener('nabla:access-version', onAccessVersion)
  return () => {
    target.removeEventListener('nabla:auth-required', onAuthRequired)
    target.removeEventListener('nabla:connect-auth-changed', onConnectAuth)
    target.removeEventListener('nabla:access-lost', onAccessLost)
    target.removeEventListener('nabla:access-version', onAccessVersion)
  }
}

bindLastSeenEvents(lastSeen)
