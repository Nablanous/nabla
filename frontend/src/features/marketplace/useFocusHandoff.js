// 화면이 바뀌며 초점을 쥔 요소가 사라지는 전환의 초점 이동을 한 곳에서 맡는다(키보드 · 화면 낭독기 사용자가 자리를 잃지 않게).
// 누르면 자기를 걷는 단추(`Back` · `N connected ›` · `View all`)와, 목록의 카드를 상세로 바꾸는 눌림이 이런 전환이다 - 초점을 쥔 요소가 DOM 에서 빠지면
// 브라우저가 초점을 BODY 로 떨어뜨려 키보드 사용자는 탭 순서의 맨 처음부터 다시 시작해야 한다.
//   · `after(pick)` - 전환을 일으키는 핸들러가 도착지를 적어 둔다. 도착지(상세의 제목 · 목록으로 돌아온 카드)는 그 전환이 그려야 생기므로 핸들러에서 곧바로
//     초점을 줄 수 없다. `pick()` 은 다음 그림에서 DOM 이 바뀐 직후 · 화면에 그려지기 전(layout effect)에 불리고, 초점을 줄 요소를 돌려준다(없으면 null).
//     도착지가 그 그림에 아직 없으면(로스터를 읽는 중이라 상세가 로스터 뒤에 선다) 적은 것을 남겨 다음 그림마다 다시 찾는다. 그사이 사람이 초점을 다른 요소로
//     옮겼으면 버린다 - 늦게 선 도착지가 사람이 옮긴 자리를 빼앗지 않게. 초점이 BODY 에 떨어졌거나 적을 때의 요소에 그대로 있을 때만 기다린다.
//   · 안전망 - 도착지를 적지 않은 전환이거나 도착지가 비었어도, 이 화면 안에서 마지막으로 초점을 가졌던 요소가 사라져 초점이 BODY 로 떨어졌다면 `fallback()` 으로 준다.
//     이 화면이 연 대화상자 안의 초점은 세지 않는다 - 대화상자는 닫힐 때 연 자리로 초점을 돌려주는 자기 몫이 있다(Modal).
// 쓰는 쪽은 반환값의 `track` 을 화면 루트의 `onFocus` 에 건다(React 의 onFocus 는 안쪽 요소의 초점도 받는다).
import { useCallback, useLayoutEffect, useRef } from 'react'

const lost = () => !document.activeElement || document.activeElement === document.body || document.activeElement === document.documentElement

export function useFocusHandoff({ active = true, fallback }) {
  const goal = useRef(null)            // 아직 초점을 주지 못한 도착지 `{ pick, from }` - `from` 은 적을 때 초점을 쥐었던 요소
  const last = useRef(null)            // 이 화면 안에서 마지막으로 초점을 가졌던 요소(지금은 DOM 에 없을 수 있다)
  const fallbackRef = useRef(fallback)
  fallbackRef.current = fallback

  const after = useCallback((pick) => { goal.current = { pick, from: document.activeElement } }, [])
  const track = useCallback((e) => {
    const t = e.target
    if (t instanceof Element && t.closest('[role="dialog"]') === e.currentTarget.closest('[role="dialog"]')) last.current = t
  }, [])

  // 스크롤은 도착지 함수가 정한다 - 여기서는 화면이 튀지 않게 막기만 한다
  const take = (el) => {
    if (!el || typeof el.focus !== 'function') return false
    el.focus({ preventScroll: true })
    if (document.activeElement !== el) return false
    last.current = el
    return true
  }

  useLayoutEffect(() => {
    const pending = goal.current
    if (!active) { goal.current = null; return }
    if (pending) {
      if (!lost() && document.activeElement !== pending.from) goal.current = null
      else if (take(pending.pick())) { goal.current = null; return }
    }
    const was = last.current
    if (was && !was.isConnected) {
      last.current = null              // 사라진 그림에서 한 번만 판정한다 - 낡은 요소가 나중 그림에서 초점을 가져가지 않게
      if (lost()) take(fallbackRef.current && fallbackRef.current())
    }
  })

  return { after, track }
}
