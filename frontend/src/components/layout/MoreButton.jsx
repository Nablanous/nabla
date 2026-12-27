// 머리의 ⋯ 단추(D698) - 주 동작 밖의 동작이 든 줄 메뉴를 연다(ContextMenu). 항목이 없으면 그리지 않는다.
// 오른쪽 누름도 같은 메뉴를 여는 줄은 ListRow 가 같은 훅으로 쥔다 - 이 단추는 머리처럼 ⋯ 하나만 있는 자리다
import IconButton from '../IconButton.jsx'
import { IconMore } from '../icons.jsx'
import { useContextMenu } from '../../lib/useContextMenu.js'

export default function MoreButton({ items, label = 'More actions', testId }) {
  const menu = useContextMenu(items)
  if (!items?.length) return null
  return (
    <>
      <IconButton label={label} icon={IconMore} size="md" data-testid={testId} {...menu.buttonProps(items, 'more')} />
      {menu.element}
    </>
  )
}
