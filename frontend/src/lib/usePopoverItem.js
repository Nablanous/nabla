// 레일 팝오버를 여는 상태 항목 하나가 App 의 값 하나(`railPop` - null 이거나 항목 이름)와 맺는 약속(app-frame) - 열림 판정 · 토글 · 닫기 · 사라질 때 닫기.
// 팝오버는 한 번에 하나다: 한 항목이 열리면 값이 그 이름으로 바뀌어 다른 항목의 팝오버는 저절로 닫힌다(값을 쥐는 쪽은 App).
import { useCallback, useEffect } from 'react'

/**
 * `name` 항목 이름 · `popover` 지금 열린 팝오버 · `onPopover(값)` 값을 바꾼다 ·
 * `has` 보일 것이 있는가 · `sticky` 자기 팝오버가 열려 있는 동안에는 보일 것이 없어도 남는가(Needs you - 승인 도중 목록이 비어도 몸통이 갑자기 사라지지 않게. 닫히면 사라진다).
 * `shown` 이 거짓인데 팝오버가 열려 있으면 값을 비운다 - 안 비우면 항목이 다시 설 때 팝오버가 저절로 열린다.
 */
export function usePopoverItem(name, popover, onPopover, { has = true, sticky = false } = {}) {
  const open = popover === name
  const shown = has || (sticky && open)
  const toggle = useCallback(() => onPopover(open ? null : name), [onPopover, open, name])
  const close = useCallback(() => onPopover(null), [onPopover])
  useEffect(() => { if (open && !shown) onPopover(null) }, [open, shown, onPopover])
  return { open, shown, toggle, close }
}
