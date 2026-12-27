// 사이드바 · 캔버스의 두 줄 목록 줄(D698) - 얼굴 · 제목 · 메타 · 꼬리(시각이나 볼 일의 낱말) · ⋯. `menuItems` 하나가 오른쪽 누름 · Shift+F10 ·
// ContextMenu 키 · ⋯ 단추를 같은 메뉴로 잇는다. 줄 전체를 누르는 단추와 ⋯ 단추는 형제다(단추 안에 단추를 두지 않는다)
import IconButton from '../IconButton.jsx'
import { IconMore } from '../icons.jsx'
import { useContextMenu } from '../../lib/useContextMenu.js'

export function moveListFocus(event) {
  if (!['ArrowDown', 'ArrowUp'].includes(event.key) || !event.target.matches('[data-list-row-trigger]')) return
  const rows = [...event.currentTarget.querySelectorAll('[data-list-row-trigger]')]
  const index = rows.indexOf(event.target)
  if (index < 0) return
  event.preventDefault()
  rows[(index + (event.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length]?.focus()
}

// `className` 은 뿌리 줄에 더하는 표지(Agent Hub 의 `.agent-card` - 스펙이 줄을 그 표지로 찾는다, D699 · 명세 8.5 D19), 그 밖의 `data-*` 는 뿌리 줄에 그대로 간다
export default function ListRow({ face = null, title, meta = '', trail = null, current = false, onClick, menuItems = null,
  menuLabel = 'More actions', testId, buttonTestId, titleAttr, className = '', ...rest }) {
  const items = Array.isArray(menuItems) && menuItems.length ? menuItems : null
  const menu = useContextMenu(items)
  return (
    <div className={className ? `list-row ${className}` : 'list-row'} aria-current={current ? 'true' : undefined} data-testid={testId} {...rest}
      {...(items ? menu.rowProps(items) : {})}>
      <button type="button" onClick={onClick} aria-current={current ? 'true' : undefined} title={titleAttr} data-testid={buttonTestId} data-list-row-trigger
        className="flex min-w-0 flex-1 items-center gap-2.5 self-stretch rounded-[inherit] text-left">
        {face != null && <span className="list-row-face">{face}</span>}
        <span className="list-row-text">
          <span className="list-row-title">{title}</span>
          {meta ? <span className="list-row-meta">{meta}</span> : null}
        </span>
        {trail != null && <span className="list-row-trail">{trail}</span>}
      </button>
      {items && (
        <div className="list-row-actions">
          <IconButton label={menuLabel} icon={IconMore} size="md" {...menu.buttonProps(items, 'row')} />
        </div>
      )}
      {menu.element}
    </div>
  )
}
