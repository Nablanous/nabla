// 본인의 다른 컴퓨터의 제공자(D883) - Providers 에서 컴퓨터를 고르면 그 컴퓨터의 계정이 서고, 로그인을 여기서 끝낸다.
//
// 재는 것
//   · 컴퓨터가 하나면 고르기가 없다. 둘이면 제목 옆에 이 PC 의 이름으로 서고, 고른 컴퓨터의 이름이 상세 · 확인 창 · 로그인 카드에 선다.
//   · 로그인은 누른 때에만 시작하고, 카드에는 그 컴퓨터가 준 주소 · 코드 · 단계만 선다. 이 앱의 표에 없는 주소는 열 수 없다. 로그인된 Codex 는 먼저 로그아웃된다고 묻는다.
//   · 연결이 끊기면 그렇게 말하고 같은 번호로 되묻는다. 카드를 닫거나 이 PC 로 돌아가거나 되묻기를 그만두면 그 로그인을 끝낸다.
//   · 목록이 새로 읽히며 그 계정이 빠졌다 돌아와도 카드는 그대로이고, 사람이 누르지 않은 로그인은 시작하지 않는다.
//   · 꺼진 컴퓨터 · 연결하지 않은 컴퓨터 · 거절은 한 줄로 말한다. 이 앱의 로그인 화면으로 튀지 않는다.
// 다른 컴퓨터의 답은 모두 스텁이다(그 컴퓨터가 실제로 하는 일은 tests/surface/test_away_sign_in.py 가 잰다). 격리 인스턴스에서 돌린다:
//   python scripts/browser_tests.py providers-other-computer.spec.js
import { test, expect } from './nablaTest.js'
import { openAgents } from './agentsTab.js'
import { ACCOUNTS, LAPTOP, PAGE, account, ends, pick, starts, twoComputers } from './otherComputerFixture.js'

async function openProviders(page) {
  await openAgents(page)
  await page.getByTestId('agent-hub-connect-open').click()
  await expect(page.getByTestId('agent-hub-setup')).toBeVisible()
}
async function openLaptop(page) {
  await openProviders(page)
  await page.getByTestId('providers-computer-trigger').click()
  await page.getByTestId('providers-computer-option-dev_laptop').click()
  await expect(page.getByTestId('other-computer')).toBeVisible()
  return page.getByTestId('other-computer')
}

test('with one computer nothing is added, and with two the list says whose it is', async ({ page }) => {
  const away = await twoComputers(page, { devices: [] })
  await openProviders(page)
  await expect(page.getByTestId('connect-list')).toBeVisible()
  await expect(page.getByTestId('providers-computer')).toHaveCount(0)
  expect(away.asked).toEqual([])

  await page.unroute('**/api/connect/devices')
  await page.route('**/api/connect/devices', (route) => route.fulfill({ json: { devices: [LAPTOP] } }))
  await page.reload()
  await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
  await page.getByTestId('agent-hub-connect-open').click()
  await expect(page.getByTestId('providers-computer-trigger')).toHaveText('Office PC')
  await expect(page.getByTestId('agent-hub-connect')).toBeVisible()
  expect(away.asked).toEqual([])                                                  // 고르기 전에는 다른 컴퓨터에 아무것도 묻지 않는다

  await page.getByTestId('providers-computer-trigger').click()
  await expect(page.getByTestId('providers-computer-pin-dev_laptop')).toHaveCount(0)
  await page.getByTestId('providers-computer-option-dev_laptop').click()
  await expect(page.getByTestId('providers-computer-trigger')).toHaveText('Laptop')
  const other = page.getByTestId('other-computer')
  await expect(other.locator('.provider-pick')).toHaveCount(4)
  await expect(other.locator('.provider-pick')).toHaveText([/Claude/, /ChatGPT.*Account signed out/, /Kimi Code.*Off/, /OpenCode.*Signed out/])
  await expect(other.getByTestId('connect-add')).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-connect')).toBeHidden()

  await pick(other, 'codex')
  await expect(other.getByTestId('other-provider-computer')).toHaveText('On Laptop')
  await expect(other.getByTestId('other-account-codex')).toContainText('Signed out')
  await expect(other.getByTestId('other-account-codex-work')).toContainText('Work')
  await expect(other.getByTestId('other-account-codex-work-sign-in')).toHaveCount(0)
  await pick(other, 'opencode')
  await expect(other.getByTestId('other-account-opencode-meta')).toHaveText('Signed out · Sign in on Laptop')
  await expect(other.getByRole('button', { name: /Sign in/ })).toHaveCount(0)
  expect(starts(away)).toEqual([])

  // 다른 화면과 함께 쓰는 컴퓨터 고름은 그대로다
  expect(await page.evaluate(() => localStorage.getItem('nabla.connect.selectedHostId'))).toBeNull()
  await page.getByTestId('providers-computer-trigger').click()
  await page.getByTestId('providers-computer-option-dev_self').click()
  await expect(other).toHaveCount(0)
  await expect(page.getByTestId('agent-hub-connect')).toBeVisible()
})

test('Codex signs in on the other computer: the code and the page stand here, and it is signed in when that computer says so', async ({ page }) => {
  const away = await twoComputers(page)
  const other = await openLaptop(page)
  await pick(other, 'codex')
  await other.getByTestId('other-account-codex-sign-in').click()
  const card = other.getByTestId('away-sign-in')
  await expect(card.getByTestId('sign-in-step')).toHaveText('Starting the sign-in to ChatGPT on Laptop…')
  await expect.poll(() => starts(away).length).toBe(1)
  expect(starts(away)[0]).toEqual({ agent_id: 'codex', attempt: expect.stringMatching(/^[0-9a-f]{32}$/) })

  away.next = { stage: 'approve', url: PAGE, code: 'CODE-12345' }
  await expect(card.getByTestId('sign-in-code-value')).toHaveText('CODE-12345')
  await expect(card.getByTestId('sign-in-detail')).toHaveText('Signs in to ChatGPT on Laptop')
  await expect(card.getByTestId('sign-in-page')).toHaveText('auth.openai.com/codex/device')
  await expect(card.getByTestId('sign-in-note')).toHaveText('Turn on device code sign-in in ChatGPT security settings first.')
  await page.context().route('https://auth.openai.com/**', (route) => route.fulfill({ contentType: 'text/html', body: '<title>stub</title>' }))
  const popup = page.context().waitForEvent('page')
  await card.getByTestId('sign-in-open').click()
  expect((await popup).url()).toBe(PAGE)

  away.next = { stage: 'checking' }
  await expect(card).toHaveAttribute('data-stage', 'checking-sign-in')
  await expect(card).not.toContainText('Signed in')
  away.accounts = ACCOUNTS.map((row) => (row.id === 'codex' ? account('codex', 'codex', { status: { email: 'demo@example.com' } }) : row))
  away.next = { stage: 'signed_in' }
  await expect(page.getByRole('status').filter({ hasText: 'Signed in to ChatGPT on Laptop' })).toBeVisible()
  await expect(card).toHaveCount(0)
  await expect(other.getByTestId('other-account-codex-sign-in')).toHaveCount(0)
  await expect(other.getByTestId('connect-pick-codex')).not.toContainText('Account signed out')
  expect(starts(away)).toHaveLength(1)
  expect(ends(away)).toEqual([])
})

test('an account that is still signed in says that it is signed out first, and starts only on a yes', async ({ page }) => {
  const away = await twoComputers(page)
  const other = await openLaptop(page)
  await pick(other, 'codex')
  const again = async (id) => {
    await other.getByTestId(`other-account-${id}`).getByRole('button', { name: /More actions/ }).click()
    await page.getByRole('menuitem', { name: 'Sign in again' }).click()
  }
  await again('codex-work')
  const ask = page.getByRole('dialog', { name: 'Sign in again to ChatGPT on Laptop?' })
  await expect(ask).toContainText('This signs the account out there first.')
  await ask.getByRole('button', { name: 'Cancel' }).click()
  await expect(ask).toHaveCount(0)
  expect(starts(away)).toEqual([])
  await again('codex-work')
  await ask.getByRole('button', { name: 'Sign in again' }).click()
  await expect.poll(() => starts(away).map((body) => body.agent_id)).toEqual(['codex-work'])

  // 로그인된 채 새로 할 수 있는 것은 묻지 않는다
  await pick(other, 'claude')
  await again('claude')
  await expect.poll(() => starts(away).map((body) => body.agent_id)).toEqual(['codex-work', 'claude'])
  await expect.poll(() => ends(away)).toEqual([starts(away)[0].attempt])          // 다른 것을 시작하면 앞의 것은 끝난다
})

test('a code from the page goes to that computer, and a refused one starts over with a new number', async ({ page }) => {
  const url = 'https://claude.com/cai/oauth/authorize?code=true&state=SYNTHETIC'
  const away = await twoComputers(page, { accounts: [account('claude', 'claude', { status: { logged_in: false } })], next: { stage: 'approve', url, paste: true } })
  const other = await openLaptop(page)
  await other.getByTestId('other-account-claude-sign-in').click()
  const card = other.getByTestId('away-sign-in')
  const field = card.getByLabel('Code from the sign-in page')
  await expect(field).toBeFocused()
  await expect(card.getByTestId('sign-in-page')).toHaveText('claude.com')         // 질의가 붙은 주소는 호스트만 보인다
  await field.fill('SYNTHETIC-CODE#STATE')
  await field.press('Enter')
  await expect.poll(() => away.asked.filter(([, path]) => path.endsWith('/code')).map(([, , body]) => body)).toEqual([{ code: 'SYNTHETIC-CODE#STATE' }])
  await expect(card).toHaveAttribute('data-stage', 'checking-sign-in')
  away.next = { stage: 'approve', url, paste: true, rejected: true }
  await expect(card.getByTestId('sign-in-step')).toHaveText("That code didn't work")
  away.next = { stage: 'approve', url, paste: true }
  await card.getByTestId('sign-in-retry').click()
  await expect(field).toBeVisible()
  await expect(field).toHaveValue('')
  await expect.poll(() => starts(away).length).toBe(2)
  const [first, second] = starts(away).map((body) => body.attempt)
  expect(second).not.toBe(first)
  await expect.poll(() => ends(away)).toEqual([first])
})

test('a page this app does not know cannot be opened, whatever that computer says', async ({ page }) => {
  await twoComputers(page, { next: { stage: 'approve', url: 'https://auth.openai.com.evil.example/codex/device', code: 'CODE-12345' } })
  const other = await openLaptop(page)
  await pick(other, 'codex')
  await other.getByTestId('other-account-codex-sign-in').click()
  const card = other.getByTestId('away-sign-in')
  await expect(card).toHaveAttribute('data-stage', 'new-page')
  await expect(card).not.toContainText('evil')
  await expect(card).not.toContainText('CODE-12345')
  await expect(card.getByTestId('sign-in-open')).toHaveCount(0)
})

test('a lost connection is said and asked again under the same number; closing the card ends the sign-in there', async ({ page }) => {
  const away = await twoComputers(page, { next: { stage: 'approve', url: PAGE, code: 'CODE-12345' } })
  const other = await openLaptop(page)
  await pick(other, 'codex')
  await other.getByTestId('other-account-codex-sign-in').click()
  const card = other.getByTestId('away-sign-in')
  await expect(card).toHaveAttribute('data-stage', 'approve')
  away.refuse = { status: 502, code: 'connection_lost', detail: 'The connection was lost' }
  await expect(card.getByTestId('sign-in-step')).toHaveText('Lost the connection to Laptop', { timeout: 15_000 })
  away.refuse = null
  await expect(card.getByTestId('sign-in-code-value')).toBeVisible({ timeout: 10_000 })
  expect(starts(away)).toHaveLength(1)
  await card.getByTestId('sign-in-cancel').click()
  await expect(card).toHaveCount(0)
  await expect.poll(() => ends(away)).toEqual([starts(away)[0].attempt])

  // 이 PC 로 돌아가도 끝난다
  await other.getByTestId('other-account-codex-sign-in').click()
  await expect(card).toHaveAttribute('data-stage', 'approve')
  await page.getByTestId('providers-computer-trigger').click()
  await page.getByTestId('providers-computer-option-dev_self').click()
  await expect.poll(() => ends(away)).toEqual(starts(away).map((body) => body.attempt))
})

test('a list that misses the account neither ends its sign-in nor starts another', async ({ page }) => {
  const away = await twoComputers(page, { next: { stage: 'approve', url: PAGE, code: 'CODE-12345' } })
  const other = await openLaptop(page)
  await pick(other, 'codex')
  await other.getByTestId('other-account-codex-sign-in').click()
  const card = other.getByTestId('away-sign-in')
  await expect(card.getByTestId('sign-in-code-value')).toBeVisible()
  const reads = () => away.asked.filter(([, path]) => path === 'provider-accounts').length
  const reread = async (accounts) => {
    const before = reads()
    away.accounts = accounts
    await page.getByTestId('other-computer-refresh').click()
    await expect.poll(reads).toBeGreaterThan(before)
    await expect(other.getByTestId('other-account-codex-work')).toHaveCount(accounts.some((row) => row.id === 'codex-work') ? 1 : 0)
  }
  // 그 계정만 빠진 목록, 모두 빠진 목록, 다시 온 목록
  for (const accounts of [ACCOUNTS.filter((row) => row.id !== 'codex'), [], ACCOUNTS]) {
    await reread(accounts)
    await expect(card.getByTestId('sign-in-code-value')).toHaveText('CODE-12345')
  }
  expect([starts(away).length, ends(away)]).toEqual([1, []])

  // 이미 이어진 계정이면 그 컴퓨터가 새 등록을 거둔다. 까닭은 카드가 사람이 닫을 때까지 말한다
  away.accounts = ACCOUNTS.filter((row) => row.id !== 'codex')
  away.next = { stage: 'duplicate' }
  await expect(card.getByTestId('sign-in-step')).toHaveText('This account is already connected')
  await reread(ACCOUNTS.filter((row) => row.id !== 'codex'))
  await expect(card).toBeVisible()
  await card.getByTestId('sign-in-cancel').click()
  await expect(other.getByTestId('other-account-codex')).toHaveCount(0)
  away.next = { stage: 'approve', url: PAGE, code: 'CODE-99999' }
  await reread(ACCOUNTS)
  await expect(other.getByTestId('other-account-codex')).toBeVisible()
  await expect(card).toHaveCount(0)
  expect([starts(away).length, ends(away)]).toEqual([1, []])
})

test('a sign-in this screen gives up on is ended there too', async ({ page }) => {
  const away = await twoComputers(page, { next: { stage: 'approve', url: PAGE, code: 'CODE-12345' } })
  const other = await openLaptop(page)
  await pick(other, 'codex')
  await other.getByTestId('other-account-codex-sign-in').click()
  const card = other.getByTestId('away-sign-in')
  await expect(card.getByTestId('sign-in-code-value')).toBeVisible()
  // 바쁜 것은 되묻는다
  away.refuse = (method, path) => method === 'GET' && path.startsWith('provider-sign-ins/') && { status: 429, code: 'busy', detail: 'That computer is busy right now' }
  const asked = () => away.asked.filter(([method, path]) => method === 'GET' && path.startsWith('provider-sign-ins/')).length
  const before = asked()
  await expect.poll(asked, { timeout: 10_000 }).toBeGreaterThan(before + 1)
  await expect(card.getByTestId('sign-in-code-value')).toBeVisible()
  expect(ends(away)).toEqual([])
  away.refuse = (method, path) => method === 'GET' && path.startsWith('provider-sign-ins/') && { status: 502, code: 'computer_failed', detail: 'That computer could not do this' }
  await expect(card.getByTestId('sign-in-detail')).toHaveText('That computer could not do this', { timeout: 10_000 })
  await expect.poll(() => ends(away)).toEqual([starts(away)[0].attempt])
  away.refuse = null
  await card.getByTestId('sign-in-retry').click()
  await expect(card.getByTestId('sign-in-code-value')).toBeVisible()
  expect([starts(away).length, ends(away).length]).toEqual([2, 1])
})

test('that computer closing the sign-in, or refusing it, is said in one line', async ({ page }) => {
  const away = await twoComputers(page, { next: { stage: 'ended' } })
  const other = await openLaptop(page)
  await pick(other, 'codex')
  await other.getByTestId('other-account-codex-sign-in').click()
  const step = other.getByTestId('sign-in-step')
  await expect(step).toHaveText('The sign-in was closed on Laptop')
  away.refuse = (method) => method === 'POST' && { status: 429, detail: 'Finish the other sign-ins on that computer first' }
  await other.getByTestId('sign-in-retry').click()
  await expect(step).toHaveText("Sign-in didn't finish")
  await expect(other.getByTestId('sign-in-detail')).toHaveText('Finish the other sign-ins on that computer first')
  await other.getByTestId('sign-in-cancel').click()
  await expect(other.getByTestId('away-sign-in')).toHaveCount(0)
})

test('a computer that is off, unlinked or older says so, and this app stays signed in', async ({ page }) => {
  const away = await twoComputers(page)
  away.refuse = { status: 503, code: 'computer_offline', detail: 'That computer is off or not connected' }
  const other = await openLaptop(page)
  await expect(other.getByTestId('other-computer-error')).toContainText('That computer is off or not connected')
  away.refuse = { status: 409, code: 'not_connected', detail: 'Connect to that computer first' }
  await other.getByTestId('other-computer-again').click()
  await expect(other.getByTestId('other-computer-error')).toContainText('Connect to that computer first')
  await other.getByRole('button', { name: 'Connect' }).click()
  await expect(other.getByTestId('other-computer-error')).toContainText('Approve 4821 on Laptop, then connect again')
  away.refuse = null
  await page.getByTestId('other-computer-refresh').click()
  await expect(other.locator('.provider-pick')).toHaveCount(4)

  // 읽은 목록은 다음 읽기가 실패해도 남는다. 이음이 까닭이면 다시 이어 승인을 새로 청하고(앞에서 잇다 만 말은 남지 않는다), 나머지는 다시 묻는다
  const stale = other.getByTestId('other-computer-stale')
  for (const [status, code, detail, next] of [
    [403, 'remote_access_needed', 'Allow Remote access for this computer there first', 'Connect'],
    [403, 'client_not_approved', 'This device is not approved on the other computer', 'Connect'],
    [409, 'update_needed', 'Update Nabla on that computer to do this from here', 'Retry'],
  ]) {
    away.refuse = { status, code, detail }
    await page.getByTestId('other-computer-refresh').click()
    await expect(stale).toHaveText(new RegExp(`^${detail}\\s*${next}$`))
    await expect(other.locator('.provider-pick')).toHaveCount(4)
  }
  await expect(page.getByTestId('access-gate')).toHaveCount(0)
  away.refuse = null
  await other.getByRole('button', { name: 'Retry' }).click()
  await expect(stale).toHaveCount(0)
})
