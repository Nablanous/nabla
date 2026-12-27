// Git 이 없는 PC 의 한 줄 - 프로젝트는 모두 Git 저장소라, 고르기 전에 말하고 받는 곳을 준다. 깔고 돌아오면 부르는 화면이 다시 읽는다(`useReturn`).
import { useEffect, useRef } from 'react'
import { GET_GIT } from '../lib/agentsCopy.js'
import Notice from './Notice.jsx'

/** `active` 인 동안 사람이 이 창으로 돌아올 때마다 `read` 를 부른다 */
export function useReturn(active, read) {
  const latest = useRef(read)
  latest.current = read
  useEffect(() => {
    if (!active) return undefined
    const back = () => { latest.current() }
    window.addEventListener('focus', back)
    return () => window.removeEventListener('focus', back)
  }, [active])
}

export function GetGit({ className = 'link-btn' }) {
  return <a href={GET_GIT.href} target="_blank" rel="noreferrer" className={className}>{GET_GIT.label} ↗</a>
}

export default function GitMissing() {
  return <Notice tone="warn" testId="git-missing" title={<>Projects need Git, which isn't installed. <GetGit /></>} />
}
