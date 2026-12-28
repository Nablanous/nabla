// Chat 의 연결 카드(D880)가 고르는 공급자와 다음 한 걸음 - 판정만 잰다. 창과 카드의 누름은 connect-provider.spec.js 와 엔진의 builderCards 시험이 본다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { providerNamed, providerRow, stepLeft } from '../../src/features/agent-hub/connect/connectCard.js'

const CONNECTABLE = [
  { id: 'claude', name: 'Claude Code', also: ['Claude', 'Anthropic'], worksIn: 'chat', agentId: 'claude', connected: true },
  { id: 'dsh', name: 'DeepSeek', also: ['DeepSeek Harness'], worksIn: 'chat', personOnly: true, agentId: null, connected: false },
  { id: 'grok', name: 'Grok Build', worksIn: 'teams', agentId: 'hub-grok', connected: true },
]
const found = (id, rest = {}) => ({ id, name: id, location: 'Windows', path: `C:/tools/${id}.exe`, distro: null, agent_id: null, enabled: false, works_in: 'chat', agents: [], ...rest })
const offered = (id, rest = {}) => ({ id, name: id, install: `install ${id}`, wsl_install: null, website: `https://example.com/${id}`, works_in: 'terminal', ...rest })
const catalogOf = (installed = [], available = []) => ({ installed, available, errors: [], distros: [], logins: {} })
const registered = (id, enabled = true) => ({ id, name: id, harness_id: id, runtime: 'cli', enabled })

test('a provider answers to its names, however an agent writes them', () => {
  const named = (name) => providerNamed(CONNECTABLE, name)?.id ?? null
  for (const name of ['DeepSeek', 'deep seek', 'deepseek-harness', 'dsh']) assert.equal(named(name), 'dsh')
  assert.equal(named('anthropic'), 'claude')
  assert.equal(named('hub-grok'), 'grok')
  for (const name of ['Gemini', 'deep', '딥시크', '', null, undefined]) assert.equal(named(name), null)
})

test('the card shows the first step that is left', () => {
  const step = (id, catalog, roster, facts) => stepLeft(providerRow(id, catalog, roster), facts)
  const missing = catalogOf([], [offered('dsh', { works_in: 'chat' }), offered('goose')])
  const here = catalogOf([found('dsh'), found('claude'), found('kimi'), found('goose')])
  assert.equal(step('dsh', missing, []), 'install')
  assert.equal(step('dsh', missing, [], { keySaved: true }), 'install')                  // 키만 있고 프로그램이 없다
  assert.equal(step('dsh', here, []), 'key')
  assert.equal(step('dsh', here, [], { keySaved: true }), 'turn-on')
  const connected = [{ ...registered('dsh'), id: 'deepseek' }]
  const gone = { keySaved: true, status: { installed: false, logged_in: true }, refusal: { code: 'not_installed' } }
  assert.equal(step('dsh', missing, connected, gone), 'install')                         // 이었던 것의 프로그램이 사라졌다
  assert.equal(step('kimi', here, []), 'signin')
  assert.equal(step('goose', missing, []), 'install')
  assert.equal(step('goose', here, []), 'add')                                          // 로그인은 그 CLI 가 제 화면에서 한다
  assert.equal(step('nothing', here, []), null)
})

test('what is turned off, in Nabla or in Chat alone, is turned on again', () => {
  const claude = catalogOf([found('claude', { agent_id: 'claude', enabled: true })])
  const step = (roster, facts) => stepLeft(providerRow('claude', claude, roster), facts)
  const signedIn = { status: { installed: true, logged_in: true } }
  const signedOut = { status: { installed: true, logged_in: false, login_available: true } }
  assert.equal(step([registered('claude', false)], signedIn), 'turn-on')
  assert.equal(step([registered('claude')], { ...signedIn, refusal: { code: 'disabled' } }), 'turn-on')
  assert.equal(step([registered('claude')], signedOut), 'signin')
  assert.equal(step([registered('claude')], { ...signedIn, refusal: { code: 'signed_out' } }), 'signin')
  assert.equal(stepLeft(providerRow('goose', catalogOf([found('goose', { agent_id: 'goose' })]), [registered('goose', false)])), 'add')
})

test('nothing is left to press where Nabla only waits, or cannot tell', () => {
  const claude = catalogOf([found('claude', { agent_id: 'claude', enabled: true })])
  const step = (facts) => stepLeft(providerRow('claude', claude, [registered('claude')]), facts)
  const signedIn = { installed: true, logged_in: true }
  for (const code of ['account_unverified', 'engine_starting', 'engine_outdated', 'cannot_start']) assert.equal(step({ status: signedIn, refusal: { code } }), null)
  assert.equal(step({ status: signedIn }), null)
  assert.equal(step({ status: null }), null)                                            // 상태를 못 읽었다
  assert.equal(step(), null)                                                            // 아직 묻지 않았다
})
