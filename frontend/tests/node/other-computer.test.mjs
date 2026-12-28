// 본인의 다른 컴퓨터의 제공자 목록(D883) - 그 컴퓨터가 준 계정이 어떤 줄 · 낱말 · 단추가 되는가를 표로 잰다. 화면과 누름은 providers-other-computer.spec.js 가 본다.
import assert from 'node:assert/strict'
import test from 'node:test'
import { otherProviders, passing } from '../../src/features/agent-hub/connect/otherComputer.js'

const account = (id, harness, status = {}, extra = {}) => ({ id, harness, name: id, title: id, account: false, enabled: true, wsl: null,
  sign_in: { signs_out: harness === 'codex' }, ...extra, status: { installed: true, logged_in: true, ...status } })
const line = (one) => otherProviders([one], 'Laptop')[0].lines[0]

test('a line says what that computer confirmed, and offers only what can be finished from here', () => {
  const say = (one) => { const { said, meta, button, menu, signsOut } = line(one); return { word: said.word, meta, button, menu, signsOut } }
  const OUT = { word: 'Signed out', meta: 'Signed out', button: 'Sign in', menu: null, signsOut: false }
  for (const [what, one, want] of [
    ['signed in, with its address', account('claude', 'claude', { email: 'demo@example.com' }), { word: 'Signed in', meta: 'Signed in as demo@example.com', button: null, menu: 'Sign in again', signsOut: false }],
    ['Codex signs out first', account('codex', 'codex'), { word: 'Signed in', meta: 'Signed in', button: null, menu: 'Sign in again', signsOut: true }],
    ['signed out', account('codex', 'codex', { logged_in: false }), OUT],
    // 확인하지 못한 로그인을 됐다고 말하지 않는다
    ['a CLI that does not tell', account('kimi', 'kimi', { logged_in: null }), { word: 'Installed', meta: 'Installed', button: null, menu: 'Sign in', signsOut: false }],
    // 로그인된 채일 수 있으면 먼저 로그아웃된다는 말을 듣고 시작한다
    ['still being checked', account('codex', 'codex', { checking: true }), { word: 'Checking sign-in', meta: 'Checking sign-in', button: null, menu: 'Sign in', signsOut: true }],
    ['not known to be another account', account('codex', 'codex', { uniqueness_verified: false }), { word: 'Checking sign-in', meta: 'Checking sign-in', button: null, menu: 'Sign in', signsOut: true }],
    // 할 수 없는 일에는 단추를 두지 않는다
    ['cannot be done from here', account('devin', 'devin', { logged_in: false }, { sign_in: null }), { word: 'Signed out', meta: 'Signed out · Sign in on Laptop', button: null, menu: null, signsOut: false }],
    ['cannot be done from here, signed in', account('devin', 'devin', {}, { sign_in: null }), { word: 'Signed in', meta: 'Signed in', button: null, menu: null, signsOut: false }],
    ['turned off', account('kimi', 'kimi', { logged_in: false }, { enabled: false }), { word: 'Off', meta: 'Off', button: null, menu: null, signsOut: false }],
    ['not installed', account('grok', 'grok', { installed: false, logged_in: false }), { word: 'Not installed', meta: 'Not installed', button: null, menu: null, signsOut: false }],
    ['the same account twice', account('codex-2', 'codex', { duplicate_of: { id: 'codex', name: 'Codex' } }), { word: 'Already connected', meta: 'Already connected', button: null, menu: null, signsOut: false }],
    ['a key is missing', account('dsh', 'dsh', { logged_in: false, key: 'missing' }, { sign_in: null }), { word: 'Key missing', meta: 'Key missing · Sign in on Laptop', button: null, menu: null, signsOut: false }],
    ['a key is there', account('dsh', 'dsh', {}, { sign_in: null }), { word: 'API key saved', meta: 'API key saved', button: null, menu: null, signsOut: false }],
    ['no status at all', { ...account('x', null), status: undefined, sign_in: null }, { word: 'Installed', meta: 'Installed', button: null, menu: null, signsOut: false }],
  ]) assert.deepEqual(say(one), want, what)
})

test('one row per provider, in the order of this computer\'s list, however many accounts it has', () => {
  const list = otherProviders([
    account('mine', null, {}, { name: 'My agent', title: 'My agent' }), account('kimi', 'kimi', {}, { title: 'Kimi Code', enabled: false }),
    account('codex-work', 'codex', { logged_in: false }, { account: true, title: 'Work' }), account('codex', 'codex', {}, { title: 'Codex' }),
    account('claude', 'claude', {}, { title: 'Claude Code' }), account('other', null, {}, { name: 'Another agent', title: 'Another agent' }),
  ], 'Laptop')
  assert.deepEqual(list.map(({ name, brief, off, lines }) => [name, brief.word, brief.calm, off, lines.map((one) => one.title)]), [
    ['Claude', 'Signed in', true, false, ['Claude Code']],
    ['ChatGPT', 'Account signed out', false, false, ['Codex', 'Work']],          // 기본 등록이 먼저다 - 한 계정이 로그아웃되면 그것이 먼저 보인다
    ['Kimi Code', 'Off', false, true, ['Kimi Code']],
    ['My agent', 'Signed in', true, false, ['My agent']],                        // 하네스를 모르는 등록은 서로 묶지 않는다
    ['Another agent', 'Signed in', true, false, ['Another agent']],
  ])
  const word = (...accounts) => otherProviders(accounts, 'Laptop')[0].brief.word
  assert.equal(word(account('codex', 'codex', { logged_in: false })), 'Signed out')
  assert.equal(word(account('codex', 'codex', {}, { enabled: false }), account('codex-2', 'codex', { logged_in: null }, { account: true })), 'Installed')
  // 배포판에서 사라진 CLI 하나가, 되는 계정이 있는 제공자를 깔리지 않은 것으로 보이게 하지 않는다
  assert.equal(word(account('codex-ubuntu', 'codex', { installed: false }, { wsl: 'Ubuntu' }), account('codex', 'codex')), 'Signed in')
  assert.deepEqual(otherProviders([], 'Laptop'), [])
})

test('accounts in WSL say which one', () => {
  assert.equal(line(account('codex-ubuntu', 'codex', {}, { title: 'Codex', wsl: 'Ubuntu', sign_in: null })).title, 'Codex · WSL Ubuntu')
})

test('only a lost connection or a busy computer is asked again', () => {
  const refused = (status, code) => passing(Object.assign(new Error('x'), { status, code }))
  assert.equal(passing(new Error('Failed to fetch')), true)
  assert.deepEqual([refused(502, 'connection_lost'), refused(502, 'unreachable'), refused(503, 'computer_offline'), refused(504, 'computer_slow'), refused(429, 'busy')], [true, true, true, true, true])
  assert.deepEqual([refused(403, 'client_not_approved'), refused(403, 'remote_access_needed'), refused(409, 'update_needed'), refused(409, 'not_connected'), refused(429), refused(400), refused(500)],
    [false, false, false, false, false, false, false])
})
