// Inbox 의 `Needs you` 에 서는 줄(D900) - 사람을 기다리는 것 하나가 한 줄이다: 무엇을 묻는가(`title`), 누가 묻는가(`who`), 무엇으로 답하는가(`act`).
// 카드는 오른쪽에 고른 것 하나만 선다. 두 쪽은 열쇠(`종류:id`)로 같은 것을 가리킨다. 글은 에이전트가 쓴 것이라 글로만 그린다.
// React · api.js 를 부르지 않는다(tests/node/needs-you.test.mjs).
import { isOpenStage as handoffOpen, requesterName, stageOf as handoffStage, titleOf } from '../features/agent-handoff/handoffModel.js'
import { isOpenStage as connectOpen, requesterLine, stageOf as connectStage } from '../features/marketplace/connect/connectModel.js'
import { askTitle, engineAsk, engineKindWord } from './agentsWaiting.js'
import { humanizeId } from './format.js'
import { cleanTaskTitle, proposalFrom, proposalTitle, silenceWho } from './handoffTakeover.js'
import { assigneeLabel, describeAction, engineRequester, remoteRequester, serviceName } from './inboxCopy.js'
import { faceOf, operatorIdentity } from './operatedChat.js'
import { routineNeedTitle, setupRequesterName } from './routineSetup.js'
import { scopeLabel } from './spend.js'
import { subjectContext } from './verificationBaseline.js'
import { hardStopTitle } from './waitingDecisions.js'

const taskText = (task) => task?.brief?.task || 'Untitled task'
const ENGINE_ACT = { approve: 'Allow', questions: 'Answer' }

const CARD_TITLES = {
  nabla_build_agent: { verb: 'Create', one: 'an agent', many: 'agents' },
  nabla_change_agents: { verb: 'Change', one: 'an agent', many: 'agents' },
  nabla_build_team: { verb: 'Create', one: 'a team', many: 'teams' },
  nabla_build_workflow: { verb: 'Create', one: 'a workflow', many: 'workflows' },
  nabla_build_tools: { verb: 'Make', one: 'a tool', many: 'tools' },
  nabla_build_evals: { verb: 'Add', one: 'an eval', many: 'evals' },
  nabla_build_swarm: { verb: 'Start', one: 'a swarm', many: 'swarms' },
  nabla_build_test: { verb: 'Test', one: 'an agent', many: 'agents' },
  nabla_build_provider: { verb: 'Connect', one: 'a provider', many: 'providers' },
}
const askMark = (text) => (text.endsWith('?') ? text : `${text}?`)

/** 답을 받지 못한 카드를 세운 이의 이름과 얼굴(D912) */
export function cardSender({ sender }) {
  const { name, agent_id, team_id } = sender || {}
  return { name: typeof name === 'string' ? name.trim() : '', face: team_id ? { team_id } : agent_id ? { agent_id } : {} }
}

/** 답을 받지 못한 계획 · 질문 카드의 줄 제목(D912) */
export function openCardTitle(card) {
  if (card?.tool === 'nabla_build_ask') {
    const question = typeof card.question === 'string' ? card.question.trim() : ''
    return question || 'Question'
  }
  const names = (Array.isArray(card?.names) ? card.names : [])
    .map((name) => (typeof name === 'string' ? name.trim() : ''))
    .filter(Boolean)
  const count = Math.max(Number.isInteger(card?.count) && card.count > 0 ? card.count : 0, names.length)
  const spec = CARD_TITLES[card?.tool]
  if (!spec) return names[0] ? askMark(names[0]) : 'Review plan?'
  if (count > 1 && card.tool !== 'nabla_build_swarm' && card.tool !== 'nabla_build_test') {
    return `${spec.verb} ${count} ${spec.many}?`
  }
  if (names[0]) return askMark(`${spec.verb} ${names[0]}`)
  return `${spec.verb} ${spec.one}?`
}

const AGENT_ROWS = {
  question: (row) => ({ title: row.ask.question || askTitle(row, humanizeId), who: row.name, act: 'Answer' }),
  review: (row) => ({ title: row.ask.question || askTitle(row, humanizeId), who: row.name, act: 'Review' }),
  escalation: (row) => ({ title: `${askTitle(row, humanizeId)} keeps failing its check`, who: row.name, act: 'Decide' }),
  permission: ({ approval }, by) => ({ title: `${describeAction(approval.action, approval.categories).text}?`, who: by.agent(approval.agent), act: 'Allow', face: { agent_id: approval.agent } }),
  engine: ({ engine, name }) => ({ title: engineAsk(engine).title, who: name, act: ENGINE_ACT[engine.answer] || 'Open', face: { agent_id: engine.agentId } }),
  waiting: (row) => ({ title: askTitle(row, humanizeId), who: row.name, act: 'Open' }),
}

/** 종류마다 `id`(그 종류 안의 id), `row`(줄의 말과 얼굴), 끝난 카드도 남기는 종류는 `open`(아직 사람이 할 일이 있는가). `by` 는 이름을 푸는 손이다 */
export const NEEDS = {
  assistant: {
    id: (item) => item.id,
    row: (item, by) => {
      const requester = by.agent(item.from_agent) || item.from_name || 'Chat'
      return { title: item.name, requester, who: [requester, item.message].join(' · '), act: 'Open', face: { assistant: item } }
    },
  },
  cost: {
    id: (doc) => doc.approval_id,
    row: ({ task, scope }) => ({ title: 'Paid API cost', who: task?.task || scopeLabel(scope), act: 'Approve', face: { icon: 'cost' } }),
  },
  hardStop: { id: (doc) => doc.id, row: ({ subject }) => ({ title: hardStopTitle(subject), who: subject.repository, act: 'Approve', face: { icon: 'guard' } }) },
  baseline: { id: (doc) => doc.id, row: (doc) => ({ title: 'Verification baseline changed', who: subjectContext(doc), act: 'Approve', face: { icon: 'check' } }) },
  chat: {
    id: (chat) => chat.id,
    row: ({ title, doc }, by) => {
      const who = operatorIdentity(doc)
      return { title: title || 'Untitled chat', who: who?.name || '', act: 'Approve', face: { chat: faceOf(who, by.avatars) } }
    },
  },
  wake: {
    id: (alert) => `${alert.kind}:${alert.connection}:${alert.host || ''}`,
    row: (alert, by) => ({
      ...(alert.kind === 'host' ? { title: `Allow wake deliveries to ${alert.host}`, act: 'Allow' } : { title: 'Wakes are suspended', act: 'Resume' }),
      who: alert.name || alert.connection, face: { person: by.person(alert.connection), name: alert.name || alert.connection },
    }),
  },
  question: { id: (card) => card.id, row: ({ text, from }) => ({ title: text, who: from.name, act: 'Answer', face: from }) },
  agent: { id: (row) => row.key, row: (row, by) => AGENT_ROWS[row.kind](row, by) },
  silence: {
    id: (alert) => alert.ref,
    row: (alert, by) => {
      const who = silenceWho(alert, by.lists)
      return { title: cleanTaskTitle(alert.title), who: who.name, act: 'Take over', face: { who } }
    },
  },
  proposal: {
    id: (handoff) => handoff.handoff_id,
    row: (handoff, by) => {
      const who = proposalFrom(handoff, by.lists)
      return { title: proposalTitle(handoff), who: who.name, act: 'Accept', face: { who } }
    },
  },
  run: {
    id: (task) => task.id,
    row: (task, by) => ({ title: `Run ${assigneeLabel(task).text}`, who: engineRequester(task) || by.person(task.connection)?.name || task.connection, act: 'Approve', face: task.assignee }),
  },
  start: {
    id: (task) => task.id,
    row: (task) => ({ title: taskText(task), who: remoteRequester(task) || engineRequester(task) || serviceName(task.service) || task.connection, act: 'Approve', face: task.assignee }),
  },
  app: {
    id: (request) => request.id,
    open: (request) => connectOpen(connectStage(request)),
    row: (request, by) => ({
      title: `Connect ${by.app(request.app)} to ${by.agent(request.target)}?`, act: 'Connect', face: { app: request.app, name: by.app(request.app) },
      who: requesterLine(request, { agentName: by.agent, connectionName: (id) => by.person(id)?.name || id }).name,
    }),
  },
  handoff: {
    id: (row) => row.id,
    open: (row) => handoffOpen(handoffStage(row)),
    row: (row, by) => ({ title: titleOf(handoffStage(row), by.agent(row.target)), who: requesterName(row, by.agent), act: 'Approve', face: { agent_id: row.target } }),
  },
  decision: {
    id: (doc) => doc.id,
    row: (doc) => ({ title: doc.name, who: doc.tool, act: 'Answer', face: doc.owner }),
  },
  routine: {
    id: (doc) => doc.id,
    row: (doc, by) => ({
      title: routineNeedTitle(doc),
      who: setupRequesterName(doc, by),
      act: 'Review',
      face: doc.after?.owner || {},
    }),
  },
  card: {
    id: (card) => card.itemId,
    row: (card, by) => {
      const { name, face } = cardSender(card)
      return { title: openCardTitle(card), who: name || by.agent(face.agent_id) || 'Agent', act: card.tool === 'nabla_build_ask' ? 'Answer' : 'Review', face }
    },
  },
  awayRequest: {
    id: ({ deviceId, request }) => `${deviceId}:${request.threadId}:${request.requestId}`,
    row: ({ deviceId, computer, request }) => {
      const who = [request.agent?.name, computer].filter(Boolean).join(' · ')
      const agentId = request.agent?.rosterAgent || null
      return {
        title: request.title || engineKindWord(request.kind),
        who,
        act: 'Open',
        face: { remote: true, deviceId, agent_id: agentId, ...(!agentId && request.agent?.name ? { team_name: request.agent.name } : {}), name: request.agent?.name || computer },
      }
    },
  },
  awayRoutine: {
    id: ({ deviceId, doc }) => `${deviceId}:${doc.id}`,
    row: ({ deviceId, computer, doc }) => {
      const who = [setupRequesterName(doc, {}), computer].filter(Boolean).join(' · ')
      return {
        title: routineNeedTitle(doc),
        who,
        act: 'Review',
        face: { remote: true, deviceId, ...(doc.after?.owner || {}), name: computer },
      }
    },
  },
  awayCard: {
    id: ({ deviceId, card }) => `${deviceId}:${card.itemId}`,
    row: ({ deviceId, computer, card }) => {
      const { name, face } = cardSender(card)
      const who = [name, computer].filter(Boolean).join(' · ')
      return {
        title: openCardTitle(card),
        who,
        act: 'Open',
        face: { remote: true, deviceId, ...face, ...(face.team_id && name ? { team_name: name } : {}), name: name || computer },
      }
    },
  },
  task: { id: (task) => task.id, row: (task, by) => ({ title: taskText(task), who: assigneeLabel(task, by.lists.roster).text, act: 'Open', face: task.assignee }) },
}

/** 읽은 것 `[[종류, 항목들], …]` 을 줄 `{key, kind, item, open, title, who, act, face}` 로. `specs` 에는 확장이 더한 종류도 있다 */
export const needRows = (sources, specs, by) => sources.flatMap(([kind, items]) => items.map((item) => {
  const { id, open, row } = specs[kind]
  return { key: `${kind}:${id(item)}`, kind, item, open: open ? open(item) : true, ...row(item, by) }
}))
