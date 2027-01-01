// D927: 독립 화면과 Chat 안의 Inbox · Tasks 가 같은 React 인스턴스를 나눠 쓰는 포털.
// Chat 이 뜨기 전에 독립 화면으로 먼저 열어도, 나중에 Chat 안의 보기로 넘길 때
// 같은 DOM 노드를 옮겨 입력 중인 글 · 커서 위치 · 스크롤 · 선택 상태를 유지한다.
import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { moveViewHost, pickActiveSlot, resolvePortalActive } from './sharedViewPortal.logic.js'

export { moveViewHost, pickActiveSlot, resolvePortalActive }

const SharedChatViewsContext = createContext(null)

function createViewRecord(view) {
  let host = null
  let seq = 0
  const slots = new Map()
  const listeners = new Set()
  let snapshot = Object.freeze({ everMounted: false, host: null, embedded: false, active: false })

  const ensureHost = () => {
    if (!host && typeof document !== 'undefined') {
      host = document.createElement('div')
      host.className = 'flex flex-1 min-h-0 flex-col h-full'
      host.dataset.sharedViewHost = view
    }
    return host
  }

  const recompute = () => {
    const winner = pickActiveSlot([...slots.values()])
    const el = winner ? ensureHost() : host
    if (winner && winner.container && el) {
      moveViewHost(el, winner.container)
    }
    const next = {
      everMounted: snapshot.everMounted || slots.size > 0,
      host: el,
      embedded: winner ? winner.embedded : snapshot.embedded,
      active: winner ? winner.active : false,
    }
    if (
      next.everMounted === snapshot.everMounted &&
      next.host === snapshot.host &&
      next.embedded === snapshot.embedded &&
      next.active === snapshot.active
    ) {
      return
    }
    snapshot = Object.freeze(next)
    for (const fn of [...listeners]) fn()
  }

  return {
    getSnapshot: () => snapshot,
    subscribe: (fn) => {
      listeners.add(fn)
      return () => listeners.delete(fn)
    },
    upsertSlot: (id, { container, embedded, active }) => {
      const prev = slots.get(id)
      const nextSeq = active && (!prev || !prev.active) ? ++seq : (prev ? prev.seq : ++seq)
      slots.set(id, { id, container, embedded: embedded === true, active: active === true, seq: nextSeq })
      recompute()
    },
    removeSlot: (id) => {
      if (!slots.delete(id)) return
      recompute()
    },
  }
}

export function SharedChatViewsProvider({ children }) {
  const [registry] = useState(() => ({
    inbox: createViewRecord('inbox'),
    tasks: createViewRecord('tasks'),
  }))
  return (
    <SharedChatViewsContext.Provider value={registry}>
      {children}
    </SharedChatViewsContext.Provider>
  )
}

/** 보기(Inbox · Tasks)가 놓일 자리 - 독립 pane 과 Chat 안의 페이지 둘 다 이 자리를 쓴다 */
export function SharedViewSlot({ view, embedded = false, active = false, fallback = null }) {
  const registry = useContext(SharedChatViewsContext)
  const record = registry?.[view] || null
  const containerRef = useRef(null)
  const idRef = useRef(null)
  if (!idRef.current) idRef.current = Symbol(view)

  useLayoutEffect(() => {
    if (!record || !containerRef.current) return undefined
    record.upsertSlot(idRef.current, { container: containerRef.current, embedded, active })
    return undefined
  }, [record, embedded, active])

  useLayoutEffect(() => {
    if (!record) return undefined
    const id = idRef.current
    return () => record.removeSlot(id)
  }, [record])

  if (!record) return fallback
  return <div ref={containerRef} className="flex flex-1 min-h-0 flex-col h-full" data-shared-view-slot={view} />
}

/** 보기 하나당 React 인스턴스를 딱 한 번 올려 현재 이긴 슬롯의 DOM 호스트로 그린다 */
export function SharedViewPortal({ view, handingOver = false, onHandoverDone = null, children }) {
  const registry = useContext(SharedChatViewsContext)
  const record = registry?.[view] || null
  const [state, setState] = useState(() => record?.getSnapshot() || null)

  useLayoutEffect(() => {
    if (!record) return undefined
    setState(record.getSnapshot())
    return record.subscribe(() => setState(record.getSnapshot()))
  }, [record])

  useEffect(() => {
    if (handingOver && state?.embedded && state?.active) onHandoverDone?.()
  }, [handingOver, state?.embedded, state?.active, onHandoverDone])

  if (!state || !state.everMounted || !state.host) return null
  const active = resolvePortalActive(state, handingOver)
  return createPortal(children({ embedded: state.embedded, active }), state.host)
}
