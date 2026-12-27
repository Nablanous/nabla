// 지금 도는 run(채팅 턴 · Task · Routine, 게이트 · 권한 대기 포함)을 한 값으로 접는다.
// 터미널의 stop → waiting 은 끝난 턴의 입력 프롬프트이므로, 열린 것만으로 절전을 막지 않는다.
export function hasWorkingSessions(activity, terminals = []) {
  if (activity?.anyLive || activity?.busyAgents?.size > 0 || activity?.waitingAgents?.size > 0 || activity?.waitingRuns?.length > 0) return true
  // 독립 터미널은 WP22 에서 턴 훅을 실어야 이 조건이 참이 된다. 현재는 turn: null 이라 이 경로가 켜지지 않는다.
  return terminals.some((terminal) => terminal?.alive === true && !terminal.login && !terminal.run_id && terminal.turn === 'working')
}
