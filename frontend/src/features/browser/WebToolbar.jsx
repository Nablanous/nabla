import { useEffect, useRef, useState } from 'react'
import IconButton from '../../components/IconButton.jsx'
import { IconArrowLeft, IconChevronRight, IconMore, IconRefresh, IconStop } from '../../components/icons.jsx'
import { useEscape } from '../../lib/useEscape.js'
import { browserCall, createWebTab, onAddressFocus, showNabla, splitWebTab } from './browserBridge.js'
import { webTabTitle } from './paneLayout.js'

// 도구 줄의 More 메뉴 — 이 칸을 그 pane 오른쪽 · 아래의 새 pane 으로 떼는 Split right · Split down(D196)과 Open in system browser.
// 시스템 브라우저로 여는 길은 Open in system browser 하나다(D193) — 링크 · 팝업 · 새 창은 모두 앱 안의 웹 칸 · 자식 창으로 열린다.
// 메뉴는 HTML 이라 웹 뷰가 덮으므로 여는 동안 뷰를 숨긴다(useEscape 의 덮임 셈). 판 · 줄 · 나눔은 공용 메뉴 부품(`.menu` · `.menu-item` · `.menu-sep`, D662 3 · D710)이다.
function WebTabMenu({ canOpenOutside, onOpenOutside, canSplit, onSplit }) {
  const [open, setOpen] = useState(false)
  const wrap = useRef(null)
  const button = useRef(null)
  const menu = useRef(null)
  const close = (refocus = true) => {
    setOpen(false)
    if (refocus) button.current?.focus()
  }
  useEscape(() => close(), { enabled: open })
  const items = () => Array.from(menu.current?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [])
  useEffect(() => {
    if (!open) return undefined
    items()[0]?.focus()
    const onDown = (event) => { if (!wrap.current?.contains(event.target)) setOpen(false) }
    document.addEventListener('mousedown', onDown, true)
    return () => document.removeEventListener('mousedown', onDown, true)
  }, [open])
  // 메뉴 안의 위아래 키 — 누를 수 있는 항목 사이를 돈다
  const onKeyDown = (event) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    const list = items()
    if (!list.length) return
    const at = list.indexOf(document.activeElement)
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? list.length - 1
      : event.key === 'ArrowDown' ? (at + 1) % list.length : (at - 1 + list.length) % list.length
    list[next].focus()
  }
  const pick = (fn) => () => { close(false); fn() }
  return (
    <div ref={wrap} className="relative shrink-0" onBlur={(event) => { if (open && !wrap.current?.contains(event.relatedTarget)) setOpen(false) }}>
      <IconButton ref={button} label="More" icon={IconMore} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)} />
      {open && (
        <div ref={menu} role="menu" aria-label="Web tab" onKeyDown={onKeyDown}
          className="menu absolute right-0 top-full mt-1 z-popover min-w-52">
          <button type="button" role="menuitem" disabled={!canSplit} className="menu-item" onClick={pick(() => onSplit('right'))}>Split right</button>
          <button type="button" role="menuitem" disabled={!canSplit} className="menu-item" onClick={pick(() => onSplit('bottom'))}>Split down</button>
          <div role="separator" className="menu-sep" />
          <button type="button" role="menuitem" disabled={!canOpenOutside} className="menu-item" onClick={pick(onOpenOutside)}>Open in system browser</button>
        </div>
      )}
    </div>
  )
}

export function browserError(error) {
  return error === 'scheme' ? 'Only web addresses open here'
    : error === 'profile' ? 'Could not open the browser profile'
      : error === 'bridge' ? 'Could not reach the desktop browser. Restart Nabla and try again'
        : error === 'engine' ? 'Could not reach the browser on this computer. Try again in a moment'
          : error === 'tab' ? 'This web tab is no longer open' : 'Enter a web address'
}

// 엔진을 띄우지 못한 까닭(D554) — 코드는 서버의 `EngineUnavailable`
const engineNotice = (code) => (code === 'missing' ? 'Install Chrome or Edge on this computer to open pages here'
  : code === 'profile' ? 'Could not open the browser profile' : 'Could not start the browser on this computer')

// 막힌 마이크 · 카메라의 한 줄 — 셸이 장치(camera · microphone)를 싣는다
function mediaNotice(devices) {
  const what = Array.isArray(devices) && devices.length ? devices.join(' and ') : 'camera and microphone'
  return `${what.charAt(0).toUpperCase()}${what.slice(1)} access was blocked`
}

export default function WebToolbar({ webTab, paneId, canSplit = false }) {
  const [text, setText] = useState(webTab.url || '')
  const [editing, setEditing] = useState(false)
  const [error, setError] = useState('')
  const input = useRef(null)
  // 사람이 친 글이 아직 보내지지 않았다 — 그동안 페이지의 주소가 바뀌어도(SPA 이동 · 리다이렉트) 친 글을 덮지 않는다
  const dirty = useRef(false)
  const focus = () => { setEditing(true); input.current?.focus(); input.current?.select() }
  useEffect(() => { if (!dirty.current) { setText(webTab.url || ''); setError('') } }, [webTab.url])
  useEffect(() => { if (webTab.state === 'empty') focus() }, []) // eslint-disable-line
  // 페이지의 Ctrl+L · Ctrl+T — 이 칸에 온 요청만 받는다(pane 이 여럿이면 도구 줄도 여럿이다)
  useEffect(() => onAddressFocus(webTab.id, focus), [webTab.id]) // eslint-disable-line
  const act = async (method, ...args) => {
    const result = await browserCall(method, webTab.id, ...args)
    if (result?.error === 'app') { showNabla(); return }         // 앱 자기 주소는 이미 열려 있는 이 창이다
    // 프로필 실패는 칸의 알림 줄이 단추와 함께 말한다
    if (result?.error && result.error !== 'profile') setError(browserError(result.error))
  }
  // 프로필 실패 뒤의 Try again — 칸이 쥔 주소를 주소 칸에 친 것처럼 다시 연다. 셸은 그것을 사람이 연 주소로 쳐 내려받기도 받는다.
  // reload 로 보내면 셸은 페이지 없는 칸의 싣기를 사람이 연 주소로 치지 않아(되살린 칸과 같다) 친 내려받기 주소가 취소된다
  const retry = () => act('navigate', webTab.url)
  const submit = async (event) => {
    event.preventDefault()
    dirty.current = false
    const result = await browserCall('navigate', webTab.id, text)
    if (result?.error === 'app') { showNabla(); return }
    // 프로필 실패는 주소가 칸에 남고 알림 줄이 말한다. 그 밖의 거절이면 친 글을 남겨 고칠 수 있게 한다
    const refused = result?.error && result.error !== 'profile'
    if (refused) dirty.current = true
    setError(refused ? browserError(result.error) : '')
    if (!refused) { setEditing(false); input.current?.blur() }
  }
  // 셸이 준 주소는 그대로 두고 호스트와 나머지의 색만 가른다.
  let hostStart = -1
  let hostname = ''
  try {
    hostname = new URL(webTab.url).hostname
    const authority = webTab.url.slice(webTab.url.indexOf('//') + 2).split(/[/?#]/)[0]
    hostStart = webTab.url.indexOf('//') + 2 + authority.lastIndexOf('@') + 1
  } catch { /* 빈 주소 */ }
  const notice = webTab.notice
  const noticeText = notice?.kind === 'popup' ? 'A popup was blocked'
    : notice?.kind === 'outside' ? 'This link opens only in your system browser'
      : notice?.kind === 'external' ? 'Opening another app is blocked'
        : notice?.kind === 'blocked' ? 'Only web addresses open here'
          : notice?.kind === 'media' ? mediaNotice(notice.devices)
            : notice?.kind === 'download' ? 'A download was cancelled because this page did not have focus'
              : notice?.kind === 'profile' ? 'Could not open the browser profile'
                : notice?.kind === 'engine' ? engineNotice(notice.code)
                  : notice?.kind === 'engine-download' ? 'Downloads open in your system browser'
                    : notice?.kind === 'engine-upload' ? 'File uploads open in your system browser' : ''
  const offersOutside = ['profile', 'engine', 'engine-download', 'engine-upload'].includes(notice?.kind) && /^https?:\/\//i.test(webTab.url || '')
  return (
    <div className="shrink-0 bg-bg" data-testid="web-toolbar">
      <form onSubmit={submit} className="flex items-center gap-2 px-3 py-2">
        <IconButton label="Back" icon={IconArrowLeft} disabled={!webTab.canGoBack} onClick={() => act('back')} />
        <IconButton label="Forward" icon={IconChevronRight} disabled={!webTab.canGoForward} onClick={() => act('forward')} />
        <IconButton label={webTab.loading ? 'Stop loading' : 'Reload'} icon={webTab.loading ? IconStop : IconRefresh}
          disabled={['empty', 'outside', 'blocked'].includes(webTab.state)} onClick={() => act(webTab.loading ? 'stop' : 'reload')} />
        {webTab.secure === false && <span className="text-xs text-warn shrink-0">Not secure</span>}
        <div className="relative flex-1 min-w-0">
          <input ref={input} aria-label="Web address" value={text} autoComplete="off" spellCheck={false}
            placeholder="Enter a web address" className={`w-full bg-field border border-line2 rounded-md px-3 py-1.5 text-sm outline-none focus:border-acc ${!editing && text === webTab.url && text && hostStart >= 0 ? 'text-transparent' : 'text-ink'}`}
            onFocus={(event) => { setEditing(true); event.target.select() }} onBlur={() => setEditing(false)}
            onChange={(event) => { dirty.current = true; setText(event.target.value); setError('') }}
            onKeyDown={(event) => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); dirty.current = false; setText(webTab.url || ''); setError(''); setEditing(false); event.currentTarget.blur() } }} />
          {!editing && text === webTab.url && hostStart >= 0 && <div aria-hidden="true" className="pointer-events-none absolute inset-0 px-3 py-1.5 text-sm text-mut truncate border border-transparent">
            {text.slice(0, hostStart)}<span className="text-ink">{hostname}</span>{text.slice(hostStart + hostname.length)}
          </div>}
        </div>
        <WebTabMenu canOpenOutside={/^https?:\/\//i.test(webTab.url || '')} onOpenOutside={() => act('openOutside')}
          canSplit={canSplit} onSplit={(side) => splitWebTab(paneId, webTab.id, side)} />
      </form>
      {error && <div role="alert" className="px-4 pb-2 text-sm text-err">{error}</div>}
      {webTab.state === 'blocked' && <div role="status" className="px-4 pb-2 text-sm text-err">Only web addresses open here</div>}
      {webTab.state === 'outside' && !notice && <div role="status" className="px-4 pb-2 text-sm text-mut">
        {webTabTitle({ ...webTab, title: '' })} opens only in your system browser — use More › Open in system browser
      </div>}
      {['failed', 'crashed'].includes(webTab.state) && <div role="status" className="px-4 pb-2 text-sm text-err flex items-center gap-3">
        {webTab.state === 'crashed' ? 'This page stopped' : "This site can't be reached"}
        <button className="btn-secondary btn-sm" onClick={() => act('reload')}>Reload</button>
      </div>}
      {noticeText && <div role="status" className="px-4 pb-2 text-sm text-mut flex items-center gap-3">{noticeText}
        {notice.kind === 'popup' && <button className="btn-secondary btn-sm"
          onClick={() => createWebTab({ text: notice.url }, { paneId, afterTabId: webTab.id })}>Open</button>}
        {notice.kind === 'outside' && <button className="btn-secondary btn-sm"
          onClick={() => createWebTab({ text: notice.url }, { paneId, afterTabId: webTab.id })}>Open link</button>}
        {notice.kind === 'profile' && <button className="btn-secondary btn-sm" onClick={retry}>Try again</button>}
        {offersOutside && <button className="btn-secondary btn-sm" onClick={() => act('openOutside')}>Open in system browser</button>}
      </div>}
    </div>
  )
}
