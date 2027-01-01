// Studio › Skills 의 둘째 보기(D177 · D769) - 평가 저장소. 왼쪽 목록은 폴더 · 파일 꼴이다(D611): 번들은 폴더, 평가는 파일이고, 파일을 폴더에 끌어 놓거나 행의 폴더 단추로 번들에 넣는다
// (라이브러리 평가는 사본이 들어가고 그대로 남는다 - 번들은 사본을 담는다, D179). Del 의 평가 사례는 Repository 의 평가가 아니라서(agents/del/evals) 여기에는 Del 폴더가 없다.
// 오른쪽은 고른 평가의 상세나 편집기이고, 고른 것이 없으면 첫 평가가 열려 있다. 목록과 ⋯(New bundle)는 사이드바의 자리로 옮겨 그린다 - 만들기는 그 머리의 `+` 하나다(Repository.jsx).
import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api.js'
import CreateWithAgentDialog from '../../components/CreateWithAgentDialog.jsx'
import { DetailPending } from '../../components/DetailFrame.jsx'
import Toast from '../../components/Toast.jsx'
import MoreButton from '../../components/layout/MoreButton.jsx'
import { IconFolder } from '../../components/icons.jsx'
import { Button, useAsk } from '../../components/ui/index.js'
import { lastSeen, onForgetLastSeen } from '../../lib/lastSeen.js'
import { refreshBundles, refreshEvals, useLiveEvals, useLiveTeams } from '../../lib/liveData.js'
import { bundleHolders } from '../../lib/bundleMembers.js'
import { readStored, writeStored } from '../../lib/storage.js'
import { studioError } from '../../lib/studioError.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import { isAssistedCreateAvailable } from '../chat/assistedCreateHandoff.js'
import { heldByTeams, lossHint, reloadHolders, setOnAgent } from './attach.js'
import BundleEditor from './BundleEditor.jsx'
import BundlePane from './BundlePane.jsx'
import EvalDetail from './EvalDetail.jsx'
import EvalEditor, { DESCRIPTION_LIMIT } from './EvalEditor.jsx'
import { evalDefinition } from './libraryCopy.js'
import LibraryStart from './LibraryStart.jsx'
import RepositoryList, { NoMatches } from './RepositoryList.jsx'
import RepositoryTree from './RepositoryTree.jsx'
import ShelfNotes from './ShelfNotes.jsx'
import { useBundleShelf } from './useBundleShelf.js'

const EVAL_KEY = 'nabla.repository.eval'
const asFile = (row) => ({ key: row.id, name: row.id, label: row.display_name || row.id, meta: row.description, tooltip: row.description,
  badges: row.draft ? <span title={(row.reasons || []).join('\n')}>Draft</span> : null })

export default function Evals({ active, roster = [], selectedItem = null, selectedNonce = 0, resetNonce = 0, listTarget = null, headerTarget = null, newNonce = 0, confirmLeave = null,
  onOpenDetail = null, onReturnToList = null, onBack = null }) {
  const lib = useLiveEvals(active)
  const library = useLiveTeams(false)
  const [gone, setGone] = useState(null)          // 방금 지운 평가 - 목록이 다시 올 때까지 이것을 첫 평가로 열지 않는다
  const [made, setMade] = useState(null)          // 방금 저장한 평가 - 목록이 다시 올 때까지 사라진 것으로 보지 않는다(옛 판은 고름이 풀려 첫 평가가 열렸다)
  const rows = useMemo(() => lib.rows?.filter((row) => row.id !== gone) ?? null, [lib.rows, gone])
  useEffect(() => { setGone(null); setMade(null) }, [lib.rows])
  const [q, setQ] = useState('')
  const [tag, setTag] = useState('')
  const [sel, setSel] = useState(() => selectedItem || readStored(EVAL_KEY))
  const [mode, setMode] = useState('view')        // view · new · edit · new-bundle
  const [detail, setDetail] = useState(null)      // { id, row } 또는 { id, error }
  const [problem, setProblem] = useState(null)
  const [retry, setRetry] = useState(0)
  const [initialDescription, setInitialDescription] = useState('')
  const [draftKey, setDraftKey] = useState(0)
  const [toast, setToast] = useState(null)
  const [assisted, setAssisted] = useState(false)   // Chat 에 맡기는 만들기 창(CreateWithAgentDialog)
  const { askConfirm, askEl } = useAsk()
  // 만들기 · 고치기 · 붙이기 · 지우기의 길이 닫힌 세션(이 PC 에서 앱을 연 멤버)에게는 읽기 전용이다 - 손잡이를 그리지 않는다(문은 서버다)
  const writable = useRouteOpen('POST', '/api/evals')
  const shelf = useBundleShelf({ kind: 'evals', active, query: q, tag, blank: Boolean(selectedItem), onPlaced: setToast })
  const shownId = sel || (!shelf.picked ? rows?.[0]?.id || null : null)
  const evalCacheKey = shownId ? `studio:eval:${shownId}` : ''
  const current = detail && detail.id === shownId
    ? detail
    : (evalCacheKey && lastSeen.has(evalCacheKey) ? { id: shownId, row: lastSeen.peek(evalCacheKey) } : null)

  useEffect(() => onForgetLastSeen((ev) => {
    if (ev.type === 'all' || (ev.type === 'scope' && ev.scope === 'local')) setDetail(null)
  }), [])

  const remember = (id) => { setSel(id); writeStored(EVAL_KEY, id) }
  const toView = () => { setMode('view'); setProblem(null) }
  const begin = (next, description = '') => {
    setInitialDescription(description)
    shelf.pick(null); setProblem(null); setDraftKey((k) => k + 1); setMode(next); onOpenDetail?.()
  }
  useEffect(() => { if (selectedItem) { setSel(selectedItem); shelf.pick(null, { remember: false }); toView() } }, [selectedItem, selectedNonce])  // eslint-disable-line react-hooks/exhaustive-deps
  // 새 평가는 Chat 에 맡기는 창을 먼저 띄우고, 그 문이 없으면 빈 편집기를 연다(스킬과 같다). 떠남 확인은 부르는 쪽이 먼저 묻는다
  const beginNew = () => { if (isAssistedCreateAvailable()) setAssisted(true); else begin('new') }
  useEffect(() => { if (newNonce) beginNew() }, [newNonce])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (resetNonce) toView() }, [resetNonce])
  // 고른 평가가 사라졌으면 그 고름만 푼다(고른 번들은 그대로다)
  useEffect(() => { if (active && mode === 'view' && rows && sel && sel !== made && !rows.some((row) => row.id === sel)) remember(null) }, [active, mode, rows, sel, made])
  useEffect(() => {
    if (!active || !shownId || mode === 'edit') return undefined
    let stale = false
    const key = `studio:eval:${shownId}`
    lastSeen.read(key, () => api.eval(shownId).then((row) => ({ ...row, definition: evalDefinition(row) })), { scopes: ['local'], force: true })
      .then((row) => { if (!stale) setDetail({ id: shownId, row }) })
      .catch((err) => { if (!stale) setDetail({ id: shownId, error: studioError(err, { doing: 'open the eval' }) }) })
    return () => { stale = true }
  }, [active, shownId, lib.rows, retry, mode])

  const choose = async (id) => {
    if (id === shownId && !shelf.picked && mode === 'edit') { onOpenDetail?.(); return }
    if ((id !== shownId || Boolean(shelf.picked) || mode !== 'view') && confirmLeave && !(await confirmLeave())) return
    shelf.pick(null); remember(id); toView(); onOpenDetail?.()
  }
  const openBundle = async (id, path = null, { force = false } = {}) => {
    if (!force && shelf.picked?.id === id && (shelf.picked.path ?? null) === (path ?? null) && mode === 'view') { onOpenDetail?.(); return }
    if (!force && confirmLeave && !(await confirmLeave())) return
    shelf.pick({ id, path }); toView(); onOpenDetail?.()
  }
  const start = async (next) => { if (!confirmLeave || (await confirmLeave())) { if (next === 'new') beginNew(); else begin(next) } }
  const cancelNew = async () => {
    if (initialDescription && confirmLeave && !(await confirmLeave())) return
    toView()
    onReturnToList?.()
  }
  const saved = async (row) => {
    setMade(row.id); setDetail({ id: row.id, row: { ...row, definition: evalDefinition(row) } }); remember(row.id); toView()
    setToast(`Saved ${row.display_name || row.id}`)
    await refreshEvals(true).catch(() => {})
  }
  const bundleSaved = async (row) => {
    await refreshBundles(true).catch(() => {})
    openBundle(row.id, null, { force: true })
    setToast(`Saved ${row.display_name || row.id}`)
  }
  // 지우기 - 에이전트에게서는 여기서 함께 떼고, 팀이 쓰는 평가는 지우지 않고 어디서 떼는지 말한다(스킬 · 번들과 같다)
  const remove = async (row) => {
    const name = row.display_name || row.id
    const { agents, teams } = bundleHolders(row.references)
    if (teams.length) { setProblem(heldByTeams(teams, library.rows)); onOpenDetail?.(); return }
    if (!(await askConfirm(`Delete ${name}?`, { hint: lossHint(agents.length, 'eval'), confirmLabel: 'Delete', danger: true }))) return
    setProblem(null)
    try {
      for (const id of agents) await setOnAgent(id, 'evals', row.id, false)
      await api.deleteEval(row.id, row.base_version)
      setGone(row.id); remember(null); setDetail(null); onReturnToList?.()
      setToast(`Deleted ${name}`)
    } catch (err) { setProblem(studioError(err, { doing: 'delete the eval' })) }
    await reloadHolders('evals')
  }

  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = (rows || []).filter((row) => (!tag || row.tags?.includes(tag)) && words.every((word) => `${row.display_name} ${row.id} ${row.description} ${(row.tags || []).join(' ')}`.toLowerCase().includes(word)))
  const tags = [...new Set([...(rows || []).flatMap((row) => row.tags || []), ...shelf.folders.flatMap((folder) => folder.tags)])].sort()
  const some = (rows || []).length + shelf.folders.length > 0
  // 볼 평가가 없을 때의 화면 - 넓은 창은 캔버스에, 목록만 보이는 좁은 창은 목록 칸에 선다
  const lead = rows === null
    ? <DetailPending label="Loading evals" error={lib.error && studioError(lib.error, { doing: 'load the evals' })} onRetry={() => refreshEvals(true).catch(() => {})} />
    : !rows.length && mode === 'view' && !shelf.picked && !sel && (
      <LibraryStart icon="eval" title="No evals yet" testId="evals-empty">
        {writable && <Button variant="primary" size="lg" onClick={() => start('new')}>New eval</Button>}
      </LibraryStart>
    )
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {headerTarget && createPortal(writable
        ? <MoreButton label="More eval actions" testId="eval-more"
          items={shelf.canCreate ? [{ id: 'new-bundle', label: 'New bundle', icon: IconFolder, testId: 'eval-new-bundle', onSelect: () => start('new-bundle') }] : []} />
        : <span className="shrink-0 text-xs text-dim" data-testid="evals-read-only" title="Only this Nabla's owner can add or change evals">Read only</span>,
      headerTarget)}
      <RepositoryList target={listTarget} testId="eval-list-column"
        search={some ? { value: q, onChange: setQ, label: 'Search evals', tags, tag, onTag: setTag, tagLabel: 'Eval tag' } : null}>
        <ShelfNotes shelf={shelf} testId="eval-bundles-error" />
        <div data-testid="eval-list">
          <RepositoryTree kind="evals" files={shown.map(asFile)} folders={shelf.shown} everyFolder={shelf.folders} filterKey={q.trim() || tag ? `${q.trim()}\u0000${tag}` : ''}
            selected={shelf.selected || (shownId && ['view', 'edit'].includes(mode) ? { type: 'file', name: shownId } : null)}
            onChooseFile={choose} onChooseBundle={openBundle} canPlace={shelf.canPlace} onPlace={shelf.place} pending={shelf.pending}
            fileTestId={(file) => `eval-row-${file.name}`} />
          {some && !shown.length && !shelf.shown.length && <NoMatches onClear={() => { setQ(''); setTag('') }} />}
        </div>
        {onBack && lead}
      </RepositoryList>

      {mode === 'new' ? <EvalEditor key={`new-${draftKey}`} initialDescription={initialDescription} taken={(rows || []).map((row) => row.id)} onSaved={saved} onCancel={cancelNew} onBack={onBack} />
        : mode === 'new-bundle' ? <BundleEditor key={`new-bundle-${draftKey}`} onSaved={bundleSaved} onCancel={cancelNew} onBack={onBack} />
        : mode === 'edit' && current?.row ? <EvalEditor key={shownId} initial={current.row} onSaved={saved} onCancel={toView} onBack={onBack} />
        : shelf.picked ? <BundlePane id={shelf.picked.id} member={shelf.picked.path} version={shelf.version} active={active} roster={roster} resetNonce={resetNonce} onBack={onBack}
            onDeleted={() => { shelf.pick(null); onReturnToList?.() }} />
        : lead || (current?.row ? (
          <EvalDetail key={shownId} row={current.row} roster={roster} active={active} readOnly={!writable} problem={problem} onEdit={() => { remember(shownId); setMode('edit') }} onDelete={() => remove(current.row)} onBack={onBack} />
        ) : <DetailPending label="Loading eval" error={current?.error} onRetry={() => setRetry((n) => n + 1)} onBack={onBack} />)}

      {askEl}
      {assisted && <CreateWithAgentDialog kind="eval" portal onClose={() => setAssisted(false)} manualLimit={DESCRIPTION_LIMIT} onManual={(idea) => begin('new', idea)} />}
      {toast && <Toast message={toast} onClose={() => setToast(null)} />}
    </div>
  )
}
