import { useContext, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { addPoolMember, modelForAgent, DEFAULT_MEMBER_INSTRUCTIONS } from '../../lib/teamDoc.js'
import { openRoutine } from '../../lib/projectNav.js'
import { useRun } from '../../lib/useRun.js'
import { WORKSPACE_KEYS, useStoredString } from '../../lib/storage.js'
import { displayName, relTime, statusLabel } from '../../lib/format.js'
import { outerLabel } from '../../lib/privateText.js'
import { studioError } from '../../lib/studioError.js'
import { refreshTeams, useLiveBundles } from '../../lib/liveData.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import { bundleSummary } from '../../lib/teamCopy.js'
import { teamMembers } from '../../lib/teamMembers.js'
import { rosterById } from '../../lib/nodeFamily.js'
import { canConduct, conductorOf, conducts, forgetMembers, isPool, leadLabel, minMembers, poolMembers, setSwarmSetting, specialistsOf, SWARM, teamMode } from '../../lib/orchestration.js'
import { removeNodes } from '../../lib/graphEdit.js'
import { waitingNodes } from '../../lib/liveState.js'
import { hasSwarm } from '../../lib/swarm.js'
import { stateTone } from '../../lib/statusStyle.js'
import { RepositoryNavigation } from '../../features/repository/navigation.js'
import { iconMembers, teamReadiness } from '../../features/agent-hub/teamCard.js'
import { useEngineTeamToggle } from '../../features/agent-hub/EngineTeamAccess.jsx'
import { teamChatEntry } from '../../features/engine-chat/engineChat.js'
import { openTeamInChat, useEngineAgents, useEngineStatus } from '../../features/engine-chat/engineStatus.js'
import { useFocusHandoff } from '../../features/marketplace/useFocusHandoff.js'
import TeamForm from '../../features/agent-hub/TeamForm.jsx'
import { FlowShape, LeadShape } from '../../features/agent-hub/TeamShape.jsx'
import TeamIcon from '../cards/TeamIcon.jsx'
import { useAsk } from '../AskBox.jsx'
import DetailFrame, { DETAIL_FACE } from '../DetailFrame.jsx'
import EmptyState from '../EmptyState.jsx'
import { EMPTY_ROSTER } from '../ExecutionView.jsx'
import BuildProgress from '../BuildProgress.jsx'
import RunSessions from '../session/RunSessions.jsx'
import SwarmView from '../swarm/SwarmView.jsx'
import { RunSheet } from '../build/RunSheet.jsx'
import { ApprovalsBar } from '../build/RunPanels.jsx'
import RepositoryWarnings from '../../features/repository/RepositoryWarnings.jsx'
import CollapsibleGroup from '../CollapsibleGroup.jsx'
import { PrivateInline } from '../PrivateText.jsx'
import MoreButton from '../layout/MoreButton.jsx'
import Modal, { ModalActions, ModalHeader } from '../Modal.jsx'
import Skeleton, { SkeletonLines, soon } from '../Skeleton.jsx'
import StateWord from '../StateWord.jsx'
import StudioError from '../studio/StudioError.jsx'
import { Button } from '../ui/index.js'
import { IconChevronRight, IconPlus, IconUsers } from '../icons.jsx'
import TeamReview from './TeamReview.jsx'
import TeamTasks from './TeamTasks.jsx'

const NONE = []

export function teamRunWhyNot(doc, roster, teams) {
  const readiness = teamReadiness(doc.graph, {
    agents: roster ? rosterById(roster) : null,
    teams: teams ? Object.fromEntries(teams.map((team) => [team.meta.id, team.meta.name])) : null,
  })
  if (readiness.state !== 'ready') return readiness.reason
  const swarm = teamMode(doc) === SWARM
  if ((swarm || conducts(doc)) && !canConduct(poolMembers(doc).find((node) => node.id === conductorOf(doc, roster)), roster)) {
    return `Choose an agent that can ${swarm ? 'coordinate' : 'lead'}`
  }
  return ''
}

function EditRole({ node, onSave, onClose }) {
  const initialTitle = node.role?.title || ''
  const initialInstructions = node.role_prompt === DEFAULT_MEMBER_INSTRUCTIONS ? '' : node.role_prompt || ''
  const [title, setTitle] = useState(initialTitle)
  const [instructions, setInstructions] = useState(initialInstructions)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const writing = useRef(false)
  const { askConfirm, askEl } = useAsk()
  const dirty = title !== initialTitle || instructions !== initialInstructions
  const save = async () => {
    if (writing.current) return false
    writing.current = true
    setBusy(true)
    setProblem(null)
    try {
      await onSave((doc) => {
        const member = doc.graph.nodes.find((entry) => entry.id === node.id)
        if (title.trim()) member.role = { ...member.role, title: title.trim() }
        else if (member.role) delete member.role.title
        member.role_prompt = instructions.trim() || DEFAULT_MEMBER_INSTRUCTIONS
      })
      onClose()
      return true
    } catch (error) {
      setProblem(studioError(error, { doing: 'save the role' }))
      return false
    } finally {
      writing.current = false
      setBusy(false)
    }
  }
  const close = async () => {
    if (!writing.current && (!dirty || await askConfirm('Discard unsaved changes?', { danger: true, confirmLabel: 'Discard' }))) onClose()
  }
  useDirtyGuard({ label: 'Agent Hub · Edit role', dirty, save, discard: onClose })
  return <>
    <Modal label="Edit role" onClose={close} size="md" padded>
      <ModalHeader title="Edit role" onClose={busy ? undefined : close} />
      <form onSubmit={(event) => { event.preventDefault(); save() }}>
        <fieldset disabled={busy} className="space-y-3">
          <label className="block text-sm text-ink">Title
            <input className="input mt-1 block w-full" value={title} maxLength={120} onChange={(event) => setTitle(event.target.value)} />
          </label>
          <label className="block text-sm text-ink">Instructions
            <textarea className="input mt-1 block w-full resize-y" rows={5} value={instructions} onChange={(event) => setInstructions(event.target.value)} />
          </label>
        </fieldset>
        <StudioError error={problem} />
        <ModalActions>
          <button type="button" className="btn-secondary" onClick={close} disabled={busy}>Cancel</button>
          <button type="submit" className="btn-primary btn-lg" disabled={busy || !dirty}>{busy ? 'Saving…' : 'Save'}</button>
        </ModalActions>
      </form>
    </Modal>
    {askEl}
  </>
}

export default function TeamDetail({ id, active = true, onBack = null, registry, onEdit, onOpenRuns, onEditForm,
  menuItems = () => NONE, refreshNonce, runRequest = 0, hasStudioDraft = false, teams = null }) {
  const navigate = useContext(RepositoryNavigation)
  const roster = registry?.roster || EMPTY_ROSTER
  const [saved, setSaved] = useState(null)
  const [error, setError] = useState(null)
  const [history, setHistory] = useState(null)
  const [historyError, setHistoryError] = useState(null)
  const [retry, setRetry] = useState(0)
  const [roleNode, setRoleNode] = useState(null)
  const [adding, setAdding] = useState(false)
  const [tasksOpen, setTasksOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState(null)
  const [reviewNonce, setReviewNonce] = useState(0)
  const savedGen = useRef(0)
  const writing = useRef(false)
  const { askConfirm, askEl } = useAsk()
  const [sheetOpen, setSheetOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [workspace, setWorkspace] = useStoredString(WORKSPACE_KEYS.run, '', null, { seedFrom: WORKSPACE_KEYS.legacy })
  const [permission, setPermission] = useStoredString('nabla.run.permission', 'full', ['full', 'edits', 'plan', 'research'])
  const [wsWarn, setWsWarn] = useState(false)
  const [starting, setStarting] = useState(false)
  const startingRef = useRef(false)
  const [runError, setRunError] = useState('')
  const [stopError, setStopError] = useState(null)
  const [progressNode, setProgressNode] = useState(null)
  const run = useRun()
  const running = run.status === 'running'
  const access = useEngineTeamToggle(id, active)
  // Chat 에서 이 팀의 리더와 대화한다 - 엔진이 구성된 판에만 단추가 서고, 엔진 목록에 그 팀의 줄이 Chat 에 있을 때만 열린다
  const engineStatus = useEngineStatus(active)
  const engineAgents = useEngineAgents(active && engineStatus.status?.configured === true)
  const chat = teamChatEntry(engineStatus, engineAgents, id)
  const bundles = useLiveBundles(active && (saved?.repository_bundles || []).length > 0)
  // 초점을 쥔 요소(Retry · 몸의 단추)가 다시 그린 그림에서 빠지면 제목이 받는다 - Retry 가 성공해 오류 칸이 걷혀도 BODY 로 떨어지지 않는다
  const titleRef = useRef(null)
  const focus = useFocusHandoff({ active, fallback: () => titleRef.current })

  // 이 팀의 도는 실행을 묻는다. 아래의 팀 읽기가 이 답을 잠깐 기다려 함께 그린다 - 뒤늦게 붙은 실행이 단추 줄을 밀지 않게
  const runsRead = useRef(null)
  useEffect(() => {
    let live = true
    if (active && !running) runsRead.current = api.activeRuns().then((rows) => {
      const item = rows.find((row) => row.structure_id === id)
      if (live && item && item.run_id !== run.runId && !startingRef.current) run.attach(item.run_id)
    }).catch(() => {})
    return () => { live = false }
  }, [id, active, running, run.runId, run.attach])
  useEffect(() => {
    if (!active) return undefined
    let live = true
    const gen = savedGen.current
    Promise.all([api.structure(id), soon(runsRead.current)]).then(([doc]) => {
      if (live && gen === savedGen.current) { setSaved(doc); setError(null) }
    }).catch((e) => {
      if (!live || gen !== savedGen.current) return
      const problem = studioError(e, { doing: 'open the team' })
      setError(e.status === 404 ? { ...problem, line: 'This team was deleted or never saved' } : problem)
    })
    return () => { live = false }
  }, [id, active, refreshNonce, retry])
  useEffect(() => {
    if (!active) return undefined
    let live = true
    api.recentTeamRuns(id).then((rows) => {
      if (live) { setHistory(rows); setHistoryError(null) }
    }).catch((e) => {
      if (live) setHistoryError(studioError(e, { doing: 'load recent runs' }))
    })
    return () => { live = false }
  }, [id, active, run.status, retry])

  const why = saved && (running ? 'This team is running now' : teamRunWhyNot(saved, registry?.roster, teams))
  const openRunSheet = () => { setRunError(''); setWsWarn(false); setSheetOpen(true) }
  useEffect(() => { if (runRequest) openRunSheet() }, [runRequest])
  const openAgentPage = (agentId) => navigate?.({ kind: 'agent', agentId })
  const acceptSaved = (doc) => { savedGen.current += 1; setSaved(doc); setError(null) }
  const acceptEdited = (doc) => { acceptSaved(doc); setReviewNonce((value) => value + 1) }
  const saveChange = async (change, base = saved) => {
    if (writing.current) throw new Error('A change is already being saved')
    writing.current = true
    setSaving(true)
    setSaveError(null)
    try {
      const doc = structuredClone(base)
      const next = change(doc) || doc
      acceptEdited(await api.saveStructure(next))
      refreshTeams(true).catch(() => {})
    } finally {
      writing.current = false
      setSaving(false)
    }
  }
  const changeMember = (change) => saveChange(change).catch((e) => setSaveError(studioError(e, { doing: 'save the team' })))
  const startRun = async () => {
    if (startingRef.current || why) return
    startingRef.current = true
    setStarting(true)
    setRunError('')
    setStopError(null)
    try {
      const gen = savedGen.current
      const document = await api.structure(id)
      if (gen === savedGen.current) acceptSaved(document)
      const workspacePolicy = document.policy?.workspace || 'none'
      if (workspacePolicy === 'required' && !workspace.trim()) { setWsWarn(true); return }
      await run.start({ query, structure: document, mode: 'manual', permission,
        ...(workspacePolicy !== 'none' && workspace.trim() ? { workspace: workspace.trim() } : {}) })
      setSheetOpen(false)
      setProgressNode(null)
    } catch (e) { setRunError(e) }
    finally { startingRef.current = false; setStarting(false) }
  }

  if (!active) return null
  // 머리는 읽는 중 · 못 읽음 · 선 상세가 같은 자리다 - Back 이 늘 서고, 제목(초점을 받는 `.pane-title`)은 같은 요소라 상세가 서도 초점이 그 자리에 남는다.
  // 상세를 읽기 전의 제목은 목록 줄(`teams`)의 이름이다. 종류 · 수 · 모양을 적는 줄은 없다 - 팀 그림이 말한다
  const listed = teams?.find((team) => team.meta?.id === id) || null
  const doc = saved || listed
  const title = displayName(doc?.meta?.name) || id
  const frame = (body, { testId = undefined, actions = null } = {}) => (
    <DetailFrame wide testId={testId} titleAs="h2" titleRef={titleRef} onFocus={focus.track} onBack={onBack} backTestId="team-detail-back"
      face={<TeamIcon members={iconMembers(doc?.graph, rosterById(roster))} size={DETAIL_FACE} />} title={<PrivateInline text={title} />} outerTitle={outerLabel(title, id)}
      blurb={doc?.meta?.description || ''} actions={actions}>{body}</DetailFrame>
  )
  if (error) return frame(<StudioError error={error} onRetry={() => setRetry((value) => value + 1)} testId="team-open-error" />)
  if (!saved) return frame(<div role="status" className="space-y-6" data-testid="team-detail-loading">
    <span className="sr-only">Loading team</span>
    <Skeleton className="h-56 w-full" />
    <SkeletonLines rows={3} />
  </div>)

  const pool = isPool(saved)
  const mode = teamMode(saved)
  const swarm = mode === SWARM
  const lead = pool ? conductorOf(saved, roster) : ''
  const specialists = swarm ? specialistsOf(saved) : NONE
  const nodes = poolMembers(saved)
  const allNodes = new Map(saved.graph.nodes.map((node) => [node.id, node]))
  // 멤버 제거 가능 여부와 확인 흐름 - 그림 메뉴와 TeamReview 의 Remove 단추가 같은 규칙을 쓴다
  const removePlan = (node) => {
    const remaining = nodes.filter((item) => item.id !== node.id)
    const nextLead = remaining.find((item) => canConduct(item, roster))
    const reason = remaining.length < minMembers(mode) ? `Keep at least ${swarm ? 'one agent' : 'two agents'} in the team`
      : !nextLead ? `Keep an agent that can ${swarm ? 'coordinate' : 'lead'}` : ''
    return { nextLead, reason }
  }
  const removeMember = async (node, runner) => {
    const { nextLead, reason } = removePlan(node)
    if (reason || !await askConfirm(`Remove ${runner}?`, { danger: true, confirmLabel: 'Remove' })) return
    changeMember((doc) => {
      removeNodes(doc.graph, [node.id])
      forgetMembers(doc, [node.id])
      if (node.id === lead) doc.policy.orchestration.conductor = nextLead.id
    })
  }
  // 그림의 칸 하나 - 동적 팀은 에이전트의 이름 아래에 맡은 역할이, 워크플로는 하는 일 아래에 맡은 에이전트가 선다. 둘이 같은 말이면 한 번만 적는다. 모델은 툴팁이다
  const cellOf = ({ node, agent, agentRef, runner, role, kind, modelId, submodel }) => {
    const editable = pool && nodes.some((entry) => entry.id === node.id)
    const { reason } = removePlan(node)
    const special = specialists.includes(node.id)
    const lastFree = !special && nodes.every((item) => item.id === node.id || specialists.includes(item.id))
    const items = [
      editable && node.id !== lead && canConduct(node, roster) && { id: 'make-lead', label: `Make ${leadLabel(mode).toLowerCase()}`, disabled: saving,
        onSelect: () => changeMember((doc) => { doc.policy.orchestration.conductor = node.id }) },
      editable && swarm && { id: 'specialist', label: special ? 'Take any piece' : 'Make specialist', disabled: saving || lastFree,
        title: lastFree ? 'Keep an agent that takes any piece' : 'A specialist only takes pieces that fit its role',
        onSelect: () => changeMember((doc) => setSwarmSetting(doc, 'specialists',
          special ? specialists.filter((other) => other !== node.id) : [...specialists, node.id])) },
      editable && { id: 'edit-role', label: 'Edit role…', disabled: saving, onSelect: () => setRoleNode({ node, base: saved }) },
      editable && { type: 'sep' },
      editable && { id: 'remove-member', label: 'Remove from team', danger: true, disabled: saving || Boolean(reason), title: reason,
        onSelect: () => removeMember(node, runner) },
    ].filter(Boolean)
    const model = modelForAgent(agent, registry?.models, node.model)
    const missing = kind === 'agent' && !agent && Boolean(registry?.roster)
    const part = node.id === lead ? leadLabel(mode) : special && 'Specialist'
    const name = pool ? runner : role
    const under = missing ? 'Not registered here' : [...new Set(pool ? [part, node.role?.title] : [runner])].filter((text) => text && text !== name).join(' · ')
    return {
      id: node.id, kind, agentRef, agent: agent || (kind === 'model' ? { engine: { model_id: modelId, submodel } } : null),
      name, sub: under, warn: missing, items, menuLabel: `Actions for ${runner}`,
      title: [agent ? `Open ${runner}` : runner, model].filter(Boolean).join(' · '), onOpen: agent && navigate ? () => openAgentPage(agentRef) : null,
    }
  }
  const members = teamMembers(saved, roster, registry?.models).flatMap((group) => group.members.map(({ id: memberId, role }) => cellOf({ ...group, node: allNodes.get(memberId), role })))
  const shaped = pool ? [...members.filter((member) => member.id === lead), ...members.filter((member) => member.id !== lead)] : members
  const headerItems = menuItems(saved, { openRunSheet, runWhyNot: why, onEditForm: () => onEditForm?.(saved), access: access.item })
  const graph = run.events.find((event) => event.event === 'run_start')?.structure || saved
  const bundleInfo = bundleSummary(saved.repository_bundles, bundles)
  const swarmRun = swarm && hasSwarm(graph, null, run.events)         // 스웜 팀의 실행은 목록이 아니라 지도로 보인다
  const approvals = swarmRun ? waitingNodes(run.events) : NONE        // 도구 허락 - 다른 팀은 그 에이전트의 대화 안에 선다
  const stop = <Button variant="danger" size="sm" onClick={async () => {
    const e = await run.stop()
    if (e) setStopError(studioError(e, { doing: 'stop the run' }))
  }}>Stop</Button>

  return frame(<>
    <StudioError error={saveError || access.error || stopError} />
    {running && <section className="card overflow-hidden" aria-label="Live run">
      <RepositoryWarnings warnings={run.warnings} structure={graph} />
      {swarmRun ? <>
        <div className="h-[30rem]">
          <SwarmView runId={run.runId} events={run.events} live roster={roster} models={registry?.models} actions={<>
            {onOpenRuns && <Button variant="ghost" size="sm" onClick={() => onOpenRuns(run.runId)}>Open in Runs <IconChevronRight size={14} /></Button>}
            {stop}
          </>} />
        </div>
        {approvals.length > 0 && <ApprovalsBar runId={run.runId} items={approvals} structure={graph} roster={roster} onReview={setProgressNode} />}
      </> : <>
        <BuildProgress key={run.runId} structure={graph} events={run.events} runId={run.runId} live roster={roster}
          selectedNode={progressNode} onSelect={setProgressNode} onOpenRuns={onOpenRuns} status={run.status} view="sessions" className="" actions={stop} />
        <div className="h-[32rem]"><RunSessions structure={graph} events={run.events} runId={run.runId} live roster={roster} /></div>
      </>}
    </section>}
    <section className="card" aria-label="Members" data-testid="team-members">
      {!shaped.length ? <EmptyState icon={IconUsers} title={pool ? 'No agents yet' : 'No steps yet'} />
        : pool ? <LeadShape members={shaped} /> : <FlowShape graph={saved.graph} members={shaped} />}
      {pool && <div className="flex justify-center px-4 pb-3">
        <button type="button" className="btn-ghost btn-sm" disabled={saving} onClick={() => setAdding(true)}><IconPlus size={14} />Add agents</button>
      </div>}
    </section>
    <TeamReview
      teamId={id}
      active={active}
      refreshNonce={(refreshNonce || 0) + reviewNonce}
      pool={pool}
      saved={saved}
      roster={roster}
      saving={saving}
      removeReasonFor={(node) => removePlan(node).reason}
      onRemove={removeMember}
      onAdd={(agentId) => changeMember((doc) => addPoolMember(doc, agentId, roster))}
      onEditRole={(node) => setRoleNode({ node, base: saved })}
      onOpenAgent={navigate ? openAgentPage : null}
      onOpenRoutine={openRoutine}
      onOpenStudio={onEdit}
    />
    <div className="relative">
      <CollapsibleGroup title="Recent runs" testId="team-recent-runs">
        <StudioError error={historyError} onRetry={() => setRetry((value) => value + 1)} className="px-4 py-3" />
        {!history && !historyError && <SkeletonLines rows={3} className="px-4 py-3" label="Loading recent runs" />}
        {history?.length === 0 && !historyError && <p className="settings-row text-sm text-dim">No runs yet</p>}
        {history?.map((row) => <button key={row.run_id} type="button" className="settings-row w-full text-left hover:bg-hover gap-2"
          data-testid="team-recent-run" data-run-id={row.run_id} onClick={() => onOpenRuns?.(row.run_id)}>
          <span className="text-sm text-ink truncate flex-1">{row.query || 'Run'}</span>
          <StateWord tone={stateTone(row.status)} className="shrink-0"><span className={row.status === 'completed' ? 'sr-only' : ''}>{statusLabel(row.status)}</span></StateWord>
          <span className="text-xs text-dim shrink-0">{relTime(row.timestamp)}</span>
        </button>)}
      </CollapsibleGroup>
      <button type="button" className="link-btn absolute top-3.5 right-11 text-xs" onClick={() => navigate?.('runs')}>Open in Runs</button>
    </div>
    <CollapsibleGroup title="Tasks" testId="team-tasks-group"
      onToggle={(event) => { if (event.target === event.currentTarget) setTasksOpen(event.currentTarget.open) }}>
      <TeamTasks teamId={id} active={active && tasksOpen} />
    </CollapsibleGroup>
    {bundleInfo.ids.length > 0 && <details className="text-xs text-dim">
      <summary className="cursor-pointer" data-testid="team-bundles">{bundleInfo.text}</summary>
      <div className="mt-1 font-mono text-mut">{bundleInfo.ids.join(', ')}</div>
    </details>}
    <button type="button" className="link-btn self-start text-xs" onClick={onEdit}>Customize workflow in Studio →</button>
    {sheetOpen && <RunSheet working={saved} agentBy={rosterById(roster)} query={query} setQuery={setQuery} workspace={workspace}
      setWorkspace={(value) => { setWorkspace(value); setWsWarn(false) }} wsWarn={wsWarn} permission={permission}
      setPermission={setPermission} runWhyNot={why} onRun={startRun} onClose={() => setSheetOpen(false)}
      starting={starting} error={runError} savedVersion={hasStudioDraft} />}
    {roleNode && <EditRole node={roleNode.node} onSave={(change) => saveChange(change, roleNode.base)} onClose={() => setRoleNode(null)} />}
    {adding && <TeamForm doc={saved} registry={registry} focusAgents onSaved={acceptEdited} onClose={() => setAdding(false)} />}
    {askEl}
  </>, {
    testId: 'team-detail',
    actions: <>
      <button type="button" className="btn-primary shrink-0" disabled={Boolean(why)} title={why || undefined} onClick={openRunSheet}>Run with team</button>
      {chat.shown && <button type="button" className="btn-secondary shrink-0" disabled={!chat.open} title={chat.open ? "Chat with this team's lead" : chat.reason || undefined}
        onClick={() => openTeamInChat(chat.agentId)} data-testid="team-chat">Chat</button>}
      <MoreButton items={headerItems} label="Team actions" testId="team-actions" />
    </>,
  })
}
