// 레일의 계정 항목과 그 메뉴(D512 · D537 · D576) - 아래 묶음의 맨 끝, 왼쪽 아래 구석에 선다. 항목은 로그인한 사람의 얼굴(Avatar) 하나이고 그 밑에 글이 없다.
// 아무도 로그인하지 않았으면(계정 신원이 없다 - `profile.accountShown`) 아래 묶음(RailFooter)이 이 항목을 그리지 않는다(D710) - 묶음은 Settings 톱니로 끝나고, 메뉴의 줄은
// 다른 길로 닿는다(Runs · Usage 는 ⌘K, Settings 는 톱니와 Ctrl+,, 로그인 · 이 브라우저에서 나가기는 Settings › Account).
// 접근 이름은 `Account`, 툴팁은 이름 · 어디서 들어왔는가다(D703 - 레일 툴팁은 바깥 표면이라 메일을 싣지 않는다. 메일은 메뉴 머리의 가린 글이다). 보조 탭이 열려 있으면 상태 글이 그것을 말하며(`Runs is open`), 받을 판이
// 있으면 점(info)과 `Update waiting` 이 붙는다(옛 Menu 트리거의 표지가 이사했다). 사람 여럿 모드에서 로그인한 사람에게는 지금 있는 사람 수가 상태 글 끝에 붙는다.
//
// 메뉴(D576 - 데스크톱 AI 앱의 프로필 메뉴 꼴이고 옛 Menu(⋯)의 항목을 다 품는다): 머리(얼굴 · 이름 · 등급과 역할 · 메일) → 보조 탭(Runs · Usage) ·
// Settings(단축키를 오른쪽에 적는다 - App 의 Ctrl+, · ⌘,) → (받을 판이 있으면) Update · Sign out 으로 끝난다. 옛 Getting started 줄은 첫 실행 안내와 함께 걷었다(D698 D12).
// Sign out 아래의 접힌 `Details`(어디서 들어왔는가 - This PC · Shared address)는 걷었다(D746 - D537 의 접힌 구역). 어디서 들어왔는가는 칸의 툴팁이 그대로 말한다.
// 사람 여럿 모드에서 로그인했으면 그 구역에 있던 공유 구역(서버의 호스트 · id · 판, 인원, Who's here)만 Sign out 아래 선 하나 뒤에 접지 않고 선다.
// 항목 묶음은 `role="menu"` 이고 ↑ ↓ 가 그 안을 돌며 Home · End 가 양끝이다. 머리와 공유 구역은 고를 항목이 아니라서 묶음 밖에 두고 팝오버 전체는 대화상자다 -
// 묶음은 Tab 자리가 하나라(roving tabindex) Tab · Shift+Tab 이 머리의 눈 단추(가린 메일)와 공유 구역 사이에서 마지막으로 머문 줄로 들고, 경계에서는 팝오버를
// 닫는다(RailPopover).
// 계정 줄은 이 PC 주인의 Nabla Account(Nabla Connect 의 relay 계정, `lib/connectAccount.js`)를 따른다(`accountRow`). 로그아웃해도 돌아올 문이 있는 세션(멤버 · 공유 모드 ·
// 다른 기기 · Google 문, `lockable`)이면 `Sign out` 이 그 계정(로그인했으면)과 이 브라우저에서 따로 나간다 - relay 가 실패해도 이 브라우저는 잠근다(`api.logout` -
// Settings › Account 의 `Sign out of this browser` 와 같은 길, 입구가 앱 위에 로그인 덮개를 덮고 쓰던 글은 남는다). 그런 문이 없는 한 사람 모드는 그 계정만 다룬다 -
// 로그인했으면 `Sign out`, 아니면 `Sign in` 이고, 상태를 읽는 동안은 누를 수 없다. 이 브라우저는 잠그지 않는다 - 잠그면 `Continue offline` 하나만 남아 곧바로 같은
// 자리로 돌아온다. 오류 글은 가린 글로 그린다(D703 - relay 의 문장에 메일이 들 수 있다).
// 프로필은 입구가 읽은 상태와 계정 세션의 내 정보, 주인의 Nabla Account 에서만 온다(`profile.js`).
// 이 항목은 코어다 - 사람 여럿 모드의 모듈(공개판에서 빠지는 폴더)을 가져오지 않는다. 그 모드의 조각(로그인 상태 · 권한 판정 · 접속 표시의 글 · 공유 구역)은 아래 묶음(RailFooter)이
// 값과 요소로 꽂아 준다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { IconArrowDownCircle, IconGear, IconSignIn, IconSignOut } from '../../components/icons.jsx'
import RailItem from '../../components/app/RailItem.jsx'
import RailPopover from '../../components/app/RailPopover.jsx'
import PrivateText, { PrivateInline } from '../../components/PrivateText.jsx'
import RunningArc from '../../components/RunningArc.jsx'
import { outerLabel } from '../../lib/privateText.js'
import { isMacPlatform } from '../../lib/shortcuts.js'
import { updateTag, useDesktopUpdate } from '../../lib/desktopBridge.js'
import { menuStatus } from '../../lib/railStatus.js'
import { usePopoverItem } from '../../lib/usePopoverItem.js'
import { signInToNablaAccount, signOutOfNablaAccount } from '../../lib/connectAccount.js'
import { accountRow, runSignOut } from '../../lib/connectAccountState.js'
import { occludesWebView } from '../browser/browserBridge.js'
import Avatar from './Avatar.jsx'
import { accountLine, profileOf, tierLabel } from './profile.js'

// 팝오버의 DOM id - 트리거의 aria-controls 가 이걸 가리킨다
const POPOVER_ID = 'account-menu'
const HEADER_ID = 'account-header'
// 키보드 포커스에만 그리는 테두리 - 마우스로 연 메뉴의 첫 줄(틀이 포커스를 준다)에는 그리지 않는다. 끝의 `!` 는 전역 포커스 링(층 밖, +2px)을 이기려는 것이다(RailItem 과 같다)
const KEY_RING = 'focus-visible:outline-2 focus-visible:outline-blue focus-visible:outline-offset-[-2px]!'
// 메뉴 줄 - 왼쪽 16px 아이콘(보조 글자색) · 이름(본문 색) · 오른쪽 끝의 단축키나 표지. 줄 높이 26px 의 맥OS 메뉴 결이고, 포인터 · 키보드 포커스에는 유리 면 위의
// 옅은 덧칠만 켠다(`.rail-menu-row`, D576). 열려 있는 보조 탭의 줄(`data-on`)은 한 단 짙은 덧칠에 굵은 글자다
const ROW = `rail-menu-row w-full text-left px-2 py-[5px] rounded-md flex items-center gap-2.5 text-sm transition-colors ${KEY_RING} disabled:opacity-64`
const ROW_IDLE = 'text-ink'
const ROW_ON = 'text-head font-medium'
// 구분선 - 양옆을 들인 머리카락 선(`.rail-menu-sep`)
const SEPARATOR = <div role="separator" className="rail-menu-sep" />

/** 계정 세션이면 내 정보(`GET /api/auth/me` - 자기 메일은 자기에게만 나간다)를 한 번 읽는다. 못 읽으면 null 이고 프로필은 상태의 이름 · 역할로 선다. */
function useMine(member, personId) {
  const [me, setMe] = useState(null)
  useEffect(() => {
    setMe(null)
    if (!member) return undefined
    let active = true
    api.me().then((data) => { if (active) setMe(data) }).catch(() => {})
    return () => { active = false }
  }, [member, personId])
  return me
}

/** Settings 의 단축키 - App 이 같은 키를 받는다. 맥은 ⌘ 다. 보이는 글은 줄 이름(`Settings`)에 섞지 않고 키는 `aria-keyshortcuts` 가 말한다. */
function settingsShortcut() {
  const mac = typeof navigator !== 'undefined' && isMacPlatform(navigator.platform)
  return mac ? { text: '⌘,', aria: 'Meta+,' } : { text: 'Ctrl+,', aria: 'Control+,' }
}

/** Runs 줄의 끝 - 사람을 기다리는 run 의 수, 없으면 도는 동안의 얇은 호다(D786 - 방 목록의 줄 끝과 같다). 이름에 섞지 않고, 수는 줄의 글자색을 따른다. */
function RunsMark({ dot, count }) {
  if (!dot) return null
  return (
    <span aria-hidden="true" className="ml-auto flex items-center">
      {dot === 'waiting' ? <span data-testid="tab-badge" data-count={count} className="text-2xs tabular-nums">{count}</span> : <RunningArc />}
    </span>
  )
}

/** Update 줄의 꼬리 - 셸 상태 전체를 구독하는 것은 이 꼬리와 업데이트 창, 레일의 업데이트 항목뿐이라 받는 동안 진행률이 바뀌어도 앱 전체가 다시 그리지 않는다. */
function UpdateTag() {
  const s = useDesktopUpdate()
  return <span className="ml-auto text-2xs tabular-nums text-mut">{updateTag(s)}</span>
}

/**
 * `status` 입구가 읽은 로그인 상태 · `member` 계정 세션인가 · `planLabel` 이 설치의 등급이나 관리자(`Free` · `Pro` · `Enterprise` · `Admin`, 모르면 빈 글, 읽는 중이면 null) ·
 * `presenceText` 지금 있는 사람 수의 글(상태 글 끝, 없으면 빈 글) ·
 * `sharingSection` Sign out 아래에 꽂는 공유 구역(서버 표시 · Who's here - 사람 여럿 모드에서 로그인한 세션만, 없으면 null) · `popover` / `onPopover` App 의 레일 팝오버 값 하나 ·
 * `buttonRef` 트리거 ref(Settings 를 닫고 다른 창을 열 때 App 이 이리로 포커스를 돌려 둔다) · 보조 탭: `auxTabs` `tab` `onGoAux(id)` `liveDot` `waitingCount`(Runs 줄의 점과 수) ·
 * `updateMark` 셸 업데이트의 거친 표지('' · 'item' · 'dot' - 사람이 할 일이 있다) · `onOpenSettings()` · `onOpenUpdateDialog()` ·
 * `connectAccount` 주인의 Nabla Account(`useConnectAccount` 의 값 - undefined 아직 · null 못 읽음 · `{ signedIn, email, tier, picture }`) ·
 * `lockable` 로그아웃해도 돌아올 문이 있는 세션인가(아니면 Nabla Account 에서만 나가고 이 브라우저는 잠그지 않는다).
 * 칸의 알약은 보조 탭이 열린 동안만 켜진다 - Settings 칸이 열린 것은 레일의 Settings 톱니가 말한다(D698 D7).
 */
// 옛 `Organization` 줄(D540)은 걷었다 - 조직은 Workspace 한 곳에 있다(D674)
export default function AccountMenu({ status = null, member = false, planLabel = '', presenceText = '', sharingSection = null,
  popover, onPopover, buttonRef = null, auxTabs, tab, onGoAux, liveDot = null, waitingCount = 0, updateMark = '',
  onOpenSettings, onOpenUpdateDialog, connectAccount = undefined, lockable = true }) {
  const me = useMine(member, status?.person?.id)
  const profile = profileOf(status, me, connectAccount)
  const { open, toggle, close } = usePopoverItem('account', popover, onPopover)
  const btn = useRef(null)
  const items = useRef([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [waiting, setWaiting] = useState(false)       // Nabla Account 로그인을 시스템 브라우저에서 기다린다
  const flowRef = useRef(null)
  useEffect(() => () => { if (flowRef.current) flowRef.current.cancelled = true }, [])
  const linked = connectAccount?.signedIn === true
  const action = accountRow(connectAccount, lockable)
  const plan = planLabel || (linked ? tierLabel(connectAccount.tier) : '')
  // 묶음의 Tab 자리(roving tabindex) - 마지막으로 포커스를 받은 줄의 id 이고 닫으면 첫 줄로 돌아간다
  const [stop, setStop] = useState(null)
  const tabs = Array.isArray(auxTabs) ? auxTabs : []
  const openEntry = tabs.find((t) => t.id === tab) || null
  const setBtn = useCallback((el) => {
    btn.current = el
    if (typeof buttonRef === 'function') buttonRef(el)
    else if (buttonRef) buttonRef.current = el
  }, [buttonRef])
  useEffect(() => { if (!open) { setError(''); setStop(null) } }, [open])

  // 고른 뒤 - 팝오버를 닫고 트리거에 먼저 포커스를 준 다음 간다. 열린 창은 연 순간의 activeElement 로 포커스를 돌려주므로 사라질 줄이 아니라 트리거여야 한다
  const pick = (fn) => {
    onPopover(null)
    if (btn.current) btn.current.focus()
    if (fn) fn()
  }

  // 두 곳에서 따로 나간다(`runSignOut`) - relay 가 실패해도 이 브라우저 세션은 거둔다. `api.logout` 이 성공하면 입구가 잠겨(nabla:auth-required) 로그인 덮개가 앱을 덮는다
  const signOut = async () => {
    setBusy(true); setError('')
    const failed = await runSignOut(action, { connect: signOutOfNablaAccount, browser: () => api.logout() })
    setBusy(false)
    if (failed.length) setError(`Could not sign out of ${failed.join(' or ')}. Try again.`)
    else onPopover(null)
  }
  // Nabla Account 로그인 - 시스템 브라우저에서 끝난다. 기다리는 동안 같은 줄이 그 기다림을 멈춘다
  const signIn = async () => {
    if (flowRef.current) {
      flowRef.current.cancelled = true
      flowRef.current = null
      setWaiting(false)
      return
    }
    const flow = { cancelled: false }
    flowRef.current = flow
    setError(''); setWaiting(true)
    try {
      await signInToNablaAccount({ cancelled: () => flow.cancelled })
    } catch (err) {
      if (!flow.cancelled) setError(err?.message || 'Could not sign in to your Nabla Account. Try again from Settings › Computers.')
    } finally {
      if (flowRef.current === flow) { flowRef.current = null; setWaiting(false) }
    }
  }

  // 메뉴 묶음의 키 - ↑ ↓ 순환, Home · End 양끝. Tab 은 팝오버 틀이 맡는다(공유 구역으로 가거나 경계에서 닫는다)
  const onKey = useCallback((e) => {
    const list = items.current.filter(Boolean)
    const at = list.indexOf(e.currentTarget)
    if (at < 0 || !list.length) return
    const move = (j) => { e.preventDefault(); list[((j % list.length) + list.length) % list.length].focus() }
    if (e.key === 'ArrowDown') move(at + 1)
    else if (e.key === 'ArrowUp') move(at - 1)
    else if (e.key === 'Home') move(0)
    else if (e.key === 'End') move(list.length - 1)
  }, [])

  const shortcut = settingsShortcut()
  const first = [
    ...tabs.map((t) => ({ id: t.id, label: t.label, icon: t.icon, title: t.desc, on: tab === t.id, run: () => pick(() => onGoAux(t.id)),
      tail: t.id === 'runs' ? <RunsMark dot={liveDot} count={waitingCount} /> : null })),
    { id: 'settings', label: 'Settings', icon: IconGear, run: () => pick(onOpenSettings), keys: shortcut.aria,
      tail: <kbd aria-hidden="true" className="ml-auto shrink-0 font-sans text-xs text-mut">{shortcut.text}</kbd> },
  ]
  const second = [
    ...(updateMark ? [{ id: 'update', label: 'Update', icon: IconArrowDownCircle, title: 'Download and install the new version of Nabla',
      run: () => pick(onOpenUpdateDialog), tail: <UpdateTag /> }] : []),
    action.kind === 'sign-out'
      ? { id: 'sign-out', label: 'Sign out', icon: IconSignOut, run: signOut, busy,
          title: action.browser ? undefined : 'Sign out of your Nabla Account. Nabla stays open on this computer' }
      : { id: 'sign-in', label: waiting ? 'Cancel sign-in' : 'Sign in', icon: IconSignIn, run: signIn, busy: action.kind === 'checking',
          title: action.kind === 'checking' ? 'Checking your Nabla Account'
            : waiting ? 'Stop waiting for the browser sign-in' : 'Sign in to your Nabla Account in your browser' },
  ]
  const tabStop = [...first, ...second].some((item) => item.id === stop) ? stop : first[0].id
  // 열 때의 포커스는 첫 줄이다(autoFocus - 몸통은 열 때마다 새로 선다). 팝오버 틀은 자식이 쥔 포커스를 그대로 두므로 머리의 눈 단추(가린 메일)가 먼저 받지 않는다
  const row = (item, i) => (
    <button key={item.id} type="button" role="menuitem" tabIndex={item.id === tabStop ? 0 : -1} autoFocus={i === 0}
      ref={(el) => { items.current[i] = el }} onKeyDown={onKey} onFocus={() => setStop(item.id)} onClick={item.run}
      disabled={!!item.busy} aria-busy={item.busy || undefined} aria-keyshortcuts={item.keys} title={item.title}
      data-on={item.on ? '' : undefined} data-testid={`account-${item.id}`} className={`${ROW} ${item.on ? ROW_ON : ROW_IDLE}`}>
      <item.icon size={16} className="shrink-0 text-mut" />
      {item.label}
      {item.tail}
    </button>
  )
  const roleText = profile.roleLabel && profile.roleLabel !== profile.name ? profile.roleLabel : ''
  const tipName = outerLabel(profile.name, profile.roleLabel || (profile.member ? 'Signed in' : 'Owner'))

  return (
    <>
      <RailItem label="Account" testId="account-trigger" tipLabel={tipName} tipStatus={accountLine(profile)}
        status={[menuStatus(openEntry, updateMark), presenceText].filter(Boolean).join(' · ')}
        expanded={open} controls={POPOVER_ID} buttonRef={setBtn} onClick={toggle} occludes={occludesWebView} avatar>
        <Avatar className="account-avatar" profile={profile} size={24} />
      </RailItem>
      <RailPopover open={open} anchor={btn} label="Account" id={POPOVER_ID} testId="account-menu" onClose={close}>
        <div className="w-64 max-w-full p-1.5">
          {/* 머리 - 이름(최대 80자)은 자르지 않고 감는다. 둘째 줄은 등급(아는 때만)과 역할, 셋째 줄은 가린 메일이다(D703 - 눈 단추로 드러낸다, 긴 메일은 말줄임).
              이름이 곧 역할 이름이면(이름을 모르는 한 사람 모드의 `Owner`) 역할을 되풀이하지 않는다 */}
          <div id={HEADER_ID} className="flex items-center gap-2.5 px-2 pt-1.5 pb-1" data-testid="account-header">
            <Avatar className="account-avatar" profile={profile} size={28} />
            <div className="min-w-0 flex-1">
              <div dir="auto" className="text-sm font-medium leading-5 text-ink break-words" data-testid="account-name"><PrivateInline text={profile.name} /></div>
              {(plan || roleText) && (
                <div className="text-xs text-mut">
                  {plan && <span data-testid="account-plan">{plan}</span>}
                  {plan && roleText ? ' · ' : null}
                  {roleText && <span data-testid="account-role">{roleText}</span>}
                </div>
              )}
              {profile.email && <PrivateText value={profile.email} testId="account-email" className="text-xs text-mut" wrap />}
            </div>
          </div>
          {SEPARATOR}
          <div role="menu" aria-label="Account menu" aria-describedby={HEADER_ID} data-testid="account-actions">
            {first.map((item, i) => row(item, i))}
            {SEPARATOR}
            {second.map((item, i) => row(item, first.length + i))}
          </div>
          {waiting && <p role="status" className="px-2.5 py-1 text-xs text-mut" data-testid="account-sign-in-waiting">Finish signing in in your browser.</p>}
          {error && <p role="alert" className="px-2.5 py-1 text-xs text-err"><PrivateInline text={error} /></p>}
          {sharingSection && (
            <>
              {SEPARATOR}
              <div className="px-2 pt-1 pb-1.5" data-testid="account-sharing">{sharingSection}</div>
            </>
          )}
        </div>
      </RailPopover>
    </>
  )
}
