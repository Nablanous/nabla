import AgentAvatar from '../../components/AgentAvatar.jsx'
import HarnessLogo from '../../components/HarnessLogo.jsx'
import { picturedAgent, useAgentPicture } from '../../lib/agentPictures.js'
import { useHomeComputer } from './hostApi.js'

/** 상대의 로고 - 얼굴이 읽히지 않는 크기라 하네스를 보인다. 로컬 모델로 도는 에이전트는 그 모델의 로고이고(D810), 그 모델은 이 PC 의 로스터가 안다 */
export default function TargetLogo({ target }) {
  const home = useHomeComputer()
  useAgentPicture(target.id)                            // 로스터가 뒤늦게 와도 다시 그린다
  if (target.driver === 'localModel') return <HarnessLogo agent={home ? null : picturedAgent(target.id)} agentRef={target.driver} size={16} />
  return <AgentAvatar agentRef={target.driver || target.id} size={16} />
}
