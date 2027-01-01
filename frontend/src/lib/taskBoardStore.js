// Tasks(D900 · D927)의 거름과 새로 고침, 마지막으로 본 보드 목록을 `lastSeen` 메모리 저장소에 둔다.
import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react'
import { forgetLastSeenScope, lastSeen } from './lastSeen.js'
import { pollWhileVisible } from './visiblePoll.js'

let state = { project: '', revision: 0 }
const listeners = new Set()
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
const snapshot = () => state
const publish = (next) => { state = next; for (const fn of listeners) fn() }

export const useTaskQuery = () => useSyncExternalStore(subscribe, snapshot, snapshot)
export const refreshTaskBoard = () => publish({ ...state, revision: state.revision + 1 })
export const setTaskProject = (project) => publish({ ...state, project })
export const resetTaskBoard = () => {
  forgetLastSeenScope('tasks')
  publish({ project: '', revision: state.revision + 1 })
}

const EMPTY = Object.freeze({ items: Object.freeze([]), loaded: false })
const EMPTY_SNAP = Object.freeze({ has: false, value: undefined, updatedAt: 0, loading: false, error: null })
const isDenied = (error) => [401, 403, 404].includes(error?.status) || error?.body?.access_lost === true

// 다시 열면 `lastSeen` 의 마지막 답을 곧바로 쓰고, 보이는 동안 뒤에서 새로 읽는다(D927).
export function useBoardSource(active, read, ms, revision, key = '', { cacheKey = '', scopes = null } = {}) {
  const storeKey = cacheKey || (key ? `tasks:src:${key}` : '')
  const readRef = useRef(read)
  readRef.current = read
  const scopesList = Array.isArray(scopes) ? scopes.filter(Boolean) : ['tasks']
  const scopeSig = scopesList.join('\0')
  const scopesRef = useRef(scopesList)
  scopesRef.current = scopesList

  const sub = useCallback(
    (fn) => (storeKey ? lastSeen.subscribe(storeKey, fn) : () => {}),
    [storeKey],
  )
  const getSnap = useCallback(
    () => (storeKey ? lastSeen.snapshot(storeKey) : EMPTY_SNAP),
    [storeKey],
  )
  const snap = useSyncExternalStore(sub, getSnap, getSnap)

  const revRef = useRef(revision)
  useEffect(() => {
    if (!active || !storeKey) {
      revRef.current = revision
      return undefined
    }
    const revChanged = revRef.current !== revision
    revRef.current = revision
    let first = true
    const stop = pollWhileVisible(async () => {
      if (document.hidden) return
      const force = !first || revChanged
      first = false
      try {
        await lastSeen.read(storeKey, () => readRef.current(), {
          scopes: scopesRef.current,
          force,
          shouldDrop: isDenied,
        })
      } catch {
        // 오류는 snap.error 를 통해 화면으로 올라간다
      }
    }, ms)
    return () => stop()
  }, [active, storeKey, ms, revision, scopeSig])

  if (!storeKey) return EMPTY
  if (snap.has) {
    return { items: [], ...snap.value, loaded: true, ...(snap.error ? { error: snap.error } : {}) }
  }
  if (snap.error) return { ...EMPTY, loaded: true, error: snap.error }
  return EMPTY
}
