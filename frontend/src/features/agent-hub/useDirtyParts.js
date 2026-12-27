// 상세 화면 하나에 든 편집 칸들의 "저장하지 않은 글이 있나" 를 모아 한 값으로 알린다 — 에이전트 상세와 Del 상세가 쓴다.
// 칸마다 열쇠 하나(`system-prompt` · `skill:<이름>`)로 `mark(열쇠, 참/거짓)` 를 부르고, 하나라도 참이면 `onDirtyChange(true)` 다.
// Agents 가 그 값으로 Back 앞에서 묻는다. 칸은 사라질 때 거짓을 알리고, 화면이 사라질 때는 이 훅이 거짓을 알린다.
import { useCallback, useEffect, useRef, useState } from 'react'

export function useDirtyParts(onDirtyChange) {
  const [parts, setParts] = useState({})
  const mark = useCallback((part, value) => setParts((cur) => (Boolean(cur[part]) === value ? cur : { ...cur, [part]: value })), [])
  const any = Object.values(parts).some(Boolean)
  const report = useRef(onDirtyChange)
  report.current = onDirtyChange
  useEffect(() => { report.current?.(any) }, [any])
  useEffect(() => () => report.current?.(false), [])
  return mark
}
