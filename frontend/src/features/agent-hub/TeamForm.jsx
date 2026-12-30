import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { statusWord } from '../../lib/agentCard.js'
import { useFeature } from '../../lib/features.js'
import { studioError } from '../../lib/studioError.js'
import { agentDisplayName } from '../../lib/nodeFamily.js'
import { canConduct, conductorOf, DYNAMIC, isPool, isSwarm, leadLabel, minMembers, poolMembers, specialistsOf, SWARM, swarmSettings } from '../../lib/orchestration.js'
import { refreshTeams, useRegistry } from '../../lib/liveData.js'
import { modelForAgent, poolTeam, teamSlug, uniqueTeamId } from '../../lib/teamDoc.js'
import { useAgentStatuses } from '../../lib/useAgentStatus.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import AgentAvatar, { HarnessMark } from '../../components/AgentAvatar.jsx'
import { useAsk } from '../../components/AskBox.jsx'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import SearchField from '../../components/SearchField.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import { Details } from '../../components/inspector/fields.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import SwarmSettings from '../../components/swarm/SwarmSettings.jsx'

const NONE = []
// 고른 방식을 말하는 한 줄 — Team settings 의 `How it runs` 와 같은 이름이다. 스웜을 돌리는 엔진이 없는 판에서는 이미 스웜인 팀에만 고르는 자리가 선다(D807)
const MODES = [
  { value: DYNAMIC, label: 'Dynamic', line: 'The lead calls on the others as the work needs them' },
  { value: SWARM, label: 'Swarm', line: 'Splits a big job into pieces and runs them at once' },
]
const leadKey = (node) => node.id || `new:${node.agent_ref}`

export default function TeamForm({ doc = null, initialGoal = '', registry: suppliedRegistry, focusAgents = false, onSaved, onClose, onEditStudio }) {
  // 폼이 열린 시점의 문서에 저장 대상을 고정한다 — 열려 있는 동안 다른 팀 응답이 도착해도 다른 ID 로 덮어쓰지 않게
  const [target] = useState(() => doc)
  const { registry: currentRegistry, error: registryError, refresh } = useRegistry(!suppliedRegistry)
  const registry = suppliedRegistry || currentRegistry
  const roster = registry?.roster || NONE
  const agents = roster.filter((agent) => agent.id !== 'del' && !agent.platform_agent)
  const agentsById = new Map(agents.map((agent) => [agent.id, agent]))
  const existing = poolMembers(target).filter((node) => node.agent_ref)
  const workflow = Boolean(target && !isPool(target))
  const unread = !workflow && !registry && registryError && studioError(registryError, { doing: 'load the agents' })
  const title = target ? 'Edit team' : 'New team'
  const [initial] = useState(() => ({
    name: target?.meta.name || '',
    goal: target?.meta.description || '',
    agentIds: [...new Set(existing.map((node) => node.agent_ref))],
    lead: target && !workflow ? conductorOf(target, roster) : '',
    mode: isSwarm(target) ? SWARM : DYNAMIC,
    swarm: swarmSettings(target),
  }))
  const [name, setName] = useState(initial.name)
  const [goal, setGoal] = useState(target ? initial.goal : initialGoal)
  const [checked, setChecked] = useState(initial.agentIds)
  const [preferredLead, setPreferredLead] = useState(initial.lead)
  const [mode, setMode] = useState(initial.mode)
  const swarmOn = useFeature('swarm')
  const [swarm, setSwarm] = useState(initial.swarm)
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const saving = useRef(false)
  const agentSearch = useRef(null)
  const { askConfirm, askEl } = useAsk()
  const { statuses } = useAgentStatuses(agents.map((agent) => agent.id), !workflow)
  useEffect(() => { if (focusAgents) agentSearch.current?.focus() }, [focusAgents])

  const members = checked.flatMap((id) => {
    const saved = existing.filter((node) => node.agent_ref === id)
    return saved.length ? saved : [{ agent_ref: id }]
  })
  const eligible = members.filter((node) => agentsById.has(node.agent_ref) && canConduct(node, roster))
  const lead = eligible.find((node) => leadKey(node) === preferredLead) || eligible[0]
  const dirty = name !== initial.name || goal !== initial.goal || checked.length !== initial.agentIds.length
    || checked.some((id) => !initial.agentIds.includes(id)) || preferredLead !== initial.lead || mode !== initial.mode || swarm !== initial.swarm
  const tooFew = !workflow && checked.length < minMembers(mode)
  const minimum = mode === SWARM ? 'Choose at least one agent' : 'Choose at least two agents'
  const why = !name.trim() ? 'Enter a name' : name.trim().length > 80 ? 'Use 80 characters or fewer'
    : tooFew ? minimum
      : !workflow && !lead ? `Choose an agent that can ${mode === SWARM ? 'coordinate' : 'lead'}` : ''
  // 전문 일꾼 — 스웜에 이미 선 멤버는 팀에 적힌 대로, 새 멤버는 분야를 정해 지은 에이전트다(저장할 때의 규칙은 teamDoc.poolTeam)
  const special = new Set(specialistsOf(target))
  const isSpecialist = (agent) => {
    const saved = isSwarm(target) ? existing.filter((node) => node.agent_ref === agent.id) : NONE
    return saved.length ? saved.some((node) => special.has(node.id)) : agent.agent_class === 'custom'
  }
  const settingsSet = Object.values(swarm).filter((value) => value !== undefined).length
  const offered = workflow
    ? initial.agentIds.map((id) => ({ ...agentsById.get(id), id }))
    : [...agents, ...initial.agentIds.filter((id) => !roster.some((agent) => agent.id === id)).map((id) => ({ id }))]
  const shown = offered.filter((agent) => agentDisplayName(agent, agent.id).toLowerCase().includes(search.trim().toLowerCase()))

  const toggle = (id, selected) => {
    setChecked(selected ? [...checked, id] : checked.filter((value) => value !== id))
    if (!selected && lead?.agent_ref === id) setPreferredLead('')
  }

  const save = async () => {
    if (why || saving.current) return false
    saving.current = true
    setBusy(true)
    setProblem(null)
    let saved
    try {
      const next = poolTeam({ name: name.trim(), goal: goal.trim(), members, lead, existing: target, mode, swarm, roster })
      if (!target) {
        const list = await api.structures()
        next.meta.id = uniqueTeamId(teamSlug(next.meta.name), new Set(list.map((item) => item.meta.id)))
      }
      saved = await api.saveStructure(next)
      await refreshTeams(true).catch(() => {})
    } catch (error) {
      setProblem(studioError(error, { doing: target ? 'save the team' : 'create the team' }))
      return false
    } finally {
      saving.current = false
      setBusy(false)
    }
    onSaved?.(saved)
    onClose?.()
    return true
  }
  const mayClose = () => !dirty || askConfirm('Discard unsaved changes?', { danger: true, confirmLabel: 'Discard' })
  const close = async () => { if (!saving.current && await mayClose()) onClose() }
  useDirtyGuard({ label: `Agent Hub · ${title}`, dirty, save: why ? undefined : save, discard: onClose })

  return <>
    <Modal label={title} onClose={close} size="md" padded className="max-h-[90vh] overflow-auto" boxTestId="team-form">
      <ModalHeader title={title} onClose={busy ? undefined : close} />
      <form onSubmit={(event) => { event.preventDefault(); save() }}>
        <fieldset disabled={busy} className="space-y-3">
          <label className="block text-sm text-ink">Name
            <input className="input mt-1 block w-full" value={name} maxLength={80} required onChange={(event) => setName(event.target.value)} />
          </label>
          <label className="block text-sm text-ink">Goal <span className="text-dim">(optional)</span>
            <textarea className="input mt-1 block w-full resize-y" rows={3} value={goal} onChange={(event) => setGoal(event.target.value)} />
          </label>
          {!workflow && (swarmOn || initial.mode === SWARM) && <div>
            <span className="block text-sm text-ink">How it runs</span>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
              <SegTabs size="sm" label="How it runs" testId="team-mode" value={mode} onChange={setMode} options={MODES} />
              <span className="text-xs text-dim">{MODES.find((option) => option.value === mode).line}</span>
            </div>
          </div>}
          <div role="group" aria-label="Agents">
            {/* 흐름을 따르는 팀은 여기서 멤버를 고르지 않는다 - 찾기 칸 자리에 Edit in Studio 가 서고 그 까닭은 툴팁이다 */}
            <div className="flex items-center justify-between gap-2 mb-2">
              <span className="text-sm font-medium text-ink">Agents</span>
              {workflow ? (
                <button type="button" className="btn-secondary btn-sm" title="This team follows a custom workflow" onClick={async () => {
                  if (await mayClose()) { onClose(); onEditStudio?.(doc.meta.id) }
                }}>Edit in Studio</button>
              ) : (
                <SearchField inputRef={agentSearch} className="w-44" label="Search agents" value={search} onChange={setSearch} />
              )}
            </div>
            <div className="settings-group max-h-[280px] overflow-auto">
              {shown.map((agent) => {
                const label = agentDisplayName(agent, agent.id)
                const model = modelForAgent(agent, registry?.models)
                // 상태 낱말은 손볼 것이 있을 때만 선다 - 준비된(Ready) 줄은 낱말이 없다
                const state = agentsById.has(agent.id) ? statusWord(statuses[agent.id]) : { word: 'Not registered', tone: 'warn' }
                return <label key={agent.id} className="settings-row">
                  <input type="checkbox" aria-label={label} checked={checked.includes(agent.id)} disabled={workflow}
                    onChange={(event) => toggle(agent.id, event.target.checked)} />
                  <AgentAvatar agent={agent} size={20} />
                  <span className="settings-row-text">
                    <span className="settings-row-title flex items-center gap-1.5"><span className="truncate">{label}</span><HarnessMark agent={agent} />{mode === SWARM && !workflow && isSpecialist(agent) && <span className="text-2xs font-normal text-mut">Specialist</span>}</span>
                    {model && <span className="settings-row-desc">{model}</span>}
                  </span>
                  {!workflow && state.tone !== 'ok' && <span className="text-xs text-dim">{state.word}</span>}
                </label>
              })}
              <StudioError error={unread} onRetry={() => refresh().catch(() => {})} className="px-4 py-3" />
              {!shown.length && !workflow && !unread && <p className="settings-row text-sm text-dim">{registry ? 'No matching agents' : 'Loading agents…'}</p>}
            </div>
          </div>
          {tooFew && checked.length > 0 && <p className="text-sm text-dim" role="status">{minimum}</p>}
          {!workflow && !tooFew && !eligible.length
            && <p className="text-sm text-dim">Add an agent that runs in the background to {mode === SWARM ? 'coordinate' : 'lead'}</p>}
          {!workflow && checked.length >= 2 && eligible.length > 0 && <label className="block text-sm text-ink">{leadLabel(mode)}
            <select className="input mt-1 block w-full" value={leadKey(lead)} onChange={(event) => setPreferredLead(event.target.value)}>
              {eligible.map((node) => <option key={leadKey(node)} value={leadKey(node)}>
                {agentDisplayName(agentsById.get(node.agent_ref), node.agent_ref)}{node.role?.title ? ` · ${node.role.title}` : ''}
              </option>)}
            </select>
          </label>}
          {!workflow && mode === SWARM && <Details title="Settings" count={settingsSet} testId="team-swarm-settings">
            <SwarmSettings value={swarm} onChange={(key, value) => setSwarm((now) => ({ ...now, [key]: value }))} />
          </Details>}
        </fieldset>
        <StudioError error={problem} />
        <ModalActions>
          <button type="button" className="btn-secondary" onClick={close} disabled={busy}>Cancel</button>
          <button type="submit" className="btn-primary btn-lg" disabled={busy || Boolean(why)} aria-busy={busy}
            title={why || undefined}>{busy ? 'Saving…' : doc ? 'Save' : 'Create team'}</button>
        </ModalActions>
      </form>
    </Modal>
    {askEl}
  </>
}
