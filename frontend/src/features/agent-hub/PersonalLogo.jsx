// 개인 에이전트의 얼굴 — 클라우드 개인 에이전트(dot · Grok Bot · Muse · Claude Duet)는 서비스 id 를 중앙 로고 지도(`ids.service`, assets/agent-logos/MANIFEST.json)로
// 풀고, 개요의 줄은 하네스 마크(Hermes 따위)나 이름의 머리글자다. 모두 판 · 테 없이 바탕에 바로 선다(`.personal-face`, D746 - D524 의 얼굴 판을 걷었다).
// 얼굴은 칸을 가득 채워 특화 에이전트의 봇 얼굴과 같은 크기로 선다(D769) - 캐릭터 그림(`fill`)은 투명한 여백을 잘라 낸 파일이고, 마크도 칸을 채운다. 바탕이 투명한 그림이라
// 자르지 않는다 - 원(`rounded-full`)은 키보드 링 · 상태 점이 서는 자리의 모양일 뿐이다. 만든 곳의 마크(xAI · OpenAI)나 글자 획을 빌리지 않는다.
// 그림이 없는 개인 에이전트(서비스가 `other` 인 줄 따위)는 이름의 머리글자 표지(`PersonalMonogram`)다.
// 얼굴 규약대로 장식이다(aria-hidden — 이름은 옆의 글자가 말한다). 홀로 서면 `label` 을 넘긴다. 뿌리에 `agent-face` 클래스가 붙어 다른 얼굴처럼 센다.
import { useState } from 'react'
import { LogoMark } from '../../components/AgentLogo.jsx'
import HarnessLogo from '../../components/HarnessLogo.jsx'
import { logoAsset, resolver } from '../../lib/agentLogos.js'
import { isCharacter, pictureUrl } from '../../lib/botPicture.js'
import { initials, serviceFace } from '../../lib/personalAgent.js'

const a11yOf = (label) => (label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' })

function Face({ size, className, label, children, ...rest }) {
  return (
    <span className={`agent-face personal-face ${className}`} style={{ width: size, height: size }} {...a11yOf(label)} {...rest}>
      {children}
    </span>
  )
}

/** 봇의 제 그림(D593, D873) - 사진은 원으로 자르고 앱의 캐릭터는 그대로 둔다. 그림이 없거나 열리지 않으면 `children`(그 앱의 얼굴)이 선다. `url` 은 `pictureUrl` 을 지난 것이다 */
export function OwnPicture({ url, size, className = '', label = null, children, ...rest }) {
  const [lost, setLost] = useState('')
  if (!url || lost === url) return children
  const whole = isCharacter(url)
  return (
    <Face size={size} className={whole ? className : `rounded-full ${className}`} label={label} data-picture={whole ? 'character' : 'photo'} {...rest}>
      <img src={url} alt="" width={size} height={size} draggable={false} onError={() => setLost(url)}
        style={{ display: 'block', width: size, height: size, objectFit: whole ? 'contain' : 'cover', borderRadius: whole ? 0 : '50%' }} />
    </Face>
  )
}

/** 이 서비스 id 가 중립이 아닌 자기 로고를 갖는가 */
export const hasPersonalLogo = (id) => resolver.serviceKey(id) !== resolver.fallback

/** id - 서비스 id(`dot` · `grok-bot` · `muse` · `claude-duet`). size - 얼굴 칸의 한 변(기본 40, 메뉴 항목은 20) */
export default function PersonalLogo({ id, size = 40, className = '', label = null }) {
  const key = resolver.serviceKey(id)
  return (
    <Face size={size} className={logoAsset(key).fill ? `rounded-full ${className}` : className} label={label}>
      <LogoMark logo={key} size={size} />
    </Face>
  )
}

/** 개요의 줄 가운데 벤더 마크가 분명한 서비스(`SERVICE_FACE` — Hermes 따위)의 얼굴 — agentRef 는 하네스 id. */
export function PersonalHarnessFace({ agentRef, size = 40, className = '', label = null }) {
  return (
    <Face size={size} className={className} label={label}>
      <HarnessLogo agentRef={agentRef} size={size} />
    </Face>
  )
}

/** 그림이 없는 개인 에이전트의 얼굴 — 이름의 머리글자(둘까지)를 판 없이 쓴다. `data-logo="monogram"` 이 시험의 표지다. 글자 크기는 칸의 절반이다 */
export function PersonalMonogram({ name, size = 40, className = '', label = null }) {
  return (
    <Face size={size} className={className} label={label}>
      <span data-logo="monogram" className="font-medium leading-none" style={{ fontSize: Math.max(9, Math.round(size * 0.5)) }}>
        {initials(name)}
      </span>
    </Face>
  )
}

// 개요 · 클라우드 줄의 얼굴(옛 components/PersonalAgents.jsx, D699 - 카드 구역을 걷고 Agent Hub 의 줄 · 상세가 이것을 쓴다). 그림이 있는 서비스(dot · Grok Bot)를 관례와 다른
// 연결 id 로 붙인 개요의 줄도 그 서비스의 캐릭터 사진이다(D549). 그 밖은 하네스 마크(Hermes 따위) · 이름의 머리글자다. 봇이 보내거나 주인이 고른 그림이 있으면 그것이 먼저다
export function PersonalFace({ entry, size = 32 }) {
  const { card } = entry
  const svc = entry.pcCaller?.service || entry.row?.service || entry.connectionService
  const logo = card.logo || (hasPersonalLogo(svc) ? svc : null)
  return (
    <OwnPicture url={card.picture} size={size}>
      {logo ? <PersonalLogo id={logo} size={size} />
        : card.face ? <PersonalHarnessFace agentRef={card.face} size={size} /> : <PersonalMonogram name={card.name} size={size} />}
    </OwnPicture>
  )
}

/** 연결이 고른 사진(주인의 사진, 없으면 봇의 사진)과 서비스만 있는 메시지와 일에도 같은 얼굴을 쓴다. */
export function AssistantPicture({ assistant: { name, picture, service }, size }) {
  const card = { name, picture: pictureUrl(picture), face: serviceFace(service) }
  return <PersonalFace entry={{ card, connectionService: service }} size={size} />
}
