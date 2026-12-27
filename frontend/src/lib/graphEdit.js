// 그래프 편집의 공용 규칙(D118 R8 의 나머지, 2차 감사 V2-F-16) — Build 편집기와 인스펙터가 따로 들고 있던 것을 한 벌로.
//   · removeNodes  — 노드를 지울 때 연결·병렬 그룹·inputs·final_outputs 를 같이 정리하고, 최종 노드가 사라졌으면 다시 정한다.
//                    StructureEditor.deleteNodes(여러 개)와 NodeEditor.deleteNode(하나)가 같은 규칙을 두 벌 들고 있었다.
//   · deleteEdgeAt — 엣지 하나를 지운다. 인스펙터의 휴지통과 캔버스의 Delete 키가 같은 길을 지난다(2026-10-11).
//   · releaseTemplate — spawn 엣지가 하나도 안 남은 노드의 워커 템플릿 표시를 거둔다(엣지 종류 바꾸기 · 엣지 지우기).
//   · forwardSinks · forwardEnd — 나가는 정방향 엣지가 없는 노드(사슬의 끝) — 최종 노드를 고를 때의 후보.
//   · autoFinalAfter — 엣지 편집 하나 뒤에 최종 노드를 옮길 자리(사슬의 끝 · 검증 루프의 작업 노드 · 스폰의 리더).
//   · answerSinks — 노드를 지운 뒤 최종으로 고를 끝(같은 규칙 — 템플릿은 리더로, 검증자는 루프의 작업 노드로).
//   · offWhenOrchestrating — 감독자 · 풀 리더가 된 노드가 벤더 안 팬아웃을 안 정했으면 끈다(D194).
//   · uniqueNodeId — 노드·병렬 그룹 id 유일화: `base`, `base2`, `base3` …. 붙여넣기·조직 블록·빈 노드의 여러 벌이
//                    같은 규칙을 각자 적고 있었다.
// 팀 id(StructureEditor 의 uniqueId — `base_2`)는 일부러 여기로 합치지 않는다: 팀 id 는 저장 파일 이름이고 규칙이 다르다
// (이미 저장된 팀과 스펙이 그 모양에 맞물려 있다).
//
// lib/graph.js 가 아니라 여기인 이유 — graph.js 는 백엔드 graph_util 과 루프·진입 판정 parity 를 맞추는 모듈이라
// (tests/governance/test_loop_classification_parity.py) 편집 도우미를 섞지 않는다. 루프 판정은 거기 것을 가져다 쓸 뿐
// 여기서 다시 계산하지 않는다.
import { loopEdgeIndices, orchestratorRoles } from './graph.js'

/** 나가는 정방향(루프가 아닌) 엣지가 없는 노드 id — 노드 배열 순서 그대로. */
export function forwardSinks(graph) {
  const nodes = graph?.nodes || []
  const edges = graph?.edges || []
  const loops = loopEdgeIndices(nodes, edges)
  const hasOut = new Set(edges.filter((_, i) => !loops.has(i)).map((e) => e.from))
  return nodes.map((n) => n.id).filter((id) => !hasOut.has(id))
}

/** 엣지 `from → to` 가 정방향이면, `to` 에서 정방향 엣지만 따라 닿는 끝(나가는 정방향 엣지가 없는 노드)이 **하나뿐일 때** 그 id.
 *  `to` 자신이 끝이면 `to` 다. 그 엣지가 루프(되돌림)이거나 끝이 여럿이면 null — 최종 노드를 어디로 옮길지 모호하다.
 *  Build 가 "최종 노드가 사슬 끝을 따라간다" 를 고를 때 쓴다(사슬을 거꾸로 이어도 끝을 찾는다). */
export function forwardEnd(graph, from, to) {
  const nodes = graph?.nodes || []
  const edges = graph?.edges || []
  const loops = loopEdgeIndices(nodes, edges)
  const at = edges.findIndex((e) => e.from === from && e.to === to)
  if (at < 0 || loops.has(at)) return null
  const next = new Map()
  edges.forEach((e, i) => {
    if (loops.has(i)) return
    if (!next.has(e.from)) next.set(e.from, [])
    next.get(e.from).push(e.to)
  })
  const seen = new Set([to])
  const stack = [to]
  const ends = []
  while (stack.length) {
    const n = stack.pop()
    const out = next.get(n) || []
    if (!out.length) ends.push(n)
    for (const t of out) if (!seen.has(t)) { seen.add(t); stack.push(t) }
  }
  return ends.length === 1 ? ends[0] : null
}

/** 노드 `ids` 를 그래프에서 지운다(제자리 변경). 옛 두 벌과 같은 규칙 — 빈 `edges`·`parallel_groups` 키가 생기는 것까지. */
export function removeNodes(graph, ids) {
  const set = ids instanceof Set ? ids : new Set(ids)
  graph.nodes = (graph.nodes || []).filter((n) => !set.has(n.id))
  graph.edges = (graph.edges || []).filter((e) => !set.has(e.from) && !set.has(e.to))
  // 리더를 지워 마지막 spawn 이 사라진 템플릿도 일반 노드로 되돌린다.
  for (const n of graph.nodes) if (n.is_template) releaseTemplate(graph, n.id)
  for (const g of graph.parallel_groups || []) g.nodes = (g.nodes || []).filter((x) => !set.has(x))
  graph.parallel_groups = (graph.parallel_groups || []).filter((g) => (g.nodes || []).length)
  for (const n of graph.nodes) if (n.inputs) n.inputs = n.inputs.filter((x) => !set.has(x))
  // final_outputs(D33) 정리 — dangling 항목이 저장 검증(400)을 막지 않게. 빈 목록은 키 제거.
  if (Array.isArray(graph.final_outputs)) {
    graph.final_outputs = graph.final_outputs.filter((x) => !set.has(x))
    if (!graph.final_outputs.length) delete graph.final_outputs
  }
  // final_output 재지정 — 목록이 남아 있으면 그 첫 항목으로(final_output ∈ final_outputs 유지). 목록이 없으면 답이 될 끝이
  // 하나뿐일 때 그것을 고른다(최종 노드를 지우면 바로 앞 노드가 끝이 되는 흔한 경우). 워커 템플릿은 끝이어도 답이 아니라 그 리더로
  // 센다(answerSinks). 끝이 여럿이면 옛 규칙 — 첫 노드(템플릿이 아닌 것)다.
  if (set.has(graph.final_output)) {
    const sinks = answerSinks(graph)
    graph.final_output = (graph.final_outputs || [])[0]
      || (sinks.length === 1 ? sinks[0] : (graph.nodes.find((n) => !n.is_template) || graph.nodes[0])?.id) || ''
  }
  return graph
}

/** 팀의 답이 될 수 있는 사슬의 끝(forwardSinks) — autoFinalAfter 와 같은 판정으로 바꿔 센다. 워커 템플릿은 그 템플릿을 띄우는
 *  리더(spawn 엣지의 출발지)로 — 템플릿의 출력은 워커들의 원문 묶음이다. 앞으로 되돌아가는 루프 엣지를 가진 끝은 그 엣지의 뜻이
 *  분명할 때만 바꾼다(loopAnswer — 판정 루프의 판정자는 작업 노드로, 감독자에게 돌아가는 담당은 감독자로). 그 밖은 그 끝 그대로.
 *  노드 배열 순서, 겹치면 한 번. */
export function answerSinks(graph) {
  const nodes = graph?.nodes || []
  const edges = graph?.edges || []
  const loops = loopEdgeIndices(nodes, edges)
  const out = []
  const add = (id) => { if (!out.includes(id)) out.push(id) }
  for (const id of forwardSinks(graph)) {
    const answers = answersForEnd(graph, id, loops)
    if (answers.length) answers.forEach(add)
    else if (!nodes.find((n) => n.id === id)?.is_template) add(id)
  }
  return out
}

/** 사슬 끝의 답 후보 한 벌 — 연결·삭제가 같은 템플릿/루프 사상을 쓴다. 모호한 루프와 리더 없는 템플릿은 빈 목록이다. */
function answersForEnd(graph, id, loops) {
  const edges = graph?.edges || []
  if ((graph?.nodes || []).find((n) => n.id === id)?.is_template) {
    return [...new Set(edges.filter((e) => e.spawn && e.to === id && e.from !== id).map((e) => e.from))]
  }
  const back = edges.find((e, i) => loops.has(i) && e.from === id && e.to !== id)
  if (!back) return [id]
  const answer = loopAnswer(graph, id, back, loops)
  return answer ? [answer] : []
}

/** 되돌림 엣지 `edge`(출발지 `src`)가 가리키는 팀의 답 — 뜻이 분명할 때만 id, 아니면 null.
 *  · 대상이 감독자(`dispatch`)면 그 감독자 — 담당이 보고하러 돌아가는 엣지다(D137).
 *  · 판정 루프면 출발지는 판정자다 — 답은 루프 몸체 안의 작업 노드(loopWorkNode). 판정 루프는 조건이 출발지의 판정 칸
 *    (`output.verdict …`)을 읽고, 출발지가 판정만 내는 노드(verdictOnly)인 것이다 — 판정과 답을 함께 내는 노드(검토자가 최종 답도
 *    쓰는 팀)는 그 노드가 답이다. `output.` 은 JSON 칸을 읽는다는 문법일 뿐 판정자라는 뜻이 아니다(작업자가 `output.done` 으로 완료를 알린다).
 *  · 그 밖(텍스트 표지 · 다른 JSON 칸 · 칸 목록을 모르는 판정 · 조건 없는 반복)은 모양만으로 누가 답을 쓰는지 알 수 없다 — 같은 A ⇄ B
 *    라도 출발지가 비평자인 팀과 출발지가 답을 쓰고 완료를 알리는 팀(camel)이 있다. 고르지 않는다. 조건 문법은 backend/safe_condition 의
 *    두 갈래뿐이다. */
function loopAnswer(graph, src, edge, loops) {
  const nodes = graph?.nodes || []
  if (nodes.find((n) => n.id === edge.to)?.dispatch) return edge.to
  const judge = typeof edge.condition === 'string' && /^\s*output\.verdict\b/.test(edge.condition)
    && verdictOnly(nodes.find((n) => n.id === src))
  return judge ? loopWorkNode(graph, src, edge.to, loops) : null
}

// 실행기가 구조화 출력에서 최종 답으로 읽는 칸 — display_field 가 없으면 이 순서로 찾는다(backend/executor/team_runner.py 의 _render_final).
const ANSWER_FIELDS = ['final_answer', 'answer', 'solution']

/** 판정만 내고 답은 쓰지 않는 노드인가 — 구조화 출력의 칸 목록(output_schema 의 위층 키)이 보이고, 그 안에 답 칸이 없을 때만 그렇다.
 *  답 칸은 display_field 와 실행기의 기본 답 칸(ANSWER_FIELDS)이다 — display_field 를 비워도 `final_answer` 를 내는 검토자는 답을 쓴다.
 *  칸 목록이 없으면 무엇을 내는지 모르니 판정자로 보지 않는다(옮기지 않고 확인을 청한다). Reviewer 프리셋(lib/roles.js 의
 *  `verdict` · `issues`)은 판정자다. */
function verdictOnly(node) {
  if (!node || node.output_contract !== 'structured_json' || node.display_field) return false
  const schema = node.output_schema
  if (!schema || typeof schema !== 'object' || Array.isArray(schema) || !Object.keys(schema).length) return false
  return !ANSWER_FIELDS.some((k) => Object.prototype.hasOwnProperty.call(schema, k))
}

/** 엣지 편집 하나 뒤에 최종을 사람이 확인해야 하는가 — 새 되돌림 또는 이미 지은 루프로 연결한 끝의 답이 모호할 때.
 *  화면은 최종을 옮기지 않고 확인하라고 한 줄 알린다. 분기 팀(final_outputs)은 해당 없다. */
export function finalNeedsPick(before, after) {
  const fin = after?.final_output
  if (!fin || (Array.isArray(after.final_outputs) && after.final_outputs.length)) return false
  const edges = after.edges || []
  const known = new Set((before?.edges || []).map((e) => `${e.from}\u0000${e.to}`))
  const loops = loopEdgeIndices(after.nodes || [], edges)
  return edges.some((e, i) => {
    if (e.from !== fin || known.has(`${e.from}\u0000${e.to}`)) return false
    if (loops.has(i)) return e.to !== fin && !loopAnswer(after, fin, e, loops)
    const end = forwardEnd(after, e.from, e.to)
    return !!end && answersForEnd(after, end, loops).length !== 1
  })
}

/** 루프 몸체 안의 작업 노드 — `fin` 에서 앞 노드 `target` 으로 되돌아가는 루프가 있을 때, `fin` 으로 들어오는 정방향 엣지의
 *  출발지 가운데 `target` 에서 정방향으로 닿는 것(몸체 안)이 하나뿐이면 그 id, 아니면 null. `작성 → 검토` + `검토 → 작성` 이면 작성,
 *  `계획 → 구현 → 검증` + `검증 → 계획` 이면 구현이다. `loops` 는 lib/graph.js 의 loopEdgeIndices 결과다(여기서 다시 계산하지 않는다). */
function loopWorkNode(graph, fin, target, loops) {
  const edges = graph?.edges || []
  const next = new Map()
  edges.forEach((x, j) => {
    if (loops.has(j)) return
    if (!next.has(x.from)) next.set(x.from, [])
    next.get(x.from).push(x.to)
  })
  const body = new Set([target])
  const stack = [target]
  while (stack.length) for (const t of next.get(stack.pop()) || []) if (!body.has(t)) { body.add(t); stack.push(t) }
  const feeders = [...new Set(edges.filter((x, j) => !loops.has(j) && x.to === fin && body.has(x.from)).map((x) => x.from))]
  return feeders.length === 1 ? feeders[0] : null
}

/** 워커 템플릿 표시를 거둔다(제자리 변경) — 노드 `nodeId` 로 가는 spawn 엣지가(`keep` 번 엣지를 빼고) 하나도 없을 때만.
 *  spawn 이 없는 템플릿은 실행기가 스케줄하지 않는 죽은 노드다. 템플릿 해제로 고아가 되는 취합 루프(그 노드에서 나가는 조건 없는
 *  back 엣지)도 같이 지운다 — 남으면 조건 없는 재시도 루프로 재해석되어 검증 오류·의미 변질이 된다. 조건이 달린 back 엣지는
 *  유효한 재시도 루프라 남긴다. 거뒀으면 true. */
export function releaseTemplate(graph, nodeId, keep = -1) {
  const edges = graph.edges || []
  if (edges.some((x, i) => i !== keep && x.spawn && x.to === nodeId)) return false
  const t = (graph.nodes || []).find((n) => n.id === nodeId)
  if (t) delete t.is_template
  const back = loopEdgeIndices(graph.nodes || [], edges)
  for (let i = edges.length - 1; i >= 0; i--) {
    if (i !== keep && back.has(i) && edges[i].from === nodeId && !edges[i].condition) edges.splice(i, 1)
  }
  return true
}

/** 엣지 `index` 를 지운다(제자리 변경). 지운 것이 그 노드로 가는 마지막 spawn 엣지면 워커 템플릿 표시도 거둔다.
 *  지운 엣지를 돌려준다(없으면 undefined).
 *  템플릿 해제는 spawn 엣지가 **아직 있을 때** 한다 — 지운 뒤에 루프를 다시 재면 `워커 → 리더` 집계 엣지가 더는 순환에 들지 않아
 *  정방향으로 분류되고 남는다(워커가 사용자 과제를 먼저 받는 진입 노드가 됐다). 해제가 앞쪽 엣지를 지울 수 있어 지울 엣지는 자리가
 *  아니라 그 객체로 다시 찾는다. */
export function deleteEdgeAt(graph, index) {
  const edges = graph.edges || []
  if (index < 0 || index >= edges.length) return undefined
  const gone = edges[index]
  if (gone?.spawn) releaseTemplate(graph, gone.to, index)
  const at = edges.indexOf(gone)
  if (at >= 0) edges.splice(at, 1)
  return gone
}

/** 최종 노드 자동 보정 — 편집 하나로 그래프가 `before` → `after` 가 됐을 때 최종 출력(final_output)을 옮겨야 하면 새 id, 아니면 null.
 *  `after` 는 고치지 않는다(호출부가 assignFinalOutput 으로 옮긴다). 사람이 최종을 직접 골랐는지는 호출부가 본다.
 *  · 정방향 사슬 — 지금의 최종에서 나가는 새 정방향 엣지가 생기면 그 사슬의 끝(forwardEnd: 끝이 하나일 때)의 답으로.
 *    이미 지은 판정 루프·스폰·감독자로 이어도 아래와 같은 보정을 거친다. 끝의 답이 모호하면 그대로 두고 확인을 청한다.
 *  · 되돌림(루프) — 지금의 최종 F 에서 앞 노드 T 로 돌아가는 새 루프 엣지가 생겼을 때, 뜻이 분명한 둘만 옮긴다(loopAnswer):
 *    판정 루프(조건이 F 의 판정 칸을 읽고 — `output.verdict != 'pass'` — F 의 칸 목록에 답 칸이 없다, verdictOnly)면 F 는 판정자라 답은 루프
 *    몸체 안의 작업 노드(`작성 → 검토` + `검토 → 작성` 이면 작성, `계획 → 구현 → 검증` + `검증 → 계획` 이면 구현), T 가 감독자(dispatch)면 답은
 *    감독자다. 텍스트 표지 · 다른 JSON 칸 · 답 칸을 내거나 칸 목록을 모르는 판정 · 조건 없는 반복은 모양만으로 누가 답을 쓰는지 알 수 없어(camel 은
 *    끝 노드가 답을 쓰고 완료를 알린다) 옮기지 않는다 — 화면이 최종을 확인하라고 알린다(finalNeedsPick).
 *  · 스폰 — 최종이 이 편집으로 워커 템플릿이 됐으면 그 템플릿을 띄우는 리더(spawn 엣지의 출발지가 하나일 때)로. 템플릿의 출력은
 *    워커들의 원문 묶음이라 팀의 답이 아니다.
 *  분기 팀(final_outputs 가 있는 팀)는 건드리지 않는다. 루프 판정은 lib/graph.js 의 것을 쓴다(여기서 다시 계산하지 않는다). */
export function autoFinalAfter(before, after) {
  const fin = after?.final_output
  if (!fin || (Array.isArray(after.final_outputs) && after.final_outputs.length)) return null
  const nodes = after.nodes || []
  const edges = after.edges || []
  const finNode = nodes.find((n) => n.id === fin)
  if (!finNode) return null
  const wasTemplate = !!(before?.nodes || []).find((n) => n.id === fin)?.is_template
  if (finNode.is_template && !wasTemplate) {
    const leaders = [...new Set(edges.filter((e) => e.spawn && e.to === fin).map((e) => e.from))]
    return leaders.length === 1 && leaders[0] !== fin ? leaders[0] : null
  }
  const key = (e) => `${e.from}\u0000${e.to}`
  const known = new Set((before?.edges || []).map(key))
  const loops = loopEdgeIndices(nodes, edges)
  const fresh = edges.map((e, i) => [e, i]).filter(([e]) => e.from === fin && !known.has(key(e)))
  for (const [e, i] of fresh) {
    if (!loops.has(i) || e.to === fin) continue
    return loopAnswer(after, fin, e, loops)
  }
  for (const [e, i] of fresh) {
    if (loops.has(i)) continue
    const end = forwardEnd(after, e.from, e.to)
    if (!end) continue
    const answers = answersForEnd(after, end, loops)
    if (answers.length === 1 && answers[0] !== fin) return answers[0]
  }
  return null
}

/** orchestrator 가 된 노드의 기본값(D194, PRD orchestration §5.5) — 이번 편집이 건드린 노드 `ids` 가운데 지금 감독자 · 풀 리더인데
 *  벤더 안 팬아웃을 정하지 않은(`dynamic_workflow` 없음) 것을 끈다(`"off"`, 제자리 변경). 그래프가 위임을 맡는 자리에서 벤더가 또 자식을
 *  띄우면 비용 · 기록이 노드 밖으로 샌다(D131 이 분류 · 판정 노드를 끈 것과 같은 까닭). 무엇이든 정해 둔 노드는 그대로 둔다. 바꾼 id 들. */
export function offWhenOrchestrating(graph, ids) {
  const roles = orchestratorRoles(graph?.nodes || [], graph?.edges || [])
  const changed = []
  for (const n of graph?.nodes || []) {
    if (ids.includes(n.id) && roles.has(n.id) && n.dynamic_workflow == null) {
      n.dynamic_workflow = 'off'
      changed.push(n.id)
    }
  }
  return changed
}

/** 워커 템플릿 `templateId` 를 띄우는 리더들(spawn 엣지의 출발지) — 노드 배열 순서, 겹치면 한 번. */
export const spawnLeaders = (graph, templateId) =>
  [...new Set((graph?.edges || []).filter((e) => e.spawn && e.to === templateId && e.from !== templateId).map((e) => e.from))]

/** `taken` 에 없는 첫 id(`base`, `base2`, `base3` …)를 골라 `taken` 에 더하고 돌려준다. */
export function uniqueNodeId(base, taken) {
  let id = base
  for (let i = 2; taken.has(id); i++) id = `${base}${i}`
  taken.add(id)
  return id
}

/** 그래프의 노드 id 집합 — uniqueNodeId 의 `taken` 으로 쓴다. */
export const nodeIdsOf = (graph) => new Set((graph?.nodes || []).map((n) => n.id))
