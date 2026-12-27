// Shared live store for orphaned account dependencies across Agent Hub, Providers, and Routines.
// Refreshes on surface mount, tab focus/visibility return, and a gentle visible-tab interval
// so changes from other windows or CLI stay up to date.
import { useEffect, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { normalizeReport } from './accountDependencyModel.js'

const POLL_MS = 30_000

const EMPTY = Object.freeze({
  ...normalizeReport(null),
  loaded: false,
})

const store = {
  state: EMPTY,
  listeners: new Set(),
  inflight: null,
  activeHooks: 0,
  cleanupGlobal: null,
}

function publish(next) {
  const prev = store.state
  if (
    prev.loaded === next.loaded
    && prev.total === next.total
    && prev.indirectTotal === next.indirectTotal
    && JSON.stringify(prev.dependencies) === JSON.stringify(next.dependencies)
    && JSON.stringify(prev.indirectDependencies) === JSON.stringify(next.indirectDependencies)
    && JSON.stringify(prev.replacementAccounts) === JSON.stringify(next.replacementAccounts)
  ) {
    return
  }
  store.state = next
  for (const fn of [...store.listeners]) fn()
}

export function refreshAccountOrphans(force = false) {
  if (!force && store.inflight) return store.inflight
  const req = api.orphanedAccountDependencies()
    .then((raw) => {
      if (store.inflight !== req) return store.state
      const next = { ...normalizeReport(raw), loaded: true }
      publish(next)
      return next
    })
    .catch(() => store.state)
    .finally(() => {
      if (store.inflight === req) store.inflight = null
    })
  store.inflight = req
  return req
}

function attachGlobalWatchers() {
  if (store.cleanupGlobal || typeof window === 'undefined') return
  const onFocus = () => {
    if (typeof document === 'undefined' || document.visibilityState !== 'hidden') {
      refreshAccountOrphans()
    }
  }
  const onVisibility = () => {
    if (document.visibilityState === 'visible') refreshAccountOrphans()
  }
  const timer = window.setInterval(() => {
    if (typeof document === 'undefined' || document.visibilityState === 'visible') {
      refreshAccountOrphans()
    }
  }, POLL_MS)
  window.addEventListener('focus', onFocus)
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibility)
  }
  store.cleanupGlobal = () => {
    window.clearInterval(timer)
    window.removeEventListener('focus', onFocus)
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisibility)
    }
    store.cleanupGlobal = null
  }
}

export function useAccountOrphans(enabled = true) {
  const state = useSyncExternalStore(
    (fn) => {
      store.listeners.add(fn)
      return () => store.listeners.delete(fn)
    },
    () => store.state,
    () => EMPTY,
  )
  useEffect(() => {
    if (!enabled) return
    store.activeHooks += 1
    attachGlobalWatchers()
    // Refresh whenever a surface showing orphans becomes active.
    refreshAccountOrphans(true)
    return () => {
      store.activeHooks = Math.max(0, store.activeHooks - 1)
      if (store.activeHooks === 0 && store.cleanupGlobal) {
        store.cleanupGlobal()
      }
    }
  }, [enabled])
  return state
}
