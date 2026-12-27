// 로스터 에이전트 한 편을 고쳐 저장한다. 저장 직전에 다시 읽으므로 그 사이 다른 곳에서 바뀐 칸을 되돌리지 않는다.
import { api } from '../../api.js'

/** `change(doc)` 가 `engine` · `harness` 칸을 고친 문서를 저장하고 저장된 문서를 돌려준다 */
export async function saveAgent(id, change) {
  const fresh = await api.rosterAgent(id)
  const doc = { ...fresh, engine: { ...(fresh.engine || {}) }, harness: { ...(fresh.harness || {}) } }
  change(doc)
  return (await api.saveRosterAgent(doc)) || doc
}
