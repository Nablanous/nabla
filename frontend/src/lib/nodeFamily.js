// 노드의 가족·유효 전송로·표시명 판정 — 인스펙터·캔버스·실행 화면·사이드바가 **한 자리**를 쓴다(S10 build-canvas).
//
// 재료는 로스터 응답의 파생 칸(`effective_harness_mode`·`effective_transport`, 서버 `roster.default_*` 가 낸다)이다.
// 프런트가 `provenance.source` 나 카탈로그 `launch` 를 다시 읽어 기본을 계산하면 백엔드와 두 벌이 된다 —
// 같은 병을 `harness_row_for` 조인에서 이미 겪어 서버가 `harness_name` 을 붙이게 했다(S1). 노드가 명시하면
// 그것이 이긴다(오버레이의 setdefault 와 같은 순서).
import { humanizeId } from './format.js'

/** 옛 저장 팀·기록의 패턴 블록 종류 판정 — `graph.js` 도 여기 값을 다시 내보낸다(첫 번들에 캔버스 레이아웃 엔진이 딸려오지 않게 분리). */
export const isMethodKind = (kind) => kind === 'method' || kind === 'component'

export const effectiveHarnessMode = (node, agentDoc) =>
  node?.harness_mode || agentDoc?.effective_harness_mode || 'isolated'

export const effectiveTransport = (node, agentDoc) =>
  node?.transport || agentDoc?.effective_transport || 'headless'

/** API 런타임(S13) — 키로 만든 에이전트. 사이드바 API 세그먼트·인스펙터 API 가족·로고 폴백이 **이 집합 하나**를 본다.
 *  서버의 `roster.HTTP_RUNTIMES` 와 같은 낱말이다 — 뒤의 둘은 작업형 조사 API(D134). */
export const API_RUNTIMES = new Set(['openai_compat', 'anthropic', 'gemini_interactions', 'openai_responses'])

/** 러너 `TeamRunner._session_enabled` 의 거울(S13) — `memory: session` 이면 켜짐, 명시적 `stateless` 이고 `session_scope` 가 없으면 꺼짐, 그 밖(둘 다 없음 · `session_scope`)은 켜짐.
 *  API 타일의 Memory 배지가 이것으로 그린다 — 화면이 러너와 다른 말을 하지 않게. */
export const sessionEnabled = (node) => {
  if (node?.memory === 'session') return true
  if (node?.memory === 'stateless' && !('session_scope' in (node || {}))) return false
  return true
}

/** 'raw'(agent_ref 없음) · 'missing'(로스터에 없다) · 'api'(키로 만든 에이전트 — Model·Memory·Tools, S13) · 'desktop'(상속 — 드러낸다) · 'isolated'(dsh 제작 — 지금 화면) */
export function familyOf(node, agentDoc) {
  if (!node?.agent_ref) return 'raw'
  if (!agentDoc) return 'missing'
  if (API_RUNTIMES.has(agentDoc.runtime)) return 'api'
  return effectiveHarnessMode(node, agentDoc) === 'inherit' ? 'desktop' : 'isolated'
}

/** 타일 캡션 아래에 Model · Memory · Tools 칩 줄(ApiPorts)이 붙는 노드 — API 가족의 에이전트 노드(조직 · 패턴 블록은 아니다). 내 컴퓨터의 모델로 도는 에이전트는
 *  API 가 아니라 다른 에이전트처럼 제 이름으로 선다(D768) — 도구는 그 에이전트의 것이라 노드의 도구 수(0)가 틀린 말이 된다.
 *  BlockTile 이 칩을 그리는 조건이자 라우터가 캡션 바닥을 아는 조건(ExecutionView 가 data.apiPorts 로 심는다)이 이 한 함수다. */
export const showsApiPorts = (node, agentDoc) =>
  !!node?.agent_ref && node.kind !== 'org' && !isMethodKind(node.kind) && familyOf(node, agentDoc) === 'api' && agentDoc.on_local_model !== true

/** 사용자가 부르는 이름 — 로스터 `name` 이 원천(Del 에서 고칠 수 있는 유일한 이름). 카탈로그 `harness_name` 은 폴백. */
export const agentDisplayName = (agentDoc, agentRef = null) =>
  agentDoc?.name || agentDoc?.harness_name || agentRef || ''

const letters = (text) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')

/** 역할 제목이 없는 노드의 이름 - id 를 사람 말로(`debater_a` → `Debater A`). 에이전트의 이름에서 딴 id 는 그 이름 그대로 쓴다(`qwen3_0_6b` → `Qwen3 0.6B`, 둘째 노드
 *  `qwen3_0_6b2` → `Qwen3 0.6B 2`) - id 는 이름의 점과 대소문자를 잃고, 내 모델의 이름에는 판 번호가 있다. 글자가 다르면 사람이 지은 id 라 id 를 따른다 */
export function nodeIdName(id, agentDoc = null) {
  const human = humanizeId(id), name = String(agentDoc?.name || '').trim()
  const of = letters(name), whole = letters(human)
  if (!of || !whole.startsWith(of)) return human
  const copy = whole.slice(of.length)
  return !copy ? name : /^\d+$/.test(copy) ? `${name} ${copy}` : human
}

/** 이름이 같은 에이전트가 둘 이상일 때만 그 줄들의 이름 뒤에 id 를 붙인 이름표 - 평소에는 이름만 보인다(D742).
 *  같은지는 앞뒤 공백 · 겹친 공백 · 대소문자를 무시해 잰다(화면 읽기 프로그램은 대소문자를 가르지 않는다). 이름이 곧 id 인 줄(로스터에 없는 주인)은 이미 하나뿐이라 그대로다.
 *  `entries` 는 `[{ id, name }]`(같은 id 는 첫 것만 센다)이고 id → `{ name, label, clash }` 를 돌려준다. 지우기 · 저장처럼 대상을 가르는 단추의 접근성 이름도 `label` 을 쓴다 -
 *  이름이 같은 두 에이전트의 줄이 화면에서도 접근성 이름에서도 같아져 엉뚱한 쪽을 고르지 않게 */
export function agentLabels(entries = []) {
  const key = (name) => name.trim().replace(/\s+/g, ' ').toLowerCase()
  const names = new Map()
  for (const entry of entries || []) {
    if (entry?.id && !names.has(entry.id)) names.set(entry.id, String(entry.name || entry.id))
  }
  const counts = new Map()
  for (const name of names.values()) counts.set(key(name), (counts.get(key(name)) || 0) + 1)
  return new Map([...names].map(([id, name]) => {
    const clash = counts.get(key(name)) > 1 && name !== id
    return [id, { name, clash, label: clash ? `${name} (${id})` : name }]
  }))
}

/** 팀에 유효 전송로가 pty 인 에이전트 노드가 하나라도 있나 — Run 이 대화 보기(D790)를 스스로 여는 조건. */
export const hasPtyNode = (nodes = [], agentBy = {}) =>
  nodes.some((n) => n && n.kind !== 'human' && n.kind !== 'function' && n.kind !== 'org' && !isMethodKind(n.kind)
    && effectiveTransport(n, agentBy[n.agent_ref]) === 'pty')

/** run 을 `full` 로 시작해도 명령을 돌리지 못하는 에이전트를 말하는 한 줄, 없으면 '' - 사람의 설정을 그대로 쓰는 에이전트는 그 자리의 Permission 이 `full` 일 때만
 *  돌린다(D111, 서버의 `permissions.granted` 4). 로스터에 없는 자리는 말하지 않는다 */
export function editsOnlyLine(nodes = [], agentBy = {}) {
  const held = nodes.filter((n) => n?.agent_ref && !n.permission && agentBy[n.agent_ref] && effectiveHarnessMode(n, agentBy[n.agent_ref]) === 'inherit')
  const names = [...new Set(held.map((n) => agentDisplayName(agentBy[n.agent_ref], n.agent_ref)))]
  const whole = names.length > 1 && held.length === nodes.filter((n) => n?.kind !== 'human').length
  if (whole || names.length === 1) return `${whole ? 'This team' : names[0]} uses your own settings, so it only edits files`
  const listed = names.length > 2 ? `${names.slice(0, 2).join(', ')} and ${names.length - 2} more` : names.join(' and ')
  return listed && `${listed} use your own settings, so they only edit files`
}

/** 인스펙터의 세부 모델 후보 — `["agent-default"]` 하나뿐이면(카탈로그의 "에이전트가 스스로 고른다" 표지) 빈 목록. */
export const submodelChoices = (entry) => {
  const subs = Array.isArray(entry?.submodels) ? entry.submodels.filter(Boolean) : []
  return subs.length === 1 && subs[0] === 'agent-default' ? [] : subs
}

export const rosterById = (roster = []) => Object.fromEntries((roster || []).map((a) => [a.id, a]))
