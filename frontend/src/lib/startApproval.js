// 시작 승인의 순수 판정 한 곳 - 바깥(봇 · ChatGPT · Claude 의 Nabla MCP)에서 시작한 코딩 일과 personal 봇의 팀 실행 요청은 사람이 승인해야 시작한다.
// 어느 Task 가 기다리는가 · 승인 창에 서는 차례 · 서버의 `start_view` 를 조건 블록(에이전트 · 모델 · 강도 · 권한 · 폴더 · 요청한 쪽)으로 읽는 일.
// React · api.js 를 부르지 않는다 - node 시험(tests/surface/test_inbox_copy_logic.py)이 표로 잰다. 서버 문서는 바깥 경계라 어떤 칸이 빠져도 던지지 않게 여기서 한 번 읽고,
// 화면 부품은 이 꼴을 그대로 믿는다.
import { humanizeId } from './format.js'
import { agentNameOf, effortName, modelLabelOf } from './chatStatus.js'
import { connectionLabel, folderLabel, permissionWord } from './inboxCopy.js'

const str = (v) => (typeof v === 'string' ? v.trim() : '')
const obj = (v) => (v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {})
const order = (a, b) => (a < b ? -1 : a > b ? 1 : 0)

/** Nabla 가 모델 · 강도를 넘기지 않아 그 CLI 가 자기 기본으로 도는 칸의 글. */
export const CLI_DEFAULT = 'CLI default'

const waiting = (task) => obj(task).status === 'requested' && obj(obj(task).approval).state === 'pending'
export const isRunRequestTask = (task) => obj(obj(task).source).kind === 'run_request'

/** Inbox 의 `Tasks to approve` 카드 - 바깥에서 시작한 일이 시작 승인을 기다린다. 팀 실행 요청은 제 카드(`Team runs to approve`)가 따로라 뺀다. */
export const isStartApproval = (task) => obj(task).start_approval === true && waiting(task) && !isRunRequestTask(task)

/** 승인 창이 여는 Task - 시작 승인과 personal 봇의 팀 실행 요청 둘 다. */
export const awaitsStart = (task) => waiting(task) && (isRunRequestTask(task) || obj(task).start_approval === true)

/** 승인 창의 차례 - 기다리는 것만, 두 종류를 섞어 오래된 것이 먼저(만든 시각, 같으면 id). 서버의 목록 정렬과 같은 글자 비교다. */
export function approvalQueue(tasks) {
  return (Array.isArray(tasks) ? tasks : []).filter(awaitsStart)
    .sort((a, b) => order(str(a.created_at), str(b.created_at)) || order(str(a.id), str(b.id)))
}

/** 모델 칸 - 값이 없으면 그 CLI 의 기본이다. 이름은 그 에이전트가 도는 모델 행(로스터의 `engine.model_id`)의 `submodel_labels` 에서 풀고, 못 풀면 받은 이름 그대로. */
export function modelWord(model, agentId, roster = [], models = []) {
  const slug = str(model)
  if (!slug) return CLI_DEFAULT
  const agent = (Array.isArray(roster) ? roster : []).find((a) => a && a.id === str(agentId))
  const entry = str(obj(obj(agent).engine).model_id)
  return entry ? modelLabelOf(models, entry, slug) : slug
}

/** 강도 칸 - `xhigh` 는 `Extra high`, 값이 없으면 그 CLI 의 기본. */
export const effortWord = (effort) => effortName(effort) || CLI_DEFAULT

/**
 * 특화 에이전트의 기반 이름 - 하네스 카탈로그로 찾아 들인 기반이 아닌 등록인데 같은 모델 행(`engine.model_id`)을 도는 기반이 로스터에 있으면 그 기반의 이름.
 * 기반 자신이거나 기반을 못 찾으면 ''. 서버가 `start_view` 에 `base_name` 을 실어 주는 자리에서는 그것을 쓰고, 이 판정은 서버 칸이 없는 handoff 카드의 몫이다.
 */
export function baseAgentName(agent, roster = []) {
  const a = obj(agent)
  if (obj(a.provenance).source === 'harness-catalog') return ''
  const model = str(obj(a.engine).model_id)
  if (!model) return ''
  const base = (Array.isArray(roster) ? roster : []).find((b) => b && b.id !== a.id
    && obj(b.provenance).source === 'harness-catalog' && str(obj(b.engine).model_id) === model)
  return base ? str(base.name) || humanizeId(base.id) : ''
}

/**
 * 서버의 `start_view` → 조건 블록의 꼴 `{ kind, name, nodes, folder, requester }`. 읽을 수 없으면 null 이다(부르는 쪽은 승인을 켜지 않는다).
 *   nodes   `{ id, label, agent, basedOn, pool, model, effort, permission, askedModel, askedEffort }` - 모두 그릴 글이다. 모델 · 강도가 null 이면 `CLI default`.
 *           `pool` 은 리더가 그 노드를 넘길 수 있는 다른 에이전트의 이름들이다(없으면 빈 글) - 실행 중에 고르므로 그 에이전트의 모델 · 강도는 여기서 정해지지 않는다.
 *           `asked*` 는 요청한 쪽이 청한 모델 · 강도가 실제로 돌 것과 다를 때만 있다(에이전트 하나인 일에서만 - 팀은 노드마다 갈린다).
 *   labels  노드 id → 역할 제목(팀 실행 요청의 `run_request_view` 가 준다). 없으면 노드 id 를 낱말로 푼다.
 */
export function startConditions(view, { roster = [], models = [], labels = {} } = {}) {
  const v = obj(view)
  const target = obj(v.target)
  if (target.kind !== 'agent' && target.kind !== 'team') return null
  const rows = (Array.isArray(v.nodes) ? v.nodes : []).filter((n) => n && typeof n === 'object' && !Array.isArray(n))
  if (!rows.length) return null
  const single = target.kind === 'agent'
  const asked = obj(v.requested)
  const nodes = (single ? rows.slice(0, 1) : rows).map((n) => {
    const model = modelWord(n.model, n.agent_id, roster, models)
    const effort = effortWord(n.effort)
    const askedModel = single && str(asked.model) && str(asked.model) !== str(n.model) ? modelWord(asked.model, n.agent_id, roster, models) : ''
    const askedEffort = single && str(asked.effort) && str(asked.effort) !== str(n.effort) ? effortWord(asked.effort) : ''
    return {
      id: str(n.id),
      label: str(obj(labels)[str(n.id)]) || humanizeId(n.id),
      agent: str(n.agent_name) || agentNameOf(roster, n.agent_id) || 'Unknown agent',
      basedOn: n.specialized === true ? str(n.base_name) : '',
      pool: (Array.isArray(n.pool) ? n.pool : []).map((id) => agentNameOf(roster, id) || humanizeId(id)).filter(Boolean).join(', '),
      model, effort,
      permission: permissionWord(n.permission),
      askedModel: askedModel === model ? '' : askedModel,
      askedEffort: askedEffort === effort ? '' : askedEffort,
    }
  })
  const requester = obj(v.requester)
  return {
    kind: target.kind,
    name: str(target.name) || humanizeId(target.id),
    nodes,
    folder: folderLabel(v.workspace, ''),     // 서버가 싣는 것은 늘 별칭 꼴(`nabla` · `nabla/docs`)이다 - 절대 경로가 오지 않는다. 없으면 새 스크래치 폴더
    requester: connectionLabel({ connection: requester.connection, service: requester.service }),
  }
}

/**
 * Del 의 handoff 카드의 조건 - 터미널은 그 CLI 의 기본 모델 · 강도로 열린다. 폴더 · 승인 줄은 카드가 고칠 수 있게 스스로 그린다.
 * 대화 칸은 첫 턴이 입력창의 칩과 같은 값으로 도니 부르는 쪽이 `running`(`rosterChoices` 의 `{ submodel, effort }`)을 넘긴다. 빈 칸은 터미널과 같이 그 CLI 의 기본이다.
 */
export function handoffConditions(name, agent, roster = [], running = null, models = []) {
  const run = obj(running)
  return {
    kind: 'agent',
    name: str(name),
    nodes: [{ id: '', label: '', agent: str(name), basedOn: baseAgentName(agent, roster), pool: '',
      model: modelWord(run.submodel, obj(agent).id, roster, models), effort: effortWord(run.effort),
      permission: '', askedModel: '', askedEffort: '' }],
    folder: null,
    requester: '',
  }
}
