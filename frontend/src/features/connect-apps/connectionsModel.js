import { NOT_REACHABLE, needsSignIn } from '../marketplace/catalogView.js'
import { nativeStatus } from '../marketplace/nativeView.js'

export const CONNECTING = Object.freeze({ state: 'connecting' })
export const NEEDS_SIGN_IN = Object.freeze({ state: 'needs_sign_in' })
export const CONNECTED = Object.freeze({ state: 'connected' })
export const CANCELLED = Object.freeze({ state: 'cancelled' })
export const failed = (code, reason) => ({ state: 'failed', code, reason })
export const notConnected = (app, code = 'error') => failed(code, `Couldn't connect ${app.name}`)
const EXPIRED = Object.freeze(failed('state_expired', 'Sign-in expired'))
const unsupported = (reason) => failed('agent_unsupported', reason || NOT_REACHABLE)

// Codex 는 로그인하지 않은 앱을 상태가 아니라 이 글로 알린다(backend/harness_inventory/codex.py)
const SIGNED_OUT = 'Not signed in'

/** 설치된 기본 에이전트의 앱은 Nabla 가 아니라 그 에이전트의 자기 설정에 있다. */
export const hasOwnSettings = (agent) => agent.agentClass === 'base'

/** 이 에이전트가 이 앱을 읽기만 하는가(D861). 자기 설정으로 이은 앱은 그 앱이 주는 대로다 */
export const onlyReads = (app, agent) => app.readsOnly && !hasOwnSettings(agent)

function ownSettingsStatus(app, agent, view) {
  const n = view.apps.get(app.id)
  if (!view.supported || !n || n.state === 'unavailable') return unsupported(n?.reason || view.reason)
  if (n.state === 'available') return null
  if (n.state === 'conflict') return unsupported(nativeStatus(n, agent.name).label)
  if (n.state !== 'added') return CONNECTED
  if (n.detail === SIGNED_OUT) return NEEDS_SIGN_IN
  switch (n.status) {
    case 'needs_auth':
    case 'pending': return NEEDS_SIGN_IN
    case 'disabled': return unsupported(`Turned off in ${agent.name}`)
    case 'failed': return notConnected(app)
    // 로그인했는지는 연결 확인을 돌려야 안다. 모르면 연결된 것으로 본다
    default: return CONNECTED
  }
}

export function storedStatus(app, agent, view) {
  const own = hasOwnSettings(agent)
  const unusable = agent.unusable[app.id] || (own || app.available ? '' : app.unavailableReason)
  if (unusable) return unsupported(unusable)
  if (own) return view ? ownSettingsStatus(app, agent, view) : null
  const connection = agent.connections.find((c) => c.app === app.id)
  if (!connection) return null
  if (!connection.enabled) return needsSignIn(connection) ? NEEDS_SIGN_IN : null
  return connection.state === 'connected' ? CONNECTED : NEEDS_SIGN_IN
}

export function storedMark(app, agent, view) {
  const stored = agent ? storedStatus(app, agent, view) : null
  return `${stored?.state} ${view?.live.checkedAt}`
}

export function attemptApplies(app, agent, view, { status, mark }) {
  if (!mark) return true
  if (mark !== storedMark(app, agent, view)) return false
  if (status?.state === 'connected') {
    if (!agent || !hasOwnSettings(agent)) return false
    if (!view?.live.available || view.apps.get(app.id)?.detail === SIGNED_OUT) return false
  }
  return true
}

/**
 * `attempts` 는 이 화면에서 누른 연결이다. 도는 연결은 `mark` 가 비어 있고 늘 보인다. 끝난 연결의 결과는 저장된 상태가 그때(`mark`) 그대로인 동안만 보인다.
 */
export function appsView(apps, agents, views, attempts) {
  return apps.map((app) => {
    const statuses = {}
    for (const agent of agents) {
      const stored = storedStatus(app, agent, views.get(agent.id))
      if (stored) statuses[agent.id] = stored
    }
    for (const attempt of attempts) {
      if (attempt.appId !== app.id) continue
      const agent = agents.find((a) => a.id === attempt.agentId)
      if (attemptApplies(app, agent, views.get(attempt.agentId), attempt)) statuses[attempt.agentId] = attempt.status
    }
    return {
      id: app.id,
      name: app.name,
      description: app.description,
      category: app.category,
      capabilities: app.capabilities,
      said: app.said,
      paid: app.paid,
      readsOnly: app.readsOnly,
      reads: app.reads,
      needsSignIn: app.needsSignIn,
      unavailable: app.needsSetting || (app.available ? null : app.unavailableReason || 'Not available yet'),
      connected: Object.values(statuses).some((status) => status.state === 'connected'),
      agents: statuses,
    }
  })
}

export function signInResult({ error, tired, request }, app) {
  if (error) return notConnected(app)
  if (tired) return EXPIRED
  switch (request?.state) {
    case 'connected': return CONNECTED
    case 'expired': return EXPIRED
    case 'failed': return request.failure === EXPIRED.code ? EXPIRED : notConnected(app, request.failure || 'error')
    case 'denied':
    case 'cancelled': return CANCELLED
    default: return null
  }
}
