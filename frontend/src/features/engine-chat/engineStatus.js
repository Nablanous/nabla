// 채팅 엔진의 공용 읽기 세 벌(D648 · D651 · D656) - 엔진 상태(`GET /api/engine/status`), 엔진이 쓸 특화 에이전트 목록(`GET /api/engine/agents`), 엔진에 허락할
// 팀과 상한(`GET /api/engine/teams`). lib/liveData.js 와 같은 모듈 수준 저장소다(Provider 없음): App(Inbox 본문) · Chat(엔진 채팅 · 준비 안내) · Agent Hub(Engine 구역 ·
// 만들기 창 · Agent Teams 의 엔진 칸) · Settings(Design assistant)가 같은 값을 보고, 한꺼번에 불러도 요청은 한 벌이다. 상태는 그것을 보는 화면이 처음 설 때 한 번과
// Retry, 그리고 Chat 탭의 시작 유예가 다시 묻는 몇 번과 엔진이 닿지 않는 동안과 실패한 다시 켜기 뒤에 Chat 탭이 10초마다 조용히 묻는 것, 데스크톱 앱(관리 모드, D659)의 감독이
// 엔진을 띄우는 동안 Chat 탭이 짧은 간격에서 2초까지 늘려 가며(60초까지) 조용히 묻는 것(`quiet` - 다른 화면이 읽는 중으로 번쩍이지 않는다)에 읽는다. 목록은 그것을 보는 화면이 설 때와 바꾼 뒤에 읽는다(팀 허락은 쓰기의 답이 같은 꼴이라 그 답을 그대로 놓는다 - `setEngineTeams`).
// 판정은 순수 모듈 engineChat.js 가 하고, 저장소의 틀(늦게 온 옛 답이 새 답을 덮지 않는다)은 readStore.js 다.
// 엔진 스레드를 Chat 탭에서 여는 입구 하나(`openInChat`, D651 3단계)도 여기 있다 - Tasks 의 상세 · Inbox 의 엔진 줄이 부른다.
import { useEffect, useState, useSyncExternalStore } from 'react'
import { api } from '../../api.js'
import { engineSettling } from '../agent-hub/chatEngines.js'
import { isThreadId } from './engineChat.js'
import { engineViewsNow } from './chatViews.js'
import { requestOpenAgent, requestOpenBotChat, requestOpenEnvironment, requestOpenPromptDraft, requestOpenThread } from './openRequest.js'
import { readStore } from './readStore.js'

const statusStore = readStore(() => api.engine.status())
const agentsStore = readStore(() => api.engine.agents())
const teamsStore = readStore(() => api.engine.teams())
const enginesStore = readStore(() => api.engine.engines())

const asStatus = (state) => ({ phase: state.phase, status: state.data, error: state.error })

/** 엔진 상태를 다시 읽는다(Retry). 강제 읽기는 늘 새 읽기이고, 약속은 가장 나중 읽기가 정착한 상태로 풀린다. `{quiet: true}` 는 답이 올 때까지 읽는 중을 알리지
 *  않는다(엔진 칸의 닿지 않음 화면이 몰래 다시 물을 때 - readStore.js) */
export const readEngineStatus = (force = true, options = {}) => statusStore.refresh(force, options).then(asStatus)

/** `{phase, status, error}` - `enabled` 가 참이 되면 아직 안 읽었을 때 한 번 읽는다 */
export function useEngineStatus(enabled = true) {
  const state = useSyncExternalStore(statusStore.subscribe, statusStore.snapshot, statusStore.snapshot)
  useEffect(() => { if (enabled) statusStore.refresh(false).catch(() => {}) }, [enabled])
  return asStatus(state)
}

/** 엔진의 특화 에이전트 목록을 다시 읽는다 - 바꾼 뒤(`PUT /api/engine/agents/{id}` · 만들기) 부른다 */
export const refreshEngineAgents = () => agentsStore.refresh(true).catch(() => {})

/** `{phase, agents, connectable, revision, error}` - 목록은 계약 4.1 의 줄(`agentId` · `enabled` · `delegatable` · `refusal` …)이고 `connectable` 은 이을 수 있는 공급자와 그것이
 *  도는 곳이다. 꼴이 틀린 답은 빈 목록이다.
 *  `enabled` 가 참이 될 때마다 새로 읽는다(그 화면이 설 때의 값을 보인다) */
export function useEngineAgents(enabled = true) {
  const state = useSyncExternalStore(agentsStore.subscribe, agentsStore.snapshot, agentsStore.snapshot)
  useEffect(() => { if (enabled) agentsStore.refresh(true).catch(() => {}) }, [enabled])
  const data = state.data && typeof state.data === 'object' && !Array.isArray(state.data) ? state.data : null
  return {
    phase: state.phase,
    agents: Array.isArray(data?.agents) ? data.agents.filter((a) => a && typeof a === 'object' && typeof a.agentId === 'string') : [],
    connectable: Array.isArray(data?.connectable) ? data.connectable : [],
    revision: data?.revision ?? null,
    error: state.error,
  }
}

/** Chat 에 쓸 엔진의 목록(D672)을 다시 읽는다 - 스위치 · 엔진 설정 화면을 닫은 뒤 부른다 */
export const refreshChatEngines = () => enginesStore.refresh(true).catch(() => {})

/** 쓰기(`PUT /api/engine/engines/{id}`)의 답을 놓는다 - 답이 목록과 같은 꼴이다 */
export const setChatEngines = (view) => enginesStore.set(view)

/** `{phase, data, error}` - data 는 `GET /api/engine/engines` 의 답 그대로다(꼴은 features/agent-hub/chatEngines.js 가 읽는다).
 *  `enabled` 가 참이 될 때마다 새로 읽는다(그 화면이 설 때의 값을 보인다) */
export function useChatEngines(enabled = true) {
  const state = useSyncExternalStore(enginesStore.subscribe, enginesStore.snapshot, enginesStore.snapshot)
  useEffect(() => { if (enabled) enginesStore.refresh(true).catch(() => {}) }, [enabled])
  return { phase: state.phase, data: state.data, error: state.error }
}

// 켜진 엔진을 Chat 이 확인하는 동안 목록을 다시 읽는 간격과 횟수 - 느린 PC 의 확인(20초 남짓)까지 기다린다
const SETTLE_EVERY = 1500
const SETTLE_READS = 20

/** 그 엔진(여럿을 주면 그 가운데 하나라도)을 Chat 이 아직 확인하는 중인가(`engineSettling`). 그동안 목록을 조용히 다시 읽는다 - 목록은 화면이 설 때 한 번 읽을 뿐이라, 방금 로그인한 CLI 의 몇 초 전 모습이
 *  그 화면에 그대로 남는다. `SETTLE_READS` 번 뒤에도 그대로면 거짓이다 - 그때는 화면이 본 대로 말한다 */
export function useEngineSettling(engines) {
  const settling = [engines].flat().some(engineSettling)
  const [reads, setReads] = useState(0)
  useEffect(() => {
    if (!settling) { setReads(0); return undefined }
    if (reads >= SETTLE_READS) return undefined
    const timer = setTimeout(() => { enginesStore.refresh(true, { quiet: true }).finally(() => setReads((n) => n + 1)) }, SETTLE_EVERY)
    return () => clearTimeout(timer)
  }, [settling, reads])
  return settling && reads < SETTLE_READS
}

/** 엔진에 허락할 팀과 상한을 다시 읽는다 */
export const refreshEngineTeams = () => teamsStore.refresh(true).catch(() => {})

/** 쓰기(`PUT /api/engine/teams/{id}` · `PUT /api/engine/team-limits`)의 답을 놓는다 - 답이 목록과 같은 꼴이다. 조직도 창의 스위치와 구역 머리의 상한이 같은 값을 본다 */
export const setEngineTeams = (view) => teamsStore.set(view)

/** `{phase, data, error}` - data 는 `GET /api/engine/teams` 의 답 그대로다(꼴은 features/agent-hub/engineTeams.js 의 `accessOf` 가 읽는다).
 *  `enabled` 가 참이 될 때마다 새로 읽는다(그 화면이 설 때의 값을 보인다) */
export function useEngineTeams(enabled = true) {
  const state = useSyncExternalStore(teamsStore.subscribe, teamsStore.snapshot, teamsStore.snapshot)
  useEffect(() => { if (enabled) teamsStore.refresh(true).catch(() => {}) }, [enabled])
  return { phase: state.phase, data: state.data, error: state.error }
}

/** App 이 듣는 창 사건 - Chat 탭으로 가서 엔진 칸을 보인다(`onOpenInChat`). 부품마다 prop 을 내려보내지 않으려고 `nabla:open-task` 와 같은 꼴로 둔다 */
export const OPEN_IN_CHAT_EVENT = 'nabla:open-in-chat'

/** `openInChat` 이 열 수 있는 엔진 스레드 id 인가 */
export const canOpenInChatThread = (threadId) => isThreadId(threadId)

/**
 * Tasks · Inbox 의 `Open in Chat`(D651 3단계 - 설계 §5.7) - 그 엔진 스레드를 Chat 탭에서 연다. 부탁을 놓고(openRequest.js) App 에 알린다 - App 이 Chat 탭으로 가고,
 * Chat 칸이 런타임이 선 뒤 손잡이의 `openThread` 에 한 번 맡긴다(계약 6절 「Native host API」). 엔진 스레드 id 꼴이 아니면 아무것도 하지 않고 거짓이다.
 */
export function openInChat(threadId) {
  if (!canOpenInChatThread(threadId)) return false
  requestOpenThread(threadId)
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(OPEN_IN_CHAT_EVENT))
  return true
}

/** Chat 의 새 대화를 글을 채워 연다 - 고치고 보내는 것은 사람이다. `folder` 의 프로젝트가 Chat 에 있으면 거기서, 없으면 마지막에 쓴 프로젝트에서 열린다. 열렸는지의 답(`{ok, reason?}`)을 돌려준다 */
export function askInChat(prompt, folder) {
  const { done } = requestOpenPromptDraft({ prompt, folder })
  window.dispatchEvent(new Event(OPEN_IN_CHAT_EVENT))
  return done
}

/** 봇 대화(`chat_start` 세션)를 Chat 탭의 독립 스레드(`/nabla/bot-chat/$sessionId`)로 연다. 런타임이 준비되지 않았으면 거짓을 돌려주어 모달 폴백을 허용한다. */
export function openBotChatInChat(sessionId) {
  if (typeof sessionId !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{2,80}$/.test(sessionId.trim())) return false
  if (!engineViewsNow().ready) return false
  requestOpenBotChat(sessionId.trim())
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(OPEN_IN_CHAT_EVENT))
  return true
}

/** 팀 상세의 `Chat` - 그 팀의 줄(`squad--…`)을 Chat 탭에서 연다. 부탁을 놓고(openRequest.js) `Open in Chat` 과 같은 사건으로 App 에 알린다 -
 *  App 이 Chat 탭으로 가고 Chat 칸이 손잡이의 `openAgent` 에 맡긴다. id 가 없으면 아무것도 하지 않고 거짓이다 */
export function openTeamInChat(agentId) {
  if (typeof agentId !== 'string' || !agentId) return false
  requestOpenAgent(agentId)
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(OPEN_IN_CHAT_EVENT))
  return true
}

/** Nabla Connect 로 연결된 원격 컴퓨터 환경을 Chat 탭에서 연다(D684). */
export function openEnvironmentInChat(environmentId, options = {}) {
  if (typeof environmentId !== 'string' || !environmentId.trim()) return false
  requestOpenEnvironment(environmentId.trim(), options)
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(OPEN_IN_CHAT_EVENT))
  return true
}

/** `Open in Chat` 을 받는다(App - Chat 탭으로 간다). 되돌린 함수로 구독을 끊는다 */
export function onOpenInChat(handler) {
  if (typeof window === 'undefined') return () => {}
  const listen = () => handler()
  window.addEventListener(OPEN_IN_CHAT_EVENT, listen)
  return () => window.removeEventListener(OPEN_IN_CHAT_EVENT, listen)
}
