// Settings › Personal agent wake(D497 · D499, WP59) - personal 연결마다 Nabla 가 그 에이전트를 깨우는 길(MCP Events · 사람이 등록한 webhook · 스스로 확인) · 상태 ·
// 마지막 깨움과 응답, webhook 의 등록 · 회전 · 해지 · 다시 켜기 · 시험, 그 에이전트가 MCP Events 로 맺은 구독의 목록과 지우기를 보인다.
// 읽기(`GET /api/pa-wake`)에는 가린 주소(호스트와 경로 끝 네 글자) · 시각 · 상태뿐이고 비밀이 없다. 데이터 폴더의 경로와 비밀 이름도 그리지 않는다.
// 쓰기는 모두 서버가 브라우저 세션(`kind: "session"` - D510 의 원격 owner 세션도 여기다)에만 연다 - 토큰 · 연결 열쇠 · tailnet 신원은 `needs: "session"` 403 이고
// `api.js` 가 잠금 해제 흐름을 연다.
// 지은 비밀은 등록 · 회전의 응답에 한 번만 온다. 화면은 그 값을 그리지 않고 ref 에 쥐었다가 `Copy secret` 으로만 옮기며 `Done` · 다른 동작 · 닫기에 버린다
// (BotConnect 의 열쇠와 같은 꼴). 이 PC 주인의 구역이다(서버의 `host` 라우트) - 그 길이 닫힌 세션에서는 그리지 않는다. 호스트 허락 · 멈춤 카드는 Inbox 의 몫이다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import ErrorLine from '../../components/ErrorLine.jsx'
import FoldRow from '../../components/FoldRow.jsx'
import IconButton from '../../components/IconButton.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import StateWord from '../../components/StateWord.jsx'
import Switch from '../../components/Switch.jsx'
import { IconX } from '../../components/icons.jsx'
import { errorText } from '../../lib/errorText.js'
import { fmtWhen } from '../../lib/format.js'
import { ConnectLogo } from '../agent-hub/connect/ConnectParts.jsx'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import Notice from '../../components/Notice.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'

const MODE = { mcp_events: 'MCP Events', webhook: 'Webhook', poll: 'Checks on its own' }
// 줄의 상태(`pa_wake._row_state`) - 점의 모양과 한 낱말
const STATE = {
  delivering: { tone: 'ok', word: 'Delivering' },
  failing: { tone: 'warn', word: 'Failing' },
  suspended: { tone: 'err', word: 'Suspended' },
  idle: { tone: 'unknown', word: 'Not set up' },
}
const EVENT = { 'message.created': 'New messages', 'task.updated': 'Task updates' }
// 닿은 깨움은 `Woke` 줄이 말한다 - 여기는 닿지 않은 것의 말이다
const RESULT = { failed: 'failed', dropped: 'skipped', gone: 'refused for good' }
// 보내기의 닫힌 분류(`pa_wake_http.ERRORS` · `pa_wake.EXTRA_ERRORS`)를 짧은 말로 - 모르는 분류는 밑줄만 공백으로 푼다
const WHY = {
  connection_refused: 'could not connect', timeout: 'timed out', tls_error: 'the certificate check failed',
  http_4xx: 'the agent refused it', http_5xx: 'the agent had an error', redirect: 'the address redirects',
  challenge_failed: 'the agent did not confirm', blocked_address: 'the address is not allowed',
  missing_secret: 'the secret is missing', not_visible: 'the update is gone', rate_limited: 'too many wakes',
}
const why = (code) => WHY[code] || String(code || 'unknown').replace(/_/g, ' ')
const SUSPENDED = { failures: 'Suspended after failed wakes', gone: 'Suspended: the agent said this address is gone' }
const sentence = (text) => text.charAt(0).toUpperCase() + text.slice(1)

// 구독의 남은 시간 - `Expires in 23 h` · `Expires in 40 min` · `Expired`
function expiresIn(iso, now = Date.now()) {
  const at = new Date(iso).getTime()
  if (Number.isNaN(at)) return ''
  const minutes = Math.round((at - now) / 60000)
  if (minutes <= 0) return 'Expired'
  return minutes < 60 ? `Expires in ${minutes} min` : `Expires in ${Math.round(minutes / 60)} h`
}

// 비밀 고르기 - 짓기(Nabla 가 짓고 한 번만 건넨다) 또는 붙여 넣기(받는 쪽이 이미 가진 비밀)
const secretBody = (choice) => (choice.mode === 'paste' ? { mode: 'paste', value: choice.text } : { mode: 'generate' })
const secretReady = (choice) => choice.mode === 'generate' || choice.text.trim() !== ''

function SecretChoice({ choice, onChange, name }) {
  return (
    <div className="flex gap-1.5 flex-wrap items-center">
      <SegTabs value={choice.mode} onChange={(mode) => onChange({ mode, text: '' })} label={`Signing secret for ${name}`}
        options={[{ value: 'generate', label: 'Generate' }, { value: 'paste', label: 'Paste' }]} />
      {choice.mode === 'paste' && (
        <input type="password" autoComplete="off" spellCheck="false" className="input flex-1 min-w-[200px] py-1.5 text-sm font-mono"
          value={choice.text} onChange={(e) => onChange({ ...choice, text: e.target.value })}
          aria-label={`Pasted signing secret for ${name}`} placeholder="The secret the agent already uses" />
      )}
    </div>
  )
}

// 이름과 값 한 줄 - 값이 없으면 줄을 세우지 않는다
function Fact({ name, children, testId }) {
  if (!children) return null
  return (
    <div className="settings-row" data-testid={testId}>
      <span className="settings-row-title">{name}</span>
      <span className="settings-row-desc text-right">{children}</span>
    </div>
  )
}

function Webhook({ row, busy, act }) {
  const hook = row.webhook
  const [rotating, setRotating] = useState(false)
  const [choice, setChoice] = useState({ mode: 'generate', text: '' })
  const [confirming, setConfirming] = useState(false)
  const conn = row.connection
  const rotate = () => act(() => api.paWake.rotate(conn, { secret: secretBody(choice) }), 'Secret rotated', 'rotate the secret', conn)
    .then((ok) => { if (ok) { setRotating(false); setChoice({ mode: 'generate', text: '' }) } })
  const last = hook.last
  return (
    <div data-testid="pa-wake-webhook">
      <label className="settings-row cursor-pointer">
        <span className="settings-row-text">
          <span className="settings-row-title">Webhook</span>
          <span className="settings-row-desc truncate font-mono" data-testid="pa-wake-webhook-url">{hook.url || 'Address not valid'}</span>
        </span>
        <Switch checked={hook.enabled} disabled={busy} aria-label={`Webhook for ${row.name}`} testId="pa-wake-webhook-switch"
          onChange={(enabled) => act(() => api.paWake.update(conn, { enabled }), enabled ? 'Webhook turned on' : 'Webhook turned off', 'change the webhook', conn)} />
      </label>
      {hook.suspended && <p className="settings-row settings-row-desc text-err">{SUSPENDED[hook.suspended_reason] || 'Suspended'}</p>}
      {!hook.secret_set && <p className="settings-row settings-row-desc text-err">Secret missing</p>}
      {hook.standby && <p className="settings-row settings-row-desc">Waiting while MCP Events wakes this agent</p>}
      {hook.rotating && <p className="settings-row settings-row-desc">{`Two secrets until ${fmtWhen(hook.rotation_until)}`}</p>}
      {last && last.result !== 'delivered' && (
        <Fact name="Last wake">
          <span className="text-err">{sentence(last.error ? why(last.error) : RESULT[last.result] || last.result)}</span>{` ${fmtWhen(last.at)}`}
        </Fact>
      )}
      {hook.failures > 1 && <p className="settings-row settings-row-desc text-err">{`${hook.failures} failures in a row`}</p>}
      <div className="settings-buttons">
        {hook.suspended && (
          <button className="btn-primary btn-sm" disabled={busy} onClick={() => act(() => api.paWake.resume(conn), 'Webhook resumed', 'resume the webhook', conn)}>Resume</button>
        )}
        <button className="btn-secondary btn-sm" disabled={busy} data-testid="pa-wake-test"
          onClick={() => act(() => api.paWake.test(conn), null, 'send the test wake', conn)}>Send test</button>
        <InfoTip label="What Send test does" text="Sends one signed test wake now. The agent may start one run for it." />
        {hook.rotating
          ? <button className="btn-secondary btn-sm" disabled={busy} onClick={() => act(() => api.paWake.finishRotation(conn), 'Rotation finished', 'finish the rotation', conn)}>Finish rotation</button>
          : <button className="btn-secondary btn-sm" disabled={busy} onClick={() => setRotating((v) => !v)} aria-expanded={rotating}>Rotate secret</button>}
        {confirming ? (
          <span className="flex items-center gap-1">
            <button className="btn-danger btn-sm" disabled={busy} data-testid="pa-wake-remove-confirm"
              onClick={() => act(() => api.paWake.remove(conn), 'Webhook removed', 'remove the webhook', conn).then(() => setConfirming(false))}>Remove</button>
            <button className="btn-secondary btn-sm" onClick={() => setConfirming(false)}>Keep</button>
          </span>
        ) : <button className="btn-danger btn-sm" disabled={busy} onClick={() => setConfirming(true)}>Remove</button>}
      </div>
      {rotating && !hook.rotating && (
        <div className="flex flex-wrap items-center gap-1.5 pt-1.5" data-testid="pa-wake-rotate-form">
          <SecretChoice choice={choice} onChange={setChoice} name={row.name} />
          <button className="btn-primary btn-sm" disabled={busy || !secretReady(choice)} onClick={rotate}>Rotate</button>
          <button className="btn-secondary btn-sm" onClick={() => setRotating(false)}>Cancel</button>
        </div>
      )}
    </div>
  )
}

function AddWebhook({ row, busy, act }) {
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState('')
  const [choice, setChoice] = useState({ mode: 'generate', text: '' })
  const save = () => act(() => api.paWake.register(row.connection, { url, secret: secretBody(choice) }), 'Webhook added', 'add the webhook', row.connection)
    .then((ok) => { if (ok) { setOpen(false); setUrl(''); setChoice({ mode: 'generate', text: '' }) } })
  if (!open) {
    return (
      <div className="settings-row">
        <span className="settings-row-title">Webhook</span>
        <button className="btn-secondary btn-sm" disabled={busy} onClick={() => setOpen(true)} data-testid="pa-wake-add">Add webhook</button>
      </div>
    )
  }
  return (
    <div className="space-y-2 py-1.5" data-testid="pa-wake-add-form">
      <input type="password" autoComplete="off" spellCheck="false" className="input w-full py-1.5 text-sm font-mono"
        value={url} onChange={(e) => setUrl(e.target.value)} aria-label={`Webhook URL for ${row.name}`}
        placeholder="https://… or http://127.0.0.1:<port>/… for an agent on this computer" />
      <SecretChoice choice={choice} onChange={setChoice} name={row.name} />
      <div className="flex gap-1.5">
        <button className="btn-primary btn-sm" disabled={busy || !url.trim() || !secretReady(choice)} onClick={save}>Save webhook</button>
        <button className="btn-secondary btn-sm" onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </div>
  )
}

function Subscriptions({ row, busy, act }) {
  const subs = row.subscriptions || []
  if (!subs.length) return null
  return (
    <ul data-testid="pa-wake-subscriptions" aria-label="MCP Events subscriptions">
      {subs.map((sub) => {
        const event = EVENT[sub.event] || sub.event
        const wrong = sub.suspended ? 'Suspended' : sub.failures > 0 ? `${sub.failures} failed` : ''
        return (
          <li key={sub.id} className="settings-row py-1.5" data-testid="pa-wake-subscription" data-subscription={sub.id}>
            <span className="settings-row-text">
              <span className="settings-row-title">{event}</span>
              <span className="settings-row-desc truncate font-mono">{sub.host || 'Unknown host'}</span>
            </span>
            {wrong && <span className="settings-row-desc text-err">{wrong}</span>}
            <span className="settings-row-desc whitespace-nowrap">{sub.expired ? 'Expired' : expiresIn(sub.expires_at)}</span>
            <IconButton label={`Remove the ${event} subscription of ${row.name}`} icon={IconX} disabled={busy}
              onClick={() => act(() => api.paWake.removeSubscription(sub.id), 'Subscription removed', 'remove the subscription', row.connection)} />
          </li>
        )
      })}
    </ul>
  )
}

function WakeRow({ row, busy, act, onEvents, secret }) {
  const state = STATE[row.state] || STATE.idle
  return (
    <li data-testid="pa-wake-row" data-connection={row.connection} data-mode={row.mode} data-state={row.state}>
      <FoldRow lead={<ConnectLogo service={row.service} size={24} />} title={row.name}
        note={<StateWord tone={state.tone}>{state.word}</StateWord>}>
        {!row.can_report && <p className="settings-row settings-row-desc">This agent can't read its updates, so there is nothing to wake it for.</p>}
        <Fact name="Wake method" testId="pa-wake-mode">{MODE[row.mode] || row.mode}</Fact>
        <Fact name="Woke">{row.woke_at && fmtWhen(row.woke_at)}</Fact>
        <Fact name="Answered">{row.answered_at && fmtWhen(row.answered_at)}</Fact>
        <label className="settings-row cursor-pointer">
          <span className="settings-row-title">MCP Events</span>
          <Switch checked={!!row.events_capability} disabled={busy} onChange={(on) => onEvents(row, on)}
            aria-label={`MCP Events for ${row.name}`} testId="pa-wake-events" />
        </label>
        <Subscriptions row={row} busy={busy} act={act} />
        {row.webhook ? <Webhook row={row} busy={busy} act={act} /> : <AddWebhook row={row} busy={busy} act={act} />}
        {secret}
      </FoldRow>
    </li>
  )
}

// 머리 ⓘ 의 글(D752 - 늘 보이는 설명을 두지 않는다). 한 번 깨울 때 드는 값(에이전트 자기 계정의 실행 하나)과 그 상한이고 100자 안이다(C1)
function wakeTip(limits) {
  const cap = limits?.wakes_per_window && limits?.window_seconds
    ? `, at most ${limits.wakes_per_window} per agent every ${Math.round(limits.window_seconds / 60)} minutes` : ''
  return `Each wake can start one run on the agent's own account${cap}.`
}

export default function WakeSettings({ askConfirm, onReady = null }) {
  const open = useRouteOpen('GET', '/api/pa-wake')
  const [doc, setDoc] = useState(null)
  const [err, setErr] = useState(null)                 // `errorText` 의 { line, detail }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [shown, setShown] = useState(null)             // 방금 지은 비밀이 있는 연결 - 값은 `secretRef` 에만 있다
  const [copied, setCopied] = useState(false)
  const secretRef = useRef(null)
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  // 다시 읽기만 - 쓰기 뒤에 부르므로 그 쓰기가 세운 오류 한 줄(실패한 `Send test`)을 지우지 않는다
  const reread = useCallback(() => api.paWake.view().then(setDoc)
    .catch((e) => setErr(errorText(e, { doing: 'load personal agent wake' })))
    .finally(() => onReadyRef.current?.()), [])
  // 처음 열기 · Retry - 앞의 오류를 지우고 읽는다
  const load = useCallback(() => { setErr(null); return reread() }, [reread])
  useEffect(() => {
    if (open) load()
    else onReadyRef.current?.()
  }, [open, load])
  // 닫히면(창을 닫거나 구역이 사라지면) 쥔 비밀을 버린다
  useEffect(() => () => { secretRef.current = null }, [])
  if (!open) return null

  const forget = () => { secretRef.current = null; setShown(null); setCopied(false) }
  // 쓰기 하나 - 성공하면 목록을 다시 읽는다(응답은 그 연결의 조각뿐이다). 지은 비밀은 ref 로 옮기고 그 줄에 `Copy secret` 을 세운다. `doing` 은 실패 한 줄의 동사다.
  // 시험 깨움의 실패는 200 응답의 `test.status` 로 온다 - 그 한 줄은 다시 읽기(`reread`, 오류를 지우지 않는다) 뒤에도 남는다
  const act = async (fn, done, doing, conn) => {
    forget()
    setBusy(true); setErr(null); setMsg('')
    try {
      const out = await fn()
      if (typeof out?.secret === 'string' && out.secret) { secretRef.current = out.secret; setShown(conn) }
      if (out?.test && out.test.status !== 'sent') setErr({ line: `Test wake failed · ${why(out.test.error)}`, detail: '' })
      else setMsg(out?.test ? 'Test wake sent' : done || '')
      await reread()
      return true
    } catch (e) {
      setErr(errorText(e, { doing }))
      return false
    } finally {
      setBusy(false)
    }
  }
  const onEvents = async (row, on) => {
    const count = (row.subscriptions || []).length
    if (!on && count && !(await askConfirm(`Turn off MCP Events for ${row.name}?`, {
      hint: `Its ${count} subscription${count > 1 ? 's are' : ' is'} removed. The agent can subscribe again after you turn it on.`,
      confirmLabel: 'Turn off', danger: true,
    }))) return
    act(() => api.paWake.setEvents(row.connection, on), on ? 'MCP Events turned on' : 'MCP Events turned off', 'change MCP Events', row.connection)
  }
  const copySecret = async () => {
    if (!secretRef.current) return
    try {
      await navigator.clipboard.writeText(secretRef.current)
      setCopied(true)
    } catch { setErr({ line: 'Could not copy the secret. Rotate it to get a new one.', detail: '' }) }
  }
  const secretBox = (
    <Notice testId="pa-wake-secret" title="Copy this secret into the agent now. You will not see it again."
      action={[{ label: copied ? 'Copied' : 'Copy secret', onClick: copySecret, testId: 'pa-wake-secret-copy' }, { label: 'Done', onClick: forget }]} />
  )

  const rows = Array.isArray(doc?.connections) ? doc.connections : []
  const limits = doc?.limits
  return (
    <section className="space-y-3" data-testid="pa-wake-settings" aria-label="Personal agent wake">
      <div className="flex items-center gap-1.5">
        <h3 className="text-base font-medium text-ink">Personal agent wake</h3>
        <InfoTip label="Personal agent wake" text={wakeTip(limits)} />
      </div>
      {doc?.warning && <ErrorState title={doc.warning} />}
      {err && <ErrorLine text={err.line} raw={err.detail} onRetry={load} testId="pa-wake-error" />}
      {!doc && !err && <ActivityIndicator label="Loading personal agent wake" className="text-sm text-dim" />}
      {doc && rows.length === 0 && (
        <div className="settings-group"><p className="settings-row text-sm text-mut" data-testid="pa-wake-empty">No personal agents connected</p></div>
      )}
      {rows.length > 0 && (
        <ul className="settings-group">
          {rows.map((row) => (
            <WakeRow key={row.connection} row={row} busy={busy} act={act} onEvents={onEvents}
              secret={shown === row.connection ? secretBox : null} />
          ))}
        </ul>
      )}
      {msg && <p role="status" className="text-xs text-dim">{msg}</p>}
    </section>
  )
}
