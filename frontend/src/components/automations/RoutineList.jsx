import { Fragment } from 'react'
import { modelChoicesFor } from '../../features/agent-hub/engineAgent.js'
import { openInChat } from '../../features/engine-chat/engineStatus.js'
import { effortName } from '../../lib/chatStatus.js'
import { friendlyModelLabel, relTime } from '../../lib/format.js'
import { useNotificationChannels } from '../../lib/notificationChannels.js'
import { decisionResult } from '../../lib/routineDecision.js'
import { openPrRows, scopeSummary } from '../../lib/routineGuards.js'
import { locked, menuOf, restingOf, routineOutcome, routineTitle, targetOf, whyWords } from '../../lib/routineRows.js'
import { isWebhook } from '../../lib/routineWebhook.js'
import { EVENT_LABELS, TEAM_MODES, routineFacts, routineTechnical, routineWhen, whenInside } from '../../lib/routinesCopy.js'
import AgentAvatar from '../AgentAvatar.jsx'
import AlertSubscription from '../AlertSubscription.jsx'
import SavedTeamIcon from '../cards/SavedTeamIcon.jsx'
import ClampedText from '../ClampedText.jsx'
import CollapsibleGroup from '../CollapsibleGroup.jsx'
import ErrorLine from '../ErrorLine.jsx'
import StateWord from '../StateWord.jsx'
import ListRow, { moveListFocus } from '../layout/ListRow.jsx'
import MoreButton from '../layout/MoreButton.jsx'
import Modal, { ModalHeader } from '../Modal.jsx'
import { Button } from '../ui/index.js'
import { DecisionFacts, useCanReviewDecision } from './RoutineDecision.jsx'
import RoutineProposals from './RoutineProposals.jsx'
import RoutineWebhook from './RoutineWebhook.jsx'

export function routineActions(row, busy, { onToggle, onRun, onEdit, onHistory, onDelete }) {
  const runWhy = row.activeRun ? "It's running now" : ''
  const { edit, removeWhy } = menuOf(row) || { edit: false, removeWhy: '' }
  const editWhy = locked(row) ? 'Wait for the current run to finish' : !edit ? 'Edit this routine in Hermes' : ''
  return [
    { id: 'routine-run', label: 'Run now', disabled: busy || Boolean(runWhy), title: runWhy, onSelect: () => onRun(row) },
    { id: 'routine-toggle', label: row.enabled ? 'Turn off' : 'Turn on', disabled: busy, onSelect: () => onToggle(row, !row.enabled) },
    { id: 'routine-edit', label: 'Edit', disabled: busy || Boolean(editWhy), title: editWhy, onSelect: () => onEdit(row) },
    { id: 'routine-history', label: 'History', onSelect: () => onHistory(row) },
    { type: 'sep' },
    { id: 'routine-delete', label: 'Delete routine', danger: true, disabled: busy || Boolean(removeWhy), title: removeWhy, onSelect: () => onDelete(row) },
  ]
}

// 상세 머리의 동작 - 주 동작 Run now 와 ⋯ 하나다. ⋯ 은 줄 메뉴에서 머리에 이미 선 Run now · 켜기를 뺀 것에 Technical details 를 더한다.
// 메뉴 줄은 옛 상세 단추의 testid(`routine-history` · `routine-delete`)를 그대로 든다
export function RoutineHeaderActions({ row, busy, actions, onTechnical }) {
  const [run, , edit, history, sep, remove] = routineActions(row, busy, actions)
  const more = [
    { ...edit, testId: 'routine-edit' },
    { ...history, testId: 'routine-history' },
    { id: 'routine-technical', label: 'Technical details', onSelect: () => onTechnical(row) },
    sep,
    { ...remove, testId: 'routine-delete' },
  ]
  return <>
    <Button variant="primary" data-testid="routine-run" disabled={run.disabled} title={run.title} onClick={run.onSelect}>Run now</Button>
    <MoreButton items={more} label="Routine actions" testId="routine-more" />
  </>
}

// 원래 일정 식 · 참조 같은 감사용 값은 상세에 펴지 않고 이 창에만 있다
export function RoutineTechnical({ row, onClose }) {
  return <Modal onClose={onClose} label="Technical details" size="lg" padded>
    <ModalHeader title="Technical details" onClose={onClose} />
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm" data-testid="routine-technical">
      {routineTechnical(row).map(({ key, label, value }) => <Fragment key={key}>
        <dt className="text-dim">{label}</dt>
        <dd className="text-ink break-words whitespace-pre-wrap font-mono" data-testid={`routine-technical-${key}`}>{value}</dd>
      </Fragment>)}
    </dl>
  </Modal>
}

export function RoutineOwnerFace({ target, roster, size = 24 }) {
  if (target.kind === 'team') return <SavedTeamIcon teamId={target.id} name={target.name} size={size} />
  return <AgentAvatar agent={roster.find((agent) => agent.id === target.id)} agentRef={target.id} size={size} />
}

// 빈 묶음은 머리도 세우지 않는다 - 목록이 비면 `On` · `Off` 대신 오른쪽 빈 화면 하나만 말한다. 묶음 머리에 건수는 없다(디자인 기준: 건수를 되풀이하지 않는다)
// 둘째 줄은 일정이다. 에이전트 이름은 왼쪽 얼굴이 말하므로 툴팁에만 두고, 팀의 얼굴은 멤버를 말하므로 팀 이름을 남긴다
export default function RoutineList({ groups, roster = [], teams = [], selected, onSelect, actions, busy, menuFor = null }) {
  const now = Date.now()
  const canReview = useCanReviewDecision()
  return <div onKeyDown={moveListFocus} data-testid="routine-list">
    {groups.filter(([, items]) => items.length > 0).map(([label, items]) => <section key={label} aria-label={label} className="mb-3">
      <h3 className="group-label px-2 py-1.5">{label}</h3>
      {items.map((row) => {
        const target = targetOf(row, { roster, teams })
        const name = routineTitle(row)
        const outcome = routineOutcome(row)
        const decision = decisionResult(row.definition, canReview)
        const failed = !row.activeRun && outcome.tone === 'err'
        const resting = restingOf(row, { now })
        const answer = decision && <StateWord tone={decision.tone}>{decision.label}</StateWord>
        let trail = null
        if (decision && ['warn', 'live', 'err'].includes(decision.tone)) trail = answer
        else if (row.activeRun) trail = <StateWord tone="live">Running</StateWord>
        else if (row.pendingProposals > 0) trail = `${row.pendingProposals} pending`
        else if (failed) trail = <StateWord tone="err">{outcome.label}</StateWord>
        else if (decision) trail = answer
        else if (resting) trail = <span className="text-dim" data-testid="routine-resting">Resting</span>
        const when = routineWhen(row, { now })
        const menuItems = menuFor ? menuFor(row, busy.has(row.id), actions) : routineActions(row, busy.has(row.id), actions)
        return <ListRow key={row.id} testId="automation-row" buttonTestId="routine-open" current={selected === row.id}
          face={<RoutineOwnerFace target={target} roster={roster} size={24} />}
          title={name} meta={target.kind === 'team' ? `${when} · ${target.name}` : when} titleAttr={target.name} trail={trail}
          onClick={() => onSelect(row.id)} menuItems={menuItems} menuLabel={`Actions for ${name}`} />
      })}
    </section>)}
  </div>
}

export function RoutineNotice({ notice, onRetry }) {
  return <div className="px-5 pt-3 space-y-1" data-testid="routine-notice">
    {notice.tone === 'err' ? <ErrorLine text={notice.text} raw={notice.detail} />
      : <p role="status" className="text-sm text-mut">{notice.text}</p>}
    {notice.retry && <button type="button" className="btn-secondary btn-sm" onClick={onRetry}>Try again</button>}
  </div>
}

// 상세의 몸통은 사실 표와 접힌 Alerts(에이전트 페이지와 같은 칸)다 - Run now · ⋯(Edit · History · Technical details · Delete routine)은 탭의 머리
// (RoutineHeaderActions)에 선다. 알림이 가는 때는 정의의 `notify` 가 정하고, 여기서는 받을 채널과 사건만 고른다(D182)
export function RoutineDetail({ row, roster = [], models = [], teams = [], projects = [], active = true, onOpenRun, openAgentPage, openTeamPage, onProposalsChanged }) {
  const [alerts, setAlerts] = useNotificationChannels(active, row.id)
  const target = targetOf(row, { roster, teams })
  const isTeam = target.kind === 'team'
  const result = row.activeRun ? { label: 'Running', tone: 'live', runId: row.activeChat ? null : row.activeRun } : routineOutcome(row)
  const reasonText = ['live', 'ok'].includes(result.tone) ? '' : whyWords(row.last_result)
  const now = Date.now()
  const resting = restingOf(row, { now })
  const facts = Object.fromEntries(routineFacts(row, { now, definition: row.definition }).map(({ key, value }) => [key, value]))
  const definition = row.definition || {}
  const project = definition.project_id ? projects.find((p) => p.project_id === definition.project_id) : null
  const eventTypes = Array.isArray(definition.events?.types) ? definition.events.types : []
  const guards = definition.guards || null
  const scopeText = scopeSummary(guards?.allowed_paths)
  const openPrs = openPrRows(definition.status?.open_prs)
  const prUrl = definition.status?.last_worktree?.pr_url || null
  const showLastPrLink = Boolean(prUrl && !openPrs.some((pr) => pr.url === prUrl))
  // 에이전트의 Routine 이나 Chat 에서 도는 Routine 을 켜는 것은 이 줄들까지의 허락이다(D823) - 고르지 않은 것은 줄이 없다
  const { chat } = definition
  const ranByTeam = isTeam && !chat                // 팀 실행기가 돌린다 - 모드, 가드레일, 제안은 그쪽의 것이다
  const agentFacts = ranByTeam ? [] : [
    ['model', 'Model', [chat?.model && friendlyModelLabel(modelChoicesFor(models, roster.find((agent) => agent.id === target.id)).entry, chat.model),
      chat && effortName(chat.effort)]],
    ['permission', 'Permission', [chat && facts.permission]],
    ['project', 'Project', [definition.project_id && (project?.name || definition.project_id), chat?.worktree && 'New worktree']],
    ['thread', 'Thread', [chat && facts.thread]],
  ].map(([key, label, parts]) => ({ key, label, value: parts.filter(Boolean).join(' · ') })).filter((fact) => fact.value)
  const openOwner = () => {
    if (isTeam) openTeamPage?.(target.id)
    else openAgentPage?.(target.id)
  }

  return <div className="px-5 py-6" data-testid="routine-details">
    <dl className="settings-group">
      <div className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">{isTeam ? 'Agent team' : 'Agent'}</dt>
        <dd className="flex-1 min-w-0 flex items-center gap-2 text-sm" data-testid="routine-facts-agent">
          <RoutineOwnerFace target={target} roster={roster} size={20} />
          <button type="button" className="link-btn text-left" onClick={openOwner}>{target.name}</button>
        </dd>
      </div>
      {ranByTeam && <div className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">Mode</dt>
        <dd className="flex-1 min-w-0 text-sm text-ink" data-testid="routine-facts-mode">
          {TEAM_MODES[definition.mode || 'research'] || definition.mode}
          {project && <span className="text-mut"> · {project.name} ({project.autonomy?.stage || 'N1'})</span>}
        </dd>
      </div>}
      {agentFacts.map(({ key, label, value }) => <div key={key} className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">{label}</dt>
        <dd className="flex-1 min-w-0 text-sm text-ink break-words" data-testid={`routine-facts-${key}`}>{value}</dd>
      </div>)}
      <div className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">Task</dt>
        <dd className="flex-1 min-w-0"><ClampedText text={facts.task || 'No task instructions'} testId="routine-facts-task" /></dd>
      </div>
      <div className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">Schedule</dt>
        <dd className="flex-1 min-w-0">
          <p className="text-sm text-ink" data-testid="routine-facts-schedule">{facts.schedule}</p>
          {resting ? <>
            <p className="settings-row-desc" data-testid="routine-facts-next-run">
              Resting until {whenInside(resting.until, '—', { now, timeZone: row.details.timezone })}
            </p>
            {resting.reason && <p className="settings-row-desc break-words" data-testid="routine-facts-rest-reason">{resting.reason}</p>}
          </> : row.enabled && row.next_run && <p className="settings-row-desc" data-testid="routine-facts-next-run">
            Next run {whenInside(row.next_run, '—', { now, timeZone: row.details.timezone })}
          </p>}
          {eventTypes.length > 0 && <p className="settings-row-desc" data-testid="routine-facts-events">
            Also triggers on {eventTypes.map((id) => EVENT_LABELS[id] || id).join(', ')}
          </p>}
        </dd>
      </div>
      <DecisionFacts definition={definition} />
      {isWebhook(definition.trigger) && <RoutineWebhook row={row} onOpenRun={onOpenRun} />}
      {ranByTeam && guards && <div className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">Guardrails</dt>
        <dd className="flex-1 min-w-0 text-xs text-mut" data-testid="routine-facts-guardrails">
          Max {guards.max_open_prs ?? 3} open PRs · {guards.quota_reserve_pct ?? 25}% quota reserve · {guards.scout?.kind === 'git_changed' ? 'Git change scout on' : 'Always run'}{scopeText ? ` · ${scopeText}` : ''}
        </dd>
      </div>}
      <div className="settings-row items-start">
        <dt className="settings-row-title w-24 shrink-0">Last run</dt>
        <dd className="flex-1 min-w-0 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          <StateWord tone={result.tone} data-testid="routine-facts-last-result">{reasonText ? `${result.label} · ${reasonText}` : result.label}</StateWord>
          {result.at && <span className="text-xs text-dim">{relTime(result.at)}</span>}
          {result.runId && onOpenRun && <button type="button" className="link-btn" onClick={() => onOpenRun(result.runId)}>Open run</button>}
          {!result.runId && row.thread && <button type="button" className="link-btn" onClick={() => openInChat(row.thread)}>Open in Chat</button>}
          {showLastPrLink && <a href={prUrl} target="_blank" rel="noreferrer" className="link-btn">Open pull request</a>}
          {openPrs.length > 0 && <ul className="w-full mt-1 space-y-1 text-xs" data-testid="routine-open-prs">
            {openPrs.map((pr, index) => <li key={pr.branch || pr.url || index} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-mut">
              {pr.url ? (
                <a href={pr.url} target="_blank" rel="noreferrer" className="link-btn">{pr.label}</a>
              ) : (
                <>
                  {pr.branch && <span className="font-mono text-ink">{pr.branch}</span>}
                  <span className="text-dim">{pr.prPending ? 'PR pending' : 'Local branch'}</span>
                </>
              )}
              {pr.checksLabel && <span className={pr.checks === 'failing' ? 'text-err' : 'text-dim'} title={pr.failingTitle || undefined}>{pr.checksLabel}</span>}
              {pr.changesRequested && <span className="text-warn">Changes requested</span>}
              {pr.headMoved && <span className="text-dim">Edited by a person</span>}
            </li>)}
          </ul>}
        </dd>
      </div>
    </dl>
    {alerts && <div className="mt-6">
      <CollapsibleGroup title="Alerts" testId="routine-alerts">
        <div className="px-4 py-3"><AlertSubscription target="routine" id={row.id} data={alerts} onSaved={setAlerts} /></div>
      </CollapsibleGroup>
    </div>}
    {ranByTeam && <RoutineProposals className="mt-6"
      routineId={row.id}
      routineName={routineTitle(row)}
      refreshKey={`${row.pendingProposals || 0}:${row.activeRun || ''}:${row.last_result?.at || ''}:${row.last_result?.run_id || ''}`}
      onChanged={onProposalsChanged}
    />}
  </div>
}
