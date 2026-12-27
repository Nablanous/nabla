// Apps 화면(에이전트 상세 › Apps)의 순수 모델(features/marketplace/catalogView.js) - 화면 없이 node 에서 잰다. 서버 문서를 어떻게 읽는가(빠진 칸은 안전한 쪽으로) ·
// 분류와 찾기 · 에이전트 한 명의 목록 · 닿는가에 따른 고르기 줄 · 상태 · 범위 · Custom MCP 의 점검과 본문. 브라우저는 열지 않는다(`page` 를 쓰지 않는다).
import { test, expect } from '@playwright/test'
import * as v from '../src/features/marketplace/catalogView.js'

const app = (o = {}) => v.appRow({ id: 'x', name: 'X', ...o })
const agent = (o = {}) => v.agentRow({ agent_id: 'a', name: 'A', reachable: true, connections: [], ...o })

test('server documents are read safely: missing fields lean to the careful side', () => {
  expect(v.appRow({})).toBeNull()
  expect(v.appRow({ id: 'x' })).toMatchObject({ id: 'x', name: 'x', needsSignIn: false, available: true, local: false, scopes: [], notes: [], installCommand: '', docsUrl: '' })
  // 모르는 자격 종류는 로그인이 필요한 쪽이다
  expect(v.appRow({ id: 'x', credential: 'something-new' }).needsSignIn).toBe(true)
  expect(v.appRow({ id: 'x', credential: 'none' }).needsSignIn).toBe(false)
  expect(v.appRow({ id: 'x', available: false, unavailable_reason: 'no' })).toMatchObject({ available: false, unavailableReason: 'no' })
  expect(v.appRow({ id: 'x', transport: 'stdio' }).local).toBe(true)
  // 주소가 아닌 링크는 버린다
  expect(v.appRow({ id: 'x', docs_url: 'javascript:alert(1)' }).docsUrl).toBe('')
  expect(v.appRow({ id: 'x', docs_url: 'https://example.test/docs' }).docsUrl).toBe('https://example.test/docs')

  // 에이전트는 닿는다고 말하지 않으면 닿지 않는다
  expect(v.agentRow({ agent_id: 'a' })).toMatchObject({ id: 'a', reachable: false, revision: 0, connections: [], warnings: [], canRestore: false })
  expect(v.agentRow({})).toBeNull()
  expect(v.agentRow({ agent_id: 'a', reachable: 'yes' }).reachable).toBe(false)
  expect(v.agentRow({ agent_id: 'a', connections: [{ app: 'g' }, { name: 'no app' }, 7] }).connections).toEqual([
    { app: 'g', source: 'catalog', name: '', enabled: false, scopes: [], state: 'unknown', credential: 'none', surfaces: null },
  ])
  // 닿는 자리(D661 1)와 전달 줄(D513)은 서버의 것을 그대로 든다 - 없는 옛 서버면 null, 닿는다고 말하지 않으면 닿지 않고 쟀다고 말하지 않으면 재지 않았다
  expect(v.agentRow({ agent_id: 'a' })).toMatchObject({ delivery: null, chatDelivery: null, surfaces: null })
  expect(v.agentRow({ agent_id: 'a', surfaces: { runs: { reachable: true }, chat: { reachable: 'yes', reason: 'no chat', measured: true } } }).surfaces)
    .toEqual({ runs: { reachable: true, reason: '' }, chat: { reachable: false, reason: 'no chat', measured: false } })
  expect(v.agentRow({ agent_id: 'a', delivery: { name: 'Claude Code', status: 'verified' } }).delivery).toEqual({ name: 'Claude Code', status: 'verified' })
  expect(v.appRow({ id: 'x' }).needsSetting).toBe('')
  expect(v.appRow({ id: 'x', needs_setting: 'Needs a project setting' }).needsSetting).toBe('Needs a project setting')
  // 목록은 배열이거나 { apps } · { agents } 이고, 그 밖은 비어 있다
  expect(v.appRows({ apps: [{ id: 'a' }, { id: '' }] })).toHaveLength(1)
  expect(v.appRows([{ id: 'a' }])).toHaveLength(1)
  expect(v.appRows(null)).toEqual([])
  expect(v.agentRows({ agents: [{ agent_id: 'a' }] })).toHaveLength(1)
  expect(v.agentRows('nope')).toEqual([])
})

test('categories and search', () => {
  expect(v.categoryId('Browser & files')).toBe('browser-files')
  expect(v.categoryId('Developer')).toBe('developer')
  expect(v.categoryId('')).toBe('other')
  expect(v.CATEGORY_TABS.map((t) => t.label)).toEqual(['All', 'Productivity', 'Developer', 'Design', 'Media', 'Business', 'Data', 'Browser & files'])
  const rows = [
    app({ id: 'github', name: 'GitHub', description: 'Pull requests', category: 'Developer' }),
    app({ id: 'notion', name: 'Notion', description: 'Pages', category: 'Productivity' }),
    app({ id: 'weird', name: 'Weird', category: 'Something else' }),
  ]
  expect(v.filterApps(rows).map((a) => a.id)).toEqual(['github', 'notion', 'weird'])
  expect(v.filterApps(rows, { category: 'developer' }).map((a) => a.id)).toEqual(['github'])
  expect(v.filterApps(rows, { query: '  PULL ' }).map((a) => a.id)).toEqual(['github'])
  expect(v.filterApps(rows, { query: 'productivity' }).map((a) => a.id)).toEqual(['notion'])
  expect(v.filterApps(rows, { category: 'productivity', query: 'git' })).toEqual([])
  // 탭에 없는 분류도 All 에서는 보인다
  expect(v.filterApps(rows, { category: 'all', query: 'weird' })).toHaveLength(1)
})

test('search puts the app of that name first, and reads Korean while it is being typed', () => {
  const rows = v.appRows([
    { id: 'runway', name: 'Runway', description: 'Make and edit videos', said: '런웨이 영상' },
    { id: 'buildkite', name: 'Buildkite', description: 'See your builds' },
    { id: 'google-drive', name: 'Google Drive', description: 'Find and read your files', said: '구글 드라이브 문서 파일' },
    { id: 'notion', name: 'Notion', description: 'Find and edit your pages', capabilities: ['docs'], said: '노션 문서' },
    { id: 'kit', name: 'Kit', description: 'Make newsletters', said: '뉴스레터' },
    { id: 'make', name: 'Make', description: 'Run your scenarios', said: '자동화' },
    { id: 'circleci', name: 'CircleCI', description: 'Check your builds', said: '서클 CI 빌드' },
  ])
  const found = (query) => v.searchApps(rows, query).map((a) => a.id)
  expect(found('make')).toEqual(['make', 'runway', 'kit'])
  expect(found('Kit')).toEqual(['kit', 'buildkite'])
  expect(found('find pages')).toEqual(['notion'])
  expect(found('문서')).toEqual(['google-drive', 'notion'])
  for (const typed of ['drive', 'google  drive', 'googledrive', '구글 드라이브', '구글드라이브']) expect(found(typed), typed).toEqual(['google-drive'])
  for (const typed of ['서클 ci', '서클CI']) expect(found(typed), typed).toEqual(['circleci'])
  // 글자가 지어지는 사이에도 찾던 앱이 사라지지 않는다
  for (const typed of ['ㄴ', '노', '놋', '노셔', '노션']) expect(found(typed), typed).toContain('notion')
  expect(found('없는 앱')).toEqual([])
  expect(found('  ')).toHaveLength(rows.length)
})

test('the Custom MCP target is the one agent it was opened from: ready, already added with that state, or blocked with the reason', () => {
  const claude = agent({ agent_id: 'claude', name: 'Claude', connections: [{ app: 'custom-wiki', source: 'custom', name: 'Wiki', enabled: true, state: 'connected' }] })
  expect(v.customTarget('custom-notes', claude)).toEqual({ status: 'ready', reason: '', state: null })
  // 같은 id 의 앱이 이미 있으면 더하지 않고 그 연결의 상태를 말한다
  expect(v.customTarget('custom-wiki', claude)).toMatchObject({ status: 'added', reason: '', state: { label: 'Connected' } })
  // 앱 id 가 비어 있으면(이름을 아직 안 쳤다) 이미 더해진 것이 아니다
  expect(v.customTarget('', claude).status).toBe('ready')
  const hermes = agent({ agent_id: 'hermes', name: 'Hermes', reachable: false, reason: 'Not available for agents running in WSL yet' })
  expect(v.customTarget('custom-notes', hermes)).toEqual({ status: 'blocked', reason: 'Not available for agents running in WSL yet', state: null })
  // 이유를 안 준 서버라도 이유 한 줄은 있다
  expect(v.customTarget('custom-notes', agent({ agent_id: 'plain', reachable: false })).reason).toBe(v.NOT_REACHABLE)
  // 여러 에이전트를 고르는 도우미는 없다(D517 결정 7)
  expect(v.pickerRows).toBeUndefined()
  expect(v.pickedWarnings).toBeUndefined()
})

test('connection state, and which buttons a connection offers', () => {
  const c = (o) => v.connectionRow({ app: 'g', enabled: true, state: 'connected', credential: 'bearer', ...o })
  expect(v.stateView(c({}))).toEqual({ label: 'Connected', tone: 'ok' })
  expect(v.stateView(c({ state: 'sign_in_needed' }))).toEqual({ label: 'Sign-in needed', tone: 'warn' })
  expect(v.stateView(c({ state: 'sign_in_failed' }))).toEqual({ label: 'Sign-in failed', tone: 'err' })
  expect(v.stateView(c({ state: 'not_installed' }))).toEqual({ label: 'Not installed', tone: 'warn' })
  expect(v.stateView(c({ state: 'brand_new_state' }))).toEqual({ label: 'Brand new state', tone: 'unknown' })
  expect(v.stateView(c({ enabled: false }))).toEqual({ label: 'Off', tone: 'unknown' })

  expect(v.needsSignIn(c({ state: 'sign_in_needed' }))).toBe(true)
  expect(v.needsSignIn(c({ state: 'sign_in_needed', credential: 'none' }))).toBe(false)
  expect(v.needsSignIn(c({}))).toBe(false)
  expect(v.canDisconnect(c({}))).toBe(true)
  expect(v.canDisconnect(c({ credential: 'none' }))).toBe(false)
  expect(v.canDisconnect(c({ state: 'sign_in_needed' }))).toBe(false)
  expect(v.canTest(c({}))).toBe(true)
  expect(v.canTest(c({ enabled: false }))).toBe(false)
  expect(v.canTest(c({ state: 'sign_in_needed' }))).toBe(false)

  expect(v.testLine({ ok: true, tool_count: 1 })).toBe('Works · 1 tool')
  expect(v.testLine({ ok: true, tool_count: 12 })).toBe('Works · 12 tools')

  const byId = v.indexById([app({ id: 'github', name: 'GitHub' })])
  expect(v.connectionTitle(c({ app: 'github' }), byId)).toBe('GitHub')
  expect(v.connectionTitle(c({ app: 'custom-wiki', source: 'custom', name: 'Wiki' }), byId)).toBe('Wiki')
  expect(v.connectionTitle(c({ app: 'unknown-app' }), byId)).toBe('unknown-app')
})

test("an agent's list: each catalog app once by category, the agent's own connection on its app, apps outside the catalog at the end", () => {
  const catalog = [
    app({ id: 'github', name: 'GitHub', description: 'Pull requests', category: 'Developer' }),
    app({ id: 'notion', name: 'Notion', description: 'Pages', category: 'Productivity' }),
    app({ id: 'linear', name: 'Linear', description: 'Issues', category: 'Developer' }),
    app({ id: 'weird', name: 'Weird', category: 'Something else' }),
  ]
  const claude = agent({ connections: [
    { app: 'linear', enabled: true, state: 'connected' },
    { app: 'custom-wiki', source: 'custom', name: 'Wiki' },
    { app: 'retired-app', name: 'Retired' },                  // 카탈로그에서 빠진 앱 - 끄고 지울 수 있게 남는다
  ] })
  const shape = (sections) => sections.map((s) => [s.id, s.label, s.rows.map((r) => [r.id, r.app ? 'app' : '-', r.connection ? r.connection.app : null])])
  expect(shape(v.agentAppSections(catalog, claude))).toEqual([
    ['productivity', 'Productivity', [['notion', 'app', null]]],
    ['developer', 'Developer', [['github', 'app', null], ['linear', 'app', 'linear']]],      // 서버 순서를 지키고, 더해진 앱은 자기 자리에서 연결을 든다
    ['other', 'Other', [['weird', 'app', null]]],
    ['custom', 'Other apps', [['custom-wiki', '-', 'custom-wiki'], ['retired-app', '-', 'retired-app']]],
  ])
  // 다른 에이전트의 연결은 이 목록에 오지 않는다 - 줄의 연결은 그 에이전트의 것뿐이다
  expect(v.agentAppSections(catalog, agent()).flatMap((s) => s.rows).every((r) => r.connection === null)).toBe(true)
  // 카탈로그 밖이 모두 Custom 이면 구역 이름이 Custom 이다
  expect(v.agentAppSections(catalog, agent({ connections: [{ app: 'custom-wiki', source: 'custom', name: 'Wiki' }] })).at(-1)).toMatchObject({ id: 'custom', label: 'Custom' })
  // Custom 앱의 id 가 카탈로그 앱과 같아도 카탈로그 줄의 연결이 되지 않는다
  expect(shape(v.agentAppSections([catalog[0]], agent({ connections: [{ app: 'github', source: 'custom', name: 'My GitHub' }] })))).toEqual([
    ['developer', 'Developer', [['github', 'app', null]]],
    ['custom', 'Custom', [['github', '-', 'github']]],
  ])

  // 찾기는 줄을 빼지 않고 `shown` 만 정한다: 카탈로그 앱은 filterApps 처럼(이름 · 설명 · 분류 · id), 카탈로그 밖은 id 와 이름으로. 구역은 보이는 줄이 있으면 보인다
  const seen = (sections) => sections.filter((s) => s.shown).map((s) => [s.id, s.rows.filter((r) => r.shown).map((r) => r.id)])
  expect(seen(v.agentAppSections(catalog, claude))).toEqual([['productivity', ['notion']], ['developer', ['github', 'linear']], ['other', ['weird']], ['custom', ['custom-wiki', 'retired-app']]])
  expect(seen(v.agentAppSections(catalog, claude, { query: ' PULL ' }))).toEqual([['developer', ['github']]])
  expect(seen(v.agentAppSections(catalog, claude, { query: 'wiki' }))).toEqual([['custom', ['custom-wiki']]])
  expect(seen(v.agentAppSections(catalog, claude, { query: 'no-such-app' }))).toEqual([])
  // 검색어가 무엇이든 구역 · 줄 · 구역 이름은 그대로다 - 화면은 숨긴 줄도 마운트해 둔다(줄 안의 로그인 추적 · 목록의 쓰기 잠금이 검색 한 번에 끊기지 않게)
  for (const query of [' PULL ', 'wiki', 'no-such-app']) expect(shape(v.agentAppSections(catalog, claude, { query }))).toEqual(shape(v.agentAppSections(catalog, claude)))

  // 카탈로그를 못 읽었으면(빈 목록) 연결은 모두 카탈로그 밖 구역에 남는다. 어떤 입력에서도 던지지 않는다
  expect(shape(v.agentAppSections([], agent({ connections: [{ app: 'github' }] })))).toEqual([['custom', 'Other apps', [['github', '-', 'github']]]])
  expect(v.agentAppSections(null, null)).toEqual([])
  expect(v.agentAppSections(catalog, { connections: 'nope' }).flatMap((s) => s.rows)).toHaveLength(4)
})

test('scopes and the add body', () => {
  expect(v.scopeLabel('https://www.googleapis.com/auth/drive.readonly')).toBe('drive.readonly')
  expect(v.scopeLabel('channels:history')).toBe('channels:history')
  expect(v.scopeLabel('read')).toBe('read')
  // 로그인 규격의 범위는 사람 말로 - 제공자마다의 이름은 그대로다
  expect(['openid', 'profile', 'email', 'offline_access', 'constructor'].map(v.scopeLabel)).toEqual(['Your account', 'Name and picture', 'Email address', 'Stay signed in', 'constructor'])
  const linear = app({ id: 'linear', scopes: ['read', 'write'], default_scopes: ['read'] })
  expect(v.toggleScope(linear, ['read'], 'write')).toEqual(['read', 'write'])
  expect(v.toggleScope(linear, ['write'], 'read')).toEqual(['read', 'write'])    // 카탈로그의 순서를 지킨다
  expect(v.toggleScope(linear, ['read', 'write'], 'read')).toEqual(['write'])
  expect(v.scopesOk(linear, [])).toBe(false)
  expect(v.scopesOk(app({ id: 'plain' }), [])).toBe(true)
  expect(v.addBody(linear, ['claude', 'codex'], ['read'])).toEqual({ app: 'linear', agents: ['claude', 'codex'], scopes: ['read'] })
  // 범위를 선언하지 않은 앱은 scopes 를 싣지 않는다(서버가 기본값을 쓴다)
  expect(v.addBody(app({ id: 'github' }), ['claude'], [])).toEqual({ app: 'github', agents: ['claude'] })
  expect(v.accessChips(app({ readOnly: undefined, safety: { read_only: true } }))).toEqual(['Read-only'])
  expect(v.accessChips(app({ scopes: ['read'], default_scopes: ['read'], safety: { read_only: true } }))).toEqual(['read'])
  expect(v.accessChips(app())).toEqual([])
  expect(v.hostOf('https://www.github.com/x/y')).toBe('github.com')
  expect(v.hostOf('nope')).toBe('')
})

test('Custom MCP ids, download warning, row problems and URL rules', () => {
  expect(v.customId('Wiki tools')).toBe('custom-wiki-tools')
  expect(v.customId('  --Wiki__X!!  ')).toBe('custom-wiki-x')
  expect(v.customId('日本語')).toBe('')
  expect(v.customId('   ')).toBe('')
  const long = v.customId('a'.repeat(200))
  expect(long.length).toBeLessThanOrEqual(63)
  expect(long).toMatch(/^custom-a+$/)
  expect(v.customId('x-'.repeat(60))).not.toMatch(/-$/)

  for (const c of ['npx', 'npx -y pkg', 'UVX', 'docker', 'C:\\tools\\npx.cmd', '/usr/bin/pip', 'pnpm']) expect(v.downloadsAtRuntime(c), c).toBe(true)
  for (const c of ['wiki-mcp', '', 'node', 'python', '/opt/bin/server']) expect(v.downloadsAtRuntime(c), c || 'empty').toBe(false)

  // 줄 하나의 문제: 이름 규칙(글자 · 겹침)이 먼저이고 그다음 값이 있는가다. 값의 무늬는 보지 않는다(값은 모두 키링으로 간다)
  const row = (o) => ({ id: 1, name: '', value: '', ...o })
  expect(v.rowProblem(row(), 'env')).toBe('')                                               // 이름도 값도 없는 줄은 없는 줄이다
  expect(v.rowProblem(row({ value: 'x' }), 'env')).toBe('Add a name')
  expect(v.rowProblem(row({ name: 'LOG_LEVEL' }), 'env')).toBe('Enter a value')
  expect(v.rowProblem(row({ name: 'LOG_LEVEL', value: 'debug' }), 'env')).toBe('')
  expect(v.rowProblem(row({ name: 'PAD', value: '  ' }), 'env')).toBe('')                    // 공백만 든 값도 값이다 - 쓴 그대로 보낸다
  for (const [name, value, kind] of [['API_KEY', 'x', 'env'], ['NOTE', `Bearer ${'a'.repeat(24)}`, 'env'], ['Authorization', 'Basic x', 'header'], ['cookie', 'x', 'header'], ['X-Session', 'zq9-opaque', 'header']]) {
    expect(v.rowProblem(row({ name, value }), kind), name).toBe('')
  }
  expect(v.rowProblem(row({ name: '1BAD', value: 'x' }), 'env')).toMatch(/underscores/)
  expect(v.rowProblem(row({ name: 'Bad Name' }), 'header')).toMatch(/dashes/)                 // 이름 문제가 빈 값보다 먼저다
  expect(v.rowProblem(row({ name: 'X-Team', value: 'core' }), 'header')).toBe('')
  const a = row({ id: 1, name: 'X-Team', value: '1' })
  const b = row({ id: 2, name: 'x-team', value: '2' })
  expect(v.rowProblem(b, 'header', [a, b])).toBe('Each name can appear once')
  expect(v.rowProblem(b, 'env', [a, b])).toBe('Use letters, digits and underscores in the name')
  const upper = row({ id: 1, name: 'NOTE', value: 'y' })
  const lower = row({ id: 2, name: 'note', value: 'x' })
  expect(v.rowProblem(lower, 'env', [upper, lower])).toBe('')                                    // env 이름은 대소문자를 가린다
  expect(v.VALUE_PROBLEMS).toEqual(['Enter a value', 'Add a name'])

  // 주소: https 만, http 는 루프백(127.0.0.1 · ::1)만. 사용자 정보와 fragment 는 거절하고 경로 · 쿼리는 받는다(웹훅처럼 열쇠를 주소에 싣는 서버가 있다)
  expect(v.urlProblem('')).toBe('Enter the server URL')
  expect(v.urlProblem('not a url')).toMatch(/full URL/)
  for (const ok of ['https://wiki.example.test/mcp', 'https://hooks.example.test/mcp/opaque-path?k=opaque-query&x=1', 'https://wiki.example.test/a/b/c?',
    'http://127.0.0.1:9000/mcp?key=1', 'http://[::1]:9000/mcp']) {
    expect(v.urlProblem(ok), ok).toBe('')
  }
  for (const bad of ['http://localhost/mcp', 'http://wiki.example.test/mcp', 'ftp://wiki.example.test/mcp', 'mailto:someone@example.test']) {
    expect(v.urlProblem(bad), bad).toBe('Use an https:// URL')
  }
  for (const bad of ['https://user:pw@wiki.example.test/mcp', 'https://user@wiki.example.test/mcp', 'https://:pw@wiki.example.test/mcp',
    'https://@wiki.example.test/mcp', 'http://user@127.0.0.1/mcp']) {
    expect(v.urlProblem(bad), bad).toBe('Remove the user name and password from the URL')
  }
  for (const bad of ['https://wiki.example.test/mcp#part', 'https://wiki.example.test/mcp?k=1#x', 'https://wiki.example.test/mcp#']) {
    expect(v.urlProblem(bad), bad).toBe('Remove the part after # from the URL')
  }
  // 문구는 주소를 되풀이하지 않는다
  expect(v.urlProblem('https://opaque-user:opaque-pw@wiki.example.test/opaque-path#opaque-frag')).not.toContain('opaque')
})

test('checkCustom and customBody: every value goes as typed under custom.server, with no secret markers and no pattern gating', () => {
  const stdio = (o = {}) => ({
    name: 'Wiki tools', description: '', transport: 'stdio', command: 'wiki-mcp', args: ['serve'],
    env: [{ id: 1, name: 'LOG_LEVEL', value: 'debug' }, { id: 2, name: '', value: '' }],
    ...o,
  })
  expect(v.checkCustom(stdio())).toEqual({ name: '', command: '', url: '', env: { 1: '', 2: '' }, headers: {}, ok: true })
  expect(v.checkCustom(stdio({ name: '' })).name).toBe('Enter a name')
  expect(v.checkCustom(stdio({ name: '日本語' })).name).toBe('Use letters or digits in the name')
  expect(v.checkCustom(stdio({ command: '  ' }))).toMatchObject({ command: 'Enter the command', ok: false })
  expect(v.checkCustom(stdio({ env: [{ id: 1, name: 'LOG_LEVEL', value: '' }, { id: 2, name: '', value: 'x' }] })))
    .toMatchObject({ ok: false, env: { 1: 'Enter a value', 2: 'Add a name' } })
  // 무늬 판정이 없다: 토큰 꼴 명령 · 인자 · 값도 막지 않는다(소스에 토큰 꼴이 글자 그대로 놓이지 않게 조각으로 짓는다)
  const tokenish = `gh${'p_'}${'x'.repeat(30)}`
  expect(v.checkCustom(stdio({ command: tokenish, args: [`--token=${'sk-'}${'a'.repeat(30)}`], env: [{ id: 1, name: 'API_TOKEN', value: tokenish }] })).ok).toBe(true)
  // 고르지 않은 전송은 보지 않는다
  expect(v.checkCustom(stdio({ url: 'nope', headers: [{ id: 9, name: 'Bad Name', value: '' }] })).ok).toBe(true)
  const http = (o = {}) => ({ name: 'Docs', description: '', transport: 'http', url: 'https://docs.example.test/mcp', headers: [{ id: 5, name: 'X-Session', value: 'opaque' }], ...o })
  expect(v.checkCustom(http())).toEqual({ name: '', command: '', url: '', env: {}, headers: { 5: '' }, ok: true })
  expect(v.checkCustom(http({ command: '', env: [{ id: 1, name: 'Bad Name', value: '' }] })).ok).toBe(true)
  expect(v.checkCustom(http({ url: 'https://u:p@docs.example.test/mcp' })).url).toMatch(/user name/)
  expect(v.checkCustom(http({ headers: [{ id: 5, name: 'X-Session', value: '' }] })).headers[5]).toBe('Enter a value')
  // 결과에는 값이 없다 - 문구는 고정 글이다
  const checked = v.checkCustom(http({ url: 'https://opaque-user:opaque-pw@docs.example.test/mcp', headers: [{ id: 5, name: 'X-Session', value: 'opaque-value' }, { id: 6, name: '', value: 'opaque-orphan' }] }))
  expect(checked.ok).toBe(false)
  expect(JSON.stringify(checked)).not.toContain('opaque')
  // 칸이 빠진 폼도 던지지 않는다
  expect(v.checkCustom({ name: 'X', transport: 'stdio' })).toMatchObject({ command: 'Enter the command', ok: false })
  expect(v.checkCustom({ name: 'X', transport: 'http' })).toMatchObject({ url: 'Enter the server URL', ok: false })
  expect(v.checkCustom(null).ok).toBe(false)

  // 본문: 명령과 URL 만 다듬고 인자 · env 값 · 머리 값은 쓴 그대로 싣는다. 빈 인자와 이름도 값도 없는 줄은 빠지고, 비밀을 표시하는 칸은 없다
  const body = v.customBody(stdio({
    command: '  /srv/tools/wiki-mcp  ', description: ' notes ', args: ['--profile=x', '', '  spaced  '],
    env: [{ id: 1, name: ' WIKI_REGION ', value: '  opaque value  ' }, { id: 2, name: '', value: '' }, { id: 3, name: 'API_TOKEN', value: tokenish }],
  }), ['claude'])
  expect(body).toEqual({
    app: 'custom-wiki-tools', agents: ['claude'],
    custom: { name: 'Wiki tools', description: 'notes', server: {
      transport: 'stdio', command: '/srv/tools/wiki-mcp', args: ['--profile=x', '  spaced  '], env: { WIKI_REGION: '  opaque value  ', API_TOKEN: tokenish } } },
  })
  expect(JSON.stringify(body)).not.toMatch(/secret/i)
  // 빈 인자 · env 는 본문에 싣지 않고, 설명은 있을 때만 싣는다
  expect(v.customBody(stdio({ env: [{ id: 2, name: '', value: '' }], args: ['', ''] }), ['claude']).custom)
    .toEqual({ name: 'Wiki tools', server: { transport: 'stdio', command: 'wiki-mcp' } })

  const httpBody = v.customBody(http({
    url: ' https://hooks.example.test/mcp/opaque-path?k=opaque-query ', command: 'ignored', args: ['ignored'], env: [{ id: 9, name: 'IGNORED', value: 'x' }],
    headers: [{ id: 5, name: 'X-Session', value: ' zq9 ' }, { id: 6, name: 'Authorization', value: 'Basic abc=' }, { id: 7, name: '', value: '' }],
  }), ['claude', 'codex'])
  expect(httpBody).toEqual({
    app: 'custom-docs', agents: ['claude', 'codex'],
    custom: { name: 'Docs', server: { transport: 'http', url: 'https://hooks.example.test/mcp/opaque-path?k=opaque-query', headers: { 'X-Session': ' zq9 ', Authorization: 'Basic abc=' } } },
  })
  expect(v.customBody(http({ headers: [] }), ['claude']).custom.server).toEqual({ transport: 'http', url: 'https://docs.example.test/mcp' })

  // 무늬로 값을 거르던 옛 도움 함수는 없다 - 비밀인지 고르는 칸이 없으니 그 판정이 기댈 자리도 없다
  expect(v.looksSecretName).toBeUndefined()
  expect(v.looksSecretValue).toBeUndefined()
  expect(Object.keys(v).filter((k) => /secret/i.test(k))).toEqual([])
})

test('logo letters, request rows', () => {
  expect(v.monogram('GitHub')).toBe('GH')
  expect(v.monogram('Slack')).toBe('S')
  expect(v.monogram('Google Drive')).toBe('GD')
  expect(v.monogram('Playwright browser')).toBe('P')
  expect(v.monogram('wiki')).toBe('W')
  expect(v.monogram('')).toBe('?')
  expect(v.monogram('日本')).toBe('?')

  const doc = { requests: [
    { id: 'r1', agent_id: 'hermes', app: 'github', state: 'pending' },
    { id: 'r2', agent_id: 'claude', app: 'slack', state: 'approved' },
    { id: 'r3', agent_id: 'hermes', app: 'linear', state: 'odd_state' },
    { id: '', agent_id: 'hermes', app: 'x', state: 'pending' },
  ] }
  // 모든 줄이 대상(agent_id)과 함께 온다(id 가 빈 줄만 버린다) - 어느 에이전트가 낸 것인지는 낸 쪽으로 거른다(apps-agent-detail.spec.js 의 requestsFrom*)
  expect(v.requestRows(doc).map((r) => [r.id, r.target, r.label])).toEqual([['r1', 'hermes', 'Waiting for you'], ['r2', 'claude', 'Approved'], ['r3', 'hermes', 'Odd state']])
  expect(v.requestRows(null)).toEqual([])
  expect(v.plural(1, 'agent')).toBe('1 agent')
  expect(v.plural(0, 'agent')).toBe('0 agents')
})

test('sections follow the tab order, empty ones are left out, and unknown categories gather at the end', () => {
  const apps = [
    app({ id: 'b', category: 'Productivity' }),
    app({ id: 'a', category: 'Developer' }),
    app({ id: 'c', category: 'Browser & files' }),
    app({ id: 'd', category: 'Developer' }),
    app({ id: 'e', category: 'Something new' }),
    app({ id: 'f', category: '' }),
  ]
  const sections = v.groupByCategory(apps)
  expect(sections.map((s) => [s.id, s.label, s.apps.map((a) => a.id)])).toEqual([
    ['productivity', 'Productivity', ['b']],
    ['developer', 'Developer', ['a', 'd']],         // 서버 순서를 지킨다
    ['browser-files', 'Browser & files', ['c']],
    ['other', 'Other', ['e', 'f']],
  ])
  expect(v.groupByCategory([])).toEqual([])
  expect(v.groupByCategory([app({ id: 'x', category: 'Data' })]).map((s) => s.id)).toEqual(['data'])
})

test('a write failure becomes one line, and the 503 sentence the server wrote for people is kept', () => {
  const line = (e, doing = 'add GitHub') => v.appsErrorLine(e, doing)
  expect(line({ status: 503, message: 'Secure storage is not available on this computer' })).toBe("Couldn't add GitHub — secure storage is not available on this computer")
  expect(line({ status: 503, message: "Secure storage could not remove this app's credentials. Try Remove again" }, 'remove GitHub'))
    .toBe("Couldn't remove GitHub — secure storage could not remove this app's credentials. Try Remove again")
  // 문장이 아닌 503 · 다른 5xx 는 무엇이 안 됐는지로 끝난다(D736) - 서버의 원문은 화면에 올리지 않는다
  expect(line({ status: 503, message: 'Service Unavailable' })).toBe("Couldn't add GitHub")
  expect(line({ status: 500, message: 'Secure storage is not available on this computer' })).toBe("Couldn't add GitHub")
  expect(line({ status: 409, message: 'Apps changed. Reload and try again' })).toMatch(/apps changed/i)
  expect(line({ status: 400, message: 'Use Secret fields for credentials' })).toBe("Couldn't add GitHub — use Secret fields for credentials")
  // 어떤 입력에서도 던지지 않는다
  for (const bad of [null, undefined, 7, {}, { status: 503 }, { status: 503, message: 12 }]) expect(typeof line(bad)).toBe('string')
})
