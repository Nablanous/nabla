// 채팅 안의 빌더 카드 저장 길(계약 `runtime/docs/nabla/interface.md` 6절). 꼴 바꾸기는 builderDocs.js.
import { api } from '../../api.js'
import AgentLogo from '../../components/AgentLogo.jsx'
import { readDecisionApis } from '../../lib/decisionApis.js'
import { otherFaces } from '../../lib/agentPictures.js'
import { refreshEvals, refreshRegistry, refreshSkills, refreshTeams } from '../../lib/liveData.js'
import { openProvider } from '../connect-apps/openStep.js'
import { refreshEngineAgents } from '../engine-chat/engineStatus.js'
import { appConnections } from './appConnections.js'
import { cardRuns, keptFor, saving } from './cardSaves.js'
import { hostSource } from './hostSource.js'
import { knownApp, knownTool } from './knownApp.jsx'
import { agentChanges, agentSaves, answersTo, loadDocs, newFaces, programsThere } from './newAgents.js'

const bases = hostSource(async () => {
  const [{ baseAgentChoices, builderBases }, { roster, models }, { agents: engineAgents, installed, connectable }, keysRes] =
    await Promise.all([loadDocs(), refreshRegistry(), api.engine.agents(), api.apiKeys().catch(() => null)])
  const statuses = Object.fromEntries(await Promise.all(baseAgentChoices(roster, engineAgents)
    .map(async ({ id }) => [id, await api.agentStatus(id).catch(() => null)])))
  return builderBases({ roster, models, engineAgents, statuses, apiKeys: keysRes?.keys ?? [], installed, connectable })
})

const saved = answersTo(async ({ team, workflow }) => {
  const { savedBuild } = await loadDocs()
  const read = (id) => id && api.structure(id).then(savedBuild, (error) => {
    if (error.status !== 404) throw error
  })
  const [savedTeam, savedWorkflow] = await Promise.all([read(team), read(workflow)])
  return { team: savedTeam, workflow: savedWorkflow }
}, { most: Infinity })

// ── 스웜 카드(D808)와 시험 카드(D806) ──
const LOOK_AGAIN_MS = 2_000                              // 도는 동안 진행을 다시 묻는 간격
const WORKERS_MS = 15_000                                // 고른 것이 바뀔 때마다 모두의 사용량을 다시 재지 않는다
const TOOLS_AGAIN_MS = 5_000                             // 이 PC 에 없는 도구가 있는 동안 다시 보는 간격

const { look: swarmLook, moving: movingSwarm } = cardRuns({
  page: ({ thread, item }) => api.engine.swarm(thread, item), models: async () => (await refreshRegistry()).models, againMs: LOOK_AGAIN_MS,
})

const swarmWorkers = keptFor(WORKERS_MS, () => api.swarmWorkers())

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

const testPlan = answersTo(async (ask) => {
  const [docs, { models }] = await Promise.all([loadDocs(), refreshRegistry()])
  return docs.testPlan(ask, await orRefused(api.planEval(docs.testAsk(ask)), [400, 404]), models)
})

const runOf = (card) => swarmLook(card).current().data.run.id

const agentsChanged = () => Promise.allSettled([refreshEngineAgents(), refreshRegistry(true)])

const providerLook = answersTo(async (name) => (await import('../agent-hub/connect/readProvider.jsx')).readProvider(name))

const creating = ({ plan, send, exists, conflict }, refresh, verb = 'create') => saving(verb, async (docs, ...args) => {
  const planned = plan(docs, ...args)
  try {
    await send(planned)
  } catch (error) {
    if (error.status !== 409) throw error
    // 저장소 잠금도 409다. 다른 문서를 실제로 읽었을 때만 ID 충돌로 바꾼다.
    const match = await exists(planned, docs).catch(() => undefined)
    if (match) return
    if (match === false && conflict) throw Object.assign(new Error(conflict), { status: 409 })
    throw error
  }
}, refresh)

const matchesDocument = async (doc, { holds }) => holds(await api.structure(doc.meta.id), doc)

const creatingStructure = (kind, plan) => creating({
  conflict: `A ${kind} with this ID already exists`,
  plan,
  send: api.saveStructure,
  exists: matchesDocument,
}, async () => {
  // 목록을 기다리다 탭이 닫혀도 카드에는 이미 완료된 저장 결과가 남아야 한다.
  void refreshTeams(true).catch(() => {})
})

const agents = agentSaves({ api, models: async () => (await refreshRegistry().catch(() => null))?.models ?? [] })

const saveTeam = creatingStructure('team', (docs, team) => docs.teamDocument(team))

export const chatBuilder = {
  agentChanges: agentChanges(api.engine.decideCapability, agentsChanged),
  bases,
  saved,
  faces: (agents) => newFaces(agents, otherFaces(agents.map(({ id }) => id))),
  knownApp,
  knownTool,
  // 카드에 제안한 판과 같은 도구의 이름과 수신 회사만 보낸다.
  decisionTool: answersTo(async ({ tool, version }) => {
    if (!/^[a-z0-9_][a-z0-9_-]{0,63}$/.test(tool)) return null
    const saved = await api.studioTools.get(tool)
    return saved.operation === 'decision' && saved.version === version
      ? { name: saved.name, destination: saved.destination } : null
  }),
  tools: programsThere(api.engine.expertTools, TOOLS_AGAIN_MS),
  saveSkill: creating({
    plan: (docs, skill) => ({ fields: docs.skillFields(skill), source: 'builder',
      ...(skill.icon && /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/.test(skill.icon) ? { icon: skill.icon } : {}),
      ...(skill.target_agent_id ? { target_agent_id: skill.target_agent_id } : {}) }),
    send: (body) => api.createSkill(body),
    exists: async ({ fields, target_agent_id }, { holds }) => holds((await api.skill(fields.name)).fields, fields)
      && (!target_agent_id || (await api.studioSkills.get(fields.name)).attachedAgentIds.includes(target_agent_id)),
  }, refreshSkills),
  // 카드에는 회사와 모델만 준다. 키 상태와 예산은 보내지 않는다.
  providerLogo: AgentLogo,
  decisionProviders: async () => (await readDecisionApis())?.providers.map(({ provider, model, destination }) => ({ provider, model, destination })) || [],
  /** 코드와 Decision 카드(D805, D921). 저장한 뒤 답을 놓쳤으면 같은 것이 이미 서 있다. */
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
  matchesAgent: async (agent, model) => agents.matches(await loadDocs(), agent, model),
  saveAgent: saving('create', agents.save, () => Promise.allSettled([agentsChanged(), refreshSkills(true)])),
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
  saveWorkflow: creatingStructure('workflow', (docs, workflow) => docs.workflowDocument(workflow)),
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
  /** 공급자를 잇는 카드(D880) - 설치 · 로그인 · 키 · 켜기는 Nabla 의 창(ConnectProviderWindow.jsx)이 사람에게서 받고, 창은 남은 걸음을 곧바로 시작한다. 설치만은 카드가 그 명령을
   *  보였을 때(`command`)다 - 보이지 않은 명령은 창이 펴 두고 누름을 기다린다(D699 1) */
  connect: {
    look: providerLook,
    async run(name, command = null) {
      const source = providerLook(name)
      // 새 에이전트의 카드는 그 공급자를 아직 읽지 않았다 - 창은 읽은 한 벌로 선다
      if (!source.current().data) await source.refresh()
      const provider = source.current().data
      if (!provider) throw new Error(`Couldn't read ${name}`)
      openProvider.current()?.done()
      const agentId = await openProvider.ask({ provider: { ...provider, command } })
      // 그냥 닫은 창은 어디까지 됐는지 다시 읽고 나서 다음 걸음을 보인다. 이어졌으면 카드가 곧바로 답한다
      const read = source.refresh()
      if (agentId === null) await read
      else void agentsChanged().then(() => bases.refresh())
      return agentId
    },
  },
  swarm: {
    look: swarmLook,
    crew: swarmCrew,
    bill: async (agent, billing) => {
      await api.declareBilling(agent, billing)
      swarmWorkers.forget()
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
