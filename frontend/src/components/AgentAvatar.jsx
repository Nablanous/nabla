// 에이전트의 얼굴(D118 · D769) - 기본 에이전트는 만든 회사의 로고(HarnessLogo)이고, 특화 에이전트는 봇 얼굴이나 올린 사진(AgentPicture)이다.
//
// 캔버스 타일 · Agents 카드와 상세 · Chat 화자와 픽커 · 노드 패널 · 타임라인 레인 · 사이드바가 모두 이 하나를 쓴다. 로고의 규칙은 중앙 로고 지도 `lib/agentLogoMap.js` 와
// 자산 `assets/agent-logos/` 에 있다(하네스의 마크 → 엔진 모델의 제공자 마크 → 중립 아이콘, 글자는 없다 - D198).
//
// 하네스 로고 - 특화 에이전트의 얼굴은 어떤 하네스로 도는지 말하지 않으므로 28px 이상의 얼굴은 오른쪽 아래에 하네스의 로고를 작게 든다(D769). 로고는 배경 없이 얼굴 칸 밖으로
// 조금 나가 머리의 둥근 모서리에 살짝만 걸친다(`.agent-harness`) - 얼굴을 가리거나 파내지 않는다. 더 작은 얼굴에서는 로고가 읽히지 않아, 이름 옆에 로고를 따로 세우는 자리
// (HarnessMark)가 맡는다. 얼굴이 이미 로고인 기본 에이전트에는 없다.
//
// 설계 어시스턴트 Del(id `del`, 옛 대화의 `nabla` 도)은 벤더 로고가 아니라 플랫폼 마크(BrandMark)로 고정이다: 그 턴의
// 실행체는 설정·점수에 따라 바뀌지만(D115) 말하는 쪽은 언제나 Nabla 의 설계 어시스턴트다.
//
// 뿌리에는 늘 `agent-face` 클래스가 하나 붙는다 — 스펙이 "얼굴이 있다/없다" 를 이것으로 센다(Agents Cards·List).
//
// 접근성 — 얼굴은 기본이 장식이다(aria-hidden). 이름은 옆의 글자가 말한다. 목록 버튼의 접근 이름("Claude Code …")이
// 로고 때문에 바뀌지 않게 로고에 title 을 넘기지 않는다(`toContainText`·`getByRole(name)` 스펙이 그 이름을 본다).
// 얼굴 하나만 덩그러니 서는 자리(옆에 이름이 없다)는 `label`(에이전트 이름)을 넘긴다 — 그러면 `role="img"` + `aria-label` 이고 안쪽 마크는 장식으로 남는다.
//
// 판도 틀도 없다(D769) - 로고는 배경 없이 바탕에 바로 선다. `size` 는 얼굴의 칸이고, 로고와 봇 얼굴 · 사진 · 캐릭터는 그 칸에서 눈에 보이는 크기가 같다(D813, AgentLogo).
import { createContext, useContext } from 'react'
import AgentPicture from './AgentPicture.jsx'
import HarnessLogo from './HarnessLogo.jsx'
import BrandMark, { isPlatformMark } from './BrandMark.jsx'
import { picturedAgent, useAgentPicture } from '../lib/agentPictures.js'
import { cornerLogo } from '../lib/cornerLogo.js'

const a11yOf = (label) => (label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' })

// 아직 만들지 않은 에이전트(Chat 의 제안)는 문서에 든 얼굴이다
const drafted = (agent) => (agent?.profileIcon ? { icon: agent.profileIcon, color: agent.profileColor, head: agent.profileHead } : null)
// 하네스를 말하는 문서 - 받은 문서에 하네스가 없으면(id 만 아는 자리) 같은 때 읽은 로스터의 문서다
const withHarness = (agent, id) => (agent?.harness_id || agent?.engine ? agent : picturedAgent(id))

// 다른 컴퓨터의 목록 안에서는 같은 id를 가진 이 PC의 얼굴을 읽지 않는다(D888).
export const OtherPictures = createContext(null)

/** `fallback` 은 얼굴이 없는 에이전트의 자리에 서는 그림이다. 부르는 쪽이 넘기지 않으면 하네스의 로고다 */
export default function AgentAvatar({ agent = null, agentRef = null, size = 24, className = '', label = null, harness = true, fallback = null }) {
  const id = agent?.id || agentRef || null
  const pictures = useContext(OtherPictures)
  const local = useAgentPicture(pictures ? null : id)
  const picture = pictures ? pictures.get(id) : local || drafted(agent)
  if (!picture && fallback && !isPlatformMark(id)) return fallback
  if (!picture) return <LogoFace agent={agent} agentRef={agentRef} size={size} className={className} label={label} />
  return <PicturedFace picture={picture} agent={harness ? (pictures ? agent : withHarness(agent, id)) : null} size={size} className={className} label={label} />
}

/** 봇 얼굴이나 사진 하나. `agent` 는 오른쪽 아래 하네스 로고의 에이전트 문서이고, 없으면 얼굴만이다 */
export function PicturedFace({ picture, agent = null, size, className = '', label = null }) {
  const mark = agent ? cornerLogo(size) : 0
  if (!mark) return <AgentPicture picture={picture} size={size} className={`agent-face ${className}`} label={label} />
  return (
    <span className={`agent-face agent-with-harness ${className}`} style={{ width: size, height: size }} {...a11yOf(label)}>
      <AgentPicture picture={picture} size={size} className="" />
      <span className="agent-harness"><HarnessLogo agent={agent} size={mark} /></span>
    </span>
  )
}

function LogoFace({ agent = null, agentRef = null, size, className = '', label = null }) {
  const id = agent?.id || agentRef || null
  if (isPlatformMark(id) && (!agent || agent.platform_agent || agent.runtime === 'nabla-platform' || agent.runtime === 'platform' || !agent.runtime)) {
    return <BrandMark id={id} size={size} label={label} className={`agent-face ${className}`} />
  }
  return (
    <span className={`agent-face inline-flex shrink-0 items-center justify-center ${className}`} style={{ width: size, height: size }} {...a11yOf(label)}>
      <HarnessLogo agent={agent} agentRef={agentRef} size={size} />
    </span>
  )
}

/** 이름 옆의 하네스 로고 - 얼굴이 작아 로고를 들지 못하는 자리에서 특화 에이전트의 이름 뒤에 선다. 기본 에이전트에는 없다(얼굴이 그 로고다) */
export function HarnessMark({ agent = null, agentRef = null, size = 12, className = '' }) {
  const id = agent?.id || agentRef || null
  const pictures = useContext(OtherPictures)
  const local = useAgentPicture(pictures ? null : id)
  const picture = pictures ? pictures.get(id) : local || drafted(agent)
  const doc = pictures ? agent : withHarness(agent, id)
  if (!picture || !doc) return null
  return <span className={`harness-mark ${className}`} aria-hidden="true"><HarnessLogo agent={doc} size={size} /></span>
}
