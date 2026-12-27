// 맨 아래를 따라가는 칸(D766) - 방의 흐름과 세션의 차례가 함께 쓴다. 맨 아래를 보고 있으면 새 글 · 늘어난 글 · 바뀐 폭에도 맨 아래에 머물고, 위로 올려 읽는 중이면 그 자리를 지킨다.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

const NEAR_BOTTOM = 96             // px - 이만큼 안이면 맨 아래를 보고 있는 것이다

/** `{scroller, flow, away, onScroll, toLatest}` - `scroller` 는 구르는 칸, `flow` 는 그 안의 내용의 ref 다. `mark` 가 바뀌면 그리기 전에 자리를 맞춘다. `away` 는 위로 올려 읽는 중인가.
 *  `follow` 가 거짓이면 처음에는 맨 위에 선다 - 끝난 글은 처음부터 읽는다 */
export function useStick(mark, { follow = true } = {}) {
  const scroller = useRef(null)
  const flow = useRef(null)
  const stick = useRef(follow)
  const [away, setAway] = useState(false)
  const settle = () => { const el = scroller.current; if (el && stick.current) el.scrollTop = el.scrollHeight }
  const onScroll = () => {
    const el = scroller.current
    if (!el) return
    stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM
    if (away === stick.current) setAway(!stick.current)
  }
  const toLatest = () => { stick.current = true; settle(); setAway(false) }
  useLayoutEffect(settle, [mark])
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined' || !scroller.current || !flow.current) return undefined
    const watch = new ResizeObserver(settle)
    watch.observe(scroller.current)
    watch.observe(flow.current)
    return () => watch.disconnect()
  }, [])
  return { scroller, flow, away, onScroll, toLatest }
}
