// Runs 의 run 기록 스펙(chat-trace.spec.js - Runs 의 Trace)이 쓰는 한 턴의 사건과 Runs 쪽 손잡이 - 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
// 예전 이름은 chatCliFixture.js 이고 Chat 의 CLI 꼴 기록 스펙과 같이 썼다 - 그 스펙과 Chat 의 에이전트 · 스트림 손잡이는 Nabla 의 Chat 화면과 함께 걷었다(D654).
export const FINAL = 'Done. The check printed nabla-check.'
const T0 = Date.parse('2026-10-30T00:00:00.000Z')
const ts = (s) => new Date(T0 + s * 1000).toISOString()
export const out = (s, extra) => ({ event: 'node_output', node: 'agent', iteration: 1, ts: ts(s), ...extra })
// 한 턴 — 글 → 읽기 → 셸+결과 → 고치기 → 최종 글. HALF 는 셸 호출이 결과를 기다리는 데까지다
export const TURN = [
  { event: 'run_start', structure: { id: 'solo', graph: { nodes: [{ id: 'agent', kind: 'agent' }], edges: [] } } },
  { event: 'node_start', node: 'agent', ts: ts(0) },
  out(1, { kind: 'say', text: "I'll read the notes first.\n\n" }),
  out(2, { kind: 'tool', tool: 'Read', target: 'notes.txt', call_id: 'c1' }),
  out(3, { kind: 'result', call_id: 'c1', ok: true, text: 'alpha\nbeta\ngamma', lines: 3 }),
  out(4, { kind: 'tool', tool: 'Bash', target: 'echo nabla-check', desc: 'Print the check word', call_id: 'c2' }),
  out(5, { kind: 'result', call_id: 'c2', ok: true, text: 'nabla-check', lines: 1, exit_code: 0 }),
  out(6, { kind: 'write', tool: 'Edit', target: 'src/app.js', call_id: 'c3', added: 3, removed: 1 }),
  out(7, { kind: 'result', call_id: 'c3', ok: true, text: 'The file src/app.js has been updated.', lines: 1 }),
  out(8, { kind: 'say', text: `${FINAL}\n\n` }),
  { event: 'node_end', node: 'agent', status: 'ok', seconds: 9.2, ts: ts(9.2) },
]
export const HALF = TURN.slice(0, 6)

/**
 * Runs 쪽 손잡이 — run 마다 상세 · 사건 로그 · trace 를 낸다. `/api/**` 를 통째로 답하는 가짜 서버(chatFixture)와 같이 쓰면 그 뒤에 걸어야 이긴다. runs 는 id → {detail, events, done, trace, missing}
 * 이고 요청마다 다시 읽으므로 시험이 도중에 바꿔도 된다. trace 는 픽스처 객체 · HTTP 상태 숫자 · 둘을 돌려주는 함수다. 돌려주는 seen 은 요청 경로들이다.
 */
export async function serveRuns(page, runs) {
  const seen = { trace: [], events: [], run: [] }
  const match = (url) => /^\/api\/runs\/[^/]+(\/(events|trace))?$/.test(url.pathname) && !['active', 'summary'].includes(url.pathname.split('/')[3])
  await page.route(match, (route) => {
    const url = new URL(route.request().url())
    const [, , , raw, tail] = url.pathname.split('/')
    const id = decodeURIComponent(raw)
    const run = runs[id]
    if (tail === 'trace') {
      seen.trace.push(id)
      const pick = typeof run?.trace === 'function' ? run.trace() : run?.trace
      return typeof pick === 'number' || pick == null
        ? route.fulfill({ status: pick ?? 404, json: { detail: 'trace is down in this fixture' } }) : route.fulfill({ json: pick })
    }
    if (!run || run.missing) return route.fulfill({ status: 404, json: { detail: `Run not found: ${id}` } })
    if (tail === 'events') {
      seen.events.push(id)
      const since = Number(url.searchParams.get('since') || 0)
      const events = run.events || []
      return route.fulfill({ json: { run_id: id, events: events.slice(since), next: events.length, done: run.done ?? true } })
    }
    seen.run.push(id)
    return route.fulfill({ json: { run_id: id, status: 'completed', query: 'Read the notes and run the check', final_output: FINAL,
      totals: { calls: 1, seconds: 9.2 }, node_executions: [], ...run.detail } })
  })
  return seen
}

/** Runs 목록(`GET /api/runs`)의 한 줄 - 목록이 그리는 칸만 */
export const runRow = (id, extra = {}) => ({ run_id: id, status: 'completed', query: 'Read the notes and run the check', structure_name: 'Claude Code',
  created_at: '2026-10-30T00:00:00Z', ...extra })

/** Runs 목록을 이 줄들로 답한다 - 격리 인스턴스의 진짜 run 대신이다. 상세 · 사건 · trace 는 serveRuns 가 답한다 */
export async function listRuns(page, rows) {
  await page.route((url) => url.pathname === '/api/runs', (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { runs: rows, total: rows.length } }) : route.fallback()))
}
