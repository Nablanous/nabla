// 첫 실행의 둘째 물음 - 다른 컴퓨터도 쓰는가. 쓴다면 로그인 하나로 이어 두 갈래(이 컴퓨터를 저쪽에서 · 저쪽을 여기서)를 그 자리에서 끝낸다.
import { useEffect, useRef, useState } from 'react'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import PrivateText from '../../components/PrivateText.jsx'
import { connectError } from '../../components/settings/connectErrors.js'
import { PairingCode, useConnecting, usePairingCode } from '../../components/settings/ConnectPairing.jsx'
import { useLasting } from '../../components/settings/connectTime.js'
import { Button, ErrorState, Notice } from '../../components/ui/index.js'

const POLL_MS = 2_000
const WAIT_MS = 15_000

/** 한 줄 - 글과 오른쪽의 동작 */
export function StepRow({ title, note = null, children = null, testId }) {
  return (
    <div className="first-run-row" data-testid={testId}>
      <div className="settings-row-text">
        <span className="settings-row-title">{title}</span>
        {note && <span className="settings-row-desc">{note}</span>}
      </div>
      <div className="flex shrink-0 items-center gap-2">{children}</div>
    </div>
  )
}

function ShareCode({ link, onPaired, onClose }) {
  const seqRef = useRef(0)
  const [offer, renew] = usePairingCode({ api: link.api, on: link.host.on, pollMs: POLL_MS, seqRef })
  const unreachable = useLasting(offer?.status === 'waiting' && !offer.reachable, WAIT_MS)
  const paired = offer?.status === 'paired' ? offer.device : null
  useEffect(() => { if (paired) onPaired(paired) }, [paired])  // eslint-disable-line react-hooks/exhaustive-deps
  if (link.host.error) return <ErrorState {...link.host.error} onRetry={link.host.turnOn} />
  if (!link.host.on || !offer) return <ActivityIndicator label="Creating a code" live className="text-sm text-dim" />
  if (offer.status === 'waiting' && !unreachable) {
    return (
      <div className="space-y-3">
        <PairingCode offer={offer} qr={false} hint="On the other computer, open Nabla and enter this code." />
        <Button variant="ghost" size="sm" className="-ml-2" onClick={onClose}>Cancel</Button>
      </div>
    )
  }
  if (paired) return null
  if (unreachable || offer.status === 'failed') {
    return <ErrorState {...connectError(unreachable ? "Couldn't connect this computer" : "Couldn't create a code", offer.error)} onRetry={renew} testId="first-run-code-failed" />
  }
  return (
    <Notice surface="plain" title={offer.status === 'locked' ? 'Too many wrong codes were entered.' : 'This code is no longer active.'}
      action={{ label: 'New code', onClick: renew, testId: 'first-run-new-code' }} />
  )
}

function EnterCode({ link, onConnected, onClose }) {
  const { busy, failure, connect, reset } = useConnecting({ api: link.api, account: link.account, now: link.now, pairInChat: link.pairInChat, onConnected })
  const [text, setText] = useState('')
  const inputRef = useRef(null)
  useEffect(() => {
    if (busy) return
    inputRef.current.focus()
    inputRef.current.select()
  }, [busy])
  const entered = text.trim()
  return (
    <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); if (entered) connect(entered) }}>
      <label htmlFor="first-run-code" className="block text-sm text-mut">Enter the code from the other computer.</label>
      <div className="flex items-center gap-2">
        <input id="first-run-code" ref={inputRef} value={text} disabled={busy} placeholder="XXXX-XXXX" autoComplete="off" autoCapitalize="characters" spellCheck={false}
          maxLength={8192} aria-invalid={failure ? true : undefined} aria-describedby="first-run-code-help" className="input input-lg w-48 font-mono"
          data-testid="first-run-code" onChange={(event) => { setText(event.target.value); reset() }} />
        <Button type="submit" busy={busy} disabled={!entered} data-testid="first-run-code-connect">Connect</Button>
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
      <div id="first-run-code-help">
        {failure ? <ErrorState {...failure} /> : <p className="text-xs text-dim">In Nabla there: Settings › Computers › Add a device</p>}
      </div>
    </form>
  )
}

/** `link` 는 `useDeviceLink` 의 것. `onAnswered(answered)` 는 이 물음이 끝났는가(다음 칸이 선다)이고 `onComputer({environmentId, label})` 은 여기서 쓸 다른 컴퓨터가 이어졌다 */
export default function DevicesStep({ link, onAnswered, onComputer }) {
  const [answer, setAnswer] = useState(null)      // null | 'yes' | 'no'
  const [view, setView] = useState(null)          // null | 'share' | 'enter'
  const [linked, setLinked] = useState([])        // 이번에 이은 것 - [{ key, text }]
  const bodyRef = useRef(null)
  const { account, host } = link
  const using = answer === 'yes' || account.signedIn
  const answered = answer === 'no' || (using && account.signedIn)
  useEffect(() => { onAnswered(answered) }, [answered, onAnswered])
  // 누른 단추가 다음 내용과 바뀌며 사라져도 초점은 이 칸에 남는다. 누름은 ref 가 아니라 상태로 센다 - ref 면 앞선 그리기의 늦은 effect 가 단추가 바뀌기도 전에 그 표지를 써 버린다
  const [moves, setMoves] = useState(0)
  const go = (change) => { setMoves((count) => count + 1); change() }
  useEffect(() => {
    if (moves && !bodyRef.current.contains(document.activeElement)) bodyRef.current.focus({ preventScroll: true })
  }, [moves])
  const add = (key, text) => setLinked((rows) => [...rows.filter((row) => row.key !== key), { key, text }])

  const share = () => go(() => { setView('share'); if (!host.on) host.turnOn() })
  const finish = (key, text) => go(() => { add(key, text); setView(null); link.changed() })
  let body
  if (link.phase === 'reading') {
    body = <ActivityIndicator label="Checking your account" className="text-sm text-dim" />
  } else if (answer === 'no') {
    body = (
      <StepRow title="Only this computer" testId="first-run-devices-none">
        <Button variant="ghost" size="sm" onClick={() => go(() => setAnswer(null))}>Change</Button>
      </StepRow>
    )
  } else if (!using) {
    body = (
      <StepRow title="Do you use another computer?" testId="first-run-devices-ask">
        <Button size="sm" onClick={() => go(() => setAnswer('yes'))} data-testid="first-run-devices-yes">Yes</Button>
        <Button size="sm" onClick={() => go(() => setAnswer('no'))} data-testid="first-run-devices-no">No</Button>
      </StepRow>
    )
  } else if (!account.signedIn) {
    body = account.waiting ? (
      <StepRow title="Finish signing in in your browser." testId="first-run-devices-waiting">
        <Button size="sm" onClick={account.reopen}>Open page</Button>
        <Button variant="ghost" size="sm" onClick={() => go(() => { account.cancel(); setAnswer(null) })}>Cancel</Button>
      </StepRow>
    ) : (
      <>
        <StepRow title="Sign in with the same account on both." testId="first-run-devices-signin">
          <Button size="sm" busy={account.busy} disabled={link.phase === 'failed'} onClick={() => go(account.signIn)} data-testid="first-run-signin">Sign in</Button>
          <Button variant="ghost" size="sm" onClick={() => go(() => { account.cancel(); setAnswer(null) })}>Cancel</Button>
        </StepRow>
        {link.phase === 'failed' ? <ErrorState title="Couldn't reach Nabla Connect" onRetry={link.retry} /> : account.error && <ErrorState {...account.error} />}
      </>
    )
  } else {
    body = (
      <>
        {view !== 'share' && (
          <StepRow title="Use this computer from another one" testId="first-run-share">
            <Button size="sm" disabled={view === 'enter'} onClick={share} data-testid="first-run-share-go">Get a code</Button>
          </StepRow>
        )}
        {view === 'share' && <ShareCode link={link} onClose={() => go(() => setView(null))}
          onPaired={(device) => finish(`in:${device.client_jkt}`, `${device.label} can now use this computer.`)} />}
        {view !== 'enter' && (
          <StepRow title="Use another computer from here" testId="first-run-enter">
            <Button size="sm" disabled={view === 'share'} onClick={() => go(() => setView('enter'))} data-testid="first-run-enter-go">Enter a code</Button>
          </StepRow>
        )}
        {view === 'enter' && <EnterCode link={link} onClose={() => go(() => setView(null))}
          onConnected={(environmentId, { label }) => { finish(`out:${environmentId}`, `Connected to ${label}.`); onComputer({ environmentId, label }) }} />}
        {linked.map((row) => <Notice key={row.key} tone="ok" surface="plain" title={<span dir="auto">{row.text}</span>} testId="first-run-linked" />)}
        {link.email && <p className="text-xs text-dim">Signed in as <PrivateText value={link.email} /></p>}
      </>
    )
  }
  return <div ref={bodyRef} tabIndex={-1} className="space-y-3 outline-none!" data-testid="first-run-devices">{body}</div>
}
