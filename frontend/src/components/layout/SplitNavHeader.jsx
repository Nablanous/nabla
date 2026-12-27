// 사이드바의 52px 머리(D698) - 제목 하나와 아이콘 동작(찾기 · `+` · ⋯). 동작은 28px 아이콘 단추이고, `menu` 를 주면 마지막에 ⋯ 단추가 서서 그 줄 메뉴를 연다
import IconButton from '../IconButton.jsx'
import MoreButton from './MoreButton.jsx'

/** `title` - 글, 또는 제목을 겸하는 고르기(Workspace 의 자리 전환기) · `actions` - `[{ id, label, icon, onClick, disabled?, title?, testId? }]` · `menu` - ContextMenu 항목(없으면 ⋯ 가 없다) ·
 *  `children` - 그 밖의 칸 */
export default function SplitNavHeader({ title, actions = [], menu = null, menuLabel = 'More actions', menuTestId, titleId, children }) {
  return (
    <div className="split-nav-header">
      <h2 id={titleId} className="split-nav-title" data-control={typeof title === 'string' ? undefined : ''}>{title}</h2>
      {children}
      {actions.map((action) => (
        <IconButton key={action.id} label={action.label} icon={action.icon} size="md" onClick={action.onClick}
          disabled={action.disabled} title={action.title} data-testid={action.testId} />
      ))}
      <MoreButton items={menu} label={menuLabel} testId={menuTestId} />
    </div>
  )
}
