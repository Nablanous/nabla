// 에이전트 상세 — Agent Hub 캔버스에 서는 한 에이전트의 화면(M1 · D522 → D699 - 명세 3.6). "이 에이전트가 무엇으로 되어 있고 지금 이 기계에서 되는가" 를 보이고 거기서 고친다.
//   · 머리(DetailFrame, D769) — 88px 얼굴 · 이름 · 사람이 쓴 설명 · 상태 줄(상태 낱말이나 사용 한도 배지 · 특화 줄 · 계정 메일). 위의 띠 오른쪽은 `Chat`(엔진이 지금 돌릴 때) ·
//     `Turn on in Chat`(Chat 에서 꺼졌을 때) · 짧은 까닭, 그리고 ⋯(New specialized agent… · Test connection · Sign in again · Install update · Open terminal · View memory · Routines ·
//     Chat settings… · Turn off in Chat(기본 공급자만) · Remove agent).
//   · 몸통 — 가운데 한 열(D724). 첫 카드가 장착판이다(D769) - 앱 · 스킬 · 도구 · 내장 도구가 그림과 이름의 타일로 서고, 묶음의 이름은 Studio 의 그 도서관을 연다.
//     그 아래에 자주 쓰는 설정만 펴 두고 전문가가 보는 것은 접힌 Advanced 에 모은다. 고치는 칸은 안내 바로 아래에서 열린다(창이 아니다, D699 1).
// 줄은 엔진 설정의 결이다(D662 4): 왼쪽 이름, 오른쪽 값 · 단추. 고정폭은 id · 경로 · 명령의 줄에만 단다. 켜고 끄는 줄은 Switch 다(체크박스 금지 - test_ui_foundation).
// ⚠️ 설명 문장을 화면에 늘어놓지 않는다. 값이 스스로 말하게 두고, 왜 그런지는 이 주석에 남긴다.
import { useEffect, useId, useRef, useState } from 'react'
import { api } from '../api.js'
import PrivateText, { PrivateInline } from './PrivateText.jsx'
import Modal, { ModalActions, ModalHeader } from './Modal.jsx'
import CollapsibleGroup from './CollapsibleGroup.jsx'
import DetailFrame, { DETAIL_FACE, DetailStatus } from './DetailFrame.jsx'
import MoreButton from './layout/MoreButton.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import { useAsk } from './AskBox.jsx'
import Notice from './Notice.jsx'
import { IconChevronDown, IconChevronRight, IconPencil, IconTrash } from './icons.jsx'
import { WORD_DOT_TONE, accountBlockProblem, agentBlurb, agentOuterName, runsOnEndpointKey, specializedLine, startedByNabla, statusWord } from '../lib/agentCard.js'
import { assistantCreatorName } from '../lib/assistantChecks.js'
import { billingUrl } from '../lib/usageBar.js'
import StateWord from './StateWord.jsx'
import { openExternalBilling } from '../features/accounts/AccountFixButtons.jsx'
import { outerLabel } from '../lib/privateText.js'
import { effortName } from '../lib/chatStatus.js'
import { billingMark, isReviewDisabled } from '../lib/models.js'
import CatalogFacts from './CatalogFacts.jsx'
import { CLI_OWN, apiModelRow, followsCli, modelChoices, runningEffort, setAgentModel, setApiModel, shownModel } from '../lib/agentModel.js'
import { ownLabel, pickerEfforts, resolvedDefault } from '../lib/chatModel.js'
import { submodelChoices } from '../lib/nodeFamily.js'
import { friendlyModelLabel, displayName, USAGE_LIMITED_LABEL_EN, extractUsageLimit, fmtResetTime, relTime } from '../lib/format.js'
import { Button } from './ui/index.js'
import { ProbeResult, ProbeAge, UsageLimitBadge, UsageLine, canProbe } from './AgentStatus.jsx'
import { ModelReviewDialog } from './BundleReview.jsx'
import { SkillPickerDialog } from '../features/repository/SkillAttach.jsx'
import { RepositoryAttachments } from '../features/repository/RepositoryAttach.jsx'
import { readyWithoutSignIn, storageName } from '../features/agent-hub/connect/connectModel.js'
import AlertSubscription from './AlertSubscription.jsx'
import { useNotificationChannels } from '../lib/notificationChannels.js'
import { MAX_AGENT_SKILLS } from '../lib/skills.js'
import { isStudioForm, removePlan } from '../lib/agentDetail.js'
import { AgentDetailFace } from '../features/agent-hub/AgentPicturePicker.jsx'
import AgentSystemPrompt from '../features/agent-hub/AgentSystemPrompt.jsx'
import AgentSkills from '../features/agent-hub/AgentSkills.jsx'
import { useDirtyParts } from '../features/agent-hub/useDirtyParts.js'
import AgentIdentity from '../features/agent-hub/AgentIdentity.jsx'
import AgentAppsBar from '../features/agent-hub/AgentAppsBar.jsx'
import AgentEngine, { EngineFacts, useAgentEngine } from '../features/agent-hub/AgentEngine.jsx'
import { ceilingFields, providerChoices, refusalOf, standInLine, switchLocked } from '../features/agent-hub/engineAgent.js'
import AgentInstructionFiles from '../features/agent-hub/AgentInstructionFiles.jsx'
import AgentTools from '../features/agent-hub/AgentTools.jsx'
import AgentLocalModel from '../features/agent-hub/AgentLocalModel.jsx'
import { NewerModelRow } from '../features/agent-hub/NewerModels.jsx'
import { HeadFields, SaveRow } from '../features/studio/EditorParts.jsx'
import { saveAgent } from '../features/agent-hub/saveAgent.js'
import { chatOnly, computerOf, isModelOf, labsEndpointOf, onLocalModel } from '../features/agent-hub/connect/localModels.js'
import { useLocalModels } from '../features/agent-hub/connect/useLocalModels.js'
import { canEquip } from '../features/agent-hub/equipment.js'
import { useAgentInventory } from '../features/agent-hub/useAgentInventory.js'
import AccountDependencyDialog from '../features/accounts/AccountDependencyDialog.jsx'
import { useChatEngine } from '../features/agent-hub/AgentChat.jsx'
import EngineSetupDialog from '../features/agent-hub/EngineSetupDialog.jsx'
import AgentMcpPlugins from '../features/agent-hub/AgentMcpPlugins.jsx'
import { CliSettingsRows, CliStatusRows, cliStatusItems, useCliSettings } from '../features/agent-hub/HarnessCliSettings.jsx'
import InstallCard from '../features/agent-hub/connect/InstallCard.jsx'
import { refreshEngineAgents, setChatEngines, useEngineSettling } from '../features/engine-chat/engineStatus.js'
import { switchState } from '../features/agent-hub/chatEngines.js'
import StudioError from './studio/StudioError.jsx'
import { studioError } from '../lib/studioError.js'
import { useFeature } from '../lib/features.js'
import { useRouteOpen } from '../lib/useRouteOpen.js'

// 마지막 프로브 한 줄 — 옛 기록(문자열)과 M1 이후(객체) 둘 다 읽는다.
const lastProbeLine = (lp) => {
  if (!lp) return null
  if (typeof lp === 'string') return lp.replace('T', ' ')
  const at = lp.at ? String(lp.at).replace('T', ' ') : null
  const ul = extractUsageLimit(lp)
  const reset = ul ? fmtResetTime(ul.resets_at) : null
  const statusStr = ul ? USAGE_LIMITED_LABEL_EN : (lp.ok === true ? 'ok' : lp.ok === false ? 'failed' : null)
  const bits = [at, statusStr, reset ? `Resets ${reset}` : null,
                lp.seconds != null ? `${lp.seconds}s` : null, lp.version ? `CLI v${lp.version}` : null].filter(Boolean)
  return bits.length ? bits.join(' · ') : null
}

// 값 한 줄(D662 4 - 엔진 설정의 줄). 왼쪽에 이름(과 흐린 설명 `desc`), 오른쪽에 값과 그 값을 고치는 단추(`action`)다. 값은 UI 글꼴이고
// `mono` 는 id · 경로 · 명령의 줄에만 단다. 값이 비면 줄이 없다. 하네스 personal agent 의 상세 · Del 의 상세도 이 줄을 쓴다.
// 이름 칸 바로 뒤의 형제가 값이다(스펙이 이름 글의 다음 형제로 값을 읽는다) - 단추가 있으면 값과 단추를 한 칸에 모은다.
// 글 값(경로 · 명령 · 서버 문장)에는 메일이 들 수 있다(`C:\Profiles\work@example.test`) - 글 속 주소만 가린 글로 그린다(D703)
export const Row = ({ k, v: raw, warn, mono = false, desc = null, testId = undefined, action = null }) => {
  if (raw == null || raw === '') return null
  const v = typeof raw === 'string' ? <PrivateInline text={raw} /> : raw
  const value = `min-w-0 text-right break-words ${mono ? 'font-mono text-xs' : 'text-sm'} ${warn ? 'text-warn' : 'text-mut'}`
  return (
    <div className="settings-row" data-testid={testId}>
      {desc
        ? <div className="settings-row-text"><div className="settings-row-title">{k}</div><div className="settings-row-desc">{desc}</div></div>
        : <div className="settings-row-title shrink-0">{k}</div>}
      {action
        ? <div className="flex min-w-0 max-w-[68%] items-center justify-end gap-3"><div className={value}>{v}</div>{action}</div>
        : <div className={`${value} max-w-[68%]`}>{v}</div>}
    </div>
  )
}

// 이름 아래에 내용이 서는 줄 - 목록 · 입력칸처럼 오른쪽 칸에 들지 않는 것(Skills · Evals · Bundles)
export const BlockRow = ({ k, desc = null, testId = undefined, children }) => (
  <div className="px-4 py-3" data-testid={testId}>
    <div className="settings-row-title">{k}</div>
    {desc && <div className="settings-row-desc mt-0.5">{desc}</div>}
    <div className="mt-2 min-w-0">{children}</div>
  </div>
)

/** 내려가 있던 상세를 맨 위로 되돌린다 - 이름 바로 밑에 새로 선 것이 보이게 */
const toTop = (titleRef) => titleRef.current?.closest('.detail')?.scrollTo({ top: 0 })

/**
 * `agent` - 로스터 편 · `roster` · `statuses` - 옮길 수 있는 다른 공급자를 읽는 곳 · `status` - 상태 한 줄 · `probe` - Test connection 의 `{busy, res, left}` · `onProbe` · `onCloseProbe` - 그 답을 치운다 · `usage` · `models` - 카탈로그 행들 · `onChanged()` · `onStatusChanged()` ·
 * `onChat` - 엔진에서 연다 · `onSignIn` - 줄 안의 로그인 카드를 연다(Agents 가 쥔다) · `signInCard` - 그 카드(이 에이전트의 것일 때) ·
 * `onOpenTerminal` - 터미널로만 로그인하는 CLI 의 터미널 창 · `onOpenAutomations` · `onOpenMemory` · `onOpenSkills(번들)` · `onOpenStudio(보기, { id })` - Studio 의 도서관 · `onOpenLabs(자리)` - Labs 화면(없는 판이면 null) · `onRemoved()` - 지운 뒤 ·
 * `appsRequest` - 0 이 아닌 새 값이면(마운트 때도) 앱 목록을 펴고 보인 뒤 `onAppsHandled()` 로 거둔다 · `removeRequest` - 바뀌면 지우기 확인을 연다 · `onDirtyChange` ·
 * `updateRequest` - Chat 이 청했다: 갱신 칸을 편 뒤 `onUpdateHandled()` 로 거두고, 다 되면 `onBackToChat()` 단추를 세운다
 */
export default function AgentDetail({ agent, active, onBack = null, onChanged, onChat = null, onSignIn = null, signInCard = null, onOpenTerminal = null,
                                      roster = [], statuses = {}, status = null, probe = null, onProbe = null, onCloseProbe = null, onStatusChanged = null, usage = null, account = null,
                                      models = [], onOpenSkills = null, onOpenStudio = null, onOpenLabs = null, onOpenAutomations = null, onOpenMemory = null, onRemoved = null,
                                      onOpenAgent = null, onCreateSpecialized = null,
                                      appsRequest = 0, onAppsHandled = null, removeRequest = 0, onRemoveHandled = null, onDirtyChange = null,
                                      updateRequest = false, onUpdateHandled = null, onBackToChat = null }) {
  const [patch, setPatch] = useState(null)
  const [fix, setFix] = useState(null)                     // 띠 아래 열린 칸 - 'install' | 'update' | 'key'
  const [fixForChat, setFixForChat] = useState(false)      // 그 칸을 Chat 의 `Update` 가 열었다
  const [showPatch, setShowPatch] = useState(false)
  const [confirmDel, setConfirmDel] = useState(false)
  const [removeMsg, setRemoveMsg] = useState('')
  const [removing, setRemoving] = useState(false)
  const [keyValue, setKeyValue] = useState('')
  const [keyMsg, setKeyMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [modelsMsg, setModelsMsg] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [reviewModel, setReviewModel] = useState(null)
  const [justEnabled, setJustEnabled] = useState(null)
  const [defaultsMsg, setDefaultsMsg] = useState('')
  const [pickingSkill, setPickingSkill] = useState(false)
  const [skillsMsg, setSkillsMsg] = useState('')
  const [attachMsg, setAttachMsg] = useState('')
  const [savedDefaults, setSavedDefaults] = useState(null)
  const [savedSkills, setSavedSkills] = useState(null)
  const [savedAttachments, setSavedAttachments] = useState(null)
  const [chatSettings, setChatSettings] = useState(false)  // 엔진의 설정 화면(Chat settings…)
  const [chatBusy, setChatBusy] = useState(false)
  const [chatMsg, setChatMsg] = useState('')
  const [alerts, setAlerts] = useNotificationChannels(true, agent.id)
  const identityOpen = useRouteOpen('GET', `/api/agent-identities/roster/${agent.id}`)
  const appsOn = useFeature('mcp')
  const { row: chatRow, listing: chatListing } = useChatEngine(agent.id)
  const chatSettling = useEngineSettling(chatRow?.engine)
  const { row: engineRow, agents: engineAgents, chat: chatEntry } = useAgentEngine(agent.id, agent, chatRow)
  const entry = (models || []).find((m) => m.id === agent.engine?.model_id) || null
  const onLocal = engineRow ? engineRow.baseDriver === 'localModel' : onLocalModel(agent, entry)      // 로컬 모델로 도는 에이전트다(D768)
  const local = useLocalModels(onLocal)
  const localModel = onLocal && entry?.api ? local.models.find((model) => isModelOf(model, { agent, row: entry })) : null
  const computer = localModel ? computerOf(localModel) : ''             // 옮길 수 있는 모델이라 지금 물어본 것만 말한다(D811)
  const special = specializedLine(engineRow, computer)
  const providers = providerChoices(agent, engineRow, roster, engineAgents, statuses)
  const standIn = standInLine(engineRow)
  const [moving, setMoving] = useState(null)               // 옮기는 중인 공급자 - 그동안 메뉴는 고른 것을 보인다
  const { askConfirm, askEl } = useAsk()
  const providerSelectId = useId()
  const modelSelectId = useId()
  const effortSelectId = useId()
  const bundleNote = 'Chat cannot run this agent while bundles are attached'
  const markDirty = useDirtyParts(onDirtyChange)
  const cliSettings = useCliSettings(agent.runtime === 'cli' ? agent.id : null)
  const [testDismissed, setTestDismissed] = useState(false)
  const [advanced, setAdvanced] = useState(false)          // 안의 묶음마다 서버를 읽으므로 처음 펼 때 그린다
  const [promptReadyFor, setPromptReadyFor] = useState(null) // 지시문 높이가 정해진 뒤에 아래 묶음을 세워 스위치가 아래로 뛰지 않게 한다
  const promptReady = promptReadyFor === agent.id
  const appsRef = useRef(null)
  const titleRef = useRef(null)

  // 옛 id `apps`(⌘K 의 Apps) - Agents 가 이 상세에 건 청이다. 앱 목록을 펴고 그 자리로 간 뒤 거둔다. 청이 이 상세를 열었으면 마운트 때 받는다
  const seenApps = useRef(0)
  useEffect(() => {
    if (!appsRequest || appsRequest === seenApps.current) return
    seenApps.current = appsRequest
    appsRef.current?.open()
    onAppsHandled?.()
  }, [appsRequest])  // eslint-disable-line react-hooks/exhaustive-deps
  const seenRemove = useRef(0)
  useEffect(() => {
    if (!removeRequest || removeRequest === seenRemove.current) return
    seenRemove.current = removeRequest
    setRemoveMsg(''); setConfirmDel(true)
    onRemoveHandled?.()
  }, [removeRequest])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setFix(null); setKeyValue(''); setKeyMsg(''); setConfirmDel(false); setRemoveMsg('')
  }, [agent.id])
  const canUpdate = Boolean(status?.setup?.update)
  useEffect(() => {
    if (!updateRequest || !canUpdate) return               // 그 CLI 의 갱신 문장을 아직 못 읽었다
    setFix('update'); setFixForChat(true)
    onUpdateHandled?.()
  }, [updateRequest, canUpdate])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    markDirty('api-key', fix === 'key' && keyValue.trim().length > 0)
  }, [fix, keyValue, markDirty])

  const e = agent.engine || {}
  const c = agent.capabilities || {}
  const isDsh = agent.runtime === 'dsh'
  const unenforced = c.permission === 'unenforced' && !onLocal          // 로컬 모델은 Nabla 가 준 도구만 쓴다
  const h = agent.harness || {}
  const p = agent.provenance || {}
  const rawName = displayName(agent.name) || agent.id
  const name = agentOuterName(rawName, displayName(agent.id) || agent.id)
  const keyName = agent.auth?.api_key_env || e.api_key_env || null
  const word = statusWord(status, account)
  const accountBlock = accountBlockProblem(account)
  const accountVendor = account?.vendor || agent.account?.vendor || agent.harness_id || null
  const accountBillingHref = accountBlock && (accountBlock.kind === 'plan-inactive' || accountBlock.kind === 'refused') ? billingUrl(accountVendor) : null
  const ul = extractUsageLimit(probe?.res, status?.email) || extractUsageLimit(status) || extractUsageLimit(agent, status?.email)
  const accountEmail = status?.email || ul?.email || null
  const keyState = status?.key === 'present' ? 'Saved' : (status?.key === 'missing' || status?.key === 'needed') ? 'Missing' : null
  const keyShown = Boolean(keyName) || keyState !== null
  const removal = removePlan(agent)
  const checkPrompt = confirmDel && removal.route === 'roster' && agent.agent_class === 'custom'
  const [promptRemoval, setPromptRemoval] = useState(null)
  useEffect(() => {
    if (!checkPrompt) return
    let current = true
    api.agentPromptRemoval(agent.id).then(
      (result) => { if (current) setPromptRemoval(result.removesInstructions === true) },
      (error) => { if (current) setRemoveMsg(studioError(error, { doing: 'check the instructions' })) },
    )
    return () => { current = false; setPromptRemoval(null) }
  }, [checkPrompt, agent.id])
  const builtin = agent.source !== 'user'
  const canRename = !builtin && agent.agent_class === 'custom' && agent.schema !== 2 && !isDsh
  const [identity, setIdentity] = useState(null)
  const [identityError, setIdentityError] = useState('')
  const changeIdentity = (next) => {
    setIdentity(next)
    setIdentityError('')
    markDirty('identity', !!next && (next.name !== next.from.name || next.description !== next.from.description))
  }
  const equipable = canEquip(agent)
  const inventory = useAgentInventory(agent.id, active)

  useEffect(() => {
    if (!isDsh) return
    let stale = false
    api.harnessPatch(agent.id)
      .then((r) => { if (!stale) setPatch(r.patch || '') })
      .catch(() => {})
    return () => { stale = true }
  }, [agent.id, isDsh])

  const remove = async () => {
    if (!removal.allowed || removing) return
    setBusy(true); setRemoving(true); setRemoveMsg('')
    try {
      // ⚠️ Del 에서 만든 것은 셋이 같이 생겼다(패치·models.json 행·로스터). Studio 가 지은 편(schema 2)은 agent-specs 문 하나로만 지운다(D195)
      if (removal.route === 'harness') await api.deleteHarnessAgent(agent.id)
      else if (removal.route === 'spec') await api.deleteAgentSpec(agent.id, agent.revision)
      else if (removal.route === 'studio') await api.deleteStudioHarnessAgent(agent.id)
      else await api.deleteRosterAgent(agent.id, { keepInstructions: promptRemoval !== true })
      setConfirmDel(false)
      onChanged && onChanged()
      onRemoved && onRemoved()
    } catch (err) { setRemoveMsg(studioError(err, { doing: 'remove this agent' })) }
    finally { setBusy(false); setRemoving(false) }
  }
  const closeRemove = () => { if (!removing) setConfirmDel(false) }

  const saveKey = async () => {
    const value = keyValue.trim()
    if (!keyName || !value) return
    setBusy(true); setKeyMsg('')
    const saved = (line) => { setKeyValue(''); setKeyMsg(line); onStatusChanged && onStatusChanged() }
    try {
      // 키의 자리는 Providers 와 같다(D525) - dsh 만 자기 자격증명 계층(`$DSH_HOME/.env`)이다
      if (isDsh) {
        await api.saveCredential(agent.runtime, keyName, value)
        saved('Saved')
      } else {
        const r = await api.saveSecureKey(keyName, value)
        saved(`Saved in ${storageName(r?.secure_storage?.backend)}`)
      }
    } catch (err) {
      if (err?.code === 'old_copy_left') saved(err.message)
      else setKeyMsg(studioError(err.message, { doing: 'save the key' }))   // 보관소를 못 쓴다는 까닭은 503 으로 온다 - 글만 넘겨 그 문장을 살린다
    }
    finally { setBusy(false) }
  }

  const headlessArgs = Array.isArray(e.headless) ? e.headless : e.headless?.args
  const changed = Object.entries(e.plugins || {})
  const reviewEntry = isReviewDisabled(entry) && entry.id !== justEnabled ? entry : null
  // 기본 모델 · 강도(ux02-default-model) — 상속 데스크탑 에이전트와 API 에이전트이고 카탈로그 행이 목록을 가질 때만. 판정은 Chat 칩 · 인스펙터 · 서버 평탄화와 같은 해석(`resolvedDefault`)이다
  const defaultsKey = JSON.stringify([agent.base_version ?? '', e.submodel ?? '', e.model_source ?? '', h.effort ?? ''])
  const hasSavedDefaults = savedDefaults && savedDefaults.id === agent.id && savedDefaults.from === defaultsKey
  const defaultsEngine = hasSavedDefaults ? savedDefaults.engine : e
  const defaultsHarness = hasSavedDefaults ? savedDefaults.harness : h
  const defaultsAgent = hasSavedDefaults ? { ...agent, engine: defaultsEngine, harness: defaultsHarness } : agent
  const apiRow = onLocal ? null : apiModelRow(agent, entry, models)      // API 에이전트의 모델을 고르는 행 - 제 행의 모델이 모두 끝났으면 다른 행이다
  const choices = apiRow ? submodelChoices(apiRow) : modelChoices(agent, entry)
  const mode = agent.effective_harness_mode
  const resolvedModel = resolvedDefault(entry, defaultsAgent, { mode })
  const effortLevels = pickerEfforts(entry, resolvedModel.submodel, mode, defaultsHarness.effort)
  const terminalMisses = agent.effective_transport === 'pty'
    ? ['model', 'effort'].filter((d) => !(agent.pty_carries || []).includes(d)) : []
  const saveDefaults = async (patchDoc, setMsg = setDefaultsMsg) => {
    setBusy(true); setMsg('')
    try {
      const out = await saveAgent(agent.id, patchDoc)
      onChanged && onChanged()
      return out
    } catch (err) { setMsg(studioError(err, { doing: 'save the change' })); return null }
    finally { setBusy(false) }
  }
  const hasName = (value) => /[\p{L}\p{N}\p{P}\p{S}]/u.test(value.replace(/[\u115f\u1160\u2800\u3164\uffa0]/gu, ''))
  const nameProblem = identity && (!hasName(identity.name) ? 'Enter an agent name'
    : [...identity.name].length > 80 ? 'Use up to 80 characters' : identity.problem)
  const saveIdentity = async () => {
    if (nameProblem || busy) return
    const saved = await saveDefaults((doc) => {
      // 연 뒤에 다른 곳에서 고친 칸을 옛 글로 덮지 않는다
      for (const key of ['name', 'description']) if (identity[key] !== identity.from[key]) doc[key] = identity[key].trim()
    }, setIdentityError)
    if (saved) changeIdentity(null)
  }
  const rosterSkills = Array.isArray(h.skills) ? h.skills : []
  const rosterSkillsKey = rosterSkills.join('\n')
  const agentSkills = savedSkills && savedSkills.id === agent.id && savedSkills.from === rosterSkillsKey
    ? savedSkills.files : rosterSkills
  const editSkills = async (next) => {
    const from = rosterSkillsKey
    const saved = await saveDefaults((doc) => {
      const files = next(Array.isArray(doc.harness.skills) ? doc.harness.skills : [])
      if (files.length) doc.harness.skills = files
      else delete doc.harness.skills
    }, setSkillsMsg)
    if (saved) setSavedSkills({ id: agent.id, from, files: Array.isArray(saved.harness?.skills) ? saved.harness.skills : [] })
  }
  const editRepository = async (field, value, removeIt) => {
    setBusy(true); setAttachMsg('')
    try {
      const fresh = await api.rosterAgent(agent.id)
      const saved = await api.patchAgentAttachment(agent.id, { field, value, remove: removeIt, base_version: fresh.base_version })
      setSavedAttachments({ id: agent.id, from: agent.base_version, harness: saved.harness })
      onChanged && onChanged()
    } catch (err) { setAttachMsg(studioError(err, { doing: 'save the change' })) }
    finally { setBusy(false) }
  }
  const attachmentHarness = savedAttachments?.id === agent.id && savedAttachments.from === agent.base_version ? savedAttachments.harness : h
  // 고른 값은 저장을 기다리지 않고 바로 보인다 - 바쁜 PC 에서는 저장이 몇 초 걸려, 그동안 옛 값이 서 있으면 되돌아간 것으로 읽힌다. 저장하지 못하면 앞의 값으로 돌아간다
  const pickDefaults = async (change) => {
    const from = defaultsKey
    const before = savedDefaults
    const show = ({ engine = {}, harness = {} }) => setSavedDefaults({ id: agent.id, from, engine, harness })
    const picked = { ...agent, engine: { ...defaultsEngine }, harness: { ...defaultsHarness } }
    change(picked)
    show(picked)
    const saved = await saveDefaults(change)
    if (!saved) return setSavedDefaults(before)
    show(saved)
    if (engineRow) refreshEngineAgents()            // Chat 이 돌릴 수 있는가는 모델이 정한다 - 옛 모델의 까닭이 남지 않게
  }
  const pickModel = (v) => pickDefaults((doc) => (apiRow ? setApiModel(doc, apiRow, v) : setAgentModel(doc, entry, v, mode)))
  const pickEffort = (v) => pickDefaults((doc) => { if (v) doc.harness.effort = v; else delete doc.harness.effort })
  // 다른 구독으로 옮기기(D848) - 모델은 서버가 이 에이전트의 일에 맞게 고른다. 읽기 전용을 지키지 못하는 곳으로는 사람이 넓어지는 권한을 보고 고를 때만 간다
  const moveTo = async (provider) => {
    const move = (access) => api.engine.setAgent(agent.id, { baseAgent: provider.id, ...access })
    setMoving(provider.id); setBusy(true); setDefaultsMsg('')
    try {
      try { await move() } catch (err) {
        if (err?.code !== 'unsupported_ceiling') throw err
        if (!(await askConfirm(`Move to ${provider.label}?`, { hint: "It can't run an agent read-only. This one will ask before every edit and command.", confirmLabel: 'Move' }))) return
        await move(ceilingFields('ask'))
      }
      await refreshEngineAgents()
      onChanged && onChanged()
    } catch (err) { setDefaultsMsg(studioError(err, { doing: 'change the provider' })) }
    finally { setMoving(null); setBusy(false) }
  }
  const refreshModels = async () => {
    setRefreshing(true); setModelsMsg('')
    try {
      const r = await api.refreshAgentModels(agent.id)
      // 캐시에서 읽는 CLI 는 파일에 쓸 것이 없다. 나머지는 쓰지 못했으면 실패다
      setModelsMsg(r.ok && (r.written || r.source === 'cache') ? 'Refreshed' : { line: "Couldn't refresh the models", detail: r.reason })
      if (r.written) onChanged && onChanged()
    } catch (err) { setModelsMsg(studioError(err, { doing: 'refresh the models' })) }
    finally { setRefreshing(false) }
  }

  // ── Chat 에서 켜고 끄기 - 커스텀 에이전트는 엔진 목록의 그 줄(`enabled`), 기본 CLI 는 그 엔진 instance 의 스위치(`useInChat`)다 ─────
  const basicSwitch = chatRow && chatRow.agent?.driver ? switchState(chatRow) : null
  const inChat = engineRow ? engineRow.enabled === true : chatRow?.engine ? chatRow.engine.useInChat === true : null
  const canToggleChat = engineRow ? true : Boolean(chatRow?.engine && basicSwitch)
  const setInChat = async (next) => {
    if (chatBusy) return
    setChatBusy(true); setChatMsg('')
    try {
      if (engineRow) { await api.engine.setAgent(agent.id, { enabled: next }); await refreshEngineAgents() }
      else if (chatRow?.engine) setChatEngines(await api.engine.setEngine(chatRow.engine.instanceId, next))
    } catch (err) { setChatMsg(studioError(err, { doing: 'change Chat' })) }
    finally { setChatBusy(false) }
  }
  const offInChat = inChat === false && canToggleChat && !(basicSwitch?.locked && !inChat && chatRow?.agent?.live === false)
    && !switchLocked(refusalOf(engineRow), inChat)          // Chat 이 돌릴 수 없는 에이전트에는 켜라고 하지 않는다 - 그 자리는 까닭(`chatEntry.reason`)이 선다
  // 특화 에이전트는 몸통의 `Use in chat` 스위치가 같은 값을 끈다 - ⋯ 에 `Turn off in Chat` 을 겹쳐 세우지 않는다(기본 공급자에는 그 스위치가 없다)
  const offInMenu = inChat === true && canToggleChat && !engineRow
  const chatInst = chatRow?.engine?.instance || null
  const onKey = runsOnEndpointKey(status)
  const modelEnded = status?.readiness?.reason_code === 'model_ended'      // 설치 · 로그인 · 키를 마련해도 돌지 않으므로 그 안내보다 먼저다
  const problem = modelEnded ? null : status?.installed === false ? 'install'
    : status?.key === 'missing' && keyName ? 'key'
      : status?.logged_in === false && !onKey ? 'signin' : null
  // 깔리지 않았거나 로그인이 없는 CLI 는 Chat 도 같은 까닭으로 막힌다 - 그 안내 하나만 세운다. Chat 의 로그인이 따로인 CLI(`signInInChat`)만 두 가지 일이다
  const chatWaitsForSetup = (problem === 'install' || problem === 'signin') && chatInst?.signInInChat !== true
  const chatNeedsConnect = Boolean(
    chatRow?.engine && inChat === true && chatInst && !chatWaitsForSetup && !chatSettling && (
      chatInst.installed === false
      || chatInst.status === 'error'
      || chatInst.auth === 'unauthenticated'
      || (chatInst.signInInChat === true && chatInst.auth !== 'authenticated')
    )
  )
  const chatConnectLabel = chatInst?.installed && chatInst?.signInInChat ? 'Sign in to Chat' : 'Connect in Chat'

  // ── 기본 모델 · 강도 묶음(머리의 단추 대신 아래 접히는 묶음에서 직접 고른다) ─────
  const subLabel = (s) => {
    const row = apiRow && choices.includes(s) ? apiRow : entry
    return friendlyModelLabel(row, s) + (billingMark(row, s) ? ` · ${billingMark(row, s)}` : '')
  }
  const selectedModelValue = shownModel(entry, defaultsEngine, resolvedModel, choices)
  const unlisted = selectedModelValue !== CLI_OWN && !choices.includes(selectedModelValue) ? selectedModelValue : ''      // 끝나서 목록에서 빠진 모델도 지금 값으로 보인다
  const modelOptions = [...(unlisted ? [unlisted] : []), ...choices]
  const ownEffort = Boolean(apiRow) || (selectedModelValue === CLI_OWN && !defaultsHarness.effort)       // 고르지 않으면 그 모델(CLI)의 설정이 정한다
  const selectedEffortValue = defaultsHarness.effort || (ownEffort ? '' : runningEffort(entry, resolvedModel, effortLevels))
  const effortOptions = [
    ...(defaultsHarness.effort && !effortLevels.includes(defaultsHarness.effort) ? [defaultsHarness.effort] : []),
    ...effortLevels,
  ]

  // 고치는 길 - 공식 설치 · 갱신 문장(`status.setup`, D519) · 공식 로그인(`login_available`) · 터미널(로그인 명령이 없는 CLI)
  const setupFor = (action) => (status?.setup?.[action] ? action : null)
  const canTerminal = Boolean(onOpenTerminal)
  const inLabs = onOpenLabs && labsEndpointOf(entry)       // 모델을 켜는 곳이 Labs 인 에이전트
  const chooseModel = { label: 'Choose a model', onClick: () => document.getElementById(modelSelectId)?.focus(), testId: 'agent-model-choose' }
  const banner = modelEnded ? { text: status.readiness.reason, action: choices.length > 0 ? chooseModel : null } : problem === 'install'
    ? { text: `${name} isn't installed on this computer.`, action: setupFor('install') ? { label: 'Install', onClick: () => setFix('install'), testId: `setup-detail-${agent.id}` } : null }
    : problem === 'key' ? { text: 'Add an API key to use this agent.', action: { label: 'Add key', onClick: () => setFix('key'), testId: 'agent-key-add' } }
      : problem === 'signin' ? {
        text: status?.login_available ? 'Sign in to use this agent.' : status?.readiness?.source === 'login'
          ? status.readiness.reason : 'Sign in from a terminal to use this agent.',
        action: status?.login_available && onSignIn ? { label: 'Sign in', onClick: onSignIn, testId: `login-detail-${agent.id}` }
          : canTerminal ? { label: 'Open terminal', onClick: onOpenTerminal, testId: `login-detail-${agent.id}` } : null,
      } : status?.readiness?.reason_code === 'model_disabled' ? { text: 'This agent’s model is disabled.' }
        : status?.readiness?.reason_code === 'model_unavailable'
          ? { text: status.readiness.reason, action: inLabs ? { label: 'Open in Labs', onClick: () => onOpenLabs({ view: 'models', endpoint: inLabs }), testId: 'agent-open-labs' } : null }
          : ['key', 'endpoint'].includes(status?.readiness?.source) ? { text: status.readiness.reason }
            : accountBlock ? {
              text: accountBlock.kind === 'limit-reached'
                ? [accountBlock.label, accountBlock.reason].filter(Boolean).join(' · ')
                : accountBlock.hint,
              action: accountBillingHref
                ? { label: 'Open billing', href: accountBillingHref, onClick: (ev) => openExternalBilling(accountVendor, ev), testId: `billing-detail-${agent.id}` }
                : (accountBlock.kind === 'login-expired' || accountBlock.kind === 'refused') && status?.login_available && onSignIn
                  ? { label: 'Sign in again', onClick: onSignIn, testId: `login-detail-${agent.id}` }
                  : null,
            } : null
  // 마지막 시험이 실패한 채다 - 그 뒤에 된 적이 있으면 서버가 failing 으로 두지 않고, 이 화면에서 돌린 시험은 그 결과 상자가 말한다
  const testFailed = !testDismissed && !probe && !ul && status?.readiness?.state === 'failing' && status.readiness.source === 'probe'
  // 고치는 칸을 여닫으면 누른 단추가 사라진다 - 초점이 화면 밖(BODY)으로 떨어지면 이름이 받는다
  const fixing = fix || (signInCard ? 'signin' : null)
  const wasFixing = useRef(fixing)
  useEffect(() => {
    if (wasFixing.current === fixing) return
    wasFixing.current = fixing
    if (document.activeElement === document.body) titleRef.current?.focus({ preventScroll: true })
  }, [fixing])
  // 위의 띠(`…` · Chat 의 단추)는 내려가 있어도 남는다. 거기서 부른 것의 답(고치는 칸 · 도는 시험 · 실패)은 이름 바로 밑에 서므로 그리로 올라간다
  const testing = Boolean(probe?.busy && !probe.left)
  useEffect(() => { if (fixing) toTop(titleRef) }, [fixing])
  useEffect(() => { if (testing) toTop(titleRef) }, [testing])
  useEffect(() => { if (chatMsg) toTop(titleRef) }, [chatMsg])
  const closeSetup = () => { setFix(null); setFixForChat(false); onStatusChanged && onStatusChanged() }
  const closeTest = () => { onCloseProbe?.(); setTestDismissed(true); titleRef.current?.focus() }
  const testAgain = onProbe && { label: 'Test again', onClick: () => { titleRef.current?.focus(); onProbe() } }
  const chatRefusal = chatRow?.agent ? chatRow.agent.refusal ?? null : chatRow?.engine?.refusal
  const chatSetupMatches = (chatRefusal?.code === 'not_installed' && problem === 'install')
    || (chatRefusal?.code === 'signed_out' && problem === 'signin')
  const chatSetupAction = chatSetupMatches ? banner?.action : null

  const moreItems = [
    onCreateSpecialized && { id: 'new-specialized', testId: 'agent-detail-menu-new-specialized', label: 'New specialized agent…', onSelect: onCreateSpecialized },
    onProbe && canProbe(agent) && { id: 'test', testId: 'agent-detail-test', label: probe?.busy ? 'Testing…' : 'Test connection', disabled: Boolean(probe?.busy), onSelect: onProbe },
    status?.login_available && onSignIn && { id: 'signin', testId: 'agent-detail-signin', label: status.logged_in === false ? 'Sign in' : 'Sign in again', onSelect: onSignIn },
    setupFor('update') && status?.installed !== false && { id: 'update', testId: 'agent-detail-update', label: 'Install update', onSelect: () => setFix('update') },
    canTerminal && !status?.login_available && { id: 'terminal', testId: 'agent-detail-terminal', label: 'Open terminal', onSelect: onOpenTerminal },
    { type: 'sep' },
    onOpenMemory && { id: 'memory', testId: 'agent-detail-memory', label: 'View memory', onSelect: onOpenMemory },
    onOpenAutomations && { id: 'routines', testId: 'agent-detail-routines', label: 'Routines', title: 'Routines that use this agent', onSelect: onOpenAutomations },
    chatRow?.engine && { id: 'chat-settings', testId: 'agent-detail-chat-settings', label: 'Chat settings…', onSelect: () => setChatSettings(true) },
    offInMenu && { type: 'sep' },
    offInMenu && { id: 'chat-off', testId: 'agent-detail-chat-off', label: 'Turn off in Chat', disabled: chatBusy, onSelect: () => setInChat(false) },
    { type: 'sep' },
    { id: 'remove', testId: 'agent-detail-remove', icon: IconTrash, label: 'Remove agent', danger: true, disabled: !removal.allowed,
      title: removal.allowed ? 'Remove this agent from Agent Hub' : removal.reason, onSelect: () => { setRemoveMsg(''); setConfirmDel(true) } },
  ].filter(Boolean)
  // 메뉴의 나눔선은 앞뒤에 항목이 있을 때만 남긴다
  const menu = moreItems.filter((item, i, all) => item.type !== 'sep' || (i > 0 && all[i - 1].type !== 'sep' && i < all.length - 1))

  const usageValue = ul ? <UsageLimitBadge usageLimit={ul} email={accountEmail} showEmail={false} />
    : usage ? <UsageLine usage={usage} testId="agent-usage-line" />
      : accountBlock ? <StateWord tone="warn" title={accountBlock.hint || undefined} data-testid="agent-usage-block">{accountBlock.label}</StateWord> : null

  const madeBy = assistantCreatorName(p.created_by || engineRow?.createdBy)
  const statusLine = (ul || status || special || madeBy || accountEmail) && (
    <>
      {ul && <UsageLimitBadge usageLimit={ul} email={accountEmail} showEmail={false} oneLine />}
      {status && !ul && <DetailStatus tone={WORD_DOT_TONE[word.tone]} word={word.word} data-testid="agent-detail-status" />}
      {special && <span className="shrink-0" data-testid="agent-detail-specialized" title={special.title}>{special.text}</span>}
      {madeBy && <span className="min-w-0 break-words" data-testid="agent-detail-made-by"><PrivateInline text={`Made by ${madeBy}`} /></span>}
      {accountEmail && <PrivateText value={accountEmail} testId="agent-detail-account" className="min-w-0" />}
    </>
  )
  const actions = (
    <>
      {onChat && chatEntry.open && (
        <Button variant="primary" onClick={onChat} title="Open this agent in Chat" data-testid="agent-detail-chat">Chat</Button>
      )}
      {!chatEntry.open && offInChat && (
        <Button variant="secondary" onClick={() => setInChat(true)} disabled={chatBusy} data-testid="agent-detail-chat-on">Turn on in Chat</Button>
      )}
      {!chatEntry.open && !offInChat && chatNeedsConnect && (
        <Button variant="primary" onClick={() => setChatSettings(true)} data-testid="agent-detail-chat-connect">{chatConnectLabel}</Button>
      )}
      {onChat && !chatEntry.open && !offInChat && !chatNeedsConnect && !chatWaitsForSetup && chatEntry.reason && (
        <span className="text-xs text-dim max-w-[240px] truncate" title={outerLabel(chatEntry.detail || chatEntry.reason) || undefined}
          data-testid="agent-detail-chat-note"><PrivateInline text={chatEntry.reason} /></span>
      )}
      {/* Studio 의 폼이 지은 편은 이름 · 지시 · 도구를 거기서 고친다(D769) */}
      {onOpenStudio && isStudioForm(agent) && (
        <Button variant="secondary" onClick={() => onOpenStudio('agents', { id: agent.id })} data-testid="agent-detail-edit">Edit</Button>
      )}
      <MoreButton items={menu} label="More actions for this agent" testId="agent-detail-more" />
    </>
  )

  return (
    <>
      <DetailFrame testId="agent-detail" headerTestId="agent-detail-header" backTestId="agent-detail-back" onBack={onBack} titleRef={titleRef}
        face={<AgentDetailFace agent={agent} size={DETAIL_FACE} />} outerTitle={name} blurb={agentBlurb(agent)}
        title={canRename ? (
          <Button variant="ghost" className="detail-rename" title="Edit name and description" data-testid="edit-agent-name"
            onClick={() => {
              const from = { name: agent.name, description: agent.description || '' }
              changeIdentity({ ...from, from })
            }}>
            <PrivateInline text={rawName} /><IconPencil />
          </Button>
        ) : <PrivateInline text={rawName} />}
        fields={canRename && identity && (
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
              aboutPlaceholder="Description" autoFocus problems={{ name: nameProblem }}
              onName={(value) => changeIdentity({ ...identity, name: value, problem: '' })}
              onAbout={(description) => changeIdentity({ ...identity, description, problem: '' })} />
            <StudioError error={identityError} />
            <SaveRow inline busy={busy} disabled={!!nameProblem} onCancel={() => changeIdentity(null)} onSave={saveIdentity} testId="save-agent-name" />
          </div>
        )}
        status={statusLine} actions={actions} strip={<StudioError error={chatMsg} surface="strip" />}>
        {/* 고치는 칸은 안내 바로 아래에서 열린다(창이 아니다, D699 1) */}
        {banner && !signInCard && <Notice tone="warn" testId="agent-problem" title={banner.text} action={fix ? null : banner.action} />}
        {chatNeedsConnect && (
          <Notice tone="warn" testId="agent-chat-problem" title="Not connected in Chat"
            action={chatSettings ? null : { label: chatConnectLabel, onClick: () => setChatSettings(true), testId: 'agent-chat-connect' }} />
        )}
        {reviewEntry && (
          <Notice tone="warn" testId="agent-model-off" title="Turned off" action={{ label: 'Review and enable', onClick: () => setReviewModel(reviewEntry) }} />
        )}
        {testing && <Notice icon={false} title={<ActivityIndicator label="Testing…" />} testId="agent-test-busy" />}
        {probe?.res && <ProbeResult res={probe.res} onClose={closeTest} again={testAgain} />}
        {testFailed && (
          <Notice tone="err" testId="agent-test-failed" title={['Last test failed', relTime(status.readiness.at)].filter(Boolean).join(' · ')} onClose={closeTest}
            action={testAgain} />
        )}
        {(signInCard || fix) && (
          <div className="-mx-4 [&_.inline-panel]:mx-4 [&_.inline-panel]:mb-0" data-testid="agent-fix">
            {signInCard}
            {(fix === 'install' || fix === 'update') && status?.setup && (
              <InstallCard key={fix} harnessId={status.setup.harness_id} action={fix} name={name || status.setup.name}
                next={fixForChat && onBackToChat ? <Button variant="primary" size="sm" onClick={() => { closeSetup(); onBackToChat() }} data-testid="install-back-to-chat">Back to Chat</Button> : null}
                onDone={() => onStatusChanged && onStatusChanged()} onClose={closeSetup} />
            )}
            {fix === 'key' && keyName && (
              <div className="inline-panel" data-testid="agent-key-row">
                <div className="flex items-center gap-1.5">
                  <input type="password" className="input flex-1 font-mono" value={keyValue} aria-label="API key value" autoFocus
                    placeholder={status?.key === 'present' ? 'Replace value…' : 'Paste the key value'}
                    onChange={(ev) => setKeyValue(ev.target.value)} onKeyDown={(ev) => { if (ev.key === 'Enter') saveKey() }} />
                  <button type="button" onClick={saveKey} disabled={busy || !keyValue.trim()} className="btn-primary btn-sm">Save</button>
                  <button type="button" onClick={() => { setFix(null); setKeyValue(''); setKeyMsg('') }} className="btn-ghost btn-sm">Cancel</button>
                </div>
                {keyMsg.line ? <StudioError error={keyMsg} />
                  : keyMsg && <div className="text-xs text-dim" role="status"><PrivateInline text={keyMsg} /></div>}
              </div>
            )}
          </div>
        )}

        <div className="settings-group" data-testid="agent-equipment">
          <AgentAppsBar key={`apps:${agent.id}`} ref={appsRef} agent={agent} engineRow={engineRow} inventory={inventory} active={active} appsOn={appsOn} editable={equipable && !onLocal} onChanged={onChanged}
            onManage={onOpenStudio ? () => onOpenStudio('apps') : null} onOpenServer={onOpenStudio ? (id) => onOpenStudio('apps', { kind: 'servers', id }) : null} />
          <AgentSkills key={agent.id} files={agentSkills} max={MAX_AGENT_SKILLS} busy={busy} readOnly={builtin} error={skillsMsg}
            readOnlyTitle="Built-in agent — not editable here" agentId={agent.id} agentName={name} onDirty={markDirty}
            onAttach={() => setPickingSkill(true)} onManage={onOpenSkills ? () => onOpenSkills() : null}
            onDetach={(f) => editSkills((cur) => cur.filter((x) => x !== f))} />
          <AgentTools key={`tools:${agent.id}`} agent={agent} engineRow={engineRow} inventory={inventory} active={active} editable={equipable} onLocal={onLocal}
            chatOnly={Boolean(localModel && chatOnly(localModel))} onChanged={onChanged}
            onOpen={onOpenStudio ? (id) => onOpenStudio('tools', id ? { id } : null) : null} />
        </div>

        {(choices.length > 0 || providers.length > 0) && (
          <section className="settings-group" aria-label="Model" data-testid="agent-model-card">
            {providers.length > 0 && (
              <div className="settings-row">
                <label htmlFor={providerSelectId} className="settings-row-title shrink-0">Provider</label>
                <select id={providerSelectId} className="input w-full max-w-[260px]" value={moving || engineRow.baseAgentId} disabled={busy}
                  onChange={(ev) => moveTo(providers.find((provider) => provider.id === ev.target.value))} data-testid="agent-provider">
                  {providers.map((provider) => (
                    <option key={provider.id} value={provider.id} disabled={!provider.ready && provider.id !== engineRow.baseAgentId}>{provider.label}</option>
                  ))}
                </select>
              </div>
            )}
            {choices.length > 0 && <div className="settings-row">
              <label htmlFor={modelSelectId} className="settings-row-title shrink-0">Default model</label>
              <select id={modelSelectId} className="input w-full max-w-[260px]" value={selectedModelValue}
                disabled={busy || builtin} onChange={(ev) => pickModel(ev.target.value)}
                title={builtin ? 'Built-in agent — not editable here' : undefined} data-testid="agent-default-model">
                {modelOptions.map((s) => <option key={s} value={s}>{subLabel(s)}</option>)}
                {!apiRow && followsCli(entry) && <option value={CLI_OWN}>{ownLabel(entry)}</option>}
              </select>
            </div>}
            {choices.length > 0 && (effortLevels.length > 0 || defaultsHarness.effort) && (
              <div className="settings-row">
                <label htmlFor={effortSelectId} className="settings-row-title shrink-0">Effort</label>
                <select id={effortSelectId} className="input w-full max-w-[260px]" value={selectedEffortValue}
                  disabled={busy || builtin} onChange={(ev) => pickEffort(ev.target.value)}
                  title={builtin ? 'Built-in agent — not editable here' : undefined} data-testid="agent-default-effort">
                  {ownEffort && <option value="">{ownLabel(entry)}</option>}
                  {effortOptions.map((v) => <option key={v} value={v}>{effortName(v)}</option>)}
                </select>
              </div>
            )}
            <NewerModelRow agent={defaultsAgent} entry={entry} name={name} disabled={busy} onUse={pickModel} onRefused={setDefaultsMsg} />
            {standIn && <div className="text-xs text-mut px-4 py-3" data-testid="agent-stand-in">{standIn}</div>}
            {terminalMisses.length > 0 && (
              <div className="text-xs text-mut px-4 py-3" data-testid="agent-default-terminal-note">
                In terminal runs {name} starts with its own {terminalMisses.join(' and ')}.
              </div>
            )}
            <StudioError error={defaultsMsg} className="px-4 py-3" />
          </section>
        )}

        {onLocal && (
          <section className="settings-group" aria-label="Model" data-testid="agent-model-card">
            <AgentLocalModel key={agent.id} agentId={agent.id} models={local.models} current={localModel} name={entry?.name}
              effort={defaultsHarness.effort || ''} onEffort={pickEffort} busy={busy} onChanged={() => onStatusChanged?.()} />
            <StudioError error={defaultsMsg} className="px-4 py-3" />
          </section>
        )}

        <div className="settings-group" data-testid="agent-system-prompt">
          <AgentSystemPrompt key={agent.id} agentId={agent.id} agentName={name} specialized={Boolean(engineRow) || isStudioForm(agent)} onChanged={onChanged}
            onDirty={(value) => markDirty('system-prompt', value)} onReady={() => setPromptReadyFor(agent.id)} />
        </div>

        {promptReady && engineRow && (
          <section className="settings-group" aria-label="Chat and permissions" data-testid="agent-engine">
            <AgentEngine key={`engine:${agent.id}`} row={engineRow} saidAbove={modelEnded} />
          </section>
        )}

        {promptReady && (cliSettings.error || cliStatusItems(cliSettings).length > 0 || unenforced || agent?.chat_permissions?.warning) && (
          <section className="settings-group" aria-label="Status" data-testid="agent-status-card">
            <CliStatusRows settings={cliSettings} />
            {/* ⚠️ 이 에이전트는 Nabla 의 권한 다이얼을 안 받고 자기 하네스에 박힌 값으로 돈다 - 안 보이면 껐다고 착각한다 */}
            {unenforced && <Row k="Permission" v="Set by the agent itself" testId="agent-permission-note" />}
            {agent?.chat_permissions?.warning && (
              <p role="note" className="text-xs text-mut px-4 py-3" data-testid="agent-permission-warning">{agent.chat_permissions.warning}</p>
            )}
          </section>
        )}

        {/* 지우지 않고 접는다(P2) - 감사 · 디버그에 필요하다 */}
        {promptReady && <CollapsibleGroup title="Advanced" testId="agent-advanced" onToggle={(ev) => { if (ev.currentTarget.open) setAdvanced(true) }}>
          {advanced && (
            <>
              <AgentInstructionFiles agentId={agent.id} />
              <AgentMcpPlugins agent={agent} active={active} />
              <CollapsibleGroup title="Bundles and evals" testId="agent-attachments"
                count={(attachmentHarness.repository_bundles || []).length + (attachmentHarness.evals || []).length || null}>
                <BlockRow k="Bundles" desc={engineRow ? bundleNote : null} testId="agent-bundles">
                  <RepositoryAttachments kind="bundle" values={attachmentHarness.repository_bundles || []} readOnly={builtin} busy={busy}
                    onOpen={onOpenSkills} onChange={(id, removeIt) => editRepository('repository_bundles', id, removeIt)} />
                </BlockRow>
                <BlockRow k="Evals" testId="agent-evals">
                  <RepositoryAttachments kind="eval" values={attachmentHarness.evals || []} readOnly={builtin} busy={busy}
                    onChange={(id, removeIt) => editRepository('evals', id, removeIt)} />
                </BlockRow>
                <StudioError error={attachMsg} className="px-4 py-3" />
              </CollapsibleGroup>
              {(cliSettings.loading || cliSettings.items.length > 0) && (
                <CollapsibleGroup title="CLI settings" testId="agent-cli-settings"><CliSettingsRows settings={cliSettings} /></CollapsibleGroup>
              )}
              <CollapsibleGroup title="Connection" testId="agent-connection">
                {engineRow && <EngineFacts row={engineRow} computer={computer} onOpenBase={onOpenAgent} />}
                <Row k="Installed" warn={status?.installed === false} testId="agent-installed"
                  v={!status ? null : status.error ? 'Unknown' : status.installed === false ? 'Not found' : (status.version || 'Yes')} />
                <Row k="Signed in as" warn={status?.logged_in === false} testId="agent-logged-in"
                  v={onKey ? null : status?.error ? 'Unknown' : status?.logged_in === true ? (accountEmail ? <PrivateText value={accountEmail} /> : readyWithoutSignIn(agent.harness_id) ? null : 'Signed in') : status?.logged_in === false ? 'Signed out' : null} />
                <Row k="Usage" warn={Boolean(ul)} testId="agent-usage" v={usageValue} />
                {keyShown && <Row k="API key" warn={status?.key !== 'present'} testId="agent-key-state" v={keyState}
                  action={keyName ? <button type="button" className="btn-secondary btn-sm" onClick={() => setFix('key')}>{status?.key === 'present' ? 'Replace' : 'Add key'}</button> : null} />}
                <CatalogFacts entry={entry} submodel={defaultsEngine.submodel} onYourKey={startedByNabla(agent.harness_id)} Row={Row} />
                {canProbe(agent) && (
                  <Row k="Last test" testId="agent-last-test" v={<ProbeAge lastProbe={status?.last_probe || agent.last_probe} />} />
                )}
              </CollapsibleGroup>
              {alerts && (
                <CollapsibleGroup title="Alerts" testId="agent-alerts">
                  <div className="px-4 py-3"><AlertSubscription target="agent" id={agent.id} data={alerts} onSaved={setAlerts} /></div>
                </CollapsibleGroup>
              )}
              {identityOpen && (
                <CollapsibleGroup title="Identity" testId="agent-identity-card">
                  <div className="px-4 py-3"><AgentIdentity key={agent.id} kind="roster" subjectId={agent.id} name={name} /></div>
                </CollapsibleGroup>
              )}
              <CollapsibleGroup title="Technical details" testId="agent-technical-details">
                <Row k="Agent ID" mono v={agent.id} />
                <Row k="Runtime" mono v={agent.runtime} />
                <Row k="Surface" mono v={agent.surface} />
                <Row k="Model" mono v={[defaultsEngine.model_id, defaultsEngine.submodel].filter(Boolean).join(' · ')} />
                {(entry || status?.models_source) && (
                  <Row k="Models" v={
                    <span className="inline-flex items-center gap-2 flex-wrap">
                      <span>{entry ? `${(entry.submodels || []).length} listed` : 'not in models.json'}{status?.models_source ? ` · source: ${status.models_source}` : ''}</span>
                      <Button size="sm" onClick={refreshModels} disabled={refreshing || !status?.models_source} data-testid="refresh-models"
                        title={status?.models_source ? 'Re-read the model list from the vendor CLI or its cache — no model call' : 'No list command measured for this agent'}>
                        {refreshing ? 'Refreshing…' : 'Refresh models'}
                      </Button>
                      {modelsMsg.line ? <StudioError error={modelsMsg} />
                        : modelsMsg && <span className="text-dim" role="status">{modelsMsg}</span>}
                    </span>} />
                )}
                <Row k="Command" mono v={e.command ? [e.command, ...(e.args || [])].join(' ') : null} />
                <Row k="Headless argv" mono v={startedByNabla(agent.harness_id) ? null : !canProbe(agent) ? 'Not applicable — HTTP endpoint' : headlessArgs?.length ? headlessArgs.join(' ') + (e.headless?.measured_on ? ` · measured ${e.headless.measured_on}` : '') : 'not measured — press Test connection'} />
                <Row k="Streaming" v={e.stream?.format ? `${e.stream.format} · previous measurement, not checked by Test` : (headlessArgs?.length ? 'not measured' : null)} />
                <Row k="Resume" mono v={e.resume?.args ? e.resume.args.join(' ') : (headlessArgs?.length ? (e.resume === null ? 'no' : 'not measured') : null)} />
                <Row k="Endpoint" mono v={e.base_url} />
                <Row k="Built from" mono v={e.agent_preset} />
                <Row k="Profile" mono v={isDsh ? e.preset : null} />
                <Row k="Permission" warn={unenforced}
                  v={unenforced ? 'set in its own harness — Nabla’s dial does not reach it' : c.permission} />
                <Row k="Folder" mono v={c.workspace} />
                <Row k="Session" v={c.supports_session ? 'resumable' : null} />
                <Row k="Tools (MCP)" mono v={(h.mcp || []).length ? h.mcp.join(' · ') : null} />
                <Row k="Installed path" mono warn={status?.installed === false}
                  v={!status || status.error ? 'unknown' : status.installed === false ? 'not found on PATH' : (status.path || 'yes')} />
                <Row k="Logged in" warn={status?.logged_in === false && !onKey}
                  v={!status ? null : status.error ? 'unknown' : onKey ? 'not applicable' : status.logged_in === false ? 'no — log in with the CLI first' : status.logged_in === true ? 'yes' : 'not applicable'} />
                {keyShown && (
                  <Row k="API key name" mono warn={status?.key === 'missing'}
                    v={<>{keyName || '(unnamed)'}{status?.key === 'present' ? ' · set' : status?.key === 'missing' ? ' · missing' : ''}</>} />
                )}
                <Row k="Last test" v={lastProbeLine(status?.last_probe)} />
                {/* 서버 문장은 `Signed in as a@b.com` 꼴일 수 있다 - 문장 속 메일만 가린 글로(D703) */}
                <Row k="Status detail" v={status?.readiness?.reason ? <PrivateInline text={status.readiness.reason} /> : null} testId="agent-status-detail" />
                <Row k="Soul" mono v={h.soul} />
                <Row k="Changed" v={changed.length ? changed.map(([id, on]) => `${on ? '+' : '−'}${id}`).join(' · ') : null} />
                <Row k="Source" mono v={p.source} />
                {/* Studio 가 지은 편의 출처는 옛 이름 그대로 저장돼 있다(roster.STUDIO_ORIGIN — 데이터라 고치지 않는다) - 보일 때만 지금 이름이다(D532) */}
                <Row k="Origin" v={p.origin === 'Builder Studio' ? 'Studio' : p.origin} />
                <Row k="Made by" v={madeBy} testId="agent-made-by" />
                <Row k="Added" v={p.imported_at ? p.imported_at.replace('T', ' ') : null} />
                {agent.notes && <div className="text-xs text-mut px-4 py-3 whitespace-pre-wrap"><PrivateInline text={agent.notes} /></div>}
                {patch != null && (
                  <div className="px-4 py-3">
                    <button type="button" onClick={() => setShowPatch((s) => !s)} aria-expanded={showPatch} className="btn-ghost btn-sm">
                      {showPatch ? <IconChevronDown size={12} /> : <IconChevronRight size={12} />}
                      <span className="font-mono">registry/harness/{agent.id}.yml</span>
                    </button>
                    {showPatch && <pre className="mt-2 rounded-md bg-panel2 p-3 text-xs font-mono text-mut overflow-x-auto whitespace-pre">{patch}</pre>}
                  </div>
                )}
              </CollapsibleGroup>
            </>
          )}
        </CollapsibleGroup>}
      </DetailFrame>
      {chatSettings && chatRow?.engine && (
        <EngineSetupDialog instanceId={chatRow.engine.instanceId} title={name} engine={chatRow.engine} listing={chatListing}
          locked={basicSwitch?.locked} why={basicSwitch?.locked ? basicSwitch.why : ''} refusal={chatRefusal}
          onSetup={chatSetupAction ? () => { setChatSettings(false); chatSetupAction.onClick() } : null} onClose={() => setChatSettings(false)} />
      )}
      {pickingSkill && (
        <SkillPickerDialog attached={agentSkills} max={MAX_AGENT_SKILLS} title={`Attach a skill to ${name}`}
          onClose={() => setPickingSkill(false)} onOpenSkills={onOpenSkills}
          onPick={(f) => { setPickingSkill(false); editSkills((cur) => (cur.includes(f) ? cur : [...cur, f])) }} />
      )}
      {askEl}
      {reviewModel && <ModelReviewDialog model={reviewModel} onClose={() => setReviewModel(null)}
        onEnabled={(m) => { setJustEnabled(m.id); onChanged && onChanged() }} />}
      {confirmDel && removal.route === 'roster' && agent.agent_class !== 'custom' && (
        <AccountDependencyDialog
          mode="remove"
          accountId={agent.id}
          accountName={name}
          emptyBoxTestId="agent-remove-confirm"
          confirmButtonTestId="agent-remove-confirm-button"
          onClose={closeRemove}
          onConfirmRemove={async (deleteOpts) => {
            await api.deleteRosterAgent(agent.id, deleteOpts)
            onChanged && onChanged()
            onRemoved && onRemoved()
          }}
        />
      )}
      {confirmDel && (removal.route !== 'roster' || agent.agent_class === 'custom') && (
        <Modal onClose={closeRemove} label={`Remove ${name}`} size="sm" padded portal boxTestId="agent-remove-confirm">
          <ModalHeader title="Remove this agent?" onClose={closeRemove} />
          <p className="text-sm text-mut leading-relaxed">{removal.note(name)}{checkPrompt && promptRemoval ? ' Instructions will also be removed.' : ''}</p>
          {/* Nostr 신원(D589)은 지우기와 함께 지우지 않는다(orphaned) — 서명 열쇠가 확인 없이 사라지지 않게 */}
          {identityOpen && (
            <p className="text-sm text-mut leading-relaxed mt-2" data-testid="agent-remove-identity-note">
              Its Nostr identity stays on this computer until you delete it in Settings › Agent access.
            </p>
          )}
          <StudioError error={removeMsg} className="mt-3" />
          <ModalActions>
            <button type="button" onClick={closeRemove} disabled={removing} className="btn-secondary">Keep</button>
            <button type="button" onClick={remove} disabled={busy || (checkPrompt && promptRemoval === null)} className="btn-danger btn-lg" data-testid="agent-remove-confirm-button">
              {removing ? 'Removing…' : 'Remove'}
            </button>
          </ModalActions>
        </Modal>
      )}
    </>
  )
}
