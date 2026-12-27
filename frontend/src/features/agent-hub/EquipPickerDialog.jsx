// 특화 에이전트에 붙일 Studio 도구나 Custom MCP 고르기(D769) - 이미 붙은 것은 체크가 서고, 붙일 수 없는 것은 까닭과 함께 눌리지 않는다. `library` 는 그 도서관의 읽기(`{ rows, error }`)다.
import PickDialog from '../../components/PickDialog.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { IconPlug, IconWrench } from '../../components/icons.jsx'
import { resolver } from '../../lib/agentLogos.js'
import { refreshMcpServers, refreshStudioTools } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import AppLogo from '../marketplace/AppLogo.jsx'

const KINDS = {
  tool: { title: 'Add tool', noun: ['tool', 'tools'], icon: IconWrench, none: 'No tools yet', make: 'Make one in Studio', what: 'the tools', refresh: refreshStudioTools },
  mcp: { title: 'Add custom MCP', noun: ['server', 'servers'], icon: IconPlug, none: 'No custom MCP yet', make: 'Add one in Studio', what: 'the servers', refresh: refreshMcpServers },
}

// 아는 앱의 서버는 그 앱의 이름과 아이콘으로 선다
function look(row) {
  const { app, name } = row.kind === 'mcp' ? resolver.serverApp(row.id, row.name) : { app: null, name: row.name }
  return { name, face: app ? <AppLogo id={app} name={name} size={20} /> : <ToolIcon name={row.kind} /> }
}

export default function EquipPickerDialog({ kind, library, rows, attached, onPick, onClose, onMake = null }) {
  const { title, noun, icon, none, make, what, refresh } = KINDS[kind]
  return (
    <PickDialog title={title} noun={noun} testId="equip-picker" onPick={onPick} onClose={onClose}
      rows={library.rows && rows.map((row) => ({ ...row, ...look(row), about: row.description, held: attached.has(row.key), block: row.block || '', testId: `pick-${kind}-${row.id}` }))}
      error={library.error && studioError(library.error, { doing: `load ${what}` })} onRetry={() => refresh(true).catch(() => {})}
      emptyIcon={icon} emptyTitle={none}
      emptyAction={onMake && <button type="button" className="btn-primary" onClick={() => { onClose(); onMake() }}>{make}</button>} />
  )
}
