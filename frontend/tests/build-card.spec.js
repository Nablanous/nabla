// D143 — Build 홈의 팀 카드에는 설명 아래 키워드 칩이 없다. D524 부터 카드는 얼굴 묶음과 이름뿐이고, 노드 수 · 설명 · 실행 통계 · 동작은
// 카드가 여는 조직도 창이 든다(D631 - 그것들을 들던 목록 보기의 줄을 걷었다) - 키워드 칩이 없다는 규칙은 그 창의 머리에 그대로다.
// task_tags 는 데이터로 남고(Team settings › Advanced › Tags), 복합 노드(팀을 품은 Nested)는 칩이 아니라 노드 수 줄의 툴팁이 말한다
// (키보드·화면 낭독기에는 여는 버튼의 설명으로). 패턴 블록(Pattern 표시)과 Templates 서랍은 출하 프리셋과 함께 걷혔다(2026-10-11) —
// 서버가 그런 노드가 든 팀의 저장을 거절하므로 카드 시험에서도 뺐다. 옛 팀의 패턴 노드는 legacy-pattern-node.spec.js 가 잰다.
// 상주 인스턴스(:5173 → :8000)에서도, 격리 인스턴스에서도 돈다 · Run 은 누르지 않는다(과금 0). 만든 팀은 finally 에서 지운다.
import { test, expect } from './nablaTest.js'
import { removeTeam } from './cleanup.js'
import { openAgentTeams } from './agentHub.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

const uid = () => Math.random().toString(36).slice(2, 8)
const team = (id, name, node, tags = []) => ({
  meta: { id, name, version: 1, status: 'draft', task_tags: tags, description: 'Card fixture — deleted by the spec' },
  graph: { nodes: [{ ...node, position: { x: 80, y: 120 } }], edges: [], parallel_groups: [], final_output: node.id },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
})
const AGENT = { id: 'one', agent_ref: 'claude', role_prompt: 'answer' }

async function openCards(page) {
  await page.goto('/')
  await openAgentTeams(page)
  await expect(page.getByTestId('team-list')).toBeVisible()
}

test('a team row and its detail keep keywords out of the presentation', async ({ page, request }) => {
  const id = 'd143_card_' + uid()
  const name = `D143 card ${id}`
  const made = await request.post(`${API}/api/structures`, { data: team(id, name, AGENT, ['zzkeyword', 'yykeyword']) })
  expect(made.ok()).toBeTruthy()
  try {
    await openCards(page)
    const card = page.getByTestId('team-row').filter({ hasText: name })
    await expect(card).toBeVisible({ timeout: 10000 })
    await expect(card.getByTestId('team-open')).toHaveAttribute('title', /1 agent · Workflow/)   // 카드의 메타는 툴팁이다(D708)
    await expect(card).not.toContainText('zzkeyword')
    await card.getByTestId('team-open').click()
    const detail = page.getByTestId('team-detail')
    await expect(detail).toContainText('Card fixture')
    await expect(detail).not.toContainText('zzkeyword')
    // 태그 데이터는 그대로 남았다 — 지운 것은 그림뿐이다
    const saved = await (await request.get(`${API}/api/structures/${id}`)).json()
    expect(saved.meta.task_tags).toEqual(['zzkeyword', 'yykeyword'])
  } finally {
    await removeTeam(request, id)
  }
})

test('a nested workflow shows its nested team in the member list', async ({ page, request }) => {
  const inner = 'd143_inner_' + uid()
  const nested = 'd143_nested_' + uid()
  const names = { inner: `D143 inner ${inner}`, nested: `D143 nested ${nested}` }
  const docs = [
    team(inner, names.inner, AGENT),
    team(nested, names.nested, { id: 'sub', kind: 'org', org_ref: inner }),
  ]
  try {
    for (const doc of docs) {
      const made = await request.post(`${API}/api/structures`, { data: doc })
      expect(made.ok(), `saving ${doc.meta.id}`).toBeTruthy()
    }
    await openCards(page)
    const row = page.locator('[data-team-id="' + nested + '"]')
    await expect(row.getByTestId('team-open')).toHaveAttribute('title', /1 agent · Workflow/)   // 카드의 메타는 툴팁이다 - 팀을 품은 노드도 한 자리다
    await expect(row.getByText('Workflow', { exact: true })).toHaveCount(0)
    await row.getByTestId('team-open').click()
    await expect(page.getByTestId('team-members')).toContainText('Nested team')
  } finally {
    for (const id of [nested, inner]) await removeTeam(request, id)
  }
})
