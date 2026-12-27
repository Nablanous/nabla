// webhook Routine 의 상세 줄(D824) - 바깥 서비스에 넣을 주소, 도는 조건, 마지막으로 온 요청. 주소는 이 컴퓨터가 꺼져 있거나 떨어져 있으면 닿지 않으므로,
// 닿지 않는 까닭과 그것을 푸는 단추 하나가 주소 아래에 선다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { openInChat } from '../../features/engine-chat/engineStatus.js'
import SignInWait from '../../features/first-run/SignInWait.jsx'
import { useDeviceLink } from '../../features/first-run/useDeviceLink.js'
import { errorText } from '../../lib/errorText.js'
import { relTime } from '../../lib/format.js'
import { requestText, requestWords, webhookRules } from '../../lib/routineWebhook.js'
import { pollWhileVisible } from '../../lib/visiblePoll.js'
import ActivityIndicator from '../ActivityIndicator.jsx'
import { useAsk } from '../AskBox.jsx'
import ErrorLine from '../ErrorLine.jsx'
import Modal, { ModalHeader } from '../Modal.jsx'
import StateWord from '../StateWord.jsx'
import { Button, ErrorState } from '../ui/index.js'

const EVERY_MS = 5_000
const NOT_READY = { connecting: 'Connecting…', unavailable: "Nabla's server can't take webhooks yet" }

function Row({ label, children }) {
  return <div className="settings-row items-start">
    <dt className="settings-row-title w-24 shrink-0">{label}</dt>
    <dd className="flex-1 min-w-0 text-sm text-ink">{children}</dd>
  </div>
}

function Request({ routineId, request, onOpenRun, onClose }) {
  const [kept, setKept] = useState(null)      // null 은 접힘, 아니면 { text } 또는 { error }
  const words = requestWords(request)
  const show = async () => {
    if (kept) { setKept(null); return }
    try { setKept({ text: requestText(await api.routineWebhookRequest(routineId, request.id)) }) }
    catch (error) { setKept({ error: errorText(error, { doing: 'open this request' }) }) }
  }
  return <li className="settings-row flex-wrap text-sm" data-testid="routine-request">
    <StateWord tone={words.tone} className="flex-1">{words.text}</StateWord>
    {request.count > 1 && <span className="text-dim text-xs tabular-nums">{request.count} requests</span>}
    <time className="text-dim text-xs tabular-nums" dateTime={request.at}>{relTime(request.at)}</time>
    {request.run_id && onOpenRun && <button type="button" className="link-btn" onClick={() => { onClose(); onOpenRun(request.run_id) }}>Open run</button>}
    {request.thread_id && <button type="button" className="link-btn" onClick={() => { onClose(); openInChat(request.thread_id) }}>Open in Chat</button>}
    {request.kept && <button type="button" className="link-btn" aria-expanded={Boolean(kept)} onClick={show}>{kept ? 'Hide' : 'Show'}</button>}
    {kept?.text && <pre className="w-full max-h-64 overflow-auto rounded-md bg-panel2 p-2 text-xs whitespace-pre-wrap break-words">{kept.text}</pre>}
    {kept?.error && <div className="w-full"><ErrorLine text={kept.error.line} raw={kept.error.detail} /></div>}
  </li>
}

export default function RoutineWebhook({ row, onOpenRun }) {
  const { id, definition } = row
  const [view, setView] = useState(null)
  const [problem, setProblem] = useState(null)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)
  const [listed, setListed] = useState(false)
  const field = useRef(null)
  const { askConfirm, askEl } = useAsk()
  const load = useCallback(() => api.routineWebhook(id).then((next) => { setView(next); setProblem(null) },
    (error) => setProblem(errorText(error, { doing: 'load the address' }))), [id])
  useEffect(() => pollWhileVisible(load, EVERY_MS), [load])
  useEffect(() => {
    if (!copied) return undefined
    const timer = setTimeout(() => setCopied(false), 2000)
    return () => clearTimeout(timer)
  }, [copied])
  const state = view?.state
  const device = useDeviceLink(state === 'sign_in' || state === 'off')

  const copy = async () => {
    try { await navigator.clipboard.writeText(view.url); setCopied(true) } catch { field.current?.select() }
  }
  const renew = async () => {
    if (!await askConfirm('Make a new address? The current one stops working.', { danger: true, confirmLabel: 'New address' })) return
    setBusy(true)
    try { setView(await api.renewRoutineAddress(id)); setProblem(null) }
    catch (error) { setProblem(errorText(error, { doing: 'make a new address' })) }
    finally { setBusy(false) }
  }
  const connect = async () => {
    if (state === 'off') await device.host.turnOn()
    else if (!await device.account.signIn()) return
    await load()
  }

  const rules = webhookRules(definition.trigger)
  const last = view?.requests[0]
  const failed = state === 'sign_in' ? device.account.error : device.host.error
  return <>
    <Row label="Address">
      <div className="space-y-1" data-testid="routine-webhook-address">
        {problem ? <ErrorLine text={problem.line} raw={problem.detail} /> : !view ? <ActivityIndicator label="Loading the address" /> : !view.url
          ? <span className="text-mut">Remote access is unavailable right now</span> : <>
            <div className="flex items-center gap-1">
              <input ref={field} readOnly aria-label="Webhook address" className="input min-w-0 flex-1 font-mono text-xs" value={view.url} onFocus={(e) => e.target.select()} />
              <Button size="sm" onClick={copy}>{copied ? 'Copied' : 'Copy'}</Button>
              <Button size="sm" variant="ghost" busy={busy} onClick={renew}>New address</Button>
            </div>
            {device.account.waiting ? <SignInWait account={device.account} />
              : state === 'sign_in' || state === 'off' ? <Button size="sm" busy={device.account.busy || device.host.busy} onClick={connect} data-testid="routine-webhook-connect">
                {state === 'sign_in' ? 'Sign in to receive requests' : 'Allow connections to receive requests'}
              </Button> : <p className="settings-row-desc" role="status">{NOT_READY[state] || 'Works while this computer is on'}</p>}
            {failed && <ErrorState {...failed} />}
          </>}
      </div>
    </Row>
    {rules.length > 0 && <Row label="Rules">
      <ul className="space-y-0.5 break-words" data-testid="routine-webhook-rules">{rules.map((rule) => <li key={rule}>{rule}</li>)}</ul>
    </Row>}
    {last && <Row label="Last request">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1" data-testid="routine-webhook-last">
        <StateWord tone={requestWords(last).tone}>{requestWords(last).text}</StateWord>
        <span className="text-xs text-dim">{relTime(last.at)}</span>
        <button type="button" className="link-btn" onClick={() => setListed(true)}>All requests</button>
      </div>
    </Row>}
    {listed && <Modal onClose={() => setListed(false)} label="Requests" size="lg" padded boxTestId="routine-requests-dialog">
      <ModalHeader title="Requests" onClose={() => setListed(false)} />
      <ol className="settings-group max-h-[60vh] overflow-y-auto">
        {view.requests.map((request) => <Request key={request.id} routineId={id} request={request} onOpenRun={onOpenRun} onClose={() => setListed(false)} />)}
      </ol>
    </Modal>}
    {askEl}
  </>
}
