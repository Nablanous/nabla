// 쓰던 글(D766) - 방의 입력칸과 세션의 답장 칸은 방을 옮기거나 칸을 닫으면 내려간다. 돌아왔을 때 그 글이 그대로 있도록 이 창의 기억에 남긴다(저장하지 않는다 - 앱을 닫으면 없다).
// 글은 칸이 아니라 열쇠에 산다 - 보내는 사이 방을 떠났다 돌아온 칸도, 보내기가 끝나면 함께 비워진다(보낸 글을 안 보낸 글로 알고 다시 보내지 않게).
import { sessionAddress } from '../../lib/projectSessions.js'
import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'

const kept = new Map()
const listeners = new Set()
const subscribe = (listener) => { listeners.add(listener); return () => { listeners.delete(listener) } }
const tell = () => { for (const listener of listeners) listener() }

/** 다른 사람이 들어왔다 - 앞사람이 쓰던 글을 버린다 */
export const forgetDrafts = () => { kept.clear(); tell() }

/** 계정이 바뀌거나 컴퓨터가 승인을 거두면 그곳의 글과 재시도 열쇠를 함께 지운다. */
export function forgetComputerDrafts(deviceId) {
  for (const key of kept.keys()) {
    if (deviceId ? key.endsWith(`.own:${deviceId}`) : key.includes('.own:')) kept.delete(key)
  }
  tell()
}

/** `useState` 와 같은 `[값, 고치기]` 이고 빈 글과 끝난 전송은 기억하지 않는다. */
export function useDraft(key) {
  const value = useSyncExternalStore(subscribe, () => kept.get(key) || '')
  const write = useCallback((change) => {
    const next = typeof change === 'function' ? change(kept.get(key)) : change
    if (next) kept.set(key, next)
    else kept.delete(key)
    tell()
  }, [key])
  return [value, write]
}

// 방이 열린 동안 여기서 방금 맡긴 말만 첫 답이 올 때까지 보인다. 다른 방이나 사람에게 넘기지 않는다.
export function useFirstPrompts(rows) {
  const [prompts, setPrompts] = useState(() => new Map())
  useEffect(() => {
    if (!prompts.size) return
    const answered = rows.filter((row) => row.reply).map(sessionAddress)
    if (answered.some((key) => prompts.has(key))) setPrompts((before) => {
      const next = new Map(before)
      for (const key of answered) next.delete(key)
      return next
    })
  }, [rows, prompts])
  const remember = (text, address) => setPrompts((before) => new Map(before).set(address, text))
  return [prompts, remember]
}
