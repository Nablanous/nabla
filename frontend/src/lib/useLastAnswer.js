// 마지막 답(lastAnswers.js)으로 시작해 제 답으로 갈아 끼우는 상태 하나(D758). 값은 `value`, 아직 앞 화면의 답이면 `kept` 가 참이다.
import { useCallback, useState } from 'react'
import { lastAnswer } from './lastAnswers.js'

/**
 * `show(값 | 앞 값 → 값)` - 이 화면이 받은 답을 세운다 ·
 * `drop()` - 읽기가 실패했다. 아직 앞 화면의 답이면 걷는다(처음 여는 화면의 실패와 같다). 이 화면이 받은 답은 지킨다 - 일시적 실패가 확인된 것을 지우지 않는다(#911).
 */
export function useLastAnswer(name) {
  const [held, setHeld] = useState(() => { const value = lastAnswer(name); return { value, kept: value !== null } })
  const show = useCallback((next) => setHeld((prev) => ({ value: typeof next === 'function' ? next(prev.value) : next, kept: false })), [])
  const drop = useCallback(() => setHeld((prev) => (prev.kept ? { value: null, kept: false } : prev)), [])
  return { ...held, show, drop }
}
