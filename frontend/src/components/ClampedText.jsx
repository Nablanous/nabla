// 긴 글 하나 - 정한 줄까지만 보이고, 넘칠 때만 `Show more` 가 선다. 넘치는지는 그려진 높이로 잰다(글자 수는 폭에 따라 틀린다)
import { useEffect, useRef, useState } from 'react'

const CLAMP = { 3: 'line-clamp-3', 6: 'line-clamp-6' }

export default function ClampedText({ text, lines = 6, className = 'text-sm text-ink', testId }) {
  const [open, setOpen] = useState(false)
  const [overflow, setOverflow] = useState(false)
  const box = useRef(null)
  useEffect(() => {
    const element = box.current
    const measure = () => setOverflow(element.scrollHeight > element.clientHeight + 1)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [text, open])
  return <>
    <p ref={box} className={`${className} whitespace-pre-wrap break-words ${open ? '' : CLAMP[lines]}`} data-testid={testId}>{text}</p>
    {(open || overflow) && <button type="button" className="link-btn text-xs"
      aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Show less' : 'Show more'}</button>}
  </>
}
