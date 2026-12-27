// 에이전트 자기 설정의 앱 - `GET /api/apps/native/{agent}` 의 보기와 그 쓰기(넣기 · 빼기 · 연결 확인)를 한 자리에서 쥔다. Apps 보기(AgentApps)가 부르고 목록(AgentAppList)에 넘긴다.
//   · 보이게 될 때마다(사람이 에이전트 자기 앱에서 바꿨을 수 있다), Connect Apps 창이 닫힐 때마다 다시 읽는다. 폴링은 없다.
//   · 404 는 "이 판에 라우트가 없다"(또는 서버가 모르는 에이전트)로 읽는다(`missing`) - 화면은 다리만의 오늘 목록으로 물러난다.
//   · 쓰기는 한 번에 하나다(`busy`) - 서버도 에이전트마다 쓰기 하나만 받고(두 번째는 409), 늦게 끝난 연결 확인이 그 사이 넣은 앱을 낡은 보기로 덮지 않는다.
//     쓰기 응답의 `view` 를 그대로 쓰고, 실패하면 반쯤 바뀌었을 수 있어 다시 읽는다. `terminal` 은 공식 대화형 명령이 도는 세션이다 - 여는 것은 화면이다.
//   · 로그인 표시(`markSignedIn`) - 로그인 터미널이 0 으로 끝난 앱은 다음 연결 확인 전까지 `Signed in` 이다(`nativeView.signedInMark`). 넣기 · 빼기는 그 앱의 표시를 지운다.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { connectAppsWindow } from '../../lib/openConnectApps.js'
import { nativeView, signedInMark } from './nativeView.js'

const EMPTY = { view: null, loaded: false, missing: false, error: null }
const sharedViews = new Map()
const viewListeners = new Set()

/** Connect Apps 와 에이전트 상세가 같은 네이티브 보기(`GET /api/apps/native/{agent}`)를 곧바로 나누어 쓴다. */
export const nativeViews = {
  get: (agentId) => sharedViews.get(agentId) || null,
  publish(agentId, view) {
    sharedViews.set(agentId, view)
    for (const listener of viewListeners) listener(agentId, view)
  },
  subscribe(listener) {
    viewListeners.add(listener)
    return () => { viewListeners.delete(listener) }
  },
}

export function useNativeApps(agentId, active = true) {
  const [state, setState] = useState(() => ({ id: agentId, ...EMPTY }))
  const [busy, setBusy] = useState('')                 // 도는 쓰기의 앱 id, 연결 확인은 '*'
  const [marks, setMarks] = useState(() => new Map())  // 앱 id -> 표시할 때의 마지막 확인 시각
  const current = useRef(agentId)
  current.current = agentId
  const mine = state.id === agentId
  const view = mine ? state.view : null
  const viewRef = useRef(view)                         // 터미널이 끝날 때 부르는 표시는 그때의 보기를 읽는다(창을 연 그림의 보기가 아니다)
  viewRef.current = view

  const show = useCallback((id, doc) => {
    const next = nativeView(doc)
    setState({ id, view: next, loaded: true, missing: false, error: null })
    nativeViews.publish(id, next)
  }, [])

  const refresh = useCallback(async () => {
    const id = agentId
    try {
      const doc = await api.apps.native.view(id)
      if (current.current === id) show(id, doc)
    } catch (error) {
      if (current.current !== id) return
      const missing = error?.status === 404
      setState((cur) => ({ id, view: missing || cur.id !== id ? null : cur.view, loaded: true, missing, error: missing ? null : error }))
    }
  }, [agentId, show])

  const connecting = useSyncExternalStore(connectAppsWindow.subscribe, () => !!connectAppsWindow.current())
  useEffect(() => { if (active && !connecting) refresh() }, [active, connecting, refresh])

  useEffect(() => nativeViews.subscribe((id, next) => {
    if (id !== agentId) return
    setState((cur) => (cur.id === id && cur.view === next ? cur : { id, view: next, loaded: true, missing: false, error: null }))
  }), [agentId])

  const unmark = (app) => setMarks((cur) => {
    if (!cur.has(app)) return cur
    const next = new Map(cur)
    next.delete(app)
    return next
  })

  // 쓰기 하나 - 응답의 보기를 쓰고 `{ view, terminal }` 을 돌려준다(보기는 읽은 꼴). 실패는 던진다
  const write = useCallback(async (key, call) => {
    const id = agentId
    setBusy(key)
    try {
      const doc = await call()
      const next = doc && doc.view ? nativeView(doc.view) : null
      if (next && current.current === id) setState({ id, view: next, loaded: true, missing: false, error: null })
      if (next) nativeViews.publish(id, next)
      return { view: next, terminal: doc && doc.terminal && typeof doc.terminal.id === 'string' ? doc.terminal : null }
    } catch (error) {
      if (current.current === id) refresh()
      throw error
    } finally {
      setBusy('')
    }
  }, [agentId, refresh])

  const add = useCallback((app, options) => { unmark(app); return write(app, () => api.apps.native.add(agentId, app, options)) }, [agentId, write])
  const remove = useCallback((app) => { unmark(app); return write(app, () => api.apps.native.remove(agentId, app)) }, [agentId, write])
  const check = useCallback(async () => {
    await write('*', () => api.apps.native.check(agentId))
    setMarks(new Map())
  }, [agentId, write])
  /** 로그인 터미널을 연다 - 세션 정보를 돌려주는 약속(그 응답의 `terminal` 이나 `note` 를 고르는 것은 부르는 쪽이다). 설정을 쓰지 않아 쓰기 잠금을 쥐지 않는다. */
  const signIn = useCallback((app, size) => api.apps.native.signIn(agentId, app, size), [agentId])
  const markSignedIn = useCallback((app) => setMarks((cur) => new Map(cur).set(app, viewRef.current ? viewRef.current.live.checkedAt : null)), [])
  // Connect Apps 에서 뺀 앱에는 표시가 남아 있다
  const signedIn = (app) => view?.apps.get(app)?.state === 'added' && signedInMark(marks, app, view)

  return {
    view, loaded: mine && state.loaded, missing: mine && state.missing, error: mine ? state.error : null,
    busy, refresh, add, remove, check, signIn, markSignedIn, signedIn,
  }
}
