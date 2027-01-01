// 클라우드 개인 에이전트 셋의 연결 · 열쇠 상태를 읽는 훅 - Personal Agents 구역과 MCP 봇 창(PersonalConnect) · 하네스 에이전트 상세가 같이 쓴다.
// 읽는 것은 연결 목록(`GET /api/connections`)과, 있고 철회되지 않은 연결의 열쇠 상태(`GET /api/connections/{id}/key` - 발급 · 회전 시각뿐, 원문 · 해시 없음)다. 새 라우트는 없다.
// 상태는 `{ loaded, connections, keys, remote }` - connections 는 id → 문서(못 읽었으면 null), keys 는 id → `{issued_at, rotated_at}` · 열쇠가 없으면 null · 못 읽었으면 그 id 가 빠진다.
// remote 는 같은 응답의 `remote_mcp`(원격 주소가 이 PC 에 설정됐는가 · OAuth 로 붙을 수 있는 연결 - dot 의 등이 읽는다, D634)이고 못 읽었으면 null 이다.
// limits 는 같은 응답의 `limits` - 사람이 예전에 범위를 좁혀 둔 연결만 `{id → 몇 개 중 몇 개}` 로 온다(D813).
// contacts 는 같은 응답의 `contacts` - 연결마다 마지막으로 Nabla 를 부른 시각(`id → ISO`)이다.
// checks 는 같은 응답의 `checks` - 연결마다 마지막 정기 확인 시각과 간격(`id → { last_check_at, checks_every_seconds }`, 옛 서버면 null)이다.
// 탭이 보일 때와 창이 포커스를 되찾을 때 다시 읽고(CLI 로 만든 것이 곧바로 보인다), `refresh()` 로 사람이 무언가 바꾼 뒤(열쇠 발급 · 회전)에도 읽는다.
// 겹쳐 부르면 마지막 읽기만 남긴다(앞선 응답이 늦게 와서 새 상태를 덮지 않게). 언마운트 뒤의 응답은 버린다.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { publishBotPictures } from '../../lib/botPictures.js'
import { CLOUD_SERVICES } from './personalServices.js'

const IDS = CLOUD_SERVICES.map((s) => s.connection)
const EMPTY = Object.freeze({ loaded: false, connections: null, keys: null, contacts: {}, checks: null, remote: null, limits: {}, pcHomeCallers: [], pcHomeLocal: null })

export function usePersonalConnections(active = true) {
  const [state, setState] = useState(EMPTY)
  const alive = useRef(true)
  const latest = useRef(0)

  const load = useCallback(async () => {
    const mine = ++latest.current
    let next
    try {
      const [out, pcRes] = await Promise.all([
        api.connections(),
        api.connect?.pcHomeCallers ? api.connect.pcHomeCallers().catch(() => null) : Promise.resolve(null),
      ])
      if (pcRes && mine === latest.current) publishBotPictures(pcRes.callers)
      const list = Array.isArray(out?.connections) ? out.connections : []
      const connections = {}
      for (const doc of list) if (doc && typeof doc.id === 'string') connections[doc.id] = doc
      const keys = {}
      await Promise.all(IDS.filter((id) => connections[id] && !connections[id].revoked_at).map(async (id) => {
        try { keys[id] = (await api.connectionKey(id))?.key ?? null } catch { /* 못 읽은 열쇠는 빠진다 - 화면이 모름으로 말한다 */ }
      }))
      next = {
        loaded: true,
        connections,
        keys,
        contacts: out?.contacts && typeof out.contacts === 'object' ? out.contacts : {},
        checks: out?.checks && typeof out.checks === 'object' ? out.checks : null,
        remote: out?.remote_mcp && typeof out.remote_mcp === 'object' ? out.remote_mcp : null,
        limits: out?.limits && typeof out.limits === 'object' ? out.limits : {},
        pcHomeCallers: Array.isArray(pcRes?.callers) ? pcRes.callers : [],
        pcHomeLocal: pcRes?.local_connection && typeof pcRes.local_connection === 'object' ? pcRes.local_connection : null,
      }
    } catch {
      next = { ...EMPTY, loaded: true }
    }
    if (alive.current && mine === latest.current) setState(next)
    return next
  }, [])

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  useEffect(() => { if (active) load() }, [active, load])
  useEffect(() => {
    if (!active) return undefined
    const onFocus = () => { load() }
    window.addEventListener('focus', onFocus)
    window.addEventListener('nabla-assistant-access-changed', onFocus)
    return () => {
      window.removeEventListener('focus', onFocus)
      window.removeEventListener('nabla-assistant-access-changed', onFocus)
    }
  }, [active, load])

  return { ...state, refresh: load }
}
