import { openStudioTeam } from './studio.js'
// 옛 팀의 패턴 노드(kind: method) — 패턴 블록과 출하 프리셋은 2026-10-11 에 걷혔다. 옛 데이터 뿌리에 남은 팀을 열면 그 노드는 고칠 칸
// 없이 읽기 전용 안내와 지우기만 보이고, 검증은 그 노드마다 오류 한 줄(`Node '<id>': pattern blocks were removed — …`)을 낸다 — 스키마
// 잡음 없이, 캔버스가 그 머리(`Node '<id>'`)로 노드를 짚는다. 지우면 최종 노드가 남은 사슬 끝으로 옮겨 가고 오류가 사라진다.
// 팀 목록 · 팀 문서는 route 로 심고 저장은 하지 않는다(저장 요청이 오면 가짜가 거절하고 센다) — 검증 요청만 실제 서버로 간다(읽기 전용).
// 그래서 어느 인스턴스에서도 돈다. 검증 문장은 서버의 것이라 이 레포의 backend 로 띄운 인스턴스여야 한다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR } from './selectors.js'
import { openAgentTeams } from './agentHub.js'

const ID = 'legacy_pattern_fixture'
const TEAM = {
  meta: { id: ID, name: 'Legacy pattern fixture', version: 1, status: 'draft' },
  graph: {
    nodes: [
      { id: 'a', agent_ref: 'claude', role_prompt: 'answer', role: { title: 'Writer' }, position: { x: 40, y: 40 } },
      { id: 'blk', kind: 'method', method_id: 'debate', params: {}, position: { x: 260, y: 40 } },
    ],
    edges: [{ from: 'a', to: 'blk', transfer: { mode: 'relay', payload: 'full' } }],
    parallel_groups: [],
    final_output: 'blk',
  },
  policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
}
const vis = (loc) => loc.filter({ visible: true })

test('a pattern node in an old team is read-only, the validator names it once, and the header Delete removes it', async ({ page }) => {
  let writes = 0
  await page.route((url) => url.pathname === '/api/structures', (route) => {
    if (route.request().method() !== 'GET') { writes += 1; return route.fulfill({ status: 409, json: { detail: 'Not saved by this fixture' } }) }
    return route.fulfill({ json: [{ meta: TEAM.meta, source: 'saved', graph: TEAM.graph }] })
  })
  await page.route((url) => url.pathname === `/api/structures/${ID}`, (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: TEAM })
    : route.fulfill({ status: 409, json: { detail: 'Not changed by this fixture' } })))
  await page.goto('/')
  await openAgentTeams(page)
  await openStudioTeam(page, ID)
  await expect(vis(page.locator('.react-flow__node'))).toHaveCount(2)
  const tile = vis(page.locator('.react-flow__node[data-id="blk"]'))
  await expect(tile.locator('[title^="Pattern node"]')).toHaveCount(1)

  // 검증 — 옛 패턴 노드 하나에 오류 한 줄, 캔버스는 그 노드에 오류 배지를 단다
  const issues = page.getByTestId('issues-button')
  await expect(issues).toBeVisible({ timeout: 10000 })
  await expect(issues).toHaveAccessibleName('1 error')
  await issues.click()
  const list = page.getByTestId('issues-list')
  await expect(list.getByRole('listitem')).toHaveCount(1)
  await expect(list).toContainText("Node 'blk': pattern blocks were removed — replace this node with agent nodes")
  await expect(tile.locator('[title^="Validation error"]')).toHaveCount(1)
  await page.keyboard.press('Escape')                // 목록은 팝오버다 - 닫아야 캔버스를 누를 수 있다
  await expect(list).toHaveCount(0)

  // 인스펙터 — 고칠 칸 없이 안내와 지우기
  await tile.click()
  const insp = page.locator(INSPECTOR)
  const panel = insp.getByTestId('legacy-pattern-node')
  await expect(panel).toContainText('Pattern nodes are no longer supported.')
  await expect(insp.locator('input, textarea, select')).toHaveCount(0)
  // 지우기는 머리의 휴지통 하나다 - 안내 상자에 같은 동작의 단추를 또 두지 않는다
  await expect(panel.getByRole('button', { name: 'Delete this node' })).toHaveCount(0)
  await panel.getByRole('button', { name: 'Delete node (with edges)', exact: true }).click()
  // 엣지와 최종 노드에 걸린 노드라 한 번 묻는다
  await page.getByTestId('ask-box').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(vis(page.locator('.react-flow__node'))).toHaveCount(1)
  await expect(vis(page.locator('.react-flow__node[data-id="a"] [data-testid="node-final"]'))).toHaveCount(1)
  await expect(issues).toHaveCount(0, { timeout: 10000 })            // 문제가 없으면 검증 표시는 서지 않는다
  expect(writes).toBe(0)
})
