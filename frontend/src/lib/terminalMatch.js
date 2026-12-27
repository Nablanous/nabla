// 노드에 붙일 터미널 고르기 — 순수 ESM 이다. tests/surface/test_traycer_extras_logic.py 가 node 로 잰다.
//
// 노드의 터미널은 러너가 연 세션뿐이다: 같은 run 이고 그 노드가 턴을 보낸 세션(`node_ids`, 그 칸이 없는 서버는 꼬리표 `node_id`).
// 꼬리표가 없는 세션은 사람 · 연결 · 설치 터미널이라 같은 에이전트여도 고르지 않는다 — 옛 폴백(`agent_id` 의 마지막 세션)은 같은
// 에이전트를 쓰는 노드 패널을 사람이 연 셸에 붙였다. 여럿이면(새 대화로 다시 연 세션) 대장에 나중에 든 살아 있는 것이다.
// includeExited — 스스로 끝났지만 러너가 아직 닫지 않아 대장에 남은 세션도 센다. 기록은 러너가 닫을 때 쓰므로 끝난 노드의 기록 칸이 그 닫힘을 기다린다.
export function matchNodeTerminalSession(terminals, { runId = null, nodeId = null, includeExited = false } = {}) {
  if (!runId || !nodeId) return null
  const served = (t) => (Array.isArray(t.node_ids) && t.node_ids.includes(nodeId)) || t.node_id === nodeId
  const mine = (Array.isArray(terminals) ? terminals : [])
    .filter((t) => t && (includeExited || t.alive !== false) && t.run_id === runId && served(t))
  return mine.length ? mine[mine.length - 1] : null
}
