// Studio › Agents(D769) - 특화 에이전트의 도서관. Studio 의 폼이 지은 편은 바로 고칠 수 있는 폼으로 서고, 나머지(대화 · New agent 창이 지은 편)는 Agent Hub 의 상세가 그대로 선다.
// 새 에이전트는 하네스를 먼저 고른다. DeepSeek 은 폼 대신 New agent 창이 짓는다(HarnessPicker.jsx 의 NewDeepSeekAgent, D880). 폼은 features/studio/HarnessAgentForm.jsx 와 옛 DeepSeek 편의
// DshAgentForm.jsx 이고 문은 backend/studio_harness_builders.py 다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { DetailPending } from '../DetailFrame.jsx'
import AgentAvatar from '../AgentAvatar.jsx'
import Toast from '../Toast.jsx'
import MoreButton from '../layout/MoreButton.jsx'
import { useSplitBack } from '../layout/SplitView.jsx'
import { useAsk } from '../AskBox.jsx'
import { IconTrash, IconUsers } from '../icons.jsx'
import AgentHubDetail from '../../features/agent-hub/AgentHubDetail.jsx'
import DshAgentForm from '../../features/studio/DshAgentForm.jsx'
import HarnessAgentForm from '../../features/studio/HarnessAgentForm.jsx'
import HarnessPicker, { HarnessInstall, HarnessSetup, NewDeepSeekAgent } from '../../features/studio/HarnessPicker.jsx'
import LibraryView, { useLibraryPick } from '../../features/studio/LibraryView.jsx'
import { isSpecialized } from '../../lib/agentCard.js'
import { isStudioForm } from '../../lib/agentDetail.js'
import { agentRuns, cardName, runsLine } from '../../lib/agentRuns.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { refreshRegistry } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'

const CATALOG_KEY = 'studio:harness-catalog'
const specKey = (id) => (id ? `studio:harness-agent:${id}` : '')

/** 하네스 · 지식 파일 · 붙일 수 있는 서버. 기억한 답을 바로 내고 보기를 열 때마다 뒤에서 다시 읽는다(D927) */
function useCatalog(active) {
  const [read, setRead] = useState(() => ({ catalog: lastSeen.has(CATALOG_KEY) ? lastSeen.peek(CATALOG_KEY) : null, error: null }))
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setRead({ catalog: null, error: null })
  }), [])
  const load = (force = false) => lastSeen.read(CATALOG_KEY, () => api.studioHarnessCatalog(), { scopes: ['local'], force })
    .then((catalog) => setRead({ catalog, error: null }), (err) => setRead((now) => ({ ...now, error: studioError(err, { doing: 'load the options' }) })))
  useEffect(() => { if (active) void load(false) }, [active])
  return { ...read, load: () => load(true) }
}

/** 폼이 고칠 편 - 기억한 답을 먼저 내고 목록의 판이 바뀌면 뒤에서 다시 읽는다(D927) */
function useSpec(agent) {
  const id = agent && isStudioForm(agent) ? agent.id : null
  const key = specKey(id)
  const [read, setRead] = useState(() => (key && lastSeen.has(key) ? { id, spec: lastSeen.peek(key) } : null))
  const [again, setAgain] = useState(0)
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setRead(null)
  }), [])
  useEffect(() => {
    if (!id) return undefined
    let stale = false
    const k = specKey(id)
    if (lastSeen.has(k)) setRead((cur) => (cur?.id === id ? cur : { id, spec: lastSeen.peek(k) }))
    lastSeen.read(k, () => api.studioHarnessAgent(id), { scopes: ['local'], force: again > 0 })
      .then((spec) => { if (!stale) setRead({ id, spec }) }, (err) => { if (!stale) setRead({ id, error: studioError(err, { doing: 'open the agent' }) }) })
    return () => { stale = true }
  }, [id, agent?.base_version, again])
  const current = read?.id === id ? read : (key && lastSeen.has(key) ? { id, spec: lastSeen.peek(key) } : null)
  return [current, () => { setRead(null); setAgain((n) => n + 1) }]
}

/** Agent Hub 의 상세 - 그 안의 편집기들이 알리는 미저장 표시를 이 보기의 범위에 적는다 */
function HubDetail({ agent, ...props }) {
  const [dirty, setDirty] = useState(false)
  useDirtyGuard({ label: `Studio · ${cardName(agent)}`, dirty })
  return <AgentHubDetail agent={agent} onDirtyChange={setDirty} {...props} />
}

export default function StudioAgentsView({ active, registry, registryError, request, onRequestConsumed, confirmLeave, onOpenStudio, onOpenAgent }) {
  const { catalog, error: catalogError, load } = useCatalog(active)
  const agents = registry ? registry.roster.filter(isSpecialized) : null
  const [mode, setMode] = useState({ kind: 'view' })          // view · new(+ harness · carry)
  const [round, setRound] = useState(0)                       // 버린 폼을 새로 올리는 번호
  const [toast, setToast] = useState(null)
  const { askConfirm, askEl } = useAsk()
  const leave = async () => { if (!(await confirmLeave())) return false; setMode({ kind: 'view' }); setRound((n) => n + 1); return true }
  const { current, choose, pick, pane, setPane } = useLibraryPick({ storeKey: 'nabla.studio.agent', rows: agents, request: request?.kind === 'new' ? null : request, onRequestConsumed, leave })
  const [read, retry] = useSpec(current)
  const back = useSplitBack(setPane)
  const startNew = async (harness = null, carry = null) => { if (await leave()) { setMode({ kind: 'new', harness, carry }); setPane('detail') } }
  const startRef = useRef(startNew)
  startRef.current = startNew
  useEffect(() => {
    if (request?.kind !== 'new') return
    startRef.current(request.harness)
    onRequestConsumed(request)
  }, [request])  // eslint-disable-line react-hooks/exhaustive-deps
  const cancelNew = async () => { if (await leave()) setPane('list') }
  const created = (doc, faceProblem) => {
    setMode({ kind: 'view' }); pick(doc.id)
    setToast(faceProblem ? { text: faceProblem, tone: 'err' } : doc.connect_warning ? { text: "Couldn't add it to Personal agents", tone: 'err' } : `Created ${doc.name}`)
  }
  /** New agent 창이 지었다 - 목록에 선 뒤 그 상세로 간다 */
  const built = async (id, faceProblem) => {
    await refreshRegistry(true).catch(() => {})
    load()
    setMode({ kind: 'view' }); pick(id)
    setToast(faceProblem ? { text: faceProblem, tone: 'err' } : 'Agent created')
  }
  const remove = async (agent) => {
    const name = cardName(agent)
    const hint = read?.spec?.harness === 'hermes' ? 'Its Hermes profile stays on this computer.' : 'This cannot be undone.'
    if (!(await askConfirm(`Delete ${name}?`, { hint, confirmLabel: 'Delete', danger: true }))) return
    try {
      await api.deleteStudioHarnessAgent(agent.id)
      setPane('list'); setRound((n) => n + 1); setToast(`Deleted ${name}`)
    } catch (err) { setToast({ text: studioError(err, { doing: 'delete the agent' }).line, tone: 'err' }) }
    await refreshRegistry(true).catch(() => {})
  }

  const harnessOf = (id) => catalog.harnesses.find((harness) => harness.id === id)
  const shared = { catalog, taken: registry?.roster.map((agent) => agent.id) || [], onOpenStudio, onBack: back }
  const form = (harness, props) => <HarnessAgentForm harness={harness} {...shared} {...props} />

  const newAgent = () => {
    const harness = mode.harness ? harnessOf(mode.harness) : null
    const change = (carry = mode.carry) => setMode({ kind: 'new', harness: null, carry })
    const picker = (carry) => <HarnessPicker harnesses={catalog.harnesses} carry={carry} onPick={(id) => setMode({ kind: 'new', harness: id, carry: mode.carry })} onBack={back && cancelNew} />
    if (!harness) return picker(mode.carry)
    if (harness.id === 'dsh') {
      const again = (carry) => { change(carry); load() }                     // 그사이 깔렸을 수 있다
      return <NewDeepSeekAgent registry={registry} carry={mode.carry} onBack={() => again(mode.carry)} onClose={() => again(null)} onCreated={built}>{picker(null)}</NewDeepSeekAgent>
    }
    if (!harness.installed) return <HarnessInstall harness={harness} carry={mode.carry} onDone={load} onClose={() => change()} onBack={back && cancelNew} />
    return form(harness, { key: `new:${harness.id}:${round}`, carry: mode.carry, onChangeHarness: change, onSaved: created, onCancel: cancelNew, onBack: back && cancelNew })
  }
  const saved = (agent) => {
    if (!isStudioForm(agent)) {
      return (
        <HubDetail key={`${agent.id}:${round}`} agent={agent} active={active} models={registry.models} onBack={back} onChanged={() => refreshRegistry(true).catch(() => {})} onOpenStudio={onOpenStudio}
          onOpenSkills={() => onOpenStudio('skills')} onOpenAgent={onOpenAgent} onRemoved={() => { setPane('list'); setRound((n) => n + 1) }} />
      )
    }
    if (!read?.spec) return <DetailPending label="Loading agent" error={read?.error} onRetry={retry} onBack={back} />
    const harness = harnessOf(read.spec.harness)
    const props = {
      key: `${agent.id}:${round}`, agent: read.spec, blocked: !harness.installed, onSaved: (doc) => setToast(`Saved ${doc.name}`),
      notice: harness.installed ? null : <HarnessSetup harness={harness} onDone={load} onClose={load} />,
      actions: (
        <MoreButton label="More actions for this agent" testId="studio-agent-more" items={[
          { id: 'hub', label: 'Open in Agent Hub', icon: IconUsers, onSelect: () => onOpenAgent(agent.id) },
          { type: 'sep' },
          { id: 'delete', label: 'Delete agent', icon: IconTrash, danger: true, onSelect: () => remove(agent) },
        ]} />
      ),
    }
    if (harness.id !== 'dsh') return form(harness, props)
    const { name, description, instructions, knowledge } = read.spec
    return <DshAgentForm harness={harness} files={catalog.knowledge} {...shared} {...props} onRemake={() => startNew('dsh', { name, description, instructions, knowledge })} />
  }
  const needsCatalog = mode.kind === 'new' || !current || isStudioForm(current)
  const pending = needsCatalog && !catalog && <DetailPending label="Loading options" error={catalogError} onRetry={load} onBack={back} />
  const page = pending || (mode.kind === 'new' || !current ? newAgent() : saved(current))
  const rows = agents?.map((agent) => {
    const { harness, model } = agentRuns(agent, registry.models)
    const name = cardName(agent)
    return { id: agent.id, name, meta: runsLine(agent, { harness, model }), face: <AgentAvatar agent={agent} size={28} />, text: `${agent.id} ${name} ${harness} ${model}`.toLowerCase() }
  })
  return (
    <>
      <LibraryView title="Agents" make="New agent" onNew={() => startNew()} rows={rows ?? null} loadingLabel="Loading agents" testId="studio-agents"
        error={registryError && studioError(registryError, { doing: 'load the agents' })} onRetry={() => refreshRegistry(true).catch(() => {})}
        current={mode.kind === 'new' ? null : current?.id} onChoose={(id) => (mode.kind === 'view' && id === current.id ? setPane('detail') : choose(id))} pane={pane} empty={page}>
        {page}
      </LibraryView>
      {askEl}
      {toast && <Toast message={toast} onClose={() => setToast(null)} />}
    </>
  )
}
