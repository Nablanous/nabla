// 에이전트 보조 만들기 가능 여부 훅(D927 - 대화상자 본문을 누를 때만 읽도록 분리).
import { useSyncExternalStore } from 'react'
import { isAssistedCreateAvailable, subscribeAssistedCreate } from '../features/chat/assistedCreateHandoff.js'

export function useAssistedCreateAvailable() {
  return useSyncExternalStore(subscribeAssistedCreate, isAssistedCreateAvailable, isAssistedCreateAvailable)
}
