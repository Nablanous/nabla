// Studio › Apps(D769) - 에이전트가 쓰는 바깥 앱을 한곳에서 본다. 카탈로그의 앱(Settings › Connect Apps 와 같은 목록)과 사람이 직접 더한 MCP 서버(Custom MCP)가 같은 화면에 선다.
import { useEffect } from 'react'
import { Shown } from '../../lib/paneShown.js'
import ConnectApps from '../connect-apps/ConnectApps.jsx'
import { useCustomServers } from './useCustomServers.jsx'

/** `request` - 밖에서 열어 달라는 것 `{ id, nonce }`(앱) 또는 `{ kind: 'servers', id?, nonce }`(Custom MCP - id 가 없으면 그 목록) */
export default function AppsView({ active, roster, request, confirmLeave, onOpenAgent, onOpenAgents }) {
  const custom = useCustomServers({ active, roster, confirmLeave, onOpenAgent, onOpenAgents })
  const servers = request?.kind === 'servers'
  // 앱이나 목록을 열어 달라는 것이면 앞에 선 서버의 상세가 물러난다
  useEffect(() => { if (request) custom.open(servers ? request.id : null) }, [request])  // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      {/* 서버의 상세가 덮는 동안에도 목록은 그 자리(탭 · 찾는 말 · 스크롤)에 남는다 */}
      <div className="studio-apps" hidden={custom.page !== null} data-testid="studio-apps"><Shown when={custom.page === null}>
        <ConnectApps key={request?.nonce || 0} appId={servers ? null : request?.id || null} tab={servers ? 'custom' : 'all'} custom={custom.list} />
      </Shown></div>
      {custom.page}
      {custom.notices}
    </>
  )
}
