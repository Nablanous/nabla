// Settings 칸(D670 - 플랫폼 설계 3.1 · 3.2). 떠 있는 640px 모달이 아니라 레일 오른쪽의 본문 자리 전체를 덮는 칸이다 - 레일은 밝은 채 그대로 쓰이고(옛 모달은 iframe 만
// 어둡게 덮었다), 아래의 탭 · Studio 는 마운트된 채 `inert` 로 막혀(Chat 의 런타임이 다시 서지 않으면서 키보드 포커스가 가려진 컨트롤로 새지 않는다). 탭이 아니다 - App 의 `settings` 상태가 이 칸을 그린다(TABS_AUX · 볼트 탭 그대로).
//
// 머리는 `.pane-header` 의 제목 `Settings` 와 `Done` 이고 Esc 도 닫는다(useEscape 스택 - 안에서 연 창이 먼저 닫힌다). 닫히면 연 자리로 초점을 돌린다.
// 왼쪽은 220px 절 칸, 오른쪽은 가운데에 놓은 설정 목록이다. 설정 전용 모양은 settings.css 에서 런타임의 설정 페이지까지 함께 맞춘다. 768px 보다 좁으면
// 절 칸은 본문 위의 고르기 상자가 된다. 범위 고르기 · 떠 있는 대화상자는 없다. 절 목록 맨 위의 찾기 칸이 절과 그 안의 설정을 찾는다(D879, SettingsSearch.jsx) - ⌘K 의 `Settings: <절>` 도 그대로다.
//
// 절과 그 차례 · 이름은 sections.js 하나다. 절 머리는 제목뿐이다(D752 - 늘 보이는 설명을 두지 않는다). 엔진이 써야 하는 값은 그 절 본문에 런타임의 페이지를 Nabla 의 트리 안에 그린다(features/chat/RuntimePage.jsx) - Chat 묶음은 엔진이
// 구성되지 않은 판(공개판 포함)에는 묶음째 없다. 사람 여럿 · 요금제 · 설계 어시스턴트 · 팀 화면은 등록부 슬롯(lib/extensions.js)으로만 부른다 - 그 폴더가 없는 판에는 그 줄이 없다.
// 옛 모달의 자리 옮김(설계 3.3): Connections 의 구독 · 개인 에이전트 · Agents(설치된 도구) · Usage accounts · Design assistant 는 Agent Hub 의 Providers 화면,
// 이 PC 의 사람(Members)은 Account 절의 People on this computer(D674 - 조직은 Workspace 에 있다), API 키는 API keys, 원격 MCP · 연결 열쇠 · 에이전트 신원 · 개인 에이전트 깨우기는 Agent access 다.
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { Button, useAsk } from '../ui/index.js'
import {
  IconBell, IconBook, IconChat, IconCheck, IconCheckCircle, IconClock, IconCoffee, IconEye, IconEyeOff, IconFile, IconGauge, IconGitBranch, IconGlobe, IconInfo, IconKey, IconKeyboard, IconLink,
  IconListPlus, IconMic, IconPlug, IconPointer, IconSignIn, IconSignOut, IconUser, IconUsers, IconWrench,
} from '../icons.jsx'
import './settings.css'
import Kbd from '../Kbd.jsx'
import PrivateText, { PrivateInline } from '../PrivateText.jsx'
import Skeleton, { useHold } from '../Skeleton.jsx'
import { reopenSignInPage, signInAttemptView, signInReopenLabel, signInToNablaAccount, signOutOfNablaAccount, useConnectAccount, useSignInAttemptExpiry } from '../../lib/connectAccount.js'
import { isConfigured } from '../../features/engine-chat/engineChat.js'
import { useEngineStatus } from '../../features/engine-chat/engineStatus.js'
import { canManagePeople, isAccountSession, isOwnerSession, useAccessStatus } from '../../lib/access/accessStatus.js'
import { desktopInfo } from '../../lib/desktopBridge.js'
import { useEscape } from '../../lib/useEscape.js'
import { extensionSlot } from '../../lib/extensions.js'
import { useFeature } from '../../lib/features.js'
import { useKeepAwake } from '../../lib/keepAwake.js'
import { lastSeen } from '../../lib/lastSeen.js'
import { lazyComponent } from '../../lib/lazyComponent.jsx'
import { Shown } from '../../lib/paneShown.js'
import { KeepAwakeSettings } from '../app/KeepAwake.jsx'
import { engineShown, groupedSections, pickSection, sectionById, visibleSections } from './sections.js'
import SettingsSearch, { revealSetting, useSettingsSearch } from './SettingsSearch.jsx'
import { firstRunWindow } from '../../features/first-run/useFirstRunWindow.js'
import QuickWindowRow from '../../features/quick-window/QuickWindowRow.jsx'

// 설정 껍데기(포커스 · Esc · 네비게이션)는 첫 묶음에 두고, 각 절 본문은 실제로 열 때 읽는다
const SECTION_LOADING = <div className="space-y-3 py-2" data-testid="settings-section-loading"><Skeleton className="h-20 w-full rounded-xl" /></div>
const lazySection = (load, opts = {}) => lazyComponent(load, { fallback: SECTION_LOADING, ...opts })

const loadPrivacySection = () => import('./PrivacySection.jsx')
const loadNotificationChannels = () => import('../NotificationChannels.jsx')
const loadMemory = () => import('../../tabs/Memory.jsx')
const loadMemoryAutomation = () => import('../../features/memory/MemoryAutomation.jsx')
const loadSettingsParts = () => import('./SettingsParts.jsx')

/** 한가한 시간에 Settings › Memory · Notifications · Privacy 코드만 미리 읽어 둔다(D927) */
export function preloadSettingsChunks() {
  return [loadMemory, loadMemoryAutomation, loadSettingsParts, loadNotificationChannels, loadPrivacySection]
}

const ConnectApps = lazySection(() => import('../../features/connect-apps/ConnectApps.jsx'))
const ApprovalSettings = lazySection(() => import('../ApprovalSettings.jsx'))
const SpendSettings = lazySection(() => import('../SpendSettings.jsx'))
const PrivacySection = lazySection(loadPrivacySection)
const NewReport = lazySection(() => import('./ReportDialog.jsx'))
const NotificationChannels = lazySection(loadNotificationChannels)
const Memory = lazySection(loadMemory)
const MemoryAutomation = lazySection(loadMemoryAutomation)
const ConnectionKeys = lazySection(() => import('../../features/connections/ConnectionKeys.jsx'))
const BrowserSettings = lazySection(() => import('../../features/browser/BrowserSettings.jsx'))
const AgentIdentities = lazySection(() => import('../../features/agent-hub/AgentIdentities.jsx'))
const AgentTrustSettings = lazySection(() => import('./AgentTrustSettings.jsx'))
const WakeSettings = lazySection(() => import('../../features/wake/WakeSettings.jsx'))
const ConnectSettings = lazySection(() => import('../../features/agent-hub/connect/ConnectSettings.jsx'))
const RuntimePage = lazySection(() => import('../../features/chat/RuntimePage.jsx'))
const ConnectSection = lazySection(() => import('./ConnectSection.jsx'))
const Appearance = lazySection(loadSettingsParts, { pick: (m) => m.Appearance })
const AgentNotes = lazySection(loadSettingsParts, { pick: (m) => m.AgentNotes })
const MemoryEmbeddingSettings = lazySection(loadSettingsParts, { pick: (m) => m.MemoryEmbeddingSettings })
const SourcesRefresh = lazySection(loadSettingsParts, { pick: (m) => m.SourcesRefresh })
const UsagePolling = lazySection(loadSettingsParts, { pick: (m) => m.UsagePolling })
const VersionAndUpdates = lazySection(loadSettingsParts, { pick: (m) => m.VersionAndUpdates })
const EngineTeamLimitRow = lazySection(loadSettingsParts, { pick: (m) => m.EngineTeamLimitRow })

// 런타임 페이지를 든 절(Nabla 의 줄과 런타임 페이지가 함께 선다)의 본문 - 묶음 사이 20px 의 flex 열(페이지가 남은 높이를 받는다). 페이지가 없는 판에서도 같은 간격이다.
// min-h-0 을 두지 않는다 - 페이지의 바닥 높이가 열을 받쳐 Nabla 의 줄이 길면 칸이 스크롤한다(페이지가 240px 상자로 눌리지 않는다, 플랫폼 N7 검토)
const STACK = 'flex flex-1 flex-col gap-5'
const SECTION_ICONS = {
  account: IconUser, appearance: IconEye, notifications: IconBell, privacy: IconEyeOff,
  chat: IconChat, voice: IconMic, 'new-threads': IconListPlus, diffs: IconFile, 'projects-git': IconGitBranch,
  'scheduled-prompts': IconClock, shortcuts: IconKeyboard, 'connect-apps': IconPlug,
  approvals: IconCheckCircle, spend: IconGauge, 'api-keys': IconKey, 'agent-access': IconUsers,
  memory: IconBook, power: IconCoffee, browser: IconGlobe, 'computer-use': IconPointer, connect: IconLink,
  maintenance: IconWrench, about: IconInfo,
}
// 절 칸이 본문 옆에 서는 폭 - 아래 `max-md` 와 같은 경계다. 찾기 칸은 하나라 넓으면 절 칸에, 좁으면 본문 위에 선다
const sideBySide = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia('(min-width: 768px)') : null
const onSideBySide = (change) => { sideBySide?.addEventListener('change', change); return () => sideBySide?.removeEventListener('change', change) }
const useSideBySide = () => useSyncExternalStore(onSideBySide, () => sideBySide?.matches ?? true, () => true)
const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || '')
const MOD = isMac ? '⌘' : 'Ctrl'
// Nabla 자신의 단축키 - 읽기만 하는 목록이다(엔진의 단축키는 아래 런타임 페이지가 고친다)
const NABLA_KEYS = [
  { keys: `${MOD}+K`, what: 'Open the command palette' },
  { keys: `${MOD}+,`, what: 'Open Settings' },
]

// 절 안의 작은 묶음. `fill` 은 런타임 페이지를 든 묶음이다 - 절의 남은 높이를 다 쓴다(RuntimePage).
// 제목은 다른 묶음(Plan · Automatic memory · Connection keys …)과 엔진 페이지의 묶음 제목과 같은 15px 다(D662 3, 플랫폼 N7 - 13px 이 섞여 있었다).
// 엔진 페이지를 든 묶음(`frame`)의 이름은 그 페이지가 제 15px 묶음 제목을 가져오므로 절 칸의 묶음 이름과 같은 12px 덧제목(`.group-label`)이다 - 같은 크기의
// 제목 둘이 겹쳐 서지 않는다(D713)
function Sub({ title, children, testId, fill = false, frame = false }) {
  return (
    <div className={fill ? 'flex flex-1 flex-col gap-2' : 'space-y-2'} data-testid={testId}>
      {title && <h3 className={frame ? 'group-label' : 'text-base font-medium text-ink'}>{title}</h3>}
      {children}
    </div>
  )
}

// Nabla Connect - 이 PC 주인의 Nabla Connect 계정(Nabla Account, lib/connectAccount.js). 계정 메뉴의 Sign in · Sign out 과 같은 상태 · 같은 길이고 바꾸면 다른 자리에 알린다.
// 제목은 `Nabla Connect` 다 - Pro 판의 요금제 카드(`Nabla account`, 라이선스)와 같은 이름의 두 카드가 Sign out 을 따로 보이지 않게.
// 여기의 Sign out 은 그 계정에서만 나간다 - 이 브라우저를 잠그는 것은 아래 This browser 다. 상태를 못 읽는 판(그 계정이 없다)에는 서지 않는다
function NablaAccountCard({ account }) {
  const [waiting, setWaiting] = useState(false)
  const [attempt, setAttempt] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const flow = useRef(null)
  useSignInAttemptExpiry(attempt)
  useEffect(() => () => { if (flow.current) flow.current.cancelled = true }, [])
  if (account === null) return null
  const cancelSignIn = () => {
    if (flow.current) { flow.current.cancelled = true; flow.current = null }
    setWaiting(false); setAttempt(null)
  }
  const startSignIn = async () => {
    if (flow.current && !flow.current.attempt) return
    if (flow.current) flow.current.cancelled = true
    const mine = { cancelled: false }
    flow.current = mine
    setErr(null); setWaiting(true); setAttempt(null)
    try {
      await signInToNablaAccount({
        cancelled: () => mine.cancelled,
        onWaiting: (next) => { if (!mine.cancelled) { mine.attempt = next; setAttempt(signInAttemptView(next)) } },
      })
    } catch (e) {
      if (!mine.cancelled) setErr(e?.message || 'Could not sign in to your Nabla Account')
    } finally {
      if (flow.current === mine) { flow.current = null; setWaiting(false); setAttempt(null) }
    }
  }
  const signIn = () => (flow.current ? cancelSignIn() : startSignIn())
  const reopen = () => {
    const current = flow.current?.attempt
    if (current) return reopenSignInPage(current, { startFresh: startSignIn })
  }
  const signOut = async () => {
    setBusy(true); setErr(null)
    try { await signOutOfNablaAccount() } catch (e) { setErr(e?.message || 'Could not sign out of your Nabla Account') } finally { setBusy(false) }
  }
  const signedIn = account?.signedIn === true
  return (
    <Sub title="Nabla Connect" testId="settings-nabla-account">
      <div className="settings-group">
        <div className="settings-row">
          <div className="min-w-0 text-sm text-mut" data-testid="settings-nabla-account-line" role={waiting ? 'status' : undefined}>
            {account === undefined ? 'Checking…'
              : signedIn ? <>Signed in as {account.email ? <PrivateText value={account.email} /> : 'your Nabla Account'}</>
                : waiting ? 'Finish signing in in your browser.'
                  : 'Sign in to connect devices through Nabla Connect.'}
          </div>
          {account !== undefined && (signedIn ? (
            <button type="button" className="btn-secondary btn-sm shrink-0" onClick={signOut} disabled={busy} aria-busy={busy || undefined}
              data-testid="settings-nabla-account-sign-out"><IconSignOut />Sign out</button>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              {waiting && attempt && (
                <button type="button" className="btn-secondary btn-sm" onClick={reopen}
                  data-testid="settings-nabla-account-reopen">{signInReopenLabel(attempt)}</button>
              )}
              <button type="button" className={waiting ? 'btn-ghost btn-sm' : 'btn-secondary btn-sm'} onClick={signIn}
                data-testid="settings-nabla-account-sign-in">
                {!waiting && <IconSignIn />}{waiting ? 'Cancel' : 'Sign in'}
              </button>
            </div>
          ))}
        </div>
      </div>
      {err && <div role="alert" className="text-sm text-err"><PrivateInline text={err} /></div>}
    </Sub>
  )
}

// Account - 이 브라우저에서 나가기 · 요금제(등록부의 `plan` 슬롯 - 출시 가지의 Nabla 계정 줄은 그 슬롯 안이다) · 이 PC 주인의 Nabla Account(Nabla Connect) ·
// 이 PC 의 사람(People on this computer - 초대 · 역할 · 공유 끝내기, `people` 슬롯의 MembersSettings 를 이 절에 바로 그린다. 옛 조직 창은 걷었다 - 조직은 Workspace 에
// 있다, D674). 멤버 앱은 그 사람의 접근 줄과 나가기만이다
function AccountSection({ member, role }) {
  const { memberAccessLines, MembersSettings, usePlan } = extensionSlot('people')
  const { PlanSettings } = extensionSlot('plan')
  const { status: access } = useAccessStatus()
  const [err, setErr] = useState(null)
  const signOut = () => { setErr(null); api.logout().catch((e) => setErr(e.message)) }
  const people = !member && MembersSettings && canManagePeople(access)
  const plan = usePlan()
  const { askConfirm, askEl } = useAsk()
  const hasPlan = !member && Boolean(PlanSettings)
  const hasConnect = !member && !access?.remote
  const connectAccount = useConnectAccount(hasConnect)
  const [planReady, setPlanReady] = useState(!hasPlan)
  useEffect(() => { if (!hasPlan) setPlanReady(true) }, [hasPlan])
  // 플랜과 Nabla Connect 가 자리를 정하기 전에는 아래 단추(Sign in · Sign out of this browser)를 그리지 않는다 - 늦은 답에 단추가 뛰지 않게.
  // 공유 모드의 People on this computer(`people`)는 등급 응답 전에도 목록과 초대 칸을 곧바로 보이므로 플랜 응답을 기다리지 않는다.
  const settled = useHold((!hasPlan || planReady || people) && (!hasConnect || connectAccount !== undefined))
  return (
    <div className="space-y-5">
      {member && memberAccessLines && (
        <Sub title="Your access" testId="settings-member-access">
          {memberAccessLines(role).map((line) => <p key={line} className="text-sm text-mut">{line}</p>)}
        </Sub>
      )}
      {hasPlan && <PlanSettings onReady={() => setPlanReady(true)} />}
      {!settled ? (
        <div className="space-y-3 py-2" data-testid="settings-account-loading" aria-hidden="true">
          <Skeleton className="h-20 w-full rounded-xl" />
        </div>
      ) : (
        <>
          {hasConnect && <NablaAccountCard account={connectAccount} />}
          {people && (
            <Sub title="People on this computer" testId="settings-people">
              <MembersSettings askConfirm={askConfirm} shared={isOwnerSession(access)} plan={plan} />
            </Sub>
          )}
          <Sub title="This browser" testId="settings-access">
            <div className="settings-group">
              <div className="settings-row">
                <p className="min-w-0 text-sm text-mut">Other browsers stay signed in.</p>
                <button type="button" className="btn-secondary btn-sm shrink-0" onClick={signOut}><IconSignOut />Sign out of this browser</button>
              </div>
            </div>
            {err && <div role="alert" className="text-sm text-err">{err}</div>}
          </Sub>
        </>
      )}
      {askEl}
    </div>
  )
}

// 절 안의 여러 비동기 묶음이 첫 읽기를 끝낼 때까지 한꺼번에 감췄다가 한 번에 보인다 - 위 묶음이 늦게 서며 아래 단추를 밀지 않게 한다.
// 이미 `lastSeen` 에 답이 있는 묶음은 첫 렌더부터 완료로 세어 다시 열 때 뼈대 없이 곧바로 선다(D927).
function useSectionReady(needed, initialDone = []) {
  const [done, setDone] = useState(() => new Set(initialDone))
  const mark = useCallback((key) => {
    setDone((prev) => (prev.has(key) ? prev : new Set([...prev, key])))
  }, [])
  return [useHold(needed.every((key) => done.has(key))), mark]
}

function NotificationsSection({ engine, frame }) {
  const [ready, mark] = useSectionReady(['channels'], lastSeen.has('settings:notifications') ? ['channels'] : [])
  return (
    <>
      {!ready && SECTION_LOADING}
      <div className={ready ? STACK : 'hidden'} hidden={!ready}>
        <NotificationChannels onReady={() => mark('channels')} />
        {engine && <Sub title="Chat threads" frame fill>{frame('notifications')}</Sub>}
      </div>
    </>
  )
}

function AgentAccessSection({ account, mcp, active, askConfirm }) {
  const needed = [!account && 'teamLimit', !account && 'trust', 'keys', !account && mcp && 'wake', !account && 'identities'].filter(Boolean)
  const [ready, mark] = useSectionReady(needed)
  return (
    <>
      {!ready && SECTION_LOADING}
      <div className="space-y-5" hidden={!ready}>
        {/* Chat 의 에이전트가 청할 수 있는 팀 run 의 상한(D701 · 설계 D15) - 엔진이 구성된 판에만 선다 */}
        {!account && <EngineTeamLimitRow active={active} onReady={() => mark('teamLimit')} />}
        {/* 같은 주인의 믿는 에이전트(D741) - 짝 없는 메시지의 스위치 하나(Accept 없는 인계는 D750 로 늘 켜짐). PC 주인의 줄이다 */}
        {!account && <AgentTrustSettings onReady={() => mark('trust')} />}
        {/* 다른 AI 앱을 붙이는 길이 붙어 있는 연결의 목록보다 먼저 선다(D772) - 에이전트마다 한 줄인 신원의 목록은 맨 끝이다.
            원격 MCP 와 Personal agent wake(D499)는 MCP 꾸러미의 몫이다 - 없는 설치(공개판, lib/features.js)에는 그 줄이 없다 */}
        {mcp && <ConnectSettings parts={['remote']} title={null} testId="settings-remote-mcp" />}
        <ConnectionKeys askConfirm={askConfirm} onReady={() => mark('keys')} />
        {!account && mcp && <WakeSettings askConfirm={askConfirm} onReady={() => mark('wake')} />}
        {/* Agent identities(D589) - 계정 세션에는 서버가 닫는 길이다 */}
        {!account && <AgentIdentities onReady={() => mark('identities')} />}
      </div>
    </>
  )
}

function MemorySection({ account, member, active, onClose, TeamMemory }) {
  const needed = [
    !account && !member && 'memory',
    !account && !member && 'embeddings',
    !account && !member && 'automation',
    !account && !member && 'notes',
    TeamMemory && 'team',
  ].filter(Boolean)
  const initialDone = [
    lastSeen.has('settings:memory-status') && lastSeen.has('settings:memory-settings') && 'memory',
    lastSeen.has('settings:memory-embeddings') && 'embeddings',
    lastSeen.has('settings:memory-settings') && 'automation',
    lastSeen.has('settings:memory-core-blocks') && 'notes',
    lastSeen.has('settings:team-memory-scopes') && 'team',
  ].filter(Boolean)
  const [ready, mark] = useSectionReady(needed, initialDone)
  return (
    <section id="settings-memory" data-testid="settings-memory" className="space-y-5">
      {!ready && SECTION_LOADING}
      <div className="space-y-5" hidden={!ready}>
        {/* 동료(계정 세션)와 멤버 앱은 개인 · 과제 기억과 임베딩 설정에 닿지 않는다 - 팀 기억만 둔다(D543) */}
        {!account && !member && (
          <>
            <Memory active={active} onLeave={onClose} onReady={() => mark('memory')}>
              <MemoryEmbeddingSettings active={active} onReady={() => mark('embeddings')} />
            </Memory>
            <MemoryAutomation active={active} onReady={() => mark('automation')} />
            <AgentNotes active={active} onReady={() => mark('notes')} />
          </>
        )}
        {TeamMemory && <TeamMemory onReady={() => mark('team')} />}
      </div>
    </section>
  )
}

// Power - 켜고 끄는 스위치 하나(데스크톱 셸의 절전 막기, components/app/KeepAwake.jsx). 엔진의 같은 줄은 런타임 페이지에서 걷혔다 - 둘을 한 스위치로 묶는 일은 엔진 등록부(E3)의 몫이다
function PowerSection() {
  const state = useKeepAwake()
  if (!state?.supported) return <div className="settings-group"><p className="settings-row text-sm text-mut" data-testid="keep-awake-unsupported">Keep awake works in the Nabla desktop app.</p></div>
  return <KeepAwakeSettings />
}

// About 의 Chat 판 - 엔진 상태가 알린 판(D659 의 남은 일). 엔진이 없는 판에는 줄이 없다
function ChatVersion() {
  const read = useEngineStatus(true)
  if (read.phase !== 'ready' || !isConfigured(read.status)) return null
  const version = typeof read.status.version === 'string' && read.status.version ? read.status.version : null
  return (
    <Sub title="Chat" testId="settings-chat-version">
      <div className="settings-group">
        <div className="settings-row">
          <span className="settings-row-title">Version</span>
          <span className="shrink-0 font-mono text-xs text-mut">{version || 'Not running'}</span>
        </div>
      </div>
    </Sub>
  )
}

// About 의 안내 - 설명서 · 개인정보 처리방침 · 이용약관은 홈페이지의 것이고, 소스와 공개 이슈는 공개 저장소에 있다(D877)
const HELP_PAGES = [
  ['Guides', 'https://nablanous.com/docs.html'],
  ['Privacy policy', 'https://nablanous.com/privacy.html'],
  ['Terms of service', 'https://nablanous.com/terms.html'],
  ['Source code', 'https://github.com/Nablanous/nabla'],
  ['Public issues', 'https://github.com/Nablanous/nabla/issues'],
]
function Help({ local }) {
  const [reporting, setReporting] = useState(false)
  return (
    <Sub title="Help" testId="settings-help">
      <div className="settings-group">
        {local && (
          <div className="settings-row">
            <span className="settings-row-title">Report a problem</span>
            <Button size="sm" aria-label="Report a problem" onClick={() => setReporting(true)}>Open</Button>
          </div>
        )}
        {reporting && local && <NewReport onClose={() => setReporting(false)} />}
        {HELP_PAGES.map(([name, address]) => (
          <div key={name} className="settings-row">
            <span className="settings-row-title">{name}</span>
            <a href={address} target="_blank" rel="noreferrer" aria-label={`Open ${name}`} className="btn-secondary btn-sm shrink-0">Open ↗</a>
          </div>
        ))}
      </div>
    </Sub>
  )
}

/**
 * `section` - 청한 절(없으면 지난번 자리) · `pairLink` - 데스크톱 셸이 받은 페어링 링크(Connect 절로 간다) · `onSection(id)` - 고른 절을 App 이 기억한다 · `onClose` · `onOpenChat` · `onKeysChanged` · `onOpenUpdate` ·
 * `fallbackFocusRef` - 닫을 때 연 자리가 사라졌으면 포커스를 받을 자리(App 의 레일 끝 - 얼굴, 얼굴이 없으면 톱니).
 * 런타임 페이지가 청하는 Nabla 자리는 Chat 과 같은 호스트의 입구로 간다(features/chat/runtimeHost.js).
 */
export default function SettingsPane({ section = null, last = null, pairLink = null, onSection, onClose, onOpenChat, onKeysChanged, onOpenUpdate, fallbackFocusRef = null }) {
  const { isMemberApp, TeamMemory, MembersSettings } = extensionSlot('people')
  const { status: access } = useAccessStatus()
  const member = isMemberApp(access)
  const account = isAccountSession(access)
  const read = useEngineStatus(!member && !account)
  // 엔진 몫을 그리는가(sections.js 의 engineShown) - 멤버 · 계정 세션은 아니고, 모르는 동안은 있다고 보고, 실패했거나 구성되지 않았다고 답하면(공개판 포함) Chat 묶음이 물러난다
  const engine = engineShown({ member, account, phase: read.phase, configured: read.phase === 'ready' && isConfigured(read.status) })
  const mcp = useFeature('mcp')
  const desktop = !!desktopInfo()
  const { askConfirm, askEl } = useAsk()
  const sections = visibleSections({ member, engine, mcp, account })
  const current = pickSection(section, last, sections)
  const meta = sectionById(current)
  // This installation(D669) - `team` 슬롯의 맨 위 칸이다(lib/extensions.js · features/team/extension.js). 슬롯이 없는 판(공개판)은 null 이라 칸이 없다
  const InstallationIds = extensionSlot('team')?.InstallationIds || null
  const headingRef = useRef(null)
  const paneRef = useRef(null)
  const contentRef = useRef(null)
  useLayoutEffect(() => {
    contentRef.current.scrollTop = 0
    paneRef.current.querySelector('.nav-row[aria-current="page"]')?.scrollIntoView({ block: 'nearest' })
  }, [current])
  const selectId = useId()

  // 연 자리 - 첫 렌더에서 잡는다(아래 효과가 칸 안으로 초점을 옮기기 전)
  const [opener] = useState(() => (typeof document !== 'undefined' ? document.activeElement : null))
  useEscape(onClose)
  useLayoutEffect(() => {
    if (!paneRef.current?.contains(document.activeElement)) headingRef.current?.focus({ preventScroll: true })
  }, [])
  useEffect(() => () => {
    // 닫히면 연 자리로 - 그 사이 다른 곳(새 창 · 다른 칸)이 초점을 가져갔으면 뺏지 않는다. 연 자리가 사라졌으면(계정 메뉴에서 열고 Account 절에서 로그아웃해
    // 얼굴이 사라졌다, D710) 레일의 끝(`fallbackFocusRef` - 톱니)이 받는다 - 안 그러면 포커스가 body 에 떨어진다
    setTimeout(() => {
      const at = document.activeElement
      if (at && at !== document.body && at !== document.documentElement) return
      const target = opener && typeof opener.focus === 'function' && document.contains(opener) ? opener : fallbackFocusRef?.current
      if (target && typeof target.focus === 'function' && document.contains(target)) {
        try { target.focus({ preventScroll: true }) } catch { /* 이미 사라진 자리 */ }
      }
    }, 0)
  }, [opener])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (current && current !== last) onSection?.(current) }, [current])  // eslint-disable-line react-hooks/exhaustive-deps

  const go = (id) => onSection?.(id)
  // 찾기(D879) - 고른 설정의 절로 가서 그 줄을 드러낸다. 앞서 드러내던 일은 그만둔다
  const wide = useSideBySide()
  const search = useSettingsSearch({
    sections, engine,
    have: [!member && !account && 'owner', !member && !account && access?.via === 'session' && !access.remote && 'local', MembersSettings && 'people', desktop && 'desktop', mcp && 'mcp'].filter(Boolean),
  })
  const searching = search.query.trim() !== ''
  const reveal = useRef(null)
  useEffect(() => () => reveal.current?.(), [])
  const openFound = (row) => {
    reveal.current?.()
    go(row.section)
    reveal.current = revealSetting(() => contentRef.current?.querySelector(`[data-section-body="${row.section}"]`), row)
  }
  // 한 번 연 절은 숨긴 채 마운트해 둔다(App 의 탭과 같은 규칙) - 다른 절로 갔다 와도 쓰던 글 · 저장하지 않은 작업의 등록(useDirtyGuard)이 남고, 런타임 페이지는
  // 다시 서지 않는다. 칸을 닫으면 모두 내려간다(옛 모달도 닫으면 그랬다)
  const [visited, setVisited] = useState(() => (current ? [current] : []))
  useEffect(() => { if (current) setVisited((list) => (list.includes(current) ? list : [...list, current])) }, [current])
  // Nabla 의 줄과 함께 선 절의 페이지는 바닥 높이가 크다 - Nabla 의 줄이 길면 칸이 스크롤하고 페이지는 눌리지 않는다(플랫폼 N7 검토)
  const frameOf = (id, page, opts = {}) => (
    <RuntimePage key={`${id}:${page}`} path={`/nabla/settings/${page}`} name={page} onOpenChat={onOpenChat}
      className={sectionById(id)?.engineOnly ? 'flex-1 min-h-[240px]' : 'flex-1 min-h-[min(560px,70vh)]'} {...opts} />
  )
  const groups = groupedSections(sections)

  const body = (id) => {
    const meta = sectionById(id)
    const frame = (page, opts) => frameOf(id, page, opts)
    switch (id) {
      case 'account':
        return <AccountSection member={member} role={access?.person?.access_role || ''} />
      case 'appearance':
        return <Appearance embedded />
      case 'privacy':
        return <PrivacySection active={current === 'privacy'} />
      case 'notifications':
        return <NotificationsSection engine={engine} frame={frame} />
      case 'chat': case 'voice': case 'new-threads': case 'diffs': case 'projects-git': case 'scheduled-prompts': case 'computer-use':
        return frame(meta.engine, { title: meta.title })
      case 'shortcuts':
        return (
          <div className={STACK}>
            <Sub title="Nabla shortcuts" testId="settings-nabla-keys">
              <div className="settings-group">
                {NABLA_KEYS.map((k) => (
                  <div key={k.keys} className="settings-row">
                    <span className="settings-row-title">{k.what}</span>
                    <Kbd className="shrink-0">{k.keys}</Kbd>
                  </div>
                ))}
                {!member && !account && <QuickWindowRow />}
              </div>
            </Sub>
            {engine && <Sub title="Chat shortcuts" frame fill>{frame('keybindings')}</Sub>}
          </div>
        )
      case 'connect-apps':
        return <ConnectApps />
      case 'approvals':
        return <ApprovalSettings />
      case 'spend':
        return <div id="settings-spend"><SpendSettings /></div>
      case 'api-keys':
        return <ConnectSettings parts={['keys']} title={null} testId="settings-api-keys" onKeysChanged={onKeysChanged} />
      case 'agent-access':
        return <AgentAccessSection account={account} mcp={mcp} active={current === 'agent-access'} askConfirm={askConfirm} />
      case 'memory':
        return <MemorySection account={account} member={member} active={current === 'memory'} onClose={onClose} TeamMemory={TeamMemory} />
      case 'connect':
        return (
          <div className={STACK}>
            <ConnectSection onOpenChat={onOpenChat} pairLink={pairLink} />
            {engine && <Sub title="Connected environments" frame fill>{frame('connections')}</Sub>}
          </div>
        )
      case 'power':
        return <PowerSection />
      case 'browser':
        return (
          <div className={STACK}>
            <BrowserSettings askConfirm={askConfirm} title={engine ? 'Web tabs' : null} />
            {engine && <Sub fill>{frame('browser')}</Sub>}
          </div>
        )
      case 'maintenance':
        return (
          <div className={STACK}>
            {desktop && <UsagePolling />}
            {desktop && <SourcesRefresh />}
            {!desktop && !engine && <div className="settings-group"><p className="settings-row text-sm text-mut">Usage polling and data refresh are set in the Nabla desktop app.</p></div>}
            {engine && <Sub title="Chat" frame fill>{frame('maintenance')}</Sub>}
          </div>
        )
      case 'about':
        return (
          <div className={STACK}>
            {!member && !account && (
              <Sub title="Welcome" testId="settings-first-run">
                <div className="settings-group">
                  <div className="settings-row">
                    <p className="min-w-0 text-sm text-mut">Set up the agents on this computer.</p>
                    <button type="button" className="btn-secondary btn-sm shrink-0" onClick={firstRunWindow.open}
                      data-testid="settings-first-run-open">Open</button>
                  </div>
                </div>
              </Sub>
            )}
            {desktop && <VersionAndUpdates onOpenUpdate={onOpenUpdate} />}
            {engine && <ChatVersion />}
            <Help local={!account && !member && access?.via === 'session' && !access.remote} />
            {!member && InstallationIds && <InstallationIds />}
            {engine && <Sub fill>{frame('licenses')}</Sub>}
          </div>
        )
      default:
        return null
    }
  }

  // 런타임 페이지를 든 절은 그 페이지가 남은 높이를 다 쓴다(플랫폼 N7). 런타임 페이지만 있는 절(Chat 묶음)은 칸이 넘치지 않고 스크롤은 그 페이지 안의
  // 하나다. Nabla 의 줄과 함께 선 절은 페이지가 남은 높이를 받되 바닥 높이가 있어 Nabla 의 줄이 길면 칸이 스크롤한다.
  // 어느 쪽이든 아래 여백(pb-8)을 두지 않는다 - 페이지가 창의 바닥까지 닿는다
  const fill = !!meta?.engine && (engine || !!meta?.engineOnly)
  const pure = fill && !!meta?.engineOnly
  return (
    <>
      <div ref={paneRef} role="dialog" aria-modal="false" aria-labelledby="settings-title" data-testid="settings" data-section={current || undefined}
        className="settings-pane absolute inset-0 z-20 flex flex-col bg-bg">
        <header className="pane-header">
          <h1 id="settings-title" ref={headingRef} tabIndex={-1} className="pane-title outline-none">Settings</h1>
          <div className="flex-1" />
          <button type="button" className="btn-ghost" onClick={onClose} data-testid="settings-done" title="Close Settings (Esc)"><IconCheck />Done</button>
        </header>
        <div className="flex flex-1 min-h-0">
          <nav aria-label="Settings sections" className="settings-nav flex max-md:hidden w-[220px] shrink-0 flex-col gap-3 overflow-y-auto px-2 py-3" data-testid="settings-nav">
            {wide && (
              <SettingsSearch search={search} onPick={openFound} icons={SECTION_ICONS}>
                {groups.map((g) => (
                  <div key={g.id} className="flex flex-col gap-0.5" role="group" aria-label={g.label || 'General'}>
                    {g.label && <div className="group-label px-2.5 pb-1 pt-1">{g.label}</div>}
                    {g.sections.map((s) => {
                      const Icon = SECTION_ICONS[s.id]
                      return (
                        <button key={s.id} type="button" className="nav-row focus-visible:outline-offset-[-2px]!"
                          aria-current={s.id === current ? 'page' : undefined} data-testid={`settings-nav-${s.id}`} onClick={() => go(s.id)}>
                          <Icon />
                          <span className="min-w-0 flex-1 truncate">{s.title}</span>
                        </button>
                      )
                    })}
                  </div>
                ))}
              </SettingsSearch>
            )}
          </nav>
          <div ref={contentRef} className={`flex-1 min-w-0 overflow-y-auto ${fill ? 'flex flex-col' : ''}`} data-testid="settings-content">
            <div className={`settings-body mx-auto w-full min-w-0 max-w-[824px] space-y-5 ${fill ? `flex flex-1 flex-col ${pure ? 'min-h-0' : ''}` : 'pb-10'}`}>
              {!wide && (
                <div className="space-y-2" data-testid="settings-narrow-head">
                  <SettingsSearch search={search} onPick={openFound} icons={SECTION_ICONS}>
                    <label htmlFor={selectId} className="sr-only">Settings section</label>
                    <select id={selectId} className="input w-full" value={current || ''} onChange={(e) => go(e.target.value)} data-testid="settings-section-select">
                      {groups.map((g) => (
                        <optgroup key={g.id} label={g.label || 'General'}>
                          {g.sections.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
                        </optgroup>
                      ))}
                    </select>
                  </SettingsSearch>
                </div>
              )}
              {/* 좁은 창에서는 결과가 본문의 자리에 선다 - 본문은 마운트된 채 숨는다 */}
              {meta && !meta.ownHead && (wide || !searching) && (
                <div className="settings-heading" data-testid="settings-section-head">
                  <h2 className="settings-title">{meta.title}</h2>
                </div>
              )}
              {visited.filter((id) => sections.some((s) => s.id === id)).map((id) => (
                <div key={id} hidden={id !== current || (searching && !wide)} className={id === current && fill && (wide || !searching) ? `flex flex-1 flex-col ${pure ? 'min-h-0' : ''}` : ''}
                  data-section-body={id} data-testid={`settings-section-${id}`}><Shown when={id === current}>{body(id)}</Shown></div>
              ))}
            </div>
          </div>
        </div>
      </div>
      {/* 확인 상자는 칸 밖의 형제로 */}
      {askEl}
    </>
  )
}
