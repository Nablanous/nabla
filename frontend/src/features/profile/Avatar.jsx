// 사람의 얼굴(D512) - 사진이 있으면 사진, 없으면 머리글자, 이름도 모르면 사람 모양 아이콘. 장식이다(aria-hidden) - 이름은 이것을 단 단추 · 줄이 말한다.
// 머리글자는 글자 노드가 아니라 CSS 가 `data-initials` 를 그린다(index.css 의 `.avatar[data-initials]::before`): 레일에서 보이는 글은 계정 항목의 이름 한 줄뿐이어야 하고
// (D502 1 · D531 - `rail.spec.js` 가 레일의 글을 잰다) 머리글자는 이름이 아니라 얼굴의 그림이라서다. 그래서 화면 읽기 프로그램 · 복사에도 실리지 않는다.
// 사진은 리퍼러 없이 읽고, 못 읽으면(지운 사진 · 막힌 망) 그 주소를 기억해 머리글자로 돌아간다.
import { useState } from 'react'
import { IconUser } from '../../components/icons.jsx'

export default function Avatar({ profile, size = 24, className = '' }) {
  const [broken, setBroken] = useState('')
  const picture = profile?.picture && profile.picture !== broken ? profile.picture : ''
  const initials = !picture && profile?.initials ? profile.initials : ''
  return (
    <span aria-hidden="true" data-testid="avatar" data-initials={initials || undefined} data-picture={picture ? '' : undefined}
      className={`avatar ${className}`} style={{ width: size, height: size, fontSize: Math.max(9, Math.round(size * (initials.length > 1 ? 0.38 : 0.46))) }}>
      {picture
        ? <img src={picture} alt="" referrerPolicy="no-referrer" draggable={false} onError={() => setBroken(picture)} />
        : !initials && <IconUser size={Math.round(size * 0.58)} />}
    </span>
  )
}
