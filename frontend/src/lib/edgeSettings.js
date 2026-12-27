// 엣지에서 보는 출력 계약은 검증기의 _contract_of와 같다. 사람의 답도 구조화된 결정이다.
import { parseCondition, TEXT_SUBJECT } from './conditionBuilder.js'
import { functionSpec, isFunctionNode } from './functions.js'
import { isPool } from './orchestration.js'

export const DEFAULT_FAILURES = 3

export function sendsJson(node) {
  if (isFunctionNode(node)) return functionSpec(node.function?.name)?.output === 'JSON'
  return node?.kind === 'human' || !!node?.aggregate || node?.output_contract === 'structured_json'
}

// 새 실행의 단일 루프만 센다. 중첩 루프는 바깥에서 다시 들어올 수 있다.
// loopEdgeIndices의 판정을 그대로 받고, 최초 판정은 재시도 예산을 쓰지 않는다.
export function reviewCheckLimit(working, edgeIndex, loops) {
  if (loops.size !== 1 || !loops.has(edgeIndex) || isPool(working)) return null
  const { nodes, edges } = working.graph
  const edge = edges[edgeIndex]
  if (edge.escalation?.enabled !== true || !Number.isSafeInteger(edge.max_iterations) || edge.max_iterations < 1) return null
  const source = nodes.find((n) => n.id === edge.from)
  const target = nodes.find((n) => n.id === edge.to)
  if (!source || !target || source.is_template || target.is_template || target.dispatch) return null
  const condition = parseCondition(edge.condition)
  if (!condition || (condition.subject !== TEXT_SUBJECT && !sendsJson(source))) return null
  return edge.max_iterations + 1
}
