// 알림 채널(D182) — Settings 의 한 절. Slack · Buzz 의 수신 웹훅을 더하고 줄마다 시험 · 끄기 · 주소 바꾸기 · 지우기와 마지막 결과를 보인다.
// 주소 · 비밀은 받기만 한다 — 서버는 가린 꼴(호스트 + 꼬리 4자)만 돌려주고 값은 API 키와 같은 `.env` 에 산다. 켜기는 에이전트 · Routine
// 마다(`AlertSubscription`)이고 기본은 꺼짐이다. 브라우저의 run 알림(사이드바의 Allow run notifications)과는 다른 것이다.
// 지우기 확인은 줄 안의 두 단추다 — 확인 상자를 이 모달 안에 그리면 설정 창의 Tab 가두기가 상자까지 돈다.
// 글은 사람 말이다(ui-overhaul S59) — 저장 자리는 `Saved on this computer`, 전송 결과의 날 분류(`rate_limited` 따위)는 짧은 문장으로, 시각은 `fmtWhen`, 오류는 `errorText` 한 줄 + Details.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { errorText } from '../lib/errorText.js'
import { fmtWhen } from '../lib/format.js'
import { lastSeen, onForgetLastSeen } from '../lib/lastSeen.js'
import { announceChannels } from '../lib/notificationChannels.js'
import { IconPlus } from './icons.jsx'
import ActivityIndicator from './ActivityIndicator.jsx'
import ErrorLine from './ErrorLine.jsx'
import InfoTip from './InfoTip.jsx'
import SegTabs from './SegTabs.jsx'
import ErrorState from './ui/ErrorState.jsx'

const KIND_LABEL = { slack: 'Slack', buzz: 'Buzz' }
const EVENT_LABEL = { run_finished: 'Run finished', run_failed: 'Run failed', approval_needed: 'Needs approval',
  routine_result: 'Routine result', routine_failed: 'Routine failed', test: 'Test alert' }
const URL_HINT = { slack: 'https://hooks.slack.com/services/…', buzz: 'https://<community>/hooks/<workflow id>' }
const EMPTY = { kind: 'slack', name: '', url: '', secret: '' }

// 서버가 적는 전송 결과의 닫힌 분류(`notify_delivery`)를 짧은 문장으로 - 모르는 분류는 밑줄만 공백으로 푼다
const WHY = { queue_full: 'too many waiting', rate_limited: 'too many alerts', channel_missing: 'the channel was removed', disabled: 'the channel is off',
  missing_url: 'no URL saved', invalid_url: 'the URL is not valid', host_changed: 'the URL points to another host', missing_secret: 'the secret is missing',
  redirect: 'the URL redirects', timeout: 'timed out', network: 'could not connect' }
const why = (code) => {
  const text = String(code || '')
  return WHY[text] || (text.startsWith('http_') ? 'the URL did not accept it' : text.replace(/^slack_/, 'Slack: ').replace(/_/g, ' '))
}
const STATUS_WORD = { sent: 'sent', failed: 'failed', suppressed: 'not sent' }
const dot = (...parts) => parts.filter(Boolean).join(' · ')

const result = (r) => (r?.status === 'sent' ? 'sent' : `${STATUS_WORD[r?.status] || 'failed'}${r?.error ? ` · ${why(r.error)}` : ''}`)

function usedBy(used) {
  const a = used?.agent?.length || 0
  const r = used?.routine?.length || 0
  if (!a && !r) return 'Not used yet'
  return ['Used by', a ? `${a} agent${a > 1 ? 's' : ''}` : null, a && r ? '·' : null, r ? `${r} Routine${r > 1 ? 's' : ''}` : null]
    .filter(Boolean).join(' ')
}

function ChannelRow({ ch, busy, onAction }) {
  const [replacing, setReplacing] = useState(false)
  const [url, setUrl] = useState('')
  const [secret, setSecret] = useState('')
  const [confirming, setConfirming] = useState(false)
  const last = ch.status?.last
  const test = ch.status?.last_test
  const replace = () => onAction(() => api.updateNotificationChannel(ch.id, { url, secret: ch.kind === 'buzz' ? secret : null }), 'Webhook replaced', 'replace the webhook')
    .then((ok) => { if (ok) { setReplacing(false); setUrl(''); setSecret('') } })
  return (
    <div className="settings-channel space-y-2" data-testid={`notification-channel-${ch.id}`}>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-sm font-medium text-ink">{ch.name}</span>
        <span className="chip">{KIND_LABEL[ch.kind] || ch.kind}</span>
        {!ch.enabled && <span className="chip">Disabled</span>}
        <span className="text-xs text-mut font-mono truncate min-w-0">{ch.url?.masked || 'URL not set'}</span>
        <div className="flex-1" />
        <button className="btn-secondary btn-sm" disabled={busy} onClick={() => onAction(() => api.testNotificationChannel(ch.id), null, 'send the test alert')}>Test</button>
        <button className="btn-secondary btn-sm" disabled={busy}
          onClick={() => onAction(() => api.updateNotificationChannel(ch.id, { enabled: !ch.enabled }), ch.enabled ? 'Channel disabled' : 'Channel enabled', 'update the channel')}>
          {ch.enabled ? 'Disable' : 'Enable'}
        </button>
        <button className="btn-secondary btn-sm" disabled={busy} onClick={() => setReplacing((v) => !v)} aria-expanded={replacing}>Replace URL</button>
        {confirming ? (
          <span className="flex items-center gap-1">
            <button className="btn-danger btn-sm" disabled={busy} onClick={() => onAction(() => api.deleteNotificationChannel(ch.id), 'Channel removed', 'remove the channel')}>Remove</button>
            <button className="btn-secondary btn-sm" onClick={() => setConfirming(false)}>Keep</button>
          </span>
        ) : <button className="btn-danger btn-sm" disabled={busy} onClick={() => setConfirming(true)}>Remove</button>}
      </div>
      <div className="text-xs text-dim space-x-2">
        <span className={ch.enabled && last?.status === 'failed' ? 'text-err' : undefined}>{last ? `Last alert ${dot(result(last), EVENT_LABEL[last.event] || last.event, fmtWhen(last.at))}` : 'No alerts sent yet'}</span>
        {test && <span>· {`Test ${dot(result(test), fmtWhen(test.at))}`}</span>}
        {ch.status?.consecutive_failures > 1 && <span className="text-err">· {ch.status.consecutive_failures} failures in a row</span>}
        {ch.status?.suppressed > 0 && <span title="Rate limit, a full queue or a disabled channel">· {ch.status.suppressed} skipped</span>}
        <span>· {usedBy(ch.used_by)}</span>
      </div>
      {ch.kind === 'buzz' && ch.secret && !ch.secret.configured && <div className="text-xs text-err">Webhook secret missing</div>}
      {ch.url?.host_changed && <div className="text-xs text-err">Alerts stopped because the saved URL points to another host</div>}
      {replacing && (
        <div className="flex gap-1.5 flex-wrap">
          <input type="password" autoComplete="off" spellCheck="false" className="input flex-1 min-w-0 py-1.5 text-sm font-mono"
            value={url} onChange={(e) => setUrl(e.target.value)} placeholder={URL_HINT[ch.kind]} aria-label={`New webhook URL for ${ch.name}`} />
          {ch.kind === 'buzz' && (
            <input type="password" autoComplete="off" spellCheck="false" className="input w-56 py-1.5 text-sm font-mono"
              value={secret} onChange={(e) => setSecret(e.target.value)} placeholder="Webhook secret (optional)" aria-label={`New webhook secret for ${ch.name}`} />
          )}
          <button className="btn-secondary btn-sm" disabled={busy || (!url.trim() && !secret.trim())} onClick={replace}>Save</button>
        </div>
      )}
    </div>
  )
}

const NOTIFICATIONS_KEY = 'settings:notifications'

export default function NotificationChannels({ onReady = null }) {
  const [data, setData] = useState(() => (lastSeen.has(NOTIFICATIONS_KEY) ? lastSeen.peek(NOTIFICATIONS_KEY) : null))
  const [err, setErr] = useState(null)               // `errorText` 의 { line, detail }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [draft, setDraft] = useState(EMPTY)
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setData(null)
  }), [])
  const load = (force = false) => {
    setErr(null)
    return lastSeen.read(NOTIFICATIONS_KEY, () => api.notifications(), { scopes: ['local'], force })
      .then(setData)
      .catch((e) => setErr(errorText(e, { doing: 'load the channels' })))
      .finally(() => onReadyRef.current?.())
  }
  useEffect(() => { if (lastSeen.has(NOTIFICATIONS_KEY)) onReadyRef.current?.(); void load(false) }, [])

  // 응답이 늘 전체 목록이라 그대로 갈아 끼운다. 시험 전송은 결과 한 줄을 알린다. `doing` 은 실패 한 줄의 동사다
  const onAction = async (fn, done, doing = 'update the channel') => {
    setBusy(true); setErr(null); setMsg('')
    try {
      const r = await fn()
      if (r?.channels) { lastSeen.set(NOTIFICATIONS_KEY, r, { scopes: ['local'] }); setData(r); announceChannels() }   // 열려 있는 Alerts 칸이 다시 읽는다
      if (r?.test && r.test.status !== 'sent') setErr({ line: `Test alert ${result(r.test)}`, detail: '' })
      else setMsg(r?.test ? 'Test alert sent' : done || '')
      return true
    } catch (e) {
      setErr(errorText(e, { doing }))
      return false
    } finally {
      setBusy(false)
    }
  }
  const add = () => onAction(() => api.createNotificationChannel({
    kind: draft.kind, name: draft.name, url: draft.url, secret: draft.kind === 'buzz' ? draft.secret : null,
  }), 'Channel added', 'add the channel').then((ok) => { if (ok) setDraft({ ...EMPTY, kind: draft.kind }) })
  // Buzz 의 비밀은 칸으로도, 주소의 `?secret=` 로도 온다(서버가 머리로 옮긴다)
  const ready = draft.name.trim() && draft.url.trim() && (draft.kind !== 'buzz' || draft.secret.trim() || /[?&]secret=/.test(draft.url))

  return (
    <section className="space-y-3" data-testid="notification-channels" aria-label="Notification channels">
      <div className="flex items-center gap-1.5">
        <h3 className="text-base font-medium text-ink">Notification channels</h3>
        <InfoTip label="Turning alerts on" text="For an agent, open it and use Advanced › Alerts. For a routine, open it and use Alerts." />
      </div>
      {data?.warning && <ErrorState title={data.warning} />}
      {err && <ErrorLine text={err.line} raw={err.detail} onRetry={load} />}
      {!data && !err && <ActivityIndicator label="Loading notification channels" />}
      {data?.channels?.map((ch) => <ChannelRow key={ch.id} ch={ch} busy={busy} onAction={onAction} />)}
      {data && (
        <div className="settings-channel space-y-2" data-testid="notification-channel-add">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="settings-row-title">Add a channel{' '}
              <InfoTip label="What alerts contain" text="Alerts include names and status. Excerpts are optional. Webhook URLs stay on this computer." />
            </span>
            <SegTabs label="Channel type" value={draft.kind} onChange={(kind) => setDraft({ ...draft, kind, secret: '' })}
              options={[{ value: 'slack', label: 'Slack' }, { value: 'buzz', label: 'Buzz' }]} />
          </div>
          <div className="settings-channel-fields">
            <input className="input py-1.5 text-sm" value={draft.name} maxLength={60} aria-label="Channel name" placeholder="Name"
              onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            <input type="password" autoComplete="off" spellCheck="false" className="input flex-1 min-w-0 py-1.5 text-sm font-mono"
              value={draft.url} aria-label="Webhook URL" placeholder={URL_HINT[draft.kind]} onChange={(e) => setDraft({ ...draft, url: e.target.value })} />
            {draft.kind === 'buzz' && (
              <input type="password" autoComplete="off" spellCheck="false" className="input py-1.5 text-sm font-mono"
                value={draft.secret} aria-label="Webhook secret" placeholder="Webhook secret" onChange={(e) => setDraft({ ...draft, secret: e.target.value })} />
            )}
            <button className="btn-primary btn-sm" disabled={busy || !ready} onClick={add}><IconPlus />Add channel</button>
          </div>
          {draft.kind === 'buzz' && (
            <p className="text-xs text-dim">Use a Webhook trigger and a Send message step in Buzz.{' '}
              <InfoTip label="Buzz workflow" text="Set the Send message text to {{trigger.message}} so the alert text comes through." /></p>
          )}
        </div>
      )}
      {msg && <p role="status" className="text-sm text-ok">{msg}</p>}
    </section>
  )
}
