// 특화 에이전트의 얼굴을 든 저장소(D737 · D769) - 서버의 목록(`/api/registry/agent-pictures`)이 정본이고, 목록에 없는 에이전트(기본 에이전트 · Del)는 로고로 그린다.
// 얼굴 옆의 하네스 로고는 에이전트 문서에서 풀리므로 같은 때 읽은 로스터도 든다 - id 만 아는 자리(대화 기록 · 받은 일)에서도 로고가 선다.
import { useSyncExternalStore } from 'react'

let pictures = new Map()
let agents = new Map()
const listeners = new Set()
const show = (next) => {
  pictures = next
  for (const fn of listeners) fn()
}

export function publishAgentPictures(byId, roster) {
  agents = new Map((roster || []).map((agent) => [agent?.id, agent]))
  show(new Map(Object.entries(byId || {})))
}

export const showAgentPicture = (id, picture) => show(new Map([...pictures, [id, picture]]))

export const agentPicture = (id) => pictures.get(id) || null

/** 얼굴을 든 에이전트의 로스터 문서 - 하네스 로고가 읽는다 */
export const picturedAgent = (id) => agents.get(id) || null

/** 다른 특화 에이전트의 얼굴들 - 새 얼굴이 같은 역할 · 같은 색을 피한다(`lib/agentFaces.js` 의 `newFace`) */
export const otherFaces = (ids = []) => [...pictures].filter(([id, face]) => face && !ids.includes(id)).map(([, face]) => face)

const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }

export function useAgentPicture(id) {
  const snapshot = () => agentPicture(id)
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}
