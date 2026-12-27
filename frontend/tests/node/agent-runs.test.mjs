// 카드와 목록이 말하는 모델의 이름(lib/agentRuns.js, D769) - 로컬 모델로 도는 에이전트는 부르는 이름이 아니라 그 모델의 이름이 선다(D768). Labs 의 모델은 다른 컴퓨터에서도 돌아
// 이 PC 라고 하지 않는다(D811).
import assert from 'node:assert/strict'
import test from 'node:test'
import { agentRuns, runsLine } from '../../src/lib/agentRuns.js'
import { friendlyModelLabel, submodelLabel } from '../../src/lib/format.js'

const row = { id: 'desk', name: 'Ticket sorter', interface: 'api', submodels: ['ticket-sorter@r3'],
  api: { model: 'ticket-sorter@r3', base_url: 'http://127.0.0.1:47600/serve/ep_0123456789abcdef@r3/v1' } }
const ollama = { ...row, name: 'Small writer', submodels: ['writer:4b'], api: { model: 'writer:4b', base_url: 'http://127.0.0.1:11434/v1' } }
const agent = { id: 'desk', name: 'Desk helper', on_local_model: true, engine: { model_id: 'desk', model: 'ticket-sorter@r3' } }

test('an agent on a local model shows the name of that model, with or without its row in Chat', () => {
  assert.deepEqual(agentRuns(agent, [row]), { harness: 'Labs', model: 'Ticket sorter' })
  assert.deepEqual(agentRuns(agent, [row], { baseDriver: 'localModel', model: 'ep_0123456789abcdef' }), { harness: 'Labs', model: 'Ticket sorter' })
  assert.deepEqual(agentRuns(agent, [ollama]), { harness: 'this computer', model: 'Small writer' })
  assert.deepEqual(agentRuns(agent, [ollama], { baseDriver: 'localModel', model: 'writer:4b' }), { harness: 'this computer', model: 'Small writer' })
})

test('the line under a name is the model, or where it runs when the model has the same name', () => {
  assert.equal(runsLine(agent, agentRuns(agent, [row])), 'Ticket sorter')
  const same = { ...agent, name: 'Ticket sorter' }
  assert.equal(runsLine(same, agentRuns(same, [row])), 'Labs')
  const writer = { ...agent, name: 'Small writer' }
  assert.equal(runsLine(writer, agentRuns(writer, [ollama])), 'This computer')
  assert.equal(runsLine({ id: 'c', name: 'Reviewer' }, { harness: 'Claude Code', model: '' }), 'Claude Code')
  assert.equal(runsLine({ id: 'c', name: 'Reviewer' }, { harness: '', model: '' }), '')
  assert.equal(runsLine({ id: 'flash', name: 'DeepSeek Flash' }, { harness: '', model: 'DeepSeek Flash' }), 'DeepSeek Flash')      // 도는 곳의 이름이 없으면 같은 이름이라도 모델이 선다
})

test('every other agent still shows the short name of the model it calls', () => {
  assert.equal(agentRuns({ id: 'a', engine: { model_id: 'claude', submodel: 'claude-sonnet-5-6' } }, []).model, 'Claude Sonnet 5.6')
  assert.equal(friendlyModelLabel(null, 'ticket-sorter@r3'), 'Ticket Sorter')
})

test('a model has one name, also before the catalog knows it', () => {
  const codex = { submodel_labels: { 'gpt-6.3-astra': 'GPT-6.3 Astra', 'gpt-6.4-astra': 'GPT-6.4-Astra', 'gpt-5.5': 'GPT-5.5' } }      // 끝의 둘은 Codex 가 스스로 부르는 이름이다
  for (const name of [submodelLabel, friendlyModelLabel]) {
    assert.deepEqual(['gpt-6.3-astra', 'gpt-6.4-astra', 'gpt-5.5', 'gpt-5.4-mini'].map((slug) => name(codex, slug)), ['GPT-6.3 Astra', 'GPT-6.4 Astra', 'GPT-5.5', 'GPT-5.4 Mini'])
    assert.deepEqual(['claude-opus-5-7', 'claude-haiku-4-5-20251001', 'gemini-4-carbon', 'grok-4.7'].map((slug) => name({}, slug)),
      ['Claude Opus 5.7', 'Claude Haiku 4.5', 'Gemini 4 Carbon', 'Grok 4.7'])
  }
  // 같은 모델이 여러 길로 있는 목록, 이 PC 의 모델, 사람이 지은 이름은 고르는 자리에서 적힌 그대로 둔다
  for (const own of ['openai/gpt-6.1-sol', 'gpt-oss:20b', 'qwen3.5:4b', 'agent-default', 'my-claude-3']) assert.equal(submodelLabel({}, own), own)
})
