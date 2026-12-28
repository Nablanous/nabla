// Settings › Connections 의 순수 판정(features/agent-hub/connect/connectModel.js) — 브라우저 없이 표로 잰다(Playwright 가 node 에서 모듈을 그대로 부른다).
import { test, expect } from '@playwright/test'
import {
  ACCOUNT_HARNESSES, BOTS, CHAT_ONLY, SUBSCRIPTIONS, accountCommand, accountState, accountTitle, accountsWord, apiKeyRows, botIdFrom, botIdProblem, botLinked, botPill, botRows, botWord, connectionClash,
  keyProblem, keySourceText, keyWord, listsAccounts, moreAgentRows, otherProviderFacts, otherProviderRows, otherProviderView, otherProviderWord, pcReach, providerRowState, remoteAddress, signedInAs, storageName,
  subscriptionFacts, subscriptionRows, subscriptionStatusLine, subscriptionSteps, subscriptionWord, switchLine, worksInText,
} from '../src/features/agent-hub/connect/connectModel.js'
import { CATALOG, CURSOR, ROSTER } from './settingsConnectFixtures.js'

const byId = (rows) => Object.fromEntries(rows.map((r) => [r.id, r]))
const line = (id, over = {}) => ({ id, name: '', title: id, distro: null, scanIncomplete: false, main: false, account: false, folder: '', enabled: true, removable: true, ...over })

test('the subscription table is the agreed order and only Muse has no supported sign-in', () => {
  expect(SUBSCRIPTIONS.map((s) => s.id)).toEqual(['claude', 'chatgpt', 'grok', 'copilot', 'kimi', 'deepseek', 'muse', 'cursor', 'antigravity', 'opencode', 'hermes', 'devin'])
  expect(SUBSCRIPTIONS.filter((s) => s.method === 'unsupported').map((s) => s.id)).toEqual(['muse'])
  for (const s of SUBSCRIPTIONS) {
    expect(s.blurb.length, s.id).toBeLessThanOrEqual(60)
    // 키로 도는 줄(D880)은 로그인 창이 없어 할 일 한 줄 대신 키의 이름을 싣는다
    if (s.method !== 'unsupported') expect(s.harness && s.tool && (s.method === 'key' ? s.key : s.signIn), s.id).toBeTruthy()
  }
})

test('subscription rows join the catalog, the official sign-in table and the roster', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  expect(rows.claude).toMatchObject({ agentId: 'claude', installed: true, agentInWsl: false, login: { command: 'claude auth login' } })
  expect(rows.kimi).toMatchObject({ agentId: null, installed: true })                            // 깔렸지만 아직 들이지 않았다
  expect(rows.copilot).toMatchObject({ agentId: null, installed: false, install: { command: 'npm install -g @github/copilot', wsl: false } })
  expect(rows.copilot.login.device).toEqual({ command: 'copilot login --device-code', site: 'https://github.com/login/device' })
  const viaWsl = { ...CATALOG, available: CATALOG.available.map((r) => (r.id === 'opencode' ? { ...r, install: null, wsl_install: 'synthetic unix installer' } : r)) }
  expect(byId(subscriptionRows(viaWsl, ROSTER)).opencode.install).toEqual({ command: 'synthetic unix installer', wsl: true })
  expect(rows.hermes).toMatchObject({ agentId: 'hermes', agentInWsl: true, installed: null })      // 설치 표에 없다 — 로스터가 안다
  expect(rows.muse).toMatchObject({ supported: false, login: null, agentId: null })
  // 카탈로그를 못 읽어도 줄은 선다(상태를 모른 채)
  expect(subscriptionRows(null, []).map((r) => r.id)).toEqual(SUBSCRIPTIONS.map((s) => s.id))
})

// D862 - Cursor 는 Grok Build 가 됐다. 서버가 `successors` 로 말하고, 여기는 그 PC 의 사람이 다음에 할 일 하나를 고른다
const CURSOR_AGENT = { id: 'cursor', name: 'Cursor', harness_id: 'cursor', runtime: 'cli', enabled: true }
const cursorRow = ({ installed = [CURSOR], roster = [...ROSTER, CURSOR_AGENT], ready = false, agentId = null } = {}) => byId(subscriptionRows({
  ...CATALOG, installed: [...CATALOG.installed.filter((r) => r.id !== 'grok'), ...installed], successors: { cursor: { ...CATALOG.successors.cursor, ready, agent_id: agentId } },
}, roster)).cursor

test('Cursor keeps a row only where its CLI or its agent is, and is never something to install', () => {
  expect(byId(subscriptionRows(CATALOG, ROSTER)).cursor).toBeUndefined()
  expect(cursorRow()).toMatchObject({ agentId: 'cursor', installed: true, install: null, worksIn: 'teams', successor: { id: 'grok', name: 'Grok Build' } })
  const left = cursorRow({ installed: [] })                                                     // CLI 를 지웠어도 그것으로 도는 에이전트가 남았다
  expect(left).toMatchObject({ agentId: 'cursor', installed: false })
  expect(providerRowState(left, { installed: false })).toMatchObject({ state: 'not-installed', action: null })
  expect(byId(subscriptionRows(CATALOG, ROSTER)).grok).toMatchObject({ name: 'Grok Build', version: '2.0.25', successor: null, switchTo: null })
})

test('the switch line names one next step: switch, set up, sign in, or move', () => {
  const said = (row) => { const { title, detail, step, label } = switchLine(row); return [title, detail, step, label] }
  const became = 'Cursor is now Grok Build', stays = 'Teams on Cursor keep running until you move them.'
  const plain = { ...CURSOR, switch: undefined }
  expect(said(cursorRow())).toEqual([became, stays, 'switch', 'Switch to Grok Build'])
  expect(said(cursorRow({ installed: [] }))).toEqual([became, 'Set up Grok Build, then move your teams to it.', 'open', 'Open Grok Build'])
  expect(said(cursorRow({ installed: [plain], ready: true }))).toEqual([became, 'Grok Build is on this computer. Sign in to use it.', 'open', 'Open Grok Build'])
  expect(said(cursorRow({ installed: [plain], ready: true, agentId: 'grok' }))).toEqual([became, stays, 'move', 'Move to Grok Build'])
  // 옮길 에이전트가 없으면(깔려만 있다) 단추도 없다
  expect(said(cursorRow({ installed: [{ ...plain, agent_id: null, enabled: false }], roster: ROSTER, ready: true, agentId: 'grok' }))).toEqual([became, 'Grok Build is ready to use.', null, ''])
  // WSL 의 CLI 는 이 창이 바꾸지 못한다 - 공식 안내로 보낸다
  const wsl = cursorRow({ installed: [{ ...plain, distro: 'Ubuntu', location: 'WSL Ubuntu' }], roster: ROSTER })
  expect(switchLine(wsl)).toMatchObject({ title: became, step: null, guide: 'https://docs.grok.com/build/whats-new' })
  // 옛 grok 1.x 는 그대로 돈다고 말한다. 새 판과 그 밖의 공급자에는 이 줄이 없다
  const old = { ...CATALOG, installed: CATALOG.installed.map((r) => (r.id === 'grok' ? { ...r, version: '1.0.116', switch: { ...CURSOR.switch, command: 'grok update --channel unified' } } : r)) }
  expect(said(byId(subscriptionRows(old, ROSTER)).grok)).toEqual(['A new Grok Build is out', 'You have 1.0.116, which keeps working.', 'switch', 'Switch'])
  expect(switchLine(byId(subscriptionRows(CATALOG, ROSTER)).grok)).toBeNull()
  expect(switchLine(byId(subscriptionRows(CATALOG, ROSTER)).claude)).toBeNull()
})

test('the list says where Cursor went unless something needs the person first', () => {
  const row = cursorRow()
  expect(subscriptionWord(row, { installed: true, logged_in: true })).toMatchObject({ word: 'Now Grok Build', calm: false })
  expect(subscriptionWord(row, { installed: true, logged_in: false, login_available: true })).toMatchObject({ word: 'Signed out', tone: 'warn' })
  expect(subscriptionWord({ ...row, removed: true }, { installed: true, logged_in: true }).word).toBe('Off')
  expect(subscriptionFacts(row, { installed: true, logged_in: true, email: 'a@example.com' }).lines).toEqual(['Signed in as a@example.com'])     // 상세는 누구로 이어졌는지를 말한다
})

test('every coding agent Nabla can start is listed once, by name, with the way to install it', () => {
  const catalog = { ...CATALOG, distros: ['Ubuntu'] }
  const rows = moreAgentRows(catalog, ROSTER)
  expect(rows.map((r) => [r.id, r.name, worksInText(r.worksIn), r.installed])).toEqual([
    ['more-aider', 'Aider', 'Teams, in a terminal', false], ['more-goose', 'Goose', 'Teams, in a terminal', false], ['more-rovo', 'Rovo Dev', 'Teams, in a terminal', false]])
  expect(rows.map((r) => r.typed)).toEqual([null, { command: 'synthetic unix installer', installerId: 'goose', distro: 'Ubuntu' }, null])
  // 구독 줄 · 이미 들인 것 · 띄울 길이 없는 것은 싣지 않는다
  expect(moreAgentRows(catalog, [...ROSTER, { id: 'aider', harness_id: 'aider' }]).map((r) => r.id)).toEqual(['more-goose', 'more-rovo'])
  const found = { id: 'goose', name: 'Goose', distro: 'Ubuntu', agent_id: null, works_in: 'terminal' }
  const here = { ...catalog, installed: [...catalog.installed, found], available: catalog.available.filter((r) => r.id !== 'goose') }
  expect(moreAgentRows(here, ROSTER).find((r) => r.id === 'more-goose')).toMatchObject({ installed: true, distro: 'Ubuntu', typed: null })
  expect(moreAgentRows({ ...here, installed: [...catalog.installed, { ...found, agent_id: 'goose' }] }, ROSTER).map((r) => r.id)).toEqual(['more-aider', 'more-rovo'])
  // 꺼 둔 등록은 Other providers 의 줄이 말한다. Chat 의 연결 카드만 다시 들일 것으로 싣는다(D880)
  const off = [{ ...catalog, installed: [...catalog.installed, { ...found, agent_id: 'goose', enabled: false }] }, [...ROSTER, { id: 'goose', harness_id: 'goose', enabled: false }]]
  expect(moreAgentRows(...off).map((r) => r.id)).not.toContain('more-goose')
  expect(moreAgentRows(...off, { off: true }).find((r) => r.id === 'more-goose')).toMatchObject({ installed: true })
  expect(moreAgentRows(null)).toEqual([])
  expect(['chat', 'chat_only', 'teams', 'terminal', null, 'constructor'].map(worksInText)).toEqual(['Chat and teams', 'Chat', 'Teams', 'Teams, in a terminal', '', ''])
})

test('the steps follow the real method and the first unfinished one is current', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  const states = (row, status) => subscriptionSteps(row, status).map((s) => `${s.id}:${s.state}`)
  expect(states(rows.copilot, undefined)).toEqual(['install:current', 'add:todo', 'signin:todo'])
  expect(states(rows.kimi, undefined)).toEqual(['install:done', 'add:current', 'signin:todo'])
  const codex = { installed: true, logged_in: false, login_available: true }
  expect(states(rows.chatgpt, codex)).toEqual(['install:done', 'add:done', 'signin:current'])
  const signin = subscriptionSteps(rows.chatgpt, codex).at(-1)
  expect(signin).toMatchObject({ action: 'login', command: null, device: { command: 'codex login --device-auth' } })
  expect(signin.device.note).toContain('security settings')
  // 로그인 창이 없는 곳(WSL) — 공식 명령을 그대로 보인다
  const hermes = subscriptionSteps(rows.hermes, { installed: true, logged_in: null, login_available: false }).at(-1)
  expect(hermes).toMatchObject({ action: null, command: 'hermes auth', where: 'in WSL' })
  expect(subscriptionSteps(rows.muse, undefined)).toEqual([])
})

test('status lines say only what the server knows', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  expect(signedInAs({ logged_in: true, email: 'a@example.com', org: 'Org' })).toBe('Signed in as a@example.com (Org)')
  expect(signedInAs({ logged_in: true })).toBe('Signed in')
  expect(signedInAs({ logged_in: false, email: 'a@example.com' })).toBeNull()
  expect(subscriptionStatusLine(rows.claude, { logged_in: false }, { watching: true })).toEqual({ tone: 'live', text: 'Waiting for you to finish signing in' })
  expect(subscriptionStatusLine(rows.grok, { logged_in: null })?.tone).toBe('unknown')
})

test('API key rows carry no value and sort providers first', () => {
  const rows = apiKeyRows([
    { env: 'AA_API_KEY', label: 'Artificial Analysis', purpose: 'Benchmarks', models: [], configured: false, masked: null },
    { env: 'X_KEY', label: 'X', provider: 'custom', models: ['m1', 'm2', 'm3', 'm4'], configured: true, source: 'env', masked: '••••••••abcd' },
    { env: 'OPENAI_API_KEY', label: 'OpenAI', provider: 'openai', models: ['openai-api'], configured: false, docs_url: 'http://insecure.example' },
    { env: 'ANTHROPIC_API_KEY', label: 'Anthropic', provider: 'anthropic', models: ['claude-api'], configured: true, source: 'keyring', masked: null },
    { env: '', label: 'broken' }, null,
  ])
  expect(rows.map((r) => r.env)).toEqual(['ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'X_KEY', 'AA_API_KEY'])
  expect(JSON.stringify(rows)).not.toContain('abcd')                                            // 마스킹 꼬리도 옮기지 않는다
  expect(rows[1].docsUrl).toBeNull()                                                           // https 가 아닌 링크는 버린다
  expect(rows[2].blurb).toBe('Used by m1, m2, m3')
  expect(rows[3].blurb).toBe('Benchmarks')
  expect(keySourceText(rows[0], 'windows')).toBe('Stored in Windows Credential Manager')
  expect(keySourceText({ configured: true, source: 'keyring', shadowed: true }, 'macos', { short: true })).toBe("Your shell's value is in use")
  expect(keySourceText({ configured: true, source: 'file' }, 'windows', { short: true })).toBe('Plain text in .env, save it again to secure it')
  expect(storageName('secret_service')).toBe('your system keyring')
  expect(storageName(undefined)).toBe('secure storage')
  expect(keyProblem('')).toBe('Paste a key first')
  expect(keyProblem('two words')).toBe('Paste the key on one line, without spaces')
  expect(keyProblem('  sk-one-line  ')).toBeNull()
})

test('bot rows: cloud bots default to keyless OAuth, custom connections keep static keys, and other connections are listed', () => {
  const remote = { configured: true, url: 'https://mcp.nablanous.com/mcp', source: 'oauth', oauth_connections: ['dot', 'grok-bot'] }
  const rows = botRows([
    { id: 'grok-bot', kind: 'personal' }, { id: 'muse', kind: 'personal', revoked_at: '2026-10-01T00:00:00Z' },
    { id: 'dot', kind: 'personal' }, { id: 'jason', kind: 'personal', service: 'other' },
    { id: 'research-scan-x', kind: 'personal' }, { id: 'ci', kind: 'local' },
  ], { 'grok-bot': { issued_at: '2026-10-22T00:00:00Z' }, muse: { issued_at: '2026-10-22T00:00:00Z' }, jason: { issued_at: '2026-10-22T00:00:00Z' } }, remote)
  const by = byId(rows)
  expect(rows.map((r) => r.id)).toEqual(['grok-bot', 'muse', 'claude-duet', 'dot', 'gemini', 'conn:jason', 'other'])
  expect(by['grok-bot']).toMatchObject({ auth: 'oauth', state: 'connect', oauthReady: true })
  expect(by.muse).toMatchObject({ auth: 'oauth', state: 'connect', oauthReady: false })
  expect(by['claude-duet']).toMatchObject({ auth: 'oauth', state: 'connect', oauthReady: false })
  expect(by.dot).toMatchObject({ auth: 'oauth', state: 'connect', oauthReady: true })
  expect(by.cue).toBeUndefined()
  expect(by['conn:jason']).toMatchObject({ name: 'jason', connection: 'jason', auth: 'key', state: 'connected' })
  expect(by.other).toMatchObject({ auth: 'oauth', state: 'connect', oauthReady: false })
  expect(botPill(by['conn:jason'])).toEqual({ kind: 'connected', label: 'Connected' })
  expect(botPill(by['grok-bot'])).toEqual({ kind: 'connect', label: 'Connect' })
  expect(botRows(null).every((r) => r.state === 'unknown')).toBe(true)                           // 못 읽었으면 모른다
  expect(BOTS.every((b) => b.auth === 'oauth')).toBe(true)
})

test('every account of a provider stands in one list, the first one first, and the list never changes its order', () => {
  const roster = [
    { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', enabled: true },
    { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: false, account: { vendor: 'claude', label: 'Work' } },
    { id: 'writer', name: 'Writer', harness_id: 'claude', runtime: 'cli', agent_class: 'custom', account: { vendor: 'claude', label: 'Work' } },
    { id: 'kimi', name: 'Kimi', harness_id: 'kimi', runtime: 'cli', enabled: true },
    { id: 'kimi-work', name: 'Kimi · Work', harness_id: 'kimi', runtime: 'cli', enabled: true, account: { vendor: 'kimi', label: 'Work' } },
    { id: 'grok-alt', name: 'Grok alt', harness_id: 'grok', runtime: 'cli', account: { vendor: 'grok', label: 'Alt' } },
  ]
  // 설치 표가 Chat 기본으로 계정을 골라도 줄의 대표는 이 PC 의 기본 등록이다 - 계정 줄과 기본 등록이 자리를 바꾸지 않는다
  const setup = { env: 'CLAUDE_CONFIG_DIR', login: true }
  const kimiSetup = { env: 'KIMI_CODE_HOME', login: true }
  const catalog = { ...CATALOG, installed: CATALOG.installed.map((r) => (
    r.id === 'claude' ? { ...r, agent_id: 'claude-work', accounts_supported: true, account_setup: setup }
      : r.id === 'kimi' ? { ...r, agent_id: 'kimi-work', enabled: true, accounts_supported: true, account_setup: kimiSetup }
        : r
  )) }
  const rows = byId(subscriptionRows(catalog, roster))
  expect(rows.claude).toMatchObject({ agentId: 'claude', accountsSupported: true, accountSetup: setup })
  expect(rows.claude.lines).toEqual([                                                       // 특화 에이전트는 계정이 아니다
    line('claude', { name: 'Claude Code', title: 'Claude Code', main: true }),
    line('claude-work', { name: 'Claude Code · Work', title: 'Work', account: true, enabled: false })])
  expect(rows.kimi).toMatchObject({ agentId: 'kimi', accountsSupported: true, accountSetup: kimiSetup })
  expect(rows.kimi.lines.map((one) => [one.id, one.title, one.main, one.account])).toEqual([['kimi', 'Kimi', true, false], ['kimi-work', 'Work', false, true]])
  expect(rows.grok.lines.map((one) => one.id)).toEqual(['grok'])                            // 계정을 여럿 두는 것은 Claude Code · Codex · Kimi Code 만이다
  expect(rows.copilot.lines).toEqual([])                                                    // 아직 들이지 않았다
  expect(rows.chatgpt.accountsSupported).toBe(false)                                        // 설치 표가 계정을 받는다고 말하지 않았다
  expect(ACCOUNT_HARNESSES).toEqual(['claude', 'codex', 'kimi'])
  // 목록에 선 등록은 Other providers 에 다시 서지 않는다
  const bases = roster.filter((a) => a.agent_class !== 'custom').map((a) => ({ ...a, agent_class: 'base' }))
  expect(otherProviderRows(bases, subscriptionRows(catalog, bases), null).map((r) => r.id)).toEqual(['grok-alt'])
  // 기본 등록이 없으면 대표가 없다 - 설치 표가 고른 계정도, 같은 CLI 위의 특화 에이전트도 대표가 되지 않고 계정은 목록에 남는다
  const onlyAccount = [roster[1], { id: 'reviewer', name: 'Reviewer', harness_id: 'claude', runtime: 'cli', agent_class: 'custom' }]
  expect(byId(subscriptionRows(catalog, onlyAccount)).claude).toMatchObject({ agentId: null, lines: [{ id: 'claude-work', main: false, enabled: false }] })
})

test('the command for a terminal names the folder of an account that has its own', () => {
  const login = 'claude auth login'
  const claude = byId(subscriptionRows(CATALOG, [...ROSTER,
    { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: true, account: { vendor: 'claude', label: 'Work', config_dir: "/home/o'neil/.claude-work" } },
    { id: 'claude-pinned', name: 'Pinned', harness_id: 'claude', runtime: 'cli', enabled: true, account: { vendor: 'claude' }, engine: { env: { CLAUDE_CONFIG_DIR: "D:\\it's\\claude" } } },
    { id: 'claude-late', name: 'Late', harness_id: 'claude', runtime: 'cli', enabled: true, account: { vendor: 'claude', label: 'Late' } }])).claude
  const commands = Object.fromEntries(claude.lines.map((one) => [one.id, accountCommand(claude, one, login)]))
  expect(commands).toEqual({
    claude: login,                                                                          // 첫 계정은 CLI 의 처음 폴더다
    'claude-work': `CLAUDE_CONFIG_DIR='/home/o'\\''neil/.claude-work' ${login}`,
    'claude-pinned': `$env:CLAUDE_CONFIG_DIR = 'D:\\it''s\\claude'; ${login}`,
    'claude-late': login,                                                                   // 폴더를 모르면 화면이 말로 알린다
  })
  expect(claude.lines.map((one) => one.folder)).toEqual(['', "/home/o'neil/.claude-work", "D:\\it's\\claude", ''])
  expect(accountCommand({ harness: 'codex' }, line('codex-2', { account: true, folder: '//server/share' }), 'codex login')).toBe("CODEX_HOME='//server/share' codex login")
  expect(accountCommand({ harness: 'grok' }, line('grok-2', { account: true, folder: '/home/x' }), 'grok login')).toBe('grok login')
  expect([accountCommand(claude, null, login), accountCommand(claude, claude.lines[1], undefined)]).toEqual([login, ''])
})

test('an account is called what the server calls it, and one in WSL says which', () => {
  const agents = [{ id: 'claude', name: 'Claude Code · Personal', title: 'Personal', enabled: true, account_explicit: false, removable: true },
    { id: 'claude-2', name: 'Claude Code · Account 2', title: 'Studio', enabled: true, account_explicit: true, removable: true }]
  const catalog = { ...CATALOG, distros: ['Ubuntu', 'Debian'], installed: [...CATALOG.installed.map((r) => (r.id === 'claude' ? { ...r, agents } : r)),
    ...['Ubuntu', 'Debian'].map((distro) => ({ id: 'claude', name: 'Claude Code', distro, agent_id: `claude-${distro.toLowerCase()}`, enabled: true, agents: [] }))] }
  const wsl = (id, distro) => ({ id, name: 'Claude Code', harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base', engine: { wsl_distro: distro } })
  const roster = [{ ...ROSTER[0], agent_class: 'base' }, { id: 'claude-2', name: 'Claude Code · Account 2', harness_id: 'claude', runtime: 'cli', enabled: true, agent_class: 'base', account: { vendor: 'claude', label: 'Account 2' } },
    wsl('claude-ubuntu', 'Ubuntu'), wsl('claude-debian', 'Debian'), wsl('claude-extra', 'Ubuntu')]
  const rows = subscriptionRows(catalog, roster)
  const { lines } = byId(rows).claude
  expect(lines.map(accountTitle)).toEqual(['Personal', 'Studio', 'Claude Code · WSL Ubuntu', 'Claude Code · WSL Debian'])
  expect(lines.map((one) => one.main)).toEqual([true, false, false, false])
  // 같은 배포판의 둘째 등록은 스위치가 하나라(그 자리의 등록을 함께 켜고 끈다) 목록에 서지 않고 Other providers 에 남는다
  expect(otherProviderRows(roster, rows, null, { oneList: true }).map((r) => r.id)).toEqual(['claude-extra'])
  // 첫 화면처럼 목록이 없는 자리에서는 WSL 의 등록이 제 줄로 남는다
  expect(otherProviderRows(roster, rows, null).map((r) => r.id)).toEqual(['claude-ubuntu', 'claude-debian', 'claude-extra'])
  // 이 PC 에 깔렸지만 들이지 않았으면 첫 WSL 등록이 대표다
  const none = { ...catalog, installed: catalog.installed.map((r) => (r.id === 'claude' && !r.distro ? { ...r, agent_id: null, agents: [] } : r)) }
  expect(byId(subscriptionRows(none, roster.slice(2))).claude.lines.map((one) => [one.id, one.main])).toEqual([['claude-ubuntu', true], ['claude-debian', false]])
  // 키 하나가 계정을 대신하는 공급자와 프로필을 쓰는 Hermes 에는 목록이 없다
  expect(SUBSCRIPTIONS.filter((s) => !listsAccounts({ ...s, supported: Boolean(s.harness) })).map((s) => s.id)).toEqual(['deepseek', 'muse', 'hermes'])
})

test('an account the install table marks explicit never stands for the subscription, even before the roster arrives', () => {
  const table = (rows) => ({ ...CATALOG, installed: CATALOG.installed.map((r) => (r.id === 'claude' ? { ...r, accounts_supported: true, ...rows } : r)) })
  const work = { id: 'claude-work', name: 'Claude Code · Work', enabled: true, default: true, account_explicit: true }
  const withWork = table({ agent_id: 'claude-work', agents: [work] })
  // 설치 표가 로스터보다 먼저 왔다 - 표가 계정이라 적은 등록은 그것만으로 대표가 아니고, 줄은 계정만 있는 CLI 다(Sign in 이 없다)
  const early = byId(subscriptionRows(withWork, [])).claude
  expect(early).toMatchObject({ agentId: null, hasAccounts: true, lines: [] })
  expect(providerRowState(early, undefined)).toMatchObject({ state: 'accounts', on: null, action: null })
  // 로스터가 온 뒤도 같은 줄이고 그 계정은 목록에 선다
  const roster = [{ id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: true, account: { vendor: 'claude', label: 'Work' } }]
  const late = byId(subscriptionRows(withWork, roster)).claude
  expect(late).toMatchObject({ agentId: null, hasAccounts: true })
  expect(late.lines.map((a) => [a.id, a.main])).toEqual([['claude-work', false]])
  // 계정 폴더만 고정하고 `account` 칸이 없는 등록 - 표가 계정이라 하면 로스터의 길도 계정으로 읽는다(로스터가 와도 대표로 올라가지 않는다)
  const pinned = [{ id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', enabled: true, engine: { env: { CLAUDE_CONFIG_DIR: 'C:\\Users\\you\\.claude-work' } } }]
  const pinnedRow = byId(subscriptionRows(withWork, pinned)).claude
  expect(pinnedRow.agentId).toBe(null)
  expect(pinnedRow.lines.map((a) => [a.id, a.main])).toEqual([['claude-work', false]])
  // 표가 계정이라 하지 않은 기본 등록은 로스터 전에도 대표다
  const base = byId(subscriptionRows(table({ agent_id: 'claude', agents: [{ id: 'claude', name: 'Claude Code', enabled: true, account_explicit: false }] }), [])).claude
  expect(base).toMatchObject({ agentId: 'claude', hasAccounts: false })
})

test('without a base registration, turning an account on never moves it into the subscription row', () => {
  const account = (id, label, enabled) => ({ id, name: `Claude Code · ${label}`, harness_id: 'claude', runtime: 'cli', enabled, account: { vendor: 'claude', label } })
  const table = (agentId) => ({ ...CATALOG, installed: CATALOG.installed.map((r) => (r.id === 'claude' ? { ...r, agent_id: agentId, accounts_supported: true } : r)) })
  const shape = (catalog, roster) => {
    const row = byId(subscriptionRows(catalog, roster)).claude
    return { agentId: row.agentId, accounts: row.lines.map((a) => `${a.id}:${a.enabled ? 'on' : 'off'}`), view: providerRowState(row, undefined) }
  }
  // 계정 둘이 꺼져 있고 설치 표는 위 계정을 대표로 적었다
  const off = [account('claude-work', 'Work', false), account('claude-home', 'Home', false)]
  const before = shape(table('claude-work'), off)
  expect(before.agentId).toBe(null)
  expect(before.accounts).toEqual(['claude-work:off', 'claude-home:off'])
  // 구독 줄은 스위치도 Sign in 도 없다 - 그 Sign in(들이기)은 계정들을 켤 뿐 기본 등록을 만들지 않는다
  expect(before.view).toMatchObject({ state: 'accounts', on: null, action: null })
  // 아래 계정을 켰다 - 설치 표가 이제 그 계정을 대표로 적어도 줄은 그대로이고 그 계정은 제 줄에서 켜진다(그 줄의 로그인 카드가 다시 서지 않는다)
  const after = shape(table('claude-home'), [off[0], { ...off[1], enabled: true }])
  expect(after.agentId).toBe(null)
  expect(after.accounts).toEqual(['claude-work:off', 'claude-home:on'])
})

test('every account follows one rule: who is signed in, a Sign in while there is one to do, and nothing claimed that was not checked', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  const signIn = { kind: 'signin', label: 'Sign in' }
  for (const one of [rows.claude.lines[0], line('claude-work', { account: true })]) {
    const view = (status, over = {}, facts = {}) => { const { meta, on, action } = accountState(rows.claude, { ...one, ...over }, status, facts); return { meta, on, action } }
    expect(view({ installed: true, logged_in: true, email: 'work@example.com' })).toEqual({ meta: 'Signed in as work@example.com', on: true, action: null })
    expect(view({ installed: true, logged_in: false })).toEqual({ meta: 'Signed out', on: true, action: signIn })
    expect(view({ installed: true, logged_in: null })).toEqual({ meta: 'Installed', on: true, action: signIn })          // 로그인을 알 수 없으면 됐다고도 안 됐다고도 하지 않는다
    expect(view(undefined)).toEqual({ meta: 'Checking', on: true, action: null })
    expect(view({ error: true, logged_in: null })).toEqual({ meta: 'Status unavailable', on: true, action: null })
    // 꺼 둔 계정은 스위치가 먼저다 - CLI 가 로그인된 채여도 이어졌다고 하지 않고, 누구의 것인지만 남는다
    expect(view({ installed: true, logged_in: true, email: 'work@example.com', org: 'Studio' }, { enabled: false })).toEqual({ meta: 'work@example.com (Studio)', on: false, action: null })
    expect(view({ installed: true, logged_in: true }, { enabled: false })).toEqual({ meta: 'Off', on: false, action: null })
    expect(view({ installed: true, logged_in: false }, { enabled: false })).toEqual({ meta: 'Signed out', on: false, action: null })
    // 이미 이어진 계정으로 로그인해 서버가 껐다 - 로그아웃됐다고만 하면 다시 로그인하려 든다
    for (const enabled of [true, false]) expect(view({ installed: true, logged_in: false, duplicate_of: { id: 'claude' } }, { enabled })).toEqual({ meta: 'Already connected', on: enabled, action: null })
    expect(view({ installed: true, logged_in: true, email: 'work@example.com', readiness: { reason_code: 'model_disabled' } })).toEqual({ meta: 'Model disabled · Signed in as work@example.com', on: true, action: null })
    // 마지막 답으로 다시 선 줄 - 옛 답이 고른 단추는 새 답이 온 뒤에 선다
    expect(view({ installed: true, logged_in: false }, {}, { kept: true, catalogPhase: 'checking' })).toEqual({ meta: 'Signed out', on: true, action: null })
  }
  // 프로그램이 사라졌으면 설치가 먼저이고, 그 단추는 공급자의 머리에 있다
  const gone = byId(subscriptionRows({ ...CATALOG, installed: [] }, ROSTER)).claude
  expect(accountState({ ...gone, installed: false }, gone.lines[0], { installed: false })).toMatchObject({ meta: 'Not installed', on: null, action: null })
})

test('an account in WSL is judged by its own WSL, never by what is or is not on this PC', () => {
  const ubuntu = { id: 'codex', name: 'Codex', distro: 'Ubuntu', agent_id: 'codex-ubuntu', enabled: true, agents: [] }
  const there = { id: 'codex-ubuntu', name: 'Codex', harness_id: 'codex', runtime: 'cli', enabled: true, engine: { wsl_distro: 'Ubuntu' } }
  const at = (installed, errors = []) => {
    const row = byId(subscriptionRows({ ...CATALOG, distros: ['Ubuntu'], installed, errors }, [...ROSTER, there])).chatgpt
    const own = row.lines.find((one) => one.id === 'codex-ubuntu')
    return (status) => accountState(row, own, status)
  }
  const here = CATALOG.installed.find((r) => r.id === 'codex')
  expect(at([here, ubuntu])({ installed: true, logged_in: true })).toMatchObject({ state: 'connected', meta: 'Signed in' })
  expect(at([ubuntu])({ installed: true, logged_in: false })).toMatchObject({ state: 'signed-out', action: { kind: 'signin' } })                   // 이 PC 에 없어도 거기서는 된다
  expect(at([here])({ installed: false })).toMatchObject({ state: 'not-installed', meta: 'Not installed', on: null, action: null })                 // 이 PC 의 것이 거기의 것을 대신하지 않는다
  expect(at([here], ['Could not inspect WSL Ubuntu'])({ installed: false })).toMatchObject({ state: 'unknown', on: true, action: null })             // 못 들여다봤으면 없다고 하지 않는다
})

test('each bot window step list is two or three short lines', () => {
  for (const bot of BOTS) {
    expect(bot.app, bot.id).toBeTruthy()
    expect(bot.steps.length, bot.id).toBeGreaterThanOrEqual(2)
    expect(bot.steps.length, bot.id).toBeLessThanOrEqual(3)
    for (const line of bot.steps) expect(line.length, `${bot.id}: ${line}`).toBeLessThanOrEqual(60)
  }
})

test('bot names become safe connection ids', () => {
  expect(botIdFrom(' My Bot! ')).toBe('my-bot')
  expect(botIdFrom('a'.repeat(60))).toHaveLength(48)
  expect(botIdProblem('')).toBe('Give the bot a short name')
  expect(botIdProblem('my bot')).toBe('Use 1-48 lowercase letters, digits or hyphens')
  expect(botIdProblem('a'.repeat(49))).toBe('Use 1-48 lowercase letters, digits or hyphens')
  expect(botIdProblem('research-scan-a')).toBe('That name is reserved')
  expect(botIdProblem('muse')).toBe('Pick Muse under Personal agents instead')
  expect(botIdProblem('claude-duet')).toBe('Pick Duet under Personal agents instead')
  expect(botIdProblem('nul')).toBe('That name is reserved by Windows')
  expect(botIdProblem('my-bot')).toBeNull()
})

test('the remote address is taken only as the server configured it', () => {
  expect(remoteAddress({ configured: true, url: 'https://mcp.nablanous.com/mcp' })).toEqual({ configured: true, url: 'https://mcp.nablanous.com/mcp' })
  for (const bad of [null, {}, { configured: false, url: 'https://mcp.nablanous.com/mcp' }, { configured: true, url: 'http://mcp.nablanous.com/mcp' },
    { configured: true, url: 'https://mcp.nablanous.com/other' }, { configured: true, url: 'https://mcp nablanous.com/mcp' }]) {
    expect(remoteAddress(bad), JSON.stringify(bad)).toEqual({ configured: false, url: null })
  }
})

test('a new connection name never replaces an existing connection', () => {
  const conns = [
    { id: 'my-bot', kind: 'personal', revoked_at: null },
    { id: 'old-bot', kind: 'personal', revoked_at: '2026-10-01T00:00:00Z' },
    { id: 'ci', kind: 'local' },
  ]
  expect(connectionClash('new-bot', conns)).toBeNull()
  expect(connectionClash('my-bot', conns)).toEqual({ id: 'my-bot', live: true, text: 'my-bot is already connected. Open it to manage its key.' })
  expect(connectionClash('old-bot', conns)).toEqual({ id: 'old-bot', live: false, text: 'A revoked connection used the name old-bot. Use another name.' })
  expect(connectionClash('ci', conns)).toEqual({ id: 'ci', live: false, text: "A connection that isn't a bot uses the name ci. Use another name." })
  expect(connectionClash('my-bot', null)).toBeNull()
  // 표의 클라우드 봇 셋과 Another bot 은 기본 OAuth 라 열쇠를 만들지 않아 clash 가 없다(정적 열쇠는 Another bot 고급 영역의 connectionClash 가 잰다)
  const rows = byId(botRows([{ id: 'muse', kind: 'local' }, { id: 'cue', kind: 'personal', revoked_at: '2026-10-01T00:00:00Z' },
    { id: 'grok-bot', kind: 'personal' }, { id: 'dot', kind: 'local' }], {}, null))
  expect(rows.muse.clash).toBeNull()
  expect(rows['grok-bot'].clash).toBeNull()
  expect(rows.dot.clash).toBeNull()
  expect(rows.other.clash).toBeNull()
  expect(rows['conn:cue']).toBeUndefined()
  // 예전에 저장된 살아 있는 cue 연결은 일반 사용자 지정 연결(conn:cue)로 풀려 끊기 · 제거할 수 있다
  const withLeftoverCue = byId(botRows([{ id: 'cue', kind: 'personal', service: 'cue' }], { cue: { issued_at: '2026-10-22T00:00:00Z' } }, null))
  expect(withLeftoverCue['conn:cue']).toMatchObject({ name: 'cue', connection: 'cue', auth: 'key', state: 'connected' })
})

test('an MCP token row is a normal set / not set row and carries no value', () => {
  const [missing, stored] = apiKeyRows([
    { env: 'TRACKER_TOKEN', label: 'MCP · tracker', purpose: 'MCP server auth token', models: [], configured: false, mcp: true, mcp_only: true },
    { env: 'NOTES_TOKEN', label: 'MCP · notes', purpose: 'MCP server auth token', models: [], configured: true, source: 'keyring', mcp: true, mcp_only: true,
      masked: '••••••••abcd' },
  ])
  expect(missing.mcpOnly).toBe(true)
  expect([missing.configured, stored.configured]).toEqual([false, true])
  expect(keySourceText(stored, 'windows', { short: true })).toBe('Stored in Windows Credential Manager')
  expect(JSON.stringify([missing, stored])).not.toContain('abcd')                                    // 마스킹 꼬리도 옮기지 않는다
  expect(apiKeyRows([{ env: 'X_KEY', label: 'X', mcp_only: 'yes' }])[0].mcpOnly).toBe(false)
  // MCP 서버가 받는 값은 8자 이상 — 그보다 짧으면 출력에서 가릴 수 없어 서버가 넣기 · 넘기기를 거절한다(경계 7 · 8, #219 리뷰 e)
  expect(missing.mcp).toBe(true)
  expect(keyProblem('short7c', missing)).toBe('MCP tokens need at least 8 characters')
  expect(keyProblem('eight8ch', missing)).toBeNull()
  expect(keyProblem('short7c')).toBeNull()                                                          // MCP 가 받지 않는 키에는 이 하한이 없다
  expect(apiKeyRows([{ env: 'X_KEY', label: 'X', mcp: 'yes' }])[0].mcp).toBe(false)
})

test('providerRowState distinguishes status fetch failures from confirmed signed-out and server-unknown states, with no status chip', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  // 로딩 중 - 들인 등록은 스위치가 바로 선다(켜짐은 로스터가 안다)
  expect(providerRowState(rows.claude, undefined, { loaded: false })).toEqual({ state: 'checking', meta: rows.claude.blurb, on: true, action: null })
  // 조회 실패(503 · 네트워크 오류 -> { error: true, logged_in: null } 또는 null) — 모름이며 Sign in 으로 오인하지 않는다.
  expect(providerRowState(rows.claude, { error: true, logged_in: null }, { loaded: true })).toEqual({ state: 'unknown', meta: rows.claude.blurb, on: true, action: null })
  expect(providerRowState(rows.claude, null, { loaded: true })).toEqual({ state: 'unknown', meta: rows.claude.blurb, on: true, action: null })
  // 서버가 logged_in: null(확인 불가 CLI)을 돌려준 경우 — 모름이되 Sign in 동작은 연다(`Nabla can't check this sign-in.` 같은 글은 없다)
  expect(providerRowState(rows.grok, { installed: true, logged_in: null }, { loaded: true })).toEqual({
    state: 'unknown', meta: rows.grok.blurb, on: true, action: { kind: 'signin', label: 'Sign in' },
  })
  // 서버가 logged_in: false 를 확인한 경우에만 signed-out + Sign in
  expect(providerRowState(rows.claude, { installed: true, logged_in: false }, { loaded: true })).toEqual({
    state: 'signed-out', meta: rows.claude.blurb, on: true, action: { kind: 'signin', label: 'Sign in' },
  })
  // 깔리지 않았거나 들이지 않은 줄에는 스위치가 없다 - 할 일 하나가 단추다
  expect(providerRowState(rows.copilot, undefined)).toEqual({ state: 'not-installed', meta: rows.copilot.blurb, on: null, action: { kind: 'install', label: 'Install' } })
  expect(providerRowState(rows.kimi, undefined)).toEqual({ state: 'not-added', meta: rows.kimi.blurb, on: null, action: { kind: 'signin', label: 'Sign in' } })
  for (const status of [undefined, null, { logged_in: true }, { logged_in: false }, { logged_in: null }, { installed: false }]) {
    for (const row of Object.values(rows)) expect(providerRowState(row, status), row.id).not.toHaveProperty('chip')
  }
})

// Codex 리뷰 #1 P1 - Remove from Nabla 는 로스터의 `enabled` 만 끄고 CLI 는 로그인된 채라, 상태만 보던 줄이 Connected 로 남고 Sign in again 은 등록을 켜지 않았다
test('a registration switched off is not connected while its CLI stays signed in, and its switch turns it back on', () => {
  const off = ROSTER.map((a) => (a.id === 'claude' ? { ...a, enabled: false } : a))
  const rows = byId(subscriptionRows(CATALOG, off))
  expect(rows.claude).toMatchObject({ agentId: 'claude', removed: true })
  expect(byId(subscriptionRows(CATALOG, ROSTER)).claude.removed).toBe(false)
  const signedIn = { installed: true, logged_in: true, email: 'demo@example.com', login_available: true }
  expect(providerRowState(rows.claude, signedIn, { loaded: true })).toEqual({ state: 'removed', meta: rows.claude.blurb, on: false, action: null })
  expect(providerRowState(rows.claude, { installed: true, logged_in: false }, { loaded: true })).toMatchObject({ on: false, action: null })
  // 로스터의 값이 설치 표보다 앞이고(설치 표는 이 화면이 설 때와 바꾼 뒤에만 읽는다), 로스터에 그 편이 없으면 설치 표의 `enabled` 다
  const table = { ...CATALOG, installed: CATALOG.installed.map((r) => (r.id === 'codex' ? { ...r, enabled: false } : r)) }
  expect(byId(subscriptionRows(table, ROSTER)).chatgpt.removed).toBe(false)
  expect(byId(subscriptionRows(table, [])).chatgpt).toMatchObject({ agentId: 'codex', removed: true })
  // CLI 가 지워졌다고 서버가 알리면 설치가 먼저다
  expect(providerRowState(rows.claude, { installed: false, logged_in: true }, { loaded: true })).toMatchObject({ state: 'removed', on: false, action: null })
  expect(providerRowState({ ...rows.claude, installed: false }, { installed: false, logged_in: true })).toMatchObject({ state: 'not-installed', action: { kind: 'install' } })
})

// Codex 재확인 #2 P1 - WSL 배포판이 둘이면 Reconnect 가 첫 배포판을 보내 새 등록을 만들고 줄이 보인 등록은 꺼진 채였다
test('the registration a row stands for carries its own WSL distro, so Reconnect and Remove name that one', () => {
  const wslRow = (distro, agentId) => ({ id: 'claude', name: 'Claude Code', location: `WSL ${distro}`, distro, binary: 'claude', path: '/usr/bin/claude',
    agent_id: agentId, website: 'https://code.claude.com/docs/en/setup', enabled: false, default: false, agents: [] })
  const catalog = { ...CATALOG, distros: ['Ubuntu', 'Debian'],
    installed: [...CATALOG.installed.filter((r) => r.id !== 'claude'), wslRow('Ubuntu', null), wslRow('Debian', 'claude-debian')] }
  const debian = { id: 'claude-debian', name: 'Claude Code · Debian', harness_id: 'claude', runtime: 'cli', enabled: false, engine: { wsl_distro: 'Debian' } }
  expect(byId(subscriptionRows(catalog, [debian])).claude)
    .toMatchObject({ agentId: 'claude-debian', agentInWsl: true, agentDistro: 'Debian', removed: true, wsl: ['Ubuntu', 'Debian'] })
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  expect(rows.claude.agentDistro).toBeNull()                                                       // 이 PC 의 등록
  expect(rows.hermes).toMatchObject({ agentId: 'hermes', agentDistro: 'Ubuntu' })                  // 설치 표에 없어 로스터만 아는 WSL 등록
})

test('apiKeyRows with providerOnly keeps only model provider keys', () => {
  const input = [
    { env: 'AA_API_KEY', label: 'Artificial Analysis', purpose: 'Benchmarks', models: [], configured: false },
    { env: 'TRACKER_TOKEN', label: 'MCP · tracker', purpose: 'MCP server auth token', models: [], configured: false, mcp: true, mcp_only: true },
    { env: 'OPENAI_API_KEY', label: 'OpenAI', provider: 'openai', models: ['openai-api'], configured: false },
    { env: 'ANTHROPIC_API_KEY', label: 'Anthropic', provider: 'anthropic', models: ['claude-api'], configured: true, source: 'keyring' },
    { env: 'CUSTOM_KEY', label: 'Custom', provider: 'custom', models: ['m1'], configured: false },
  ]
  expect(apiKeyRows(input, { providerOnly: true }).map((r) => r.env)).toEqual(['ANTHROPIC_API_KEY', 'OPENAI_API_KEY'])
  expect(apiKeyRows(input).map((r) => r.env)).toEqual(['ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'CUSTOM_KEY', 'AA_API_KEY', 'TRACKER_TOKEN'])
})

// D705 - Agents 묶음은 특화 에이전트만이라 구독 줄이 대표하지 않는 기반 에이전트와 엔진 전용 에이전트는 Providers 의 Other providers 에 선다
test('Other providers list the base agents no subscription row stands for, then the Chat-only engines, and nothing marked custom', () => {
  const roster = [
    { id: 'claude', name: 'Claude Code', harness_id: 'claude', runtime: 'cli', agent_class: 'base' },
    { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', agent_class: 'base', account: { vendor: 'claude', label: 'Work' } },
    { id: 'deepseek', name: 'DeepSeek', runtime: 'api', agent_class: 'base' },
    { id: 'writer', name: 'Writer', harness_id: 'claude', runtime: 'cli', agent_class: 'custom' },
    { id: 'legacy', name: 'Legacy', harness_id: 'claude', runtime: 'cli' },                       // 표시가 없는 줄은 기본 공급자가 아니다
  ]
  const engines = { engine: { state: 'ready' }, runningKnown: true, agents: {}, engines: [
    { instanceId: 'claudeAgent', driver: 'claudeAgent', useInChat: true, enabled: true, engineOnly: false, instance: null },
    { instanceId: 'gemini_cli', driver: 'acpRegistry', name: 'Gemini CLI', useInChat: false, enabled: false, engineOnly: true, instance: null },
  ] }
  // 둘째 계정(claude-work)은 Claude 구독 줄 아래의 계정 줄로 선다 - Other providers 에 다시 서지 않는다
  const rows = otherProviderRows(roster, subscriptionRows(CATALOG, roster), engines)
  expect(rows.map((r) => `${r.kind}:${r.id}`)).toEqual(['agent:deepseek', 'engine:gemini_cli'])
  // 구독 줄을 모르면 대표가 없다 - 그래도 커스텀 줄과 표시 없는 줄은 서지 않고, 엔진 목록이 없으면 엔진 전용 줄도 없다
  expect(otherProviderRows(roster, [], null).map((r) => r.id)).toEqual(['claude', 'claude-work', 'deepseek'])
  // 설치 표를 아직 못 받았다(null) - 구독 줄이 데려갈 수 있는 등록(계정 포함)만 늦추고 API 등록과 엔진 전용 줄은 바로 선다(Codex 재확인 #4 · #5 P2)
  expect(otherProviderRows(roster, null, engines).map((r) => `${r.kind}:${r.id}`)).toEqual(['agent:deepseek', 'engine:gemini_cli'])
})

test('while the install table loads, Other providers holds back every registration the table could name for a subscription, an account alone on its CLI too', () => {
  // 서버 `agent_catalog._agents_for` 와 같은 조인(`harness_catalog.row_for`) - id 가 하네스 id 인 등록, 아니면 명령이 그 하네스인 등록(로스터의 `harness_id`)
  const roster = [
    { id: 'claude-work', name: 'Claude Code · Work', harness_id: 'claude', runtime: 'cli', agent_class: 'base', account: { vendor: 'claude', label: 'Work' } },
    { id: 'grok', name: 'Grok API', runtime: 'openai_compat', agent_class: 'base' },       // HTTP 런타임이라 `harness_id` 가 없지만 id 로 조인된다
    { id: 'deepseek', name: 'DeepSeek', runtime: 'api', agent_class: 'base' },
    { id: 'aider', name: 'Aider', harness_id: 'aider', runtime: 'cli', agent_class: 'base' },  // 구독 줄이 없는 하네스
  ]
  const engines = { engine: { state: 'ready' }, runningKnown: true, agents: {}, engines: [
    { instanceId: 'gemini_cli', driver: 'acpRegistry', name: 'Gemini CLI', useInChat: false, enabled: false, engineOnly: true, instance: null },
  ] }
  const ids = (subs) => otherProviderRows(roster, subs, engines).map((r) => `${r.kind}:${r.id}`)
  expect(ids(null)).toEqual(['agent:deepseek', 'agent:aider', 'engine:gemini_cli'])
  // 설치 표가 그 계정을 Claude 의 대표로 골라도 계정은 대표가 되지 않고 Claude 줄 아래 제 계정 줄로 Subscriptions 에만 선다. 대표가 아닌 등록은 그때
  // Other providers 에 더해진다 - 선 줄이 빠지지 않는다
  const catalog = { installed: [{ id: 'claude', distro: null, agent_id: 'claude-work', enabled: true }], available: [], logins: {}, distros: [] }
  const subs = subscriptionRows(catalog, roster)
  const claude = subs.find((r) => r.id === 'claude')
  expect(claude.agentId).toBe(null)
  expect(claude.lines.map((a) => [a.id, a.main])).toEqual([['claude-work', false]])
  expect(ids(subs)).toEqual(['agent:grok', 'agent:deepseek', 'agent:aider', 'engine:gemini_cli'])
  expect(ids(null).filter((id) => !ids(subs).includes(id))).toEqual([])
})

test('an Other providers row carries no chip, names only what needs you, and why an agent cannot run in Chat', () => {
  const engines = { engine: { state: 'ready' }, runningKnown: true, engines: [], agents: {
    deepseek: { instanceId: null, driver: null, live: false, refusal: { code: 'unsupported_base', message: 'No engine for this CLI.' } },
    'claude-work': { instanceId: 'hub-claude-work', driver: 'claudeAgent', live: true, refusal: null },
  } }
  const agent = (id) => ({ kind: 'agent', id, agent: { id, agent_class: 'base' } })
  expect(otherProviderView(agent('claude-work'), undefined, engines)).toEqual({ meta: '', on: null, checking: true })
  expect(otherProviderView(agent('claude-work'), { installed: true, logged_in: true, email: 'work@example.com', readiness: { state: 'ready' } }, engines))
    .toEqual({ meta: 'Signed in as work@example.com', on: null, checking: false })
  expect(otherProviderView(agent('claude-work'), { installed: true, logged_in: false }, engines).meta).toBe('Signed out')
  // 고칠 것이 없는 모름(`Not checked yet`)은 낱말이 없다
  expect(otherProviderView(agent('claude-work'), { installed: true, logged_in: null }, engines).meta).toBe('')
  expect(otherProviderView(agent('deepseek'), { installed: true, key: 'missing' }, engines))
    .toEqual({ meta: 'Key missing · Runs in teams, not in Chat', on: null, checking: false })
  // Codex 재확인 #2 P2 - 끈 등록은 로그인된 CLI 여도 연결이 아니다(설치 표를 못 읽어 구독 줄 대신 이 묶음에 선 대표 등록도)
  const off = { kind: 'agent', id: 'claude', agent: { id: 'claude', agent_class: 'base', enabled: false } }
  expect(otherProviderView(off, { installed: true, logged_in: true, readiness: { state: 'ready' } }, engines))
    .toEqual({ meta: 'Removed from Nabla', on: null, checking: false })
  // Chat 만 아는 엔진은 Chat 의 켜기 스위치(`on` = useInChat)다
  const engine = (over) => ({ kind: 'engine', id: 'gemini_cli', engine: { instanceId: 'gemini_cli', driver: 'acpRegistry', useInChat: false, enabled: false,
    instance: { installed: true, status: 'ready', auth: 'authenticated', authLabel: null, running: false, pendingEnabled: null }, ...over } })
  expect(otherProviderView(engine({}), undefined, engines)).toEqual({ meta: CHAT_ONLY, on: false, checking: false })
  expect(otherProviderView(engine({ useInChat: true, enabled: true }), undefined, engines)).toEqual({ meta: CHAT_ONLY, on: true, checking: false })
  const signedOut = engine({ useInChat: true, enabled: true, instance: { installed: true, status: 'ready', auth: 'unauthenticated', authLabel: null, running: false, pendingEnabled: null } })
  expect(otherProviderView(signedOut, undefined, engines).meta).toBe(`Signed out · ${CHAT_ONLY}`)
  // D703 - 엔진이 알린 계정 꼬리표에 메일이 섞이면 줄의 둘째 글에 싣지 않는다(`authTag`)
  const mailed = { installed: true, status: 'ready', auth: 'authenticated', authLabel: 'Signed in as owner@example.com', running: false, pendingEnabled: null }
  expect(otherProviderView(engine({ instance: mailed }), undefined, engines).meta).toBe(CHAT_ONLY)
  expect(otherProviderView(engine({ instance: { ...mailed, authLabel: 'ChatGPT Plus' } }), undefined, engines).meta).toBe('ChatGPT Plus')
})


test('incomplete account checks are never presented as a connected subscription or account', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  const pending = { installed: true, logged_in: true, email: 'demo@example.test', uniqueness_verified: false }
  expect(providerRowState(rows.claude, pending)).toMatchObject({ state: 'unknown', meta: 'Checking sign-in', action: null })
  for (const one of [rows.claude.lines[0], line('claude-work', { account: true })]) expect(accountState(rows.claude, one, pending)).toMatchObject({ state: 'unknown', meta: 'Checking sign-in', action: null })
  expect(signedInAs(pending)).toBeNull()
  expect(subscriptionSteps(rows.claude, pending).at(-1).done).toBe(false)
  expect(subscriptionStatusLine(rows.claude, pending)).toEqual({ tone: 'live', text: 'Checking sign-in' })
  const verified = { ...pending, uniqueness_verified: true }
  expect(providerRowState(rows.claude, verified).state).toBe('connected')
  expect(accountState(rows.claude, rows.claude.lines[0], verified).meta).toBe('Signed in as demo@example.test')
})

// D760 · D769 - 공급자 하나는 짧은 상태 하나를 갖는다. `tone` 은 점의 모양이고(`warn` 은 할 일이 남았을 때만), `calm` 은 별일 없다는 낱말이라 왼쪽 줄에 그리지 않는다.
// 확인하지 못한 것을 됐다고 하지 않고, 메일은 어느 낱말에도 없다
const calm = (word, tone = 'unknown') => ({ word, tone, calm: true })
const said = (word, tone = 'unknown') => ({ word, tone, calm: false })

// 계정 하나의 짧은 상태(`accountState` 가 내는 꼴)
const IN = { on: true, said: calm('Signed in', 'ok') }, OUT = { on: true, said: said('Signed out', 'warn') }, OFF = { on: false, said: said('Off') }

test('the accounts of a provider add up to one word, and one that is switched off asks for nothing', () => {
  const cases = [
    [[IN], calm('Signed in', 'ok')], [[OUT], said('Signed out', 'warn')], [[OFF], said('Off')],
    [[IN, OUT], said('Account signed out', 'warn')], [[OUT, IN], said('Account signed out', 'warn')],                    // 되는 계정이 따로 있으면 그 공급자가 로그아웃된 것은 아니다
    [[OUT, OUT], said('Signed out', 'warn')], [[OFF, IN], calm('Signed in', 'ok')], [[OFF, OUT], said('Signed out', 'warn')],
    [[IN, { on: false, said: said('Signed out', 'warn') }], calm('Signed in', 'ok')],                                       // 꺼 둔 계정의 로그아웃은 할 일이 아니다
    [[IN, { on: true, said: said('Model disabled', 'warn') }], said('Model disabled', 'warn')],
    [[{ on: null, said: said('Not installed') }, IN], calm('Signed in', 'ok')], [[{ on: true, said: calm('Checking') }], calm('Checking')],
  ]
  for (const [accounts, want] of cases) expect(accountsWord(accounts), JSON.stringify(accounts.map((one) => one.said.word))).toEqual(want)
})

test('a listed provider has one short word, is quiet when all is well, and warns only when something is left to do', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  const claude = { installed: true, logged_in: true, email: 'demo@example.com' }
  const cases = [
    [rows.claude, claude, {}, {}, calm('Signed in', 'ok')],
    [{ ...rows.opencode, agentId: 'opencode' }, { installed: true, logged_in: true }, {}, {}, calm('Ready to use', 'ok')],     // 로그인 없이도 되므로 로그인됐다고 하지 않는다
    [rows.chatgpt, { installed: true, logged_in: false }, {}, {}, said('Signed out', 'warn')],
    [rows.grok, { installed: true, logged_in: null }, {}, {}, calm('Installed')],                       // 로그인을 알 수 없는 CLI 는 로그인됐다고 하지 않는다
    [rows.kimi, undefined, {}, {}, said('Installed')],                                                   // 깔렸지만 아직 들이지 않았다 - 쓰지 않는다는 말이라 보인다
    [rows.copilot, undefined, {}, {}, said('Not installed')],
    [rows.claude, undefined, { loaded: false }, {}, calm('Checking')],
    [rows.claude, { error: true, logged_in: null }, {}, {}, said('Status unavailable')],
    [{ ...rows.claude, removed: true }, claude, {}, {}, said('Off')],
    [rows.claude, { ...claude, uniqueness_verified: false }, {}, {}, calm('Checking sign-in')],
    [rows.claude, { ...claude, duplicate_of: 'other' }, {}, {}, said('Already connected', 'warn')],
    [rows.claude, { ...claude, readiness: { reason_code: 'model_disabled' } }, {}, {}, said('Model disabled', 'warn')],
    [rows.claude, claude, {}, { accounts: [IN, OUT] }, said('Account signed out', 'warn')],
    [rows.chatgpt, { installed: true, logged_in: false }, {}, { signingIn: true }, said('Signing in')],
    [rows.claude, claude, {}, { review: true }, said('Needs review', 'warn')],
    [rows.claude, claude, {}, { duplicate: true }, said('Already connected', 'warn')],
    [rows.hermes, { installed: true, logged_in: null }, { hermesConnected: true, hermesProfile: 'work', hermesInstalled: true }, {}, calm('Connected', 'ok')],
    [rows.hermes, { installed: true, logged_in: null }, { hermesInstalled: true }, {}, calm('Installed')],
  ]
  for (const [row, status, facts, extra, want] of cases) expect(subscriptionWord(row, status, facts, extra), `${row.id} ${want.word}`).toEqual(want)
  // 마지막 답으로 다시 선 줄은 단추를 거두지만, 낱말은 그 단추가 말하던 것 그대로다
  expect(subscriptionWord(rows.grok, { installed: true, logged_in: null }, { kept: true, catalogPhase: 'checking' })).toEqual(calm('Installed'))
  // 기본 등록 없이 계정만 남은 CLI 는 그 계정들로 말한다
  const only = byId(subscriptionRows(CATALOG, ROSTER.filter((a) => a.id !== 'claude').concat({ id: 'claude-work', name: 'Claude Work', harness_id: 'claude', runtime: 'cli', enabled: true,
    account: { vendor: 'claude', label: 'Work' } }))).claude
  const accounts = { ...only, agentId: null, installed: true }
  expect(subscriptionWord(accounts, undefined, {}, { accounts: [IN] })).toEqual(calm('Signed in', 'ok'))
  expect(subscriptionWord(accounts, undefined, {}, { accounts: [IN, OUT] })).toEqual(said('Account signed out', 'warn'))
  // 사람이 지금 하는 일은 계정들의 낱말보다 앞이다
  expect(subscriptionWord(accounts, undefined, {}, { accounts: [IN, OUT], signingIn: true })).toEqual(said('Signing in'))
})

test('the open provider says who is signed in, keeps the thing to do first, and leaves the other accounts to their own rows', () => {
  const rows = byId(subscriptionRows(CATALOG, ROSTER))
  const claude = { installed: true, logged_in: true, email: 'demo@example.com' }
  expect(subscriptionFacts(rows.claude, claude)).toEqual({ tone: 'ok', lines: ['Signed in as demo@example.com'] })
  expect(subscriptionFacts(rows.claude, { installed: true, logged_in: true })).toEqual({ tone: 'ok', lines: ['Signed in'] })
  expect(subscriptionFacts(rows.chatgpt, { installed: true, logged_in: false })).toEqual({ tone: 'warn', lines: ['Signed out'] })
  expect(subscriptionFacts(rows.claude, claude, {}, { review: true })).toEqual({ tone: 'warn', lines: ['Needs review', 'Signed in as demo@example.com'] })
  // 둘째 계정의 로그아웃은 그 계정의 줄이 말한다 - 왼쪽 줄만 그 사정을 알린다
  expect(subscriptionFacts(rows.claude, claude, {}, { accounts: [IN, OUT] })).toEqual({ tone: 'ok', lines: ['Signed in as demo@example.com'] })
  // 엔진 전용은 Chat 에서만 돈다는 말, 엔진이 없는 것은 팀과 루틴에서 돈다는 말이 뒤에 선다
  const engine = { kind: 'engine', id: 'gemini_cli', engine: { instanceId: 'gemini_cli', driver: 'acpRegistry', useInChat: true, enabled: true,
    instance: { installed: true, status: 'ready', auth: 'authenticated', authLabel: null, running: false, pendingEnabled: null } } }
  const engines = { engine: { state: 'ready' }, runningKnown: true, engines: [], agents: {} }
  expect(otherProviderFacts(engine, undefined, engines)).toEqual({ tone: 'ok', lines: [CHAT_ONLY] })
  expect(otherProviderFacts({ ...engine, engine: { ...engine.engine, useInChat: false } }, undefined, engines)).toEqual({ tone: 'unknown', lines: ['Off', CHAT_ONLY] })
  const agent = { kind: 'agent', id: 'deepseek', agent: { id: 'deepseek', agent_class: 'base' } }
  expect(otherProviderFacts(agent, { installed: true, logged_in: true, email: 'demo@example.com', readiness: { state: 'ready' } })).toEqual({ tone: 'ok', lines: ['Signed in as demo@example.com'] })
  expect(otherProviderFacts(agent, { installed: true, key: 'missing' })).toEqual({ tone: 'warn', lines: ['Key missing'] })
})

test('other providers and personal agents keep to the same short words', () => {
  const agent = (over = {}) => ({ kind: 'agent', id: 'deepseek', agent: { id: 'deepseek', agent_class: 'base', ...over } })
  expect(otherProviderWord(agent({ enabled: false }), { installed: true, logged_in: true })).toEqual(said('Off'))
  expect(otherProviderWord(agent(), undefined)).toEqual(calm('Checking'))
  expect(otherProviderWord(agent(), { installed: true, logged_in: true, email: 'demo@example.com', readiness: { state: 'ready' } })).toEqual(calm('Signed in', 'ok'))
  expect(otherProviderWord(agent(), { installed: true, key: 'missing' })).toEqual(said('Key missing', 'warn'))
  const engine = (over = {}) => ({ kind: 'engine', id: 'gemini_cli', engine: { instanceId: 'gemini_cli', driver: 'acpRegistry', useInChat: true, enabled: true,
    instance: { installed: true, status: 'ready', auth: 'authenticated', authLabel: null, running: false, pendingEnabled: null }, ...over } })
  const engines = { engine: { state: 'ready' }, runningKnown: true, engines: [], agents: {} }
  expect(otherProviderWord(engine(), undefined, engines)).toEqual(calm('Chat only', 'ok'))
  expect(otherProviderWord(engine({ useInChat: false }), undefined, engines)).toEqual(said('Off'))
  // 봇이 로그인을 마쳤는지는 이 PC 가 볼 수 없다 - 연결됐다고 하지 않는다
  expect(botWord({ state: 'unknown' })).toEqual(calm('Checking'))
  expect(botWord({ key: { issued_at: '2026-10-22T09:00:00Z' } })).toEqual(calm('Connection key'))
  expect(botWord({ oauthReady: true })).toEqual(calm('Ready to sign in'))
  expect(botWord({ id: 'conn:mine' })).toEqual(said('No key yet'))
  expect(keyWord()).toEqual(calm('API key'))
  expect([{ id: 'muse' }, { id: 'muse', oauthReady: true }, { id: 'muse', key: { issued_at: 'x' } }, { id: 'conn:mine' }, null].map(botLinked)).toEqual([false, true, true, true, false])
})

test('this computer counts as reachable for a cloud bot only while its tunnel is up', () => {
  const pc = (over = {}) => ({ signed_in: true, this_device: { host_enabled: true, allow_remote_mcp: true, tunnel_connected: true, relay_online: true, pc_home: { paired: false }, ...over } })
  expect(pcReach(pc())).toBe('ready')
  expect(pcReach(pc({ pc_home: { paired: true } }))).toBe('linked')
  expect(pcReach(pc({ tunnel_connected: false }))).toBe('waiting')
  expect(pcReach(pc({ relay_online: false }))).toBe('waiting')
  expect(pcReach(pc({ host_enabled: false }))).toBe('off')
  expect(pcReach(pc({ allow_remote_mcp: false }))).toBe('off')
  expect(pcReach({ ...pc(), signed_in: false })).toBe('off')
  // 이어진 적이 있어도 지금 닿지 않으면 연결됐다고 하지 않는다
  expect(pcReach(pc({ pc_home: { paired: true }, tunnel_connected: false }))).toBe('waiting')
  for (const unknown of [null, undefined, {}, { signed_in: true }]) expect(pcReach(unknown)).toBeNull()
})
