// 이 항목을 장착한 에이전트들(D769) - 에이전트 상세의 장착판을 뒤집은 모양이다: 저기서는 에이전트에 붙은 도구를, 여기서는 도구를 든 에이전트를 본다.
// 얼굴을 누르면 그 에이전트가 열리고, 특화 에이전트면 여기서 붙이고 뗀다. 붙이는 라우트는 부르는 쪽이 안다(`onChange(agent, attached)`).
import { useState } from 'react'
import AgentAvatar from '../../components/AgentAvatar.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { agentOuterName } from '../../lib/agentCard.js'
import { displayName } from '../../lib/format.js'
import { refreshRegistry, useLiveRegistry } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import { AddTile, BoardRow, EquipmentGroup, EquipmentTile, TILE } from '../agent-hub/Equipment.jsx'
import { canEquip } from '../agent-hub/equipment.js'
import AgentPickerDialog from './AgentPickerDialog.jsx'

const nameOf = (agent) => agentOuterName(displayName(agent.name) || agent.id, displayName(agent.id) || agent.id)

/** `holders` - 이것을 든 에이전트의 id · `can` - 붙이고 뗄 수 있는 에이전트인가 · `block` - 붙일 수 없는 까닭(원격 서버 따위) · `children` - 더하기 앞의 다른 타일(팀) */
export default function AgentHolders({ roster, holders, can = canEquip, block = '', readOnly = false, onChange, onOpenAgent = null, onOpenAgents = null, children = null }) {
  const [picking, setPicking] = useState(false)
  const library = useLiveRegistry()       // 고르기 창은 로스터를 읽는 중 · 읽지 못함을 비었음과 가른다
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const held = new Set(holders)
  const rows = roster.filter((agent) => held.has(agent.id))
  const change = async (agent, attached) => {
    setBusy(true); setError('')
    try { await onChange(agent, attached) } catch (err) { setError(studioError(err, { doing: attached ? 'add it' : 'remove it' })) }
    finally { setBusy(false) }
  }
  const addable = !readOnly && !block
  if (!addable && !rows.length && !children) {
    return block ? <BoardRow title="Agents" text testId="library-agents"><p className="board-text text-mut">{block}</p></BoardRow> : null   // 얼굴이 없으면 까닭 한 줄이 제목과 한 선에 선다
  }
  return (
    <EquipmentGroup faces title="Agents" testId="library-agents"
      note={<>{block && <p className="equip-note text-xs text-dim">{block}</p>}<StudioError error={error} className="equip-note" /></>}>
      {rows.map((agent) => {
        const name = nameOf(agent)
        return (
          <EquipmentTile key={agent.id} item={{ key: `agent:${agent.id}`, id: agent.id, name, face: <AgentAvatar agent={agent} size={TILE} /> }} busy={busy} data-agent-id={agent.id}
            onClick={onOpenAgent ? () => onOpenAgent(agent.id) : null}
            onRemove={!readOnly && can(agent) ? () => change(agent, false) : null} removeLabel={`Remove from ${name}`} />
        )
      })}
      {children}
      {addable && <AddTile label="Add to agent" onClick={() => setPicking(true)} disabled={busy} aria-haspopup="dialog" data-testid="library-agents-add" />}
      {picking && (
        <AgentPickerDialog rows={library.roster && roster.filter(can).map((agent) => ({ agent, name: nameOf(agent), held: held.has(agent.id) }))} onClose={() => setPicking(false)}
          error={!library.roster && library.error ? studioError(library.error, { doing: 'load the agents' }) : null} onRetry={() => refreshRegistry(true).catch(() => {})}
          onOpenAgents={onOpenAgents} onPick={(agent) => { setPicking(false); change(agent, true) }} />
      )}
    </EquipmentGroup>
  )
}
