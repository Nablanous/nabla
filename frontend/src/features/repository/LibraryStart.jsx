// 빈 도서관의 시작 화면(D769) - 아이콘 하나, 한 줄, 다음 할 일. Studio 의 모든 도서관이 같은 자리(`.starters`)에서 시작한다
import ToolIcon from '../../components/ToolIcon.jsx'

export default function LibraryStart({ icon, title, testId, children = null }) {
  return (
    <div className="starters" data-testid={testId}>
      <ToolIcon name={icon} size={28} className="text-dim" />
      <h2 className="text-lg font-medium text-ink">{title}</h2>
      {children && <div className="flex flex-wrap justify-center gap-2">{children}</div>}
    </div>
  )
}
