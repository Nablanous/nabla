import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { connectApi } from '../../api.js'
import { onConnectResult, pairConnectDevice, unpairConnectDevice } from '../../features/chat/runtimeHost.js'
import { tierLabel } from '../../features/profile/profile.js'
import { announceConnectAuth, createSignInAttempt, reopenSignInPage, signInAttemptView, signInReopenLabel, useSignInAttemptExpiry } from '../../lib/connectAccount.js'
import { DEFAULT_RELAY_URL } from '../../lib/connectAccountState.js'
import { desktopSignIn, focusAfterSignIn } from '../../lib/desktopBridge.js'
import { extensionSlot } from '../../lib/extensions.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { pollWhileVisible } from '../../lib/visiblePoll.js'
import ActivityIndicator from '../ActivityIndicator.jsx'
import CollapsibleGroup from '../CollapsibleGroup.jsx'
import InfoTip from '../InfoTip.jsx'
import Notice from '../Notice.jsx'
import PrivateText from '../PrivateText.jsx'
import Switch, { SwitchRow } from '../Switch.jsx'
import { IconCheck, IconChevronRight, IconCopy, IconRefresh } from '../icons.jsx'
import { ErrorState } from '../ui/index.js'
import ConnectPairing from './ConnectPairing.jsx'
import UseThisComputer from './UseThisComputer.jsx'
import { announceDevicesChanged, chatPairings, devicesChanged, hold, openableEnvironment, pairInChat, pairRedeemed, pairsSent, release } from './chatPairings.js'
import { chatErrorReason, connectError } from './connectErrors.js'
import { formatCountdown, parseEpochMs } from './connectTime.js'

const DEFAULT_AUTH_POLL_MS = 1_500
const DEFAULT_APPROVAL_POLL_MS = 4_000
const DEFAULT_CONNECT_POLL_MS = 3_000
const DEFAULT_PAIRING_POLL_MS = 2_000
const DEFAULT_PAIRING_WAIT_MS = 15_000
const DEFAULT_LIST_TIMEOUT_MS = 15_000
const AUTH_WAIT_FALLBACK_S = 300

const PLATFORM_LABELS = {
  windows: 'Windows',
  win32: 'Windows',
  darwin: 'macOS',
  macos: 'macOS',
  linux: 'Linux',
}

const TRANSPORT_LABELS = {
  direct_tailscale: 'Direct · Tailscale',
  direct_lan: 'Direct · LAN',
  relay_e2ee: 'Relay · E2EE',
}

const AUTH_MODE_LABELS = {
  supabase: 'Nabla Account',
  oidc: 'OIDC',
  shared_secret: 'Shared secret',
}

const ENDPOINT_KIND_LABELS = {
  https: 'HTTPS',
  tailnet: 'Tailscale',
  lan: 'LAN',
}

// Direct 페어링 실패 원인별 진단 안내 (진단 전용, 권한 · 동작 변경 없음)
const DIRECT_DIAGNOSTIC_COPY = {
  https_not_configured: {
    label: 'HTTPS not configured',
    reason: 'No HTTPS direct endpoint is configured on this computer.',
    action: 'Expose this engine over trusted HTTPS on LAN or Tailscale, or use Relay.',
  },
  https_cleartext_only: {
    label: 'HTTPS required',
    reason: 'Only plain HTTP LAN or Tailscale addresses were found. Direct pairing requires HTTPS.',
    action: 'Configure a trusted HTTPS endpoint for this engine, or use Relay.',
  },
  mode2_browser_proxy: {
    label: 'Browser proxy detected',
    reason: 'This HTTPS endpoint is treated as a Mode 2 browser proxy and blocks Bearer tokens.',
    action: 'Forward directly without proxy headers, open Chat in a browser over Tailscale, or use Relay.',
  },
  tls_untrusted: {
    label: 'Untrusted certificate',
    reason: 'The HTTPS endpoint certificate is not trusted by this computer.',
    action: 'Use a trusted certificate such as Tailscale HTTPS or a shared CA, or use Relay.',
  },
  tls_error: {
    label: 'TLS handshake failed',
    reason: 'The configured HTTPS address did not complete a valid TLS handshake.',
    action: 'Verify that the Direct endpoint serves valid HTTPS/TLS, or use Relay.',
  },
  cors_blocked: {
    label: 'Cross-origin blocked',
    reason: 'The HTTPS endpoint did not allow cross-origin token exchange or Bearer headers.',
    action: 'Allow cross-origin POST and Authorization headers on the HTTPS endpoint, or use Relay.',
  },
  engine_outdated: {
    label: 'Engine update required',
    reason: 'The local chat engine does not support Nabla Connect Direct pairing.',
    action: 'Update Nabla and restart the chat engine on this computer.',
  },
  engine_unreachable: {
    label: 'Chat engine offline',
    reason: 'The local chat engine could not be reached to check Direct endpoints.',
    action: 'Open Chat or restart Nabla, then refresh this page.',
  },
  non_private_endpoint: {
    label: 'Non-private address',
    reason: 'The configured HTTPS hostname resolved outside private LAN and Tailscale ranges.',
    action: 'Use a private LAN or Tailscale address for Direct pairing, or use Relay.',
  },
  endpoint_forbidden: {
    label: 'Access refused',
    reason: 'The HTTPS endpoint returned HTTP 403 Forbidden during Direct pairing checks.',
    action: 'Check endpoint access rules or proxy auth, or use Relay.',
  },
  endpoint_unreachable: {
    label: 'Endpoint unreachable',
    reason: 'Could not connect to the configured HTTPS Direct endpoint.',
    action: 'Check that the HTTPS endpoint is running and reachable, or use Relay.',
  },
  probe_failed: {
    label: 'HTTPS check failed',
    reason: 'The configured HTTPS endpoint did not pass Direct pairing checks.',
    action: 'Verify your Direct HTTPS endpoint setup, or use Relay.',
  },
}

function diagnosticEntry(diagnostic) {
  if (!diagnostic || typeof diagnostic !== 'object') return null
  const code = typeof diagnostic.code === 'string' ? diagnostic.code : ''
  if (!code) return null
  const key = code === 'https_not_configured' && diagnostic.cleartext_only
    ? 'https_cleartext_only'
    : code
  const copy = DIRECT_DIAGNOSTIC_COPY[key] || DIRECT_DIAGNOSTIC_COPY.probe_failed
  return { code, ...copy }
}

function resolveDirectDiagnostic(thisDevice) {
  const explicit = diagnosticEntry(thisDevice?.direct_pairing_diagnostic)
  if (explicit) return explicit
  if (thisDevice?.engine_connect_supported === false) {
    return { code: 'engine_outdated', ...DIRECT_DIAGNOSTIC_COPY.engine_outdated }
  }
  const candidates = Array.isArray(thisDevice?.direct_endpoints) ? thisDevice.direct_endpoints : []
  if (candidates.length > 0) {
    return { code: 'probe_failed', ...DIRECT_DIAGNOSTIC_COPY.probe_failed }
  }
  return { code: 'https_not_configured', ...DIRECT_DIAGNOSTIC_COPY.https_not_configured }
}

function diagnosticFromError(err) {
  const body = err?.body
  if (!body || typeof body !== 'object') return null
  const explicit = diagnosticEntry(body.diagnostic)
  if (explicit) return explicit
  const errCode = typeof body?.error?.code === 'string' ? body.error.code : (typeof err?.code === 'string' ? err.code : '')
  if (errCode === 'engine_connect_unsupported') {
    return { code: 'engine_outdated', ...DIRECT_DIAGNOSTIC_COPY.engine_outdated }
  }
  if (errCode === 'direct_tls_required') {
    return { code: 'https_not_configured', ...DIRECT_DIAGNOSTIC_COPY.https_cleartext_only }
  }
  return null
}

function directPairingError(title, err) {
  const diag = diagnosticFromError(err)
  return diag ? { title: diag.label, detail: `${diag.reason} ${diag.action}` } : connectError(title, err)
}

const serverRelayUrl = (status) => status?.relay_url || DEFAULT_RELAY_URL
const serverDeviceName = (status) => status?.this_device?.name || ''
const isEdited = (value, saved) => value.trim() !== '' && value.trim() !== saved
function platformLabel(platform) {
  if (typeof platform !== 'string' || !platform.trim()) return 'Computer'
  return PLATFORM_LABELS[platform.toLowerCase()] || platform
}

function formatTime(value) {
  const ms = parseEpochMs(value)
  if (ms === null) return 'Never'
  try {
    return new Date(ms).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
  } catch {
    return new Date(ms).toISOString()
  }
}

async function defaultOpenExternalUrl(url) {
  const shell = desktopSignIn()
  if (shell) {
    try {
      const res = await shell.openBrowser(url)
      return Boolean(res && res.ok === true)
    } catch {
      return false
    }
  }
  if (typeof window !== 'undefined' && typeof window.open === 'function') {
    // `noopener` 의 window.open 은 열었어도 늘 null 이라 열렸는지 알 수 없다 - 막힌 팝업은 기다리는 동안의 다시 열기 · Cancel 로 사람이 고친다(connectAccount.js 와 같다)
    window.open(url, '_blank', 'noopener,noreferrer')
    return true
  }
  return false
}

// Relay 에 잇거나 등록 확인을 기다리는 중 - 이어지면 화면을 한 번 새로 읽는다
const isConnecting = (status) => Boolean(
  status?.signed_in
  && status.this_device?.host_enabled
  && (!status.this_device.tunnel_connected || status.this_device.relay_online === null),
)

function hostStatusBadge(status) {
  const thisDevice = status?.this_device
  if (!thisDevice?.host_enabled) return { label: 'Offline', cls: 'chip' }
  if (!thisDevice.tunnel_connected || thisDevice.relay_online === false) {
    if (thisDevice.direct_mode === 'private') return { label: 'Direct only', cls: 'chip chip-info' }
    return { label: 'Offline', cls: 'chip chip-warn' }
  }
  // 구버전 응답에는 relay_online이 없고, 새 응답의 null은 등록 미확인이다.
  if (thisDevice.relay_online !== null) return { label: 'Relay connected', cls: 'chip' }
  const reason = thisDevice.reason_code
  if (reason === 'relay_status_stale') return { label: 'Relay status unknown', cls: 'chip chip-warn' }
  if (reason === 'engine_unreachable') return { label: DIRECT_DIAGNOSTIC_COPY.engine_unreachable.label, cls: 'chip chip-warn' }
  if (reason === 'engine_connect_unsupported') return { label: DIRECT_DIAGNOSTIC_COPY.engine_outdated.label, cls: 'chip chip-warn' }
  return { label: 'Status unknown', cls: 'chip chip-warn' }
}

function devicePresence(device) {
  // 구버전 응답에는 relay_online이 없다. 명시적인 null은 미확인이다.
  const online = device.relay_online === undefined ? device.online : device.relay_online
  if (device.connection_state === 'transport_connected') {
    // 닿는 기기의 낱말은 본문색이고(`up`) 닿지 않는 것은 흐리다(D786). 연결됨과 Online 은 낱말 · 보조 줄의 전송 방식 · 단추가 가르고, 연결 중은 Connect 단추의 바쁨 원이 맡는다
    const label = device.transport === 'relay_e2ee' ? 'Relay connected' : 'Connected directly'
    return { up: true, label, transport: device.transport }
  }
  if (device.reason_code === 'device_not_listed') return { label: 'Not on your account' }
  if (online == null || device.connection_state === 'unknown') return { label: 'Status unknown' }
  if (online) return { up: true, label: 'Online', transport: device.connection_state === undefined ? device.transport : null }
  return { label: 'Offline', lastSeen: device.last_seen_at }
}

function pause(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

// `read` 를 길어야 `ms` 동안 기다린다
function within(read, ms) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Timed out')), ms)
    read.then(resolve, reject).finally(() => clearTimeout(timer))
  })
}

const ATTEMPT_ERROR_TITLES = {
  connect: "Couldn't connect",
  disconnect: "Couldn't disconnect",
  remove: "Couldn't remove the computer",
  delegate: "Couldn't change agent delegation",
  unlink: "Couldn't change agent delegation",
}

const focusDirectCodeInput = () => {
  if (typeof document === 'undefined') return
  const input = document.getElementById('connect-direct-code-input')
  const details = input?.closest('details')
  if (details && !details.open) details.open = true
  input?.focus()
}

export default function ConnectSection({
  onOpenChat = null,
  pairLink = null,
  api = connectApi,
  pairDevice = pairConnectDevice,
  unpairDevice = unpairConnectDevice,
  openExternalUrl = defaultOpenExternalUrl,
  authPollMs = DEFAULT_AUTH_POLL_MS,
  approvalPollMs = DEFAULT_APPROVAL_POLL_MS,
  connectPollMs = DEFAULT_CONNECT_POLL_MS,
  pairingPollMs = DEFAULT_PAIRING_POLL_MS,
  pairingWaitMs = DEFAULT_PAIRING_WAIT_MS,
  listTimeoutMs = DEFAULT_LIST_TIMEOUT_MS,
} = {}) {
  const [status, setStatus] = useState(null)
  const [unavailable, setUnavailable] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null) // 오류는 모두 ErrorState 의 {title, detail} 이다

  const [devices, setDevices] = useState([])
  const [approvals, setApprovals] = useState([])
  const [clients, setClients] = useState([])
  const [peerLinks, setPeerLinks] = useState([])

  // Account & self-hosted relay state
  const [authBusy, setAuthBusy] = useState(false)
  const [authFlow, setAuthFlow] = useState(null) // createSignInAttempt() 결과
  const [authError, setAuthError] = useState(null)
  useSignInAttemptExpiry(authFlow)
  // 계정 옆의 등급 - 계정 메뉴와 같은 이름이다(D882). 읽는 동안(null)은 비우고, 그 이름이 없는 판(공개판)에서는 relay 가 준 등급이다
  const planLabel = extensionSlot('people').usePlanLabel(status?.signed_in === true, false, status?.account?.user_id || '')
  const accountPlan = planLabel === null ? '' : planLabel || tierLabel(status?.account?.tier)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [relayUrlInput, setRelayUrlInput] = useState(DEFAULT_RELAY_URL)
  const [relaySaved, setRelaySaved] = useState(false)
  const [sharedSecretInput, setSharedSecretInput] = useState('')

  // This computer (host) state
  const [deviceNameInput, setDeviceNameInput] = useState('')
  const [deviceNameSaved, setDeviceNameSaved] = useState(false)
  const [hostBusy, setHostBusy] = useState(false)
  const [hostError, setHostError] = useState(null)

  // Approvals & devices action state
  const [approvalBusyId, setApprovalBusyId] = useState('')
  const [approvalError, setApprovalError] = useState(null)
  const [busyDevices, setBusyDevices] = useState({})
  const [devicesError, setDevicesError] = useState(null)
  const [pendingConnect, setPendingConnect] = useState({})
  const [deviceFeedback, setDeviceFeedback] = useState({}) // deviceId -> { ok, text }
  const pairings = useSyncExternalStore(chatPairings.subscribe, chatPairings.read)

  // Direct offline pairing state
  const [directBusy, setDirectBusy] = useState(false)
  const [directError, setDirectError] = useState(null)
  const [directNotice, setDirectNotice] = useState('')
  // {deviceId, label} - 이번 방문에 코드로 이은 PC. 그 Chat 짝짓기는 이 카드가 알리고, 짝지어졌으면 알림 옆 Open in Chat 이 연다
  const [directDevice, setDirectDevice] = useState(null)
  const [directOffer, setDirectOffer] = useState(null) // { pairing_code, endpoints, environment_id, expires_at }
  const [directCopied, setDirectCopied] = useState(false)
  const [directCodeInput, setDirectCodeInput] = useState('')
  const [nowMs, setNowMs] = useState(() => Date.now())

  // Direct LAN / Tailscale pairing link state (Engine Add environment compatible)
  const [pairingLinkBusy, setPairingLinkBusy] = useState(false)
  const [pairingLinkError, setPairingLinkError] = useState(null)
  const [pairingLinkOffer, setPairingLinkOffer] = useState(null) // { credential, environment_id, label, expires_at, endpoints }
  const [pairingCopiedKey, setPairingCopiedKey] = useState('')

  // Authorized remote clients state
  const [clientsOpen, setClientsOpen] = useState(false)
  const [revokingClients, setRevokingClients] = useState([])
  const [clientBusyJkt, setClientBusyJkt] = useState('')
  const [clientsError, setClientsError] = useState(null)
  const clientCount = clients.length + revokingClients.filter((jkt) => !clients.some((c) => c.client_jkt === jkt)).length

  const mountedRef = useRef(true)
  const authPollRef = useRef(null)
  const revokingLabelsRef = useRef({})
  const attempts = useRef(new Map())
  const unpairsSentRef = useRef(new Map())   // 이 화면이 보내 답을 기다리는 풀기 - 환경 id → 수(`pairsSent` 와 같은 꼴)
  const clientsOpenedOnceRef = useRef(false)
  const appliedStatusRef = useRef(null)      // 입력칸이 마지막으로 따른 서버 상태
  // 늦은 답을 거르는 차례 - 상태 읽기(`read` 떠남 · `shown` 반영)와 설정 쓰기(`write` 떠남 · `written` 반영). `epoch` 는 쓰기가 떠날 때와 끝날 때 오른다
  const statusClockRef = useRef({ read: 0, shown: 0, epoch: 0, write: 0, written: 0 })
  const listClockRef = useRef({})            // 목록 이름 → {read, shown}

  const dismissPendingConnect = useCallback((id) => {
    const attempt = attempts.current.get(id)
    if (!attempt) return
    clearTimeout(attempt.poll)
    clearTimeout(attempt.expiry)
    attempts.current.delete(id)
    chatPairings.drop(id, attempt.request)
    setPendingConnect(({ [id]: removed, ...rest }) => rest)
    setBusyDevices(({ [id]: removed, ...rest }) => rest)
  }, [])

  // 고치는 중인 칸(앞 서버 값과 다른 글)은 새 상태가 덮지 않는다. `saved` 는 방금 보낸 칸이라 서버의 값을 받는다
  const applyStatus = useCallback((next, saved = []) => {
    if (!next || typeof next !== 'object') return
    const prev = appliedStatusRef.current
    appliedStatusRef.current = next
    setStatus(next)
    const follow = (field, read) => (typed) => (prev && !saved.includes(field) && typed !== read(prev) ? typed : read(next))
    setRelayUrlInput(follow('relay_url', serverRelayUrl))
    setDeviceNameInput(follow('device_name', serverDeviceName))
  }, [])

  // 목록 하나를 읽어 오는 대로 그린다 - 다른 목록을 기다리지 않고, 상한을 넘긴 읽기는 놓는다. 더 늦게 떠난 읽기가 이미 그려졌으면 앞선 읽기의 답은 버린다
  const loadList = useCallback((name, read, show) => {
    const clock = (listClockRef.current[name] ||= { read: 0, shown: 0 })
    const mine = ++clock.read
    return within(read(), listTimeoutMs).then((res) => {
      if (!mountedRef.current || mine < clock.shown) return
      clock.shown = mine
      show(res)
    }).catch(() => {})
  }, [listTimeoutMs])

  const loadApprovals = useCallback(() => loadList('approvals', () => api.listApprovals(), (res) => {
    setApprovals(Array.isArray(res?.approvals) ? res.approvals : [])
  }), [api, loadList])

  const loadClients = useCallback(() => loadList('clients', () => api.listClients(), (res) => {
    const nextClients = Array.isArray(res?.clients) ? res.clients : []
    const nextRevoking = Array.isArray(res?.revoking) ? res.revoking.filter((x) => typeof x === 'string' && x) : []
    for (const c of nextClients) {
      if (c?.client_jkt && c?.client_label) revokingLabelsRef.current[c.client_jkt] = c.client_label
    }
    setClients(nextClients)
    setRevokingClients(nextRevoking)
    if ((nextClients.length > 0 || nextRevoking.length > 0) && !clientsOpenedOnceRef.current) {
      clientsOpenedOnceRef.current = true
      setClientsOpen(true)
    }
  }), [api, loadList])

  const loadCollections = useCallback(() => Promise.all([
    loadList('devices', () => api.listDevices(), (res) => {
      setDevices(Array.isArray(res?.devices) ? res.devices : [])
      // 로그인이 끝났는지는 Relay 에 물어야 안다. 이 목록이 방금 물었다
      if (res?.sign_in_expired) setStatus((cur) => (cur ? { ...cur, signed_in: false, sign_in_expired: true } : cur))
    }),
    loadApprovals(),
    loadClients(),
    loadList('peerLinks', () => api.listPeerLinks(), (res) => setPeerLinks(Array.isArray(res?.links) ? res.links : [])),
  ]), [api, loadList, loadApprovals, loadClients])

  const loadAll = useCallback(async ({ silent = false, saved } = {}) => {
    const clock = statusClockRef.current
    const mine = ++clock.read
    const epoch = clock.epoch
    // 떠난 뒤에 설정 쓰기가 있었거나 더 늦게 떠난 읽기가 이미 그려졌다
    const outdated = () => epoch !== clock.epoch || mine < clock.shown
    if (!silent) {
      setLoading(true)
      setError(null)
    }
    try {
      const nextStatus = await api.getStatus()
      if (!mountedRef.current) return
      if (!outdated()) {
        clock.shown = mine
        setUnavailable(false)
        applyStatus(nextStatus, saved)
      }
      await loadCollections()
    } catch (err) {
      if (!mountedRef.current || outdated()) return
      if (err?.status === 404) {
        setUnavailable(true)
      } else {
        setError(connectError("Couldn't load Nabla Connect", err))
      }
    } finally {
      if (mountedRef.current && !silent) setLoading(false)
    }
  }, [api, applyStatus, loadCollections])

  const reloadQuietly = useCallback(() => loadAll({ silent: true }), [loadAll])

  // 설정 쓰기 하나 - 답은 상태 전체다. 더 늦게 떠난 쓰기의 답이 이미 그려졌으면 이 답은 덮지 않고 상태를 다시 읽는다
  const sendSettings = useCallback(async (patch) => {
    const clock = statusClockRef.current
    clock.epoch += 1
    const mine = ++clock.write
    const updated = await api.updateSettings(patch).finally(() => { clock.epoch += 1 })
    if (!mountedRef.current) return
    const fields = Object.keys(patch)
    if (mine < clock.written) {
      loadAll({ silent: true, saved: fields })
      return
    }
    clock.written = mine
    applyStatus(updated, fields)
  }, [api, applyStatus, loadAll])

  useEffect(() => {
    mountedRef.current = true
    loadAll()
    // 실패는 요청마다 한 곳이 알린다: 이 모듈이 보낸 짝짓기(앞선 방문의 것도)는 기기 줄 · Direct 줄이, 이 화면이 보낸 풀기는 그 기기 줄이.
    // 카드 줄은 그 밖의 것 - 앞선 방문이 보낸 풀기, 이 화면을 거치지 않은 짝짓기 - 만 알린다
    const unsubResults = onConnectResult((result) => {
      if (!mountedRef.current || !result || result.ok) return
      const sent = result.type === 'pair' ? pairsSent : unpairsSentRef.current
      if (sent.has(result.requestedEnvironmentId)) return
      setDevicesError({ title: chatErrorReason(result.localCode) || 'Chat reported a pairing error' })
    })
    const reload = () => loadAll({ silent: true })
    devicesChanged.add(reload)
    return () => {
      mountedRef.current = false
      unsubResults()
      devicesChanged.delete(reload)
      if (authPollRef.current) {
        authPollRef.current.cancelled = true
        authPollRef.current.controller?.abort()
      }
      for (const attempt of attempts.current.values()) {
        clearTimeout(attempt.poll)
        clearTimeout(attempt.expiry)
        // 답을 기다리는 연결은 화면 밖에서 끝까지 간다(`runAttempt`). 승인을 기다리며 쉬던 시도는 여기서 끝나므로 그 짝짓기도 걷는다
        if (!attempt.running) chatPairings.drop(attempt.device.device_id, attempt.request)
      }
      attempts.current.clear()
    }
  }, [loadAll])

  // Gentle polling for incoming approvals while the Computers section is open
  useEffect(() => {
    if (!status || unavailable || approvalPollMs <= 0) return undefined
    const timer = setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      loadApprovals()
    }, approvalPollMs)
    return () => clearInterval(timer)
  }, [loadApprovals, status, unavailable, approvalPollMs])

  // 잇는 동안은 상태만 읽고, 이어지거나 붙지 못하는 까닭이 달라지면 화면을 한 번 새로 읽는다
  const connecting = isConnecting(status)
  const reason = status?.this_device?.reason_code
  useEffect(() => {
    if (!connecting) return undefined
    return pollWhileVisible(async () => {
      const next = await api.getStatus()
      if (!isConnecting(next) || next.this_device.reason_code !== reason) await loadAll({ silent: true })
    }, pairingPollMs)
  }, [api, connecting, reason, loadAll, pairingPollMs])

  // Chat 이 해지에 답하기를 기다리는 기기가 남아 있으면 끝날 때까지 목록을 다시 읽는다
  useEffect(() => {
    if (revokingClients.length === 0) return undefined
    return pollWhileVisible(() => loadClients(), pairingPollMs)
  }, [loadClients, pairingPollMs, revokingClients.length])

  // Countdown tick for offline direct pairing offer & LAN pairing links
  useEffect(() => {
    if (!directOffer?.expires_at && !pairingLinkOffer?.expires_at) return undefined
    setNowMs(Date.now())
    const timer = setInterval(() => setNowMs(Date.now()), 1_000)
    return () => clearInterval(timer)
  }, [directOffer?.expires_at, pairingLinkOffer?.expires_at])

  // ── Auth actions ──
  const cancelAuthFlow = useCallback((failure = null) => {
    if (authPollRef.current) {
      authPollRef.current.cancelled = true
      authPollRef.current.controller?.abort()
      authPollRef.current = null
    }
    setAuthFlow(null)
    setAuthBusy(false)
    if (failure) setAuthError(failure)
  }, [])

  // 로그인이 끝났으면 true. Open page 가 소비된 시도를 새 시도로 바꿨으면 앞선 대기도 새 시도를 따라간다
  const startAccountSignIn = () => {
    if (authPollRef.current && !authPollRef.current.attempt) return authPollRef.current.promise || Promise.resolve(false)
    const prevFlow = authPollRef.current
    if (prevFlow) {
      prevFlow.cancelled = true
      prevFlow.controller?.abort()
      authPollRef.current = null
    }
    const flow = { cancelled: false, controller: new AbortController(), replacedBy: null, replacedFlow: null, promise: null }
    authPollRef.current = flow
    const run = async () => {
      const exitCancelled = () => flow.replacedBy || false
      setAuthBusy(true)
      setAuthError(null)
      setAuthFlow(null)
      try {
        const relay = relayUrlInput.trim()
        const started = await api.startAuth(relay ? { relay_url: relay } : {}, { signal: flow.controller.signal })
        if (flow.cancelled || !mountedRef.current) return exitCancelled()
        const attempt = createSignInAttempt(started, { fallbackWaitS: AUTH_WAIT_FALLBACK_S, relayUrl: relay || serverRelayUrl(status) })
        if (!attempt) {
          setAuthError({ title: "Couldn't sign in", detail: 'Relay returned an invalid sign-in response.' })
          if (authPollRef.current === flow) {
            authPollRef.current = null
            setAuthBusy(false)
          }
          return false
        }
        const opened = await Promise.resolve(openExternalUrl(attempt.url))
        if (flow.cancelled || !mountedRef.current) return exitCancelled()
        if (opened === false) {
          attempt.status = 'failed'
          setAuthError({ title: "Couldn't sign in", detail: 'Could not open the sign-in page in your system browser.' })
          if (authPollRef.current === flow) {
            authPollRef.current = null
            setAuthBusy(false)
          }
          return false
        }
        if (attempt.singleUse) attempt.consumed = true
        flow.attempt = attempt
        setAuthFlow(signInAttemptView(attempt))
        while (!flow.cancelled && mountedRef.current) {
          await pause(authPollMs)
          if (flow.cancelled || !mountedRef.current) return exitCancelled()
          try {
            const res = await api.pollAuth(attempt.loginId, { signal: flow.controller.signal })
            if (flow.cancelled || !mountedRef.current) return exitCancelled()
            if (res?.status === 'authenticated') {
              attempt.status = 'authenticated'
              void focusAfterSignIn()
              flow.cancelled = true
              authPollRef.current = null
              setAuthFlow(null)
              setAuthBusy(false)
              announceConnectAuth()
              await loadAll({ silent: true, saved: ['relay_url'] })
              return true
            }
            if ((res?.consumed || res?.go_used || res?.used) && !attempt.consumed) {
              attempt.consumed = true
              setAuthFlow(signInAttemptView(attempt))
            }
            if (res?.status && res.status !== 'pending') {
              attempt.status = res.status === 'expired' || res.status === 'used' || res.status === 'cancelled'
                ? res.status
                : 'failed'
              cancelAuthFlow({ title: "Couldn't sign in" })
              return false
            }
          } catch (err) {
            if (flow.cancelled || !mountedRef.current) return exitCancelled()
            if (err?.status && err.status !== 202) {
              attempt.status = err.status === 404 ? 'expired' : 'failed'
              cancelAuthFlow(connectError("Couldn't sign in", err))
              return false
            }
          }
          if (Date.now() >= attempt.expiresAt) {
            attempt.status = 'expired'
            cancelAuthFlow({ title: "Couldn't sign in", detail: 'Sign-in timed out before completion.' })
            return false
          }
        }
      } catch (err) {
        if (flow.cancelled || !mountedRef.current) return exitCancelled()
        setAuthError(connectError("Couldn't sign in", err))
        if (authPollRef.current === flow) {
          authPollRef.current = null
          setAuthBusy(false)
        }
      }
      return exitCancelled()
    }
    flow.promise = run()
    if (prevFlow) {
      prevFlow.replacedBy = flow.promise
      prevFlow.replacedFlow = flow
    }
    return flow.promise
  }

  const reopenAccountSignIn = () => {
    const attempt = authPollRef.current?.attempt
    if (attempt) return reopenSignInPage(attempt, { startFresh: startAccountSignIn, open: openExternalUrl })
  }

  const joinAccountSignIn = () => {
    const existing = authPollRef.current
    if (existing && !existing.cancelled) {
      return { promise: existing.promise || Promise.resolve(false), started: false, cancel: () => {} }
    }
    const promise = startAccountSignIn()
    const startedFlow = authPollRef.current
    return {
      promise,
      started: true,
      cancel: () => {
        let cur = startedFlow
        while (cur) {
          if (authPollRef.current === cur) {
            cancelAuthFlow()
            return
          }
          cur = cur.replacedFlow
        }
      },
    }
  }

  const saveRelayUrl = async () => {
    const nextUrl = relayUrlInput.trim()
    if (!nextUrl) return false
    setAuthBusy(true)
    setAuthError(null)
    setRelaySaved(false)
    try {
      await sendSettings({ relay_url: nextUrl })
      if (!mountedRef.current) return true
      setRelaySaved(true)
      return true
    } catch (err) {
      if (mountedRef.current) setAuthError(connectError("Couldn't save the relay URL", err))
      return false
    } finally {
      if (mountedRef.current) setAuthBusy(false)
    }
  }

  const signInSharedSecret = async (event) => {
    event?.preventDefault?.()
    const secret = sharedSecretInput.trim()
    if (!secret) return
    setAuthBusy(true)
    setAuthError(null)
    try {
      const relay = relayUrlInput.trim() || status?.relay_url || DEFAULT_RELAY_URL
      await api.loginSharedSecret({ relay_url: relay, shared_secret: secret })
      announceConnectAuth()
      if (!mountedRef.current) return
      setSharedSecretInput('')
      await loadAll({ silent: true, saved: ['relay_url'] })
    } catch (err) {
      if (mountedRef.current) setAuthError(connectError("Couldn't sign in", err))
    } finally {
      if (mountedRef.current) setAuthBusy(false)
    }
  }

  const signOut = async () => {
    setAuthBusy(true)
    setAuthError(null)
    try {
      for (const id of attempts.current.keys()) dismissPendingConnect(id)
      // 로그아웃을 보내기 전에 끝낸다 - 그 답을 기다리는 사이 온 늦은 답도 Open in Chat 을 되살리지 않는다. `connectApi.logout` 도 다른 자리를 위해
      // 같은 일을 하지만(`onConnectSignOut`), 넘겨받은 `api` 가 그것이 아닐 때도 이 화면의 로그아웃은 끝낸다
      chatPairings.signOut()
      await api.logout()
      announceConnectAuth()
      if (!mountedRef.current) return
      setDirectDevice(null)
      await loadAll({ silent: true })
    } catch (err) {
      if (mountedRef.current) setAuthError(connectError("Couldn't sign out", err))
    } finally {
      if (mountedRef.current) setAuthBusy(false)
    }
  }

  // ── Host settings actions ──
  const updateHostSetting = async (patch) => {
    setHostBusy(true)
    setHostError(null)
    setDeviceNameSaved(false)
    try {
      await sendSettings(patch)
      if (!mountedRef.current) return true
      if ('device_name' in patch) setDeviceNameSaved(true)
      return true
    } catch (err) {
      if (mountedRef.current) setHostError(connectError("Couldn't save the change", err))
      return false
    } finally {
      if (mountedRef.current) setHostBusy(false)
    }
  }

  const disconnectPcHome = async () => {
    if (typeof api.revokePcHome !== 'function') return
    const clock = statusClockRef.current
    clock.epoch += 1
    const mine = ++clock.write
    setHostBusy(true)
    setHostError(null)
    try {
      const updated = await api.revokePcHome().finally(() => { clock.epoch += 1 })
      if (!mountedRef.current) return
      if (mine < clock.written) {
        loadAll({ silent: true })
        return
      }
      clock.written = mine
      if (updated) applyStatus(updated)
    } catch (err) {
      if (mountedRef.current) setHostError(connectError("Couldn't disconnect Remote MCP", err))
    } finally {
      if (mountedRef.current) setHostBusy(false)
    }
  }

  // ── Approval actions ──
  const decideApproval = async (approvalId, allow) => {
    setApprovalBusyId(approvalId)
    setApprovalError(null)
    try {
      if (allow) await api.approveRequest(approvalId)
      else await api.denyRequest(approvalId)
      if (!mountedRef.current) return
      await loadAll({ silent: true })
    } catch (err) {
      if (mountedRef.current) setApprovalError(connectError("Couldn't answer the request", err))
    } finally {
      if (mountedRef.current) setApprovalBusyId('')
    }
  }

  // ── Device connection actions ──
  const pairConnectedDevice = useCallback((result, { via, since, live }) => pairRedeemed(result, {
    via,
    since,
    live,
    pairDevice,
    ownEnvironmentId: appliedStatusRef.current?.this_device?.engine_environment_id,
    onLate: () => { if (!mountedRef.current) announceDevicesChanged() },
  }), [pairDevice])

  const completeBridgePair = useCallback(async (deviceId, result, fallbackLabel, request, current) => {
    const outcome = await pairInChat(pairDevice, deviceId, request, {
      proxyOrigin: result.proxy_origin,
      credential: result.credential,
      label: result.name || fallbackLabel,
      environmentId: result.environment_id,
      ...(result.expires_at != null && result.expires_at !== '' ? { expiresAt: result.expires_at } : {}),
    })
    // 실패(다른 PC 가 답한 것도)는 그 기기 줄이 `chatPairings` 에서 다시 시도 단추와 함께 알린다. 성공의 한 줄은 이 시도가 아직 그 기기의 것일 때만
    if (outcome.ok && outcome.mine && current()) {
      setDeviceFeedback((cur) => ({ ...cur, [deviceId]: { ok: true, text: 'Paired in Chat' } }))
    }
    return outcome.ok
  }, [pairDevice])

  const peerFor = (device) => peerLinks.find((link) =>
    (link.device_id ? link.device_id === device.device_id : link.environment_id === device.engine_environment_id)
    && (!link.environment_id || link.environment_id === device.engine_environment_id))

  // 기기별로 시도 객체 자체를 식별자로 쓴다. 취소 뒤 같은 기기로 다시 시작해도 앞선 답은 버린다.
  const startAttempt = (device, kind) => {
    const id = device.device_id
    dismissPendingConnect(id)
    const attempt = { device, kind }
    // 연결은 보내기 전부터 그 기기의 짝짓기로 남는다 - 답을 기다리는 동안 Refresh · 다시 연 Settings 도 목록의 id 로 열지 못한다.
    // 끊기 · 지우기는 누른 때부터 그 기기의 짝짓기를 잊는다 - 기다리던 연결 · 코드 교환 · 짝짓기의 늦은 답이 되살리지 못한다
    if (kind === 'connect') attempt.request = chatPairings.begin(id, 'connect')
    else if (kind === 'disconnect' || kind === 'remove') chatPairings.forget(id)
    attempts.current.set(id, attempt)
    setDeviceFeedback(({ [id]: removed, ...rest }) => rest)
    runAttempt(attempt)
  }

  const runAttempt = async (attempt) => {
    const { device, kind } = attempt
    const id = device.device_id
    const current = () => mountedRef.current && attempts.current.get(id) === attempt
    if (!current() || attempt.running) return
    if (attempt.deadline != null && attempt.deadline <= Date.now()) return dismissPendingConnect(id)
    clearTimeout(attempt.poll)
    attempt.waiting = false
    attempt.running = true
    setBusyDevices((prev) => ({ ...prev, [id]: true }))
    setDevicesError(null)
    try {
      if (kind === 'connect' || kind === 'delegate') {
        const options = attempt.waitId == null ? { manual: true } : { waitId: attempt.waitId }
        const res = kind === 'delegate' ? await api.enablePeerLink(id, options) : await api.connectDevice(id, options)
        // 연결됐으면 화면이 닫혔어도 Chat 에 짝짓는다 - 그 기기의 짝짓기가 아직 이 시도의 것일 때만(취소 · 끊기 · 지우기 · 로그아웃 · 새 시도가 걷는다)
        if (kind === 'connect' && res?.status === 'connected') {
          if (current()) {
            clearTimeout(attempt.expiry)
            setPendingConnect(({ [id]: removed, ...rest }) => rest)
          }
          await completeBridgePair(id, res, device.name, attempt.request, current)
          if (current()) await loadAll({ silent: true })
          else if (!mountedRef.current) announceDevicesChanged()
          return
        }
        if (!current()) return
        if (attempt.deadline != null && attempt.deadline <= Date.now()) return
        if (res?.status === 'approval_required') {
          const deadline = parseEpochMs(res.expires_at)
          if (deadline != null && deadline <= Date.now()) return
          clearTimeout(attempt.expiry)
          attempt.deadline = deadline
          if (deadline != null) {
            attempt.expiry = setTimeout(() => {
              if (current()) dismissPendingConnect(id)
            }, deadline - Date.now())
          }
          setPendingConnect((prev) => ({ ...prev, [id]: {
            attempt, approval_id: res.approval_id, verification_code: res.verification_code,
          } }))
          attempt.waitId = res.wait_id ?? ''
          attempt.waiting = true
          if (connectPollMs > 0) attempt.poll = setTimeout(() => runAttempt(attempt), connectPollMs)
          return
        }
        clearTimeout(attempt.expiry)
        setPendingConnect(({ [id]: removed, ...rest }) => rest)
        if (kind === 'delegate') {
          if (res?.status !== 'linked' || res.environment_id !== device.engine_environment_id) {
            throw new Error('Could not verify agent delegation.')
          }
          const result = await within(api.listPeerLinks(), listTimeoutMs)
          if (!current()) return
          if (!result?.links?.some(link => link.environment_id === res.environment_id && (!link.device_id || link.device_id === id))) {
            throw new Error('Could not verify agent delegation.')
          }
        } else {
          throw new Error('Could not connect to computer.')
        }
      } else if (kind === 'unlink') {
        await api.disablePeerLink(peerFor(device)?.environment_id || device.engine_environment_id)
      } else {
        // 그 PC 의 짝짓기는 누른 때 이미 잊었다(`startAttempt`) - 다음 Open in Chat 은 새 짝짓기가 성공한 id 로만 연다
        const res = kind === 'remove' ? await api.deleteDevice(id) : await api.disconnectDevice(id)
        const envId = res?.environment_id || device.engine_environment_id
        if (!current()) return
        // 같은 PC 를 코드로도 이었으면 Direct 줄의 Open in Chat 도 거둔다 - 아래 풀기가 Chat 에서 그 환경을 지운다
        setDirectDevice((cur) => (cur && (cur.deviceId === id || (envId && chatPairings.read()[cur.deviceId]?.environmentId === envId)) ? null : cur))
        if (envId && (kind === 'disconnect' || device.connected)) {
          hold(unpairsSentRef.current, envId)
          try {
            await unpairDevice({ environmentId: envId })
          } catch (err) {
            if (current()) setDeviceFeedback((prev) => ({ ...prev, [id]: { ok: false, text: 'Could not unpair from Chat', detail: chatErrorReason(err) } }))
          } finally {
            release(unpairsSentRef.current, envId)
          }
        }
      }
      if (current()) await loadAll({ silent: true })
    } catch (err) {
      if (attempt.waitId != null && err?.body?.error?.code === 'approval_wait_ended') return
      if (current()) setDevicesError(connectError(ATTEMPT_ERROR_TITLES[kind] || "Couldn't update connection", err))
    } finally {
      attempt.running = false
      // 연결하지 못하고 끝난 시도(실패 · 기한 넘김 · 닫힌 화면의 승인 대기)는 그 짝짓기도 걷는다. 승인을 기다리는 시도만 남는다
      if (!attempt.waiting) chatPairings.drop(id, attempt.request)
      if (current()) {
        if (attempt.waiting) setBusyDevices(({ [id]: removed, ...rest }) => rest)
        else dismissPendingConnect(id)
      }
    }
  }

  // ── Direct LAN / Tailscale pairing link actions ──
  const createLanPairingLink = async () => {
    setPairingLinkBusy(true)
    setPairingLinkError(null)
    setPairingCopiedKey('')
    try {
      const offer = await api.createPairingLink()
      if (!mountedRef.current) return
      setPairingLinkOffer(offer)
    } catch (err) {
      if (mountedRef.current) setPairingLinkError(directPairingError("Couldn't create a pairing link", err))
    } finally {
      if (mountedRef.current) setPairingLinkBusy(false)
    }
  }

  const copyPairingText = async (key, text) => {
    if (!text) return
    if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) {
      if (mountedRef.current) {
        setPairingCopiedKey('')
        setPairingLinkError({ title: 'Clipboard is unavailable in this window — select and copy the text manually.' })
      }
      return
    }
    try {
      await navigator.clipboard.writeText(text)
      if (mountedRef.current) {
        setPairingLinkError(null)
        setPairingCopiedKey(key)
      }
    } catch {
      if (mountedRef.current) {
        setPairingCopiedKey('')
        setPairingLinkError({ title: 'Could not copy pairing details — select and copy the text manually.' })
      }
    }
  }

  // ── Direct offline pairing actions ──
  const createOfflinePairing = async () => {
    setDirectBusy(true)
    setDirectError(null)
    setDirectNotice('')
    setDirectDevice(null)
    setDirectCopied(false)
    try {
      const offer = await api.createDirectPairing()
      if (!mountedRef.current) return
      setDirectOffer(offer)
    } catch (err) {
      if (mountedRef.current) setDirectError(directPairingError("Couldn't create a pairing code", err))
    } finally {
      if (mountedRef.current) setDirectBusy(false)
    }
  }

  const copyOfflinePairingCode = async () => {
    if (!directOffer?.pairing_code) return
    if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) {
      if (mountedRef.current) {
        setDirectCopied(false)
        setDirectError({ title: 'Clipboard is unavailable in this window — select and copy the pairing code manually.' })
      }
      return
    }
    try {
      await navigator.clipboard.writeText(directOffer.pairing_code)
      if (mountedRef.current) {
        setDirectError(null)
        setDirectCopied(true)
      }
    } catch {
      if (mountedRef.current) {
        setDirectCopied(false)
        setDirectError({ title: 'Could not copy pairing code — select and copy it manually.' })
      }
    }
  }

  const redeemOfflinePairing = async (event) => {
    event?.preventDefault?.()
    const code = directCodeInput.trim()
    if (!code) return
    setDirectBusy(true)
    setDirectError(null)
    setDirectNotice('')
    setDirectDevice(null)
    // 코드를 보낸 때부터 잰다 - 그 답을 기다리는 사이 그 PC 를 끊었거나 지웠거나 로그아웃했으면 늦은 답은 짝짓지도 알리지도 않는다
    const since = chatPairings.now()
    try {
      const res = await api.redeemDirectPairing(code)
      if (res?.status === 'connected') {
        const request = chatPairings.begin(res.device_id, 'code', since)
        if (!request) return
        const label = res.name || 'Direct computer'
        if (mountedRef.current) setDirectDevice({ deviceId: res.device_id, label })
        // 화면이 닫혔어도 끝까지 짝짓는다 - 그 결과는 기기 줄이 그리고, 이 카드는 열려 있을 때만 알린다
        const outcome = await pairInChat(pairDevice, res.device_id, request, {
          proxyOrigin: res.proxy_origin,
          credential: res.credential,
          label,
          environmentId: res.environment_id,
          ...(res.expires_at != null && res.expires_at !== '' ? { expiresAt: res.expires_at } : {}),
        })
        if (!mountedRef.current) {
          announceDevicesChanged()
          return
        }
        // 기다리는 사이 그 PC 를 끊었거나 지웠거나 로그아웃했으면(`mine` 이 아니다) 늦은 답은 아무것도 알리지 않는다
        if (!outcome.mine) return
        if (!outcome.ok) {
          setDirectError({ title: 'Could not pair in Chat', detail: chatErrorReason(outcome.error) })
          return
        }
        setDirectCodeInput('')
        setDirectNotice(res.name ? `Connected to ${res.name}` : 'Computer connected')
        await loadAll({ silent: true })
      }
    } catch (err) {
      if (mountedRef.current) setDirectError(directPairingError("Couldn't pair", err))
    } finally {
      if (mountedRef.current) setDirectBusy(false)
    }
  }

  // ── Authorized clients revocation ──
  const revokeAuthorizedClient = async (client) => {
    setClientBusyJkt(client.client_jkt)
    setClientsError(null)
    try {
      await api.revokeClient(client.client_jkt)
      if (!mountedRef.current) return
      await loadAll({ silent: true })
    } catch (err) {
      if (mountedRef.current) setClientsError(connectError("Couldn't revoke the device", err))
    } finally {
      if (mountedRef.current) setClientBusyJkt('')
    }
  }

  // 저장하지 않은 작업(D492) - 두 설정 칸은 여기서 저장할 수 있고, 보내지 않은 비밀 · 페어링 코드가 있으면 Save 를 내지 않는다
  const deviceNameDirty = isEdited(deviceNameInput, serverDeviceName(status))
  const relayUrlDirty = isEdited(relayUrlInput, serverRelayUrl(status))
  const unsentInput = sharedSecretInput.trim() !== '' || directCodeInput.trim() !== ''
  const saveEdits = async () => {
    if (relayUrlDirty && !(await saveRelayUrl())) return false
    if (deviceNameDirty && !(await updateHostSetting({ device_name: deviceNameInput.trim() }))) return false
    return true
  }
  useDirtyGuard({
    label: 'Settings · Computers',
    dirty: Boolean(status) && (deviceNameDirty || relayUrlDirty || unsentInput),
    save: unsentInput || authBusy || hostBusy ? undefined : saveEdits,
    discard: () => {
      setRelayUrlInput(serverRelayUrl(status))
      setDeviceNameInput(serverDeviceName(status))
      setSharedSecretInput('')
      setDirectCodeInput('')
    },
  })

  if (loading && !status) {
    return (
      <div className="py-2" data-testid="connect-loading">
        <ActivityIndicator label="Loading Connect status" className="text-sm text-dim" />
      </div>
    )
  }

  if (unavailable) {
    return (
      <div className="settings-group" data-testid="connect-unavailable">
        <div className="settings-row">
          <div className="settings-row-text">
            <span className="settings-row-title">Nabla Connect is unavailable</span>
          </div>
          <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => loadAll()}>Retry</button>
        </div>
      </div>
    )
  }

  const thisDevice = status?.this_device || {}
  const hostBadge = hostStatusBadge(status)
  const lanEndpoints = Array.isArray(thisDevice.lan_endpoints) ? thisDevice.lan_endpoints : []
  const pairingEndpoints = (() => {
    const seen = new Set()
    const list = []
    for (const ep of lanEndpoints) {
      if (ep && typeof ep.url === 'string' && ep.url && !seen.has(ep.url)) {
        seen.add(ep.url)
        list.push({ url: ep.url, kind: typeof ep.kind === 'string' ? ep.kind : 'https' })
      }
    }
    return list
  })()
  const directDiagnostic = thisDevice.direct_mode === 'private' && pairingEndpoints.length === 0
    ? resolveDirectDiagnostic(thisDevice)
    : null
  const directCountdown = directOffer?.expires_at ? formatCountdown(directOffer.expires_at, nowMs) : null
  // Direct 카드의 Open in Chat 도 그 PC 의 짝짓기가 지금 성공해 있을 때만이다 - 끊기 · 지우기 · 로그아웃이 지운 것을 늦은 답이 되살리지 못한다
  const directPairing = directDevice ? pairings[directDevice.deviceId] : null
  const directChatEnvironmentId = directPairing?.status === 'paired'
    ? openableEnvironment(directPairing.environmentId, thisDevice.engine_environment_id)
    : ''
  const pairingLinkCountdown = pairingLinkOffer?.expires_at
    ? formatCountdown(pairingLinkOffer.expires_at, nowMs)
    : null

  return (
    <div className="space-y-5" data-testid="connect-section">
      {error && <ErrorState {...error} onRetry={() => loadAll()} testId="connect-error" />}

      <ConnectPairing
        api={api}
        account={{
          signedIn: Boolean(status?.signed_in),
          waiting: Boolean(authFlow),
          busy: authBusy,
          error: authError,
          signIn: () => joinAccountSignIn().promise,
          beginSignIn: joinAccountSignIn,
          reopen: reopenAccountSignIn,
        }}
        host={{
          on: Boolean(thisDevice.host_enabled),
          deviceId: thisDevice.device_id,
          busy: hostBusy,
          error: hostError,
          turnOn: () => updateHostSetting({ host_enabled: true }),
        }}
        pairLink={pairLink}
        now={chatPairings.now}
        pairInChat={pairConnectedDevice}
        pollMs={pairingPollMs}
        waitMs={pairingWaitMs}
        onConnected={(environmentId, options) => {
          if (environmentId) onOpenChat?.(environmentId, options)
        }}
        onChanged={() => loadAll({ silent: true })}
        onRevoking={(device) => {
          if (device?.client_jkt) {
            if (device.label) revokingLabelsRef.current[device.client_jkt] = device.label
            setRevokingClients((cur) => (cur.includes(device.client_jkt) ? cur : [...cur, device.client_jkt]))
            if (!clientsOpenedOnceRef.current) {
              clientsOpenedOnceRef.current = true
              setClientsOpen(true)
            }
          }
        }}
        onOpen={() => { setAuthError(null); setHostError(null) }}
      />

      {/* 1. Account & Relay */}
      <section className="space-y-2" aria-label="Account and relay" data-testid="connect-account-card">
        <div className="flex items-center gap-2 flex-wrap">
          <h3 className="text-base font-medium text-ink">Account &amp; relay</h3>
          {status?.auth_mode && status.auth_mode !== 'supabase' && (
            <span className="chip chip-info" data-testid="connect-auth-mode">
              {AUTH_MODE_LABELS[status.auth_mode] || status.auth_mode}
            </span>
          )}
        </div>
        <div className="settings-group">
          {status?.signed_in ? (
            <div className="settings-row flex-wrap">
              <div className="settings-row-text">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="settings-row-title" data-testid="connect-account-email">
                    {status.account?.email ? <PrivateText value={status.account.email} /> : (status.account?.user_id || 'Signed in')}
                  </span>
                  {accountPlan && <span className="chip" data-testid="connect-account-tier">{accountPlan}</span>}
                </div>
              </div>
              <button
                type="button"
                className="btn-secondary btn-sm shrink-0"
                disabled={authBusy}
                onClick={signOut}
                data-testid="connect-sign-out"
              >
                Sign out
              </button>
            </div>
          ) : authFlow ? (
            <div className="settings-row flex-wrap" data-testid="connect-auth-pending">
              <div className="settings-row-text">
                <span className="settings-row-title" role="status">Waiting for browser sign-in</span>
                <span className="settings-row-desc">Continue in the browser tab that opened.</span>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  onClick={reopenAccountSignIn}
                  data-testid="connect-sign-in-reopen"
                >
                  {signInReopenLabel(authFlow)}
                </button>
                <button
                  type="button"
                  className="btn-ghost btn-sm"
                  onClick={() => cancelAuthFlow()}
                  data-testid="connect-sign-in-cancel"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div className="settings-row flex-wrap">
              <div className="settings-row-text">
                <span className="settings-row-title">Nabla Account</span>
                {status?.sign_in_expired && <span className="settings-row-desc" data-testid="connect-sign-in-expired">Sign-in expired</span>}
              </div>
              <button
                type="button"
                className="btn-secondary btn-sm shrink-0"
                disabled={authBusy}
                aria-busy={authBusy || undefined}
                onClick={startAccountSignIn}
                data-testid="connect-sign-in"
              >
                {status?.sign_in_expired ? 'Sign in again' : 'Sign in'}
              </button>
            </div>
          )}

          {/* Collapsible self-hosted relay (advanced) */}
          <div>
            <button
              type="button"
              className="settings-row settings-summary"
              aria-expanded={advancedOpen}
              onClick={() => setAdvancedOpen((open) => !open)}
              data-testid="connect-advanced-toggle"
            >
              <span className="settings-row-title">Self-hosted relay (advanced)</span>
              <IconChevronRight size={14} className="settings-chevron" />
            </button>
            {advancedOpen && (
              <div className="space-y-3 pb-3" data-testid="connect-advanced-panel">
                <div className="space-y-1.5">
                  <label htmlFor="connect-relay-url-input" className="block text-xs font-medium text-mut">Relay URL</label>
                  <div className="flex items-center gap-2">
                    <input
                      id="connect-relay-url-input"
                      type="text"
                      aria-label="Relay URL"
                      data-testid="connect-relay-url"
                      value={relayUrlInput}
                      disabled={authBusy}
                      placeholder={DEFAULT_RELAY_URL}
                      onChange={(e) => { setRelaySaved(false); setRelayUrlInput(e.target.value) }}
                      className="input font-mono flex-1"
                    />
                    <button
                      type="button"
                      className="btn-secondary btn-sm shrink-0"
                      disabled={authBusy || !relayUrlDirty}
                      onClick={saveRelayUrl}
                      data-testid="connect-save-relay"
                    >
                      Save relay
                    </button>
                  </div>
                  {relaySaved && !relayUrlDirty && (
                    <span className="text-xs text-ok inline-flex items-center gap-1" role="status">
                      <IconCheck size={12} /> Relay URL saved
                    </span>
                  )}
                </div>

                <form className="space-y-1.5" onSubmit={signInSharedSecret}>
                  <label htmlFor="connect-shared-secret-input" className="block text-xs font-medium text-mut">
                    Self-hosted shared secret
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      id="connect-shared-secret-input"
                      type="password"
                      aria-label="Shared secret"
                      data-testid="connect-shared-secret"
                      autoComplete="off"
                      value={sharedSecretInput}
                      disabled={authBusy}
                      placeholder="Enter shared secret for self-hosted relay"
                      onChange={(e) => setSharedSecretInput(e.target.value)}
                      className="input font-mono flex-1"
                    />
                    <button
                      type="submit"
                      className="btn-secondary btn-sm shrink-0"
                      disabled={authBusy || !sharedSecretInput.trim()}
                      data-testid="connect-shared-secret-submit"
                    >
                      Sign in with secret
                    </button>
                  </div>
                </form>
              </div>
            )}
          </div>
        </div>
        {authError && <ErrorState {...authError} testId="connect-auth-error" />}
      </section>

      {/* 2. This Computer (Host) */}
      <section className="space-y-2" aria-label="This computer" data-testid="connect-host-card">
        <div className="flex items-center gap-2 flex-wrap">
          <h3 className="text-base font-medium text-ink">This computer</h3>
          <span className={hostBadge.cls} data-testid="connect-host-status">{hostBadge.label}</span>
        </div>
        <div className="settings-group">
          <div className="py-3 space-y-2">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <label htmlFor="connect-device-name-input" className="settings-row-title">Device name</label>
              <span className="text-xs text-dim">
                {platformLabel(thisDevice.platform)}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <input
                id="connect-device-name-input"
                type="text"
                aria-label="Device name"
                data-testid="connect-device-name"
                value={deviceNameInput}
                disabled={hostBusy}
                placeholder="My Computer"
                onChange={(e) => { setDeviceNameSaved(false); setDeviceNameInput(e.target.value) }}
                className="input flex-1"
              />
              <button
                type="button"
                className="btn-secondary btn-sm shrink-0"
                disabled={hostBusy || !deviceNameDirty}
                onClick={() => updateHostSetting({ device_name: deviceNameInput.trim() })}
                data-testid="connect-device-name-save"
              >
                Save
              </button>
            </div>
            {deviceNameSaved && !deviceNameDirty && (
              <span className="text-xs text-ok inline-flex items-center gap-1" role="status">
                <IconCheck size={12} /> Saved
              </span>
            )}
          </div>

          <SwitchRow
            title="Make this computer reachable"
            checked={Boolean(thisDevice.host_enabled)}
            disabled={hostBusy}
            testId="connect-host-enabled"
            onChange={(next) => updateHostSetting({ host_enabled: next })}
          />

          <SwitchRow
            title="Allow Remote MCP apps"
            checked={thisDevice.allow_remote_mcp !== false}
            disabled={hostBusy}
            testId="connect-allow-remote-mcp"
            onChange={(next) => updateHostSetting({ allow_remote_mcp: next })}
            tip="Apps signed in with your Google account at mcp.nablanous.com can work on this computer, and ask you in their own chat first."
          />

          <UseThisComputer api={api} device={thisDevice} signedIn={status?.signed_in === true} busy={hostBusy} onDisconnect={disconnectPcHome} onChanged={reloadQuietly} />

          {thisDevice.tunnel_connected && thisDevice.engine_mcp_url && (
            <div className="px-4 py-3 space-y-1">
              <div className="settings-row-title">
                Engine MCP URL{' '}
                <InfoTip label="Engine MCP URL" text="The relay terminates TLS and can read codes, tokens, requests and results." />
              </div>
              <code className="block break-all select-all text-xs text-ink" data-testid="connect-engine-mcp-url">
                {thisDevice.engine_mcp_url}
              </code>
            </div>
          )}

          {thisDevice.tunnel_connected && thisDevice.engine_mcp_error && (
            <p className="px-4 py-3 text-xs text-dim" role="status">
              Engine MCP is unavailable ({thisDevice.engine_mcp_error}). Your device tunnel is still connected.
            </p>
          )}

          <SwitchRow
            title="Require approval for new devices"
            checked={thisDevice.require_device_approval !== false}
            disabled={hostBusy}
            testId="connect-require-approval"
            onChange={(next) => updateHostSetting({ require_device_approval: next })}
            tip="Verify a 6-character code before granting access. Not needed for devices added with a pairing code."
          />

          <SwitchRow
            title="Allow Direct LAN / Tailscale"
            checked={thisDevice.direct_mode === 'private'}
            disabled={hostBusy}
            testId="connect-direct-mode"
            onChange={(next) => updateHostSetting({ direct_mode: next ? 'private' : 'off' })}
            tip="Accept direct connections from private LAN and Tailscale addresses."
          />

          {thisDevice.direct_mode !== 'private' && thisDevice.engine_connect_supported === false && (
            <div
              className="px-4 py-3 space-y-1"
              data-testid="connect-engine-outdated"
              data-diagnostic-code="engine_outdated"
            >
              <span className="chip chip-warn">{DIRECT_DIAGNOSTIC_COPY.engine_outdated.label}</span>
              <p className="text-xs text-ink">{DIRECT_DIAGNOSTIC_COPY.engine_outdated.reason}</p>
              <p className="text-xs text-dim">{DIRECT_DIAGNOSTIC_COPY.engine_outdated.action}</p>
            </div>
          )}

          {thisDevice.direct_mode === 'private' && (
            <>
              <div className="px-4 py-3 space-y-1.5" data-testid="connect-direct-endpoints">
                <div className="text-xs font-medium text-mut">Direct HTTPS pairing endpoints</div>
                {pairingEndpoints.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {pairingEndpoints.map((ep) => (
                      <span key={ep.url} className="chip font-mono">
                        {ENDPOINT_KIND_LABELS[ep.kind] ? `${ENDPOINT_KIND_LABELS[ep.kind]} · ` : ''}{ep.url}
                      </span>
                    ))}
                  </div>
                ) : directDiagnostic && (
                  <div
                    className="card p-2.5 space-y-1"
                    data-testid="connect-direct-diagnostic"
                    data-diagnostic-code={directDiagnostic.code}
                  >
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="chip chip-warn" data-testid="connect-direct-diagnostic-label">
                        {directDiagnostic.label}
                      </span>
                    </div>
                    <p className="text-xs text-ink" data-testid="connect-direct-diagnostic-reason">
                      {directDiagnostic.reason}
                    </p>
                    <p className="text-xs text-dim" data-testid="connect-direct-diagnostic-action">
                      {directDiagnostic.action}
                    </p>
                  </div>
                )}
              </div>
            </>
          )}

          <SwitchRow
            title="Prefer direct connections"
            checked={thisDevice.prefer_direct !== false}
            disabled={hostBusy}
            testId="connect-prefer-direct"
            onChange={(next) => updateHostSetting({ prefer_direct: next })}
            tip="Try LAN or Tailscale first and fall back to encrypted relay when away."
          />
        </div>
        {hostError && <ErrorState {...hostError} testId="connect-host-error" />}
        {thisDevice.reason_code === 'clock_wrong' && (
          <ErrorState title="This computer's clock is wrong" detail="Turn on automatic date and time. Nabla then connects by itself." testId="connect-clock-error" />
        )}
        {thisDevice.reason_code === 'too_many_computers' && (
          <ErrorState title="Your account has too many computers" detail="Remove one you no longer use. Nabla then connects by itself." testId="connect-full-error" />
        )}
        {thisDevice.reason_code === 'removed_from_account' && (
          <ErrorState title="This computer was removed from your account" detail="Turn on Make this computer reachable to add it again." testId="connect-removed-error" />
        )}
        {thisDevice.reason_code === 'on_another_account' && (
          <ErrorState title="This computer is still on another account" detail="Sign in with that account and sign out again. Then sign in here." testId="connect-account-error" />
        )}
      </section>

      {/* 3. Pending Device Approvals (prominent whenever non-empty) */}
      {approvals.length > 0 && (
        <section className="space-y-2" aria-label="Pending device approvals" data-testid="connect-approvals-card">
          <div className="flex items-center gap-2">
            <h3 className="text-base font-medium text-ink">Pending device approvals</h3>
            <span className="chip chip-warn">{approvals.length} pending</span>
          </div>
          <div className="card card-raised divide-y divide-line">
            {approvals.map((approval) => {
              const busy = approvalBusyId === approval.approval_id
              return (
                <div
                  key={approval.approval_id}
                  className="p-4 flex items-center justify-between gap-4 flex-wrap"
                  data-testid={`connect-approval-${approval.approval_id}`}
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-sm font-medium text-ink">
                        {approval.client_label || 'New computer'}
                      </span>
                      <span className="chip">
                        {approval.requested_role === 'peer' ? 'Agent delegation' : 'Remote access'}
                      </span>
                    </div>
                    <p className="text-xs text-mut">Confirm this code matches the requesting computer.</p>
                  </div>
                  <div className="flex items-center gap-3 flex-wrap shrink-0">
                    <span
                      className="font-mono text-lg font-medium tracking-wider text-ink px-2.5 py-1 rounded-md bg-panel2 border border-line"
                      data-testid={`connect-approval-code-${approval.approval_id}`}
                    >
                      {approval.verification_code}
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        disabled={busy}
                        onClick={() => decideApproval(approval.approval_id, false)}
                        data-testid={`connect-deny-${approval.approval_id}`}
                      >
                        Deny
                      </button>
                      <button
                        type="button"
                        className="btn-primary btn-sm"
                        disabled={busy}
                        onClick={() => decideApproval(approval.approval_id, true)}
                        data-testid={`connect-approve-${approval.approval_id}`}
                      >
                        Approve
                      </button>
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
          {approvalError && <ErrorState {...approvalError} testId="connect-approval-error" />}
        </section>
      )}

      {/* 4. Your Devices */}
      <section className="space-y-2" aria-label="Your devices" data-testid="connect-devices-card">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-base font-medium text-ink">Your devices</h3>
          <button
            type="button"
            className="btn-ghost btn-sm"
            onClick={() => loadAll({ silent: true })}
            data-testid="connect-devices-refresh"
          >
            <IconRefresh size={14} />
            <span>Refresh</span>
          </button>
        </div>
        <div className="settings-group">
          {devices.length === 0 ? (
            <div className="settings-row">
              <span className="text-sm text-dim" data-testid="connect-devices-empty">
                No devices registered on this account yet.
              </span>
            </div>
          ) : (
            devices.map((device) => {
              const busy = busyDevices[device.device_id] === true
              const presence = devicePresence(device)
              const transport = device.connected ? TRANSPORT_LABELS[presence.transport] : undefined
              const pending = pendingConnect[device.device_id] || null
              const peerLinked = Boolean(peerFor(device))
              const chatPairing = pairings[device.device_id] || null
              // Open in Chat 은 이 페이지에서 Chat 이 짝지어 답한 id 로만 연다 - 목록의 id 는 연결의 답 전에도 서고 Chat 이 그 PC 를 아는지 말하지 않는다
              const chatEnvironmentId = chatPairing?.status === 'paired'
                ? openableEnvironment(chatPairing.environmentId, thisDevice.engine_environment_id)
                : ''
              // 연결됐지만 이 페이지에서 짝짓지 않은 PC(다시 연 페이지 · 끊긴 짝짓기)는 다시 짝짓는다 - Relay 에 떠 있으면 연결을 다시 받아, 아니면 새 코드로
              const pairAgain = Boolean(onOpenChat) && device.connected && !chatPairing && !busy && !pending
              const chatPending = chatPairing?.status === 'pairing'
                || (chatPairing?.status === 'connecting' && device.connected && !pending)
              // 짝짓기 실패는 연결된 줄에 한 줄로 남는다. 다시 잇는 중이거나, 이번 방문의 Direct 카드가 같은 PC 의 실패를 이미 알리면 숨긴다
              const chatFailed = chatPairing?.status === 'failed' && device.connected && !busy && !pending
                && directDevice?.deviceId !== device.device_id
              const feedback = deviceFeedback[device.device_id]
                || (chatFailed ? { ok: false, text: 'Could not pair in Chat', detail: chatPairing.detail, retry: chatPairing.via } : null)

              return (
                <div key={device.device_id} className="px-4 py-3 space-y-2.5" data-testid={`connect-device-${device.device_id}`}>
                  <div className="flex items-center justify-between gap-3 flex-wrap">
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="settings-row-title truncate">{device.name}</span>
                        {device.is_self && <span className="chip">This computer</span>}
                      </div>
                      <div className="text-xs text-dim">
                        {platformLabel(device.platform)} · <span className={presence.up ? 'text-ink' : undefined} data-testid={`connect-device-presence-${device.device_id}`}>{presence.label}</span>
                        {transport && (
                          <>
                            {' · '}
                            <span data-testid={`connect-device-transport-${device.device_id}`}>{transport}</span>
                          </>
                        )}
                        {presence.lastSeen ? ` · Last seen ${formatTime(presence.lastSeen)}` : ''}
                      </div>
                    </div>

                    {!device.is_self && (
                      <div className="flex items-center gap-2 flex-wrap shrink-0">
                        {device.connected ? (
                          <>
                            {onOpenChat && chatEnvironmentId && (
                              <button
                                type="button"
                                className="btn-secondary btn-sm"
                                onClick={() => onOpenChat(chatEnvironmentId, { label: device.name })}
                                data-testid={`connect-device-open-chat-${device.device_id}`}
                              >
                                Open in Chat
                              </button>
                            )}
                            {pairAgain && (device.online ? (
                              <button
                                type="button"
                                className="btn-secondary btn-sm"
                                onClick={() => startAttempt(device, 'connect')}
                                data-testid={`connect-device-pair-chat-${device.device_id}`}
                              >
                                Pair in Chat
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="btn-secondary btn-sm"
                                onClick={focusDirectCodeInput}
                                data-testid={`connect-device-new-code-${device.device_id}`}
                              >
                                Pair with code
                              </button>
                            ))}
                            <button
                              type="button"
                              className="btn-danger btn-sm"
                              disabled={busy}
                              onClick={() => startAttempt(device, 'disconnect')}
                              data-testid={`connect-device-disconnect-${device.device_id}`}
                            >
                              Disconnect
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="btn-primary btn-sm"
                            disabled={busy || !device.online}
                            aria-busy={busy || undefined}
                            onClick={() => startAttempt(device, 'connect')}
                            data-testid={`connect-device-connect-${device.device_id}`}
                          >
                            Connect
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn-danger btn-sm"
                          disabled={busy}
                          onClick={() => startAttempt(device, 'remove')}
                          data-testid={`connect-device-remove-${device.device_id}`}
                        >
                          Remove
                        </button>
                      </div>
                    )}
                  </div>

                  {!device.is_self && device.connected && (
                    <div className="flex items-center justify-between gap-3 pt-1 border-t border-line">
                      <div className="min-w-0">
                        <span className="text-xs font-medium text-ink">Allow agent delegation</span>
                      </div>
                      <Switch
                        checked={peerLinked}
                        disabled={busy || Boolean(pending)}
                        aria-label={`Allow agent delegation for ${device.name}`}
                        testId={`connect-device-peer-link-${device.device_id}`}
                        onChange={(next) => startAttempt(device, next ? 'delegate' : 'unlink')}
                      />
                    </div>
                  )}

                  {pending && (
                    <div
                      role="status"
                      className="card p-3 flex items-center justify-between gap-3 flex-wrap"
                      data-testid={`connect-device-approval-banner-${device.device_id}`}
                    >
                      <div className="space-y-1 min-w-0">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span
                            className="font-mono text-base font-medium tracking-wider text-ink px-2 py-0.5 rounded bg-panel2 border border-line"
                            data-testid={`connect-device-verification-code-${device.device_id}`}
                          >
                            {pending.verification_code}
                          </span>
                          <span className="text-xs text-ink">
                            Confirm code {pending.verification_code} on {device.name} to approve
                          </span>
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          className="btn-secondary btn-sm"
                          disabled={busy}
                          onClick={() => runAttempt(pending.attempt)}
                          data-testid={`connect-device-retry-${device.device_id}`}
                        >
                          Retry / Check Approval
                        </button>
                        <button
                          type="button"
                          className="btn-ghost btn-sm"
                          onClick={() => dismissPendingConnect(device.device_id)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}

                  {chatPending && (
                    <p role="status" className="text-xs text-dim" data-testid={`connect-device-pairing-${device.device_id}`}>
                      Pairing in Chat…
                    </p>
                  )}

                  {feedback && (feedback.ok ? (
                    <p role="status" className="text-xs text-ok" data-testid={`connect-device-feedback-${device.device_id}`}>
                      {feedback.text}
                    </p>
                  ) : (
                    // 실패는 한 줄과 다음 동작이고 Chat 이 준 원문은 접힌 Details 안에 있다(D736). 코드로 이은 PC 는 새 코드로만 다시 짝짓는다
                    <Notice tone="err" surface="plain" title={feedback.text} detail={feedback.detail || ''}
                      action={feedback.retry === 'connect'
                        ? { label: 'Try again', onClick: () => startAttempt(device, 'connect'), testId: `connect-device-pair-retry-${device.device_id}` }
                        : feedback.retry === 'code'
                          ? { label: 'Pair with code', onClick: focusDirectCodeInput, testId: `connect-device-pair-code-${device.device_id}` }
                          : null}
                      testId={`connect-device-feedback-${device.device_id}`} />
                  ))}
                </div>
              )
            })
          )}
        </div>
        {devicesError && <ErrorState {...devicesError} testId="connect-devices-error" />}
      </section>

      {/* 5. Authorized Remote Devices */}
      <section className="space-y-2" aria-label="Authorized remote devices" data-testid="connect-clients-card">
        <button
          type="button"
          className="settings-row settings-summary"
          aria-expanded={clientsOpen}
          onClick={() => setClientsOpen((open) => !open)}
          data-testid="connect-clients-toggle"
        >
          <span className="settings-row-title">
            Authorized remote devices{clientCount > 0 && <span className="font-normal tabular-nums text-dim"> {clientCount}</span>}
          </span>
          <IconChevronRight size={14} className="settings-chevron" />
        </button>
        {clientsOpen && (
          <div className="settings-group" data-testid="connect-clients-list">
            {clients.length === 0 && revokingClients.length === 0 ? (
              <div className="settings-row">
                <span className="text-sm text-dim">No remote devices have been approved yet.</span>
              </div>
            ) : (
              <>
                {clients.map((client) => {
                  const revoking = clientBusyJkt === client.client_jkt
                  const suffix = (client.client_device_id || client.client_jkt)?.slice(-4)
                  const label = client.client_label || (suffix ? `Computer ending in ${suffix}` : 'Remote computer')
                  return (
                    <div
                      key={client.client_jkt}
                      className="settings-row flex-wrap"
                      data-testid={`connect-client-${client.client_jkt}`}
                    >
                      <div className="settings-row-text">
                        <span className="settings-row-title">{label}</span>
                        <span className="settings-row-desc">
                          Approved {formatTime(client.approved_at)} · Last used {formatTime(client.last_used_at)}
                        </span>
                      </div>
                      <button
                        type="button"
                        className="btn-danger btn-sm shrink-0"
                        disabled={revoking}
                        aria-label={`Revoke ${label}`}
                        onClick={() => revokeAuthorizedClient(client)}
                        data-testid={`connect-client-revoke-${client.client_jkt}`}
                      >
                        Revoke
                      </button>
                    </div>
                  )
                })}
                {revokingClients.filter((jkt) => !clients.some((c) => c.client_jkt === jkt)).map((jkt) => {
                  const suffix = jkt.slice(-4)
                  const label = revokingLabelsRef.current[jkt] || (suffix ? `Computer ending in ${suffix}` : 'Remote computer')
                  return (
                    <div
                      key={`revoking-${jkt}`}
                      className="settings-row flex-wrap"
                      data-testid={`connect-client-revoking-${jkt}`}
                    >
                      <div className="settings-row-text">
                        <span className="settings-row-title" role="status">Revoking {label}…</span>
                        <span className="settings-row-desc">It may keep access until Chat responds.</span>
                      </div>
                    </div>
                  )
                })}
              </>
            )}
          </div>
        )}
        {clientsError && <ErrorState {...clientsError} testId="connect-clients-error" />}
      </section>

      {/* 6. Advanced - Direct 방식 둘 */}
      <section className="space-y-2" aria-label="Advanced">
        <CollapsibleGroup title="Advanced" testId="connect-direct-pairing-card">
          {thisDevice.direct_mode === 'private' && (
            <div className="px-4 py-3 space-y-2.5" data-testid="connect-pairing-link-row">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div className="settings-row-text">
                  <span className="settings-row-title">Direct HTTPS pairing link</span>
                </div>
                <button
                  type="button"
                  className="btn-secondary btn-sm shrink-0"
                  disabled={pairingLinkBusy || hostBusy || pairingEndpoints.length === 0}
                  onClick={createLanPairingLink}
                  data-testid="connect-pairing-link-create"
                >
                  Create pairing link
                </button>
              </div>

              {pairingLinkOffer?.credential && (
                <div className="card p-3 space-y-2.5" data-testid="connect-pairing-link-offer">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <span className="text-xs font-medium text-mut">One-time pairing link &amp; code</span>
                    {pairingLinkCountdown && (
                      <span className="chip" data-testid="connect-pairing-link-countdown">
                        {pairingLinkCountdown}
                      </span>
                    )}
                  </div>

                  {Array.isArray(pairingLinkOffer.endpoints) && pairingLinkOffer.endpoints.length > 0 && (
                    <div className="space-y-1.5">
                      {pairingLinkOffer.endpoints.map((ep, index) => {
                        const key = `url:${index}`
                        return (
                          <div key={ep.url} className="flex items-center gap-2">
                            <span className="chip shrink-0">
                              {ENDPOINT_KIND_LABELS[ep.kind] || 'Direct'}
                            </span>
                            <code className="flex-1 min-w-0 overflow-x-auto rounded-md border border-line bg-panel2 px-2.5 py-1.5 font-mono text-xs text-ink">
                              {ep.url}
                            </code>
                            <button
                              type="button"
                              className="btn-secondary btn-sm shrink-0"
                              onClick={() => copyPairingText(key, ep.pairing_url)}
                              data-testid={`connect-pairing-link-copy-${index}`}
                            >
                              {pairingCopiedKey === key ? <IconCheck size={14} /> : <IconCopy size={14} />}
                              <span>{pairingCopiedKey === key ? 'Copied' : 'Copy link'}</span>
                            </button>
                          </div>
                        )
                      })}
                    </div>
                  )}

                  <div className="flex items-center gap-2">
                    <code
                      className="flex-1 min-w-0 overflow-x-auto rounded-md border border-line bg-panel2 px-2.5 py-1.5 font-mono text-xs text-ink"
                      data-testid="connect-pairing-link-code"
                    >
                      {pairingLinkOffer.credential}
                    </code>
                    <button
                      type="button"
                      className="btn-secondary btn-sm shrink-0"
                      onClick={() => copyPairingText('code', pairingLinkOffer.credential)}
                      data-testid="connect-pairing-link-copy-code"
                    >
                      {pairingCopiedKey === 'code' ? <IconCheck size={14} /> : <IconCopy size={14} />}
                      <span>{pairingCopiedKey === 'code' ? 'Copied' : 'Copy code'}</span>
                    </button>
                  </div>

                  <p className="text-xs text-dim">
                    In Settings › Computers › Connected environments → Add environment, paste the link or host + code.
                  </p>
                </div>
              )}

              {pairingLinkError && <ErrorState {...pairingLinkError} testId="connect-pairing-link-error" />}
            </div>
          )}

          <div className="px-4 py-3 space-y-2.5">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <div className="settings-row-text">
                <span className="settings-row-title">Direct offline pairing</span>
              </div>
              <button
                type="button"
                className="btn-secondary btn-sm shrink-0"
                disabled={directBusy}
                onClick={createOfflinePairing}
                data-testid="connect-direct-create"
              >
                Create pairing code
              </button>
            </div>

            {directOffer?.pairing_code && (
              <div className="card p-3 space-y-2" data-testid="connect-direct-offer">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <span className="text-xs font-medium text-mut">One-time pairing code</span>
                  {directCountdown && (
                    <span className="chip" data-testid="connect-direct-countdown">{directCountdown}</span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <code
                    className="flex-1 min-w-0 overflow-x-auto rounded-md border border-line bg-panel2 px-2.5 py-1.5 font-mono text-xs text-ink"
                    data-testid="connect-direct-code"
                  >
                    {directOffer.pairing_code}
                  </code>
                  <button
                    type="button"
                    className="btn-secondary btn-sm shrink-0"
                    onClick={copyOfflinePairingCode}
                    data-testid="connect-direct-copy"
                  >
                    {directCopied ? <IconCheck size={14} /> : <IconCopy size={14} />}
                    <span>{directCopied ? 'Copied' : 'Copy'}</span>
                  </button>
                </div>
                {Array.isArray(directOffer.endpoints) && directOffer.endpoints.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {directOffer.endpoints.map((ep) => (
                      <span key={ep} className="chip font-mono">{ep}</span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          <form className="px-4 py-3 space-y-2" onSubmit={redeemOfflinePairing}>
            <label htmlFor="connect-direct-code-input" className="settings-row-title block">Pair with code</label>
            <div className="flex items-center gap-2">
              <input
                id="connect-direct-code-input"
                type="text"
                aria-label="Direct pairing code"
                data-testid="connect-direct-input"
                value={directCodeInput}
                disabled={directBusy}
                placeholder="nabla-pair://v1/..."
                onChange={(e) => setDirectCodeInput(e.target.value)}
                className="input font-mono flex-1"
              />
              <button
                type="submit"
                className="btn-primary btn-sm shrink-0"
                disabled={directBusy || !directCodeInput.trim()}
                data-testid="connect-direct-redeem"
              >
                Pair with code
              </button>
            </div>
          </form>
        </CollapsibleGroup>
        {directNotice && (
          <div className="flex items-center gap-2 flex-wrap">
            <p role="status" className="text-xs text-ok" data-testid="connect-direct-notice">{directNotice}</p>
            {onOpenChat && directChatEnvironmentId && (
              <button
                type="button"
                className="btn-secondary btn-sm"
                onClick={() => onOpenChat(directChatEnvironmentId, { label: directDevice.label })}
                data-testid="connect-direct-open-chat"
              >
                Open in Chat
              </button>
            )}
          </div>
        )}
        {directError && <ErrorState {...directError} testId="connect-direct-error" />}
      </section>
    </div>
  )
}
