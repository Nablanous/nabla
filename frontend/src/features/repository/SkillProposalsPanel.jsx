// 승인을 기다리는 스킬 제안(PR C · D769) — 에이전트가 올린 스킬과 그 평가를 PC 주인이 Studio › Skills 에서 읽고 승인하거나 거절한다.
// 들어가는 길은 목록 맨 위의 한 줄(`SkillProposalsRow`)이고 제안이 있을 때만 선다. 다시 읽기는 저절로다 - 보기가 켜질 때, 창에 돌아올 때, 결정한 뒤.
// 승인할 글은 펼치면 전부 그대로 보인다. 눈에 보이지 않는 글자는 `\u200b` 꼴로 드러난다(lib/hiddenText.js) - 읽은 것과 등록되는 것이 달라서는 안 된다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import DetailFrame from '../../components/DetailFrame.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import ListRow from '../../components/layout/ListRow.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconInbox } from '../../components/icons.jsx'
import { ApprovalActions } from '../../components/ui/index.js'
import { EVAL_KINDS, evalRules } from '../../lib/evalRules.js'
import { showHidden } from '../../lib/hiddenText.js'
import { studioError } from '../../lib/studioError.js'
import { BoardRow } from '../agent-hub/Equipment.jsx'
import EvalRules from './EvalRules.jsx'

const plural = (count, noun) => `${count} ${noun}${count === 1 ? '' : 's'}`

/** `onApproved(결과, 남은 수)` · 답의 `settled` 는 첫 읽기가 끝났는가(길이 닫혔으면 처음부터 참) */
export function useSkillProposals({ active = true, open = false, onApproved = null } = {}) {
  const [rows, setRows] = useState([])
  const [read, setRead] = useState(false)
  const [busyById, setBusyById] = useState({})
  const [error, setError] = useState(null)
  const busyRef = useRef({})
  const rowsRef = useRef(rows)
  const loadSeqRef = useRef(0)
  const mountedRef = useRef(true)
  const activeOpenRef = useRef(Boolean(active && open))
  activeOpenRef.current = Boolean(active && open)
  const onApprovedRef = useRef(onApproved)
  onApprovedRef.current = onApproved
  const show = (next) => { rowsRef.current = next; setRows(next) }

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      loadSeqRef.current += 1
    }
  }, [])

  const load = useCallback(async () => {
    if (!activeOpenRef.current) return
    const seq = ++loadSeqRef.current
    const stale = () => !mountedRef.current || !activeOpenRef.current || seq !== loadSeqRef.current
    try {
      const data = await api.skillProposals({ status: 'pending_approval' })
      if (stale()) return
      show(Array.isArray(data?.proposals) ? data.proposals : [])
      setError(null)
    } catch (err) {
      if (stale()) return
      setError(studioError(err, { doing: 'load the proposals' }))
    }
    setRead(true)
  }, [])

  useEffect(() => {
    if (active && open) load()
    else loadSeqRef.current += 1
  }, [active, open, load])

  useEffect(() => {
    if (!active || !open || typeof window === 'undefined') return undefined
    const refresh = () => { load() }
    const onVisible = () => { if (document.visibilityState === 'visible') load() }
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.removeEventListener('focus', refresh)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [active, open, load])

  const decide = useCallback(async (proposal, action) => {
    if (!proposal?.id || busyRef.current[proposal.id]) return
    busyRef.current = { ...busyRef.current, [proposal.id]: action }
    setBusyById(busyRef.current)
    setError(null)
    try {
      const payload = { revision: proposal.revision, proposal_hash: proposal.proposal_hash }
      const result = action === 'approve'
        ? await api.approveSkillProposal(proposal.id, payload)
        : await api.rejectSkillProposal(proposal.id, payload)
      if (!mountedRef.current) return
      // 결정 직전에 출발한 오래된 목록 응답이 결정된 행을 되살리지 못하도록 세대를 먼저 올린다
      loadSeqRef.current += 1
      show(rowsRef.current.filter((item) => item.id !== proposal.id))
      if (action === 'approve') onApprovedRef.current?.(result, rowsRef.current.length)
      if (activeOpenRef.current) void load()
    } catch (err) {
      if (mountedRef.current) setError(studioError(err, { doing: `${action} it` }))
    } finally {
      const next = { ...busyRef.current }
      delete next[proposal.id]
      busyRef.current = next
      if (mountedRef.current) setBusyById(next)
    }
  }, [load])

  return { rows, busyById, error, load, decide, settled: !open || read }
}

/** 목록 맨 위의 한 줄 - 제안이 없으면 서지 않는다. 읽지 못했으면 그 까닭이 선다 */
export function SkillProposalsRow({ state, active, onOpen }) {
  if (!state.rows.length) return <StudioError error={state.error} onRetry={state.load} className="px-2 pb-2" testId="skill-proposals-error" />
  return (
    <ListRow title="Pending proposals" trail={state.rows.length} current={active} onClick={onOpen} buttonTestId="skill-proposals-nav-entry"
      face={<IconInbox size={16} />} />
  )
}

function EvalText({ row }) {
  const doc = row.definition && typeof row.definition === 'object' ? row.definition : row
  const rules = evalRules(doc)
  return (
    <section className="flex flex-col gap-2" data-testid={`skill-proposal-eval-${row.id}`} aria-label={doc.display_name || row.id}>
      <h4 className="flex items-center gap-2 text-sm text-ink">
        <ToolIcon name="eval" className="text-mut" />
        <span className="min-w-0 truncate">{showHidden(doc.display_name || row.id)}</span>
        <span className="shrink-0 text-xs text-dim">{EVAL_KINDS[doc.kind] || doc.kind}{row.mode === 'update' ? ' · Replaces the current version' : ''}</span>
      </h4>
      <EvalRules rows={rules.rows.map((rule) => ({ ...rule, text: showHidden(rule.text) }))} />
      <pre className="exact-text" aria-label="Exact definition">{showHidden(JSON.stringify(doc, null, 2))}</pre>
    </section>
  )
}

function Proposal({ proposal, busy, canDecide, onDecide }) {
  const skill = proposal.skill || {}
  const evals = Array.isArray(proposal.evals) ? proposal.evals : []
  const title = showHidden(skill.title || skill.name)
  const facts = [skill.mode === 'update' ? 'Replaces the current version' : 'New skill', evals.length > 0 && `${plural(evals.length, 'eval')}, not run yet`].filter(Boolean)
  return (
    <section className="settings-group" data-testid={`skill-proposal-${proposal.id}`} aria-label={title}>
      <div className="flex items-start gap-3 px-4 py-3.5">
        <ToolIcon name="skill" size={20} className="mt-0.5 text-mut" />
        <div className="min-w-0 flex-1">
          <h3 className="text-base font-medium text-ink">{title}</h3>
          {proposal.summary && <p className="text-sm text-mut">{showHidden(proposal.summary)}</p>}
          <p className="mt-1 text-xs text-dim">{facts.join(' · ')}</p>
        </div>
      </div>
      {skill.checks && <BoardRow title="Checks" text><p className="board-text">{showHidden(skill.checks)}</p></BoardRow>}
      <CollapsibleGroup title="Full text" testId={`skill-proposal-text-${proposal.id}`}>
        <div className="flex flex-col gap-5 px-4 py-3">
          {skill.content && <pre className="exact-text" aria-label="Skill file">{showHidden(skill.content)}</pre>}
          {evals.map((row) => <EvalText key={row.id} row={row} />)}
        </div>
      </CollapsibleGroup>
      <div className="px-4 py-3">
        {canDecide ? (
          <ApprovalActions
            approve={{ label: 'Approve', onClick: () => onDecide(proposal, 'approve'), busy: busy === 'approve', testId: `skill-proposal-approve-${proposal.id}` }}
            reject={{ label: 'Reject', onClick: () => onDecide(proposal, 'reject'), busy: busy === 'reject', testId: `skill-proposal-reject-${proposal.id}` }} />
        ) : <p className="text-xs text-dim">Owner browser session required to approve or reject.</p>}
      </div>
    </section>
  )
}

export default function SkillProposalsPanel({ state, canDecide = false, onBack = null }) {
  const { rows, busyById, error, decide } = state
  return (
    <DetailFrame testId="skill-proposals-panel" titleAs="h2" title="Pending proposals" outerTitle="Pending proposals" onBack={onBack} backLabel="Back to the list"
      mark="skill" status={<span>{plural(rows.length, 'skill')} to review</span>}>
      <StudioError error={error} surface="card" testId="skill-proposals-error" />
      {rows.map((proposal) => <Proposal key={proposal.id} proposal={proposal} busy={busyById[proposal.id] || null} canDecide={canDecide} onDecide={decide} />)}
    </DetailFrame>
  )
}
