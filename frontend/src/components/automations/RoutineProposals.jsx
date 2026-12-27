// 팀의 Routine 이 낸 제안과 하드 스톱(D704) - 사람이 정한다. Routine 의 상세는 모두를, Inbox 의 소식(D868)은 그 회차가 낸 것(`runId`)만 보인다.
// 승인한 제안을 짓는 것은 `build` 팀의 Routine(`builders`)뿐이다. 그런 Routine 이 없으면 승인해도 아무도 하지 않으므로, 그때의 단추는 `Start in Chat` 이다 -
// 명세를 그 프로젝트의 새 대화에 채우고 승인으로 적는다.
import { useCallback, useEffect, useState } from 'react'
import { api } from '../../api.js'
import { askInChat } from '../../features/engine-chat/engineStatus.js'
import { errorText } from '../../lib/errorText.js'
import { startProposal } from '../../lib/routineReport.js'
import ErrorLine from '../ErrorLine.jsx'
import { ReportText } from '../inbox/ProjectReport.jsx'
import HostSelector from '../ui/HostSelector.jsx'

// 제안 칸 머리의 범위 · 상태는 사람 말이다 - 서버의 enum(`small · pending`)을 그대로 보이지 않는다(D742). 모르는 값은 첫 글자만 키운다
const PROPOSAL_SCOPE = { research: 'Research', fix: 'Fix', small: 'Small change', medium: 'Medium change', large: 'Large change' }
const PROPOSAL_STATUS = { completed: 'Done' }
const proposalWord = (labels, value) => labels[value] || (typeof value === 'string' && value ? value[0].toUpperCase() + value.slice(1) : '')
const IN_CHAT = ':chat'                                       // Routine 의 id 가 될 수 없는 글이다
const NOTHING = { items: [], builders: [], project: null }

export default function RoutineProposals({ routineId, routineName, runId = null, refreshKey, onChanged, className = '' }) {
  const [{ items, builders, project }, setData] = useState(NOTHING)
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState('')
  const [problem, setProblem] = useState(null)
  const [filter, setFilter] = useState('pending')
  const [showAll, setShowAll] = useState(false)
  const [targets, setTargets] = useState({})

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await api.routineProposals(routineId)
      const all = Array.isArray(data?.proposals) ? data.proposals : []
      setData({ items: runId ? all.filter((item) => item.source_run_id === runId) : all,
        builders: Array.isArray(data?.builders) ? data.builders : [], project: data?.project || null })
      setProblem(null)
    } catch (error) {
      setProblem(errorText(error, { doing: 'load proposals' }))
    } finally {
      setLoading(false)
    }
  }, [routineId, runId])

  useEffect(() => { load() }, [load, refreshKey])

  /** 이 제안을 지을 Routine - 사람이 고른 것, 없으면 팀이 적은 것이다. 짓는 Routine 이 아니면 null */
  const builderOf = (item) => {
    const id = targets[item.id] || item.effective_target_routine_id || routineId
    return builders.find((row) => row.id === id) || null
  }

  const decide = async (item, decision) => {
    if (busyId) return
    setBusyId(item.id)
    setProblem(null)
    try {
      const payload = { decision }
      if (decision === 'approve') {
        const builder = builderOf(item)
        if (item.spec_hash) payload.expected_spec_hash = item.spec_hash
        payload.target_routine_id = payload.expected_target_routine_id = builder?.id || routineId
        payload.expected_target_project_id = (builder ? builder.project_id : project?.id) || null
      }
      await api.decideRoutineProposal(routineId, item.id, payload)
      await load()
      onChanged?.()
    } catch (error) {
      await load()                                      // 본 것과 달라졌다고 거절했으면 새 내용을 보고 다시 고른다
      setProblem(errorText(error, { doing: `${decision} this proposal` }))
    } finally {
      setBusyId('')
    }
  }

  const startInChat = async (item) => {
    if (busyId) return
    setBusyId(item.id)
    setProblem(null)
    const { ok } = await askInChat(startProposal(item, routineName || routineId), project?.folder)
    setBusyId('')
    if (!ok) setProblem({ line: "Couldn't open Chat" })
    else if (item.status === 'pending') await decide(item, 'approve')
  }

  if (loading && items.length === 0) return null
  if (!problem && items.length === 0) return null

  const needsDecision = (item) => item.status === 'pending' || item.status === 'forwarding'
    || (item.kind === 'hard_stop' && item.status === 'approved')
  const pendingItems = items.filter(needsDecision)
  const historyItems = items.filter((item) => !needsDecision(item))
  const effectiveFilter = filter === 'pending' && pendingItems.length === 0 ? 'all' : filter
  const ordered = effectiveFilter === 'pending' ? pendingItems : [...pendingItems, ...historyItems]
  const visible = effectiveFilter === 'pending' || showAll ? ordered : ordered.slice(0, 10)
  const hiddenCount = ordered.length - visible.length

  // 거르기는 기다리는 것과 끝난 것이 함께 있을 때만 뜻이 있다 - 한쪽뿐이면 두 칸이 같은 목록이라 세우지 않는다. 칸에 건수는 없다(줄의 `N pending` 이 말한다)
  return <section className={`space-y-2 ${className}`} data-testid="routine-proposals">
    <div className="flex items-center justify-between gap-2">
      <h2 className="group-label">{items.some((item) => item.kind === 'hard_stop') ? 'Proposals and escalations' : 'Proposals'}</h2>
      {pendingItems.length > 0 && historyItems.length > 0 && <div className="seg-tabs flex items-center text-xs">
        <button type="button" aria-pressed={effectiveFilter === 'pending'}
          className={`seg-tab px-2 py-0.5 ${effectiveFilter === 'pending' ? 'bg-panel text-head font-medium' : 'text-mut hover:text-ink'}`}
          data-testid="proposals-filter-pending" onClick={() => setFilter('pending')}>
          Pending
        </button>
        <button type="button" aria-pressed={effectiveFilter === 'all'}
          className={`seg-tab px-2 py-0.5 ${effectiveFilter === 'all' ? 'bg-panel text-head font-medium' : 'text-mut hover:text-ink'}`}
          data-testid="proposals-filter-all" onClick={() => setFilter('all')}>
          All
        </button>
      </div>}
    </div>
    {problem && <ErrorLine text={problem.line} raw={problem.detail} />}
    <div className="space-y-2">
      {visible.map((item) => {
        const proposed = item.kind === 'proposal'
        const builder = proposed ? builderOf(item) : null
        const canPick = proposed && item.status === 'pending' && builders.length > 0
        const fullSpec = item.approved_spec || item.spec || ''
        return <div key={item.id} className="card p-3 space-y-2" data-testid="routine-proposal-card">
          <div className="flex items-center justify-between gap-2">
            <span className="text-sm font-medium text-ink break-words">{item.title}</span>
            <span className="text-xs text-dim shrink-0">{item.kind === 'hard_stop' ? 'Hard stop' : proposalWord(PROPOSAL_SCOPE, item.scope)} · {proposalWord(PROPOSAL_STATUS, item.status)}</span>
          </div>
          {item.summary && <p className={`text-xs text-mut whitespace-pre-wrap break-words ${item.status === 'pending' ? '' : 'line-clamp-4'}`}
            data-testid="proposal-summary">{item.summary}</p>}
          {fullSpec && fullSpec !== item.summary && <div className="rounded-md bg-panel2 p-3 space-y-1">
            <div className="text-xs font-medium text-dim">Specification</div>
            <div className="max-h-64 overflow-y-auto [&_.markdown]:text-sm" data-testid="proposal-spec"><ReportText>{fullSpec}</ReportText></div>
          </div>}
          {(builder || canPick) && <div className="text-xs text-dim space-y-1" data-testid="proposal-target">
            {builder && <div>
              Target: <span className="text-ink font-medium">{builder.name}</span>
              {builder.project_name && <span> · {builder.project_name}</span>}
              {project && builder.project_id && builder.project_id !== project.id && <span className="text-warn"> (different project)</span>}
            </div>}
            {canPick && <div className="flex items-center gap-2 pt-0.5">
              <span className="text-dim">Run on</span>
              <HostSelector
                heading="Run on"
                compact
                testId="proposal-target-select"
                value={builder?.id || IN_CHAT}
                onChange={(nextId) => setTargets((prev) => ({ ...prev, [item.id]: nextId }))}
                options={[{ value: IN_CHAT, label: 'A new chat' }, ...builders.map((row) => ({ value: row.id, label: row.name, subtitle: row.project_name || '' }))]}
              />
            </div>}
          </div>}
          {item.branch && <p className="text-xs font-mono text-dim">Branch {item.branch}</p>}
          {item.pr_url && <a href={item.pr_url} target="_blank" rel="noreferrer" className="link-btn text-xs">Open pull request</a>}
          {(needsDecision(item) || (proposed && !builder && item.status === 'approved')) && <div className="flex items-center gap-2 pt-1">
            {proposed && (builder
              ? <button type="button" className="btn-primary btn-sm" disabled={busyId === item.id} data-testid="proposal-approve"
                onClick={() => decide(item, 'approve')}>{item.status === 'forwarding' ? 'Retry approve' : 'Approve'}</button>
              : <button type="button" className="btn-primary btn-sm" disabled={busyId === item.id} data-testid="proposal-chat"
                onClick={() => startInChat(item)}>Start in Chat</button>)}
            {(item.status === 'pending' || item.kind === 'hard_stop') && <button type="button" className="btn-secondary btn-sm" disabled={busyId === item.id} data-testid="proposal-reject"
              onClick={() => decide(item, 'reject')}>{item.kind === 'hard_stop' ? 'Dismiss & remove worktree' : 'Reject'}</button>}
          </div>}
        </div>
      })}
    </div>
    {hiddenCount > 0 && <button type="button" className="link-btn text-xs" data-testid="proposals-show-all"
      onClick={() => setShowAll(true)}>Show {hiddenCount} more</button>}
  </section>
}
