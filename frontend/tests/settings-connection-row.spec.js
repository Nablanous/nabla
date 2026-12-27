// Settings › Agent access 의 연결 줄(D670 결정 10 · D769) - 연결마다 접힌 한 줄이다: 이름과 열어 준 것. 스위치는 줄을 눌러 펴면 한 줄에 하나씩 선다.
// 1440 · 칸의 가장 좁은 두 기둥 판(768) · 390 에서 이름이 다 읽히고 가로 스크롤이 없다. 서비스와 종류는 이름의 툴팁이다.
// `/api/connections` 와 열쇠 읽기는 이 파일의 스텁이다(지어낸 연결 - 서버의 데이터를 바꾸지 않는다). `NABLA_SHOTS_DIR` 을 주면 그 폴더에 화면을 남긴다.
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'

const SHOTS = process.env.NABLA_SHOTS_DIR || ''
const TAG = process.env.NABLA_SHOTS_TAG || 'after'

const everything = { delegate: false, terminal: true, browser: true, chats: true, dev_loop: true, messages: true, chat_engine: true }
const CONNECTIONS = [
  { title: 'Chat Engine', detail: 'Nabla Chat Engine · Local', id: 'chat-engine', kind: 'local', service: 'nabla-chat-engine', can: everything, allow: {} },
  { title: 'Claude Code Workstation', detail: 'Claude Code · Local', id: 'claude-code-workstation', kind: 'local', service: 'claude-code', can: { ...everything, messages: false }, allow: {} },
]

async function stub(page, connections = CONNECTIONS) {
  await page.route((url) => url.pathname === '/api/connections', (route) =>
    (route.request().method() === 'GET' ? route.fulfill({ json: { connections } }) : route.fallback()))
  await page.route((url) => /^\/api\/connections\/[^/]+\/key$/.test(url.pathname), (route) =>
    (route.request().method() === 'GET' ? route.fulfill({ json: { key: { issued_at: '2026-11-19T09:00:00Z', rotated_at: null } } }) : route.fallback()))
}

/** 줄 안의 글 칸이 잘렸는가 - 넘친 폭(scrollWidth > clientWidth)이면 잘린 것이다 */
async function clipped(locator) {
  return locator.evaluate((el) => el.scrollWidth > el.clientWidth + 1)
}

for (const [label, size] of [['1440', { width: 1440, height: 900 }], ['768', { width: 768, height: 900 }], ['390', { width: 390, height: 844 }]]) {
  test(`at ${label}px the connection name stays readable, its switches open under it and nothing scrolls sideways`, async ({ page }) => {
    await page.setViewportSize(size)
    await stub(page)
    await page.goto('/#settings/agent-access')
    const section = page.getByTestId('connection-keys')
    await expect(section).toBeVisible()
    const rows = section.getByTestId('connection-row')
    await expect(rows).toHaveCount(CONNECTIONS.length)
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true })
      await section.scrollIntoViewIfNeeded()
      await page.screenshot({ path: join(SHOTS, `connection-row-${TAG}-${label}-light.png`) })
      if (label === '1440' || label === '390') {
        const paint = (theme) => page.evaluate((value) => document.documentElement.setAttribute('data-theme', value), theme)
        await paint('dark')                                                // lib/theme.js 가 칠하는 판 - 고른 값은 건드리지 않는다
        await page.screenshot({ path: join(SHOTS, `connection-row-${TAG}-${label}-dark.png`) })
        await paint('light')
      }
    }
    for (const conn of CONNECTIONS) {
      const row = section.locator(`[data-connection="${conn.id}"]`)
      const name = row.getByTestId('connection-name')
      await expect(name).toHaveText(conn.title)
      await expect(row).not.toContainText(conn.id)
      expect(await clipped(name), `${conn.id} name is cut at ${label}px`).toBe(false)
      await expect(name).toHaveAttribute('title', conn.detail)                              // 서비스 · 종류는 이름의 툴팁이다 - 줄에 늘 적지 않는다
      await expect(row.getByTestId('terminal-scope-toggle')).toBeHidden()
      await expect(row.locator('summary')).toContainText('Web tabs, Terminals')             // 접힌 줄은 열어 준 것을 말한다
      await name.click()
      await expect(row.getByTestId('terminal-scope-toggle')).toBeVisible()
      await expect(row.getByTestId('chats-scope-toggle')).toBeVisible()
    }
    const sideways = await page.evaluate(() => {
      const root = document.scrollingElement || document.documentElement
      const content = document.querySelector('[data-testid="settings-content"]')
      return { page: root.scrollWidth - root.clientWidth, content: content ? content.scrollWidth - content.clientWidth : 0 }
    })
    expect(sideways.page).toBeLessThanOrEqual(0)
    expect(sideways.content).toBeLessThanOrEqual(0)
  })
}

// 조사만 하는 연결은 일을 시작하지 않는다 - 시작 방식 칸이 없다. id 의 앞머리가 아니라 서버가 준 능력(`can.research_scan`)으로 안다
test('a connection that may only run research scans has no start choice, whatever its id is', async ({ page }) => {
  const scan = { ...CONNECTIONS[1], id: 'nightly-reader', title: 'Nightly reader', can: { delegate: true, research_scan: true } }
  const local = { ...CONNECTIONS[1], can: { ...CONNECTIONS[1].can, delegate: true } }
  await stub(page, [scan, local])
  await page.goto('/#settings/agent-access')
  const row = (id) => page.getByTestId('connection-keys').locator(`[data-connection="${id}"]`)
  await row(local.id).getByTestId('connection-name').click()
  await expect(row(local.id).getByTestId('start-mode')).toBeVisible()
  await row(scan.id).getByTestId('connection-name').click()
  await expect(row(scan.id).locator('details')).toHaveAttribute('open', '')
  await expect(row(scan.id).getByTestId('start-mode')).toHaveCount(0)
})
