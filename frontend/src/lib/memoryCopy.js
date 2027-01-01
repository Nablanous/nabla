// Settings › Memory(옛 Memory 탭)의 글을 정하는 순수 판정(UI8 S65) - 기억 카드의 열거 값(`kind` · `status`)과 꼬리의 "누가 저장했나", 검색이 어떻게 맞췄나.
// React 도 document 도 부르지 않는다 - 노드 시험이 표로 잰다(tests/surface/test_runs_audit_memory_copy_logic.py).
// 서버가 내는 값(`provenance` · `kind` · `status` · `mode`)은 그대로이고 보이는 글만 바꾼다. 모르는 값은 풀어 쓴 키가 글이 된다 - 새 값이 생겨도 화면은 죽지 않는다.

const words = (key) => {
  const t = (typeof key === 'string' ? key : '').replace(/[._:/-]+/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase()
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : ''
}
const text = (v) => (typeof v === 'string' ? v.trim() : '')

// 범위의 글 - 카드의 꼬리표와 필터가 같은 말을 쓴다. 공유 범위(D543)의 필터는 그 범위가 켜진 설치에서만 선다
const SCOPES = new Map(Object.entries({ personal: 'Personal', task: 'Task', agent: 'Agent', workspace: 'Workspace', org: 'Organization' }))
export const memoryScopeLabel = (scope) => SCOPES.get(scope) || words(scope)

// 목록의 거름(D770) - 과제 기억을 프로젝트의 것과 그 밖(일 · 대화 · 팀)으로 가른다. 서버에는 `scope` 와 `place` 로 간다
const FILTERS = new Map(Object.entries({ project: { scope: 'task', place: 'project' }, task: { scope: 'task', place: 'task' } }))
export const memoryFilter = (value) => FILTERS.get(value) || { scope: text(value), place: '' }

/** 과제 기억의 열쇠가 가리키는 것 - project | team | task */
export const memoryKeyKind = (key) => (/^project:/.test(text(key)) ? 'project' : /^(team|squad):/.test(text(key)) ? 'team' : 'task')

const nameOf = (agentName, id) => {
  try { return text(agentName(id)) } catch { return '' }        // 이름을 못 찾으면 일반 낱말이다
}

/** 기억이 놓인 자리 - 프로젝트 · 팀 · 에이전트는 이름(`place_name`, 로스터 에이전트는 `agentName`)이고 모르면 일반 낱말이다. 열쇠는 쓰지 않는다 */
export function memoryPlace(memory, agentName = () => '') {
  const name = text(memory?.place_name)
  if (memory?.scope === 'agent') return name || nameOf(agentName, text(memory.owner_agent_id).replace(/^(roster|personal):/, '')) || memoryScopeLabel('agent')
  if (memory?.scope === 'task') return name || memoryScopeLabel(memoryKeyKind(memory.task_id))
  return memoryScopeLabel(memory?.scope)
}

// 지식의 성격(`category`) - 없는 옛 semantic 기억은 Fact 라고 짐작하지 않고 비운다. `episodic` 은 일어난 일(`Event`)이다
const NATURES = new Map(Object.entries({ decision: 'Decision', fact: 'Fact', procedure: 'How-to' }))
export function memoryNature(memory) {
  const category = text(memory?.category)
  if (category) return NATURES.get(category) || words(category)
  return text(memory?.kind) === 'episodic' ? 'Event' : ''
}

// 성격 거름의 값 → 서버 검색 매개변수(`category` 또는 `kind=episodic`)
const NATURE_FILTERS = new Map(Object.entries({
  decision: { category: 'decision', kind: '' },
  fact: { category: 'fact', kind: '' },
  procedure: { category: 'procedure', kind: '' },
  episodic: { category: '', kind: 'episodic' },
}))
export const memoryNatureFilter = (value) => NATURE_FILTERS.get(text(value)) || { category: '', kind: '' }

// 목록은 기본으로 은퇴한(retired) 기억을 내지 않는다(팀 기억은 Show retired 를 켜면 나온다) - 확인했나 아니냐에 더해 은퇴를 말한다
const STATUSES = new Map(Object.entries({ confirmed: 'Confirmed', inferred: 'Unconfirmed', retired: 'Retired' }))
export const memoryStatusLabel = (status) => STATUSES.get(status) || words(status)

/** 카드 꼬리의 "누가 저장했나". 에이전트면 이름(`agentName(id)` 나 서버가 붙인 `agent_name` - 모르면 이름 없이 `an agent`), 연결이면 연결 이름, 아니면 출처.
 *  `agent:<id>` · `conn:<id>` 같은 열쇠는 쓰지 않는다. 어떤 입력에도 던지지 않는다. `me` 는 보는 사람의 id 다 - 주인의 화면에는 없다. */
export function savedBy(memory, agentName = () => '', me = '') {
  const p = memory?.provenance && typeof memory.provenance === 'object' ? memory.provenance : null
  const agent = text(p?.agent) || text(memory?.agent)
  if (agent) {
    if (agent === 'nabla:run-capture') return 'Saved from a run'
    if (agent === 'nabla:chat-capture') return 'Saved from a chat'
    const name = nameOf(agentName, agent) || text(memory?.agent_name)
    return name ? `Saved by ${name}` : 'Saved by an agent'
  }
  const connection = text(p?.connection)
  if (connection) return `Saved by ${text(memory?.agent_name) || `connection ${connection}`}`
  const origin = text(p?.origin) || text(memory?.provenance)
  // 팀 기억은 동료가 남길 수 있다 - 사람 칸(`person`)은 쓴 사람이고 주인의 쓰기에는 없다. 사람 id 는 글에 싣지 않는다
  if (origin === 'human' && text(p?.person) && text(p?.person) !== text(me)) return 'Saved by a team member'
  if (origin === 'human' && !text(p?.person) && text(me)) return 'Saved by the owner'
  switch (origin) {
    case '': case 'human': return 'Saved by you'
    case 'agent_api': return 'Saved by an agent'
    case 'run_promotion': return 'Saved from a run'
    case 'import': return 'Imported'
    default: return `Saved · ${words(origin).toLowerCase()}`
  }
}
