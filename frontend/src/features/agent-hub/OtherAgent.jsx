// 본인의 다른 컴퓨터에 있는 에이전트 한 편의 상세 카드(D923).
// 이 PC 의 api 는 부르지 않고 `computerApi(host.deviceId)` 만 쓴다. 답은 메모리에만 두고 디스크에 적지 않는다.
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { computerApi } from '../../api.js'
import AgentAvatar, { OtherPictures } from '../../components/AgentAvatar.jsx'
import { Row } from '../../components/AgentDetail.jsx'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame, { DETAIL_FACE, DetailPending } from '../../components/DetailFrame.jsx'
import { IconPencil } from '../../components/icons.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import StateWord from '../../components/StateWord.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button, ErrorState, Notice } from '../../components/ui/index.js'
import { effortName } from '../../lib/chatStatus.js'
import { ownLabel } from '../../lib/chatModel.js'
import { friendlyModelLabel } from '../../lib/format.js'
import { onThisAccount } from '../../lib/ownComputer.js'
import { MAX_AGENT_SKILLS } from '../../lib/skills.js'
import { studioError } from '../../lib/studioError.js'
import { activityOf } from '../../lib/useAgentActivity.js'
import { isCustomApp } from '../marketplace/AppLogo.jsx'
import { SkillChoicesDialog } from '../repository/SkillAttach.jsx'
import { HeadFields, SaveRow } from '../studio/EditorParts.jsx'
import { SkillsEquipment } from './AgentSkills.jsx'
import AgentSystemPrompt from './AgentSystemPrompt.jsx'
import { BoardRow, EquipmentGroup, EquipmentItem, EquipmentTile } from './Equipment.jsx'
import { cardState } from './HubCards.jsx'
import { useDirtyParts } from './useDirtyParts.js'
import { useAskTrouble } from './connect/askComputer.js'
import { permissionWord } from './engineAgent.js'
import {
  cachedDetail,
  cachedModels,
  forgetDeviceDetails,
  instructionsDoc,
  isOlderAgentRoute,
  modelChangeFields,
  modelOptionsFor,
  nameProblem,
  normalizeDetail,
  patchHubAgent,
  rememberDetail,
  rememberModels,
  saveOtherAgentChange,
} from './otherAgent.js'

const CLEAR_CACHE_CODES = new Set(['client_not_approved', 'remote_access_needed'])

function stateElement(agent) {
  if (!agent) return null
  if (!agent.enabled) return <StateWord>Off</StateWord>
  const activity = {
    busyAgents: new Set(agent.busy ? [agent.id] : []),
    waitingAgents: new Set(agent.waiting ? [agent.id] : []),
  }
  return cardState(agent.id, agent.status, activityOf(activity, agent.id))?.el || null
}

function saveProblem(error) {
  if (error?.unreached) return { line: error.message }
  return studioError(error, { doing: 'save the change' })
}

export default function OtherAgent({
  host,
  agentId,
  twin = false,
  visible = true,
  onBack,
  onOpenChat = null,
  onDirtyChange = null,
  onOlder = null,
  onSaved = null,
}) {
  const own = onThisAccount(host)
  const deviceId = own ? host.deviceId : null
  const [detail, setDetail] = useState(() => cachedDetail(deviceId, agentId))
  const [models, setModels] = useState(() => cachedModels(deviceId))
  const [error, setError] = useState(null)
  const [conflictNotice, setConflictNotice] = useState('')
  const [identity, setIdentity] = useState(null)
  const [identityError, setIdentityError] = useState('')
  const [modelError, setModelError] = useState('')
  const [skillsError, setSkillsError] = useState('')
  const [pickingSkill, setPickingSkill] = useState(false)
  const [busy, setBusy] = useState(false)
  const [pendingModel, setPendingModel] = useState(null)
  const [pendingEffort, setPendingEffort] = useState(null)
  const modelSelectId = useId()
  const effortSelectId = useId()
  const seq = useRef(0)
  const detailRef = useRef(detail)
  detailRef.current = detail
  const olderRef = useRef(onOlder)
  olderRef.current = onOlder
  const markDirty = useDirtyParts(onDirtyChange)

  const load = useCallback(async () => {
    if (!deviceId) return null
    const turn = ++seq.current
    const computer = computerApi(deviceId)
    try {
      const [raw, modelReply] = await Promise.all([
        computer.agentHubAgent(agentId),
        cachedModels(deviceId) ? Promise.resolve(null) : computer.cards.models().catch(() => null),
      ])
      if (turn !== seq.current) return null
      const fresh = normalizeDetail(raw)
      rememberDetail(deviceId, agentId, fresh)
      patchHubAgent(deviceId, fresh.agent)
      if (Array.isArray(modelReply?.models)) {
        rememberModels(deviceId, modelReply.models)
        setModels(modelReply.models)
      }
      setDetail(fresh)
      setError(null)
      return fresh
    } catch (err) {
      if (turn !== seq.current) return null
      if (isOlderAgentRoute(err)) {
        olderRef.current?.(agentId)
        return null
      }
      if (CLEAR_CACHE_CODES.has(err?.code)) {
        forgetDeviceDetails(deviceId)
        setDetail(null)
      }
      setError(err)
      return null
    }
  }, [deviceId, agentId])

  useEffect(() => {
    setDetail(cachedDetail(deviceId, agentId))
    setModels(cachedModels(deviceId))
    setError(null)
    setConflictNotice('')
    setIdentity(null)
    setIdentityError('')
    setModelError('')
    setSkillsError('')
    setPickingSkill(false)
    setPendingModel(null)
    setPendingEffort(null)
  }, [deviceId, agentId])

  useEffect(() => {
    if (!deviceId || !visible) return undefined
    void load()
    const again = () => { void load() }
    window.addEventListener('focus', again)
    return () => window.removeEventListener('focus', again)
  }, [deviceId, visible, load])

  const trouble = useAskTrouble(host, { error, load })

  const changeIdentity = (next) => {
    setIdentity(next)
    setIdentityError('')
    markDirty('identity', Boolean(next && (next.name !== next.from.name || next.description !== next.from.description)))
  }

  const runSave = useCallback(async (fields) => {
    const current = detailRef.current
    if (!deviceId || !current) return { ok: false, problem: { line: "Couldn't save the change" } }
    const computer = computerApi(deviceId)
    try {
      const outcome = await saveOtherAgentChange({
        agentId,
        fields,
        loaded: current,
        decide: (body) => computer.cards.decideCapability(body),
      })
      if (outcome.status === 'older') {
        olderRef.current?.(agentId)
        return { ok: false, older: true }
      }
      if (outcome.status === 'stale') {
        const line = `Changed on ${host.label}`
        setConflictNotice(line)
        await load()
        return { ok: false, stale: true, problem: { line } }
      }
      if (outcome.status === 'failed') {
        return { ok: false, problem: studioError(outcome.reason, { doing: 'save the change' }) }
      }
      setConflictNotice('')
      const fresh = await load()
      onSaved?.()
      return { ok: true, fresh }
    } catch (err) {
      return { ok: false, problem: saveProblem(err) }
    }
  }, [deviceId, agentId, host.label, load, onSaved])

  const saveIdentity = async () => {
    const problem = nameProblem(identity)
    if (!identity || problem || busy) return
    const fields = {}
    if (identity.name !== identity.from.name) fields.name = identity.name.trim()
    if (identity.description !== identity.from.description) fields.description = identity.description.trim()
    if (!Object.keys(fields).length) { changeIdentity(null); return }
    setBusy(true); setIdentityError('')
    try {
      const result = await runSave(fields)
      if (result.ok) changeIdentity(null)
      else if (result.problem) setIdentityError(result.problem)
    } finally {
      setBusy(false)
    }
  }

  const saveSkills = async (nextIds) => {
    if (busy) return
    setBusy(true); setSkillsError('')
    try {
      const result = await runSave({ skills: nextIds })
      if (!result.ok && result.problem) setSkillsError(result.problem)
    } finally {
      setBusy(false)
    }
  }

  const { entry, modelOptions, effortOptions, canPickModel } = useMemo(() => modelOptionsFor(detail, models), [detail, models])

  const pickModel = async (nextModel) => {
    if (busy || !nextModel || nextModel === detail?.model?.submodel) return
    setPendingModel(nextModel)
    setBusy(true); setModelError('')
    try {
      const fields = modelChangeFields(entry, detail?.model?.effort || '', nextModel)
      const result = await runSave(fields)
      if (!result.ok && result.problem) setModelError(result.problem)
    } finally {
      setPendingModel(null)
      setBusy(false)
    }
  }

  const pickEffort = async (nextEffort) => {
    if (busy || nextEffort === (detail?.model?.effort || '')) return
    setPendingEffort(nextEffort)
    setBusy(true); setModelError('')
    try {
      const result = await runSave({ effort: nextEffort })
      if (!result.ok && result.problem) setModelError(result.problem)
    } finally {
      setPendingEffort(null)
      setBusy(false)
    }
  }

  const promptDoc = useMemo(() => instructionsDoc(detail), [detail])
  const loadInstructions = useCallback(async () => instructionsDoc(detailRef.current) || { text: '', version: '', editable: false, limit: 8000, reason: null }, [])
  const saveInstructions = useCallback(async (text) => {
    const result = await runSave({ instructions: text })
    if (result.ok) return instructionsDoc(result.fresh || detailRef.current)
    if (result.stale) throw Object.assign(new Error(`Changed on ${host.label}`), { status: 409 })
    throw new Error(result.problem?.line || "Couldn't save the change")
  }, [runSave, host.label])

  const pictures = useMemo(() => {
    const map = new Map()
    if (detail?.agent?.id && detail.agent.picture) map.set(detail.agent.id, detail.agent.picture)
    return map
  }, [detail?.agent?.id, detail?.agent?.picture])

  if (!own) {
    return (
      <DetailPending onBack={onBack} backLabel="Back to Agent Hub" backTestId="agent-detail-back"
        errorEl={<ErrorState title="Connect through your Nabla account" page testId="other-agent-error" />} />
    )
  }
  if (!detail && error) {
    const title = error.code === 'update_needed' ? `Update Nabla on ${host.label}` : (trouble?.line || error.message)
    return (
      <DetailPending onBack={onBack} backLabel="Back to Agent Hub" backTestId="agent-detail-back"
        errorEl={<ErrorState title={title} action={trouble?.action} page testId="other-agent-error" />} />
    )
  }
  if (!detail) {
    return <DetailPending label="Loading agent" onBack={onBack} backLabel="Back to Agent Hub" backTestId="agent-detail-back" />
  }

  const { agent } = detail
  const editable = agent.editable
  const stateEl = stateElement(agent)
  const canChat = agent.inChat && agent.enabled && host.environmentId?.trim() && onOpenChat
  const modelText = agent.model ? friendlyModelLabel(entry, agent.model) : ''
  const effortText = agent.effort ? effortName(agent.effort) : ''
  const selectedModel = pendingModel ?? detail.model.submodel ?? ''
  const selectedEffort = pendingEffort ?? detail.model.effort ?? ''
  const permLabel = permissionWord(detail.permission)
  const showApps = detail.apps.length > 0
  const showSkills = detail.skills.length > 0 || (editable && detail.skill_choices.length > 0)
  const showTools = detail.tools.length > 0
  const showEquipment = showApps || showSkills || showTools
  const showModelSection = canPickModel || Boolean(modelText || effortText)
  const showInstructions = editable || Boolean(detail.instructions.text) || detail.instructions.blocked.length > 0
  const savesOn = `Saves on ${host.label}`
  const idProblem = nameProblem(identity)

  const statusLine = (
    <>
      {stateEl}
      <span className="shrink-0" data-testid="other-agent-host">On {host.label}</span>
      {twin && <span className="font-mono text-xs text-dim" data-testid="other-agent-id">{agent.id}</span>}
    </>
  )
  const actions = canChat ? (
    <Button variant="primary" onClick={() => onOpenChat(agent.id, { environmentId: host.environmentId })} title="Open this agent in Chat" data-testid="agent-detail-chat">
      Chat
    </Button>
  ) : null

  return (
    <OtherPictures.Provider value={pictures}>
      <DetailFrame testId="agent-detail" headerTestId="agent-detail-header" backTestId="agent-detail-back" onBack={onBack}
        face={<AgentAvatar agent={agent} size={DETAIL_FACE} />} outerTitle={agent.name} blurb={agent.description}
        title={editable ? (
          <Button variant="ghost" className="detail-rename" title="Edit name and description" data-testid="edit-agent-name"
            onClick={() => {
              const from = { name: agent.name, description: agent.description || '' }
              changeIdentity({ ...from, from })
            }}>
            <PrivateInline text={agent.name} /><IconPencil />
          </Button>
        ) : <PrivateInline text={agent.name} />}
        fields={editable && identity && (
          <div onKeyDown={(ev) => {
            if (ev.nativeEvent.isComposing || busy) return
            if (ev.key === 'Escape') changeIdentity(null)
            if (ev.key === 'Enter' && ev.target.tagName === 'INPUT') saveIdentity()
          }} onPaste={(ev) => {
            if (/[\r\n\u0085\u2028\u2029]/.test(ev.clipboardData.getData('text'))) {
              ev.preventDefault()
              changeIdentity({ ...identity, problem: 'Use one line' })
            }
          }}>
            <HeadFields nameLabel="Agent name" nameMax={null} name={identity.name} about={identity.description} aboutMax={300}
              aboutPlaceholder="Description" autoFocus problems={{ name: idProblem }}
              onName={(value) => changeIdentity({ ...identity, name: value, problem: '' })}
              onAbout={(description) => changeIdentity({ ...identity, description, problem: '' })} />
            <StudioError error={identityError} />
            <SaveRow inline busy={busy} disabled={Boolean(idProblem)} onCancel={() => changeIdentity(null)} onSave={saveIdentity} testId="save-agent-name">
              <span className="mr-auto text-xs text-mut" data-testid="other-agent-saves-on">{savesOn}</span>
            </SaveRow>
          </div>
        )}
        status={statusLine} actions={actions}>
        {conflictNotice && (
          <Notice tone="warn" title={conflictNotice} onClose={() => setConflictNotice('')} testId="other-agent-conflict" />
        )}
        {error && trouble && (
          <Notice tone="warn" title={trouble.line} action={trouble.action} testId="other-agent-refresh-error" />
        )}

        {showEquipment && (
          <div className="settings-group" data-testid="agent-equipment">
            {showApps && (
              <EquipmentGroup faces title="Apps" testId="agent-apps-bar">
                {detail.apps.map((app) => (
                  <EquipmentTile key={app.id} item={{ key: `app:${app.id}`, app: isCustomApp(app.id) ? null : app.id, name: app.name }} data-app={app.id} />
                ))}
              </EquipmentGroup>
            )}
            {showSkills && (
              <SkillsEquipment items={detail.skills} max={MAX_AGENT_SKILLS} busy={busy} error={skillsError}
                onAttach={editable && detail.skill_choices.length > 0 ? () => setPickingSkill(true) : null}
                onDetach={editable ? (id) => saveSkills(detail.skills.filter((s) => s.id !== id).map((s) => s.id)) : null} />
            )}
            {showTools && (
              <EquipmentGroup title="Tools" testId="agent-tools">
                {detail.tools.map((tool) => (
                  <EquipmentItem key={tool.id} item={{ key: `tool:${tool.id}`, id: tool.id, name: tool.name, icon: 'tool' }}
                    title={tool.description || tool.name} data-tool={tool.id} />
                ))}
              </EquipmentGroup>
            )}
          </div>
        )}

        {showModelSection && (
          <section className="settings-group" aria-label="Model" data-testid="agent-model-card">
            {canPickModel ? (
              <>
                <div className="settings-row">
                  <label htmlFor={modelSelectId} className="settings-row-title shrink-0">Default model</label>
                  <select id={modelSelectId} className="input w-full max-w-[260px]" value={selectedModel} disabled={busy}
                    onChange={(ev) => pickModel(ev.target.value)} data-testid="agent-default-model">
                    {!detail.model.submodel && <option value="">{modelText || ownLabel(entry)}</option>}
                    {modelOptions.map((sub) => <option key={sub} value={sub}>{friendlyModelLabel(entry, sub)}</option>)}
                  </select>
                </div>
                {(effortOptions.length > 0 || detail.model.effort) && (
                  <div className="settings-row">
                    <label htmlFor={effortSelectId} className="settings-row-title shrink-0">Effort</label>
                    <select id={effortSelectId} className="input w-full max-w-[260px]" value={selectedEffort} disabled={busy}
                      onChange={(ev) => pickEffort(ev.target.value)} data-testid="agent-default-effort">
                      <option value="">{effortText || ownLabel(entry)}</option>
                      {effortOptions.map((level) => <option key={level} value={level}>{effortName(level)}</option>)}
                    </select>
                  </div>
                )}
                <StudioError error={modelError} className="px-4 py-3" />
              </>
            ) : (
              <>
                <Row k="Model" v={modelText} testId="agent-model-value" />
                <Row k="Effort" v={effortText} testId="agent-effort-value" />
              </>
            )}
          </section>
        )}

        {showInstructions && (
          <div className="settings-group" data-testid="agent-system-prompt">
            {detail.instructions.blocked.length > 0 ? (
              <BoardRow title="Instructions" text>
                <div className="py-1.5 flex flex-col gap-1.5" data-testid="agent-instructions-blocked">
                  {detail.instructions.blocked.map((reason, idx) => (
                    <Notice key={idx} tone="warn" surface="plain" title={reason} />
                  ))}
                </div>
              </BoardRow>
            ) : (
              <AgentSystemPrompt key={`${deviceId}:${agentId}`} agentId={agentId} agentName={agent.name} specialized
                load={loadInstructions} save={saveInstructions} syncDoc={promptDoc} saveNote={savesOn} showReload={false}
                onDirty={(dirty) => markDirty('prompt', dirty)} />
            )}
          </div>
        )}

        {permLabel && (
          <section className="settings-group" aria-label="Permissions" data-testid="agent-permission-card">
            <Row k={detail.permission === 'unenforced' ? 'Permission' : 'Highest permission'} v={permLabel} testId="agent-permission" />
          </section>
        )}

        {detail.teams.length > 0 && (
          <CollapsibleGroup title="Teams" count={detail.teams.length} defaultOpen testId="agent-teams">
            {detail.teams.map((team) => (
              <div key={team.id} className="settings-row" data-testid="agent-team-row">
                <span className="settings-row-title">{team.name}</span>
              </div>
            ))}
          </CollapsibleGroup>
        )}

        {detail.routines.length > 0 && (
          <CollapsibleGroup title="Routines" count={detail.routines.length} defaultOpen testId="agent-routines">
            {detail.routines.map((routine) => (
              <div key={routine.id} className="settings-row" data-testid="agent-routine-row">
                <span className="settings-row-title">{routine.name}</span>
                <span className="text-xs text-mut">{routine.enabled ? 'On' : 'Off'}</span>
              </div>
            ))}
          </CollapsibleGroup>
        )}
      </DetailFrame>

      {pickingSkill && editable && (
        <SkillChoicesDialog choices={detail.skill_choices} attached={detail.skills.map((s) => s.id)} max={MAX_AGENT_SKILLS}
          title={`Attach a skill to ${agent.name}`}
          footer={<div className="px-5 py-2.5 text-xs text-mut border-t border-line">{savesOn}</div>}
          onClose={() => setPickingSkill(false)}
          onPick={(id) => {
            setPickingSkill(false)
            const cur = detail.skills.map((s) => s.id)
            if (!cur.includes(id)) saveSkills([...cur, id])
          }} />
      )}
    </OtherPictures.Provider>
  )
}
