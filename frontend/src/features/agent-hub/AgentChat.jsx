// Agent Hub › 설치된 에이전트의 Chat 엔진 칸(D672, 포크 계약 6c · 8a) - 그 에이전트의 CLI 를 Chat 에서 쓰는 엔진 instance 의 줄(`Use in Chat` 스위치 · 엔진이 알린 상태)을 읽는 훅이다.
// 옛 Chat 구역(스위치 · 로그인 · Models and advanced 줄)은 D699 에서 상세 머리로 옮겼다 - `Turn on in Chat` · ⋯ 의 `Turn off in Chat` · `Chat settings…`(엔진의 설정 화면, EngineSetupDialog).
// 특화 에이전트(`nabla-*`)는 엔진 목록의 줄이다(AgentEngine.jsx) - 엔진 칸(`agents[id]`)은 로스터의 기본 에이전트에만 있다.
import { isConfigured } from '../engine-chat/engineChat.js'
import { useChatEngines, useEngineStatus } from '../engine-chat/engineStatus.js'
import { chatEngineOf, enginesOf } from './chatEngines.js'

/** 그 에이전트의 엔진 칸 `{row, listing}` - 엔진이 구성되지 않았거나 목록을 못 읽었거나 엔진 칸이 없으면 `row` 는 null 이다 */
export function useChatEngine(agentId) {
  const engine = useEngineStatus(true)
  const on = isConfigured(engine.status)
  const read = useChatEngines(on)
  const data = on && read.phase !== 'failed' ? read.data : null
  const listing = enginesOf(data)
  return { row: data ? chatEngineOf(data, agentId) : null, listing }
}
