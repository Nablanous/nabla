// 보관한 세션(D766) - 방의 ⋯ 이 옆 칸에 연다. 줄을 누르면 그 세션의 칸이 서고, 줄의 ⋯ 이 Chat 에서 열기와 되살리기다. 보관한 것까지 읽는 무거운 읽기라 이 칸이 서 있는 동안만 읽는다.
import ListRow from '../../components/layout/ListRow.jsx'
import { SkeletonLines } from '../../components/Skeleton.jsx'
import { IconChat, IconHistory } from '../../components/icons.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { activityLabel } from '../../lib/projects.js'
import { byActivity } from '../../lib/projectSessions.js'
import AgentFace from './AgentFace.jsx'

/** `model.sessions` 는 훅이다. `onRestore(row)` 는 끝나면 이행하는 약속이고 그 뒤 목록을 다시 읽는다 */
export default function ArchivedSessions({ model, projectId, scope, onMove, active, busy, faceOf, onSelect, onOpen, onRestore }) {
  const read = model.sessions(projectId, active, scope)
  const rows = byActivity(read.archived)
  if (read.status === 'loading') return <SkeletonLines rows={4} label="Loading archived sessions" testId="archived-loading" />
  return (
    <>
      {read.error && <ErrorState title="Couldn't load archived sessions" detail={read.error} onRetry={read.retry} testId="archived-error" />}
      {!read.error && !rows.length && <p className="text-sm text-dim" data-testid="archived-empty">No archived sessions</p>}
      {rows.length > 0 && (
        <ul aria-label="Archived sessions" data-testid="archived-list">
          {rows.map((row) => (
            <li key={row.id}>
              <ListRow testId="archived-row" data-session-id={row.id} face={<AgentFace face={faceOf(row)} size={28} />} title={row.title} titleAttr={row.title}
                meta={`${row.agent.name} · ${activityLabel(row.lastActivityAt)}`} onClick={() => onSelect(row)}
                menuItems={[
                  { id: 'open', label: 'Open in Chat', icon: IconChat, onSelect: () => onOpen(row) },
                  onMove && row.source === 'chat' && { id: 'move', label: 'Move to', onSelect: () => onMove(row) },
                  row.actions.includes('restore') && { id: 'restore', label: 'Restore', icon: IconHistory, disabled: busy.includes(row.id), onSelect: () => onRestore(row).then(read.refresh) },
                ].filter(Boolean)} />
            </li>
          ))}
        </ul>
      )}
    </>
  )
}
