// 그 CLI 가 제 설정에서 읽는 것(`GET /api/registry/roster/{id}/inventory`) - 장착판의 Apps 묶음은 제 MCP 서버를, Built in 묶음은 하네스의 갈래를 본다. 아직 모르거나 읽지 못하면 null 이다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'

export function useAgentInventory(agentId, active = true) {
  const [read, setRead] = useState(null)
  useEffect(() => {
    if (!active) return undefined
    let stale = false
    api.agentInventory(agentId).then((data) => { if (!stale) setRead({ agentId, data }) }, () => {})
    return () => { stale = true }
  }, [agentId, active])
  return read?.agentId === agentId ? read.data : null
}
