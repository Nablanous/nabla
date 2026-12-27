import { openStudioTeam } from './studio.js'
// 결정론 노드(D132, 2026-09-28) — 모델이 아니라 코드가 도는 노드를 Build 에서 넣고 고친다.
//   · Node 메뉴의 Functions 절에서 넣으면 `+` 를 누른 노드가 첫 입력이 된다. 타일은 함수 이름을 캡션으로 든다.
//   · 인스펙터는 함수와 그 함수가 읽는 인자만 그린다 — 모델·역할 지시 칸이 없다.
//   · 함수를 바꾸면 새 함수가 읽지 않는 인자는 걷힌다(남기면 저장이 거절된다).
// 팀을 저장·편집만 하고 Run 은 누르지 않는다 — 상주(:5173 → :8000)에서도 격리 인스턴스에서도 돈다.
import { test, expect } from './nablaTest.js'
import { openAgentTeams } from './agentHub.js'
import { TIPS } from '../src/lib/inspectorTips.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

const team = (id, nodes, edges = []) => ({
  meta: { id, name: `Fn ${id}`, version: 1, status: 'draft' },
  graph: { nodes, edges, parallel_groups: [], final_output: nodes[nodes.length - 1].id },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})

const solver = (id, title, x, y = 120) => ({
  id, agent_ref: 'claude', role_prompt: 'solve', role: { title },
  output_contract: 'structured_json', output_schema: { answer: 'str', work: 'str' }, position: { x, y },
})

async function openTeam(page, name) {
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, { label: name })
}

async function save(page) {
  const done = page.waitForResponse((r) => r.url().endsWith('/api/structures') && r.request().method() === 'POST', { timeout: 10000 })
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  return done
}

test.describe('D132 function node', () => {
  test('a function node goes in from the Node menu, reads the node it was added after, and saves', async ({ page, request }) => {
    const id = 'fnadd_' + Math.random().toString(36).slice(2, 8)
    const mk = await request.post(`${API}/api/structures`, { data: team(id, [solver('a', 'Solver', 80)]) })
    expect(mk.ok()).toBeTruthy()
    try {
      await openTeam(page, `Fn ${id}`)
      const tileA = page.locator('.react-flow__node').filter({ hasText: 'Solver' }).first()
      await expect(tileA).toBeVisible({ timeout: 10000 })
      await tileA.hover()                                          // `+` 는 손이 올 때만 선다(D552)
      await tileA.getByTestId('add-from-handle').click()
      const menu = page.getByRole('dialog', { name: 'Add node' })
      await expect(menu.getByText('Functions', { exact: true })).toBeVisible()
      await menu.getByRole('button', { name: /^Vote/ }).click()

      await expect(page.locator('.react-flow__node')).toHaveCount(2)
      await expect(page.locator('.react-flow__edge')).toHaveCount(1)
      // 타일의 캡션은 함수 이름과 읽는 필드다 — 모델 로고 자리에 빈 타일이 서지 않는다
      const tileFn = page.locator('.react-flow__node').filter({ hasText: 'Vote · answer' }).first()
      await expect(tileFn).toBeVisible()
      await expect(tileFn.locator('.node-unassigned')).toHaveCount(0)

      const panel = page.getByTestId('function-panel')
      await expect(panel.getByText('Function node', { exact: true })).toBeVisible()
      // "코드이고 모델이 아니다" 는 늘 서 있는 글이 아니라 종류 이름 옆 ⓘ 안에 있다
      await expect(panel.getByText(/Code, not a model/)).toHaveCount(0)
      await panel.getByRole('button', { name: 'About Function node', exact: true }).click()
      await expect(page.getByTestId('info-tip-card')).toHaveText(TIPS['node.function_kind'])
      await page.keyboard.press('Escape')
      await expect(panel.getByTestId('function-sources')).toHaveText('Solver')              // 읽는 노드는 역할 제목으로 보인다
      await expect(panel.getByPlaceholder('answer')).toHaveValue('answer')
      // 모델 노드의 칸은 없다
      await expect(panel.getByText(/^Role file/)).toHaveCount(0)
      await expect(panel.getByText(/^Permission/)).toHaveCount(0)

      await panel.getByPlaceholder('majority').fill('1')
      const res = await save(page)
      expect(res.ok()).toBeTruthy()
      const got = await (await request.get(`${API}/api/structures/${id}`)).json()
      const added = got.graph.nodes.find((n) => n.id !== 'a')
      expect(added.kind).toBe('function')
      expect(added.function).toEqual({ name: 'vote', field: 'answer', quorum: 1 })
      expect(added.role).toEqual({ title: 'Vote' })
      expect(Object.keys(added).sort()).toEqual(['function', 'id', 'kind', 'position', 'role'])
      expect(got.graph.edges).toEqual([{ from: 'a', to: added.id, transfer: { mode: 'relay', payload: 'full' } }])
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })

  test('switching the function keeps only the arguments the new one reads', async ({ page, request }) => {
    const id = 'fnswap_' + Math.random().toString(36).slice(2, 8)
    const nodes = [solver('gen_a', 'Gen A', 80, 60), solver('judge', 'Judge', 80, 320),
      { id: 'out', kind: 'function', role: { title: 'Out' }, function: { name: 'vote', field: 'answer', quorum: 2 }, position: { x: 400, y: 120 } }]
    const edges = ['gen_a', 'judge'].map((from) => ({ from, to: 'out', transfer: { mode: 'relay', payload: 'full' } }))
    const mk = await request.post(`${API}/api/structures`, { data: team(id, nodes, edges) })
    expect(mk.ok()).toBeTruthy()
    try {
      await openTeam(page, `Fn ${id}`)
      const tile = page.locator('.react-flow__node').filter({ hasText: 'Out' }).first()
      await expect(tile).toBeVisible({ timeout: 10000 })
      await tile.click()
      const panel = page.getByTestId('function-panel')
      await expect(panel.getByTestId('function-sources')).toHaveText('Gen A · Judge')
      // Vote → Pick: 판정자는 들어오는 노드 가운데서 고르고(역할 제목으로 보이고 값은 노드 id), quorum 은 걷힌다
      await panel.locator('select').first().selectOption('pick')
      const judge = panel.locator('select').nth(1)
      await expect(judge).toHaveValue('judge')
      await expect(judge.locator('option')).toHaveText(['Gen A', 'Judge'])
      await expect(panel.getByPlaceholder('majority')).toHaveCount(0)
      const res = await save(page)
      expect(res.ok()).toBeTruthy()
      let got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.nodes.find((n) => n.id === 'out').function).toEqual({ name: 'pick', selector: 'judge', field: 'answer' })

      // 판정 노드의 이름을 바꾸면 그것을 가리키는 selector 도 따라온다
      await page.locator('.react-flow__node').filter({ hasText: 'Judge' }).first().click()
      await page.getByTestId('inspector').getByRole('button', { name: /^Advanced/ }).click()
      const name = page.getByTestId('inspector').getByRole('textbox', { name: 'Node ID', exact: true })
      await name.fill('referee')
      await name.press('Enter')
      expect((await save(page)).ok()).toBeTruthy()
      got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.nodes.find((n) => n.id === 'out').function.selector).toBe('referee')
      expect(got.graph.edges.map((e) => e.from).sort()).toEqual(['gen_a', 'referee'])

      // Pick → Join: 읽는 인자가 없다 — 선언은 이름 하나로 줄어든다
      await page.locator('.react-flow__node').filter({ hasText: 'Out' }).first().click()
      await panel.locator('select').first().selectOption('concat')
      await panel.getByLabel('Put the node name above each part').check()
      expect((await save(page)).ok()).toBeTruthy()
      got = await (await request.get(`${API}/api/structures/${id}`)).json()
      expect(got.graph.nodes.find((n) => n.id === 'out').function).toEqual({ name: 'concat', labels: true })
    } finally {
      await request.delete(`${API}/api/structures/${id}`).catch(() => {})
    }
  })
})
