// 노드 대화(S11 node-chat, 2026-09-08) — run 이 끝난 뒤 노드 패널의 `Talk to this agent` 에서 물으면 답이 온다.
// mock 인스턴스에서만 돈다(Run 을 누른다). mock 어댑터는 재개를 못 하므로
// 서버는 `context` 모드(역할 + 마지막 교환을 맥락으로 붙인 새 호출)로 답하고 화면은 `from the record` 표시를 단다.
// run 이 없는 Build 의 `Ask with this role` 은 노드 하나 run 이다(D651 3단계 - `POST /api/runs` 의 `agent`) - 서버가 그 몸을 정말 받는지(모르는 칸은 422)
// mock 인스턴스에서 잰다. 그 시험은 제 팀(노드 하나, 읽기 전용)를 지어 쓰고 지운다 - 같은 인스턴스의 다른 스펙이 승인 정책을 바꿔도 사람을 기다리지 않게.
import { test, expect } from './nablaTest.js'
import { authHeaders } from './auth.js'
import { removeTeam } from './cleanup.js'
import { openStudioTeam } from './studio.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const MOCK = process.env.NABLA_MOCK_E2E === '1'
const TEAM = 'smoke_team'

test.describe('node chat — ask a node about its work after the run (mock backend)', () => {
  test.skip(!MOCK, 'Presses Run — needs the NABLA_MOCK=1 backend. Set NABLA_MOCK_E2E=1 with NABLA_BASE_URL / NABLA_API_URL pointing at it.')

  test('after the run, the node panel answers from the recorded exchange and logs a node_chat event', async ({ page, request }) => {
    await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
    await page.goto('/')
    await openAgentTeams(page)
    await openStudioTeam(page, TEAM)
    await expect(page.locator('.react-flow__node')).toHaveCount(3, { timeout: 10000 })

    await page.getByTestId('studio-run').click()
    const sheet = page.getByTestId('run-sheet')
    await sheet.getByPlaceholder('Describe the task for this team').fill('smoke: each role says one sentence')
    const created = page.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST', { timeout: 15000 })
    await sheet.getByRole('button', { name: 'Run', exact: true }).click()
    const { run_id: runId } = await (await created).json()
    await expect(page.getByTestId('run-status')).toHaveText(/Completed/, { timeout: 60000 })

    // 터미널로 도는 단계가 있으면 대화 보기가 스스로 열려 있다(S10 → D790) — 타일을 누르려면 Canvas 로 돌아온다
    await page.getByTestId('run-view-canvas').click()
    await page.locator('.react-flow__node').filter({ hasText: /Implementer/ }).first().click()
    const inspector = page.locator(INSPECTOR)
    await expect(inspector.getByTestId('live-section')).toBeVisible()
    const talk = inspector.getByTestId('node-talk')
    await talk.getByTestId('node-talk-input').fill('What did you do?')
    const answered = page.waitForResponse((r) => r.url().includes('/nodes/implementer/chat') && r.request().method() === 'POST', { timeout: 30000 })
    await talk.getByTestId('node-talk-send').click()
    const res = await (await answered).json()
    expect(res.mode).toBe('context')
    expect(res.ok).toBe(true)
    await expect(talk.getByTestId('node-talk-item').last()).toContainText(/prose answer/)
    await expect(talk.getByTestId('node-talk-item').last()).toContainText('from the record')

    // 이벤트 로그에 남았다 — 다시 열면 스냅샷에 든다
    const evs = await (await request.get(`${API}/api/runs/${runId}/events`)).json()
    const chat = (evs.events || []).filter((e) => e.event === 'node_chat')
    expect(chat.length).toBe(1)
    expect(chat[0].node).toBe('implementer')
    expect(chat[0].message).toBe('What did you do?')

    // 접수 응답은 전달 완료로 표시하지 않는다. 실제 에이전트를 띄우지 않고 같은 패널의 분기를 재현한다.
    await page.route(`**/api/runs/${runId}/nodes/implementer/chat`, (route) => route.fulfill({
      json: { ok: true, mode: 'typed', delivery: 'hook_queued', feedback_id: 'synthetic-feedback',
        answer: null, ts: '2026-10-25T00:00:00Z' },
    }))
    await talk.getByTestId('node-talk-input').fill('Check the pending feedback')
    await talk.getByTestId('node-talk-send').click()
    await expect(talk.getByTestId('node-talk-item').last()).toContainText('feedback queued — see the terminal')
    await expect(talk.getByTestId('node-talk-item').last()).not.toContainText('typed — see the terminal')
  })

  test("before a run, Ask with this role starts a one-agent run with the node's role and shows its answer", async ({ page, request }) => {
    const id = `ask_role_${Date.now()}`
    const node = { id: 'writer', kind: 'agent', agent_ref: 'claude', role: { title: 'Release writer' }, role_prompt: 'Write the release note.', permission: 'plan' }
    const team = { meta: { id, name: 'Ask with this role', version: 1, status: 'draft' },
      graph: { nodes: [node], edges: [], parallel_groups: [], final_output: 'writer' }, policy: { max_parallel: 1 } }
    const saved = await request.post(`${API}/api/structures`, { data: team, headers: authHeaders() })
    expect(saved.ok(), await saved.text()).toBe(true)
    try {
      await page.addInitScript(() => { try { for (const k of ['nabla.workspace', 'nabla.chat.workspace', 'nabla.run.workspace']) localStorage.removeItem(k) } catch {} })
      await page.goto('/')
      await openAgentTeams(page)
      await openStudioTeam(page, id)
      await page.locator('.react-flow__node').filter({ hasText: /Release writer/ }).first().click()
      const inspector = page.locator(INSPECTOR)
      await inspector.getByRole('button', { name: 'Talk to this agent', exact: true }).click()
      const talk = inspector.getByTestId('node-talk')
      await talk.getByTestId('node-talk-input').fill('Say what you would write first')
      const created = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/runs' && r.request().method() === 'POST', { timeout: 15000 })
      await talk.getByTestId('node-talk-send').click()
      const response = await created
      expect(response.status(), await response.text()).toBe(200)
      // 노드의 칸은 `agent` 에, run 의 칸(권한)은 몸에 - 옛 채팅 턴의 `agent_id` 는 없다
      expect(response.request().postDataJSON()).toEqual({ query: 'Say what you would write first',
        agent: { id: 'claude', role_prompt: node.role_prompt }, permission: 'plan' })
      const { run_id: runId, agent_id: agentId } = await response.json()
      expect(agentId).toBe('claude')
      await expect(talk.getByTestId('node-talk-item').last()).toContainText(/prose answer/, { timeout: 30000 })
      const run = await (await request.get(`${API}/api/runs/${runId}`)).json()
      expect(run.status).toBe('completed')
      expect(run.structure.graph.nodes).toHaveLength(1)
      expect(run.structure.graph.nodes[0].role_prompt).toBe(node.role_prompt)
    } finally { await removeTeam(request, id) }
  })
})
