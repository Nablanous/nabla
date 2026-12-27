// 에이전트의 얼굴 - 공용 AgentAvatar 에 로스터 문서를 얹어 준다. id 만 넘기면 하네스를 문서에서 정하는 에이전트(Hermes)의 로고가 풀리지 않아 빈 상자가 된다.
import AgentAvatar from '../../components/AgentAvatar.jsx'
import { useRosterById } from './useApps.js'

export default function AgentFace({ id, size = 24 }) {
  const roster = useRosterById()
  return <AgentAvatar agent={roster.get(id) || null} agentRef={id} size={size} />
}
