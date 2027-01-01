import { useEffect, useRef, useState } from 'react'
import { api, apiFetch, detailText } from '../api.js'
import { refreshTeams, useLiveTeams, refreshRegistry, useRegistry } from '../lib/liveData.js'
import { lazyComponent } from '../lib/lazyComponent.jsx'
import { displayName } from '../lib/format.js'
import { errorText } from '../lib/errorText.js'
import { importedLine, missingAgentsNote } from '../lib/teamCopy.js'
import { rosterById } from '../lib/nodeFamily.js'
import { useAsk } from '../components/AskBox.jsx'
import ErrorLine from '../components/ErrorLine.jsx'
import IconButton from '../components/IconButton.jsx'
import { IconX } from '../components/icons.jsx'
import Toast from '../components/Toast.jsx'

// 팀 상세·편집·가져오기 창은 누를 때만 읽어 Agent Hub 첫 묶음에서 뺀다(D927)
const loadBundleReview = () => import('../components/BundleReview.jsx')
const BundleRiskDialog = lazyComponent(loadBundleReview, { pick: (m) => m.BundleRiskDialog })
const ImportResultDialog = lazyComponent(loadBundleReview, { pick: (m) => m.ImportResultDialog })
const TeamDetail = lazyComponent(() => import('../components/team/TeamDetail.jsx'))
const OrgChartDialog = lazyComponent(() => import('../features/agent-hub/OrgChartDialog.jsx'))
export const TeamForm = lazyComponent(() => import('../features/agent-hub/TeamForm.jsx'))

export function preloadTeamExtras() {
  return [TeamDetail.preload, TeamForm.preload]
}

const NONE = []

/** 고른 팀(`structureId`) 하나의 상세와 그 ⋯ 의 일, 팀 파일 가져오기. 팀의 목록과 새 팀은 Agent Hub 의 홈이 그린다(features/agent-hub/AgentHub.jsx) */
export default function Team({ structureId, onSelectStructure, onBack = null, runTeamRequest = null, active = true, teamsNonce = 0,
  onOpenStudio, onOpenRuns, studioTeamId, importRequest = null, onImportError }) {
  const live = useLiveTeams(active)
  const { registry } = useRegistry(active)
  const [runRequest, setRunRequest] = useState(null)
  const runNonce = useRef(0)
  const seenExternalRun = useRef(0)
  useEffect(() => {
    if (!runTeamRequest?.id || runTeamRequest.nonce === seenExternalRun.current) return
    seenExternalRun.current = runTeamRequest.nonce
    setRunRequest({ id: runTeamRequest.id, nonce: ++runNonce.current })
  }, [runTeamRequest])
  useEffect(() => {
    if (runRequest && structureId !== runRequest.id) setRunRequest(null)
  }, [structureId, runRequest])
  const [msg, setMsg] = useState(null)
  const [imported, setImported] = useState(null)
  const [bundleAsk, setBundleAsk] = useState(null)
  const [importResult, setImportResult] = useState(null)
  const [form, setForm] = useState(null)
  const [chart, setChart] = useState(null)
  const [savedNonce, setSavedNonce] = useState(0)
  const { askConfirm, askText, notify, askEl } = useAsk()
  const structures = live.rows || NONE
  const roster = registry?.roster
  const onSelectRef = useRef(onSelectStructure)
  onSelectRef.current = onSelectStructure
  const selectTeam = (id) => {
    onSelectRef.current?.(id)
    setRunRequest(null)
  }
  const refreshList = () => refreshTeams(true).catch(() => {})
  const flash = (text) => setMsg({ text })
  const flashError = (e, doing) => {
    const { line, detail } = errorText(e, { doing })
    setMsg({ text: line, detail, error: true })
  }
  const askBundleReview = (probe) => new Promise((resolve) => setBundleAsk({ probe, resolve }))
  useEffect(() => { if (active || teamsNonce) refreshList() }, [active, teamsNonce])
  useEffect(() => { if (!active) setChart(null) }, [active])

  const exportTeam = async (id) => {
    try {
      const response = await apiFetch(api.exportStructureUrl(id))
      if (!response.ok) {
        const reason = detailText((await response.json().catch(() => ({}))).detail) || response.statusText
        throw Object.assign(new Error(reason), { status: response.status })   // errorText 가 상태까지 읽는다
      }
      const url = URL.createObjectURL(await response.blob())
      const a = document.createElement('a')
      a.href = url; a.download = `${id}.nabla.zip`; a.click(); URL.revokeObjectURL(url)
      flash('Exported')
    } catch (e) { flashError(e, 'export the agent team') }
  }
  const renameTeam = async (s) => {
    const shown = displayName(s.meta.name) || s.meta.id
    const nm = await askText('Rename agent team', { initial: shown, confirmLabel: 'Rename' })
    if (!nm || nm === shown) return
    try {
      const full = await api.structure(s.meta.id)
      full.meta.name = nm
      await api.saveStructure(full)
    } catch (e) { flashError(e, 'rename the agent team'); return }
    flash('Renamed'); refreshList()
  }
  const forkTeam = async (s) => {
    const nm = await askText('Duplicate agent team', { initial: (displayName(s.meta.name) || s.meta.id) + ' (copy)', confirmLabel: 'Duplicate' })
    if (!nm) return
    try { await api.fork(s.meta.id, nm) } catch (e) { flashError(e, 'duplicate the agent team'); return }
    flash('Duplicated'); refreshList()
  }
  const moveTeamGroup = async (s) => {
    const g = await askText('Move to group', { hint: 'Empty to ungroup', initial: s.meta.group || '', confirmLabel: 'Move' })
    if (g === null) return
    try {
      const full = await api.structure(s.meta.id)
      full.meta.group = g || null
      await api.saveStructure(full)
    } catch (e) { flashError(e, 'move the agent team'); return }
    flash(g ? `Moved to '${g}'` : 'Ungrouped'); refreshList()
  }
  const removeTeam = async (s) => {
    if (!(await askConfirm(`Delete '${displayName(s.meta.name) || s.meta.id}'?`, { hint: 'The saved agent team is removed. Runs that used it stay in Runs.',
      confirmLabel: 'Delete', danger: true }))) return
    try {
      await api.deleteStructure(s.meta.id)
    } catch (e) { flashError(e, 'delete the agent team'); return }
    flash('Deleted')
    if (s.meta.id === structureId) selectTeam(null)
    refreshList()
  }

  const doImportFile = async (file) => {
    try {
      const probe = await api.importStructure(file, { dryRun: true })
      if (probe.missing_agents?.length) {
        const { title, hint } = missingAgentsNote(probe.missing_agents, probe.known_agents)
        await notify(title, { hint })
        return
      }
      let trust = false
      let replaceAgentDefaults = false
      if (probe.needs_review) {
        const choice = await askBundleReview(probe)
        if (!choice) return
        trust = choice.choice === 'trust'
        replaceAgentDefaults = choice.replaceAgentDefaults
      }
      let policy = 'fork'
      if (probe.conflict) {
        // 2단 확인 — 덮어쓰기 / 복사본 / 중단 3분기(Esc 두 번 = 아무 일도 안 일어남)
        const nm = probe.meta?.name || probe.meta?.id
        if (await askConfirm(`'${nm}' already exists.`, { hint: 'Overwrite it? Cancel to be asked about importing a copy instead.', confirmLabel: 'Overwrite', danger: true })) {
          policy = 'overwrite'
        } else if (!(await askConfirm('Import as a copy?', { hint: 'The copy gets a new id. Cancel aborts the import.', confirmLabel: 'Import copy' }))) {
          return
        }
      }
      // 성공 뒤에만 읽기 전용 상세를 바꾼다. Studio 작업본은 가져오기로 교체하지 않는다.
      const res = await api.importStructure(file, { onConflict: policy, confirm: trust, baseVersions: probe.base_versions, replaceAgentDefaults })
      refreshList()
      const s = res.structure
      selectTeam(s.meta.id)
      // 모델·자산을 바꾼 뒤의 다시 읽기는 force(liveData 의 계약) — 꺼진 모델이 결과 창과 픽커에 곧바로 보이게
      if ((res.added_models?.length || res.added_assets?.length) && refreshRegistry) refreshRegistry(true).catch(() => {})
      // 사람이 읽어야 할 것이 있으면 결과 창 — 꺼진 모델은 거기서 바로 검토해 켠다. 들인 수는 그 창이 가진다
      const opens = Boolean(res.disabled_models?.length || res.neutralized_nodes?.length || res.warnings?.length || res.hidden_removed
        || (res.confirmed && probe.needs_review))
      if (opens) setImportResult(res)
      // 토스트는 한 줄만 말하고(`Imported {팀 이름}`), 읽을 것이 있었으면 View 가 그 결과 창을 다시 연다
      setImported({ text: importedLine(res, displayName(s.meta.name) || s.meta.id).text, result: opens ? res : null })
    } catch (e) { onImportError(e, 'import the agent team') }
  }
  // 허브 머리줄의 Import agent team 가 고른 파일 - 같은 파일을 다시 골라도 nonce 가 올라 다시 가져온다
  useEffect(() => { if (importRequest?.file) doImportFile(importRequest.file) }, [importRequest?.nonce])  // eslint-disable-line react-hooks/exhaustive-deps

  const openStudio = (id) => onOpenStudio?.('workflows', id)
  const menuItems = (team, { openRunSheet, runWhyNot, onEditForm, access }) => {
    const id = team.meta.id
    return [
      { id: 'run-team', label: 'Run with team…', disabled: Boolean(runWhyNot), title: runWhyNot, onSelect: openRunSheet },
      { id: 'edit-team', label: 'Edit team…', onSelect: onEditForm },
      { id: 'customize-workflow', label: 'Customize workflow in Studio', onSelect: () => openStudio(id) },
      { type: 'sep' },
      { id: 'duplicate-team', label: 'Duplicate', onSelect: () => forkTeam(team) },
      { id: 'rename-team', label: 'Rename…', onSelect: () => renameTeam(team) },
      { id: 'move-team', label: 'Move to group…', onSelect: () => moveTeamGroup(team) },
      { id: 'export-team', label: 'Export team', onSelect: () => exportTeam(id) },
      { id: 'org-chart', label: 'View org chart', onSelect: () => setChart(team) },
      access,
      { type: 'sep' },
      { id: 'delete-team', label: 'Delete team', danger: true, onSelect: () => removeTeam(team) },
    ].filter(Boolean)
  }
  return <div className="h-full flex flex-col" data-testid="agent-teams">
    {msg && <div className="px-5 py-2 flex items-start gap-2 text-sm" data-testid="team-message">
      <div className="min-w-0 flex-1">
        {msg.error ? <ErrorLine text={msg.text} raw={msg.detail} textTestId="team-message-text" />
          : <div role="status" className="text-mut" data-testid="team-message-text">{msg.text}</div>}
      </div>
      <IconButton label="Dismiss" icon={IconX} onClick={() => setMsg(null)} />
    </div>}
    {structureId && <TeamDetail key={structureId} id={structureId} active={active} onBack={onBack} registry={registry} menuItems={menuItems}
      runRequest={runRequest?.id === structureId ? runRequest.nonce : 0} hasStudioDraft={studioTeamId === structureId}
      onEdit={() => openStudio(structureId)} onOpenRuns={onOpenRuns} onEditForm={setForm}
      refreshNonce={`${teamsNonce}:${savedNonce}:${live.rows?.find((row) => row.meta.id === structureId)?.base_version || ''}`}
      teams={live.rows} />}
    {form && <TeamForm doc={form} registry={registry} onEditStudio={openStudio} onClose={() => setForm(null)}
      onSaved={(doc) => { setSavedNonce((tick) => tick + 1); selectTeam(doc.meta.id) }} />}
    {chart && <OrgChartDialog s={chart} agents={roster ? rosterById(roster) : null}
      teams={Object.fromEntries(structures.map((row) => [row.meta.id, displayName(row.meta.name)]))}
      onClose={() => setChart(null)} />}
    {askEl}
    {bundleAsk && <BundleRiskDialog probe={bundleAsk.probe} onDone={(choice, replaceAgentDefaults) => {
      bundleAsk.resolve(choice ? { choice, replaceAgentDefaults } : null); setBundleAsk(null)
    }} />}
    {importResult && <ImportResultDialog res={importResult} onClose={() => setImportResult(null)} />}
    <Toast message={imported?.text} onClose={() => setImported(null)}
      action={imported?.result ? { label: 'View', onClick: () => { setImportResult(imported.result); setImported(null) } } : null} />
  </div>
}
