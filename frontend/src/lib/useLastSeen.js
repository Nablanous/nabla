// `lastSeen` 저장소를 화면에 붙이는 React 훅(D927).
// 첫 렌더에서 마지막으로 본 답을 곧바로 돌려주고, 뒤에서는 새 답을 읽어 조용히 갈아 끼운다.
import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react'
import { onConnectSignOut } from '../api.js'
import { lastSeen } from './lastSeen.js'

// Connect 로그아웃 직전에도 다른 컴퓨터의 기억을 즉시 비운다(D927)
onConnectSignOut(() => lastSeen.forgetScope('remote'))

const EMPTY = Object.freeze({ has: false, value: undefined, updatedAt: 0, loading: false, error: null })

/**
 * 기억해 둔 값을 첫 렌더에 바로 내고 뒤에서 다시 읽는다(D927).
 * `enabled` 가 거짓이거나 `key` 가 비면 읽지 않는다.
 */
export function useLastSeen(key, reader, {
  enabled = true,
  scopes = null,
  maxAgeMs = 0,
  refreshOnMount = true,
  refreshOnFocus = false,
  pollMs = 0,
  revision = 0,
  shouldDrop = null,
  store = lastSeen,
} = {}) {
  const activeKey = enabled && key ? String(key) : ''
  const readerRef = useRef(reader)
  readerRef.current = reader
  const shouldDropRef = useRef(shouldDrop)
  shouldDropRef.current = shouldDrop
  const scopesList = Array.isArray(scopes) ? scopes.filter(Boolean) : (scopes ? [scopes] : [])
  const scopeSig = scopesList.join('\0')
  const scopesRef = useRef(scopesList)
  scopesRef.current = scopesList

  const subscribe = useCallback(
    (onStoreChange) => (activeKey ? store.subscribe(activeKey, onStoreChange) : () => {}),
    [store, activeKey],
  )
  const getSnapshot = useCallback(
    () => (activeKey ? store.snapshot(activeKey) : EMPTY),
    [store, activeKey],
  )
  const snap = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)

  const runRead = useCallback((opts = {}) => {
    if (!activeKey || typeof readerRef.current !== 'function') return Promise.resolve(undefined)
    return store.read(activeKey, () => readerRef.current(), {
      scopes: scopesRef.current,
      maxAgeMs: opts.force ? 0 : (opts.maxAgeMs ?? maxAgeMs),
      force: Boolean(opts.force),
      shouldDrop: shouldDropRef.current,
    }).catch(() => undefined)
  }, [store, activeKey, maxAgeMs, scopeSig])

  const lastRevRef = useRef(revision)
  useEffect(() => {
    if (!activeKey) {
      lastRevRef.current = revision
      return undefined
    }
    const revChanged = lastRevRef.current !== revision
    lastRevRef.current = revision
    if (refreshOnMount || revChanged) {
      void runRead({ force: revChanged })
    }
    return undefined
  }, [activeKey, refreshOnMount, revision, runRead])

  useEffect(() => {
    if (!activeKey || !refreshOnFocus || typeof window === 'undefined') return undefined
    const onFocus = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      void runRead({ force: false })
    }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [activeKey, refreshOnFocus, runRead])

  useEffect(() => {
    if (!activeKey || !(pollMs > 0)) return undefined
    const id = setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      void runRead({ force: false })
    }, pollMs)
    return () => clearInterval(id)
  }, [activeKey, pollMs, runRead])

  const reload = useCallback((opts = {}) => runRead({ force: opts.force !== false }), [runRead])

  const setData = useCallback((next) => {
    if (!activeKey) return undefined
    if (typeof next === 'function') {
      return store.patch(activeKey, next, { scopes: scopesRef.current, create: true })
    }
    return store.set(activeKey, next, { scopes: scopesRef.current })
  }, [store, activeKey])

  return {
    data: snap.has ? snap.value : undefined,
    hasData: snap.has,
    updatedAt: snap.updatedAt,
    loading: Boolean(activeKey && !snap.has && !snap.error),
    refreshing: Boolean(activeKey && snap.loading),
    error: activeKey ? snap.error : null,
    reload,
    setData,
  }
}
