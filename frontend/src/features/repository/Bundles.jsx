// Bundles(D179 · D698 · D769) - Studio › Skills 의 셋째 보기. 번들은 스킬 · 평가 · 연결을 한 벌로 묶은 상자다. 목록은 사이드바의 자리(`listTarget`)로, ⋯(Import)는 그 머리의
// 자리(`headerTarget`)로 옮겨 그리고, 오른쪽에는 고른 번들의 상세 · 편집기(BundlePane)가 선다. 만들기는 사이드바 머리의 `+` 하나다(Repository.jsx).
import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api.js'
import { DetailPending } from '../../components/DetailFrame.jsx'
import Toast from '../../components/Toast.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import ListRow, { moveListFocus } from '../../components/layout/ListRow.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { IconUpload, IconX } from '../../components/icons.jsx'
import { Button, IconButton, Modal, ModalActions, ModalHeader } from '../../components/ui/index.js'
import { bundleSummary } from '../../lib/bundleMembers.js'
import { refreshBundles, useLiveBundles } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import BundleEditor from './BundleEditor.jsx'
import BundleMembers from './BundleMembers.jsx'
import BundlePane from './BundlePane.jsx'
import BundleRiskDialog from './BundleRiskDialog.jsx'
import LibraryStart from './LibraryStart.jsx'
import RepositoryList, { NoMatches } from './RepositoryList.jsx'

const nameOf = (row) => row.display_name || row.id

/** 가져오기 전에 보는 창 - 번들의 이름과 담긴 것. 명령이나 주소를 싣는 번들은 대신 그 선언을 확인하는 창(BundleRiskDialog)이 선다 */
function ImportDialog({ row, busy, error, onImport, onClose }) {
  return (
    <Modal portal size="md" onClose={() => { if (!busy) onClose() }} label="Import bundle" className="max-h-[86vh] overflow-y-auto" padded>
      <ModalHeader title="Import bundle" />
      <div className="flex items-start gap-3">
        <ToolIcon name="bundle" size={20} className="mt-0.5 text-mut" />
        <div className="min-w-0">
          <div className="truncate text-base font-medium text-ink">{row.display_name || row.manifest.displayName || row.manifest.name}</div>
          {row.manifest.description && <p className="text-sm text-mut">{row.manifest.description}</p>}
          <p className="mt-0.5 text-xs text-dim">{bundleSummary(row.manifest)}</p>
        </div>
      </div>
      <BundleMembers members={row.members} />
      <StudioError error={error} className="mt-3" />
      <ModalActions>
        <Button size="lg" disabled={busy} onClick={onClose}>Cancel</Button>
        <Button size="lg" variant="primary" busy={busy} onClick={onImport}>Import</Button>
      </ModalActions>
    </Modal>
  )
}

export default function Bundles({ active, roster = [], initialBundle = null, resetNonce = 0, listTarget = null, headerTarget = null, newNonce = 0, confirmLeave = null,
  onOpenDetail = null, onReturnToList = null, onBack = null }) {
  const lib = useLiveBundles(active)
  const [gone, setGone] = useState(null)          // 방금 지운 번들 - 목록이 다시 올 때까지 이것을 첫 번들로 열지 않는다
  const rows = useMemo(() => lib.rows?.filter((row) => row.id !== gone) ?? null, [lib.rows, gone])
  useEffect(() => setGone(null), [lib.rows])
  const [q, setQ] = useState('')
  const [tag, setTag] = useState('')
  const [sel, setSel] = useState(() => initialBundle?.id || null)
  const [making, setMaking] = useState(false)     // 새 번들의 편집기가 서 있다
  const [draftKey, setDraftKey] = useState(0)
  const [problem, setProblem] = useState(null)    // 가져올 파일을 읽지 못한 까닭 - 목록 위에 선다
  const [importing, setImporting] = useState(null)   // { file, row, error }
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState(null)
  const input = useRef(null)
  const shownId = sel || rows?.[0]?.id || null
  const begin = () => { setDraftKey((n) => n + 1); setMaking(true); onOpenDetail?.() }
  useEffect(() => { if (initialBundle) { setSel(initialBundle.id); setMaking(false) } }, [initialBundle])
  useEffect(() => { if (newNonce) begin() }, [newNonce])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (resetNonce) setMaking(false) }, [resetNonce])
  // 고른 번들이 사라졌으면(다른 곳에서 지움) 고름을 푼다
  useEffect(() => { if (active && rows && sel && !rows.some((row) => row.id === sel)) setSel(null) }, [active, rows, sel])

  const choose = async (id) => {
    if (id !== shownId || making) {
      if (confirmLeave && !(await confirmLeave())) return
      setSel(id); setMaking(false)
    }
    onOpenDetail?.()
  }
  const startNew = async () => { if (!confirmLeave || (await confirmLeave())) begin() }
  const saved = async (row, words) => {
    await refreshBundles(true).catch(() => {})
    setSel(row.id); setMaking(false); onOpenDetail?.()
    setToast(`${words} ${nameOf(row)}`)
  }
  const readFile = async (file) => {
    if (!file) return
    setProblem(null)
    try { setImporting({ file, row: await api.importRepositoryBundle(file, { preview: true }) }) } catch (err) { setProblem(studioError(err, { doing: 'import the bundle' })) }
  }
  const runImport = async (confirmed = false) => {
    if (confirmLeave && !(await confirmLeave())) return
    const { file, row } = importing
    setBusy(true); setImporting({ file, row })
    try {
      const done = await api.importRepositoryBundle(file, { base_version: row.existing_base_version, ...(confirmed ? { confirmed_mcp_hash: row.mcp_hash } : {}) })
      setImporting(null)
      await saved(done, 'Imported')
    } catch (err) { setImporting({ file, row, error: studioError(err, { doing: 'import the bundle' }) }) } finally { setBusy(false) }
  }

  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = (rows || []).filter((row) => (!tag || row.manifest?.tags?.includes(tag))
    && words.every((word) => `${row.id} ${nameOf(row)} ${row.manifest?.description || ''} ${(row.manifest?.tags || []).join(' ')}`.toLowerCase().includes(word)))
  const tags = [...new Set((rows || []).flatMap((row) => row.manifest?.tags || []))].sort()
  const lead = rows === null
    ? <DetailPending label="Loading bundles" error={lib.error && studioError(lib.error, { doing: 'load the bundles' })} onRetry={() => refreshBundles(true).catch(() => {})} />
    : !rows.length && !making && (
      <LibraryStart icon="bundle" title="No bundles yet" testId="bundles-empty">
        <Button variant="primary" size="lg" onClick={startNew}>New bundle</Button>
      </LibraryStart>
    )
  const declares = Object.keys(importing?.row.manifest.mcpServers || {}).length > 0
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {headerTarget && createPortal(<MoreButton label="More bundle actions" testId="bundle-more"
        items={[{ id: 'import', label: 'Import…', icon: IconUpload, testId: 'bundle-import-open', disabled: busy, onSelect: () => input.current.click() }]} />, headerTarget)}
      <input hidden type="file" ref={input} accept=".zip" onChange={(event) => { readFile(event.target.files?.[0]); event.target.value = '' }} />
      <RepositoryList target={listTarget} testId="bundle-list-column"
        search={rows?.length ? { value: q, onChange: setQ, label: 'Search repository', tags, tag, onTag: setTag, tagLabel: 'Repository tag' } : null}>
        {problem && (
          <div className="flex items-start px-1 pb-2" data-testid="bundle-import-error">
            <StudioError error={problem} className="flex-1" />
            <IconButton label="Dismiss" icon={IconX} onClick={() => setProblem(null)} />
          </div>
        )}
        <div className="flex flex-col gap-0.5" onKeyDown={moveListFocus}>
          {shown.map((row) => (
            <ListRow key={row.id} face={<ToolIcon name="bundle" />} title={nameOf(row)} meta={row.manifest?.description || bundleSummary(row.manifest)} titleAttr={row.manifest?.description || undefined}
              trail={row.draft ? 'Draft' : ''} current={!making && shownId === row.id} onClick={() => choose(row.id)} buttonTestId={`repository-row-bundle-${row.id}`} />
          ))}
        </div>
        {rows?.length > 0 && !shown.length && <NoMatches onClear={() => { setQ(''); setTag('') }} />}
        {onBack && lead}
      </RepositoryList>

      {making ? <BundleEditor key={`new-${draftKey}`} onSaved={(row) => saved(row, 'Saved')} onCancel={() => { setMaking(false); onReturnToList?.() }} onBack={onBack} />
        : lead || <BundlePane id={shownId} version={rows.find((row) => row.id === shownId)?.base_version ?? null} active={active} roster={roster} resetNonce={resetNonce} onBack={onBack}
            onEditing={() => setSel(shownId)} onDeleted={(id) => { setGone(id); setSel(null); onReturnToList?.() }} />}

      {importing && (declares
        ? <BundleRiskDialog row={importing.row} action="import" busy={busy} error={importing.error} onDone={(yes) => { if (yes) runImport(true); else setImporting(null) }} />
        : <ImportDialog row={importing.row} busy={busy} error={importing.error} onImport={() => runImport()} onClose={() => setImporting(null)} />)}
      {toast && <Toast message={toast} onClose={() => setToast(null)} />}
    </div>
  )
}
