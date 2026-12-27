// 에이전트 상세 › Apps 창의 에이전트 자기 설정 앱 - 앱을 그 에이전트의 공식 길(CLI 의 `mcp add` · 문서의 설정 파일)로 넣고 빼고, 그 에이전트의 공식 로그인을 그 앱의
// 줄에서 돌린다. 앞쪽은 순수 모델(features/marketplace/nativeView.js)을 node 에서 재고, 뒤쪽은 화면이다: 줄의 상태 · Add 창의 칸과 명령 미리보기 · 넣은 뒤 곧바로 여는 로그인 ·
// 에이전트 자기 앱에서만 되는 로그인 · 빼기 확인 · 연결 확인 · 길이 없는 에이전트의 `Not supported` · 라우트가 없는 판(404)의 다리만의 목록.
// `/api/apps/**` 는 apps-fixtures 의 스텁, `/api/apps/native/**` 는 apps-native-fixtures 의 스텁이 답한다(서버 계약 그대로의 보기 문서). 터미널 스트림은 가짜 WebSocket 이다 -
// 실제 CLI · 에이전트 설정 파일 · 키링은 건드리지 않는다. 그림은 켤 때만 찍는다: NABLA_NATIVE_SHOTS=<폴더>(라이트 · 다크).
import { test, expect } from './nablaTest.js'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import * as nv from '../src/features/marketplace/nativeView.js'
import { AGENTS, SHELL_WARNING, conn, connectApp, connectedRow, openAgentApps, pick, stubApps, writes } from './apps-fixtures.js'
import { stubNative, stubTerminal } from './apps-native-fixtures.js'

// ── 서버 문서(계약 §2.3 의 꼴) ─────────────────────────────────────────────────

const CLAUDE_ROUTE = { name: 'Claude Code', docs: ['https://code.claude.com/docs/en/mcp'], checked: '2026-11-04', cli: '2.1.318', where: '~/.claude.json (user scope)' }
const KIMI_ROUTE = { name: 'Kimi Code', docs: ['https://github.com/MoonshotAI/kimi-code/blob/main/docs/en/customization/mcp.md'], checked: '2026-11-04', cli: '2.4.1', where: '~/.kimi-code/mcp.json' }
const PAT_REASON = 'Needs a personal access token that the agent would save in plain text'
const NEEDS_SETTING_LINE = 'Needs a project setting Nabla cannot store yet'
// 서버의 꼴 그대로다(backend/native_apps.py 의 `Option.to_json`) - 보내는 값은 id, value 는 그 갈래의 끝점
const LINEAR_CHOICES = [
  { id: 'read', label: 'Read only', value: 'https://mcp.linear.app/mcp/readonly' },
  { id: 'write', label: 'Read and write', value: 'https://mcp.linear.app/mcp' },
]
const run = (preview, downloads = null) => ({ kind: 'run', preview, downloads })
const login = (app) => ({ kind: 'terminal', preview: `claude mcp login ${app}`, note: null })
const row = (app, o = {}) => ({ app, state: 'available', name: app, reason: null, sign_in: null, status: null, detail: null, options: [], add: null, remove: null, docs: [], ...o })
const unavailable = (app, reason) => row(app, { state: 'unavailable', reason })
const claudeHttp = (app, url, o = {}) => row(app, {
  sign_in: login(app), add: run(`claude mcp add -s user -t http ${app} ${url}`), remove: run(`claude mcp remove -s user ${app}`), ...o,
})
const FILESYSTEM = row('filesystem', {
  options: [{ id: 'folder', kind: 'folder', label: 'Folder', required: true }],
  add: run('claude mcp add -s user filesystem -- npx -y @modelcontextprotocol/server-filesystem <folder>', '@modelcontextprotocol/server-filesystem'),
  remove: run('claude mcp remove -s user filesystem'), docs: ['https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem'],
})
const PLAYWRIGHT = row('playwright', {
  add: run('claude mcp add -s user playwright -- npx @playwright/mcp@latest --isolated --headless', '@playwright/mcp'), remove: run('claude mcp remove -s user playwright'),
})
const view = (agentId, o = {}) => ({
  agent_id: agentId, supported: true, family: agentId, harness_name: 'Claude Code', reason: null, route: CLAUDE_ROUTE, isolated: false,
  live: { available: true, checked_at: null }, error: null, apps: [], ...o,
})

// Claude Code 의 목록 - 상태마다 한 앱(GitHub 은 다리로 이은 연결, Google Drive 는 다리만 닿는 앱)
const claudeStates = () => view('claude', { apps: [
  unavailable('github', PAT_REASON),
  claudeHttp('slack', 'https://mcp.slack.com/mcp', { state: 'plugin', name: 'plugin:slack:slack' }),
  claudeHttp('notion', 'https://mcp.notion.com/mcp', { docs: ['https://developers.notion.com/docs/get-started-with-mcp'] }),
  claudeHttp('linear', 'https://mcp.linear.app/mcp/readonly', { state: 'added', status: 'connected' }),
  unavailable('google-drive', 'Needs your own Google Cloud OAuth client'),
  { ...FILESYSTEM, state: 'elsewhere', name: 'files' },
  { ...PLAYWRIGHT, state: 'conflict', name: 'playwright' },
  claudeHttp('supabase', 'https://mcp.supabase.com/mcp?read_only=true&project_ref=abcdefghijklmnopqrst', { state: 'added', status: 'needs_auth', detail: 'Needs sign-in' }),
  claudeHttp('vercel', 'https://mcp.vercel.com', { docs: ['https://vercel.com/docs/agent-resources/vercel-mcp'] }),
] })

// Add 창의 칸을 재는 목록 - 넣을 수 있는 앱마다 칸 한 종류
const claudeOptions = () => view('claude', { apps: [
  unavailable('github', PAT_REASON),
  claudeHttp('linear', 'https://mcp.linear.app/mcp/readonly', { options: [{ id: 'access', kind: 'choice', label: 'Access', default: 'read', choices: LINEAR_CHOICES, required: true }] }),
  claudeHttp('notion', 'https://mcp.notion.com/mcp', { docs: ['https://developers.notion.com/docs/get-started-with-mcp'] }),
  FILESYSTEM,
  claudeHttp('supabase', 'https://mcp.supabase.com/mcp?read_only=true&project_ref=<project ref>',
    { options: [{ id: 'project_ref', kind: 'text', label: 'Project ref', pattern: '^[a-z]{20}$', required: true }] }),
  claudeHttp('vercel', 'https://mcp.vercel.com', { docs: ['https://vercel.com/docs/agent-resources/vercel-mcp'] }),
] })

// Kimi Code - 넣기는 설정 파일 고치기이고 로그인은 Kimi 자기 TUI 에서만 된다. 다리는 닿지 않고 격리 실행은 이 앱들을 싣지 않는다
const KIMI_NOTE = 'Sign in from Kimi Code with /mcp-config login notion'
const kimiView = () => view('kimi', {
  family: 'kimi', harness_name: 'Kimi Code', route: KIMI_ROUTE, isolated: true, live: { available: false, checked_at: null }, apps: [
    unavailable('github', PAT_REASON),
    row('notion', { sign_in: { kind: 'note', preview: '', note: KIMI_NOTE }, add: { kind: 'edit', preview: 'Edits ~/.kimi-code/mcp.json' },
      remove: { kind: 'edit', preview: 'Edits ~/.kimi-code/mcp.json' }, docs: ['https://developers.notion.com/docs/get-started-with-mcp'] }),
  ],
})
const hermesView = () => ({ agent_id: 'hermes', supported: false, family: 'hermes', harness_name: 'Hermes', reason: 'Not available for agents running in WSL yet',
  route: null, isolated: false, live: { available: false, checked_at: null }, error: null, apps: [] })

const nativeRow = (page, app) => page.getByTestId(`native-row-${app}`)
const statusOf = (page, app) => nativeRow(page, app).getByTestId('native-status')
const nativeWrites = (state) => state.calls.filter((c) => c.method !== 'GET').map((c) => [c.method, c.path])
const viewReads = (state, agent) => state.calls.filter((c) => c.method === 'GET' && c.path === `/api/apps/native/${agent}`).length

// ── 순수 모델 ──────────────────────────────────────────────────────────────────

test('the native view is read safely: unknown values offer nothing, links must be web addresses, options parse at the edge', () => {
  const empty = nv.nativeView({})
  expect(empty).toMatchObject({ supported: false, isolated: false, live: { available: false, checkedAt: null }, route: { name: '', docs: [] } })
  expect(empty.apps.size).toBe(0)
  expect(nv.nativeView(null).supported).toBe(false)
  expect(nv.nativeView({ supported: 'yes' }).supported).toBe(false)               // 참이라고 말해야 지원한다

  const read = nv.nativeView({ supported: true, live: { available: true, checked_at: '2026-11-05T09:00:00Z' }, route: { name: 'Claude Code', docs: ['javascript:alert(1)', 'https://code.claude.com/docs/en/mcp'] },
    apps: [{ app: 'x', state: 'odd' }, { app: 'slack', state: 'plugin', name: 'plugin:slack:slack' }, { state: 'added' }, { app: 'x', state: 'added' }] })
  expect(read.route.docs).toEqual(['https://code.claude.com/docs/en/mcp'])
  expect(read.live).toEqual({ available: true, checkedAt: '2026-11-05T09:00:00Z', error: '' })
  expect([...read.apps.keys()]).toEqual(['x', 'slack'])                            // id 없는 줄은 버리고 같은 id 는 처음 것이다
  expect(read.apps.get('x')).toMatchObject({ state: 'unavailable', signIn: null, add: null, remove: null, status: null })
  expect(read.apps.get('slack').plugin).toBe('slack')                              // Claude Code 의 플러그인 서버 이름에서 읽는다
  expect(nv.nativeApp({ app: 'slack', state: 'plugin', plugin: 'Slack tools', name: 'plugin:slack:slack' }).plugin).toBe('Slack tools')
  expect(nv.nativeApp({ app: 'a', sign_in: { kind: 'browser' }, add: { kind: 'shell', preview: 'x' }, status: 'green' })).toMatchObject({ signIn: null, add: null, status: null })

  // 칸 - 고르기는 글 갈래와 `{ value, label, url }` 갈래를 둘 다 받고, 없는 기본값은 첫 갈래다. 이 엔진이 못 읽는 무늬는 서버에만 맡긴다
  expect(nv.nativeOption({ id: 'access', kind: 'choice', choices: ['read', 'write'], default: 'admin' })).toMatchObject({
    label: 'Access', default: 'read', choices: [{ value: 'read', label: 'Read', url: '' }, { value: 'write', label: 'Write', url: '' }] })
  expect(nv.nativeOption({ id: 'access', kind: 'choice', default: 'write', choices: LINEAR_CHOICES }).default).toBe('write')
  expect(nv.nativeOption({ id: 'access', kind: 'choice', choices: [] })).toBeNull()
  expect(nv.nativeOption({ id: 'x', kind: 'secret' })).toBeNull()
  expect(nv.nativeOption({ id: 'project_ref', kind: 'text', pattern: '(?P<bad>x)' })).toMatchObject({ label: 'Project ref', pattern: null, required: false, default: '' })
})

test('each catalog row picks one way in: a bridge connection, the agent\'s own settings, the bridge, or nothing', () => {
  const view = nv.nativeView({ supported: true, apps: [{ app: 'notion', state: 'added' }, { app: 'github', state: 'unavailable', reason: PAT_REASON }, { app: 'slack', state: 'conflict' }] })
  const r = (id, o = {}) => ({ id, app: { id, available: true, unavailableReason: '' }, connection: null, ...o })
  expect(nv.rowKind(r('github', { connection: { app: 'github' } }), view, true)).toBe('connection')   // 다리로 이은 앱은 그 연결 줄 그대로다
  expect(nv.rowKind(r('notion'), view, false)).toBe('native')
  expect(nv.rowKind(r('slack'), view, true)).toBe('native')                                         // 겹침도 자기 설정 줄이 까닭을 말한다
  expect(nv.rowKind(r('github'), view, true)).toBe('bridge')                                        // 자기 설정으로는 안 되고 다리가 닿는다
  expect(nv.rowKind(r('github', { app: { id: 'github', available: false } }), view, true)).toBe('none')
  expect(nv.rowKind(r('github'), view, false)).toBe('none')
  expect(nv.rowKind(r('linear'), view, false)).toBe('none')                                         // 보기에 없는 앱
  // 보기가 없으면(옛 서버 · 못 읽음) 오늘의 목록이다 - 연결이 아닌 줄은 모두 다리 줄이고 `Connect` 는 닿는가로 화면이 정한다
  for (const reachable of [true, false]) expect(nv.rowKind(r('notion'), null, reachable)).toBe('bridge')
  // 지원하지 않는 에이전트의 보기는 앱 줄이 있어도 자기 설정 줄을 내지 않는다
  expect(nv.rowKind(r('notion'), { ...view, supported: false }, true)).toBe('bridge')

  // D661 - Chat 의 앱 중계는 Nabla 다리의 연결만 싣는다(특화 에이전트의 Chat 세션은 그 에이전트 자기 설정의 앱을 싣지 않는다, D657 4). 그래서 Chat 이 그 에이전트를
  // 돌리는 판(`relay`)이면 아직 넣지 않은 앱은 다리 줄(`Connect`)이고, 이미 자기 설정에 든 앱(added · plugin · elsewhere · conflict)은 그 줄 그대로다
  const own = nv.nativeView({ supported: true, apps: [{ app: 'filesystem', state: 'available' }, { app: 'notion', state: 'added' }, { app: 'slack', state: 'plugin' },
    { app: 'github', state: 'unavailable', reason: PAT_REASON }] })
  expect(nv.rowKind(r('filesystem'), own, true, true)).toBe('bridge')
  expect(nv.rowKind(r('filesystem'), own, true, false)).toBe('native')                                // 기본 에이전트는 그대로 자기 설정의 `Add` 다(D583)
  expect(nv.rowKind(r('notion'), own, true, true)).toBe('native')
  expect(nv.rowKind(r('slack'), own, true, true)).toBe('native')
  expect(nv.rowKind(r('github'), own, true, true)).toBe('bridge')
  expect(nv.rowKind(r('filesystem'), own, false, true)).toBe('native')                               // 다리가 닿지 않으면 자기 설정 줄로 물러난다
  expect(nv.rowKind(r('filesystem', { app: { id: 'filesystem', available: false } }), own, true, true)).toBe('native')
  // 다리에 붙을 수 없는 앱(Supabase 의 needs_setting)도 다리 줄이다 - 그 줄이 까닭을 말하고 Connect 를 내지 않는다
  expect(nv.rowKind(r('filesystem', { app: { id: 'filesystem', available: true, needsSetting: 'Needs a project setting Nabla cannot store yet' } }), own, true, true)).toBe('bridge')
  // `relay` 는 `chat_delivery` 만이 아니라 Chat 에 닿는가까지 본다 - 서버는 거절한 특화 에이전트에도 `chat_delivery` 를 싣는다(chat_reach 가 거절 전에 채운다)
  const delivery = { id: 'chat:claudeAgent', name: 'Chat (Claude Code)', measured: false }
  const chat = (reachable) => ({ runs: { reachable: true, reason: '' }, chat: { reachable, reason: reachable ? '' : 'Use in chat is off for this agent', measured: false } })
  expect(nv.chatRelays({ chatDelivery: delivery, surfaces: chat(true) })).toBe(true)
  expect(nv.chatRelays({ chatDelivery: delivery, surfaces: chat(false) })).toBe(false)              // Chat 이 거절한 특화 에이전트 - D583 그대로 자기 설정의 `Add`
  expect(nv.chatRelays({ chatDelivery: null, surfaces: chat(true) })).toBe(false)                  // 기본 에이전트 · 엔진 목록을 못 읽은 판
  expect(nv.chatRelays({ chatDelivery: delivery, surfaces: null })).toBe(false)                    // `surfaces` 가 없는 옛 서버

  const why = (id, o = {}, v = view, bridge = { reason: "Not available for this agent's runner" }) => nv.unavailableReason(r(id, o), v, bridge)
  expect(why('github')).toBe(PAT_REASON)
  expect(why('linear')).toBe("Not available for this agent's runner")
  expect(why('vercel', { app: { id: 'vercel', available: false, unavailableReason: 'Vercel only accepts reviewed clients' } })).toBe('Vercel only accepts reviewed clients')
  expect(why('notion', {}, { ...view, supported: false, reason: 'Not available for agents running in WSL yet' })).toBe('Not available for agents running in WSL yet')
})

test('Not supported needs all three: no own-settings route, no bridge reach, no bridge connection', () => {
  const unsupported = nv.nativeView({ supported: false, reason: 'No route' })
  const bridge = (o = {}) => ({ reachable: false, connections: [], ...o })
  expect(nv.notSupported(unsupported, bridge())).toBe(true)
  expect(nv.notSupported(unsupported, null)).toBe(true)
  expect(nv.notSupported(unsupported, bridge({ reachable: true }))).toBe(false)
  expect(nv.notSupported(unsupported, bridge({ connections: [{ app: 'github' }] }))).toBe(false)
  expect(nv.notSupported(nv.nativeView({ supported: true }), bridge())).toBe(false)
  expect(nv.notSupported(null, bridge())).toBe(false)                              // 라우트가 없는 판은 오늘의 화면이다
})

test('a row says one status, and a sign-in that just finished holds until the next connection check', () => {
  const app = (o) => nv.nativeApp({ app: 'notion', state: 'added', sign_in: { kind: 'terminal' }, ...o })
  const line = (o, signedIn = false) => nv.nativeStatus(app(o), 'Claude Code', signedIn)
  expect(nv.nativeStatus(nv.nativeApp({ app: 'notion', state: 'available' }), 'Claude Code')).toBeNull()
  expect(nv.nativeStatus(nv.nativeApp({ app: 'github', state: 'unavailable' }), 'Claude Code')).toBeNull()
  expect(line({ status: 'connected' })).toEqual({ label: 'Signed in', tone: 'ok' })
  expect(line({ status: 'connected', sign_in: null })).toEqual({ label: 'Added', tone: 'ok' })
  expect(line({ status: 'needs_auth' })).toEqual({ label: 'Sign-in needed', tone: 'warn' })
  expect(line({ status: 'failed' })).toEqual({ label: "Can't connect", tone: 'err' })
  expect(line({ status: 'disabled' })).toEqual({ label: 'Off', tone: 'unknown' })
  expect(line({ status: 'pending' })).toEqual({ label: 'Waiting for approval', tone: 'warn' })
  for (const status of ['configured', 'unknown', null]) expect(line({ status })).toEqual({ label: 'Added', tone: 'info' })
  // 막 끝난 로그인은 지난 확인의 `Sign-in needed` 를 이긴다 - 꺼진 서버 · 승인 대기는 로그인이 고치는 것이 아니라 그대로다
  expect(line({ status: 'needs_auth' }, true)).toEqual({ label: 'Signed in', tone: 'ok' })
  expect(line({ status: 'disabled' }, true).label).toBe('Off')
  // Codex 는 로그아웃된 앱을 `detail: 'Not signed in'` 으로 알린다 - 예전 로그인 표시가 있어도 `Sign-in needed`(warn) 로 읽는다
  expect(line({ status: 'configured', detail: 'Not signed in' })).toEqual({ label: 'Sign-in needed', tone: 'warn' })
  expect(line({ status: 'configured', detail: 'Not signed in' }, true)).toEqual({ label: 'Sign-in needed', tone: 'warn' })
  expect(nv.nativeStatus(nv.nativeApp({ app: 'slack', state: 'plugin', name: 'plugin:slack:slack' }), 'Claude Code').label).toBe('Added by the slack plugin')
  expect(nv.nativeStatus(nv.nativeApp({ app: 'slack', state: 'plugin', name: 'slack' }), 'Claude Code').label).toBe('Added by a plugin')
  expect(nv.nativeStatus(nv.nativeApp({ app: 'filesystem', state: 'elsewhere', name: 'files' }), 'Claude Code').label).toBe('Added in Claude Code as files')
  expect(nv.nativeStatus(nv.nativeApp({ app: 'playwright', state: 'conflict', name: 'playwright' }), 'Claude Code').label).toBe('Claude Code has another server named playwright')

  expect(nv.canSignIn(app({ status: 'needs_auth' }))).toBe(true)
  expect(nv.canSignIn(app({ status: 'configured' }))).toBe(true)
  expect(nv.canSignIn(app({ status: 'configured', detail: 'Not signed in' }), true)).toBe(true)
  expect(nv.canSignIn(app({ status: 'connected' }))).toBe(false)
  expect(nv.canSignIn(app({ status: 'needs_auth' }), true)).toBe(false)
  expect(nv.canSignIn(app({ status: 'needs_auth', sign_in: null }))).toBe(false)
  expect(nv.canSignIn(nv.nativeApp({ app: 'slack', state: 'plugin', sign_in: { kind: 'terminal' } }))).toBe(false)

  // 표시는 표시할 때의 마지막 확인 시각을 쥔다 - 확인이 다시 돌아 시각이 바뀌거나 Codex 가 로그아웃을 알리면 표시는 끝난다
  const before = nv.nativeView({ live: { checked_at: '2026-11-05T08:00:00Z' } })
  const marks = new Map([['notion', '2026-11-05T08:00:00Z']])
  expect(nv.signedInMark(marks, 'notion', before)).toBe(true)
  expect(nv.signedInMark(marks, 'linear', before)).toBe(false)
  expect(nv.signedInMark(marks, 'notion', nv.nativeView({ live: { checked_at: '2026-11-05T09:00:00Z' } }))).toBe(false)
  expect(nv.signedInMark(new Map([['notion', null]]), 'notion', nv.nativeView({}))).toBe(true)
  expect(nv.signedInMark(new Map([['notion', null]]), 'notion', nv.nativeView({ apps: [{ app: 'notion', state: 'added', status: 'configured', detail: 'Not signed in' }] }))).toBe(false)
  expect(nv.signedInMark(marks, 'notion', null)).toBe(false)
})

test('the Add window shows the command it runs, filled in for display only, and checks each option before Add', () => {
  expect(nv.commandLine({ kind: 'run', preview: 'claude mcp add -s user notion' })).toEqual({ label: 'Runs', text: 'claude mcp add -s user notion' })
  expect(nv.commandLine({ kind: 'terminal', preview: 'codex mcp add notion --url https://mcp.notion.com/mcp' }).label).toBe('Runs')
  expect(nv.commandLine({ kind: 'edit', preview: 'Edits ~/.kimi-code/mcp.json' })).toEqual({ label: 'Edits', text: '~/.kimi-code/mcp.json' })
  expect(nv.commandLine(null)).toEqual({ label: 'Runs', text: '' })

  const folder = nv.nativeOption({ id: 'folder', kind: 'folder', label: 'Folder', required: true })
  const ref = nv.nativeOption({ id: 'project_ref', kind: 'text', label: 'Project ref', pattern: '^[a-z]{20}$', required: true })
  const access = nv.nativeOption({ id: 'access', kind: 'choice', label: 'Access', default: 'read', choices: LINEAR_CHOICES, required: true })
  expect(nv.placeholderOf(ref)).toBe('<project ref>')
  const fs = 'claude mcp add -s user filesystem -- npx -y @modelcontextprotocol/server-filesystem <folder>'
  expect(nv.displayPreview(fs, [folder], { folder: '' })).toBe(fs)
  expect(nv.displayPreview(fs, [folder], { folder: 'notes' })).toBe(fs)                         // 틀린 값은 자리표 그대로다
  expect(nv.displayPreview(fs, [folder], { folder: 'C:\\Work\\notes' })).toBe(fs.replace('<folder>', 'C:\\Work\\notes'))
  const sb = 'claude mcp add -s user -t http supabase https://mcp.supabase.com/mcp?read_only=true&project_ref=<project ref>'
  expect(nv.displayPreview(sb, [ref], { project_ref: 'abcdefghijklmnopqrst' })).toBe(sb.replace('<project ref>', 'abcdefghijklmnopqrst'))
  // 고르기 - 기본 갈래의 주소를 든 미리보기는 고른 갈래의 주소로, 자리표는 갈래의 주소로 바뀐다
  const ln = 'claude mcp add -s user -t http linear https://mcp.linear.app/mcp/readonly'
  expect(nv.displayPreview(ln, [access], { access: 'read' })).toBe(ln)
  expect(nv.displayPreview(ln, [access], { access: 'write' })).toBe('claude mcp add -s user -t http linear https://mcp.linear.app/mcp')
  expect(nv.displayPreview('codex mcp add linear --url <access>', [access], { access: 'write' })).toBe('codex mcp add linear --url https://mcp.linear.app/mcp')

  // 폴더 칸은 서버의 규칙을 먼저 말한다 - 이 PC 의 전체 경로, 기호 없음, 260자 안
  expect(nv.optionProblem(folder, '')).toBe('')
  expect(nv.optionProblem(folder, 'C:\\Work\\notes')).toBe('')
  expect(nv.optionProblem(folder, '/home/me/notes')).toBe('')
  expect(nv.optionProblem(folder, 'notes')).toBe('Use a full path, like C:\\Projects\\notes')
  expect(nv.optionProblem(folder, '\\\\server\\share')).toBe('Use a folder on this computer')
  expect(nv.optionProblem(folder, 'C:\\Work\\50%')).toBe('Remove symbols such as % or & from the folder path')
  expect(nv.optionProblem(folder, 'C:\\a&b')).toBe('Remove symbols such as % or & from the folder path')
  expect(nv.optionProblem(folder, `C:\\${'a'.repeat(260)}`)).toBe('Use a shorter folder path')
  expect(nv.optionProblem(ref, 'abc')).toBe('Check the project ref')
  expect(nv.optionProblem(access, 'admin')).toBe('Choose one of the options')
  expect(nv.optionsReady([folder, access], nv.initialValues([folder, access]))).toBe(false)          // 꼭 채울 폴더가 비었다
  expect(nv.optionsReady([folder, access], { folder: 'C:\\Work', access: 'read' })).toBe(true)
  expect(nv.optionValues([folder, ref, access], { folder: '  C:\\Work  ', project_ref: '', access: 'write' })).toEqual({ folder: 'C:\\Work', access: 'write' })

  const notion = nv.nativeApp({ app: 'notion', sign_in: { kind: 'terminal' }, add: { kind: 'run' } })
  const kimi = nv.nativeApp({ app: 'notion', sign_in: { kind: 'note', note: KIMI_NOTE }, add: { kind: 'edit' } })
  const fsApp = nv.nativeApp({ app: 'filesystem', add: { kind: 'run', downloads: '@modelcontextprotocol/server-filesystem' } })
  expect([nv.addLabel(notion), nv.addLabel(kimi), nv.addLabel(fsApp)]).toEqual(['Add and sign in', 'Add', 'Add'])
  expect(nv.downloadsNote(fsApp, 'Claude Code')).toBe('Downloads @modelcontextprotocol/server-filesystem from npm the first time Claude Code starts it.')
  expect(nv.downloadsNote(notion, 'Claude Code')).toBe('')
  expect(nv.TRADEMARKS.vercel).toBe('Vercel, the Vercel design, Next.js and related marks, designs and logos are trademarks or registered trademarks of Vercel, Inc. or its affiliates in the US and other countries.')
  // 2026-11-05 결정으로 공식 로고를 싣는 넷 - 각자의 지침이 권하는 고지(NOTICE 와 같은 글). Filesystem 의 로고는 MCP 프로젝트의 마크다
  expect(nv.TRADEMARKS.slack).toBe('Slack is a trademark and service mark of Slack Technologies, Inc., registered in the U.S. and in other countries.')
  expect(nv.TRADEMARKS.notion).toBe('Notion and the Notion logo are trademarks of Notion Labs, Inc.')
  expect(nv.TRADEMARKS.filesystem).toBe('Model Context Protocol and MCP are trademarks of LF Projects, LLC.')
  expect(nv.TRADEMARKS.playwright).toBe('The Playwright logo is © Microsoft Corporation.')
  expect(nv.TRADEMARK_NOTICES).toEqual(expect.arrayContaining(Object.values(nv.TRADEMARKS)))
})

test('a failed official command shows its one safe line; other failures read like the rest of Apps', () => {
  const failed = (status, message) => Object.assign(new Error(message), { status })
  expect(nv.nativeErrorLine(failed(502, 'Server notion already exists in user config'), 'add Notion')).toBe("Couldn't add Notion — server notion already exists in user config")
  expect(nv.nativeErrorLine(failed(502, 'MCP server notion is not configured'), 'remove Notion')).toBe("Couldn't remove Notion — MCP server notion is not configured")
  expect(nv.nativeErrorLine(failed(502, 'x'.repeat(200)), 'add Notion')).toMatch(/^Couldn't add Notion — x{119}…$/)
  expect(nv.nativeErrorLine(failed(409, 'Another change on this agent is running'), 'add Notion')).toMatch(/^Couldn't add Notion — /)
  expect(nv.nativeErrorLine(failed(500, 'Traceback (most recent call last)'), 'add Notion')).not.toContain('Traceback')
})

// ── 화면 ───────────────────────────────────────────────────────────────────────

const withGithub = () => [{ ...AGENTS[0], connections: [conn('github', { credential: 'bearer', secret_ref: true })] }, AGENTS[1], AGENTS[2], AGENTS[3]]
  .map((a) => structuredClone(a))

test('a supported agent lists each app once with one status line, and only bridge rows keep Connect', async ({ page }) => {
  await stubApps(page, { agents: withGithub() })
  const state = await stubNative(page, { claude: claudeStates() })
  await openAgentApps(page, 'claude')
  const pane = page.getByTestId('agent-apps')
  await expect(nativeRow(page, 'notion')).toBeVisible()
  await expect(pane.locator('[data-app-row]')).toHaveCount(9)
  await expect(pane.locator('[data-app-row][data-kind="native"]')).toHaveCount(7)
  // 다리로 이은 앱(GitHub)이 있으니 ⋯ 메뉴의 설명이 다리의 경고를 말한다
  await pick(page, 'agent-apps-menu', 'agent-apps-about')
  const about = page.getByTestId('ask-box')
  await expect(about).toContainText(SHELL_WARNING)
  await about.getByRole('button', { name: 'OK', exact: true }).click()

  // 아직 넣지 않은 앱 - 상태 줄 없이 `Add`
  for (const app of ['notion', 'vercel']) {
    await expect(nativeRow(page, app)).toHaveAttribute('data-state', 'available')
    await expect(statusOf(page, app)).toHaveCount(0)
    await expect(page.getByTestId(`native-add-${app}`)).toBeEnabled()
  }
  await expect(page.getByTestId('native-add-notion')).toHaveAccessibleName('Add Notion')
  // 넣고 로그인한 앱 · 로그인이 필요한 앱
  await expect(statusOf(page, 'linear')).toHaveText('Signed in')
  await expect(page.getByTestId('native-sign-in-linear')).toHaveCount(0)
  await expect(page.getByTestId('native-remove-linear')).toHaveAccessibleName('Remove Linear')
  await expect(statusOf(page, 'supabase')).toHaveText('Sign-in needed')
  await expect(page.getByTestId('native-sign-in-supabase')).toHaveAccessibleName('Sign in to Supabase')
  await expect(page.getByTestId('native-remove-supabase')).toBeEnabled()
  // 플러그인 · 다른 이름 · 같은 이름의 다른 서버 - 까닭만 말하고 단추가 없다
  await expect(statusOf(page, 'slack')).toHaveText('Added by the slack plugin')
  await expect(statusOf(page, 'filesystem')).toHaveText('Added in Claude Code as files')
  await expect(statusOf(page, 'playwright')).toHaveText('Claude Code has another server named playwright')
  for (const app of ['slack', 'filesystem', 'playwright']) await expect(nativeRow(page, app).locator('[data-row-controls] button')).toHaveCount(0)
  // 자기 설정으로 안 되는 앱은 다리가 맡는다 - 이미 이은 GitHub 은 연결 줄, Google Drive 는 `Connect`
  await expect(connectedRow(page, 'claude', 'github').getByTestId('installed-state')).toHaveText('Connected')
  await expect(page.getByTestId('agent-app-connect-google-drive')).toBeEnabled()
  await expect(pane.locator('[data-testid^="agent-app-connect-"]')).toHaveCount(1)
  // 한 목록의 줄은 고르다 - 다리 줄도 설명은 툴팁이다
  await expect(page.getByTestId('agent-app-open-google-drive')).toHaveAttribute('title', 'Find and read Drive files.')
  await expect(page.getByTestId('agent-app-open-google-drive')).not.toContainText('Find and read Drive files.')
  // 줄은 명령을 그리지 않는다 · ⋯ 메뉴에 연결 확인 · 다리가 닿으니 Custom MCP 도 그대로다
  await expect(pane).not.toContainText('mcp add')
  await expect(pane).not.toContainText('mcp login')
  await page.getByTestId('agent-apps-menu').click()
  await expect(page.getByTestId('agent-apps-check')).toBeEnabled()
  await expect(page.getByTestId('agent-apps-custom')).toBeEnabled()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agent-apps-reason')).toHaveCount(0)
  // 찾기는 자기 설정 줄도 숨긴다
  await page.getByTestId('agent-apps-search').fill('notion')
  await expect(nativeRow(page, 'notion')).toBeVisible()
  await expect(nativeRow(page, 'linear')).toBeHidden()
  expect(nativeWrites(state)).toEqual([])
})

test('Add opens a window with the options, and the command it runs and both docs under Details; Add and sign in then signs in on the row', async ({ page }) => {
  await stubApps(page)
  const state = await stubNative(page, { claude: claudeOptions() })
  const term = await stubTerminal(page)
  await openAgentApps(page, 'claude')

  // Filesystem - 폴더 칸을 채워야 `Add` 가 켜지고, 미리보기의 자리표가 그 값으로 바뀐다. 처음 시작할 때 npm 에서 내려받는다고 말한다
  await page.getByTestId('native-add-filesystem').click()
  const dialog = page.getByTestId('native-add')
  await expect(dialog.getByRole('heading')).toHaveText('Add Filesystem to Claude Code')
  await expect(dialog.getByTestId('native-add-command')).toContainText('Runs')
  await expect(dialog.getByTestId('native-add-preview')).toHaveText('claude mcp add -s user filesystem -- npx -y @modelcontextprotocol/server-filesystem <folder>')
  await expect(dialog.getByTestId('native-add-note')).toHaveText(['Downloads @modelcontextprotocol/server-filesystem from npm the first time Claude Code starts it.'])
  await expect(dialog.getByTestId('native-add-agent-docs')).toHaveAttribute('href', 'https://code.claude.com/docs/en/mcp')
  await expect(dialog.getByTestId('native-add-agent-docs')).toHaveText('Claude Code docs')
  await expect(dialog.getByTestId('native-add-app-docs')).toHaveText('Filesystem docs')
  // Filesystem 의 로고는 MCP 프로젝트의 마크라(2026-11-05 결정) 그 상표 고지가 선다
  await expect(dialog.getByTestId('native-add-trademark')).toHaveText('Model Context Protocol and MCP are trademarks of LF Projects, LLC.')
  const confirm = dialog.getByTestId('native-add-confirm')
  await expect(confirm).toHaveText('Add')
  await expect(confirm).toBeDisabled()
  const folder = dialog.getByLabel('Folder', { exact: true })
  await folder.fill('notes')
  await expect(dialog.getByRole('alert')).toHaveText('Use a full path, like C:\\Projects\\notes')
  await expect(confirm).toBeDisabled()
  await folder.fill('C:\\Work\\notes')
  await expect(dialog.getByTestId('native-add-preview')).toHaveText('claude mcp add -s user filesystem -- npx -y @modelcontextprotocol/server-filesystem C:\\Work\\notes')
  await confirm.click()
  await expect(dialog).toHaveCount(0)
  await expect(statusOf(page, 'filesystem')).toHaveText('Added')
  await expect(page.getByTestId('agent-login-pane')).toHaveCount(0)                    // 로그인이 없는 앱은 로그인을 시작하지 않는다
  await expect(page.getByTestId('native-remove-filesystem')).toBeFocused()             // 초점은 그 줄의 첫 단추로 간다
  expect(state.calls.find((c) => c.method === 'POST').body).toEqual({ options: { folder: 'C:\\Work\\notes' } })

  // Linear - 고르기 칸을 바꾸면 미리보기의 끝점이 바뀐다
  await page.getByTestId('native-add-linear').click()
  await expect(dialog.getByTestId('native-add-preview')).toHaveText('claude mcp add -s user -t http linear https://mcp.linear.app/mcp/readonly')
  await dialog.getByRole('radio', { name: 'Read and write', exact: true }).click()
  await expect(dialog.getByTestId('native-add-preview')).toHaveText('claude mcp add -s user -t http linear https://mcp.linear.app/mcp')
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(dialog).toHaveCount(0)

  // Supabase - 무늬에 맞지 않는 값은 한 줄로 말하고 `Add` 가 꺼진다
  await page.getByTestId('native-add-supabase').click()
  await dialog.getByLabel('Project ref', { exact: true }).fill('abc')
  await expect(dialog.getByRole('alert')).toHaveText('Check the project ref')
  await expect(dialog.getByTestId('native-add-confirm')).toBeDisabled()
  await dialog.getByLabel('Project ref', { exact: true }).fill('abcdefghijklmnopqrst')
  await expect(dialog.getByTestId('native-add-preview')).toContainText('project_ref=abcdefghijklmnopqrst')
  await dialog.getByRole('button', { name: 'Close', exact: true }).click()

  // Vercel - 마크의 귀속 문장이 작은 글로 선다
  await page.getByTestId('native-add-vercel').click()
  await expect(dialog.getByTestId('native-add-trademark')).toHaveText('Vercel, the Vercel design, Next.js and related marks, designs and logos are trademarks or registered trademarks of Vercel, Inc. or its affiliates in the US and other countries.')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)

  // Notion - 넣은 뒤 곧바로 그 줄에서 로그인이 돈다. 그 세션은 로그인 라우트가 연다. 0 으로 끝나면 줄은 `Signed in` 이다
  await page.getByTestId('native-add-notion').click()
  await expect(dialog.getByTestId('native-add-confirm')).toHaveText('Add and sign in')
  await expect(dialog.getByTestId('native-add-app-docs')).toHaveAttribute('href', 'https://developers.notion.com/docs/get-started-with-mcp')
  await dialog.getByTestId('native-add-confirm').click()
  const login = nativeRow(page, 'notion').getByTestId('agent-login-pane')
  await expect(login).toContainText('Signing in to Notion…')
  await expect.poll(() => term.sid).toBe('native-login-notion')
  const reads = viewReads(state, 'claude')
  term.exit(0)
  await expect(login).toHaveCount(0)
  await expect(statusOf(page, 'notion')).toHaveText('Signed in')
  await expect(page.getByTestId('native-sign-in-notion')).toHaveCount(0)
  await expect.poll(() => viewReads(state, 'claude')).toBeGreaterThan(reads)              // 로그인이 끝나면 보기를 다시 읽는다
  await expect.poll(() => term.closed).toContain('native-login-notion')
  expect(nativeWrites(state)).toEqual([
    ['POST', '/api/apps/native/claude/filesystem'], ['POST', '/api/apps/native/claude/notion'], ['POST', '/api/apps/native/claude/notion/sign-in'],
  ])
})

test('a failed add and a failed sign-in each show one short line with Try again, and the command\'s own words stay folded', async ({ page }) => {
  await stubApps(page)
  const state = await stubNative(page, { claude: claudeOptions() })
  const term = await stubTerminal(page)
  await openAgentApps(page, 'claude')
  state.fail('POST', '^/api/apps/native/claude/notion$', 502, 'Server notion already exists in user config')
  await page.getByTestId('native-add-notion').click()
  const dialog = page.getByTestId('native-add')
  await dialog.getByTestId('native-add-confirm').click()
  await expect(dialog.getByTestId('native-add-error')).toContainText("Couldn't add Notion")
  await expect(dialog.getByText('Server notion already exists in user config')).toBeHidden()
  await expect(dialog.getByTestId('native-add-confirm')).toHaveText('Try again')
  await expect(page.getByTestId('agent-login-pane')).toHaveCount(0)

  // 다시 넣으면 된다 - 로그인이 1 로 끝나면 줄이 실패를 말하고, 다시 하면 로그인이 처음부터 돈다
  await dialog.getByTestId('native-add-confirm').click()
  const login = nativeRow(page, 'notion').getByTestId('agent-login-pane')
  await expect(login).toContainText('Signing in to Notion…')
  await expect.poll(() => term.sid).toBe('native-login-notion')
  term.exit(1)
  const failure = nativeRow(page, 'notion').getByTestId('native-error')
  await expect(failure).toContainText("Couldn't sign in to Notion")
  await expect(page.getByText('exited with code')).toBeHidden()
  const retry = nativeRow(page, 'notion').getByTestId('native-error-retry')
  await expect(retry).toBeFocused()
  term.sid = ''
  await retry.click()
  await expect(login).toContainText('Signing in to Notion…')
  await expect(failure).toHaveCount(0)
  await expect.poll(() => term.sid).toBe('native-login-notion')
  term.exit(0)
  await expect(statusOf(page, 'notion')).toHaveText('Signed in')
})

test('an agent that signs in only in its own app says how in a small window, and edits its settings file', async ({ page }) => {
  await stubApps(page, { agents: AGENTS.map((a) => (a.id === 'kimi' ? { ...a, agent_class: 'base' } : a)) })      // 앱이 제 설정에 사는 쪽은 기본 에이전트다
  const state = await stubNative(page, { kimi: kimiView() })
  await openAgentApps(page, 'kimi')
  const pane = page.getByTestId('agent-apps')
  await expect(nativeRow(page, 'notion')).toBeVisible()
  // 다리가 닿지 않아도 이 에이전트는 앱을 쓴다 - 다리의 까닭 줄과 Custom MCP 가 없고, 연결 확인이 없는 에이전트라 그 항목도 없다
  await expect(pane.getByTestId('agent-apps-reason')).toHaveCount(0)
  await pick(page, 'agent-apps-menu', 'agent-apps-about')
  const ask = page.getByTestId('ask-box')
  await expect(ask).toContainText("Isolated runs don't load these apps")
  await ask.getByRole('button', { name: 'OK', exact: true }).click()
  await page.getByTestId('agent-apps-menu').click()
  await expect(page.getByTestId('agent-apps-about')).toBeVisible()
  await expect(page.getByTestId('agent-apps-custom')).toHaveCount(0)
  await expect(page.getByTestId('agent-apps-check')).toHaveCount(0)
  await page.keyboard.press('Escape')
  // 어느 길로도 안 되는 앱은 흐린 한 줄이고 까닭은 툴팁이다
  const github = page.getByTestId('agent-app-unavailable-github')
  await expect(github.getByTitle(PAT_REASON)).toBeVisible()
  await expect(github).toContainText('Not available')
  await expect(github.locator('button')).toHaveCount(0)
  await expect(page.getByTestId('agent-app-unavailable-linear').getByTitle("Not available for this agent's runner")).toBeVisible()
  await expect(pane.locator('[data-testid^="agent-app-connect-"]')).toHaveCount(0)

  await page.getByTestId('native-add-notion').click()
  const dialog = page.getByTestId('native-add')
  await expect(dialog.getByTestId('native-add-command')).toContainText('Edits')
  await expect(dialog.getByTestId('native-add-preview')).toHaveText('~/.kimi-code/mcp.json')
  await expect(dialog.getByTestId('native-add-agent-docs')).toHaveText('Kimi Code docs')
  await expect(dialog.getByTestId('native-add-confirm')).toHaveText('Add')
  await dialog.getByTestId('native-add-confirm').click()
  // 넣은 뒤의 로그인은 터미널이 아니라 할 일을 말하는 작은 상자다
  await expect(ask.getByRole('heading')).toHaveText('Sign in to Notion')
  await expect(ask).toContainText(KIMI_NOTE)
  await expect(page.getByTestId('agent-login-pane')).toHaveCount(0)
  await ask.getByRole('button', { name: 'OK', exact: true }).click()
  await expect(statusOf(page, 'notion')).toHaveText('Added')
  await page.getByTestId('native-sign-in-notion').click()
  await expect(ask).toContainText(KIMI_NOTE)
  await ask.getByRole('button', { name: 'OK', exact: true }).click()
  expect(nativeWrites(state)).toEqual([['POST', '/api/apps/native/kimi/notion']])          // 안내 로그인은 서버를 부르지 않는다

  // 앱 창을 닫은 뒤의 아이콘 줄도 격리 실행이 이 앱을 싣지 않는다고 말한다
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('agent-apps-view')).toHaveCount(0)
  const bar = page.getByTestId('agent-apps-bar')
  await expect(bar.locator('[data-app="notion"]')).toHaveAccessibleName('Notion, not in isolated runs')
  await expect(bar.getByTestId('agent-apps-stripped')).toHaveText('Not in isolated runs')
})

test('Remove asks first, then puts the app back to Add', async ({ page }) => {
  await stubApps(page, { agents: withGithub() })
  const state = await stubNative(page, { claude: claudeStates() })
  await openAgentApps(page, 'claude')
  await page.getByTestId('native-remove-linear').click()
  const ask = page.getByTestId('ask-box')
  await expect(ask.getByRole('heading')).toHaveText('Remove Linear?')
  await expect(ask).not.toContainText('claude mcp')
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(nativeWrites(state)).toEqual([])
  await page.getByTestId('native-remove-linear').click()
  await ask.getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(nativeRow(page, 'linear')).toHaveAttribute('data-state', 'available')
  await expect(page.getByTestId('native-add-linear')).toBeFocused()
  expect(nativeWrites(state)).toEqual([['DELETE', '/api/apps/native/claude/linear']])
})

test('removing a bridge connection of an app the agent can add itself leaves Add on that row with the focus', async ({ page }) => {
  const claude = { ...AGENTS[0], connections: [conn('notion', { credential: 'oauth_dcr' })] }
  const apps = await stubApps(page, { agents: [claude, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a)) })
  await stubNative(page, { claude: claudeStates() })
  await openAgentApps(page, 'claude')
  await expect(connectedRow(page, 'claude', 'notion')).toBeVisible()
  await expect(nativeRow(page, 'notion')).toHaveCount(0)                                  // 다리로 이은 앱은 연결 줄 그대로다
  await page.getByTestId('installed-remove-claude-notion').click()
  await page.getByTestId('ask-box').getByRole('button', { name: 'Remove', exact: true }).click()
  await expect(nativeRow(page, 'notion')).toHaveAttribute('data-state', 'available')
  await expect(page.getByTestId('native-add-notion')).toBeFocused()
  expect(writes(apps).map((c) => [c.method, c.path])).toEqual([['DELETE', '/api/apps/agents/claude/connections/notion']])
})

// D661 - Chat 이 돌리는 특화 에이전트(`chat_delivery` 가 선다)의 Apps 는 다리 연결(`Connect`)을 낸다. Chat 의 중계가 싣는 것이 그것이다. 자기 설정의 `Add` 는
// 그 에이전트 CLI 의 설정 파일(상속 하네스면 주인의 실제 설정)에 적고 Chat 에는 닿지 않는다. 이미 자기 설정에 든 앱은 그 줄 그대로 남는다
test('a specialized agent that Chat runs offers Connect through the bridge, not the Add that writes its own settings', async ({ page }) => {
  const special = { ...structuredClone(AGENTS[0]), chat_delivery: { id: 'chat:claudeAgent', name: 'Chat (Claude Code)', measured: false, checked: null, cli: null, result: null },
    surfaces: { runs: { reachable: true, reason: null }, chat: { reachable: true, reason: null, measured: false } } }
  const apps = await stubApps(page, { agents: [special, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a)) })
  const own = claudeOptions()
  Object.assign(own.apps.find((a) => a.app === 'notion'), { state: 'added', status: 'configured' })
  const state = await stubNative(page, { claude: own })
  await openAgentApps(page, 'claude')
  const pane = page.getByTestId('agent-apps')
  const fs = pane.locator('[data-app-row="filesystem"]')
  await expect(fs).toHaveAttribute('data-kind', 'available')
  await expect(page.getByTestId('agent-app-connect-filesystem')).toHaveAccessibleName('Connect Filesystem')
  await expect(page.getByTestId('native-add-filesystem')).toHaveCount(0)
  // Supabase 는 다리에 붙을 수 없다 - 그 까닭 한 줄이고 Connect 도 자기 설정의 Add 도 없다
  await expect(page.getByTestId('agent-app-needs-setting-supabase')).toHaveText(NEEDS_SETTING_LINE)
  await expect(pane.locator('[data-app-row="supabase"] [data-row-controls] button')).toHaveCount(0)
  // 이미 자기 설정에 든 앱은 그 줄(상태 · Remove)이다
  await expect(nativeRow(page, 'notion')).toHaveAttribute('data-state', 'added')
  await expect(page.getByTestId('native-remove-notion')).toBeEnabled()
  // Connect 는 다리의 연결을 더한다 - 자기 설정에는 쓰지 않는다
  await page.getByTestId('agent-app-connect-filesystem').click()
  await page.getByRole('dialog').getByTestId('connect-app-confirm').click()
  await expect(connectedRow(page, 'claude', 'filesystem')).toBeVisible()
  expect(writes(apps).map((c) => [c.method, c.path, c.body?.app])).toEqual([['POST', '/api/apps/connections', 'filesystem']])
  expect(nativeWrites(state)).toEqual([])
})

// Chat 이 거절한 특화 에이전트(`Use in chat` 꺼짐 등)는 서버가 `chat_delivery` 를 실어도 Chat 이 돌리지 않는다 - 그 Apps 는 D583 그대로 자기 설정의 `Add` 다
test('a specialized agent that Chat refuses keeps the Add of its own settings', async ({ page }) => {
  const refused = { ...structuredClone(AGENTS[0]), chat_delivery: { id: 'chat:claudeAgent', name: 'Chat (Claude Code)', measured: false, checked: null, cli: null, result: null },
    surfaces: { runs: { reachable: true, reason: null }, chat: { reachable: false, reason: 'Use in chat is off for this agent', measured: false } } }
  await stubApps(page, { agents: [refused, AGENTS[1], AGENTS[2], AGENTS[3]].map((a) => structuredClone(a)) })
  await stubNative(page, { claude: claudeOptions() })
  await openAgentApps(page, 'claude')
  await expect(nativeRow(page, 'filesystem')).toHaveAttribute('data-state', 'available')
  await expect(page.getByTestId('native-add-filesystem')).toBeEnabled()
  await expect(page.getByTestId('agent-app-connect-filesystem')).toHaveCount(0)
})

test('an interactive add runs in the terminal the route opened, and Cancel ends that session', async ({ page }) => {
  await stubApps(page)
  const codex = view('codex', { harness_name: 'Codex', route: { ...CLAUDE_ROUTE, name: 'Codex', docs: ['https://learn.chatgpt.com/docs/extend/mcp?surface=cli'] }, apps: [
    row('notion', { sign_in: { kind: 'terminal', preview: 'codex mcp login notion', note: null }, add: { kind: 'terminal', preview: 'codex mcp add notion --url https://mcp.notion.com/mcp' },
      remove: run('codex mcp remove notion') }),
  ] })
  const state = await stubNative(page, { codex }, { interactive: ['codex'] })
  const term = await stubTerminal(page)
  await openAgentApps(page, 'codex')
  await page.getByTestId('native-add-notion').click()
  await page.getByTestId('native-add').getByTestId('native-add-confirm').click()
  const login = page.getByTestId('agent-login-pane')
  await expect(login).toContainText('Adding Notion…')
  await expect.poll(() => term.sid).toBe('native-add-notion')
  await login.getByTestId('sign-in-cancel').click()
  await expect(login).toHaveCount(0)
  await expect(page.getByTestId('native-add-notion')).toBeFocused()
  await expect.poll(() => term.closed).toContain('native-add-notion')
  expect(nativeWrites(state)).toEqual([['POST', '/api/apps/native/codex/notion']])           // 로그인 라우트는 따로 부르지 않는다
})

// #380 의 붙여넣기 키는 모든 터미널에 붙는다 - 대화형 넣기가 묻는 값(토큰 · 확인)을 사람이 붙여 넣는 자리가 이 터미널이다
test('Ctrl+V in the terminal of an interactive add pastes into the session the route opened', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-write'])
  await stubApps(page)
  const codex = view('codex', { harness_name: 'Codex', route: { ...CLAUDE_ROUTE, name: 'Codex', docs: ['https://learn.chatgpt.com/docs/extend/mcp?surface=cli'] }, apps: [
    row('notion', { sign_in: { kind: 'terminal', preview: 'codex mcp login notion', note: null }, add: { kind: 'terminal', preview: 'codex mcp add notion --url https://mcp.notion.com/mcp' },
      remove: run('codex mcp remove notion') }),
  ] })
  await stubNative(page, { codex }, { interactive: ['codex'] })
  const term = await stubTerminal(page)
  await openAgentApps(page, 'codex')
  await page.getByTestId('native-add-notion').click()
  await page.getByTestId('native-add').getByTestId('native-add-confirm').click()
  const login = page.getByTestId('agent-login-pane')
  await expect.poll(() => term.sid).toBe('native-add-notion')
  await login.getByTestId('sign-in-details').click()
  await login.locator('.xterm').click()
  await page.evaluate(() => navigator.clipboard.writeText('pasted into the add'))
  await page.keyboard.press('Control+V')
  await expect.poll(() => term.frames.filter((f) => f.event === 'data').map((f) => f.data)).toEqual(['pasted into the add'])
})

test('Check connections replaces a sign-in mark with what the check found', async ({ page }) => {
  await stubApps(page, { agents: withGithub() })
  const state = await stubNative(page, { claude: claudeStates() }, { checked: { supabase: 'needs_auth', linear: 'failed' } })
  const term = await stubTerminal(page)
  await openAgentApps(page, 'claude')
  await page.getByTestId('native-sign-in-supabase').click()
  await expect.poll(() => term.sid).toBe('native-login-supabase')
  term.exit(0)
  await expect(page.getByTestId('agent-login-pane')).toHaveCount(0)
  await expect(statusOf(page, 'supabase')).toHaveText('Signed in')
  await expect(page.getByTestId('native-sign-in-supabase')).toHaveCount(0)

  await pick(page, 'agent-apps-menu', 'agent-apps-check')
  await expect(statusOf(page, 'supabase')).toHaveText('Sign-in needed')
  await expect(page.getByTestId('native-sign-in-supabase')).toBeVisible()
  await expect(nativeRow(page, 'linear').getByTestId('native-error')).toContainText("Couldn't connect Linear")
  expect(nativeWrites(state)).toEqual([['POST', '/api/apps/native/claude/supabase/sign-in'], ['POST', '/api/apps/native/claude/check']])

  state.fail('POST', '/check$', 502, 'claude mcp list timed out')
  await pick(page, 'agent-apps-menu', 'agent-apps-check')
  await expect(page.getByTestId('installed-group-error')).toContainText("Couldn't check the connections")
  await expect(page.getByText('claude mcp list timed out')).toBeHidden()
})

test('an app signed in through Connect Apps does not ask to sign in again', async ({ page }) => {
  await stubApps(page, { agents: [{ id: 'claude', name: 'Claude Code', agent_class: 'base' }] })
  await stubNative(page, { claude: claudeStates() })
  const term = await stubTerminal(page)
  await openAgentApps(page, 'claude', { all: false })
  await connectApp(page, 'claude', 'notion')
  await expect.poll(() => term.sid).toBe('native-login-notion')
  term.exit(0)
  await expect(page.getByTestId('native-remove-notion')).toBeVisible()
  await expect(page.getByTestId('native-sign-in-notion')).toHaveCount(0)
})

test('an app removed in Connect Apps says so when it fails to connect again', async ({ page }) => {
  await stubApps(page, { agents: [{ id: 'claude', name: 'Claude Code', agent_class: 'base' }] })
  await stubNative(page, { claude: claudeStates() })
  const term = await stubTerminal(page)
  const signIn = async (code) => {
    await connectApp(page, 'claude', 'notion')
    await expect.poll(() => term.sid).toBe('native-login-notion')
    term.exit(code)
    term.sid = ''
  }
  await openAgentApps(page, 'claude', { all: false })
  await signIn(0)
  await expect(page.getByTestId('native-remove-notion')).toBeVisible()
  await page.evaluate(async () => {
    const { appConnections } = await import('/src/features/connect-apps/appConnections.js')
    const { connectAppsWindow } = await import('/src/lib/openConnectApps.js')
    appConnections.openMarketplace({ agentId: 'claude' })
    await appConnections.detach([{ appId: 'notion', agentId: 'claude' }])
    connectAppsWindow.close()
  })
  await expect(nativeRow(page, 'notion')).toBeHidden()
  await signIn(1)
  await expect(nativeRow(page, 'notion').getByTestId('native-error')).toContainText("Couldn't connect Notion")
})

test('an app that signs in inside its agent keeps Sign in after Connect Apps', async ({ page }) => {
  await stubApps(page, { agents: [{ id: 'kimi', name: 'Kimi', agent_class: 'base' }] })
  await stubNative(page, { kimi: kimiView() })
  await openAgentApps(page, 'kimi', { all: false })
  await connectApp(page, 'kimi', 'notion')
  await page.getByRole('button', { name: 'OK', exact: true }).click()
  await expect(page.getByTestId('native-sign-in-notion')).toBeVisible()
})

test('a failed first read of the own-settings apps says so with Try again, even for an agent the Apps list does not know', async ({ page }) => {
  await stubApps(page, { agents: AGENTS.filter((a) => a.id !== 'claude').map((a) => structuredClone(a)) })
  await stubNative(page, { claude: claudeStates() })
  // Try again 전까지 오는 읽기는 모두 실패한다 - 개발 모드는 첫 읽기를 두 번 보낼 수 있어 "다음 하나" 만 실패시키면 순서에 따라 갈린다
  let failing = true
  await page.route('**/api/apps/native/claude', (route) => (failing && route.request().method() === 'GET'
    ? route.fulfill({ status: 500, json: { detail: 'boom' } }) : route.fallback()))
  await openAgentApps(page, 'claude', { all: false })
  const pane = page.getByTestId('agent-apps')
  // 다리 목록이 모르는 에이전트 - 그 답은 자기 설정의 읽기뿐이라 실패는 "닿지 않는다" 가 아니라 실패와 Try again 이다
  await expect(pane.getByTestId('agent-apps-native-error')).toContainText("Couldn't load this agent's apps")
  await expect(pane.getByTestId('agent-apps-unknown')).toHaveCount(0)
  failing = false
  await pane.getByTestId('agent-apps-native-error-retry').click()
  await expect(pane.getByTestId('agent-apps-native-error')).toHaveCount(0)
  await expect(nativeRow(page, 'linear')).toBeVisible()
})

test('an agent with no own-settings route, no bridge and no bridge apps has no Apps block and no Not supported line', async ({ page }) => {
  await stubApps(page)
  await stubNative(page, { hermes: hermesView() })
  await openAgentApps(page, 'hermes', { shown: false })
  // 하네스가 가진 것만 선다 - 닿지 않는 Apps 줄은 `Not supported` 한 줄 대신 줄째 없다
  await expect(page.getByText('Not supported', { exact: true })).toBeHidden()
})

test('Not supported does not hide apps the bridge already connected', async ({ page }) => {
  const hermes = { ...AGENTS[2], connections: [conn('notion', { credential: 'oauth_dcr', enabled: false })] }
  await stubApps(page, { agents: [AGENTS[0], AGENTS[1], hermes, AGENTS[3]].map((a) => structuredClone(a)) })
  await stubNative(page, { hermes: hermesView() })
  await openAgentApps(page, 'hermes')
  await expect(connectedRow(page, 'hermes', 'notion')).toBeVisible()
  await expect(page.getByTestId('agent-apps-reason')).toHaveText('Not available for agents running in WSL yet')
  // 그 밖의 앱은 흐린 줄이고 까닭은 이 에이전트의 것이다
  await expect(page.getByTestId('agent-app-unavailable-github').getByTitle('Not available for agents running in WSL yet')).toBeVisible()
})

test('without the native routes (404) the Apps view is the bridge list it was', async ({ page }) => {
  await stubApps(page)
  const state = await stubNative(page, { claude: claudeStates() })
  await openAgentApps(page, 'codex')
  const pane = page.getByTestId('agent-apps')
  await expect(page.getByTestId('agent-app-connect-github')).toBeEnabled()
  await expect.poll(() => viewReads(state, 'codex')).toBeGreaterThan(0)
  await expect(pane.locator('[data-app-row]')).toHaveCount(9)
  await expect(pane.locator('[data-testid^="agent-app-connect-"]')).toHaveCount(8)                 // Supabase 는 Connect 대신 그 설정의 까닭이다(D661 5)
  await expect(page.getByTestId('agent-app-connect-vercel')).toBeDisabled()
  await expect(page.getByTestId('agent-app-open-github')).toHaveAttribute('title', 'Explore repositories, issues and pull requests.')
  await expect(pane.locator('[data-kind="native"], [data-kind="none"]')).toHaveCount(0)
  await expect(pane.getByTestId('agent-apps-native-error')).toHaveCount(0)
  await page.getByTestId('agent-apps-menu').click()
  await expect(page.getByTestId('agent-apps-custom')).toBeEnabled()
  await expect(page.getByTestId('agent-apps-check')).toHaveCount(0)
})

test('a failed read of the native view keeps the bridge list and offers Try again', async ({ page }) => {
  await stubApps(page)
  await stubNative(page, { claude: claudeStates() })
  // 개발 서버의 StrictMode 는 마운트 효과를 두 번 돌려 보기를 두 번 읽는다 - 다음 읽기 하나가 아니라 표지가 켜진 동안의 읽기를 모두 실패시킨다
  let failing = true
  await page.route('**/api/apps/native/claude', (route) => (failing && route.request().method() === 'GET'
    ? route.fulfill({ status: 500, json: { detail: 'boom' } }) : route.fallback()))
  await openAgentApps(page, 'claude')
  const retry = page.getByTestId('agent-apps-native-error')
  await expect(retry).toContainText("Couldn't refresh this agent's apps")
  await expect(page.getByTestId('agent-app-connect-notion')).toBeEnabled()
  failing = false
  await page.getByTestId('agent-apps-native-error-retry').click()
  await expect(nativeRow(page, 'notion')).toBeVisible()
  await expect(retry).toHaveCount(0)
})

// ── 그림(켤 때만) ─────────────────────────────────────────────────────────────

const SHOTS = process.env.NABLA_NATIVE_SHOTS
test('the view reads what isolated runs do, the connection check error and a route note', () => {
  expect(nv.nativeView({ supported: true, isolation: 'keeps' }).isolation).toBe('keeps')
  expect(nv.nativeView({ supported: true, isolated: true }).isolation).toBe('strips')     // 옛 서버는 `isolated` 만 준다
  expect(nv.nativeView({ supported: true, isolation: 'odd' }).isolation).toBeNull()
  expect(nv.nativeView({ live: { available: true, error: 'claude mcp list timed out after 90 s' } }).live.error).toBe('claude mcp list timed out after 90 s')
  expect(nv.nativeApp({ app: 'notion', add: { kind: 'edit', preview: 'Edits ~/.cursor/mcp.json', note: 'Cursor Agent asks you to approve Notion before it first uses it.' } }).add.note)
    .toBe('Cursor Agent asks you to approve Notion before it first uses it.')
  expect(nv.TRADEMARK_NOTICES).toContain(nv.TRADEMARKS.vercel)
})

test('settings that could not be read show why and offer no Add, and a failed connection check says so', async ({ page }) => {
  await stubApps(page)
  const unread = view('claude', { error: '~/.claude.json is not valid JSON', apps: [
    unavailable('notion', "Nabla couldn't read Claude Code's settings"), unavailable('github', PAT_REASON)] })
  const state = await stubNative(page, { claude: unread })
  await openAgentApps(page, 'claude')
  await expect(page.getByTestId('agent-apps-native-unread')).toContainText("Couldn't read Claude Code's own settings")
  await expect(page.getByText('~/.claude.json is not valid JSON')).toBeHidden()
  // 자기 설정의 줄을 빈 설정으로 그리지 않는다 - Add 가 없고, 다리가 닿는 Claude Code 에서는 그 앱이 다리 줄로 남는다
  await expect(page.locator('[data-app-row][data-kind="native"]')).toHaveCount(0)
  await expect(page.getByTestId('native-add-notion')).toHaveCount(0)
  // 연결 확인이 시간 초과로 끝났다 - 서버는 200 과 `live.error` 를 준다
  state.views.claude = view('claude', { live: { available: true, checked_at: null, error: '`claude mcp list` timed out after 90 s' },
    apps: [claudeHttp('notion', 'https://mcp.notion.com/mcp', { state: 'added', status: 'configured' })] })
  await page.getByTestId('agent-apps-native-unread-retry').click()
  await expect(nativeRow(page, 'notion')).toBeVisible()
  await expect(page.getByTestId('installed-group-error')).toContainText("Couldn't check the connections")
  await expect(page.getByText('timed out after 90 s')).toBeHidden()
})

test('an agent whose isolated runs keep these apps says so, and the Add window shows the route note', async ({ page }) => {
  await stubApps(page)
  const cursor = view('claude', { isolation: 'keeps', apps: [row('notion', { sign_in: login('notion'),
    add: { kind: 'edit', preview: 'Edits ~/.cursor/mcp.json', downloads: null, note: 'Cursor Agent asks you to approve Notion before it first uses it.' },
    remove: { kind: 'edit', preview: 'Edits ~/.cursor/mcp.json' } })] })
  await stubNative(page, { claude: cursor })
  await openAgentApps(page, 'claude')
  await pick(page, 'agent-apps-menu', 'agent-apps-about')
  const about = page.getByTestId('ask-box')
  await expect(about).toContainText('Isolated runs also load these apps')
  // 다리의 경고(헤드리스 실행에만 실린다 · 셸이 키링 토큰을 읽는다)는 다리로 이은 앱이 없으면 말하지 않는다
  await expect(about).not.toContainText(SHELL_WARNING)
  await about.getByRole('button', { name: 'OK', exact: true }).click()
  await nativeRow(page, 'notion').getByTestId('native-add-notion').click()
  await expect(page.getByTestId('native-add').getByTestId('native-add-note').first()).toHaveText('Cursor Agent asks you to approve Notion before it first uses it.')
})

test('Trademark notices in the menu open the full attribution text', async ({ page }) => {
  await stubApps(page)
  await stubNative(page, { claude: claudeStates() })
  await openAgentApps(page, 'claude')
  await pick(page, 'agent-apps-menu', 'agent-apps-trademarks')
  const box = page.getByTestId('ask-box')
  await expect(box).toContainText('Trademark notices')
  await expect(box).toContainText('Vercel, the Vercel design, Next.js and related marks, designs and logos are trademarks or registered trademarks of Vercel, Inc.')
  await expect(box).toContainText('Google Drive is a trademark of Google Inc.')
  await expect(box).toContainText('Slack is a trademark and service mark of Slack Technologies, Inc.')
  await expect(box).toContainText('Notion and the Notion logo are trademarks of Notion Labs, Inc.')
  await expect(box).toContainText('Model Context Protocol and MCP are trademarks of LF Projects, LLC.')
  await expect(box).toContainText('The Playwright logo is © Microsoft Corporation.')
  await box.getByRole('button', { name: 'OK', exact: true }).click()
  await expect(box).toHaveCount(0)
})

for (const theme of ['light', 'dark']) {
  test(`capture the native Apps view, the Add window and Not supported (${theme})`, async ({ page }) => {
    test.skip(!SHOTS, 'Opt-in screenshots - set NABLA_NATIVE_SHOTS to an output folder')
    mkdirSync(SHOTS, { recursive: true })
    await page.setViewportSize({ width: 1280, height: 900 })
    await page.addInitScript((t) => { try { localStorage.setItem('nabla.theme', t) } catch { /* 막힌 저장소 */ } }, theme)
    await page.route('**/api/settings', async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      const response = await route.fetch()
      let json = {}
      try { json = await response.json() } catch { json = {} }
      return route.fulfill({ response, json: { ...json, theme } })
    })
    const shot = async (name) => {
      await page.evaluate(() => document.fonts.ready)
      // 로고 그림(<img> - 공식 키트의 PNG · SVG)이 다 읽힌 뒤에 찍는다 - 화면을 연 직후면 Google Drive 의 PNG 칸이 빈 채로 찍혔다
      await expect.poll(() => page.evaluate(() => [...document.images].every((i) => i.complete && i.naturalWidth > 0))).toBe(true)
      await page.mouse.move(1279, 899)
      await page.screenshot({ path: join(SHOTS, `${name}-${theme}.png`), animations: 'disabled' })
    }
    await stubApps(page, { agents: withGithub() })
    const state = await stubNative(page, { claude: claudeStates(), hermes: hermesView() })
    await openAgentApps(page, 'claude')
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
    await expect(nativeRow(page, 'notion')).toBeVisible()
    await shot('native-list')

    // Add 창은 칸이 있는 Filesystem 으로 찍는다 - 그 줄을 넣을 수 있는 앱으로 바꾸고 화면을 다시 연다(다시 읽는다)
    state.views.claude.apps = state.views.claude.apps.map((a) => (a.app === 'filesystem' ? structuredClone(FILESYSTEM) : a))
    await openAgentApps(page, 'claude')
    await page.getByTestId('native-add-filesystem').click()
    await page.getByTestId('native-add').getByLabel('Folder', { exact: true }).fill('C:\\Work\\notes')
    await shot('native-add-dialog')
    await page.keyboard.press('Escape')
    await page.getByTestId('native-add-vercel').click()
    await expect(page.getByTestId('native-add-trademark')).toBeVisible()
    await shot('native-add-vercel')
    await page.keyboard.press('Escape')

    await openAgentApps(page, 'hermes', { shown: false })
    await shot('native-not-supported')
  })
}
