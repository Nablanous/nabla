// 봇 대화의 화자 얼굴(D593) - 연결 하나를 나눠 쓰는 봇(Grok Bot 의 Nablanous PM · Marlow PM …)마다 제 얼굴이 선다.
// 순서: 봇이 MCP 로 보낸 그림(서버가 실은 data: URL, `lib/operatedChat.js` 의 `faceOf`) > Agent Hub › Personal Agents 카드 · Inbox 의 보낸 이(`inbox/SenderFace.jsx`)와 같은 기본 얼굴 -
// 개인 에이전트의 서비스 · 연결의 서비스 · 연결 id 가운데 캐릭터 사진이 있는 것(Grok Bot · dot · Muse - `PersonalLogo`) > 벤더 마크가 분명한 서비스의 마크(Hermes 따위)
// > 아는 연결이면 이름의 머리글자 > 중립 얼굴. 다른 봇의 얼굴은 빌리지 않는다. 그림을 못 불러오면 기본 얼굴로 내려간다(깨진 그림 표시가 남지 않는다).
// 얼굴은 판 없는 개인 얼굴(`.personal-face`, D746 - D524 의 얼굴 판을 걷었다)이고, 봇이 보낸 그림을 그리는 법은 Agent Hub 와 같다(`OwnPicture`). 얼굴은 장식이다
// (aria-hidden) - 이름은 옆의 글자가 말한다.
// `data-bot-face` 가 시험의 표지다: `caller`(봇이 보낸 그림) · `service`(기본 얼굴).
import PersonalLogo, { OwnPicture, PersonalHarnessFace, PersonalMonogram, hasPersonalLogo } from '../features/agent-hub/PersonalLogo.jsx'
import { pictureUrl } from '../lib/botPicture.js'
import { serviceFace } from '../lib/personalAgent.js'

/** face - `faceOf` 의 `{ name, service, connectionService, connectionId, url }`. size - 얼굴 칸의 한 변(목록 행 32 · 머리 줄 24 · 메타 줄 14). */
export default function BotFace({ face, size = 24, className = '', label = null }) {
  const logo = [face?.service, face?.connectionService, face?.connectionId].find((id) => id && hasPersonalLogo(id))
  const mark = serviceFace(face?.service) || serviceFace(face?.connectionService)
  return (
    <OwnPicture url={pictureUrl(face?.url)} size={size} className={className} label={label} data-bot-face="caller">
      <span className={`inline-flex shrink-0 ${className}`} data-bot-face="service" data-service={face?.service || 'other'}>
        {logo ? <PersonalLogo id={logo} size={size} label={label} />
          : mark ? <PersonalHarnessFace agentRef={mark} size={size} className="rounded-full" label={label} />
          : face?.connectionId && face?.name ? <PersonalMonogram name={face.name} size={size} className="rounded-full" label={label} />
          : <PersonalLogo id="other" size={size} label={label} />}
      </span>
    </OwnPicture>
  )
}
