// 개인 에이전트 깨우기의 Inbox 카드(D497 · D499, WP59 둘째) - Inbox 의 `Personal agent wake` 한 구역. 카드는 두 꼴이다.
//  · 호스트 허락(OQ-W28) - 개인 에이전트(PA)가 처음 보는 callback 호스트로 MCP Events 구독을 맺으려 했고 서버가 `Forbidden`(`callback_host_not_approved`)으로
//    거절했다. `Allow` 는 그 연결의 구독이 그 호스트로 보내도 되게 하고(PA 가 다시 구독하면 된다), `Dismiss` 는 허락하지 않고 카드를 닫는다(`pa_wake.forget_host`).
//  · 멈춘 webhook(설계 §9.5) - 사람이 등록한 webhook 이 사건 다섯을 잇달아 실패했거나 한 시간 동안 성공이 없어(또는 받는 쪽이 410 으로 끊어) 멈췄다. `Resume` 이 다시 켜고
//    위치를 피드의 머리로 옮긴다(멈춘 사이의 사건을 한꺼번에 쏟지 않는다 - PA 는 놓친 것을 자기 피드에서 읽는다).
// 읽기는 Settings 와 같은 한 벌(`GET /api/pa-wake`)의 `alerts` 이고 비밀 · 주소가 없다(호스트 이름 · 연결 이름 · 시각뿐). 허락 · 거두기 · 다시 켜기는 서버가 브라우저
// 세션(`kind: "session"` - D510 의 원격 owner 세션도 여기다)에만 연다 - 토큰 · 연결 열쇠 · tailnet 신원은 `needs: "session"` 403 이고 `api.js` 가 잠금 해제 흐름을 연다.
// 화면은 판정을 다시 짓지 않고 서버의 거절 문장을 그대로 보인다. 이 PC 주인의 구역이다(능력 표 `host`) - 그 길이 닫힌 세션(사람 여럿 모드의 멤버)과 라우트가 없는
// 판(404)에는 아무것도 그리지 않고 Refresh 까지 다시 묻지 않는다.
// 멈춘 구독(MCP Events)의 알림은 카드로 그리지 않는다 - 구독은 PA 의 성공한 갱신이 풀고 사람이 이 자리에서 누를 동작이 없다(구독 목록은 Settings 의 몫이다).
// 이미 허락한 호스트(`connections[].hosts.approved`)도 그리지 않는다 - Inbox 는 기다리는 일만 그리고 알림이 없으면 비어 있어야 한다. 허락을 거두는 화면은 아직 없다(Settings 의 후속 몫).
// 읽기는 공용 저장소다(`liveData.useWakeAlerts`) - 30초마다 읽고(카드는 드물고 급하지 않아 공용 활동 주기 3초에 얹지 않는다) 레일의 수가 같은 줄을 센다. 동작 뒤와 사람의 Refresh
// 뒤에는 바로 다시 읽는다.
import { useRef, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { fmtWhen } from '../../lib/format.js'
import { wakeCardRows } from '../../lib/waitingDecisions.js'
import ErrorNote from './ErrorNote.jsx'
import ApprovalActions from '../ui/ApprovalActions.jsx'
import CountTitle from '../CountTitle.jsx'

// 멈춤의 까닭(`pa_wake.SUSPEND_REASONS`) - 모르는 까닭은 일반 문장이다
const SUSPENDED_WHY = {
  failures: 'Wakes kept failing: five in a row, or none delivered for an hour.',
  gone: 'The agent address answered that it no longer takes wakes.',
}
const text = (value) => (typeof value === 'string' ? value : '')

// 동작 한 번의 상태 - 누르는 동안과 받아들여진 뒤에는 같은 카드로 두 번 누르지 못한다. 성공하든 실패하든 알림을 다시 읽는다(다른 창이 먼저 닫았을 수 있다).
// 실패 문장은 다른 승인 카드(`Hard-stop approvals` · `Cost approvals`)처럼 서버의 문장 그대로다(읽을 만하지 않으면 고정 문구)
function useAction(onChanged) {
  const [busy, setBusy] = useState(null)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState(null)
  const locked = useRef(false)
  const run = async (kind, call) => {
    if (locked.current) return
    locked.current = true
    setBusy(kind); setError(null)
    try {
      await call()
      setSent(true)
      await onChanged(true)
    } catch (err) {
      setError(errorText(err))
      onChanged(true)
    } finally {
      locked.current = false
      setBusy(null)
    }
  }
  return { busy, sent, error, run, locked: busy !== null || sent }
}

function HostCard({ alert, onChanged }) {
  const act = useAction(onChanged)
  const name = text(alert.name) || alert.connection
  const asked = fmtWhen(alert.last_at || alert.first_at)
  return <article className="card card-raised p-4 space-y-3" data-testid="wake-card" data-kind="host" data-connection={alert.connection} data-host={alert.host}
    aria-label={`Allow wake deliveries to ${alert.host}`}>
    <header className="space-y-1">
      <h3 className="text-base font-medium text-ink break-all" data-testid="wake-card-title">Allow wake deliveries to {alert.host}</h3>
      <p className="text-sm text-ink break-words" data-testid="wake-card-line">{name} tried to subscribe with this host</p>
      {asked && <p className="text-sm text-mut" data-testid="wake-card-when">Asked {asked}</p>}
    </header>
    <p className="text-sm text-mut">Only IDs and times are sent</p>
    <ErrorNote error={act.error} textTestId="wake-card-error" />
    {act.sent && <p role="status" className="text-sm text-mut" data-testid="wake-card-sent">Done. Updating the Inbox…</p>}
    <ApprovalActions
      approve={{ label: 'Allow', testId: 'wake-allow', disabled: act.locked, busy: act.busy === 'allow', onClick: () => act.run('allow', () => api.wakeAlerts.allowHost(alert.connection, alert.host)) }}
      reject={{ label: 'Dismiss', testId: 'wake-dismiss', disabled: act.locked, busy: act.busy === 'dismiss', onClick: () => act.run('dismiss', () => api.wakeAlerts.dismissHost(alert.connection, alert.host)) }} />
  </article>
}

function SuspendedCard({ alert, onChanged }) {
  const act = useAction(onChanged)
  const name = text(alert.name) || alert.connection
  const since = fmtWhen(alert.at)
  return <article className="card card-raised p-4 space-y-3" data-testid="wake-card" data-kind="suspended" data-connection={alert.connection}
    data-reason={text(alert.reason)} aria-label={`Wakes to ${name} are suspended`}>
    <header className="space-y-1">
      <h3 className="text-base font-medium text-ink break-words" data-testid="wake-card-title">Wakes to {name} are suspended</h3>
      <p className="text-sm text-ink break-words" data-testid="wake-card-line">{SUSPENDED_WHY[alert.reason] || 'Nabla stopped sending wakes to this webhook.'}</p>
      {since && <p className="text-sm text-mut" data-testid="wake-card-when">Suspended {since}</p>}
    </header>
    <p className="text-sm text-mut">The agent catches up on its own</p>
    <ErrorNote error={act.error} textTestId="wake-card-error" />
    {act.sent && <p role="status" className="text-sm text-mut" data-testid="wake-card-sent">Done. Updating the Inbox…</p>}
    <div className="flex items-center gap-2 flex-wrap">
      <button type="button" className="btn-primary" data-testid="wake-resume" disabled={act.locked}
        onClick={() => act.run('resume', () => api.wakeAlerts.resume(alert.connection))}>
        {act.busy === 'resume' ? 'Resuming…' : 'Resume'}</button>
    </div>
  </article>
}

export default function WakeCards({ alerts, error = null, onChanged }) {
  const rows = wakeCardRows(alerts)
  if (!rows.length && !error) return null
  return <section aria-label="Personal agent wake" data-testid="inbox-wake" className="space-y-3">
    <CountTitle count={rows.length}>Personal agent wake</CountTitle>
    <ErrorNote error={error ? errorText(error, { doing: 'read personal agent wake alerts' }) : null} textTestId="wake-alerts-error" />
    {rows.map((alert) => (alert.kind === 'host'
      ? <HostCard key={`host:${alert.connection}:${alert.host}:${text(alert.last_at)}`} alert={alert} onChanged={onChanged} />
      : <SuspendedCard key={`webhook:${alert.connection}:${text(alert.at)}`} alert={alert} onChanged={onChanged} />))}
  </section>
}
