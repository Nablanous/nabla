// Studio › Apps 의 Custom MCP(D769) - 사람이 직접 더한 MCP 서버를 더하고, 켜고 끄고, 에이전트에 붙인다. 목록은 앱과 같은 자리(connect-apps/ConnectApps.jsx)에 서고(`list`),
// 누른 서버의 상세나 편집기가 그 자리를 덮는다(`page`). 이름이 아는 앱의 것인 서버는 그 앱의 아이콘으로 선다(`resolver.serverApp`).
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import Toast from '../../components/Toast.jsx'
import { useAsk } from '../../components/ui/index.js'
import { resolver } from '../../lib/agentLogos.js'
import { refreshMcpServers, refreshRegistry, refreshStudioTools, useLiveMcpServers } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import ServerEditor from './ServerEditor.jsx'
import ServerPage from './ServerPage.jsx'
import { serverBody, serverName, serverNotes, serverState, serverTarget } from './library.js'

const CHECK_AGAIN_MS = 1000

function rowOf(server) {
  const state = serverState(server)
  const target = serverTarget(server)
  const { app, name } = resolver.serverApp(server.id, serverName(server))
  return { id: server.id, app, name, line: serverNotes(server) || target, state, text: `${server.id} ${serverName(server)} ${name} ${serverNotes(server)} ${target}`.toLowerCase() }
}

/** `confirmLeave()` - 떠나도 되는가(편집 중이면 묻는다). 답: `list`(ConnectApps 의 `custom`) · `page`(자리를 덮은 상세 · 편집기, 없으면 null) · `notices`(확인 창과 알림) · `open(id)`(id 가 없으면 목록) */
export function useCustomServers({ active, roster, confirmLeave, onOpenAgent, onOpenAgents }) {
  const library = useLiveMcpServers(active)
  const [place, setPlace] = useState(null)            // null - 목록 · { mode: 'view' | 'edit' | 'new', id }
  const [fresh, setFresh] = useState('')              // 갓 등록한 서버 - 상세가 가진 툴을 바로 읽는다
  const [toast, setToast] = useState(null)
  const { askConfirm, askEl } = useAsk()
  // 원격 서버의 상태는 서버가 뒤에서 잰다 - 재는 동안만 다시 읽는다
  const checking = active && (library.rows || []).some((server) => server.checking)
  useEffect(() => {
    if (!checking) return undefined
    const timer = setInterval(() => refreshMcpServers(true).catch(() => {}), CHECK_AGAIN_MS)
    return () => clearInterval(timer)
  }, [checking])

  const current = library.rows?.find((server) => server.id === place?.id) || null
  const reload = () => Promise.allSettled([refreshMcpServers(true), refreshRegistry(true)])
  const reloadAll = () => Promise.allSettled([reload(), refreshStudioTools(true)])
  const fail = (err, doing) => setToast({ text: studioError(err, { doing }).line, tone: 'err' })
  const go = async (next) => { if (await confirmLeave()) setPlace(next) }
  const open = (id) => go(id ? { mode: 'view', id } : null)
  const startNew = () => go({ mode: 'new', id: null })

  const saved = ({ id, name, keyMissed }) => {
    setFresh(place.mode === 'new' ? id : ''); setPlace({ mode: 'view', id })
    setToast(keyMissed ? { text: `Saved ${name}, but a key was not stored`, tone: 'err' } : `Saved ${name}`)
  }
  const equip = async (agent, attached) => {
    await api.equipAgent('mcp', current.id, agent.id, attached)
    await reloadAll()
  }
  const toggle = async (enabled) => {
    try { await api.saveMcpServer({ ...serverBody(current), enabled }) } catch (err) { fail(err, enabled ? 'turn it on' : 'turn it off') }
    await reload()
  }
  const remove = async () => {
    const holders = roster.filter((agent) => (agent.harness?.mcp || []).includes(current.id))
    const name = serverName(current)
    const ok = await askConfirm(`Delete ${name}?`, {
      hint: holders.length ? `${holders.length === 1 ? 'One agent loses' : `${holders.length} agents lose`} its tools.` : 'This cannot be undone.', confirmLabel: 'Delete', danger: true })
    if (!ok) return
    try {
      for (const agent of holders) await api.equipAgent('mcp', current.id, agent.id, false)
      await api.deleteMcpServer(current.id)
      setPlace(null); setToast(`Deleted ${name}`)
    } catch (err) { fail(err, 'delete the server') }
    await reloadAll()
  }

  let page = null
  if (place?.mode === 'new' || (place?.mode === 'edit' && current)) {
    const leave = () => go(current && { mode: 'view', id: current.id })
    page = <ServerEditor key={place.id || 'new'} server={current} taken={(library.rows || []).map((server) => server.id)} onSaved={saved} onCancel={leave} onBack={leave} />
  } else if (current) {
    page = (
      <ServerPage key={current.id} server={current} roster={roster} fresh={fresh === current.id} onEquip={equip} onToggle={toggle} onKeySaved={reload} onEdit={() => setPlace({ mode: 'edit', id: current.id })}
        onDelete={remove} onOpenAgent={onOpenAgent} onOpenAgents={onOpenAgents} onBack={() => setPlace(null)} />
    )
  }
  const list = {
    rows: library.rows?.map(rowOf) ?? null, onOpen: open, onNew: startNew,
    error: library.error && studioError(library.error, { doing: 'load the MCP servers' }), onRetry: () => refreshMcpServers(true).catch(() => {}),
  }
  return { list, page, open, notices: <>{askEl}{toast && <Toast message={toast} onClose={() => setToast(null)} />}</> }
}
