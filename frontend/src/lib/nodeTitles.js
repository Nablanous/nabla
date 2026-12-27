// 노드마다의 화면 이름 - 역할 제목(`roleTitle`)이고, 같은 제목이 겹치면 두 번째부터 번호를 붙인다(`Reviewer` · `Reviewer 2`). 팀 설정의 최종 노드 고르기와
// 병렬 그룹 토글처럼 "여러 노드 가운데서 하나를 짚는" 자리가 쓴다 - 역할 프리셋은 같은 제목을 여러 노드에 붙이므로 겹침이 흔하고, 겹친 이름은 어느 노드인지 가를 수 없다.
// 순수 모듈이다(React 없음) - tests/surface/test_node_titles_logic.py 가 node 로 불러 잰다.
import { roleTitle } from './chatStatus.js'

/** 노드 목록 -> `Map(노드 id -> 화면 이름)`. 순서는 노드 순서이고 첫 노드가 번호 없는 이름을 가진다. 번호를 붙인 이름이 다른 노드의 이름과 또 겹치면 비는 번호까지 올린다. */
export function nodeTitles(nodes, roster = []) {
  const list = Array.isArray(nodes) ? nodes.filter((n) => n && typeof n.id === 'string') : []
  const taken = new Set()
  const out = new Map()
  const want = list.map((n) => roleTitle(n, roster))
  list.forEach((n, i) => {
    let title = want[i]
    // 번호는 이름이 겹친 노드에만 붙인다 - 겹치지 않는 노드의 이름을 뺏지 않게 아직 안 쓴 다른 노드의 원래 이름도 피한다
    for (let k = 2; taken.has(title) || (title !== want[i] && want.includes(title)); k += 1) title = `${want[i]} ${k}`
    taken.add(title)
    out.set(n.id, title)
  })
  return out
}
