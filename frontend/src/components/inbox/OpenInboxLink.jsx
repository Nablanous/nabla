// 비용 승인을 기다린다는 오류 옆의 "Open Inbox" 단추 - App 의 탭 이동(`RepositoryNavigation` 문맥이 담은 `goSidebar`)으로 Inbox 를 연다.
// Chat · Team 실행 시트 · Runs · 노드 대화가 같은 단추를 쓴다. 문맥이 없는 자리(단독 마운트 · 시험)에서는 아무것도 그리지 않는다.
import { useContext } from 'react'
import { RepositoryNavigation } from '../../features/repository/navigation.js'

export default function OpenInboxLink({ className = '' }) {
  const navigate = useContext(RepositoryNavigation)
  if (typeof navigate !== 'function') return null
  return <button type="button" className={`btn-secondary btn-sm ${className}`} data-testid="open-inbox" onClick={() => navigate({ kind: 'inbox' })}>Open Inbox</button>
}
