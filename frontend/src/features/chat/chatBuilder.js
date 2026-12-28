// 채팅 안의 빌더 카드 저장 길(계약 `runtime/docs/nabla/interface.md` 6절). 꼴 바꾸기는 builderDocs.js.
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { newFace } from '../../lib/agentFaces.js'
import { otherFaces } from '../../lib/agentPictures.js'
import { refreshEvals, refreshRegistry, refreshSkills, refreshTeams } from '../../lib/liveData.js'
import { openProvider } from '../connect-apps/openStep.js'
import { refreshEngineAgents } from '../engine-chat/engineStatus.js'
import { appConnections } from './appConnections.js'
import { hostSource } from './hostSource.js'
import { knownApp, knownTool } from './knownApp.jsx'

// Agent Hub 의 만들기 코드가 딸려 오므로 카드가 부를 때 내려받는다 - Chat 의 첫 묶음에 싣지 않는다
const loadDocs = () => import('./builderDocs.js')

const bases = hostSource(async () => {
  const [{ baseAgentChoices, builderBases }, { roster, models }, { agents: engineAgents }, keysRes] =
    await Promise.all([loadDocs(), refreshRegistry(), api.engine.agents(), api.apiKeys().catch(() => null)])
  const statuses = Object.fromEntries(await Promise.all(baseAgentChoices(roster, engineAgents)
    .map(async ({ id }) => [id, await api.agentStatus(id).catch(() => null)])))
  return builderBases({ roster, models, engineAgents, statuses, apiKeys: keysRes?.keys ?? [] })
})

const savedSources = new Map()
function saved({ team, workflow }) {
  const key = `${team} ${workflow}`
  if (!savedSources.has(key)) {
    savedSources.set(key, hostSource(async () => {
      const { savedBuild } = await loadDocs()
      const read = (id) => id && api.structure(id).then(savedBuild, (error) => {
        if (error.status !== 404) throw error
      })
      const [savedTeam, savedWorkflow] = await Promise.all([read(team), read(workflow)])
      return { team: savedTeam, workflow: savedWorkflow }
    }))
  }
  return savedSources.get(key)
}

// ── 스웜 카드(D808)와 시험 카드(D806) ── 시작한 뒤의 읽기 · 이어 하기 · 멈춤은 둘이 같다
const LOOK_AGAIN_MS = 2_000                              // 도는 동안 진행을 다시 묻는 간격
const WORKERS_MS = 15_000                                // 고른 것이 바뀔 때마다 모두의 사용량을 다시 재지 않는다
const CREWS = 24                                         // 고른 것마다의 답을 몇 벌까지 들고 있는가
const TOOLS_AGAIN_MS = 5_000                             // 이 PC 에 없는 도구가 있는 동안 다시 보는 간격

const swarmLooks = new Map()
function swarmLook({ thread, item }) {
  const key = `${thread} ${item}`
  if (!swarmLooks.has(key)) {
    swarmLooks.set(key, hostSource(async () => {
      const [docs, page] = await Promise.all([loadDocs(), api.engine.swarm(thread, item)])
      return docs.swarmLook(page, page.run?.test ? (await refreshRegistry()).models : [])
    }, { every: (look) => (look?.run?.status === 'running' ? LOOK_AGAIN_MS : null) }))
  }
  return swarmLooks.get(key)
}

let swarmSeats = null
function swarmWorkers() {
  if (swarmSeats === null || Date.now() - swarmSeats.at > WORKERS_MS) {
    const seats = { at: Date.now(), read: api.swarmWorkers() }
    seats.read.catch(() => { if (swarmSeats === seats) swarmSeats = null })
    swarmSeats = seats
  }
  return swarmSeats.read
}

/** 물은 것마다의 답 - 최근 `CREWS` 벌만 든다 */
function answersTo(read, options) {
  const kept = new Map()
  return (ask) => {
    const key = JSON.stringify(ask)
    const source = kept.get(key) ?? hostSource(() => read(ask), options)
    kept.delete(key)
    kept.set(key, source)
    if (kept.size > CREWS) kept.delete(kept.keys().next().value)
    return source
  }
}

/** 요청의 답 `{plan}` 이나, 물은 것을 고쳐야 풀리는 거절의 까닭 `{refused}` */
const orRefused = (request, statuses) => request.then((plan) => ({ plan }), (error) => {
  if (!statuses.includes(error.status)) throw error
  return { refused: error.message }
})

const swarmCrew = answersTo(async (ask) => {
  const [docs, { models }] = await Promise.all([loadDocs(), refreshRegistry()])         // 카드의 새 얼굴도 이 로스터를 본다
  // 스웜을 돌리는 엔진이 없는 판은 둘 다 404 고, 그 까닭이 카드에 선다(D807)
  const [survey, answer] = await Promise.all([orRefused(swarmWorkers(), [404]), orRefused(api.swarmSuggest(docs.swarmQuestion(ask)), [400, 404])])
  return docs.swarmCrew(survey.plan, answer, models, ask)
})

/** 카드에 실린 전문 도구가 이 PC 에 있는가(D843) - 설치는 대화의 에이전트가 하므로, 없는 것이 있는 동안 다시 보아 카드가 끝난 것을 스스로 알아챈다 */
const expertTools = answersTo(async (ids) => (await api.engine.expertTools(ids)).tools,
  { every: (tools) => (tools?.some(({ here }) => !here) ? TOOLS_AGAIN_MS : null) })

const testPlan = answersTo(async (ask) => {
  const [docs, { models }] = await Promise.all([loadDocs(), refreshRegistry()])
  return docs.testPlan(ask, await orRefused(api.planEval(docs.testAsk(ask)), [400, 404]), models)
})

/** 스웜 하나를 움직이고 카드의 진행을 새로 읽는다. 비용 승인을 기다리면 null 이다. `fixable` 은 에이전트가 계획을 고쳐야 풀리는 거절이다 */
async function movingSwarm(card, doing, send, fixable = [400]) {
  let runId
  try {
    runId = await send()
  } catch (error) {
    if (error?.code === 'needs_cost_approval') return null
    // 까닭 전문은 그런 거절에만 싣는다 - 같은 것이 되풀이되면 카드가 그것을 에이전트에게 넘긴다
    throw new Error(errorText(error, { doing }).line, { cause: fixable.includes(error?.status) ? error.message : undefined })
  }
  await swarmLook(card).refresh()
  return runId
}
const runOf = (card) => swarmLook(card).current().data.run.id

const agentsChanged = () => Promise.allSettled([refreshEngineAgents(), refreshRegistry(true)])

const providerLook = answersTo(async (name) => (await import('../agent-hub/connect/readProvider.jsx')).readProvider(name))

const saving = (verb, request, refresh) => async (thing, ...rest) => {
  let result
  try {
    result = await request(await loadDocs(), thing, ...rest)
  } catch (error) {
    const label = thing.title ?? thing.name
    const { line } = errorText(error, { doing: `${verb} ${label}` })
    throw new Error(line, { cause: error?.status < 500 ? error.message : undefined })
  }
  await refresh(true).catch(() => {})
  return result
}

const creating = ({ plan, send, exists }, refresh, verb = 'create') => saving(verb, async (docs, ...args) => {
  const planned = plan(docs, ...args)
  try {
    await send(planned)
  } catch (error) {
    if (error.status !== 409 || !await exists(planned, docs).catch(() => false)) throw error
  }
}, refresh)

const matchesDocument = async (doc, { holds }) => holds(await api.structure(doc.meta.id), doc)

const creatingStructure = (plan) => creating({
  plan,
  send: api.saveStructure,
  exists: matchesDocument,
}, async () => {
  // 목록을 기다리다 탭이 닫혀도 카드에는 이미 완료된 저장 결과가 남아야 한다.
  void refreshTeams(true).catch(() => {})
})

async function savedRoster(id) {
  return api.rosterAgent(id).catch((error) => {
    if (error?.status === 404) return null
    throw error
  })
}

// 응답을 놓친 등록의 확인과 409 재시도는 같은 계획 대조를 쓴다. 확인은 읽기만 한다.
async function apiPlan(docs, agent, model) {
  const registry = await refreshRegistry().catch(() => null)
  const doc = docs.apiAgentDoc(agent, model, registry?.models ?? [])
  const wantedPrompt = String(agent.instructions || '').trim()
  const newSkills = (agent.newSkills ?? []).map(docs.newSkillFields)
  return { doc, newSkills, wantedPrompt }
}

async function matchesSkills(docs, skills) {
  for (const { icon, ...skill } of skills ?? []) {
    if (!docs.holds((await api.skill(skill.name)).fields, skill)) return false
    if (icon && (await api.studioSkills.get(skill.name)).icon !== icon) return false
  }
  return true
}

async function matchesApiAgent(docs, existing, { doc, newSkills, wantedPrompt }) {
  if (!docs.sameApiAgent(existing, doc)) return false
  const prompt = await api.agentSystemPrompt(doc.id)
  return String(prompt?.text || '').trim() === wantedPrompt && matchesSkills(docs, newSkills)
}

async function saveApiAgent(docs, agent, model) {
  const plan = await apiPlan(docs, agent, model)
  const { doc, newSkills, wantedPrompt } = plan
  const existing = await savedRoster(doc.id)
  if (!existing) {
    const saved = await api.saveRosterAgent({ ...doc, studio: { newSkills, instructions: wantedPrompt } })
    if (saved?.id !== doc.id) throw new Error("Couldn't verify the new agent")
  } else if (!await matchesApiAgent(docs, existing, plan)) {
    throw Object.assign(new Error('That name is already taken.'), { status: 409 })
  }
}

async function matchingEngineAgent(docs, planned, roster) {
  const [{ agents }, { text }] = await Promise.all([api.engine.agents(), api.agentSystemPrompt(planned.id)])
  const registered = agents.find(({ agentId }) => agentId === planned.id)
  // 빌더가 지은 글틀은 에이전트에 적히고, 따로 저장한 도구는 그 도구에 붙은 에이전트가 적힌다
  const named = planned.studioToolIds ?? []
  const listed = named.filter((id) => roster.studioToolIds?.includes(id))
  if (!docs.sameEngineAgent(registered, roster, text, { ...planned, studioToolIds: listed })) return null
  for (const id of named.filter((id) => !listed.includes(id))) {
    if (!(await api.studioTools.get(id)).attachedAgentIds.includes(planned.id)) return null
  }
  if (!await matchesSkills(docs, planned.newSkills)) return null
  for (const tool of planned.newTools ?? []) {
    const existing = await api.studioTools.get(tool.id)
    if (!docs.holds(existing, tool) || !existing.attachedAgentIds.includes(planned.id)) return null
  }
  for (const tool of planned.studioTools ?? []) {
    const existing = (await api.skill('studio_tool_' + tool.id)).fields
    if (existing.title !== tool.title || existing.description !== tool.description || existing.procedure !== tool.template.trim()) return null
  }
  return registered
}

const storeTeam = creatingStructure((docs, team) => docs.teamDocument(team))
// 팀이 서기 전에 켠다 - 사람이 곧바로 말을 걸어도 리더가 모두에게 일을 넘길 수 있다. 다시 눌러도 같은 자리다
const openMembers = saving('create', async (_docs, _team, agents) => {
  for (const id of agents) await api.engine.setAgent(id, { delegatable: true })
}, refreshEngineAgents)
/** `opens` 는 카드가 다른 에이전트의 일도 맡게 된다고 알린 팀원이다 - 사람이 그 카드에서 팀을 만들 때 `Allow delegation` 이 켜진다 */
const saveTeam = async (team, opens = []) => {
  if (opens.length) await openMembers(team, opens)
  return storeTeam(team)
}

export const chatBuilder = {
  bases,
  saved,
  /** 새 에이전트들의 얼굴, 받은 차례로 - 이미 있는 에이전트와도 서로와도 갈린다. 카드가 보인 이 얼굴로 저장한다 */
  faces(agents) {
    const others = otherFaces(agents.map(({ id }) => id))
    return agents.map((agent) => {
      const face = newFace(agent, others)
      others.push(face)
      return { profileIcon: face.icon, profileColor: face.color, profileHead: face.head }
    })
  },
  knownApp,
  knownTool,
  tools: expertTools,
  saveSkill: creating({
    plan: (docs, skill) => ({ fields: docs.skillFields(skill), source: 'builder',
      ...(skill.icon && /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/.test(skill.icon) ? { icon: skill.icon } : {}),
      ...(skill.target_agent_id ? { target_agent_id: skill.target_agent_id } : {}) }),
    send: (body) => api.createSkill(body),
    exists: async ({ fields, target_agent_id }, { holds }) => holds((await api.skill(fields.name)).fields, fields)
      && (!target_agent_id || (await api.studioSkills.get(fields.name)).attachedAgentIds.includes(target_agent_id)),
  }, refreshSkills),
  /** 새 도구, 또는 `baseVersion` 이 가리키는 저장된 도구의 새 코드(D805). 저장한 뒤 답을 놓쳤으면 같은 것이 이미 서 있다 */
  saveTool: creating({
    plan: (_docs, tool) => tool,
    send: ({ id, ...fields }) => (fields.baseVersion ? api.studioTools.update(id, fields) : api.studioTools.create({ id, ...fields, source: 'builder' })),
    exists: async ({ baseVersion, target_agent_id, ...fields }, { holds }) => {
      const current = await api.studioTools.get(fields.id)
      return holds(current, fields) && (!target_agent_id || current.attachedAgentIds.includes(target_agent_id))
    },
  }, refreshEngineAgents, 'save'),
  async decideCapability(decision) {
    const result = await api.engine.decideCapability(decision)
    if (result.status === 'applied') {
      await Promise.allSettled([refreshSkills(true), refreshEngineAgents(), refreshRegistry(true)])
    }
    return result
  },
  async matchesAgent(agent, model) {
    const roster = await savedRoster(agent.id)
    if (!roster) return false
    const docs = await loadDocs()
    if (model.kind === 'api') return matchesApiAgent(docs, roster, await apiPlan(docs, agent, model))
    return !!await matchingEngineAgent(docs, docs.agentBody(agent, model), roster)
  },
  saveAgent: saving('create', async (docs, agent, model, onRegistered) => {
    if (model?.kind === 'api') {
      await saveApiAgent(docs, agent, model)
      onRegistered?.()
      return { agentId: agent.id, instanceId: null, defaultProjectId: null, chatAvailable: false }
    }
    const planned = docs.agentBody(agent, model)
    let registered
    try {
      registered = await api.engine.createAgent(planned)
    } catch (error) {
      if (error.status !== 409) throw error
      registered = await api.rosterAgent(planned.id)
        .then((roster) => matchingEngineAgent(docs, planned, roster))
        .catch(() => null)
      if (!registered) throw error
    }
    if (registered?.agentId !== planned.id) throw new Error("Couldn't verify the new agent")
    onRegistered?.()
    return {
      agentId: registered.agentId,
      instanceId: registered.instanceId ?? null,
      defaultProjectId: null,
      chatAvailable: registered.enabled === true && !registered.refusal,
    }
  }, () => Promise.allSettled([agentsChanged(), refreshSkills(true)])),
  saveTeam,
  async matchesStructure(input) {
    const docs = await loadDocs()
    const doc = 'steps' in input ? docs.workflowDocument(input) : docs.teamDocument(input)
    try {
      return await matchesDocument(doc, docs)
    } catch (error) {
      if (error.status === 404) return false
      throw error
    }
  },
  saveWorkflow: creatingStructure((docs, workflow) => docs.workflowDocument(workflow)),
  saveEval: creating({
    plan: (docs, item) => docs.evalDefinition(item),
    send: (definition) => api.createEval({ definition }),
    exists: async (definition, { holds }) => holds(await api.eval(definition.id), definition),
  }, refreshEvals),
  attachEval: saving('attach', async (_docs, { id: value }, { target, targetId: id }) => {
    if (target === 'agent') {
      const { base_version } = await api.rosterAgent(id)
      return api.patchAgentAttachment(id, { field: 'evals', value, base_version })
    }
    const { graph, base_version } = await api.structure(id)
    return api.patchTeamAttachment(id, { field: 'evals', value, node_id: graph.final_output, base_version })
  }, refreshEvals),
  apps: appConnections,
  /** 공급자를 잇는 카드(D880) - 설치 · 로그인 · 키 · 켜기는 Nabla 의 창(ConnectProviderWindow.jsx)이 사람에게서 받고, 창은 카드가 보인 걸음을 곧바로 시작한다 */
  connect: {
    look: providerLook,
    async run(name) {
      const source = providerLook(name)
      openProvider.current()?.done()
      const agentId = await openProvider.ask({ provider: source.current().data })
      // 그냥 닫은 창은 어디까지 됐는지 다시 읽고 나서 다음 걸음을 보인다. 이어졌으면 카드가 곧바로 답한다
      const read = source.refresh()
      if (agentId === null) await read
      else void agentsChanged()
      return agentId
    },
  },
  swarm: {
    look: swarmLook,
    crew: swarmCrew,
    bill: async (agent, billing) => {
      await api.declareBilling(agent, billing)
      swarmSeats = null
    },
    start: (card, order) => movingSwarm(card, 'start the swarm', async () => {
      const { swarmStart } = await loadDocs()
      return (await api.engine.startSwarm(swarmStart(card, order))).run.run_id
    }),
    resume: (card) => movingSwarm(card, 'resume the swarm', async () => (await api.resumeRun(runOf(card))).run_id),
    stop: (card) => movingSwarm(card, 'stop the swarm', async () => { await api.stopRun(runOf(card)) }),
  },
  test: {
    plan: testPlan,
    // 고친 평가가 그새 또 바뀌었거나(409) 지워졌으면(404) 에이전트가 다시 읽어야 한다
    start: (card, order) => movingSwarm(card, 'start the test', async () => {
      const { testStart } = await loadDocs()
      return (await api.engine.startTest(testStart(card, order))).run.run_id
    }, [400, 404, 409]),
    apply: (card, test) => movingSwarm(card, 'set the agent up', async () => {
      await api.applyEvalRun(test)
      await agentsChanged()
    }),
  },
}
