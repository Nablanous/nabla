// 본인의 다른 컴퓨터에서 도는 대화에 선 카드의 길(D886) - 그 컴퓨터의 목록에서 고르고 그 컴퓨터에 저장한다. 문은 그 컴퓨터에 있고(backend/away_agents.py · away_cards.py · away_runs.py),
// 여기는 그것을 이 PC 의 카드와 같은 규칙(newAgents.js · cardSaves.js)에 잇는다. 이 PC 의 에이전트 · 모델 · 키는 하나도 보지 않는다. 못 한 까닭을 가르는 규칙은 awayDoor.js 다.
//
// 저장은 모두 다시 눌러도 하나다: 같은 것이 이미 있으면 그 컴퓨터가 그것으로 답한다. 닫힌 창이 다시 열려 카드가 먼저 확인하는 것은 에이전트(`matchesAgent`)와 팀(`matchesStructure`)이다.
import { computerApi } from '../../api.js'
import { savedThere } from './agentsThere.js'
import { appConnections } from './appConnections.js'
import { reading, sending } from './awayDoor.js'
import { cardRuns, keptFor, saving } from './cardSaves.js'
import { hostSource } from './hostSource.js'
import { knownApp, knownTool } from './knownApp.jsx'
import { agentChanges, agentSaves, answersTo, loadDocs, newFaces, programsThere } from './newAgents.js'

const PROGRAMS_AGAIN_MS = 15_000
const RUN_AGAIN_MS = 5_000                               // 도는 동안 진행을 다시 묻는 간격
const MODELS_MS = 60_000
const APPS_THERE = 'Connect it on that computer'

// 앱의 이름과 아이콘은 어느 컴퓨터에서나 같다. 이어졌는가는 그 컴퓨터의 것이고 잇기는 그 앞에서 하므로, 카드에는 고를 수 없는 것으로 선다
let listed = null
let there = null
const appsThere = {
  catalog: {
    current: () => {
      const apps = appConnections.catalog.current()
      if (apps !== listed) {
        listed = apps
        there = apps && apps.map((app) => ({ ...app, connected: false, agents: {}, unavailable: app.unavailable ?? APPS_THERE }))
      }
      return there
    },
    subscribe: appConnections.catalog.subscribe,
  },
  connect: async () => { throw new Error(APPS_THERE) },
  detach: async () => { throw new Error(APPS_THERE) },
  openMarketplace: () => {},
  tools: async () => null,
}

// 앞 판의 그 컴퓨터는 agent_changes 미리 보기를 코드 없는 403 으로 거절한다 - 문이 막은 403(code 있음)과 갈라 카드에 알린다(D918)
const previewChanges = (error) => {
  try { reading(error) } catch (failed) {
    throw failed.status === 403 ? Object.assign(failed, { local: true }) : failed
  }
}

function builderOn(computer) {
  const { cards } = computer
  let offered = null
  const bases = hostSource(async () => {
    const [docs, answer] = await Promise.all([loadDocs(), computer.newAgents().catch(reading)])
    offered = answer
    return docs.builderBases({ ...answer, roster: answer.bases, engineAgents: [], apiKeys: answer.keys })
  })
  const agent = (docs, plan) => agentSaves({ api: savedThere(computer, docs, plan), models: async () => offered?.models ?? [] })
  const models = keptFor(MODELS_MS, () => cards.models().catch(reading).then((answer) => answer.models))
  const runs = cardRuns({ page: (card) => cards.run(card).catch(reading), models, againMs: RUN_AGAIN_MS })
  const started = (request) => request.catch(sending).then((answer) => answer.run_id)
  /** 그 컴퓨터에 묻는 계획 - 계획과 거절의 까닭이 한 답(`there`)에 온다 */
  const planned = (ask, fold) => answersTo(async (what) => {
    const docs = await loadDocs()
    const [there, rows] = await Promise.all([ask(docs, what).catch(reading), models()])
    return fold(docs, there, rows, what)
  })

  return {
    bases,
    faces: (agents) => newFaces(agents, Object.entries(offered?.faces ?? {}).filter(([id]) => !agents.some((one) => one.id === id)).map(([, face]) => face)),
    knownApp,
    knownTool,
    tools: programsThere(computer.programs, PROGRAMS_AGAIN_MS),
    saveAgent: saving('create', (docs, plan, model, onRegistered) => agent(docs, plan).save(docs, plan, model, onRegistered),
      async () => { void bases.refresh() }),             // 새 얼굴이 다음 카드의 것과 갈린다
    async matchesAgent(plan, model) {
      const docs = await loadDocs()
      return agent(docs, plan).matches(docs, plan, model)
    },
    apps: appsThere,
    saved: answersTo(async ({ team, workflow }) => {
      const [{ savedBuild }, { teams }] = await Promise.all([loadDocs(), cards.teams([team, workflow].filter(Boolean)).catch(reading)])
      const build = (id) => (Object.hasOwn(teams, id) ? savedBuild(teams[id]) : undefined)
      return { team: build(team), workflow: build(workflow) }
    }, { most: Infinity }),
    saveTeam: saving('create', (docs, team) => cards.createTeam(docs.teamDocument(team), []).catch(sending)),
    saveWorkflow: saving('create', (docs, workflow) => cards.createTeam(docs.workflowDocument(workflow), []).catch(sending)),
    async matchesStructure(input) {
      const docs = await loadDocs()
      try {
        return (await cards.checkTeam('steps' in input ? docs.workflowDocument(input) : docs.teamDocument(input)).catch(reading)).same
      } catch (error) {
        if (error.status === 404) return false
        throw error
      }
    },
    saveTool: saving('save', (_docs, tool) => cards.saveTool(tool).catch(sending)),
    saveEval: saving('create', (docs, item) => cards.createEval(docs.evalDefinition(item)).catch(sending)),
    attachEval: saving('attach', (_docs, { id }, { target, targetId }) => cards.attachEval(id, target, targetId).catch(sending)),
    agentChanges: agentChanges((body) => cards.decideCapability(body).catch(body.action === 'preview' ? previewChanges : sending)),
    decideCapability: (decision) => cards.decideCapability(decision).catch(sending),
    // 로그인만 여기서 하고(D883) 나머지 걸음은 그 컴퓨터 앞에서 하므로 `run` 이 없다
    connect: {
      look: answersTo(async (name) => {
        const [{ readProviderThere }, there] = await Promise.all([import('../agent-hub/connect/readProvider.jsx'), cards.providers().catch(reading)])
        return readProviderThere(name, there)
      }),
    },
    // 계정이 어떻게 값을 치르는지는 그 컴퓨터 앞에서 답하므로 `bill` 이 없다
    swarm: {
      look: runs.look,
      crew: planned((docs, ask) => cards.crew(docs.swarmQuestion(ask)), (docs, there, rows, ask) => docs.swarmCrew(there, there, rows, ask)),
      start: (card, order) => runs.moving(card, 'start the swarm', async () => started(cards.startSwarm((await loadDocs()).swarmStart(card, order)))),
      resume: (card) => runs.moving(card, 'resume the swarm', () => started(cards.resumeRun(card))),
      stop: (card) => runs.moving(card, 'stop the swarm', async () => { await started(cards.stopRun(card)) }),
    },
    test: {
      plan: planned((docs, ask) => cards.testPlan(docs.testAsk(ask)), (docs, there, rows, ask) => docs.testPlan(ask, there, rows)),
      start: (card, order) => runs.moving(card, 'start the test', async () => started(cards.startTest((await loadDocs()).testStart(card, order))), [400, 404, 409]),
      apply: (card) => runs.moving(card, 'set the agent up', async () => { await cards.useTest(card).catch(sending) }),
    },
  }
}

const builders = new Map()
/** 그 컴퓨터(Connect 의 `device_id`)의 카드가 읽고 저장하는 길 - 컴퓨터마다 늘 같은 객체다 */
export function awayBuilder(deviceId) {
  if (!builders.has(deviceId)) builders.set(deviceId, builderOn(computerApi(deviceId)))
  return builders.get(deviceId)
}
