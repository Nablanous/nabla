// Agent Hub 팀 상세의 Agents 보기(D528) - 팀 그래프의 노드를 그 노드를 도는 실행체마다 한 묶음으로 모은다. 묶음은 그래프에 처음 나온 순서다.
// 역할 이름은 캔버스 타일(components/canvas/BlockTile)과 같은 규칙(역할 제목, 없으면 id 를 사람 말로)이고, 실행체는 에이전트(로스터 문서의 이름) · 연결한 모델 ·
// 사람 승인 · 함수 · 중첩 팀 · 아직 고르지 않은 자리 가운데 하나다. 플랫폼 에이전트(Del)를 읽지 않으므로 Del 이 없는 설치에서도 같은 답이다.
import { shownModel } from './chatModel.js'
import { humanizeId } from './format.js'
import { isMethodKind, isUnassigned } from './graph.js'
import { agentDisplayName, rosterById } from './nodeFamily.js'

// 에이전트도 모델도 아닌 노드의 묶음 이름 - 종류마다 한 묶음
const KIND_RUNNER = {
  org: 'Nested team',
  human: 'Human approval',
  function: 'Function',
  method: 'Removed pattern block',
  unassigned: 'No agent yet',
}

const modelName = (model = {}, models = null) => (model.submodel ? shownModel(models, model, model.submodel) : model.id || 'Auto-assigned model')

function runnerOf(node, agents, models) {
  if (node.kind === 'org') return { key: 'org', kind: 'org' }
  if (isMethodKind(node.kind)) return { key: 'method', kind: 'method' }
  if (node.kind === 'human') return { key: 'human', kind: 'human' }
  if (node.kind === 'function') return { key: 'function', kind: 'function' }
  if (node.agent_ref) {
    const agent = agents[node.agent_ref] || null
    return { key: `agent:${node.agent_ref}`, kind: 'agent', runner: agentDisplayName(agent, node.agent_ref), agentRef: node.agent_ref, agent }
  }
  if (isUnassigned(node)) return { key: 'unassigned', kind: 'unassigned' }
  return { key: `model:${modelName(node.model)}`, kind: 'model', runner: modelName(node.model, models), modelId: node.model?.id || null, submodel: node.model?.submodel || null }
}

const roleOf = (node) => node.role?.title
  || humanizeId(node.kind === 'org' ? node.org_ref || node.id : isMethodKind(node.kind) ? node.method_id || node.id : node.id)

/**
 * 그래프 → Agents 보기의 묶음 `[{ key, kind, runner, members: [{ id, role }], agentRef?, agent?, modelId?, submodel? }]`.
 *   kind - `agent` · `model` · `human` · `function` · `org` · `method` · `unassigned`. 같은 에이전트(또는 같은 모델)가 여러 역할을 맡으면 한 묶음에 든다.
 *   roster - 로스터 문서들(이름 · 얼굴). 로스터에 없는 에이전트는 캔버스처럼 agent_ref 가 이름이다.
 */
export function teamMembers(structure, roster = [], models = null) {
  const nodes = Array.isArray(structure?.graph?.nodes) ? structure.graph.nodes : []
  const agents = rosterById(roster)
  const groups = new Map()
  for (const node of nodes) {
    if (!node || typeof node !== 'object' || !node.id) continue
    const who = runnerOf(node, agents, models)
    if (!groups.has(who.key)) groups.set(who.key, { runner: KIND_RUNNER[who.kind], ...who, members: [] })
    groups.get(who.key).members.push({ id: node.id, role: roleOf(node) })
  }
  return [...groups.values()]
}
