import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import AlertSubscription from '../../components/AlertSubscription.jsx'
import { UsageLimitBadge } from '../../components/AgentStatus.jsx'
import IconButton from '../../components/IconButton.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import { IconArrowLeft } from '../../components/icons.jsx'
import { Button, ErrorState } from '../../components/ui/index.js'
import { cronText } from '../../lib/cronText.js'
import { errorText } from '../../lib/errorText.js'
import { extractUsageLimit, friendlyModelLabel } from '../../lib/format.js'
import { intervalWhileVisible } from '../../lib/visiblePoll.js'
import { useNotificationChannels } from '../../lib/notificationChannels.js'
import { HERMES_STEPS, hermesEventText, hermesJobTechnical, hermesSchedule, hermesStep, hermesWhere, jobsLabel, whenOr } from '../../lib/routinesCopy.js'

const LIMIT_LABELS = { daily_runs: 'Daily runs', runtime_seconds: 'Max runtime (seconds)',
  max_calls: 'Nabla calls per run', steps_per_run: 'Steps per run' }
// 긴 문단이던 두 한계의 설명(UI8 · S64)을 라벨 옆 ⓘ 로 옮겼다. 사실은 그대로다: 호출 수는 CLI 호출 수이고 API · 토큰 상한이 아니며, 1 보다 크면 잘못된
// 보고서 뒤에 과제가 되풀이될 수 있고, 걸음 수는 Hermes 반복 수이며 토큰 · 비용 사용량은 모를 수 있다
const LIMIT_TIPS = {
  max_calls: 'Counts CLI invocations, not API calls or tokens. Above 1, invalid report output can repeat the task.',
  steps_per_run: 'Limits Hermes iterations. Not a total API or token cap; token and cost usage may be unknown.',
}

export default function HermesImport({ active, onBack, onOpenRun }) {
  const [detected, setDetected] = useState(null)
  const [preview, setPreview] = useState(null)
  const [selected, setSelected] = useState([])
  const [limits, setLimits] = useState({})
  const [runProfiles, setRunProfiles] = useState({})
  const [createDisabled, setCreateDisabled] = useState(true)
  const [confirmDelete, setConfirmDelete] = useState(null)
  const [dirty, setDirty] = useState(false)
  const [routines, setRoutines] = useState([])
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [events, setEvents] = useState(null)
  // 알림 채널 · 구독(D182) — 화면을 열 때 읽고 저장 응답으로 갈아 끼운다. Settings 에서 채널이 바뀌면 다시 읽는다
  const [alerts, setAlerts] = useNotificationChannels(active)
  const [timezone, setTimezone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone)

  // 오류는 한 줄이고 서버 원문은 한 줄과 다를 때만 접힌 Details 에 둔다(S74)
  const fail = (e, doing) => {
    const { line, detail } = errorText(e, { doing })
    setError({ line, detail: detail && detail !== line ? detail : '' })
  }
  // 조회마다 고유한 컨트롤러를 쓴다. 취소 전에 본문을 이미 받은 응답도 현재 조회만 반영한다.
  const reading = useRef(null)
  const acting = useRef(null)
  const refresh = async () => {
    if (reading.current) return
    const request = new AbortController()
    reading.current = request
    try {
      const data = await api.hermesRoutines(request.signal)
      if (reading.current === request) setRoutines(data.routines)
    } catch (e) {
      if (reading.current === request) fail(e, 'read your Routines')
    } finally {
      if (reading.current === request) reading.current = null
    }
  }
  const cancelRead = () => {
    reading.current?.abort()
    reading.current = null
  }
  useEffect(() => {
    if (!active) return
    setBusy(false)
    const read = () => { if (!acting.current) refresh() }
    read()
    const stopPoll = intervalWhileVisible(read, 2000)
    return () => {
      stopPoll()
      cancelRead()
      acting.current?.abort()
      acting.current = null
    }
  }, [active])

  const action = async (fn, doing = 'finish that') => {
    if (acting.current) return
    cancelRead()
    const request = new AbortController()
    acting.current = request
    setBusy(true); setError(null)
    try {
      await fn(request.signal)
      if (!request.signal.aborted) await refresh()
    } catch (e) {
      if (!request.signal.aborted) fail(e, doing)
    } finally {
      if (acting.current === request) {
        acting.current = null
        setBusy(false)
      }
    }
  }
  const buildPreview = async (signal) => {
    const data = await api.previewHermes({ profile_ids: (detected?.profiles || []).map((p) => p.id), limits, timezone, run_profiles: runProfiles }, signal)
    if (signal.aborted) return
    setPreview(data); setDirty(false)
    setSelected([])
  }
  const step = hermesStep({ detected, preview, selected })
  const logRows = events?.events || []

  // 캔버스의 한 보기다(D701) - 머리는 탭 머리(`.pane-header`)이고 단계 · 프로필 · 고를 일 · 들인 Routine 은 설정 묶음(`.settings-group`)의 줄이다
  return <section className="h-full flex flex-col min-h-0" data-testid="hermes-import">
    <header className="pane-header flex-wrap">
      <IconButton label="Back to Agent Hub" icon={IconArrowLeft} size="md" onClick={onBack} data-testid="hermes-import-back" />
      <h1 className="pane-title" tabIndex={-1}>Import from Hermes</h1>
      <InfoTip label="Import from Hermes" text="Runs Hermes jobs inside Nabla. Reports stay in Nabla and Runs, not in the original chat." />
    </header>
    <div className="flex-1 min-h-0 overflow-y-auto px-5 pb-8 pt-2 space-y-5">
    <ol className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs" aria-label="Steps" data-testid="hermes-steps">
      {HERMES_STEPS.map((label, i) => <li key={label} data-testid={`hermes-step-${i + 1}`} aria-current={step === i + 1 ? 'step' : undefined}
        className={step === i + 1 ? 'font-medium text-ink' : 'text-dim'}>{i + 1}. {label}</li>)}
    </ol>
    {error && (
      <ErrorState
        surface="box"
        title={error.line}
        detail={error.detail}
        testId="hermes-error"
      />
    )}
    <div className="flex gap-2">
      <Button variant="primary" disabled={busy} onClick={() => action(async (signal) => {
        const data = await api.detectHermes(signal)
        if (signal.aborted) return
        setDetected(data); setPreview(null); setSelected([]); setLimits({}); setRunProfiles({}); setDirty(false)
      }, 'detect Hermes')}>Detect Hermes</Button>
      <Button variant="secondary" disabled={busy || !detected?.profiles.length}
        onClick={() => action(buildPreview, 'build the preview')}>{dirty && preview ? 'Rebuild preview' : 'Preview import'}</Button>
    </div>
    <label className="block text-sm">Schedule timezone (for profiles without one)
      <input className="input ml-2" value={timezone} disabled={busy} onChange={(e) => { setTimezone(e.target.value); setDirty(true) }} />
    </label>
    {detected && !detected.profiles.length && <p>No Hermes profiles found on this computer</p>}
    {detected?.errors.map((line, i) => <p key={i} className="text-err">{line}</p>)}
    {detected?.profiles.map((p) => <div key={p.id} className="settings-group px-4 py-3" data-testid={`profile-${p.id}`}>
      <strong className="font-medium">{p.profile}</strong> {hermesWhere(p)} · {jobsLabel(p.job_count)}
      <p className="text-sm text-dim">{p.model ? friendlyModelLabel(null, p.model) : 'Profile default model'}{p.provider ? ` · ${p.provider}` : ''}</p>
      <p className="text-sm text-dim">Skills: {(p.skills || []).join(', ') || 'none detected'} · Memory: {Object.entries(p.memory || {}).map(([k, v]) => `${k}: ${v ? 'on' : 'off'}`).join(', ') || 'default'}</p>
      <label className="block text-sm mt-2">Run as profile
        <select className="input ml-2" aria-label={`Run as profile for ${p.profile}`} disabled={busy}
          value={runProfiles[p.id] || p.id} onChange={(e) => {
            setRunProfiles((old) => ({ ...old, [p.id]: e.target.value })); setDirty(true)
          }}>
          {detected.profiles.filter((other) => other.host === p.host && other.distro === p.distro).map((other) =>
            <option key={other.id} value={other.id} disabled={!other.can_run || !other.command_available || !!other.error}>
              {other.profile}{other.id === p.id ? ' (source profile)' : ''}{!other.can_run ? ' (root; cannot run)' : ''}
            </option>)}
        </select>
      </label>
    </div>)}
    {preview && <div className="space-y-3">
      <h2 className="section-title">Choose jobs and limits</h2>
      {preview.warnings?.map((warning) => <p key={warning} className="text-warn text-sm">{warning}</p>)}
      <p className="text-sm text-dim">Your Hermes jobs stay as they are</p>
      {preview.profiles.map((p) => <p key={p.id} className="text-sm text-dim">
        Source: {p.profile} · Run as profile: {p.run_profile.profile} · Memory: {Object.entries(p.run_profile.memory || {}).map(([k, v]) => `${k}: ${v ? 'on' : 'off'}`).join(', ') || 'default'}
      </p>)}
      {preview.profiles.flatMap((p) => p.jobs.map((j) => <article key={j.id} className="settings-group px-4 py-3" data-testid={`preview-${j.id}`}>
        <label className="flex gap-2 items-center"><input type="checkbox" disabled={busy || j.status !== 'ready'}
          checked={selected.includes(j.id)} onChange={(e) => setSelected((old) => e.target.checked ? [...old, j.id] : old.filter((id) => id !== j.id))} />
          <strong className="font-medium">{p.profile} · {j.name}</strong> · {j.status}</label>
        {j.reasons.map((reason) => <p key={reason} className="text-warn text-sm">{reason}</p>)}
        <p className="text-sm text-dim">{(j.trigger?.cron && cronText(j.trigger.cron)) || hermesSchedule(j.trigger)}{j.trigger?.timezone ? ` · ${j.trigger.timezone}` : ''}{j.original_delivery ? ` · Original delivery: ${j.original_delivery}` : ''}</p>
        <p className="text-sm text-dim">Original cron: {j.original_enabled ? 'Enabled' : 'Paused'}</p>
        <p className="text-sm text-dim">{j.execution.model ? friendlyModelLabel(null, j.execution.model) : 'Profile default model'}{j.execution.provider ? ` · ${j.execution.provider}` : ''}
          {!!j.pinned_from_source_snapshot.length && ` · ${j.pinned_from_source_snapshot.join(', ')} pinned from the source snapshot`}
          {!!j.pinned_from_source_config.length && ` · ${j.pinned_from_source_config.join(', ')} pinned from the source profile configuration`}</p>
        {hermesJobTechnical(j.trigger).length > 0 && <details className="text-xs text-dim mt-1" data-testid={`hermes-job-technical-${j.id}`}>
          <summary className="cursor-pointer">Technical details</summary>
          <dl className="mt-1.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 max-w-md">
            {hermesJobTechnical(j.trigger).map((row) => <div key={row.label} className="contents">
              <dt>{row.label}</dt><dd className="font-mono text-ink break-words">{row.value}</dd>
            </div>)}
          </dl>
        </details>}
        {j.status === 'ready' && <div className="flex flex-wrap gap-4 mt-3">{Object.entries(j.limits).map(([key, value]) => {
          const inputId = `limit-${j.id}-${key}`
          return <div key={key} className="text-sm">
            <div className="flex items-center gap-1">
              <label htmlFor={inputId}>{LIMIT_LABELS[key]}</label>
              {LIMIT_TIPS[key] && <InfoTip label={LIMIT_LABELS[key]} text={LIMIT_TIPS[key]} />}
            </div>
            <input id={inputId} type="number" min="1" className="input block w-32" disabled={busy}
              value={limits[j.id]?.[key] ?? value} onChange={(e) => {
                setLimits((old) => ({ ...old, [j.id]: { ...j.limits, ...old[j.id], [key]: Number(e.target.value) } })); setDirty(true)
              }} />
          </div>
        })}</div>}
      </article>))}
      <div className="flex items-center gap-2">
        <label className="flex gap-2 items-center text-sm"><input type="checkbox" checked={createDisabled} disabled={busy}
          onChange={(e) => setCreateDisabled(e.target.checked)} />Create disabled</label>
        <InfoTip label="Create disabled" text="Checked: imported Routines start Off. Unchecked: each keeps its original cron's On or Off state." />
      </div>
      <div className="flex items-center gap-2">
        <Button variant="primary" disabled={busy || dirty || !selected.length} onClick={() => action(async (signal) => {
          await api.importHermes({ preview_id: preview.preview_id, job_ids: selected, create_disabled: createDisabled }, signal)
          if (signal.aborted) return
          setPreview(null); setSelected([])
        }, 'import the selected jobs')}>Import selected in shadow mode</Button>
        <InfoTip label="Shadow mode" text="Shadow mode keeps the original Hermes cron enabled, so both copies can run until you pause it." />
      </div>
    </div>}
    <h2 className="section-title">Imported Routines</h2>
    {!routines.length && <p className="text-dim">No imported Routines yet.</p>}
    {routines.map((r) => <article key={r.id} className="settings-group px-4 py-3 space-y-2" data-testid={`routine-${r.id}`}>
      <strong className="font-medium">{r.name}</strong> · {r.enabled ? 'Enabled' : 'Disabled'}
      <p className="text-sm text-dim">Source profile: {r.source.profile} · Run as profile: {r.run.profile}</p>
      <p className="text-sm text-dim">Next: {whenOr(r.status.next_run, 'none')} · Last: {r.status.active ? 'running' : r.status.last_result || 'not run'}{r.status.usage && r.status.usage !== 'unknown' ? ` · Usage: ${r.status.usage}` : ''}</p>
      {extractUsageLimit(r.status) && <div><UsageLimitBadge usageLimit={extractUsageLimit(r.status)} /></div>}
      <div className="flex gap-2 flex-wrap">
        <Button variant="secondary" disabled={busy} onClick={() => action((signal) => api.enableRoutine(r.id, !r.enabled, signal), 'change this Routine')}>{r.enabled ? 'Disable Routine' : 'Enable Routine'}</Button>
        <Button variant="secondary" disabled={busy || !r.enabled || !!r.status.active} onClick={() => action((signal) => api.runRoutine(r.id, signal), 'start this Routine')}>Run now</Button>
        <Button variant="secondary" disabled={busy || !r.can_pause_original || !!r.status.active || r.source.paused_by_nabla}
          onClick={() => action((signal) => api.originalCron(r.id, 'pause', signal), 'pause the original cron')}>Pause original cron</Button>
        <Button variant="secondary" disabled={busy || !r.can_pause_original || !!r.status.active || !r.source.paused_by_nabla}
          onClick={() => action((signal) => api.originalCron(r.id, 'resume', signal), 'resume the original cron')}>Rollback · resume original</Button>
        <Button variant="secondary" disabled={busy} onClick={() => action(async (signal) => {
          const data = await api.routineEvents(r.id, signal)
          if (!signal.aborted) setEvents({ id: r.id, ...data })
        }, 'load the logs')}>Logs</Button>
        {confirmDelete === r.id ? <>
          <Button variant="danger" disabled={busy || r.enabled || r.source.paused_by_nabla === true || !!r.status.active}
            onClick={() => action(async (signal) => {
              await api.deleteRoutine(r.id, signal)
              if (!signal.aborted) setConfirmDelete(null)
            }, 'delete this Routine')}>Delete</Button>
          <Button variant="secondary" disabled={busy} onClick={() => setConfirmDelete(null)}>Keep</Button>
        </> : <Button variant="danger" disabled={busy || r.enabled || r.source.paused_by_nabla === true || !!r.status.active}
          onClick={() => setConfirmDelete(r.id)}>Delete Routine</Button>}
        {r.status.last_run && <Button variant="secondary" onClick={() => onOpenRun?.(r.status.last_run)}>Open in Runs</Button>}
      </div>
      {alerts && <div className="text-sm"><h3 className="text-sm font-medium">Alerts</h3>
        <AlertSubscription target="routine" id={r.id} data={alerts} onSaved={setAlerts} /></div>}
      {r.status.report && <div><h3>{r.status.report.title}</h3><p className="whitespace-pre-wrap">{r.status.report.body}</p></div>}
    </article>)}
    {events && <div className="settings-group px-4 py-3" data-testid="routine-logs"><h2 className="section-title">Routine logs</h2>
      <Button variant="secondary" onClick={() => setEvents(null)}>Close logs</Button>
      <table className="w-full text-sm mt-3" data-testid="routine-logs-plain"><thead><tr><th className="text-left">When</th><th className="text-left">What happened</th></tr></thead>
        <tbody>{logRows.map((e, i) => <tr key={i}><td>{whenOr(e.at)}</td><td>{hermesEventText(e)}</td></tr>)}</tbody></table>
      <details className="mt-3 text-xs text-dim" data-testid="routine-logs-technical">
        <summary className="cursor-pointer">Technical details</summary>
        <table className="w-full mt-2 font-mono"><thead><tr><th className="text-left">Time</th><th className="text-left">Event</th><th className="text-left">Result</th></tr></thead>
          <tbody>{logRows.map((e, i) => <tr key={i}><td>{e.at}</td><td>{e.event}</td><td>{e.reason || e.result || e.run_id || ''}</td></tr>)}</tbody></table>
      </details>
    </div>}
    </div>
  </section>
}
