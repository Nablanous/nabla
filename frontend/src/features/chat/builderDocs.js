// Chat 빌더 카드 꼴 변환(순수 모듈, React/api.js 미사용). 시험: tests/surface/test_chat_builder_logic.py
import { defaultModelName, submodelLabel } from '../../lib/format.js'
import { allowedEfforts } from '../../lib/chatModel.js'
import { computeLayers } from '../../lib/graph.js'
import { dynamicWorkflowEffort } from '../../lib/models.js'
import { submodelChoices } from '../../lib/nodeFamily.js'
import { conductorOf, isPool, poolMembers } from '../../lib/orchestration.js'
import { modelName, modelParts } from '../../lib/swarmLabels.js'
import { blankTeam, poolTeam } from '../../lib/teamDoc.js'
import { baseAgentChoices, ceilingOf, ceilingsOn, chatModelId, modelChoicesFor, personOnly, specializedBody } from '../agent-hub/engineAgent.js'
import { SUPPORTED_API_PROVIDERS, apiProviderByRowId, apiProviderSpec, canonicalProviderId } from './studioAgentOpener.js'

export { baseAgentChoices }

const normalizeIds = (list) => [...new Set((Array.isArray(list) ? list : []).map((s) => String(s || '').trim()).filter(Boolean))].sort()
const normalizeSkills = (list) => [...new Set(normalizeIds(list).map((n) => (n.endsWith('.md') ? n : `${n}.md`)))].sort()
const sameList = (a, b) => a.length === b.length && a.every((v, i) => v === b[i])
const trimmed = (v) => (typeof v === 'string' ? v.trim() : '')
const exactModel = (v) => trimmed(v) || null

const DRIVER = { claude: 'claudeAgent', codex: 'codex', antigravity: 'antigravity', dsh: 'acpRegistry' }
// Nabla 가 스스로 띄우는 하네스(D880)와 그 모델이 적힌 카탈로그 행. 아직 잇지 않은 PC 에서도 카드에 서고, 카드가 그 자리에서 이어 준다
const OWN_HARNESS_MODELS = { dsh: 'dsh-acp' }
// 그 하네스를 지금 시작할 수 없다는 거절 - 기본 에이전트의 스위치(`disabled`)나 엔진이 아직 뜨는 중이라는 말은 그것으로 지은 에이전트를 막지 않는다
const CANT_START = new Set(['not_installed', 'key_missing', 'signed_out', 'cannot_start', 'engine_outdated'])
const OWN_HARNESS_MODES = ['approval-required', 'auto-accept-edits', 'full-access']
const HTTP_ADAPTER_FORMATS = new Set(['openai_compat', 'anthropic'])

const apiModelRow = (models, spec) => {
  const list = Array.isArray(models) ? models : []
  return list.find((m) => m && m.id === spec.modelRowId && m.interface === 'api')
    || list.find((m) => m && m.interface === 'api' && m.provider === spec.id && HTTP_ADAPTER_FORMATS.has(m.api?.format))
    || null
}

const discontinuedModelIds = (row) => {
  const retired = row?.retire_after
  if (!retired || typeof retired !== 'object' || Array.isArray(retired)) return []
  return [...new Set(Object.keys(retired).map((id) => String(id || '').trim()).filter(Boolean))]
}

/** 카드가 새 에이전트의 자리로 고르는 목록(계약 6절 `BuilderBase`). `installed` 와 `connectable` 은 `GET /api/engine/agents` 의 답이다 */
export function builderBases({ roster, models, engineAgents, statuses, apiKeys, installed = [], connectable = [] }) {
  const here = baseAgentChoices(roster, engineAgents, statuses)
  const unconnected = connectable.filter(({ id }) => Object.hasOwn(OWN_HARNESS_MODELS, id) && !here.some((base) => base.harness_id === id))
    .map(({ id, name, agentId }) => ({ id: agentId || id, name, harness_id: id, engine: { model_id: OWN_HARNESS_MODELS[id] }, unconnected: true }))
  const refusalOf = (id) => installed.find(({ agentId }) => agentId === id)?.refusal?.code
  const ownHarness = (base) => (Object.hasOwn(OWN_HARNESS_MODELS, base.harness_id) ? {
    ready: !base.unconnected && statuses[base.id]?.logged_in !== false && !CANT_START.has(refusalOf(base.id)),
    supportedRuntimeModes: OWN_HARNESS_MODES, connect: base.harness_id,
    ...(personOnly(connectable, base.harness_id) ? { personOnly: true } : {}),
  } : {})
  const engineBases = [...here, ...unconnected].map((base) => {
    const { entry, choices } = modelChoicesFor(models, base)
    const discontinued = discontinuedModelIds(entry)
    const retiredSet = new Set(discontinued.map((id) => id.toLowerCase()))
    const activeChoices = choices.filter((name) => !retiredSet.has(name.toLowerCase()) && chatModelId(entry, name))
    const first = base.engine?.submodel || defaultModelName(entry)
    return {
      id: base.id, name: base.name || base.id, driver: DRIVER[base.harness_id], kind: 'engine', provider: base.harness_id,
      ready: statuses[base.id]?.logged_in !== false,
      ...ownHarness(base),
      ...(entry?.model_disabled === true ? { disabled: true } : {}),
      ...(discontinued.length ? { discontinued } : {}),
      models: [...activeChoices].sort((a, b) => (b === first) - (a === first))
        .map((name) => ({ id: chatModelId(entry, name), name: submodelLabel(entry, name), efforts: allowedEfforts(entry, name, 'inherit') })),
    }
  })
  if (!Array.isArray(apiKeys)) return engineBases
  const configuredEnvs = new Set(apiKeys.filter((k) => k?.configured === true && typeof k.env === 'string' && k.env).map((k) => k.env))
  const configuredProviders = new Set(apiKeys.filter((k) => k?.configured === true && typeof k.provider === 'string').map((k) => canonicalProviderId(k.provider)).filter(Boolean))
  const apiBases = Object.values(SUPPORTED_API_PROVIDERS).flatMap((spec) => {
    const row = apiModelRow(models, spec)
    if (!row) return []
    const keyEnv = row.api?.api_key_env || spec.apiKeyEnv
    const discontinued = discontinuedModelIds(row)
    const retiredSet = new Set(discontinued.map((id) => id.toLowerCase()))
    const rawChoices = Array.isArray(row.submodels) ? row.submodels.filter((id) => typeof id === 'string' && id.trim()) : []
    const first = row.api?.model || defaultModelName(row)
    const unique = [...new Set(first ? [first, ...rawChoices] : rawChoices)].filter((id) => !retiredSet.has(id.toLowerCase()))
    return [{
      id: row.id, name: spec.label, driver: spec.driver, kind: 'api', provider: spec.id,
      ready: configuredEnvs.has(keyEnv) || configuredProviders.has(spec.id),
      ...(row.model_disabled === true ? { disabled: true } : {}),
      ...(discontinued.length ? { discontinued } : {}),
      models: unique.map((id) => ({ id, name: submodelLabel(row, id), efforts: allowedEfforts(row, id, 'inherit') })),
    }]
  })
  return [...engineBases, ...apiBases]
}

export const skillFields = ({ name, title, description, whenToUse, tools, task, procedure, checks }) =>
  ({ name, title, description, when_to_use: whenToUse, tools, task, procedure, checks })

export const newSkillFields = (skill) => ({
  ...skillFields(skill),
  ...(skill.icon && /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/.test(skill.icon) ? { icon: skill.icon } : {}),
})

const profileFields = ({ profileIcon, profileColor, profileHead }) => ({
  ...(profileIcon ? { profileIcon } : {}),
  ...(profileColor ? { profileColor } : {}),
  ...(profileHead ? { profileHead } : {}),
})
export const studioTools = (agent) => (agent.items ?? [])
  .filter((item) => item.selected && item.kind === 'tool' && item.mode === 'create' && item.template)
  .map(({ id, title, description, template }) => ({ id, title, description, template }))

export const studioToolIds = (agent) => (agent.items ?? [])
  .filter((item) => item.selected && item.kind === 'tool' && item.mode === 'attach' && item.id.startsWith('studio_tool_'))
  .map(({ id }) => id.slice('studio_tool_'.length))

/** 카드의 계획에 든 글 - 다른 컴퓨터는 저장된 글을 돌려주지 않고 이것과 같은지만 답한다(D886, backend/away_agents.py 의 `check`) */
export function plannedTexts(plan) {
  const { name, description, instructions, newSkills = [], newTools = [] } = plan
  const skills = newSkills.map(newSkillFields).map(({ icon, ...fields }) => [fields.name, { fields, icon }])
  const templates = studioTools(plan).map(({ id, template, ...fields }) => ['studio_tool_' + id, { fields: { ...fields, procedure: template } }])
  return {
    agent: { name, description: description ?? '', instructions: instructions ?? '' },
    skills: Object.fromEntries([...skills, ...templates]),
    tools: Object.fromEntries(newTools.map((tool) => [tool.id, tool])),
  }
}

// 늘 묻는 권한(approval-required)은 그 기반의 가장 좁은 상한이다
const RUNTIME_MODE_CEILING = {
  'approval-required': null,
  'auto-accept-edits': 'edits',
  auto: 'full',
  'full-access': 'full',
}

const resolvedRuntimeMode = (agent, runtimeMode) => {
  const candidate = runtimeMode ?? agent?.runtimeMode
  if (typeof candidate === 'string' && Object.hasOwn(RUNTIME_MODE_CEILING, candidate)) return candidate
  return agent?.access === 'edits' ? 'auto-accept-edits' : 'approval-required'
}

export const agentBody = (agent, { base, provider, model, effort, runtimeMode }) => {
  const mode = resolvedRuntimeMode(agent, runtimeMode)
  return {
    ...profileFields(agent),
    ...(agent.newSkills?.length ? { newSkills: agent.newSkills.map(newSkillFields) } : {}),
    ...(agent.newTools?.length ? { newTools: agent.newTools } : {}),
    ...(studioToolIds(agent).length ? { studioToolIds: studioToolIds(agent) } : {}),
    ...(studioTools(agent).length ? { studioTools: studioTools(agent) } : {}),
    id: agent.id,
    ...specializedBody({
      ...agent, soul: agent.instructions, baseAgent: base, model, effort: effort ?? agent.effort,
      skills: [...(agent.newSkills || []).map((skill) => skill.name), ...(agent.skills || [])],
      mcp: agent.tools, ceiling: RUNTIME_MODE_CEILING[mode] ?? ceilingsOn(provider)[0].value,
    }),
    ...(mode === 'auto' ? { runtimeModeCeiling: 'auto' } : {}),
  }
}

export function apiAgentDoc(agent, { base, provider, model, effort } = {}, models = []) {
  const spec = apiProviderSpec(provider) || apiProviderByRowId(base)
  if (!spec) throw Object.assign(new Error("That provider isn't supported yet."), { status: 400 })
  const exactModel = typeof model === 'string' ? model.trim() : ''
  if (!exactModel) throw Object.assign(new Error('Choose a model first.'), { status: 400 })
  const row = apiModelRow(models, spec)
  const format = row?.api?.format === 'anthropic' || spec.format === 'anthropic' ? 'anthropic' : 'openai_compat'
  const modelRowId = row?.id || spec.modelRowId
  const apiKeyEnv = row?.api?.api_key_env || spec.apiKeyEnv
  const skills = normalizeSkills([...(agent.newSkills || []).map((skill) => skill.name), ...(agent.skills || [])])
  const mcp = normalizeIds(agent.tools)
  return {
    ...profileFields(agent),
    id: agent.id, name: trimmed(agent.name), description: trimmed(agent.description), runtime: format,
    engine: { model_id: modelRowId, model: exactModel, submodel: exactModel, submodels: [exactModel] },
    harness: { ...((effort ?? agent.effort) ? { effort: effort ?? agent.effort } : {}), ...(skills.length ? { skills } : {}), ...(mcp.length ? { mcp } : {}) },
    capabilities: { agentic: false, supports_session: false, workspace: 'none', permission: 'unenforced' },
    auth: apiKeyEnv ? { api_key_env: apiKeyEnv } : {},
    source: 'user',
  }
}

export const evalDefinition = ({ id, name, description, criteria }) => ({
  schema_version: 1, id, display_name: name, description, kind: 'rubric', applies_to: 'node_output', version: 0,
  criteria: criteria.map((text, index) => ({ id: `criterion_${index + 1}`, description: text })),
})

export function teamDocument({ id, name, goal, lead, members }) {
  const doc = poolTeam({ name, goal, lead, members: members.map(({ agent, role, task }) => ({ agent_ref: agent, role: { title: role }, role_prompt: task })) })
  doc.meta.id = id
  return doc
}

// 앞 단계의 일을 검사하는 단계(sendBack). 뒤 단계는 검사 단계의 출력만 받으므로 통과한 글 전문을 answer 로 넘긴다
const CHECK_NODE = {
  output_contract: 'structured_json',
  output_schema: {
    verdict: 'pass|fail',
    failed_items: 'list - what does not pass; empty when it passes',
    feedback: 'str - what to change, as instructions for the step that does the work again; empty when it passes',
    answer: 'str - the checked work in full and unchanged when it passes; empty otherwise',
  },
  display_field: 'answer', memory: 'stateless', transport: 'headless',
}
const SEND_BACK_ROUNDS = 2
const FEEDBACK_CHARS = 16000
// cap 이 없는 엣지는 4000자에서 잘린다 - 잘린 글은 검사할 수도, 그대로 넘길 수도 없다
const CHECKED_WORK_CHARS = 40000

export function workflowDocument({ id, name, description, steps }) {
  const doc = blankTeam(name)
  Object.assign(doc.meta, { id, description })
  const checks = new Set(steps.filter((step) => step.sendBack).map((step) => step.id))
  const decisions = new Set(steps.filter((step) => step.decision).map((step) => step.id))
  const nodes = steps.map((step) => ({
    id: step.id, kind: 'agent', agent_ref: step.agent, role: { title: step.name }, role_prompt: step.task,
    ...(step.sendBack && CHECK_NODE),
    ...(step.decision && { decision: step.decision, output_contract: 'structured_json' }),
  }))
  // 카드 복구에서도 입력으로 받은 임의의 식을 엣지에 싣지 않는다.
  const routes = new Map(['yes', 'no', 'unsure'].map((answer) => [answer, `output.route == '${answer}'`]))
  for (const step of steps) {
    const gated = step.after.some((from) => decisions.has(from))
    if ((gated && step.after.length !== 1) || (step.when !== undefined && (!gated || !routes.has(step.when))) ||
        (step.decision && (step.sendBack || (step.decision.input === 'handoff' && !step.after.length)))) {
      throw new Error('Check the Decision step and its route.')
    }
  }
  const edges = steps.flatMap((step) => [
    ...step.after.map((from, index) => ({
      from, to: step.id,
      transfer: { mode: 'relay', payload: 'full', ...((checks.has(from) || step.sendBack) && { cap: CHECKED_WORK_CHARS }) },
      ...(checks.has(from) && { condition: "output.verdict == 'pass'" }),
      ...(decisions.has(from) && { condition: routes.get(step.when ?? 'yes') }),
      // 들어오는 엣지마다 달면 엣지마다 묻는다 - 마지막 하나에만 단다
      ...(step.approval && index === step.after.length - 1 && { approval: true, handoff: { goal: step.approval } }),
    })),
    ...(step.sendBack ? [{
      from: step.id, to: step.sendBack.to, condition: "output.verdict != 'pass'", max_iterations: step.sendBack.rounds ?? SEND_BACK_ROUNDS,
      transfer: { mode: 'relay', payload: 'structured_json', cap: FEEDBACK_CHARS },
    }] : []),
  ])
  // 러너는 병렬 그룹의 노드만 함께 돌린다 - 카드가 나란히 그린 단계(같은 층)를 그룹 하나로 묶는다.
  // 그룹은 통째로만 건너뛸 수 있어 조건 엣지를 받지 못한다 - 검사를 기다리는 단계는 하나씩 돈다
  const { layer } = computeLayers(nodes, edges)
  const columns = []
  for (const { id, after } of steps) if (!after.some((from) => checks.has(from) || decisions.has(from))) (columns[layer[id]] ??= []).push(id)
  const parallel_groups = columns.filter((ids) => ids.length > 1).map((ids, index) => ({ id: `together_${index + 1}`, nodes: ids }))
  const last = nodes.at(-1).id
  // 검사를 끝내 통과하지 못한 실행의 답은 멈춘 검사의 것이다 - 출력이 있는 첫 후보가 답이라 뒤의 검사부터 적는다
  const stops = steps.filter((step) => step.id !== last &&
    (step.sendBack || step.decision || step.after.some((from) => decisions.has(from)))).map((step) => step.id).reverse()
  doc.graph = { nodes, edges, parallel_groups, final_output: last, ...(stops.length ? { final_outputs: [last, ...stops] } : {}) }
  return doc
}

// 저장할 때마다 Nabla 가 새로 매기는 판 번호
const SAVE_COUNTS = new Set(['base_version', 'version'])

/** 409 재시도 시 기존 엔진 에이전트가 계획의 기반 에이전트 · 정확한 모델 · 설정과 완전히 같은지 잰다 */
export function sameEngineAgent(row, savedRoster, savedPrompt, planned) {
  if (!row || !savedRoster || !planned || row.agentId !== planned.id) return false
  if (savedRoster.agent_class === 'base' || savedRoster.provenance?.made_as === 'base') return false
  if (row.enabled !== true || row.refusal || row.baseAgentId !== planned.baseAgent) return false
  const wanted = exactModel(planned.model)
  return exactModel(row.model) === wanted
    && (row.baseDriver === DRIVER.antigravity || exactModel(savedRoster.engine?.submodel) === wanted)      // Antigravity 의 저장된 모델은 이름이고 카드의 것은 id 다
    && exactModel(savedRoster.harness?.effort) === exactModel(planned.effort)
    && sameList(savedRoster.studioToolIds ?? [], [...(planned.studioToolIds ?? []), ...(planned.studioTools ?? []).map(({ id }) => id)])
    && trimmed(row.name) === trimmed(planned.name)
    && trimmed(row.description) === trimmed(planned.description)
    && trimmed(savedPrompt) === trimmed(planned.instructions)
    && ceilingOf(row) === ceilingOf(planned)
    && (row.runtimeModeCeiling === 'auto') === (planned.runtimeModeCeiling === 'auto')
    && sameList(normalizeSkills(savedRoster.harness?.skills), normalizeSkills(planned.skills))
    && sameList(normalizeIds(savedRoster.harness?.mcp), normalizeIds(planned.mcp))
}

/** API 키 커스텀 에이전트 중복 확인 - 정확한 모델 · 공급자 행 · 스킬/MCP 목록까지 일치해야 같은 편으로 친다 */
export function sameApiAgent(existing, doc) {
  if (!existing || !doc || existing.agent_class === 'base' || existing.provenance?.made_as === 'base') return false
  return trimmed(existing.name) === trimmed(doc.name)
    && trimmed(existing.description) === trimmed(doc.description)
    && exactModel(existing.harness?.effort) === exactModel(doc.harness?.effort)
    && existing.runtime === doc.runtime
    && existing.engine?.model_id === doc.engine.model_id
    && exactModel(existing.engine?.model) === exactModel(doc.engine.model)
    && exactModel(existing.engine?.submodel) === exactModel(doc.engine.submodel)
    && trimmed(existing.auth?.api_key_env) === trimmed(doc.auth?.api_key_env)
    && sameList(normalizeSkills(existing.harness?.skills), normalizeSkills(doc.harness?.skills))
    && sameList(normalizeIds(existing.harness?.mcp), normalizeIds(doc.harness?.mcp))
}

/** Nabla 에 있는 것이 카드의 계획 그대로인가. Nabla 가 더한 칸과 앞뒤 공백은 보지 않는다 */
export function holds(saved, planned) {
  if (typeof planned === 'string') return typeof saved === 'string' && saved.trim() === planned.trim()
  if (planned === null || typeof planned !== 'object') return saved === planned
  if (Array.isArray(planned) && saved?.length !== planned.length) return false
  return Object.entries(planned).every(([key, value]) => value === undefined || (SAVE_COUNTS.has(key) && !(key === 'version' && planned.tool)) || holds(saved?.[key], value))
}

// ── 스웜 카드(D808) ── 카드의 낱말(access · doneWhen · pieces · specialists · atOnce)과 서버의 것(permission · done · items · experts · max_workers)을 잇는다. tools(D805)와 사람이 정한 모델(chosen)은 두 쪽이 같다
const PERMISSION = { read: 'research', edits: 'edits', full: 'full' }
const accessOf = (permission) => Object.keys(PERMISSION).find((access) => PERMISSION[access] === permission) ?? 'read'
const NO_SEATS = { workers: [], defaults: { max_workers: 0 } }
const SWARM_ENDS = new Set(['completed', 'usage_limited', 'stopped'])
const sum = (rows, count) => rows.reduce((total, row) => total + count(row), 0)

// 목록을 주면 나누는 단계가 없어, 전문가는 이름이 적힌 조각만 맡는다
const swarmWork = ({ pieces = [], specialists = [], tools, chosen }) => {
  const items = [...pieces, ...specialists.flatMap(({ name, pieces: own = [] }) => own.map((task) => ({ task, worker: name })))]
  return {
    ...(items.length ? { items } : {}),
    ...(specialists.length ? { experts: specialists.map(({ pieces: own, ...expert }) => expert) } : {}),
    ...(tools?.length ? { tools } : {}),
    ...(chosen?.length ? { chosen } : {}),
  }
}

/** 누가 무엇으로 일하는지 묻는 본문 - 시작할 때와 같은 글이라 카드에 보인 대로 돈다. `agents` 가 없으면 스스로 끼는 모두다 */
export const swarmQuestion = ({ goal, agents, ...work }) => ({ task: goal, agents: agents ?? [], ...swarmWork(work) })

export const swarmStart = ({ thread, item }, { title, goal, doneWhen, agents, access, checkPieces, atOnce, ...work }) => ({
  thread, item, goal, permission: PERMISSION[access],
  swarm: {
    title, agents, ...swarmWork(work), ...(doneWhen.length ? { done: doneWhen } : {}), ...(checkPieces ? { check: 'peer' } : {}),
    ...(atOnce ? { max_workers: atOnce } : {}),
  },
})

/** 카드의 스웜이 어디까지 왔는가. 시험(`run.test`)이면 센 것은 조각이 아니라 답이고, `models` 는 그 채점표의 모델 이름을 푼다 */
export function swarmLook({ run, permission }, models = []) {
  const { phase = null, paused = false, held_by: held = null, counts, goal = [] } = run?.swarm ?? {}
  const answers = run?.test?.result.setups
  return {
    access: accessOf(permission),
    run: run && {
      id: run.run_id, goal: run.goal, phase, paused, held,
      done: answers ? sum(answers, ({ asked, open }) => asked - open) : counts?.done ?? 0,
      total: answers ? sum(answers, ({ asked }) => asked) : counts?.total ?? 0,
      status: run.state === 'running' ? 'running' : SWARM_ENDS.has(run.status) ? run.status : 'failed',
      points: goal.map(({ text, state, why = null }) => ({ text, state, why })),
      error: run.error, resetsAt: run.resets_at, canResume: run.can_resume,
      test: run.test ? testRun(run.test, models) : null,
    },
  }
}

/** 그 에이전트를 이 스웜에서 돌릴 수 있는 모델들과 저마다 받는 강도. 터미널로만 도는 에이전트의 모델은 스웜이 정하지 못한다 */
function modelsFor(row, models) {
  const entry = models.find(({ id }) => id === modelParts(row.model)[0])
  if (!row.coordinator || !entry) return []
  const gone = new Set(discontinuedModelIds(entry))
  return submodelChoices(entry).filter((name) => !gone.has(name)).map((name) => ({
    id: name, name: modelName(`${entry.id}:${name}`, models),
    efforts: allowedEfforts(entry, name, 'inherit').filter((effort) => effort !== dynamicWorkflowEffort(entry)),
  }))
}

/** 이 목표(`ask`)에 누가 무엇으로 일하는가. `plan` 은 `swarmQuestion` 의 답이고, 서버가 거절했으면 `refused` 가 그 까닭이다 */
export function swarmCrew({ workers, defaults } = NO_SEATS, { plan = null, refused = null }, models, { agents, chosen = [] } = {}) {
  const rows = new Map(workers.map((row) => [row.id, row]))
  const picks = new Map((plan?.models?.workers ?? []).map((pick) => [pick.agent, pick]))
  // 추천은 모델 이름만 준다(`gpt-6.3-astra`) - 어느 하네스의 것인지는 그 에이전트의 줄이 안다
  const runsOn = (row, pick) => ({
    model: modelName(pick?.model ? `${modelParts(row?.model)[0]}:${pick.model}` : row?.model, models) || null,
    effort: pick?.effort ?? null, why: pick?.why ?? (row?.held ? [row.held] : []),
  })
  // 거절당했으면 물은 그대로 보인다 - 사람이 카드에서 고쳐 다시 묻는다
  const joined = plan?.agents ?? [...new Set([...(agents ?? workers.filter((row) => row.default).map(({ id }) => id)), ...chosen.map(({ agent }) => agent)])].filter((id) => rows.get(id)?.usable)
  const asked = new Set(workers.filter((row) => !row.held || joined.includes(row.id)).map((row) => row.ask).filter(Boolean))   // 답하면 낄 계정마다 한 번만 묻는다(D863)
  const most = Math.min(defaults.max_workers ?? Infinity, plan?.can_start ?? Infinity)        // 정한 수가 없으면(Auto) 서버의 어림만 말한다. 그것도 모르면 말하지 않는다
  return {
    agents: workers.filter((row) => row.usable).map((row) => ({
      id: row.id, name: row.name, ...runsOn(row, picks.get(row.id)), left: row.remaining ?? null, metered: row.metered, joins: row.default,
      easier: picks.get(row.id)?.good_enough === false, models: modelsFor(row, models), modelId: picks.get(row.id)?.model ?? (modelParts(row.model)[1] || null),
    })),
    away: workers.filter((row) => !row.usable && !asked.has(row.id)).map(({ id, name, why }) => ({ id, name, reason: why })),
    asks: [...asked].map((id) => ({ id, name: rows.get(id)?.name ?? id })),
    joined,
    lead: plan?.coordinator ?? null,
    leadsOn: plan?.models?.coordinator ? runsOn(rows.get(plan.coordinator), plan.models.coordinator) : null,
    specialists: (plan?.experts ?? []).map((expert) => ({ name: expert.name, agent: expert.agent, ...runsOn(rows.get(expert.agent), expert) })),
    tools: [...(plan?.tools ?? []), ...(plan?.programs ?? [])],
    missing: (plan?.missing ?? []).map(({ id, name, does, cost, link }) => ({ id, name, does, cost, link })),
    atOnce: most > 0 && Number.isFinite(most) ? most : null,
    problem: refused,
  }
}

// ── 시험 카드(D806) ── 견줄 설정 하나는 (갈래, 에이전트, 모델, 강도)로 정해진다. 카드는 그 넷을 적은 id 만 돌려주고, 본문은 여기서 다시 짓는다
const CHECKS = {
  answer: (equals) => ({ kind: 'text', equals }),
  number: ({ equals, within }) => ({ kind: 'number', equals, ...(within === undefined ? {} : { within }) }),
  tool: ({ id, answerAs, given, expect }) => ({ kind: 'tool', tool: id, answer_as: answerAs, ...(given ? { given } : {}), expect }),
  points: (points) => ({ kind: 'points', points }),
}
const testCase = ({ id, task, source, ...rest }) => {
  const way = Object.keys(CHECKS).find((key) => rest[key] !== undefined)
  return { id, task, ...(source ? { source } : {}), ...(way ? { check: CHECKS[way](rest[way]) } : {}) }
}

/** 무엇을 시험하는가 - 계획을 물을 때(`compare`)도 시작할 때(`setups`)도 같은 본문이다. 문제가 딸려 왔으면 그 정의를, 아니면 저장된 평가의 id 를 싣는다. 고친 평가(`baseVersion`)는 말하지 않은 칸이 저장된 그대로다 */
export function testAsk({ agent, name, evalId, description, tasks, baseVersion, compare, setups, stakes, fields, repeat, access }) {
  const picks = setups
    ? setups.map((id) => { const [kind, by, model, effort] = JSON.parse(id); return kind === 'other' ? { kind, agent: by, model, effort } : { kind } })
    : compare?.map(({ plain, agent: by, model, effort }) => (plain ? { kind: 'plain' } : { kind: 'other', agent: by, model, effort }))
  return {
    agent, permission: PERMISSION[access],
    ...(tasks ? { definition: {
      schema_version: 1, id: evalId, display_name: name, kind: 'tasks', applies_to: 'node_output', version: baseVersion ?? 0, tasks: tasks.map(testCase),
      ...(description || !baseVersion ? { description: description ?? name } : {}),
    } } : { eval: evalId }),
    ...(picks ? { compare: picks } : {}), ...(stakes ? { stakes } : {}), ...(fields?.length ? { fields } : {}), ...(repeat ? { repeat } : {}),
  }
}

export const testStart = ({ thread, item }, order) => ({ thread, item, ...testAsk(order) })

const testModel = ({ entry, model }, models) => (model ? modelName(`${entry}:${model}`, models) || model : null)
const testSetup = (row, models) => ({
  id: JSON.stringify([row.kind, row.agent, row.model, row.effort]), kind: row.kind, agent: row.agent, harness: row.harness,
  model: testModel(row, models), effort: row.effort, differs: row.differs,
})
const testTask = ({ id, task, kind, expected, source }) => ({ id, task, expected, judged: kind === 'points', source })

/** 시작하면 무엇과 무엇을 견주는가. `plan` 은 `testAsk` 의 답이고, 서버가 거절했으면 `refused` 가 그 까닭이다 */
export function testPlan({ name }, { plan = null, refused = null }, models) {
  const { eval: of, agent, tasks = [], setups = [], judge, problems = [] } = plan ?? {}
  return {
    name: of?.name ?? name, agent: agent?.name ?? null, tasks: tasks.map(testTask),
    setups: setups.map((row) => ({
      ...testSetup(row, models), picked: row.picked, blocked: row.blocked, left: row.remaining, metered: row.metered, behind: row.good_enough === false,
      why: row.why, without: row.left_out,
    })),
    checker: judge ? [judge.harness, testModel(judge, models)].filter(Boolean).join(' · ') : null,
    repeat: plan?.repeat ?? 1, most: plan?.most.calls ?? 0, refused: plan?.left ?? [],
    problem: refused ?? (problems.join('\n') || null),
  }
}

const MISSED = new Set(['wrong', 'unsure', 'lost'])

/** 지금까지의 채점표 - 끝나기 전에는 고르지도 덧붙이지도 않는다. 같은 까닭의 덧붙임은 한 줄로 더한다 */
function testRun({ id, eval: of, tasks, setups, rows, result, use, used }, models) {
  const ids = new Map(setups.map((row) => [row.key, testSetup(row, models)]))
  const scores = new Map(result.setups.map((line) => [line.key, line]))
  const notes = new Map()
  for (const { kind, count, tasks: named = [] } of result.notes) notes.set(kind, (notes.get(kind) ?? 0) + (count ?? named.length))
  return {
    id, name: of.name, tasks: tasks.map(testTask),
    setups: setups.map(({ key }) => ({ ...ids.get(key), right: scores.get(key).right, graded: scores.get(key).graded })),
    pick: result.pick && { setup: ids.get(result.pick.key).id, because: result.pick.because, tasks: result.pick.tasks ?? null },
    notes: [...notes].map(([kind, count]) => ({ kind, count })),
    missed: rows.filter(({ state }) => MISSED.has(state)).map((row) => ({ task: row.case, setup: ids.get(row.setup).id, state: row.state, answer: row.got ?? '', reason: row.reason ?? '' })),
    use: use && { setup: ids.get(use.setup).id, how: use.how },
    used: used && { setup: ids.get(used.setup).id, how: used.how, agent: used.agent, name: used.name, without: used.left_out },
  }
}

/** 저장된 팀 · 워크플로 → 요약 카드의 꼴. 노드는 앞선 것부터다 */
export function savedBuild(doc) {
  const members = poolMembers(doc)
  const { layer, loops, fwd } = computeLayers(doc.graph.nodes, doc.graph.edges)
  const lead = isPool(doc) ? members.find((node) => node.id === conductorOf(doc)) : null
  return {
    id: doc.meta.id,
    name: doc.meta.name,
    lead: lead?.agent_ref ?? null,
    nodes: [...members].sort((a, b) => layer[a.id] - layer[b.id]).map((node) => {
      const into = fwd.filter((edge) => edge.to === node.id)
      const gate = into.find((edge) => edge.approval)
      const when = /^output\.route == '(yes|no|unsure)'$/.exec(into[0]?.condition)?.[1]
      // 조건이 없는 되돌림은 검사가 아니다(감독자 · 집계)
      const back = doc.graph.edges.find((edge, index) => loops.has(index) && edge.from === node.id && edge.condition)
      return {
        id: node.id,
        agent: node.agent_ref || '',
        name: node.role?.title || node.id,
        after: into.map((edge) => edge.from),
        ...(node.decision && { decision: node.decision }),
        ...(when && { when }),
        ...(back && { sendBack: { to: back.to, rounds: back.max_iterations } }),
        ...(gate && { approval: gate.handoff?.goal || node.role?.title || node.id }),
      }
    }),
  }
}
