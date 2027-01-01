import { useContext, useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { commitAgentRoutine, refreshAgentRoutines, useLiveAgentRoutines, useLiveProjects, useLiveRegistry, useLiveTeams } from '../lib/liveData.js'
import { errorText } from '../lib/errorText.js'
import { openInChat } from '../features/engine-chat/engineStatus.js'
import { locked, routineTitle, runNotice, targetOf } from '../lib/routineRows.js'
import { agentRoutineRows } from '../lib/routinesCopy.js'
import { useAccessStatus } from '../lib/access/accessStatus.js'
import { readStored, writeStored } from '../lib/storage.js'
import { RepositoryNavigation } from '../features/repository/navigation.js'
import ActivityIndicator from '../components/ActivityIndicator.jsx'
import CreateWithAgentDialog, { useAssistedCreateAvailable } from '../components/CreateWithAgentDialog.jsx'
import EmptyState from '../components/EmptyState.jsx'
import { isAssistedCreateAvailable } from '../features/chat/assistedCreateHandoff.js'
import ErrorLine from '../components/ErrorLine.jsx'
import Modal, { ModalActions, ModalHeader } from '../components/Modal.jsx'
import SearchField from '../components/SearchField.jsx'
import { Button, ErrorState } from '../components/ui/index.js'
import HostSelector from '../components/ui/HostSelector.jsx'
import SplitView from '../components/layout/SplitView.jsx'
import SplitNavHeader from '../components/layout/SplitNavHeader.jsx'
import Skeleton, { SkeletonLines } from '../components/Skeleton.jsx'
import Switch from '../components/Switch.jsx'
import Toast from '../components/Toast.jsx'
import { IconClock, IconPlus, IconSearch, IconX } from '../components/icons.jsx'
import { useConnectHosts } from '../lib/connectHosts.js'
import RoutineEditor, { TASK_LIMIT } from '../components/automations/RoutineEditor.jsx'
import { DecisionFacts } from '../components/automations/RoutineDecision.jsx'
import RoutineHistory from '../components/automations/RoutineHistory.jsx'
import { OtherRoutineDetail, OtherRoutineNav, useOtherRoutines } from '../components/automations/OtherRoutines.jsx'
import RoutineList, { RoutineDetail, RoutineHeaderActions, RoutineNotice, RoutineTechnical } from '../components/automations/RoutineList.jsx'
import { Notice } from '../components/ui/index.js'
import AccountDependencyDialog from '../features/accounts/AccountDependencyDialog.jsx'
import { orphanNoticeTitle } from '../features/accounts/accountDependencyModel.js'
import { useAccountOrphans } from '../features/accounts/useAccountOrphans.js'

const NONE = []
const byName = (a, b) => routineTitle(a).localeCompare(routineTitle(b))
const nextTime = (row) => Date.parse(row.next_run) || Infinity

function failure(error, doing) {
  const { line, detail } = errorText(error, { doing })
  return { text: line, detail, tone: 'err' }
}

export default function Automations({ active = true, ownerRequest = null, focusRequest = null, onOpenRun, onOpenAgent, onOpenTeam }) {
  const data = useLiveAgentRoutines(active)
  const registry = useLiveRegistry()
  const roster = registry.roster || NONE
  const models = registry.models || NONE
  const teams = useLiveTeams(active).rows || NONE
  const projects = useLiveProjects(active).projects || NONE
  const navigate = useContext(RepositoryNavigation)
  const { status } = useAccessStatus()
  const selectionKey = `nabla.routines.selection.${status?.person?.id || 'local'}`
  // Nabla 가 쥔 Routine 만 줄이 된다(D745) - Hermes 원본 cron 은 목록 · On/Off 수 · 거름 어디에도 서지 않는다
  const rows = agentRoutineRows(data.definitions)
  const latest = useRef(rows)
  latest.current = rows
  const connect = useConnectHosts()
  const [otherId, setOtherId] = useState(null)          // 고른 다른 컴퓨터. 이 탭만의 고름이고 끊기면 이 PC 로 돌아온다(D919)
  const other = connect.hosts.find((host) => host.id === otherId && !host.isSelf && host.connected) || null
  const [ownerFilter, setOwnerFilter] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [search, setSearch] = useState('')
  const [selection, setSelection] = useState(null)
  const [pane, setPane] = useState('list')
  const remote = useOtherRoutines(other, active, { search, setPane })
  const [editor, setEditor] = useState(null)
  const [history, setHistory] = useState(null)
  const [technical, setTechnical] = useState(null)
  const [removing, setRemoving] = useState(null)
  const [rowBusy, setRowBusy] = useState(() => new Set())
  const [notices, setNotices] = useState(() => new Map())
  const [review, setReview] = useState(null)
  const [toast, setToast] = useState(null)
  const [assistedRoutine, setAssistedRoutine] = useState(null)
  const assistedCreate = useAssistedCreateAvailable()
  const [orphanDialogOpen, setOrphanDialogOpen] = useState(false)
  const orphans = useAccountOrphans(active && !other)
  const busyRows = useRef(new Set())
  const searchField = useRef(null)
  const selectedRef = useRef(null)

  const ownerName = (row) => targetOf(row, { roster, teams }).name
  const filterLabel = (id) => {
    const sq = teams.find((s) => s?.meta?.id === id)
    if (sq) return sq.meta.name || id
    return targetOf({ owner: { kind: 'agent', id } }, { roster, teams }).name
  }
  const query = search.trim().toLowerCase()
  const matches = rows.filter((row) => (!ownerFilter || row.owner.id === ownerFilter) &&
    (!query || routineTitle(row).toLowerCase().includes(query) || ownerName(row).toLowerCase().includes(query)))
  const on = matches.filter((row) => row.enabled).sort((a, b) => (nextTime(a) - nextTime(b)) || byName(a, b))
  const off = matches.filter((row) => !row.enabled).sort(byName)
  const items = [...on, ...off]
  const selectedId = selection?.key === selectionKey ? selection.id : readStored(selectionKey)
  const current = items.find((row) => row.id === selectedId) || items[0]
  selectedRef.current = current?.id

  const select = (id) => {
    setSelection({ key: selectionKey, id })
    writeStored(selectionKey, id)
    setPane(id ? 'detail' : 'list')
  }
  useEffect(() => { if (otherId && !other) setOtherId(null) }, [otherId, other])
  useEffect(() => { if (searchOpen) searchField.current?.focus() }, [searchOpen])
  useEffect(() => {
    if (!ownerRequest) return
    setOtherId(null)
    if (ownerRequest.newTeamRoutine) {
      setOwnerFilter('')
      setSearch('')
      const manual = { team: ownerRequest.team || '', project: ownerRequest.projectId || '' }
      if (isAssistedCreateAvailable()) setAssistedRoutine({ manual, context: { runner: 'team', ownerId: ownerRequest.team || '' } })
      else setEditor(manual)
      return
    }
    if (ownerRequest.routineId) {
      setOwnerFilter('')
      setSearch('')
      select(ownerRequest.routineId)
      return
    }
    setOwnerFilter(ownerRequest.id || '')
    setSearch('')
    setPane('list')
  }, [ownerRequest])
  useEffect(() => {
    if (!focusRequest) return
    setOtherId(null)
    setOwnerFilter('')
    setSearch('')
    select(focusRequest.id)
    refreshAgentRoutines(true)
  }, [focusRequest])

  const note = (id, notice) => setNotices((previous) => {
    const next = new Map(previous)
    if (notice) next.set(id, notice)
    else next.delete(id)
    return next
  })
  const report = (id, notice) => {
    note(id, notice)
    if (selectedRef.current !== id) setToast({ ...notice, id })
  }
  const rowAction = async (id, doing, fn) => {
    const row = latest.current.find((item) => item.id === id)
    if (!row || busyRows.current.has(id)) return
    busyRows.current.add(id)
    setRowBusy(new Set(busyRows.current))
    note(id, null)
    try { await fn(row) }
    catch (error) { report(id, failure(error, doing)) }
    finally {
      busyRows.current.delete(id)
      setRowBusy(new Set(busyRows.current))
    }
  }
  // 화면에 선 줄의 것을 누른다 - 그사이 에이전트가 하는 일을 바꿨으면 서버가 거절하고(D823), 다시 읽은 새 내용이 선다
  const press = (request) => request.catch((error) => { refreshAgentRoutines(true); throw error })
  const toggle = (row, enabled) => enabled && row.definition.condition ? setReview(row) : changeEnabled(row, enabled)
  const changeEnabled = (row, enabled) => rowAction(row.id, 'change this routine', async () => {
    commitAgentRoutine(row.id, await press(api.enableRoutine(row.id, enabled, undefined, row.definition.consent)))
  })
  const runNow = (row) => rowAction(row.id, 'start this routine', async (fresh) => {
    if (fresh.activeRun) return
    const notice = runNotice(await press(api.runRoutine(row.id, undefined, row.definition.consent)), routineTitle(fresh))
    if (notice.tone === 'err') report(row.id, notice)
    else setToast(notice)
    refreshAgentRoutines(true)
  })
  const remove = (row) => rowAction(row.id, 'delete this routine', async (fresh) => {
    let turnedOff = false
    try {
      if (locked(fresh)) throw new Error("It's running now. Delete it after this run.")
      if (fresh.enabled) {
        const saved = await api.enableRoutine(row.id, false)
        commitAgentRoutine(row.id, saved)
        turnedOff = true
      }
      await api.deleteRoutine(row.id)
      const wasSelected = selectedRef.current === row.id
      commitAgentRoutine(row.id, null)
      if (wasSelected) {
        const index = items.findIndex((item) => item.id === row.id)
        const nextId = items[index + 1]?.id || items[index - 1]?.id || null
        setSelection({ key: selectionKey, id: nextId })
        writeStored(selectionKey, nextId)
        setPane('list')
      } else if (items.length <= 1) {
        setPane('list')
      }
    } catch (error) {
      if (!turnedOff) throw error
      const notice = failure(error, 'delete this routine')
      report(row.id, {
        ...notice,
        text: `Turned it off, but couldn't delete it - ${errorText(error).line}`,
        retry: true,
      })
    } finally { setRemoving(null) }
  })

  const savedRoutine = (saved) => {
    commitAgentRoutine(saved.id, saved)
    setEditor(null)
    setOwnerFilter('')
    setSearch('')
    select(saved.id)
  }
  const openManualRoutine = (preset = null) => {
    if (preset) { setEditor(preset); return }
    const isTeam = teams.some((s) => s?.meta?.id === ownerFilter)
    setEditor({ agent: isTeam ? '' : ownerFilter, team: isTeam ? ownerFilter : '' })
  }
  const newRoutine = () => {
    const isTeam = teams.some((s) => s?.meta?.id === ownerFilter)
    const manual = { agent: isTeam ? '' : ownerFilter, team: isTeam ? ownerFilter : '' }
    if (assistedCreate) {
      setAssistedRoutine({
        manual,
        context: ownerFilter ? { runner: isTeam ? 'team' : 'agent', ownerId: ownerFilter, ownerName: filterLabel(ownerFilter) } : {},
      })
    } else {
      openManualRoutine(manual)
    }
  }
  const selectForDelete = (row) => setRemoving(row.id)
  const actions = {
    onToggle: toggle, onRun: runNow, onHistory: setHistory, onDelete: selectForDelete,
    onEdit: (row) => {
      const fresh = latest.current.find((item) => item.id === row.id)
      if (fresh && !locked(fresh) && !fresh.imported && !busyRows.current.has(row.id)) setEditor({ definition: fresh.definition })
    },
  }
  const loadError = data.error && failure(data.error, 'load routines')
  const removingRow = rows.find((row) => row.id === removing)
  const kept = `Its run history ${removingRow?.definition.chat ? 'and threads are' : 'is'} kept.`
  const removingBusy = rowBusy.has(removing)
  const closeRemove = () => { if (!busyRows.current.has(removing)) setRemoving(null) }
  const notice = current && notices.get(current.id)
  const filtered = Boolean(ownerFilter || query)
  const clearFilters = () => { setOwnerFilter(''); setSearch('') }
  const openAgentPage = (id) => {
    if (onOpenAgent) onOpenAgent(id)
    else navigate?.({ kind: 'agent', agentId: id })
  }
  const openTeamPage = (id) => {
    if (onOpenTeam) onOpenTeam(id)
    else navigate?.({ kind: 'team', teamId: id })
  }
  const searchAction = { id: 'search', label: 'Search routines', icon: IconSearch, onClick: () => {
    if (searchOpen) setSearch('')
    setSearchOpen(!searchOpen)
  } }
  const navActions = other ? [searchAction] : [searchAction, { id: 'new', label: 'New routine', icon: IconPlus, onClick: newRoutine }]
  const nav = <>
    <SplitNavHeader title="Routines" actions={navActions} />
    <div className="px-2 space-y-2">
      <div className="flex items-center">
        <HostSelector hideIfSingle compact className="min-w-0" testId="routines-host-selector"
          value={other?.id || connect.hosts.find((host) => host.isSelf)?.id || ''}
          onChange={(id, host) => {
            setOtherId(host.isSelf ? null : id)
            setOwnerFilter('')
            setSearch('')
            setPane('list')
          }} />
      </div>
      {searchOpen && <SearchField inputRef={searchField} label="Search routines" value={search} onChange={setSearch} />}
      {!other && ownerFilter && <button type="button" className="chip-button" aria-label={`Clear ${filterLabel(ownerFilter)} filter`} onClick={() => setOwnerFilter('')}>
        {filterLabel(ownerFilter)} <IconX size={12} />
      </button>}
    </div>
    <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3 pt-1">
      {other ? <OtherRoutineNav remote={remote} /> : <>
        {loadError && <div className="p-2 space-y-2" data-testid="automations-error">
          <ErrorLine text={loadError.text} raw={loadError.detail} />
          <Button variant="secondary" size="sm" onClick={() => refreshAgentRoutines(true)}>Retry</Button>
        </div>}
        {data.loading ? <div role="status" className="space-y-1">
          <span className="sr-only">Loading routines</span>
          {Array.from({ length: 5 }, (_, index) => <Skeleton key={index} className="h-11" />)}
        </div> : <RoutineList groups={[[ 'On', on ], [ 'Off', off ]]} roster={roster} teams={teams} selected={current?.id}
          onSelect={select} actions={actions} busy={rowBusy} />}
      </>}
    </div>
  </>

  return <div className="h-full flex flex-col" data-testid="automations-tab">
    {!other && orphans.counts.routines > 0 && (
      <Notice
        tone="warn"
        surface="strip"
        title={orphanNoticeTitle(orphans.counts, orphans.total, 'routines')}
        testId="routines-orphan-notice"
        action={{ label: 'Review', onClick: () => setOrphanDialogOpen(true), testId: 'routines-orphan-review' }}
      />
    )}
    <SplitView nav={nav} pane={pane} onBack={() => setPane('list')} backLabel="Back to routines" navLabel="Routine list">
      {other ? (
        <OtherRoutineDetail host={other} remote={remote} filtered={Boolean(query)} onClearSearch={() => setSearch('')} />
      ) : current ? <>
        <div className="pane-header gap-3">
          <h1 className="pane-title min-w-0 flex-1 truncate">{routineTitle(current)}</h1>
          <Switch checked={current.enabled} aria-label="Routine on" aria-busy={rowBusy.has(current.id) || undefined}
            onChange={(enabled) => toggle(current, enabled)} testId="routine-toggle" />
          <RoutineHeaderActions row={current} busy={rowBusy.has(current.id)} actions={actions} onTechnical={setTechnical} />
        </div>
        {notice && <RoutineNotice notice={notice} onRetry={() => selectForDelete(current)} />}
        <div className="flex-1 overflow-y-auto"><RoutineDetail key={current.id} row={current} roster={roster} models={models} teams={teams} projects={projects} active={active}
          onOpenRun={onOpenRun} openAgentPage={openAgentPage} openTeamPage={openTeamPage}
          onProposalsChanged={() => refreshAgentRoutines(true)} /></div>
      </> : data.loading ? <div role="status" className="px-5 py-6 space-y-6">
        <span className="sr-only">Loading routine details</span>
        <Skeleton className="h-5 w-40" />
        <SkeletonLines rows={2} />
        <SkeletonLines rows={3} />
      </div> : loadError ? (
        <ErrorState page title={loadError.text} detail={loadError.detail} onRetry={() => refreshAgentRoutines(true)} testId="automations-detail-error" />
      ) : <EmptyState className="flex-1" icon={IconClock} testId="automations-empty" title={filtered ? 'No matching routines' : 'No routines yet'}
        action={filtered ? <Button variant="secondary" onClick={clearFilters}>Clear filters</Button>
          : <Button variant="primary" onClick={newRoutine}>New routine</Button>} />}
    </SplitView>
    {assistedRoutine && (
      <CreateWithAgentDialog
        kind="routine"
        context={assistedRoutine.context}
        onClose={() => setAssistedRoutine(null)}
        manualLimit={TASK_LIMIT}
        onManual={(task) => openManualRoutine({ ...assistedRoutine.manual, task })}
      />
    )}
    {editor && <RoutineEditor definition={editor.definition} initialAgent={editor.agent} initialTeam={editor.team}
      initialTask={editor.task} initialProject={editor.project} roster={roster} models={models} teams={teams} projects={projects}
      onSaved={savedRoutine} onClose={() => setEditor(null)} />}
    {history && <RoutineHistory routineId={history.id} name={routineTitle(history)}
      onOpenRun={onOpenRun} onClose={() => setHistory(null)} />}
    {technical && <RoutineTechnical row={technical} onClose={() => setTechnical(null)} />}
    {review && <Modal onClose={() => setReview(null)} label="Turn on routine" size="sm" padded>
      <ModalHeader title={routineTitle(review)} onClose={() => setReview(null)} />
      <dl className="max-h-[60vh] overflow-y-auto"><DecisionFacts definition={review.definition} review /></dl>
      <ModalActions>
        <Button onClick={() => setReview(null)}>Cancel</Button>
        <Button variant="primary" disabled={!review.definition.condition_display?.destination}
          onClick={() => { setReview(null); changeEnabled(review, true) }}>Turn on</Button>
      </ModalActions>
    </Modal>}
    {removingRow && <Modal onClose={closeRemove} label={`Delete ${routineTitle(removingRow)}?`} size="sm" padded boxTestId="routine-delete-confirm">
      <ModalHeader title={`Delete ${routineTitle(removingRow)}?`} onClose={removingBusy ? undefined : closeRemove} />
      <p className="text-sm text-mut">{removingRow.enabled ? `It's on. Nabla turns it off, then deletes it. ${kept}` : kept}</p>
      <ModalActions>
        <button type="button" className="btn-secondary" disabled={removingBusy} onClick={closeRemove}>Cancel</button>
        <button type="button" className="btn-danger btn-lg" disabled={removingBusy} aria-busy={removingBusy}
          onClick={() => remove(removingRow)} data-testid="routine-delete-confirm-button">
          {removingBusy ? <ActivityIndicator label="Deleting routine" /> : 'Delete routine'}
        </button>
      </ModalActions>
    </Modal>}
    {orphanDialogOpen && (
      <AccountDependencyDialog
        mode="orphans"
        onClose={() => setOrphanDialogOpen(false)}
        onCompleted={() => {
          setToast({ text: 'Account assignments updated', tone: 'ok' })
          refreshAgentRoutines(true)
        }}
      />
    )}
    {active && (other
      ? <Toast message={remote.toast} onClose={remote.clearToast} />
      : <Toast message={toast} onClose={() => setToast(null)} action={toast?.runId && onOpenRun
        ? { label: 'Open run', onClick: () => { onOpenRun(toast.runId); setToast(null) } }
        : toast?.threadId ? { label: 'Open in Chat', onClick: () => { openInChat(toast.threadId); setToast(null) } }
        : toast?.retry ? { label: 'Try again', onClick: () => { setRemoving(toast.id); setToast(null) } } : null} />)}
  </div>
}
