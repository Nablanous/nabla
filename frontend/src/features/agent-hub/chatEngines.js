// Chat 에 쓸 엔진(D672)의 순수 판정 - Agent Hub 의 카드 · 상세 · 엔진 설정 창이 `GET /api/engine/engines` 의 답을 읽는 꼴이다(React · DOM · api.js 를 부르지 않는다).
// node 시험: tests/surface/test_chat_engines_logic.py
//
//   · 로스터의 기본 에이전트마다 엔진 칸(`agents[id]`)이 있다 - 이 Chat 판의 엔진에 그 instance 가 없으면 Providers 가 `Runs in teams, not in Chat` 이라고 말한다(포크 계약 6c).
//   · 엔진 칸이 가리키는 instance 의 줄(`engines[]`)이 스위치(`useInChat`)와 엔진이 알린 상태(`instance`)를 든다. 엔진이 도는 턴을 읽지 못하면(`runningKnown: false`)
//     바꾼 스위치는 기다림이지 쉼이 아니다(계약 6c) - 그래서 그 판의 낱말은 `Waiting` 이다.
//   · 엔진 전용(`engineOnly` - Muse Code · fx · 추가 화면이 만든 agent)은 로스터에 없고 Providers 의 Other providers 에 선다(D705 - D699 는 Agents 묶음의 줄이었다).
//   · 로스터의 기본 공급자(`isBaseProvider`)도 Providers 가 맡는다 - Agent Hub 의 Agents 묶음은 Del 과 특화(커스텀) 에이전트만 싣는다(D705).

import { hasEmail } from '../../lib/privateText.js'

export const TEAMS_ONLY = 'Runs in teams, not in Chat'
export const TERMINAL_ONLY = 'Runs in teams, in a terminal'
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

/** 로스터의 기본 공급자인가 - 서버가 `agent_class: 'base'` 로 표시했고 특화(Studio 의 폼이 지은 편, D769)가 아닌 줄만이다(`roster.with_harness`, D705).
 *  표시가 없는 줄은 기본이 아니다 - 칸이 빠진 답이 에이전트를 Agents 묶음에서 숨기지 않게(숨으면 그 에이전트로 가는 줄이 없다) */
export const isBaseProvider = (agent) => isObj(agent) && agent.agent_class === 'base' && agent.specialized !== true

/** 답의 꼴을 고른다 - 못 읽으면 빈 판(엔진 상태 `unknown`) */
export function enginesOf(data) {
  const d = isObj(data) ? data : {}
  const engines = Array.isArray(d.engines) ? d.engines.filter((e) => isObj(e) && typeof e.instanceId === 'string') : []
  const agents = isObj(d.agents) ? d.agents : {}
  const state = isObj(d.engine) && typeof d.engine.state === 'string' ? d.engine : { state: 'unknown', code: null, message: null }
  return { engines, agents, state, runningKnown: d.runningKnown === true, keepAwake: typeof d.keepAwake === 'boolean' ? d.keepAwake : null }
}

/** 로스터 에이전트 하나의 엔진 칸 `{agent, engine}` - 엔진 칸이 없으면(특화 에이전트 · 읽기 전) null */
export function chatEngineOf(data, agentId) {
  const { engines, agents } = enginesOf(data)
  const agent = isObj(agents[agentId]) ? agents[agentId] : null
  if (!agent) return null
  const engine = agent.instanceId ? engines.find((e) => e.instanceId === agent.instanceId) || null : null
  return { agent, engine }
}

/** "Chat 에는 없지만 팀에서는 돈다" 인가(Routine 은 에이전트마다 달라 말하지 않는다 - 서버 `authoring.agent_problem`) - 이 Chat 판의 엔진에 그 에이전트의 instance 가 없고(`instanceId` 없음) 다른 까닭이 없거나 그 까닭이 엔진
 * 드라이버가 없는 CLI · 격리 하네스일 때다. 드라이버 표에는 있지만 엔진이 더 모르는 드라이버(D685 뒤의 Cursor)도 든다 - 그 줄을 거절 없이 내는 서버에서도.
 * 계정 폴더가 망가진 에이전트(account_unavailable)는 팀에서도 돌지 못하므로 이 말을 하지 않는다(그 까닭은 계정 경고가 말한다) */
export const TEAMS_ONLY_CODES = new Set(['unsupported_base', 'isolated_harness'])
export const isTeamsOnly = (agent) => isObj(agent) && !agent.instanceId && (agent.refusal == null || TEAMS_ONLY_CODES.has(agent.refusal?.code))

/** 툴팁 · 상태 제목에 올릴 엔진 문장 - 계정 메일이 섞이면 비운다(D703 - 바깥 표면과 `title` 속성 보호) */
const safeTitleText = (text) => (typeof text === 'string' && !hasEmail(text) ? text : '')

/** 줄의 덧줄 - Chat 에서 돌지 못하는 에이전트(`isTeamsOnly`)만 `Runs in teams, not in Chat` 이다(Providers 가 상세의 상태 줄 끝에 세운다). 터미널에만 띄우는
 *  에이전트(`terminal`)는 `Runs in teams, in a terminal` 이다(D862). 그 밖은 null */
export function teamsOnlyLine(data, agentId, terminal = false) {
  const row = chatEngineOf(data, agentId)
  if (!row || !isTeamsOnly(row.agent)) return null
  const text = terminal ? TERMINAL_ONLY : TEAMS_ONLY
  return { text, title: safeTitleText(row.agent.refusal?.message) || text, testId: 'agent-teams-only' }
}

/** Providers 의 Other providers 에 서는 엔진 전용 에이전트들 - 로스터에 없는 엔진(Muse Code · fx · 추가 화면이 만든 agent) */
export const engineOnlyAgents = (data) => enginesOf(data).engines.filter((e) => e.engineOnly === true)

/** 엔진 전용 에이전트의 로고를 찾을 이름. 레지스트리에서 더한 것은 드라이버가 모두 같으므로(`acpRegistry`) 그 인스턴스의 이름이다(`gemini_cli` → `gemini`) */
export const engineLogoRef = (engine) => (engine.driver === 'acpRegistry' ? String(engine.instanceId || '').toLowerCase().replaceAll('_', '-').replace(/-(cli|acp)$/, '') : engine.driver)

const SETUP_REFUSALS = new Map([
  ['not_installed', { word: 'Not installed', tone: 'warn', title: "Install this agent's CLI before using it in Chat.", action: 'Install' }],
  ['signed_out', { word: 'Signed out', tone: 'warn', title: 'Sign in to this agent before using it in Chat.', action: 'Sign in' }],
  ['key_missing', { word: 'Key missing', tone: 'warn', title: 'Add an API key before using this agent in Chat.', action: 'Add key' }],
])

export const chatSetupProblem = (engine, refusal = engine?.refusal) =>
  engine?.useInChat === true ? SETUP_REFUSALS.get(refusal?.code) : undefined

/** 켜진 엔진을 Chat 이 아직 확인하는 중인가 - 로그인했거나 켠 뒤 몇 초다. 엔진은 아직 적용하지 않은 스위치를 옛 모습으로, 아직 확인하지 않은 CLI 를 "안 깔림" 에 `warning` 으로,
 *  시작해 보는 중인 하네스를 `unknown` 으로 싣고, 서버는 어느 계정인지 확인하기 전을 `account_unverified` 로 싣는다. 그것을 그대로 읽으면 멀쩡한 CLI 가 이어지지 않은 것으로 보인다. 도는 턴을 기다리는 스위치는 `Waiting` 이다 */
export function engineSettling(engine) {
  const inst = isObj(engine?.instance) ? engine.instance : null
  if (engine?.useInChat !== true || !inst || typeof inst.pendingEnabled === 'boolean') return false
  if (engine.refusal) return engine.refusal.code === 'account_unverified'
  return engine.enabled === true && (inst.enabled === false || ['disabled', 'unknown'].includes(inst.status) || (inst.installed === false && inst.status === 'warning'))
}

/** 깔렸고 로그인이나 키도 있는데 Chat 이 스스로 시작해 보니 되지 않은 까닭(D880) - 없으면 빈 글. 다른 거절이 있는 편은 그 거절이 말하고, 꺼진 편과 아직 확인하는 편에는 말하지 않는다 */
export function startProblem({ agent, engine } = {}) {
  if (agent?.refusal || engine?.enabled !== true || engineSettling(engine) || !['warning', 'error'].includes(engine.instance?.status)) return ''
  return engine.instance.message || `${engine.name} didn't start`
}

/** Chat 이 그 에이전트를 지금 쓸 수 있는가 `{works, why}` - 쓸 수 없는데 까닭도 없으면 아직 확인하는 중이다 */
export function chatStarts(data, agentId) {
  const { agent, engine } = chatEngineOf(data, agentId) || {}
  const why = startProblem({ agent, engine })
  return { works: !why && !agent?.refusal && engine?.enabled === true && engine.instance?.status === 'ready' && !engineSettling(engine), why }
}

/** 상태 낱말 `{word, tone, title}` - tone 은 StateWord 의 tone(ok · live · warn · err · unknown) 이다. 엔진 문장(`message`)은 메일이 없을 때만 툴팁에 둔다 */
export function engineStateWord(engine, { state: given = 'ready', runningKnown = true } = {}, refusal = engine?.refusal) {
  const setup = chatSetupProblem(engine, refusal)
  if (setup) return { word: setup.word, tone: setup.tone, title: setup.title }
  const state = typeof given === 'string' ? given : (isObj(given) && typeof given.state === 'string' ? given.state : 'unknown')
  if (state === 'unreachable' || state === 'not_configured') return { word: "Can't reach Chat", tone: 'unknown', title: 'Chat is not running, so its status is not known' }
  if (state !== 'ready') return { word: 'Not checked yet', tone: 'unknown', title: '' }
  const inst = isObj(engine?.instance) ? engine.instance : null
  if (!inst) return { word: 'Not in this Chat', tone: 'unknown', title: 'This Chat build has no engine for this agent' }
  if (typeof inst.pendingEnabled === 'boolean') {
    return { word: 'Waiting', tone: 'warn', title: inst.pendingEnabled ? 'Turns on in Chat after the running turn ends' : 'Turns off in Chat after the running turn ends' }
  }
  if (!runningKnown) return { word: 'Waiting', tone: 'warn', title: 'Chat applies changes once it can read its running turns' }
  if (inst.running) return { word: 'Working', tone: 'live', title: 'A turn is running in Chat' }
  if (engineSettling(engine)) return { word: 'Not checked yet', tone: 'unknown', title: '' }
  if (!engine.enabled) return engine.useInChat === true
    ? { word: 'Unavailable in Chat', tone: 'warn', title: '' }
    : { word: 'Off in Chat', tone: 'unknown', title: '' }
  if (!inst.installed) return { word: 'Not installed', tone: 'warn', title: safeTitleText(inst.message) }
  if (inst.auth === 'unauthenticated') return { word: 'Signed out', tone: 'warn', title: safeTitleText(inst.message) }
  if (inst.status === 'error') return { word: "Can't connect", tone: 'err', title: safeTitleText(inst.message) }
  if (inst.status === 'warning') return { word: 'Needs attention', tone: 'warn', title: safeTitleText(inst.message) }
  if (inst.status === 'unknown') return { word: 'Not checked yet', tone: 'unknown', title: '' }
  return { word: 'Ready', tone: 'ok', title: [authTag(inst), safeTitleText(inst.version)].filter(Boolean).join(' · ') }
}

/** 엔진이 알린 계정 꼬리표(`ChatGPT Plus` · `Claude Max`) - 드라이버가 계정 메일을 실으면 비운다(D703). 줄의 메타 · 툴팁은 바깥 표면이다 */
export const authTag = (inst) => (isObj(inst) ? safeTitleText(inst.authLabel) : '')

/** `Use in Chat` 스위치를 바꿀 수 있는가 `{locked, why}` - 로스터 에이전트가 꺼졌거나 엔진이 돌릴 수 없으면 켜기를 막는다(끄기는 늘 된다) */
export function switchState(row) {
  if (!row?.engine) return { locked: true, why: row?.agent?.refusal?.message || 'This Chat build has no engine for this agent' }
  const on = row.engine.useInChat === true
  if (!on && row.agent && row.agent.live === false) return { locked: true, why: row.agent.refusal?.message || 'Turn this agent on in Agent Hub first' }
  return { locked: false, why: '' }
}

/** 로그인의 길 - `chat` 이면 엔진의 설정 화면이 로그인하고(Antigravity · 관리형 Codex · 레지스트리 agent), `terminal` 이면 Agent Hub 의 터미널 로그인이다 */
export function signInPath(engine, { terminal = false } = {}) {
  if (engine?.instance?.signInInChat === true) return 'chat'
  return terminal ? 'terminal' : 'own'
}
