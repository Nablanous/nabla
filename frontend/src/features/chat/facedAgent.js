// Chat 이 얼굴을 그릴 에이전트의 문서 - 얼굴의 하네스 로고가 이 문서를 읽는다(AgentAvatar).

// 엔진 드라이버의 이름이 카탈로그의 하네스 id 와 다른 것 - 하네스 로고는 하네스 id 로 푼다
const HARNESS_OF = { claudeAgent: 'claude' }
// 특화 에이전트가 한도 동안 옮겨 설 수 있는 하네스(D849). 내 모델로 도는 에이전트의 로고는 드라이버가 아니라 로스터가 안다(D811)
const STANDS_ON = new Set(['claude', 'codex', 'antigravity'])

/** 저장한 에이전트는 로스터의 문서(`saved`)이고, 한도 동안 다른 구독에서 돌면 엔진이 지금 돌리는 하네스다. 아직 저장하지 않은 에이전트는 카드가 든 얼굴이다. 둘 다 없으면 null */
export function facedAgent(saved, { agentId, driver, profileIcon, profileColor, profileHead }) {
  const harness = HARNESS_OF[driver] || driver
  if (saved) return STANDS_ON.has(harness) && harness !== saved.harness_id ? { id: agentId, harness_id: harness } : saved
  return profileIcon ? { id: agentId, profileIcon, profileColor, profileHead, harness_id: harness } : null
}
