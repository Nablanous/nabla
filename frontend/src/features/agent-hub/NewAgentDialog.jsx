// Agent Hub › New agent(D648 → D699 - 명세 3.5) - Chat 에서 쓸 커스텀 에이전트 하나를 만드는 창. 엔진이 구성된 판에서만 연다(사이드바의 `+` · Agents 묶음의 `+` ·
// ⌘K 의 New agent). 옛 New specialized agent 창(SpecializedAgentForm)을 갈음한다 - 본문 짓기(engineAgent.js 의 `specializedBody`)는 그대로다.
// 칸: Provider(이 PC 의 Claude Code · Codex · Antigravity · DeepSeek 기본 에이전트 - 준비되지 않은 것은 꺼진 채 서고 Providers 로 가는 줄이 있다, D699 3. `Local models` 는 이 PC 의
// 모델 서버와 Labs 의 모델이다, D768 - 그 모델이 하나라도 있을 때만 선다) · Model(그 기반의 카탈로그 서브모델이나 이 PC 의 모델 - 모델 이름을 박지 않는다) · Name(80자, 첫 포커스) · Instructions(고를 수 있다 - 비면 서버가 soul 을 쓰지 않는다, D699 2) · Skills(셋까지) · 접힌 More options
// (Description 300자 · Highest permission · 위임 스위치 - Chat 에서 사람만 일을 시킬 수 있는 DeepSeek 에는 없다, D880). Create 는 막는 까닭이 없을 때만 켜지고 꺼진 단추의 툴팁이 그 까닭이다.
// 저장하지 않은 칸이 있으면 닫기(Cancel · Esc · 바깥 누르기 · Providers 로 가기) 전에 묻는다(D492 - 반쯤 채운 에이전트를 대신 만들지 않는다).
// 컴퓨터가 둘 이상이면 제목 옆에서 어디에 만들지 고른다(D886). 늘 이 PC 로 시작한다. 다른 컴퓨터를 고르면 공급자 · 모델 · 강도와 얼굴이 갈릴 상대가 모두 그 컴퓨터의 것이고, 이 PC 에만 있는
// 스킬 · 앱 · 로컬 모델 · 올린 사진의 칸은 서지 않는다. 답을 놓쳐 만들어졌는지 알 수 없으면 칸을 잠그고 확인만 한다 - 둘을 만들지 않는다.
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
import HostSelector from '../../components/ui/HostSelector.jsx'
import AppLogo from '../marketplace/AppLogo.jsx'
import AttachedRow from '../repository/AttachedRow.jsx'
import { AttachedSkills, SkillPickerDialog } from '../repository/SkillAttach.jsx'
import { resolver } from '../../lib/agentLogos.js'
import { allowedEfforts } from '../../lib/chatModel.js'
import { effortName } from '../../lib/chatStatus.js'
import { useConnectHosts } from '../../lib/connectHosts.js'
import { humanizeId, submodelLabel } from '../../lib/format.js'
import { studioError } from '../../lib/studioError.js'
import { MAX_AGENT_SKILLS } from '../../lib/skills.js'
import { useContextMenu } from '../../lib/useContextMenu.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { runsOnEndpointKey } from '../../lib/agentCard.js'
import { outerLabel } from '../../lib/privateText.js'
import { agentsThere } from '../chat/agentsThere.js'
import { refreshEngineAgents, useEngineAgents } from '../engine-chat/engineStatus.js'
import { SUBSCRIPTIONS } from './connect/connectModel.js'
import { useAskComputer, useAskTrouble } from './connect/askComputer.js'
import LocalModelSelect from './connect/LocalModelSelect.jsx'
import { canBeAgent, modelOrigin, wordsOf } from './connect/localModels.js'
import { useLocalModels } from './connect/useLocalModels.js'
import AgentPicturePicker, { saveAgentPicture, useNewFace } from './AgentPicturePicker.jsx'
import EquipPickerDialog from './EquipPickerDialog.jsx'
import { BASE_HARNESSES, CHAT_ENGINE_HARNESSES, DESCRIPTION_LIMIT, NAME_LIMIT, SOUL_LIMIT, baseAgentChoices, baseLabel, ceilingsOn, chatModelId, createdId, firstCeiling, formDirty, formProblem,
  modelChoicesFor, personOnly, readyBase, specializedBody, stateWord, wordThere } from './engineAgent.js'

const FIELD = 'block text-xs font-medium text-mut mb-1'
const LOCAL_MODELS = 'Local models'
const NO_WORDS = {}
const subscriptionFor = (harness) => SUBSCRIPTIONS.find((sub) => sub.harness === harness)
const baseNames = new Intl.ListFormat('en', { type: 'disjunction' }).format(
  BASE_HARNESSES.map((id) => subscriptionFor(id)?.name).filter(Boolean),
)

// 이 컴퓨터에서 실제로 준비된 대화 전용 공급자만 이름을 보인다. 다른 컴퓨터의 목록에는 이미 기본 공급자만 있다.
function chatOnlyProvider(roster, states, agents) {
  const row = roster?.find((a) => a?.runtime === 'cli' && a.enabled !== false && !a.specialized && a.agent_class !== 'custom'
    && CHAT_ENGINE_HARNESSES.includes(a.harness_id)
    && !BASE_HARNESSES.includes(a.harness_id) && !agents.some((entry) => entry.agentId === a.id)
    && readyBase(states[a.id]) && (states[a.id]?.installed === true || states[a.id]?.readiness?.state === 'ready'))
  return row && (subscriptionFor(row.harness_id)?.name || row.name)
}
const WORD_LIMITS = { name: NAME_LIMIT, description: DESCRIPTION_LIMIT, instructions: SOUL_LIMIT }
const offered = (computer) => computer.newAgents()                   // 그 컴퓨터에서 고를 수 있는 것

// `wordOf` - 이름 뒤의 상태 낱말 · `needsKey` - 로그인이 아니라 키로 도는 공급자(DeepSeek)인가 · `keyPlace` - 그 키를 넣는 곳
function ProviderMenu({ bases, blocked, picked, pickedWord, wordOf, needsKey, keyPlace, onLocal, onPick, onPickLocal, onConnect, disabled }) {
  const menu = useContextMenu()
  const face = (b) => function BaseFace() { return <AgentAvatar agent={b} size={16} /> }
  const items = [
    ...bases.map((b) => ({ id: `base-${b.id}`, testId: `specialized-base-${b.id}`, icon: face(b),
      label: baseLabel(b, wordOf(b)), onSelect: () => onPick(b.id) })),
    ...(onPickLocal ? [{ id: 'base-local', testId: 'specialized-base-local', icon: IconServer, label: LOCAL_MODELS, onSelect: onPickLocal }] : []),
    ...blocked.map((b) => ({ id: `base-${b.id}`, testId: `specialized-base-${b.id}`, icon: face(b), disabled: true,
      title: needsKey(b) ? `Add its key ${keyPlace} first` : 'Sign in under Providers first', label: baseLabel(b, wordOf(b)) })),
    ...(blocked.length && onConnect ? [{ type: 'sep' }, { id: 'connect', label: blocked.some(needsKey) ? 'Open Providers' : 'Sign in…', testId: 'specialized-sign-in', onSelect: onConnect }] : []),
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

/** `roster` · `models` · `statuses` - Agents 가 쥔 것 · `initialBaseAgent` - 미리 고른 기반 id · `initialLocalModel` - 미리 고른 이 PC 의 모델(이름표) · `initialWords` - 다른 폼에 적던
 *  `{name, description, instructions}` · `onClose()` · `onCreated(id, pictureProblem)` · `onCreatedThere({ id, name, host })` - 주면 본인의 다른 컴퓨터에도 만든다(D886) ·
 *  `onConnectProviders(dirty, computer, pane)` - `computer` 는 그 컴퓨터의 계정 `{ environmentId, agentId }` 이고 이 PC 면 null 이다 */
export default function NewAgentDialog({ roster = [], models = [], statuses = {}, initialBaseAgent = null, initialLocalModel = null, initialWords = NO_WORDS, onClose, onCreated, onCreatedThere = null, onConnectProviders = null }) {
  const engine = useEngineAgents(true)
  const local = useLocalModels()
  const picksComputer = onCreatedThere !== null && initialLocalModel === null
  const computers = useConnectHosts(picksComputer)
  const [chosenHost, setChosenHost] = useState(null)   // 고른 다른 컴퓨터, null 이면 이 PC. 목록에서 사라져도 그대로다 - 말없이 이 PC 에 만들지 않는다
  const other = chosenHost && (computers.hosts.find((host) => host.id === chosenHost.id) || chosenHost)
  const offer = useAskComputer(other?.deviceId ?? null, true, offered)
  const there = other && offer.data
  const trouble = useAskTrouble(other, offer)
  const [doubt, setDoubt] = useState(null)             // 거기 만들어졌는지 아직 모르는 것 - 있으면 확인만 한다
  const localModels = other ? [] : local.models.filter(canBeAgent)
  const [chosenLocal, setLocalRef] = useState(initialLocalModel)   // 고른 이 PC 의 모델(이름표) - null 이면 고르지 않았다
  const localRef = other ? null : chosenLocal
  const states = other ? there?.statuses ?? {} : statuses
  const wordOf = (b) => (other ? wordThere(b, states[b.id]) : stateWord(states[b.id]))
  const needsKey = (b) => (other ? wordOf(b) === 'Key missing' : runsOnEndpointKey(states[b.id]))
  const candidates = other ? baseAgentChoices(there?.bases, [], states) : baseAgentChoices(roster, engine.agents, {})
  const bases = candidates.filter((b) => readyBase(states[b.id]))
  const blocked = candidates.filter((b) => !readyBase(states[b.id]))
  const closed = !there && trouble                     // 그 컴퓨터가 무엇을 가졌는지 듣지 못했다 - 까닭 한 줄과 다시 할 일이다
  // 엔진 목록(커스텀 에이전트)을 처음 읽는 동안은 기반을 고르지 않는다 - 그 목록이 와야 커스텀 에이전트가 후보에서 빠진다. 고를 기반이 없으면 이 PC 의 모델도 기다린다
  const waiting = other ? !there && !closed : localRef === null && (((engine.phase === 'idle' || engine.phase === 'loading') && engine.agents.length === 0)
    || (!bases.length && local.data === null && local.loading))
  const [typed, setTyped] = useState(initialWords)  // 사람이 적은 name · description · instructions - 손대지 않은 칸은 고른 모델의 글(`wordsOf`)이 보인다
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
  const { entry, choices: listed } = modelChoicesFor(other ? there?.models : models, base)
  const choices = other ? listed.filter((name) => chatModelId(entry, name)) : listed
  const selectedModel = choices.includes(model) ? model : ''
  const effortLevels = onLocal ? localModel?.efforts || [] : allowedEfforts(entry, selectedModel || null, 'inherit')
  const selectedEffort = effortLevels.includes(effort) ? effort : ''
  const { name, description, instructions: soul } = { ...wordsOf(onLocal ? localModel : null, WORD_LIMITS), ...typed }
  const { face, chosen, pick: pickFace } = useNewFace({ name, description }, there && { id: other.id, faces: Object.values(there.faces) })
  const harness = onLocal ? null : base?.harness_id
  const ceilings = ceilingsOn(harness)
  const highest = ceilings.some(({ value }) => value === ceiling) ? ceiling : firstCeiling(harness)
  const takesWork = !personOnly(other ? there?.connectable ?? [] : engine.connectable, harness)
  const fields = { name, description, effort: selectedEffort, soul, skills: other ? [] : skills, ceiling: highest, delegatable: takesWork && delegatable, picture: chosen, face,
    ...(onLocal ? { localModel: localModel?.ref || '' } : { baseAgent: base?.id || '', model: selectedModel, mcp: other ? [] : mcp }) }
  const dirty = formDirty({ ...fields, ...(other ? { skills, mcp } : {}), name: typed.name, description: typed.description, soul: typed.instructions, model, effort,
    ceiling: highest === firstCeiling(harness) ? null : highest })
  const chatOnly = !bases.length && !onLocal && chatOnlyProvider(other ? there?.bases : roster, states, other ? [] : engine.agents)
  const noProvider = chatOnly ? `${chatOnly} can chat, but new agents need ${baseNames}`
    : other ? `Connect a provider on ${other.label} first` : 'Connect a provider first'
  const problem = waiting ? 'Loading agents' : closed ? closed.line : !onLocal && !bases.length ? noProvider : formProblem(fields, bases, MAX_AGENT_SKILLS)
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
  // 다른 컴퓨터의 것은 여기서 로그인만 한다(D883) - 더하기와 키는 그 앞에서 하므로, 로그인할 계정이 없으면 갈 곳도 없다
  const toSignIn = blocked.find((b) => !needsKey(b))?.id ?? null
  const signIn = blocked.find((b) => states[b.id]?.installed === true && states[b.id]?.logged_in === false)
  const subscription = signIn && subscriptionFor(signIn.harness_id)
  const connectLabel = other || subscription ? 'Providers' : 'Add provider'
  const connect = onConnectProviders && (!other || (toSignIn && other.environmentId)) ? async () => {
    if (busy) return
    const ok = await onConnectProviders(dirty, other && { environmentId: other.environmentId, agentId: toSignIn }, subscription && `sub-${subscription.id}`)
    if (ok !== false) onClose()
  } : null
  const createHere = async () => {
    const id = createdId(await api.engine.createAgent(specializedBody(fields)))
    const pictureProblem = face.image && id ? await saveAgentPicture(id, face).then(() => '', (e) => studioError(e, { doing: 'save the picture' }).line) : ''
    await refreshEngineAgents().catch(() => {})
    onCreated(id, pictureProblem)
  }
  const createThere = async () => {
    const ways = agentsThere(other.deviceId)
    const id = await (doubt ? ways.look(doubt) : ways.create(specializedBody({ ...fields, model: chatModelId(entry, selectedModel) }), [...there.bases.map((b) => b.id), ...Object.keys(there.faces)]))
    onCreatedThere({ id, name: doubt?.name ?? name.trim(), host: other })
  }
  const create = async () => {
    if ((problem && !doubt) || busy) return
    setBusy(true)
    setErr(null)
    try {
      await (other ? createThere() : createHere())
    } catch (e) {
      setDoubt(e.doubt ?? null)
      setErr(studioError(e, { doing: e.doubt ? 'check the agent' : 'create the agent' }))
      setBusy(false)
      if (other) offer.load(false)                     // 그 컴퓨터의 지금을 다시 묻는다 - 다시 이어야 하면 그 단추가 선다
    }
  }
  const pickComputer = (id, host) => {
    if (id === (other?.id ?? null) || (host.isSelf && !other)) return
    setChosenHost(host.isSelf ? null : host)
    setPicked(null)
    setModel('')
    setEffort('')
    setErr(null)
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

  const where = picksComputer && (
    <HostSelector key="computer" heading="Computer" hideIfSingle compact align="end" className="min-w-0" testId="new-agent-computer" disabled={busy || doubt !== null}
      value={other?.id || computers.hosts.find((host) => host.isSelf)?.id || ''} onChange={pickComputer} />
  )
  // 못 한 까닭 한 줄. 그 컴퓨터에 닿지 못하는 동안은 다시 할 일이 옆에 선다
  const said = (err || trouble) && (
    <StudioError error={err || trouble} testId="new-agent-error" action={trouble && { ...trouble.action, onClick: () => { setErr(null); trouble.action.onClick() } }} />
  )
  // 고를 공급자가 없으면 칸 대신 먼저 할 일 하나만 선다. 채우던 칸이 있으면(만드는 사이 로그아웃했다) 창을 그대로 두어 적은 값이 남는다
  if (!waiting && !closed && !bases.length && !onLocal && !dirty) {
    return (
      <Modal onClose={onClose} label="New agent" size="md" padded boxTestId="specialized-agent-form">
        <ModalHeader title="New agent" onClose={onClose}>{where}</ModalHeader>
        <EmptyState icon={IconPlug} title={noProvider} testId="specialized-no-base"
          action={connect && <button type="button" className="btn-primary" onClick={connect} data-testid="specialized-connect">{connectLabel}</button>} />
      </Modal>
    )
  }
  return (
    <Modal onClose={requestClose} label="New agent" size="md" padded boxTestId="specialized-agent-form">
      <ModalHeader title="New agent" onClose={requestClose}>
        <div className="order-first">
          <AgentPicturePicker agent={onLocal ? { runtime: 'openai_compat', on_local_model: true, local_model: localModel && modelOrigin(localModel) } : base} picture={face} photos={!other} onPick={pickFace} />
        </div>
        {where}
      </ModalHeader>
      <fieldset disabled={doubt !== null} className="min-w-0 space-y-3">
        {closed ? said : <div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <div className={FIELD}>Provider</div>
              <ProviderMenu bases={bases} blocked={onConnectProviders ? blocked : []} picked={base} wordOf={wordOf} needsKey={needsKey} keyPlace={other ? `on ${other.label}` : 'under Providers'}
                onLocal={onLocal} onPick={pickBase} onConnect={connect}
                onPickLocal={localModels.length > 0 ? () => { setModel(''); pickLocal(localModels[0].ref) } : null}
                pickedWord={candidates.includes(base) ? wordOf(base) : 'Not connected'} disabled={waiting || busy || !(candidates.length || localModels.length)} />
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
          {!waiting && !onLocal && !usable && <>
            {!bases.length && <p className="mt-2 text-sm text-dim">{noProvider}</p>}
            {connect && <button type="button" className="btn-secondary btn-sm mt-2" onClick={connect} disabled={busy} data-testid="specialized-connect">{connectLabel}</button>}
          </>}
        </div>}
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
        {!other && <div>
          <div className={FIELD}>Skills</div>
          <AttachedSkills files={skills} max={MAX_AGENT_SKILLS} busy={busy} testId="specialized-skills"
            onAttach={() => setPicking('skill')} onDetach={(file) => setSkills((cur) => cur.filter((x) => x !== file))} />
        </div>}
        {!other && !onLocal && mcpChoices.length > 0 && (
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
            {takesWork && <Switch label="Let other agents hand work to this agent" checked={delegatable} onChange={setDelegatable} testId="specialized-delegatable" />}
          </div>
        </details>
      </fieldset>
      {!closed && said && <div className="mt-3">{said}</div>}
      <ModalActions>
        <button type="button" className="btn-secondary" onClick={requestClose} disabled={busy}>Cancel</button>
        <button type="button" className="btn-primary btn-lg" onClick={create} disabled={Boolean(problem && !doubt) || busy} title={(!doubt && problem) || undefined}
          data-testid="specialized-create">
          {doubt ? (busy ? 'Checking…' : 'Check again') : busy ? 'Creating…' : 'Create'}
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
