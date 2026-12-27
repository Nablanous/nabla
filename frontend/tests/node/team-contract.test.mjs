import assert from 'node:assert/strict'
import test from 'node:test'
import { readOpenMessage } from '../../src/features/engine-chat/engineChat.js'
import { teamModeLabel } from '../../src/lib/orchestration.js'
import { arrange, buildItems, creationActions, parseRecent } from '../../src/lib/commandItems.js'

test('Team and Studio links accept either runtime and reject ambiguous or invalid IDs', () => {
  const open = (place, keys) => readOpenMessage({ type: 'nabla:open', place, ...keys })
  for (const [place, oldPlace] of [['teams', 'squads'], ['studio', 'studio']]) {
    assert.deepEqual(open(place, { teamId: 'review' }), { place, teamId: 'review' })
    assert.deepEqual(open(oldPlace, { squadId: 'review' }), { place, teamId: 'review' })
    assert.equal(open(place, { teamId: 'a', squadId: 'b' }), null)
    assert.equal(open(oldPlace, { squadId: '../review' }), null)
  }
  assert.equal(open('agents', { squadId: 'review' }), null)
})

test('Recent commands retain the selected team, including old IDs in the team name', () => {
  assert.deepEqual(parseRecent('["squad:squad-a","action:new-squad","agent:squad"]'),
    ['team:squad-a', 'action:new-team', 'agent:squad'])
})

// Studio 의 도서관 둘(D769)과 New swarm - 부르는 쪽이 길을 줄 때만 줄이 선다(MCP 가 꺼진 판은 Custom MCP 가, 스웜을 돌리는 엔진이 없는 판(D807)은 New swarm 이 없다). 사람이 칠 만한 말로 찾히고 저마다 제 길을 부른다
test('The palette offers Tools and Custom MCP only where Studio has a way to them', () => {
  const ran = []
  const way = (name) => () => { ran.push(name) }
  const basic = { onNewAgent: way('agent'), onNewTeam: way('team'), onNewWorkflow: way('workflow'), onNewSwarm: way('swarm'), onOpenStudio: way('studio') }
  const labels = (actions) => actions.map((action) => `${action.id}: ${action.label}`)
  const always = ['new-agent: New agent', 'new-team: New team', 'new-workflow: New workflow', 'new-swarm: New swarm', 'studio: Open Studio']
  assert.deepEqual(labels(creationActions(basic)), always)
  assert.deepEqual(labels(creationActions({ ...basic, onNewSwarm: null })), always.filter((label) => !label.startsWith('new-swarm')))
  assert.deepEqual(labels(creationActions({ ...basic, onOpenTools: way('tools'), onOpenServers: null })), [...always, 'studio-tools: Open tools'])
  assert.deepEqual(labels(creationActions({ ...basic, onOpenLabs: way('labs') })), [...always, 'labs: Open Labs'])

  const actions = creationActions({ ...basic, onOpenTools: way('tools'), onOpenServers: way('servers'), onOpenLabs: way('labs') })
  assert.deepEqual(labels(actions), [...always, 'studio-tools: Open tools', 'studio-mcp: Open custom MCP', 'labs: Open Labs'])
  const first = (query) => arrange(buildItems({ actions }), query).flat[0]?.label
  assert.deepEqual(['open tools', 'new tool', 'mcp', 'add server', 'hugging face', 'my models'].map(first), ['Open tools', 'Open tools', 'Open custom MCP', 'Open custom MCP', 'Open Labs', 'Open Labs'])
  for (const action of actions) action.run()
  assert.deepEqual(ran, ['agent', 'team', 'workflow', 'swarm', 'studio', 'tools', 'servers', 'labs'])
})

test('One label covers Core modes, saved snapshots and the default workflow', () => {
  const label = (mode) => teamModeLabel({ policy: { orchestration: { mode } } })
  for (const mode of ['dynamic', 'team']) assert.equal(label(mode), 'Dynamic')
  for (const mode of ['workflow', 'fixed', undefined]) assert.equal(label(mode), 'Workflow')
  assert.equal(label('swarm'), 'Swarm')
})
