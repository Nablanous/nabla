// 플랫폼의 얼굴(D124 · D197 · D769) — 공식 ∇ 마크(`brand/NablaMark`)를 다른 얼굴과 같은 칸에 판 없이 세운다. AgentAvatar 가 설계 어시스턴트 Del 의 얼굴로 쓴다.
// 사이드바 머리와 잠금 화면은 칸 없이 `NablaMark` 를 직접 둔다. 플랫폼은 Nabla 하나, 설계 어시스턴트는 Del 하나다(D136) — 누구인지는 옆의 이름이 말한다.
//
// id 어휘: 플랫폼은 `nabla`, 설계 어시스턴트는 `del`(옛 대화의 화자 `nabla` 도 여기 온다). `delp` 로스터 편
// ("Del (Legacy dsh)")은 에이전트이지 플랫폼이 아니므로 여기 오지 않는다 — AgentAvatar 가 `del`·`nabla` 만 이리로 보낸다.
import NablaMark, { MARK_ASPECT } from './brand/NablaMark.jsx'

export const isPlatformMark = (id) => id === 'nabla' || id === 'del'

// 칸의 한 변 → 마크의 높이. 마크는 가로가 길어 가로를 칸에 맞춘다(칸의 0.92 - 다른 로고와 같은 몫이다, AgentLogo)
const markHeight = (size) => Math.floor((size * 0.92) / MARK_ASPECT)

export default function BrandMark({ id = 'nabla', size = 24, label = null, className = '' }) {
  return (
    <span className={`brand-mark ${className}`} data-mark={id === 'del' ? 'del' : 'nabla'} style={{ width: size, height: size }}
      role={label ? 'img' : undefined} aria-label={label || undefined} aria-hidden={label ? undefined : 'true'}>
      <NablaMark size={markHeight(size)} decorative />
    </span>
  )
}
