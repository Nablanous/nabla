// 단계의 에이전트에게 말 걸기(D790) - 보낸 말은 먼저 그리고, 서버가 남긴 사건이 오면 그것이 대신한다(lib/nodeTalk.js). 다른 에이전트를 보고 와도 보낸 말과 답이 남게 실행 하나의 것을 함께 든다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { askNode, unlogged } from '../../lib/nodeTalk.js'

/** 단계의 id → `{said, busy, send}`. `said` 는 아직 사건으로 오지 않은 말이다. */
export function useNodeTalk({ runId, events }) {
  const [items, setItems] = useState([])
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => setItems([]), [runId])
  const send = async (node, message) => {
    const id = `${Date.now()}-${items.length}`
    setItems((all) => [...all, { id, node, message, pending: true }])
    const settle = (patch) => { if (alive.current) setItems((all) => all.map((item) => (item.id === id ? { ...item, ...patch, pending: false } : item))) }
    try { settle(await askNode(api, runId, node, message)) } catch (error) { settle({ error: error.message }) }
  }
  return (node) => {
    const own = items.filter((item) => item.node === node)
    const logged = own.length ? events.filter((ev) => ev.event === 'node_chat' && ev.node === node) : []
    return { said: unlogged(logged, own), busy: own.some((item) => item.pending), send: (message) => send(node, message) }
  }
}
