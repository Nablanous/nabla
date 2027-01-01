// Agents 탭 스펙의 공용 스텁(D198) — 로스터 · 상태 · 사용량 · Del 프로필 · Personal agents 개요를 가짜로 답한다. 실제 CLI · 로그인 · 모델 호출은 없다.
// 상태 응답은 서버 계약 그대로(`readiness` 포함)이고, 메일은 example.test 의 지어낸 값이다. 부른 상태 URL 을 `statusUrls` 에 남긴다.
import { ONBOARDING_DONE } from './people.js'

export const DEL_PROFILE = {
  id: 'del', name: 'Del', version: '2.2.0', runtime: 'nabla-platform', deletable: false,
  description: 'Design single agents and multi-agent workflows.',
  harness: {
    source: 'agents/del', provider: 'deepseek-harness',
    pinned: { agent_id: 'deepseek-v4-flash', model_id: 'deepseek-api', submodel: 'deepseek-flash', effort: null },
    routing: { mode: 'adaptive', default_effort: 'low', preferred_models: [{ id: 'codex', submodel: 'gpt-5.6-terra' }] },
    prompt_files: ['prompts/system.md', 'prompts/plan.md'],
  },
  system_prompt: { file: 'prompts/system.md', title: 'Del: the designer', summary: 'You are Del, the design assistant.', chars: 4321 },
  skills: [{ name: 'team-shapes', description: 'How to shape a team from primitives.' }],
  tools: [{ name: 'platform__list_agents', description: 'Connected executors and their models.' }],
  mcp_servers: [{ id: 'docs', name: 'Docs server', transport: 'stdio' }],
  plugins: [],
  readiness: { state: 'ready', reason: 'Runs on deepseek-flash — connected', source: 'executor', at: null },
}

// Del 의 지시문 · 스킬 파일(`/system-prompt` · `/skills/{name}/file`) — 기본은 이 PC 의 owner 계정이 아닌 판이다(전문은 읽기 전용, 까닭은 서버의 문장)
export const OWNER_ONLY = 'Only the owner account can edit Del'
export const DEL_PROMPT_TEXT = '# Del: the designer\n\nYou are Del, the design assistant.\nAsk before you build anything.\n'
export const DEL_SKILL_TEXT = '---\nname: team-shapes\ndescription: How to shape a team from primitives.\nwhen_to_use: 팀을 짤 때\n---\n# Team shapes\n\nStart with one node.\n'
export const delFile = (file, text, extra = {}) => ({ file, text, chars: text.length, limit: 32000, version: `v-${file}`, editable: false,
  reason: OWNER_ONLY, ...extra })

// 에이전트의 System prompt(soul) — 기본은 빈 글을 고칠 수 있는 편이다. 저장은 이 도우미가 받지 않는다(저장을 재는 스펙이 자기 응답을 건다)
export const agentPrompt = (id, extra = {}) => ({ agent_id: id, editable: true, reason: null, file: null, text: '', limit: 8000, version: 'v0', ...extra })

// 에이전트의 CLI 가 읽는 지시 파일(D692) — 기본은 파일이 하나도 없는 판이다(서버가 이 기계의 홈을 읽지 않게 늘 가짜로 답한다)
export const agentInstructions = (id, extra = {}) => ({ agent_id: id, name: 'Claude Code', family: 'claude', files: [], notShown: [], isolation: null,
  note: 'Claude Code also uses its own built-in prompt, which it does not show.', ...extra })

// 연결 API 의 가짜(`/api/connections*`) - Personal Agents 구역 · MCP 봇 창 · 하네스 에이전트 상세가 읽고 쓰는 것. 연결 문서와 열쇠 상태를 메모리에 두고 PUT · 열쇠 발급 · 회전 ·
// 거두기 · 연결 철회가 그것을 바꾼다. 열쇠 원문은 `nck_FAKE…` 꼴의 지어낸 값이고 발급 · 회전마다 새로 센다(`state.issued` · `state.rotated` 에 남는다). `connections` 는 연결 문서의 목록,
// `keys` 는 id → `{issued_at, rotated_at}`, `remote` 는 목록 응답의 `remote_mcp`(dot 의 OAuth 설정을 읽는다 - 없으면 설정 안 됨), `limits` 는 범위를 좁혀 둔 연결의 수다(D813).
// failList 가 참이면 목록 읽기가 500 이다.
// 실제 연결 · 열쇠 · 에이전트는 건드리지 않는다.
export async function stubConnections(page, { connections = [], keys = {}, contacts = {}, checks = undefined, limits = {}, failList = false, remote = null } = {}) {
  const state = {
    connections: Object.fromEntries(connections.map((c) => [c.id, c])), keys: { ...keys }, contacts: { ...contacts },
    checks: checks !== undefined ? { ...checks } : undefined,
    limits: { ...limits }, urls: [], puts: [], issued: [], rotated: [], keyRevoked: [], revoked: [], failList,
    remote: remote || { configured: false, url: null, source: null, oauth_connections: [] },
  }
  let n = 0
  const fakeKey = () => `nck_FAKE${String(++n).padStart(3, '0')}${'A1b2'.repeat(9)}`
  const now = () => new Date().toISOString()
  await page.route((url) => url.pathname === '/api/connections' || url.pathname.startsWith('/api/connections/'), async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    state.urls.push(`${request.method()} ${url.pathname}`)
    const [id, tail, more] = url.pathname.replace(/^\/api\/connections\/?/, '').split('/').filter(Boolean)
    const method = request.method()
    if (!id) {
      if (state.failList) return route.fulfill({ status: 500, json: { detail: 'down' } })
      return route.fulfill({ json: {
        connections: Object.values(state.connections),
        contacts: state.contacts,
        ...(state.checks !== undefined ? { checks: state.checks } : {}),
        limits: state.limits,
        remote_mcp: state.remote,
      } })
    }
    if (!tail) {
      if (method === 'PUT') {
        const body = request.postDataJSON()
        state.puts.push({ id, body })
        state.connections[id] = { schema: 1, id, transport: 'stdio', auto_accept: [], created_at: now(), updated_at: now(), revoked_at: null, ...body,
          allow: { agents: [], teams: [], workspace_roots: [], ...body.allow } }
        if (body.allow?.all) delete state.limits[id]
        return route.fulfill({ json: state.connections[id] })
      }
      return state.connections[id] ? route.fulfill({ json: state.connections[id] }) : route.fulfill({ status: 404, json: { detail: 'Connection not found' } })
    }
    if (tail === 'key' && !more && method === 'DELETE') {
      if (!state.connections[id]) return route.fulfill({ status: 404, json: { detail: 'Connection not found' } })
      const had = Boolean(state.keys[id])
      delete state.keys[id]
      state.keyRevoked.push(id)
      return route.fulfill({ json: { connection: id, revoked: had } })
    }
    if (tail === 'key' && !more) {
      if (!state.connections[id]) return route.fulfill({ status: 404, json: { detail: 'Connection not found' } })
      if (method === 'POST') {
        if (state.keys[id]) return route.fulfill({ status: 409, json: { detail: 'This connection already has a key — rotate it to replace the key' } })
        const key = fakeKey()
        state.keys[id] = { issued_at: now(), rotated_at: null }
        state.issued.push({ id, key })
        return route.fulfill({ json: { connection: id, key, ...state.keys[id] }, headers: { 'Cache-Control': 'no-store' } })
      }
      return route.fulfill({ json: { connection: id, key: state.keys[id] || null } })
    }
    if (tail === 'revoke' && !more && method === 'POST') {
      if (!state.connections[id]) return route.fulfill({ status: 404, json: { detail: 'Connection not found' } })
      state.connections[id] = { ...state.connections[id], revoked_at: state.connections[id].revoked_at || now() }
      state.revoked.push(id)
      return route.fulfill({ json: state.connections[id] })
    }
    if (tail === 'key' && more === 'rotate' && method === 'POST') {
      if (!state.keys[id]) return route.fulfill({ status: 404, json: { detail: 'This connection has no key — issue one first' } })
      const key = fakeKey()
      state.keys[id] = { ...state.keys[id], rotated_at: now() }
      state.rotated.push({ id, key })
      return route.fulfill({ json: { connection: id, key, ...state.keys[id] }, headers: { 'Cache-Control': 'no-store' } })
    }
    return route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
  return state
}

/** 에이전트 상세의 Advanced 를 펴고, `group`(안쪽 묶음의 testid)이 있으면 그 묶음도 편다(D724) */
export async function openAdvanced(page, group = null) {
  for (const id of ['agent-advanced', group].filter(Boolean)) {
    const box = page.getByTestId(id)
    if (!(await box.evaluate((el) => el.open))) await box.locator('summary').first().click()
  }
  return page.getByTestId(group || 'agent-advanced')
}

const sayings = new WeakMap()                    // page → 상태를 말하는 함수들. 나중에 건 것이 먼저 답한다

/** 에이전트의 상태를 `say(id, url)` 이 답한다 - 하나씩 읽는 길(`roster/<id>/status`)과 묶어 읽는 길(`roster/statuses?ids=`, D927)이 같은 답을 받는다.
 *  `undefined` 를 내면 앞서 건 함수가, 그것도 없으면 서버가 답한다. */
export async function stubStatuses(page, say) {
  if (sayings.has(page)) { sayings.get(page).unshift(say); return }
  const says = [say]
  sayings.set(page, says)
  const said = async (id, url) => {
    for (const one of says) {
      const answer = await one(id, url)
      if (answer !== undefined) return answer
    }
    return undefined
  }
  await page.route('**/api/registry/roster/*/status*', async (route) => {
    const url = new URL(route.request().url())
    const answer = await said(decodeURIComponent(url.pathname.split('/').at(-2)), url)
    return answer === undefined ? route.fallback() : route.fulfill({ json: answer })
  })
  await page.route('**/api/registry/roster/statuses*', async (route) => {
    const url = new URL(route.request().url())
    const ids = (url.searchParams.get('ids') || '').split(',').filter(Boolean)
    const answers = await Promise.all(ids.map((id) => said(id, url)))
    const rest = ids.filter((_, i) => answers[i] === undefined)
    url.searchParams.set('ids', rest.join(','))
    const body = rest.length ? await (await route.fetch({ url: url.href })).json() : { missing: [], failed: [] }
    const statuses = { ...body.statuses }
    ids.forEach((id, i) => { if (answers[i] !== undefined) statuses[id] = answers[i] })
    return route.fulfill({ json: { ...body, statuses } })
  })
}

// personalAgents - Personal Agents 구역이 읽는 개요의 줄들(`GET /api/personal-agents?view=overview`). 기본은 빈 목록이라 이 기계에 등록된 실제 Personal agent 가 카드 수를
// 세는 스펙(`agent-card-size`)을 흔들지 못한다. `null` 이면 서버가 오류(500)로 답한다. 부른 URL 을 `calls.personalUrls` 에 남긴다. 함수면 부를 때마다 `calls` 를 받는다.
// 등록(PUT `/api/personal-agents/{id}` - MCP 봇 창의 Register)과 지우기(DELETE - 하네스 에이전트 상세의 Remove)는 `calls.personalWrites` 에 `{method, id, body}` 로 남고
// 200 으로 답한다. `personalWrite` 를 주면 그 함수의 답(`{status, json}`)이 대신이다(실패를 재는 스펙).
// connections - 같은 까닭의 연결 가짜(`stubConnections` 의 옵션 · 기본은 빈 목록) - 이 기계의 실제 연결이 구역의 상태를 바꾸지 못한다. 가짜 상태는 `calls.connections` 에 있다.
// instructions - 지시 파일 답(`id → 본문`, 기본은 `agentInstructions`). 본문 대신 `{status, json}` 을 내면 그 상태로 답한다(실패를 재는 스펙).
// theme - 설정 응답에 실을 판(`light` · `dark`). 두 판을 찍는 스펙이 준다 - 이 스텁이 설정 읽기를 답하므로 앞서 건 판의 손잡이는 받지 못한다.
export async function stubAgentsTab(page, { roster, statuses = {}, usageAgents = [], models = [], delProfile = DEL_PROFILE, del = true,
                                            personalAgents = [], connections = {}, personalWrite = null, instructions = agentInstructions, theme = null, localModels = [] } = {}) {
  const calls = { statusUrls: [], bulkStatusUrls: [], probes: 0, adoptAll: 0, logins: [], personalUrls: [], personalWrites: [] }
  calls.connections = await stubConnections(page, connections)
  await stubIdentities(page)
  await page.route('**/api/personal-agents*', (r) => {
    const url = new URL(r.request().url())
    calls.personalUrls.push(url.pathname + url.search)
    const rows = typeof personalAgents === 'function' ? personalAgents(calls) : personalAgents
    return rows === null ? r.fulfill({ status: 500, json: { detail: 'down' } }) : r.fulfill({ json: { personal_agents: rows } })
  })
  await page.route('**/api/personal-agents/*', (r) => {
    const request = r.request()
    const method = request.method()
    const id = decodeURIComponent(new URL(request.url()).pathname.split('/').at(-1))
    if (method !== 'PUT' && method !== 'DELETE') return r.fulfill({ status: 404, json: { detail: 'Personal agent not found' } })
    let body = null
    if (method === 'PUT') { try { body = request.postDataJSON() } catch { body = null } }
    const write = { method, id, body }
    calls.personalWrites.push(write)
    const answer = personalWrite ? personalWrite(write, calls) : null
    if (answer) return r.fulfill({ status: answer.status || 200, json: answer.json })
    return method === 'PUT'
      ? r.fulfill({ json: { schema: 1, id, ...body } })
      : r.fulfill({ json: { personal_agent: id, connection: id, connection_revoked: true } })
  })
  await page.route('**/api/registry/roster', (r) => r.fulfill({ json: roster }))
  await page.route('**/api/registry/models', (r) => r.fulfill({ json: models }))
  // 이 PC 에 정말 켜져 있는 Ollama · Nabla Labs 의 모델이 시험에 섞이지 않는다(D768)
  await page.route('**/api/registry/local-models/discover', (r) => r.fulfill({ json: { servers: [], agent_models: localModels, non_agent_models: [], labs_endpoints: [], labs_error: null } }))
  await page.route('**/api/registry/roster/adopt-all', (r) => { calls.adoptAll += 1; return r.fulfill({ json: { added: [], skipped: [], errors: [], disabled_models: [] } }) })
  // 빈 로스터를 흉내 내도 첫 실행 창(D740)이 Agents 탭을 가리지 않게 기록은 끝낸 사람이다 - 쓰지 않은 인스턴스의 서버는 창을 열라고 답한다
  await page.route('**/api/onboarding', (r) => r.fulfill({ json: ONBOARDING_DONE }))
  await page.route('**/api/registry/setup', (r) => r.fulfill({ json: {} }))
  await page.route('**/api/runs/active', (r) => r.fulfill({ json: [] }))
  await page.route('**/api/registry/roster/*/probe', (r) => { calls.probes += 1; return r.fulfill({ status: 500, json: { detail: 'no probes in this spec' } }) })
  await page.route('**/api/registry/roster/*/login', (r) => {
    calls.logins.push(new URL(r.request().url()).pathname.split('/').at(-2))
    return r.fulfill({ json: { opened: true } })
  })
  await page.route('**/api/registry/roster/statuses*', (r) => {
    const url = new URL(r.request().url())
    const entry = url.pathname + url.search
    calls.bulkStatusUrls.push(entry)
    calls.statusUrls.push(entry)
    const ids = (url.searchParams.get('ids') || '').split(',').map((s) => s.trim()).filter(Boolean)
    const body = {}
    for (const id of ids) {
      const st = typeof statuses === 'function' ? statuses(id, calls) : statuses[id]
      body[id] = { id, ...(st || { installed: true }) }
    }
    return r.fulfill({ json: { statuses: body, missing: [], failed: [] } })
  })
  await page.route('**/api/registry/roster/*/status*', (r) => {
    const url = new URL(r.request().url())
    calls.statusUrls.push(url.pathname + url.search)
    const id = url.pathname.split('/').at(-2)
    const st = typeof statuses === 'function' ? statuses(id, calls) : statuses[id]
    return r.fulfill({ json: { id, ...(st || { installed: true }) } })
  })
  await page.route('**/api/settings', (r) => (r.request().method() === 'GET'
    ? r.fulfill({ json: { features: { mcp: true, del: Boolean(del) }, design_assistant: { enabled: Boolean(del) }, ...(theme && { theme }) } })
    : r.continue()))
  await page.route('**/api/platform-agents/del/profile', (r) => (delProfile
    ? r.fulfill({ json: delProfile }) : r.fulfill({ status: 500, json: { detail: 'down' } })))
  await page.route('**/api/platform-agents/del/system-prompt', (r) => r.fulfill({ json: delFile('prompts/system.md', DEL_PROMPT_TEXT) }))
  await page.route('**/api/platform-agents/del/skills/*/file', (r) => {
    const name = decodeURIComponent(new URL(r.request().url()).pathname.split('/').at(-2))
    return r.fulfill({ json: { name, ...delFile(`skills/${name}.md`, DEL_SKILL_TEXT.replace('team-shapes', name), { limit: 8000 }) } })
  })
  await page.route('**/api/registry/roster/*/system-prompt', (r) => {
    const id = decodeURIComponent(new URL(r.request().url()).pathname.split('/').at(-2))
    return r.request().method() === 'GET' ? r.fulfill({ json: agentPrompt(id) }) : r.fulfill({ status: 500, json: { detail: 'not stubbed' } })
  })
  await page.route('**/api/registry/roster/*/instructions', (r) => {
    const answer = instructions(decodeURIComponent(new URL(r.request().url()).pathname.split('/').at(-2)))
    return answer?.status ? r.fulfill({ status: answer.status, json: answer.json }) : r.fulfill({ json: answer })
  })
  await page.route('**/api/usage*', (r) => r.fulfill({ json: {
    as_of: new Date().toISOString(), providers: {}, local: { by_model: {}, by_agent: {}, days: [] },
    agents: usageAgents, accounts: [] } }))
  return calls
}

// 에이전트 Nostr 신원(D589)의 가짜 — 상세의 Identity 구역은 한 줄 읽기(처음이면 서버가 만든다)를 부르고 Settings 는 목록을 읽는다. 스텁이 없으면 그 읽기가
// 상주 백엔드에 닿아 진짜 신원을 만들고 OS 키링에 쓴다. 공개 키는 시험용 16진(어느 열쇠의 것도 아니다)이고 npub 은 꼴만 맞춘 글이다. 쓰기는 404 다 —
// 쓰기를 재는 스펙(`agent-identity.spec.js`)이 뒤에 더 구체적인 경로를 단다(나중에 단 경로가 이긴다).
export const FAKE_PUBKEY = '1'.repeat(64)
export const FAKE_NPUB = 'npub1' + 'q'.repeat(58)
export function identityView(kind, id, extra = {}) {
  return { kind, id, state: 'ready', npub: FAKE_NPUB, pubkey: FAKE_PUBKEY, seq: 1, created_at: '2026-11-06T12:00:00+00:00', created_by: 'lazy',
    backup: null, history: [], agent_exists: true, store: 'windows', ...extra }
}
export async function stubIdentities(page) {
  await page.route('**/api/agent-identities**', (route) => {
    const url = new URL(route.request().url())
    const parts = url.pathname.split('/').slice(2)          // ['agent-identities', kind?, id?, action?] — 경로는 '/api/…' 로 시작한다
    if (route.request().method() === 'GET' && parts.length === 1) {
      return route.fulfill({ json: { available: true, store: 'windows', identities: [] }, headers: { 'Cache-Control': 'no-store' } })
    }
    if (route.request().method() === 'GET' && parts.length === 3) {
      return route.fulfill({ json: identityView(parts[1], decodeURIComponent(parts[2])), headers: { 'Cache-Control': 'no-store' } })
    }
    return route.fulfill({ status: 404, json: { detail: 'not stubbed' } })
  })
}

export async function openAgents(page) {
  await page.goto('/')
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
}

/** 사용량 응답의 에이전트 행 — quota 만 채운다. */
export function usageRow(id, windows) {
  return { id, name: id, provider_id: 'claude', quota: { known: true, fresh: true, windows, remaining_percent: null } }
}
