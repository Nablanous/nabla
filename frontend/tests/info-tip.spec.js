import { setTimeout as delay } from 'node:timers/promises'
import { openTeamSettings, studioRoot } from './studio.js'
// ux01-foundation(2026-10-01) — 발판: 셀렉터용 testid 셋과 공용 ⓘ 툴팁(InfoTip). Run 을 누르지 않는다.
// 자리는 Build › `⋯ › Team settings…`(팀 설정)의 `How it runs` 옆 ⓘ 다(패널에는 다른 ⓘ 도 있어 이름으로 이 하나를 짚는다. D750 전에는 `Final output node` 의 것이었는데 라벨과 같은 말이라 걷혔다). 스펙은 열기 · 닫기 · 배치 · 접근성과 Esc 계약을 잠근다.
// 포인터가 트리거와 카드 사이를 건너는 시험은 실제 속도로 움직여 열기 · 닫기 지연을 잰다(design §4.1).
// ⚠️ Esc 계약: 열린 툴팁의 Esc 는 useEscape 스택(window capture)이 받아 window bubble 리스너 — Chat 의 실행 중지와
// 캔버스의 선택 해제(StructureEditor)가 사는 단계 — 에 닿지 않고, 닫힌 뒤의 Esc 는 닿는다. 도는 Chat 턴에서 ⓘ 를 닫아도
// run 이 계속되는 검사는 Chat 에 진짜 ⓘ 가 생기는 ux03 의 acceptance 다.
// 팀은 API 로 만들고 `removeTeam` 으로 지운다 — 격리 인스턴스(NABLA_API_URL)에서 돌린다.
import { test, expect } from './nablaTest.js'
import { INSPECTOR, SIDEBAR_FOOTER } from './selectors.js'
import { removeTeam } from './cleanup.js'
import { openAgentTeams, openStudio } from './agentHub.js'
import { signedIn } from './frame.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const TIP_TEXT = 'Workflow runs the graph you drew. In Dynamic a conductor picks agents each round. Swarm splits the work and gives every agent a share.'

// 팀 하나를 만들어 Build 에서 열고 팀 설정까지 간 뒤 fn 을 돈다. 끝나면 팀을 지운다.
async function withTeamSettings(page, request, fn, { settle = true } = {}) {
  const id = 'tip_' + Math.random().toString(36).slice(2, 8)
  const name = `Tip ${id}`
  const team = {
    meta: { id, name, version: 1, status: 'draft' },
    graph: {
      nodes: [
        { id: 'a', agent_ref: 'claude', role_prompt: 'first' },
        { id: 'b', agent_ref: 'claude', role_prompt: 'second' },
      ],
      edges: [{ from: 'a', to: 'b', transfer: { mode: 'relay', payload: 'full' } }],
      parallel_groups: [],
      final_output: 'b',
    },
    policy: { max_parallel: 1, on_node_failure: 'abort', retry_per_node: 0 },
  }
  const mk = await request.post(`${API}/api/structures`, { data: team })
  expect(mk.ok()).toBeTruthy()
  try {
    await page.clock.install()
    await page.goto('/')
    await openAgentTeams(page)
    await openStudio(page)
    await studioRoot(page).getByTestId(`workflow-row-${id}`).click()
    await openTeamSettings(page)
    await expect(page.locator(INSPECTOR).getByText('Team settings')).toBeVisible()
    if (settle) await settled(page)
    await fn()
  } finally {
    await removeTeam(request, id)
  }
}

// 패널이 열린 뒤 ~0.5초에 트리거가 몇 px 내려온다(실측 6.5px, 비동기로 뭔가 채워진다) — 좌표를 재기 전에 0.8초 동안 같은 자리에 선 것을 본다
async function settled(page) {
  const probe = trigger(page)
  let last = null
  let same = 0
  await expect.poll(async () => {
    const b = await probe.boundingBox()
    const key = b && b.x + ',' + b.y
    same = key && key === last ? same + 1 : 0
    last = key
    return same
  }, { intervals: [100], timeout: 6000 }).toBeGreaterThanOrEqual(8)
}

// 팀 설정에는 ⓘ 가 여럿이다(How it runs · Working folder · Parallel groups …) - 이 스펙이 재는 것은 How it runs 의 것 하나다
const trigger = (page) => page.locator(INSPECTOR).getByRole('button', { name: 'About How it runs', exact: true })
const tipCard = (page) => page.getByTestId('info-tip-card')

// 트리거까지는 여러 mousemove 로 이동하고, 열린 카드를 건너는 속도는 아래 walk 로 잰다.
const glide = (page, x, y) => page.mouse.move(x, y, { steps: 12 })
// 커서를 속도로 묶어 옮긴다 — 단계 수는 거리 / (speed × 0.016) 이고 i 번째 단계의 move 는 시작 뒤 i × 16ms 에 닿게 남는 시간만 기다린다.
// (move 의 왕복 지연을 더한 채 16ms 를 또 기다리면 실제 속도가 190px/s 쯤으로 떨어져 시험이 구현 대신 도우미를 잰다.)
async function walk(page, from, to, speed = 300) {
  const n = Math.max(1, Math.ceil(Math.hypot(to.x - from.x, to.y - from.y) / (speed * 0.016)))
  const t0 = Date.now()
  for (let i = 1; i <= n; i++) {
    await page.mouse.move(from.x + ((to.x - from.x) * i) / n, from.y + ((to.y - from.y) * i) / n)
    const rest = i * 16 - (Date.now() - t0)
    if (rest > 0) await delay(rest)
  }
}
const center = (b) => ({ x: b.x + b.width / 2, y: b.y + b.height / 2 })

test('the foundation test ids exist: inspector and sidebar-footer', async ({ page, request }) => {
  await signedIn(page)                                               // 아래 묶음의 Account 단추를 잰다 - 얼굴은 누가 로그인했을 때만 선다(D710)
  await page.goto('/')
  await expect(page.locator(SIDEBAR_FOOTER)).toBeVisible()
  await expect(page.locator(SIDEBAR_FOOTER).getByRole('button', { name: 'Account', exact: true })).toBeVisible()
  await withTeamSettings(page, request, async () => {
    await expect(page.locator(INSPECTOR)).toHaveCount(1)
    await expect(page.locator(INSPECTOR)).toBeVisible()
  })
})

test('hovering the info button next to How it runs shows the tip right below it, covering the trigger horizontally, inside the viewport', async ({ page, request }, testInfo) => {
  await withTeamSettings(page, request, async () => {
    await page.mouse.move(1, 1)
    await expect(tipCard(page)).toHaveCount(0)
    const trig = await trigger(page).boundingBox()
    const c = center(trig)
    await glide(page, c.x, c.y)
    const tip = tipCard(page)
    await expect(tip).toBeVisible()
    await expect(tip).toHaveText(TIP_TEXT)

    const vp = page.viewportSize()
    const box = await tip.boundingBox()
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.y).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(vp.width)
    expect(box.y + box.height).toBeLessThanOrEqual(vp.height)
    // 트리거 바로 아래 또는 위 — 세로 간격 8px 이하, 가로 범위가 트리거를 품는다(건널 빈 거리가 없다)
    const gap = box.y >= trig.y + trig.height ? box.y - (trig.y + trig.height) : trig.y - (box.y + box.height)
    expect(gap).toBeGreaterThanOrEqual(0)
    expect(gap).toBeLessThanOrEqual(8)
    expect(box.x).toBeLessThanOrEqual(trig.x)
    expect(box.x + box.width).toBeGreaterThanOrEqual(trig.x + trig.width)
    await page.screenshot({ path: testInfo.outputPath('info-tip-how-it-runs.png') })
  })
})

test('the trigger is named About How it runs and is described by the tip only while it is open', async ({ page, request }) => {
  await withTeamSettings(page, request, async () => {
    const button = trigger(page)
    await expect(button).toHaveAccessibleName('About How it runs')
    await expect(button).not.toHaveAttribute('aria-describedby', /.+/)
    await page.mouse.move(1, 1)
    await button.focus()
    const tip = tipCard(page)
    await expect(tip).toBeVisible()
    await expect(tip).toHaveAttribute('role', 'tooltip')
    await expect(button).toHaveAttribute('aria-describedby', await tip.getAttribute('id'))
    await page.locator(INSPECTOR).getByText('Team settings').click()   // 포커스가 body 로 빠진다 — blur
    await expect(tip).toBeHidden()
    await expect(button).not.toHaveAttribute('aria-describedby', /.+/)
  })
})

test('keyboard focus opens the tip, it stays open after the pointer leaves, and blur closes it', async ({ page, request }) => {
  await withTeamSettings(page, request, async () => {
    const button = trigger(page)
    const tip = tipCard(page)
    await page.mouse.move(1, 1)
    await button.focus()
    await expect(tip).toBeVisible()
    await button.hover()
    await page.mouse.move(1, 1)
    await page.clock.runFor(400) // 닫기 지연을 넘겨도 포커스로 남는다.
    await expect(tip).toBeVisible()
    await page.keyboard.press('Tab')  // 포커스가 다음 칸으로 — blur
    await expect(tip).toBeHidden()
  })
})

test('the pointer can walk from the trigger onto the tip at 300px/s without closing it', async ({ page, request }) => {
  await withTeamSettings(page, request, async () => {
    const tip = tipCard(page)
    const trig = await trigger(page).boundingBox()
    const vp = page.viewportSize()
    const farAway = { x: vp.width - 4, y: vp.height - 4 }

    // ① 트리거 가운데 → 카드 가운데
    await page.mouse.move(1, 1)
    const t = center(trig)
    await glide(page, t.x, t.y)
    await expect(tip).toBeVisible()
    await walk(page, t, center(await tip.boundingBox()))
    await page.clock.runFor(400) // 포인터가 카드를 건너면 닫기 타이머가 취소된다.
    await expect(tip).toBeVisible()
    await glide(page, farAway.x, farAway.y)           // 떠나면 닫힌다
    await expect(tip).toBeHidden()

    // ② 트리거 위 가장자리 → 카드의 먼 모서리 안쪽 4px — 대각선 최악 경로(트리거 옆 빈 띠를 지난다)
    await page.mouse.move(1, 1)
    const trig2 = await trigger(page).boundingBox()   // 카드를 열고 닫는 사이 레이아웃이 몇 px 움직일 수 있어 다시 잰다
    const top = { x: trig2.x + trig2.width / 2, y: trig2.y + 2 }
    await glide(page, top.x, top.y)
    await expect(tip).toBeVisible()
    const box = await tip.boundingBox()
    await walk(page, top, { x: box.x + box.width - 4, y: box.y + box.height - 4 })
    await page.clock.runFor(400) // 카드 끝으로 건너도 닫기 타이머가 취소된다.
    await expect(tip).toBeVisible()
    await glide(page, farAway.x, farAway.y)
    await expect(tip).toBeHidden()
  })
})

test('a pointer that grazes the trigger in under 100ms does not open the tip', async ({ page, request }) => {
  await withTeamSettings(page, request, async () => {
    const tip = tipCard(page)
    await page.mouse.move(1, 1)
    const t = center(await trigger(page).boundingBox())
    await page.mouse.move(t.x, t.y)                 // 들어갔다가
    await page.clock.runFor(60)
    await page.mouse.move(t.x + 60, t.y + 60)      // 100ms 안에 나간다
    await page.clock.runFor(500) // 열기와 닫기 지연을 모두 넘긴다.
    await expect(tip).toHaveCount(0)
  })
})

test('a click pins the tip open, a second click closes it, and a click outside closes it', async ({ page, request }) => {
  await withTeamSettings(page, request, async () => {
    const tip = tipCard(page)
    const button = trigger(page)
    await page.mouse.move(1, 1)
    await button.click()
    await expect(tip).toBeVisible()
    await page.mouse.move(1, 1)                     // 커서가 떠나도 고정이라 열려 있다
    await page.clock.runFor(400) // 닫기 지연을 넘겨도 클릭 고정이 유지된다.
    await expect(tip).toBeVisible()
    await button.click()                            // 토글 — 닫는다
    await expect(tip).toBeHidden()
    await page.mouse.move(1, 1)
    await button.click()
    await expect(tip).toBeVisible()
    await page.locator(INSPECTOR).getByText('Team settings').click()   // 바깥 pointerdown
    await expect(tip).toBeHidden()
  })
})

test('Escape closes an open tip and is consumed; the next Escape reaches window listeners', async ({ page, request }) => {
  await withTeamSettings(page, request, async () => {
    // window bubble 리스너 — Chat 의 실행 중지와 캔버스의 선택 해제가 사는 단계다. Esc 가 거기까지 온 횟수를 센다
    await page.evaluate(() => {
      window.__esc = 0
      window.addEventListener('keydown', (e) => { if (e.key === 'Escape') window.__esc++ })
    })
    const reached = () => page.evaluate(() => window.__esc)
    const button = trigger(page)
    const tip = tipCard(page)

    // ① 포커스로 연 툴팁
    await page.mouse.move(1, 1)
    await button.focus()
    await expect(tip).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(tip).toBeHidden()
    expect(await reached()).toBe(0)     // 열린 툴팁의 Esc 는 스택이 받아 window bubble 에 닿지 않는다
    await page.keyboard.press('Escape')
    expect(await reached()).toBe(1)     // 닫힌 뒤의 Esc 는 지나간다

    // ② 호버로 연 툴팁(포커스는 body 로)
    await page.evaluate(() => document.activeElement?.blur())
    await button.hover()
    await expect(tip).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(tip).toBeHidden()
    expect(await reached()).toBe(1)     // 이번에도 닿지 않는다
    await page.keyboard.press('Escape')
    expect(await reached()).toBe(2)
  })
})

test('the card follows the trigger when the layout moves after it opens', async ({ page, request }) => {
  // 카드가 열린 뒤 레이아웃이 움직이면(비동기로 채워지는 칸 · 늦게 생기는 줄) resize · scroll 이벤트는 오지 않는다 - 카드는 열려 있는 동안 프레임마다 자리를 다시 잰다.
  // 예전에는 툴바 머리 줄에 검증 칩이 늦게 생기며 줄이 감기는 것으로 이동을 만들었다. 툴바가 한 줄로 꺾이지 않게 된 뒤에는 그 이동이 없으므로, 같은 일을 인스펙터 안에서
  // 직접 만든다: 카드를 연 채 패널 안쪽 위 여백을 늘려 아래의 트리거를 밀어 내린다(React 가 쥔 노드를 늘리지 않고 스타일 한 칸만 쓴다).
  await withTeamSettings(page, request, async () => {
    const tip = tipCard(page)
    const button = trigger(page)
    await page.mouse.move(1, 1)
    await button.focus()
    await expect(tip).toBeVisible()
    const before = await button.boundingBox()
    await page.locator(INSPECTOR).getByRole('heading', { name: 'Team settings' })
      .evaluate((h) => { h.closest('.p-4').style.paddingTop = '72px' })
    await expect.poll(async () => (await button.boundingBox()).y, { timeout: 3000 }).toBeGreaterThan(before.y + 40)   // 실제로 움직였다
    const gapFromTrigger = async () => {
      const trig = await button.boundingBox()
      const box = await tip.boundingBox()
      return box.y - (trig.y + trig.height)
    }
    await expect.poll(async () => {
      const gap = await gapFromTrigger()
      return gap >= 0 && gap <= 8
    }).toBe(true)
    const gap = await gapFromTrigger()
    expect(gap).toBeGreaterThanOrEqual(0)           // 카드가 트리거를 덮지 않는다
    expect(gap).toBeLessThanOrEqual(8)
  }, { settle: false })
})

test('the tip stays inside a narrow viewport', async ({ page, request }) => {
  await page.setViewportSize({ width: 400, height: 480 })   // 트리거가 오른쪽에 있어 클램프가 없으면 카드가 화면 오른쪽으로 넘친다
  await withTeamSettings(page, request, async () => {
    await trigger(page).focus()          // 좁은 화면에서 트리거가 화면 밖일 수 있어 hover 가 아니라 focus
    const tip = tipCard(page)
    await expect(tip).toBeVisible()
    const vp = page.viewportSize()
    const box = await tip.boundingBox()
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.y).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(vp.width)
    expect(box.y + box.height).toBeLessThanOrEqual(vp.height)
  })
})
