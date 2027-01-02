// 본인의 다른 컴퓨터의 Routine 목록과 상세(D919) - 이 PC 의 Routines 탭과 같은 줄 · 사실 표 · 일정 · 결과 함수를 쓴다.
// 조작은 켜고 끄기와 지금 실행뿐이다(가져온 Hermes Routine 은 조작이 없다). 바꾼 것은 먼저 보이고 그 컴퓨터의 답으로 바로잡는다.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { computerApi } from '../../api.js'
import { modelChoicesFor } from '../../features/agent-hub/engineAgent.js'
import { awayDoorStatus, isOlderAway } from '../../features/chat/awayDoor.js'
import { openEnvironmentInChat } from '../../features/engine-chat/engineStatus.js'
import { rememberRemoteTeamNames, useFacesThere } from '../../features/workspace/facesThere.js'
import { connectSiblingHost } from '../../lib/connectHosts.js'
import { effortName } from '../../lib/chatStatus.js'
import { errorText } from '../../lib/errorText.js'
import { friendlyModelLabel, relTime } from '../../lib/format.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { needsConnecting, onThisAccount } from '../../lib/ownComputer.js'
import { restingOf, routineOutcome, routineTitle, runNotice, targetOf, turnedOffBy, whyWords } from '../../lib/routineRows.js'
import { TEAM_MODES, agentRoutineRows, routineFacts, whenInside } from '../../lib/routinesCopy.js'
import { pageHidden } from '../../lib/visiblePoll.js'
import { OtherPictures } from '../AgentAvatar.jsx'
import { OtherTeams } from '../cards/SavedTeamIcon.jsx'
import ClampedText from '../ClampedText.jsx'
import EmptyState from '../EmptyState.jsx'
import ErrorLine from '../ErrorLine.jsx'
import Skeleton, { SkeletonLines } from '../Skeleton.jsx'
import StateWord from '../StateWord.jsx'
import Switch from '../Switch.jsx'
import { IconClock } from '../icons.jsx'
import { Button, ErrorState, Notice } from '../ui/index.js'
import RoutineList, { RoutineNotice, RoutineOwnerFace } from './RoutineList.jsx'

const NONE = Object.freeze([])
const REFRESH_MS = 60_000
const byName = (a, b) => routineTitle(a).localeCompare(routineTitle(b))
const nextTime = (row) => Date.parse(row.next_run) || Infinity

/** 다른 컴퓨터 줄의 ⋯ 메뉴 - 되는 동작(지금 실행 · 켜고 끄기)만 둔다. 가져온 Hermes Routine 은 메뉴가 없다. */
export function awayRoutineActions(row, busy, { onToggle, onRun } = {}) {
  if (!row || row.imported) return null
  const runWhy = row.activeRun ? "It's running now" : ''
  return [
    { id: 'routine-run', label: 'Run now', disabled: busy || Boolean(runWhy), title: runWhy, onSelect: () => onRun(row) },
    { id: 'routine-toggle', label: row.enabled ? 'Turn off' : 'Turn on', disabled: busy, onSelect: () => onToggle(row, !row.enabled) },
  ]
}

function actionFailure(error, doing, computer) {
  if (isOlderAway(error) || typeof error?.code === 'string') {
    return { text: awayDoorStatus(error, computer).line, detail: '', tone: 'err' }
  }
  const { line, detail } = errorText(error, { doing })
  return { text: line, detail, tone: 'err' }
}

function applyOverlay(row, patch) {
  if (!patch) return row
  const nextEnabled = typeof patch.enabled === 'boolean' ? patch.enabled : row.enabled
  const nextActive = typeof patch.active === 'boolean' ? patch.active : row.activeRun
  const nextDef = {
    ...row.definition,
    enabled: nextEnabled,
    ...(patch.clearTurnedOff ? { turned_off: undefined } : {}),
    status: { ...(row.definition?.status || {}), active: nextActive },
  }
  return { ...row, enabled: nextEnabled, activeRun: nextActive, definition: nextDef }
}

const routinesCacheKey = (deviceId) => (deviceId ? `computer:${deviceId}:routines` : '')
const routinesScopes = (deviceId) => ['remote', `computer:${deviceId}`]

/** 다른 컴퓨터의 Routine 응답을 검증해 읽는다(읽어두기 공용, D927) */
export async function readRemoteRoutines(computer) {
  const answer = await computer.cards.routines()
  if (!Array.isArray(answer?.routines)) {
    throw Object.assign(new Error('Update Nabla on that computer'), { code: 'update_needed' })
  }
  return answer
}

const initialRoutines = (deviceId) => {
  const key = routinesCacheKey(deviceId)
  if (!key || !lastSeen.has(key)) return { id: null, data: null, error: null, loading: false }
  return { id: deviceId, data: lastSeen.peek(key), error: null, loading: false }
}

/** 고른 다른 컴퓨터의 Routine 목록과 동작 - `host` 가 null 이면 아무것도 묻지 않는다. */
export function useOtherRoutines(host, active, { search = '', setPane }) {
  const deviceId = host && onThisAccount(host) ? host.deviceId : null
  const hostLabel = host?.label || ''
  const [state, setState] = useState(() => initialRoutines(deviceId))
  const [selectedId, setSelectedId] = useState(null)
  const [overlay, setOverlay] = useState(() => new Map())
  const [rowBusy, setRowBusy] = useState(() => new Set())
  const [notices, setNotices] = useState(() => new Map())
  const [toast, setToast] = useState(null)
  const [linking, setLinking] = useState('')
  const seqRef = useRef(0)
  const busyRef = useRef(new Set())
  const selectedRef = useRef(null)
  const latestRef = useRef(NONE)

  // 다른 컴퓨터로 옮기면 앞 컴퓨터의 선택 · 낙관적 덮개 · 알림을 비우고, 기억한 목록이 있으면 바로 세운다(D927)
  useEffect(() => {
    seqRef.current += 1
    busyRef.current.clear()
    setState(initialRoutines(deviceId))
    setRowBusy(new Set())
    setOverlay(new Map())
    setNotices(new Map())
    setSelectedId(null)
    setToast(null)
    setLinking('')
  }, [deviceId])

  // 로그아웃 · 접근 상실 때 다른 컴퓨터 Routine 기억을 즉시 비운다(D927)
  useEffect(() => onForgetLastSeen((ev) => {
    const whole = ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'remote')
    const mine = ev.type === 'scope' && deviceId && ev.scope === `computer:${deviceId}`
    if (!whole && !mine) return
    // 전체 로그아웃/계정 전환만 진행 중 읽기를 무효화한다 — 단건 shouldDrop 이 같은 요청의 오류 표시를 삼키지 않게 한다
    if (whole) seqRef.current += 1
    setState((cur) => (whole ? { id: null, data: null, error: null, loading: false } : { ...cur, data: null }))
  }), [deviceId])

  const load = useCallback(async (showLoading = false, { force = true } = {}) => {
    if (!deviceId) return
    const seq = ++seqRef.current
    const key = routinesCacheKey(deviceId)
    if (showLoading) {
      setState((cur) => {
        const base = cur.id === deviceId ? cur : initialRoutines(deviceId)
        return { ...base, id: deviceId, loading: true }
      })
    }
    try {
      const answer = await lastSeen.read(key, () => readRemoteRoutines(computerApi(deviceId)), {
        scopes: routinesScopes(deviceId),
        force,
        shouldDrop: (error) => (isOlderAway(error) || needsConnecting(error?.code) ? `computer:${deviceId}` : false),
      })
      if (seq !== seqRef.current) return
      setState({ id: deviceId, data: answer, error: null, loading: false })
      setLinking('')
    } catch (error) {
      if (seq !== seqRef.current) return
      const drop = isOlderAway(error) || needsConnecting(error?.code)
      setState((cur) => ({
        ...(cur.id === deviceId && !drop ? cur : { id: deviceId, data: null }),
        error,
        loading: false,
      }))
    }
  }, [deviceId])

  useEffect(() => {
    if (!deviceId || !active) return undefined
    void load(true, { force: false })
    const again = () => { if (!pageHidden()) void load(false, { force: true }) }
    window.addEventListener('focus', again)
    const timer = setInterval(again, REFRESH_MS)
    return () => {
      window.removeEventListener('focus', again)
      clearInterval(timer)
    }
  }, [deviceId, active, load])

  const resolved = state.id === deviceId ? state : initialRoutines(deviceId)
  const currentData = resolved.data
  const currentError = resolved.error
  const loading = Boolean(deviceId) && !currentData && !currentError
  const roster = currentData?.agents || NONE
  const teams = currentData?.teams || NONE
  const projects = currentData?.projects || NONE
  const models = currentData?.models || NONE
  const faces = useFacesThere(deviceId, active && (!currentError || Boolean(currentData)))

  useEffect(() => {
    if (deviceId && teams.length) rememberRemoteTeamNames(deviceId, teams)
  }, [deviceId, teams])

  const rows = useMemo(() => {
    const base = currentData ? agentRoutineRows(currentData.routines) : NONE
    if (!overlay.size) return base
    return base.map((row) => applyOverlay(row, overlay.get(row.id)))
  }, [currentData, overlay])
  latestRef.current = rows

  const query = search.trim().toLowerCase()
  const matches = useMemo(() => rows.filter((row) => {
    if (!query) return true
    const owner = targetOf(row, { roster, teams }).name
    return routineTitle(row).toLowerCase().includes(query) || owner.toLowerCase().includes(query)
  }), [rows, query, roster, teams])
  const on = useMemo(() => matches.filter((row) => row.enabled).sort((a, b) => (nextTime(a) - nextTime(b)) || byName(a, b)), [matches])
  const off = useMemo(() => matches.filter((row) => !row.enabled).sort(byName), [matches])
  const items = useMemo(() => [...on, ...off], [on, off])
  const current = items.find((row) => row.id === selectedId) || items[0] || null
  selectedRef.current = current?.id || null

  const select = useCallback((id) => {
    setSelectedId(id)
    setPane(id ? 'detail' : 'list')
  }, [setPane])

  const note = useCallback((id, value) => setNotices((prev) => {
    const next = new Map(prev)
    if (value) next.set(id, value)
    else next.delete(id)
    return next
  }), [])

  const report = useCallback((id, value) => {
    note(id, value)
    if (selectedRef.current !== id) setToast({ ...value, id })
  }, [note])

  const patchRow = useCallback((id, patch) => setOverlay((prev) => {
    const next = new Map(prev)
    if (patch) next.set(id, { ...(prev.get(id) || {}), ...patch })
    else next.delete(id)
    return next
  }), [])

  const toggle = useCallback(async (row, enabled) => {
    if (!deviceId || !row || row.imported || busyRef.current.has(row.id)) return
    const id = row.id
    const seen = row.definition?.consent ?? ''
    busyRef.current.add(id)
    setRowBusy(new Set(busyRef.current))
    note(id, null)
    patchRow(id, { enabled, clearTurnedOff: enabled })
    try {
      const { cards } = computerApi(deviceId)
      if (enabled) await cards.turnRoutineOn(id, seen)
      else await cards.turnRoutineOff(id, seen)
      await load(false)
      patchRow(id, null)
    } catch (error) {
      patchRow(id, null)
      report(id, actionFailure(error, 'change this routine', hostLabel))
      if (!isOlderAway(error) && typeof error?.code !== 'string') void load(false)
    } finally {
      busyRef.current.delete(id)
      setRowBusy(new Set(busyRef.current))
    }
  }, [deviceId, hostLabel, load, note, patchRow, report])

  const runNow = useCallback(async (row) => {
    if (!deviceId || !row || row.imported || row.activeRun || busyRef.current.has(row.id)) return
    const id = row.id
    const fresh = latestRef.current.find((item) => item.id === id) || row
    if (fresh.activeRun) return
    const seen = fresh.definition?.consent ?? ''
    busyRef.current.add(id)
    setRowBusy(new Set(busyRef.current))
    note(id, null)
    try {
      const res = await computerApi(deviceId).cards.runRoutine(id, seen)
      if (res?.status === 'running') patchRow(id, { active: true })
      const notice = runNotice(res, routineTitle(fresh))
      if (notice.tone === 'err') report(id, notice)
      else setToast(notice)
      await load(false)
      patchRow(id, null)
    } catch (error) {
      patchRow(id, null)
      report(id, actionFailure(error, 'start this routine', hostLabel))
      if (!isOlderAway(error) && typeof error?.code !== 'string') void load(false)
    } finally {
      busyRef.current.delete(id)
      setRowBusy(new Set(busyRef.current))
    }
  }, [deviceId, hostLabel, load, note, patchRow, report])

  const connectAgain = useCallback(async () => {
    if (!host) return
    setLinking('Connecting…')
    const got = await connectSiblingHost(host, { select: false })
    if (got.status === 'connected') {
      setLinking('')
      void load(true)
    } else if (got.status === 'approval_required') {
      setLinking(`Approve ${got.verificationCode || 'this computer'} on ${host.label}`)
    } else {
      setLinking(got.error || `Could not connect to ${host.label}`)
    }
  }, [host, load])

  const trouble = useMemo(() => {
    if (!host) return null
    if (!onThisAccount(host)) return { kind: 'account', line: 'Connect through your Nabla account', action: null }
    if (!currentError) return null
    const status = awayDoorStatus(currentError, host.label)
    if (needsConnecting(currentError.code)) {
      return { ...status, line: linking || status.line, action: { label: 'Connect', onClick: connectAgain } }
    }
    return { ...status, action: { label: 'Retry', onClick: () => load(true) } }
  }, [host, currentError, linking, connectAgain, load])

  return {
    loading,
    hasData: Boolean(currentData),
    trouble,
    faces,
    roster,
    teams,
    projects,
    models,
    on,
    off,
    current,
    rowBusy,
    notice: current ? notices.get(current.id) : null,
    toast,
    clearToast: () => setToast(null),
    select,
    actions: { onToggle: toggle, onRun: runNow },
    reload: () => load(true),
  }
}

export function OtherRoutineNav({ remote }) {
  if (remote.loading) {
    return (
      <div role="status" className="space-y-1">
        <span className="sr-only">Loading routines</span>
        {Array.from({ length: 5 }, (_, index) => <Skeleton key={index} className="h-11" />)}
      </div>
    )
  }
  return (
    <OtherPictures.Provider value={remote.faces.pictures}>
      <OtherTeams.Provider value={remote.faces}>
        {remote.trouble && !remote.hasData && (
          <div className="p-2 space-y-2" data-testid="other-routines-nav-error">
            <ErrorLine text={remote.trouble.line} />
            {remote.trouble.action && (
              <Button variant="secondary" size="sm" onClick={remote.trouble.action.onClick}>{remote.trouble.action.label}</Button>
            )}
          </div>
        )}
        <RoutineList
          groups={[['On', remote.on], ['Off', remote.off]]}
          roster={remote.roster}
          teams={remote.teams}
          selected={remote.current?.id}
          onSelect={remote.select}
          actions={remote.actions}
          busy={remote.rowBusy}
          menuFor={awayRoutineActions}
        />
      </OtherTeams.Provider>
    </OtherPictures.Provider>
  )
}

export function OtherRoutineDetail({ host, remote, filtered, onClearSearch }) {
  if (remote.loading) {
    return (
      <div role="status" className="px-5 py-6 space-y-6">
        <span className="sr-only">Loading routine details</span>
        <Skeleton className="h-5 w-40" />
        <SkeletonLines rows={2} />
        <SkeletonLines rows={3} />
      </div>
    )
  }
  if (remote.trouble && !remote.hasData) {
    return (
      <ErrorState
        page
        title={remote.trouble.line}
        action={remote.trouble.action}
        testId="other-routines-error"
      />
    )
  }
  const row = remote.current
  if (!row) {
    return (
      <EmptyState
        className="flex-1"
        icon={IconClock}
        testId="automations-empty"
        title={filtered ? 'No matching routines' : `No routines on ${host.label} yet`}
        action={filtered ? <Button variant="secondary" onClick={onClearSearch}>Clear search</Button> : null}
      />
    )
  }

  const busy = remote.rowBusy.has(row.id)
  const target = targetOf(row, { roster: remote.roster, teams: remote.teams })
  const isTeam = target.kind === 'team'
  const result = row.activeRun ? { label: 'Running', tone: 'live', runId: null } : routineOutcome(row)
  const reasonText = ['live', 'ok'].includes(result.tone) ? '' : whyWords(row.last_result)
  const now = Date.now()
  const resting = restingOf(row, { now })
  const turnedOff = turnedOffBy(row, { roster: remote.roster, teams: remote.teams })
  const facts = Object.fromEntries(routineFacts(row, { now, definition: row.definition }).map(({ key, value }) => [key, value]))
  const definition = row.definition || {}
  const project = definition.project_id ? remote.projects.find((p) => p.project_id === definition.project_id) : null
  const { chat } = definition
  const ranByTeam = isTeam && !chat
  const agentFacts = ranByTeam ? [] : [
    ['model', 'Model', [chat?.model && friendlyModelLabel(modelChoicesFor(remote.models, remote.roster.find((agent) => agent.id === target.id)).entry, chat.model),
      chat && effortName(chat.effort)]],
    ['permission', 'Permission', [chat && facts.permission]],
    ['project', 'Project', [definition.project_id && (project?.name || definition.project_id), chat?.worktree && 'New worktree']],
    ['thread', 'Thread', [chat && facts.thread]],
  ].map(([key, label, parts]) => ({ key, label, value: parts.filter(Boolean).join(' · ') })).filter((fact) => fact.value)
  const runWhy = row.activeRun ? "It's running now" : ''

  return (
    <OtherPictures.Provider value={remote.faces.pictures}>
      <OtherTeams.Provider value={remote.faces}>
        <div className="pane-header gap-3" data-testid="other-routine-header">
        <h1 className="pane-title min-w-0 flex-1 truncate">{routineTitle(row)}</h1>
        {!row.imported && (
          <>
            <Switch
              checked={row.enabled}
              aria-label="Routine on"
              aria-busy={busy || undefined}
              disabled={busy}
              onChange={(enabled) => remote.actions.onToggle(row, enabled)}
              testId="routine-toggle"
            />
            <Button
              variant="primary"
              data-testid="routine-run"
              disabled={busy || Boolean(runWhy)}
              title={runWhy}
              onClick={() => remote.actions.onRun(row)}
            >
              Run now
            </Button>
          </>
        )}
      </div>
      {remote.trouble && (
        <Notice
          surface="strip"
          tone="warn"
          title={remote.trouble.line}
          action={remote.trouble.action}
          testId="other-routines-stale"
        />
      )}
      {remote.notice && <RoutineNotice notice={remote.notice} />}
      <div className="flex-1 overflow-y-auto">
        <div className="px-5 py-6" data-testid="routine-details">
          <dl className="settings-group">
            <div className="settings-row items-start">
              <dt className="settings-row-title w-24 shrink-0">{isTeam ? 'Agent team' : 'Agent'}</dt>
              <dd className="flex-1 min-w-0 flex items-center gap-2 text-sm text-ink" data-testid="routine-facts-agent">
                <RoutineOwnerFace target={target} roster={remote.roster} size={20} />
                <span className="min-w-0 break-words">{target.name}</span>
              </dd>
            </div>
            {ranByTeam && (
              <div className="settings-row items-start">
                <dt className="settings-row-title w-24 shrink-0">Mode</dt>
                <dd className="flex-1 min-w-0 text-sm text-ink" data-testid="routine-facts-mode">
                  {TEAM_MODES[definition.mode || 'research'] || definition.mode}
                  {project && <span className="text-mut"> · {project.name}</span>}
                </dd>
              </div>
            )}
            {agentFacts.map(({ key, label, value }) => (
              <div key={key} className="settings-row items-start">
                <dt className="settings-row-title w-24 shrink-0">{label}</dt>
                <dd className="flex-1 min-w-0 text-sm text-ink break-words" data-testid={`routine-facts-${key}`}>{value}</dd>
              </div>
            ))}
            <div className="settings-row items-start">
              <dt className="settings-row-title w-24 shrink-0">Task</dt>
              <dd className="flex-1 min-w-0"><ClampedText text={facts.task || 'No task instructions'} testId="routine-facts-task" /></dd>
            </div>
            <div className="settings-row items-start">
              <dt className="settings-row-title w-24 shrink-0">Schedule</dt>
              <dd className="flex-1 min-w-0">
                <p className="text-sm text-ink" data-testid="routine-facts-schedule">{facts.schedule}</p>
                {resting ? (
                  <>
                    <p className="settings-row-desc" data-testid="routine-facts-next-run">
                      Resting until {whenInside(resting.until, '—', { now, timeZone: row.details.timezone })}
                    </p>
                    {resting.reason && <p className="settings-row-desc break-words" data-testid="routine-facts-rest-reason">{resting.reason}</p>}
                  </>
                ) : row.enabled && row.next_run && (
                  <p className="settings-row-desc" data-testid="routine-facts-next-run">
                    Next run {whenInside(row.next_run, '—', { now, timeZone: row.details.timezone })}
                  </p>
                )}
              </dd>
            </div>
            {turnedOff && (
              <div className="settings-row items-start">
                <dt className="settings-row-title w-24 shrink-0">Turned off</dt>
                <dd className="flex-1 min-w-0" data-testid="routine-facts-turned-off">
                  <p className="text-sm text-ink">Turned off by {turnedOff.by}</p>
                  {turnedOff.reason && <p className="settings-row-desc break-words">{turnedOff.reason}</p>}
                </dd>
              </div>
            )}
            <div className="settings-row items-start">
              <dt className="settings-row-title w-24 shrink-0">Last run</dt>
              <dd className="flex-1 min-w-0 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <StateWord tone={result.tone} data-testid="routine-facts-last-result">
                  {reasonText ? `${result.label} · ${reasonText}` : result.label}
                </StateWord>
                {result.at && <span className="text-xs text-dim">{relTime(result.at)}</span>}
                {row.thread && host.environmentId && (
                  <button
                    type="button"
                    className="link-btn"
                    data-testid="routine-open-chat"
                    onClick={() => openEnvironmentInChat(host.environmentId, { label: host.label, threadId: row.thread })}
                  >
                    Open in Chat
                  </button>
                )}
              </dd>
            </div>
            {row.pendingProposals > 0 && (
              <div className="settings-row items-start">
                <dt className="settings-row-title w-24 shrink-0">Pending</dt>
                <dd className="flex-1 min-w-0 text-sm text-ink" data-testid="routine-facts-pending">
                  {row.pendingProposals === 1 ? '1 request waiting' : `${row.pendingProposals} requests waiting`}
                </dd>
              </div>
            )}
          </dl>
        </div>
      </div>
      </OtherTeams.Provider>
    </OtherPictures.Provider>
  )
}
