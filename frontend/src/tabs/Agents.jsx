// Agent Hub 의 에이전트 몫 — 에이전트를 **등록하고 관리하는** 자리의 데이터 · 로그인 · 측정(D108, M1, D187 → D699 → D708). 그리는 틀(카드 격자 홈 · 전체 화면 상세)은
// Agent Hub 가 쥐고(features/agent-hub/AgentHub.jsx), 이 파일은 홈의 카드(Agents 묶음 · Personal Agents 묶음)와 연 항목의 상세를 지어 `layout` 으로 넘긴다:
//   · 카드(HubCard) - 72px 얼굴, 두 줄까지의 이름, 특화 에이전트면 하네스 로고와 모델의 한 줄이다(D769 - 장착한 도구는 상세가 보인다). 얼굴의 오른쪽 위 표지는 하나다 -
//     warn `Review` 칩 · Del 의 `Off` · 막힌 상태의 점(준비됐으면 없다: 도는 중 맥동 · 사람을 기다림 · 막힌 모양) · 이어진 개인 에이전트의 등(D634 - 꺼진 등은 그리지 않는다).
//     상태 낱말과 하네스의 이름은 카드의 툴팁이다. 카드는 바깥 표면이라 메일 글자가 들지 않는다. ⋯ 와 오른쪽 누름은 같은 메뉴다(Chat · Test connection · Sign in again ·
//     Turn off/on in Chat · Remove agent).
//   · Agents 묶음은 Del 과 특화(커스텀) 에이전트다. 기본 공급자(`isBaseProvider` - 서버의 `agent_class`, D705)와 엔진 전용 에이전트(Chat 만 아는 것)는 홈에 없고
//     Providers 가 보인다(D769) - 상세는 그 줄의 `Agent page` 가 연다. 특화 에이전트가 없으면 한 줄(`agents-empty`)이 선다(D705).
//   · 막힌 것(Git · Node.js · dsh)의 띠는 Providers 의 맨 위에 있다 - 판정(`setupProblems`)은 여기서 읽어 넘긴다.
// 상세는 모두 머리 왼쪽의 Back(`onBack` - Agent Hub 의 미저장 확인을 지나 홈으로)을 든다.
// 로그인은 창을 띄우지 않는다(D699 1): 카드 메뉴 · 상세의 띠가 그 에이전트를 열고 상세 안의 로그인 카드(SignInCard)를 연다. 카드가 열려 있는 동안 그 에이전트를 서버 fresh 로
// 3초마다 읽는다(`useLoginPane`). 로그인 명령이 없는 CLI 는 사람이 고른 `Open terminal` 만 터미널 창(TerminalPane)을 연다 - 자동으로는 열지 않는다.
// Test(옛 Probe)는 실제로 한 번 불러 headless 응답만 잰다. 방금 만든 에이전트(lib/justAdded.js)는 그 상세를 열고, 홈의 그 카드를 2초 파랗게 두르고 토스트 한 줄로 알린다.
// 이 파일은 Del 파일을 import 하지 않는다(D663) - Del 의 카드 · 상세는 어시스턴트 확장의 Agent Hub 슬롯(`assistant.hub`)이 낸다. 확장이 없는 판에는 그 카드 · 상세 · 읽기가 없다.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../api.js'
import ActivityIndicator from '../components/ActivityIndicator.jsx'
import StateWord from '../components/StateWord.jsx'
import AgentAvatar from '../components/AgentAvatar.jsx'
import { HUB_FACE, HubCard, cardState } from '../features/agent-hub/HubCards.jsx'
import { useAsk } from '../components/AskBox.jsx'
import { useAutoRegisterState } from '../features/first-run/useAutoRegister.js'
import Toast from '../components/Toast.jsx'
import { isAssistedCreateAvailable } from '../features/chat/assistedCreateHandoff.js'
import { mergeAgentStatuses, useAgentStatuses } from '../lib/useAgentStatus.js'
import { duplicateSignInNotice } from '../lib/signInCard.js'
import { useAgentActivity, activityOf } from '../lib/useAgentActivity.js'
import { canProbe } from '../components/AgentStatus.jsx'
import { agentOuterName, cardTip, cardUsage, dedupeHermesBaseAgents, isHermesRosterAgent } from '../lib/agentCard.js'
import { accountsOf } from '../lib/usageBar.js'
import { FALLBACK_NAME } from '../lib/personalAgent.js'
import { refreshPersonalAgents, refreshRegistry as refreshShared, useLiveRegistry, useLivePersonalAgents, useLiveUsage, useRegistry } from '../lib/liveData.js'
import { extensionSlot } from '../lib/extensions.js'
import { onSettingsSync, settledFeature, useFeature } from '../lib/features.js'
import { lazyComponent } from '../lib/lazyComponent.jsx'
import { useAssistedCreateAvailable } from '../lib/useAssistedCreateAvailable.js'
import { PersonalFace, PersonalHarnessFace } from '../features/agent-hub/PersonalLogo.jsx'
import { usePersonalConnections } from '../features/agent-hub/usePersonalConnections.js'
import { primeCatalog } from '../features/agent-hub/connect/useCatalog.js'
import { keepHermesAnswer } from '../features/agent-hub/connect/hermesAnswer.js'
import { askAnswer } from '../lib/lastAnswers.js'
import { CLOUD_BY_ID, CONNECT, appBehindName, contactWord, offWord, personalAccountSubtitle, personalList as personalRowsOf, shownPersonal, stateWord } from '../features/agent-hub/personalServices.js'
import { isReviewDisabled } from '../lib/models.js'
import { API_RUNTIMES } from '../lib/nodeFamily.js'
import { displayName } from '../lib/format.js'
import { agentRuns, cardName, runsLine } from '../lib/agentRuns.js'
import { chatChangeFailedLine, failedLine, rescanLine, setupProblems } from '../lib/agentsCopy.js'
import { HIGHLIGHT_MS, addedMessage, announceAdded, clearJustAdded, isFresh } from '../lib/justAdded.js'
import { isConfigured } from '../features/engine-chat/engineChat.js'
import { refreshEngineAgents, setChatEngines, useChatEngines, useEngineAgents, useEngineStatus } from '../features/engine-chat/engineStatus.js'
import { chatEngineOf, engineOnlyAgents, enginesOf, isBaseProvider } from '../features/agent-hub/chatEngines.js'
import { BASE_HARNESSES, SOUL_LIMIT, chatEntry, engineRowOf } from '../features/agent-hub/engineAgent.js'
import { useJustAdded } from '../lib/useJustAdded.js'
import { clearAgentFocus, isFreshFocus, requestAgentFocus } from '../lib/agentFocus.js'
import { useAgentFocus } from '../lib/useAgentFocus.js'
import { removePlan } from '../lib/agentDetail.js'

function HubDetailLoading() {
  const stay = (e) => { if (e.key === 'Tab' && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey) e.preventDefault() }
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="agent-hub-detail-loading" onKeyDown={stay}>
      <div className="pane-header">
        <h1 className="pane-title" tabIndex={-1}><ActivityIndicator label="Loading" className="text-dim" /></h1>
      </div>
    </div>
  )
}
const DETAIL_LOADING = <HubDetailLoading />

// 누를 때만 열리는 상세·만들기·가져오기·터미널 화면은 Agent Hub 첫 묶음에서 뺀다(D927)
const ADD = 'add'
const SignInCard = lazyComponent(() => import('../features/agent-hub/connect/SignInCard.jsx'))
const AgentHubDetail = lazyComponent(() => Promise.all([
  import('../features/agent-hub/AgentHubDetail.jsx'),
  SignInCard.preload(),
]).then(([mod]) => mod), { fallback: DETAIL_LOADING })
const EngineAgentDetail = lazyComponent(() => import('../features/agent-hub/EngineAgentDetail.jsx'), { fallback: DETAIL_LOADING })
const PersonalAgentDetail = lazyComponent(() => import('../features/agent-hub/PersonalAgentDetail.jsx'), { fallback: DETAIL_LOADING })
const PersonalConnect = lazyComponent(() => import('../features/agent-hub/PersonalConnect.jsx'))
const HermesConnectModal = lazyComponent(() => import('../features/agent-hub/HermesConnectModal.jsx'))
const NewAgentDialog = lazyComponent(() => import('../features/agent-hub/NewAgentDialog.jsx'))
const EngineSetupDialog = lazyComponent(() => import('../features/agent-hub/EngineSetupDialog.jsx'))
const HermesImport = lazyComponent(() => import('../features/hermes-import/HermesImport.jsx'), { fallback: DETAIL_LOADING })
const TerminalPane = lazyComponent(() => import('../components/TerminalPane.jsx'))
const CreateWithAgentDialog = lazyComponent(() => import('../components/CreateWithAgentDialog.jsx'))

export function preloadAgentsExtras() {
  return [AgentHubDetail.preload, NewAgentDialog.preload, PersonalConnect.preload, PersonalAgentDetail.preload, HermesImport.preload]
}

// 개인 에이전트 카드의 이름 - 서버가 준 이름(사람이 지었다)에서 주소 조각을 걷고, 남는 글이 없으면 서비스 이름 · `Personal agent` 다
const personalName = (entry) => agentOuterName(entry.card.name, entry.service?.name || FALLBACK_NAME)
// 상세가 받는 ⌘K Apps 청의 열쇠 - 그 상세의 고르기(`agent:<id>` · `personal:<key>`)
const appsKey = (sel) => `${sel.kind}:${sel.id}`

// 어시스턴트 확장이 Agent Hub 항목(`assistant.hub`)을 내지 않을 때의 훅 자리 - 아무것도 읽지도 기억하지도 않는다
const noHubEntry = () => null

// `Review` 칩의 풀이 - 검토 전이라 꺼진 실행 선언이다. 누르면 그 에이전트의 상세(Review and enable)가 열린다
const REVIEW_TITLE = 'Turned off until you review what it runs'
// 로그인 카드가 열려 있는 동안의 상태 폴링 간격 - 사람이 브라우저에서 로그인을 마치면 그 결과가 곧 보이게
// 일을 맡길 수 있는가 - 서버의 readiness 가 준비됐거나 로그인이 확인됐다(Agents 묶음의 빈 줄이 쓴다)
const isReady = (st) => st?.uniqueness_verified !== false && !st?.duplicate_of && (st?.readiness?.state === 'ready' || st?.logged_in === true)
// 특화 에이전트가 없는 Agents 묶음의 한 줄(D705) - 빈 화면 규칙(낱말 한 줄, test_empty_state_rule.py)이라 풀이는 툴팁이다. 단추는 달지 않는다 -
// New agent · Providers 는 Agent Hub 머리의 단추가 쥔다
const AGENTS_EMPTY = {
  create: { text: 'No custom agents yet', title: 'Connected providers are ready in Chat. A custom agent gives one a role, instructions and skills.' },
  noChat: { text: 'No custom agents yet', title: 'Set up Chat to make custom agents.' },
  connect: { text: 'No providers connected', title: 'Connect a provider to chat with it, then make custom agents here.' },
}

/**
 * `selection` - Agent Hub 의 연 항목 `{ kind, id }` 또는 `null`(홈)(이 파일은 kind 가 del · agent · engine · personal · hermes 일 때 상세를 짓는다) ·
 * `onSelect(selection)` - 고르기(가드 없이) · `onBack()` - 상세에서 홈으로(Agent Hub 의 미저장 확인을 지난다) · `query` - 홈의 찾기 글 · `layout(parts)` - Agent Hub 가 틀을 그린다.
 * parts: `{ agentRows, personalRows, detail, overlays, loading, error, problems, agentsEmpty, guard, actions }` ·
 * 신호: `appsRequest`(⌘K 의 Apps - 연 상세 또는 첫 에이전트의 앱 자리) · `newAgentRequest`(`{ localModel }` - 고른 이 PC 의 모델의 이름표 또는 null) ·
 * `signInRequest`(`{ id }` - Chat 의 `Sign in`, 그 상세가 열리면 로그인 카드까지 열고, 로그인이 끝나 카드가 접히면 Chat 으로 돌아간다) ·
 * `updateRequest`(`{ id }` - Chat 의 `Update`, 그 상세가 갱신 칸을 편 채로 열리고, 다 되면 `Back to Chat` 이 선다)
 */
export default function Agents({ active = true, visible = active, selection = null, onSelect, onBack = null, confirmLeave = null, query = '', layout, onOpenChat, onOpenSkills = null, onOpenStudio = null, onOpenLabs = null,
  onOpenRun, onOpenAutomations = null, appsRequest = 0, newAgentRequest = null, signInRequest = null, updateRequest = null, loginWatch }) {
  const live = useLiveRegistry()
  const [err, setErr] = useState(null)
  const roster = live.roster ?? (err ? [] : null)
  const usageSnap = useLiveUsage({ full: false, enabled: active })
  const usageById = new Map((usageSnap.data?.agents || []).map((r) => [r.id, r]))
  const usageAccountById = new Map(accountsOf(usageSnap.data).map((acct) => [acct.id, acct]))
  const usageAccountOf = (agentId) => {
    const row = usageById.get(agentId)
    const aid = row?.account_id ?? (row && !Object.hasOwn(row, 'account_id') ? row.provider_id : null)
    return aid ? usageAccountById.get(aid) || null : null
  }
  // 개인 에이전트는 Nabla 의 원격 MCP 로 붙는다 - MCP 가 없는 설치(공개판, D663)에는 그 묶음 · 읽기가 없다
  const personalOn = useFeature('mcp')
  const personal = useLivePersonalAgents(active && personalOn)
  const connections = usePersonalConnections(active)
  const [connecting, setConnecting] = useState(null)
  const [hermesConnect, setHermesConnect] = useState(null)
  const [hermesLoaded, setHermesLoaded] = useState(false)
  const [hermesConnectOpen, setHermesConnectOpen] = useState(false)
  useEffect(() => {
    if (!active || !personalOn) return undefined
    let stale = false
    const asked = askAnswer()
    api.hermesConnectStatus({ cachedOnly: true }).then((data) => {
      keepHermesAnswer(data, asked)
      if (!stale) setHermesConnect(data)
    }).catch(() => {}).finally(() => { if (!stale) setHermesLoaded(true) })
    return () => { stale = true }
  }, [active, personalOn])
  // 클라우드 자리와 개요 줄이 같이 자리를 잡도록 연결 읽기를 잠깐 기다리되, 연결 응답이 오래 멈추면(1.5초) 하네스 줄을 먼저 보인다
  const [connectionsTimedOut, setConnectionsTimedOut] = useState(false)
  useEffect(() => {
    if (!active || !personalOn || connections.loaded) return undefined
    const timer = setTimeout(() => setConnectionsTimedOut(true), 1500)
    return () => clearTimeout(timer)
  }, [active, personalOn, connections.loaded])
  // 다음 화면(Providers)의 설치 표를 읽어 둔다 - 이 화면의 답이 먼저 오도록 잠깐 뒤에
  useEffect(() => {
    if (!active) return undefined
    const timer = setTimeout(primeCatalog, 1000)
    return () => clearTimeout(timer)
  }, [active])
  const personalKnown = Array.isArray(personal.rows) && !personal.error
  const personalSettled = personalKnown && !personal.pending
  // 첫 읽기가 끝난 뒤에는 포커스 재조회가 돌아도 Personal Agents 묶음을 다시 숨기지 않는다
  const [personalInitialized, setPersonalInitialized] = useState(false)
  const personalDoneNow = (personalSettled || Boolean(personal.error)) && (connections.loaded || connectionsTimedOut) && (hermesLoaded || connectionsTimedOut)
  useEffect(() => {
    if (personalOn && !personalInitialized && personalDoneNow) setPersonalInitialized(true)
  }, [personalOn, personalInitialized, personalDoneNow])
  const personalReady = !personalOn || personalInitialized || personalDoneNow
  const personalList = personalOn ? personalRowsOf(personal.rows, connections, personalKnown) : []
  // 홈의 Personal Agents 묶음 - 클라우드 비서의 자리(Grok Bot · dot · Muse · Duet · Gemini), 자리가 없는 원격 앱, 하네스 개인 에이전트의 차례다. 붙은 비서는 제 자리에 선다(D873)
  const personalShown = shownPersonal(personalList)
  // 로스터 밖 항목 하나 - 어시스턴트 확장의 Agent Hub 슬롯(`assistant.hub`, C1-32). 슬롯 값은 앱이 뜰 때 정해져 아래 훅은 빌드마다 고정된 함수 하나다(조건부 훅이 아니다)
  const hubSlot = extensionSlot('assistant')?.hub || null
  const useHubEntry = hubSlot ? hubSlot.useEntry : noHubEntry
  const hubEntry = useHubEntry({ active })
  // 채팅 엔진(D648) - 엔진이 구성된 판에서만 New agent 창이 열린다
  const engineStatus = useEngineStatus(active)
  const engineOn = isConfigured(engineStatus.status)
  const engineAgents = useEngineAgents(engineOn)
  const engineRow = (id) => (engineOn && engineAgents.phase !== 'failed' ? engineRowOf(engineAgents.agents, id) : null)
  const [creating, setCreating] = useState(null)   // New agent 창 - null | { baseAgent }(기반 공급자를 미리 고른 판) | { localModel }(이 PC 의 모델을 고른 판, D768)
  const [assistedAgent, setAssistedAgent] = useState(null)   // Chat 에이전트 만들기 문 - null | { baseAgent }
  const assistedCreate = useAssistedCreateAvailable()
  const openNewAgent = (baseAgent = null) => {
    const base = typeof baseAgent === 'string' ? baseAgent : null
    if (assistedCreate) setAssistedAgent({ baseAgent: base })
    else setCreating({ baseAgent: base })
  }
  const chatEngines = useChatEngines(engineOn)
  const enginesData = engineOn && chatEngines.phase !== 'failed' ? chatEngines.data : null
  const engineListing = enginesOf(enginesData)
  const engineOnly = engineOnlyAgents(enginesData)
  const [registry_, setRegistry_] = useState(false)   // Add from agent registry… 창
  // 상세의 편집 칸에 저장하지 않은 글이 있으면 다른 것을 고르는 길이 모두 먼저 묻는다(`guard`). 질문은 한 번에 하나다(`useAsk`)
  const { askConfirm, askEl } = useAsk()
  const askLayer = askEl && createPortal(askEl, document.body)
  const detailDirty = useRef(false)
  const noteDetailDirty = useCallback((dirty) => { detailDirty.current = dirty }, [])
  const guard = async (go) => {
    if (detailDirty.current && !(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true }))) return false
    detailDirty.current = false
    go()
    return true
  }
  const select = async (next, { extraDirty = false } = {}) => {
    // Providers 가 이미 열려 있어도 다른 컴퓨터의 계정을 청했으면(D886) 그 컴퓨터로 옮긴다
    const same = Boolean(selection && next && selection.kind === next.kind && (selection.id ?? null) === (next.id ?? null) && (selection.computer ?? null) === (next.computer ?? null))
    if (!extraDirty && same) {
      onSelect(next, { reveal: true, same: true })
      return true
    }
    if (confirmLeave) {
      if (!(await confirmLeave(next, { extraDirty }))) return false
      if (!same) detailDirty.current = false
      onSelect(next, same ? { reveal: true, same: true } : undefined)
      return true
    }
    return guard(() => onSelect(next))
  }
  const [setup, setSetup] = useState(null)         // api.setup() — null 이면 모른다
  const [probes, setProbes] = useState({})         // id → {busy, res, left} - `left` 는 시험이 도는 동안 그 상세를 떠났다
  const [loginPane, setLoginPane] = useState(null)    // 상세 카드만 여기에 속한다. 로그인 감시는 Hub 에 속한다.
  const [terminal, setTerminal] = useState(null)   // 사람이 고른 Open terminal - {harnessId, agentId, title}
  const [toast, setToast] = useState(null)
  const closeToast = useCallback(() => setToast(null), [])
  const [removeAsk, setRemoveAsk] = useState({ id: null, n: 0 })
  const [appsAsk, setAppsAsk] = useState({ key: null, n: 0 })   // 상세에 건 ⌘K Apps 청 - 아래 `appsRequest` 의 효과가 건다
  const seenAppsRequest = useRef(0)
  const askApps = (sel) => setAppsAsk((ask) => ({ key: appsKey(sel), n: ask.n + 1 }))
  const appsHandled = (key) => () => setAppsAsk((ask) => (ask.key === key ? { key: null, n: ask.n } : ask))
  const [adopting, setAdopting] = useState(false)
  const firstRun = useAutoRegisterState()
  const searching = adopting || firstRun.looking
  const { registry } = useRegistry(active)
  const offIds = new Set((registry?.models || []).filter(isReviewDisabled).map((m) => m.id))
  const isOff = (a) => offIds.has(a.engine?.model_id)
  const ids = (roster || []).map((a) => a.id)
  const providersOpen = selection?.kind === 'providers'
  // 일반 로스터 폴링은 보이는 동안만 뛰고, 로그인만 Hub 의 독립된 fresh 감시에서 잰다.
  const { statuses: screenStatuses, refresh: refreshStatus } = useAgentStatuses(
    ids, active && roster !== null, providersOpen ? 0 : 60_000, null, { refreshOnFocus: !providersOpen, cachedOnly: providersOpen })
  const statuses = useMemo(() => mergeAgentStatuses(screenStatuses, loginWatch.statuses), [screenStatuses, loginWatch.statuses])
  const duplicateToast = useMemo(() => {
    const receipt = loginWatch.receipts.find((r) => r.context?.surface === 'detail')
    if (!receipt) return null
    const { title, detail } = duplicateSignInNotice(receipt.outcome)
    return { agentId: receipt.agentId, toast: { tone: 'warn', text: [title, detail].filter(Boolean).join(' ') } }
  }, [loginWatch.receipts])
  const seenReceipts = useRef(new WeakSet())
  useEffect(() => {
    for (const receipt of loginWatch.receipts) {
      if (receipt.context?.surface !== 'detail' || seenReceipts.current.has(receipt)) continue
      seenReceipts.current.add(receipt)
      setLoginPane((cur) => cur?.agentId === receipt.agentId ? null : cur)
      afterChange()
    }
  }, [loginWatch.receipts])  // eslint-disable-line react-hooks/exhaustive-deps
  const activity = useAgentActivity(active)
  const setupTimerRef = useRef(null)
  useEffect(() => {
    if (!active || roster === null || !Object.keys(statuses).length) return
    clearTimeout(setupTimerRef.current)
    setupTimerRef.current = setTimeout(() => loadSetup(), 400)
    return () => clearTimeout(setupTimerRef.current)
  }, [statuses])  // eslint-disable-line react-hooks/exhaustive-deps

  const loadRoster = (force = true) =>
    refreshShared(force)
      .then(() => setErr(null))
      .catch((e) => setErr(e.message))
  const loadSetup = () => api.setup().then(setSetup).catch(() => setSetup(null))

  const probe = async (id) => {
    const settle = (res) => setProbes((p) => ({ ...p, [id]: p[id]?.left ? null : { busy: false, res } }))
    setProbes((p) => ({ ...p, [id]: { busy: true, res: null } }))
    try {
      settle(await api.probeAgent(id))
      loadRoster(); refreshStatus(id)
    } catch (e) {
      settle({ error: e.message })
    }
  }
  // 상세를 떠나면 본 결과도, 아직 안 온 결과도 다음 방문에 새 알림으로 서지 않는다(D724 2). 도는 시험은 남긴다 - 모델 호출이라 겹쳐 부르지 않는다
  const openId = selection?.kind === 'agent' ? selection.id : null
  useEffect(() => () => setProbes((p) => {
    const test = p[openId]
    return test ? { ...p, [openId]: test.busy ? { ...test, left: true } : null } : p
  }), [openId])

  useEffect(() => {
    if (!active) return
    loadRoster(false); loadSetup()
  }, [active])  // eslint-disable-line
  const settledRef = useRef(firstRun.settledSeq)
  useEffect(() => {
    if (firstRun.settledSeq === settledRef.current) return
    settledRef.current = firstRun.settledSeq
    loadSetup()
  }, [firstRun.settledSeq])  // eslint-disable-line react-hooks/exhaustive-deps

  // Rescan this computer(S19) — 사람이 누르는 자동 등록. 앱이 열릴 때의 자동 등록과 같은 길이고 그 뒤 로스터 → 에이전트 상태 → 막힌 것을 다시 읽는다.
  // 자동으로는 절대 부르지 않는다 — 자동 등록은 앱이 열릴 때의 한 번뿐이다(D110, auto-register.spec 이 앱 수명당 POST 한 번을 잰다)
  const rescan = async () => {
    if (searching) return
    setAdopting(true)
    let line
    try { line = rescanLine(await api.adoptAllAgents(), cardName) }
    catch (e) { line = { text: failedLine(e?.message), tone: 'err' } }
    try {
      await loadRoster()
      if (!providersOpen) refreshStatus(undefined, { fresh: true })
      hubEntry?.reload()
      await loadSetup()
    } finally { setAdopting(false) }
    setToast(line)
  }

  // Chat 이 연 로그인 `{ id, done }` - 확인되고 카드가 접히면 하던 대화로 돌아간다. 취소했거나 다른 자리로 옮긴 사람은 데려가지 않는다
  const fromChatRef = useRef(null)
  const visibleRef = useRef(visible)
  visibleRef.current = visible
  // 로그인 - 그 에이전트를 고르고 상세 안의 로그인 카드를 연다(D699 1). 세션은 카드가 만들고, 오류도 카드 안에 보인다
  const login = async (id, name = null, { fromChat = false } = {}) => {
    if (selection?.kind !== 'agent' || selection.id !== id) {
      if (!(await select({ kind: 'agent', id }))) return
    }
    if (loginPane && loginPane.agentId !== id) loginExited(loginPane.agentId, false)
    const agent = (roster || []).find((a) => a.id === id)
    fromChatRef.current = fromChat ? { id, done: false } : null
    setLoginPane({ agentId: id, title: agent ? cardName(agent) : agentOuterName(displayName(name), id) })
  }
  // Chat 의 `Sign in` - 그 상세가 열리고 로그인할 수 있는 등록인 것을 알면 카드를 한 번 연다. 그 전에 상세를 떠나면 버린다
  const signInAsk = useRef(null)
  const canSignIn = statuses[openId]?.login_available === true
  useEffect(() => { signInAsk.current = signInRequest }, [signInRequest])
  useEffect(() => () => { if (signInAsk.current?.id === openId) signInAsk.current = null }, [openId])
  useEffect(() => {
    if (!canSignIn || signInAsk.current?.id !== openId) return
    signInAsk.current = null
    login(openId, null, { fromChat: true })
  }, [signInRequest, openId, canSignIn])  // eslint-disable-line react-hooks/exhaustive-deps
  // Chat 의 `Update` - 상세가 펴면 거두고, 그 전에 상세를 떠나도 버린다
  const [updateAsk, setUpdateAsk] = useState(null)
  useEffect(() => { setUpdateAsk(updateRequest) }, [updateRequest])
  useEffect(() => () => setUpdateAsk((ask) => (ask?.id === openId ? null : ask)), [openId])
  const loginExited = (agentId, exited = true) => {
    loginWatch.refresh(agentId, { fresh: true })
    loginWatch.settle(agentId, { exited })
  }
  const closeLogin = () => {
    const p = loginPane
    setLoginPane(null)
    if (p && loginWatch.watchIds.includes(p.agentId)) loginExited(p.agentId, false)
    const chat = fromChatRef.current
    fromChatRef.current = null
    if (p && chat?.id === p.agentId && chat.done && visibleRef.current) onOpenChat?.()
  }
  // 다른 항목 · 홈으로 옮겨 카드가 내려가면 세션은 다시 열지 않고 부모의 결과 정산을 남긴다.
  const prevSelectionRef = useRef(selection)
  useEffect(() => {
    const prev = prevSelectionRef.current
    prevSelectionRef.current = selection
    if (!loginPane) return
    if (selection?.kind === 'agent' && selection.id === loginPane.agentId) return
    if (prev?.kind === 'agent' && prev.id === loginPane.agentId) {
      const p = loginPane
      setLoginPane(null)
      if (loginWatch.watchIds.includes(p.agentId)) loginExited(p.agentId, false)
    }
  }, [selection?.kind, selection?.id])  // eslint-disable-line react-hooks/exhaustive-deps
  const afterChange = () => { loadRoster(); refreshStatus() }
  const openTerminal = (a) => setTerminal({ harnessId: a.engine?.harness_id || null, agentId: a.id, title: cardName(a) })
  const closeTerminal = () => {
    const t = terminal
    setTerminal(null)
    if (t?.agentId) refreshStatus(t.agentId)
  }
  const hasTerminal = (a) => !API_RUNTIMES.has(a.runtime) && a.runtime !== 'dsh' && statuses[a.id]?.terminal !== false

  // Chat 에서 켜고 끄기 - 특화 에이전트는 엔진 목록의 그 줄이다(기본 공급자의 엔진 instance 스위치는 Providers 의 Chat settings… 가 쥔다)
  const inChatOf = (a) => {
    const row = engineRow(a.id)
    return row ? { on: row.enabled === true, set: (next) => api.engine.setAgent(a.id, { enabled: next }).then(() => refreshEngineAgents()) } : null
  }
  const toggleChat = (a, next) => {
    const sw = inChatOf(a)
    if (!sw) return
    sw.set(next).catch((e) => setToast({ text: chatChangeFailedLine(e?.message), tone: 'err' }))
  }

  // 방금 만든 에이전트(lib/justAdded.js) - 로스터에 그 편이 생기면 그 상세를 열고 토스트 한 줄(seq 마다 한 번)과 홈의 그 카드에 파란 고리가 서고, 2초 뒤 신호를 거둔다
  const added = useJustAdded()
  const addedRow = active && added && isFresh(added) ? (roster || []).find((a) => a.id === added.id) || null : null
  const highlightId = addedRow ? addedRow.id : null
  const toastedSeqRef = useRef(0)
  useEffect(() => {
    if (!active || !added) return
    if (!isFresh(added)) { clearJustAdded(added.seq); return }
    if (!addedRow) return
    if (toastedSeqRef.current !== added.seq) {
      toastedSeqRef.current = added.seq
      const line = addedMessage(cardName(addedRow))
      if (line) setToast((shown) => (shown?.tone === 'err' ? shown : line))
      onSelect({ kind: 'agent', id: addedRow.id })
    }
    Array.from(document.querySelectorAll('[data-agent-row]')).find((el) => el.dataset.agentRow === addedRow.id)?.scrollIntoView({ block: 'nearest' })
  }, [added, addedRow, active])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!highlightId) return undefined
    const seq = added.seq
    const timer = setTimeout(() => clearJustAdded(seq), HIGHLIGHT_MS)
    return () => clearTimeout(timer)
  }, [highlightId, added?.seq])  // eslint-disable-line react-hooks/exhaustive-deps

  // 방금 만든 에이전트를 여는 신호(lib/agentFocus.js) - 로스터에 그 편이 서야 고른다(아직 없으면 기다리고 낡은 신호는 거둔다)
  const focus = useAgentFocus()
  useEffect(() => {
    if (!focus) return
    if (!isFreshFocus(focus)) { clearAgentFocus(focus.seq); return }
    if (!(roster || []).some((a) => a.id === focus.id)) return
    clearAgentFocus(focus.seq)
    select({ kind: 'agent', id: focus.id })
  }, [focus, roster])  // eslint-disable-line react-hooks/exhaustive-deps

  // ⌘K 의 New agent - 엔진이 구성된 판이면 창을, 구성되지 않은 판이면 Advanced agent setup 을 연다. Agent Hub 를 처음 열 때 이미 올라온 요청도 놓치지 않는다.
  // 이 PC 의 모델을 고르고 온 청(Labs 의 Make agent)은 엔진을 기다리지 않는다 - 그 창은 엔진이 없어도 선다
  const seenNewAgent = useRef(null)
  useEffect(() => {
    if (!newAgentRequest || newAgentRequest === seenNewAgent.current) return
    const { localModel } = newAgentRequest
    if (!localModel && (engineStatus.phase === 'idle' || engineStatus.phase === 'loading')) return
    seenNewAgent.current = newAgentRequest
    if (localModel) setCreating({ localModel })
    else if (engineOn) {
      if (isAssistedCreateAvailable()) setAssistedAgent({ baseAgent: null })
      else setCreating({ baseAgent: null })
    } else select({ kind: 'advanced', id: null })
  }, [newAgentRequest, engineOn, engineStatus.phase])  // eslint-disable-line react-hooks/exhaustive-deps

  // ── 홈의 카드 ───────────────────────────────────────────────────
  const needle = query.trim().toLowerCase()
  const matches = (...names) => !needle || names.some((n) => String(n || '').toLowerCase().includes(needle))
  const chatOpen = (a) => chatEntry(engineStatus, engineAgents, a.id, a, enginesData ? chatEngineOf(enginesData, a.id) : null).open
  // 기본 공급자(Claude · Codex CLI)에서 특화 에이전트를 바로 만든다 - 그 상세의 New specialized 가 쓴다(D705 - 기본 공급자의 상세는 Providers 가 연다)
  const canCreateSpecializedFrom = (a) => Boolean(
    engineOn && a && isBaseProvider(a) && a.runtime === 'cli' && BASE_HARNESSES.includes(a.harness_id) && a.enabled !== false
  )
  const rowMenu = (a) => {
    const st = statuses[a.id]
    const testing = Boolean(probes[a.id]?.busy)
    const sw = inChatOf(a)
    const removal = removePlan(a)
    return [
      onOpenChat && chatOpen(a) && { id: 'chat', label: 'Chat', onSelect: () => onOpenChat(a.id) },
      canCreateSpecializedFrom(a) && { id: 'new-specialized', label: 'New specialized agent…', onSelect: () => openNewAgent(a.id) },
      canProbe(a) && { id: 'test', label: testing ? 'Testing…' : 'Test connection', disabled: testing, onSelect: async () => { if (await select({ kind: 'agent', id: a.id })) probe(a.id) } },
      st?.login_available && { id: 'signin', label: st.logged_in === false ? 'Sign in' : 'Sign in again', onSelect: () => login(a.id) },
      sw && { type: 'sep' },
      sw && (sw.on
        ? { id: 'chat-off', label: 'Turn off in Chat', onSelect: () => toggleChat(a, false) }
        : { id: 'chat-on', label: 'Turn on in Chat', onSelect: () => toggleChat(a, true) }),
      removal.allowed && { type: 'sep' },
      removal.allowed && { id: 'remove', label: 'Remove agent', danger: true,
        onSelect: async () => { if (await select({ kind: 'agent', id: a.id })) setRemoveAsk((r) => ({ id: a.id, n: r.n + 1 })) } },
    ].filter(Boolean)
  }

  // 특화 에이전트 하나의 카드
  const rosterCard = (a) => {
    const st = statuses[a.id]
    const state = cardState(a.id, st, activityOf(activity, a.id), undefined, usageAccountOf(a.id))
    const { harness, model } = agentRuns(a, registry?.models, engineRow(a.id))
    const sw = inChatOf(a)
    const fresh = highlightId === a.id
    const review = isOff(a) && (
      <button type="button" className="link-btn pointer-events-auto text-xs" title={REVIEW_TITLE} data-testid={`agent-off-${a.id}`}
        onClick={() => select({ kind: 'agent', id: a.id })}>Review</button>
    )
    return (
      <HubCard key={a.id} className="agent-card" highlight={fresh} testId={`agent-row-${a.id}`} buttonTestId={`agent-open-${a.id}`}
        data-agent-id={a.id} data-agent-row={a.id} data-hub-item={`agent:${a.id}`} data-just-added={fresh ? 'true' : undefined} data-status={st?.status || undefined}
        face={<AgentAvatar agent={a} size={HUB_FACE} />} title={cardName(a)} subtitle={runsLine(a, { harness, model })}
        state={review || state?.el} titleAttr={cardTip(cardName(a), harness, model, state?.label, sw && !sw.on ? 'Off in Chat' : '')}
        onClick={() => select({ kind: 'agent', id: a.id })} menuItems={rowMenu(a)} menuLabel="More actions" />
    )
  }
  const changeEngine = (instanceId, on) => api.engine.setEngine(instanceId, on).then(setChatEngines).catch((e) => setToast({ text: chatChangeFailedLine(e?.message), tone: 'err' }))

  // 기본 공급자(서버가 `base` 로 표시한 편)와 Chat 만 아는 엔진 전용 에이전트는 카드가 없다(D769) - Providers 가 보이고, 그 줄에서 상세를 연다
  const inChatEngine = (a) => Boolean(enginesData && chatEngineOf(enginesData, a.id)?.engine)
  const baseOrder = dedupeHermesBaseAgents(
    (roster || []).filter((a) => isBaseProvider(a)).sort((a, b) => Number(inChatEngine(b)) - Number(inChatEngine(a))),
    { nameOf: cardName, inChat: inChatEngine },
  )
  const baseHermesNames = new Set(baseOrder.filter(isHermesRosterAgent).map((a) => String(cardName(a) || '').trim().toLowerCase()).filter(Boolean))
  const specialized = dedupeHermesBaseAgents(
    (roster || []).filter((a) => !isBaseProvider(a)),
    { nameOf: cardName, inChat: inChatEngine, excludeNames: baseHermesNames },
  )

  // Agents - Del(어시스턴트 확장의 슬롯)과 특화 에이전트. Del 의 얼굴은 플랫폼 ∇ 마크다(AgentAvatar 가 슬롯 id 를 BrandMark 로 보낸다)
  const agentRows = []
  if (hubEntry?.listed && hubSlot && matches(hubSlot.card.name, 'Design assistant')) {
    const state = hubEntry.off ? { label: 'Off', el: <StateWord data-testid="del-off">Off</StateWord> } : cardState(hubSlot.id, null, null, hubEntry.readiness)
    agentRows.push(
      <HubCard key="hub-entry" testId={hubSlot.card.testId} className={hubSlot.card.className} data-agent-id={hubSlot.id} data-hub-item={`del:${hubSlot.id}`}
        face={<AgentAvatar agentRef={hubSlot.id} size={HUB_FACE} />} title={hubSlot.card.name}
        state={state?.el} titleAttr={cardTip(hubSlot.card.title || hubSlot.card.name, state?.label)}
        onClick={() => select({ kind: 'del', id: hubSlot.id })} buttonTestId="del-row-open" />,
    )
  }
  for (const a of specialized) if (matches(cardName(a), a.id)) agentRows.push(rosterCard(a))

  // Personal Agents - 클라우드 서비스(Grok Bot · dot · Muse)와 하네스 개인 에이전트. 클라우드 서비스의 카드는 연결 창(PersonalConnect)을 열고,
  // 그 상세(PersonalAgentDetail - 활동 · 권한 · 대화)는 카드의 ⋯ › Open agent page 가 연다. 캐릭터는 배경 없이 봇 얼굴과 같은 크기로 선다. 아직 잇지 않은 것은 흐리게 서고 둘째 줄이
  // `Connect` 다. 이은 것의 둘째 줄은 계정의 이름표, 제 이름으로 선 봇의 앱, `Connected` 가운데 먼저 있는 것이다(D873)
  const hasHermesPersonal = personalShown.some((entry) => entry.row?.service === 'hermes' || entry.key === 'hermes')
  const personalRows = personalShown.filter((entry) => matches(personalName(entry), entry.card.kind, entry.service?.maker, entry.pcCaller?.account_label, connections.connections?.[entry.key]?.account_label)).map((entry) => {
    const account = personalAccountSubtitle(entry, connections, personalShown)
    const accountText = account ? agentOuterName(account, '') : ''
    const subtitle = accountText || appBehindName(entry)
    const displayEntry = entry.row || entry.pcCaller ? entry : { ...entry, connectionService: connections.connections?.[entry.key]?.service }
    const { lamp, lastContactAt } = entry.card
    const quiet = lamp.tone === 'unknown'
    const contact = contactWord(lastContactAt)
    const word = quiet ? offWord(entry) : lamp.tone === 'warn' ? lamp.label : contact
    const tipState = quiet ? stateWord(entry) : lamp.tone === 'warn' ? lamp.label : contact
    const stateEl = !word ? null : accountText && !quiet && lamp.tone !== 'warn' ? (
      <span className="inline-flex items-center gap-1 min-w-0 max-w-full">
        <span className="truncate" data-testid="hub-card-subtitle">{accountText}</span>
        <span aria-hidden="true">·</span>
        <StateWord tone="idle" className="shrink-0" data-testid="personal-agent-state">{word}</StateWord>
      </span>
    ) : (
      <StateWord tone={quiet ? 'idle' : lamp.tone === 'warn' ? 'warn' : 'idle'} className={word === CONNECT ? 'text-blue' : ''} data-testid="personal-agent-state">{word}</StateWord>
    )
    return (
      <HubCard key={entry.key} testId="personal-agent-card" data-personal-agent={entry.card.key} data-status={entry.card.state} data-hub-item={`personal:${entry.key}`}
        face={<PersonalFace entry={displayEntry} size={HUB_FACE} />} title={personalName(entry)} subtitle={subtitle}
        label={account && subtitle ? `${personalName(entry)} (${subtitle})` : personalName(entry)} quiet={quiet}
        state={stateEl}
        titleAttr={cardTip(personalName(entry), subtitle || 'Bot', tipState)}
        menuItems={entry.service ? [
          { id: 'connect', label: lamp.on ? 'Connection setup…' : 'Connect…', onSelect: () => setConnecting(entry.service.id) },
          { id: 'agent-page', label: 'Open agent page', testId: `personal-agent-open-${entry.card.key}`, onSelect: () => select({ kind: 'personal', id: entry.key }) },
        ] : null}
        menuLabel="More actions" onClick={() => (entry.service ? setConnecting(entry.service.id) : select({ kind: 'personal', id: entry.key }))} />
    )
  })
  if (personalOn && !hasHermesPersonal && hermesConnect?.installed === true && matches('Hermes', 'Personal agent')) {
    personalRows.push(
      <HubCard key="hermes-local" testId="personal-agent-card" data-personal-agent="hermes" data-status="not_connected" data-hub-item="personal:hermes"
        face={<PersonalHarnessFace agentRef="hermes" size={HUB_FACE} />} title="Hermes" quiet state={<StateWord className="text-blue" data-testid="personal-agent-state">{CONNECT}</StateWord>}
        titleAttr={cardTip('Hermes', 'Personal agent', 'Not connected')}
        menuItems={[{ id: 'connect', label: 'Connect…', onSelect: () => setHermesConnectOpen(true) }]}
        menuLabel="More actions" onClick={() => setHermesConnectOpen(true)} />,
    )
  }

  // ── 연 항목의 상세 ─────────────────────────────────────────────
  const opened = selection?.kind === 'agent' ? (roster || []).find((a) => a.id === selection.id) || null : null
  const openedPersonal = selection?.kind === 'personal' ? personalList.find((e) => e.key === selection.id) || null : null
  const openedEngine = selection?.kind === 'engine' ? engineOnly.find((e) => e.instanceId === selection.id) || null : null
  const back = onBack || (() => select(null))
  let detail = null
  if (selection?.kind === 'del' && hubSlot && hubEntry?.listed) {
    const HubDetail = hubSlot.Detail
    // 엔진에 맡기는 것은 로스터 id 다(엔진이 `nabla-<id>` 를 짓는다) - `nabla-del` 을 넘기면 엔진이 없는 `nabla-nabla-del` 을 찾다 멈춘다.
    // 단추는 엔진 목록의 Del 줄이 Chat 에 있다고 말할 때만 선다(다른 에이전트의 Chat 과 같은 규칙)
    const delChat = chatEntry(engineStatus, engineAgents, hubSlot.id)
    detail = <HubDetail entry={hubEntry} onBack={back} usage={cardUsage(usageById.get(hubSlot.id))} onDirtyChange={noteDetailDirty}
      onChat={onOpenChat && delChat.open ? () => onOpenChat(hubSlot.id) : null} />
  } else if (opened) {
    const signInCard = loginPane?.agentId === opened.id ? (
      <SignInCard key={`login:${opened.id}`} agentId={opened.id} name={loginPane.title} status={statuses[opened.id]}
        onStarted={() => loginWatch.begin(opened.id, { context: { surface: 'detail' }, signedInAtStart: statuses[opened.id]?.logged_in === true })} onExited={() => loginExited(opened.id)}
        onSignedIn={() => { setToast(`Signed in to ${cardName(opened)}`); if (fromChatRef.current?.id === opened.id) fromChatRef.current.done = true }}
        onDone={closeLogin} />
    ) : null
    const openedKey = appsKey({ kind: 'agent', id: opened.id })
    detail = (
      <AgentHubDetail key={opened.id} agent={opened} active={active} onBack={back}
        appsRequest={appsAsk.key === openedKey ? appsAsk.n : 0} onAppsHandled={appsHandled(openedKey)}
        removeRequest={removeAsk.id === opened.id ? removeAsk.n : 0}
        onRemoveHandled={() => setRemoveAsk((r) => (r.id === opened.id ? { id: null, n: r.n } : r))}
        updateRequest={updateAsk?.id === opened.id} onUpdateHandled={() => setUpdateAsk(null)} onBackToChat={onOpenChat ? () => onOpenChat() : null}
        roster={roster || []} statuses={statuses}
        status={statuses[opened.id] || null} probe={probes[opened.id] || null} usage={cardUsage(usageById.get(opened.id))} account={usageAccountOf(opened.id)}
        onProbe={canProbe(opened) ? () => probe(opened.id) : null} onCloseProbe={() => setProbes((p) => ({ ...p, [opened.id]: null }))}
        onDirtyChange={noteDetailDirty}
        onChat={onOpenChat ? () => onOpenChat(opened.id) : null}
        onOpenAgent={(id) => select({ kind: 'agent', id })}
        onCreateSpecialized={canCreateSpecializedFrom(opened) ? () => openNewAgent(opened.id) : null}
        onSignIn={statuses[opened.id]?.login_available ? () => login(opened.id) : null} signInCard={signInCard}
        onOpenTerminal={hasTerminal(opened) ? () => openTerminal(opened) : null}
        onStatusChanged={() => refreshStatus(opened.id)} onChanged={afterChange}
        onRemoved={() => onSelect(null)}
        models={registry?.models || []} onOpenSkills={onOpenSkills} onOpenStudio={onOpenStudio} onOpenLabs={onOpenLabs} onOpenAutomations={onOpenAutomations ? () => onOpenAutomations(opened.id) : null} />
    )
  } else if (openedEngine) {
    detail = <EngineAgentDetail key={openedEngine.instanceId} engine={openedEngine} listing={engineListing} onBack={back} />
  } else if (openedPersonal) {
    const openedKey = appsKey({ kind: 'personal', id: openedPersonal.key })
    detail = (
      <PersonalAgentDetail key={openedPersonal.key} entry={openedPersonal} live={connections} roster={roster || []}
        appsRequest={appsAsk.key === openedKey ? appsAsk.n : 0} onAppsHandled={appsHandled(openedKey)}
        active={active} onBack={back} onOpenConnect={openedPersonal.service ? () => setConnecting(openedPersonal.service.id) : null}
        onRemoved={() => { onSelect(null); refreshPersonalAgents(); connections.refresh() }}
        onOpenAgent={(id) => select({ kind: 'agent', id })} />
    )
  } else if (selection?.kind === 'hermes') {
    detail = <HermesImport active={active} onOpenRun={onOpenRun} onBack={() => { back(); loadRoster() }} />
  }

  // ── Providers 의 띠 · 앱 신호의 첫 에이전트 ──────────────────────
  const problems = setupProblems(setup, roster)

  // ⌘K 의 Apps(App 의 `appsRequest` - 옛 Apps 탭) - 연 에이전트 · 개인 에이전트 상세는 그대로 두고 그 앱 자리를 편다. 그 밖(홈 · 다른 보기)이면 첫 에이전트를 연다 -
  // 특화 에이전트가 먼저이고 없으면 첫 기본 공급자다(Del 상세는 이 청을 받지 않는다). 청은 그 상세에 건 표(`appsAsk`)라 방금 선 상세도 마운트에서 받고, 받은 뒤
  // 거둔다(`onAppsHandled`) - 같은 상세를 나중에 다시 열어도 다시 펴지 않는다. 로스터를 읽기 전에 온 청(처음 여는 Agent Hub)은 읽은 뒤에 연다
  const appsTarget = specialized[0] || baseOrder[0] || null
  useEffect(() => {
    if (!appsRequest || appsRequest === seenAppsRequest.current) return
    const open = selection?.kind === 'agent' || selection?.kind === 'personal'
    if (!open && roster === null) return
    seenAppsRequest.current = appsRequest
    if (open) { askApps(selection); return }
    if (!appsTarget) return
    const next = { kind: 'agent', id: appsTarget.id }
    select(next).then((ok) => { if (ok) askApps(next) })
  }, [appsRequest, roster === null])  // eslint-disable-line react-hooks/exhaustive-deps
  // 특화 에이전트가 하나도 없는 Agents 묶음의 한 줄 - 이어진 공급자가 있으면 No custom agents yet, 없으면 No providers connected 다. 상태를 다 읽기 전에는 서지 않는다
  // Remove from Nabla 가 끈 등록은 이어진 공급자가 아니다 - CLI 는 로그인된 채라 상태만 보면 이어진 것으로 읽힌다(마지막 공급자를 끄면 No providers connected 다)
  const bases = (roster || []).filter((a) => isBaseProvider(a) && a.enabled !== false)
  const engineKnown = engineStatus.phase !== 'idle' && engineStatus.phase !== 'loading'
  const agentsEmpty = roster === null || err || needle || specialized.length ? null
    : bases.some((a) => isReady(statuses[a.id])) ? (engineKnown ? (engineOn ? AGENTS_EMPTY.create : AGENTS_EMPTY.noChat) : null)
      : bases.every((a) => statuses[a.id] !== undefined) ? AGENTS_EMPTY.connect : null
  // 연 Del 이 카드에서 빠졌다(로그아웃 - D707 의 문이 서버의 답으로 닫혔다). `listed: false` 만으로는 비우지 않는다 - 설정을 읽기 전(앱을 연 처음)과, 로그인 · 다시 받기가
  // 새 답 전에 문을 잠깐 닫는 사이(`refreshFeatures` 의 FAIL_CLOSED)에도 거짓이다. 서버가 정말 닫았다고 답했을 때(`settledFeature` 가 false)만이다 - 다시 받는 중에
  // 이 화면이 새로 서도(null) 연 Del 상세를 지키고, 로그아웃하면 홈으로 돌린다
  const [delAnswer, setDelAnswer] = useState(() => settledFeature('del'))
  useEffect(() => onSettingsSync(() => setDelAnswer(settledFeature('del'))), [])
  const delGone = selection?.kind === 'del' && !hubEntry?.listed && (!hubSlot || delAnswer === false)
  // 연 에이전트 · 엔진 전용 에이전트 · 개인 에이전트가 사라졌다(지웠다 · 다른 창) - 고르기를 비워 홈으로 돌린다. 홈으로 가는 길은 Back 하나라 빈 보기에 남기지 않는다
  const gone = (selection?.kind === 'agent' && roster !== null && !opened) || (selection?.kind === 'engine' && enginesData && !openedEngine)
    || (selection?.kind === 'personal' && personalSettled && connections.loaded && !openedPersonal) || delGone
  useEffect(() => { if (gone) onSelect(null, { reveal: false }) }, [gone])  // eslint-disable-line react-hooks/exhaustive-deps

  const overlays = (
    <>
      {assistedAgent && engineOn && (
        <CreateWithAgentDialog
          kind="agent"
          context={assistedAgent.baseAgent ? { baseAgentName: cardName((roster || []).find((a) => a.id === assistedAgent.baseAgent)) } : null}
          onClose={() => setAssistedAgent(null)}
          manualLimit={SOUL_LIMIT}
          onManual={(instructions) => setCreating({ baseAgent: assistedAgent.baseAgent, words: instructions ? { instructions } : undefined })}
        />
      )}
      {creating && (engineOn || creating.localModel) && (
        <NewAgentDialog roster={roster || []} models={registry?.models || []} statuses={statuses}
          initialWords={creating.words} initialBaseAgent={creating.baseAgent || null} initialLocalModel={creating.localModel || null}
          onClose={() => setCreating(null)} onConnectProviders={(dialogDirty, computer, pane) => select({ kind: 'providers', id: computer ? null : pane || ADD, computer }, { extraDirty: dialogDirty })}
          onCreatedThere={({ id, name, host }) => {
            // 다른 컴퓨터의 에이전트는 이 목록에 없다 - 어디에 생겼는지 말하고, 그 컴퓨터의 대화로 가는 길을 둔다
            setCreating(null)
            setToast({ text: `Created ${name} on ${host.label}`, action: host.environmentId && { label: 'Chat', testId: 'created-there-chat', onClick: () => { closeToast(); onOpenChat(id, { environmentId: host.environmentId }) } } })
          }}
          onCreated={async (id, pictureProblem) => {
            setCreating(null)
            // 새 편과 그 엔진 줄을 함께 읽은 뒤에 고른다 - 상세가 엔진 칸 없이 먼저 서지 않게
            await Promise.all([loadRoster(true), refreshEngineAgents().catch(() => {})])
            if (pictureProblem) setToast({ text: pictureProblem, tone: 'err' })
            if (id) {
              refreshStatus(id, { fresh: true })
              announceAdded(id)
              requestAgentFocus(id)
            } else {
              refreshStatus()
            }
          }} />
      )}
      {registry_ && (
        <EngineSetupDialog key="add" instanceId="add" title="Add an agent" engine={null} listing={engineListing} onClose={() => setRegistry_(false)} />
      )}
      {connecting && CLOUD_BY_ID[connecting] && (
        <PersonalConnect key={connecting} service={CLOUD_BY_ID[connecting]} live={connections}
          row={(personal.rows || []).find((r) => r.connection === CLOUD_BY_ID[connecting].connection) || null} rowKnown={personalKnown} rowSettled={personalSettled}
          onClose={() => setConnecting(null)} />
      )}
      {hermesConnectOpen && (
        <HermesConnectModal
          initialStatus={hermesConnect}
          onConnected={(next) => {
            setHermesConnect(next)
            setToast('Connected Hermes')
            refreshPersonalAgents()
            connections.refresh()
            afterChange()
          }}
          onDisconnected={(next) => {
            setHermesConnect(next)
            setToast('Disconnected Hermes')
            refreshPersonalAgents()
            connections.refresh()
            afterChange()
          }}
          onStatusChange={setHermesConnect}
          onClose={() => setHermesConnectOpen(false)}
        />
      )}
      {terminal && (
        <TerminalPane key={terminal.harnessId || terminal.agentId || 'agent'} {...terminal} portal onClose={closeTerminal} />
      )}
      <Toast message={duplicateToast ? (visible ? duplicateToast.toast : null) : toast} action={duplicateToast ? null : toast?.action}
        onClose={() => duplicateToast ? loginWatch.dismiss(duplicateToast.agentId) : closeToast()} />
      {askLayer}
    </>
  )

  return layout({
    agentRows, personalRows, detail, overlays,
    loading: roster === null && !err, error: err, retry: () => loadRoster(),
    problems,
    rosterIds: ids, personalOn: personalOn && (personalList.length > 0 || personalRows.length > 0), personalReady, engineOn, agentsEmpty,
    guard, isDirty: () => detailDirty.current, clearDirty: () => { detailDirty.current = false }, searching,
    actions: {
      rescan, newAgent: openNewAgent, makeAgent: (model) => setCreating({ localModel: model.ref }),
      fromRegistry: () => setRegistry_(true),
      afterChange,
      refreshSetup: loadSetup,
    },
  })
}
