// Shared Nabla Connect host store used by HostSelector pills across Agent Hub, Workspace,
// Routines, and RuntimeChat auto-pairing.
import { useEffect, useState } from 'react'
import { connectApi } from '../api.js'
import { pairConnectDevice, runtimeHandleNow } from '../features/chat/runtimeHost.js'
import { openPlace } from '../features/engine-chat/placeOpener.js'
import { CONNECT_AUTH_CHANGED } from './connectAccount.js'
import { forgetLastSeenScope } from './lastSeen.js'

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

const UNREAD = Object.freeze({ loaded: false, refused: false, signedIn: false, status: null, devices: null, devicesOf: null, hosts: Object.freeze([]), error: null, lastRead: 0, inFlight: null })
const state = {
  ...UNREAD,
  pinnedId: readStored(PIN_KEY),
  selectedId: readStored(SELECTED_KEY),
  connectingId: null,
  turn: 0,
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
    refused: state.refused,
    listed: state.devices !== null,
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
      autoConnect: dev.auto_connect === true && dev.online === true,
      relayOnline: dev.relay_online === true,
      hostEnabled: true,
      transport: dev.transport || null,
      reason: dev.reason_code || null,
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
  const turn = ++state.turn
  const run = (async () => {
    state.lastRead = Date.now()
    let read
    try {
      const status = await connectApi.getStatus()
      const signedIn = Boolean(status?.signed_in)
      const devicesOf = signedIn ? status.account?.user_id || status.account?.email || 'signed in' : null
      // A list that could not be read is not an empty one: this account's computers stay as they were read last
      const last = state.devicesOf === devicesOf ? state.devices : null
      const devices = signedIn ? await connectApi.listDevices().catch(() => last) : null
      read = { status, signedIn, devices, devicesOf, hosts: normalizeHosts(status, devices), refused: false, error: null }
    } catch (err) {
      // This session may not read it at all, which asking again does not change
      const refused = err?.status === 403 || err?.status === 404
      read = { ...(refused ? UNREAD : {}), refused, error: err?.message || null }
    }
    // A later read knows better, and one from before the account changed belongs to the last account
    if (turn !== state.turn) return state.inFlight || snapshot()
    if (read.devicesOf !== undefined && read.devicesOf !== state.devicesOf) {
      resumes.clear()
      paired.clear()
      // Connect 계정이 바뀌면 이전 계정의 다른 컴퓨터 기억을 비운다(D927)
      forgetLastSeenScope('remote')
    }
    const prevHosts = state.hosts
    Object.assign(state, read, { loaded: true, inFlight: null })
    for (const prev of prevHosts) {
      if (prev.isSelf || !prev.connected) continue
      const stillConnected = state.hosts.some((h) => h.deviceId === prev.deviceId && h.connected)
      if (!stillConnected) forgetLastSeenScope(`computer:${prev.deviceId}`)
    }
    for (const [id, proxy] of paired) {
      if (!state.hosts.some((h) => h.deviceId === id && sameProxy(h, proxy))) paired.delete(id)
    }
    emit()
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
 * `select: false` leaves the computer the pills share as it is, and does not wait for Chat.
 * Returns `{ status: 'connected' | 'approval_required' | 'error', ... }`.
 */
export async function connectSiblingHost(host, { select = true } = {}) {
  if (!host || host.isSelf) return { status: 'connected', host }
  state.connectingId = host.deviceId
  emit()
  try {
    const res = await connectApi.connectDevice(host.deviceId, { manual: true })
    if (res?.status === 'connected') resumes.delete(host.deviceId)          // 앞서 거절한 답은 이제 옛 답이다
    if (res?.status === 'connected' && res.proxy_origin && res.credential && res.environment_id) {
      const proxy = rememberProxy(host.deviceId, res)
      const pairing = pairConnectDevice({
        proxyOrigin: res.proxy_origin,
        credential: res.credential,
        label: res.name || host.label,
        environmentId: res.environment_id,
        expiresAt: res.expires_at,
      }).catch(() => { if (paired.get(host.deviceId) === proxy) paired.delete(host.deviceId) })
      if (select) {
        await pairing
        setSelectedHostId(host.deviceId)
      }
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

// 프록시는 같은 포트를 다시 쓸 수 있다. 목록에서 연결이 끊긴 때에도 짝지은 기록을 걷는다.
const paired = new Map()
const sameProxy = (host, proxy) => host.connected && host.localProxyOrigin === proxy.origin && host.environmentId === proxy.environmentId
const canPair = (id, proxy) => state.hosts.some((h) => h.deviceId === id && h.autoConnect && sameProxy(h, proxy))
const rememberProxy = (id, res) => {
  const proxy = { origin: res.proxy_origin, environmentId: res.environment_id }
  paired.set(id, proxy)
  return proxy
}
// 이 프록시와 짝지으면 Chat 에서 무엇이 달라지는가 - 처음 보는 서버면 add, 주소가 바뀌었거나 로그인이 거절된 서버면 renew, 사람이 끈 서버와 멀쩡한 서버는 none
const pairingNeed = async (proxy, handle = runtimeHandleNow()) => handle ? handle.pairingNeed(proxy.environmentId, proxy.origin) : 'add'
const resumes = new Map()
const RESUME_MS = 30_000
// 승인하지 않았거나 옛 판인 컴퓨터는 곧 다시 물어도 같은 답이다
const REFUSED_MS = 300_000
const REFUSED = new Set(['client_not_approved', 'approval_denied', 'remote_access_needed', 'update_needed', 'device_disconnected'])

// 여러 화면이 한 컴퓨터를 보더라도 기존 승인은 한 번만 확인한다. 옛 서버의 일반 연결로 물러나지 않는다.
export function resumeSiblingHost(host) {
  if (host.connected || !host.autoConnect || host.isSelf || !state.signedIn || document.hidden) return
  const account = state.devicesOf
  const id = host.deviceId
  const last = resumes.get(id)
  if (last?.account === account && Date.now() - last.at < (last.refused ? REFUSED_MS : RESUME_MS)) return last.work
  const entry = { account, at: Date.now() }
  resumes.set(id, entry)
  entry.work = connectApi.resumeDevice(id).then(async (res) => {
    if (resumes.get(id) !== entry || account !== state.devicesOf || res?.status !== 'connected') return
    const proxy = res.proxy_origin && res.environment_id ? rememberProxy(id, res) : null
    await refreshConnectHosts({ force: true })
    if (!proxy || resumes.get(id) !== entry || account !== state.devicesOf) return
    await pairProxy(host, proxy, res)
  }).catch((err) => {
    const code = err?.body?.error?.code || err?.code
    entry.refused = REFUSED.has(code)
    return code
  })
  return entry.work
}

async function pairProxy(host, proxy, res) {
  const id = host.deviceId
  const current = () => paired.get(id) === proxy
  // 기다리는 사이 Chat 이 저장한 서버를 읽었거나 프록시가 바뀌었을 수 있다
  const wanted = async (handle) => current() && (await pairingNeed(proxy, handle)) !== 'none' && current() && canPair(id, proxy)
  let done = null
  try {
    if (res.credential && await wanted()) {
      done = await pairConnectDevice({
        shouldPair: wanted, proxyOrigin: proxy.origin, credential: res.credential, label: res.name || host.label,
        environmentId: proxy.environmentId, expiresAt: res.expires_at, queueTtlMs: 15_000,
      })
    }
  } catch (err) {
    // Chat 이 서지 않았으면 열쇠를 쓰지 않았다. 다른 실패를 곧바로 되풀이하면 상대 엔진에 30일짜리 로그인이 쌓인다
    if (err?.localCode !== 'chat_not_ready') { proxy.retryAt = Date.now() + REFUSED_MS; return }
  }
  // 짝짓지 않았으면 다음에 읽을 때 다시 본다
  if (!done && current()) paired.delete(id)
}

// D887: Chat 은 이어진 프록시마다 한 번 짝짓는다. 처음 보는 서버도 자동 연결을 허용한 때만 묻는다.
export async function syncConnectedHostsToRuntime(hosts) {
  if (!state.signedIn || hosts !== state.hosts || document.hidden) return
  const account = state.devicesOf
  await Promise.all(hosts.map(async (host) => {
    const { deviceId, environmentId, localProxyOrigin: origin } = host
    if (host.isSelf || !host.connected || !host.autoConnect || !environmentId || !origin) return
    const free = () => {
      const last = paired.get(deviceId)
      return state.connectingId !== deviceId && (!last || last.retryAt <= Date.now())
    }
    const proxy = { origin, environmentId }
    const need = free() ? await pairingNeed(proxy) : 'none'
    if (need === 'none' || !free() || document.hidden || account !== state.devicesOf) return
    if (!canPair(deviceId, proxy)) return
    paired.set(deviceId, proxy)
    try {
      const res = await (need === 'add' ? connectApi.pairDevice(deviceId) : connectApi.resumeDevice(deviceId))
      if (paired.get(deviceId) !== proxy || res?.status !== 'connected') return
      if (res.environment_id !== environmentId || res.proxy_origin !== origin) return
      await pairProxy(host, proxy, res)
    } catch {
      proxy.retryAt = Date.now() + REFUSED_MS
    }
  }))
}

export function openConnectSettings() {
  openPlace({ place: 'settings', section: 'connect' })
}

function onFocus() {
  if (Date.now() - state.lastRead >= FOCUS_REFRESH_MS) {
    void refreshConnectHosts()
  }
}

// Signing in or out is heard even while nobody is looking, so that whoever looks next does not start from the last account's computers
function onAuthChanged() {
  resumes.clear()
  paired.clear()
  Object.assign(state, UNREAD, { turn: state.turn + 1 })
  emit()
  if (state.subs.size > 0) void refreshConnectHosts({ force: true })
}
if (typeof window !== 'undefined') window.addEventListener(CONNECT_AUTH_CHANGED, onAuthChanged)

function subscribe(fn) {
  if (state.subs.size === 0 && typeof window !== 'undefined') window.addEventListener('focus', onFocus)
  state.subs.add(fn)
  return () => {
    state.subs.delete(fn)
    if (state.subs.size === 0 && typeof window !== 'undefined') window.removeEventListener('focus', onFocus)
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
