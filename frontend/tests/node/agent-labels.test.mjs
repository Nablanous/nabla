// 이름이 같은 에이전트를 가르는 이름표(lib/nodeFamily.js 의 `agentLabels`, D742) - Settings 의 Memory core 블록 주인과 Spend 의 과금 줄이 쓴다.
// 평소에는 이름만 보이고, 이름이 같은 에이전트가 둘 이상일 때만 그 줄들의 이름 뒤에 id 가 붙어 화면과 접근성 이름에서 갈린다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { agentLabels, editsOnlyLine } from '../../src/lib/nodeFamily.js'

test('a name nobody else has stays the plain name', () => {
  const labels = agentLabels([{ id: 'claude', name: 'Claude Code' }, { id: 'codex', name: 'Codex' }])
  assert.deepEqual(labels.get('claude'), { name: 'Claude Code', clash: false, label: 'Claude Code' })
  assert.deepEqual(labels.get('codex'), { name: 'Codex', clash: false, label: 'Codex' })
})

test('agents that share a name, whatever its case or spacing, each get their id after it', () => {
  const labels = agentLabels([
    { id: 'personal_assistant', name: 'Personal Assistant' },
    { id: 'personal_assistant-2', name: 'personal  assistant' },
    { id: 'claude', name: 'Claude Code' },
  ])
  assert.deepEqual(labels.get('personal_assistant'), { name: 'Personal Assistant', clash: true, label: 'Personal Assistant (personal_assistant)' })
  assert.deepEqual(labels.get('personal_assistant-2'), { name: 'personal  assistant', clash: true, label: 'personal  assistant (personal_assistant-2)' })
  assert.equal(labels.get('claude').label, 'Claude Code')
  assert.notEqual(labels.get('personal_assistant').label, labels.get('personal_assistant-2').label)
})

test('an owner known only by its id stays the id, and the first entry for an id wins', () => {
  const labels = agentLabels([
    { id: 'helper', name: 'kimi' },
    { id: 'kimi', name: 'kimi' },      // 로스터에 없는 주인 - 이름이 곧 id 라 이미 하나뿐이다
    { id: 'helper', name: 'Other' },
  ])
  assert.equal(labels.size, 2)
  assert.equal(labels.get('helper').label, 'kimi (helper)')
  assert.equal(labels.get('kimi').label, 'kimi')
})

test('entries without an id are skipped and a missing name falls back to the id', () => {
  const labels = agentLabels([{ name: 'No id' }, null, { id: 'bare' }])
  assert.deepEqual([...labels.keys()], ['bare'])
  assert.deepEqual(labels.get('bare'), { name: 'bare', clash: false, label: 'bare' })
  assert.equal(agentLabels().size, 0)
})

test('a run with full access names the agents that still only edit files', () => {
  const agents = {
    fixer: { id: 'fixer', name: 'Bug fixer', effective_harness_mode: 'inherit' },
    reviewer: { id: 'reviewer', name: 'Reviewer', effective_harness_mode: 'inherit' },
    writer: { id: 'writer', name: 'Writer', effective_harness_mode: 'inherit' },
    walled: { id: 'walled', name: 'Walled', effective_harness_mode: 'isolated' },
  }
  const node = (agent, more = {}) => ({ id: agent, agent_ref: agent, ...more })
  const gate = { id: 'gate', kind: 'human' }
  assert.equal(editsOnlyLine([node('fixer'), node('fixer', { id: 'again' }), node('reviewer'), node('walled')], agents),
    'Bug fixer and Reviewer use your own settings, so they only edit files')
  assert.equal(editsOnlyLine([node('fixer'), node('reviewer'), node('writer'), node('walled')], agents),
    'Bug fixer, Reviewer and 1 more use your own settings, so they only edit files')
  assert.equal(editsOnlyLine([node('fixer'), node('reviewer'), node('writer'), gate], agents), 'This team uses your own settings, so it only edits files')
  assert.equal(editsOnlyLine([node('fixer')], agents), 'Bug fixer uses your own settings, so it only edits files')
  // 자리의 Permission 과 자리의 방식이 에이전트의 것을 이긴다. 로스터에 없거나 에이전트가 아닌 자리는 말하지 않는다
  assert.equal(editsOnlyLine([node('fixer', { permission: 'full' }), node('reviewer', { harness_mode: 'isolated' }), node('gone'), gate], agents), '')
  assert.equal(editsOnlyLine([node('walled', { harness_mode: 'inherit' })], agents), 'Walled uses your own settings, so it only edits files')
  assert.equal(editsOnlyLine(undefined, undefined), '')
})
