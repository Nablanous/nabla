// 팀 상세의 활동 요약과 개선 제안(D914) - Members 바로 아래에 선다.
// 열릴 때와 팀을 저장한 뒤에 한 번씩만 읽는다. 이 기간에 차례가 없거나 처음 읽는 중이면 자리를 잡지 않고, 다시 읽는 동안은 앞의 답이 서 있다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { agentDisplayName } from '../../lib/nodeFamily.js'
import { studioError } from '../../lib/studioError.js'
import { changeAction, periodTitle, reviewFacts, workShares } from '../../lib/teamReview.js'
import AgentAvatar from '../AgentAvatar.jsx'
import { IconClock } from '../icons.jsx'
import StudioError from '../studio/StudioError.jsx'
import { Button } from '../ui/index.js'

const EMPTY = []

export default function TeamReview({
  teamId,
  active = true,
  refreshNonce = 0,
  pool = true,
  saved = null,
  roster = EMPTY,
  saving = false,
  removeReasonFor = null,
  onRemove = null,
  onAdd = null,
  onEditRole = null,
  onOpenAgent = null,
  onOpenRoutine = null,
  onOpenStudio = null,
}) {
  const [answer, setAnswer] = useState(null)      // { teamId, data, error } - 다른 팀의 답은 보이지 않는다
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    if (!active || !teamId) return undefined
    let live = true
    api.teamReview(teamId).then((res) => {
      // 기존 테스트 스텁이 `/api/structures/*` 에 팀 문서를 그대로 돌려줄 수 있다 - review 모양이 아니면 빈 것으로 읽는다
      if (live) setAnswer({ teamId, data: res && typeof res === 'object' && res.now && typeof res.now === 'object' ? res : null })
    }).catch((err) => {
      // 팀이 저장되기 전이거나 스텁이 없는 경로(404)는 조용히 비우고, 서버 · 네트워크 실패만 오류로 보인다
      if (live) setAnswer({ teamId, error: err?.status === 404 ? null : studioError(err, { doing: 'load team review' }) })
    })
    return () => { live = false }
  }, [teamId, active, refreshNonce, retry])

  const { data = null, error = null } = answer?.teamId === teamId ? answer : {}
  if (error) return <StudioError error={error} onRetry={() => setRetry((value) => value + 1)} testId="team-review-error" />
  if (!data?.now?.turns) return null

  const title = periodTitle(data.period?.id)
  const facts = reviewFacts(data)
  const work = workShares(data.now, 5)
  const changes = Array.isArray(data.changes) ? data.changes : EMPTY
  const agentsById = new Map(roster.map((agent) => [agent.id, agent]))
  const nodesById = new Map((saved?.graph?.nodes || EMPTY).map((node) => [node.id, node]))
  const peopleByNode = new Map((data.now.people || EMPTY).filter((p) => p?.node_id).map((p) => [p.node_id, p]))

  const trigger = (action, change, node) => {
    if (action.kind === 'remove' && node) {
      const agent = node.agent_ref ? agentsById.get(node.agent_ref) : null
      const runner = agentDisplayName(agent, node.agent_ref || node.id)
      onRemove?.(node, runner)
    } else if (action.kind === 'add' && change.target?.id) {
      onAdd?.(change.target.id)
    } else if (action.kind === 'edit-role' && node) {
      onEditRole?.(node)
    } else if (action.kind === 'open-agent' && change.target?.id) {
      onOpenAgent?.(change.target.id)
    } else if (action.kind === 'open-routine' && change.target?.id) {
      onOpenRoutine?.(change.target.id)
    } else if (action.kind === 'open-studio') {
      onOpenStudio?.()
    }
  }

  return <>
    <section className="space-y-2" aria-label={title} data-testid="team-review-summary">
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      <div className="settings-group">
        {facts.map((fact) => (
          <div key={fact.key} className="settings-row" data-testid={`team-review-fact-${fact.key}`}>
            <span className="settings-row-title shrink-0">{fact.label}</span>
            <span className="min-w-0 text-right text-sm tabular-nums text-mut" title={fact.tip || undefined}>{fact.value}</span>
          </div>
        ))}
        {work.length > 0 && (
          <div className="settings-row items-start" data-testid="team-review-work">
            <span className="settings-row-title shrink-0 pt-0.5">Work</span>
            <div className="flex min-w-0 flex-wrap items-center justify-end gap-x-3 gap-y-1.5">
              {work.map((item) => (
                <span key={item.key} className="inline-flex min-w-0 items-center gap-1.5 text-sm text-mut" title={item.name} data-testid="team-review-share">
                  <AgentAvatar agent={item.agentId ? agentsById.get(item.agentId) || null : null} agentRef={item.agentId} size={20} label={item.name} />
                  <span className="tabular-nums">{item.shareText}</span>
                </span>
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
    {changes.length > 0 && (
      <section className="space-y-2" aria-label="Suggested changes" data-testid="team-review-changes">
        <h3 className="text-sm font-medium text-ink">Suggested changes</h3>
        <div className="settings-group">
          {changes.map((change, index) => {
            const target = change.target || {}
            const node = target.type === 'member' ? nodesById.get(target.id) || null : null
            const agentId = target.type === 'agent' ? target.id
              : target.type === 'member' ? (node?.agent_ref || peopleByNode.get(target.id)?.agent_id || null) : null
            const agent = agentId ? agentsById.get(agentId) || null : null
            const removeReason = node && removeReasonFor ? removeReasonFor(node) : ''
            const action = changeAction(change, {
              pool,
              removeReason,
              canOpenAgent: Boolean(onOpenAgent),
              hasNode: Boolean(node),
            })
            const face = target.type === 'routine'
              ? <IconClock size={20} className="text-dim" />
              : <AgentAvatar agent={agent} agentRef={agentId} size={24} />
            return (
              <div key={`${change.kind}:${target.type || ''}:${target.id || ''}:${index}`}
                className="settings-row flex-nowrap items-center gap-3"
                data-testid="team-review-change" data-kind={change.kind}>
                <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center">{face}</span>
                <div className="settings-row-text min-w-0 flex-1">
                  <div className="settings-row-title break-words">{change.title}</div>
                  <div className="settings-row-desc break-words">{change.fact}</div>
                </div>
                <Button variant={action.variant} size="sm" className="shrink-0 whitespace-nowrap"
                  disabled={saving || action.disabled} title={action.title || undefined}
                  onClick={() => trigger(action, change, node)}>
                  {action.label}
                </Button>
              </div>
            )
          })}
        </div>
      </section>
    )}
  </>
}
