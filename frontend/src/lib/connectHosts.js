// Shared Nabla Connect host store used by HostSelector pills across Agent Hub, Workspace,
// Routines, and RuntimeChat auto-pairing.
import { useEffect, useState } from 'react'
import { connectApi } from '../api.js'
import { pairConnectDevice, runtimeHandleNow } from '../features/chat/runtimeHost.js'
import { openPlace } from '../features/engine-chat/placeOpener.js'
import { CONNECT_AUTH_CHANGED } from './connectAccount.js'

const PIN_KEY = 'nabla.connect.pinnedHostId'
const SELECTED_KEY = 'nabla.connect.selectedHostId'
const FOCUS_REFRESH_MS = 20_000

function readStored(key) {
  try {
    const val = typeof localStorage !== 'undefined' ? localStorage.getItem(key) : null
    return typeof val === 'string' && val.trim() ? val.trim() : null
  } catch {
    return null
  }
}

function writeStored(key, value) {
  try {
    if (typeof localStorage === 'undefined') return
    if (value) localStorage.setItem(key, value)
    else localStorage.removeItem(key)
  } catch {
    // ignore storage quota / private mode failures
  }
}

const state = {
  loaded: false,
  signedIn: false,
  status: null,
  hosts: [],
  pinnedId: readStored(PIN_KEY),
  selectedId: readStored(SELECTED_KEY),
  connectingId: null,
  error: null,
  lastRead: 0,
  inFlight: null,
  subs: new Set(),
}

function snapshot() {
  const hosts = state.hosts
  const activeId =
    (state.selectedId && hosts.some((h) => h.id === state.selectedId) ? state.selectedId : null) ||
    (state.pinnedId && hosts.some((h) => h.id === state.pinnedId) ? state.pinnedId : null) ||
    hosts.find((h) => h.isSelf)?.id ||
    hosts[0]?.id ||
    null
  return {
    loaded: state.loaded,
    signedIn: state.signedIn,
    status: state.status,
    hosts,
    pinnedId: state.pinnedId,
    selectedId: activeId,
    connectingId: state.connectingId,
    error: state.error,
  }
}

function emit() {
  const snap = snapshot()
  for (const fn of [...state.subs]) fn(snap)
}

function normalizeHosts(status, devicesDoc) {
  const list = []
  const seen = new Set()
  const td = status?.this_device
  if (td && td.device_id) {
    seen.add(td.device_id)
    list.push({
      id: td.device_id,
      deviceId: td.device_id,
      environmentId: td.environment_id || td.engine_environment_id || null,
      label: td.name || 'This computer',
      platform: td.platform || '',
      isSelf: true,
      online: true,
      connected: true,
      relayOnline: td.relay_online === true,
      hostEnabled: Boolean(td.host_enabled),
      transport: td.tunnel_connected ? 'relay_e2ee' : 'local',
      localProxyOrigin: null,
    })
  }
  const rawDevices = Array.isArray(devicesDoc?.devices) ? devicesDoc.devices : []
  for (const dev of rawDevices) {
    const id = dev?.device_id
    if (!id || seen.has(id) || dev?.is_self) continue
    seen.add(id)
    list.push({
      id,
      deviceId: id,
      environmentId: dev.environment_id || dev.engine_environment_id || null,
      label: dev.name || id,
      platform: dev.platform || '',
      isSelf: false,
      online: Boolean(dev.online || dev.connected),
      connected: Boolean(dev.connected),
      relayOnline: dev.relay_online === true,
      hostEnabled: true,
      transport: dev.transport || null,
      localProxyOrigin: dev.local_proxy_origin || null,
      lastSeenAt: dev.last_seen_at || null,
    })
  }
  const pin = state.pinnedId
  list.sort((a, b) => {
    const aPin = a.id === pin ? 1 : 0
    const bPin = b.id === pin ? 1 : 0
    if (aPin !== bPin) return bPin - aPin
    if (a.isSelf !== b.isSelf) return a.isSelf ? -1 : 1
    if (a.connected !== b.connected) return a.connected ? -1 : 1
    if (a.online !== b.online) return a.online ? -1 : 1
    return a.label.localeCompare(b.label)
  })
  return list
}

export async function refreshConnectHosts({ force = false } = {}) {
  if (state.inFlight && !force) return state.inFlight
  const run = (async () => {
    state.lastRead = Date.now()
    try {
      const status = await connectApi.getStatus()
      state.status = status
      state.signedIn = Boolean(status?.signed_in)
      let devicesDoc = { devices: [] }
      if (state.signedIn) {
        try {
          devicesDoc = await connectApi.listDevices()
        } catch {
          devicesDoc = { devices: [] }
        }
      }
      state.hosts = normalizeHosts(status, devicesDoc)
      state.loaded = true
      state.error = null
    } catch (err) {
      state.loaded = true
      state.error = err?.message || null
    } finally {
      if (state.inFlight === run) state.inFlight = null
      emit()
    }
    return snapshot()
  })()
  state.inFlight = run
  return run
}

export function setPinnedHostId(hostId) {
  const next = state.pinnedId === hostId ? null : (hostId || null)
  state.pinnedId = next
  writeStored(PIN_KEY, next)
  if (state.status) {
    state.hosts = [...state.hosts].sort((a, b) => {
      const aPin = a.id === next ? 1 : 0
      const bPin = b.id === next ? 1 : 0
      if (aPin !== bPin) return bPin - aPin
      if (a.isSelf !== b.isSelf) return a.isSelf ? -1 : 1
      if (a.connected !== b.connected) return a.connected ? -1 : 1
      if (a.online !== b.online) return a.online ? -1 : 1
      return a.label.localeCompare(b.label)
    })
  }
  emit()
}

export function setSelectedHostId(hostId) {
  state.selectedId = hostId || null
  writeStored(SELECTED_KEY, state.selectedId)
  emit()
}

/**
 * Connects a remote sibling computer and pairs it into Chat's runtime catalog when approved.
 * Returns `{ status: 'connected' | 'approval_required' | 'error', ... }`.
 */
export async function connectSiblingHost(host) {
  if (!host || host.isSelf) return { status: 'connected', host }
  state.connectingId = host.deviceId
  emit()
  try {
    const res = await connectApi.connectDevice(host.deviceId)
    if (res?.status === 'connected' && res.proxy_origin && res.credential && res.environment_id) {
      try {
        await pairConnectDevice({
          proxyOrigin: res.proxy_origin,
          credential: res.credential,
          label: res.name || host.label,
          environmentId: res.environment_id,
          expiresAt: res.expires_at,
        })
      } catch {
        // Pairing retries automatically when Chat runtime loads
      }
      setSelectedHostId(host.deviceId)
      await refreshConnectHosts({ force: true })
      return { status: 'connected', environmentId: res.environment_id, label: res.name || host.label }
    }
    if (res?.status === 'approval_required') {
      return {
        status: 'approval_required',
        verificationCode: res.verification_code || '',
        approvalId: res.approval_id || '',
      }
    }
    return { status: 'error', error: 'Could not connect to that computer' }
  } catch (err) {
    return { status: 'error', error: err?.message || 'Could not connect to that computer' }
  } finally {
    state.connectingId = null
    emit()
  }
}

/**
 * Silently pairs any Connect remote devices that are ALREADY connected (proxy active on loopback)
 * into the live Chat runtime without triggering approval prompts on unapproved devices.
 */
let lastAutoSyncAt = 0
export async function syncConnectedHostsToRuntime({ force = false } = {}) {
  const now = Date.now()
  if (!force && now - lastAutoSyncAt < 8_000) return
  lastAutoSyncAt = now
  const snap = await refreshConnectHosts({ force })
  if (!snap.signedIn) return
  const handle = runtimeHandleNow()
  const known = new Set(
    typeof handle?.listEnvironments === 'function' ? handle.listEnvironments() : [],
  )
  const candidates = snap.hosts.filter(
    (h) => !h.isSelf && h.connected && h.environmentId && h.localProxyOrigin && !known.has(h.environmentId),
  )
  for (const host of candidates) {
    try {
      const res = await connectApi.connectDevice(host.deviceId)
      if (res?.status === 'connected' && res.proxy_origin && res.credential && res.environment_id) {
        await pairConnectDevice({
          proxyOrigin: res.proxy_origin,
          credential: res.credential,
          label: res.name || host.label,
          environmentId: res.environment_id,
          expiresAt: res.expires_at,
          queueTtlMs: 15_000,
        })
      }
    } catch {
      // Best effort: never disrupt Chat startup if a remote host just went offline
    }
  }
}

export function openConnectSettings() {
  openPlace({ place: 'settings', section: 'connect' })
}

function onFocus() {
  if (Date.now() - state.lastRead >= FOCUS_REFRESH_MS) {
    void refreshConnectHosts()
  }
}

function onAuthChanged() {
  void refreshConnectHosts({ force: true })
}

function subscribe(fn) {
  if (state.subs.size === 0 && typeof window !== 'undefined') {
    window.addEventListener(CONNECT_AUTH_CHANGED, onAuthChanged)
    window.addEventListener('focus', onFocus)
  }
  state.subs.add(fn)
  return () => {
    state.subs.delete(fn)
    if (state.subs.size > 0 || typeof window === 'undefined') return
    window.removeEventListener(CONNECT_AUTH_CHANGED, onAuthChanged)
    window.removeEventListener('focus', onFocus)
  }
}

export function useConnectHosts(enabled = true) {
  const [snap, setSnap] = useState(() => snapshot())
  useEffect(() => {
    if (!enabled) return undefined
    setSnap(snapshot())
    const unsub = subscribe(setSnap)
    if (!state.loaded || Date.now() - state.lastRead >= FOCUS_REFRESH_MS) {
      void refreshConnectHosts()
    }
    return unsub
  }, [enabled])
  return snap
}
