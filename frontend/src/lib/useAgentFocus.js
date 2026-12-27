// lib/agentFocus.js 의 저장소를 읽는 훅 - 신호가 올라오거나 거두어질 때만 다시 그린다. 읽기만 하고 거두지 않는다.
import { useSyncExternalStore } from 'react'
import { getAgentFocus, subscribeAgentFocus } from './agentFocus.js'

export function useAgentFocus() {
  return useSyncExternalStore(subscribeAgentFocus, getAgentFocus, getAgentFocus)
}
