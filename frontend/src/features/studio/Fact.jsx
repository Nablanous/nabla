// `<dl>` 안의 사실 한 줄 - 왼쪽에 이름, 오른쪽에 값(D769). `plain` 이면 값이 글이고, 아니면 id · 명령처럼 고정폭이다
export default function Fact({ name, plain = false, children }) {
  return <div className="library-fact"><dt title={name}>{name}</dt><dd data-plain={plain || undefined}>{children}</dd></div>
}
