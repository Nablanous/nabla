// 노드의 얼굴 - 캔버스 카드(canvas/BlockTile.jsx)와 같은 규칙이다: 에이전트 노드는 벤더 로고(AgentAvatar), 중첩 팀 · 사람 · 함수 · 옛 패턴 블록은 종류의 아이콘,
// 에이전트 없이 모델을 직접 쓴 노드는 모델 마크. 캔버스 밖에서 노드를 얼굴 하나로 가리킬 때(여러 노드를 골랐을 때의 줄) 쓴다. 장식이라 aria-hidden 이다 - 이름은 부른 쪽이 말한다.
import AgentAvatar from '../AgentAvatar.jsx'
import ModelLogo from '../ModelLogo.jsx'
import { IconLayers, IconDiamond, IconUser, IconSigma } from '../icons.jsx'
import { isMethodKind } from '../../lib/graph.js'

// 종류의 아이콘 - 카드와 같다. 종류는 상태가 아니라서 색이 없다(D769)
const KIND = { org: IconLayers, human: IconUser, function: IconSigma, method: IconDiamond }

export default function NodeFace({ node, agent = null, size = 24 }) {
  const spec = node || {}
  const kind = isMethodKind(spec.kind) ? 'method' : spec.kind
  const Icon = KIND[kind]
  if (!Icon && spec.agent_ref) return <AgentAvatar agent={agent} agentRef={spec.agent_ref} size={size} />
  return (
    <span className="inline-flex shrink-0 items-center justify-center text-mut" style={{ width: size, height: size }} aria-hidden="true">
      {Icon ? <Icon size={Math.round(size * 0.7)} /> : <ModelLogo modelId={spec.model?.id} submodel={spec.model?.submodel} size={size} />}
    </span>
  )
}
