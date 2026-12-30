// Settings › Computers 의 기기 페어링(D725). Add a device 는 이 컴퓨터의 일회용 코드 하나를 QR · 글자 · 링크로 보이고, Enter code 는 다른 컴퓨터의 코드나 링크로 이 기기를 잇는다.
// 코드는 창이 떠 있는 동안만 산다 - 닫으면 서버에서도 지워져, 화면 공유나 클립보드에 남은 코드로는 이을 수 없다.
// 로그인 · 호스트 스위치 · Chat 짝짓기는 ConnectSection 의 것을 함께 쓴다. 코드 · 교환 · 코드 칸은 첫 실행 창(features/first-run/DevicesStep.jsx)도 쓴다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { loadRuntime } from '../../features/chat/runtimeHost.js'
import { pollWhileVisible } from '../../lib/visiblePoll.js'
import ActivityIndicator from '../ActivityIndicator.jsx'
import Modal, { ModalActions, ModalHeader } from '../Modal.jsx'
import Skeleton from '../Skeleton.jsx'
import { IconLink, IconServer } from '../icons.jsx'
import { ErrorState, Notice } from '../ui/index.js'
import { connectError } from './connectErrors.js'
import { formatCountdown, useLasting } from './connectTime.js'

// 계정 없이 쓰는 Direct 코드 - 이 칸에 붙여 넣어도 이어진다
const DIRECT_CODE = 'nabla-pair://v1/'

const linkDeviceId = (link) => link.split('/')[4]

/** `on` 인 동안만 사는 코드 하나와 새 코드로 바꾸는 함수 */
export function usePairingCode({ api, on, pollMs, seqRef }) {
  const [round, setRound] = useState(0)
  const [offer, setOffer] = useState(null)
  useEffect(() => {
    if (!on) return undefined
    let live = true
    let id = null
    let stop = () => {}
    const seq = ++seqRef.current
    const controller = new AbortController()
    const cancel = () => { if (id && seq === seqRef.current) api.cancelPairingCode(id).catch(() => {}) }
    const end = () => {
      live = false
      controller.abort()
      stop()
      window.removeEventListener('pagehide', cancel)
      cancel()
    }
    window.addEventListener('pagehide', cancel)   // 새로 고치거나 탭을 닫아도 코드는 화면과 함께 끝난다
    setOffer(null)
    api.createPairingCode({ signal: controller.signal }).then((created) => {
      id = created?.id || null
      if (!live || seq !== seqRef.current) {
        stop()
        window.removeEventListener('pagehide', cancel)
        if (id && seq === seqRef.current) api.cancelPairingCode(id).catch(() => {})
        return
      }
      setOffer(created)
      stop = pollWhileVisible(async () => {
        const next = await api.getPairingCode(id).catch((err) => (err?.status === 404 ? { status: 'gone' } : {}))
        if (!live || seq !== seqRef.current) return
        setOffer((cur) => ({ ...cur, ...next }))
        if (next.status && next.status !== 'waiting') stop()
      }, pollMs)
    }, (error) => { if (live && seq === seqRef.current) setOffer({ status: 'failed', error }) })
    return end
  }, [api, on, pollMs, round, seqRef])
  return [offer, useCallback(() => setRound((n) => n + 1), [])]
}

// 틀렸거나 지났거나 이미 쓰인 코드라는 서버의 답
const BAD_CODE = ['invalid_pairing_code', 'pairing_code_not_found', 'pairing_code_rejected']

/** 잇지 못한 까닭(`connectError`) */
function connectFailure(err, text) {
  const code = err.body?.error?.code
  const kind = text.startsWith('nabla-pair:') ? 'link' : 'code'
  let title = "Couldn't connect"
  if (BAD_CODE.includes(code)) title = `This ${kind} doesn't work`
  if (code === 'cannot_connect_self') title = `Use this ${kind} on the other device`
  if (code === 'host_offline') title = 'The other computer is offline'
  return connectError(title, err)
}

/** 코드나 링크로 이 기기를 잇는다. 받아들여진 Relay 코드는 다시 낼 수 없어, 그 뒤의 `connect` 는 Chat 짝짓기만 되풀이한다 */
export function useConnecting({ api, account, now, pairInChat, onConnected }) {
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState(null)
  const [deviceId, setDeviceId] = useState('')
  const attemptRef = useRef(null)
  const abortCurrent = () => {
    attemptRef.current?.cancelSignIn?.()
    attemptRef.current?.controller?.abort()
    attemptRef.current = null
  }
  useEffect(() => () => abortCurrent(), [])
  const connect = async (text) => {
    if (busy) return
    abortCurrent()
    const controller = new AbortController()
    const attempt = { controller, cancelSignIn: null }
    attemptRef.current = attempt
    const live = () => attemptRef.current === attempt && !controller.signal.aborted
    setBusy(true)
    setFailure(null)
    try {
      const direct = text.startsWith(DIRECT_CODE)
      if (!direct && !account.signedIn) {
        const handle = account.beginSignIn ? account.beginSignIn() : { promise: account.signIn(), cancel: null }
        attempt.cancelSignIn = handle.cancel
        const ok = await handle.promise
        attempt.cancelSignIn = null
        if (!ok) return
      }
      if (!live()) return
      // 요청을 보내는 때를 남겨 그 사이 취소 · 로그아웃 · 끊기 · 지우기가 끼어들면 늦은 답이 다른 컴퓨터를 열지 않게 하고, 창이 닫히면 서버 요청도 끊는다
      const since = now()
      const { signal } = controller
      const result = await (
        deviceId && !direct
          ? api.connectDevice(deviceId, { signal, manual: true })
          : direct
            ? api.redeemDirectPairing(text, { signal })
            : api.redeemPairingCode(text, { signal })
      )
      if (!live()) return
      if (!direct && result?.device_id) setDeviceId(result.device_id)
      const outcome = await pairInChat(result, { via: direct ? 'code' : 'connect', since, live })
      if (!live() || outcome.ignored) return
      onConnected(outcome.environmentId, { label: outcome.label })
    } catch (err) {
      if (live()) setFailure(connectFailure(err, text))
    } finally {
      if (live()) setBusy(false)
    }
  }
  const reset = () => { abortCurrent(); setBusy(false); setFailure(null); setDeviceId('') }
  return { busy, failure, connect, reset }
}

/** 세 창의 껍데기. 누른 단추가 화면과 함께 사라져도 키보드 초점은 창 안에 남는다 */
function PairingDialog({ title, testId, onClose, children }) {
  const bodyRef = useRef(null)
  useEffect(() => {
    if (document.activeElement === document.body) bodyRef.current.closest('[role="dialog"]').focus({ preventScroll: true })
  })
  return (
    <Modal label={title} size="sm" padded portal closeOnBackdrop={false} onClose={onClose} boxTestId={testId}>
      <ModalHeader title={title} onClose={onClose} />
      <div ref={bodyRef} className="space-y-3">{children}</div>
    </Modal>
  )
}

// QR 은 Chat 런타임이 그린다 - 런타임을 읽지 못하면 코드와 링크만 선다
function PairingQr({ link }) {
  const [runtime, setRuntime] = useState(null)
  useEffect(() => {
    let live = true
    loadRuntime().then((loaded) => { if (live) setRuntime(loaded) }, () => {})
    return () => { live = false }
  }, [])
  const Qr = runtime?.QRCodeSvg
  return Qr ? <Qr value={link} size={160} marginSize={4} title="Pairing QR code" className="rounded-lg border border-line" /> : null
}

/** 로그인이 기다리거나 실패했으면 그 한 줄이, 아니면 `children` 이 선다 */
function SignInStatus({ account, children }) {
  if (account.waiting) {
    return (
      <div className="flex items-center justify-between gap-3">
        <span role="status" className="text-sm text-mut">Finish signing in in your browser.</span>
        <button type="button" className="btn-secondary btn-sm shrink-0" onClick={account.reopen}>Open page</button>
      </div>
    )
  }
  return account.error ? <ErrorState {...account.error} /> : children
}

function SignInStep({ account, onClose }) {
  const cancelSignInRef = useRef(null)
  useEffect(() => () => {
    cancelSignInRef.current?.()
    cancelSignInRef.current = null
  }, [])
  const start = async () => {
    const handle = account.beginSignIn ? account.beginSignIn() : { promise: account.signIn(), cancel: null }
    cancelSignInRef.current = handle.cancel
    const ok = await handle.promise
    cancelSignInRef.current = null
    return ok
  }
  const cancel = () => {
    cancelSignInRef.current?.()
    cancelSignInRef.current = null
    onClose()
  }
  return (
    <>
      <SignInStatus account={account}>
        <p className="text-sm text-mut">Sign in with the same Nabla Account on both devices.</p>
      </SignInStatus>
      <ModalActions>
        <button type="button" className="btn-secondary" onClick={cancel}>Cancel</button>
        <button type="button" className="btn-primary btn-lg" disabled={account.busy} onClick={start} data-testid="pairing-sign-in">Sign in</button>
      </ModalActions>
    </>
  )
}

/** `qr` - 받는 쪽이 컴퓨터뿐이면 그림을 뺀다(찍을 카메라가 없다) */
export function PairingCode({ offer, hint = 'On the other device: Settings › Computers › Enter code', qr = true }) {
  const [now, setNow] = useState(() => Date.now())
  const [copied, setCopied] = useState(null)   // null | true | false
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1_000)
    return () => clearInterval(timer)
  }, [])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(offer.link)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }
  return (
    <>
      <p className="text-sm text-mut">{hint}</p>
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0 space-y-3">
          <output className="block font-mono text-lg font-medium tracking-wider text-ink select-all" aria-label="Pairing code" data-testid="pairing-code">{offer.code}</output>
          <button type="button" className="btn-secondary btn-sm" onClick={copy} data-testid="pairing-copy-link"><IconLink size={14} />Copy link</button>
          {copied === true && <p role="status" className="text-xs text-mut">Link copied</p>}
          {copied === false && <ErrorState title="Couldn't copy the link" />}
          <p className="text-xs text-dim" data-testid="pairing-countdown">
            {offer.reachable ? <>Keep this open.<br />{formatCountdown(offer.expires_at, now)}</> : 'Connecting this computer…'}
          </p>
        </div>
        {qr && <div className="size-40 shrink-0"><PairingQr link={offer.link} /></div>}
      </div>
    </>
  )
}

/** 코드를 쓴 기기. `onRevoked` 는 Chat 엔진까지 이 기기를 끊은 뒤다 - 엔진이 답하지 않으면 서버가 되풀이하는 동안 기다린다 */
function PairedDevice({ api, device, pollMs, onChanged, onRevoking, onRevoked, onClose }) {
  const [revoking, setRevoking] = useState('')   // '' | 'sent' | 'pending'
  const [failure, setFailure] = useState(null)
  const revoke = async () => {
    if (revoking) return
    setRevoking('sent')
    setFailure(null)
    try {
      const { pending_engine_revoke: pending } = await api.revokeClient(device.client_jkt)
      if (pending) {
        onRevoking?.(device)
        setRevoking('pending')
      } else {
        onChanged?.()
        onRevoked()
      }
    } catch (err) {
      setFailure(err)
      setRevoking('')
    }
  }
  useEffect(() => {
    if (revoking !== 'pending') return undefined
    const stop = pollWhileVisible(async () => {
      const { revoking: left } = await api.listClients()
      if (left.includes(device.client_jkt)) return
      stop()
      onRevoked()
    }, pollMs)
    return stop
  }, [api, device, onRevoked, pollMs, revoking])

  const name = <span dir="auto">{device.label}</span>
  let line = <Notice tone="ok" surface="plain" title={<>{name} can now use this computer.</>} testId="pairing-done" />
  if (revoking === 'pending') {
    line = (
      <Notice surface="plain" title={<>Revoking {name}…</>}>
        It may keep access until Chat responds.
      </Notice>
    )
  }
  if (failure) line = <ErrorState {...connectError(<>Couldn't revoke {name}</>, failure)} />
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-3">
      {line}
      <ModalActions className="col-span-2">
        <button type="button" autoFocus className="btn-primary btn-lg" onClick={onClose}>Done</button>
      </ModalActions>
      {/* 이름 옆에 서지만 Tab 은 Done 다음에 닿는다 */}
      <button type="button" className="btn-danger btn-sm col-start-2 row-start-1" aria-busy={revoking ? true : undefined} aria-label={`Revoke ${device.label}`} onClick={revoke} data-testid="pairing-revoke">Revoke</button>
    </div>
  )
}

function AddDeviceDialog({ api, account, host, pollMs, waitMs, seqRef, onChanged, onRevoking, onClose }) {
  const [offer, renew] = usePairingCode({ api, on: account.signedIn && host.on, pollMs, seqRef })
  const unreachable = useLasting(offer?.status === 'waiting' && !offer.reachable, waitMs)

  let body
  if (!account.signedIn) {
    body = <SignInStep account={account} onClose={onClose} />
  } else if (!host.on) {
    body = (
      <>
        {host.error ? <ErrorState title="Couldn't allow connections" detail={host.error.detail} />
          : <p className="text-sm text-mut">Allow your other devices to connect to this computer?</p>}
        <ModalActions>
          <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          <button type="button" className="btn-primary btn-lg" aria-busy={host.busy || undefined} onClick={() => { if (!host.busy) host.turnOn() }} data-testid="pairing-allow">Allow</button>
        </ModalActions>
      </>
    )
  } else if (!offer) {
    body = <ActivityIndicator label="Creating a code" live className="text-sm text-dim" />
  } else if (offer.status === 'waiting' && !unreachable) {
    body = <PairingCode offer={offer} />
  } else if (offer.status === 'paired') {
    body = <PairedDevice api={api} device={offer.device} pollMs={pollMs} onChanged={onChanged} onRevoking={onRevoking} onRevoked={renew} onClose={onClose} />
  } else {
    const failed = unreachable || offer.status === 'failed'
    body = (
      <>
        {failed ? <ErrorState {...connectError(unreachable ? "Couldn't connect this computer" : "Couldn't create a code", offer.error)} testId="pairing-ended" /> : (
          <p role="alert" className="text-sm text-ink" data-testid="pairing-ended">
            {offer.status === 'locked' ? 'Too many wrong codes were entered.' : 'This code is no longer active.'}
          </p>
        )}
        <ModalActions>
          <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          <button type="button" className="btn-primary btn-lg" onClick={renew} data-testid="pairing-new-code">{failed ? 'Retry' : 'New code'}</button>
        </ModalActions>
      </>
    )
  }

  return <PairingDialog title="Add a device" testId="pairing-add-dialog" onClose={onClose}>{body}</PairingDialog>
}

function EnterCodeDialog({ api, account, now, pairInChat, onConnected, onClose }) {
  const { busy, failure, connect, reset } = useConnecting({ api, account, now, pairInChat, onConnected })
  const [text, setText] = useState('')
  const inputRef = useRef(null)
  // 열 때와 실패했을 때 - 틀린 코드는 골라 두어 바로 새로 칠 수 있다
  useEffect(() => {
    if (busy) return
    inputRef.current.focus()
    inputRef.current.select()
  }, [busy])

  const entered = text.trim()
  return (
    <PairingDialog title="Connect to another computer" testId="pairing-enter-dialog" onClose={onClose}>
      <form onSubmit={(event) => { event.preventDefault(); connect(entered) }} className="space-y-3">
        <div className="space-y-1.5">
          <label htmlFor="pairing-code-input" className="block text-sm font-medium text-ink">Code or link</label>
          <input id="pairing-code-input" ref={inputRef} value={text} disabled={busy} placeholder="XXXX-XXXX" autoComplete="off" autoCapitalize="characters"
            spellCheck={false} maxLength={8192} aria-invalid={failure ? true : undefined} aria-describedby="pairing-status"
            className="input input-lg w-full font-mono" data-testid="pairing-code-input"
            onChange={(e) => { setText(e.target.value); reset() }} />
          <div id="pairing-status">
            <SignInStatus account={account}>
              {busy ? <ActivityIndicator label="Connecting" live className="text-sm text-dim" /> : failure ? <ErrorState {...failure} />
                : <p className="text-xs text-dim">On the other computer, open Settings › Computers and choose Add a device.</p>}
            </SignInStatus>
          </div>
        </div>
        <ModalActions>
          <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn-primary btn-lg" disabled={busy || !entered} aria-busy={busy || undefined} data-testid="pairing-connect">
            {failure ? 'Try again' : 'Connect'}
          </button>
        </ModalActions>
      </form>
    </PairingDialog>
  )
}

/** 데스크톱 셸이 받은 페어링 링크. 다른 앱에서 누른 링크가 여는 창이라, 어느 컴퓨터인지 보인 뒤에 누른 Connect 로만 잇는다 - 치던 Enter 는 확인이 아니다 */
function LinkDialog({ api, account, link, now, pairInChat, onConnected, onClose }) {
  const { busy, failure: refused, connect } = useConnecting({ api, account, now, pairInChat, onConnected })
  const [round, setRound] = useState(0)
  const [target, setTarget] = useState(null)   // null 은 읽는 중 · {name} · {missing}
  useEffect(() => {
    if (!account.signedIn) return undefined
    let live = true
    setTarget(null)
    api.listDevices().then(({ devices }) => devices.find((d) => d.device_id === linkDeviceId(link)), () => null)
      .then((device) => { if (live) setTarget(device || { missing: true }) })
    return () => { live = false }
  }, [api, account.signedIn, link, round])

  const failure = target?.missing ? { title: "Couldn't find this computer", detail: 'Check that both computers use the same account.' } : refused
  return (
    <PairingDialog title="Connect to another computer?" testId="pairing-link-dialog" onClose={onClose}>
      {!account.signedIn ? <SignInStep account={account} onClose={onClose} /> : (
        <>
          {failure ? <ErrorState {...failure} /> : (
            <p className="flex items-center gap-2 text-sm font-medium text-ink" data-testid="pairing-link-name">
              <IconServer size={16} className="text-mut shrink-0" />
              {target ? <span className="min-w-0 truncate" dir="auto">{target.name}</span> : <Skeleton className="h-3 w-28" />}
            </p>
          )}
          <ModalActions>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
            <button type="button" className="btn-primary btn-lg" disabled={!target} aria-busy={busy || undefined} data-testid="pairing-connect"
              onKeyDown={(e) => { if (e.key === 'Enter') e.preventDefault() }}
              onClick={() => (target.missing ? setRound((n) => n + 1) : connect(link))}>
              {failure ? 'Try again' : 'Connect'}
            </button>
          </ModalActions>
        </>
      )}
    </PairingDialog>
  )
}

/**
 * `account` {signedIn, waiting, busy, error, signIn, beginSignIn, reopen} · `host` {on, busy, error, turnOn, deviceId} ·
 * `pairLink` {text} - 데스크톱 셸이 받은 링크(받을 때마다 새 객체) · `now()` - 짝짓기 시계 · `pairInChat(result, opts)` · `onConnected(environmentId, options)` - 새 기기가 Chat 까지 이어졌다 · `onChanged` - 목록을 다시 읽는다 ·
 * `onOpen` - 창이 열린다(페이지에 남은 옛 오류는 이 창의 것이 아니라 지운다)
 */
export default function ConnectPairing({ api, account, host, pairLink, now, pairInChat, pollMs, waitMs, onConnected, onChanged, onRevoking, onOpen }) {
  const [open, setOpen] = useState(null)   // null | {view: 'add'} | {view: 'enter'} | {view: 'link', link}
  const createSeqRef = useRef(0)
  const show = (next) => { onOpen(); setOpen(next) }
  // 이 컴퓨터가 띄운 링크를 여기서 눌렀으면 띄운 창을 그대로 둔다
  useEffect(() => {
    if (pairLink && linkDeviceId(pairLink.text) !== host.deviceId) show({ view: 'link', link: pairLink.text })
  }, [pairLink])  // eslint-disable-line react-hooks/exhaustive-deps

  const close = () => { setOpen(null); onChanged() }
  const connecting = {
    api,
    account,
    now,
    pairInChat,
    onClose: close,
    onConnected: (environmentId, options) => {
      close()
      onConnected(environmentId, options)
    },
  }
  return (
    <section className="space-y-2" aria-label="Pair a device" data-testid="connect-pairing">
      <h3 className="text-base font-medium text-ink">Pair a device</h3>
      <div className="settings-group">
        <div className="settings-row">
          <span className="settings-row-title">Use this computer from another device</span>
          <button type="button" className="btn-primary btn-sm shrink-0" onClick={() => show({ view: 'add' })} data-testid="pairing-add">Add a device</button>
        </div>
        <div className="settings-row">
          <span className="settings-row-title">Use another computer from here</span>
          <button type="button" className="btn-secondary btn-sm shrink-0" onClick={() => show({ view: 'enter' })} data-testid="pairing-enter">Enter code</button>
        </div>
      </div>
      {open?.view === 'add' && <AddDeviceDialog api={api} account={account} host={host} pollMs={pollMs} waitMs={waitMs} seqRef={createSeqRef} onChanged={onChanged} onRevoking={onRevoking} onClose={close} />}
      {open?.view === 'enter' && <EnterCodeDialog {...connecting} />}
      {open?.view === 'link' && <LinkDialog key={open.link} link={open.link} {...connecting} />}
    </section>
  )
}
