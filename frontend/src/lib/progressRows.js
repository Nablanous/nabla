// Build 진행판의 줄 — 실행 스냅샷의 노드와 관측된 스폰 인스턴스를 한 줄씩 편다. React · DOM 을 쓰지 않아 node 시험이 그대로 불러 잰다
// (화면은 components/BuildProgress.jsx 가 그린다).
//
// 줄을 짓는 일은 이벤트 배치가 올 때마다 다시 돈다. 옛 판은 노드마다 이벤트 전체를 훑어(상태 접기 · 마지막 node_end 찾기) 노드 수 × 이벤트 수만큼
// 일했고, 스폰이 많은 긴 run 에서 진행판이 배치마다 멎었다. 지금은 배치를 한 번 색인하고(lib/liveState.js indexRunEvents) 노드는 자기 몫만 본다.
import { shownModel } from './chatModel.js'
import { foldNodeLive, indexRunEvents, runStructure } from './liveState.js'
import { stepTitle } from './teamRunCard.js'
import { swarmWorkers } from './graph.js'

const NONE = Object.freeze([])

// 뒤에서부터 처음 맞는 것 - 목록을 걸러 새 배열을 만들지 않는다
function lastOf(list, hit) {
  for (let i = list.length - 1; i >= 0; i -= 1) if (hit(list[i])) return list[i]
  return undefined
}

// 그 스웜의 마지막 셈 `{ phase, counts, … }` — 도는 동안은 `swarm` 사건, 끝나면 run.json 의 `swarms`
const swarmOf = (id, events, runDetail) => lastOf(events, (e) => e.event === 'swarm' && e.node === id)
  || lastOf(runDetail?.swarms || NONE, (s) => s.node === id) || null

// 스폰된 인스턴스도 별도 업무로 보인다. 그룹/위상은 재계산하지 않고 서버가 보낸 id만 쓴다.
export function progressRows(structure, events = [], runDetail = null, roster = [], models = null) {
  const graph = runStructure(structure, events, runDetail)?.graph
  const nodes = new Map((graph?.nodes || []).map((n) => [n.id, n]))
  // 스웜(D765)은 한 줄이다 — 조각마다의 세션 수십 개는 지도가 보이고, 여기서는 코디네이터의 줄이 그 전부를 대신한다
  const workers = swarmWorkers(graph?.nodes)
  const coordinators = new Set(workers.values())
  const inSwarm = (id) => { const base = id.split('#')[0]; return workers.has(base) || (base !== id && coordinators.has(base)) }
  const agents = new Map(roster.map((a) => [a.id, a]))
  const baseNodes = new Map()
  const observed = new Set([...Object.keys(runDetail?.node_states || {}),
    ...(runDetail?.node_executions || []).map((e) => e.node), ...events.map((e) => e.node)].filter(Boolean))
  for (const id of observed) {
    if (!nodes.has(id) && !inSwarm(id)) {
      const base = nodes.get(id.split('#')[0]) || null
      baseNodes.set(id, base)
      nodes.set(id, { ...(base || {}), id, role: { title: stepTitle({ ...(base || {}), id }, base, agents.get(base?.agent_ref)) } })
    }
  }
  // 인스턴스가 관측된 템플릿 - 관측된 id 의 `#` 앞 조각 전부(`<템플릿>#…` 으로 시작하는 관측 id 가 있다는 것과 같은 말이다). 템플릿 줄은 그 인스턴스들이 대신한다
  const spawned = new Set()
  for (const id of observed) for (let at = id.indexOf('#'); at >= 0; at = id.indexOf('#', at + 1)) spawned.add(id.slice(0, at))
  const index = indexRunEvents(events, runDetail)
  return [...nodes.values()].filter((n) => !workers.has(n.id) && (!n.is_template || !spawned.has(n.id)))
    .map((node) => {
      const info = foldNodeLive(events, runDetail, node.id, index)
      const lastExecution = lastOf(index.execs.get(node.id) || NONE, (e) => e.node === node.id)
      let result = lastExecution?.output_parsed
      if (!result) {
        const at = lastOf(index.owned.get(node.id) || NONE, (idx) => events[idx].event === 'node_end' && events[idx].node === node.id)
        const end = at === undefined ? null : events[at]
        if (end && !end.output_truncated) { try { result = JSON.parse(end.output_preview) } catch {} }
      }
      info.handoffNeeded = info.state === 'done' && result?.status === 'blocked'
      const agent = agents.get(info.agent_id || node.agent_ref)
      return { node, info, title: stepTitle(node, baseNodes.get(node.id) || null, agents.get(node.agent_ref)),
        // 결정론 노드(D132)는 담당이 없다 — 코드가 돈다
        agent: node.kind === 'human' ? 'You' : node.kind === 'function' ? 'Function'
          : agent?.name || node.agent_ref || shownModel(models, node.model, node.model?.submodel) || node.model?.id || 'Agent',
        ...(coordinators.has(node.id) && { swarm: swarmOf(node.id, events, runDetail) }) }
    })
}
