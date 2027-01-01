// 실행 기록 탭 — 팀 실행 관전의 뒷면(M3-B, D108).
//
// 사이드바(목록 · 검색 · ⋯ 의 거름, D701 SplitView) · 캔버스(선택한 run): **타임라인**(에이전트별 스윔레인) → 캔버스(노드 상태 링) →
// 질문·최종 산출물·별점. 노드를 누르면 NodePanel(현재 업무 · 라이브 출력 · artifacts · 터미널).
// 이벤트의 원천은 `GET /api/runs/{id}/events`(events.ndjson, 끝난 run 도 읽힌다)이고,
// 재개해 라이브 추적 중이면 WS 이벤트(useRun)가 그 자리를 대신한다.
// 지금 도는 run(`GET /api/runs/active`)은 목록 위 `In progress` 띠에 뜨고, 열면 같은 이벤트 폴링으로 라이브 캔버스가
// 된다(구조는 `run_start` 이벤트에서).
// 캔버스 자리의 보기는 머리의 `Canvas | Swarm map | Sessions | Trace` 로 고른다(RunViews). Sessions 는 에이전트를 하나씩 대화로 읽는 보기다(components/session/, D790).
// 스웜(D765)이 든 run 은 스웜 지도(components/swarm/SwarmView)가 먼저 선다. 즉석 스웜은 목록 머리의 New swarm 이 시작한다(그 엔진이 없는 판에는 없다, D807).
// Trace 는 그 run 의 단계 시간표다(TraceTimeline, D588) — Chat 의 답 꼬리 Open in Runs 는 이 보기를 펼쳐 연다(D639, `initialRun.trace`).
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api.js'
import RepositoryWarnings from '../features/repository/RepositoryWarnings.jsx'
import ExecutionView, { EMPTY_ROSTER } from '../components/ExecutionView.jsx'
import NodePanel from '../components/NodePanel.jsx'
import AuditActivity from '../components/AuditActivity.jsx'
import ClampedText from '../components/ClampedText.jsx'
import { RunViews } from '../components/BuildProgress.jsx'
import RunSessions from '../components/session/RunSessions.jsx'
import RunTimeline from '../components/RunTimeline.jsx'
import RatingBar from '../components/RatingBar.jsx'
import NewSwarm from '../components/swarm/NewSwarm.jsx'
import SwarmView from '../components/swarm/SwarmView.jsx'
import Markdown from '../components/Markdown.jsx'
import TraceTimeline from '../components/TraceTimeline.jsx'
import { useRun } from '../lib/useRun.js'
import { EVENTS_BACKOFF_CAP_MS, EVENTS_POLL_MS, createResumeGuard, pullEventsBatch } from '../lib/runEvents.js'
import { liveRunUsageLimit, waitingNodes } from '../lib/liveState.js'
import {
  USAGE_LIMITED_STATUS,
  displayName,
  effectiveStatus,
  extractUsageLimit,
  fmtCost,
  fmtDuration,
  fmtWhen,
  humanizeId,
  relTime,
  resolveRunAccountEmail,
  statusLabel,
} from '../lib/format.js'
import { useFeature } from '../lib/features.js'
import { fullWhen } from '../lib/fullWhen.js'
import { answerIn, askedIn } from '../lib/routineReport.js'
import { deleteFailure, failure, interruptedLine, runFacts, runWording, teamLabel, totalsParts } from '../lib/runsCopy.js'
import { tokenText, unknownCalls, unresolvedList } from '../lib/runOutcome.js'
import { AD_HOC_SWARM, hasSwarm, swarmShare } from '../lib/swarm.js'
import { IconActivity, IconCheck, IconHistory, IconPlus, IconRefresh, IconTrash } from '../components/icons.jsx'
import RunningArc from '../components/RunningArc.jsx'
import StateWord from '../components/StateWord.jsx'
import { UsageLimitBadge } from '../components/AgentStatus.jsx'
import { UnresolvedChip, UnresolvedList } from '../components/UnresolvedNotice.jsx'
import RunWarnings from '../components/RunWarnings.jsx'
import ConductorRounds from '../components/ConductorRounds.jsx'
import ActivityIndicator from '../components/ActivityIndicator.jsx'
import EmptyState from '../components/EmptyState.jsx'
import SearchField from '../components/SearchField.jsx'
import { useAsk } from '../components/AskBox.jsx'
import ListRow from '../components/layout/ListRow.jsx'
import MoreButton from '../components/layout/MoreButton.jsx'
import NavRow from '../components/layout/NavRow.jsx'
import SplitNavHeader from '../components/layout/SplitNavHeader.jsx'
import SplitView from '../components/layout/SplitView.jsx'
import { SkeletonLines } from '../components/Skeleton.jsx'
import OpenInboxLink from '../components/inbox/OpenInboxLink.jsx'
import { stateTone } from '../lib/statusStyle.js'
import { refreshActivity, refreshRegistry, useLiveRegistry, useLiveRuns } from '../lib/liveData.js'
import { lastSeen, onForgetLastSeen } from '../lib/lastSeen.js'
import Notice from '../components/Notice.jsx'
import ErrorState from '../components/ui/ErrorState.jsx'

/** 끝난 run 의 상태 낱말 - 도는 중에 Nabla 가 꺼져 닫힌 run 은 사람이 멈춘 run 과 다른 낱말이다 */
const endWord = (run) => (run.recovered && effectiveStatus(run) === 'stopped' ? 'Interrupted' : statusLabel(effectiveStatus(run)))

// run 상태 한 낱말(D786). 옛 `[Completed]` 대괄호 표기를 대신한다(D118).
// 사용량 한도 실패(`usage_limited`)는 일반 Error/Failed 대신 전용 배지·이메일·리셋 시각을 그린다.
const RunStatus = ({ status, run = null, roster = EMPTY_ROSTER, usageLimit = undefined, waiting = false }) => {
  const email = run ? resolveRunAccountEmail(run, roster) : null
  const ul = usageLimit !== undefined
    ? usageLimit
    : (run ? extractUsageLimit(run, email) : (status === USAGE_LIMITED_STATUS ? { status: USAGE_LIMITED_STATUS } : null))
  if (ul) return <UsageLimitBadge usageLimit={ul} email={email} />
  const eff = waiting && status === 'running' ? 'waiting' : usageLimit !== undefined
    ? (run?.status_detail || run?.status || run?.state || status)
    : (run ? effectiveStatus(run) : status)
  if (run?.recovered && eff === 'stopped') return <StateWord tone="warn" className="text-sm font-medium" data-status={eff}>Interrupted</StateWord>
  return (
    <StateWord tone={stateTone(eff)} className="text-sm font-medium" data-status={eff}>{statusLabel(eff)}</StateWord>
  )
}
// 기동 복구가 닫은 run(서버 2차 감사 V2-S-3) — 도는 중에 서버 프로세스가 죽어 run.json 을 못 쓴 run 을 다음 기동이 stopped 로
// 종결하고 `recovered` 를 단다. 예전엔 목록에 "In progress" 도 기록도 없이 사라졌고 재개가 404 였다. 이제 Resume 이 된다.
// 화면은 상태 자리에 `Interrupted`(UI8 S66) 한 낱말만 쓴다 - 사람이 멈춘 `Stopped` 와 다른 일이고, 둘을 나란히 두면 같은 말이 두 번이다.
// 무엇이 다시 도는지는 상세의 한 줄(`interruptedLine`)이, 서버 문구(`recovered.note` — 파일 이름이 든다)는 접힌 Technical details 가 말한다.
const RecoveredChip = () => (
  <span className="text-warn whitespace-nowrap" data-testid="recovered-chip">Interrupted</span>
)

// 상세의 접힌 Technical details 한 줄 — 값이 비면 스스로 숨는다
const Fact = ({ k, v, mono = true }) => (v ? (
  <div className="flex gap-3 items-baseline">
    <span className="w-28 shrink-0 text-dim">{k}</span>
    <span className={`min-w-0 break-words text-mut ${mono ? 'font-mono' : ''}`}>{v}</span>
  </div>
) : null)
function RunsError({ error, onRetry, testId, className }) {
  return (
    <Notice tone="err" testId={testId} detailsTestId={`${testId}-details`} className={className} action={{ label: 'Retry', onClick: onRetry }}
      title={error.cost ? <>{error.line}<OpenInboxLink className="ml-2" /></> : error.line} detail={error.detail} />
  )
}

const PAGE = 100
const TERMINAL = ['done', 'failed', 'usage_limited', 'error', 'aborted_budget', 'verification_failed', 'timeout', 'stopped']

// 이벤트 로그를 커서로 끝까지 읽는다 — 살아 있으면 1.5초마다 이어 읽는다.
// 읽기가 실패하면 간격을 늘려 다시 읽고(상주 재시작·잠깐의 끊김), 연달아 RETRY_LIMIT 번 실패하면 멈추고 `stalled` 로
// 알린다(D118 감사 F-7). 옛 코드는 첫 실패에서 조용히 멈춰, 라이브 캔버스가 오류 표시 없이 영원히 running 으로 남았다.
// `nonce` 가 바뀌면 처음부터 다시 읽는다(화면의 Retry).
const RETRY_LIMIT = 5
const IDLE_EVENTS = { id: null, events: [], done: true, stalled: false }
function useRunEvents(runId, enabled, nonce = 0) {
  const [state, setState] = useState(IDLE_EVENTS)
  const cursorRef = useRef(0)
  useEffect(() => {
    if (!enabled || !runId) { setState(IDLE_EVENTS); return undefined }
    let alive = true
    let timer = null
    let failures = 0
    cursorRef.current = 0
    setState({ id: runId, events: [], done: false, stalled: false })
    const pull = async () => {
      if (!alive) return
      let nextDelayMs = null
      try {
        // 실행 종료(`done`)와 페이지 소진(`has_more`)을 분리한다(UI-1) — 끝난 run 도 2,000건 넘는 로그를 끝까지 읽는다
        const result = await pullEventsBatch({
          fetchPage: (since) => api.runEvents(runId, since),
          cursor: cursorRef.current,
          isAlive: () => alive,
        })
        if (result.aborted || !alive) return
        // 묶음 전체가 성공해야 커서도 함께 옮긴다. 중간 오류는 같은 시작점에서 다시 읽는다.
        cursorRef.current = result.cursor
        failures = 0
        setState((s) => s.id === runId ? {
          ...s,
          events: result.chunks.length ? s.events.concat(...result.chunks) : s.events,
          done: result.streamDone,
        } : s)
        nextDelayMs = result.nextDelayMs
      } catch {
        if (!alive) return
        failures += 1
        if (failures >= RETRY_LIMIT) { setState((s) => (s.id === runId ? { ...s, stalled: true } : s)); return }
        nextDelayMs = Math.min(EVENTS_POLL_MS * 2 ** failures, EVENTS_BACKOFF_CAP_MS)
      }
      if (nextDelayMs !== null && alive) timer = setTimeout(pull, nextDelayMs)
    }
    pull()
    return () => { alive = false; clearTimeout(timer) }
  }, [runId, enabled, nonce])
  return state
}

// 결과를 쓰기 전에 읽을 것들 - 캔버스에서도 대화에서도 아래에 선다. 할 말이 없으면 아무것도 그리지 않는다
function RunNotes({ run, limit, swarm, failure }) {
  return (
    <>
      {/* 사용량 한도 — 배지가 말하고, 서버가 준 원문(`reason`)은 아래 Technical details 에 있다 */}
      {limit && <Notice tone="warn" testId="run-usage-limit" className="mb-3" title={limit} />}
      {/* 왜 실패했나 한 줄 - 서버가 짓고 Tasks 의 상세도 같은 줄을 쓴다. 한도는 위의 배지가 말했다 */}
      {!limit && failure && <ErrorState title={failure} testId="run-failure" className="mb-3" />}
      {/* 검증을 못 넘긴 채 끝난 run(V2-F-2). 상태는 verification_failed 다(D410) */}
      <UnresolvedList items={unresolvedList(run)} className="mb-3" />
      {/* 건너뛴 기억 단계(D470) — 그 노드는 세션 시작의 기억 꾸러미를 받지 못했다. run.json 의 `warnings` */}
      <RunWarnings run={run} className="mb-3" />
      {/* 동적 팀(D644) — 지휘자가 회차마다 고른 패턴과 멤버. 고정 팀 · 옛 run 이면 그리지 않는다 */}
      <ConductorRounds run={run} className="mb-3" />
      {/* 기동 복구가 닫은 run — 왜 끊겼고 Resume 이 무엇을 하는지 한 줄(V2-S-3). 서버 문구(`recovered.note`)는 아래 Technical details 에 있다 */}
      {run.recovered && <Notice tone="warn" testId="recovered-note" className="mb-3" title={interruptedLine(run, { swarm })} />}
    </>
  )
}

export default function Runs({ active = true, initialRun = null, newSwarmRequest = 0, teamId = null, teamName = '', onOpenTeam = null }) {
  const [view, setView] = useState('history')
  // App 의 딥링크와 Activity 의 Open run 이 같은 seq 를 만들면 RunHistory 가 새 요청을 못 본다 — seq 는 여기서 하나로 센다.
  const seq = useRef(0)
  const appSeq = useRef(initialRun?.seq)
  const [focus, setFocus] = useState(() => (initialRun?.id ? { id: initialRun.id, seq: 0, trace: !!initialRun.trace } : null))
  useEffect(() => {
    if (!initialRun?.id || initialRun.seq === appSeq.current) return
    appSeq.current = initialRun.seq
    setView('history'); setFocus({ id: initialRun.id, seq: ++seq.current, trace: !!initialRun.trace })
  }, [initialRun?.seq])
  const openRun = (id) => { setFocus({ id, seq: ++seq.current }); setView('history') }
  // 사이드바(목록) · 캔버스(고른 run · Activity)는 RunHistory 하나가 그린다(D701 · SplitView). 팀 안의 기록(`teamId`)에는 보기 고르기가 없다
  return <RunHistory active={active} initialRun={focus} newSwarmRequest={newSwarmRequest} teamId={teamId} teamName={teamName} onOpenTeam={onOpenTeam}
    view={teamId ? 'history' : view} onView={teamId ? null : setView} onOpenRun={openRun} />
}

function RunHistory({ active = true, initialRun = null, newSwarmRequest = 0, teamId = null, teamName = '', onOpenTeam = null, view = 'history', onView = null, onOpenRun = null }) {
  const runsKey = `runs:list:${teamId || 'all'}`
  const [runs, setRuns] = useState(() => (lastSeen.has(runsKey) ? lastSeen.peek(runsKey) : null)) // null=로딩
  const [summary, setSummary] = useState(() => (!teamId && lastSeen.has('runs:summary') ? lastSeen.peek('runs:summary') : null))
  const [loadErr, setLoadErr] = useState(null)
  const [sel, setSel] = useState(null)
  const [node, setNode] = useState(null)
  const [q, setQ] = useState('')            // 질문/구조 텍스트 검색(감사 R3)
  const [fStatus, setFStatus] = useState('')
  const [fStruct, setFStruct] = useState('')
  const [shown, setShown] = useState(PAGE)
  const live = useRun()                      // 'Resume' 라이브 추적 (Chat 과 동일 훅)
  const [liveFor, setLiveFor] = useState(null) // 어느 run 을 재개해 추적 중인지 (원본 run_id)
  const { askConfirm, askEl } = useAsk()       // 기록 지우기의 확인 창(D701 - 옛 판은 줄 안의 Delete · Keep 이었다)
  const [pane, setPane] = useState(() => (initialRun?.id ? 'detail' : 'list'))   // 좁은 창(900px 아래)에서 보이는 칸
  // 캔버스 타일의 얼굴·캡션(S1 carry, S3)과 지금 도는 run(`/api/runs/active`)은 공용 저장소 한 벌(lib/liveData.js) —
  // 옛 판은 여기서 따로 3초 폴링했다(App·Chat 의 것과 겹쳐 같은 요청이 3초에 서너 번, D118 감사 F-13).
  const liveReg = useLiveRegistry()
  const roster = liveReg.roster || EMPTY_ROSTER
  const liveRuns = useLiveRuns(active)
  // 캔버스 자리에 고른 보기 - map(스웜 지도, D765) · sessions(에이전트 하나씩의 대화, D790) · trace(단계 시간표, D588 · D639) · canvas. null 이면 저절로다: 스웜이 든 run 은 지도, 그 밖은 캔버스
  const [picked, setPicked] = useState(null)
  const swarmOn = useFeature('swarm')
  const [newSwarm, setNewSwarm] = useState(false)
  const seenNewSwarm = useRef(0)                        // ⌘K 의 New swarm - 숫자가 오를 때마다 한 번 연다
  useEffect(() => {
    if (!newSwarmRequest || newSwarmRequest === seenNewSwarm.current) return
    seenNewSwarm.current = newSwarmRequest
    setNewSwarm(true)
  }, [newSwarmRequest])
  const [missing, setMissing] = useState(null)          // 열려던 run 의 기록이 없다(404) — 그 id. 빈 상세 대신 그렇다고 말한다
  const [openingId, setOpeningId] = useState(null)      // 다른 run 을 읽는 중 — 앞 run 의 상세 · 삭제 메뉴를 잠깐 남기지 않는다
  const [stopping, setStopping] = useState(null)        // 멈춤을 보낸 run id — 응답이 올 때까지 단추를 잠근다
  const [, setResumeTick] = useState(0)                 // 재개 요청 진행 중 상태 갱신(UI-2)
  const resumeGuardRef = useRef(null)
  if (!resumeGuardRef.current) resumeGuardRef.current = createResumeGuard()
  const mountedRef = useRef(true)
  const openSeq = useRef(0)
  const selIdRef = useRef(null)
  selIdRef.current = sel?.run_id || null

  // 저장소가 비워지면(로그아웃 · 사용자 전환) 기억해 둔 목록도 즉시 비운다(D927)
  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) {
      setRuns(null)
      setSummary(null)
    }
  }), [])

  // 오류는 `{ line, detail, cost, retryOpen? }` — 한 줄은 공용 errorText, 서버 원문은 접힌 Details, 비용 승인 대기(cost)는 Inbox 단추(S74)
  const load = (force = true) => {
    setLoadErr(null)
    lastSeen.read(runsKey, () => api.runs(teamId ? { structureId: teamId } : undefined), { scopes: ['local'], force })
      .then((rows) => { if (mountedRef.current) setRuns(rows) })
      .catch((e) => { if (mountedRef.current) { setLoadErr(failure(e, 'load the runs')); setRuns((r) => r || []) } })
    if (!teamId) {
      lastSeen.read('runs:summary', () => api.runsSummary(), { scopes: ['local'], force })
        .then((doc) => { if (mountedRef.current) setSummary(doc) })
        .catch(() => {})
    }
    refreshActivity()
  }
  useEffect(() => { if (active) load(false) }, [active, runsKey])  // 탭 진입 시 기억한 목록을 세운 뒤 새로고침(D927)
  useEffect(() => { if (active) refreshRegistry().catch(() => {}) }, [active])
  // keepView: 같은 run 을 **다시** 읽는 경우(완료 직후 확정 기록 회수)다 — 읽던 상세를 비우지 않는다. 고른 보기는 run 을 바꿔도 그대로다(run 마다 같은 자리를 견주어 본다).
  // trace: 그 run 의 Trace 를 펼쳐 연다(Chat 의 Open in Runs).
  const open = (id, { keepView = false, trace = false } = {}) => {
    const seq = ++openSeq.current
    setNode(null)
    if (!keepView) {
      setSel((s) => (s?.run_id === id ? s : null))
      setOpeningId(id)
    }
    if (trace) setPicked('trace')
    setLoadErr(null)
    setMissing(null)
    api.run(id).then((run) => {
      if (seq === openSeq.current) { setSel(run); setOpeningId(null) }
    }).catch((e) => {
      if (seq !== openSeq.current) return
      setOpeningId(null)
      // 열려던 run 을 못 열었다. 기록이 없으면(404) 같은 id 라도 선택을 비우고 상세 자리가 그렇다고 말한다 — 지워진 run 의 옛 상세 · Trace 를 남기지 않는다
      // (교차 검토 1차 P2). 다시 해 볼 수 있는 실패만 같은 run 의 상세를 그대로 두고, 다른 run 이 골라져 있었으면 비운다(다른 run 을 보는 줄 모르고 읽지 않게).
      // 그 실패는 목록 위 오류 줄이 말한다. run 은 팀 이름과 시각으로 부른다 — id 는 Details 에만
      if (e?.status === 404) {
        setSel(null)
        setMissing(id)
        return
      }
      setSel((s) => (s?.run_id === id ? s : null))
      setLoadErr({ ...failure(e, `open ${runWording((runs || []).find((r) => r.run_id === id), displayName)}`), retryOpen: { id, trace } })
    })
  }
  const retryError = () => {
    if (loadErr?.retryOpen) { open(loadErr.retryOpen.id, { trace: loadErr.retryOpen.trace }); setPane('detail') }
    else load()
  }
  useEffect(() => {
    mountedRef.current = true
    return () => { mountedRef.current = false; openSeq.current += 1; resumeGuardRef.current.clear() }
  }, [])

  // 채팅·Build 'Open in Runs' 딥링크(감사 R2) — Chat 의 답 꼬리는 그 run 의 Trace 를 펼쳐 연다(D639)
  useEffect(() => {
    if (initialRun?.id) { load(); open(initialRun.id, { trace: !!initialRun.trace }); setPane('detail') }
  }, [initialRun?.seq])  // eslint-disable-line

  // 중단/실패 실행을 체크포인트에서 재개 → 그 자리에서 라이브 추적
  // 응답 대기 중의 연속 클릭은 ref 가드로 동기로 막고, 재개 의도마다 고유한 request_id 를 싣는다(UI-2).
  const resume = async () => {
    const targetId = sel?.run_id
    if (!targetId) return
    const requestId = resumeGuardRef.current.begin(targetId)
    if (!requestId) return
    setResumeTick((n) => n + 1)
    setLoadErr(null)
    try {
      const r = await api.resumeRun(targetId, requestId)
      if (!mountedRef.current) return
      if (selIdRef.current === targetId) {
        setLiveFor(targetId)
        live.attach(r.run_id)
      } else {
        load()
      }
    } catch (e) {
      if (mountedRef.current) setLoadErr(failure(e, 'resume the run'))
    } finally {
      resumeGuardRef.current.finish(targetId, requestId)
      if (mountedRef.current) setResumeTick((n) => n + 1)
    }
  }

  // 재개 실행이 terminal 이 되면 목록 갱신 + 그 run 선택
  useEffect(() => {
    if (!live.runId || !liveFor) return
    if (TERMINAL.includes(live.status)) {
      const id = live.runId
      setLiveFor(null)
      live.reset()
      load()
      open(id)
    }
  }, [live.status])  // eslint-disable-line

  const del = async (id) => {
    try {
      await api.deleteRun(id)
      if (selIdRef.current === id) { setSel(null); setNode(null); setPicked(null); setPane('list') }
      load()
    } catch (err) { setLoadErr(deleteFailure(err, 'delete the run')) }
  }
  const askDelete = async (r) => {
    if (await askConfirm('Delete this run record?', { hint: runWording(r, displayName), confirmLabel: 'Delete record', danger: true })) del(r.run_id)
  }

  // 팀 거르기의 항목 — 값은 id, 라벨은 행이 든 팀 이름(없으면 id). 같은 id 의 이름이 run 마다 다르면(이름을 바꾼 팀) 가장 최근 것
  const structNames = useMemo(() => {
    const names = {}
    for (const r of runs || []) if (r.structure_id && !names[r.structure_id] && r.structure_name) names[r.structure_id] = displayName(r.structure_name)
    // 이름이 없는 옛 기록만 있는 팀은 id 를 사람 글자로 푼 것(`docs_review` -> `Docs Review`)
    for (const r of runs || []) if (r.structure_id && !names[r.structure_id]) names[r.structure_id] = teamLabel(r, displayName)
    return names
  }, [runs])
  const structOptions = useMemo(
    () => [...new Set((runs || []).map((r) => r.structure_id).filter(Boolean))]
      .sort((a, b) => (structNames[a] || a).localeCompare(structNames[b] || b)),
    [runs, structNames])
  // ExecutionView selectedIds 는 배열 — 인라인 [] 은 매 렌더 새 identity(무한 루프)라 메모.
  const nodeSel = useMemo(() => (node ? [node] : []), [node])
  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase()
    return (runs || []).filter((r) => {
      if (fStatus && r.status !== fStatus && effectiveStatus(r) !== fStatus) return false
      if ((teamId || fStruct) && r.structure_id !== (teamId || fStruct)) return false
      if (needle && ![r.query, r.structure_name, r.structure_id, r.run_id]
        .some((t) => (t || '').toLowerCase().includes(needle))) return false
      return true
    })
  }, [runs, q, fStatus, fStruct, teamId])
  const filteredLive = liveRuns.filter((r) => {
    if ((teamId || fStruct) && r.structure_id !== (teamId || fStruct)) return false
    if (fStatus) return false
    const needle = q.trim().toLowerCase()
    return !needle || [r.query, r.structure_name, r.structure_id, r.run_id]
      .some((value) => (value || '').toLowerCase().includes(needle))
  })
  useEffect(() => { setShown(PAGE) }, [q, fStatus, fStruct])

  // 지금 보고 있는 run 을 재개해 라이브 추적 중인가
  const resumingThis = !!(liveFor && sel?.run_id === liveFor && live.runId)
  // 저장된 이벤트 로그 — 라이브 추적 중이 아닐 때만 읽는다(그때는 WS 가 정본)
  const [eventsNonce, setEventsNonce] = useState(0)
  const logged = useRunEvents(sel?.run_id, !!sel && !resumingThis, eventsNonce)
  const events = resumingThis ? live.events : (logged.id === sel?.run_id ? logged.events : [])
  const stalled = !resumingThis && logged.id === sel?.run_id && logged.stalled
  const isLive = resumingThis || (!!sel && !logged.done && !stalled)
  const runIdForPanel = resumingThis ? live.runId : sel?.run_id
  // 진행 중인 run 은 `GET /api/runs/{id}` 가 `structure` 를 따로 안 준다 — run_start 이벤트에 실려 온다.
  // ⚠️ 그 구조를 든 것은 **핸들 응답의 events**(`sel.events`)뿐이다. `/events` 의 ndjson 은 run_start 에
  //    structure 를 안 적는다(실측 2026-09-04: keys = event·mode·node_states·run_id·ts) — 매 run 마다 팀
  //    전문을 로그에 박지 않으려는 것이고 불변식 5(runs/ 재작성 금지) 때문에 거기 더하지도 않는다.
  //    그래서 핸들 → 폴링 순으로 본다.
  const struct = sel?.structure
    || (sel?.events || []).find((e) => e.event === 'run_start')?.structure
    || events.find((e) => e.event === 'run_start')?.structure
    || null
  const activeDetail = resumingThis ? (live.runDetail || { status: 'running' }) : sel
  // 스웜이 든 run 이면 캔버스 자리에 지도가 선다(D765) — 조각마다의 세션은 팀 그래프에 없으므로 노드 패널 · 스윔레인도 지도가 대신한다
  const swarmRun = useMemo(() => !!sel && hasSwarm(struct, activeDetail, events), [sel, struct, activeDetail, events])
  const waitsForYou = useMemo(() => (resumingThis || isLive) && waitingNodes(events).length > 0, [resumingThis, isLive, events])
  const views = ['canvas', ...(swarmRun ? ['map'] : []), ...(struct ? ['sessions'] : []), 'trace']
  const look = views.includes(picked) ? picked : swarmRun ? 'map' : 'canvas'
  const mapShown = look === 'map'
  const sessionsShown = look === 'sessions'
  const selEmail = activeDetail ? resolveRunAccountEmail(activeDetail, roster) : null
  const selUsageLimit = useMemo(
    () => liveRunUsageLimit(activeDetail, events, selEmail),
    [activeDetail, events, selEmail],
  )
  // 이벤트 로그가 끝(done)에 닿았는데 아직 '진행 중' 응답을 쥐고 있으면 확정 기록을 다시 읽는다
  useEffect(() => {
    if (sel && sel.status === 'running' && !sel.structure && logged.id === sel.run_id && logged.done) { open(sel.run_id, { keepView: true }); load() }
  }, [logged.done])  // eslint-disable-line react-hooks/exhaustive-deps

  // 지금 도는 run(In progress 띠에서 연 것)을 멈춘다 — 재개해 붙은 run 은 live.stop 이 맡는다. 서버가 다음 모델 호출 직전에
  // 멈추고, 이벤트 로그가 끝에 닿으면 위 effect 가 확정 기록(stopped)을 다시 읽는다. 실패는 위 오류 줄로.
  const stopLive = async () => {
    if (!sel || stopping === sel.run_id) return
    const id = sel.run_id
    setStopping(id)
    try { await api.stopRun(id) } catch (e) { setLoadErr(failure(e, 'stop the run')) } finally { setStopping(null) }
  }
  const stopResumed = async () => {
    const err = await live.stop()
    if (err) setLoadErr(failure(err, 'stop the run'))
  }

  // 머리의 이름은 팀 이름(없으면 id 를 사람 글자로 푼 것)이고 합계는 두 줄 글이다
  const headTitle = teamId ? (teamName || humanizeId(teamId)) : 'Runs'
  const totals = totalsParts(summary)
  // 재개한 run 이면 앞선 run 의 시작 시각 — 칩 툴팁이 id 대신 시각으로 말한다(목록에 없으면 빈 글)
  const resumedWhen = sel?.resumed_from ? fmtWhen((runs || []).find((r) => r.run_id === sel.resumed_from)?.timestamp) : ''

  const pick = (id) => { onView?.('history'); open(id); setPane('detail') }
  const statusName = fStatus ? statusLabel(fStatus) : ''
  const teamFilterName = fStruct ? (structNames[fStruct] || humanizeId(fStruct)) : ''
  const check = (on) => (on ? IconCheck : undefined)
  // 거름은 사이드바 머리의 ⋯ 안이다(D701 - 옛 판은 목록 위의 셀렉트 둘이었다). 고른 거름은 검색 칸 아래 한 줄이 말하고 `Clear` 로 푼다
  const filterMenu = [
    { type: 'label', label: 'Status' },
    { id: 'status-all', label: 'All statuses', icon: check(!fStatus), onSelect: () => setFStatus('') },
    ...['completed', 'failed', 'verification_failed', 'usage_limited', 'stopped', 'aborted_budget'].map((st) => (
      { id: `status-${st}`, label: statusLabel(st), icon: check(fStatus === st), onSelect: () => setFStatus(st) })),
    ...(!teamId && structOptions.length ? [
      { type: 'sep' }, { type: 'label', label: 'Team' },
      { id: 'team-all', label: 'All teams', icon: check(!fStruct), onSelect: () => setFStruct('') },
      ...structOptions.map((id) => ({ id: `team-${id}`, label: structNames[id] || humanizeId(id), icon: check(fStruct === id), onSelect: () => setFStruct(id) })),
    ] : []),
  ]
  // 줄의 둘째 줄 - 팀의 이름과, 오른쪽 끝에 사람이 봐야 할 표지 낱말 하나(복구로 닫힌 run · 검증을 못 넘긴 run)와 흐린 시각이다. 첫 줄은 물음이 다 쓴다.
  // 호출 · 토큰 · 돈은 시각의 툴팁에 있다(D701 → D769). 잘 끝난 run 은 시각만 보이고 `Completed` 는 숨은 글로 남는다(찾기 · 스크린리더)
  const rowFacts = (r) => {
    const status = effectiveStatus(r)
    const cut = !!r.recovered && status === 'stopped'
    const team = teamLabel(r, displayName)
    const when = <span data-testid="run-row-when" title={runFacts(r)}>{relTime(r.timestamp)}</span>
    return (
      <span className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate" title={teamId ? undefined : team}>{teamId ? when : team}</span>
        <span className="list-row-trail inline-flex items-center gap-2">
          {cut ? <RecoveredChip /> : status === 'completed' ? <span className="sr-only">{statusLabel('completed')}</span> : <StateWord tone={stateTone(status)}>{statusLabel(status)}</StateWord>}
          {!cut && r.unresolved > 0 && (
            <span className="text-warn" data-testid="unresolved-chip" title={`${r.unresolved} check${r.unresolved === 1 ? '' : 's'} ended unresolved — open the run for details`}>Unresolved {r.unresolved}</span>
          )}
          {!teamId && when}
        </span>
      </span>
    )
  }

  const nav = (
    <>
      <SplitNavHeader title={headTitle} menu={filterMenu} menuLabel="Filter runs" menuTestId="runs-filter-menu"
        actions={[...(teamId || !swarmOn ? [] : [{ id: 'new-swarm', label: 'New swarm', icon: IconPlus, onClick: () => setNewSwarm(true), testId: 'runs-new-swarm' }]),
          { id: 'refresh', label: 'Refresh runs', icon: IconRefresh, onClick: load, testId: 'runs-refresh' }]} />
      <div className="split-nav-search">
        <SearchField value={q} onChange={setQ} label="Search runs" placeholder="Search runs" />
      </div>
      {(fStatus || fStruct) && (
        <p className="flex items-center gap-1.5 px-3.5 pb-2 text-xs text-mut" data-testid="runs-filter-line">
          <span className="min-w-0 truncate">Showing {[statusName, teamFilterName].filter(Boolean).join(' · ')}</span>
          <button type="button" className="link-btn shrink-0" onClick={() => { setFStatus(''); setFStruct('') }}>Clear</button>
        </p>
      )}
      {loadErr && (
        <RunsError error={loadErr} onRetry={retryError} testId="runs-error" className="mx-2 mb-2" />
      )}
      <div className="split-nav-body" data-testid="runs-list">
        {onView && (
          <nav aria-label="Runs views" className="flex flex-col gap-0.5 pb-1">
            <NavRow icon={IconHistory} label="History" current={view === 'history'} onClick={() => { onView('history'); setPane('detail') }} testId="runs-view-history" />
            <NavRow icon={IconActivity} label="Activity" current={view === 'activity'} onClick={() => { onView('activity'); setPane('detail') }} testId="runs-view-activity" />
          </nav>
        )}
        {filteredLive.length > 0 && (
          <div className="flex flex-col gap-0.5" data-testid="live-runs">
            <div className="group-label">In progress</div>
            {filteredLive.map((r) => (
              <div key={r.run_id} data-run-id={r.run_id} data-testid="live-run-row">
                <ListRow title={r.query || teamLabel(r, displayName) || 'Run'}
                  meta={r.query && !teamId ? teamLabel(r, displayName) : ''} trail={<span className="inline-flex items-center gap-1.5 tabular-nums"><RunningArc label="Running" />{swarmShare(r.swarms) || (r.elapsed != null ? fmtDuration(r.elapsed * 1000) : null)}</span>}
                  current={view === 'history' && sel?.run_id === r.run_id} onClick={() => pick(r.run_id)} titleAttr="Watch this run live" />
              </div>
            ))}
          </div>
        )}
        {filteredLive.length > 0 && filtered.length > 0 && <div className="group-label">Earlier</div>}
        {filtered.slice(0, shown).map((r) => (
          <div key={r.run_id} data-testid="run-row" data-run-id={r.run_id} data-status={effectiveStatus(r)}>
            <ListRow title={r.query || '—'} titleAttr={`${r.query || ''}${r.query ? ' · ' : ''}${fullWhen(r.timestamp)}`} meta={rowFacts(r)}
              current={view === 'history' && sel?.run_id === r.run_id} onClick={() => pick(r.run_id)} menuLabel="Run actions"
              menuItems={[{ id: 'delete', label: 'Delete record', icon: IconTrash, danger: true, onSelect: () => askDelete(r) }]} />
          </div>
        ))}
        {runs === null && !loadErr && <SkeletonLines rows={5} className="px-2.5 py-2" label="Loading runs" testId="runs-loading" />}
        {runs !== null && filtered.length === 0 && filteredLive.length === 0 && (
          <p className="px-2.5 py-6 text-center text-xs text-dim" data-testid="runs-empty">
            {runs.length === 0 ? (teamId ? 'No runs for this team yet' : 'No runs yet') : 'No results'}
          </p>
        )}
        {filtered.length > shown && (
          <div className="px-2.5 py-2">
            <button onClick={() => setShown((n) => n + PAGE)} className="btn-secondary btn-sm w-full">
              Show more ({filtered.length - shown} left)
            </button>
          </div>
        )}
      </div>
      {/* 합계(감사 R6) — 오늘의 수만 보이고 전체 · 토큰 · 돈은 툴팁이다(D769) */}
      {totals && <div className="shrink-0 px-3.5 py-2 text-xs text-dim tabular-nums" title={totals.tip} data-testid="runs-totals">{totals.line}</div>}
    </>
  )

  const runActions = sel ? [{ id: 'delete', label: 'Delete record', icon: IconTrash, danger: true, onSelect: () => askDelete(sel) }] : null
  const teamOfSel = sel ? (displayName(struct?.meta?.name) || teamLabel(sel, displayName)) : ''
  const teamRef = struct?.meta?.id || sel?.structure_id
  // 다른 프로그램이 돌리는 run 의 상세는 물음을 들고 있지 않다 - 목록의 In progress 줄이 든 앞부분을 쓴다
  const queryOfSel = askedIn(sel) || liveRuns.find((r) => r.run_id === sel?.run_id)?.query || ''
  // 스웜 지도와 대화는 왜 실패했는지를 제 자리에서 말한다
  const notes = sel && <RunNotes run={sel} swarm={swarmRun} failure={mapShown || sessionsShown ? '' : sel.failure}
    limit={selUsageLimit && <UsageLimitBadge usageLimit={selUsageLimit} email={selEmail} />} />
  // 좁은 창(900px 아래)은 상세를 볼 때 사이드바가 숨어 삭제 · 열기 · 멈춤 실패가 거기선 안 보인다 — 상세 칸 안에도 같은 오류 줄을 세운다
  const detailError = loadErr && (
    <RunsError error={loadErr} onRetry={retryError} testId="runs-detail-error" className="mx-5 mt-3 shrink-0 min-[900px]:hidden" />
  )
  const canvas = view === 'activity' && !teamId ? (
    <>
      <header className="pane-header">
        <h1 className="pane-title flex-1">Activity</h1>
      </header>
      <div className="flex-1 min-h-0 overflow-auto"><AuditActivity active={active} onOpenRun={onOpenRun} /></div>
    </>
  ) : !sel ? (
    openingId ? (
      <div className="flex flex-1 items-center justify-center" data-testid="run-loading">
        <ActivityIndicator label="Loading run" className="text-sm text-dim" live />
      </div>
    ) : missing ? <EmptyState className="flex-1" icon={IconActivity} title="This run was deleted or never saved" testId="run-missing" />
      : (
        <div className="flex flex-1 min-h-0 flex-col">
          {detailError}
          {(filtered.length > 0 || filteredLive.length > 0) && <EmptyState className="flex-1" icon={IconActivity} title="Select a run" />}
        </div>
      )
  ) : (
    <div className="flex-1 min-h-0 flex">
      <div className="flex-1 min-w-0 flex flex-col">
        {detailError}
        <header className="pane-header flex-wrap" data-testid="run-header">
          <h1 className="pane-title min-w-0 flex-1" title={queryOfSel}><span className="truncate">{queryOfSel || runWording(sel, displayName)}</span></h1>
          <span className="status-text"><RunStatus status={sel.status} run={activeDetail} roster={roster} usageLimit={selUsageLimit} waiting={waitsForYou} /></span>
          <RunViews value={look} onChange={setPicked} offered={views} />
          {resumingThis ? (
            <button onClick={stopResumed} className="btn-danger" title="Stop before the next model call">
              Stop
            </button>
          ) : sel.status === 'running' && isLive ? (
            <button onClick={stopLive} disabled={stopping === sel.run_id} className="btn-danger"
              title="Stop before the next model call">
              {stopping === sel.run_id ? 'Stopping…' : 'Stop'}
            </button>
          ) : ['stopped', 'failed', 'verification_failed', 'usage_limited', 'aborted_budget'].includes(sel.status) && (
            <button onClick={resume} disabled={resumeGuardRef.current.isPending(sel.run_id)}
              className="btn-secondary" title="Skip completed nodes and resume from the checkpoint — progress shows here">
              {resumeGuardRef.current.isPending(sel.run_id) ? 'Resuming…' : 'Resume'}
            </button>
          )}
          {onOpenTeam && !teamId && teamRef && teamRef !== AD_HOC_SWARM && (
            <button type="button" className="btn-primary" data-testid="run-open-team" onClick={() => onOpenTeam(teamRef)}>Open team</button>
          )}
          <MoreButton items={runActions} label="Run actions" testId="run-more" />
        </header>
        {/* 머리 아래 한 줄 - 팀 · 걸린 시간 · 토큰 · 돈 · 재개 · 파일 · 표지. 칩이 아니라 글이고(D701) 호출 수는 툴팁이다(D769) */}
        <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 px-5 py-2 text-xs text-mut">
          {!teamId && teamOfSel && <span>{teamOfSel}</span>}
          <span className="flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums" data-testid="run-totals" title={sel.totals ? `${sel.totals.calls} call${sel.totals.calls === 1 ? '' : 's'}` : undefined}>
            {fmtDuration(sel.totals?.seconds * 1000) && <span>{fmtDuration(sel.totals.seconds * 1000)}</span>}
            {tokenText(sel.totals?.tokens?.total, unknownCalls(sel.totals)) && <span>{tokenText(sel.totals?.tokens?.total, unknownCalls(sel.totals))}</span>}
            {sel.totals?.cost_usd > 0 && <span>{fmtCost(sel.totals.cost_usd)}</span>}
          </span>
          <UnresolvedChip count={unresolvedList(sel).length} items={unresolvedList(sel)} />
          {sel.resumed_from && (
            <span title={resumedWhen ? `Resumed from the run started ${resumedWhen}` : 'Resumed from an earlier run'}>Resumed</span>
          )}
          {(sel.artifacts || []).length > 0 && <span title="Files the team wrote during this run">{sel.artifacts.length} artifact{sel.artifacts.length === 1 ? '' : 's'}</span>}
          {resumingThis && (
            <ActivityIndicator label="Resuming" className="text-mut" live />
          )}
          {stalled && (
            <span role="alert" className="text-err" data-testid="events-stalled">
              Live updates stopped — the run log is not answering
              <button onClick={() => setEventsNonce((n) => n + 1)} className="link-btn ml-2">Retry</button>
            </span>
          )}
        </div>
        {/* 타임라인 — 에이전트별 스윔레인. 막대를 누르면 그 노드의 패널 */}
        <RepositoryWarnings structure={struct} />
        {!mapShown && !sessionsShown && <RunTimeline events={events} structure={struct} onSelectNode={setNode} selectedNode={node} live={resumingThis || (isLive && sel.status === 'running')} roster={roster} />}
        <div className="flex-1 min-h-0 relative">
          {/* 구조가 없는 기록(옛 시대의 run.json · run_start 가 오기 전의 도는 run)은 캔버스 대신 한 줄 — 옛 판은 여기서 터져
              Build 의 Run history 안에서면 편집기까지 통째로 내려갔다 */}
          {mapShown ? (
            <SwarmView runId={runIdForPanel} events={events} runDetail={resumingThis ? live.runDetail : sel} live={isLive} roster={roster} models={liveReg.models || []} paused={!active}
              said={isLive || resumingThis ? null : { word: endWord(sel), seconds: sel.totals?.seconds }} />
          ) : struct ? (
            <ExecutionView structure={struct} roster={roster}
              runDetail={resumingThis ? live.runDetail : sel}
              events={events}
              onSelectNode={setNode} selectedIds={nodeSel} legend={!teamId} fitOnResize />
          ) : (
            <div className="p-5 text-sm text-dim" data-testid="run-no-graph">
              {isLive ? 'Waiting for the team graph from this run' : 'No team graph was recorded for this run'}
            </div>
          )}
          {sessionsShown && (
            <div className="absolute inset-0 z-overlay bg-bg">
              <RunSessions structure={struct} events={events} runDetail={resumingThis ? live.runDetail : sel} runId={runIdForPanel} live={isLive} roster={roster} query={queryOfSel} />
            </div>
          )}
          {/* run 이 바뀌면 새로 세운다(key) — 앞 run 의 단계가 남지 않게. 구조가 없는 옛 기록도 사건만으로 읽힌다 */}
          {look === 'trace' && (
            <div className="absolute inset-0 z-overlay bg-bg overflow-y-auto p-4" data-testid="run-trace">
              <TraceTimeline key={runIdForPanel} runId={runIdForPanel} live={resumingThis || (isLive && sel.status === 'running')}
                liveTick={`${events.length}:${logged.done}`} defaultOpen paused={!active} />
            </div>
          )}
        </div>
        {/* 도는 스웜의 지도와 대화에는 자리를 다 준다 — 물음은 머리의 제목이, 마지막 답은 마지막 에이전트의 대화가 말한다. 대화가 말하지 않는 경고는 그 아래에 선다 */}
        {sessionsShown && <div className="border-t border-line px-4 pt-3 max-h-[36%] overflow-y-auto bg-panel empty:hidden" data-testid="run-notes">{notes}</div>}
        {!sessionsShown && !(mapShown && (isLive || sel.status === 'running')) && <div className="border-t border-line p-4 max-h-[36%] overflow-y-auto bg-panel">
          <div className="text-sm text-dim mb-1">Query</div>
          <div className="mb-3">
            <ClampedText key={sel.run_id} text={queryOfSel} lines={3} className="text-base text-ink" testId="run-query" />
            {sel.attachments?.length > 0 && (
              <div className="mt-1 text-xs text-dim">Attachments: <span className="font-mono">{sel.attachments.join(', ')}</span></div>
            )}
          </div>
          {notes}
          {sel.final_output?.trim() && <>
            <div className="text-sm text-dim mb-1">Final output</div>
            <div className="card p-3 bg-bg" data-testid="run-final-output"><Markdown>{answerIn(sel)}</Markdown></div>
          </>}
          <div className="mt-3">
            {/* key=run_id — run 전환 시 리마운트로 이전 실행의 별점/코멘트 상태 오귀속 방지 */}
            <RatingBar key={sel.run_id} runId={sel.run_id} initial={sel.rating} initialComment={sel.rating_comment} onRated={load} />
          </div>
          {/* 지우지 않고 접는다(UI8 S66 · P2) — run id · 팀 id · 재개한 앞 run · 복구 문구 · 한도 원문. 감사 · 디버그에 필요하다 */}
          <details className="mt-3 text-xs" data-testid="run-technical-details">
            <summary className="cursor-pointer select-none text-mut hover:text-ink">Technical details</summary>
            <div className="mt-1.5 space-y-1">
              <Fact k="Run ID" v={sel.run_id} />
              <Fact k="Team ID" v={struct?.meta?.id || sel.structure_id} />
              <Fact k="Resumed from" v={sel.resumed_from} />
              <Fact k="Resume request" v={sel.resume_request_id} />
              {sel.recovered && (
                <>
                  <Fact k="Interrupted" mono={false} v={sel.recovered.note
                    || 'The process running this run ended before it could record the result. Resume runs the team again.'} />
                  <Fact k="Reason" v={sel.recovered.reason} />
                  <Fact k="Closed at" v={sel.recovered.at} />
                </>
              )}
              {selUsageLimit && <Fact k="Limit message" v={selUsageLimit.reason} />}
            </div>
          </details>
        </div>}
      </div>
      {node && !mapShown && !sessionsShown && (
        <div className="w-[34%] border-l border-line min-w-0">
          <NodePanel auditEnabled={active} nodeId={node} structure={struct} runDetail={resumingThis ? live.runDetail : sel}
            events={events} runId={runIdForPanel} live={isLive} roster={roster} onClose={() => setNode(null)} />
        </div>
      )}
    </div>
  )

  return (
    <>
      <SplitView nav={nav} pane={pane} onBack={() => setPane('list')} backLabel="Back to runs" navLabel={headTitle} testId="runs-split">
        {canvas}
      </SplitView>
      {askEl}
      {newSwarm && (
        <NewSwarm roster={roster} models={liveReg.models || []} onClose={() => setNewSwarm(false)}
          onStarted={(id) => { setNewSwarm(false); setPicked(null); refreshActivity(); pick(id) }} />
      )}
    </>
  )
}
