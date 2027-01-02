// Inbox 의 루틴 설정 요청(D894 · D900) - Chat 에서 에이전트가 청한 루틴 만들기·고치기를 Inbox 에서 검토하고 승인·거절한다.
// 값은 Chat 의 카드와 같은 `chatSetup`(lib/chatRoutine.js)으로 접고, 문구는 `ROUTINE_SETUP_COPY`(lib/routineSetup.js)로 맞춘다.
// 과제와 설정은 에이전트가 쓴 글이라 글로만 그린다(마크다운 · 링크 · HTML 없음).
// 승인 · 거절은 이 PC 의 브라우저 세션만 받는다. 보내는 동안 모든 단추와 선택칸을 잠그고, 409 면 서버 문장을 보이며 다시 읽는다.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api, computerApi } from '../../api.js'
import { awayDoorStatus, isOlderAway } from '../../features/chat/awayDoor.js'
import { canOpenInChatThread, openEnvironmentInChat, openInChat } from '../../features/engine-chat/engineStatus.js'
import { rememberRemoteTeamNames } from '../../features/workspace/facesThere.js'
import { dropAwayRoutine } from '../../lib/awayWaiting.js'
import { chatSetup } from '../../lib/chatRoutine.js'
import { agentNameOf, effortName } from '../../lib/chatStatus.js'
import { errorText } from '../../lib/errorText.js'
import { friendlyModelLabel } from '../../lib/format.js'
import { commitAgentRoutine, refreshInbox, useLiveProjects, useLiveRegistry, useLiveTeams } from '../../lib/liveData.js'
import { agentRoutineRows } from '../../lib/routinesCopy.js'
import { ROUTINE_SETUP_COPY, offeredChoice, partitionSetupFields, pendingChoiceFields, setupRequesterName } from '../../lib/routineSetup.js'
import { routineSetupRows } from '../../lib/waitingDecisions.js'
import { SkeletonLines } from '../Skeleton.jsx'
import { IconAlertCircle } from '../icons.jsx'
import { ApprovalActions, Button } from '../ui/index.js'
import ErrorNote, { DecisionError } from './ErrorNote.jsx'
import SenderFace, { AwayFace } from './SenderFace.jsx'

const NONE = Object.freeze([])

function buildSetupNames(roster, models, teams, projects) {
  const rosterList = Array.isArray(roster) ? roster : NONE
  const modelList = Array.isArray(models) ? models : NONE
  const agentOf = (agentId) => rosterList.find((agent) => agent && agent.id === agentId)
  const modelOf = (agentId, chat) => {
    const entry = modelList.find((model) => model && model.id === agentOf(agentId)?.engine?.model_id) || null
    return [chat.model && friendlyModelLabel(entry, chat.model), effortName(chat.effort)].filter(Boolean).join(' · ')
  }
  return {
    roster: rosterList,
    teams: Array.isArray(teams) ? teams : NONE,
    projects: Array.isArray(projects) ? projects : NONE,
    modelOf,
  }
}

function LongText({ text, className = '', testId }) {
  const [expandedFor, setExpandedFor] = useState(null)
  const [overflows, setOverflows] = useState(false)
  const ref = useRef(null)
  const expanded = expandedFor === text

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return undefined
    const measure = () => {
      if (!expanded) setOverflows(el.scrollHeight > el.clientHeight + 1)
    }
    measure()
    if (typeof ResizeObserver !== 'function') return undefined
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [text, expanded])

  return (
    <div className="min-w-0">
      <p ref={ref} data-testid={testId}
        className={`whitespace-pre-wrap break-words ${expanded ? '' : 'line-clamp-6'} ${className}`}>
        {text}
      </p>
      {(overflows || expanded) && (
        <button type="button" className="link-btn mt-1 text-xs" aria-expanded={expanded} data-testid="routine-task-toggle"
          onClick={() => setExpandedFor(expanded ? null : text)}>
          {expanded ? 'Show less' : 'Show all'}
        </button>
      )}
    </div>
  )
}

function SetupFieldValue({ field, review, closed, pendingChoice = false, disabled, onChoose }) {
  const label = ROUTINE_SETUP_COPY.fields[field.key] || field.key
  const choosable = field.key === 'permission' || field.key === 'time_limit'
  const choice = !closed && choosable ? review.choices?.[field.key] : null
  const changed = !review.create && field.before !== field.after

  if (choice || pendingChoice) {
    const currentLabel = field.after ?? ROUTINE_SETUP_COPY.removed
    const value = choice ? String(choice.value) : currentLabel
    const options = choice ? choice.options : [{ value, label: currentLabel }]
    return (
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0">
        {changed && (
          <>
            <span className="min-w-0 text-mut break-words">{field.before ?? ROUTINE_SETUP_COPY.none}</span>
            <span aria-hidden="true" className="text-mut">→</span>
          </>
        )}
        <select className="input w-auto max-w-full" aria-label={label} data-testid={`routine-choice-${field.key}`}
          value={value} disabled={disabled || !choice}
          onChange={(e) => choice && onChoose(field.key === 'time_limit' ? { runtime_seconds: Number(e.target.value) } : { permission: e.target.value })}>
          {options.map((option) => (
            <option key={String(option.value)} value={String(option.value)}>{option.label}</option>
          ))}
        </select>
      </div>
    )
  }

  if (field.key === 'task') {
    if (changed) {
      return (
        <div className="space-y-1.5 min-w-0">
          <div className="min-w-0 text-mut">
            <span className="sr-only">{ROUTINE_SETUP_COPY.before}: </span>
            <LongText text={field.before ?? ROUTINE_SETUP_COPY.none} testId="routine-field-task-before" />
          </div>
          <div className="flex items-start gap-1.5 min-w-0 text-ink">
            <span aria-hidden="true" className="shrink-0 text-mut">→</span>
            <span className="sr-only">{ROUTINE_SETUP_COPY.after}: </span>
            <LongText text={field.after ?? ROUTINE_SETUP_COPY.removed} testId="routine-field-task" />
          </div>
        </div>
      )
    }
    return <LongText text={field.after ?? ROUTINE_SETUP_COPY.removed} className="text-ink" testId="routine-field-task" />
  }

  // 고르개가 설 수 있는 칸은 상세에 choices 가 없어도 같은 높이를 유지해 단추가 밀리지 않게 한다.
  return (
    <div className={choosable
      ? 'flex flex-wrap items-center gap-x-2 gap-y-0.5 min-w-0 min-h-[var(--control-md)] whitespace-pre-wrap break-words'
      : 'flex flex-wrap items-baseline gap-x-2 gap-y-0.5 min-w-0 whitespace-pre-wrap break-words'}>
      {changed && (
        <>
          <span className="min-w-0 text-mut">{field.before ?? ROUTINE_SETUP_COPY.none}</span>
          <span aria-hidden="true" className="text-mut">→</span>
        </>
      )}
      <span className="min-w-0 text-ink">
        {field.raised
          ? <strong className="font-semibold text-head">{field.after ?? ROUTINE_SETUP_COPY.removed}</strong>
          : (field.after ?? ROUTINE_SETUP_COPY.removed)}
      </span>
    </div>
  )
}

function RoutineRequestCard({ doc, active, names, roster, away = null }) {
  const [detail, setDetail] = useState(null)
  const [awayInfo, setAwayInfo] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [picked, setPicked] = useState(undefined)
  const [picking, setPicking] = useState(false)
  const [choiceError, setChoiceError] = useState(null)
  const [closedState, setClosedState] = useState(null)
  const [busy, setBusy] = useState(null)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState(null)
  const lockedRef = useRef(false)
  const seqRef = useRef(0)
  const readFor = useRef(undefined)      // 상세를 읽은 때의 목록의 `mark` (다른 컴퓨터는 요청 id)
  const pickedRef = useRef(picked)
  pickedRef.current = picked

  const deviceId = away?.deviceId || null
  const computer = away?.computer || ''
  const environmentId = away?.environmentId || null

  const readRequest = useCallback(async (set) => {
    if (!deviceId) return { request: await api.setupRequest(doc.id, set), info: null }
    const found = await computerApi(deviceId).cards.setupRequest(doc.id, set)
    rememberRemoteTeamNames(deviceId, found?.teams)
    const info = {
      roster: Array.isArray(found?.agents) ? found.agents : NONE,
      names: buildSetupNames(found?.agents, found?.models, found?.teams, found?.projects),
    }
    return { request: found?.request || null, info }
  }, [deviceId, doc.id])

  const formatError = useCallback((err) => {
    if (deviceId && (isOlderAway(err) || typeof err?.code === 'string')) {
      return { line: awayDoorStatus(err, computer).line, detail: '' }
    }
    return errorText(err)
  }, [deviceId, computer])

  // 고른 선택이 그사이 막혔으면 원래 요청에서 아직 허용하는 값만 남겨 다시 읽는다.
  const loadDetail = useCallback(async (set) => {
    const seq = ++seqRef.current
    setLoadError(null)
    const applyNext = (next, nextSet, info) => {
      if (seq !== seqRef.current) return
      if (!next || next.state !== 'pending') {
        if (next?.state && next.state !== 'pending') setClosedState(next.state)
        if (deviceId) dropAwayRoutine(deviceId, doc.id)
        else refreshInbox(true).catch(() => {})
        return
      }
      if (info) setAwayInfo(info)
      setDetail(next)
      setPicked(nextSet)
    }
    try {
      const { request: next, info } = await readRequest(set)
      applyNext(next, set, info)
    } catch (err) {
      if (seq !== seqRef.current) return
      if (set && err?.status === 422) {
        try {
          const { request: base, info } = await readRequest()
          if (seq !== seqRef.current) return
          if (!base || base.state !== 'pending') {
            applyNext(base, undefined, info)
            return
          }
          const activeNames = info?.names || names
          const [afterRow] = agentRoutineRows([base.after])
          const [beforeRow] = base.before ? agentRoutineRows([base.before]) : [null]
          const baseReview = afterRow ? chatSetup(beforeRow || null, afterRow, Array.isArray(base.raises) ? base.raises : [], activeNames, base.problem ? null : base.choices) : null
          const keptEntries = Object.entries(set).filter(([key, value]) => offeredChoice(baseReview?.choices, key, value))
          if (keptEntries.length && keptEntries.length < Object.keys(set).length) {
            const kept = Object.fromEntries(keptEntries)
            const refined = await readRequest(kept)
            applyNext(refined.request, kept, refined.info)
          } else {
            applyNext(base, undefined, info)
          }
          return
        } catch { /* 직전에 본 값을 둔다 */ }
      }
      readFor.current = undefined        // 읽지 못했다 - 이 카드로 다시 올 때 또 읽는다
      if (deviceId) setLoadError(err)
    }
  }, [deviceId, doc.id, names, readRequest])

  // 목록의 `mark` 가 바뀔 때마다 한 번 읽는다. 상세가 목록보다 새로우면 다음 목록이 그 `mark` 를 들고 오므로 그때까지 되풀이해 묻지 않는다.
  // 고르는 동안에는 기다렸다가 고른 값으로 읽는다.
  const readKey = deviceId ? doc.id : doc.mark
  useEffect(() => {
    if (!active || closedState || picking || readFor.current === readKey) return
    readFor.current = readKey
    void loadDetail(pickedRef.current)
  }, [active, closedState, picking, readKey, loadDetail])

  const activeNames = awayInfo?.names || names
  const activeRoster = awayInfo?.roster || roster
  const view = detail || doc
  const problemText = view.problem ? errorText(Object.assign(new Error(view.problem), { status: 409 })).line : null
  const review = useMemo(() => {
    const [afterRow] = agentRoutineRows([view.after])
    if (!afterRow) return null
    const [beforeRow] = view.before ? agentRoutineRows([view.before]) : [null]
    return chatSetup(
      beforeRow || null,
      afterRow,
      Array.isArray(view.raises) ? view.raises : [],
      activeNames,
      problemText ? null : view.choices,
    )
  }, [view.before, view.after, view.raises, view.choices, activeNames, problemText])

  const closed = Boolean(closedState)
  const pendingChoices = useMemo(
    () => pendingChoiceFields(view, { loading: detail === null, closed, problem: Boolean(problemText) }),
    [view, detail, closed, problemText],
  )

  const requester = setupRequesterName(view, { agent: (id) => agentNameOf(activeRoster, id), lists: { roster: activeRoster } })
  const requesterLine = deviceId
    ? (requester ? `Requested by ${requester} · ${computer}` : `On ${computer}`)
    : (requester ? `Requested by ${requester}` : '')

  // 다른 컴퓨터의 대기 목록(`/waiting`)은 요약만 싣는다 - 상세(`GET setup-requests/{id}`)가 오기 전에는 카드 틀과 읽는 중 · 오류만 보인다
  if (!review) {
    if (!deviceId) return null
    return (
      <article className="card card-raised @container min-w-0 p-4 space-y-4 text-sm" data-testid="routine-request-card"
        data-request-id={doc.id} data-routine-id={doc.after.id} data-device-id={deviceId} aria-label={doc.name || doc.after.name || doc.after.id}>
        <header className="flex items-start gap-3 min-w-0">
          <AwayFace
            deviceId={deviceId}
            teamId={doc.after?.owner?.team_id || null}
            agentId={doc.after?.owner?.agent_id || null}
            size={32}
            active={active}
          />
          <div className="min-w-0 flex-1 space-y-0.5">
            <h3 className="text-base font-medium text-ink break-words" data-testid="routine-request-name">{doc.name || doc.after.name || doc.after.id}</h3>
            {requesterLine && <p className="text-xs text-mut break-words" data-testid="routine-request-by">{requesterLine}</p>}
          </div>
        </header>
        {loadError ? (
          <div className="space-y-2">
            <ErrorNote error={formatError(loadError)} testId="routine-request-error" textTestId="routine-request-error-text" />
            <Button variant="secondary" size="sm" onClick={() => { readFor.current = undefined; void loadDetail(pickedRef.current) }}>Retry</Button>
          </div>
        ) : <SkeletonLines rows={3} label="Loading routine request" />}
      </article>
    )
  }

  const { main, rest } = partitionSetupFields(review, pendingChoices)
  const warnings = Array.isArray(view.warnings) ? view.warnings.filter((line) => typeof line === 'string' && line.trim()) : NONE
  const sending = busy !== null || sent
  const canApprove = !sending && !picking && !closed && !problemText && typeof view.mark === 'string' && Boolean(view.mark)
  const canDecline = !sending && !picking && !closed
  const approveLabel = review.turnsOn ? ROUTINE_SETUP_COPY.approveOn : ROUTINE_SETUP_COPY.approve
  const openChatThread = () => {
    if (deviceId) {
      if (environmentId) openEnvironmentInChat(environmentId, { label: computer, threadId: view.thread_id })
    } else {
      openInChat(view.thread_id)
    }
  }
  const canOpenChat = canOpenInChatThread(view.thread_id) && (!deviceId || Boolean(environmentId))

  const choose = async (patch) => {
    if (sending || closed || problemText) return
    const nextSet = { ...(pickedRef.current || {}), ...patch }
    const seq = ++seqRef.current
    setPicking(true)
    setChoiceError(null)
    setError(null)
    try {
      const { request: next, info } = await readRequest(nextSet)
      if (seq !== seqRef.current) return
      if (!next || next.state !== 'pending') {
        if (next?.state && next.state !== 'pending') setClosedState(next.state)
        if (deviceId) dropAwayRoutine(deviceId, doc.id)
        else refreshInbox(true).catch(() => {})
      } else {
        if (info) setAwayInfo(info)
        setDetail(next)
        setPicked(nextSet)
      }
    } catch (err) {
      if (seq !== seqRef.current) return
      setChoiceError(formatError(err))
    } finally {
      setPicking(false)
    }
  }

  const decide = async (action) => {
    if (lockedRef.current || sent || picking || closed) return
    if (action === 'approve' && !canApprove) return
    lockedRef.current = true
    setBusy(action)
    setError(null)
    setChoiceError(null)
    try {
      if (deviceId) {
        const { cards } = computerApi(deviceId)
        if (action === 'approve') await cards.approveSetup(doc.id, view.mark, pickedRef.current)
        else await cards.declineSetup(doc.id)
        setSent(true)
        dropAwayRoutine(deviceId, doc.id)
      } else {
        const answer = action === 'approve'
          ? await api.approveSetup(doc.id, view.mark, pickedRef.current)
          : await api.declineSetup(doc.id)
        if (action === 'approve' && answer?.state === 'applied' && answer.after) {
          commitAgentRoutine(doc.after.id, answer.after).catch(() => {})
        }
        setSent(true)
        await refreshInbox(true)
      }
    } catch (err) {
      setError(formatError(err))
      if (!deviceId || (!isOlderAway(err) && typeof err?.code !== 'string')) {
        await loadDetail(pickedRef.current)
      }
      if (!deviceId) refreshInbox(true).catch(() => {})
    } finally {
      lockedRef.current = false
      setBusy(null)
    }
  }

  const owner = view.after?.owner
  const teamName = deviceId && owner?.team_id
    ? activeNames.teams.find((team) => team?.meta?.id === owner.team_id)?.meta?.name || ''
    : ''
  const face = deviceId ? (
    <AwayFace
      deviceId={deviceId}
      teamId={owner?.team_id || null}
      teamName={teamName}
      agentId={owner?.agent_id || null}
      roster={activeRoster}
      size={32}
      active={active}
    />
  ) : <SenderFace assignee={owner} rosterAgentId={owner?.agent_id} size={32} />

  return (
    <article className="card card-raised @container min-w-0 p-4 space-y-4 text-sm" data-testid="routine-request-card"
      data-request-id={doc.id} data-routine-id={doc.after.id} data-device-id={deviceId || undefined} aria-label={review.routine.name}>
      <header className="flex items-start gap-3 min-w-0">
        {face}
        <div className="min-w-0 flex-1 space-y-0.5">
          <h3 className="text-base font-medium text-ink break-words" data-testid="routine-request-name">{review.routine.name}</h3>
          {requesterLine && <p className="text-xs text-mut break-words" data-testid="routine-request-by">{requesterLine}</p>}
          {review.routine.when && <p className="text-xs text-mut break-words" data-testid="routine-request-when">{review.routine.when}</p>}
        </div>
      </header>

      {main.length > 0 && (
        <dl className="space-y-2.5 text-sm" data-testid="routine-request-fields">
          {main.map((field) => (
            <div key={field.key} data-testid="routine-request-field" data-field={field.key} data-raised={field.raised ? 'true' : undefined}
              className="grid min-w-0 grid-cols-1 @sm:grid-cols-[minmax(6rem,26%)_minmax(0,1fr)] gap-x-3 gap-y-1 items-start">
              <dt className="min-w-0 text-xs text-mut break-words pt-0.5">
                {ROUTINE_SETUP_COPY.fields[field.key] || field.key}
              </dt>
              <dd className="min-w-0 space-y-1 break-words">
                {field.raised && (
                  <p className="inline-flex items-center gap-1 text-xs font-medium text-warn" data-testid="routine-field-raised">
                    <IconAlertCircle size={12} className="shrink-0" />
                    <span>{ROUTINE_SETUP_COPY.raised}</span>
                  </p>
                )}
                <SetupFieldValue field={field} review={review} closed={closed} pendingChoice={pendingChoices.has(field.key)} disabled={sending || picking} onChoose={choose} />
              </dd>
            </div>
          ))}
        </dl>
      )}

      {warnings.length > 0 && (
        <ul className="space-y-1 text-xs text-mut" data-testid="routine-request-warnings">
          {warnings.map((line, index) => (
            <li key={`${index}:${line}`} className="flex items-start gap-1.5 min-w-0 break-words">
              <IconAlertCircle size={12} className="mt-0.5 shrink-0 text-warn" />
              <span className="min-w-0">{line}</span>
            </li>
          ))}
        </ul>
      )}

      {rest.length > 0 && (
        <details className="text-xs" data-testid="routine-all-settings">
          <summary className="cursor-pointer select-none text-mut hover:text-ink">All settings</summary>
          <dl className="mt-2 space-y-1.5">
            {rest.map((field) => (
              <div key={field.key} className="grid min-w-0 grid-cols-1 @sm:grid-cols-[minmax(6rem,26%)_minmax(0,1fr)] gap-x-3 gap-y-0.5">
                <dt className="min-w-0 text-mut break-words">{ROUTINE_SETUP_COPY.fields[field.key] || field.key}</dt>
                <dd className="min-w-0 text-ink whitespace-pre-wrap break-words" data-testid={`routine-setting-${field.key}`}>
                  {field.after ?? ROUTINE_SETUP_COPY.removed}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}

      {problemText && <ErrorNote error={{ line: problemText, detail: '' }} testId="routine-request-problem" textTestId="routine-request-problem-text" />}
      <ErrorNote error={choiceError} testId="routine-choice-error" textTestId="routine-choice-error-text" />
      <DecisionError error={error} testId="routine-request-error" textTestId="routine-request-error-text" />
      {sent && <p role="status" className="text-sm text-mut" data-testid="routine-request-sent">Decision sent.</p>}

      <ApprovalActions
        approve={{
          label: approveLabel,
          busyLabel: ROUTINE_SETUP_COPY.approving,
          busy: busy === 'approve',
          disabled: !canApprove,
          testId: 'routine-request-approve',
          onClick: () => decide('approve'),
        }}
        reject={{
          label: ROUTINE_SETUP_COPY.decline,
          busyLabel: ROUTINE_SETUP_COPY.declining,
          busy: busy === 'decline',
          disabled: !canDecline,
          testId: 'routine-request-decline',
          onClick: () => decide('decline'),
        }}>
        {canOpenChat && (
          <Button variant="ghost" disabled={sending} data-testid="routine-request-open-chat"
            onClick={openChatThread}>
            Open in Chat
          </Button>
        )}
      </ApprovalActions>
    </article>
  )
}

const EMPTY_NAMES = buildSetupNames(NONE, NONE, NONE, NONE)

/** 다른 컴퓨터의 루틴 설정 요청 카드(D918 · D919) - 승인 · 거절과 이름 조회가 모두 그 컴퓨터를 지난다 */
export function AwayRoutineRequests({ rows, active = true }) {
  if (!Array.isArray(rows) || !rows.length) return null
  return (
    <section aria-label="Routine requests" data-testid="inbox-routine-requests" className="space-y-3">
      {rows.map((entry) => (
        <RoutineRequestCard
          key={`${entry.deviceId}:${entry.doc.id}`}
          doc={entry.doc}
          active={active}
          names={EMPTY_NAMES}
          roster={NONE}
          away={{ deviceId: entry.deviceId, computer: entry.computer, environmentId: entry.environmentId }}
        />
      ))}
    </section>
  )
}

export default function RoutineRequests({ rows, error = null, active = true }) {
  const pending = routineSetupRows(rows)
  const hasTeam = pending.some((doc) => doc.after?.owner?.team_id || doc.before?.owner?.team_id)
  const hasProject = pending.some((doc) => doc.after?.project_id || doc.before?.project_id)
  const { roster, models } = useLiveRegistry()
  const { rows: teams } = useLiveTeams(active && hasTeam)
  const { projects } = useLiveProjects(active && hasProject)

  const names = useMemo(() => buildSetupNames(roster, models, teams, projects), [roster, models, teams, projects])

  if (!pending.length && !error) return null
  return (
    <section aria-label="Routine requests" data-testid="inbox-routine-requests" className="space-y-3">
      <ErrorNote error={error ? errorText(error, { doing: 'read routine requests' }) : null} textTestId="routine-requests-error" />
      {pending.map((doc) => (
        <RoutineRequestCard key={doc.id} doc={doc} active={active} names={names} roster={roster || NONE} />
      ))}
    </section>
  )
}
