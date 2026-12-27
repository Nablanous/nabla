// 에이전트 미터(ux12-traycer-extras) - 일하는 에이전트와 기다리는 에이전트의 수는 레일의 Agent Hub 항목이 말한다(app-frame AF2): 일하는 에이전트가 있는 동안의 도는 호(D769 -
// 기다림의 수는 Needs you 와 Inbox 가 센다)와, 툴팁 둘째 줄과 같은 글을 든 숨은 설명(`aria-describedby`). 접근 이름은 숫자가 섞이지 않은 `Agent Hub` 그대로다.
//
// `/api/runs/active` 만 스텁한다. 수는 활동의 에이전트 id 수이고 로스터와 무관하다. Run 을 누르지 않는다.
// ⚠️ 이 확인들은 "로스터가 읽혔다" 는 기다림(`expectRosterLoaded`)으로 바꾸지 않는다 - 활동(`/api/runs/active`)을 읽는 쪽이다.
import { test, expect } from './nablaTest.js'
import { railItem } from './frame.js'

const run = (nodes, busy = []) => ({
  run_id: 'am-1', structure_id: 'am', structure_name: 'Meter', mode: 'org', query: 'q', calls: 1, elapsed: 3,
  active_nodes: [], busy_agents: busy, agents: [], done_nodes: 0, total_nodes: Object.keys(nodes).length, says: [],
  nodes, waiting: Object.entries(nodes).filter(([, st]) => st.state === 'waiting').map(([n]) => n),
})

const stub = (page, runs) => page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs } }))
const hub = (page) => railItem(page, 'Agent Hub')
const tip = (page) => page.getByTestId('rail-tooltip')
const arc = (page) => hub(page).getByTestId('rail-dot')

test.describe('Agent meter', () => {
  test('the Agent Hub item says how many agents work and wait, in its tooltip and its description, and keeps its name', async ({ page }) => {
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    await stub(page, [run({
      a: { state: 'running', agent_id: 'am-x1' }, b: { state: 'running', agent_id: 'am-x2' }, c: { state: 'waiting', agent_id: 'am-x3' },
    })])
    await page.goto('/')
    // 표지의 뜻 뒤에 미터 글이 이어진다 - 숨은 설명(= 접근 이름이 아닌 `aria-describedby`)과 툴팁 둘째 줄이 같은 글이다
    await expect(hub(page)).toHaveAccessibleDescription('A run is waiting for your approval · 2 working, 1 waiting for you')
    await expect(hub(page)).toHaveAccessibleName('Agent Hub')                     // 표지는 이름에 섞이지 않는다
    await expect(arc(page)).toHaveAttribute('data-dot', 'live')                  // 하나가 기다려도 둘은 일한다
    await expect(hub(page).getByTestId('tab-badge')).toHaveCount(0)              // 기다림의 수는 Needs you 의 것이다
    await hub(page).hover()
    await expect(tip(page)).toContainText('Agent Hub')
    await expect(tip(page)).toContainText('2 working, 1 waiting for you')
    expect(errors).toEqual([])
  })

  test('more than four working agents are counted in full, also when only busy_agents carry them', async ({ page }) => {
    await stub(page, [run({}, ['m1', 'm2', 'm3', 'm4', 'm5', 'm6'])])           // 노드 없이 `busy_agents` 만 실린 run
    await page.goto('/')
    await expect(hub(page)).toHaveAccessibleDescription('A run is in progress · 6 working')
    await expect(arc(page)).toHaveAttribute('data-dot', 'live')
    await hub(page).hover()
    await expect(tip(page)).toContainText('6 working')
  })

  test('an agent that waits in one node and runs in another counts as waiting once', async ({ page }) => {
    await stub(page, [run({ a: { state: 'running', agent_id: 'am-y' }, b: { state: 'waiting', agent_id: 'am-y' } })])
    await page.goto('/')
    await expect(hub(page)).toHaveAccessibleDescription('A run is waiting for your approval · 1 waiting for you')
    await expect(hub(page)).not.toHaveAccessibleDescription(/working/)           // 일하는 쪽에서 빠졌다
  })

  test('no activity shows no second line and no mark', async ({ page }) => {
    await stub(page, [])
    const read = page.waitForResponse('**/api/runs/active')
    await page.goto('/')
    await read
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))   // 읽은 활동이 그려진 뒤
    await expect(hub(page)).toBeVisible()
    await expect(hub(page)).not.toHaveAttribute('aria-describedby', /.+/)
    await expect(arc(page)).toHaveCount(0)
    await expect(hub(page).getByTestId('tab-badge')).toHaveCount(0)
    await hub(page).hover()
    await expect(tip(page)).toHaveText('Agent Hub')                              // 첫 줄만 있다
  })

  test('reduced motion keeps the arc and stops it, and a run that only waits has none', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    let runs = [run({ a: { state: 'running', agent_id: 'am-z1' } })]
    await page.route('**/api/runs/active', (route) => route.fulfill({ json: { runs } }))
    await page.goto('/')
    const shape = arc(page).locator('.running-arc')
    await expect(shape).toBeVisible()
    expect(await shape.evaluate((el) => getComputedStyle(el).animationName)).toBe('none')
    runs = [run({ b: { state: 'waiting', agent_id: 'am-z2' } })]
    await page.reload()
    await expect(hub(page)).toHaveAccessibleDescription('A run is waiting for your approval · 1 waiting for you')
    await expect(arc(page)).toHaveCount(0)
  })
})
