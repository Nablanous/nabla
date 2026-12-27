// Agent Hub › New agent(D648 → D699 - 명세 3.5) - Chat 에서 쓸 커스텀 에이전트 하나를 만드는 창. 엔진이 구성된 판에서만 연다(사이드바의 `+` · Agents 묶음의 `+` ·
// ⌘K 의 New agent). 옛 New specialized agent 창(SpecializedAgentForm)을 갈음한다 - 본문 짓기(engineAgent.js 의 `specializedBody`)는 그대로다.
// 칸: Provider(이 PC 의 Claude Code · Codex · Antigravity 기본 에이전트 - 준비되지 않은 것은 꺼진 채 서고 Providers 로 가는 줄이 있다, D699 3. `Local models` 는 이 PC 의
// 모델 서버와 Labs 의 모델이다, D768 - 그 모델이 하나라도 있을 때만 선다) · Model(그 기반의 카탈로그 서브모델이나 이 PC 의 모델 - 모델 이름을 박지 않는다) · Name(80자, 첫 포커스) · Instructions(고를 수 있다 - 비면 서버가 soul 을 쓰지 않는다, D699 2) · Skills(셋까지) · 접힌 More options
// (Description 300자 · Highest permission · 위임 스위치). Create 는 막는 까닭이 없을 때만 켜지고 꺼진 단추의 툴팁이 그 까닭이다.
// 저장하지 않은 칸이 있으면 닫기(Cancel · Esc · 바깥 누르기 · Providers 로 가기) 전에 묻는다(D492 - 반쯤 채운 에이전트를 대신 만들지 않는다).
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import Modal, { ModalActions, ModalHeader } from '../../components/Modal.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import Switch from '../../components/Switch.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import { useAsk } from '../../components/AskBox.jsx'
import { IconChevronDown, IconPlug, IconPlus, IconServer } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import AppLogo from '../marketplace/AppLogo.jsx'
import AttachedRow from '../repository/AttachedRow.jsx'
import { AttachedSkills, SkillPickerDialog } from '../repository/SkillAttach.jsx'
import { resolver } from '../../lib/agentLogos.js'
import { allowedEfforts } from '../../lib/chatModel.js'
import { effortName } from '../../lib/chatStatus.js'
import { humanizeId, submodelLabel } from '../../lib/format.js'
import { studioError } from '../../lib/studioError.js'
import { MAX_AGENT_SKILLS } from '../../lib/skills.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { outerLabel } from '../../lib/privateText.js'
import { refreshEngineAgents, useEngineAgents } from '../engine-chat/engineStatus.js'
import LocalModelSelect from './connect/LocalModelSelect.jsx'
import { canBeAgent, modelOrigin, wordsOf } from './connect/localModels.js'
import { useLocalModels } from './connect/useLocalModels.js'
import AgentPicturePicker, { saveAgentPicture, useNewFace } from './AgentPicturePicker.jsx'
import EquipPickerDialog from './EquipPickerDialog.jsx'
import { DESCRIPTION_LIMIT, NAME_LIMIT, SOUL_LIMIT, baseAgentChoices, baseLabel, ceilingsOn, createdId, firstCeiling, formDirty, formProblem,
  modelChoicesFor, readyBase, specializedBody, stateWord } from './engineAgent.js'

const FIELD = 'block text-xs font-medium text-mut mb-1'
const LOCAL_MODELS = 'Local models'
const WORD_LIMITS = { name: NAME_LIMIT, description: DESCRIPTION_LIMIT, instructions: SOUL_LIMIT }

function ProviderMenu({ bases, blocked, picked, pickedWord, statuses, onLocal, onPick, onPickLocal, onConnect, disabled }) {
  const menu = useContextMenu()
  const face = (b) => function BaseFace() { return <AgentAvatar agent={b} size={16} /> }
  const items = [
    ...bases.map((b) => ({ id: `base-${b.id}`, testId: `specialized-base-${b.id}`, icon: face(b),
      label: baseLabel(b, stateWord(statuses[b.id])), onSelect: () => onPick(b.id) })),
    ...(onPickLocal ? [{ id: 'base-local', testId: 'specialized-base-local', icon: IconServer, label: LOCAL_MODELS, onSelect: onPickLocal }] : []),
    ...blocked.map((b) => ({ id: `base-${b.id}`, testId: `specialized-base-${b.id}`, icon: face(b), disabled: true, title: 'Sign in under Providers first',
      label: baseLabel(b, stateWord(statuses[b.id])) })),
    ...(blocked.length ? [{ type: 'sep' }, { id: 'connect', label: 'Sign in…', testId: 'specialized-sign-in', onSelect: onConnect }] : []),
  ]
  return (
    <>
      <button type="button" className="input w-full flex items-center gap-2 text-left" disabled={disabled} data-testid="specialized-base"
        {...menu.buttonProps(items, 'provider')}>
        {onLocal ? <IconServer size={16} className="shrink-0 text-mut" /> : picked ? <AgentAvatar agent={picked} size={16} /> : null}
        <span className="min-w-0 flex-1 truncate">{onLocal ? LOCAL_MODELS : picked ? baseLabel(picked, pickedWord) : 'Choose a provider'}</span>
        <IconChevronDown size={14} className="shrink-0 text-mut" />
      </button>
      {menu.element}
    </>
  )
}

/** `roster` · `models` · `statuses` - Agents 가 쥔 것 · `initialBaseAgent` - 미리 고른 기반 id · `initialLocalModel` - 미리 고른 이 PC 의 모델(이름표) · `onClose()` · `onCreated(id, pictureProblem)` · `onConnectProviders()` */
export default function NewAgentDialog({ roster = [], models = [], statuses = {}, initialBaseAgent = null, initialLocalModel = null, onClose, onCreated, onConnectProviders = null }) {
  const engine = useEngineAgents(true)
  const local = useLocalModels()
  const localModels = local.models.filter(canBeAgent)
  const [localRef, setLocalRef] = useState(initialLocalModel)      // 고른 이 PC 의 모델(이름표) - null 이면 고르지 않았다
  const candidates = baseAgentChoices(roster, engine.agents, {})
  const bases = candidates.filter((b) => readyBase(statuses[b.id]))
  const blocked = candidates.filter((b) => !readyBase(statuses[b.id]))
  // 엔진 목록(커스텀 에이전트)을 처음 읽는 동안은 기반을 고르지 않는다 - 그 목록이 와야 커스텀 에이전트가 후보에서 빠진다. 고를 기반이 없으면 이 PC 의 모델도 기다린다
  const waiting = localRef === null && (((engine.phase === 'idle' || engine.phase === 'loading') && engine.agents.length === 0)
    || (!bases.length && local.data === null && local.loading))
  const [typed, setTyped] = useState({})            // 사람이 적은 name · description · instructions - 손대지 않은 칸은 고른 모델의 글(`wordsOf`)이 보인다
  const [picked, setPicked] = useState(null)        // 고른 공급자의 줄 - 손댄 폼에서는 그 공급자가 로그아웃하거나 목록에서 사라져도 그대로 보인다
  const [model, setModel] = useState('')
  const [effort, setEffort] = useState('')
  const [skills, setSkills] = useState([])
  const [mcp, setMcp] = useState([])
  const [mcpChoices, setMcpChoices] = useState([])
  const [ceiling, setCeiling] = useState(null)      // 사람이 고른 상한 - 고르기 전이거나 지금 기반에 없는 칸이면 그 기반의 첫 상한이다
  const [delegatable, setDelegatable] = useState(false)
  const [picking, setPicking] = useState(null)      // 열린 고르기 창 - skill · app
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const { askConfirm, askEl } = useAsk()

  useEffect(() => {
    let stale = false
    api.mcpServers()
      .then((rows) => {
        if (stale || !Array.isArray(rows)) return
        const localStdio = rows.filter((s) =>
          s && typeof s.id === 'string' && s.enabled !== false
          && (s.transport || 'stdio') === 'stdio' && !(Array.isArray(s.secret_env) && s.secret_env.length)
        )
        setMcpChoices(localStdio.map(({ id, name, notes }) => {
          const title = outerLabel(name || humanizeId(id), id)
          return { key: `mcp:${id}`, kind: 'mcp', id, name: title, description: outerLabel(notes || '', ''), block: null, text: `${id} ${title}`.toLowerCase() }
        }))
      })
      .catch(() => {})
    return () => { stale = true }
  }, [])

  const base = picked ? candidates.find((b) => b.id === picked.id) || picked : bases.find((b) => b.id === initialBaseAgent) || bases[0] || null
  const usable = bases.some((b) => b.id === base?.id)
  // 이 PC 의 모델로 만드는가 - 그렇게 골랐거나, 고를 공급자는 없고 모델은 있다
  const onLocal = localRef !== null || (!waiting && !picked && !bases.length && localModels.length > 0)
  const localModel = localRef === null ? localModels[0] : localModels.find((m) => m.ref === localRef)
  const { entry, choices } = modelChoicesFor(models, base)
  const selectedModel = choices.includes(model) ? model : ''
  const effortLevels = onLocal ? localModel?.efforts || [] : allowedEfforts(entry, selectedModel || null, 'inherit')
  const selectedEffort = effortLevels.includes(effort) ? effort : ''
  const { name, description, instructions: soul } = { ...wordsOf(onLocal ? localModel : null, WORD_LIMITS), ...typed }
  const { face, chosen, pick: pickFace } = useNewFace({ name, description })
  const harness = onLocal ? null : base?.harness_id
  const ceilings = ceilingsOn(harness)
  const highest = ceilings.some(({ value }) => value === ceiling) ? ceiling : firstCeiling(harness)
  const fields = { name, description, effort: selectedEffort, soul, skills, ceiling: highest, delegatable, picture: chosen, face,
    ...(onLocal ? { localModel: localModel?.ref || '' } : { baseAgent: base?.id || '', model: selectedModel, mcp }) }
  const dirty = formDirty({ ...fields, name: typed.name, description: typed.description, soul: typed.instructions, model, effort,
    ceiling: highest === firstCeiling(harness) ? null : highest })
  const problem = waiting ? 'Loading agents' : !onLocal && !bases.length ? 'Connect a provider first' : formProblem(fields, bases, MAX_AGENT_SKILLS)
  const type = (key) => (e) => setTyped((cur) => ({ ...cur, [key]: e.target.value }))
  useDirtyGuard({ label: 'Agent Hub · New agent', dirty })
  // 손댄 폼의 고른 자리는 목록이 바뀌어도 그대로다
  useEffect(() => {
    if (!dirty || waiting || picked || localRef !== null) return
    if (onLocal) setLocalRef(localModel.ref)
    else setPicked(base)
  }, [dirty, waiting, picked, base, localRef, onLocal, localModel])

  const leave = async (then) => {
    if (busy) return
    if (dirty && !(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true }))) return
    then()
  }
  const requestClose = () => leave(onClose)
  const connect = onConnectProviders ? async () => {
    if (busy) return
    const ok = await onConnectProviders(dirty)
    if (ok !== false) onClose()
  } : null
  const create = async () => {
    if (problem || busy) return
    setBusy(true)
    setErr(null)
    try {
      const id = createdId(await api.engine.createAgent(specializedBody(fields)))
      const pictureProblem = face.image && id ? await saveAgentPicture(id, face).then(() => '', (e) => studioError(e, { doing: 'save the picture' }).line) : ''
      await refreshEngineAgents().catch(() => {})
      onCreated(id, pictureProblem)
    } catch (e) {
      setErr(studioError(e, { doing: 'create the agent' }))
      setBusy(false)
    }
  }
  const pickLocal = (ref) => {
    setLocalRef(ref)
    if (!localModels.find((m) => m.ref === ref)?.efforts.includes(effort)) setEffort('')
  }
  const pickBase = (id) => {
    setLocalRef(null)
    setPicked(bases.find((b) => b.id === id))
    setModel('')   // 모델은 기반의 목록에서 고른다 - 다른 기반의 이름을 싣지 않는다
    setEffort('')
  }
  const pickModel = (next) => {
    setModel(next)
    if (effort && !allowedEfforts(entry, next || null, 'inherit').includes(effort)) setEffort('')
  }

  // 고를 공급자가 없으면 칸 대신 먼저 할 일 하나만 선다. 채우던 칸이 있으면(만드는 사이 로그아웃했다) 창을 그대로 두어 적은 값이 남는다
  if (!waiting && !bases.length && !onLocal && !dirty) {
    return (
      <Modal onClose={onClose} label="New agent" size="md" padded boxTestId="specialized-agent-form">
        <ModalHeader title="New agent" onClose={onClose} />
        <EmptyState icon={IconPlug} title="Connect a provider first" testId="specialized-no-base"
          action={connect && <button type="button" className="btn-primary" onClick={connect} data-testid="specialized-connect">Providers</button>} />
      </Modal>
    )
  }
  return (
    <Modal onClose={requestClose} label="New agent" size="md" padded boxTestId="specialized-agent-form">
      <ModalHeader title="New agent" onClose={requestClose}>
        <div className="order-first">
          <AgentPicturePicker agent={onLocal ? { runtime: 'openai_compat', on_local_model: true, local_model: localModel && modelOrigin(localModel) } : base} picture={face} onPick={pickFace} />
        </div>
      </ModalHeader>
      <div className="space-y-3">
        <div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <div className={FIELD}>Provider</div>
              <ProviderMenu bases={bases} blocked={connect ? blocked : []} picked={base} statuses={statuses} onLocal={onLocal} onPick={pickBase} onConnect={connect}
                onPickLocal={localModels.length > 0 ? () => { setModel(''); pickLocal(localModels[0].ref) } : null}
                pickedWord={candidates.includes(base) ? stateWord(statuses[base.id]) : 'Not connected'} disabled={waiting || busy || !(candidates.length || localModels.length)} />
            </div>
            <label className="block">
              <span className={FIELD}>Model</span>
              {onLocal ? (
                <LocalModelSelect models={localModels} value={fields.localModel} forAgent disabled={busy} onChange={pickLocal} data-testid="specialized-model" />
              ) : (
                <select className="input w-full" value={fields.model} disabled={!choices.length || busy} data-testid="specialized-model"
                  onChange={(e) => pickModel(e.target.value)}>
                  <option value="">Default</option>
                  {choices.map((s) => <option key={s} value={s}>{submodelLabel(entry, s)}</option>)}
                </select>
              )}
            </label>
          </div>
          {connect && !waiting && !onLocal && !usable && (
            <button type="button" className="btn-secondary btn-sm mt-2" onClick={connect} disabled={busy} data-testid="specialized-connect">Providers</button>
          )}
        </div>
        <label className="block">
          <span className={FIELD}>Name</span>
          <input className="input w-full" value={name} maxLength={NAME_LIMIT} autoFocus data-testid="specialized-name"
            onChange={type('name')} />
        </label>
        <label className="block">
          <span className={FIELD}>Instructions (optional)</span>
          <textarea className="input w-full resize-y leading-relaxed" rows={5} value={soul} maxLength={SOUL_LIMIT} data-testid="specialized-soul"
            onChange={type('instructions')} />
        </label>
        <div>
          <div className={FIELD}>Skills</div>
          <AttachedSkills files={skills} max={MAX_AGENT_SKILLS} busy={busy} testId="specialized-skills"
            onAttach={() => setPicking('skill')} onDetach={(file) => setSkills((cur) => cur.filter((x) => x !== file))} />
        </div>
        {!onLocal && mcpChoices.length > 0 && (
          <div data-testid="specialized-mcp">
            <div className={FIELD}>Apps</div>
            {mcpChoices.filter((row) => mcp.includes(row.id)).map((row) => {
              const { app, name: title } = resolver.serverApp(row.id, row.name)
              return (
                <AttachedRow key={row.id} icon="mcp" face={app && <AppLogo id={app} name={title} size={20} />} name={title} title={row.description} busy={busy}
                  onRemove={() => setMcp((cur) => cur.filter((id) => id !== row.id))} data-testid={`specialized-mcp-${row.id}`} />
              )
            })}
            <Button size="sm" icon={IconPlus} className="-ml-1.5" onClick={() => setPicking('app')} disabled={busy} aria-haspopup="dialog">Add app</Button>
          </div>
        )}
        <details className="group/more" data-testid="specialized-more">
          <summary className="cursor-pointer select-none text-xs text-mut hover:text-ink">More options</summary>
          <div className="mt-3 space-y-3">
            {effortLevels.length > 0 && (
              <label className="block">
                <span className={FIELD}>Effort</span>
                <select className="input w-full" value={fields.effort} disabled={busy} data-testid="specialized-effort"
                  onChange={(e) => setEffort(e.target.value)}>
                  <option value="">Default</option>
                  {effortLevels.map((lvl) => <option key={lvl} value={lvl}>{effortName(lvl)}</option>)}
                </select>
              </label>
            )}
            <label className="block">
              <span className={FIELD}>Description</span>
              <input className="input w-full" value={description} maxLength={DESCRIPTION_LIMIT} data-testid="specialized-description"
                onChange={type('description')} />
            </label>
            <div>
              <div className={FIELD}>Highest permission</div>
              <SegTabs value={highest} onChange={setCeiling} options={ceilings.map((option) => ({ ...option, testId: `specialized-ceiling-${option.value}` }))}
                label="Highest permission" testId="specialized-ceiling" />
            </div>
            <Switch label="Let other agents hand work to this agent" checked={delegatable} onChange={setDelegatable} testId="specialized-delegatable" />
          </div>
        </details>
        <StudioError error={err} />
      </div>
      <ModalActions>
        <button type="button" className="btn-secondary" onClick={requestClose} disabled={busy}>Cancel</button>
        <button type="button" className="btn-primary btn-lg" onClick={create} disabled={Boolean(problem) || busy} title={problem || undefined}
          data-testid="specialized-create">
          {busy ? 'Creating…' : 'Create'}
        </button>
      </ModalActions>
      {picking === 'app' && (
        <EquipPickerDialog kind="mcp" library={{ rows: mcpChoices, error: null }} rows={mcpChoices} attached={new Set(mcp.map((id) => `mcp:${id}`))} onClose={() => setPicking(null)}
          onPick={(row) => { setPicking(null); setMcp((cur) => (cur.includes(row.id) ? cur : [...cur, row.id])) }} />
      )}
      {picking === 'skill' && (
        <SkillPickerDialog attached={skills} max={MAX_AGENT_SKILLS} title="Add a skill" onClose={() => setPicking(null)}
          onPick={(file) => { setPicking(null); setSkills((cur) => (cur.includes(file) || cur.length >= MAX_AGENT_SKILLS ? cur : [...cur, file])) }} />
      )}
      {askEl}
    </Modal>
  )
}
