// 방의 옆 칸(D766) - 세션 · 사람 · worktree · 활동 · 설정 · 보관함이 서는 틀이다. 한 번에 하나만 서고(부르는 쪽이 칸마다 `key` 를 준다) Esc 와 Close 가 닫는다. 좁은 방에서는 흐름을 덮는다
// (index.css 의 `.room-panel`). 창이 아니라 화면의 한 칸이라 흐름은 그대로 쓸 수 있다.
//   · 포커스 - 메뉴에서 연 칸은 제목으로 간다. 메시지를 눌러 연 세션은 메시지에 둔다(화살표로 다음 세션을 이어 본다). 흐름을 덮으면 어느 쪽이든 칸으로 온다.
//     닫힐 때 포커스가 칸 안이었으면 연 자리로 돌아간다.
//   · Esc 는 칸 밖의 글칸(이름 고치기 · 목록 거르기 · 방의 입력칸)에 있을 때는 그 글칸의 몫이다 - 쓰던 글을 버리려던 Esc 가 칸을 닫지 않는다.
//   · 네이티브 웹 탭 덮개를 등록하지 않는다 - Workspace 안의 칸이라 Chat 의 웹 탭을 가릴 일이 없다.
import { useLayoutEffect, useRef } from 'react'
import IconButton from '../../components/IconButton.jsx'
import { IconX } from '../../components/icons.jsx'
import { isComposingKey } from '../../lib/shortcuts.js'
import { useEscape } from '../../lib/useEscape.js'

const OPEN_WINDOW = '[aria-modal="true"], [role="dialog"], [role="alertdialog"]'

/** `sub` 는 제목 아래의 한 줄, `actions` 는 그 아래의 단추 줄, `foot` 은 바닥에 붙는 칸(답장)이다. `body` 는 구르는 칸에 줄 속성이다(ref · onScroll) */
export default function RoomPanel({ label, title, active = true, focusHead = true, onClose, sub = null, actions = null, foot = null, body = null, testId, children, ...rest }) {
  const box = useRef(null)
  const head = useRef(null)
  const mine = (e) => { const field = e.target?.closest?.('input, textarea, select'); return !isComposingKey(e) && (!field || !!box.current?.contains(field)) }
  useEscape(onClose, { enabled: active, overlay: false, when: mine })
  useLayoutEffect(() => {
    const opener = document.activeElement
    const node = box.current
    const covers = getComputedStyle(node).position === 'absolute'
    if ((focusHead || covers) && !opener?.closest?.(OPEN_WINDOW)) head.current?.focus({ preventScroll: true })
    return () => {
      if (!node.contains(document.activeElement)) return
      requestAnimationFrame(() => {
        const lost = !document.activeElement || document.activeElement === document.body
        if (lost && opener && opener !== document.body && opener.isConnected) opener.focus({ preventScroll: true })
      })
    }
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <section ref={box} className="room-panel" aria-label={label || (typeof title === 'string' ? title : undefined)} data-testid={testId} {...rest}>
      <div className="room-panel-head">
        <h2 ref={head} tabIndex={-1} className="room-panel-title" title={typeof title === 'string' ? title : undefined}>{title}</h2>
        <IconButton label="Close" icon={IconX} size="md" onClick={onClose} data-testid={testId && `${testId}-close`} />
      </div>
      {sub && <div className="room-panel-sub">{sub}</div>}
      {actions && <div className="room-panel-actions">{actions}</div>}
      <div className="room-panel-body" {...(body || {})}>{children}</div>
      {foot && <div className="room-panel-foot">{foot}</div>}
    </section>
  )
}
