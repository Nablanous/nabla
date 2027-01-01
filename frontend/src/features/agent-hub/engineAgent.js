// Agent Hub 의 채팅 엔진 칸(D648) - 순수 판정 모듈이다(React · api.js 를 부르지 않는다).
//   · 에이전트 상세의 Engine 구역 - 엔진 목록(`GET /api/engine/agents`, 포크 계약 `docs/nabla/interface.md` 4.1 의 줄)에서 그 에이전트의 줄을 찾고,
//     엔진에서 못 도는 까닭(`refusal`)을 화면 글로 고른다. 목록에는 특화 에이전트만 실린다 - 기본 에이전트는 엔진이 자기 provider 로 고른다(그래서 구역이 없다).
//   · Agent Hub 의 New agent 창(NewAgentDialog.jsx) - 기반 에이전트 · 모델 후보, 막는 까닭, 보낼 본문(`POST /api/engine/agents`).
// 어느 에이전트가 특화인지는 서버(`roster.agent_class`)가 정하고 여기서 다시 짓지 않는다: 엔진 목록에 실린 줄과 로스터 응답의 `agent_class`(D705)가 그것을 싣는다.
import { LEVELS } from '../../lib/chatPermission.js'
import { agentOuterName, BASE_DRIVER_NAME, baseName, statusWord } from '../../lib/agentCard.js'
import { isStudioForm } from '../../lib/agentDetail.js'
import { splitEffortSuffix } from '../../lib/chatModel.js'
import { displayName, fmtResetTime, friendlyModelLabel } from '../../lib/format.js'
import { submodelChoices } from '../../lib/nodeFamily.js'
import { CHAT_PERMISSIONS } from '../../lib/routinesCopy.js'

const ANTIGRAVITY = 'antigravity'
const DEEPSEEK = 'dsh'
// 기반이 될 수 있는 하네스 표의 행 id(서버 `backend/chat_engine.py` 의 `DRIVERS` · `HARNESS_BASE_DRIVERS`, `backend/chat_harness_agents.py` 의 하네스)
export const BASE_HARNESSES = ['claude', 'codex', ANTIGRAVITY, DEEPSEEK]
// 사람이 고르지 않으면 맨 앞의 기반이 골라진다 - 앱도 읽기 전용 권한도 없는 Antigravity(D847)와 쓴 만큼 사람의 키로 값을 치르는 DeepSeek(D880)은 그 자리에 서지 않게 뒤에 둔다
const LAST = [ANTIGRAVITY, DEEPSEEK]
// 채팅 엔진이 기본 instance 로 돌릴 수 있는 하네스 id(서버 `backend/chat_engines.py` 의 기본 드라이버와 Nabla 가 띄우는 하네스)
export const CHAT_ENGINE_HARNESSES = ['claude', 'codex', 'opencode', 'antigravity', 'agy', DEEPSEEK]
// System prompt(soul) 상한 - 계약 4.2 의 soul 상한이고 에이전트 상세의 System prompt 칸(서버 `agent_prompts`)과 같은 8,000자다
export const SOUL_LIMIT = 8000
// 이름 · 설명 상한 - 만들기 라우트(`backend/chat_engine.py` 의 `create_agent`)가 재는 값과 같다(이름 한 줄 80자, 설명 한 줄 300자)
export const NAME_LIMIT = 80
export const DESCRIPTION_LIMIT = 300
// 권한 상한의 칸 - 러너의 네 단(가장 좁은 것부터)이고 이름은 Chat 입력창의 권한 칸과 같다. 새 에이전트는 Plan 에서 시작한다
export const CEILINGS = LEVELS
export const DEFAULT_CEILING = 'plan'
// 고치고 실행할 때마다 묻는 상한 - 읽기 전용을 지키지 못하는 Antigravity(서버 `read_only_refusal`)에서는 이것이 가장 좁다
const ASKS = 'ask'
const HARNESS_CEILINGS = [ASKS, 'edits', 'full']
const CEILING_NAME = { research: 'Read-only', ...CHAT_PERMISSIONS }
const PERMISSION_WORDS = { ...CEILING_NAME, unenforced: 'Set by the agent itself' }

/** 권한 키 → 화면의 낱말. 모르는 키는 '' */
export const permissionWord = (key) => (typeof key === 'string' && Object.hasOwn(PERMISSION_WORDS, key) ? PERMISSION_WORDS[key] : '')

/** 그 하네스(드라이버)에서 고를 수 있는 상한 - 화면의 칸 `[{value, label}]`, 좁은 것부터 */
export const ceilingsOn = (harness) => (harness === ANTIGRAVITY ? HARNESS_CEILINGS : CEILINGS).map((value) => ({ value, label: CEILING_NAME[value] }))
/** 새 에이전트가 시작하는 상한 */
export const firstCeiling = (harness) => (harness === ANTIGRAVITY ? ASKS : DEFAULT_CEILING)
/** 고른 상한 → 서버가 받는 칸 */
export const ceilingFields = (ceiling) => (ceiling === ASKS ? { permissionCeiling: 'edits', runtimeModeCeiling: 'approval-required' } : { permissionCeiling: ceiling })
/** 엔진 목록의 줄 → 그 상한의 칸. 모르면 '' */
export const ceilingOf = (row) => (row.permissionCeiling === 'edits' && row.runtimeModeCeiling === 'approval-required' ? ASKS
  : LEVELS.includes(row.permissionCeiling) ? row.permissionCeiling : '')

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const textOf = (v) => (typeof v === 'string' ? v.trim() : isObj(v) && typeof v.message === 'string' ? v.message.trim() : '')

/** 엔진 목록에서 그 에이전트의 줄 - 없으면 null(기본 에이전트 · 목록을 못 읽은 판) */
export const engineRowOf = (agents, id) => (Array.isArray(agents) ? agents.find((a) => isObj(a) && a.agentId === id) || null : null)
/** 팀의 리더와 대화하는 줄 */
export const engineTeamRowOf = (agents, teamId) => (Array.isArray(agents) ? agents.find((a) => isObj(a) && a.teamId === teamId) || null : null)

// 가장 넓은 권한 - Nabla 의 상한(`permissionCeiling` - plan · research · edits · full, Agent Hub 의 목록 `owner_listing` 이 더한다)을 Chat 입력창의 권한 칸 이름으로
// 읽는다(lib/chatPermission.js). 그 칸이 없는 옛 답은 엔진의 상한(계약 4.1 `runtimeModeCeiling`)으로 읽되, approval-required 는 서버(`chat_engine.CEILING_MODES`)가
// plan · research 둘을 함께 보내는 값이라(그 둘의 Claude 에이전트는 편집 · 셸 도구가 아예 빠진다) "모든 동작을 묻는다" 로 읽으면 실제보다 넓게 말한다 - 그 줄은 뺀다.
// 저장된 상한과 켜짐은 서버가 알려 준다
const CEILING_PERMISSION = { 'auto-accept-edits': 'edits', 'full-access': 'full' }

/** 상세의 Engine 구역이 스위치 아래에 보이는 사실 줄 `[{ key, label, value }]` - 기반 · 모델 · 가장 넓은 권한. 모르는 값의 줄은 빠진다. `computer` 는 로컬 모델이 지금 도는 컴퓨터다 */
export function engineFacts(row, computer = '') {
  if (!isObj(row)) return []
  const base = computer || baseName(row)
  const model = typeof row.modelLabel === 'string' && row.modelLabel
    ? row.modelLabel
    : typeof row.model === 'string' && row.model ? friendlyModelLabel(null, row.model) : base ? `${base}'s default` : ''
  const ceiling = CEILING_NAME[row.runtimeModeCeiling === 'auto' ? 'auto'
    : ceilingOf(row) || (row.permissionCeiling == null ? CEILING_PERMISSION[row.runtimeModeCeiling] : '')]
  return [
    base && { key: 'base', label: row.baseDriver === 'localModel' ? 'Runs on' : 'Built on', value: base },
    model && { key: 'model', label: 'Model', value: model },
    ceiling && { key: 'ceiling', label: 'Highest permission', value: ceiling },
  ].filter(Boolean)
}

/** 엔진 목록의 덧말(`eligibility.notes` - 예산에 들지 못해 빠진 스킬 · 모델이 모르는 강도) - 글 줄의 목록 */
export function eligibilityNotes(row) {
  const notes = isObj(row?.eligibility) && Array.isArray(row.eligibility.notes) ? row.eligibility.notes : []
  return notes.map(textOf).filter(Boolean)
}

/** 목록의 `eligibility`(Agent Hub 를 위한 설명) - 글 · `{message}` · 그 목록 · `{reasons: [...]}` 어느 꼴이든 글 줄로 */
export function eligibilityLines(row) {
  const e = row?.eligibility
  const items = Array.isArray(e) ? e : isObj(e) ? (Array.isArray(e.reasons) ? e.reasons : [e]) : typeof e === 'string' ? [e] : []
  return items.map(textOf).filter(Boolean)
}

// 서버가 글을 주지 않았을 때의 까닭 - 구현 낱말 없이 짧게
const FALLBACK = {
  isolated_harness: 'Runs isolated, so the chat cannot use it',
  unsupported_base: 'The chat runs agents built on Claude Code, Codex, Antigravity or DeepSeek',
  disabled: 'This agent is turned off',
}

/**
 * 엔진에서 못 도는 까닭 `{code, message, blocking}` 또는 null. `blocking` 이면 두 스위치의 켜기를 막는다(끄기는 늘 된다 - `switchLocked`) - 스위치로 풀 수 없는
 * 까닭(격리 · 지원하지 않는 기반 · 모델 · 계정 …)이다.
 * 서버가 `eligibility.eligible` 로 그것을 말하면 그 값이고(거짓 = 켜기로 풀리지 않는다, 켜기는 409), 없으면 코드로 가른다 - `disabled` 만 막지 않는다.
 * `disabled` 는 꺼져 있다는 말이라(Use in chat 이 꺼졌거나 로스터에서 꺼졌다) 꺼진 줄에서는 스위치가 이미 말하므로 글을 보이지 않는다(`shown`).
 */
export function refusalOf(row) {
  const r = row?.refusal
  if (!isObj(r)) return null
  const code = typeof r.code === 'string' ? r.code : ''
  const message = textOf(r) || eligibilityLines(row)[0] || FALLBACK[code] || 'The chat cannot use this agent'
  const eligible = row?.eligibility?.eligible
  const blocking = typeof eligible === 'boolean' ? !eligible : code !== 'disabled'
  return { code, message, blocking, shown: blocking || row.enabled === true }
}

/**
 * 에이전트 상세의 `Chat` - 채팅 엔진이 이 에이전트를 지금 돌리는가. `{open, reason, detail}`
 *   status  엔진 상태 읽기 `{phase, status}`(engineStatus.js 의 `useEngineStatus`)
 *   list    엔진 목록 읽기 `{phase, agents}`(`useEngineAgents`)
 * `open` 이면 단추가 서고 엔진에서 그 에이전트를 연다 - 엔진 목록의 줄이 `eligibility.inChat` 으로 Agent 선택기에 있다고 말할 때만이다(그 칸이 없는 옛 답은
 * Use in chat 이 켜졌고 거절이 없을 때). 아니면 단추 대신 짧은 까닭(`reason`)이고 `detail` 은 서버의 글(툴팁)이다. 읽는 중에는 단추도 글도 없다(빈 `reason`).
 * 목록에 없는 에이전트는 Nabla 가 열어 줄 수 없다. 그 가운데 엔진이 자기 모델로 돌리는 기본 에이전트(`roster` - 로스터의 그 줄이 `basicInChat` 을 지난다:
 * 켜진 Claude Code · Codex CLI 에이전트, 서버 `chat_engine.basic_target` 이 엔진의 기본 instance 로 보내는 것과 같은 조건)만 그 길을 말한다(D662 4 가 D657 7 의
 * `Chat opens specialized agents only` 를 고쳤다 - 엔진은 그 에이전트를 돌리는데 못 돌리는 것처럼 읽혔다). 툴팁은 그 길이 이 화면의 System prompt · 스킬 없이
 * 돈다는 것이다(엔진의 기본 instance 에는 Nabla 의 오버레이가 없다). Studio 의 폼이 지은 편은 제 명령줄로 돌아 그 고르개에 없다(서버 `chat_engines.engine_driver`) - 어디서 도는지를
 * 말한다. 그 밖(API 에이전트 · Kimi · Antigravity 같은 다른 CLI · 꺼진 에이전트)은 엔진에 그 길이 없으므로
 * `Chat doesn't run this agent` 이고 툴팁이 엔진이 돌리는 것을 말한다.
 */
export function chatEntry(status, list, agentId, roster = null, chatRow = null) {
  const none = { open: false, reason: '', detail: '' }
  if (!status || status.phase === 'idle' || status.phase === 'loading') return none
  const configured = status.phase === 'ready' && isObj(status.status) && status.status.configured === true
  if (!configured) return { ...none, reason: "Chat isn't set up yet" }
  if (list?.phase === 'failed') return { ...none, reason: "Couldn't check this agent in Chat" }
  const row = engineRowOf(list?.agents, agentId)
  if (!row) {
    if (list?.phase !== 'ready') return none
    if (isStudioForm(roster)) return { ...none, reason: 'Works in teams and Routines', detail: "Chat can't use the instructions and tools you set in Studio." }
    return basicInChat(roster, chatRow)
      ? { ...none, reason: "Pick it in Chat's model picker", detail: 'Chat runs it as one of its own models, without the system prompt and skills set here.' }
      : { ...none, reason: "Chat doesn't run this agent", detail: 'Turn on a supported Chat engine for this agent, or use it in a team.' }
  }
  const inChat = isObj(row.eligibility) && typeof row.eligibility.inChat === 'boolean' ? row.eligibility.inChat : row.enabled === true && !isObj(row.refusal)
  if (inChat) return { open: true, reason: '', detail: '' }
  const refusal = refusalOf(row)
  if (row.enabled !== true && !refusal?.blocking) return { ...none, reason: 'Turn on Use in chat to chat with it' }
  return { ...none, reason: "Chat can't run this agent", detail: refusal?.message || '' }
}

/** 엔진이 자기 모델 고르개로 돌리는 기본 에이전트인가 - 엔진 드라이버가 연결됐거나(`chatRow.engine`) 기본 채팅 엔진 하네스(`CHAT_ENGINE_HARNESSES`)다.
 *  격리 하네스는 서버만 가른다(`basic_target` 의 `isolated_harness`) - 이 판정은 그것을 모른다 */
export const basicInChat = (roster, chatRow = null) =>
  (isObj(chatRow?.engine) && chatRow.agent?.live !== false)
  || (isObj(roster) && roster.runtime === 'cli' && CHAT_ENGINE_HARNESSES.includes(roster.harness_id) && roster.enabled !== false)

/** 스위치 하나가 막혔는가 - 끄기는 늘 된다(서버는 끄기를 거절하지 않는다). 켜기는 스위치로 풀 수 없는 까닭(`refusalOf` 의 `blocking`)이 있으면 막힌다 */
export const switchLocked = (refusal, on) => Boolean(refusal?.blocking) && on !== true

/** 새 에이전트의 기반 후보 - 이 PC 의 켜진 기본 에이전트(D173 계정 포함), 로스터 순서이고 `LAST` 의 둘이 마지막이다. 엔진 목록에 실린 줄(특화)과 설치가 안 됐다고 잰 것은 뺀다 */
export function baseAgentChoices(roster, engineAgents = [], statuses = {}) {
  const special = new Set((Array.isArray(engineAgents) ? engineAgents : []).filter(isObj).map((a) => a.agentId))
  return (Array.isArray(roster) ? roster : []).filter((a) => isObj(a) && typeof a.id === 'string' && a.runtime === 'cli'
    && BASE_HARNESSES.includes(a.harness_id) && a.enabled !== false && !special.has(a.id) && statuses?.[a.id]?.installed !== false)
    .sort((a, b) => LAST.indexOf(a.harness_id) - LAST.indexOf(b.harness_id))
}

/** Chat 에서 사람만 일을 시킬 수 있는 하네스인가(엔진 목록의 `connectable` 이 말한다) - 그것으로 지은 에이전트에는 다른 에이전트와 Chat 의 팀장이 일을 넘기지 못한다(D880) */
export const personOnly = (connectable, harness) => connectable.some((row) => row.id === harness && row.personOnly === true)

/** 기반이 준비됐는가 - 막힌 것(설치 안 됨 · 로그아웃)이 없으면 고를 수 있다. 상태를 아직 모르면 고를 수 있다(서버가 쓸 때 다시 잰다) */
export const readyBase = (status) => status?.installed !== false && status?.logged_in !== false && status?.uniqueness_verified !== false && !status?.duplicate_of

/** 공급자 이름 뒤의 상태 낱말 - 손볼 것이 있을 때만 붙는다(준비된 공급자는 이름뿐이다) */
export const stateWord = (status) => { const s = statusWord(status); return s.tone === 'ok' ? '' : s.word }
/** 본인의 다른 컴퓨터의 공급자 이름 뒤의 낱말(D886) - 그 컴퓨터는 로그인이 풀렸는지만 말한다. DeepSeek 은 로그인이 아니라 키다 */
export const wordThere = (base, status) => (status?.logged_in !== false ? '' : base.harness_id === DEEPSEEK ? 'Key missing' : 'Signed out')
export const baseLabel = (b, word) => (word ? `${displayName(b.name) || b.id} · ${word}` : displayName(b.name) || b.id)

/** 에이전트가 도는 계정과 옮길 수 있는 계정(D848) `[{ id, label, ready }]` - 지금 것이 맨 앞이다. 옮길 수 없는 편(내장 · 이 PC 의 모델 · Studio 가 지은 편, 서버
 *  `agent_moves.movable`)이거나 갈 곳이 없으면 빈 목록이다 */
export function providerChoices(agent, row, roster, engineAgents, statuses = {}) {
  if (!row?.baseAgentId || row.builtIn || row.baseDriver === 'localModel' || agent?.source !== 'user' || agent.agent_class !== 'custom' || agent.schema === 2) return []
  const others = baseAgentChoices(roster, engineAgents, statuses).filter((base) => base.id !== row.baseAgentId)
  if (!others.length) return []
  const here = roster.find((base) => base?.id === row.baseAgentId) || { id: row.baseAgentId, name: row.baseAgentName }
  return [here, ...others].map(({ id, name }) => ({ id, ready: readyBase(statuses[id]), label: baseLabel({ id, name: agentOuterName(displayName(name), id) }, stateWord(statuses[id])) }))
}

/** 제 구독이 한도에 닿아 다른 구독으로 도는 동안의 한 줄(D849, 서버 `chat_next_plan`) - 제 계정으로 도는 편은 ''. 위의 칸은 그동안에도 제 계정과 제 모델이다 */
export function standInLine(row) {
  const to = row?.standIn
  if (!isObj(to)) return ''
  const model = to.model ? ` with ${friendlyModelLabel(null, to.model)}` : ''
  const until = fmtResetTime(to.until)
  return `Its plan is at the limit, so it runs on ${agentOuterName(to.name, BASE_DRIVER_NAME[to.baseDriver] || '')}${model}${until ? ` until ${until}` : ' for now'}.`
}

/** 그 기반의 모델 후보 - 카탈로그 행(`/api/registry/models` 의 줄)의 서브모델. 행이 없으면 빈 목록(기반의 기본 모델로 돈다) */
export function modelChoicesFor(models, base) {
  const entry = (Array.isArray(models) ? models : []).find((m) => isObj(m) && m.id === base?.engine?.model_id) || null
  return { entry, choices: entry ? submodelChoices(entry) : [] }
}

/** 채팅 엔진이 그 모델을 부르는 이름. id 의 표(`submodel_ids`)를 둔 목록(Antigravity)은 강도를 뗀 id 이고(서버 `chat_harness_agents` 와 한 규칙), 표에 없는 모델은 엔진에
 *  말할 수 없어 '' 다. 그 밖의 목록은 이름이 곧 id 다 */
export function chatModelId(entry, name) {
  if (!isObj(entry?.submodel_ids)) return name
  const full = entry.submodel_variants?.[name]?.[0] || name
  const id = entry.submodel_ids[full] || ''
  const effort = splitEffortSuffix(full)[1]
  return effort && id.endsWith(`-${effort}`) ? id.slice(0, -effort.length - 1) : id
}

/** 창의 칸 → 막는 까닭(없으면 '') - 이름 · 기반(이 PC 의 모델로 만들면 `localModel`, D768) · 지시문의 길이(지시문은 고를 수 있다 - 서버가 빈 글을 받는다, D699 2) · 스킬 수 · 권한 칸 */
export function formProblem(f, bases = [], maxSkills = 3) {
  if (!String(f?.name || '').trim()) return 'Give the agent a name'
  if (f.localModel === '') return 'Choose a model'
  if (!f.localModel && !bases.some((b) => b.id === f.baseAgent)) return 'Pick a base agent'
  if (String(f.name).trim().length > NAME_LIMIT) return `Keep the name within ${NAME_LIMIT} characters`
  if (String(f.soul || '').length > SOUL_LIMIT) return `Keep the instructions within ${SOUL_LIMIT.toLocaleString('en-US')} characters`
  if (String(f.description || '').length > DESCRIPTION_LIMIT) return `Keep the description within ${DESCRIPTION_LIMIT} characters`
  if ((f.skills || []).length > maxSkills) return `At most ${maxSkills} skills`
  if (!ceilingsOn(bases.find((b) => b.id === f.baseAgent)?.harness_id).some(({ value }) => value === f.ceiling)) return 'Pick the highest permission'
  return ''
}

/** 고친 칸이 있는가 - 닫기 전에 묻고 창을 닫을 때 잃는 것이 있다고 적는다(D492). 기반은 처음 고른 값이 있어 셈하지 않는다 */
export const formDirty = (f) => Boolean(String(f?.name || '').trim() || String(f?.description || '').trim() || String(f?.soul || '').trim()
  || (f?.skills || []).length || (f?.mcp || []).length || f?.model || f?.effort || f?.picture || (f?.ceiling && f.ceiling !== DEFAULT_CEILING))

/** `POST /api/engine/agents` 의 본문 - 계약 5절의 표에 없는 길이라 꼴은 서버가 정하고, 서버
 *  (`backend/chat_engine.py` 의 `create_agent`)는 모르는 칸을 거절한다. 지시문은 `instructions` 로 간다(서버가 soul 파일로 쓰고, 비면 soul 이 없다 - D699 2). `model` 은 카탈로그의
 *  서브모델 이름이거나 null(기반의 기본), `skills` 는 저장소 스킬 파일 이름(`harness.skills` 와 같은 꼴). 이 PC 의 모델로 만들면 기반과 모델 대신 그 모델의 이름표
 *  `localModel` 이 간다(D768) */
export function specializedBody(f) {
  const mcp = Array.isArray(f.mcp) ? f.mcp.filter((x) => typeof x === 'string' && x.trim()) : []
  return {
    name: String(f.name || '').trim(),
    description: String(f.description || '').trim(),
    ...(f.localModel ? { localModel: f.localModel } : { baseAgent: f.baseAgent, model: f.model || null }),
    ...(f.effort ? { effort: f.effort } : {}),
    instructions: String(f.soul || '').trim(),
    skills: [...(f.skills || [])],
    ...(mcp.length ? { mcp } : {}),
    ...ceilingFields(f.ceiling),
    ...(f.face?.icon ? { profileIcon: f.face.icon, profileColor: f.face.color, profileHead: f.face.head } : {}),
  }
}

/** 만들기 응답 → 새 에이전트의 id(로스터 id). 줄 그대로(`agentId`) · `{agent: 줄}` · `{id}` 어느 꼴이든 */
export function createdId(out) {
  const row = isObj(out?.agent) ? out.agent : out
  if (!isObj(row)) return null
  const id = row.agentId ?? row.id
  return typeof id === 'string' && id ? id : null
}
