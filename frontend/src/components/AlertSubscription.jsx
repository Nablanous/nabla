// 에이전트 · Routine 하나의 알림(D182) — 채널과 사건을 고르고 Save. 기본은 꺼짐이다(구독이 없으면 아무것도 안 간다).
// 채널은 Settings › Notification channels 에서 만든다. `data` 는 `GET /api/notifications` 의 몸이고 저장 응답도 같은 몸이라
// 부모가 그대로 갈아 끼운다(`onSaved`). Chat 턴의 끝남 · 실패는 `Chat replies too` 를 켜야 간다 — 대화마다 알림이 가지 않게.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { announceChannels } from '../lib/notificationChannels.js'
import Switch from './Switch.jsx'

const EVENT_LABEL = { run_finished: 'Run finished', run_failed: 'Run failed', approval_needed: 'Needs approval',
  routine_result: 'Result', routine_failed: 'Failed' }
const KIND_LABEL = { slack: 'Slack', buzz: 'Buzz' }
const same = (a, b) => a.length === b.length && a.every((x) => b.includes(x))

// 켜고 끄는 칸 하나 - 글과 스위치가 한 <label> 이라 글을 눌러도 켜진다. 묶음의 fieldset 이 꺼지면 스위치도 꺼진다
const Row = ({ on, onChange, tone = 'text-ink', title, children }) => (
  <label className={`flex items-center gap-2 text-xs ${tone}`} title={title}>
    <span>{children}</span>
    <Switch checked={on} onChange={onChange} />
  </label>
)

export default function AlertSubscription({ target, id, data, onSaved, disabled = false }) {
  const current = data?.subscriptions?.[target]?.[id] || null
  const fresh = () => ({
    channels: current?.channels || [],
    events: current?.events || data?.defaults?.[target] || [],
    chat: !!current?.chat,
    excerpt: !!current?.excerpt,
  })
  const [form, setForm] = useState(fresh)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const key = JSON.stringify(current)
  // 저장 · 다시 읽기로 구독이 바뀌면 고르던 것을 버리고 서버의 것을 보인다
  useEffect(() => { setForm(fresh()) }, [key, id])   // eslint-disable-line react-hooks/exhaustive-deps

  if (!data) return null
  const channels = data.channels || []
  const events = data.events?.[target] || []
  const dirty = !current
    ? form.channels.length > 0
    : !same(form.channels, current.channels) || !same(form.events, current.events)
      || form.chat !== !!current.chat || form.excerpt !== !!current.excerpt
  const toggle = (field, value) => setForm((f) => ({
    ...f, [field]: f[field].includes(value) ? f[field].filter((x) => x !== value) : [...f[field], value],
  }))
  const save = async (body, done) => {
    setBusy(true); setErr(''); setMsg('')
    try {
      const r = await api.saveAlerts(target, id, body)
      onSaved?.(r)
      announceChannels()               // 같은 채널을 보는 다른 칸(Settings 의 쓰는 곳 수 · 다른 카드)도 다시 읽는다
      setMsg(done)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  const on = current ? current.channels.map((c) => channels.find((x) => x.id === c)?.name || c).join(', ') : null

  return (
    <div className="space-y-1.5" data-testid={`alerts-${target}-${id}`}>
      <div className="text-xs text-ink">{on ? <>On · <span className="text-mut">{on}</span></> : <span className="text-mut">Off</span>}</div>
      {!channels.length ? (
        <div className="text-xs text-dim">No notification channels yet</div>
      ) : (
        <fieldset disabled={busy || disabled} className="space-y-1.5">
          <legend className="sr-only">Alert channels and events</legend>
          <div className="flex flex-wrap gap-x-5 gap-y-1">
            {channels.map((ch) => (
              <Row key={ch.id} on={form.channels.includes(ch.id)} onChange={() => toggle('channels', ch.id)}>
                {ch.name} <span className="text-mut">· {KIND_LABEL[ch.kind] || ch.kind}{ch.enabled ? '' : ' (disabled)'}</span>
              </Row>
            ))}
          </div>
          <div className="flex flex-wrap gap-x-5 gap-y-1">
            {events.map((ev) => (
              <Row key={ev} on={form.events.includes(ev)} onChange={() => toggle('events', ev)}>{EVENT_LABEL[ev] || ev}</Row>
            ))}
          </div>
          <div className="flex flex-wrap gap-x-5 gap-y-1">
            {target === 'agent' && (
              <Row tone="text-mut" on={form.chat} onChange={(on) => setForm({ ...form, chat: on })}>Chat replies too</Row>
            )}
            <Row tone="text-mut" on={form.excerpt} onChange={(on) => setForm({ ...form, excerpt: on })}
              title="Adds the first 300 characters of the output or report, with paths and key-like text redacted">Include a short excerpt</Row>
          </div>
          <div className="flex items-center gap-1.5">
            <button className="btn-secondary btn-sm" disabled={!dirty || !form.channels.length || !form.events.length}
              onClick={() => save(form, 'Alerts saved')}>Save</button>
            {current && <button className="btn-secondary btn-sm" onClick={() => save({ channels: [], events: [] }, 'Alerts off')}>Turn off</button>}
            {msg && <span className="text-xs text-ok" role="status">{msg}</span>}
            {err && <span className="text-xs text-err" role="alert">{err}</span>}
          </div>
        </fieldset>
      )}
    </div>
  )
}
