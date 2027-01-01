// 에이전트의 로그인 카드(D640 · D699 1)가 터미널 · 승인 페이지 · 상태 답과 맞물리는 자리를 잰다. 카드는 창이 아니라 그 에이전트의 상세 안에 선다.
//   · 터미널로 가는 것: 친 글, 붙여넣기, Ctrl+C, 코드 칸이 보내는 코드
//   · 승인 페이지: 한 번에 열고 주소의 질의는 그리지 않는다. 세션의 목록에 없는 주소는 단추도 없다
//   · "로그인됐다" 의 근거: 이번 시도의 세션이 만들어진 뒤에 보낸 서버 fresh 조회뿐이다 - 늦게 온 답과 보통 읽기의 차례를 손으로 바꿔 가며 잰다
// 카드의 단계와 글은 agent-hub-providers.spec.js, 언제 다시 읽는가는 agent-cards-clean.spec.js 가 잰다.
// 로스터 · 상태 · 로그인 POST · 터미널 DELETE · 스트림(WS)이 모두 스텁이다 - 실제 터미널 · 계정 · 모델을 건드리지 않는다(`login-terminal.js`).
// 실제 백엔드 + 가짜 CLI 로 Vite 프록시를 지나는 길은 agent-login-terminal-real.spec.js 가 잰다.
import { test, expect } from './nablaTest.js'
import { backToHub, openAgentCard } from './agentHub.js'
import { specialized } from './agentHubFixtures.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { stubLoginTerminal } from './login-terminal.js'

const ROSTER = [specialized('signed-out', 'Bug triage', 'codex'), specialized('other', 'Local helper', 'kimi')]
// 서버가 세션 정보에 카드의 모양(`sign_in`)을 싣고, 화면에서 찾은 승인 재료를 스트림의 `auth_prompt` 로 보낸다. 주소 · 코드는 꾸민 값이다.
const PAGE = 'https://auth.openai.com/oauth/authorize?response_type=code&client_id=SYNTHETIC&state=SYNTHETIC-STATE'
const SIGN_IN_PAGE = { kind: 'page', pages: [['auth.openai.com', '/oauth/authorize']], code: false, paste: false }
const BRACKETED_PASTE_ON = '\x1b[?2004h'

/** Agent Hub 를 연다. `world.hold(fresh)` 가 참을 돌려주면 그 상태 요청의 답을 붙잡아 둔다(`world.held` 에 온 차례로 쌓인다 - 시험이 `release(loggedIn, pick)` 로 고른 것만 늦게 보낸다) */
async function openHub(page, loginOpts = {}) {
  const world = { signedIn: false, reads: [], hold: null, held: [] }
  const statusBody = (id, loggedIn) => ({ id, installed: true, key: 'not_needed', logged_in: loggedIn, login_available: true, email: null, last_probe: null,
    readiness: loggedIn ? { state: 'ready', reason: 'Signed in', source: 'login', at: null } : { state: 'offline', reason: 'Not signed in', source: 'login', at: null } })
  world.release = async (loggedIn, pick = () => true) => {
    const chosen = world.held.filter((h, i) => pick(h, i))
    world.held = world.held.filter((h) => !chosen.includes(h))
    for (const h of chosen) {
      if (h.bulk) {
        const statuses = Object.fromEntries(h.ids.map((id) => [id, statusBody(id, loggedIn && id === 'signed-out')]))
        await h.route.fulfill({ json: { statuses, missing: [], failed: [] } }).catch(() => {})
      } else {
        await h.route.fulfill({ json: statusBody(h.id, loggedIn && h.id === 'signed-out') }).catch(() => {})
      }
    }
    return chosen.length
  }
  // 카드의 `Open browser` 가 여는 주소를 센다 - 시험은 실제 창을 띄우지 않는다
  await page.addInitScript(() => { window.__opened = []; window.open = (...args) => { window.__opened.push(args); return null } })
  await stubAgentsTab(page, { roster: ROSTER })
  await page.route('**/api/registry/roster/statuses*', (r) => {
    const url = new URL(r.request().url())
    const ids = (url.searchParams.get('ids') || '').split(',').filter(Boolean)
    for (const id of ids) world.reads.push({ id, fresh: null })
    if (world.hold && world.hold(null)) { world.held.push({ route: r, bulk: true, ids, id: ids[0], fresh: null }); return undefined }
    const said = typeof world.plainSays === 'boolean' ? world.plainSays : world.signedIn
    const statuses = Object.fromEntries(ids.map((id) => [id, statusBody(id, id === 'signed-out' && said)]))
    return r.fulfill({ json: { statuses, missing: [], failed: [] } })
  })
  await page.route('**/api/registry/roster/*/status*', (r) => {
    const url = new URL(r.request().url())
    const id = url.pathname.split('/').at(-2)
    const fresh = url.searchParams.get('fresh')
    world.reads.push({ id, fresh })
    if (world.hold && world.hold(fresh)) { world.held.push({ route: r, id, fresh }); return undefined }
    // `world.plainSays` 를 참 · 거짓으로 두면 fresh 가 아닌 읽기만 그 답을 한다(서버 캐시가 낡은 때처럼)
    const said = fresh !== '1' && typeof world.plainSays === 'boolean' ? world.plainSays : world.signedIn
    return r.fulfill({ json: statusBody(id, id === 'signed-out' && said) })
  })
  const term = await stubLoginTerminal(page, loginOpts)
  await openAgents(page)
  await expect(page.getByTestId('agent-state-signed-out')).toHaveText('Signed out', { timeout: 15_000 })
  return { world, term }
}

const problem = (page) => page.getByTestId('agent-problem')
const opened = (page) => page.evaluate(() => window.__opened)
const focusWindow = (page) => page.evaluate(() => window.dispatchEvent(new Event('focus')))
// 개발 서버(React StrictMode)는 부팅하는 한 틱 동안 같은 host 에 xterm 둘을 둘 수 있다(`bootXterm` 주석) - 그 순간에 둘로 풀리는 로케이터는 엄격 모드 오류라 첫 것을 쓴다
const screen = (card) => card.locator('.xterm-rows').first()

/** 그 에이전트의 상세를 열고 맨 위 안내의 Sign in 을 누른다. 스트림이 열린 카드를 돌려준다 */
async function startSignIn(page, term, id = 'signed-out') {
  const sockets = term.sockets
  await openAgentCard(page, id)
  await problem(page).getByRole('button', { name: 'Sign in', exact: true }).click()
  const card = page.getByTestId('agent-fix').getByTestId('sign-in-card')
  await expect(card).toBeVisible()
  await expect.poll(() => term.sockets, { timeout: 20_000 }).toBe(sockets + 1)           // 개발 서버가 터미널 모듈을 처음 읽는 시간
  return card
}
async function showTerminal(card) {
  await card.getByTestId('sign-in-details').click()
  await expect(card.getByTestId('sign-in-terminal')).toHaveAttribute('data-open', 'true')
  await expect(screen(card)).toContainText('Paste code:')
}

// ── 터미널로 가는 것 ─────────────────────────────────────────────────────────────

test('what is typed or pasted in the terminal reaches the CLI as it was, and Ctrl+C copies only while text is selected', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-write'])
  const { term } = await openHub(page, { signIn: SIGN_IN_PAGE, screen: `${BRACKETED_PASTE_ON}Fake sign-in\r\nPaste code: ` })
  const card = await startSignIn(page, term)
  expect(term.opened).toEqual([{ id: 'signed-out', body: { cols: expect.any(Number), rows: expect.any(Number) } }])          // 로그인은 한 번만 열리고 본문은 창 크기뿐이다
  expect(term.opened[0].body.cols).toBeGreaterThan(10)                          // 접힌 채 부팅해도 크기가 0 이 아니다
  expect(term.opened[0].body.rows).toBeGreaterThan(3)
  await showTerminal(card)
  await card.locator('.xterm').click()
  await page.keyboard.type('abc123')
  await expect.poll(() => term.typed).toBe('abc123')

  // 붙여넣기는 클립보드를 읽는 권한 없이 bracketed paste 로 간다
  let sent = 'abc123'
  for (const [keys, text] of [['Control+V', 'code-4417'], ['Control+Shift+V', 'second']]) {
    await page.evaluate((t) => navigator.clipboard.writeText(t), text)
    await page.keyboard.press(keys)
    sent += `\x1b[200~${text}\x1b[201~`
    await expect.poll(() => term.typed).toBe(sent)
  }
  await page.keyboard.press('Control+C')
  sent += '\x03'
  await expect.poll(() => term.typed).toBe(sent)

  // 고른 글이 있으면 Ctrl+C 는 복사다(로그인을 끊지 않는다). 복사한 뒤 고른 글이 풀려 다음 Ctrl+C 는 다시 CLI 로 간다
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await card.locator('.xterm-screen').dblclick({ position: { x: 8, y: 10 } })   // 첫 줄의 첫 낱말(`Fake`)
  await page.keyboard.press('Control+C')
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('Fake')
  expect(term.typed).toBe(sent)                                                 // CLI 에는 가지 않았다
  await page.keyboard.press('Control+C')
  await expect.poll(() => term.typed).toBe(`${sent}\x03`)
})

test('a device code is copied in one press, and a pasted code goes to the CLI and does not stay on the page', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const { term } = await openHub(page, { signIn: { kind: 'page', pages: [['www.kimi.ai', '/code/authorize_device']], code: true, paste: false } })
  const card = await startSignIn(page, term)
  const kimi = { url: 'https://www.kimi.ai/code/authorize_device?user_code=WXYZ-2468', code: 'WXYZ-2468' }
  term.prompt(kimi)
  await expect(card.getByTestId('sign-in-code-value')).toHaveText('WXYZ-2468')
  await card.getByTestId('sign-in-copy').click()
  await expect(card.getByTestId('sign-in-copy')).toHaveText('Copied')
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('WXYZ-2468')
  await expect(card.getByTestId('sign-in-paste')).toHaveCount(0)                // 이 CLI 는 붙여 넣을 코드를 묻지 않았다

  term.prompt({ ...kimi, paste: true })
  const field = card.getByLabel('Code from the sign-in page')
  await field.fill('pasted-from-page#1')
  await field.press('Enter')
  await expect.poll(() => term.typed).toBe('pasted-from-page#1\r')              // 붙여넣기(이 화면은 bracketed paste 를 켜지 않았다) 뒤 Enter
  await expect(card).toHaveAttribute('data-stage', 'checking-sign-in')
  await expect(field).toHaveCount(0)
})

// ── 승인 페이지 ─────────────────────────────────────────────────────────────

test('the sign-in page opens in one press with no opener, and the card never draws the rest of its address', async ({ page }) => {
  const { term } = await openHub(page, { signIn: SIGN_IN_PAGE })
  const card = await startSignIn(page, term)
  await expect(card).toHaveAttribute('data-stage', 'waiting')
  await expect(card.getByTestId('sign-in-open')).toHaveCount(0)
  term.prompt({ url: PAGE })
  await expect(card.getByTestId('sign-in-open')).toBeFocused()                  // Enter 한 번이 승인 페이지다
  await expect(card.getByTestId('sign-in-detail')).toHaveText('auth.openai.com')
  expect(await card.evaluate((el) => el.outerHTML)).not.toContain('SYNTHETIC')  // 질의 문자열은 글에도 툴팁에도 없다
  await page.keyboard.press('Enter')
  expect(await opened(page)).toEqual([[PAGE, '_blank', 'noopener,noreferrer']])
})

test('a page that is not on the session list never gets a button and is never opened', async ({ page }) => {
  const { term } = await openHub(page, { signIn: SIGN_IN_PAGE })
  const card = await startSignIn(page, term)
  for (const url of [PAGE.replace('auth.openai.com', 'auth.openai.com.evil.example'), PAGE.replace('https://', 'http://'),
    PAGE.replace('https://', 'https://user@'), PAGE.replace('/oauth/authorize', '/logout'), 'javascript:alert(1)']) term.prompt({ url })
  await page.waitForTimeout(300)                                                // 위의 주소들이 카드에 닿을 시간 - 닿은 것은 아래의 마지막 확인이 다시 본다
  await expect(card).toHaveAttribute('data-stage', 'waiting')
  await expect(card.getByTestId('sign-in-open')).toHaveCount(0)
  expect(await opened(page)).toEqual([])
  // 카드는 처음 받아들인 주소를 바꾸지 않는다 - 위의 하나라도 받았다면 여기서 그것이 열린다
  term.prompt({ url: PAGE })
  await card.getByTestId('sign-in-open').click()
  expect(await opened(page)).toEqual([[PAGE, '_blank', 'noopener,noreferrer']])
})

// ── 끝나지 않은 로그인 ─────────────────────────────────────────────────────────────

test('a sign-in that stops says so, keeps the reason in its terminal, and Try again starts a new session without the old page', async ({ page }) => {
  const { term } = await openHub(page, { signIn: SIGN_IN_PAGE })
  const card = await startSignIn(page, term)
  term.prompt({ url: PAGE })
  await expect(card.getByTestId('sign-in-open')).toBeVisible()
  term.print('Error: the login server could not start\r\n')
  term.exit(1)
  await expect(card).toHaveAttribute('data-stage', 'failed')
  await expect(card.getByTestId('sign-in-step')).toHaveText("Sign-in didn't finish")
  await expect(card.getByTestId('sign-in-open')).toHaveCount(0)
  await expect.poll(() => term.closed.length).toBeGreaterThanOrEqual(1)         // 글은 카드가 갖고 있다 - 서버의 세션은 끝 표지를 받자마자 거둔다
  await showTerminal(card)
  await expect(screen(card)).toContainText('the login server could not start')

  await card.getByTestId('sign-in-retry').click()
  await expect.poll(() => term.opened.length).toBe(2)                           // 새 세션
  await expect.poll(() => term.sockets).toBe(2)
  await expect(card).toHaveAttribute('data-stage', 'waiting')
  await expect(card.getByTestId('sign-in-open')).toHaveCount(0)                 // 앞 세션의 주소를 다시 보이지 않는다
  await expect(screen(card)).not.toContainText('could not start')
})

// ── 로그인의 근거 ─────────────────────────────────────────────────────────────
// 로그인을 시작하기 전에 나간 상태 요청의 답이 늦게 와서 로그인을 말해도, 카드는 그것으로 `Signed in` 을 세우거나 접히지 않는다(접히면 CLI 가 끊긴다).
const heldFresh = (world) => world.held.some((h) => h.id === 'signed-out' && h.fresh === '1')
const plainReads = (world) => world.reads.filter((r) => r.id === 'signed-out' && r.fresh !== '1').length
// `Signed in` 은 1.5초 보이고 접힌다 - 그보다 오래 지켜본다
const LONGER_THAN_SIGNED_IN = 3500
const afterReply = (page) => page.evaluate(() => new Promise((resolve) => { requestAnimationFrame(() => requestAnimationFrame(resolve)) }))
async function expectConfirmedAndGone(card) {
  await expect(card).toHaveAttribute('data-stage', 'signed-in', { timeout: 10_000 })
  await expect(card).toHaveCount(0, { timeout: 10_000 })
}

// 시작 전에 나간 읽기의 답이 이 로그인의 첫 fresh 답보다 먼저 와도(근거 규칙이 막는다), 뒤에 와도(늦은 답이 뒤 답을 덮지 않는 규칙이 막는다) 로그인으로 치지 않는다
for (const order of ['before', 'after']) {
  test(`a status read sent before the sign-in started never confirms it when it says signed in ${order} the first answer this sign-in asked for`, async ({ page }) => {
    await page.clock.install()
    const { world, term } = await openHub(page, { signIn: SIGN_IN_PAGE })
    // 답을 모두 붙잡는다 - 로그인 전의 다시 읽기(창 포커스, fresh 가 아니다)부터
    world.hold = () => true
    await focusWindow(page)
    await expect.poll(() => world.held.some((h) => h.id === 'signed-out' && h.fresh !== '1')).toBe(true)
    const card = await startSignIn(page, term)
    term.prompt({ url: PAGE })
    await expect(card).toHaveAttribute('data-stage', 'approve')
    // 시작 뒤의 fresh 조회는 도는 앞 요청(fresh 가 아니다)에 합치지 않고 따로 나간다
    await expect.poll(() => heldFresh(world), { timeout: 10_000 }).toBe(true)
    // 시작 전에 나간 답은 로그인을 말하고, 이 로그인이 물은 답은 "아직 아니다" 를 말한다
    const answers = { before: [[true, '0'], [false, '1']], after: [[false, '1'], [true, '0']] }[order]
    for (const [loggedIn, fresh] of answers) {
      const answered = page.waitForResponse((response) => {
        const url = new URL(response.url())
        if (fresh === '0' && url.pathname.endsWith('/registry/roster/statuses')) return true
        return url.pathname.endsWith('/signed-out/status') && (url.searchParams.get('fresh') === '1' ? '1' : '0') === fresh
      })
      expect(await world.release(loggedIn, (h) => (h.fresh === '1' ? '1' : '0') === fresh)).toBeGreaterThan(0)
      await (await answered).finished()
      await afterReply(page)
      await page.clock.runFor(LONGER_THAN_SIGNED_IN)
      await expect(card).toHaveAttribute('data-stage', 'approve')
      expect(term.closed).toEqual([])                                             // 로그인 세션을 거두지 않았다
    }
    await expect(page.getByTestId('agent-detail-status')).not.toHaveText('Ready') // 두 답이 모두 온 뒤의 상태는 이 로그인이 물은 답(아직 아니다)이다
    // 시작 뒤의 fresh 조회가 실제 로그인을 말하면 그때 접힌다(기다림도 그 답까지 이어졌다)
    world.hold = null
    world.signedIn = true
    await world.release(true)
    await expectConfirmedAndGone(card)
  })
}

test('after Try again, a fresh read the earlier attempt sent does not confirm the new attempt', async ({ page }) => {
  await page.clock.install()
  const { world, term } = await openHub(page, { signIn: SIGN_IN_PAGE })
  const card = await startSignIn(page, term)
  // 첫 시도의 fresh 조회부터 답을 붙잡아 둔 채 그 시도가 실패로 끝나고 Try again 으로 새 시도가 선다
  world.hold = (fresh) => fresh === '1'
  await expect.poll(() => heldFresh(world), { timeout: 10_000 }).toBe(true)
  term.exit(1)
  await expect(card).toHaveAttribute('data-stage', 'failed')
  await card.getByTestId('sign-in-retry').click()
  await expect.poll(() => term.sockets).toBe(2)
  term.prompt({ url: PAGE })
  await expect(card).toHaveAttribute('data-stage', 'approve')
  // 첫 시도 때 나간 fresh 조회의 답이 이제 와서 로그인을 말한다
  const late = world.held.filter((h) => h.fresh === '1')
  expect(await world.release(true, (h) => late.includes(h))).toBeGreaterThan(0)
  await afterReply(page)
  await page.clock.runFor(LONGER_THAN_SIGNED_IN)
  await expect(card).toHaveAttribute('data-stage', 'approve')
  // 새 시도 뒤의 fresh 조회가 말하면 접힌다
  world.hold = null
  world.signedIn = true
  await world.release(false)
  await expectConfirmedAndGone(card)
})

// 받아들인 확인은 그 시도 동안 붙잡는다. 접히기를 기다리는 1.5초 사이에 온 보통 읽기(브라우저에서 돌아온 포커스 다시 읽기)가 접기를 취소하면,
// 기다림은 이미 끝나 fresh 폴링이 없으므로 CLI 가 산 채 카드가 남는다.
async function confirmedAndPaused(page, world, term) {
  const card = await startSignIn(page, term)
  term.prompt({ url: PAGE })
  await expect(card).toHaveAttribute('data-stage', 'approve')                   // 주소를 받은 것만으로는 Signed in 이 아니다
  world.signedIn = true                                                         // 시작 뒤의 fresh 조회가 로그인을 말한다 - 접히기를 기다린다
  await expect(card).toHaveAttribute('data-stage', 'signed-in', { timeout: 10_000 })
  return card
}

test('a focus re-read during the closing pause does not undo the confirmed sign-in, and the next agent starts clean', async ({ page }) => {
  await page.clock.install()
  const { world, term } = await openHub(page, { signIn: SIGN_IN_PAGE })
  const card = await confirmedAndPaused(page, world, term)
  const before = plainReads(world)
  await focusWindow(page)                                                       // 브라우저에서 돌아왔다 - fresh 가 아닌 다시 읽기(그 답도 로그인이다)
  await expect.poll(() => plainReads(world)).toBeGreaterThan(before)
  await expect(card).toHaveCount(0, { timeout: 10_000 })                        // 그래도 접힌다
  await expect.poll(() => term.closed.length).toBeGreaterThanOrEqual(1)         // 접히며 남은 로그인 세션을 거둔다
  // 붙잡음은 그 카드의 것이다 - 다음 에이전트의 카드는 처음부터다
  await backToHub(page)
  const next = await startSignIn(page, term, 'other')
  term.prompt({ url: PAGE })
  await expect(next).toHaveAttribute('data-stage', 'approve')
  await page.clock.runFor(LONGER_THAN_SIGNED_IN)
  await expect(next).toHaveAttribute('data-stage', 'approve')
})

test('a plain "signed out" answer during the closing pause does not undo the confirmed sign-in either', async ({ page }) => {
  const { world, term } = await openHub(page, { signIn: SIGN_IN_PAGE })
  const card = await confirmedAndPaused(page, world, term)
  world.plainSays = false                                                       // 낡은 캐시처럼 fresh 가 아닌 읽기만 "로그인 안 됨" 이라고 말한다
  const before = plainReads(world)
  await focusWindow(page)
  await expect.poll(() => plainReads(world)).toBeGreaterThan(before)
  await expect(card).toHaveCount(0, { timeout: 10_000 })                        // 뒤에 보낸 fresh 조회만 받아들인 확인을 무른다(signInLatch 표)
})
