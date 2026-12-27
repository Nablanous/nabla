// Studio 화면의 실패 한 줄(D723) - `lib/studioError.js` 가 낸 `{ line, detail }` 을 공용 ErrorState 로 그린다.
// 서버 글에 계정 메일이 들었을 때만 가린 글로 감싼다(D703) - 메일이 없는 문자열은 그대로 넘겨 공용 ErrorDetails 의 한 번 펼치기 · 원문 분리를 따른다.
import { hasEmail } from '../../lib/privateText.js'
import { PrivateInline } from '../PrivateText.jsx'
import { ErrorState } from '../ui/index.js'

const safe = (text) => (hasEmail(text) ? <PrivateInline text={text} /> : text)

export default function StudioError({ error, ...rest }) {
  if (!error) return null
  const more = error.detail && error.detail !== error.line
  return <ErrorState title={safe(error.line)} detail={more ? safe(error.detail) : ''} {...rest} />
}
