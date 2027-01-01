// 프로젝트를 맡은 개인 에이전트(D813)의 읽기 - 방과 개인 에이전트의 상세가 함께 쓴다. 보이는 동안 30초마다 읽는다(마지막 점검의 때와 늦은 보고는 아무도 알리지 않는다).
// 이 길이 없는 판(404)에서는 답이 없을 뿐이다 - 그 자리가 서지 않는다.
import { useEffect, useRef } from 'react'
import { api } from '../../api.js'
import { usePolled } from './model.js'

const EVERY_MS = 30_000
const never = () => false

/** `{known, manager, refresh}` - `known` 이 거짓이면 아직 모른다. `reported` 는 방이 아는 마지막 보고의 id 다(방을 읽기 전에는 null) - 새 보고가 오면 곧바로 다시 읽는다 */
export function useProjectManager(projectId, active, reported = null) {
  const [state, refresh] = usePolled(projectId, () => api.projectManager(projectId), active, EVERY_MS, never)
  const before = useRef(null)
  useEffect(() => {
    if (before.current !== null && before.current !== reported) refresh()
    before.current = reported
  }, [reported])  // eslint-disable-line react-hooks/exhaustive-deps
  return { known: !!state.doc, settled: !active || !!state.doc || !!state.error, manager: state.doc?.manager || null, refresh }
}

/** 맡긴 프로젝트 전부 `{managers, refresh}` - 아직 모르면 `managers` 가 null 이다 */
export function useProjectManagers(active) {
  const [state, refresh] = usePolled('managers', api.projectManagers, active, EVERY_MS, never)
  return { managers: state.doc?.managers || null, refresh }
}
