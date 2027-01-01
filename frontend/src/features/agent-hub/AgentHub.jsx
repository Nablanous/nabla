// Agent Hub(D224 · WP02 → D699 → D708) — 탭 id 는 `agents` 그대로다. 처음 화면은 전체 폭 카드 격자 홈이다(D708 - D699 의 사이드바 틀을 갈음한다): 머리(`Agent Hub` · 찾기 ·
// `Providers` · `+ New agent` · ⋯) 아래 Agents(Del 과 특화 에이전트 - 기본 공급자는 Providers 에만 선다, D769) · Agent Teams · 연결된 것이 있을 때
// Personal Agents 의 카드 격자가 선다(D769 - 카드는 판 없이 얼굴과 이름, 그 아래 하네스와 모델뿐이다, HubCards.jsx). 카드 · Providers · Advanced agent setup · Hermes 가져오기는 그 보기를 전체 화면에 열고, 보기 머리의 Back(`Back to Agent Hub`)이
// 미저장 확인(`confirmLeave` - Discard unsaved changes?)을 지나 홈으로 돌아온다.
// 연 것은 하나다 - `null`(홈) 또는 `{ kind: 'providers' | 'agent' | 'del' | 'engine' | 'personal' | 'team' | 'advanced' | 'hermes', id }`. 기억하지 않는다 - Agent Hub 를 새로
// 띄우면 홈이다(D699 의 `nabla.agentHub.selection` 은 다시 읽지 않는다). 연 것을 바꾸는 길은 모두 그 미저장 확인을 지난다.
// App 의 신호: agentsRequest → 홈(Agents 로) · homeRequest `{ nonce, ask }` → 다른 탭 · 화면에서 돌아온 홈(D746 - 초점은 옮기지 않는다) · agentOpen → 그 에이전트 ·
// teamsRequest `{ id, nonce }` → 그 팀(id 가 없으면 홈의 Agent Teams) ·
// setupRequest → Providers · newAgentRequest → New agent 창. appsRequest(⌘K 의 Apps)는 Agents 가 받는다 - 연 상세 또는 첫 에이전트의 앱 자리다.
// Agent Teams 에는 만들어 둔 팀 아래에 Nabla 가 준비한 팀의 선반(ReadyTeams.jsx, D812)이 선다 - 팀이 없으면 펴져 있고, 있으면 내 팀 아래의 Ready-made 제목을 눌러 편다.
// 데이터 · 로그인 · 측정 · 에이전트 상세는 Agents(tabs/Agents.jsx)가 쥐고 이 파일은 틀과 팀 묶음 · 머리 메뉴를 쥔다. Del 은 어시스턴트 확장의 슬롯으로만 안다(D663 - 이름으로
// import 하지 않는다). 팀의 상세는 Agent Teams 화면(tabs/Team.jsx)이 그린다 - 마지막으로 연 팀(`keptTeam`)는 홈 · 다른 보기로 가도 숨긴 채 남아 돌던 run 관전 ·
// Run with team 의 초안 · 가져오기 창이 그대로다(그 팀을 지우면 거둔다).
// 초점(useFocusHandoff): 연 보기는 그 제목(`.pane-title[tabindex="-1"]`)이, 홈으로 돌아오면 연 카드가(머리 ⋯ 가 연 보기면 ⋯ 가) 받는다 - 누른 카드 · Back 이 DOM 에서
// 빠져도 BODY 로 떨어지지 않는다. 홈은 돌아올 때 새로 그려지므로 떠날 때의 스크롤을 되돌리고 연 카드가 보이게 한다(초점은 스크롤하지 않는다).
import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api, apiFetch, detailText } from '../../api.js'
import Agents, { preloadAgentsExtras } from '../../tabs/Agents.jsx'
import Team, { TeamForm, preloadTeamExtras } from '../../tabs/Team.jsx'
import { teamRunWhyNot } from '../../components/team/teamRunWhyNot.js'
import { HUB_CARD_GRID, HUB_FACE, HubCard, HubCardSkeletons, HubGrid } from './HubCards.jsx'
import { readyTeamCards, useReadyTeams } from './ReadyTeams.jsx'
import CreateAgent from '../../components/studio/CreateAgent.jsx'
import TeamIcon from '../../components/cards/TeamIcon.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import IconButton from '../../components/IconButton.jsx'
import StateWord from '../../components/StateWord.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import SearchField from '../../components/SearchField.jsx'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import Toast from '../../components/Toast.jsx'
import { isAssistedCreateAvailable } from '../chat/assistedCreateHandoff.js'
import { useAsk } from '../../components/AskBox.jsx'
import { IconArrowLeft, IconChevronDown, IconFlask, IconFork, IconLayers, IconPencil, IconPlug, IconPlus, IconSearch, IconTrash, IconUpload, IconX } from '../../components/icons.jsx'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { lazyComponent, onLazyComponentReady } from '../../lib/lazyComponent.jsx'
import { useAssistedCreateAvailable } from '../../lib/useAssistedCreateAvailable.js'
import { refreshRegistry, refreshTeams, useLiveTeams, useLiveRegistry } from '../../lib/liveData.js'
import { teamModeLabel } from '../../lib/orchestration.js'
import { isHiddenGroup } from '../../lib/groups.js'
import { displayName, statusLabel } from '../../lib/format.js'
import { stateTone } from '../../lib/statusStyle.js'
import { agentOuterName } from '../../lib/agentCard.js'
import { studioError } from '../../lib/studioError.js'
import { DirtyScope, createDirtyScope } from '../../lib/useDirtyGuard.js'
import { PaneShown, Shown } from '../../lib/paneShown.js'
import { useLoginWatch } from '../../lib/useLoginPane.js'
import { refreshChatEngines } from '../engine-chat/engineStatus.js'
import { confirmAgentLogin } from '../engine-chat/placeOpener.js'
import { useFocusHandoff } from '../marketplace/useFocusHandoff.js'
import { lastRunsByTeam, teamFaces } from './teamCard.js'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { useConnectHosts } from '../../lib/connectHosts.js'
import AssistantAccess from './AssistantAccess.jsx'
import OtherHub from './OtherHub.jsx'
import HostSelector from '../../components/ui/HostSelector.jsx'
import { Notice } from '../../components/ui/index.js'
import { orphanNoticeTitle } from '../accounts/accountDependencyModel.js'
import { useAccountOrphans } from '../accounts/useAccountOrphans.js'
import NewerModelsNotice from './NewerModels.jsx'

// 카드가 말하는 마지막 run - 도는 중 · 사람을 기다림 · 실패다. 잘 끝났거나 사람이 멈춘 run 은 말하지 않는다
const TEAM_SAYS = new Set(['live', 'waiting', 'err'])

const teamName = (s) => displayName(s.meta.name) || s.meta.id
// 연 항목의 열쇠 - 홈의 카드 · 단추가 같은 값을 `data-hub-item` 으로 단다(홈으로 돌아오면 초점이 그 자리로 간다)
const itemKey = (sel) => (sel ? (sel.id ? `${sel.kind}:${sel.id}` : sel.kind) : null)
// 머리 ⋯ 메뉴가 여는 보기 - 그 보기에서 돌아오면 초점은 ⋯ 로 간다(홈에 그 보기의 카드가 없다)
const MENU_VIEWS = new Set(['advanced', 'hermes'])
const hubItem = (root, key) => [...root.querySelectorAll('[data-hub-item]')].find((el) => el.dataset.hubItem === key) || null

// 연 상세가 로스터를 기다리는 자리(D705) - 누른 카드 · 메뉴가 빠져도 초점이 BODY 로 떨어지지 않게 이 제목이 받는다(useFocusHandoff 의 도착지 · 안전망이
// 같은 `.pane-title[tabindex="-1"]` 를 찾는다). 상세가 서면 이 제목이 빠지고 안전망이 상세의 제목으로 옮긴다. 앞으로 가는 Tab 은 머문다 - 갈 곳이 아직 없고, 문서 끝을
// 넘으면 레일의 첫 단추로 돌아가 그 이동이 도착지를 버린다. Shift+Tab 은 막지 않는다
function DetailLoading() {
  const stay = (e) => { if (e.key === 'Tab' && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey) e.preventDefault() }
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="agent-hub-detail-loading" onKeyDown={stay}>
      <div className="pane-header">
        <h1 className="pane-title" tabIndex={-1}><ActivityIndicator label="Loading" className="text-dim" /></h1>
      </div>
    </div>
  )
}

// 누를 때만 열리는 Providers · 다른 컴퓨터 상세 · 만들기 창은 Agent Hub 첫 묶음에서 뺀다(D927)
const DETAIL_LOADING = <DetailLoading />
const AgentHubSetup = lazyComponent(() => import('./AgentHubSetup.jsx'), { fallback: DETAIL_LOADING })
const OtherAgent = lazyComponent(() => import('./OtherAgent.jsx'), { fallback: DETAIL_LOADING })
const ReadyTeamDialog = lazyComponent(() => import('./ReadyTeamDialog.jsx'))
const CreateWithAgentDialog = lazyComponent(() => import('../../components/CreateWithAgentDialog.jsx'))
const AccountDependencyDialog = lazyComponent(() => import('../accounts/AccountDependencyDialog.jsx'))

export function preloadHubExtras() {
  return [
    AgentHubSetup.preload,
    ...preloadTeamExtras(),
    ...preloadAgentsExtras(),
    OtherAgent.preload,
    ReadyTeamDialog.preload,
  ]
}

// 묶음 머리 - 제목 한 줄이다(개수는 싣지 않는다 - 카드가 보인다)
function SectionTitle({ id, testId, title }) {
  return (
    <h2 id={id} className="section-title mb-0" data-testid={testId}>{title}</h2>
  )
}

export default function AgentHub({ active = true, agentsRequest = 0, homeRequest = null, agentOpen = null, teamsRequest = null, appsRequest = 0, newAgentRequest = null, newTeamRequest = 0, setupRequest = 0,
  onOpenChat, onOpenSkills = null, onOpenRun, onOpenAutomations = null, teamsNonce = 0, studioTeamId = null,
  onOpenStudio, onShowStudio = null, onOpenLabs = null }) {
  const [selection, setSelectionState] = useState(null)
  const [keptTeam, setKeptTeam] = useState(null)           // 마지막으로 연 팀 id - 그 화면(초안 · 돌던 run 관전)을 숨긴 채 남긴다
  const [query, setQuery] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [importRequest, setImportRequest] = useState(null)   // ⋯ › Import team… 가 고른 파일 - { file, nonce }
  const [teamRunRequest, setTeamRunRequest] = useState(null) // 카드 메뉴 Run with team… 가 여는 실행 시트 신호 - { id, nonce }
  const [teamForm, setTeamForm] = useState(null)           // TeamForm 창 - {} 새 팀 · { doc } 편집
  const [scrollTarget, setScrollTarget] = useState(null)     // 홈으로 돌린 신호가 보일 묶음 - 'agents' | 'teams'
  const [toast, setToast] = useState(null)
  const [orphanDialogOpen, setOrphanDialogOpen] = useState(false)
  const [columns, setColumns] = useState(0)                 // 카드 격자 한 줄의 카드 수(HubGrid 가 잰다)
  const [unfolded, setUnfolded] = useState({})              // 사람이 편 묶음(true) · 접은 묶음(false) - { agents, teams, ready }
  const [shelfOpen, setShelfOpen] = useState(false)         // 내 팀 아래의 Ready-made 제목으로 편 상태. 내 팀이 없거나 찾는 중이면 항상 편다
  const [readyTeam, setReadyTeam] = useState(null)          // 살피는 준비된 팀
  const [returned, setReturned] = useState(null)            // 방금 닫은 보기의 열쇠 - 그 카드가 접힌 줄에 있으면 묶음을 펴 둔다
  const connect = useConnectHosts()
  const [otherId, setOtherId] = useState(null)              // 고른 다른 컴퓨터. 이 화면만의 고름이라 늘 이 PC(null)로 시작한다(D888)
  const [olderAgent, setOlderAgent] = useState(null)        // 새 상세 라우트를 모르는 옛 판 컴퓨터의 작은 창 신호(D923)
  const other = connect.hosts.find((host) => host.id === otherId && !host.isSelf)
  const otherDirty = useRef(false)
  // 연 카드의 컴퓨터가 목록에서 빠졌다(연결을 지웠거나 로그아웃했다) - 읽을 곳이 없으니 홈으로 돌아간다
  const otherGone = selection?.kind === 'other-agent' && !other
  useEffect(() => { if (otherGone) { otherDirty.current = false; setSelection(null) } }, [otherGone])  // eslint-disable-line react-hooks/exhaustive-deps
  const orphans = useAccountOrphans(active && !selection && !other)
  const rootRef = useRef(null)
  const homeRef = useRef(null)
  const [teamsPlace, setTeamsPlace] = useState(null)         // Agent Teams 묶음 - 에이전트를 읽는 동안에는 아직 서지 않는다
  const importRef = useRef(null)
  const searchRef = useRef(null)
  const partsRef = useRef(null)                              // Agents 가 지은 마지막 조각(가드 · 동작) - 신호의 효과가 읽는다
  const paneShown = useContext(PaneShown)
  const hubVisible = active && paneShown
  // 모든 Hub 로그인 입구의 영수증과 상태 조회는 화면 · 탭 전환과 무관하게 한 감시가 쥔다.
  const loginWatch = useLoginWatch({
    visible: hubVisible,
    onDuplicate: () => {
      refreshRegistry(true).catch(() => {})
      if (partsRef.current?.engineOn) refreshChatEngines()
    },
    onConfirmed: (id) => {
      confirmAgentLogin(id)
      if (partsRef.current?.engineOn) refreshChatEngines()
    },
  })
  const advancedGuard = useRef(null)                          // Advanced agent setup 의 폼이 건 떠남 확인
  const lastOpened = useRef(null)                             // 마지막으로 연 항목의 열쇠 - 홈으로 돌아오면 그 카드가 초점을 받는다
  const homeScroll = useRef(null)                             // 홈을 떠날 때의 스크롤 - 돌아오면 되돌린다(null 이면 되돌릴 것이 없다)
  const selectionRef = useRef(selection)
  selectionRef.current = selection
  const { askConfirm, askText, askEl } = useAsk()
  const parentScope = useContext(DirtyScope)
  const canvasScope = useMemo(() => createDirtyScope(parentScope), [parentScope])
  const teams = useLiveTeams(active)
  const { roster, models } = useLiveRegistry()

  // 초점의 도착지 - 연 보기는 그 제목, 홈은 마지막으로 연 항목의 카드(⋯ 가 연 보기면 ⋯, 없으면 홈의 제목). 도착지는 전환이 그린 뒤에 찾으므로 지금의 연 것을 ref 로 읽는다
  const focusTarget = () => {
    const root = rootRef.current
    if (!root) return null
    const sel = selectionRef.current
    if (sel) return root.querySelector(`[data-hub-view="${sel.kind === 'team' ? 'team' : 'detail'}"] .pane-title[tabindex="-1"]`)
    if (MENU_VIEWS.has(lastOpened.current)) return root.querySelector('[data-testid="agents-more"]')
    const item = hubItem(root, lastOpened.current)
    return item?.querySelector('[data-list-row-trigger]') || (item?.tagName === 'BUTTON' ? item : null) || root.querySelector('.pane-title[tabindex="-1"]')
  }
  // 홈으로 돌아온 그림 - 떠날 때의 스크롤을 되돌리고 연 카드가 보이게 한다. 초점을 주는 효과(useFocusHandoff - 스크롤하지 않는다)보다 먼저 돌도록 그 위에 둔다
  useLayoutEffect(() => {
    if (selection || homeScroll.current == null) return
    const home = homeRef.current
    if (home) {
      home.scrollTop = homeScroll.current
      hubItem(home, lastOpened.current)?.scrollIntoView({ block: 'nearest' })
    }
    homeScroll.current = null
  }, [selection])
  const handoff = useFocusHandoff({ active, fallback: focusTarget })
  // 지연 불러온 상세·Providers 가 준비된 같은 커밋에서 초점 안전망이 새 제목을 잡게 한다(D927)
  const [, setLazyTick] = useState(0)
  useEffect(() => (active ? onLazyComponentReady(() => setLazyTick((n) => n + 1)) : undefined), [active])

  const setSelection = (next) => {
    if (selectionRef.current?.kind === 'providers' && next?.kind !== 'providers') loginWatch.settleOutstanding()
    if (next) lastOpened.current = itemKey(next)
    if (next && !selectionRef.current) homeScroll.current = homeRef.current?.scrollTop ?? null
    if (next?.kind === 'team') setKeptTeam(next.id)
    if (next || selectionRef.current) setReturned(next ? null : lastOpened.current)
    if (next) setUnfolded((was) => ({ agents: was.agents || undefined, teams: was.teams || undefined, ready: was.ready || undefined }))
    setSelectionState(next)
  }
  useEffect(() => { if (!active) setReturned(null) }, [active])
  const fold = (section) => ({ columns, onColumns: setColumns, open: unfolded[section], keep: returned, onOpen: (open) => setUnfolded((was) => ({ ...was, [section]: open })) })
  const sameSelection = (a, b) => (!a && !b) || Boolean(a && b && a.kind === b.kind && (a.id ?? null) === (b.id ?? null) && (a.computer ?? null) === (b.computer ?? null))
  // 보기를 떠나는 모든 길(카드 · Back · Providers · Advanced setup · New agent 의 Providers)이 이 한 관문을 지난다.
  const confirmLeave = async (next, { extraDirty = false } = {}) => {
    const same = sameSelection(selection, next)
    if (same && !extraDirty) return true
    if (!same && selection?.kind === 'advanced' && next?.kind !== 'advanced' && advancedGuard.current) {
      return Boolean(await advancedGuard.current(extraDirty))
    }
    const dirty = Boolean(extraDirty || (!same && (partsRef.current?.isDirty?.() || otherDirty.current || canvasScope.dirty())))
    if (dirty && !(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true }))) return false
    if (!same) { partsRef.current?.clearDirty?.(); otherDirty.current = false }
    return true
  }
  // 열기 - 같은 것이면 그대로, 다른 것이면 미저장 확인을 지난다. 도착지는 확인을 지난 뒤에 적는다(확인 창이 뜬 그림에서 초점을 가져가지 않게)
  const choose = async (next) => {
    if (sameSelection(selection, next)) return true
    if (!(await confirmLeave(next))) return false
    handoff.after(focusTarget)
    setSelection(next)
    return true
  }
  const chooseRef = useRef(choose)
  chooseRef.current = choose
  const goHome = () => choose(null)

  // ── App 의 신호 → 보기 ──────────────────────────────────────────
  const seen = useRef({ agentsRequest, homeRequest, agentOpen: null, teamsRequest: null, setupRequest: null })
  useEffect(() => {
    if (agentsRequest === seen.current.agentsRequest) return
    seen.current.agentsRequest = agentsRequest
    choose(null).then((ok) => { if (ok) setScrollTarget('agents') })
  }, [agentsRequest])  // eslint-disable-line react-hooks/exhaustive-deps
  // 다른 탭 · 화면에서 Agent Hub 로 돌아왔다(D746 - 레일 · ⌘K 의 New agent · New team) - 연 보기를 닫고 홈을 연다. 미저장 변경이 없으면 그리기 전에(layout effect)
  // 닫아 낡은 보기가 한 번도 보이지 않고, 초점은 옮기지 않는다 - 레일을 누른 사람의 초점은 레일에 남고 홈의 스크롤은 떠날 때의 자리로 돌아온다. 미저장 변경이 있으면
  // `ask` 일 때 다른 길과 같은 확인(Discard unsaved changes?)을 지나고(Cancel 은 연 보기에 남는다), 창을 여는 길(`ask` 거짓)은 묻지 않고 그대로 둔다.
  // Advanced agent setup 은 미저장인지 제 확인(`advancedGuard` - 적은 칸이 없으면 묻지 않는다)만 안다
  useLayoutEffect(() => {
    if (!homeRequest?.nonce || homeRequest === seen.current.homeRequest) return
    seen.current.homeRequest = homeRequest
    const open = selectionRef.current
    if (!open) return
    const unsaved = Boolean(partsRef.current?.isDirty?.() || otherDirty.current || canvasScope.dirty() || (open.kind === 'advanced' && advancedGuard.current))
    if (!unsaved) { setSelection(null); return }
    if (homeRequest.ask) confirmLeave(null).then((ok) => { if (ok) setSelection(null) })
  }, [homeRequest])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!agentOpen?.id || agentOpen === seen.current.agentOpen) return
    seen.current.agentOpen = agentOpen
    choose({ kind: 'agent', id: agentOpen.id })
  }, [agentOpen])  // eslint-disable-line react-hooks/exhaustive-deps
  // 팀으로 가는 청은 갈 곳을 제 안에 든다 - id 가 있으면 그 팀, 없으면 홈의 Agent Teams(앞서 연 팀의 id 가 다음 청에 남지 않는다)
  useEffect(() => {
    if (!teamsRequest?.nonce || teamsRequest === seen.current.teamsRequest) return
    seen.current.teamsRequest = teamsRequest
    if (teamsRequest.id) choose({ kind: 'team', id: teamsRequest.id })
    else choose(null).then((ok) => { if (ok) { setQuery(''); setSearchOpen(false); setScrollTarget('teams') } })
  }, [teamsRequest])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!setupRequest || setupRequest === seen.current.setupRequest) return
    seen.current.setupRequest = setupRequest
    choose({ kind: 'providers', id: setupRequest.id || null, computer: setupRequest.computer || null })
  }, [setupRequest])  // eslint-disable-line react-hooks/exhaustive-deps
  // 홈으로 돌린 신호의 묶음을 보인다 - Agents 는 홈의 맨 위, Agent Teams 는 그 묶음의 머리
  useEffect(() => {
    if (!scrollTarget || selection) return
    if (scrollTarget === 'agents') homeRef.current?.scrollTo?.({ top: 0 })
    else if (!teamsPlace) return
    else teamsPlace.scrollIntoView?.({ block: 'start' })
    setScrollTarget(null)
  }, [scrollTarget, selection, teamsPlace])
  const seenNewTeam = useRef(0)
  const editSeq = useRef(0)
  const [assistedTeam, setAssistedTeam] = useState(false)
  const assistedCreate = useAssistedCreateAvailable()
  const openManualTeam = (goal = '') => { const seq = ++editSeq.current; setTeamForm({ seq, goal }) }
  useEffect(() => {
    if (!newTeamRequest || newTeamRequest === seenNewTeam.current) return
    seenNewTeam.current = newTeamRequest
    if (isAssistedCreateAvailable()) setAssistedTeam(true)
    else openManualTeam()
  }, [newTeamRequest])

  // ── 팀 묶음 ───────────────────────────────────────────────
  const shownTeams = useMemo(() => (teams.rows || []).filter((s) => !isHiddenGroup(s.meta.group)), [teams.rows])
  const faces = useMemo(() => teamFaces(shownTeams, roster || []), [shownTeams, roster])
  const { rows: readyTeams, loaded: readyTeamsLoaded } = useReadyTeams(active, teams.rows)
  const readyTeamsReady = readyTeamsLoaded || Boolean(teams.error && !teams.rows)
  const LAST_RUNS_KEY = 'hub:last-runs'
  const [lastRuns, setLastRuns] = useState(() => (lastSeen.has(LAST_RUNS_KEY) ? lastSeen.peek(LAST_RUNS_KEY) : null))
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setLastRuns(null)
  }), [])
  useEffect(() => {
    if (!active) return undefined
    let stale = false
    lastSeen.read(LAST_RUNS_KEY, () => api.recentRuns(200).then(lastRunsByTeam), { scopes: ['local'], force: true })
      .then((rows) => { if (!stale) setLastRuns(rows) })
      .catch(() => { if (!stale && !lastSeen.has(LAST_RUNS_KEY)) setLastRuns(null) })
    return () => { stale = true }
  }, [active, teamsNonce])
  // 연 팀이 사라졌다(다른 창에서 지웠다) - 홈으로 돌리고, 숨긴 채 남긴 그 화면도 거둔다
  useEffect(() => {
    if (!teams.rows) return
    const gone = (id) => !teams.rows.some((s) => s.meta.id === id)
    if (selection?.kind === 'team' && gone(selection.id)) setSelection(null)
    if (keptTeam && gone(keptTeam)) setKeptTeam(null)
  }, [teams.rows])  // eslint-disable-line react-hooks/exhaustive-deps

  const flashError = (e, doing) => setToast({ text: studioError(e, { doing }).line, tone: 'err' })
  const exportTeam = async (s) => {
    try {
      const response = await apiFetch(api.exportStructureUrl(s.meta.id))
      if (!response.ok) {
        const reason = detailText((await response.json().catch(() => ({}))).detail) || response.statusText
        throw Object.assign(new Error(reason), { status: response.status })
      }
      const url = URL.createObjectURL(await response.blob())
      const a = document.createElement('a')
      a.href = url; a.download = `${s.meta.id}.nabla.zip`; a.click(); URL.revokeObjectURL(url)
      setToast('Exported')
    } catch (e) { flashError(e, 'export the team') }
  }
  const editMeta = async (s, patch, done, doing) => {
    try {
      const full = await api.structure(s.meta.id)
      patch(full.meta)
      await api.saveStructure(full)
    } catch (e) { flashError(e, doing); return }
    setToast(done); refreshTeams(true).catch(() => {})
  }
  const renameTeam = async (s) => {
    const name = await askText('Rename team', { initial: teamName(s), confirmLabel: 'Rename' })
    if (name && name !== teamName(s)) editMeta(s, (meta) => { meta.name = name }, 'Renamed', 'rename the team')
  }
  const moveTeam = async (s) => {
    const group = await askText('Move to group', { hint: 'Empty to ungroup', initial: s.meta.group || '', confirmLabel: 'Move' })
    if (group !== null) editMeta(s, (meta) => { meta.group = group || null }, group ? `Moved to '${group}'` : 'Ungrouped', 'move the team')
  }
  const duplicateTeam = async (s) => {
    const name = await askText('Duplicate team', { initial: `${teamName(s)} (copy)`, confirmLabel: 'Duplicate' })
    if (!name) return
    try { await api.fork(s.meta.id, name) } catch (e) { flashError(e, 'duplicate the team'); return }
    setToast('Duplicated'); refreshTeams(true).catch(() => {})
  }
  const deleteTeam = async (s) => {
    if (!(await askConfirm(`Delete ${teamName(s)}?`, { hint: 'Runs that used it stay in Runs.', confirmLabel: 'Delete team', danger: true }))) return
    try { await api.deleteStructure(s.meta.id) } catch (e) { flashError(e, 'delete the team'); return }
    if (keptTeam === s.meta.id) setKeptTeam(null)
    if (selection?.kind === 'team' && selection.id === s.meta.id) setSelection(null)
    setToast('Deleted'); refreshTeams(true).catch(() => {})
  }
  const runTeam = async (s) => {
    if (!(await choose({ kind: 'team', id: s.meta.id }))) return
    setTeamRunRequest((req) => ({ id: s.meta.id, nonce: (req?.nonce || 0) + 1 }))
  }
  const editTeam = async (s) => {
    const seq = ++editSeq.current
    try {
      const doc = await api.structure(s.meta.id)
      if (seq !== editSeq.current) return
      setTeamForm({ doc, seq })
    } catch (e) {
      if (seq === editSeq.current) flashError(e, 'open the team')
    }
  }
  // 카드 메뉴(명세 4.3) - TeamDetail 헤더 ⋯ 와 같은 항목 · 차례
  const teamMenu = (s) => {
    const why = teamRunWhyNot(s, roster, teams.rows)
    return [
      { id: 'run-team', label: 'Run with team…', disabled: Boolean(why), title: why || undefined, onSelect: () => runTeam(s) },
      { id: 'edit-team', label: 'Edit team…', onSelect: () => editTeam(s) },
      { id: 'customize', label: 'Customize workflow in Studio', onSelect: () => onOpenStudio?.('workflows', s.meta.id) },
      { type: 'sep' },
      { id: 'duplicate', label: 'Duplicate', icon: IconFork, onSelect: () => duplicateTeam(s) },
      { id: 'rename', label: 'Rename…', icon: IconPencil, onSelect: () => renameTeam(s) },
      { id: 'move', label: 'Move to group…', onSelect: () => moveTeam(s) },
      { id: 'export', label: 'Export team', icon: IconUpload, onSelect: () => exportTeam(s) },
      { type: 'sep' },
      { id: 'delete', label: 'Delete team', icon: IconTrash, danger: true, onSelect: () => deleteTeam(s) },
    ]
  }

  const needle = query.trim().toLowerCase()
  const teamCards = shownTeams.filter((s) => !needle || teamName(s).toLowerCase().includes(needle) || s.meta.id.toLowerCase().includes(needle)).map((s) => {
    const n = (s.graph?.nodes || []).length
    const run = lastRuns?.get(s.meta.id) || null
    const tone = stateTone(run?.status)
    const word = TEAM_SAYS.has(tone) ? statusLabel(run.status) : ''
    const name = agentOuterName(teamName(s), s.meta.id)   // 카드는 바깥 표면이다 - 사람이 지은 이름에 든 주소 조각은 걷는다
    // 팀의 얼굴은 멤버 넷까지를 모은 팀 아이콘 하나다(D739 - 넘친 수는 툴팁의 `N agents` 가 말한다). 팀의 모양(Dynamic · Workflow)도 툴팁에만 있다
    return (
      <HubCard key={s.meta.id} testId="team-row" buttonTestId="team-open" data-team-id={s.meta.id} data-hub-item={`team:${s.meta.id}`}
        face={<TeamIcon members={faces.get(s.meta.id)?.members} size={HUB_FACE} />} title={name}
        state={word && <StateWord tone={tone} data-testid="team-run-state">{word}</StateWord>}
        titleAttr={[name, `${n} ${n === 1 ? 'agent' : 'agents'} · ${teamModeLabel(s)}`, word].filter(Boolean).join(' · ')}
        onClick={() => choose({ kind: 'team', id: s.meta.id })} menuItems={teamMenu(s)} menuLabel="More actions" />
    )
  })

  const canFoldReady = shownTeams.length > 0 && !needle
  const readyMatches = needle ? readyTeams.filter((team) => `${team.name} ${team.line}`.toLowerCase().includes(needle)) : readyTeams

  // 찾기 칸을 열면 초점이 칸으로, 닫으면(Close search · Escape) Search 단추로 간다 - 누른 단추 · 칸이 DOM 에서 빠지는 전환이다
  const openSearch = () => { handoff.after(() => searchRef.current); setSearchOpen(true) }
  const closeSearch = () => {
    handoff.after(() => rootRef.current?.querySelector('[data-testid="agent-hub-search"]') || null)
    setQuery(''); setSearchOpen(false)
  }

  const layout = (parts) => {
    partsRef.current = parts
    const kind = selection?.kind || null
    const { actions, engineOn } = parts
    const openNewTeam = () => {
      if (assistedCreate) setAssistedTeam(true)
      else openManualTeam()
    }
    // 홈에서 고른 컴퓨터의 Providers 를 연다(D883). 이 PC 면 넘기는 것이 없다
    const openProviders = () => choose({ kind: 'providers', id: null, computer: other ? { hostId: other.id } : null })
    const headerMenu = [
      { id: 'new-team', label: 'New team', testId: 'agents-team-new', onSelect: openNewTeam },
      { id: 'import-team', label: 'Import team…', testId: 'agents-team-import', onSelect: () => importRef.current?.click() },
      { type: 'sep' },
      { id: 'hermes', label: 'Import from Hermes…', testId: 'agents-import-hermes', onSelect: () => choose({ kind: 'hermes', id: null }) },
      engineOn && { id: 'registry', label: 'Add from agent registry…', testId: 'agents-add-registry', onSelect: actions.fromRegistry },
      { id: 'advanced', label: 'Advanced agent setup…', testId: 'agents-create', onSelect: () => choose({ kind: 'advanced', id: null }) },
      { type: 'sep' },
      { id: 'rescan', label: parts.searching ? 'Rescanning…' : 'Rescan this computer', testId: 'setup-rescan', disabled: parts.searching, onSelect: actions.rescan },
    ].filter(Boolean)
    // 특화 에이전트가 없는 Agents 의 한 줄 - 낱말 한 줄뿐이다(New agent · Providers 는 머리의 단추가 쥔다)
    const empty = parts.agentsEmpty
    const noMatches = Boolean(needle && !parts.agentRows.length && !teamCards.length && !readyMatches.length && !parts.personalRows.length)

    let detailView = null
    if (kind === 'providers') {
      detailView = <AgentHubSetup providerLogin={loginWatch} onBack={goHome} problems={parts.problems} onRescan={actions.rescan} rescanning={parts.searching} onChanged={actions.afterChange}
        onRefreshSetup={actions.refreshSetup}
        onImportHermes={() => choose({ kind: 'hermes', id: null })}
        onOpenAgent={(id) => choose({ kind: 'agent', id })} onOpenEngine={(id) => choose({ kind: 'engine', id })} onOpenPersonal={(id) => choose({ kind: 'personal', id })}
        onMakeAgent={actions.makeAgent} onOpenLabs={onOpenLabs} initialPane={selection.id} computer={selection.computer} />
    } else if (kind === 'advanced') {
      detailView = (
        <div className="flex h-full min-h-0 flex-col" data-testid="agent-hub-advanced-setup">
          <div className="pane-header">
            <IconButton label="Back to Agent Hub" icon={IconArrowLeft} size="md" onClick={goHome} data-testid="agent-hub-advanced-back" />
            <h1 className="pane-title" tabIndex={-1}>Advanced agent setup</h1>
          </div>
          <div className="min-h-0 flex-1">
            <CreateAgent
              onCreated={async (id) => {
                // 만든 편이 로스터에 선 뒤 그 상세로 간다 - 이름이 없으면 홈으로 돌아간다
                await refreshRegistry(true).catch(() => {})
                setToast('Agent created')
                setSelection(id ? { kind: 'agent', id } : null)
              }}
              registerClose={(fn) => { advancedGuard.current = fn }}
              onAgentOnPc={() => choose({ kind: 'providers', id: null })} onOpenHarness={onOpenStudio ? () => onOpenStudio('agents', { kind: 'new', harness: 'dsh' }) : null} />
          </div>
        </div>
      )
    } else if (kind === 'other-agent' && other) {
      detailView = <OtherAgent key={`${other.deviceId}:${selection.id}`} host={other} agentId={selection.id} twin={Boolean(selection.twin)}
        visible={hubVisible} onBack={goHome} onOpenChat={engineOn ? onOpenChat : null}
        onDirtyChange={(dirty) => { otherDirty.current = dirty }}
        onOlder={(id) => { otherDirty.current = false; setOlderAgent({ deviceId: other.deviceId, id, nonce: Date.now() }); setSelection(null) }} />
    } else if (kind && kind !== 'team') {
      detailView = parts.detail || <DetailLoading />
    }
    const teamId = kind === 'team' ? selection.id : keptTeam

    return (
      <div ref={rootRef} className="flex h-full min-h-0 flex-col bg-bg" data-testid="agent-hub" onFocus={handoff.track}>
        {!kind && (
          <>
            {/* 좁은 창에서는 단추가 그림만으로 다음 줄에 모이고(글은 읽기 이름으로 남는다), 연 찾기 칸은 머리 아래 제 줄을 다 쓴다 - 머리가 옆으로 넘치지 않는다 */}
            <header className="pane-header @container flex-wrap gap-2">
              <h1 className="pane-title shrink-0" tabIndex={-1}>Agent Hub</h1>
              <HostSelector heading="Computer" hideIfSingle compact className="min-w-0" testId="agent-hub-host-selector"
                value={other?.id || connect.hosts.find((host) => host.isSelf)?.id || ''}
                onChange={(id, host) => { setOtherId(host.isSelf ? null : id); setQuery('') }} />
              {searchOpen && (
                <div className="order-last flex w-full items-center gap-1 sm:order-none sm:ml-auto sm:w-auto">
                  <SearchField inputRef={searchRef} className="flex-1 sm:w-56 sm:flex-none" value={query} label="Search agents and teams"
                    data-testid="agent-hub-search-input" onChange={setQuery}
                    onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); closeSearch() } }} />
                  <IconButton label="Close search" icon={IconX} size="md" onClick={closeSearch} />
                </div>
              )}
              <div className={`flex min-w-0 flex-wrap items-center justify-end gap-2 @max-md:gap-0 ${searchOpen ? 'max-sm:ml-auto' : 'ml-auto'}`}>
                {!searchOpen && <IconButton label="Search" icon={IconSearch} size="md" onClick={openSearch} data-testid="agent-hub-search" />}
                <button type="button" className="btn-secondary shrink-0" onClick={openProviders} data-testid="agent-hub-connect-open" data-hub-item="providers">
                  <IconPlug size={16} />
                  <span className="@max-md:sr-only">Providers</span>
                </button>
                {!other && onShowStudio && (
                  <button type="button" className="btn-secondary shrink-0" onClick={onShowStudio} title="Workflows, tools, skills and apps" data-testid="agent-hub-studio">
                    <IconLayers size={16} />
                    <span className="@max-md:sr-only">Studio</span>
                  </button>
                )}
                {!other && onOpenLabs && (
                  <button type="button" className="btn-secondary shrink-0" onClick={() => onOpenLabs()} title="Your own models" data-testid="agent-hub-labs">
                    <IconFlask size={16} />
                    <span className="@max-md:sr-only">Labs</span>
                  </button>
                )}
                {!other && engineOn && (
                  <button type="button" className="btn-primary shrink-0" onClick={() => actions.newAgent()} data-testid="agents-add">
                    <IconPlus size={16} />
                    <span className="@max-md:sr-only">New agent</span>
                  </button>
                )}
                {!other && <MoreButton items={headerMenu} label="More actions" testId="agents-more" />}
              </div>
            </header>

            {/* 좌우 20px 는 머리(`.pane-header`)의 틈과 같다(D710) - 머리의 제목과 묶음 제목이 한 선에 선다 */}
            <div ref={homeRef} className="min-h-0 flex-1 overflow-y-auto px-5 pt-2 pb-10" data-testid="agent-hub-overview">
              {other ? (
                <OtherHub key={other.id} host={other} visible={hubVisible} needle={needle} onOpenChat={engineOn ? onOpenChat : null}
                  olderAgent={olderAgent} onOpenAgent={(agent, meta) => choose({ kind: 'other-agent', id: agent.id, computer: other.id, twin: meta?.twin })} />
              ) : <div className="flex w-full max-w-[1600px] flex-col gap-6">
                {orphans.total > 0 && (
                  <Notice
                    tone="warn"
                    title={orphanNoticeTitle(orphans.counts, orphans.total)}
                    testId="agent-hub-orphan-notice"
                    action={{ label: 'Review', onClick: () => setOrphanDialogOpen(true), testId: 'agent-hub-orphan-review' }}
                  />
                )}
                <NewerModelsNotice roster={roster} models={models} onUpdated={(n) => setToast(n === 1 ? '1 agent updated' : `${n} agents updated`)} />
                {/* 찾은 것이 없으면 제목 한 줄이다 - 찾기를 비우는 길은 머리의 Close search 다 */}
                {noMatches ? (
                  <EmptyState icon={IconSearch} title="No matches" testId="agent-hub-no-matches" />
                ) : (
                  <>
                    <section className="flex flex-col gap-1" aria-labelledby="agents-heading-title">
                      <SectionTitle id="agents-heading-title" testId="agents-heading" title="Agents" />
                      <div className="flex flex-col gap-6" data-testid="agent-grid">
                        {parts.loading && <HubCardSkeletons count={8} label="Loading agents" testId="agents-loading" />}
                        {parts.error && (
                          <ErrorState surface="box" title="Couldn&apos;t load agents" detail={parts.error} onRetry={parts.retry} />
                        )}
                        {parts.agentRows.length > 0 && <HubGrid cards={parts.agentRows} what="agents" testId="agent-list" whole={Boolean(needle)} {...fold('agents')} />}
                        {empty && (
                          <div className="flex items-center gap-2" data-testid="agents-empty">
                            <span className="min-w-0 truncate text-xs text-dim" title={empty.title}>{empty.text}</span>
                          </div>
                        )}
                      </div>
                    </section>

                    {!parts.loading && (
                    <section ref={setTeamsPlace} className="flex flex-col gap-1" aria-labelledby="agent-teams-heading-title" data-testid="agent-teams-section">
                      <div className="flex items-center justify-between gap-3">
                        <SectionTitle id="agent-teams-heading-title" testId="agent-teams-heading" title="Agent Teams" />
                        <button type="button" className="btn-secondary btn-sm shrink-0" onClick={openNewTeam} data-testid="teams-group-add">
                          <IconPlus size={14} />
                          <span>New team</span>
                        </button>
                      </div>
                      {(!teams.rows && !teams.error) || (!teamCards.length && !teams.error && !readyTeamsReady) ? (
                        <HubCardSkeletons count={4} label="Loading teams" testId="team-list-loading" />
                      ) : teams.error && !teams.rows ? (
                        <ErrorState surface="box" title="Couldn&apos;t load teams" detail={teams.error} onRetry={() => refreshTeams(true).catch(() => {})} />
                      ) : teamCards.length > 0 ? (
                        <HubGrid cards={teamCards} what="teams" testId="team-list" whole={Boolean(needle)} {...fold('teams')} />
                      ) : !needle && !readyMatches.length ? (
                        <p className="text-xs text-dim" data-testid="team-list">No teams yet</p>
                      ) : null}
                      {readyMatches.length > 0 && (
                        <div className={`flex flex-col gap-1${teamCards.length ? ' mt-3' : ''}`} data-testid="ready-teams">
                          <h3 id="ready-teams-title" className="text-xs font-medium text-mut">
                            {canFoldReady ? (
                              <button type="button" className="btn-secondary btn-sm -ml-2" aria-expanded={shelfOpen} onClick={() => setShelfOpen(!shelfOpen)} data-testid="ready-teams-toggle">
                                <span>Ready-made</span>
                                <span className="font-normal tabular-nums text-dim">{readyMatches.length}</span>
                                <IconChevronDown size={14} className={shelfOpen ? 'rotate-180' : ''} />
                              </button>
                            ) : 'Ready-made'}
                          </h3>
                          {(!canFoldReady || shelfOpen) && (
                            <HubGrid cards={readyTeamCards(readyMatches, setReadyTeam)} what="ready-made teams" testId="ready-team-list" whole={Boolean(needle)} {...fold('ready')} />
                          )}
                        </div>
                      )}
                    </section>
                    )}

                    {!parts.loading && readyTeamsReady && parts.personalOn && parts.personalReady && parts.personalRows.length > 0 && (
                      <section className="flex flex-col gap-1" aria-labelledby="personal-agents-heading-title">
                        <SectionTitle id="personal-agents-heading-title" testId="personal-agents-heading" title="Personal Agents" />
                        <AssistantAccess active={active} />
                        <div className={HUB_CARD_GRID} data-testid="personal-agents">{parts.personalRows}</div>
                      </section>
                    )}
                  </>
                )}
              </div>}
            </div>
          </>
        )}

        {kind && kind !== 'team' && (
          <div className="flex min-h-0 flex-1 flex-col" data-hub-view="detail">
            <DirtyScope.Provider value={canvasScope}>{detailView}</DirtyScope.Provider>
          </div>
        )}

        {/* 팀 화면은 한 번 연 뒤 숨긴 채 남는다 - 마지막으로 연 팀(`keptTeam`)의 돌던 run 관전 · 초안이 홈에 다녀와도 그대로다. 가져오기도 이 화면이 한다
            (위험 검토 · 충돌 확인 · 결과 창). 그 화면이 고르기를 비우는 것은 제 ⋯ 의 Delete team 뿐이라 그때 남긴 화면도 거둔다 */}
        <section className={kind === 'team' ? 'flex min-h-0 flex-1 flex-col' : 'hidden'} data-hub-view="team" aria-label="Agent Team">
          <Shown when={kind === 'team'}>
            <Team active={active && kind === 'team'} structureId={teamId} onBack={goHome}
              onSelectStructure={(id) => { if (!id) setKeptTeam(null); chooseRef.current(id ? { kind: 'team', id } : null) }}
              runTeamRequest={teamRunRequest} teamsNonce={teamsNonce} importRequest={importRequest} onImportError={flashError}
              onOpenStudio={onOpenStudio} onOpenRuns={onOpenRun} studioTeamId={studioTeamId} />
          </Shown>
        </section>

        {readyTeam && (
          <ReadyTeamDialog key={readyTeam.id} ready={readyTeam} roster={roster || []} models={models || undefined} onClose={() => setReadyTeam(null)}
            onProviders={() => { setReadyTeam(null); openProviders() }}
            onAdded={(id, name) => { setReadyTeam(null); setToast(`${name} added`); choose({ kind: 'team', id }) }} />
        )}
        {assistedTeam && (
          <CreateWithAgentDialog
            kind="team"
            onClose={() => setAssistedTeam(false)}
            onManual={openManualTeam}
          />
        )}
        {teamForm && (
          <TeamForm key={teamForm.seq || teamForm.doc?.meta?.id || 'new'} doc={teamForm.doc} initialGoal={teamForm.goal} registry={roster ? { roster, models: models || undefined } : null}
            onEditStudio={(id) => { editSeq.current += 1; setTeamForm(null); onOpenStudio?.('workflows', id) }}
            onClose={() => { editSeq.current += 1; setTeamForm(null) }}
            onSaved={(doc) => {
              editSeq.current += 1
              setTeamForm(null)
              refreshTeams(true).catch(() => {})
              choose({ kind: 'team', id: doc.meta.id })
            }} />
        )}
        <input ref={importRef} type="file" accept=".zip,application/zip" hidden data-testid="agents-team-import-input"
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (!file) return
            setImportRequest((request) => ({ file, nonce: (request?.nonce || 0) + 1 }))
          }} />
        {orphanDialogOpen && (
          <AccountDependencyDialog
            mode="orphans"
            onClose={() => setOrphanDialogOpen(false)}
            onCompleted={() => {
              setToast('Account assignments updated')
              refreshRegistry(true).catch(() => {})
              refreshTeams(true).catch(() => {})
            }}
          />
        )}
        {parts.overlays}
        <Toast message={toast} onClose={() => setToast(null)} />
        {askEl}
      </div>
    )
  }

  return (
    <Agents active={active} visible={hubVisible} selection={selection} onBack={goHome} confirmLeave={confirmLeave} loginWatch={loginWatch}
      onSelect={(next, opts) => { if (opts?.same) return; handoff.after(focusTarget); setSelection(next) }}
      query={query} layout={layout} onOpenChat={onOpenChat} onOpenSkills={onOpenSkills} onOpenStudio={onOpenStudio} onOpenLabs={onOpenLabs} onOpenRun={onOpenRun} onOpenAutomations={onOpenAutomations}
      appsRequest={appsRequest} newAgentRequest={newAgentRequest} signInRequest={agentOpen?.signIn ? agentOpen : null} updateRequest={agentOpen?.update ? agentOpen : null} />
  )
}
