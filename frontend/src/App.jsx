import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import Chat from './tabs/Chat.jsx'
import { bindBrowserBridge, openWebTabBesideChat, REVEAL_WEB_TAB, showNablaChat } from './features/browser/browserBridge.js'
import { ChatViewProps } from './features/chat/ChatViews.jsx'
import { SharedChatViewsProvider, SharedViewPortal, SharedViewSlot } from './features/chat/sharedViewPortal.jsx'
import { insideRuntime, openNablaPlace, openProjectInChat, preloadRuntime } from './features/chat/runtimeHost.js'
import { requestsOpen } from './api.js'
import { chatStoodHere } from './features/chat/chatMemory.js'
import { registerAssistedCreateOpener } from './features/chat/assistedCreateHandoff.js'
import { createStudioAgentBuilderOpener } from './features/chat/studioAgentOpener.js'
import { registerStudioAgentBuilder } from './features/agent-hub/connect/studioAgentHandoff.js'
import { engineViewsNow, setViewCounts, useEngineViews } from './features/engine-chat/chatViews.js'
import { isChatView, managedPanel } from './features/engine-chat/engineChat.js'
import { onOpenInChat, openInChat } from './features/engine-chat/engineStatus.js'
import { requestOpenAgent, requestOpenBuildAgent, requestOpenEnvironment, requestOpenPromptDraft, requestOpenView } from './features/engine-chat/openRequest.js'
import { getDirtySnapshot } from './lib/dirtyState.js'
import { DirtyScope, createDirtyScope } from './lib/useDirtyGuard.js'
import { useAsk } from './components/AskBox.jsx'
import { RepositoryNavigation } from './features/repository/navigation.js'
import { RunNavigation } from './lib/runNavigation.js'
import { Shown } from './lib/paneShown.js'
import { PLACES, tabPlace } from './lib/tabPlaces.js'
import { IconChat, IconInbox, IconActivity, IconGauge, IconUsers, IconBook, IconBuilding, IconTasks, IconClock } from './components/icons.jsx'
import { onOpenProjectRoom, onOpenProviders, onOpenRoutine } from './lib/projectNav.js'
import { onOpenTask } from './lib/taskBoardNav.js'
import { resetTaskBoard } from './lib/taskBoardStore.js'
import AccessGate from './components/app/AccessGate.jsx'
import SettingsPane from './components/settings/SettingsPane.jsx'
import { engineShown, paletteSectionItems, settingsHashSection, settingsTarget } from './components/settings/sections.js'
import UpdateDialog from './components/UpdateDialog.jsx'
import { JustUpdatedNotice } from './components/UpdateDialog.jsx'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import Skeleton from './components/Skeleton.jsx'
import { desktopActions, desktopMenu, desktopPairLink, desktopQuickWindow, useDesktopUpdateMark } from './lib/desktopBridge.js'
import { useDesktopTitlebar } from './lib/desktopTitlebar.js'
import { useKeepAwakeController } from './lib/keepAwake.js'
import { setChatShown, setPlaceOpener } from './features/engine-chat/placeOpener.js'
import { isConfigured } from './features/engine-chat/engineChat.js'
import { useFeature } from './lib/features.js'
import { useEngineStatus } from './features/engine-chat/engineStatus.js'
import { useAgentActivity } from './lib/useAgentActivity.js'
import { forgetAgentStatuses } from './lib/useAgentStatus.js'
import { forgetAnswers } from './lib/lastAnswers.js'
import { startReadAhead } from './lib/readAhead.js'
import { agentHubStatus } from './lib/agentMeter.js'
import { SHELL_DATA_WAIT_MS, refreshRegistry, setShellDataOpen, useLiveEngineRequests, useLiveRegistry, useLiveInboxCounts, useLiveSessionState, useWaitingDecisions } from './lib/liveData.js'
import { useAwayWaitingCount } from './lib/awayWaiting.js'
import { intervalWhileVisible } from './lib/visiblePoll.js'
import { waitingBotChats } from './features/bot-chats/botChats.js'
import { waitingCount as agentsWaitingCount } from './lib/agentsWaiting.js'
import Rail from './components/app/Rail.jsx'
import RailFooter from './components/app/RailFooter.jsx'
import CommandPalette from './components/app/CommandPalette.jsx'
import AgentTerminalViewer from './features/terminals/AgentTerminalViewer.jsx'
import { useAgentTerminals } from './features/terminals/useAgentTerminals.js'
import Toast from './components/Toast.jsx'
import ConnectAppsHost from './features/connect-apps/ConnectAppsHost.jsx'
import AgentsFoundNotice from './features/first-run/AgentsFoundNotice.jsx'
import UseThisComputerNotice from './features/first-run/UseThisComputerNotice.jsx'
import FirstRunHost from './features/first-run/FirstRunHost.jsx'
import { firstRunWindow } from './features/first-run/useFirstRunWindow.js'
import StartApprovalWindow from './components/app/StartApprovalWindow.jsx'
import { useRunNotify } from './lib/useRunNotify.js'
import { disableNotify, enableNotify, setNotifySound, useNotifySettings } from './lib/notifySettings.js'
import { syncThemeFromSettings, watchSystemTheme } from './lib/theme.js'
import { creationActions } from './lib/commandItems.js'
import { guestId, isAccountSession, isSharedSession, isSignedIn, useAccessStatus } from './lib/access/accessStatus.js'
import { profileOf } from './features/profile/profile.js'
import { extensionSlot } from './lib/extensions.js'

// 앱을 여는 데 안 쓰는 화면은 첫 묶음에서 뺀다 - 처음 열 때 읽는다. 레일 화면은 그 항목에 포인터나 초점이 올 때 읽어 첫 클릭이 기다리지 않게 한다(`preloadRailScreen`).
// 나머지는 첫 화면이 선 뒤 손이 멎은 틈에 하나씩 읽는다(lib/readAhead.js, D927).
// `React.lazy` 는 쓰지 않는다: 이미 읽은 화면도 한 번 멈춰 뼈대가 300ms 남는다(Suspense 의 표시 조절). 브라우저는 실패한 모듈 요청을 그 문서가 사는 동안 기억하므로
// 읽기에 실패하면 다시 읽어도 소용없다 - 오류 카드가 Try again 대신 새로 고침을 내민다(`reloadPage`).
// 덮개 창은 첫 묶음에 둔다 - 여는 순간부터 키를 받아야 한다. 늦게 읽으면 포커스가 Chat 입력칸에 남아 글자와 Enter 가 실행을 시작하고 Esc 가 도는 실행을 멈춘다.
function screen(load) {
  let Loaded = null
  let pending = null
  const read = () => (pending ||= load().then(
    (module) => { Loaded = module.default },
    (err) => { pending = null; throw err },
  ))
  function Screen(props) {
    const [ready, setReady] = useState(() => Boolean(Loaded))
    const [failure, setFailure] = useState(null)
    useEffect(() => {
      if (Loaded) {
        if (!ready) setReady(true)
        return
      }
      let alive = true
      read().then(
        () => { if (alive) setReady(true) },
        (err) => { if (alive) setFailure(Object.assign(err, { reloadPage: true })) },
      )
      return () => { alive = false }
    }, [ready])
    if (failure) throw failure
    return Loaded ? <Loaded {...props} /> : <ScreenLoading />
  }
  // 미리 읽기의 실패는 삼킨다 - 그 화면을 열면 오류 카드가 말한다
  Screen.preload = () => (Loaded ? Promise.resolve() : read().catch(() => {}))
  return Screen
}
const Inbox = screen(() => import('./tabs/Inbox.jsx'))
const Tasks = screen(() => import('./tabs/Tasks.jsx'))
const AgentHub = screen(() => import('./features/agent-hub/AgentHub.jsx'))
const Workspace = screen(() => import('./features/workspace/Workspace.jsx'))
const BuilderStudio = screen(() => import('./components/studio/BuilderStudio.jsx'))
const Automations = screen(() => import('./tabs/Automations.jsx'))
const Runs = screen(() => import('./tabs/Runs.jsx'))
const Stats = screen(() => import('./tabs/Stats.jsx'))
// Skills 보기(D698) - 주인은 Studio 안에서(BuilderStudio 의 `SkillsView`), 멤버는 레일의 Skills 탭에서 같은 모듈을 연다
const Repository = screen(() => import('./features/repository/Repository.jsx'))

const railExtension = extensionSlot('rail')
const useExtraTab = railExtension?.useTab || (() => null)
const ExtraScreen = railExtension && screen(railExtension.load)
const RAIL_SCREENS = { ...(railExtension && { [railExtension.tab.id]: ExtraScreen }), agents: AgentHub, project: Workspace, automations: Automations, tasks: Tasks, skills: Repository }
// Chat 의 화면은 첫 묶음에 있고 런타임 묶음이 그 밖이다 - Chat 항목에는 런타임을 미리 읽는다
const preloadRailScreen = (id) => (id === 'chat' ? preloadRuntime() : RAIL_SCREENS[id]?.preload())
const AHEAD_SCREENS = [Workspace, AgentHub, Automations, Runs, Inbox, Tasks, Repository, BuilderStudio, Stats]
// 지난번에 Chat 이 선 창은 이번에도 Chat 으로 열린다 - 입구가 상태를 읽는 동안 런타임 묶음부터 읽는다(D783)
if (chatStoodHere()) preloadRuntime()

// 탭 화면을 읽는 동안의 자리 - 글자 없는 뼈대 한 벌
function ScreenLoading() {
  return <div className="h-full px-5 py-6 space-y-3" data-testid="screen-loading"><Skeleton className="h-6 w-40 rounded-md" /><Skeleton className="h-24 w-full max-w-3xl rounded-xl" /></div>
}

// 숨은 pane 은 App 이 다시 그려져도 따라 그리지 않는다 - 안 그러면 탭을 옮길 때마다 열어 둔 탭 전부가 다시 그려진다. 안쪽의 상태와 구독은 그대로 돌고, 숨어 있는 동안 온 새 prop 은 다시 보일 때 받는다.
// 안쪽에는 지금 사람 앞에 있는가(보이고 Settings 칸이 덮지 않았다)를 `PaneShown` 으로 알린다 - 숨거나 덮이는 순간 가린 글이 드러낸 메일을 거둔다(D703)
const Held = memo(({ shown, covered, children }) => <Shown when={shown && !covered}>{children}</Shown>,
  (prev, next) => !prev.shown && !next.shown)

// ── 탭 ─────────────────────────────────────────────────────────────────────
// 탭 정의의 유일한 출처는 여기다. Chat 은 채팅 엔진이고(D654), Agent Hub 는 에이전트와 팀을, Studio 는 그것을 만드는 자리다.
//
// ⚠️ 탭 id 는 옛 문자열을 지킨다(`agents`=Agent Hub · `automations`=Routines · `skills`=Skills · `project`=Workspace). 저장된 깊은 연결 · 서브탭 키 ·
//    `runs/` 가 그것을 들고 있어 라벨만 바꾼다. 탭이 아닌 옛 id(`org` · `apps` · `memory`)는 `lib/tabPlaces.js` 가 지금의 자리로 연다.
// 레일의 주 탭은 넷이다. `end: true` 인 탭(Workspace)은 레일 위 주 탭 nav 의 맨 끝에 그려진다(components/app/Rail.jsx) - 배열의 순서는 ⌘K 의 Go to 차례다.
// Skills 는 아래 `TABS_STUDIO_VIEWS`, Inbox · Tasks 는 `TABS_CHAT_VIEWS` 로 레일 밖에 있다.
const TABS_NABLA = [
  { id: 'chat', label: 'Chat', icon: IconChat, desc: 'Talk to your agents' },
  { id: 'project', label: 'Workspace', icon: IconBuilding, end: true, desc: 'Your projects, sessions and organization' },
  { id: 'agents', label: 'Agent Hub', icon: IconUsers, desc: 'Your agents, teams and providers' },
  { id: 'automations', label: 'Routines', icon: IconClock, desc: 'Schedules for your agents' },
]

// Studio 의 보기 - Skills(D698, 옛 Repository 탭 D157 · D177 · D179). 레일에 서지 않는다: Inbox · Tasks 가 레일을 떠난 것(D660)과 같은 길로 id 는 탭으로 남아 깊은 연결 ·
// ⌘K 최근 항목이 그대로 읽는다. 주인의 앱에서 이 id 로 가면 Studio 의 Skills 보기가 열리고(`go`), 멤버의 앱은 레일의 Skills 항목이
// 같은 보기를 그 사람의 읽기 전용으로 혼자 연다(`MEMBER_RAIL` - 멤버는 Studio 를 열지 못한다)
const TABS_STUDIO_VIEWS = [
  { id: 'skills', label: 'Skills', icon: IconBook, desc: 'Skills, evals and bundles in Studio' },
]

// Chat 의 엔진 보기 — Inbox · Tasks(D571 · D590 의 대화 기록 판 머리 탭 → D654 의 레일 주 탭 → D660). 레일에 서지 않는다: Chat 의 런타임 사이드바의 두 줄이
// 런타임의 `/nabla/inbox` · `/nabla/tasks` 페이지를 열고 그 페이지가 Nabla 의 보기를 같은 React 트리 안에 놓는다(features/chat/ChatViews.jsx). 탭 id 는 그대로 `TABS` 에 들어
// `goSidebar` · 팔레트 · 깊은 연결이 그대로 읽는다. 그 id 로 여는 입구(`goSidebar`)는 Chat 의 런타임이 서 있으면 Chat 을
// 열고 런타임에 그 보기를 청하고, 아니면 아래 `pane('inbox')` · `pane('tasks')` 의 전체 화면으로 물러난다. 멤버의 앱은 Tasks 를 레일에 그대로 둔다(`MEMBER_RAIL`)
const TABS_CHAT_VIEWS = [
  { id: 'inbox', label: 'Inbox', icon: IconInbox, desc: 'Read bot reports and approve delegated tasks' },
  { id: 'tasks', label: 'Tasks', icon: IconTasks, desc: 'See the work you gave to agents and teams, grouped by project' },
]

// 빈 목록 — 모듈 상수(렌더마다 새 [] 를 만들면 아래 계산이 매번 새 값이 된다)
const NO_ROWS = []
const REGISTRY_TAB_GAP_MS = 15_000

// 보조 탭 — 레일에 서지 않는다. 왼쪽 아래 얼굴의 계정 메뉴와 ⌘K 팔레트가 연다(D576 - 옛 Menu 팝오버의 줄이 그 메뉴로 이사했다). Benchmarks 탭은 걷었다(D746 -
// 모델 지표는 Del 의 모델 비교와 참고 가격이 서버에서 그대로 읽는다)
const TABS_AUX = [
  { id: 'runs', label: 'Runs', icon: IconActivity, desc: 'Past run results' },
  { id: 'stats', label: 'Usage', icon: IconGauge, desc: 'Usage per model · remaining quota · reset time' },
]

// id 기준 전체 조회용 - 팔레트의 차례이기도 하다. Inbox · Tasks 는 Chat 안에서 열리므로 Chat 바로 뒤에, Skills 는 Studio 안에서 열리므로 주 탭 뒤에 선다
const TABS = TABS_NABLA.flatMap((t) => (t.id === 'chat' ? [t, ...TABS_CHAT_VIEWS] : [t])).concat(TABS_STUDIO_VIEWS, TABS_AUX)

// 팔레트에 넘기는 탭 — 정의의 출처는 위 TABS 하나다(id · 라벨을 팔레트가 다시 적지 않는다). 탭이 아닌 자리(Agent Teams · Memory)는 그 뒤에 붙는다 —
// id 가 옛 탭 id 그대로라 ⌘K 최근 항목(`tab:org` · `tab:memory`)이 끊기지 않는다
const PALETTE_TABS = TABS.map(({ id, label, desc, icon }) => ({ id, label, desc, icon })).concat(PLACES.map(({ id, label, desc }) => ({ id, label, desc })))

// 이 PC 에서 앱을 연 멤버(초대한 사람 · 허용 목록의 사람)의 앱 — D508 의 후속인 역할에 맞춘 화면(#406 의 옵션 2, features/people/memberAccess.js). 레일에는 그 사람이 쓸 수 있는
// 주 탭(Workspace · Skills)만 서고 첫 화면은 Workspace 다. Chat · Agent Hub · Routines · Inbox · 보조 탭(Runs · Usage) · Studio 는 PC 주인의 것이라 어느 길로도
// 열리지 않는다(아래 `go`). 팔레트는 그 탭과 Settings 의 Memory 자리, 화면과 상관없는 동작(Settings · 글 밀도)만 낸다
// 멤버의 Skills(D698 D6)는 Studio 없이 혼자 서는 같은 Skills 보기다 - 길의 거름이 닫은 손잡이(만들기 · 번들)는 그리지 않는다
// 멤버의 Tasks(D601 - 보드가 열린 판에서만 MEMBER_TABS 에 든다)는 주인의 Tasks 와 같은 레일 자리에 서되 글이 다르다.
// 그 사람의 조직의 일을 읽기만 한다(범위 Organization, 결과 · 이동 단추 없음 - tabs/Tasks.jsx 의 `member`)
const MEMBER_TASKS_TAB = { id: 'tasks', label: 'Tasks', icon: IconTasks, desc: "Follow your organization's tasks, read only" }
const MEMBER_SKILLS_TAB = { ...TABS_STUDIO_VIEWS[0], desc: 'Read the shared skills and evals' }
// 사람 여럿 모듈은 등록부의 `people` 슬롯으로 읽는다(C2-26) — 그 폴더가 없는 판에서는 멤버 앱이 없다(`isMemberApp` 이 늘 거짓). 옛 조직 창(D540)은 걷었다 -
// 조직은 Workspace 한 곳에서 만들고 고르고 관리한다(D674, `team` 슬롯)
const { MEMBER_HOME, MEMBER_TABS, isMemberApp } = extensionSlot('people')
const MEMBER_RAIL = MEMBER_TABS.map((id) => (id === 'tasks' ? MEMBER_TASKS_TAB : id === 'skills' ? MEMBER_SKILLS_TAB : TABS_NABLA.find((t) => t.id === id))).filter(Boolean)
const MEMBER_PALETTE_TABS = PALETTE_TABS.filter((t) => MEMBER_TABS.includes(t.id) || t.id === 'memory')
  .map((t) => (t.id === 'memory' ? { ...t, desc: 'In Settings — read the team memory shared with you' } : t.id === 'tasks' ? { ...t, desc: MEMBER_TASKS_TAB.desc }
    : t.id === 'skills' ? { ...t, desc: MEMBER_SKILLS_TAB.desc } : t))
// Apps 자리 - MCP 가 없는 설치(공개판, D663)에는 Apps 가 없어 팔레트에서도 뺀다(lib/features.js). 주인의 표 그대로라 멤버 글로 바꾸지 않는다
const PALETTE_NO_APPS = PALETTE_TABS.filter((t) => t.id !== 'apps')
const MEMBER_ACTIONS = new Set(['settings'])
// 채팅 엔진의 Del 이 승인을 청한 계획(D652)의 수 - 설계 어시스턴트 확장의 `inbox` 슬롯이 낸다. 슬롯이 없는 판(Del 없는 공개판)에는 읽기도 수도 없다.
// 슬롯은 앱 수명 동안 그대로라 훅의 수가 바뀌지 않는다
const noDesignPlans = () => 0
const { useCount: useDesignPlanCount = noDesignPlans } = extensionSlot('assistant')?.inbox || {}
// 받는 주인의 허락을 기다리는 조직 메시지의 수(D676 - `team` 슬롯의 `inbox`, M2) - Inbox 의 `Needs you` 에 서므로 그 수에 든다. 슬롯이 없는 판에는 읽기도 수도 없다
const { inbox: orgInbox, forgetKept } = extensionSlot('team')
const { useCount: useOrgMessageCount = noDesignPlans } = orgInbox || {}
// 에이전트가 잠근 기억을 읽게 해 달라고 청한 수(D785 - `people` 슬롯의 `inbox`) - Inbox 의 `Needs you` 에 서므로 그 수에 든다
const { useCount: useMemoryRequestCount = noDesignPlans } = extensionSlot('people').inbox || {}

// 내 모델을 갖추는 화면(D810 - `labs` 슬롯). 없는 판(공개판)에는 그리로 가는 단추도 팔레트 줄도 없다
const { LabsPane } = extensionSlot('labs')
// 탭을 덮는 화면(Studio · Labs)을 숨긴다 - 하던 일은 그대로 남는다
const hidden = (cover) => (cover ? { ...cover, visible: false } : cover)

// 첫 화면 문(lib/liveData.js 의 `setShellDataOpen`) - `ready`(Chat 이 아닌 화면 · Chat 의 런타임이 섰다)가 참이 되거나 요청이 떠날 수 있게 된 뒤 `SHELL_DATA_WAIT_MS` 가 지나면 열리고 그 뒤로
// 닫히지 않는다. D927: `ready` 가 선 그림이 아니라 그 효과가 다 돈 다음 그림에서 열어, 막 연 화면(Chat · Inbox · Tasks)의 청크와 본 읽기가 곁 폴링보다 먼저 HTTP/1.1 소켓을 잡는다.
// 그 한 차례를 프레임으로 기다리지 않는다 - 보이지 않는 창(뒤에 연 브라우저 탭)에는 프레임이 오지 않아 레일의 수와 알림이 그 창을 볼 때까지 서지 않는다
function useShellDataGate(ready) {
  const [passed, setPassed] = useState(false)
  useLayoutEffect(() => {
    setShellDataOpen(passed)
    return () => setShellDataOpen(true)
  }, [passed])
  useEffect(() => {
    if (passed) return undefined
    if (ready) { setPassed(true); return undefined }
    let timer = null
    let live = true
    requestsOpen().then(() => { if (live) timer = setTimeout(() => setPassed(true), SHELL_DATA_WAIT_MS) })
    return () => { live = false; clearTimeout(timer) }
  }, [passed, ready])
  return passed
}

export default function App() {
  return <AccessGate><AppContent /></AccessGate>
}

function AppContent() {
  useKeepAwakeController()
  // 사람 여럿 모드(LP2 · D482)에서 이 PC 의 owner 세션(토큰 · Google, D507)이면 계정 팝오버에 서버 표시와 접속 인원이 선다. 입구가 읽은 상태를 그대로 받는다.
  // 이 PC 에서 앱을 연 멤버(`member`)는 역할에 맞춘 앱이다 - 주인 몫의 탭 · 덮개 · 주기 읽기가 없다(위 MEMBER_RAIL). 앱은 입구가 상태를 읽은 뒤에야 올라오므로 첫 그림부터 안다
  const { status: access } = useAccessStatus()
  const member = isMemberApp(access)
  const home = member ? MEMBER_HOME : 'chat'
  const [tab, setTab] = useState(home)
  const [automationOwner, setAutomationOwner] = useState(null)
  const openAutomations = (req) => {
    setAutomationOwner(typeof req === 'string' ? { id: req, nonce: Date.now() } : { ...(req || {}), nonce: Date.now() })
    goSidebar('automations')
  }
  // Inbox 에서 고른 보고의 id - Inbox 의 목록과 본문이 같은 값을 본다(D571)
  const [inboxPick, setInboxPick] = useState(null)
  // Tasks 에서 연 일의 ref(D590) - Tasks 의 카드 · Team 상세 › Tasks · Inbox 의 카드가 같은 상세를 연다(`lib/taskBoardNav.js` 의 사건)
  const [taskPick, setTaskPick] = useState(null)
  // ⚠️ 처음 열리는 탭을 반드시 넣는다 — `pane()` 은 `visited[id]` 일 때만 그린다.
  const [visited, setVisited] = useState(() => ({ [home]: true }))
  // 팔레트의 에이전트 목록 — 로스터가 원천이다(공용 저장소 lib/liveData.js)
  const live = useLiveRegistry()
  const roster = live.roster || NO_ROWS
  // Agent Hub 의 팀으로 가는 청 `{ id, nonce }` — 별칭 `org`(⌘K · 화면 안의 이동 · 팀 열기)가 올린다. id 가 있으면 그 팀을, 없으면 홈의 Agent Teams 를
  // 보인다 - 갈 곳을 청 안에 들어 앞서 연 팀의 id 가 다음 청(⌘K 의 Agent Teams)에 남지 않는다
  const [teamsRequest, setTeamsRequest] = useState(null)
  const [agentsRequest, setAgentsRequest] = useState(0)
  // 다른 탭 · 화면에서 Agent Hub 로 왔다 - 연 보기를 닫고 홈을 연다(D746). `{ nonce, ask }` 이고 받는 쪽은 AgentHub 의 `homeRequest` 다(`ask` 는 미저장 변경을 물을지)
  const [hubHomeRequest, setHubHomeRequest] = useState(null)
  // ⌘K 의 Apps(옛 Apps 탭의 id `apps`)가 올리는 신호 — 연 에이전트 상세는 그대로 두고 그 앱 자리를, 연 상세가 없으면 첫 에이전트의 것을 편다(tabs/Agents.jsx)
  const [appsRequest, setAppsRequest] = useState(0)
  // Studio(D532 · D698 · D769) - 탭을 덮는 제작 표면이다. 보기(`mode`)는 Workflows(고정 흐름 팀의 캔버스) · Agents · 그리고 에이전트가 쓰는 것들의 도서관 Tools · Skills · Apps 다.
  // 값은 null 이거나 `{ mode, workflow: null | { id }, focus: { [보기]: { kind?, id, nonce } }, from, visible, request }`.
  // `workflow` 는 캔버스에 연 흐름이다(id 가 null 이면 새 흐름, `workflow` 가 null 이면 연 것이 없다). 다른 흐름을 열면 캔버스를 새로 올리므로 미저장 작업본을 먼저 묻는다(`request`).
  // `focus` 는 보기마다 열어 달라는 항목이다(받은 보기가 거둔다 - 캔버스와 상관없어 묻지 않는다). 에이전트 만들기는 Studio 가 아니라 Agent Hub 다(D699 - 명세 8.5 D13):
  // ⌘K 의 New agent 는 Agent Hub 의 New agent 창, Advanced agent setup… 은 Agent Hub 캔버스의 만들기 폼이다
  const [studio, setStudio] = useState(null)
  // Labs(D810) - 내 모델을 갖추는 화면이다. Studio 처럼 탭을 덮고 둘 가운데 하나만 보인다. 값은 null 이거나 `{ view, focus: { view, id?, endpoint?, add?, nonce } | null, from, visible }` 이고
  // `focus` 는 열어 달라는 것이다(features/labs/LabsPane.jsx). 숨겨 둔 Labs 를 그냥 열면 보던 자리 그대로다
  const [labs, setLabs] = useState(null)
  const covered = Boolean(studio?.visible || labs?.visible)
  // 보기마다의 떠남 확인. 그 보기를 내리는 길(Close · 다른 흐름 열기)은 그 보기의 확인을 지난다
  const studioGuards = useRef({})
  const studioRequest = useRef(0)
  // 보기 하나의 미저장 작업을 묻는다. 확인 창은 그 보기 안에 그려지므로 잃을 것이 어딘가에 있으면 묻기 전에 그 보기를 드러낸다 - 숨은 칸(display: none)에 갇히면
  // Cancel · Discard 를 누를 수 없다. 확인이 없는 보기(안 열었다 · 내려갔다)는 묻지 않는다
  const askStudioView = async (view) => {
    const ask = studioGuards.current[view]
    if (!ask) return true
    if (getDirtySnapshot().dirty) setStudio((s) => (s ? { ...s, mode: view, visible: true } : s))
    return ask()
  }
  // Settings 를 떠나는 길(Done · Esc · 레일 · 팔레트 · 화면 안의 이동 · Studio · 업데이트 창)은 모두 이 문을 지난다 - 칸 안에 저장하지 않은 작업(D492, `settingsScope`)이
  // 있으면 버릴지 먼저 묻는다. 겹친 부름은 질문 하나를 나눠 쓰고, 허락받은 길 안의 부름(openProject → go)은 다시 묻지 않는다. 잃을 것이 없으면 그 자리에서 바로 간다
  const [settingsScope] = useState(createDirtyScope)
  const { askConfirm, askEl } = useAsk()
  const settingsLeave = useRef({ pending: null, granted: false })
  const leaveSettings = (proceed, onCancel = null) => {
    const leave = settingsLeave.current
    if (leave.granted || !settingsScope.dirty()) { proceed(); return }
    leave.pending ||= askConfirm('Discard unsaved changes?', { hint: 'A setting you are editing is not saved.', confirmLabel: 'Discard', danger: true })
      .finally(() => { leave.pending = null })
    leave.pending.then((ok) => {
      if (!ok) { onCancel?.(); return }
      leave.granted = true
      try { proceed() } finally { leave.granted = false }
    })
  }
  const openStudio = (mode, target = null) => {
    if (member) return                  // Studio 는 주인의 표면이다 - 화면 안의 이동도 멤버에게는 열지 않는다
    leaveSettings(() => { enterStudio(mode, target) })
  }
  const enterStudio = async (mode, target) => {
    setSettings(false)
    setLabs(hidden)
    if (mode !== 'workflows') {
      const asked = target && { [mode]: { ...target, nonce: ++studioRequest.current } }
      const fresh = { workflow: null, request: ++studioRequest.current }
      setStudio((s) => ({ ...(s || fresh), mode, focus: { ...s?.focus, ...asked }, from: tab, visible: true }))
      return
    }
    if (studio?.workflow && studio.workflow.id === target) { setStudio((s) => ({ ...s, mode, from: tab, visible: true })); return }
    // 다른 흐름 · 새 흐름은 캔버스를 새로 올린다 - 숨겨 둔 작업본도 버릴지 묻는다
    if (studio?.workflow && !(await askStudioView('workflows'))) return
    const request = ++studioRequest.current
    setStudio((s) => ({ ...s, mode, workflow: { id: target }, from: tab, visible: true, request }))
  }
  const closeStudio = async () => {
    for (const view of Object.keys(studioGuards.current)) if (!(await askStudioView(view))) return
    const from = studio?.from
    setStudio(null)
    if (from) go(from)
  }
  // Agent Hub 의 Studio 단추 · 팔레트의 Open Studio — 숨겨 둔 Studio 가 있으면 그 자리 그대로 다시 보이고, 없으면 Workflows 로 연다(D532 · D698).
  // 어느 입구든 Close 가 돌아갈 탭(`from`)은 지금 탭이다 - 숨겨 둔 Studio 를 다른 탭에서 다시 열면 그 탭으로 돌아간다
  const showStudio = () => leaveSettings(() => {
    setSettings(false)
    setLabs(hidden)
    if (studio) setStudio((s) => ({ ...s, from: tab, visible: true }))
    else if (!member) setStudio({ mode: 'workflows', workflow: null, from: tab, visible: true, request: ++studioRequest.current })
  })
  // Studio 머리의 보기 전환 - 연 흐름과 고른 항목은 그대로다(보기는 숨긴 채 남는다)
  const studioView = (mode) => setStudio((s) => (s ? { ...s, mode } : s))
  // Labs 를 여는 길 하나 - Labs 가 없는 판과 멤버의 앱에는 null 이고, 받은 화면은 그 단추를 그리지 않는다
  const openLabs = LabsPane && !member ? (focus = null) => leaveSettings(() => {
    setSettings(false)
    setStudio(hidden)
    setLabs((old) => ({ view: focus?.view || old?.view || 'models', focus: focus ? { ...focus, nonce: Date.now() } : old?.focus || null, from: tab, visible: true }))
  }) : null
  const closeLabs = () => {
    setLabs(null)
    go(labs.from)
  }
  // 대화 기록 판(app-frame AF3)은 Nabla 의 채팅 화면과 함께 걷었다(D654). 주인의 Inbox · Tasks 는 Chat 의 런타임 보기다(D660) - 아래 둘은 런타임이 서지 않은 판의
  // 전체 화면(과 멤버의 Tasks)이 보이는가다. 런타임이 알린 보기(`engineViews.view` - 런타임의 `/nabla/*` 페이지)는 Chat 이 보이는 동안만 화면의 사실이다
  // Settings 칸(D670)은 본문 자리를 덮는다 - 덮인 동안 Chat 은 화면에 없다
  const [settings, setSettings] = useState(false)    // Settings 칸 - false | { section, pairLink } (계정 메뉴의 Settings · Ctrl+, · ⌘K · `#settings/<절>` · 셸의 문 · 엔진의 `nabla:open`)
  const [settingsLast, setSettingsLast] = useState(null)   // 칸이 지난번에 보인 절 - 절 없이 열면 거기서 연다
  const chatVisible = tab === 'chat' && !covered && !settings
  const inboxVisible = tab === 'inbox' && !covered
  const tasksVisible = tab === 'tasks' && !covered
  const engineViews = useEngineViews()
  // 엔진 상태 - 첫 화면 문과 팔레트의 `Settings: <Chat 절>` 이 읽는다
  const accountSession = isAccountSession(access)
  const engineRead = useEngineStatus(!member && !accountSession)
  // Chat 으로 열린 앱은 Chat 이 서기까지(늦어도 350ms) 곁 읽기를 미룬다 - 로스터 · Inbox 의 수 · 활동 · 세션 상태 · 터미널 · 승인 창 · 자동 등록 · 사용량 · 등급.
  // 상태가 이 판에 설 Chat 이 없다고 답하면(읽지 못함 · 구성되지 않음) 기다리지 않는다
  const noChatToWaitFor = engineRead.phase === 'failed' || (engineRead.phase === 'ready' && !isConfigured(engineRead.status))
  const shellDataReady = useShellDataGate(tab !== 'chat' || engineViews.ready || noChatToWaitFor)
  useEffect(() => (shellDataReady && !member && !covered ? startReadAhead(AHEAD_SCREENS) : undefined), [shellDataReady, member, covered])
  const extra = useExtraTab(access, !member && shellDataReady, tab, !!settings || covered)
  const extraTab = extra && railExtension.tab
  useEffect(() => {
    if (!extraTab && tab === railExtension?.tab.id) setTab(home)
  }, [extraTab, tab, home])
  const polling = !member && shellDataReady        // 이 PC 주인의 주기 읽기
  // 시작 승인 창이 물러서는 자리 둘 - 전체 화면 Inbox 에 카드가 선 일(`inboxCards` - Inbox 가 id 를 알린다. Settings 가 덮었으면 없다)은 그 일만, Chat 안의 런타임 Inbox
  // 페이지가 보이면(그 페이지가 Nabla 의 Inbox 보기를 같은 트리 안에 놓았다) 창 전체다
  const [inboxCards, setInboxCards] = useState(NO_ROWS)
  const cardsOnScreen = inboxVisible && !settings ? inboxCards : NO_ROWS
  const inboxShown = chatVisible && engineViews.view === 'inbox'
  const [palette, setPalette] = useState(false)
  const appsOn = useFeature('mcp')        // 팔레트의 Apps 자리(D663)
  const swarmOn = useFeature('swarm')     // 팔레트의 New swarm(D807)
  // 사람이 바뀌면(로그인 방식 + 사람 id) 앞사람의 화면 안 상태를 걷는다
  const who = `${access?.via || ''}:${guestId(access)}`
  const lastWho = useRef(who)
  useEffect(() => {
    if (lastWho.current === who) return
    lastWho.current = who
    forgetAnswers()
    forgetAgentStatuses()
    // 앞사람이 읽은 Tasks 보드(목록 · 거름 · 열린 상세)도 남지 않는다 - 주인 뒤의 멤버 판에 주인의 일이 한 번도 그려지지 않게(D601). 멤버는 조직 보드만 읽는다
    setTaskPick(null)
    resetTaskBoard()
  }, [who])  // eslint-disable-line react-hooks/exhaustive-deps
  // 같은 창에 멤버가 들어오면(주인이 로그아웃한 덮개에서 Google 로) 앞사람이 열어 둔 주인의 탭 · Studio · Labs · 팔레트 · 레일 팝오버 · 터미널 창에 남지 않고 멤버의 첫 화면으로 간다.
  // 숨은 화면은 그대로 산다(앱은 덮개 아래에 그대로다) - 멤버는 그 화면으로 가는 길이 없고, 거기서 도는 읽기는 입구가 꽂은 거름이 보내지 않는다. 주인이 다시 들어오면 레일만 넓어진다
  useEffect(() => {
    if (!member) return
    forgetKept()          // 주인이 다른 컴퓨터의 조직을 보며 이 브라우저에 남긴 것(D885)
    setStudio(hidden)
    setLabs(hidden)
    setPalette(false)
    setRailPop(null)
    setTerminalView(null)
    if (!MEMBER_TABS.includes(tab)) {
      setVisited((v) => ({ ...v, [MEMBER_HOME]: true }))
      setTab(MEMBER_HOME)
    }
  }, [member])  // eslint-disable-line react-hooks/exhaustive-deps

  // 레일 팝오버는 한 번에 하나다(app-frame) — null | 'needs' | 'terminals' | 'update' | 'usage' | 'account'. 항목이 여닫는 것은 아래 묶음(RailFooter)이고
  // 값 하나를 App 이 쥐어야 한 팝오버가 열리면 다른 것이 닫힌다. 팔레트(⌘K) · 웹 칸 알림(REVEAL_WEB_TAB)이 오면 닫는다
  const [railPop, setRailPop] = useState(null)
  // 셸 창의 업데이트(D148) — 거친 표지만('' · 'item' · 'dot'). 셸의 브리지가 없으면(브라우저로 연 웹) 늘 '' 이고 Update 항목 · 점이
  // 그려지지 않는다. 진행률 같은 자세한 상태는 그것을 그리는 작은 부품(계정 메뉴의 Update 줄 · UpdateDialog)만 구독한다.
  const updateMark = useDesktopUpdateMark()
  const titlebar = useDesktopTitlebar()
  const [updateOpen, setUpdateOpen] = useState(false)
  // 시작 승인 창이 그리다 넘어졌고 사람이 그 오류 카드를 닫았다 - 이 앱이 떠 있는 동안 창을 다시 띄우지 않는다(승인은 Inbox 카드에 그대로 있다)
  const [approvalsBroken, setApprovalsBroken] = useState(false)
  const [toast, setToast] = useState('')               // 한 줄 알림(알림 권한 거절)
  // 설정에서 API 키를 저장하면 가용성이 즉시 바뀐다 — 당장 재조회시킨다
  const [modelsSeq, setModelsSeq] = useState(0)
  // 계정 항목 단추(RailFooter 가 단다) — Settings 를 닫고 업데이트 창을 열 때 닫힌 창의 포커스가 돌아갈 자리
  const accountBtnRef = useRef(null)

  // 모델 가용성은 stale 해지기 쉬움 — 탭 전환 시 + 60초 간격(가려진 창은 쉬고 다시 보이면 곧바로)으로 재조회. 같은 순간에 표면(Team·Studio·Agents·Runs·Chat)이
  // 부르는 다시 읽기와는 공용 저장소가 한 벌로 합친다(D118 감사 F-13). 서버의 가용성 판정이 15초 캐시라 그보다 잦은 탭 전환은 같은 답을 다시 받을 뿐이다 -
  // 바꾼 뒤의 다시 읽기(force)와 표면 자신의 다시 읽기는 이 간격을 따르지 않는다.
  const registryReadAt = useRef(0)
  useEffect(() => {
    if (!polling) return undefined     // 로스터 · 모델은 PC 주인의 것이다(멤버에게 닫힌 길). 첫 화면 문이 열린 뒤에 읽는다
    const load = () => {
      registryReadAt.current = Date.now()
      refreshRegistry().catch(() => { registryReadAt.current = 0 })
    }
    const loadIfStale = () => { if (Date.now() - registryReadAt.current >= REGISTRY_TAB_GAP_MS) load() }
    loadIfStale()
    return intervalWhileVisible(loadIfStale, 60_000)
  }, [tab, polling])
  // 설정에서 키를 저장한 **뒤의** 다시 읽기는 force 다(V2-F-9) — 기본 호출은 도는 요청에 합쳐지는데, 그 요청은 저장
  // 전에 떠났을 수 있어 가용성 점이 다음 주기(최대 60초)까지 낡았다. liveData.js 의 force 계약 그대로.
  useEffect(() => { if (modelsSeq) refreshRegistry(true).catch(() => {}) }, [modelsSeq])

  // 테마 — 첫 칠은 index.html 의 스크립트가 이 브라우저의 사본으로 했다. 정본(설정 파일의 theme)으로 한 번 맞추고, System 이면
  // OS 의 밝기를 따라간다
  useEffect(() => { watchSystemTheme(); syncThemeFromSettings() }, [])

  // 데스크톱 셸이 앱 화면의 링크 · 새 창을 시스템 브라우저가 아니라 Chat 의 웹 탭으로 열었다(D193) — 그 탭이 바로 보이게 전역 덮개(Settings ·
  // 팔레트 · 레일 팝오버)를 닫고 Chat 으로 간다(그 칸을 고르는 것은 browserBridge). Chat 이 아직 마운트되지 않았어도 놓치지 않게 브리지를
  // 여기서 붙인다. 리스너는 한 번 걸고 판정은 지금의 렌더에서 읽는다(`revealRef`) - `go` 가 지금의 세션(`member`)을 보므로 첫 렌더의 것을 쥐면, 같은 창에서
  // 주인 → 멤버로 바뀐 뒤의 알림이 멤버에게 Chat 을 열고 멤버 → 주인 뒤의 알림은 주인의 Chat 을 막았다(#406 Codex 교차 리뷰 P2). 멤버의 앱에는 Chat 이 없으므로
  // 그때는 덮개도 닫지 않고 아무것도 하지 않는다.
  const revealRef = useRef(null)
  revealRef.current = () => {
    if (member) return
    setPalette(false)
    setRailPop(null)
    goSidebar('chat')
  }
  useEffect(() => {
    const show = () => revealRef.current?.()
    window.addEventListener(REVEAL_WEB_TAB, show)
    bindBrowserBridge()
    return () => window.removeEventListener(REVEAL_WEB_TAB, show)
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps

  // 전역 ⌘K / Ctrl+K는 화면이 보일 때 이미 받아야 한다. 팔레트와 레일 팝오버는 배타다.
  // ⌘, / Ctrl+, 는 Settings 를 연다(D576 - 계정 메뉴의 Settings 줄이 이 키를 적는다). 열린 팔레트 · 레일 팝오버는 닫는다.
  // 다른 창(aria-modal)이 떠 있으면 열지 않는다 - 창들은 같은 층이라 먼저 그려지는 Settings 가 그 창 뒤에 깔린 채 포커스만 가져간다(팔레트만은 닫고 연다)
  // Chat 의 런타임 안(그 안에 선 Nabla 의 보기는 아니다)의 ⌘K 는 런타임의 팔레트다 - 이 창은 받지 않는다. ⌘, 는 어디서든 Nabla 의 Settings 다
  const togglePaletteByKey = () => {
    // 업데이트 완료 안내 창이 떠 있는 동안은 뒤에서 팔레트가 열려 포커스를 빼앗지 않게 한다
    if (document.querySelector('[data-testid="just-updated-dialog"]')) return
    setRailPop(null)
    setPalette((p) => !p)
  }
  const openSettingsByKey = () => {
    const windows = Array.from(document.querySelectorAll('[aria-modal="true"]'))
    if (windows.some((el) => el.getAttribute('data-testid') !== 'palette')) return
    setRailPop(null)
    setPalette(false)
    setSettings((s) => s || { section: null })
  }
  const keysRef = useRef(null)
  keysRef.current = { togglePaletteByKey, openSettingsByKey }
  useLayoutEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        if (insideRuntime(e.target)) return
        e.preventDefault()
        keysRef.current.togglePaletteByKey()
      } else if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key === ',') {
        e.preventDefault()
        keysRef.current.openSettingsByKey()
      }
    }
    window.addEventListener('keydown', onKey)
    // 맥 앱의 메뉴 막대에 있는 Settings… 는 ⌘, 와 같은 일이다(D832)
    const offMenu = desktopMenu()?.onSettings(() => keysRef.current.openSettingsByKey())
    return () => {
      window.removeEventListener('keydown', onKey)
      offMenu?.()
    }
  }, [])

  // Settings 를 여는 함수 하나(D670 - 설계 3.5). 절 id 는 닫힌 목록(components/settings/sections.js)이고 모르는 값은 아무것도 열지 않는다. 별칭 `members` 는 Account 절이다(D674 - 옛 조직 창은 걷었다)
  // (그 절에 People on this computer 가 선다 - 멤버 앱은 그 사람의 접근 줄). 빈 값은 칸이 지난번 자리에서 열린다
  const openSettings = (raw = null, pairLink = null) => {
    const target = settingsTarget(typeof raw === 'string' ? raw : null)
    if (!target) return
    setRailPop(null)
    setPalette(false)
    setSettings({ section: target.section, pairLink })
  }
  const closeSettings = () => leaveSettings(() => setSettings(false))
  const openExtra = useRef(null)
  openExtra.current = () => { if (extraTab) goSidebar(extraTab.id) }
  const openSettingsRef = useRef(null)
  openSettingsRef.current = openSettings
  // 해시 깊은 연결 `#settings/<절>`(D670) - 앱을 열 때와 해시가 바뀔 때 연다. 연 뒤 해시는 지운다(새로 고침이 칸을 다시 열지 않게)
  useEffect(() => {
    const fromHash = () => {
      const section = settingsHashSection(window.location.hash)
      if (section !== null) openSettingsRef.current?.(section || null)
      else if (extraTab && window.location.hash === '#' + extraTab.id) openExtra.current()
      else return
      try { window.history.replaceState(null, '', window.location.pathname + window.location.search) } catch { /* 주소를 못 바꾸는 창 */ }
    }
    fromHash()
    window.addEventListener('hashchange', fromHash)
    return () => window.removeEventListener('hashchange', fromHash)
  }, [extraTab])

  // 사람이 누른 링크(데스크톱 셸) - 페어링 링크(D725)는 Settings › Computers 를 열고 거기서 이을지, 초대 링크(D780)는 Workspace 의 Join 창에서 들어갈지 묻는다
  useEffect(() => {
    const shell = member ? null : desktopPairLink()
    if (!shell) return undefined
    const open = async () => {
      const text = (await shell.take()) || ''
      if (text.startsWith('nabla-pair://join/')) {
        inviteRef.current = text
        await firstRunWindow.decided()                 // 처음 켠 앱이면 첫 실행 안내가 먼저다
        openInviteRef.current()
      } else if (text) openSettingsRef.current?.('connect', { text })
    }
    open()
    return shell.onArrived(open)
  }, [member])

  // 받은 id 는 자리로 푼다(lib/tabPlaces.js) — `org` 는 Agent Hub 의 Agent Teams 구역, `apps` 는 Agent Hub 의 에이전트(상세가 열려 있으면 그 Apps 보기),
  // `memory` 는 Settings 의 Memory 절이다. Settings 는 덮개라 탭과 Studio 를 그대로 둔다(`settings` 는 false · true · { section } 이다).
  const go = (raw, { teamId = null } = {}) => {
    const place = tabPlace(raw)
    if (place.settings) { openSettings(place.settings); return }
    const id = place.tab
    // 멤버에게 없는 화면은 어느 길(레일 · 팔레트 · 화면 안의 이동 · 웹 칸 알림)로도 열지 않는다
    if (member && !MEMBER_TABS.includes(id)) return
    if (!extraTab && id === railExtension?.tab.id) return
    // 주인의 Skills 는 Studio 의 Skills 보기다(D698) - 탭 칸을 따로 그리지 않는다
    if (!member && id === 'skills') { openStudio('skills'); return }
    // 탭으로 가면 그 탭이 보인다 - 본문을 덮은 Settings 칸은 닫는다(D670)
    leaveSettings(() => {
      setSettings(false)
      setStudio(hidden)
      setLabs(hidden)
      setVisited((v) => ({ ...v, [id]: true }))
      setTab(id)
      if (place.section === 'teams') setTeamsRequest((request) => ({ id: teamId, nonce: (request?.nonce || 0) + 1 }))
      if (place.section === 'apps') setAppsRequest((n) => n + 1)
    })
  }

  // D927: Chat 이 아직 서지 않았으면 독립 Inbox · Tasks 를 바로 연다.
  // Chat 이 선 뒤 Chat 으로 가거나 다시 열면 같은 React 인스턴스가 포털로 옮겨가 입력과 선택을 유지한다.
  const [handingOverView, setHandingOverView] = useState(null)
  useEffect(() => {
    if (!handingOverView) return undefined
    if (tab !== 'chat' || settings) {
      setHandingOverView(null)
      return undefined
    }
    const timer = setTimeout(() => setHandingOverView(null), 500)
    return () => clearTimeout(timer)
  }, [handingOverView, tab, settings])
  const pickInView = (view, pick) => {
    if (pick === undefined) return
    if (view === 'tasks') setTaskPick(pick)
    else if (view === 'inbox') setInboxPick(pick)
  }
  const openFullView = (view, pick) => {
    pickInView(view, pick)
    go(view)
  }
  const openChatView = (view, pick) => leaveSettings(() => {
    if (view === 'inbox') Inbox.preload()
    else if (view === 'tasks') Tasks.preload()
    const { ready } = engineViewsNow()
    if (!ready) { openFullView(view, pick); return }
    if (tab === view) setHandingOverView(view)
    pickInView(view, pick)
    requestOpenView(view)
    openChat()
  })
  // 승인 알림(Tasks 의 `Open in Inbox` · 비용 승인 · 엔진이 없는 Chat 의 `Open Inbox`)으로 Inbox 를 열 때는 앞서 연 보고 선택을 비워 대기 카드가 맨 위에 바로 서게 한다
  const openInboxRequests = () => { if (!member) openChatView('inbox', null) }

  // 레일로 오는 이동(`restore`)은 Agent Hub 가 이미 보이면 연 상세를 그대로 두고, 다른 탭 · 화면(Settings 칸 · Studio 가 덮은 때 포함)에서 오면 홈을 연다(D746 - 옛 규칙은
  // 레일로 돌아와도 상세를 유지했다). Open Agent Hub · 팔레트의 명시 목적지는 에이전트 관리 목록을 드러낸다(옛 Chat 의 Manage agents 는 D654 에서 걷었다).
  // 제 도착지를 스스로 여는 길(`keep` - 에이전트 상세 · New agent · New team)은 목록 신호를 올리지 않는다 - 그 신호가 연 화면을 다시 닫는다.
  // `apps` 는 그 목록 신호(agentsRequest)를 올리지 않는다 — 그 신호가 연 상세를 닫고 홈으로 돌린다. Apps 는 appsRequest 하나다(연 에이전트 상세는 그대로 두고 그 앱 자리를 편다).
  // 주인의 Inbox · Tasks(팔레트 · `Open Inbox` · Tasks 의 `Open in Inbox`)는 Chat 의 엔진 보기로 간다(`openChatView`) - 멤버의 Tasks 는 레일의 탭 그대로다
  const goSidebar = (id, { restore = false, keep = false } = {}) => {
    const place = tabPlace(id)
    if (place.settings) { go(id); return }
    if (!member && isChatView(place.tab)) { openChatView(place.tab); return }
    if (place.tab !== extraTab?.id && !TABS.find((t) => t.id === place.tab)) return
    const away = !hubShown()
    leaveSettings(() => {
      go(id)
      if (keep || place.tab !== 'agents' || place.section) return
      if (!restore) setAgentsRequest((n) => n + 1)
      else if (away) askHubHome(true)
    })
  }
  // 지금 Agent Hub 가 보이는가 - 탭이 Agent Hub 이고 Settings 칸 · Studio · Labs 가 덮지 않았다
  const hubShown = () => tab === 'agents' && !settings && !covered
  const askHubHome = (ask) => setHubHomeRequest((r) => ({ nonce: (r?.nonce || 0) + 1, ask }))

  // ⌘K 팔레트의 팀 선택 → Agent Hub 에서 그 팀을 연다. 청의 nonce 는 같은 팀을 다시 골랐을 때(홈으로 나갔다가 또 고르는 경우)도 열리게 하는 장치다
  // Studio 가 팀을 저장했다 — Agent Teams 목록을 다시 읽게 하는 신호(탭이 숨어 있어도)
  const [teamsNonce, setTeamsNonce] = useState(0)
  const openInOrg = (id) => go('org', { teamId: id })

  // Skills 의 Used by 링크를 기존 상세 화면으로 잇는다 - 에이전트는 Agent Hub 의 그 에이전트(D698 - Studio 에는 에이전트 화면이 없다). 부착 선택기가 주는 탭 id도 그대로 받는다.
  // 문맥 값은 한 번만 만든다 - 렌더마다 새 함수면 그 문맥을 읽는 Skills 화면이 셸이 그려질 때마다 같이 그려진다(runNavigation 과 같은 꼴)
  const navigateRepositoryRef = useRef(null)
  navigateRepositoryRef.current = (target) => {
    if (typeof target === 'string') return goSidebar(target)
    if (target?.kind === 'inbox') return openInboxRequests()
    if (target?.kind === 'agent') return openAgentPage(target.agentId)
    if (target?.kind === 'run') return openRun(target.runId)
    if (target?.kind === 'team') openInOrg(target.teamId)
  }
  const [navigateRepository] = useState(() => (target) => navigateRepositoryRef.current(target))

  // Chat 탭(채팅 엔진)으로 간다 - Chat pane 에 초점을 준다(D660 1, Chat pane 에는 웹 칸이 들지 않는다). 입력칸에 첫 글을 넣는 길은 없다 - Workspace 의 Open in Chat 은 Chat 을 열기만 한다.
  // `environmentId` 가 오면(Nabla Connect 의 Open in Chat, D684) Chat 이 그 PC 를 보인다 - 단추가 넘기는 클릭 이벤트처럼 글이 아닌 값은 무시한다
  const openChat = (environmentId, options) => leaveSettings(() => {
    if (typeof environmentId === 'string' && environmentId) requestOpenEnvironment(environmentId, { label: options?.label })
    showNablaChat(); go('chat')
  })
  // 첫 실행을 마쳤다 - 이은 컴퓨터나 고른 프로젝트가 있으면 Chat 을 거기서 연다. 둘 다 없으면 보던 자리 그대로다
  // 초대 링크로 처음 켠 앱이면 Chat 이 아니라 그 초대로 간다(D780)
  const startFromFirstRun = ({ computer, project }) => {
    if (inviteRef.current) openInvite()
    else if (computer) openChat(computer.environmentId, { label: computer.label })
    else if (project) leaveSettings(() => { showNablaChat(); go('chat'); openProjectInChat(project) })
  }
  // Agent Hub · Studio 의 에이전트 상세 `Chat`(엔진이 그 에이전트를 돌릴 때만 선다) - 런타임이 선 뒤 그 에이전트를 연다(features/engine-chat/openRequest.js). `where` 는 다른 컴퓨터에
  // 방금 만든 에이전트의 자리 `{ environmentId }` 다(D886)
  const openAgentInChat = (agentId, where) => leaveSettings(() => {
    if (typeof agentId === 'string' && agentId) requestOpenAgent(agentId, where)
    openChat()
  })
  // Tasks · Inbox 의 `Open in Chat`(D651 3단계) - 부탁은 `openInChat` 이 놓았다(features/engine-chat/engineStatus.js). 여기는 Chat 탭으로 가서 엔진 칸을 보이기만 한다.
  // 멤버의 앱에는 Chat 이 없다
  useEffect(() => (member ? undefined : onOpenInChat(() => openChat())), [member])  // eslint-disable-line react-hooks/exhaustive-deps
  // 작은 창(D841)이 이 창에서 열어 달라고 한 것 - 대화 하나 · Nabla 의 자리 하나, 둘 다 없으면 Chat 이다
  useEffect(() => (member ? undefined : desktopQuickWindow()?.onOpen((request) => {
    if (request.place) openNablaPlace(request.place)
    else if (!openInChat(request.threadId)) openChat()
  })), [member])  // eslint-disable-line react-hooks/exhaustive-deps
  // 에이전트 한 편의 화면 — 채팅의 고칠 단추(D519)가 그 에이전트의 Test · Log in · Install · Update 로 보낸다. 목록 처음으로 돌리는 신호(agentsRequest)는
  // 올리지 않는다(`keep`) — 그 신호가 연 화면을 다시 닫는다. 그 화면을 가리는 것은 받는 쪽이 닫는다: 열린 팀 상세는 AgentHub 가, Del 상세 · Hermes 가져오기는
  // Agents 가(`agentOpen` · `createRequest` — PR #284 리뷰)
  const [agentOpen, setAgentOpen] = useState(null)   // {id, nonce, signIn, update} - Chat 이 청한 로그인 카드 · 갱신 칸까지 연다
  // ⌘K 의 New agent(D699 - 명세 3.5) - Agent Hub 를 드러내고 그 New agent 창을 연다(옛 Studio 의 만들기 폼 자리). 새 청마다 한 번 연다. Labs 의 Make agent 는 이 PC 의 모델
  // (`localModel` - 그 이름표)을 고른 창을 연다(D810).
  // 다른 탭 · 화면에서 왔으면 창 아래도 홈이다(D746) - 미저장 변경이 있는 보기는 묻지 않고 그대로 둔다(`ask` 거짓 - 확인 창이 New agent 창과 겹쳐 뜨지 않게)
  const [newAgentRequest, setNewAgentRequest] = useState(null)
  const openNewAgent = (localModel = null) => {
    if (member) return
    const away = !hubShown()
    leaveSettings(() => {
      if (away) askHubHome(false)
      setNewAgentRequest({ localModel })
      goSidebar('agents', { keep: true })
    })
  }
  // ⌘K 의 New team - Agent Hub 를 드러내고 TeamForm 창을 연다(New workflow 는 Studio 캔버스). 숫자가 오를 때마다 한 번 연다. 창 아래는 New agent 와 같다(D746)
  const [newTeamRequest, setNewTeamRequest] = useState(0)
  const openNewTeam = () => {
    if (member) return
    const away = !hubShown()
    leaveSettings(() => {
      if (away) askHubHome(false)
      setNewTeamRequest((n) => n + 1)
      goSidebar('agents', { keep: true })
    })
  }
  // ⌘K 의 New swarm(D765) - 스웜은 저장하지 않고 바로 도는 실행이라 Runs 가 창을 연다
  const [newSwarmRequest, setNewSwarmRequest] = useState(0)
  const openNewSwarm = () => {
    if (member) return
    leaveSettings(() => { setNewSwarmRequest((n) => n + 1); goSidebar('runs') })
  }
  // 개인 에이전트를 붙이는 길(D813) - 프로젝트를 맡길 에이전트가 없을 때 그 창이 부른다
  const [setupRequest, setSetupRequest] = useState(null)
  // `computer` 는 본인의 다른 컴퓨터의 계정 하나다(D883 - `{ environmentId, agentId }`)
  const openProviders = (id = null, computer = null) => leaveSettings(() => {
    setSetupRequest({ id: typeof id === 'string' ? id : null, computer, nonce: Date.now() })
    goSidebar('agents', { keep: true })
  })
  const openAgentPage = (id, asked = null) => {
    if (!id) return
    leaveSettings(() => {
      setAgentOpen({ id, nonce: Date.now(), signIn: asked?.signIn === true, update: asked?.update === true })
      goSidebar('agents', { keep: true })
    })
  }

  // Workspace 에서 그 프로젝트(id) 또는 Add project 창(add)을 연다(엔진의 `nabla:open`). nonce 는 같은 프로젝트를 다시 골라도 열리게 한다
  const [projectRequest, setProjectRequest] = useState(null)
  const openTaskRoom = board => leaveSettings(() => { setProjectRequest({ board }); go('project') })
  const openProject = (id, add = false) => leaveSettings(() => { setProjectRequest({ id, add, nonce: Date.now() }); go('project') })
  const inviteRef = useRef('')                       // 받았으나 아직 열지 않은 초대 링크 - 첫 실행 안내가 떠 있으면 안내가 끝난 뒤에 연다
  const openInvite = () => {
    const link = inviteRef.current
    if (!link || firstRunWindow.getState().open) return
    inviteRef.current = ''
    leaveSettings(() => { setProjectRequest({ join: link, nonce: Date.now() }); go('project') })
  }
  const openInviteRef = useRef(null)
  openInviteRef.current = openInvite
  // 일 하나의 상세를 연다(D590) - Tasks 의 카드 · Team 상세 › Tasks · Inbox 의 카드가 같은 사건을 보낸다(같은 상세 · 같은 최신 상태). 런타임이 서 있으면 Chat 의 런타임
  // Tasks 페이지가 그 일을 고르고, 아니면 전체 화면의 Tasks 다(`openChatView` - 상태 setter 와 지금의 저장소만 써서 한 번 걸어도 된다)
  // 멤버 앱(이 PC 의 동료)에는 걸지 않는다 - Tasks 는 주인의 표면이고 라우트도 `HOST` 다
  useEffect(() => (member ? undefined : onOpenTask((ref) => openChatView('tasks', ref))), [member])  // eslint-disable-line react-hooks/exhaustive-deps
  // 프로젝트를 맡은 개인 에이전트(D813)의 두 길 - Inbox 의 보고 · 그 에이전트의 상세가 프로젝트의 방을, 방의 관리자 칸이 Providers 를 연다. 둘 다 주인의 화면이다
  useEffect(() => {
    if (member) return undefined
    const off = [onOpenProjectRoom((id) => openProject(id)), onOpenProviders((id) => openProviders(id)), onOpenRoutine((id) => openAutomations({ routineId: id }))]
    return () => off.forEach((stop) => stop())
  }, [member])  // eslint-disable-line react-hooks/exhaustive-deps

  // 팔레트에서 고른 항목 — 팀은 Agent Teams 상세에서 열고, 탭 · 자리로 가고, 에이전트는 Agent Hub 의 그 에이전트를 열고(D654 - 엔진은 상대를 미리 고를 길이 없다),
  // 동작은 그 자리에서 돈다. 권한 요청 같은 사용자 동작이 필요한 동작은
  // 이 클릭 · Enter 안에서 바로 불러야 하므로 닫기만 먼저 하고 await 없이 부른다.
  const onPaletteRun = (item) => {
    setPalette(false)
    if (item.kind === 'team') openInOrg(item.ref)
    else if (item.kind === 'tab') { if (item.ref === 'chat') showNablaChat(); goSidebar(item.ref) }
    else if (item.kind === 'agent') openAgentPage(item.ref)
    else if (item.run) item.run()
  }

  // 'Open in Runs' → 실행 기록 탭에서 해당 run 열기. `opts.trace` 면 그 run 의 Trace 를 펼쳐 연다(D639)
  const [runsFocus, setRunsFocus] = useState(null) // {id, seq, trace}
  const openRun = (id, opts) => leaveSettings(() => {
    setRunsFocus((p) => ({ id, seq: (p?.seq || 0) + 1, trace: opts?.trace === true }))
    go('runs')
  })
  // 답 칸들이 문맥으로 받는 같은 길(lib/runNavigation.js) — 함수는 한 번만 만든다(값이 바뀌면 memo 인 답 칸이 모두 다시 그려진다)
  const openRunRef = useRef(openRun)
  openRunRef.current = openRun
  const [runNavigation] = useState(() => (id, opts) => openRunRef.current(id, opts))
  // 지금 도는 run — 레일 Agent Hub 항목과 계정 메뉴의 Runs 줄의 표지(M3-B — 옛 Team 탭의 점이 Agent Teams 와 함께 Agent Hub 로 왔다). 승인 대기가 있으면 그것이 이긴다.
  // 셋 다 PC 주인의 것이다(도는 run · 승인 · Inbox · 터미널) - 멤버의 앱은 이 주기 읽기에 자리를 두지 않는다(옛 앱의 3초마다의 403 이 여기서 났다)
  const activity = useAgentActivity(polling)
  const inbox = useLiveInboxCounts(polling)
  // 사람을 기다리는 에이전트(TB4, D617 - PRD §13 Q4 권고)는 Inbox 의 `Needs you` 에 서므로 그 수에 든다. Nabla 가 만든 채팅 엔진 스레드의
  // 기다리는 요청(D651 3단계)도 거기에 선다
  const engineRequests = useLiveEngineRequests(polling)
  const agentsWaiting = agentsWaitingCount({ waitingRuns: activity.waitingRuns, approvals: activity.approvals, engineRequests: engineRequests.rows })
  // 봇 대화의 지시가 사람의 승인을 기다린다(D551 · D587) - 그 승인은 Inbox 가 연다(D654). 세션 상태(WP22)의 공용 주기가 센다
  const sessionStates = useLiveSessionState(polling)
  // 채팅 엔진의 Del 이 승인을 청한 계획(D652) - Inbox 의 `Needs you` 에 선다
  const designPlans = useDesignPlanCount(polling)
  const orgMessages = useOrgMessageCount(polling)
  const memoryRequests = useMemoryRequestCount(polling)
  // Inbox 의 나머지 결정 카드(하드 스톱 · 검증 기준선 · 비용 승인 · 깨우기 · 이어받기) - 카드는 보이는 Inbox 에서만 읽으므로 앱이 30초마다 따로 센다
  const decisions = useWaitingDecisions(polling)
  // 연결된 본인의 다른 컴퓨터의 기다림(D919) - 창이 보이면 60초마다(Inbox 가 열리면 15초마다) 읽어 레일의 수에 더한다
  const awayWaiting = useAwayWaitingCount(polling)
  // Inbox 에서 사람의 답을 기다리는 것의 수다(D900 · D919) - Chat 사이드바의 Inbox 줄과 레일의 Chat 항목이 같은 수를 센다. 읽지 않은 소식은 답할 것이 아니라서 세지 않고,
  // Inbox 줄이 굵은 글씨로 알린다
  const inboxWaiting = inbox.requestedCount + agentsWaiting + waitingBotChats(sessionStates.sessions) + designPlans + orgMessages + memoryRequests + decisions + awayWaiting
  // 연결(열쇠 · MCP)이 연 터미널(D491) - 에이전트가 열면 새로 고침 없이 사이드바에 줄이 늘고, 줄을 누르면 그 터미널의 창이 열린다
  const agentTerminals = useAgentTerminals(polling)
  const [terminalView, setTerminalView] = useState(null)     // {id} - 창에서 고른 터미널
  const [workspacePlace, setWorkspacePlace] = useState('')     // Workspace 의 지금 자리 이름(레일 툴팁 둘째 줄) - '' 이면 Personal
  const waitingCount = activity.waitingRuns.length
  const liveDot = waitingCount ? 'waiting' : activity.anyLive ? 'busy' : null
  // 레일 주 탭 항목의 표지와 툴팁 둘째 줄 — 탭 id 로 고르는 일은 여기서 한다(레일은 id 를 모른다, components/app/Rail.jsx).
  // Agent Hub: 일하는 에이전트가 있으면 도는 호이고(다른 run 이 사람을 기다려도 돈다), 둘째 줄에는 그 뜻에 옛 사이드바 `Agents` 의 미터 글(일하는 · 기다리는 에이전트 수)이 이어진다. 기다림은 Inbox 의
  // 수가 센다(TB4, D617) - 여기에는 표지를 달지 않고 둘째 줄이 말한다(D769)
  const railItemProps = {
    ...(extraTab && { [extraTab.id]: extra.itemProps }),
    agents: {
      badge: liveDot === 'busy' || activity.busyAgents.size > 0 ? { live: true } : null,
      status: agentHubStatus({ dot: liveDot, activity }),
    },
    // Workspace: 둘째 줄은 지금 자리 - Workspace 가 올린 조직 이름, 자리가 없으면(조직 없음 · 아직 안 읽음) `Personal` 이다(D669)
    project: { badge: null, status: workspacePlace || 'Personal' },
  }
  // Inbox 의 수 · 읽지 않은 소식의 표지와 Tasks 의 도는 호는 런타임 사이드바의 두 줄에 선다(D660 6 · D900 - 호스트의 `badges`, features/chat/runtimeHost.js).
  // 멤버의 앱에는 Chat 이 없다
  const newsUnread = inbox.unreadCount > 0
  useEffect(() => { if (!member) setViewCounts({ inbox: inboxWaiting, unread: newsUnread, live: activity.anyLive }) }, [member, inboxWaiting, newsUnread, activity.anyLive])

  // 런타임이 청한 Nabla 자리(`openPlace`, D670 - 계약 6절). 호스트(features/chat/runtimeHost.js)가 꼴을 닫힌 목록으로 이미 쟀다.
  // 여기서는 셸 자신의 입구로 그 자리를 열 뿐이다 - 아무것도 쓰거나 돌리지 않고, 받은 주소로 옮겨 가지 않으며, 청을 담아 두지 않는다
  const openShellPlace = (place, recovering) => {
    if (member || !place) return false
    if (place.place === 'settings') { openSettings(place.section || null); return }
    // 아래의 길은 저마다 Settings 를 닫는다(저장하지 않은 작업이 있으면 먼저 묻는다)
    if (place.place === 'agents') {
      // 다른 컴퓨터의 계정은 Providers 가 그 컴퓨터에서 연다. 모르는 에이전트 id 는 목록을 연다
      if (place.providers) openProviders()
      else if (place.environmentId) openProviders(null, { environmentId: place.environmentId, agentId: place.agentId })
      else if (place.agentId && roster.some((a) => a?.id === place.agentId)) openAgentPage(place.agentId, place)
      else if (recovering) return false
      else goSidebar('agents')
    } else if (place.place === 'teams') openInOrg(place.teamId)
    else if (place.place === 'usage') goSidebar('stats')
    else if (place.place === 'routines') { if (place.routineId) openAutomations({ routineId: place.routineId }); else goSidebar('automations') }
    else if (place.place === 'runs') { if (place.runId) openRun(place.runId); else goSidebar('runs') }
    else if (place.place === 'studio') {
      if (place.teamId) openStudio('workflows', place.teamId)
      else showStudio()
    }
    else if (place.place === 'workspace') {
      if (place.action === 'create-project') openProject(null, true)
      else go('project')
    }
  }
  const shellPlaceRef = useRef(openShellPlace)
  shellPlaceRef.current = openShellPlace
  useEffect(() => (member ? undefined : setPlaceOpener((place, recovering) => shellPlaceRef.current(place, recovering))), [member])
  // Connect 의 API 키 저장 뒤 "Make agent" 진입점(PR #906 `studioAgentHandoff.js`) - Chat 탭을 열기 전에도 항상 등록해 둔다(키 값은 받지 않는다)
  const openStudioAgentRef = useRef(null)
  openStudioAgentRef.current = createStudioAgentBuilderOpener({
    isMember: () => member,
    isChatUnavailable: () => engineRead.phase === 'failed'
      || (engineRead.phase === 'ready' && (!isConfigured(engineRead.status) || Boolean(managedPanel(engineRead.status)))),
    getModels: () => live.models || NO_ROWS,
    openBuildFlow: (draft) => new Promise((resolve) => {
      leaveSettings(() => {
        const { done } = requestOpenBuildAgent(draft)
        showNablaChat()
        go('chat')
        done.then(resolve, () => resolve({ ok: false, reason: 'chat_unavailable' }))
      }, () => resolve({ ok: false, reason: 'cancelled' }))
    }),
  })
  useEffect(() => (member ? undefined : registerStudioAgentBuilder((draft) => openStudioAgentRef.current(draft))), [member])
  // 루틴 · 에이전트 · 팀 · 스킬 · 프로젝트 만들기의 "Chat 에서 에이전트에게 부탁하기" 진입점 - Chat 엔진이 준비된 주인 세션에서만 켠다
  const assistedCreateReady = !member
    && engineRead.phase === 'ready'
    && isConfigured(engineRead.status)
    && !managedPanel(engineRead.status)
    && (engineRead.status.reachable !== false || engineRead.status.managed?.state === 'starting')
  const openAssistedCreateRef = useRef(null)
  openAssistedCreateRef.current = (draft) => new Promise((resolve) => {
    leaveSettings(() => {
      const { done } = requestOpenPromptDraft(draft)
      showNablaChat()
      go('chat')
      done.then(resolve, () => resolve({ ok: false, reason: 'chat_unavailable' }))
    }, () => resolve({ ok: false, reason: 'cancelled' }))
  })
  useEffect(() => (assistedCreateReady
    ? registerAssistedCreateOpener((draft) => openAssistedCreateRef.current(draft))
    : undefined), [assistedCreateReady])
  useEffect(() => { setChatShown(!member && chatVisible) }, [member, chatVisible])

  // 팔레트 동작 — 알림 · 설정. 라벨은 지금 상태를 말한다(`on — turn off`).
  const notify = useNotifySettings()
  // 엔진이 구성된 판인가 - 팔레트의 `Settings: <Chat 절>` 이 이것을 따른다(모르는 동안은 있다고 본다, SettingsPane 과 같은 규칙)
  const engineConfigured = engineShown({ member, account: accountSession, phase: engineRead.phase,
    configured: engineRead.phase === 'ready' && isConfigured(engineRead.status) })
  const notifyOn = notify.on && notify.permission === 'granted'
  const paletteActions = useMemo(() => {
    const list = [
      ...creationActions({ onNewAgent: () => openNewAgent(), onNewTeam: openNewTeam, onNewWorkflow: () => openStudio('workflows', null),
        onNewSwarm: swarmOn ? openNewSwarm : null, onOpenStudio: showStudio, onOpenTools: () => openStudio('tools'), onOpenServers: appsOn ? () => openStudio('apps', { kind: 'servers' }) : null,
        onOpenLabs: openLabs }),
      // Chat 옆에 웹 칸을 연다 - Nabla pane 에는 `+` 가 없다(D660)
      { id: 'browser-tab', label: 'New browser tab', keywords: ['web', 'page', 'website', 'address', 'url'], run: () => leaveSettings(() => { goSidebar('chat'); openWebTabBesideChat() }) },
      { id: 'settings', label: 'Open Settings', keywords: ['preferences', 'api keys', 'connect'], run: () => openSettings() },
      // `Settings: <절>`(D670 - 엔진의 설정 검색을 갈음한다). 멤버는 그 사람의 절만, 엔진이 구성되지 않은 판에는 Chat 묶음이 없다
      ...paletteSectionItems({ member, account: accountSession, engine: engineConfigured, mcp: appsOn }).map((item) => ({ ...item, run: () => openSettings(item.section) })),
    ]
    if (notify.permission !== 'unsupported') {
      list.push({ id: 'notify', label: notifyOn ? 'Run notifications: on — turn off' : 'Run notifications: off — turn on',
        keywords: ['notification', 'alert', 'browser', 'allow'],
        run: notifyOn ? disableNotify : () => { enableNotify().then((ok) => { if (!ok) setToast({ text: 'Notifications are blocked in this browser', tone: 'err' }) }) } })
      if (notifyOn) list.push({ id: 'notify-sound', label: notify.sound ? 'Notification sound: on — turn off' : 'Notification sound: off — turn on',
        keywords: ['chime', 'audio', 'sound'], run: () => setNotifySound(!notify.sound) })
    }
    return member ? list.filter((action) => MEMBER_ACTIONS.has(action.id) || action.id.startsWith('settings:')) : list
  }, [notifyOn, notify.permission, notify.sound, tab, studio, labs, member, accountSession, engineConfigured, appsOn, swarmOn])

  // 창이 포커스를 잃은 사이에 끝나거나 막힌 run 을 알린다 — 켜져 있고 권한이 있을 때만 구독한다(lib/useRunNotify.js)
  useRunNotify({ onOpenRun: openRun })

  // Chat 안의 Inbox · Tasks 보기가 받는 props(features/chat/ChatViews.jsx) - 전체 화면 Inbox · Tasks 와 같은 상태와 입구다
  // 값은 보이는지 · 고른 줄이 바뀔 때만 새로 만든다 - 입구 함수는 셸의 최신 것을 ref 로 부른다(셸이 그려질 때마다 Chat 안의 Inbox · Tasks 가 같이 그려지지 않는다)
  const chatShell = useRef(null)
  chatShell.current = { openProject, openTaskRoom, openRun, openStudio, go, openInOrg, openInboxRequests }
  const profile = useMemo(() => profileOf(access), [access])
  const chatViewProps = useMemo(() => ({
    chatVisible,
    profile,
    inbox: { selected: inboxPick, onSelect: setInboxPick, onOpenRun: (id, opts) => chatShell.current.openRun(id, opts),
      onOpenTeam: (id) => chatShell.current.openStudio('workflows', id), onOpenChat: () => chatShell.current.go('chat') },
    tasks: { onWorkspace: board => chatShell.current.openTaskRoom(board), selected: taskPick, onSelect: setTaskPick, onOpenRun: (id, opts) => chatShell.current.openRun(id, opts),
      onOpenTeam: (id) => chatShell.current.openInOrg(id), onOpenInbox: () => chatShell.current.openInboxRequests() },
    onOpenProject: (id) => chatShell.current.openProject(id),
  }), [chatVisible, profile, inboxPick, taskPick])

  // 탭은 한번 방문하면 유지(숨김) — 채팅·편집 상태가 탭 전환에 날아가지 않게.
  // 탭마다 오류 울타리를 둔다 — 한 탭의 렌더 예외가 다른 탭의 미저장 상태까지 지우지 않게(D118 감사 F-1).
  // Settings 칸이 본문을 덮은 동안은 아래 탭과 Studio · Labs 래퍼를 `inert` 로 막아 키보드 Tab/Enter 가 가려진 컨트롤로 새지 않게 한다(레일과 Settings 만 조작 가능).
  const pane = (id, el) => {
    const shown = tab === id && !covered
    return visited[id] && (
      <div key={id} className={shown ? 'h-full' : 'hidden'} inert={!!settings} aria-hidden={settings ? true : undefined}>
        <ErrorBoundary label={id === extraTab?.id ? extraTab.label : TABS.find((t) => t.id === id)?.label}><Held shown={shown} covered={!!settings}>{el}</Held></ErrorBoundary>
      </div>
    )
  }

  return (
    <RepositoryNavigation.Provider value={navigateRepository}>
    <RunNavigation.Provider value={member ? null : runNavigation}>
    <div className="flex flex-col h-full text-ink">
      {titlebar.mode === 'inset' && (
        <div className="flex shrink-0 desktop-drag" style={{ height: titlebar.height }} data-testid="desktop-titlebar-strip" aria-hidden="true">
          <span className="w-12 sidebar-material" /><span className="flex-1 border-l border-line bg-bg" />
        </div>
      )}
      <div className="flex flex-1 min-h-0">
      {/* 아이콘 레일(app-frame) — 48px, 보이는 글자 없음. 주 탭은 TABS_NABLA 를 nav 에 그리고(`end: true` 인 Workspace 는 Routines 바로 아래), 아래 묶음(RailFooter)이
          상태 항목 · 사용률 · 계정을 든다. Settings 칸이 열린 동안은 본문 아래 탭(Chat 등)이 레일에서 활성으로 켜지지 않는다. Chat 이 보이는 채 Chat 항목을 다시 누르면 Chat pane 에 초점을 준다 */}
      <Rail tabs={member ? MEMBER_RAIL : TABS_NABLA} extraTab={extraTab} current={settings ? null : tab} chatVisible={chatVisible} inboxWaiting={inboxWaiting}
        onSelect={(id, opts) => goSidebar(id, opts)} onHome={() => goSidebar(home, { restore: true })} homeLabel={member ? 'Go to Workspace' : 'Go to Chat'}
        itemProps={railItemProps} onIntent={preloadRailScreen}>
        <RailFooter popover={railPop} onPopover={setRailPop} member={member} inboxWaiting={inboxWaiting}
          terminalRows={agentTerminals.rows} onOpenTerminal={(id) => setTerminalView({ id })}
          onNotifyBlocked={setToast}
          updateMark={updateMark} onReviewUpdate={() => setUpdateOpen(true)}
          onOpenUsage={() => goSidebar('stats')}
          auxTabs={member ? NO_ROWS : TABS_AUX} tab={settings ? null : tab} settingsOpen={!!settings} onGoAux={(id) => goSidebar(id)} liveDot={liveDot} waitingCount={waitingCount}
          onOpenSettings={(section) => openSettings(typeof section === 'string' ? section : null)} onOpenUpdateDialog={() => setUpdateOpen(true)}
          accountButtonRef={accountBtnRef}
          sharing={isSharedSession(access)} sharingServer={access?.server ?? null} />
      </Rail>

      <main className="relative flex-1 min-w-0 overflow-hidden bg-bg border-l border-line">
        <SharedChatViewsProvider>
        <ChatViewProps.Provider value={chatViewProps}>{pane('chat', <Chat active={chatVisible} />)}</ChatViewProps.Provider>
        {pane('project', <Workspace active={tab === 'project' && !covered} person={access?.person?.id} guest={guestId(access)} request={projectRequest} onOpenChat={openChat} onPlace={setWorkspacePlace}
          onOpenSettings={(section) => openSettings(typeof section === 'string' ? section : null)} onOpenAutomations={member ? null : openAutomations} />)}
        {pane('agents', <AgentHub active={tab === 'agents' && !covered} onOpenChat={openAgentInChat} onOpenSkills={(id) => openStudio('skills', id ? { kind: 'bundles', id } : null)} onOpenRun={openRun} onOpenAutomations={openAutomations}
          newAgentRequest={newAgentRequest} newTeamRequest={newTeamRequest} setupRequest={setupRequest} agentsRequest={agentsRequest} homeRequest={hubHomeRequest} agentOpen={agentOpen} teamsRequest={teamsRequest} appsRequest={appsRequest} onOpenStudio={openStudio} onShowStudio={showStudio} onOpenLabs={openLabs} teamsNonce={teamsNonce} studioTeamId={studio?.workflow?.id || null} />)}
        {pane('automations', <Automations active={tab === 'automations' && !covered} ownerRequest={automationOwner}
          onOpenRun={openRun} onOpenTeam={openInOrg} />)}
        {/* D927: 독립 화면과 Chat 안의 Inbox · Tasks 가 같은 React 인스턴스를 공유한다 */}
        {pane('inbox', <SharedViewSlot view="inbox" embedded={false} active={inboxVisible} />)}
        {pane('tasks', member
          ? <Tasks key={who} onWorkspace={openTaskRoom} member active={tasksVisible} selected={taskPick} onSelect={setTaskPick} />
          : <SharedViewSlot view="tasks" embedded={false} active={tasksVisible} />)}
        {!member && (
          <SharedViewPortal
            view="inbox"
            handingOver={handingOverView === 'inbox'}
            onHandoverDone={() => setHandingOverView((cur) => (cur === 'inbox' ? null : cur))}
          >
            {({ embedded, active }) => (
              <ErrorBoundary label="Inbox">
                <Shown when={active && !settings}>
                  <Inbox embedded={embedded} active={active} selected={inboxPick} onSelect={setInboxPick}
                    onApprovalsShown={embedded ? null : setInboxCards}
                    onOpenRun={openRun} onOpenTeam={(id) => openStudio('workflows', id)} onOpenChat={() => go('chat')} />
                </Shown>
              </ErrorBoundary>
            )}
          </SharedViewPortal>
        )}
        {!member && (
          <SharedViewPortal
            view="tasks"
            handingOver={handingOverView === 'tasks'}
            onHandoverDone={() => setHandingOverView((cur) => (cur === 'tasks' ? null : cur))}
          >
            {({ embedded, active }) => (
              <ErrorBoundary label="Tasks">
                <Shown when={active && !settings}>
                  <Tasks key={who} embedded={embedded} active={active} onWorkspace={openTaskRoom} selected={taskPick} onSelect={setTaskPick}
                    onOpenRun={openRun} onOpenTeam={openInOrg} onOpenInbox={openInboxRequests} />
                </Shown>
              </ErrorBoundary>
            )}
          </SharedViewPortal>
        )}
        </SharedChatViewsProvider>
        {extraTab && pane(extraTab.id, <ExtraScreen key={extra.key} {...extra.props} />)}
        {/* 멤버의 Skills(D698 D6) - Studio 없이 혼자 서는 Skills 보기. 주인의 `skills` 는 Studio 를 연다(`go`) */}
        {member && pane('skills', <Repository active={tab === 'skills'} onNavigate={navigateRepository} />)}
        {studio && <div className={studio.visible ? 'h-full' : 'hidden'} inert={!!settings} aria-hidden={settings ? true : undefined}>
          <ErrorBoundary label="Studio"><Held shown={studio.visible} covered={!!settings}><BuilderStudio studio={studio} onOpenStudio={openStudio} onView={studioView}
            onClose={closeStudio} registerGuard={(view, fn) => { studioGuards.current[view] = fn }} SkillsView={Repository} onNavigate={navigateRepository}
            onFocusConsumed={(view, asked) => setStudio((s) => (s?.focus?.[view] === asked ? { ...s, focus: { ...s.focus, [view]: null } } : s))}
            onCurrentTeam={(id) => setStudio((s) => (s?.workflow && s.workflow.id !== id ? { ...s, workflow: { id } } : s))}
            onSaved={(id) => { setTeamsNonce((n) => n + 1); setStudio((s) => (s?.workflow ? { ...s, workflow: { id } } : s)) }}
            onOpenRuns={openRun} onOpenAgents={() => goSidebar('agents')} />
          </Held></ErrorBoundary>
        </div>}
        {labs && <div className={labs.visible ? 'h-full' : 'hidden'} inert={!!settings} aria-hidden={settings ? true : undefined}>
          <ErrorBoundary label="Labs"><Held shown={labs.visible} covered={!!settings}><LabsPane labs={labs} onView={(view) => setLabs((old) => (old ? { ...old, view } : old))} onClose={closeLabs}
            onMakeAgent={openNewAgent} onOpenAgent={openAgentPage} />
          </Held></ErrorBoundary>
        </div>}
        {pane('runs', <Runs active={tab === 'runs' && !covered} initialRun={runsFocus} newSwarmRequest={newSwarmRequest} onOpenTeam={openInOrg} />)}
        {pane('stats', <Stats active={tab === 'stats' && !covered} />)}
        {/* Settings 칸(D670) - 본문 자리를 덮는다. 아래 탭은 마운트된 채 남고(Chat 의 런타임이 다시 서지 않는다) 레일은 그대로 쓰인다 */}
        {settings && (
          <ErrorBoundary label="Settings" overlay onClose={closeSettings}>
            <DirtyScope.Provider value={settingsScope}>
              <SettingsPane section={settings.section} last={settingsLast}
                pairLink={settings.pairLink}
                onSection={(id) => { setSettingsLast(id); setSettings((cur) => (cur && cur.section !== id ? { section: id } : cur)) }}
                onClose={closeSettings}
                onOpenChat={openChat}
                onKeysChanged={() => setModelsSeq((n) => n + 1)}
                fallbackFocusRef={accountBtnRef}
                onOpenUpdate={() => leaveSettings(() => {
                  // 업데이트 창을 닫으면 포커스가 돌아갈 자리 — 사라질 Settings 의 단추가 아니라 계정 항목
                  accountBtnRef.current?.focus()
                  setSettings(false)
                  setUpdateOpen(true)
                })} />
            </DirtyScope.Provider>
          </ErrorBoundary>
        )}
        {askEl}
      </main>
      </div>

      {palette && (
        <ErrorBoundary label="Command palette" overlay onClose={() => setPalette(false)}>
          <CommandPalette onClose={() => setPalette(false)} onRun={onPaletteRun} tabs={member ? MEMBER_PALETTE_TABS : appsOn ? PALETTE_TABS : PALETTE_NO_APPS}
            extraTab={extraTab} activeTab={settings ? null : tab}
            roster={member ? NO_ROWS : roster} actions={paletteActions} withTeams={!member} />
        </ErrorBoundary>
      )}
      <AgentsFoundNotice enabled={shellDataReady && isSignedIn(access) && !isAccountSession(access)}
        onOpenAgents={() => goSidebar('agents')} />
      <FirstRunHost enabled={shellDataReady && isSignedIn(access) && !isAccountSession(access) && !member} onStart={startFromFirstRun} />
      <UseThisComputerNotice enabled={shellDataReady && isSignedIn(access) && !isAccountSession(access) && !member}
        covered={Boolean(settings) && (settings.section || settingsLast) === 'connect'} onOpenSettings={() => openSettings('connect')} />
      <Toast message={toast} onClose={() => setToast('')} />
      <ConnectAppsHost />
      {/* 바깥에서 시작한 일 · personal 봇의 팀 실행 요청의 시작 승인 - 어느 탭에서든 뜨고, 같은 카드가 다 있는 Inbox 가 보이는 동안은 기다린다(전체 화면이거나
          Chat 안의 런타임 Inbox 페이지 - D660 6) */}
      {!approvalsBroken && polling && (
        <ErrorBoundary label="Approvals" overlay onClose={() => setApprovalsBroken(true)}>
          <StartApprovalWindow inboxShown={inboxShown} shownIds={cardsOnScreen} />
        </ErrorBoundary>
      )}
      {terminalView && (
        <ErrorBoundary label="Agent terminals" overlay onClose={() => setTerminalView(null)}>
          <AgentTerminalViewer rows={agentTerminals.rows} selectedId={terminalView.id}
            onSelect={(id) => setTerminalView({ id })} onClose={() => setTerminalView(null)} />
        </ErrorBoundary>
      )}
      {updateOpen && (
        <ErrorBoundary label="Update" overlay onClose={() => setUpdateOpen(false)}>
          <UpdateDialog onClose={() => setUpdateOpen(false)} />
        </ErrorBoundary>
      )}
      <ErrorBoundary label="Updated" overlay onClose={() => { desktopActions.dismissJustUpdated().catch(() => {}) }}>
        <JustUpdatedNotice blocked={updateOpen || !!settings || palette} />
      </ErrorBoundary>
    </div>
    </RunNavigation.Provider>
    </RepositoryNavigation.Provider>
  )
}
