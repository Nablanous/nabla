// 띠(Banner) - 막힘 · 데이터 손실을 화면 머리 아래 한 줄로 알린다(ui-overhaul §6.6 · 문구 규칙 C4). 모양은 공용 안내(`Notice`)의 strip 이다.
//   · children - 한 줄 글. 느낌표 · 이모지 없이 "무엇이 막혔나" 만 쓴다. action - `{ label, onClick, testId }`. onClose - 있으면 `Dismiss` 가 선다
import Notice from './Notice.jsx'

export default function Banner({ tone = 'warn', children, ...rest }) {
  return <Notice surface="strip" tone={tone} title={children} {...rest} />
}
