// 연결(열쇠 · MCP)이 연 터미널의 공용 목록(D491) - 사이드바의 Terminals 와 그 창이 같은 값을 본다.
//
// 에이전트가 터미널을 열면 사람 화면에 **새로 고침 없이** 떠야 한다. 서버에는 세션 목록을 밀어 주는 길이 없고(WS 는 세션 하나의 화면 조각뿐이다) 러너의 PTY 창도 같은 목록을
// 폴링으로 읽는다(`useTerminalSessions`, 2초). 여기서는 `liveData.js` 의 공용 활동 주기(`useLiveTerminals`)에 얹혀 `useKeepAwakeActivity` 와 `/api/terminals` 요청 한 벌을
// 나눈다(별도 3초 타이머 중복 제거). 응답에서 **연결이 연 것만**(`opened_by`) 골라 두고, 보이는 값이 안 바뀌었으면 같은 객체를 돌려줘 구독자가 다시 그려지지 않는다
// (`idle_for` 는 매번 바뀐다 - '조용한가' 의 경계 하나로 접는다).
import { refreshLiveTerminals, useLiveTerminals } from '../../lib/liveData.js'

export const AGENT_TERMINALS_POLL_MS = 3000
// 훅 신호(turn)가 없을 때의 침묵 논리곱 - 이만큼 조용하면 입력을 기다리는 중으로 본다
export const QUIET_S = 3

/** 서버 목록 → 연결이 연 살아 있는 터미널. 로그인 창은 서버가 이미 로컬 UI 에게만 주지만 여기서도 거른다. */
export const agentTerminalRows = (terminals) => (Array.isArray(terminals) ? terminals : [])
  .filter((t) => t && typeof t.id === 'string' && t.opened_by && t.alive !== false && !t.login)

/** 점의 상태 - 훅 신호가 있으면 그것, 없으면 침묵으로 짐작한다. */
export const terminalTurn = (row) => (row?.turn || ((row?.idle_for ?? 0) < QUIET_S ? 'working' : 'waiting'))

/** 지금 바로 한 번 읽는다 - 사람이 터미널을 닫은 직후처럼 다음 주기를 기다리고 싶지 않을 때. */
export const refreshAgentTerminals = () => refreshLiveTerminals()

export function useAgentTerminals(enabled = true) {
  return useLiveTerminals(enabled, { agentOnly: true })
}
