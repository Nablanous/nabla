// Runs 의 run 한 편(D701) - 지도는 아래 글칸이 선 뒤에도 에이전트를 다 담고, 긴 물음은 접혀 답을 가리지 않고, 목록의 첫 줄은 물음이 다 쓴다. run 은 픽스처가 답한다.
import { expect, test } from './nablaTest.js'
import { pickTab } from './frame.js'
import { listRuns, runRow } from './runsFixture.js'
import { QUERY, RECORDS, RUN, broken, finished, serveSessions } from './sessionsFixture.js'

const REVIEWERS = ['Payments reviewer', 'Shipping reviewer', 'Returns reviewer', 'Accessibility reviewer']
const step = (id, title, agent) => ({ id, kind: 'agent', agent_ref: agent, role: { title }, role_prompt: `Act as ${title}` })
const LANES = REVIEWERS.map((title, i) => step(`check${i}`, title, 'code-reviewer'))
/** 하나가 넷에게 나눠 주고 하나가 모은다 - 세로로 긴 그래프라 지도의 상자가 낮아지면 위아래가 먼저 잘린다 */
const TALL = { meta: { id: 'release-crew', name: 'Release crew' }, policy: { max_parallel: 4 },
  graph: { nodes: [step('plan', 'Plan', 'market-researcher'), ...LANES, step('merge', 'Merge', 'page-builder')],
    edges: LANES.flatMap(({ id }) => [{ from: 'plan', to: id }, { from: id, to: 'merge' }]), parallel_groups: [], final_output: 'merge' } }
const LONG = Array.from({ length: 14 }, (_, i) => `Point ${i + 1}: say what is wrong on this page, where it is, and what to change.`).join('\n')
const ANSWER = Array.from({ length: 30 }, (_, i) => `Finding ${i + 1} names a file and a line.`).join('\n\n')

const row = (page) => page.locator(`[data-testid="run-row"][data-run-id="${RUN}"]`)
const shown = (page, id) => page.getByTestId(id).filter({ visible: true })

async function open(page, { size = { width: 1440, height: 900 }, detail = {} } = {}) {
  await page.setViewportSize(size)
  const run = await serveSessions(page, { done: true, events: finished(), detail: { final_output: ANSWER, node_executions: RECORDS, totals: { calls: 5, seconds: 104 }, ...detail } })
  await listRuns(page, [runRow(RUN, { query: run.detail.query, structure_name: 'Feature crew', status: run.detail.status, timestamp: new Date(Date.now() - 36e5).toISOString() })])
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')
  await row(page).getByRole('button').first().click()
  await expect(shown(page, 'run-final-output')).toContainText('Finding 1 names a file')
}

/** 지도의 상자 밖으로 나간 노드들의 이름 */
const outside = (page) => page.locator('.react-flow').filter({ visible: true }).evaluate((canvas) => {
  const box = canvas.getBoundingClientRect()
  return [...canvas.querySelectorAll('.react-flow__node')].filter((node) => {
    const at = node.getBoundingClientRect()
    return at.left < box.left || at.right > box.right || at.top < box.top || at.bottom > box.bottom
  }).map((node) => node.getAttribute('data-id'))
})

for (const width of [1440, 1024]) {
  test(`the map holds every agent above the text of the run, ${width} wide`, async ({ page }) => {
    await open(page, { size: { width, height: 900 }, detail: { structure: TALL } })
    await expect(page.locator('.react-flow__node').filter({ visible: true })).toHaveCount(6)
    await expect.poll(() => outside(page)).toEqual([])
    // 창이 낮아져도 다시 담는다
    await page.setViewportSize({ width, height: 760 })
    await expect.poll(() => outside(page)).toEqual([])
  })
}

test('a long question folds, so the answer starts on the first screen', async ({ page }) => {
  await open(page, { detail: { query: LONG } })
  const question = shown(page, 'run-query')
  await expect(question).toHaveCSS('-webkit-line-clamp', '3')
  const folded = (await question.boundingBox()).height
  await page.getByRole('button', { name: 'Show more' }).click()
  expect((await question.boundingBox()).height).toBeGreaterThan(folded * 3)
  await page.getByRole('button', { name: 'Show less' }).click()
  await expect.poll(async () => (await question.boundingBox()).height).toBe(folded)
})

test('a short question has nothing to unfold', async ({ page }) => {
  await open(page)
  await expect(shown(page, 'run-query')).toHaveText(QUERY)
  await expect(page.getByRole('button', { name: 'Show more' })).toHaveCount(0)
})

test('a running run shows the whole question, not the start its row has', async ({ page }) => {
  const run = await serveSessions(page, { detail: { query: LONG, structure: undefined } })
  await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs: [{ run_id: RUN, structure_name: 'Feature crew', query: LONG.slice(0, 120), elapsed: 96 }] } }))
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')
  const live = page.getByTestId('live-run-row')
  await expect(live).toContainText(LONG.slice(0, 60))
  await live.getByRole('button').first().click()
  await expect(shown(page, 'run-query')).toContainText('Point 14:')
  // 다른 프로그램이 돌리는 run 은 물음을 주지 않는다 - 그때는 줄이 든 앞부분이라도 보인다
  run.detail.query = undefined
  await page.reload()
  await pickTab(page, 'Runs', 'runs')
  await live.getByRole('button').first().click()
  await expect(shown(page, 'run-query')).toHaveText(LONG.slice(0, 120))
})

test('a failed run says why once, above whatever it left', async ({ page }) => {
  const why = 'It ran out of time'
  await page.setViewportSize({ width: 1440, height: 900 })
  const run = await serveSessions(page, { done: true, events: broken(), detail: { status: 'failed', failure: why } })
  await page.goto('/')
  await pickTab(page, 'Runs', 'runs')
  const openRow = () => row(page).getByRole('button').first().click()
  await openRow()
  await expect(shown(page, 'run-failure')).toHaveText(why)
  const [question, reason] = await Promise.all(['run-query', 'run-failure'].map(async (id) => (await shown(page, id).boundingBox()).y))
  expect(reason).toBeGreaterThan(question)
  // 대화로 볼 때는 실패한 에이전트의 차례가 제 까닭을 말한다
  await page.getByTestId('run-view-sessions').click()
  await expect(shown(page, 'session-failure')).toHaveText('The agent stopped before it answered')
  await expect(page.getByTestId('run-failure')).toHaveCount(0)
  await page.getByTestId('run-view-canvas').click()
  await expect(shown(page, 'run-failure')).toBeVisible()
  // 한도에 걸린 run 은 배지가 말한다
  run.detail.usage_limit = { status: 'usage_limited', reason: why }
  await page.reload()
  await pickTab(page, 'Runs', 'runs')
  await openRow()
  await expect(shown(page, 'run-usage-limit')).toBeVisible()
  await expect(page.getByTestId('run-failure')).toHaveCount(0)
})

test('the first line of a row belongs to the question, the second says the team and the time', async ({ page }) => {
  await open(page, { detail: { status: 'stopped' } })
  const [title, meta, trigger] = await Promise.all(['.list-row-title', '.list-row-meta', '[data-list-row-trigger]'].map((css) => row(page).locator(css).boundingBox()))
  expect(title.x + title.width).toBeGreaterThan(trigger.x + trigger.width - 2)
  await expect(row(page).locator('.list-row-meta')).toContainText('Feature crew')
  await expect(row(page).locator('.list-row-meta')).toContainText('Stopped')
  const when = await row(page).getByTestId('run-row-when').boundingBox()
  expect(when.y).toBeGreaterThanOrEqual(title.y + title.height - 1)
  expect(when.x + when.width).toBeGreaterThan(meta.x + meta.width - 2)
})

test('the timeline says the whole name of an agent when it has the room', async ({ page }) => {
  await open(page)
  const cut = () => shown(page, 'run-timeline').evaluate((box) => [...box.querySelectorAll('.truncate.text-mut')].filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent))
  await expect(shown(page, 'run-timeline')).toBeVisible()
  expect(await cut()).toEqual([])
})
