// 특화 에이전트에 도구 · MCP 서버를 붙이고 떼는 일(D769) - 끝나면 도서관을 다시 읽는다. 실패는 묶음 아래의 한 줄이다.
import { useState } from 'react'
import { api } from '../../api.js'
import { refreshMcpServers, refreshStudioTools } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'

export function useEquip(agentId, onChanged) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const change = async (item, attached) => {
    setBusy(true); setError('')
    try {
      await api.equipAgent(item.kind, item.id, agentId, attached)
      await Promise.allSettled([refreshStudioTools(true), refreshMcpServers(true)])
      onChanged?.()
    } catch (err) { setError(studioError(err, { doing: attached ? 'add this' : 'remove this' })) }
    finally { setBusy(false) }
  }
  return { busy, error, change }
}
