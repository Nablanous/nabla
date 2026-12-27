// 사이드바의 32px 보기 줄(D698) - 아이콘 · 이름 · 수. 고른 줄은 `aria-current="page"` 이고 한 단 짙은 면과 제목색 글자다(`.nav-row`, D769)
export default function NavRow({ icon: Icon = null, label, count = null, current = false, onClick, testId, title }) {
  return (
    <button type="button" className="nav-row" aria-current={current ? 'page' : undefined} onClick={onClick} data-testid={testId} title={title}>
      {Icon ? <Icon size={16} /> : null}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {count != null && <span className="nav-row-count">{count}</span>}
    </button>
  )
}
