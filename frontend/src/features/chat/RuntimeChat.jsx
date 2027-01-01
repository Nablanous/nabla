// Chat 탭의 채팅(D648 · D654 · D685 Milestone 3) - 런타임을 Nabla 의 React 트리 안에 그린다(runtimeHost.js). 틀 · 창 사이의 글 · 따로 띄우는 준비 화면은 없다.
// 칸은 BrowserChat 의 Nabla 층에 한 번만 서서 pane 을 옮겨도 다시 마운트되지 않는다.
//
// 읽는 중과 시작 중은 글 없이 가운데 ∇ 하나이고(그 낱말은 화면 읽기 프로그램만 듣는다), 시작 중이면 런타임 묶음을 미리 읽어 엔진이 뜨는 시간과 겹친다(`preloadRuntime`).
// 상태(engineChat.js 의 `runtimeView`): 읽는 중(loading) · 시작 중(starting - 감독이 엔진을 띄우는 동안과 처음 약 20초의 닿지 않음) · 닿지 않음(unreachable - Retry) ·
// 멈춤(failed - 한 줄과 Retry, 까닭과 기록 파일은 접힌 상세) · 꺼짐(off - 사람이 끈 Chat, `Turn Chat on`) · 런타임(ready). 시작 유예(`startupView`)는 1 · 2 · 3 · 5 · 8초 간격으로
// 다시 묻고, 관리 모드의 시작 중(`managedStartView`)은 60초까지 촘촘히 다시 읽으며, 그 뒤의 닿지 않음은 10초마다 조용히 다시 묻는다(`quietRecheck`) - 엔진이 뜨면
// 새로 고침 없이 이어진다. 엔진이 닿으면 런타임 묶음을 읽고(동적 import) 세션 하나를 세운다(호스트의 `embed` - 런타임이 처음과 끊긴 뒤에만 청한다).
// 지난번에 여기 Chat 이 섰으면(chatMemory.js) 읽는 중과 시작 중에도 ∇ 대신 이 브라우저가 기억하는 목록으로 그 Chat 을 먼저 그린다(D783 - `earlyRuntimeView`). 그 동안 엔진에는 아무것도
// 묻지 않고 보내기는 런타임의 작성창이 막는다. 엔진이 서지 못하면 그린 Chat 을 걷고 그 상태의 화면을 보인다.
// Agent Hub 의 `Chat` 이 맡긴 에이전트 · Tasks 와 Inbox 의 `Open in Chat` 이 맡긴 스레드 · 셸의 입구가 맡긴 보기(openRequest.js - 걸린 부탁은 하나다)는 런타임이 선 뒤
// 손잡이에 한 번 맡기고 걷는다. 런타임이 청한 Create project(D697 - 작성창의 Sources 줄 · 사이드바의 단추)는 탭을 옮기지 않고 이 칸 위에 그 창을 열고, 만든 프로젝트를 런타임에 넘긴다.
// 데스크톱의 숨긴 제목 줄(데스크톱 앱 · Tauri 셸)에서는 칸이 창 위쪽에 닿는 만큼을 런타임의 제목 줄 여백으로 알린다 - 런타임의 머리가 그 자리에서 창을 끈다(native.css).
// 화면 부품은 공용의 것(EmptyState · ErrorState)과 CSS 토큰만 쓴다.
import { useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { IconChat } from '../../components/icons.jsx'
import NablaMark from '../../components/brand/NablaMark.jsx'
import EmptyState from '../../components/EmptyState.jsx'
import ErrorBoundary from '../../components/ErrorBoundary.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { titlebarRightOverlap, useDesktopTitlebar } from '../../lib/desktopTitlebar.js'
import { errorText } from '../../lib/errorText.js'
import { extensionSlot } from '../../lib/extensions.js'
import { lazyComponent } from '../../lib/lazyComponent.jsx'
import { useAssistantWork, dismissProjectJob, refreshProjects, useLiveProjects } from '../../lib/liveData.js'
import { isAccountSession, isSignedIn, useAccessStatus } from '../../lib/access/accessStatus.js'
import { logoAsset, resolver as logoResolver } from '../../lib/agentLogos.js'
import { isCharacter } from '../../lib/botPicture.js'
import { faceOf, listAvatars, operatorIdentity, operatorName } from '../../lib/operatedChat.js'
import { addSources, clonePath } from '../../lib/projects.js'
import { useBotChats } from '../bot-chats/useBotChats.js'
import { openProvider } from '../connect-apps/openStep.js'
import { syncConnectedHostsToRuntime, useConnectHosts } from '../../lib/connectHosts.js'
import { setEngineBooting, setRuntimeReady, useViewCounts } from '../engine-chat/chatViews.js'
import { MANAGED_START_MS, RECHECK_MS, bootingView, chatProjects, isConfigured, managedPanel, managedStartView, openRequestAction, plainStep, projectCreatedPayload,
  quietRecheck, runtimeView, setupProblems, startupView, withoutCommands } from '../engine-chat/engineChat.js'
import { readEngineStatus, useEngineStatus } from '../engine-chat/engineStatus.js'
import { cancelActiveBuildRequest, cancelOpenRequest, openRequestSignal, settleOpenRequest, takeOpenRequest, useOpenRequest } from '../engine-chat/openRequest.js'
import { chatShownNow, hasPlaceOpener, subscribeChatShown } from '../engine-chat/placeOpener.js'
import { ChatViewProps, RUNTIME_VIEWS } from './ChatViews.jsx'
import { awayBuilder } from './awayBuilder.js'
import { awayRoutines } from './awayRoutines.js'
import { chatBuilder } from './chatBuilder.js'
import { chatStoodHere, rememberChatStood } from './chatMemory.js'
import { folderTrust } from './folderTrust.js'
import { setAssistantThreads, earlyRuntimeView, loadRuntime, preloadRuntime, provideRuntimeBuilder, provideRuntimeFolderTrust, provideRuntimeReports, provideRuntimeRoutines, provideRuntimeTeamRuns, provideRuntimeViews, readyRuntime, runtimeForAttempt, runtimeHandleNow, setRuntimeBotChats, setRuntimeChannels, setRuntimeOrgMessages, setRuntimeOrgOffers,
  setRuntimeComputers, setRuntimeOrgs, setRuntimePlaceHandler, setRuntimeProjectSources, setRuntimeProjects, setRuntimeTitlebar } from './runtimeHost.js'
import { reportCards } from './reportCards.js'
import { routineCards } from './routineCards.js'
import { teamRuns } from './teamRuns.js'

provideRuntimeViews(RUNTIME_VIEWS)
provideRuntimeBuilder(chatBuilder, awayBuilder)
provideRuntimeTeamRuns(teamRuns)
provideRuntimeRoutines(routineCards, awayRoutines)
provideRuntimeReports({ follow: (id, threadId) => reportCards.follow(id, threadId || '') })
provideRuntimeFolderTrust(folderTrust)

// 런타임이 청할 때만 뜨는 창이라 그때 읽는다
const AddProjectDialog = lazyComponent(() => import('../workspace/AddProjectDialog.jsx'))
const ConnectProviderWindow = lazyComponent(() => import('../agent-hub/connect/ConnectProviderWindow.jsx'))

const NO_RUNTIME = Object.freeze({ phase: 'idle', error: null, attempt: -1, View: null })
const NOT_ASKING = Object.freeze({ busy: false, repair: false, error: null })
// 슬롯은 앱 수명 동안 그대로라 한 화면 안에서 훅 수가 바뀌지 않는다(lib/extensions.js)
const useRuntimeOrgs = (args) => extensionSlot('team').useRuntimeOrgs(args)

// 읽는 중 · 시작 중의 칸 - 가운데 ∇ 하나(높이 44px, 앱의 첫 화면과 같은 자리)이고 상태는 숨은 한 줄이다
function ChatBooting({ testId, label }) {
  return (
    <div className="absolute inset-0 flex items-center justify-center bg-bg" data-testid={testId}>
      <NablaMark size={44} decorative className="text-head nabla-splash-mark" />
      <span role="status" className="sr-only">{label}</span>
    </div>
  )
}

/** 엔진이 없는 Chat 에서 Inbox 로 가는 길(D900) - 사이드바의 Inbox 줄이 함께 없으므로 여기에 선다. 수는 그 줄의 것과 같다 */
function InboxDoor() {
  const open = useContext(ChatViewProps)?.tasks.onOpenInbox
  const { inbox } = useViewCounts()
  if (!open) return null
  return (
    <button type="button" className="btn-ghost" onClick={open} data-testid="runtime-chat-inbox">
      Open Inbox{inbox > 0 && <span className="tabular-nums text-dim">{inbox > 99 ? '99+' : inbox}</span>}
    </button>
  )
}

function resolveBotAvatarPayload(face) {
  if (!face) return { src: null, darkInvert: false, fill: false }
  if (face.url) return { src: face.url, darkInvert: false, fill: !isCharacter(face.url) }      // 사진만 원으로 자른다
  const serviceId = [face.service, face.connectionService, face.connectionId].find(
    (id) => typeof id === 'string' && id && id !== 'other' && logoResolver.serviceKey(id) !== 'generic',
  )
  const key = serviceId ? logoResolver.serviceKey(serviceId) : null
  if (!key || key === 'generic') return { src: null, darkInvert: false, fill: false }
  const asset = logoAsset(key)
  if (asset.url) return { src: asset.url, darkInvert: asset.flip === 'dark', fill: Boolean(asset.fill) }
  if (asset.urls?.light) return { src: asset.urls.light, darkInvert: true, fill: false }
  if (asset.inline) {
    const fillColor = asset.tone === 'tint' && asset.color ? asset.color : '#141413'
    const paths = (asset.inline.paths || [])
      .map((p) => `<path d="${p.d.replace(/"/g, '&quot;')}"${p.fillRule ? ` fill-rule="${p.fillRule}"` : ''}${p.clipRule ? ` clip-rule="${p.clipRule}"` : ''}/>`)
      .join('')
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${asset.inline.viewBox || '0 0 24 24'}" fill="${fillColor}">${paths}</svg>`
    return {
      src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`,
      darkInvert: asset.tone === 'mono',
      fill: false,
    }
  }
  return { src: null, darkInvert: false, fill: false }
}

/** `quick` 은 작은 창(D841)의 칸이다 - 대화 목록이 없어 그 목록에만 쓰는 읽기(조직 · 봇 대화)를 하지 않고, 원격 컴퓨터의 짝짓기는 본 창이 한 것을 쓴다 */
export default function RuntimeChat({ quick = false }) {
  const read = useEngineStatus(true)
  const titlebar = useDesktopTitlebar()
  const [edge, setEdge] = useState({ active: false, insetRight: 0, height: 0 })
  const chatShown = useSyncExternalStore(subscribeChatShown, chatShownNow, chatShownNow)
  const [attempt, setAttempt] = useState(0)
  const [runtime, setRuntime] = useState(NO_RUNTIME)
  const hostRef = useRef(null)
  const createSeqRef = useRef(0)
  // 시작 유예 - 칸이 처음 선 때부터 센다. 사람이 Retry 를 눌렀거나 첫 상태가 자리 잡았으면(`graceOver`) 더는 걸리지 않는다
  const [startedAt] = useState(() => Date.now())
  const [tries, setTries] = useState(0)
  const [graceOver, setGraceOver] = useState(false)
  // 관리 모드의 시작 중 창 - 칸이 선 때 열리고 Retry · 다시 켜기마다 다시 열린다(`managedStartView`)
  const [startingSince, setStartingSince] = useState(() => Date.now())
  const [startingPolls, setStartingPolls] = useState(0)
  // Retry · 다시 켜기의 청(`POST /api/engine/setup`) - 도는 동안은 시작 중으로 보이고, 실패하면 그 까닭을 보인다
  const [asking, setAsking] = useState(NOT_ASKING)
  const openRequest = useOpenRequest()
  // 이 칸 위에 연 Create project 창(D697 - `openPlace` 의 `source` 가 있으면 그 길의 폼에서 연다) - 닫혀 있으면 null
  const [creating, setCreating] = useState(null)
  const projects = useLiveProjects(creating !== null)
  // 연결 카드가 연 공급자 창(D880) - 이 칸이 사라지면 물음도 거둔다
  const connecting = useSyncExternalStore(openProvider.subscribe, openProvider.current)
  useEffect(() => () => openProvider.current()?.done(), [])
  // 이 PC 주인의 창인가 - 기억하는 목록은 주인의 것이라 그 밖의 세션에는 먼저 그리지 않는다
  const { status: access } = useAccessStatus()
  useLayoutEffect(() => {
    reportCards.setAccess(access)
    return () => reportCards.setAccess(null)
  }, [access])
  const owner = isSignedIn(access) && !isAccountSession(access)
  const [EarlyView, setEarlyView] = useState(null)

  const managed = read.phase === 'ready' ? managedPanel(read.status) : null
  const reachable = read.phase === 'ready' && isConfigured(read.status) && read.status.reachable !== false && !managed &&
    read.status.managed?.state !== 'starting'
  const current = runtime.attempt === attempt ? runtime : null
  const starting = managedStartView(runtimeView(read, current), { since: startingSince, now: Date.now(), polls: startingPolls })
  const { view, retryIn } = startupView(starting.view, { startedAt, now: Date.now(), tries, manual: graceOver })
  const ready = view === 'ready'
  // 한 번 그린 Chat 은 엔진이 다시 뜨는 동안에도 그대로 둔다 - 런타임이 제 연결의 끊김을 말한다. 서지 못한 상태(닿지 않음 · 멈춤 · 꺼짐)만 걷는다
  const View = ready || view === 'loading' || view === 'starting' ? runtime.View || EarlyView : null

  // D927: 프로덕션에서 Chat 이 보일 때는 상태 응답을 기다리지 않고 런타임 묶음을 나란히 먼저 읽는다.
  // 개발 서버에서는 엔진이 없는 판까지 모듈을 읽지 않게 시작 중 · 닿음 이후에만 미리 읽는다.
  const wantRuntime = view === 'starting' || reachable || (chatShown && !import.meta.env.DEV)
  useEffect(() => { if (wantRuntime) preloadRuntime() }, [wantRuntime])

  // 지난번에 선 Chat 은 상태를 묻는 동안 그 목록으로 먼저 그린다. 기억이 모자라거나 읽지 못하면 예전처럼 ∇ 로 기다린다
  useEffect(() => {
    if (!owner || !chatStoodHere()) return undefined
    let live = true
    earlyRuntimeView().then((next) => { if (live && next) setEarlyView(() => next) }, () => {})
    return () => { live = false }
  }, [owner])

  // 엔진이 닿으면 런타임을 띄우고 세션 하나를 세운다 - 시도마다 한 번이고, 실패한 시도는 다음 Retry 가 다시 띄운다(런타임은 문서마다 하나다).
  // D927: 시작 직후 다른 화면(Inbox · Tasks 등)을 먼저 연 동안은 첫 부팅을 잠깐 미뤄 그 화면이 메인 스레드를 먼저 쓰게 한다.
  useEffect(() => {
    if (!reachable || runtime.attempt === attempt) return undefined
    const boot = () => {
      const settle = (next) => setRuntime((cur) => (cur.attempt === attempt ? { ...cur, ...next } : cur))
      setRuntime((cur) => ({ phase: 'loading', error: null, attempt, View: cur.View }))
      Promise.all([loadRuntime(), runtimeForAttempt(attempt)]).then(
        ([native]) => settle({ phase: 'ready', View: native.RuntimeView }),
        (error) => settle({ phase: 'failed', error }),
      )
    }
    if (chatShown || attempt > 0) {
      boot()
      return undefined
    }
    const timer = setTimeout(boot, 300)
    return () => clearTimeout(timer)
  }, [reachable, attempt, chatShown])  // eslint-disable-line react-hooks/exhaustive-deps

  const booting = bootingView(view, { configured: isConfigured(read.status) })
  useEffect(() => { setEngineBooting(booting) }, [booting])
  const drawn = View !== null
  useEffect(() => { setRuntimeReady(ready, drawn) }, [ready, drawn])
  // 다음에 먼저 그릴지를 적어 둔다 - 섰으면 적고, 이 판에 Chat 이 없거나 사람이 껐으면 지운다(엔진이 잠시 닿지 않은 것은 지우지 않는다)
  const noChat = view === 'off' || (read.phase === 'ready' && !isConfigured(read.status) && !managed)
  useEffect(() => {
    if (owner && ready) rememberChatStood(true)
    else if (noChat) rememberChatStood(false)
  }, [owner, ready, noChat])
  // 엔진이 닿으면 앞서 실패한 청의 까닭은 지난 일이다
  useEffect(() => { if (reachable && asking.error) setAsking(NOT_ASKING) }, [reachable, asking.error])
  useEffect(() => () => {
    setEngineBooting(false)
    setRuntimeReady(false)
    cancelActiveBuildRequest('chat_unavailable')
  }, [])

  // 맡긴 부탁(에이전트 · 스레드 · 보기 · 에이전트 만들기 초안) - 선 런타임에 한 번 맡기고 걷는다(낡은 부탁은 맡기지 않고 걷는다)
  useEffect(() => {
    if (!ready || !openRequest) return
    const action = openRequestAction(openRequest)
    takeOpenRequest(openRequest)
    if (openRequest.kind === 'build-agent' || openRequest.kind === 'prompt-draft') {
      const signal = openRequestSignal(openRequest)
      if (signal.aborted) return
      if (!action) {
        cancelOpenRequest(openRequest, openRequest.kind === 'build-agent' ? 'unsupported_model' : 'failed')
        return
      }
      readyRuntime()
        .then((handle) => {
          if (signal.aborted) return { ok: false, reason: 'cancelled' }
          if (openRequest.kind === 'prompt-draft') {
            return typeof handle?.openPromptDraft === 'function'
              ? handle.openPromptDraft(
                { prompt: action.prompt, ...(action.draftKind ? { kind: action.draftKind } : {}), ...(action.folder ? { folder: action.folder } : {}) },
                { signal },
              )
              : { ok: false, reason: 'chat_unavailable' }
          }
          return typeof handle?.openBuildAgent === 'function'
            ? handle.openBuildAgent(
              { provider: action.provider, providerLabel: action.providerLabel, model: action.model },
              { signal },
            )
            : { ok: false, reason: 'chat_unavailable' }
        })
        .then(
          (res) => {
            if (signal.aborted) return
            settleOpenRequest(openRequest, res?.ok === true ? { ok: true, draftId: res.draftId } : { ok: false, reason: res?.reason || 'failed' })
          },
          () => settleOpenRequest(openRequest, { ok: false, reason: 'chat_unavailable' }),
        )
      return
    }
    readyRuntime().then((handle) => {
      if (action?.kind === 'agent') handle.openAgent(action.agentId, action.environmentId ? { environmentId: action.environmentId } : undefined)
      else if (action?.kind === 'thread') handle.openThread(action.threadId)
      else if (action?.kind === 'bot-chat') handle.openBotChat?.(action.sessionId)
      else if (action?.kind === 'view') handle.openView(action.view)
      else if (action?.kind === 'environment') {
        const { environmentId, label, threadId } = action
        handle.openEnvironment(environmentId, { ...(label ? { label } : {}), ...(threadId ? { threadId } : {}) })
      }
    }, () => {})
  }, [ready, openRequest])

  // 런타임은 다른 탭 뒤에서도 살아 있다 - Chat 을 떠나면 받아쓰기가 듣기를 그친다(D840). 보이지 않는 마이크를 켜 두지 않는다
  useEffect(() => { if (!chatShown) runtimeHandleNow()?.hush() }, [chatShown])

  // Create project - Chat 이 보이는 동안 이 칸 위에 연다. Sources 줄(D697)이면 그 길의 폼에서, 그 밖의 단추면 네 줄에서 연다. 그 밖의 자리 청은 셸의 입구(App)가 연다
  useEffect(() => setRuntimePlaceHandler((place) => {
    if (!(place.place === 'workspace' && place.action === 'create-project' && chatShownNow() && hasPlaceOpener())) return false
    const seq = ++createSeqRef.current
    setCreating({ source: place.source ?? null, seq, requestId: place.requestId ?? null })
    return true
  }), [])

  // GitHub 으로 프로젝트를 더할 수 있는가(D697) - 런타임이 선 뒤 · Chat 이 다시 보일 때 · Create project 창이 열리고 닫힐 때 다시 읽는다. 읽지 못하면 앞 값을 둔다
  useEffect(() => {
    if (!ready || !chatShown) return undefined
    let live = true
    api.projectSources().then(
      (doc) => { if (live) setRuntimeProjectSources({ githubReady: addSources(doc, false).github.available === true }) },
      () => {},
    )
    return () => { live = false }
  }, [ready, chatShown, creating])

  // 등록부의 프로젝트(D697) - Chat 의 고르기가 Workspace 에서 만들고 아직 열지 않은 것까지 보이고, 이름이 Workspace 를 따른다. 런타임이 선 뒤와 Chat 이 다시 보일 때 읽고,
  // 다른 화면이 읽은 것도 그대로 넘긴다. 런타임은 이 PC 주인의 채팅이라 다른 사람의 세션에서는 넘기지 않는다
  useEffect(() => { if (owner && ready && chatShown) refreshProjects() }, [owner, ready, chatShown])
  useEffect(() => { if (owner) setRuntimeProjects(chatProjects(projects.projects)) }, [owner, projects.projects])

  // 조직 구역과 조직 메시지 표(D675 · D677, Pro), 채널의 줄(D910) - 확장이 읽어 호스트에 놓는다. 확장이 없으면 슬롯의 기본값이 아무것도 하지 않는다.
  // D927: Chat 이 보이면 바로 목록을 읽고, 다른 화면에서 열렸으면 Chat 이 선 뒤 2초가 지나면 읽어 레일 배지와 새 메시지 알림이 빠지지 않게 한다.
  const [listsEnabled, setListsEnabled] = useState(false)
  useEffect(() => {
    if (listsEnabled || !ready || quick) return undefined
    if (chatShown) {
      setListsEnabled(true)
      return undefined
    }
    const timer = setTimeout(() => setListsEnabled(true), 2_000)
    return () => clearTimeout(timer)
  }, [listsEnabled, ready, quick, chatShown])
  const lists = ready && !quick && listsEnabled
  useRuntimeOrgs({ active: lists, owner, shown: chatShown, setOrgs: setRuntimeOrgs, setOrgMessages: setRuntimeOrgMessages, setOrgOffers: setRuntimeOrgOffers, setChannels: setRuntimeChannels })

  // 엔진에는 이 PC 대화의 식별자만 넘긴다. 안의 글은 세 화면이 같은 저장소에서 읽는다.
  const work = useAssistantWork(ready && owner && chatShown)
  useEffect(() => {
    const ids = work.items.filter((item) => item.state !== 'withdrawn').map((item) => item.thread_id)
    setAssistantThreads(ready && owner ? [...new Set(ids)] : [])
  }, [work.items, owner, ready])

  // 이미 연결된 같은 계정의 원격 컴퓨터를 Chat 런타임에 자동으로 짝지어 별도 Settings 방문 없이 Run on 목록에 띄운다
  const { hosts } = useConnectHosts(lists)
  useEffect(() => {
    if (lists && owner && chatShown) void syncConnectedHostsToRuntime(hosts)
  }, [hosts, lists, owner, chatShown])
  // 다른 컴퓨터에서 도는 대화는 그 컴퓨터의 로그인을 청하고(D883) 카드를 그 컴퓨터에 저장한다(D886) - 이 앱이 닿을 수 있는 컴퓨터가 어느 것인지 런타임에 알린다
  useEffect(() => {
    setRuntimeComputers(hosts.filter((host) => !host.isSelf && host.environmentId).map((host) => ({ environmentId: host.environmentId, deviceId: host.deviceId, name: host.label, connected: host.connected })))
  }, [hosts])

  // 개인 비서 봇 대화(`chat_start` 세션)를 Chat 사이드바 독립 스레드 목록으로 동기화한다
  const botChats = useBotChats(lists)
  useEffect(() => {
    if (!lists) {
      setRuntimeBotChats([])
      return
    }
    const avatars = listAvatars(botChats.rows.map((r) => r.doc))
    const payload = botChats.rows.map((row) => {
      const who = operatorIdentity(row.doc)
      const face = faceOf(who, avatars)
      const avatar = resolveBotAvatarPayload(face)
      return {
        id: row.id,
        title: row.title || 'Untitled chat',
        status: row.state,
        settled: Boolean(row.doc?.closed || row.doc?.settled),
        unread: row.unread === true,
        updatedAt: row.updatedAt || null,
        botName: who?.name || operatorName(row.doc) || 'Assistant',
        botService: row.doc?.agent_service || row.doc?.operator?.caller_service || row.doc?.operator?.service || 'other',
        botAccount: row.doc?.account_label || row.doc?.operator?.account_label || null,
        botAvatarSrc: avatar.src,
        botAvatarDarkInvert: avatar.darkInvert,
        botAvatarFill: avatar.fill,
        connectionId: row.doc?.operator?.id || '',
      }
    })
    setRuntimeBotChats(payload)
  }, [lists, botChats.rows])

  // Create project 창이 프로젝트를 만들었다 - 창을 닫고 등록부를 다시 읽은 뒤 그 id 와 폴더를 런타임에 넘긴다. 번호가 있으면 Sources 줄을 고른 초안에 답하고, 없으면
  // 그 프로젝트로 새 대화를 연다. 그 사이 새 청이나 닫기가 오면 옛 응답은 버린다
  const onCreated = async (project, jobId = '', seq = createSeqRef.current, requestId = null) => {
    setCreating(null)
    if (jobId) dismissProjectJob(jobId)
    const id = project?.project_id
    const listed = await refreshProjects(true).catch(() => null)
    if (createSeqRef.current !== seq) return
    const explicitPath = typeof project?.path === 'string' && project.path.trim() ? project.path.trim() : ''
    const folder = explicitPath || clonePath(project) || clonePath(listed?.projects?.find((p) => p?.project_id === id))
    const payload = projectCreatedPayload(id, folder, requestId)
    if (payload) readyRuntime().then((handle) => (payload.requestId ? handle.projectCreated(payload) : handle.openProject(payload)), () => {})
  }

  // 데스크톱 숨긴 제목 줄 - 칸이 창의 위쪽에 닿으면 그 높이와 오른쪽 창 단추 폭을 런타임에 알린다(런타임의 머리가 그 자리에서 창을 끈다).
  // 50:50 분할 pane 이 맞바뀌면 크기는 그대로인 채 BrowserChat 층의 left/top 만 바뀌므로 MutationObserver 도 함께 본다
  useLayoutEffect(() => {
    if (!titlebar.mode) {
      setEdge((cur) => (cur.active ? { active: false, insetRight: 0, height: 0 } : cur))
      return undefined
    }
    const measure = () => {
      const el = hostRef.current
      if (!el) return
      const { atTop, insetRight } = titlebarRightOverlap(el.getBoundingClientRect(), window.innerWidth, titlebar)
      const next = { active: atTop, insetRight, height: atTop ? titlebar.height : 0 }
      setEdge((cur) => (cur.active === next.active && cur.insetRight === next.insetRight && cur.height === next.height ? cur : next))
    }
    measure()
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    if (ro && hostRef.current) ro.observe(hostRef.current)
    const mo = typeof MutationObserver === 'undefined' ? null : new MutationObserver(measure)
    if (mo && hostRef.current?.parentElement) mo.observe(hostRef.current.parentElement, { attributes: true, attributeFilter: ['style', 'class'] })
    window.addEventListener('resize', measure)
    return () => {
      ro?.disconnect()
      mo?.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [titlebar, chatShown])
  useEffect(() => { setRuntimeTitlebar(edge) }, [edge])

  // 상태를 다시 읽고(엔진이 이제 떴는가) 새 시도로 런타임을 세운다
  const again = () => {
    setAttempt((n) => n + 1)
    readEngineStatus(true).catch(() => {})
  }
  const openStartWindow = () => {
    setStartingSince(Date.now())
    setStartingPolls(0)
  }
  const retry = () => {
    setAsking(NOT_ASKING)
    setGraceOver(true)
    openStartWindow()
    again()
  }
  // 감독에게 다시 시도를 청한다 - Retry 는 `repair: false`(아무것도 다시 열지 않는다), 사람이 끈 Chat 의 `Turn Chat on` 은 `repair: true` 다.
  // 답이 없으면 시작 중의 창(`MANAGED_START_MS`) 뒤에 끊어, 그때의 상태에 맞는 화면과 단추로 돌아간다. 답만 늦고 엔진은 떴을 수 있어 상태는 계속 조용히 다시 읽는다(`recheck`)
  const ask = (repair) => {
    if (asking.busy) return
    setAsking({ busy: true, repair, error: null })
    const controller = new AbortController()
    const guard = setTimeout(() => controller.abort(new Error('Nabla did not answer')), MANAGED_START_MS)
    api.engine.setup({ repair, signal: controller.signal })
      .then(retry, (error) => { setAsking({ busy: false, repair, error }); openStartWindow() })
      .finally(() => clearTimeout(guard))
  }

  // 시작 유예 안의 다시 묻기 - 차례(`tries`)마다 한 번 건다. 늦은 답이 다시 그려도 타이머가 밀리지 않게 차례와 걸 일이 있는가만 본다
  const scheduled = retryIn !== null
  useEffect(() => {
    if (!scheduled) return undefined
    const timer = setTimeout(() => { setTries((n) => n + 1); again() }, retryIn)
    return () => clearTimeout(timer)
  }, [scheduled, tries])  // eslint-disable-line react-hooks/exhaustive-deps
  // 첫 상태가 자리 잡았다 - 그 뒤로 유예는 걸리지 않는다
  useEffect(() => {
    if (!graceOver && ['ready', 'failed', 'off', 'unreachable'].includes(view)) setGraceOver(true)
  }, [view, graceOver])
  // 관리 모드의 시작 중 - 감독이 엔진을 띄우는 동안 `starting.pollIn` 뒤마다 상태만 조용히 다시 읽는다(창이 가려진 동안은 묻지 않는다)
  const polling = starting.pollIn !== null
  useEffect(() => {
    if (!polling) return undefined
    const timer = setTimeout(() => {
      if (document.visibilityState !== 'hidden') readEngineStatus(true, { quiet: true }).catch(() => {})
      setStartingPolls((n) => n + 1)
    }, starting.pollIn)
    return () => clearTimeout(timer)
  }, [polling, startingPolls])  // eslint-disable-line react-hooks/exhaustive-deps
  // 유예 밖의 닿지 않음(`quietRecheck`)과 실패한 청 뒤 - RECHECK_MS 마다 상태만 조용히 다시 읽는다
  const recheck = !polling && (quietRecheck(view, read) || Boolean(asking.error))
  useEffect(() => {
    if (!recheck) return undefined
    const timer = setInterval(() => {
      if (document.visibilityState !== 'hidden') readEngineStatus(true, { quiet: true }).catch(() => {})
    }, RECHECK_MS)
    return () => clearInterval(timer)
  }, [recheck])

  const shown = asking.busy && !ready ? 'starting' : view
  useEffect(() => {
    if (shown === 'failed' || shown === 'off' || shown === 'unreachable') {
      cancelActiveBuildRequest('chat_unavailable')
    }
  }, [shown, openRequest])
  // 제목은 무엇이 안 됐나와 바로 할 수 있는 일까지다 - 까닭 · 그 밖의 할 일 · 기록 파일 · 원문은 접힌 상세에 둔다
  const step = plainStep(managed?.hint)
  const notSetUp = !managed && read.phase === 'ready' && !isConfigured(read.status)
  const asked = asking.error && errorText(asking.error).detail
  const detail = [
    ...(managed ? managed.lines : notSetUp ? setupProblems(read.status).map(withoutCommands) : []),
    !step && managed?.hint,
    managed?.log,
    ...[read.error, current?.error].map((error) => error && errorText(error).detail),
    asked && `Last try: ${asked}`,
  ].filter(Boolean).join('\n')
  const onRetry = () => (managed ? ask(false) : retry())

  return (
    <div ref={hostRef} className="relative flex flex-col flex-1 min-h-0 min-w-0 bg-bg" data-testid="runtime-chat" data-view={shown}>
      {edge.active && !View && !creating && (
        <div className="desktop-drag absolute top-0 left-0 z-sticky" data-testid="runtime-chat-drag-region" aria-hidden="true"
          style={{ right: edge.insetRight, height: edge.height }} />
      )}
      {View && <View kind="chat" />}
      {!View && (shown === 'loading' || ready) && <ChatBooting testId="runtime-chat-loading" label="Loading chat" />}
      {!View && shown === 'starting' && <ChatBooting testId="runtime-chat-starting" label="Starting Chat…" />}
      {shown === 'unreachable' && (
        <ErrorState page title="Chat isn't responding" detail={detail} onRetry={onRetry} below={<InboxDoor />} className="flex-nowrap" testId="runtime-chat-unreachable" />
      )}
      {shown === 'failed' && (
        <ErrorState page title={step ? `Chat couldn't start. ${step}` : "Chat couldn't start"} detail={detail} onRetry={onRetry}
          below={<InboxDoor />} className="flex-nowrap" testId="runtime-chat-failed" />
      )}
      {shown === 'off' && (
        <div role="status" className="flex flex-1 min-h-0 flex-col items-center justify-center">
          <EmptyState icon={IconChat} title="Chat is off" testId="runtime-chat-off"
            action={(
              <div className="flex flex-col items-center gap-2">
                <button type="button" className="btn-primary" onClick={() => ask(true)} data-testid="runtime-chat-turn-on">Turn Chat on</button>
                <InboxDoor />
              </div>
            )} />
          {asking.error && asking.repair && <ErrorState title="Couldn't turn Chat on" detail={detail} testId="runtime-chat-action-error" />}
        </div>
      )}
      {creating && (
        <AddProjectDialog key={creating.seq} initialSource={creating.source} listAvailable={projects.available === true}
          onClose={() => { createSeqRef.current += 1; setCreating(null) }}
          onAdded={(project, jobId) => onCreated(project, jobId, creating.seq, creating.requestId)} />
      )}
      {connecting && (
        <ErrorBoundary key={connecting.id} label="Connect" overlay onClose={() => connecting.done()}>
          <ConnectProviderWindow provider={connecting.provider} onDone={connecting.done} />
        </ErrorBoundary>
      )}
    </div>
  )
}
