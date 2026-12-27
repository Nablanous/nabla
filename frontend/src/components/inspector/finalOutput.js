// (D118 R2 — Inspector.jsx 에서 옮겼다, 동작 불변) 에이전트·조직·패턴 노드 편집기와 팀 설정 패널, Build 의 선 잇기가 같이 쓴다.
// 최종 답변 재지정 — graph.final_outputs(D33 분기 종착 후보 목록)와의 정합 유지.
// 목록이 있으면 이전 final_output 항목을 새 블록으로 교체(이전 항목이 없으면 추가),
// 목록이 없으면 만들지 않는다(비분기 구조에 불필요한 필드 생성 방지).
export const assignFinalOutput = (c, nid) => {
  const prev = c.graph.final_output
  c.graph.final_output = nid
  const list = c.graph.final_outputs
  if (Array.isArray(list) && !list.includes(nid)) {
    const i = list.indexOf(prev)
    if (i >= 0) list[i] = nid
    else list.push(nid)
  }
}
