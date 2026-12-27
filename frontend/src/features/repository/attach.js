// 도서관의 항목을 에이전트에 붙이고 떼기(D177 · D769) - 스킬 · 평가 · 번들이 같은 길을 쓴다. 쓰기 직전의 판을 읽고 서버의 부분 패치로 저장하므로 그 사이의 다른 변경을 덮지 않는다.
import { api } from '../../api.js'
import { displayName } from '../../lib/format.js'
import { refreshBundles, refreshEvals, refreshRegistry, refreshSkills } from '../../lib/liveData.js'

const LIBRARY = { skills: refreshSkills, evals: refreshEvals, repository_bundles: refreshBundles }

/** 붙일 수 있는 에이전트인가 - 내가 만든 정의만 고친다(출하 정의는 그대로다) */
export const canHold = (agent) => agent.source === 'user'

/** `field` - 로스터의 목록 이름(skills · evals · repository_bundles) · `value` - 그 목록에 드는 값 */
export async function setOnAgent(agentId, field, value, attached) {
  const fresh = await api.rosterAgent(agentId)
  await api.patchAgentAttachment(agentId, { field, value, base_version: fresh.base_version, ...(attached ? {} : { remove: true }) })
}

/** 붙인 곳이 바뀐 뒤 - 로스터와 그 도서관을 다시 읽는다 */
export const reloadHolders = (field) => Promise.allSettled([refreshRegistry(true), LIBRARY[field](true)])

/** 팀이 쓰는 것은 여기서 떼지 않는다(팀 문서를 고치는 일이다) - 어디서 먼저 떼는지 말하는 한 줄. `teams` 는 쓰는 곳의 목록, `rows` 는 저장한 팀의 목록이다 */
export const heldByTeams = (teams, rows) => {
  const names = teams.map(({ id, name }) => displayName(name || rows?.find((team) => team.meta?.id === id)?.meta?.name) || id)
  return { line: `Remove it from ${[...new Set(names)].join(', ')} first`, detail: '' }
}

/** 지우기 전의 물음에 싣는 한 줄 - 몇 에이전트가 잃는가 */
export const lossHint = (count, noun) => (count ? `${count === 1 ? 'One agent loses' : `${count} agents lose`} this ${noun}.` : 'This cannot be undone.')
