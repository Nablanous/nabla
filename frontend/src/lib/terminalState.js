// 터미널 창들이 함께 쓰는 상태의 말(D736) - 종료 코드는 어떻게 끝났는지 고르는 데만 쓰고 글에는 나오지 않는다.
const STATES = {
  starting: ['unknown', 'Starting'],
  live: ['ok', 'Running'],
  reconnecting: ['waiting', 'Reconnecting'],
  disconnected: ['warn', 'Disconnected'],
  error: ['err', 'Not connected'],
}

/** TerminalView 의 상태와 세션 정보 → [StateWord 의 tone, 사람이 읽는 말] */
export function terminalStatus(state, info = null) {
  if (state === 'exited') return ['unknown', info?.exit_code === 0 ? 'Finished' : 'Stopped']
  return STATES[state] || STATES.starting
}
