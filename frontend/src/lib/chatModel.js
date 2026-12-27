// Chat 의 모델·강도 칩 — 무엇을 보이고, 무엇을 고를 수 있고, 고른 것 중 무엇이 요청에 실리는가를 한 곳에서 판정한다.
// 서버가 턴을 거절한 뒤 붙일 한 마디도 여기서 가른다.
// 순수 ESM 이다(React 없음) — tests/surface/test_chat_model_logic.py 가 node 로 불러 잰다. 화면 조각은
// components/chat/ModelChips.jsx·ModelEffortPopover.jsx, 알약 글 · 세그먼트 규칙은 lib/chatComposer.js, 선택의 저장은 lib/chatPicks.js 다.
//
// 상대가 둘이다.
//   · 로스터 에이전트 — 목록은 카탈로그(`GET /api/registry/models`, 발견·동적 워크플로가 얹힌 행)다. 고른 값은 에이전트마다
//     브라우저에 남는다.
//   · 설계 어시스턴트 Del — 웹 Chat 에는 칩이 없고 턴마다 매니페스트의 첫 선호 모델을 싣는다(`delLockFields`). 터미널 Chat 은 후보
//     (`GET /api/platform-agents/del/candidates`, 원본 카탈로그)에서 고르고, 고르지 않으면 서버가 고정값 → 이 대화의 앞 실행체 → 점수 순서로
//     고른다(`platform_agents.resolve_chat`) — 아래 `delChoices` 묶음이 그 규칙의 대조용 사본이다.
// 칩은 쓸모가 없으면 숨고(비활성으로 남기지 않는다) 숨은 칩의 값은 요청에 실리지 않는다. 옛 서버가 새 칸을 안 주면 그 칸이
// 없는 것으로 읽는다(`default_effort`·`long_running`·`effort_aliases`·`effort_vendor_default`·`routing.effort`).
import { billingMark, dynamicWorkflowEffort, dynamicWorkflowLabel, effortAliases, effortVendorDefault, recommendedBadge } from './models.js'
export { recommendedBadge }
import { shortModelLabel, submodelLabel } from './format.js'
import { effectiveHarnessMode, effectiveTransport, submodelChoices } from './nodeFamily.js'

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const has = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key)
const text = (v) => (typeof v === 'string' ? v : '')
const names = (list) => (Array.isArray(list) ? list.filter((v) => typeof v === 'string' && v) : [])
const HIDDEN = Object.freeze({ visible: false, value: '', picked: false, label: '', ariaLabel: '', title: '', warn: '', options: [] })

/* ── 강도의 기준 — 서버 `single.effort_basis`·`allowed_efforts` 와 한 규칙(교차 테스트로 묶여 있다) ── */

/** submodel 을 안 적은 노드가 격리 모드에서 실제로 쓰는 모델명 — 서버 `availability.default_model_name` 과 같다.
 *  `submodels[0]` 으로 떨어지지 않는다(표시용 lib/format.js `defaultModelName` 과 다른 점 — 그것은 도는 모델이 아니다). */
export const runningDefault = (entry) => text(entry?.interface === 'api' ? entry?.api?.model : entry?.cli_model)

/** 강도 목록을 가르는 모델명. `submodel` 은 고른 값 || 에이전트의 `engine.submodel` 을 부르는 쪽이 합쳐 넘긴다. 둘 다 없으면
 *  격리 모드만 카탈로그 기본으로 돈다 — 상속 모드는 모델 인자를 안 넘겨 벤더 자기 설정이 돌므로 모른다(빈 문자열). */
export const effortBasis = (entry, submodel, harnessMode) =>
  text(submodel) || (harnessMode === 'isolated' ? runningDefault(entry) : '')

/** 그 기준이 받는 강도 — `submodel_efforts` 에 기준이 키로 있으면 그 목록(비어 있어도 — 강도를 안 받는 모델이다),
 *  없으면 엔트리의 `efforts`, 그것도 없으면 []. */
export function allowedEfforts(entry, submodel, harnessMode) {
  const basis = effortBasis(entry, submodel, harnessMode)
  const map = entry?.submodel_efforts
  if (basis && isObj(map) && has(map, basis) && Array.isArray(map[basis])) return names(map[basis])
  return names(entry?.efforts)
}

/* ── 기본 모델 · 강도의 해석 — 서버 `backend/default_model.py` 의 `resolve` · `fill` 과 한 규칙(교차 테스트로 묶여 있다) ── */

const DIALS = Object.freeze(['model', 'effort'])
const str = (v) => (typeof v === 'string' ? v.trim() : '')
// agy 처럼 이름에 강도가 박힌 이름 — 서버 `single.split_effort_suffix` 와 같은 꼴(`Gemini 3.6 Flash (High)` → [base, 'high'])
const EFFORT_SUFFIX = /^(.+?)\s*\((XHigh|High|Medium|Low)\)$/i
export const splitEffortSuffix = (name) => {
  const m = EFFORT_SUFFIX.exec(str(name))
  return m ? [m[1].trim(), m[2].toLowerCase()] : [str(name), '']
}

/** 카탈로그 기본 [서브모델, 강도] — `default_submodel` · `default_effort`. 이름 속 강도는 쪼갠다(목록 조회 행은 이미 쪼개져 온다). */
export function catalogDefault(entry) {
  const sub = str(entry?.default_submodel)
  if (!sub) return ['', '']
  const [base, named] = splitEffortSuffix(sub)
  return [base, str(entry?.default_effort) || named]
}

/** 고르지 않은 칸이 실제로 무엇으로 도는가 — 서버 `default_model.resolve` 의 사본.
 *  규칙: 고른 값 > 로스터(`engine.submodel` · `harness.effort`) > 카탈로그 기본(상속 · 표지 `engine.model_source: "cli"` 없음) >
 *  격리면 카탈로그가 돌리는 모델 > 없음. 고른 값 · 로스터 값 · 카탈로그 기본 모두 그 전송로가 싣는 다이얼만(터미널 노드 — 평탄화가
 *  나머지를 뺀다, Design §18 의 1 · 덧붙임 5). 강도 기본은 도는 서브모델이 카탈로그 기본과 같을 때만.
 *  opts: `{mode, carries = ['model','effort'], submodel, effort}` — submodel · effort 는 고른 값.
 *  반환: `{submodel, modelFrom, effort, effortFrom}` — 출처는 'picked' · 'agent' · 'catalog' · 'running' · 'none'. */
export function resolvedDefault(entry, agent, opts = {}) {
  const { mode, carries = DIALS, submodel = '', effort = '' } = opts
  const engine = isObj(agent?.engine) ? agent.engine : {}
  const harness = isObj(agent?.harness) ? agent.harness : {}
  const isolated = mode !== 'inherit'
  const [dsub, deff] = isolated || engine.model_source === 'cli' ? ['', ''] : catalogDefault(entry)
  let sub = ''
  let modelFrom = 'none'
  if (str(submodel) && (isolated || carries.includes('model'))) { sub = str(submodel); modelFrom = 'picked' }
  else if (str(engine.submodel) && (isolated || carries.includes('model'))) { sub = str(engine.submodel); modelFrom = 'agent' }
  else if (isolated) { sub = splitEffortSuffix(runningDefault(entry))[0]; modelFrom = sub ? 'running' : 'none' }
  else if (dsub && carries.includes('model')) { sub = dsub; modelFrom = 'catalog' }
  let eff = ''
  let effortFrom = 'none'
  if (str(effort) && (isolated || carries.includes('effort'))) { eff = str(effort); effortFrom = 'picked' }
  else if (str(harness.effort) && (isolated || carries.includes('effort'))) { eff = str(harness.effort); effortFrom = 'agent' }
  else if (deff && carries.includes('effort') && sub === dsub) { eff = deff; effortFrom = 'catalog' }
  return { submodel: sub, modelFrom, effort: eff, effortFrom }
}

/** Build 노드가 실제로 도는 것 — 평탄화(`composite.resolve_agents` → overlay 의 키 단위 `setdefault` → `default_model.fill`)와
 *  같은 답. 노드가 `model` 을 적었으면 로스터의 `engine.submodel` 은 얹히지 않는다(키 단위). 전송로가 pty 면 그 에이전트의
 *  터미널 launch 가 싣는 다이얼(로스터 응답의 파생 칸 `pty_carries`, 실측)만 남는다 — 노드가 고른 값도. 인스펙터의 셀렉트는
 *  저장된 노드 값을 그대로 보이고 검증기가 WARNING 을 낸다. */
export function nodeResolved(node, agentDoc, entry) {
  const transport = effectiveTransport(node, agentDoc)
  const picked = isObj(node?.model)
  const agent = picked && isObj(agentDoc?.engine) ? { ...agentDoc, engine: { ...agentDoc.engine, submodel: undefined } } : agentDoc
  return resolvedDefault(entry, agent, {
    mode: effectiveHarnessMode(node, agentDoc),
    carries: transport === 'pty' ? names(agentDoc?.pty_carries) : DIALS,
    submodel: picked ? text(node.model.submodel) : '',
    effort: text(node?.effort),
  })
}

/** 아무것도 안 실릴 때의 글 — CLI 엔트리는 CLI 자기 설정, API 엔트리는 모델 자기 설정 */
export const ownLabel = (entry) => (entry?.interface === 'api' ? "Model's own setting" : "CLI's own setting")

/** 모델 메뉴 첫 줄(고르지 않음) — `r` 은 고른 값 없이 해석한 것 */
export const firstModelLabel = (entry, r) => (r?.submodel ? `Agent's setting (${submodelLabel(entry, r.submodel)})` : ownLabel(entry))

/** 강도 메뉴 첫 줄(고르지 않음) — `r` 은 고른 서브모델로, 강도는 고르지 않고 해석한 것. 벤더 기본을 알면 그 값을 붙인다. */
export function firstEffortLabel(entry, r) {
  if (r?.effort) return `Agent's setting (${r.effort})`
  const vendor = effortVendorDefault(entry)
  return vendor ? `${ownLabel(entry)} (${vendor})` : ownLabel(entry)
}

/** 평탄화한 노드가 실제로 도는 서브모델 — `nodeResolved` 의 서브모델(격리면 카탈로그가 돌리는 모델, 모르면 빈 값). */
export const nodeSubmodel = (node, agentDoc, entry = null) => nodeResolved(node, agentDoc, entry).submodel

/** Build 인스펙터 노드가 받는 강도 — 서버의 로스터 게이트(`runs_api._solo_effort_problem`, 평탄화한 노드로 판정 — Ask with this
 *  role 이 그 길이다)와 같은 답이다(D144 후속). `entry` 는 그 노드가 도는 카탈로그 행이다. */
export const nodeEfforts = (entry, node, agentDoc) =>
  allowedEfforts(entry, nodeResolved(node, agentDoc, entry).submodel, effectiveHarnessMode(node, agentDoc))

/** 픽커에 보일 강도 — 별칭(벤더가 다른 단계로 접는 이름)은 숨기고, 그것이 **지금 값**일 때만 남긴다. */
export function pickerEfforts(entry, submodel, harnessMode, current) {
  const aliases = effortAliases(entry)
  return allowedEfforts(entry, submodel, harnessMode).filter((e) => !has(aliases, e) || e === current)
}

/** 강도 한 값의 표시 — 동적 워크플로는 ⚡, 별칭은 실제로 도는 단계를 같이 적는다. Build 가 쓰는 `effortOptionLabel` 과 달리
 *  "effort" 접두가 없다(칩이 이미 effort 라고 말한다). */
export function pickerEffortLabel(entry, effort) {
  const name = text(effort)
  if (name && name === dynamicWorkflowEffort(entry)) return `⚡ ${name}`
  const to = effortAliases(entry)[name]
  return to ? `${name} → runs as ${to}` : name
}

/** 강도 한 값의 툴팁 — 동적 워크플로의 설명, 별칭이면 도는 단계. 없으면 undefined. */
export function effortTitle(entry, effort) {
  const name = text(effort)
  if (name && name === dynamicWorkflowEffort(entry)) return dynamicWorkflowLabel(entry) || undefined
  const to = effortAliases(entry)[name]
  return to ? `Accepted and run as ${to}` : undefined
}

/** 칩·답 머리에 보일 강도 한 값 — 별칭이면 실제로 도는 단계(`text`)를 보이고 고른 이름은 `alias` 로 남긴다(툴팁이 말한다).
 *  다른 모델에서 고른 xhigh 를 DeepSeek 으로 옮기면 요청은 xhigh 그대로지만 도는 것은 high 다 — 칩이 xhigh 라고 하면 안 된다.
 *  메뉴의 줄은 `pickerEffortLabel` 이 따로 적는다('xhigh → runs as high'). 반환 `{text, alias}` — 별칭이 아니면 alias 는 ''. */
export function effortShown(entry, effort) {
  const name = text(effort)
  const to = effortAliases(entry)[name]
  return to ? { text: to, alias: name } : { text: name, alias: '' }
}

// 툴팁 끝에 붙일 한 마디 — 이름을 댄 강도가 별칭이면 도는 단계(` · runs as high`), 아니면 빈 글
const runsAs = (entry, effort) => {
  const shown = effortShown(entry, effort)
  return shown.alias ? ` · runs as ${shown.text}` : ''
}

/* ── 로스터 에이전트 ─────────────────────────────────────────── */

/** 카탈로그에서 그 에이전트의 행 — `engine.model_id`(없으면 에이전트 id). 목록이 아니거나 없으면 null. */
export function catalogEntry(models, agent) {
  if (!isObj(agent) || !Array.isArray(models)) return null
  const id = text(agent.engine?.model_id) || text(agent.id)
  return models.find((m) => isObj(m) && m.id === id) || null
}

/** 저장된 모델 이름을 화면에 적는 말(`shortModelLabel`). `who` 는 로스터 문서나 노드의 `model` 이다. */
export const shownModel = (models, who, slug) => shortModelLabel(catalogEntry(models, who), slug)

/** 모델 칩의 선택지 — 로스터가 적은 목록(`engine.submodels`)이 있으면 그것, 없으면 카탈로그. 이미 은퇴한 이름은 뺀다. */
export function rosterSubmodels(agent, entry) {
  const own = names(agent?.engine?.submodels)
  const subs = own.length ? own : names(submodelChoices(entry))
  const retiring = isObj(entry?.retiring) ? entry.retiring : {}
  return [...new Set(subs)].filter((s) => !(typeof retiring[s] === 'number' && retiring[s] < 0))
}

const rosterPick = (pick) => {
  const out = {}
  if (isObj(pick) && text(pick.submodel)) out.submodel = pick.submodel
  if (isObj(pick) && text(pick.effort)) out.effort = pick.effort
  return out
}

// 모델 칩이 보이는가 — 고를 수 있는 이름 가운데 **안 골랐을 때 도는 것과 다른 것**이 하나라도 있어야 한다(한 줄짜리 목록은 숨는다).
// 모델 칩이 보이는가 — 고를 수 있는 이름 가운데 **안 골랐을 때 도는 것과 다른 것**이 하나라도 있어야 한다(한 줄짜리 목록은 숨는다).
// 안 골랐을 때 도는 것은 해석값(`resolvedDefault`), 모르면 카탈로그가 적은 기본(hermes 처럼 목록이 그 하나뿐인 에이전트는 숨는다).
const modelChipVisible = (agent, entry, subs, base) =>
  subs.some((s) => s !== (base.submodel || runningDefault(entry)))

// 고르지 않은 칸의 출처 — 칩 툴팁의 한 마디(CLI `/status` 의 꼬리 `FROM_NOTE` 와 같은 말, 교차 시험으로 묶여 있다)
const FROM_TITLE = {
  agent: 'set in Agent Hub', catalog: 'from the catalog — change it in Agent Hub', running: 'isolated run — the catalog model',
}
/** 출처 이름(`resolvedDefault` 의 modelFrom · effortFrom) → 화면의 한 마디. 모르는 출처는 빈 글. */
export const fromTitle = (from) => FROM_TITLE[from] || ''

/** 저장된 선택을 지금 카탈로그에 맞춘다 — 없어진 모델, 숨은 칩의 값, 그 모델이 못 받는 강도는 버린다. 카탈로그 행이 없으면
 *  (아직 못 읽었거나 실패) 그대로 둔다 — 잠깐의 실패로 사람이 고른 것을 지우지 않는다. 결과는 `{submodel?, effort?}`. */
export function reconcile(agent, entry, pick) {
  const p = rosterPick(pick)
  if (!isObj(agent) || agent.platform_agent || !isObj(entry)) return p
  const mode = effectiveHarnessMode(null, agent)
  const base = resolvedDefault(entry, agent, { mode })
  const subs = rosterSubmodels(agent, entry)
  const out = {}
  if (p.submodel && subs.includes(p.submodel) && modelChipVisible(agent, entry, subs, base)) out.submodel = p.submodel
  if (p.effort && allowedEfforts(entry, out.submodel || base.submodel, mode).includes(p.effort)) out.effort = p.effort
  return out
}

/** 고를 것이 없는 상대의 칩 — 웹 Chat 의 Del 이다(D577). 칩이 싣는 칸은 없고, Del 의 실행체는 아래 `delLockFields` 가 따로 싣는다. 서버의 고정값 →
 *  이 대화의 앞 실행체 → 점수 순서로 고르는 판정(아래 `delChoices` 묶음)은 터미널 Chat 과의 대조(tests/surface/test_effort_parity.py)가 쓰는 규칙이라 남긴다. */
export const NO_CHOICES = Object.freeze({ model: HIDDEN, effort: HIDDEN, pick: null, fields: Object.freeze({}) })

/** 웹 Chat 의 Del 턴이 늘 싣는 실행체(owner 결정 2026-11-06 — Del 은 모델을 바꾸지 않는다) — `{model: {id, submodel}}`. 값은 Del 매니페스트
 *  (`GET /api/platform-agents` 의 `routing.preferred_models` 첫 행, 추적 고정값과 같다는 것은 tests/model/test_platform_agents.py 가 잰다)에서 읽는다.
 *  명시는 서버 `platform_agents.resolve_chat` 의 첫 순서라 Settings 의 고정값 · 이 대화의 앞 실행체 · Auto 를 거치지 않고, 그 모델이 연결돼 있지 않으면 다른
 *  모델로 넘어가지 않고 까닭을 붙여 거절된다. 강도는 싣지 않는다(서버가 그 행의 기본 강도로 돈다). 칩의 칸(`fields`)과 따로 두는 것은 거절의 까닭
 *  (`refusalCause`)이 사람이 고른 것만 보게 하려는 것이다 — Del 에는 고칠 칩이 없다. Del 이 아니거나 매니페스트에 그 행이 없으면 빈 칸이다. */
export function delLockFields(agent) {
  if (!isObj(agent) || !agent.platform_agent) return {}
  // 서버가 목록(`GET /api/platform-agents`)에 싣는 실효 잠금이 먼저다(D608) - 개발 전용 예외가 꺼진 기계에서는 매니페스트의 첫 선호와 같고,
  // 켜진 기계에서는 Agent Hub 의 Del 에서 고른 같은 끝점의 모델이다. 서버의 `chat_lock` 과 같은 값이라 상태 · `Runs on` · 한도 창과 어긋나지 않는다
  const lock = isObj(agent.chat_lock) ? agent.chat_lock : null
  if (lock && str(lock.model_id)) {
    const sub = str(lock.submodel)
    return { model: sub ? { id: str(lock.model_id), submodel: sub } : { id: str(lock.model_id) } }
  }
  const preferred = agent.routing?.preferred_models
  const first = Array.isArray(preferred) && isObj(preferred[0]) ? preferred[0] : null
  const id = str(first?.id)
  if (!id) return {}
  const submodel = str(first.submodel)
  return { model: submodel ? { id, submodel } : { id } }
}

/** 로스터 에이전트의 두 칩과 요청 칸. `pick` 은 그 에이전트에 저장된 선택(lib/chatPicks.js).
 *  반환: `{model, effort, pick, fields, running}` — model·effort 는 칩 하나씩(`visible` 이 거짓이면 숨는다), pick 은 맞춘 선택,
 *  fields 는 요청에 얹을 칸(고른 것만: `model: {id, submodel}` · `effort` — 기본은 서버의 평탄화가 채운다. Nabla 의 채팅 턴 입구는 D651 3단계에 걷혔고
 *  노드 하나 run 은 같은 칸을 `agent` 안에 싣는다),
 *  running 은 다음 턴이 실제로 도는 것(`resolvedDefault` — 합친 피커는 이것만 읽는다). Chat 의 턴은 언제나 headless 다. */
export function rosterChoices(agent, entry, pick) {
  const p = reconcile(agent, entry, pick)
  if (!isObj(agent) || agent.platform_agent || !isObj(entry)) {
    return { model: HIDDEN, effort: HIDDEN, pick: p, fields: {}, running: null }
  }
  const mode = effectiveHarnessMode(null, agent)
  const subs = rosterSubmodels(agent, entry)
  const sub = p.submodel || ''
  const eff = p.effort || ''
  const base = resolvedDefault(entry, agent, { mode })                        // 아무것도 안 골랐을 때
  const unpickedEffort = resolvedDefault(entry, agent, { mode, submodel: sub })  // 고른 모델 · 강도는 안 고름
  const running = resolvedDefault(entry, agent, { mode, submodel: sub, effort: eff })
  const levels = allowedEfforts(entry, running.submodel, mode)
  const name = agent.name || agent.id
  const label = (s) => submodelLabel(entry, s)
  const vendorDefault = effortVendorDefault(entry)
  const modelText = running.submodel ? label(running.submodel) : ownLabel(entry)
  const effText = effortShown(entry, running.effort).text || vendorDefault || ownLabel(entry)   // 별칭이면 도는 단계
  const billing = (s) => billingMark(entry, s)
  const model = modelChipVisible(agent, entry, subs, base) ? {
    visible: true, value: sub, picked: !!sub,
    label: modelText,
    ariaLabel: `Model: ${modelText}`,         // 보이는 글이 이름 안에 그대로 있어야 음성 입력이 칩을 부른다
    title: (sub ? `Model ${sub} — remembered for ${name}`
      : running.submodel ? `Model ${running.submodel} — ${FROM_TITLE[running.modelFrom]}`
      : `${ownLabel(entry)} — choose a model to send one`)
      + (billing(running.submodel) ? ` · ${billing(running.submodel)}` : ''),
    options: [
      { value: '', label: firstModelLabel(entry, base),
        title: base.submodel ? `Runs ${base.submodel} — ${FROM_TITLE[base.modelFrom]}` : undefined },
      ...subs.map((s) => {
        const bill = billing(s)
        const rec = !bill ? (recommendedBadge(agent, s, 'frontier_model', entry) || recommendedBadge(entry, s, 'frontier_model', entry)) : null
        const note = bill || rec?.badge || ''
        const baseTitle = label(s) !== s ? s : ''
        const title = [baseTitle, rec?.tooltip || ''].filter(Boolean).join(' · ') || undefined
        return { value: s, label: label(s), title, ...(note ? { note } : {}) }
      }),
    ],
  } : HIDDEN
  const effort = levels.length ? {
    visible: true, value: eff, picked: !!eff,
    label: `effort · ${effText}`,
    ariaLabel: `Effort: ${effText}`,
    title: (eff ? `Reasoning effort ${eff} — remembered for ${name}`
      : running.effort ? `Reasoning effort ${running.effort} — ${FROM_TITLE[running.effortFrom]}`
      : vendorDefault ? `Reasoning effort: ${ownLabel(entry).toLowerCase()} (${vendorDefault})`
      : `Reasoning effort: ${ownLabel(entry).toLowerCase()}`)
      + runsAs(entry, eff || running.effort),
    options: [
      { value: '', label: firstEffortLabel(entry, unpickedEffort) },
      ...pickerEfforts(entry, running.submodel, mode, eff).map((e) => ({ value: e, label: pickerEffortLabel(entry, e), title: effortTitle(entry, e) })),
    ],
  } : HIDDEN
  const fields = {
    ...(sub ? { model: { id: text(agent.engine?.model_id) || agent.id, submodel: sub } } : {}),
    ...(eff ? { effort: eff } : {}),
  }
  return { model, effort, pick: p, fields, running }
}

/** 로스터 턴의 요청 칸 — 고른 모델(`model: {id, submodel}`)과 지금 기준이 받는 강도만. */
export const rosterFields = (agent, entry, pick) => rosterChoices(agent, entry, pick).fields

/** 모델을 바꾼 선택 — 새 모델이 못 받는 강도는 버린다. '' 는 에이전트 설정을 따른다(고른 모델을 지운다). */
export function rosterPickModel(agent, entry, pick, submodel) {
  const base = reconcile(agent, entry, pick)
  return reconcile(agent, entry, { ...(text(submodel) ? { submodel } : {}), ...(base.effort ? { effort: base.effort } : {}) })
}

/** 강도를 바꾼 선택. '' 는 기본(고른 강도를 지운다). */
export function rosterPickEffort(agent, entry, pick, effort) {
  const base = reconcile(agent, entry, pick)
  return reconcile(agent, entry, { ...(base.submodel ? { submodel: base.submodel } : {}), ...(text(effort) ? { effort } : {}) })
}

/** 끝난 턴의 재개 열쇠(session_token)를 다음 턴에 써도 되는가 — `turn` 은 보낸 때의 `{agent, workspace, pick, permission, binding, platform_agent}`,
 *  `now` 는 지금의 `{agent, workspace, pick, permission, binding, modelSwitch}`(pick 은 실제로 도는 submodel — 고른 것 > 에이전트 설정 > 카탈로그 기본,
 *  `rosterChoices().running.submodel` — 이고 모델 플래그 없이 CLI 기본으로 돌면 '' · permission 은 권한 모드, Default 는 null · binding 은 벤더 세션이 사는
 *  자리의 지문 — `chatReplay.resumeBinding`, 턴 쪽은 그 run 이 연 자리 · modelSwitch 는 그 에이전트의 벤더 세션이 다른 모델로 이어지는가 —
 *  `chatReplay.resumesAcrossModels`).
 *  로스터 턴이고 상대 · 작업 폴더 · 권한 모드 · 세션의 자리가 같아야 한다 — 권한 모드가 바뀌었는데 이으면 세션을 만들 때 도구를 묶는 에이전트(Kimi 의 상속 모드)에
 *  새 모드의 제한이 닿지 않고(D520), 계정 폴더 · 끝점이 바뀌었는데 이으면 벤더가 새 자리에서 그 세션을 못 찾는다(D535). 지금 자리를 모르면(로스터에 칸이 없다)
 *  자리는 서버의 검사(`resume_binding`)에 맡긴다. 모델이 바뀌었으면 벤더가 재개한 세션을 새 모델로 잇는 에이전트만, 그것도 새 모델에 이름이 있을 때만 잇는다
 *  (D535) — 이름 없는 CLI 기본으로 돌아가면 호출에 모델 플래그가 없어 재개가 세션의 옛 모델을 되살린다(PR #303 Codex 2차 검토: 칩은 CLI 기본인데 Haiku 가
 *  답했다). 그 밖에는 새 세션이 저장된 대화를 프롬프트로 받는다. 강도는 보지 않는다(같은 세션이다). */
export function keepsResumeToken(turn, now) {
  if (!isObj(turn) || !isObj(now) || turn.platform_agent) return false
  const perm = (v) => (typeof v === 'string' && v ? v : null)
  return turn.agent === now.agent && turn.workspace === now.workspace && perm(turn.permission) === perm(now.permission)
    && (!text(now.binding) || text(turn.binding) === text(now.binding))
    && (text(turn.pick) === text(now.pick) || (now.modelSwitch === true && !!text(now.pick)))
}

/* ── 설계 어시스턴트 Del ─────────────────────────────────────── */

/** `GET …/candidates` 응답 → `{candidates, pinned}`. 모양이 `{candidates: [...]}` 가 아니면 빈 목록이다(옛 서버·가짜 응답),
 *  고정값은 객체일 때만. */
export function candidatesPayload(d) {
  return {
    candidates: isObj(d) && Array.isArray(d.candidates) ? d.candidates.filter(isObj) : [],
    pinned: isObj(d) && isObj(d.pinned) ? d.pinned : null,
  }
}

/** 후보·고정값·앞 실행체의 열쇠 `agent|model|submodel` — 설정 화면의 고정값 select 와 같은 꼴. */
export function rowKey(r) {
  if (!isObj(r)) return ''
  const m = isObj(r.model) ? r.model : {}
  return [text(r.agent_id), text(m.id) || text(r.model_id), text(m.submodel) || text(r.submodel)].join('|')
}

/** 로스터가 그 에이전트의 submodel 목록(`engine.submodels`)을 적었으면 그 안의 행만 보인다 — 카탈로그에 남은 옛 이름(DeepSeek 의
 *  `deepseek-v4-flash` 처럼 새 모델로 라우팅되는 별칭)이 같은 모델을 두 번 보이지 않게. 목록을 안 적은 에이전트는 전부다.
 *  Del 모델 메뉴와 설정의 고정값 목록이 같은 판정을 쓴다. */
export function rosterListsRow(roster, row) {
  if (!isObj(row) || !isObj(row.model)) return false
  const agent = Array.isArray(roster) ? roster.find((a) => isObj(a) && a.id === row.agent_id) : null
  const own = names(agent?.engine?.submodels)
  return !own.length || own.includes(text(row.model.submodel))
}

/** 요청·고정·앞 턴의 강도가 없을 때 그 행이 도는 강도(서버 `default_effort`). 옛 서버는 칸이 없어 같은 규칙(low → medium)으로 짐작한다. */
export function defaultEffortOf(row) {
  if (!isObj(row)) return null
  if (has(row, 'default_effort')) return text(row.default_effort) || null
  const levels = names(row.efforts)
  return levels.includes('low') ? 'low' : levels.includes('medium') ? 'medium' : null
}

// 서버 `_match` 와 같은 뜻 — 빈 칸은 아무것이나 받는다. 행 순서는 서버가 준 것(연결된 것 먼저, 점수 높은 순)이라 첫 행이 서버의 선택이다.
const matches = (row, agentId, modelId, submodel) =>
  (!agentId || row.agent_id === agentId) && (!modelId || row.model.id === modelId) && (!submodel || row.model.submodel === submodel)
const subOf = (r) => (isObj(r?.model) ? text(r.model.submodel) || text(r.model.id) : '') || text(r?.submodel) || text(r?.model_id) || text(r?.agent_id)
const labelOf = (r) => [text(r?.agent_name) || text(r?.agent_id), subOf(r)].filter(Boolean).join(' · ')
const rowRef = (r) => ({ agent_id: r.agent_id, model: { id: r.model.id, ...(text(r.model.submodel) ? { submodel: r.model.submodel } : {}) } })
// 행을 강도 판정의 엔트리 모양으로 — 후보 행의 `efforts` 는 이미 그 (모델, submodel) 의 목록이다
const rowEntry = (r) => ({ efforts: names(r?.efforts), effort_aliases: r?.effort_aliases, dynamic_workflow: r?.dynamic_workflow })
const joined = (...parts) => parts.filter(Boolean).join(' · ')

/** 설계 턴의 plan(읽기 전용)을 프롬프트로만 부탁하는 실행체인가 — 후보 행의 `enforces_plan` 이 **거짓일 때만**(자기 프로필로
 *  작업 폴더에서 도는 외부 에이전트). 칸이 없는 옛 서버의 행은 아니다 — 없는 칸을 거짓으로 읽으면 모든 행에 표지가 붙는다.
 *  사람은 고를 수 있고(서버도 받는다) 서버의 점수 배정은 고르지 않는다(`platform_agents._chat_pool`). */
export const promptOnlyPlan = (row) => isObj(row) && row.enforces_plan === false
/** 그런 행의 표지(Del 모델 메뉴·설정의 고정값 목록)와 그 까닭(툴팁) */
export const NO_PLAN = 'no plan'
export const NO_PLAN_WHY = 'Plan mode is only asked in the prompt; it runs its own profile in the work folder'
// 고를 수 있는 행이 전부 plan 을 부탁만 할 때 — 점수 배정이 고를 것이 없어 Auto 의 첫 턴은 거절된다
const NO_POOL = 'No connected model enforces plan mode — pick one'
// plan 을 거는 행이 있지만 전부 돈을 쓸 때(`metered`) — 설계 턴은 비용 문을 지나지 않아 서버는 종량 행을 스스로 고르지 않는다
const NO_FREE_POOL = 'Auto skips pay-per-use models — pick one'
const planWhy = (row) => (promptOnlyPlan(row) ? NO_PLAN_WHY : '')

/** Del 의 두 칩과 요청 칸. `pinned` 는 설정의 고정값, `executor` 는 이 대화의 앞 실행체(`design.executor`), `pick` 은 이 대화에서
 *  고른 것 `{row: {agent_id, model}|null, effort}`, `roster` 는 로스터(무리 순서·`engine.submodels` 좁히기).
 *  실행체는 서버와 같은 순서로 정한다 — 고른 행 > 고정값 > 앞 실행체(연결돼 있을 때) > 점수(첫 턴 전에는 모른다).
 *  강도 칩은 그 실행체를 알 때만 보인다(점수로 고르기 전의 강도는 서버가 못 받을 수 있다).
 *  고른 행은 그 뒤 끊기거나 후보에서 사라져도 사람이 Default 로 지울 때까지 남아 요청에 실린다 — 서버의 명시 분기가 까닭을
 *  붙여 거절하므로 조용히 고정값·앞 실행체·점수로 넘어가지 않는다(CLI 의 /model 과 같다).
 *  지금 값으로는 턴이 돌 수 없으면(고른 행이나 고정한 행이 끊겼다, Auto 가 고를 행이 없다) 모델 칩의 `warn` 이 그 까닭이다 —
 *  칩 글(`label`)에 붙이지 않는다. 칩은 폭에서 글을 자르므로 긴 이름 뒤의 표지는 보이지 않았다(ModelEffortPopover 가 글 앞에 경고 점을 그린다). */
export function delChoices(candidates, pinned, executor, pick, roster) {
  const rows = Array.isArray(candidates) ? candidates.filter((r) => isObj(r) && isObj(r.model) && text(r.model.id)) : []
  const avail = rows.filter((r) => r.available)
  const pin = isObj(pinned) && (text(pinned.agent_id) || text(pinned.model_id) || text(pinned.submodel)) ? pinned : null
  const exec = isObj(executor) && isObj(executor.model) ? executor : null
  const pinRow = pin ? avail.find((r) => matches(r, pin.agent_id, pin.model_id, pin.submodel)) || null : null
  const execHit = !pin && exec ? avail.find((r) => matches(r, exec.agent_id, exec.model.id, exec.model.submodel)) || null : null
  // Auto 가 고른 앞 실행체(`dynamic_workflow: off`)가 지금 돈을 쓰면 서버가 다시 고른다(`resolve_chat` 의 session 분기) — 칩도 Auto 로 본다
  const execRow = execHit && !(exec.dynamic_workflow === 'off' && execHit.metered === true) ? execHit : null
  const baseRow = pin ? pinRow : execRow                 // Default 가 가리키는 행 — 모르면 null
  // 고정한 행이 지금 돌 수 없는 까닭 — 서버는 그 턴을 거절한다("Del's fixed model … is not available")
  const pinAny = pin && !pinRow ? rows.find((r) => matches(r, pin.agent_id, pin.model_id, pin.submodel)) || null : null
  const pinWhy = !pin || pinRow ? '' : pinAny ? text(pinAny.availability_reason) || 'Unavailable' : 'No longer listed'
  // 목록 — 작업형(long_running)은 대화 한 턴에 쓰지 않는다. 로스터가 submodel 목록을 적었으면 그 안에서만.
  const agents = Array.isArray(roster) ? roster.filter(isObj) : []
  const byId = new Map(agents.map((a) => [a.id, a]))
  const listed = rows.filter((r) => !r.long_running && rosterListsRow(agents, r))
  const selectable = listed.filter((r) => r.available)
  // 서버의 점수 배정이 고르는 행(`_chat_pool` — 작업형, plan 부탁만 하는 행, fanout_off 미지원 행, 돈을 쓰는 행을 뺀다). 고를 수 있는 행이 있는데
  // 이것이 비면 고를 수 있는 행이 전부 자동 배정 제외 대상이다 — 고정값·앞 실행체가 없으면 Auto 의 첫 턴이 거절된다. 과금 칸이 없는 옛 서버는 종량을 가리지 않았다
  const planned = avail.filter((r) => !r.long_running && r.enforces_plan !== false && r.fanout_off !== false)
  const autoStuck = !pin && !execRow && selectable.length > 0 && !planned.some((r) => r.metered !== true)
  const stuckWhy = planned.length ? NO_FREE_POOL : NO_POOL
  // 고른 행 — 서버가 아는 행이면 그 행(연결 여부·강도 목록은 거기서), 후보에서 사라졌으면 고른 때의 열쇠만 남는다
  const ref = isObj(pick?.row) && isObj(pick.row.model) && text(pick.row.model.id) ? pick.row : null
  const known = ref ? rows.find((r) => rowKey(r) === rowKey(ref)) || null : null
  const picked = known || (ref ? rowRef(ref) : null)
  const offWhy = !picked || known?.available ? '' : known ? text(known.availability_reason) || 'Unavailable' : 'No longer listed'
  // 고른 것이 있으면 칩이 남는다 — 고른 행이 끊겨 고를 수 있는 행이 고정한 것 하나가 돼도 숨어서 선택을 버리면 안 된다
  const modelVisible = !!picked || selectable.some((r) => rowKey(r) !== rowKey(baseRow))
  const row = picked || baseRow
  const levels = row ? names(row.efforts) : []
  const eff = row && text(pick?.effort) && levels.includes(pick.effort) ? pick.effort : ''
  // 강도를 안 고르면 서버가 쓰는 값 — resolve_chat 의 순서 그대로: 명시는 기본, 고정은 고정 강도, 앞 실행체는 그때 강도
  const kept = !row || picked ? null : pin ? text(pin.effort) : text(exec?.effort)
  const dflt = !row ? null : kept && levels.includes(kept) ? kept : defaultEffortOf(row)
  const dfltSource = !row ? '' : kept && levels.includes(kept) ? (pin ? "Del's fixed effort" : 'Kept from this chat') : "Del's default for this model"

  // 무리 — 고정한 에이전트 먼저, 그다음 로스터 순서(로스터에 없는 것은 끝에 후보 순서로)
  const order = []
  const first = pinRow?.agent_id || text(pin?.agent_id)
  if (first) order.push(first)
  for (const a of agents) if (!order.includes(a.id)) order.push(a.id)
  for (const r of listed) if (!order.includes(r.agent_id)) order.push(r.agent_id)
  const grouped = []
  for (const id of order) {
    const mine = listed.filter((r) => r.agent_id === id)
    if (!mine.length) continue
    grouped.push({ group: text(mine[0].agent_name) || text(byId.get(id)?.name) || id })
    for (const r of mine) {
      grouped.push({ value: rowKey(r), label: subOf(r), note: joined(r.supports_mcp ? 'tools' : '', promptOnlyPlan(r) ? NO_PLAN : ''),
        disabled: !r.available,
        title: joined(r.available ? '' : text(r.availability_reason) || 'Unavailable', planWhy(r)) || undefined })
    }
  }
  const modelLabel = picked ? subOf(picked) : pin ? `Fixed · ${subOf(pin)}` : execRow ? `Auto → ${subOf(execRow)}` : 'Auto'
  const autoWhy = text(exec?.why) || text(execRow?.why)
  // 지금 값으로 턴이 돌 수 없는 까닭 — 고른 행이 이기므로 고른 것이 있으면 그것만 본다
  const warn = picked ? offWhy : pinWhy || (autoStuck ? stuckWhy : '')
  const model = modelVisible ? {
    visible: true, value: picked ? rowKey(picked) : '', picked: !!picked,
    label: modelLabel, warn,
    ariaLabel: `Del model: ${modelLabel}${warn ? ' · unavailable' : ''}`,
    title: picked ? offWhy || joined(`Del runs on ${labelOf(picked)} in this chat`, planWhy(picked))
      : pin ? (pinWhy ? `${pinWhy} · Del's model is fixed (Agent Hub › Providers)`
        : joined("Del's fixed model (Agent Hub › Providers)", planWhy(pinRow)))
      : execRow ? joined(autoWhy || 'Kept from this chat · New chat re-scores', planWhy(execRow))
      : autoStuck ? stuckWhy : 'Del scores the connected models on the first turn',
    options: [
      { value: '', label: pin ? `Fixed · ${subOf(pin)}` : 'Auto',
        title: pin ? joined(`Fixed for Del: ${labelOf({ agent_id: pin.agent_id, submodel: pin.submodel, model_id: pin.model_id })}`,
          pinWhy, planWhy(pinRow))
          : execRow ? joined(autoWhy ? `Keeps ${labelOf(execRow)} · ${autoWhy}` : `Keeps ${labelOf(execRow)} · New chat re-scores`, planWhy(execRow))
          : autoStuck ? stuckWhy : 'Scores the connected models on the first turn and keeps that one' },
      ...grouped,
    ],
  } : HIDDEN
  const re = rowEntry(row)
  // 칩에 보이는 강도는 실제로 도는 단계다 — 별칭(다른 모델에서 옮겨 온 xhigh, 고정한 medium)이면 고른 이름은 툴팁이 말한다
  const effText = effortShown(re, eff || dflt).text || 'default'
  const effort = row && levels.length ? {
    visible: true, value: eff, picked: !!eff,
    label: `effort · ${effText}`,
    ariaLabel: `Del effort: ${effText}`,
    title: (eff ? `Reasoning effort ${eff} in this chat` : dflt ? `Reasoning effort ${dflt} — ${dfltSource}` : 'Reasoning effort: the model default')
      + runsAs(re, eff || dflt),
    options: [
      { value: '', label: dflt ? `Default (${pickerEffortLabel(re, dflt)})` : 'Default', title: dflt ? dfltSource : undefined },
      ...pickerEfforts(re, '', '', eff).map((e) => ({ value: e, label: pickerEffortLabel(re, e), title: effortTitle(re, e) })),
    ],
  } : HIDDEN
  const fields = {
    ...(picked ? rowRef(picked) : {}),
    ...(eff ? { effort: eff } : {}),
  }
  return { model, effort, pick: picked || eff ? { row: picked ? rowRef(picked) : null, effort: eff || null } : null, fields }
}

/** Del 턴의 요청 칸 — 고른 행이면 실행체 `agent_id` 와 `model: {id, submodel}`, 고른 강도가 그 실행체의 목록에 있으면 `effort`.
 *  아무것도 안 골랐으면 빈 객체다(서버가 고정값 → 앞 실행체 → 점수로 고른다). */
export const delFields = (candidates, pinned, executor, pick, roster) =>
  delChoices(candidates, pinned, executor, pick, roster).fields

/** 이 대화의 선택을 지금 후보에 맞춘다 — 숨은 칩의 값과 실행체가 못 받는 강도는 버린다. 고른 행은 끊겼어도 남는다
 *  (delChoices). 비면 null. */
export const reconcileDel = (candidates, pinned, executor, pick, roster) =>
  delChoices(candidates, pinned, executor, pick, roster).pick

/** 실행체를 바꾼 선택(`key` 는 행 열쇠, '' 는 Default) — 새 실행체가 못 받는 강도는 버린다. 새로 고를 수 있는 것은 메뉴가
 *  고르게 하는 행(연결되고 목록에 있는 것)뿐이다 — 그 밖의 열쇠면 지금 선택 그대로다. */
export function delPickModel(candidates, pinned, executor, pick, key, roster) {
  const choices = delChoices(candidates, pinned, executor, pick, roster)
  const base = choices.pick
  const open = text(key) && choices.model.options.some((o) => !o.group && !o.disabled && o.value === key)
  const row = open ? candidates.find((r) => isObj(r) && isObj(r.model) && rowKey(r) === key) : null
  if (text(key) && !row) return base
  const next = { row: row ? rowRef(row) : null, effort: base?.effort || null }
  return reconcileDel(candidates, pinned, executor, next, roster)
}

/** 강도를 바꾼 선택. '' 는 Default(고른 강도를 지운다). */
export function delPickEffort(candidates, pinned, executor, pick, effort, roster) {
  const base = reconcileDel(candidates, pinned, executor, pick, roster)
  return reconcileDel(candidates, pinned, executor, { row: base?.row || null, effort: text(effort) || null }, roster)
}

/** 이 턴이 실제로 쓴 강도 — 새 서버는 `routing.effort` 가 말한다. 옛 서버면 설계 상태에 적힌 실행체가 이 턴의 실행체와 같을
 *  때만 그 강도다(제작 턴이 이 턴만 다른 실행체를 쓰면 설계 상태는 앞 실행체를 그대로 든다). 모르면 null. */
export function routingEffort(routing, design) {
  if (isObj(routing) && has(routing, 'effort')) return text(routing.effort) || null
  const ex = isObj(design) ? design.executor : null
  const sel = isObj(routing) ? routing.selected : null
  return isObj(ex) && isObj(sel) && rowKey(ex) === rowKey(sel) ? text(ex.effort) || null : null
}

/* ── 서버의 거절 ─────────────────────────────────────────────── */

// 서버 거절 문구의 머리 — 서버 쪽 테스트가 접두를 잠가 둔 것들이다. 거절의 까닭이 고른 것인지를 이 머리로 가른다
// (CLI `backend/tui/model.py` 의 `refusal_hint` 와 같은 머리). 접두로 본다 — 고른 실행체가 끊긴 거절은 까닭을 괄호 꼬리로 단다
const NO_EXECUTOR = 'No connected headless agent'
const BAD_EFFORT = 'Unsupported reasoning effort'
// 서버가 고를 실행체가 아예 없을 때의 거절 전문(`platform_agents._NO_EXECUTOR`) — 이것은 접두가 아니라 전문으로 본다. 끊긴
// 실행체나 Auto 가 건너뛴 에이전트가 있으면 서버가 괄호 꼬리로 할 일을 말하므로, 꼬리 없이 이 머리와 **같을 때만** Agents 로 보낸다
const NO_EXECUTOR_HEAD = 'No connected headless agent has capacity for this platform assistant'
// 로스터 턴의 강도 게이트 — `Model '<id>' does not support effort '<e>' (…)`
const effortRefused = (detail) => detail.startsWith("Model '") && detail.includes('does not support effort')

/** 거절의 까닭 — 'model' · 'effort' · 'agents' · ''. `fields` 는 그 턴에 보낸 칩의 칸(`chips.fields`), `platform` 은 Del 턴인가.
 *  앞 갈래부터 본다. Del: 고른 실행체가 연결돼 있지 않다(`No connected headless agent …`) → model(고른 모델이 있으면 꼬리와
 *  무관하게 언제나 이것이다), 고른 강도를 실행체가 받지 않는다(`Unsupported reasoning effort …`) → effort, 모델을 안 골랐는데
 *  거절이 꼬리 없는 머리뿐이다(연결된 실행체가 아예 없다 — 첫 실행) → agents. 로스터 에이전트: 서버의 강도 게이트가 고른
 *  강도를 거절했을 때만 effort. 꼬리가 붙은 실행체 없음 거절(끊긴 앞 실행체 · Auto 가 건너뛴 에이전트)은 서버가 이미 할 일을
 *  말하므로 '' 다. 작업 폴더·git·첨부·올리기·고정 모델이 끊긴 거절, 400 이 아닌 것도 '' — 고른 것을 지워도 그대로다.
 *  CLI 의 `refusal_hint` 와 같은 판정이다(tests/surface/test_chat_model_logic.py 가 같은 표를 두 언어에 먹인다). */
export function refusalCause(platform, fields, status, message) {
  if (status !== 400) return ''
  const detail = text(message)
  const sent = isObj(fields) ? fields : {}
  if (platform && isObj(sent.model) && text(sent.model.id) && detail.startsWith(NO_EXECUTOR)) return 'model'
  if (text(sent.effort) && (platform ? detail.startsWith(BAD_EFFORT) : effortRefused(detail))) return 'effort'
  if (platform && detail === NO_EXECUTOR_HEAD && !(isObj(sent.model) && text(sent.model.id))) return 'agents'
  return ''
}

/** 웹 Chat 의 고정된 Del 턴(`delLockFields` 가 모델을 실었다)이 거절된 까닭 — 서버가 그 모델을 못 돌린다는 거절(`No connected headless agent …`,
 *  꼬리와 무관하게 — 꼬리는 그 모델이 왜 안 되는지다)이면 'agents', 아니면 빈 글. 고칠 칩이 없고 다른 모델로 넘어가지도 않으니 할 일은 그 모델의 에이전트를
 *  들이거나 로그인하는 것이다(Agents). `refusalCause` 와 따로 둔다 — 그것은 터미널 Chat 의 `refusal_hint` 와 같은 표로 묶여 있다. */
export function lockedRefusalCause(lock, status, message) {
  return status === 400 && isObj(lock?.model) && text(lock.model.id) && text(message).startsWith(NO_EXECUTOR) ? 'agents' : ''
}

// 연결된 실행체가 아예 없을 때(agents)는 칩이 아니라 실행체를 들일 Agents 탭으로 보낸다
const AGENTS_HINT = ' — open Agent Hub to register an agent or sign in'

/** 그 거절 뒤에 붙일 한 마디(CLI 와의 갈래 대조 시험이 읽는다) — 까닭이 없으면 빈 글, agents 는 Agents 탭, model · effort 는 고른 것을 지우는 칩. Del 의 강도 첫 줄은
 *  `Default` 이고, 로스터 에이전트의 강도 첫 줄은 해석된 이름(`Agent's setting (…)`)이라 그 이름 대신 다른 강도를 고르라고 말한다. */
export function refusalHint(platform, fields, status, message) {
  const cause = refusalCause(platform, fields, status, message)
  if (!cause) return ''
  if (cause === 'agents') return AGENTS_HINT
  return platform ? ` — pick Default on the ${cause} chip` : ` — choose another effort on the ${cause} chip`
}
