// 실제 xterm 의 사람 사건과 자동 응답을 가짜 WS 로 잰다. 에이전트 · PTY 를 띄우지 않는다.
import { readFileSync } from 'node:fs'
import { test, expect } from '@playwright/test'

const replies = JSON.parse(readFileSync(new URL('../../tests/fixtures/xterm_replies.json', import.meta.url), 'utf8'))

async function mountTerminal(page) {
  const frames = []
  // 앱의 배경 폴링 없이 공용 부품만 쓴다. Vite 가 삽입하는 React refresh 머리는 그대로 둔다.
  await page.route('**/src/main.jsx', (route) => route.fulfill({ contentType: 'application/javascript', body: '' }))
  await page.route('**/api/terminals/wl1-input', (route) => route.fulfill({ json: { id: 'wl1-input' } }))
  let stream
  await page.routeWebSocket('**/api/terminals/wl1-input/stream', (ws) => {
    stream = ws
    ws.onMessage((message) => frames.push(JSON.parse(String(message))))
    ws.send(JSON.stringify({ event: 'backlog', data: '' }))
  })
  await page.goto('/')
  await page.evaluate(async () => {
    const React = (await import('/node_modules/.vite/deps/react.js')).default
    const { createRoot } = (await import('/node_modules/.vite/deps/react-dom_client.js')).default
    const { default: TerminalView } = await import('/src/components/TerminalView.jsx')
    const host = document.createElement('div')
    host.id = 'wl1-input-root'
    host.style.cssText = 'position:fixed;top:0;left:0;height:600px;width:1000px;display:flex'
    document.body.appendChild(host)
    createRoot(host).render(React.createElement(TerminalView, {
      sessionId: 'wl1-input', className: 'flex-1',
      onTerm: (term) => { window.__wl1Term = term },
    }))
  })
  await expect(page.locator('#wl1-input-root .xterm-helper-textarea')).toBeAttached()
  await page.locator('#wl1-input-root > div').evaluate((view) => { view.style.cssText = 'height:600px;width:1000px;min-width:0;flex:1' })
  await expect.poll(() => Boolean(stream)).toBe(true)
  return { frames, send: (data) => stream.send(JSON.stringify({ event: 'data', data })) }
}

function expectHeldBeforeData(frames, text) {
  const at = frames.findIndex((frame) => frame.event === 'data' && frame.data === text)
  expect(at, JSON.stringify(frames)).toBeGreaterThanOrEqual(0)
  expect(frames.slice(0, at).some((frame) => frame.event === 'hold')).toBe(true)
}

test('keyboard and Shift F3 send hold before the key data', async ({ page }) => {
  const { frames } = await mountTerminal(page)
  await page.locator('#wl1-input-root textarea').focus()
  await page.keyboard.press('a')
  await expect.poll(() => frames.some((f) => f.event === 'data' && f.data === 'a')).toBe(true)
  expectHeldBeforeData(frames, 'a')
  frames.length = 0
  await page.keyboard.press('Shift+F3')
  await expect.poll(() => frames.some((f) => f.event === 'data' && /R$/.test(f.data))).toBe(true)
  expectHeldBeforeData(frames, frames.find((f) => f.event === 'data').data)
})

test('compositionend holds before delayed IME onData', async ({ page }) => {
  const { frames } = await mountTerminal(page)
  await page.locator('#wl1-input-root textarea').evaluate((area) => {
    area.focus()
    area.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true, data: '' }))
    area.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '한' }))
    area.value = '한'
  })
  await expect.poll(() => frames.some((f) => f.event === 'data' && f.data === '한')).toBe(true)
  expectHeldBeforeData(frames, '한')
})

test('keyCode 229 holds before delayed textarea changes', async ({ page }) => {
  const { frames } = await mountTerminal(page)
  await page.locator('#wl1-input-root textarea').evaluate((area) => {
    area.focus()
    area.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, keyCode: 229, which: 229, key: 'Unidentified' }))
    area.value = '229'
  })
  await expect.poll(() => frames.some((f) => f.event === 'data' && f.data === '229')).toBe(true)
  expectHeldBeforeData(frames, '229')
})

test('paste holds before pasted data', async ({ page }) => {
  const { frames } = await mountTerminal(page)
  await page.locator('#wl1-input-root textarea').evaluate((area) => {
    area.focus()
    const clipboardData = new DataTransfer()
    clipboardData.setData('text/plain', 'pasted')
    area.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, clipboardData }))
  })
  await expect.poll(() => frames.some((f) => f.event === 'data' && f.data === 'pasted')).toBe(true)
  expectHeldBeforeData(frames, 'pasted')
})

test('Ctrl+V pastes in a view without a find bar and holds before the pasted data', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-write'])
  const { frames } = await mountTerminal(page)
  await page.locator('#wl1-input-root .xterm').click()
  await page.evaluate(() => navigator.clipboard.writeText('pasted by key'))
  await page.keyboard.press('Control+V')
  await expect.poll(() => frames.filter((f) => f.event === 'data').map((f) => f.data)).toEqual(['pasted by key'])
  expectHeldBeforeData(frames, 'pasted by key')
})

// D640 - Ctrl+C 는 고른 글이 있을 때만 복사다. 이 TerminalView 는 노드 패널 · 대화 보기 · Chat 옆 칸 · 로그인 창이 같이 쓴다 - 로그인 창 밖의 표면에서도 같은 규칙이다
test('Ctrl+C copies the selection without reaching the program, and with nothing selected it still sends ETX', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const { frames } = await mountTerminal(page)
  await page.evaluate(() => new Promise((resolve) => window.__wl1Term.write('select me please', resolve)))
  await page.locator('#wl1-input-root .xterm').click()
  await page.evaluate(() => navigator.clipboard.writeText('before'))
  await page.evaluate(() => window.__wl1Term.select(0, 0, 9))                   // 'select me'
  expect(await page.evaluate(() => window.__wl1Term.hasSelection())).toBe(true)
  frames.length = 0
  await page.keyboard.press('Control+C')
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('select me')
  expect(frames.filter((f) => f.event === 'data')).toEqual([])                  // 프로그램에는 ^C 가 가지 않았다
  expect(await page.evaluate(() => window.__wl1Term.hasSelection())).toBe(false)   // 복사한 뒤 고른 글을 푼다
  await page.keyboard.press('Control+C')                                        // 고른 글이 없다 - 지금처럼 CLI 의 ^C
  await expect.poll(() => frames.filter((f) => f.event === 'data').map((f) => f.data)).toEqual(['\x03'])
})

test('terminal mouse reports hold before their data and wheel holds too', async ({ page }) => {
  const { frames, send } = await mountTerminal(page)
  // 같은 xterm 해석 큐의 장벽을 기다린 뒤 실제 마우스를 보낸다.
  await page.evaluate(() => new Promise((resolve) => window.__wl1Term.write('\x1b[?1000h\x1b[?1006h', resolve)))
  await page.locator('#wl1-input-root .xterm-screen').click({ position: { x: 40, y: 25 } })
  await expect.poll(() => frames.some((f) => f.event === 'data' && f.data.startsWith('\x1b[<'))).toBe(true)
  expectHeldBeforeData(frames, frames.find((f) => f.event === 'data').data)
  frames.length = 0
  await page.mouse.wheel(0, 100)
  await expect.poll(() => frames.some((f) => f.event === 'hold')).toBe(true)
})

test('all recorded device queries yield the pinned replies without hold', async ({ page }) => {
  const installed = JSON.parse(readFileSync(new URL('../node_modules/@xterm/xterm/package.json', import.meta.url), 'utf8'))
  expect(installed.version).toBe(replies.xterm_version)
  const { frames, send } = await mountTerminal(page)
  for (const item of replies.cases) {
    await page.evaluate(({ cols, rows, focused }) => {
      const term = window.__wl1Term
      term.reset()
      term.resize(cols, rows)
      term.options.theme = { foreground: '#112233', background: '#223344', cursor: '#334455', blue: '#445566' }
      if (focused === false) term.blur()
      else term.focus()
    }, { cols: replies.cols, rows: replies.rows, focused: item.focused })
    frames.length = 0
    send(item.query)
    await expect.poll(() => frames.filter((f) => f.event === 'data').map((f) => f.data), { message: item.name }).toEqual([item.reply])
    expect(frames.some((f) => f.event === 'hold'), item.name).toBe(false)
  }
})
