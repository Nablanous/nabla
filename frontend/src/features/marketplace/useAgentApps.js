// 에이전트 한 명의 앱과 상태 - 이어졌는가는 appConnections 의 `agents[agentId]` 가 정한다.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { groupByCategory, needsSignIn } from './catalogView.js'

const SHOWN = ['connecting', 'connected', 'needs_sign_in', 'failed']
const never = () => () => {}
const nothing = () => null

/**
 * `{ rows, error, retry, connect }` - `rows` 는 `{ id, name, state, reason }` 의 목록이고 아직 모르면 null 이다.
 * `agent` - 이 에이전트의 Apps 기록(`agentRow`). 카탈로그에 없는 앱(Custom MCP)은 여기서 온다 · `native` - 이 화면이 쥔 자기 설정(useNativeApps)
 */
export function useAgentApps(agentId, { active, agent, native, catalogFailed = false }) {
  const { view, loaded, signedIn, markSignedIn, refresh } = native
  const [source, setSource] = useState(null)
  const [error, setError] = useState(null)
  const load = useCallback(() => {
    setError(null)
    import('../connect-apps/appConnections.js').then(setSource, setError)
  }, [])
  useEffect(() => { if (active && !source) load() }, [active, source, load])

  const catalog = useSyncExternalStore(active && source ? source.appConnections.catalog.subscribe : never,
    source ? source.appConnections.catalog.current : nothing)
  // appConnections 는 자기 설정을 따로 쥔다 - 여기서 읽은 것을 넘겨야 앱을 넣거나 뺀 그 그림에서 답이 맞는다
  useLayoutEffect(() => { if (source && view?.supported) source.storeView(agentId, view) }, [source, agentId, view])

  const known = groupByCategory(catalog || []).flatMap((s) => s.apps).map(({ id, name, agents }) => ({ id, name, ...agents[agentId] }))
  // Connect Apps 에서 이은 앱은 여기서 읽은 자기 설정에 아직 없다. 로그인까지 마친 것도 그쪽만 안다
  const attempts = useRef(new Map())
  useEffect(() => {
    for (const { id, state } of known) {
      const before = attempts.current.get(id)
      if (state === before || !(before || state === 'connecting')) continue
      if (state === 'connecting' || state === 'needs_sign_in') attempts.current.set(id, state)
      else attempts.current.delete(id)
      if (state === 'connected') markSignedIn(id)
      if (before) refresh()
    }
  })
  const others = (agent?.connections || []).filter((c) => (c.enabled || needsSignIn(c)) && !known.some((app) => app.id === c.app && SHOWN.includes(app.state)))
  const rows = loaded && (catalog || (catalogFailed && agent)) ? [
    ...known.filter((app) => SHOWN.includes(app.state) && app.code !== 'agent_unsupported'),
    ...others.map((c) => ({ id: c.app, name: known.find((app) => app.id === c.app)?.name || c.name || c.app, state: c.state === 'connected' ? 'connected' : 'needs_sign_in' })),
  ].map((app) => (signedIn(app.id) ? { ...app, state: 'connected' } : app)) : null
  return { rows, error, retry: load, connect: (appId) => source.appConnections.connect([{ appId, agentId }]) }
}
