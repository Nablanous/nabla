// 화면을 옮기며 보내는 포커스(D766) - 누른 자리(방 목록의 줄 · 알림의 단추 · 닫힌 창)는 화면과 함께 내려가거나 숨으므로, 새 화면이 받지 않으면 포커스가 <body> 로 떨어진다.
// 그때 포커스가 열린 창(모달 · 대화상자) 안이면 옮기지 않는다: 늦게 끝난 숨기기가 뒤쪽 화면을 바꿀 때 그사이 연 Settings 의 포커스를 빼앗아 Tab 이 창 밖으로 나갔다(Modal 의 가두기는
// 창 안의 키만 본다, Codex 4차 검토 P2). 닫히며 화면을 바꾼 창(Create project 의 끝)은 이 효과가 돌 때 이미 DOM 에 없어 그 안이 아니다
import { useEffect, useRef } from 'react'

const OPEN_WINDOW = '[aria-modal="true"], [role="dialog"], [role="alertdialog"]'

/** 제목에 거는 ref - `enter` 는 `{n, to}` 이고 `n` 이 바뀔 때마다 한 번 옮긴다. `to` 가 'composer' 면 `toComposer()`(입력칸이 없으면 null)를, 그 밖에는 제목을 고른다.
 *  `to` 가 없으면 옮기지 않는다 - 사람이 누르지 않고 저절로 열린 화면이다 */
export function useEntryFocus(enter, toComposer = null) {
  const ref = useRef(null)
  useEffect(() => {
    if (!enter?.to || document.activeElement?.closest?.(OPEN_WINDOW)) return
    if (enter.to === 'composer' && toComposer) toComposer()
    else ref.current?.focus({ preventScroll: true })
  }, [enter?.n])  // eslint-disable-line react-hooks/exhaustive-deps
  return ref
}
