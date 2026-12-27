// 도구 · 스킬 · MCP 서버 · 번들을 붙일 에이전트 고르기(D769). 이미 붙은 에이전트는 체크가 선다.
import AgentAvatar from '../../components/AgentAvatar.jsx'
import PickDialog from '../../components/PickDialog.jsx'
import { IconBot } from '../../components/icons.jsx'
import { agentBlurb } from '../../lib/agentCard.js'

const SEARCH_FROM = 8

/** `rows` - `{ agent, name, held }`(로스터를 아직 읽지 못했으면 null) */
export default function AgentPickerDialog({ rows, error = null, onRetry = null, onPick, onClose, onOpenAgents = null }) {
  return (
    <PickDialog title="Add to agent" noun={['agent', 'agents']} testId="agent-picker" searchFrom={SEARCH_FROM} onClose={onClose} onPick={(row) => onPick(row.agent)} error={error} onRetry={onRetry}
      rows={rows && rows.map(({ agent, name, held }) => ({ key: agent.id, agent, name, about: agentBlurb(agent), held, text: name, testId: `pick-agent-${agent.id}`, face: <AgentAvatar agent={agent} size={32} /> }))}
      emptyIcon={IconBot} emptyTitle="No specialized agents yet"
      emptyAction={onOpenAgents && <button type="button" className="btn-primary" onClick={() => { onClose(); onOpenAgents() }}>Open Agent Hub</button>} />
  )
}
