// 앱을 찾고, 에이전트에 연결하고, 떼는 자리. 모양과 쓰는 법은 runtime/apps/web/src/nabla/connectApps/appConnections.ts 에 있다.
import { createElement } from 'react'
import { api } from '../../api.js'
import { openConnectApps } from '../../lib/openConnectApps.js'
import AppLogo from '../marketplace/AppLogo.jsx'
import { addBody, canDisconnect } from '../marketplace/catalogView.js'
import { canSignIn, initialValues, nativeView, optionValues, optionsReady } from '../marketplace/nativeView.js'
import { addApp, appsStore, disconnectApp, refreshAgents, refreshCatalog, refreshDirectory, setEnabled } from '../marketplace/useApps.js'
import { nativeViews } from '../marketplace/useNativeApps.js'
import {
  CANCELLED, CONNECTED, CONNECTING, NEEDS_SIGN_IN, appsView, attemptApplies, failed, hasOwnSettings, notConnected, storedMark, storedStatus,
} from './connectionsModel.js'
import { ask } from './openStep.js'

const REREAD_GAP_MS = 5000

let views = new Map()
let attempts = []

const listeners = new Set()
const emit = () => { for (const listener of listeners) listener() }

const readApps = () => Promise.all([refreshCatalog(), refreshDirectory()])
const appOf = (id) => [...appsStore.catalog().rows, ...appsStore.directory().rows].find((app) => app.id === id)
const agentOf = (id) => appsStore.agents().rows.find((agent) => agent.id === id)

/** 끝난 연결의 실패를 지운다. 실패는 그것을 본 화면을 떠날 때까지만 말한다 */
export function forgetFailures() {
  const kept = attempts.filter((a) => a.status.state !== 'failed')
  if (kept.length === attempts.length) return
  attempts = kept
  emit()
}

function record(appId, agentId, status, mark = '') {
  attempts = attempts.filter((a) => a.appId !== appId || a.agentId !== agentId)
  if (status) attempts.push({ appId, agentId, status, mark })
  emit()
}

function pruneAttempts() {
  const kept = attempts.filter((attempt) => {
    if (!attempt.mark) return true
    const app = appOf(attempt.appId)
    return !!app && attemptApplies(app, agentOf(attempt.agentId), views.get(attempt.agentId), attempt)
  })
  if (kept.length !== attempts.length) attempts = kept
}

function setView(agentId, view) {
  if (views.get(agentId) === view) return
  views = new Map(views).set(agentId, view)
  pruneAttempts()
  emit()
}

/** 에이전트의 자기 설정을 읽은 화면은 그 답을 여기에도 넣는다 */
export function storeView(agentId, view) {
  setView(agentId, view)
  return view
}

nativeViews.subscribe(setView)
appsStore.subscribe(pruneAttempts)

async function readView(agentId) {
  const view = nativeView(await api.apps.native.view(agentId))
  nativeViews.publish(agentId, view)
  return view
}

let readAt = -Infinity
export async function refreshApps() {
  readAt = Date.now()
  await Promise.all([readApps(), refreshAgents()])
  const ids = appsStore.agents().rows.filter(hasOwnSettings).map((agent) => agent.id)
  const worker = async () => { while (ids.length) await readView(ids.shift()).catch(() => {}) }
  await Promise.all([worker(), worker(), worker()])
}

const icons = new Map()
function iconOf({ id, name }) {
  if (!icons.has(id)) icons.set(id, ({ size }) => createElement(AppLogo, { id, name, size }))
  return icons.get(id)
}

const hasRows = (read) => read.loaded && (read.missing || !read.error || read.rows.length > 0)

let inputs = []
let apps = null
// 바뀐 것이 없으면 같은 배열을 돌려준다 - useSyncExternalStore 가 참조로 비교한다
function current() {
  const next = [appsStore.catalog(), appsStore.directory(), appsStore.agents(), views, attempts]
  if (next.some((input, i) => input !== inputs[i])) {
    inputs = next
    const [catalog, directory, agents] = next
    apps = hasRows(catalog) && directory.loaded && hasRows(agents)
      ? appsView([...catalog.rows, ...directory.rows], agents.rows, views, attempts).map((app) => ({ ...app, icon: iconOf(app) }))
      : null
  }
  return apps
}

function subscribe(onChange) {
  if (Date.now() - readAt >= REREAD_GAP_MS) refreshApps()
  listeners.add(onChange)
  const stop = appsStore.subscribe(onChange)
  return () => { listeners.delete(onChange); stop() }
}

function askPerson(kind, props, signal) {
  record(props.app.id, props.agent.id, NEEDS_SIGN_IN)
  return ask(kind, props, signal)
}

async function runTerminal({ app, agent, session, open }, signal) {
  const start = async (size) => {
    const ready = session
    session = null
    return ready || (await open(size)).terminal
  }
  const asks = views.get(agent.id)?.family === 'hermes'
  try {
    return await askPerson('terminal', { app, agent, start, asks }, signal)
  } finally {
    if (session) api.closeTerminal(session.id).catch(() => {})     // 창이 세션을 받기 전에 닫혔다
  }
}

async function connectCustom(app, agent, signal) {
  if (!agent.connections.some((c) => c.app === app.id)) await addApp(addBody(app, [agent.id], app.defaultScopes))
  const stored = storedStatus(app, agentOf(agent.id))
  if (stored?.state === 'connected') return stored
  const result = (await askPerson('sign-in', { app, agent }, signal)) || CANCELLED
  if (result.state === 'connected') await refreshAgents(true)
  return result
}

// `session` 은 앱을 넣고 로그인까지 하는 명령이다. 없으면 로그인만 하는 명령을 연다
async function signInTerminal(app, agent, session, signal) {
  const open = (size) => api.apps.native.signIn(agent.id, app.id, size)
  const finished = await runTerminal({ app, agent, session, open }, signal)
  if (!finished) return CANCELLED
  return finished.exitCode === 0 ? CONNECTED : notConnected(app)
}

async function signInBase(app, agent, view, signal) {
  const n = view.apps.get(app.id)
  if (!canSignIn(n)) return storedStatus(app, agent, view)
  if (n.signIn.kind === 'terminal') {
    const status = await signInTerminal(app, agent, null, signal)
    if (status?.state === 'connected') await readView(agent.id)
    return status
  }
  await askPerson('note', { app, agent, note: n.signIn.note }, signal)
  return NEEDS_SIGN_IN
}

function addBase(app, agent, view, signal) {
  const n = view.apps.get(app.id)
  const values = initialValues(n.options)
  // 고를 것 · 내려받는 패키지 · 알아 둘 것이 있으면 넣기 전에 창으로 말한다(D618 3)
  const silent = optionsReady(n.options, values) && !n.add.downloads && !n.add.note
  return silent ? api.apps.native.add(agent.id, app.id, optionValues(n.options, values)) : askPerson('add', { app, agent, view }, signal)
}

async function removeBase(app, agent, signal) {
  const { terminal } = await api.apps.native.remove(agent.id, app.id)
  if (terminal) await runTerminal({ app, agent, session: terminal }, signal)
  await readView(agent.id)
}

async function connectBase(app, agent, view, signal) {
  if (view.apps.get(app.id).state !== 'available') return signInBase(app, agent, view, signal)
  const added = await addBase(app, agent, view, signal)
  if (!added) return CANCELLED
  const status = added.terminal
    ? await signInTerminal(app, agent, added.terminal, signal)
    : await signInBase(app, agent, await readView(agent.id), signal)
  // 로그인을 마치지 못한 앱이 설정에 남으면 다음에 읽을 때 연결된 것으로 보인다
  if (status?.state === 'cancelled' || status?.state === 'failed') await removeBase(app, agent, signal)
  if (!added.terminal || status.state !== 'connected') return status
  // 넣지 못했거나 사람이 거절해도 0 으로 끝나는 명령이 있다(hermes mcp add)
  return storedStatus(app, agent, await readView(agent.id)) || notConnected(app)
}

async function connectApp(app, agentId, signal) {
  const agent = agentOf(agentId)
  if (!agent) return failed('error', 'Agent not found')
  const view = hasOwnSettings(agent) ? await readView(agentId) : undefined
  const stored = storedStatus(app, agent, view)
  if (stored?.state === 'connected' || stored?.code === 'agent_unsupported') return stored
  return view ? connectBase(app, agent, view, signal) : connectCustom(app, agent, signal)
}

// 창은 한 번에 하나만 선다
let turn = Promise.resolve()
function inTurn(work) {
  turn = turn.then(work, work)
  return turn
}

function connect(targets, { signal } = {}) {
  const known = current() || []
  for (const { appId, agentId } of targets) {
    const status = known.find((app) => app.id === appId)?.agents[agentId]
    if (status?.state !== 'connected') record(appId, agentId, CONNECTING)
  }
  return inTurn(async () => {
    await Promise.all([readApps(), refreshAgents(true)])
    for (const { appId, agentId } of targets) {
      const app = appOf(appId)
      if (!app || signal?.aborted) {
        record(appId, agentId, null)
        continue
      }
      let status
      try {
        status = await connectApp(app, agentId, signal)
      } catch (e) {
        console.error(e)
        status = notConnected(app)
      }
      const nextAgent = agentOf(agentId)
      const nextView = views.get(agentId)
      const stored = nextAgent ? storedStatus(app, nextAgent, nextView) : null
      record(appId, agentId, status?.state === 'connected' && stored?.state === 'connected' ? null : status, storedMark(app, nextAgent, nextView))
    }
  })
}

async function detachCustom(agent, appId) {
  const conn = agent?.connections.find((c) => c.app === appId)
  if (!conn) return
  if (canDisconnect(conn)) {
    try {
      await disconnectApp(agent, appId)
      return
    } catch (e) {
      if (e?.status !== 404) throw e
    }
  }
  if (conn.enabled) await setEnabled(agent, appId, false)
}

function detach(targets) {
  return inTurn(async () => {
    await Promise.all([readApps(), refreshAgents(true)])
    for (const { appId, agentId } of targets) {
      const agent = agentOf(agentId)
      if (agent && hasOwnSettings(agent)) await removeBase(appOf(appId), agent)
      else await detachCustom(agent, appId)
      record(appId, agentId, null)
    }
  })
}

export const appConnections = { catalog: { current, subscribe }, connect, detach, openMarketplace: openConnectApps }
