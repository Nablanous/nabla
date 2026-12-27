// 터미널 안 찾기(ux12-traycer-extras) — `TerminalPane` 의 `Find` 단추와 `Ctrl+Shift+F` 가 xterm 의 버퍼(스크롤백 포함)에서 글을 찾는다. `@xterm/addon-search` 없이 코어로.
//
// 터미널 API 는 전부 스텁한다: `POST /api/terminals` 는 세션을 주고 스트림의 `backlog` 이벤트가 글을 흘린다(console-output · v2-ui 스펙의 틀). 부품은 앱과 따로
// 페이지에 띄운다(v2-ui.spec.js 의 mountFixture 와 같다). 막대가 `data-selected` 로 고른 글을 알려 주므로 "맞는 자리를 골랐는가" 를 글로 잰다 —
// 줄바꿈에 걸친 일치와 한글(2칸) 뒤의 일치가 틀린 칸을 고르면 `needle` 이 아닌 글이 선택된다. Run 을 누르지 않는다.
import { test, expect } from '@playwright/test'

async function mountPane(page) {
  await page.goto('/')
  await page.evaluate(async () => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const pane = await import('/src/components/TerminalPane.jsx')
    document.getElementById('root').style.display = 'none'
    const host = document.createElement('div')
    host.id = 'fixture-root'
    document.body.appendChild(host)
    window.__paneClosed = false
    createRoot(host).render(React.createElement(pane.default, { harnessId: 'tf', title: 'Find fixture', onClose: () => { window.__paneClosed = true } }))
  })
}

const LONG = 'x'.repeat(130) + ' needle ' + 'y'.repeat(130) + ' NEEDLE ' + 'z'.repeat(130) + ' needle ' + 'w'.repeat(40)   // 폭이 얼마든 어딘가에서 꺾인다
const BACKLOG = [
  '$ echo start', 'first needle in a plain line', 'plain line two', '한글 needle after wide chars', '한글한글한글 한글 NEEDLE end', LONG, 'last line',
].join('\r\n') + '\r\n'
const MATCHES = 6                                                              // plain 1 + wide 2 + long 3

async function stubTerminal(page, received = [], opened = []) {
  await page.route((url) => url.pathname === '/api/terminals', (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { terminals: [] } })
    opened.push(route.request().postDataJSON())
    return route.fulfill({ json: { id: 'tf-term', label: 'fixture', cwd: 'C:/fixture' } })
  })
  await page.route((url) => url.pathname === '/api/terminals/tf-term', (route) => route.fulfill({ json: { ok: true } }))
  await page.routeWebSocket('**/api/terminals/tf-term/stream', (ws) => {
    ws.onMessage((m) => { try { received.push(JSON.parse(String(m))) } catch { /* 키 입력이 아니다 */ } })
    ws.send(JSON.stringify({ event: 'backlog', data: BACKLOG }))
  })
}

const bar = (page) => page.getByTestId('terminal-find')
const input = (page) => page.getByTestId('terminal-find-input')
const count = (page) => page.getByTestId('terminal-find-count')

async function openPane(page, received, opened) {
  await stubTerminal(page, received, opened)
  await mountPane(page)
  await expect(page.locator('#fixture-root .xterm-rows')).toContainText('plain line two')
}

// 서버는 `yolo` 칸이 없으면 승인 우회로 띄운다(backend/terminal/api.py) - 사람이 여는 창은 그 칸을 늘 적어 묻는 채로 연다
test('The window opens the agent with its approvals on', async ({ page }) => {
  const opened = []
  await openPane(page, [], opened)
  expect(opened).toHaveLength(1)
  expect(opened[0]).toMatchObject({ harness_id: 'tf', yolo: false, shell: false })
})

test.describe('Terminal find', () => {
  test('Find opens the bar, selects the match and the count follows', async ({ page }) => {
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    await openPane(page)
    await expect(bar(page)).toHaveCount(0)
    await page.getByTestId('terminal-find-button').click()
    await expect(bar(page)).toBeVisible()
    await expect(input(page)).toBeFocused()
    await input(page).fill('plain line')
    await expect(count(page)).toHaveText('1/2')
    await expect(bar(page)).toHaveAttribute('data-selected', 'plain line')
    await input(page).fill('zzz-nothing')
    await expect(count(page)).toHaveText('No matches')
    await expect(bar(page)).toHaveAttribute('data-selected', '')
    await input(page).fill('')
    await expect(count(page)).toHaveText('')
    expect(errors).toEqual([])
  })

  test('every match is selected on the right cells: wrapped lines and text after wide characters', async ({ page }) => {
    await openPane(page)
    await page.getByTestId('terminal-find-button').click()
    await input(page).fill('needle')
    await expect(count(page)).toHaveText(`1/${MATCHES}`)                        // 대소문자를 가리지 않는다(NEEDLE 둘 포함)
    for (let i = 1; i <= MATCHES; i += 1) {
      await expect(count(page)).toHaveText(`${i}/${MATCHES}`)
      const selected = await bar(page).getAttribute('data-selected')
      expect(selected.toLowerCase(), `match ${i}`).toBe('needle')                // 칸 오프셋이 어긋나면 다른 글이 골라진다
      await input(page).press('Enter')
    }
    await expect(count(page)).toHaveText(`1/${MATCHES}`)                          // 끝에서 처음으로 돈다
    await input(page).press('Shift+Enter')
    await expect(count(page)).toHaveText(`${MATCHES}/${MATCHES}`)
    await page.getByTestId('terminal-find-case').click()                         // Match case — 소문자 needle 넷
    await expect(count(page)).toHaveText('1/4')
    await input(page).fill('한글 needle')
    await expect(count(page)).toHaveText('1/1')
    await expect(bar(page)).toHaveAttribute('data-selected', '한글 needle')         // 한글(2칸) 뒤의 일치
  })

  test('Ctrl Shift F opens the bar from inside the terminal and Ctrl F still reaches the shell', async ({ page }) => {
    const received = []
    await openPane(page, received)
    const typed = () => received.filter((m) => m && m.event === 'data').map((m) => m.data)
    await page.locator('#fixture-root .xterm-helper-textarea').focus()
    await page.keyboard.press('Control+f')                                        // readline 의 forward-char — 셸로 간다
    await expect.poll(() => typed()).toContain('\u0006')
    await expect(bar(page)).toHaveCount(0)
    const before = typed().length
    await page.keyboard.press('Control+Shift+F')                                  // 찾기 막대 — PTY 로 안 간다
    await expect(bar(page)).toBeVisible()
    await page.waitForTimeout(300)
    expect(typed().length).toBe(before)
  })

  test('Esc closes the bar and not the terminal window; the selection is cleared', async ({ page }) => {
    await openPane(page)
    await page.getByTestId('terminal-find-button').click()
    await input(page).fill('needle')
    await expect(bar(page)).toHaveAttribute('data-selected', /needle/i)
    await page.keyboard.press('Escape')
    await expect(bar(page)).toHaveCount(0)
    expect(await page.evaluate(() => window.__paneClosed)).toBe(false)           // 창은 그대로다
    await expect(page.getByRole('dialog', { name: /Terminal/ })).toBeVisible()
  })
})
