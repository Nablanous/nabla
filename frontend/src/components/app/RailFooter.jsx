// 레일 아래 묶음(app-frame PRD §4.5 · D576 · D698) - 위에서 아래로 상태 항목들(Needs you -> 터미널 -> 알림 허락 -> 업데이트 -> 절전 방지, 보일 것이 있을 때만) -> 사용률
// (계정 줄 화살표 + 고리) -> Settings 톱니 -> 계정(얼굴 하나, 왼쪽 아래 구석). 늘 있는 것은 사용률 · 톱니이고 계정은 누가 로그인했을 때만 선다(D710 - 아무도 로그인하지
// 않았으면 얼굴 원을 그리지 않고 묶음이 톱니로 끝난다). 셋은 맨 아래에 서 있으므로 상태 항목이 생기고 사라져도 움직이지 않는다. Workspace 는 위 주 탭 묶음의
// Routines 바로 아래에 선다. 고리 · 톱니 · 계정 얼굴은 판 없이 레일 면에 바로 선다.
// 옛 Menu(⋯)는 걷었다 - 그 항목(Runs · Usage · Settings · Update)은 계정 메뉴가 품는다(D576 - Benchmarks 는 D746 에서 앱 화면에서 걷었다). Settings 톱니는 주인의 요청으로 돌아왔다(D698 D7 - D576 을 일부
// 되돌린다) - 계정 메뉴의 Settings 줄도 그대로 있다.
// 묶음 사이에는 선을 긋지 않는다 - 상태 항목은 표지가 있어 늘 있는 둘과 이미 갈린다. 사람 여럿 모드의 공유 표시는 계정 메뉴의 Sign out 아래에 선다(D512 · D746).
// 바깥 요소가 `sidebar-footer` testid 를 이어받는다. 팝오버는 App 의 값 하나(`popover` - null 이거나 항목 이름)로 한 번에 하나만 열린다.
//
// 항목마다 판정 · 수 · 문구 · 자료는 옛 사이드바 칸 그대로다(자리만 옮겼다). 레일에는 칸 · 줄을 짓지 않는다: 알릴 것은 항목 + 팝오버로 더하고 보일 것이 없으면 그리지 않는다.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useKeepAwake } from '../../lib/keepAwake.js'
import { liveText, needsYou } from '../../lib/railStatus.js'
import { shortcutLabel } from '../../lib/shortcuts.js'
import { occludesWebView } from '../../features/browser/browserBridge.js'
import { IconGear } from '../icons.jsx'
import { KeepAwakeIndicator } from './KeepAwake.jsx'
import RailItem from './RailItem.jsx'
import NotifyAllowLine from './NotifyAllowLine.jsx'
import SidebarNeedsYou from './SidebarNeedsYou.jsx'
import SidebarUsage from './SidebarUsage.jsx'
import UpdateBanner from './UpdateBanner.jsx'
import AccountMenu from '../../features/profile/AccountMenu.jsx'
import { accountShown, profileOf } from '../../features/profile/profile.js'
import { googleOpen, isAccountSession, isSignedIn, useAccessStatus } from '../../lib/access/accessStatus.js'
import { useConnectAccount } from '../../lib/connectAccount.js'
import { extensionSlot } from '../../lib/extensions.js'
import SidebarTerminals from '../../features/terminals/SidebarTerminals.jsx'

const NONE = []

// 마지막으로 얼굴이 섰는가(이 브라우저의 이 설치, D710) - Nabla Account 의 답을 기다리는 첫 그리기에서 얼굴 자리를 비워 둘지만 정한다. 얼굴을 그리지는 않는다
// (로그아웃한 사람에게 얼굴이 서면 안 된다). 맞으면 답이 와도 고리 · 톱니가 움직이지 않고, 틀리면(그 사이 로그인 · 로그아웃) 한 번 움직인다
const FACE_HINT = 'nabla.rail.accountFace'
function readFaceHint() {
  try { return window.localStorage.getItem(FACE_HINT) === '1' } catch { return false }
}
function writeFaceHint(on) {
  try { window.localStorage.setItem(FACE_HINT, on ? '1' : '0') } catch { /* 저장소가 막힌 판 - 다음 시작에 한 번 움직일 뿐이다 */ }
}

/** 계정 항목(D512)에 사람 여럿 모드의 조각을 꽂는다 - 로그인 상태 · 권한 판정 · 접속 표시 · 등급은 그 모드의 모듈에 있고, 항목 자신은 코어라 그 모듈을 가져오지 않는다(공개판의 import 경계).
 *  접속 표시는 공유 모드에서 로그인한 사람이 읽는다(`usePresence(sharing)` - 주인과 이 PC 의 멤버. 읽는 것이 곧 "지금 있음" 이다. 한 사람 모드는 부르지 않는다).
 *  등급(`Free` · `Pro` · `Enterprise`, 관리자면 `Admin` - 메뉴 머리의 이름 밑, D576 · D882)은 계정 세션이 아닌 사람이 메뉴를 열 때만 묻고, 읽은 사람(`via` · 사람 id)의 것으로만 쓴다.
 *  이 PC 주인의 Nabla Account(Nabla Connect 의 relay 계정)는 여기서 읽는다(앱을 열 때 · 메뉴를 열 때 · 로그인 알림) - 계정 줄의 Sign in · Sign out 과 머리의 메일이
 *  그것을 따른다. 멤버 · 다른 기기의 세션은 읽지 않는다. `lockable` 은 로그아웃해도 돌아올 문(멤버 · 공유 모드 · 다른 기기 · 열린 Google 문)이 있는가다.
 *  항목은 누가 로그인했을 때만 그린다(D710, `profile.accountShown` - 계정 세션 · 서버가 말한 이름 · Google 사진 · 메일 가운데 하나). 그래서 Nabla Account 는 얼굴이
 *  없어도 읽는다(그 계정의 메일이 얼굴을 세운다). 얼굴이 없는 동안에는 등급을 미리 읽지 않고, 그 사이 계정 메뉴를 가리키던 팝오버 값은 비운다.
 *  얼굴이 그 계정의 첫 답을 기다리는 동안(사람 정보 없이 Nabla Account 만 이은 주인)은 지난번에 얼굴이 섰으면 같은 크기의 빈 자리를 둔다(`FACE_HINT`) -
 *  답이 와서 얼굴이 서도 고리 · 톱니가 36px 위로 뛰지 않고, 톱니를 겨눈 누름이 얼굴에 떨어지지 않는다. 빈 자리는 누를 수도 읽을 수도 없다. */
function AccountSlot({ sharing, sharingServer, popover, onPopover, ...rest }) {
  // 사람 여럿 모듈은 등록부의 `people` 슬롯이다(C2-26) — 없는 판에서는 접속 표시 · 등급 글 · 공유 구역이 비고, 훅 자리는 훅을 부르지 않는 기본값이 채운다
  const { usePresence, livePresenceText, usePlanLabel, SharingSection, GoogleSignIn } = extensionSlot('people')
  const { status } = useAccessStatus()
  const presence = usePresence(sharing)
  const member = isAccountSession(status)
  const host = isSignedIn(status) && !member
  const reads = host && !status?.remote
  const connectAccount = useConnectAccount(reads, popover === 'account')
  const shown = accountShown(profileOf(status, null, connectAccount))
  const waiting = reads && connectAccount === undefined && !shown
  const [hint] = useState(readFaceHint)
  const planLabel = usePlanLabel(host && shown, popover === 'account', `${status?.via || ''}:${status?.person?.id || ''}`)
  const lockable = member || !!status?.team || !!status?.remote || (Boolean(GoogleSignIn) && googleOpen(status))
  useEffect(() => { if (!shown && popover === 'account' && onPopover) onPopover(null) }, [shown, popover, onPopover])
  useEffect(() => { if (status && !waiting) writeFaceHint(shown) }, [status, waiting, shown])
  if (!shown) return waiting && hint ? <span aria-hidden="true" className="h-8 w-8 shrink-0" data-testid="account-slot-pending" /> : null
  return (
    <AccountMenu status={status} member={member} planLabel={planLabel} connectAccount={connectAccount} lockable={lockable}
      presenceText={sharing ? livePresenceText(presence) : ''}
      sharingSection={sharing && SharingSection ? <SharingSection server={sharingServer} presence={presence} /> : null} popover={popover} onPopover={onPopover} {...rest} />
  )
}

/** 화면 읽기 프로그램에 알리는 숨은 한 줄 - 옛 `Needs you` 수의 `aria-live` 와 절전 방지 표시의 `role="status"` 가 이 한 곳으로 이사했다(새 동작이 아니다).
 *  항목 안으로 들어간 수 · 표시는 단추의 표지라 화면 읽기 프로그램이 "기다리는 일이 생겼다" 를 따로 듣지 못한다. 레일 밖(body)에 그려
 *  레일 안의 보이는 글자가 0 이라는 규칙을 지킨다. 절전 방지 상태를 직접 구독해 그것이 바뀔 때 묶음 전체가 다시 그려지지 않게 한다. */
function RailLive({ needsCount, unread }) {
  const keep = useKeepAwake()
  const text = liveText({ needsCount, unread, awake: !!(keep && keep.supported && keep.enabled && keep.active) })
  const node = <div role="status" data-testid="rail-live" className="sr-only">{text}</div>
  return typeof document === 'undefined' ? node : createPortal(node, document.body)
}

/**
 * `popover` / `onPopover` 레일 팝오버 값 하나(null | 'needs' | 'terminals' | 'update' | 'usage' | 'account') ·
 * Needs you: `waitingRuns` `approvals` `unreadReports` `requestedTasks` `runRequests` `designPlans`(승인을 기다리는 Del 의 계획 수) `engineRequests`(사람의 답을 기다리는
 *   엔진 요청 수, D651 3단계) `botChats`(지시가 시작 승인을 기다리는 봇 대화 수, D587 - 레일의 Inbox 항목이 걷혀 엔진이 꺼진 동안 이 승인을 세는 자리는 여기뿐이다, D660 6)
 *   `memoryRequests`(잠근 기억을 읽게 해 달라는 에이전트의 요청 수, D785) `orgMessages`(허락을 기다리는 조직 메시지 수, D676) `decisions`(Inbox 의 나머지 결정 카드 수,
 *   `lib/waitingDecisions.js`) `onOpenRun` `onOpenRuns` `onOpenInbox` ·
 * 알림 허락: `onNotifyBlocked` ·
 * 업데이트: `updateMark`(셸 업데이트의 거친 표지) `onReviewUpdate` · 사용률: `onOpenUsage` ·
 * 계정 메뉴: `auxTabs` `tab` `settingsOpen`(Settings 톱니의 알약도 이것이 켠다) `onGoAux` `liveDot` `waitingCount` `onOpenSettings`(절전 방지 항목 · Settings 톱니도 이것을 연다) `onOpenUpdateDialog`
 * `accountButtonRef`(App 이 Settings 를 닫고 다른 창을 열 때 포커스를 돌려 둘 자리) · `sharing`(사람 여럿 모드에서 로그인한 세션, 주인과 이 PC 의 멤버 - Sign out 아래에 공유 표시와
 * Who's here) `sharingServer` ·
 * `member`(이 PC 에서 앱을 연 멤버 - 계정 항목만 선다. Needs you · 터미널 · 알림 허락 · 업데이트 · 절전 방지 · 사용률은 PC 주인의 일이고 그 읽기는 멤버에게 닫혀 있다).
 */
export default function RailFooter({
  popover = null, onPopover, waitingRuns, approvals = NONE, unreadReports = 0, requestedTasks = 0, runRequests = 0, designPlans = 0, engineRequests = 0, botChats = 0,
  memoryRequests = 0, orgMessages = 0, decisions = 0, onOpenRun, onOpenRuns, onOpenInbox, onNotifyBlocked, updateMark: shellUpdate = '', onReviewUpdate, onOpenUsage,
  auxTabs, tab, settingsOpen = false, onGoAux, liveDot = null, waitingCount = 0, onOpenSettings, onOpenUpdateDialog, accountButtonRef,
  sharing = false, sharingServer = null,
  terminalRows = NONE, onOpenTerminal, member = false,
}) {
  // 업데이트 항목은 이 묶음이 `updateMark` 로 세우고 거둔다. 거둬진 항목은 자기 효과(`usePopoverItem`)를 돌릴 수 없으므로 팝오버 값이 그 항목을 가리키고 있으면 여기서 비운다 -
  // 안 비우면 판이 다시 나타날 때 항목이 저절로 열린 채로 선다
  // 멤버에게는 업데이트 표지도 없다(설치를 바꾸는 것은 주인이다) - 팝오버가 그것을 가리키고 있으면 아래 효과가 비운다
  const updateMark = member ? '' : shellUpdate
  useEffect(() => { if (!updateMark && popover === 'update' && onPopover) onPopover(null) }, [updateMark, popover, onPopover])
  const needs = useMemo(() => needsYou({ waitingRuns, approvals, unreadReports, requestedTasks, runRequests, designPlans, engineRequests, botChats, memoryRequests, orgMessages, decisions }),
    [waitingRuns, approvals, unreadReports, requestedTasks, runRequests, designPlans, engineRequests, botChats, memoryRequests, orgMessages, decisions])
  // App 이 Settings 를 닫고 업데이트 창을 열 때 포커스를 돌려 둘 자리(`accountButtonRef`) - 얼굴이 서 있으면 얼굴, 아무도 로그인하지 않아 얼굴이 없으면(D710) 묶음의 끝인
  // Settings 톱니다. 두 단추의 ref 를 따로 받아 둘 중 서 있는 것을 건다(얼굴이 먼저다)
  const ends = useRef({ gear: null, face: null })
  const aim = useCallback(() => {
    const el = ends.current.face || ends.current.gear
    if (typeof accountButtonRef === 'function') accountButtonRef(el)
    else if (accountButtonRef) accountButtonRef.current = el
  }, [accountButtonRef])
  const gearRef = useCallback((el) => { ends.current.gear = el; aim() }, [aim])
  // 얼굴이 그 메뉴째 사라지면(로그아웃 · 메뉴를 열며 다시 읽은 답이 로그아웃) 포커스가 body 로 떨어진다 - 얼굴이나 그 메뉴가 포커스를 쥐고 있었으면 묶음의 끝인
  // 톱니가 받는다(D710 - 얼굴은 이제 사라질 수 있다). 다른 곳이 쥔 포커스는 건드리지 않는다
  const faceRef = useCallback((el) => {
    const gone = ends.current.face
    ends.current.face = el
    aim()
    if (el || !gone || typeof document === 'undefined') return
    const at = document.activeElement
    const held = !!at && (gone.contains(at) || !!at.closest?.('#account-menu'))
    if (!held) return
    queueMicrotask(() => {
      const now = document.activeElement
      if (!ends.current.face && ends.current.gear && (!now || now === document.body || !now.isConnected)) ends.current.gear.focus({ preventScroll: true })
    })
  }, [aim])
  return (
    <div data-testid="sidebar-footer" className="shrink-0 flex flex-col items-center gap-1 px-2 pb-2 pt-1">
      {!member && (
        <>
          <SidebarNeedsYou needs={needs} approvals={approvals} popover={popover} onPopover={onPopover}
            onOpenRun={onOpenRun} onOpenRuns={onOpenRuns} onOpenInbox={onOpenInbox} />
          <SidebarTerminals rows={terminalRows} popover={popover} onPopover={onPopover} onOpen={onOpenTerminal} />
          <NotifyAllowLine onBlocked={onNotifyBlocked} />
        </>
      )}
      {/* 업데이트 항목 - 새 판이 있을 때만, 어느 탭에서나 보이는 자리. 셸의 브리지가 없으면 updateMark 가 늘 '' 이라 그려지지 않는다.
          보류된 설치의 `Review and restart` 는 계정 메뉴의 Update 와 같은 업데이트 창을 연다. */}
      {updateMark && <UpdateBanner popover={popover} onPopover={onPopover} onReview={onReviewUpdate} />}
      {!member && (
        <>
          <KeepAwakeIndicator onOpenSettings={() => onOpenSettings?.('power')} />
          {/* 구독 사용률 - 서버 캐시만 읽는다. 트리거 이름에 `Account` · `Settings` 를 넣지 않는다(스펙이 그 이름으로 항목을 찾는다). */}
          <SidebarUsage popover={popover} onPopover={onPopover} onOpenUsage={onOpenUsage} />
        </>
      )}
      {/* Settings 톱니(D698 D7) - 누르면 Settings 칸이 열리고, 열린 동안 칸이 고른 면(`bg-sidebar-sel`)이 된다. 유리 판은 없다(D712). 툴팁 둘째 줄은 단축키다(App 의 Ctrl+, · ⌘,).
          아무도 로그인하지 않았으면 묶음의 끝이다 - 로그인 · 이 브라우저에서 나가기는 그 안의 Account 절이 맡는다 */}
      <RailItem icon={IconGear} label="Settings" testId="rail-settings" marked={settingsOpen} tipStatus={shortcutLabel('mod+,')}
        onClick={() => onOpenSettings?.()} occludes={occludesWebView} buttonRef={gearRef} />
      {/* 계정(D512 · D531 · D537 · D576) - 왼쪽 아래 구석. 로그인한 사람의 얼굴 하나이고(없으면 그리지 않는다, D710), 메뉴는 보조 탭 · Settings · Update · Sign out(사람 여럿 모드는 그 아래 공유 표시) */}
      <AccountSlot popover={popover} onPopover={onPopover} sharing={sharing} sharingServer={sharingServer} buttonRef={faceRef}
        auxTabs={auxTabs} tab={tab} onGoAux={onGoAux} liveDot={liveDot} waitingCount={waitingCount} updateMark={updateMark}
        onOpenSettings={onOpenSettings} onOpenUpdateDialog={onOpenUpdateDialog} />
      <RailLive needsCount={needs.count} unread={needs.unreadReports} />
    </div>
  )
}
