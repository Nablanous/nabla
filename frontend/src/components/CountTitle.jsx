// 묶음 제목과 그 수(D769) - 수는 괄호도 가운뎃점도 없이 옅은 숫자로 제목 뒤에 선다. 0 이면 제목만 그린다. Inbox 의 모든 구역이 쓴다
export default function CountTitle({ children, count = 0, id }) {
  return (
    <h2 id={id} className="text-base font-medium text-ink">
      {children}{count > 0 && <span className="font-normal tabular-nums text-dim"> {count}</span>}
    </h2>
  )
}
