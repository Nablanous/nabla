// `Copy path` 아이콘 단추 — 경로는 화면에 그리지 않고 클립보드로만 낸다(workspace.prd.md §7.2). 누른 뒤 1.2초 동안 툴팁이 결과(`Copied` · `Copy failed`)를 말한다.
import { useEffect, useRef, useState } from 'react'
import IconButton from '../../components/IconButton.jsx'
import { IconCopy } from '../../components/icons.jsx'

// `idleTitle` - 쉬는 때의 툴팁. 경로가 아닌 값(팀 스페이스 id 등)을 낼 때 그 말로 바꾼다
export default function CopyPathButton({ path, testId, size = 15, label = 'Copy path', idleTitle = 'Copy path' }) {
  const [copy, setCopy] = useState('')            // '' | 'copied' | 'failed'
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  const copyPath = async () => {
    let next = 'copied'
    try { await navigator.clipboard.writeText(path) } catch { next = 'failed' /* 클립보드 권한이 없거나 안전하지 않은 주소 */ }
    setCopy(next)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setCopy(''), 1200)
  }
  if (!path) return null
  return (
    <IconButton label={label} title={copy === 'copied' ? 'Copied' : copy === 'failed' ? 'Copy failed' : idleTitle} icon={IconCopy} size={size}
      onClick={copyPath} data-testid={testId} />
  )
}
