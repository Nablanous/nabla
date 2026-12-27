// 쓰던 글(D766) - 방의 입력칸과 세션의 답장 칸은 방을 옮기거나 칸을 닫으면 내려간다. 돌아왔을 때 그 글이 그대로 있도록 이 창의 기억에 남긴다(저장하지 않는다 - 앱을 닫으면 없다).
// 글은 칸이 아니라 열쇠에 산다 - 보내는 사이 방을 떠났다 돌아온 칸도, 보내기가 끝나면 함께 비워진다(보낸 글을 안 보낸 글로 알고 다시 보내지 않게).
import { useCallback, useSyncExternalStore } from 'react'

const kept = new Map()
const listeners = new Set()
const subscribe = (listener) => { listeners.add(listener); return () => { listeners.delete(listener) } }
const tell = () => { for (const listener of listeners) listener() }

/** 다른 사람이 들어왔다 - 앞사람이 쓰던 글을 버린다 */
export const forgetDrafts = () => { kept.clear(); tell() }

/** `useState` 와 같은 `[글, 고치기]` 이고 글을 `key` 로 기억한다. 빈 글은 기억하지 않는다 */
export function useDraft(key) {
  const text = useSyncExternalStore(subscribe, () => kept.get(key) || '')
  const write = useCallback((next) => { if (next) kept.set(key, next); else kept.delete(key); tell() }, [key])
  return [text, write]
}
