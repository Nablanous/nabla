// 평가와 번들 붙이기(D177 · D179) - 고르기 창(PickDialog)과 붙인 것의 줄. 번들은 펼쳐 저장하지 않고 참조 하나만 돌려준다.
import { useContext, useState } from 'react'
import PickDialog from '../../components/PickDialog.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { IconClipboardCheck, IconPackage, IconPlus } from '../../components/icons.jsx'
import { Button } from '../../components/ui/index.js'
import { bundleSummary } from '../../lib/bundleMembers.js'
import { humanizeId } from '../../lib/format.js'
import { refreshBundles, refreshEvals, useLiveBundles, useLiveEvals } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import AttachedRow from './AttachedRow.jsx'
import { RepositoryNavigation } from './navigation.js'

const MAX = { eval: 16, bundle: 8 }
const blockOf = (kind, row, full) => (row.draft ? 'Draft' : kind === 'bundle' && !row.installed ? 'Not installed' : full ? `At most ${MAX[kind]} ${kind}s` : '')
const SERVER_WORD = { missing: 'needs a key', off: 'off' }

function useLibrary(kind) {
  const evals = useLiveEvals(kind === 'eval')
  const bundles = useLiveBundles(kind === 'bundle')
  return kind === 'bundle' ? bundles : evals
}

export function RepositoryPicker({ kind, attached = [], onPick, onClose }) {
  const openRepository = useContext(RepositoryNavigation)
  const library = useLibrary(kind)
  const rows = library.rows?.map((row) => {
    const about = kind === 'bundle' ? row.manifest?.description || bundleSummary(row.manifest) : row.description
    const held = attached.includes(row.id)
    return {
      key: row.id, name: row.display_name || humanizeId(row.id), about: kind === 'bundle' && row.installed && !row.enabled ? `Off · ${about}` : about, held,
      block: held ? '' : blockOf(kind, row, attached.length >= MAX[kind]), face: <ToolIcon name={kind} />,
      title: kind === 'bundle' ? bundleSummary(row.manifest) : undefined, text: `${row.display_name} ${row.id} ${about || ''}`, testId: `pick-${kind}-${row.id}`,
    }
  }) ?? null
  const failed = !library.rows && library.error
  return (
    <PickDialog title={`Add ${kind}`} noun={[kind, `${kind}s`]} testId={`${kind}-picker`} trail={attached.length ? `${attached.length}/${MAX[kind]}` : ''} rows={rows}
      error={failed ? studioError(failed, { doing: `load the ${kind}s` }) : null} onRetry={() => (kind === 'bundle' ? refreshBundles : refreshEvals)(true).catch(() => {})}
      emptyIcon={kind === 'bundle' ? IconPackage : IconClipboardCheck} emptyTitle={`No ${kind}s yet`}
      emptyAction={openRepository && <Button variant="primary" onClick={() => { onClose(); openRepository('skills') }}>Open Skills</Button>}
      onPick={(row) => onPick(row.key)} onClose={onClose} />
  )
}

/** `onOpen(id)` - 번들의 이름을 누르면 Studio 에서 연다 */
export function RepositoryAttachments({ kind, values = [], onChange, onOpen = null, readOnly = false, busy = false }) {
  const [picking, setPicking] = useState(false)
  const { rows } = useLibrary(kind)
  return (
    <div data-testid={`attached-${kind}s`}>
      {values.map((id) => {
        const row = rows?.find((item) => item.id === id)
        const missing = rows && (!row || (kind === 'bundle' && !row.installed))
        const servers = row?.enabled ? (row.connections || []).filter((server) => SERVER_WORD[server.status]) : []
        return (
          <AttachedRow key={id} icon={kind} name={row?.display_name || humanizeId(id)} title={(kind === 'bundle' ? row && bundleSummary(row.manifest) : row?.description) || undefined}
            word={missing ? 'missing' : row?.draft ? 'draft' : kind === 'bundle' && row && !row.enabled ? 'off' : ''} busy={busy}
            onOpen={onOpen && row ? () => onOpen(id) : null} onRemove={readOnly ? null : () => onChange(id, true)} data-id={id}>
            {servers.map((server) => <span key={server.id} className="block truncate text-xs text-dim">{server.name} {SERVER_WORD[server.status]}</span>)}
          </AttachedRow>
        )
      })}
      <Button size="sm" icon={IconPlus} className="-ml-1.5" disabled={readOnly || busy || values.length >= MAX[kind]} onClick={() => setPicking(true)}>Add {kind}</Button>
      {picking && <RepositoryPicker kind={kind} attached={values} onClose={() => setPicking(false)} onPick={(id) => { setPicking(false); onChange(id, false) }} />}
    </div>
  )
}
