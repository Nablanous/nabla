// 팀이 도는 방식의 화면 규칙(lib/orchestration.js) — 엔진과 견주는 시험은 tests/governance/test_swarm_settings_parity.py 다.
import assert from 'node:assert/strict'
import test from 'node:test'

import {
  conducts, defaultSpecialists, forgetMembers, isDynamic, isPool, isSwarm, leadLabel, minMembers, renameMember, setMode, setSwarmSetting, specialistsOf, swarmSettings, teamMode,
} from '../../src/lib/orchestration.js'
import { roleTitle } from '../../src/lib/chatStatus.js'
import { activeEdges, buildLayout, runningNodes } from '../../src/lib/graph.js'
import { stepTitle } from '../../src/lib/teamRunCard.js'

const team = (orchestration, ...ids) => ({ graph: { nodes: ids.map((id) => ({ id, agent_ref: id })), edges: [] }, policy: orchestration ? { orchestration } : {} })

test('a team runs as drawn unless it says otherwise', () => {
  assert.deepEqual([undefined, 'fixed', 'workflow', 'team', 'dynamic', 'swarm'].map((mode) => teamMode(team(mode && { mode }))), ['workflow', 'workflow', 'workflow', 'dynamic', 'dynamic', 'swarm'])
  const swarm = team({ mode: 'swarm' }, 'a', 'b')
  assert.deepEqual([isSwarm(swarm), isPool(swarm), isDynamic(swarm), conducts(swarm)], [true, true, false, false])
  assert.deepEqual([minMembers('swarm'), minMembers('dynamic'), isPool(null)], [1, 2, false])
})

test('moving between dynamic and swarm keeps each other’s settings, and workflow drops them', () => {
  const doc = team({ mode: 'dynamic', conductor: 'a', member_budget: 5 }, 'a', 'b')
  setMode(doc, 'swarm')
  setSwarmSetting(doc, 'max_workers', 4)
  setMode(doc, 'dynamic')
  assert.deepEqual(doc.policy.orchestration, { mode: 'dynamic', conductor: 'a', member_budget: 5, swarm: { max_workers: 4 } })
  setMode(doc, 'workflow')
  assert.ok(!('orchestration' in doc.policy))
})

test('only what differs from the defaults is written down', () => {
  const doc = team({ mode: 'swarm' }, 'a', 'b')
  for (const [key, value] of [['max_workers', undefined], ['max_items', undefined], ['depth', 3], ['hedge', true], ['check', 'none'], ['rounds', undefined], ['specialists', []]]) setSwarmSetting(doc, key, value)
  assert.ok(!('swarm' in doc.policy.orchestration))
  // 동시 수의 기본은 Auto 이고 적지 않는 것이 Auto 다 - 사람이 적은 수는 무엇이든 남는다
  setSwarmSetting(doc, 'max_workers', 16)
  assert.deepEqual(swarmSettings(doc), { max_workers: 16 })
  setSwarmSetting(doc, 'max_workers', undefined)
  // 0 은 비운 칸이 아니라 "나누지 않는다" 다
  setSwarmSetting(doc, 'depth', 0)
  assert.deepEqual(swarmSettings(doc), { depth: 0 })
  setSwarmSetting(doc, 'depth', undefined)
  setSwarmSetting(doc, 'hedge', false)
  setSwarmSetting(doc, 'specialists', ['b', 'gone'])
  assert.deepEqual([swarmSettings(doc), specialistsOf(doc)], [{ hedge: false }, ['b']])
})

test('names follow a renamed node and leave with a deleted one, also inside a workflow’s own swarm', () => {
  const doc = team({ mode: 'swarm', conductor: 'a', swarm: { specialists: ['a', 'b'] } }, 'a', 'b')
  doc.graph.nodes.push({ id: 'c', swarm: { workers: ['a', 'b'], specialists: ['a'] } })
  renameMember(doc, 'a', 'lead')
  assert.deepEqual([doc.policy.orchestration.conductor, doc.policy.orchestration.swarm.specialists, doc.graph.nodes[2].swarm], ['lead', ['lead', 'b'], { workers: ['lead', 'b'], specialists: ['lead'] }])
  forgetMembers(doc, ['lead'])
  assert.deepEqual([doc.policy.orchestration.conductor, doc.policy.orchestration.swarm.specialists, doc.graph.nodes[2].swarm], [undefined, ['b'], { workers: ['b'], specialists: [] }])
})

test('an agent built for one field starts as a specialist, but someone always takes any piece', () => {
  const roster = [{ id: 'a' }, { id: 'sql', agent_class: 'custom' }]
  assert.deepEqual(defaultSpecialists([{ id: 'x', agent_ref: 'a' }, { id: 'y', agent_ref: 'sql' }], roster), ['y'])
  assert.deepEqual(defaultSpecialists([{ id: 'y', agent_ref: 'sql' }], roster), [])
})

test('the agent that leads a swarm is its orchestrator, also in a run that an older Nabla recorded', () => {
  assert.deepEqual([leadLabel('swarm'), leadLabel('dynamic')], ['Orchestrator', 'Lead'])
  const recorded = { id: 'coordinator', role: { title: 'Coordinator' }, swarm: { workers: ['a'] } }
  assert.deepEqual([roleTitle(recorded), stepTitle(recorded)], ['Orchestrator', 'Orchestrator'])
  // 사람이 그렇게 이름 지은 보통 노드는 그대로다
  const named = { id: 'x', role: { title: 'Coordinator' } }
  assert.deepEqual([roleTitle(named), stepTitle(named)], ['Coordinator', 'Coordinator'])
})

test('the canvas fans a swarm’s workers out from its coordinator without touching the document’s edges', () => {
  const nodes = [{ id: 'plan' }, { id: 'c', swarm: { workers: ['a', 'b'] } }, { id: 'a', is_template: true }, { id: 'b', is_template: true }, { id: 'end' }]
  const graph = { nodes, edges: [{ from: 'plan', to: 'c' }, { from: 'c', to: 'end' }] }
  const flow = buildLayout({ graph })
  assert.deepEqual(flow.rfEdges.map((e) => [e.id, e.data.kind, e.selectable !== false]), [['e0', 'relay', true], ['e1', 'relay', true], ['swarm:a', 'spawn', false], ['swarm:b', 'spawn', false]])
  assert.deepEqual(flow.rfNodes.filter((n) => n.data.isEntry).map((n) => n.id), ['plan'])
  const x = Object.fromEntries(flow.rfNodes.map((n) => [n.id, n.position.x]))
  assert.ok(x.a > x.c && x.b === x.a)
  const events = [{ event: 'node_start', node: 'c' }, { event: 'node_start', node: 'a#part-1' }]
  assert.ok(activeEdges(graph, events, runningNodes(graph, events)).has('swarm:a'))
  assert.ok(!activeEdges(graph, events, runningNodes(graph, events)).has('swarm:b'))
})
