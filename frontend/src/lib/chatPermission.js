// Chat 입력창의 권한 모드(D520) — 여섯 칸의 이름 · 설명, 그리고 고른 칸이 지금 상대에서 돌 수 있는가를 메뉴 · 알약 · 보내기 막힘으로 옮긴다.
// 순수 ESM 이다(React 없음) — tests/surface/test_chat_permission_logic.py 가 node 로 불러 잰다.
//
// **판정은 서버가 한다.** 로스터 응답의 `chat_permissions`(`backend/chat_permissions.py` — `{default, modes: {칸: {available, enforcement, note, resume?}}}`)가
// 그 에이전트가 그 칸을 진짜로 거는지(enforced · partial)를 이미 말한다. 여기는 그것을 읽기만 하고 같은 규칙을 다시 짓지 않는다.
// 판정 칸이 없으면(옛 서버 · 계산 실패) 고르기를 막는다 — 걸리는지 모르는 모드를 걸린다고 보이지 않는다.
//
// 값: `approve`(Approve everything — 이 턴의 모든 행동이 사람 승인을 기다린다, 요청의 `approval: "all"`) · 러너의 네 단(`research` · `plan` · `edits` · `full`,
// 요청의 `permission`) · `agent`(그 에이전트 자기 설정 — 단도 승인도 싣지 않고 `strict_permission` 만 싣는다). null 은 아직 고르지 않은 것이고 그 에이전트가
// 거는 **가장 좁은 칸**으로 선다(owner 결정 2026-10-29 — 새 대화의 기본은 Approve everything 이고, 그것을 못 거는 에이전트는 걸 수 있는 가장 좁은 칸이다.
// 아무것도 못 거는 에이전트는 막힌다 — 자기 설정 칸도 서버 판정(`modes.agent`)이 막는다, PR #285 5차 리뷰). Del(설계 어시스턴트)은 늘 Plan 으로 설계한다
// (서버가 고정한다) — 고르기가 없고 요청에도 싣지 않는다.

const text = (v) => (typeof v === 'string' ? v : '')
const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)

/** 메뉴의 칸 — 화면 순서(가장 좁은 것부터, 자기 설정은 끝). 이름은 서버의 까닭 문구가 칸을 부르는 이름과 같다(`backend/chat_permissions.py` 의 `LABELS`). */
export const MODES = [
  { value: 'approve', label: 'Approve everything', hint: 'Asks you before every action the agent takes.' },
  { value: 'research', label: 'Read-only', hint: 'Reads and answers. Changes nothing and stays off the web.' },
  { value: 'plan', label: 'Plan', hint: 'Reads and replies with a plan. Changes nothing.' },
  { value: 'edits', label: 'Auto-edit', hint: 'Edits files without asking. Other actions stay limited.' },
  { value: 'full', label: 'Full access', hint: 'Edits files and runs commands without asking.' },
  { value: 'agent', label: "Agent's own settings", hint: 'Runs with the settings the agent already has.' },
]

/** 서버가 판정하는 칸 — 가장 좁은 것부터. 새 대화의 기본은 이 순서에서 그 에이전트가 거는 첫 칸이다(`defaultMode`) */
export const NARROWEST_FIRST = ['approve', 'research', 'plan', 'edits', 'full']

/** 요청의 `permission` 으로 가는 단 — 러너의 권한 축 그대로 */
export const LEVELS = ['research', 'plan', 'edits', 'full']

const VALUES = MODES.map((m) => m.value)

/** 저장된 값 → 칸의 값. 모르는 값 · 빈 값은 null(아직 고르지 않았다 — 가장 좁은 칸으로 선다)이다 — 서버의 `sessions.sanitize_doc` 과 같은 규칙이다. */
export const normalizePermission = (value) => (VALUES.includes(value) ? value : null)

/** 칸의 이름 */
export const permissionLabel = (value) => MODES.find((m) => m.value === value)?.label || ''

const agentName = (agent) => text(agent?.name) || text(agent?.id) || 'this agent'

const UNCHECKED = "Nabla couldn't check this mode for this agent."

/** 한 칸의 판정 — 서버 칸이 없거나 꼴이 틀리면 고를 수 없다(`UNCHECKED`). 자기 설정 칸(`agent`)도 서버가 판정한다(`chat_permissions.own_settings` — 다섯 칸 가운데
 *  하나라도 걸거나 제한할 행동이 없을 때만 열린다). */
function judged(agent, value) {
  const info = agent?.chat_permissions?.modes?.[value]
  if (!isObj(info)) return { available: false, partial: false, note: UNCHECKED }
  const available = info.available === true
  return { available, partial: available && info.enforcement === 'partial', note: text(info.note) || (available ? '' : UNCHECKED) }
}

/** 고르지 않은 대화가 서는 칸 — 서버가 낸 `chat_permissions.default_mode`(그 에이전트가 거는 가장 좁은 칸, 하나도 못 걸면 행동이 없는 에이전트는 `agent`,
 *  그 밖은 막힌 채의 `approve`, `backend/chat_permissions.default_mode`). 판정이 있는데 그 칸이 없으면(옛 응답) 여기서 같은 순서로 고른다. 판정이 아예 없으면
 *  (계산 실패 · 옛 서버) 무엇을 거는지 모르니 막힌 `approve` 로 서고 어떤 칸도 고를 수 없다. Del 은 null. */
export function defaultMode(agent) {
  if (isObj(agent) && agent.platform_agent) return null
  const info = agent?.chat_permissions
  // 판정 칸이 없는 에이전트(옛 서버 · 계산 실패)는 무엇을 거는지 모른다 — 자기 설정으로 세우면 사람이 고르지 않았는데 가장 넓은 쪽으로 돈다. 막힌 가장 좁은
  // 칸으로 서고 보내지 않는다(owner 결정 2026-10-29 — 못 거는 에이전트는 막힌다. 자기 설정 칸도 판정이 없으면 열리지 않는다)
  if (!isObj(info) || !isObj(info.modes)) return 'approve'
  if (VALUES.includes(info.default_mode)) return info.default_mode
  return NARROWEST_FIRST.find((m) => judged(agent, m).available) || 'approve'
}

/** 제한할 행동이 없는 에이전트인가(서버 `chat_permissions._actionless` — 파일도 명령도 못 다루고 노드 MCP 도 없다, MCP 없는 API). 서버는 다섯 칸을 하나도 못 걸 때
 *  자기 설정 칸(`agent`)을 제한할 행동이 없을 때만 연다(`chat_permissions.own_settings`) — 그래서 다섯 칸이 모두 닫히고 자기 설정 칸이 열린 판정이 곧 그 뜻이다.
 *  판정이 없거나 꼴이 틀리면(옛 서버 · 계산 실패) 행동이 있다고 본다 — 모르는 것을 "없다" 로 읽지 않는다. 입력창은 이런 상대에게 권한 알약을 세우지 않는다
 *  (lib/chatComposer.js 의 `chatControls`, D577). */
export function nothingToLimit(agent) {
  const modes = agent?.chat_permissions?.modes
  if (!isObj(modes)) return false
  return NARROWEST_FIRST.every((m) => isObj(modes[m]) && modes[m].available !== true) && isObj(modes.agent) && modes.agent.available === true
}

/** 이 대화가 지금 쓰는 칸 — 고른 칸, 아니면 그 에이전트의 기본(`defaultMode`). 제한할 행동이 없는 에이전트는 무엇이 골라져 있든 자기 설정이다 — 입력창에 바꿀
 *  알약이 없으므로(D577) 다른 상대에서 고른 칸이나 옛 대화의 칸이 남아 보내기를 막게 두지 않는다. 그 에이전트에게는 넓힐 행동이 없어 소리 없는 확대가 아니고,
 *  고른 값은 대화에 그대로 남아 상대를 다시 바꾸면 돌아온다. */
export function effectiveMode(agent, value) {
  if (nothingToLimit(agent)) return 'agent'
  return normalizePermission(value) || defaultMode(agent)
}

/** `agent` 칸의 설명 — 요청에 아무것도 싣지 않을 때 그 에이전트가 무엇으로 도는가. 서버가 낸 단(`chat_permissions.default`)이 고를 수 있는 칸이면 그 이름,
 *  아니면(외부 명령 · API · 모름) 그 에이전트 자기 설정이다. */
export function agentHint(agent) {
  const level = agent?.chat_permissions?.default
  if (LEVELS.includes(level) && judged(agent, level).available) return `Runs with the agent's own settings, like ${permissionLabel(level)}.`
  return 'Runs with the settings the agent already has.'
}

/** 지금 칸으로 보낼 수 있는가 — `{ blocked, reason }`. Del 은 막지 않는다(싣지 않는다). 고를 수 없는 칸이 남아 있으면(상대를 바꿨다 · 옛 대화를 열었다 ·
 *  그 에이전트는 기본 칸도 못 건다 · 어떤 모드도 못 걸어 자기 설정도 막혔다) 막는다 — 그 자리에서 다른 칸으로 바꿔 보내지 않는다(소리 없는 확대 금지). 까닭은
 *  툴팁 한 줄이다. */
export function permissionBlock(agent, value) {
  if (!isObj(agent) || agent.platform_agent) return { blocked: false, reason: '' }
  const mode = effectiveMode(agent, value)
  if (judged(agent, mode).available) return { blocked: false, reason: '' }
  // 고를 수 있는 칸이 하나도 없으면(어떤 모드도 못 거는 에이전트 · 판정 없음) 다른 칸을 고르라는 말은 막다른 길이다 — Chat 에서 못 돈다고 말한다
  if (MODES.every((m) => !judged(agent, m.value).available)) {
    return { blocked: true, reason: `Nabla can't enforce any permission mode for ${agentName(agent)}, so it can't run in Chat.` }
  }
  return { blocked: true, reason: `${permissionLabel(mode)} isn't available for ${agentName(agent)}. Pick another permission.` }
}

/** 요청에 얹을 칸 — Del · 막힌 칸은 아무것도 싣지 않는다(`{}`). Approve everything 은 `approval: "all"`(서버가 늘 다시 잰다), 단은 `permission` 과
 *  `strict_permission` 을 같이 실어 서버가 시작 직전에 다시 재게 한다(`chat_permissions.enforce` — 이 화면의 판정은 로스터 응답의 캐시라 낡을 수 있다). 자기 설정은
 *  `strict_permission` 만 싣는다(`chat_permissions.enforce_own`). */
export function permissionFields(agent, value) {
  if (!isObj(agent) || agent.platform_agent || permissionBlock(agent, value).blocked) return {}
  const mode = effectiveMode(agent, value)
  if (mode === 'approve') return { approval: 'all' }
  if (LEVELS.includes(mode)) return { permission: mode, strict_permission: true }
  // 자기 설정 — 단도 승인도 싣지 않고 엄격하다는 표지만 싣는다. 서버가 그 에이전트가 어떤 칸이라도 거는지 다시 잰다(`chat_permissions.enforce_own`, PR #285 5차 리뷰)
  if (mode === 'agent') return { strict_permission: true }
  return {}
}

/** 지난 대화를 다시 열 때 세울 칸 — 서버 문서의 값(`saved`)과, 그 대화에 마지막으로 줄 선 저장의 표지(`{ seq, permission, settled }`)를 GET 을 보내기 전(`before` —
 *  그때의 사본)과 받은 뒤(`after`)에 견준다. GET 을 보낼 때 그 저장이 아직 끝나지 않았거나(`before.settled` 가 거짓) GET 이 도는 사이 새 저장이 줄 섰으면(`seq` 가
 *  바뀌었다) GET 은 앞 값일 수 있다 — 그때는 마지막으로 줄 선 값이다(PR #285 2차 · 4차 리뷰). 아니면 서버의 값이다(다른 창이 바꿨으면 그것이 맞다). */
export function restoredPermission(saved, before, after) {
  const pendingBefore = isObj(before) && before.settled !== true
  const queuedDuring = isObj(after) && (!isObj(before) || after.seq !== before.seq)
  return normalizePermission(isObj(after) && (pendingBefore || queuedDuring) ? after.permission : saved)
}

/** 이 칸에서 앞 턴의 세션을 이어도 되는가 — 서버가 `resume: false` 라고 한 칸(재개한 세션이 처음 묶인 도구를 지키는 에이전트의 읽기 전용 단 — kimi 상속 모드)은
 *  재개 열쇠를 싣지 않고 앞 대화를 프롬프트로 보낸다. 서버는 그 칸에 열쇠를 실은 엄격한 턴을 거절한다(`chat_permissions.enforce`). `agent` 는 늘 잇는다. */
export function permissionResumes(agent, value) {
  const mode = effectiveMode(agent, value)
  if (!mode || mode === 'agent') return true
  const info = agent?.chat_permissions?.modes?.[mode]
  return !(isObj(info) && info.resume === false)
}

/** 메뉴와 알약 — `{ warning, chip, options }`. Del 이면 null 이다 — 고를 칸도 알약도 없다(Del 의 설계 턴은 늘 Plan 이었고, Nabla 실행기 위의 그 턴은 D651 3단계에 걷혔다).
 *  - `chip` — `{ label, tone, title }`. tone: `default`(고르지 않아 기본 칸으로 섰다) · `picked`(고른 칸이 그대로 걸린다) · `partial`(덜 걸린다 — 경고 점) ·
 *    `blocked`(그 칸을 이 에이전트가 못 건다). title 은 툴팁이다.
 *  - `options` — `[{ value, label, hint, note, disabled, partial, checked }]`. 고를 수 없는 칸은 `disabled` 와 그 까닭(`note`)이고, 고를 수 있는 칸의 `note` 는
 *    덧말이다 — `partial` 이면 그 칸이 덜 걸린다는 경고, 아니면 알아 둘 말(상속 모드의 사용자 설정 따위)이다.
 *  - `warning` — 그 에이전트 전체에 걸린 경고 한 줄(서버의 `chat_permissions.warning`, 없으면 빈 글). 메뉴 맨 위에 선다. */
export function permissionMenu(agent, value) {
  if (isObj(agent) && agent.platform_agent) return null
  const chosen = normalizePermission(value)
  const mode = effectiveMode(agent, value)
  const options = MODES.map((m) => {
    const j = judged(agent, m.value)
    const hint = m.value === 'agent' ? agentHint(agent) : m.hint
    return { value: m.value, label: m.label, hint, note: j.note, disabled: !j.available, partial: j.partial, checked: mode === m.value }
  })
  const label = permissionLabel(mode)
  const j = judged(agent, mode)
  const warning = text(agent?.chat_permissions?.warning)
  if (mode === 'agent' && j.available) {
    return { warning, chip: { label, tone: chosen ? 'picked' : 'default', title: `Permission: ${label}. ${agentHint(agent)}` }, options }
  }
  if (!j.available) {
    return { warning, chip: { label, tone: 'blocked', title: permissionBlock(agent, value).reason }, options }
  }
  // 툴팁은 덧말이 있으면 그것을, 없으면 칸의 설명을 붙인다 — 둘 다 붙이면 툴팁이 너무 길어진다. 고르지 않은 대화는 그것이 기본이라고 말한다
  const hint = MODES.find((m) => m.value === mode)?.hint || ''
  const tone = j.partial ? 'partial' : chosen ? 'picked' : 'default'
  const yolo = !chosen && mode === 'full' && agent?.chat_permissions?.yolo === true
  const why = chosen ? '' : yolo ? ' This agent is set to start chats with Full access.' : ' The narrowest mode this agent can keep.'
  return { warning, chip: { label, tone, title: `Permission: ${label}. ${j.note || hint}${why}` }, options }
}
