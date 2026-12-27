// Studio › Workflows(D698) - 사이드바는 고정 흐름 팀의 목록(D698 D16: 고정 모드 팀 + 지금 캔버스에 연 팀 - 팀(dynamic)이어도 손보는 중이면 선다), 캔버스는
// 그 흐름의 편집기(StructureEditor)다. 다른 흐름을 열거나 새 흐름을 시작하는 것은 App 의 openStudio 를 지난다 - 캔버스의 미저장 작업본을 먼저 묻는다.
// 줄 메뉴(오른쪽 누름 · ⋯): Open · Duplicate · Rename… · Export · Delete workflow. 캔버스에 연 흐름의 이름 바꾸기 · 지우기는 캔버스가 쥔 판과 갈라지지 않게 그 흐름을 닫은 뒤에 한다.
import { useCallback, useMemo, useState } from 'react'
import { api, apiFetch, detailText } from '../../api.js'
import StructureEditor from '../StructureEditor.jsx'
import EmptyState from '../EmptyState.jsx'
import Skeleton from '../Skeleton.jsx'
import Toast from '../Toast.jsx'
import { useAsk } from '../AskBox.jsx'
import SplitView from '../layout/SplitView.jsx'
import SplitNavHeader from '../layout/SplitNavHeader.jsx'
import SearchField from '../SearchField.jsx'
import TeamIcon from '../cards/TeamIcon.jsx'
import { teamFaces } from '../../features/agent-hub/teamCard.js'
import ListRow from '../layout/ListRow.jsx'
import { IconFork, IconPencil, IconPlus, IconTrash, IconUpload, IconWorkflow } from '../icons.jsx'
import { refreshTeams, useLiveTeams } from '../../lib/liveData.js'
import { isDynamic, isSwarm } from '../../lib/orchestration.js'
import { isHiddenGroup } from '../../lib/groups.js'
import { displayName } from '../../lib/format.js'
import { studioError } from '../../lib/studioError.js'
import StudioError from './StudioError.jsx'

const nameOf = (s) => displayName(s.meta.name) || s.meta.id
const FACE = 28

/**
 * `workflow` - 캔버스에 연 흐름 `{ id }`(id 가 null 이면 새 흐름) 또는 null · `request` - 캔버스를 새로 올리는 번호 · `active` - 이 보기가 보이는가 ·
 * `onOpen(id)` - 그 흐름을 연다(null 은 새 흐름) · 캔버스의 부름(`registry` · `onClose` · `registerClose` · `onSaved` · `onCurrentTeam` · `onOpenRuns` · `onOpenAgent` · `onOpenAgents`).
 */
export default function WorkflowsView({ workflow, request, active, pane: controlledPane = null, onPaneChange = null, onOpen, registry, registryErr, refreshRegistry, onClose, registerClose, onSaved,
  onCurrentTeam, onOpenRuns, onOpenAgent, onOpenAgents }) {
  const teams = useLiveTeams(active)
  const { askConfirm, askText, askEl } = useAsk()
  const [q, setQ] = useState('')
  const [toast, setToast] = useState('')
  const [localPane, setLocalPane] = useState(workflow ? 'detail' : 'list')
  const pane = controlledPane ?? localPane
  const setPane = onPaneChange ?? setLocalPane
  const openId = workflow?.id || null
  const rows = useMemo(() => (teams.rows
    ? teams.rows.filter((s) => !isHiddenGroup(s.meta.group) && (!isDynamic(s) || s.meta.id === openId))
    : null), [teams.rows, openId])
  const faces = useMemo(() => teamFaces(rows, registry?.roster), [rows, registry?.roster])
  const needle = q.trim().toLowerCase()
  const shown = rows ? rows.filter((s) => !needle || nameOf(s).toLowerCase().includes(needle) || s.meta.id.includes(needle)) : null

  const fail = (e, doing) => setToast({ text: studioError(e, { doing }).line, tone: 'err' })
  const open = (id) => { setPane('detail'); onOpen(id) }
  // 좁은 창에서 목록으로 돌아간 뒤에도 닫기 확인(미저장 변경 · 도는 실행)을 물을 때 캔버스를 드러낸다
  const registerWorkflowClose = useCallback((fn) => {
    registerClose?.(fn ? async () => { setPane('detail'); return fn() } : null)
  }, [registerClose])
  const duplicate = async (s) => {
    const name = await askText('Duplicate workflow', { initial: `${nameOf(s)} (copy)`, confirmLabel: 'Duplicate' })
    if (!name) return
    try { await api.fork(s.meta.id, name) } catch (e) { fail(e, 'duplicate the workflow'); return }
    setToast('Duplicated'); refreshTeams(true).catch(() => {})
  }
  const rename = async (s) => {
    const name = await askText('Rename workflow', { initial: nameOf(s), confirmLabel: 'Rename' })
    if (!name || name === nameOf(s)) return
    try {
      const full = await api.structure(s.meta.id)
      full.meta.name = name
      await api.saveStructure(full)
    } catch (e) { fail(e, 'rename the workflow'); return }
    setToast('Renamed'); refreshTeams(true).catch(() => {})
  }
  const exportOne = async (s) => {
    try {
      const response = await apiFetch(api.exportStructureUrl(s.meta.id))
      if (!response.ok) {
        const reason = detailText((await response.json().catch(() => ({}))).detail) || response.statusText
        throw Object.assign(new Error(reason), { status: response.status })
      }
      const url = URL.createObjectURL(await response.blob())
      const a = document.createElement('a')
      a.href = url; a.download = `${s.meta.id}.nabla.zip`; a.click(); URL.revokeObjectURL(url)
      setToast('Exported')
    } catch (e) { fail(e, 'export the workflow') }
  }
  const remove = async (s) => {
    if (!(await askConfirm(`Delete ${nameOf(s)}?`, { hint: 'Runs that used it stay in Runs.', confirmLabel: 'Delete workflow', danger: true }))) return
    try { await api.deleteStructure(s.meta.id) } catch (e) { fail(e, 'delete the workflow'); return }
    setToast('Deleted'); refreshTeams(true).catch(() => {})
  }
  const menuFor = (s) => {
    const here = s.meta.id === openId
    const busy = here ? 'Close this workflow in the canvas first' : undefined
    return [
      { id: 'open', label: 'Open', onSelect: () => open(s.meta.id) },
      { id: 'duplicate', label: 'Duplicate', icon: IconFork, onSelect: () => duplicate(s) },
      { id: 'rename', label: 'Rename…', icon: IconPencil, disabled: here, title: busy, onSelect: () => rename(s) },
      { id: 'export', label: 'Export', icon: IconUpload, onSelect: () => exportOne(s) },
      { type: 'sep' },
      { id: 'delete', label: 'Delete workflow', icon: IconTrash, danger: true, disabled: here, title: busy, onSelect: () => remove(s) },
    ]
  }

  const nav = (
    <>
      <SplitNavHeader title="Workflows" actions={[{ id: 'new', label: 'New workflow', icon: IconPlus, onClick: () => open(null), testId: 'workflow-new' }]} />
      {rows && rows.length > 0 && (
        <div className="split-nav-search"><SearchField label="Search workflows" value={q} onChange={setQ} /></div>
      )}
      <div className="split-nav-body" data-testid="workflow-list">
        {teams.error && !teams.rows && (
          <StudioError error={studioError(teams.error, { doing: 'load the workflows' })} onRetry={() => refreshTeams(true).catch(() => {})} className="px-2.5 py-2" />
        )}
        {!shown && !teams.error && (
          <div role="status" className="flex flex-col gap-1">
            <span className="sr-only">Loading workflows</span>
            {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-11 rounded-md" />)}
          </div>
        )}
        {shown && shown.map((s) => (
          <ListRow key={s.meta.id} title={nameOf(s)} face={<TeamIcon members={faces.get(s.meta.id)?.members} size={FACE} />} trail={isSwarm(s) ? 'Swarm' : null} current={s.meta.id === openId} onClick={() => open(s.meta.id)}
            menuItems={menuFor(s)} menuLabel={`More actions for ${nameOf(s)}`} testId="workflow-row" buttonTestId={`workflow-row-${s.meta.id}`} />
        ))}
        {shown && rows.length > 0 && !shown.length && <p className="px-2.5 py-2 text-xs text-dim">No matches</p>}
      </div>
    </>
  )

  return (
    <>
      <SplitView underHead nav={nav} navLabel="Workflows" pane={workflow ? pane : 'list'} onBack={() => setPane('list')} backLabel="Back to workflows" testId="studio-workflows">
        {workflow ? (
          <div className="flex-1 min-h-0">
            <StructureEditor key={request} initialStructureId={workflow.id} active={active}
              registry={registry} registryErr={registryErr} refreshRegistry={refreshRegistry} withRun
              onClose={onClose} registerClose={registerWorkflowClose} onSaved={onSaved} onCurrentTeam={onCurrentTeam}
              onOpenRuns={onOpenRuns} onOpenAgent={onOpenAgent} onOpenAgents={onOpenAgents} />
          </div>
        ) : rows ? (
          <div className="flex flex-1 items-center justify-center">
            <EmptyState icon={IconWorkflow} title={rows.length ? 'No workflow open' : 'No workflows yet'} testId="workflows-empty"
              action={<button type="button" className="btn-primary" onClick={() => open(null)}>New workflow</button>} />
          </div>
        ) : !teams.error && (
          // 목록을 읽는 동안은 "없다" 고 말하지 않는다 - 머리 띠와 두 묶음의 뼈대다(읽기 실패는 사이드바가 말한다)
          <div className="space-y-4 px-5 py-6" aria-hidden="true" data-testid="workflows-loading">
            <Skeleton className="h-6 w-48 rounded-md" />
            <Skeleton className="h-24 w-full max-w-3xl rounded-xl" />
            <Skeleton className="h-24 w-full max-w-3xl rounded-xl" />
          </div>
        )}
      </SplitView>
      {askEl}
      {toast && <Toast message={toast} onClose={() => setToast('')} />}
    </>
  )
}
