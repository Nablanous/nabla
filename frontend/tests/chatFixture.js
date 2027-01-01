// 여러 화면 스펙이 같이 쓰는 가짜 서버(`/api/**` · run 스트림) — 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다). 처음에는 Chat 입력창 스펙의 것이었고
// 그 스펙과 입력창 · 알약 · 팝오버 손잡이는 Nabla 의 Chat 화면과 함께 걷었다(D654).
//
// 모델은 부르지 않는다: `/api/**` 전부와 run 스트림을 route 로 가짜 응답을 준다(설정 쓰기도 테스트 메모리 안). 그래서 상주 · 격리 인스턴스
// 어느 쪽에서도 돈다. Nabla 의 채팅 턴 · 대화 저장 · 인계 · 대화마다의 설계 라우트의 가짜는 그 라우트와 함께 걷었다(D651 3단계).

export const CLAUDE = { id: 'claude-code', interface: 'cli', cli_model: 'claude-fable-5-1', available: true,
  submodels: ['claude-fable-5-1', 'claude-opus-5-5', 'claude-haiku-4-5'],
  efforts: ['low', 'medium', 'high', 'xhigh', 'max', 'ultracode'],
  submodel_efforts: { 'claude-haiku-4-5': ['low', 'medium', 'high', 'max'] },
  dynamic_workflow: { effort: 'ultracode', requires_effort: 'xhigh', label: 'Dynamic workflow orchestration' }, retiring: {} }
export const DS_EFFORTS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']
export const DS_ALIASES = { minimal: 'low', medium: 'high', xhigh: 'high' }
export const DEEPSEEK = { id: 'deepseek-api', interface: 'api', api: { model: 'deepseek-flash' }, available: true,
  submodels: ['deepseek-flash', 'deepseek-v4-pro'], efforts: DS_EFFORTS, effort_aliases: DS_ALIASES,
  effort_vendor_default: 'high', retiring: {} }
// 로스터 응답의 권한 판정(D520 — `backend/chat_permissions.py` 가 늘 싣는다)과 같은 꼴. Chat 은 판정이 없는 에이전트를 막으므로 픽스처 에이전트도 싣는다 —
// 상속 Claude Code 는 Approve everything 이 기본이고(읽기 전용 둘은 사용자 설정이 같이 돌아 덜 걸린다), API 에이전트는 제한할 행동이 없어 자기 설정이 기본이다
const INHERIT_NOTE = 'Your own settings for this agent, like MCP servers and allow rules, still apply.'
const NOTHING_TO_LIMIT = "This agent can't edit files or run commands, so there is nothing to limit."
const OWN = { available: true, enforcement: null, note: null }
export const CLAUDE_PERMISSIONS = { default: 'edits', default_mode: 'approve', modes: {
  approve: { available: true, enforcement: 'enforced', note: null },
  research: { available: true, enforcement: 'partial', note: INHERIT_NOTE },
  plan: { available: true, enforcement: 'partial', note: INHERIT_NOTE },
  edits: { available: true, enforcement: 'enforced', note: INHERIT_NOTE },
  full: { available: true, enforcement: 'enforced', note: null },
  agent: OWN } }
export const API_PERMISSIONS = { default: 'full', default_mode: 'agent', modes: {
  ...Object.fromEntries(['approve', 'research', 'plan', 'edits', 'full'].map((m) => [m, { available: false, enforcement: null, note: NOTHING_TO_LIMIT }])),
  agent: OWN } }
export const AGENT = { id: 'chips-agent', name: 'Chips Agent', runtime: 'cli', engine: { model_id: 'claude-code' },
  effective_harness_mode: 'inherit', chat_permissions: CLAUDE_PERMISSIONS }
export const DS_AGENT = { id: 'chips-ds', name: 'Chips DeepSeek', runtime: 'openai_compat',
  engine: { model_id: 'deepseek-api', submodel: 'deepseek-flash' }, effective_harness_mode: 'isolated', chat_permissions: API_PERMISSIONS }

export const row = (agent, model, submodel, extra = {}) => ({ agent_id: agent.id, agent_name: agent.name,
  model: { id: model, submodel }, runtime: agent.runtime, available: true, availability_reason: 'CLI available',
  supports_mcp: false, efforts: ['low', 'medium', 'high'], default_effort: 'low', effort_aliases: {}, long_running: false,
  score: 0.5, ...extra })
export const OPUS = row(AGENT, 'claude-code', 'claude-opus-5-5', { supports_mcp: true, efforts: ['low', 'medium', 'high', 'xhigh', 'max'] })
export const DS = row(DS_AGENT, 'deepseek-api', 'deepseek-flash', { supports_mcp: true, efforts: DS_EFFORTS, effort_aliases: DS_ALIASES })
export const CANDIDATES = { platform: 'del', pinned: null, candidates: [OPUS, DS] }

// opts — 요청마다 다시 읽으므로 테스트가 도중에 바꿔도 된다.
//   candidates — 후보 응답 본문(기본은 위 둘) · candidatesStatus — 그 응답의 HTTP 상태 · models — 카탈로그 · busy — run 이 끝나지 않는다
//   roster — 로스터 응답(기본은 AGENT · DS_AGENT) · platform — 설계 어시스턴트 목록(기본은 Del 하나, 빈 배열이면 상대가 하나도 없다)
//   answer(runId) — 그 run 의 답(없으면 "Fixture answer <runId>.") · sessions — 저장된 세션 문서(목록에 보이고 열린다)
//   statuses — 에이전트 id → `GET /api/registry/roster/{id}/status` 의 응답(없는 id 는 404)
//   settings — `GET /api/settings` 의 본문(기본은 빈 것) · 첨부 업로드(`/api/uploads`)는 받은 이름을 `calls.uploads` 에 적는다
// run 결과는 재개 열쇠 `tok-<runId>` 를 든다.
export async function fixture(page, opts = {}) {
  const calls = { stops: 0, deleted: [], uploads: [] }
  await page.route('**/api/**', async (route) => {
    // 로그인은 상주 서버의 것이다 — 먼저 걸린 손잡이(`stubOwnerName`)가 있으면 그것이 받고, 없으면 네트워크로 간다
    if (new URL(route.request().url()).pathname.startsWith('/api/auth/')) return route.fallback()
    const req = route.request()
    const path = new URL(req.url()).pathname
    const method = req.method()
    const cand = opts.candidates ?? CANDIDATES
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: opts.platform ?? [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/platform-agents/del/candidates') {
      return (opts.candidatesStatus ?? 200) === 200 ? route.fulfill({ json: cand })
        : route.fulfill({ status: opts.candidatesStatus, json: { detail: 'candidates are down in this fixture' } })
    }
    if (path === '/api/registry/roster') return route.fulfill({ json: opts.roster ?? [AGENT, DS_AGENT] })
    if (path === '/api/registry/models') return route.fulfill({ json: opts.models ?? [CLAUDE, DEEPSEEK] })
    if (path === '/api/registry/roster/statuses') {
      const url = new URL(req.url())
      const ids = (url.searchParams.get('ids') || '').split(',').map((s) => s.trim()).filter(Boolean)
      const statuses = {}
      const missing = []
      for (const id of ids) {
        const st = opts.statuses?.[id]
        if (st) statuses[id] = st
        else missing.push(id)
      }
      return route.fulfill({ json: { statuses, missing, failed: [] } })
    }
    if (path.endsWith('/status')) {
      // statuses — 에이전트 id → 상태 응답(없으면 404). 로그인 창이 있는가(`login_available`) 같은 것을 시험이 정한다
      const st = opts.statuses?.[decodeURIComponent(path.split('/').at(-2))]
      return st ? route.fulfill({ json: st }) : route.fulfill({ status: 404, json: { detail: 'not in this fixture' } })
    }
    if (path === '/api/runs/active') return route.fulfill({ json: { runs: [] } })
    if (path === '/api/uploads') {
      // 첨부 업로드 — 서버처럼 `uploads/<8자>_<이름>` 을 돌려준다. `calls.uploads` 는 올라온 파일 이름이다(멀티파트 머리에서 읽는다)
      const name = /filename="([^"]+)"/.exec(req.postDataBuffer()?.toString('latin1') || '')?.[1] || 'file'
      calls.uploads.push(name)
      return route.fulfill({ json: { path: `uploads/0000000${calls.uploads.length}_${name}`, name, size: 0 } })
    }
    if (path === '/api/chat/sessions') {
      const sessions = (opts.sessions || []).filter((s) => !calls.deleted.includes(s.id))
      return route.fulfill({ json: { sessions } })
    }
    if (path.startsWith('/api/chat/sessions/')) {
      const id = decodeURIComponent(path.split('/').at(-1))
      if (method === 'DELETE') { calls.deleted.push(id); return route.fulfill({ json: { ok: true } }) }
      return route.fulfill({ json: (opts.sessions || []).find((s) => s.id === id) || {} })
    }
    if (/^\/api\/runs\/[^/]+\/stop$/.test(path)) { calls.stops++; return route.fulfill({ json: { ok: true } }) }
    if (method === 'GET' && path === '/api/settings') return route.fulfill({ json: opts.settings ?? {} })
    return route.fulfill({ json: [] })
  })
  await page.routeWebSocket(/\/api\/runs\/[^/]+\/stream(\?|$)/, (ws) => {
    const id = new URL(ws.url()).pathname.split('/')[3]
    // stream(ws, runId) — 시험이 그 run 의 사건(도구 호출 · 결과 · 끝)을 손수 차례로 보낸다. 주면 아래 기본 둘은 돌지 않는다
    if (opts.stream) return opts.stream(ws, id)
    if (opts.busy) ws.send(JSON.stringify({ event: 'node_start', node: 'agent', model: 'fixture' }))
    else ws.send(JSON.stringify(resultEvent(id, opts.answer?.(id) ?? `Fixture answer ${id}.`)))
  })
  return calls
}

/** PR 그림용 — 로그인 상태의 사람 이름을 지어낸 이름으로 바꾼다(레일 계정 칸에 실제 주인의 이름이 찍히지 않게). `fixture` 보다 **먼저** 건다 */
export async function stubOwnerName(page, name = 'Pat Owner') {
  await page.route('**/api/auth/status', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    return route.fulfill({ response, json: body.authenticated ? { ...body, person: { name, access_role: 'owner' } } : body })
  })
}

/** 끝난 run 의 스트림 사건 — 기본 스트림과 같은 모양이다(재개 열쇠 `tok-<runId>`). `extra` 는 run 기록에 얹는다(`status` 로 실패 · 멈춤도 낸다) */
export const resultEvent = (id, finalOutput, extra = {}) => ({ event: 'result', run: { run_id: id, status: 'completed',
  final_output: finalOutput, node_executions: [{ session_token: `tok-${id}` }], ...extra } })
