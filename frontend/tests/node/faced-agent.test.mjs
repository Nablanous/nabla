import test from 'node:test'
import assert from 'node:assert/strict'

import { facedAgent } from '../../src/features/chat/facedAgent.js'

const saved = { id: 'bug_fixer', harness_id: 'claude', engine: { model_id: 'claude-code' } }

test('a saved agent keeps its own document where it runs at home', () => {
  assert.equal(facedAgent(saved, { agentId: 'bug_fixer', driver: 'claudeAgent' }), saved)
  assert.equal(facedAgent(saved, { agentId: 'bug_fixer', driver: null }), saved)
})

test('an agent that runs on another plan until a limit resets carries that harness', () => {
  assert.deepEqual(facedAgent(saved, { agentId: 'bug_fixer', driver: 'codex' }), { id: 'bug_fixer', harness_id: 'codex' })
  const onCodex = { id: 'drone', harness_id: 'codex' }
  assert.deepEqual(facedAgent(onCodex, { agentId: 'drone', driver: 'claudeAgent' }), { id: 'drone', harness_id: 'claude' })
})

test('an agent on a model of the person\'s own keeps the mark the roster knows', () => {
  const own = { id: 'local', harness_id: 'codex', engine: { model_id: 'qwen' } }
  assert.equal(facedAgent(own, { agentId: 'local', driver: 'localModel' }), own)
})

test('an agent that is not saved yet has the face of its card', () => {
  const face = { profileIcon: 'bot', profileColor: 'blue', profileHead: 'round' }
  assert.deepEqual(facedAgent(null, { agentId: 'draft', driver: 'claudeAgent', ...face }), { id: 'draft', ...face, harness_id: 'claude' })
  assert.equal(facedAgent(null, { agentId: 'claudeAgent', driver: 'claudeAgent', profileIcon: null }), null)
})
