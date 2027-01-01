// 어느 컴퓨터에서 돌릴지 고르는 단추(`[컴퓨터] 이름`)와 그 목록이다. 줄마다 핀(늘 이 컴퓨터로 시작한다)이 있고, 같은 계정의 다른 컴퓨터는 눌러서 바로 잇는다.
// 기본은 Connect 의 컴퓨터 목록이고, `options` 를 주면 그 목록에서 고른다(루틴의 실행 자리). 컴퓨터 목록에 `value` 를 주면 그 화면만의 고름이다(Providers) - 다른 화면과 함께 쓰는
// 고름과 핀을 건드리지 않고, 이 앱이 직접 물을 수 있는 컴퓨터만 선다. 생김새는 앱의 메뉴와 같다(D769) - 단추는 쉴 때 면이 없고, 줄은 `.menu-item` 이다.
import { useEffect, useRef, useState } from 'react'
import StateWord from '../StateWord.jsx'
import { IconCheck, IconPin, IconPlus, IconServer } from '../icons.jsx'
import { openEnvironmentInChat } from '../../features/engine-chat/engineStatus.js'
import {
  connectSiblingHost,
  openConnectSettings,
  setPinnedHostId,
  setSelectedHostId,
  useConnectHosts,
} from '../../lib/connectHosts.js'
import { onThisAccount } from '../../lib/ownComputer.js'
import { useEscape } from '../../lib/useEscape.js'

export default function HostSelector({
  heading = 'Run on',
  options = null,
  value = null,
  onChange = null,
  pinnedValue = null,
  onPin = null,
  openInChatOnRemoteSelect = false,
  connectOnSelect = true,
  hideIfSingle = false,
  compact = false,
  disabled = false,
  align = 'start',
  className = '',
  testId = 'host-selector',
}) {
  const customMode = Array.isArray(options)
  const own = !customMode && value !== null
  const connect = useConnectHosts(!customMode)
  const [open, setOpen] = useState(false)
  const [notice, setNotice] = useState('')
  const [checkingId, setCheckingId] = useState(null)
  const selectSeqRef = useRef(0)
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const close = () => {
    selectSeqRef.current += 1
    setCheckingId(null)
    setOpen(false)
    setNotice('')
  }
  useEffect(() => () => { selectSeqRef.current += 1 }, [])

  // 창 안에 선 고르기의 Esc 는 목록만 닫고 창은 둔다. 초점은 단추로 돌아온다
  useEscape(() => { close(); triggerRef.current?.focus() }, { enabled: open, overlay: false })
  useEffect(() => {
    if (!open) return undefined
    const onDown = (event) => {
      if (rootRef.current && !rootRef.current.contains(event.target)) close()
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  const items = customMode
    ? options.map((opt) => ({
        id: opt.value,
        label: opt.label,
        subtitle: opt.subtitle || '',
        online: opt.online !== false,
        connected: true,
        isSelf: false,
        raw: opt,
      }))
    : connect.hosts.filter((h) => !own || h.isSelf || h.id === value || onThisAccount(h)).map((h) => ({
        id: h.id,
        label: h.label,
        subtitle: h.isSelf ? '' : (h.connected ? 'Connected' : h.online ? 'Online' : 'Offline'),
        online: h.online,
        connected: h.connected,
        isSelf: h.isSelf,
        raw: h,
      }))

  if (!customMode && !connect.loaded && items.length === 0) return null
  if (items.length === 0) return null
  if (hideIfSingle && items.length <= 1) return null

  const activeId = customMode || own ? value : connect.selectedId
  const activePin = customMode ? pinnedValue : connect.pinnedId
  // Chat만 여는 자리(Routines · Personal Agents)의 목록은 늘 이 컴퓨터 것이다.
  const activeItem = openInChatOnRemoteSelect
    ? items.find((item) => item.isSelf)
    : (activeId ? items.find((item) => item.id === activeId) : own ? items.find((item) => item.isSelf) : null) || items[0]
  if (!activeItem) return null

  const handleSelect = async (item) => {
    const seq = ++selectSeqRef.current
    setNotice('')
    if (customMode) {
      onChange?.(item.id, item.raw)
      setOpen(false)
      return
    }
    const host = item.raw
    const finish = (said) => {
      if (seq !== selectSeqRef.current) return
      if (typeof said === 'string' && said) {
        setNotice(said)
        return
      }
      setOpen(false)
      if (!openInChatOnRemoteSelect || host.isSelf) triggerRef.current?.focus()
    }
    const picked = async () => {
      const result = onChange?.(host.id, host)
      if (result && typeof result.then === 'function') {
        setCheckingId(host.id)
        try {
          finish(await result)
        } finally {
          setCheckingId((id) => (id === host.id ? null : id))
        }
        return
      }
      finish(result)
    }
    if (host.isSelf) {
      if (!own) setSelectedHostId(host.id)
      await picked()
      return
    }
    if (!host.connected) {
      if (!host.online) {
        setNotice(`${host.label} is offline.`)
        return
      }
      if (!connectOnSelect) {
        await picked()
        return
      }
      const res = await connectSiblingHost(host, { select: !own })
      if (seq !== selectSeqRef.current) return
      if (res.status === 'approval_required') {
        setNotice(
          res.verificationCode
            ? `Approve ${res.verificationCode} on ${host.label}`
            : `Approve the connection on ${host.label}.`,
        )
        return
      }
      if (res.status !== 'connected') {
        setNotice(res.error || `Could not connect to ${host.label}.`)
        return
      }
      await picked()
      if (openInChatOnRemoteSelect && res.environmentId) {
        openEnvironmentInChat(res.environmentId, { label: res.label || host.label })
      }
      return
    }
    if (!own) setSelectedHostId(host.id)
    await picked()
    if (openInChatOnRemoteSelect && host.environmentId) {
      openEnvironmentInChat(host.environmentId, { label: host.label })
    }
  }

  const handlePin = (event, item) => {
    event.preventDefault()
    event.stopPropagation()
    if (customMode) {
      onPin?.(item.id)
    } else {
      setPinnedHostId(item.id)
    }
  }

  return (
    <div ref={rootRef} className={`relative inline-flex items-center ${className}`} data-testid={testId}>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`${heading}: ${activeItem.label}`}
        data-testid={`${testId}-trigger`}
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        className={`btn-ghost max-w-[15rem] min-w-0${compact ? ' btn-sm' : ''}`}
      >
        <IconServer size={14} />
        <span className="min-w-0 truncate">{activeItem.label}</span>
        {!customMode && !activeItem.isSelf && !activeItem.online && <StateWord className="shrink-0">Offline</StateWord>}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label={heading}
          data-testid={`${testId}-popover`}
          className={`menu absolute top-full ${align === 'end' ? 'right-0' : 'left-0'} z-popover mt-1 min-w-[13rem] max-w-[19rem]`}
        >
          <div className="menu-label">{heading}</div>
          <div role="listbox" aria-label={heading}>
            {items.map((item) => {
              const selected = item.id === activeItem.id
              const pinned = activePin === item.id
              const connecting = !customMode && connect.connectingId === item.id
              const checking = !customMode && checkingId === item.id
              const busy = connecting || checking
              const showPin = !own && (!customMode || typeof onPin === 'function')
              return (
                <div
                  key={item.id}
                  data-testid={`${testId}-option-${item.id}`}
                  className="group relative"
                >
                  <button
                    type="button"
                    role="option"
                    aria-selected={selected}
                    disabled={busy}
                    onClick={() => { void handleSelect(item) }}
                    className={`menu-item${showPin ? ' pr-8!' : ''}`}
                  >
                    <IconServer size={14} className="text-dim" />
                    <span className="min-w-0 flex-1 truncate text-left">
                      {item.label}
                      {item.subtitle && <span className="ml-1.5 text-xs text-dim">{connecting ? 'Connecting…' : checking ? 'Checking…' : item.subtitle}</span>}
                    </span>
                    {selected && <IconCheck size={14} />}
                  </button>
                  {showPin && (
                    <button
                      type="button"
                      aria-label={pinned ? `Unpin ${item.label}` : `Pin ${item.label} as default`}
                      aria-pressed={pinned}
                      title={pinned ? 'Default host (click to unpin)' : 'Pin as default host'}
                      data-testid={`${testId}-pin-${item.id}`}
                      onClick={(e) => handlePin(e, item)}
                      className={`absolute top-1/2 right-1.5 inline-flex size-5 -translate-y-1/2 items-center justify-center rounded-md transition-opacity hover:bg-(--btn-hover) ${
                        pinned ? 'text-ink' : 'text-dim opacity-0 group-hover:opacity-100 focus-visible:opacity-100'
                      }`}
                    >
                      <IconPin size={12} filled={pinned} />
                    </button>
                  )}
                </div>
              )
            })}
          </div>
          {notice && (
            <p role="status" className="px-2 py-1.5 text-xs text-mut" data-testid={`${testId}-notice`}>{notice}</p>
          )}
          {!customMode && (
            <>
              <div className="menu-sep" />
              <button
                type="button"
                data-testid={`${testId}-manage`}
                onClick={() => {
                  setOpen(false)
                  openConnectSettings()
                }}
                className="menu-item"
              >
                <IconPlus size={14} className="text-dim" />
                <span className="truncate">{connect.signedIn ? 'Manage computers…' : 'Sign in to link computers…'}</span>
              </button>
            </>
          )}
        </div>
      )}
    </div>
  )
}
