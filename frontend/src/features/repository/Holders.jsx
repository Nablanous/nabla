// 이 항목을 쓰는 에이전트와 팀(D769) - 에이전트는 여기서 붙이고 떼고, 팀과 팀원은 누르면 그 팀이 열린다(팀원에게는 상세의 ⋯ 가 붙인다).
// 얼굴은 Agent Hub 의 카드와 같다. 라우트는 attach.js 다.
import { useContext } from 'react'
import TeamIcon from '../../components/cards/TeamIcon.jsx'
import { displayName, humanizeId } from '../../lib/format.js'
import { useLiveTeams } from '../../lib/liveData.js'
import { teamFaces } from '../agent-hub/teamCard.js'
import { EquipmentTile, TILE } from '../agent-hub/Equipment.jsx'
import AgentHolders from '../studio/AgentHolders.jsx'
import { canHold, reloadHolders, setOnAgent } from './attach.js'
import { RepositoryNavigation } from './navigation.js'

/** `teams` - `{ id, name, nodeId?, nodeName? }`. nodeId 가 있으면 그 팀의 팀원 하나다. `onChanged` - 붙이거나 뗀 뒤 제 상세를 스스로 다시 읽어야 하는 자리가 준다(번들) */
export default function Holders({ field, value, roster, agents = [], teams = [], block = '', readOnly = false, onChanged = null }) {
  const navigate = useContext(RepositoryNavigation)
  const library = useLiveTeams(teams.length > 0)
  const faces = teams.length ? teamFaces(library.rows, roster) : null
  const change = async (agent, attached) => {
    await setOnAgent(agent.id, field, value, attached)
    await reloadHolders(field)
    onChanged?.()
  }
  return (
    <AgentHolders roster={roster} holders={agents} can={canHold} block={block} readOnly={readOnly} onChange={change}
      onOpenAgent={navigate && ((agentId) => navigate({ kind: 'agent', agentId }))} onOpenAgents={navigate && (() => navigate('agents'))}>
      {teams.length > 0 ? teams.map((team) => {
        const found = faces.get(team.id)
        const name = found?.name || displayName(team.name || team.id)
        const node = library.rows?.find((row) => row.meta?.id === team.id)?.graph?.nodes?.find((row) => row.id === team.nodeId)
        const label = team.nodeId ? `${name} · ${team.nodeName || node?.role?.title || node?.label || humanizeId(team.nodeId)}` : name
        return (
          <EquipmentTile key={`${team.id}/${team.nodeId || ''}`} item={{ key: `team:${team.id}`, id: team.id, name: label, face: <TeamIcon members={found?.members || []} size={TILE} /> }}
            data-team-id={team.id} onClick={navigate && (() => navigate({ kind: 'team', teamId: team.id, ...(team.nodeId ? { nodeId: team.nodeId } : {}) }))} />
        )
      }) : null}
    </AgentHolders>
  )
}
