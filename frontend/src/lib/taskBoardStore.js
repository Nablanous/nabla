// Tasks(D900)의 거름과 새로 고침만 한 창에서 나눈다. 읽은 목록은 사람마다 새로 서는 화면에 둔다.
import { useEffect, useState, useSyncExternalStore } from 'react'
import { pollWhileVisible } from './visiblePoll.js'

let state = { project: '', revision: 0 }
const listeners = new Set()
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
const snapshot = () => state
const publish = (next) => { state = next; for (const fn of listeners) fn() }

export const useTaskQuery = () => useSyncExternalStore(subscribe, snapshot, snapshot)
export const refreshTaskBoard = () => publish({ ...state, revision: state.revision + 1 })
export const setTaskProject = (project) => publish({ ...state, project })
export const resetTaskBoard = () => publish({ project: '', revision: state.revision + 1 })

// 탭을 떠난 뒤 온 답은 버린다. 오류가 나도 같은 사람에게는 직전의 답을 남긴다.
const EMPTY = { items: [], loaded: false }
export function useBoardSource(active, read, ms, revision, key = '') {
  const [last, setLast] = useState(EMPTY)
  useEffect(() => {
    if (!active) return
    let live = true
    const stop = pollWhileVisible(async () => {
      if (document.hidden) return
      try {
        const doc = await read()
        if (live) setLast({ ...doc, key, loaded: true })
      } catch (error) {
        const denied = [401, 403, 404].includes(error?.status) || error?.body?.access_lost
        if (live) setLast(prev => ({ ...(!denied && prev.key === key ? prev : EMPTY), key, loaded: true, error }))
      }
    }, ms)
    return () => { live = false; stop() }
  }, [active, read, ms, revision, key])
  return last.key === key ? last : EMPTY
}
