// 팀 실행 요청(D472)의 승인 카드 - personal 연결의 에이전트가 자기가 저장한 팀 초안의 실행을 사람에게 청한 것이다. 채팅 엔진의 에이전트가 사람이 엔진 연결에
// 허락한 팀의 실행을 청한 것(D655)도 같은 카드이고, 보낸 쪽은 요청자 칸(`requester`)의 엔진 에이전트(백엔드가 적은 사람 말 이름 `agent_name`)와 그 스레드의
// 제목이다(`engineSource` - 제목이 없으면 `an engine thread`). 스레드 id 는 접힌 Technical details 에만 있다.
// 사람이 여기서 승인해야만 run 이 생긴다(승인 정책과 상관없이 브라우저 세션만 - 아니면 서버가 `needs: "session"` 403 을 내고 로그인 덮개가 열린다).
// 서버가 상세(`GET /api/tasks/{id}`)에 얹는 `run_request_view` 로 지금 돌 팀의 노드 · 실제 권한 · 판을 보이고, 팀이 바뀌었으면 승인을 끈다(서버도 같은 판정으로 거절한다).
// 지시 · 역할 지시 · 노드 이름은 모두 바깥 에이전트가 쓴 글이다 - 글로만 그린다(마크다운 · 링크 · HTML 없음).
// UI8 - 노드 · 에이전트 · 권한은 이름과 사람 말로 보인다. 승인이 이 팀 판에 묶인다는 말과 증거(지문 · 팀 판 해시), 정확한 만료 시각은 접힌 Technical details 에 둔다.
// 노드마다 돌 모델 · 강도는 상세의 `start_view.nodes`(노드 id 로 맞춘다)가 말한다 - 값이 없으면 그 CLI 의 기본이고, 그 칸이 없는 옛 서버는 `—` 다.
import { Fragment, useEffect, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { fmtClock, humanizeId } from '../../lib/format.js'
import { assigneeLabel, engineRequester, engineSource, nodeAgents, nodeLabel, permissionWord, taskStatusWord } from '../../lib/inboxCopy.js'
import { refreshInbox, useLiveRegistry } from '../../lib/liveData.js'
import { isCostWaiting } from '../../lib/spend.js'
import { effortWord, modelWord } from '../../lib/startApproval.js'
import { useTaskDetail } from '../../lib/useTaskDetail.js'
import { STALE_LINE, isStale, revisionState, withRevision } from '../../lib/taskRevision.js'
import { openTaskDetail } from '../../lib/taskBoardNav.js'
import ErrorNote from './ErrorNote.jsx'
import SenderFace from './SenderFace.jsx'
import TaskFacts from './TaskFacts.jsx'
import { ApprovalActions, Button } from '../ui/index.js'
import CountTitle from '../CountTitle.jsx'

const SHORT = 12            // 지문 · 팀 판은 앞 12자만 보인다
const TICK_MS = 30_000      // 남은 시간 표시를 다시 그리는 주기
const REASON_CHARS = 2000   // 반려에 붙이는 글 - 서버의 COMMENT_CHARS 와 같다

export const isRunRequest = (task) => task?.source?.kind === 'run_request'
export const TEAM_CHANGED = "The team changed after this request, so it can't be approved."
/** `Share the result summary` 의 툴팁 - 켜고 끄면 요청한 에이전트가 무엇을 보는가. 승인 창과 비용 카드도 같은 말을 쓴다 */
export const shareTip = (on) => (on ? 'The agent gets a summary of the final output when the run ends' : 'The agent sees only the decision and the run status')

// "Expires in 23 h 12 min" - 지났으면 "Expired". 시각을 못 읽으면 null.
export function expiresIn(iso, now = Date.now()) {
  const at = Date.parse(iso)
  if (!Number.isFinite(at)) return null
  if (at <= now) return 'Expired'
  const minutes = Math.floor((at - now) / 60_000)
  if (minutes < 1) return 'Expires in under a minute'
  if (minutes < 60) return `Expires in ${minutes} min`
  return `Expires in ${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

const short = (value) => (typeof value === 'string' && value ? value.slice(0, SHORT) : '—')

// 이 노드의 권한이 벤더 장치로 걸리는가 - `unenforced`(상세의 `unenforced_nodes`)에 이 노드의 에이전트가 들었으면 아니다. 에이전트가 안 도는 노드나 모르면 null.
function enforcement(node, unenforced) {
  const agents = node.agent ? [node.agent] : node.pool || []
  if (!agents.length || !Array.isArray(unenforced)) return null
  return !agents.some((id) => unenforced.includes(id))
}

function NodeTable({ nodes, unenforced, roster, models, settings }) {
  const settingOf = (node) => (Array.isArray(settings) ? settings.find((s) => s && s.id === node.id) : null)
  return <div className="overflow-x-auto">
    <table className="w-full text-sm" data-testid="run-request-nodes">
      <thead><tr className="text-left text-mut">
        <th className="font-normal pr-3 py-1">Node</th><th className="font-normal pr-3 py-1">Agent</th>
        <th className="font-normal pr-3 py-1">Model</th><th className="font-normal pr-3 py-1">Effort</th>
        <th className="font-normal pr-3 py-1">Will run with</th><th className="font-normal py-1">Enforced</th>
      </tr></thead>
      <tbody>{nodes.map((node) => {
        const enforced = enforcement(node, unenforced)
        const setting = settingOf(node)
        return <Fragment key={node.id}>
          <tr data-testid="run-request-node" data-node={node.id} className="align-top">
            <td className="pr-3 py-1 text-ink break-words">{nodeLabel(node)}</td>
            <td className="pr-3 py-1 text-ink break-words">{nodeAgents(node, roster)}</td>
            <td className="pr-3 py-1 text-ink break-words" data-testid="run-request-model">{setting ? modelWord(setting.model, setting.agent_id, roster, models) : '—'}</td>
            <td className="pr-3 py-1 text-ink" data-testid="run-request-effort">{setting ? effortWord(setting.effort) : '—'}</td>
            <td className="pr-3 py-1 text-ink"><span data-testid="run-request-permission">{permissionWord(node.permission) || '—'}</span>
              {node.permission && node.declared && node.declared !== node.permission
                && <span className="block text-xs text-mut" data-testid="run-request-declared">Declared: {permissionWord(node.declared)}</span>}</td>
            <td className={`py-1 ${enforced === false ? 'text-warn' : 'text-ink'}`}>{enforced === null ? '—' : enforced ? 'Yes' : 'Not enforced'}</td>
          </tr>
          {node.role_prompt && <tr><td colSpan={6} className="pb-2">
            <details>
              <summary className="cursor-pointer text-xs text-mut">Role instructions · {nodeLabel(node)}</summary>
              <div className="mt-1 max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-xs text-mut" data-testid="run-request-role-prompt">
                {node.role_prompt}{node.role_prompt_truncated ? '\n… (shortened)' : ''}</div>
            </details>
          </td></tr>}
        </Fragment>
      })}</tbody>
    </table>
  </div>
}

export default function RunRequestCard({ task, agent, active = true, onOpenTeam }) {
  const { roster, models } = useLiveRegistry()
  // 상세는 보이는 Inbox 에서만 읽고 늘 지금의 것으로 둔다 - `current` 가 아니면(Inbox 가 다시 보이는 중 · 요청이 바뀜 · 마지막 읽기 실패) 승인은 꺼진다
  const { detail, loadError, current, reload } = useTaskDetail(task.id, task.updated_at, active)
  const [share, setShare] = useState(task.share_result !== false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(null)
  const [sent, setSent] = useState(false)      // 결정이 서버에 받아들여졌다 - 목록이 아직 낡았어도 같은 카드로 두 번 누르지 못하게 잠근다
  const [error, setError] = useState(null)
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    if (!active) return undefined
    setNow(Date.now())
    const timer = setInterval(() => setNow(Date.now()), TICK_MS)
    return () => clearInterval(timer)
  }, [active])

  const merged = { ...task, ...detail }
  const view = detail?.run_request_view
  const nodes = Array.isArray(view?.nodes) ? view.nodes : null
  const expiry = expiresIn(merged.expires_at, now)
  const expired = expiry === 'Expired'
  const closed = !!detail && detail.status !== 'requested'
  const changed = view?.team_changed === true
  // 채팅 엔진의 요청(D655)은 요청한 엔진 에이전트와 그 스레드의 제목을 말한다 - 엔진 연결에는 개인 에이전트가 없다
  const fromEngine = engineRequester(task)
  const name = fromEngine || agent?.name || task.connection
  const source = engineSource(task) || name
  const teamName = view?.team_name
  const assignee = assigneeLabel(merged, roster, teamName)
  // `nodes` 는 상세를 읽어 `run_request_view` 가 있어야 배열이다 - 못 읽었으면 막힌다. `current` 가 아니면(다시 보이는 중 · 마지막 읽기 실패) 화면의 값이 낡았을 수 있으므로 그때도 막는다 (반려 · 철회는 안전한 쪽이라 둔다).
  // 종량 API 를 쓰는 팀은 비용 승인(Inbox 위쪽의 Cost approvals)이 먼저다 - 서버는 비용 승인 전의 이 승인을 409 로 거절한다. 반려 · 철회는 그대로 열려 있다.
  const costWait = isCostWaiting(merged)
  const canApprove = !!nodes && current && !changed && !expired && !closed && !sent && busy === null && !costWait
  const decided = busy !== null || sent

  // 상세를 아직 한 번도 못 읽었으면 승인 · 거절을 잠깐 막는다(본 판의 revision 없이 CAS 를 비켜 가지 않게 - Codex D609 A 1차 2). 읽기가 실패했으면
  // 거절은 열린다. 철회(멈춤)는 CAS 밖이라 막지 않는다
  const detailPending = !detail && !loadError
  const decide = async (kind) => {
    if (busy !== null) return
    if (kind !== 'withdraw' && detailPending) return
    if (kind !== 'withdraw' && detail && revisionState(detail) === 'unsettled') { reload(); setError({ line: STALE_LINE, detail: '' }); return }
    setBusy(kind); setError(null)
    try {
      // 승인 · 거절은 본 상세의 보드 줄 revision 을 싣는다(D609 A안). 멈춤은 싣지 않는다(D609 의 가정)
      if (kind === 'approve') await api.approveTask(task.id, withRevision({ share_result: share }, detail))
      else if (kind === 'reject') await api.rejectTask(task.id, withRevision(reason.trim() ? { comment: reason.trim() } : {}, detail))
      else await api.stopTask(task.id)
      setSent(true)
      await refreshInbox(true)
    } catch (err) {
      if (isStale(err)) { reload(); setError({ line: STALE_LINE, detail: '' }) }
      else setError(errorText(err))
      refreshInbox(true).catch(() => {})     // 다른 쪽이 먼저 닫았을 수 있다(409) - 목록을 다시 읽어 닫힌 모습을 보인다
    } finally { setBusy(null) }
  }

  return <article className={`card p-4 space-y-4${closed ? "" : " card-raised"}`} data-testid="run-request-card" data-task-id={task.id} aria-label="Team run request">
    <header className="flex items-start gap-3">
      <SenderFace agent={agent} name={name} />
      <div className="min-w-0 space-y-1">
        <div className="flex items-center gap-2 flex-wrap">
          <h3 className="text-base font-medium text-ink break-words">{teamName || humanizeId(task.assignee?.team_id)}</h3>
        </div>
        <p className="text-sm text-mut break-words" data-testid="run-request-from">From {source}{expiry && <> · <span data-testid="run-request-expiry">{expiry}</span></>}</p>
      </div>
    </header>

    <TaskFacts task={merged} titled />

    <section className="space-y-1">
      <div className="flex items-center gap-2">
        <h4 className="text-sm font-medium text-ink flex-1">Nodes that will run</h4>
        {onOpenTeam && task.assignee?.team_id && (
          <Button variant="ghost" size="sm" onClick={() => onOpenTeam(task.assignee.team_id)}>Open team</Button>
        )}
      </div>
      {!detail && !loadError && <p role="status" className="text-sm text-mut">Loading team…</p>}
      <ErrorNote error={loadError} textTestId="run-request-load-error" />
      {detail && !view && <p role="alert" className="text-sm text-err">Couldn't load this team's details.</p>}
      {view && !nodes && <p role="alert" className="text-sm text-err">The team could not be read.</p>}
      {nodes && <NodeTable nodes={nodes} unenforced={detail.unenforced_nodes} roster={roster} models={models} settings={detail.start_view?.nodes} />}
    </section>

    {changed && <p role="status" className="text-sm text-warn" data-testid="run-request-stale">{TEAM_CHANGED}</p>}
    {closed && <p role="status" className="text-sm text-mut" data-testid="run-request-closed">This request is no longer waiting ({taskStatusWord(detail).toLowerCase()}).</p>}

    <label className="flex items-start gap-2 text-sm text-ink" title={shareTip(share)}>
      <input type="checkbox" className="mt-1" checked={share} disabled={decided} data-testid="run-request-share"
        onChange={(e) => setShare(e.target.checked)} />
      <span>Share the result summary with {name}</span>
    </label>

    <input className="input w-full" aria-label="Reason for rejecting" placeholder="Reason for rejecting (optional)"
      maxLength={REASON_CHARS} value={reason} disabled={decided} onChange={(e) => setReason(e.target.value)} />

    <ErrorNote error={error} textTestId="run-request-error" />
    {sent && <p role="status" className="text-sm text-mut" data-testid="run-request-sent">Decision sent. Updating the Inbox…</p>}
    {costWait && !closed && <p role="status" className="text-sm text-warn" data-testid="run-request-cost-wait">Approve its cost under Cost approvals first.</p>}
    <ApprovalActions approve={{ disabled: !canApprove, busy: busy === 'approve', onClick: () => decide('approve') }}
      reject={{ disabled: decided || closed || detailPending, busy: busy === 'reject', onClick: () => decide('reject') }}>
      <Button variant="ghost" disabled={decided || closed} onClick={() => decide('withdraw')}>
        {busy === 'withdraw' ? 'Withdrawing…' : 'Withdraw'}
      </Button>
      {/* 같은 일의 상세(D590) - 승인 뒤의 진행 · 결과는 Tasks 에서 이어진다 */}
      <Button variant="ghost" className="ml-auto" data-testid="open-in-tasks" onClick={() => openTaskDetail(task.id)}>Open in Tasks</Button>
    </ApprovalActions>

    <details className="text-sm" data-testid="run-request-technical">
      <summary className="cursor-pointer select-none text-xs text-mut hover:text-ink">Technical details</summary>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        {merged.expires_at && <><dt className="text-mut">Expires</dt><dd className="text-ink" data-testid="run-request-expires-at">{fmtClock(merged.expires_at)}</dd></>}
        <dt className="text-mut">Fingerprint</dt><dd className="text-ink font-mono" data-testid="run-request-fingerprint">{short(merged.fingerprint)}</dd>
        <dt className="text-mut">Team version</dt><dd className="text-ink font-mono" data-testid="run-request-version">{short(merged.team_version)}</dd>
        {assignee.id && <><dt className="text-mut">{assignee.idLabel}</dt><dd className="text-ink font-mono break-all">{assignee.id}</dd></>}
        <dt className="text-mut">Connection</dt><dd className="text-ink break-all">{task.connection}</dd>
        {fromEngine && typeof task.requester?.thread === 'string' && <><dt className="text-mut">Chat thread</dt>
          <dd className="text-ink font-mono break-all" data-testid="run-request-thread">{task.requester.thread}</dd></>}
      </dl>
      <p className="mt-2 text-xs text-mut">Approval covers this team version only.</p>
    </details>
  </article>
}

// Inbox 위쪽의 한 구역 - 승인을 기다리는 팀 실행 요청을 카드로 늘 펼쳐 둔다(접힌 목록에 숨기지 않는다).
// `total` 은 서버가 센 전체 대기 수다 - 목록이 최근 200건에서 잘렸으면 그 사실을 말한다(조용히 빼지 않는다).
export function RunRequestList({ tasks, total = tasks.length, agents = [], active = true, onOpenTeam }) {
  const shown = Math.max(total, tasks.length)
  return <section aria-label="Team run requests" data-testid="inbox-run-requests" className="space-y-3">
    <CountTitle count={shown}>Team runs to approve</CountTitle>
    {shown > tasks.length && <p className="text-xs text-mut" data-testid="run-requests-truncated">{tasks.length
      ? `Showing the latest ${tasks.length} of ${shown}`
      : `Refresh to load ${shown === 1 ? 'it' : 'them'}`}</p>}
    {tasks.map((task) => <RunRequestCard key={task.id} task={task} active={active} onOpenTeam={onOpenTeam}
      agent={agents.find((a) => a.connection === task.connection)} />)}
  </section>
}
