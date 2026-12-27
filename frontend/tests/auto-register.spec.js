// S5 agent-registration — 자동 등록과 로그인 상태 3상 (D110 · D498). 격리 인스턴스에서 돈다(상주 포트에서 돌리지 않는다).
//
// ⚠️ **Probe 를 누르지 않는다.** 편마다 모델을 한 번 부르는 자리라 회귀망이 만질 곳이 아니다.
// 여기서 잠그는 것은 셋이다. ① 앱이 열리면 자동 등록이 **한 번** 돈다 - 어느 탭도 열기 전에, 탭을 몇 번 오가도 더 없다(과금 0 인 경로, D498 이 D151 1 을 개정).
// ② 이 기계는 이미 다 등록돼 있으므로 그 호출이 로스터를 **안 바꾼다**(멱등).
// ③ `logged_in` 의 `false`(안 됐다)와 `null`(모른다)이 화면에서 **다르게** 보인다.
import { test, expect } from './nablaTest.js'
import { stubLoginTerminal } from './login-terminal.js'
import { openAgentPage, routinesTab } from './agentHub.js'
import { railItem } from './frame.js'
import { engineDraft, stubEngineChat } from './engineFixture.js'
import { ONBOARDING_DONE } from './people.js'

const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'

test.describe('S5 — auto register', () => {
  test('the app registers what this machine has once when it opens, on any tab, without changing an already-full roster', async ({ page, request }) => {
    const before = await (await request.get(`${API}/api/registry/roster`)).json()

    const calls = []
    page.on('request', (r) => {
      if (r.url().endsWith('/api/registry/roster/adopt-all')) calls.push({ method: r.method(), body: r.postDataJSON() })
    })
    await page.goto('/')
    // 앱이 열리면 부른다 - Agent Hub 를 열기 전이다. 본문은 비어 있다(confirm 을 보내지 않는 자동 길 - 신뢰 규칙 그대로)
    await expect.poll(() => calls.length, { timeout: 20_000 }).toBe(1)
    expect(calls[0]).toEqual({ method: 'POST', body: {} })

    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await expect(page.getByTestId('agents-heading')).toBeVisible()
    await page.waitForTimeout(1200)
    expect(calls).toHaveLength(1)                       // 탭에 들어와도 더 부르지 않는다

    // 탭을 떠났다 돌아와도 다시 안 돈다 — 앱 수명당 한 번이다.
    // (레일 항목으로 고른다 — 카드마다 `Chat` 버튼이 또 있어서 이름만으로는 안 좁혀진다. 레일 항목에는 보이는 글자가 없어 `hasText` 로는 못 가른다)
    await railItem(page, 'Chat').click()
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).first().click()
    await routinesTab(page).click()
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).first().click()
    await page.waitForTimeout(600)
    expect(calls).toHaveLength(1)

    const after = await (await request.get(`${API}/api/registry/roster`)).json()
    expect(after.map((a) => a.id).sort()).toEqual(before.map((a) => a.id).sort())
  })

  test('login dots keep three states and only documented login commands offer Login', async ({ page, request }) => {
    const roster = await (await request.get(`${API}/api/registry/roster`)).json()
    const state = {}
    for (const a of roster) {
      const s = await (await request.get(`${API}/api/registry/roster/${a.id}/status`)).json()
      state[a.id] = s
    }
    const cannotTell = Object.keys(state).filter((id) => state[id].logged_in === null)
    const notLoggedIn = Object.keys(state).filter((id) => state[id].logged_in === false)
    test.skip(!cannotTell.length && !notLoggedIn.length,
      '이 기계의 모든 에이전트가 로그인돼 있어 구분할 것이 없다')

    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    await expect(page.getByTestId('agents-heading')).toBeVisible()

    // ⚠️ 예전에는 `logged_in !== false` 를 전부 초록으로 칠해 "모른다" 가 "로그인 됨" 으로
    //    보였다. 그 회귀를 여기서 막는다 — 모름은 `Signed out` 을 띄우지 않고, 로그인 안 됨만 Signed out 을 보인다.
    // D705 - 특화 에이전트는 Agents 묶음의 줄이, 기본 공급자는 Providers 의 왼쪽 줄이 상태를 말한다. 그 줄은 깔린 CLI 의 것이고(D760), API 에이전트는 제 키의 상세에 선다
    const byId = new Map(roster.map((a) => [a.id, a]))
    const isBase = (id) => byId.get(id)?.agent_class === 'base'
    const signedOut = /^Signed out$/
    const check = async (ids, rowOf, shown) => {
      for (const id of ids) {
        await expect(rowOf(id)).toBeVisible()
        if (shown) await expect(rowOf(id).getByText(signedOut).first()).toBeVisible()           // D699 - 줄의 낱말이 상태다(로그인은 상세의 띠 · ⋯ 가 연다)
        else await expect(rowOf(id).getByText(signedOut)).toHaveCount(0)
      }
    }
    const card = (id) => page.locator(`.agent-card[data-agent-id="${id}"]`)
    await check(cannotTell.filter((id) => !isBase(id)), card, false)
    await check(notLoggedIn.filter((id) => !isBase(id)), card, true)
    await page.getByTestId('agent-hub-connect-open').click()
    await expect(page.getByTestId('connect-add')).toBeVisible({ timeout: 15000 })                // 목록을 끝까지 읽었다
    const listed = (id) => isBase(id) && byId.get(id).runtime === 'cli' && state[id].installed === true
    const row = (id) => page.getByTestId('connect-list').locator(`[data-agent-id="${id}"]`)
    await check(cannotTell.filter(listed), row, false)
    await check(notLoggedIn.filter(listed), row, true)
  })

  test('Sign in opens the in-app sign-in card and starts status polling', async ({ page, request }) => {
    const roster = await (await request.get(`${API}/api/registry/roster`)).json()
    let target = null
    for (const a of roster) {
      const s = await (await request.get(`${API}/api/registry/roster/${a.id}/status`)).json()
      if (s.logged_in !== true && s.login_available) { target = a.id; break }
    }
    test.skip(!target, '로그인 안 된 에이전트가 없다 — 흐름을 시연할 대상이 없다')

    // 실제 로그인 명령이 뜨지 않게 로그인 요청을 반드시 가로챈다 - 세션 · 스트림 · 회수까지 스텁이다(login-terminal.js).
    await stubLoginTerminal(page)
    await page.goto('/')
    await page.getByRole('button', { name: 'Agent Hub', exact: true }).click()
    const polls = []
    // 경로로 센다 — 폴링 읽기는 `?fresh=1` 을 붙인다(S7). 옛 `url().endsWith('/status')` 는 폴링을 하나도 못 세어
    // 로그인 안 된 에이전트가 있는 기계에서 늘 빨강이었다(D118 감사 중 실측).
    page.on('request', (r) => {
      if (new URL(r.url()).pathname.endsWith(`/api/registry/roster/${target}/status`)) polls.push(r.url())
    })
    // D699 - 그 에이전트를 고르고 ⋯ › Sign in again(로그인 상태를 모르는 CLI 도 공식 명령이 있으면 선다). 기본 공급자의 상세는 Providers 가 연다(D705)
    await openAgentPage(page, roster.find((a) => a.id === target))
    await page.getByTestId('agent-detail-more').click()
    // 서버의 짧은 상태 읽기(UI 가 쓰는 것)가 공식 로그인을 말하지 않는 기계(WSL 의 CLI 따위)에서는 그 항목이 없다 - 시연할 대상이 없다.
    // 막 연 상세는 상태를 읽는 중일 수 있어 항목이 설 때까지 잠깐 기다린 뒤에 가른다
    await page.getByTestId('agent-detail-signin').waitFor({ timeout: 5000 }).catch(() => {})
    test.skip(await page.getByTestId('agent-detail-signin').count() === 0, '이 에이전트의 상태 읽기가 공식 로그인을 말하지 않는다')
    const reqP = page.waitForRequest(
      (r) => r.url().endsWith(`/api/registry/roster/${target}/login`) && r.method() === 'POST', { timeout: 8000 })
    await page.getByTestId('agent-detail-signin').click()
    const body = (await reqP).postDataJSON()
    expect(Object.keys(body).sort()).toEqual(['cols', 'rows'])                      // 본문은 창 크기뿐이다

    // 상세 안의 로그인 카드가 선다(창도 별도 콘솔도 아니다, D699 1) - 터미널 화면은 스텁이 흘린다(접힌 채)
    const pane = page.getByTestId('sign-in-card')
    await expect(pane).toBeVisible()
    await expect(pane.locator('.xterm-rows').first()).toContainText('Paste code:')
    // ⚠️ 자격증명을 넣지 않는다 — 로그인은 사람이 한다. 여기서 보는 것은 **창이 뜨고
    //    상태가 다시 읽히기 시작하는가** 뿐이다(auth_file 이 생기면 카드가 스스로 바뀐다).
    const seen = polls.length
    await page.waitForTimeout(4000)
    expect(polls.length).toBeGreaterThan(seen)

    // 카드를 닫는다(Cancel 이 로그인 프로세스를 거둔다). 확인되지 않은 시도의 결과는 화면을 떠나도 기다린다(D640 - 30초까지는 3초마다, 그 뒤로는 느리게)
    await pane.getByTestId('sign-in-cancel').click()
    await expect(pane).toHaveCount(0)
    await routinesTab(page).click()
    await expect(page.getByTestId('sign-in-card').filter({ visible: true })).toHaveCount(0)
  })
})

// 새 인증 계약(D508 · D510)을 가짜 응답으로 잰다. 실제 로그인·모델·프로브는 부르지 않는다.
test.describe('startup registration and access', () => {
  const added = [
    { id: 'startup-claude', name: 'Startup Claude', runtime: 'cli', engine: { model_id: 'startup-review' } },
    { id: 'startup-kimi', name: 'Startup Kimi', runtime: 'cli', engine: { model_id: 'startup-ready' } },
  ]

  async function fixture(page, status, initial = []) {
    let roster = [...initial]
    const calls = { adopts: [], executions: [] }
    page.on('request', (request) => {
      const path = new URL(request.url()).pathname
      if (/\/(?:probe|test)(?:\/|$)/.test(path) || path === '/api/runs') {
        if (request.method() === 'POST') calls.executions.push(path)
      }
    })
    await page.route('**/api/auth/status', (route) => route.fulfill({ json: status }))
    await page.route('**/api/auth/bootstrap', (route) => route.fulfill({ status: 403, json: { detail: 'Sign in first' } }))
    await page.route('**/api/registry/roster', (route) => route.fulfill({ json: roster }))
    await page.route('**/api/registry/roster/adopt-all', (route) => {
      calls.adopts.push(route.request().postDataJSON())
      roster = [...roster, ...added]
      return route.fulfill({ json: { added, skipped: [], errors: [], disabled_models: ['startup-review'] } })
    })
    await page.route('**/api/registry/roster/*/status*', (route) => route.fulfill({ json: {
      logged_in: !route.request().url().includes('startup-kimi'),
      readiness: { state: 'unknown' },
    } }))
    // 첫 실행 창(D740)은 first-run-window.spec.js 가 잰다 - 여기서는 기록을 끝낸 사람이라 창이 서지 않는다
    await page.route('**/api/onboarding', (route) => route.fulfill({ json: ONBOARDING_DONE }))
    return calls
  }

  // 첫 검색이 등록이 0 이던 뿌리에 들인 것은 토스트 없이 Agent Hub · Chat 에 그대로 보인다(D698 D11) - 등록은 한 번 돈다. 기록을 끝낸 사람에게는 첫 실행 창도 없다
  for (const remote of [false, true]) {
    test(`${remote ? 'self-hosted remote' : 'local'} owner registers once, shows no first-run card, and keeps plain Chat`, async ({ page }) => {
      const calls = await fixture(page, { authenticated: true, via: 'session', remote })
      await page.goto('/')
      await expect(page.getByTestId('runtime-chat')).toBeVisible()                 // Chat 은 엔진 칸 그대로다(D654 - Nabla 의 빈 대화 화면은 걷었다)
      await expect.poll(() => calls.adopts).toEqual([{}])
      await expect(page.getByTestId('first-run')).toHaveCount(0)
      await expect(page.getByTestId('toast')).toHaveCount(0)
      await expect(page.getByTestId('chat-no-agents')).toHaveCount(0)
      expect(calls.executions).toEqual([])

      await railItem(page, 'Agent Hub').click()
      await expect(page.getByTestId('agents-heading')).toBeVisible()
      await railItem(page, 'Chat').click()
      await railItem(page, 'Agent Hub').click()
      await expect(page.getByTestId('agents-heading')).toBeVisible()
      expect(calls.adopts).toEqual([{}])
      expect(calls.executions).toEqual([])
    })
  }

  test('an existing roster gets a toast and View opens Agent Hub', async ({ page }) => {
    const calls = await fixture(page, { authenticated: true, via: 'session' }, [{ id: 'existing', name: 'Existing' }])
    await page.goto('/')
    const toast = page.getByTestId('toast')
    await expect(toast).toContainText('Added 2 agents · 1 needs review')
    await expect(page.getByTestId('first-run')).toHaveCount(0)
    await toast.getByRole('button', { name: 'View', exact: true }).click()
    await expect(page.getByTestId('agents-heading')).toBeVisible()
    expect(calls.adopts).toEqual([{}])
    expect(calls.executions).toEqual([])
  })

  // 첫 실행 알림은 어느 화면 · 어느 창 크기에서도 누르는 것을 가리지 않는다(`lib/toastSpot.js`). 화면을 먼저 열어 두고 알림을 띄운다
  const places = [
    { name: 'a long Chat draft', open: async (page) => {
      await page.addStyleTag({ content: '[aria-label="Engine message"] { position: fixed; right: 24px; bottom: 24px; width: 60%; height: 260px }' })
      await expect(engineDraft(page)).toBeVisible()
    } },
    { name: 'a Chat toast that arrives later', later: (page) => page.evaluate(() => {
      // Chat 의 알림과 같은 짜임이고, 지금 알림이 선 자리의 윗부분에 글만 겹친다 - 비키지 않으면 통과하지 못한다
      const box = document.querySelector('[data-testid="toast"]').getBoundingClientRect()
      const viewport = document.createElement('div')
      viewport.dataset.slot = 'toast-viewport'
      viewport.style.cssText = `position: fixed; left: ${box.left}px; top: ${box.top - 30}px; width: ${box.width}px; height: 46px; z-index: 60`
      viewport.innerHTML = '<div style="height: 100%">Chat notice</div>'
      document.body.append(viewport)
    }) },
    { name: 'a terminal beside Chat', open: (page) => page.evaluate(() => {
      document.body.insertAdjacentHTML('beforeend', '<div class="xterm" data-keep-clear style="position: fixed; right: 0; top: 0; bottom: 0; width: 40%; z-index: 60"></div>')
    }) },
    { name: 'rows that open on a click', open: (page) => page.evaluate(() => {
      document.body.insertAdjacentHTML('beforeend', '<div data-keep-clear style="position: fixed; left: 0; right: 0; bottom: 0; height: 40%; cursor: pointer; z-index: 60"></div>')
    }) },
    { name: 'the approval rules', open: async (page) => {
      await page.evaluate(() => { location.hash = '#settings/approvals' })
      await expect(page.getByRole('button', { name: 'Add rule' })).toBeVisible()
    } },
  ]
  const coveredByToast = (page) => page.evaluate(() => {
    const toast = document.querySelector('[data-testid="toast"]')
    if (!toast) return ['no toast']
    const box = toast.getBoundingClientRect()
    const out = []
    toast.style.visibility = 'hidden'
    for (let x = box.left + 1; x < box.right; x += 4) {
      for (let y = box.top + 1; y < box.bottom; y += 4) {
        const el = document.elementFromPoint(x, y)
        const control = el?.closest('button, a[href], input, textarea, select, [role="switch"], [data-slot="toast-viewport"] > *, [data-keep-clear]')
        if (!el) out.push('outside the window')
        else if (control) out.push(control.getAttribute('aria-label') || control.textContent || control.tagName)
      }
    }
    toast.style.visibility = ''
    return [...new Set(out)]
  })
  for (const [width, height] of [[1440, 900], [960, 600], [600, 800]]) {
    for (const { name, open, later } of places) {
      test(`the first-run toast does not cover ${name} at ${width}x${height}`, async ({ page }) => {
        await page.setViewportSize({ width, height })
        await stubEngineChat(page)
        await fixture(page, { authenticated: true, via: 'session' }, [{ id: 'existing', name: 'Existing' }])
        let found
        const searching = new Promise((resolve) => { found = resolve })
        await page.route('**/api/registry/roster/adopt-all', async (route) => { await searching; await route.fallback() })
        await page.goto('/')
        await expect(railItem(page, 'Chat')).toBeVisible()
        if (open) await open(page)
        found()
        await expect(page.getByTestId('toast')).toContainText('Added 2 agents')
        if (later) await later(page)
        await expect.poll(() => coveredByToast(page), { timeout: 3000 }).toEqual([])
      })
    }
  }

  test('a local member sees the app without attempting host registration', async ({ page }) => {
    const calls = await fixture(page, { authenticated: true, via: 'account', remote: false,
      person: { user_id: 'usr_fixture', access_role: 'editor', name: 'Fixture member' } })
    await page.goto('/')
    await expect(page.getByRole('navigation', { name: 'Main', exact: true })).toBeVisible()
    await expect(railItem(page, 'Agent Hub')).toHaveCount(0)                      // 이 PC 의 에이전트는 주인의 것이다 - 멤버의 레일에는 없다
    expect(calls.adopts).toEqual([])
    expect(calls.executions).toEqual([])
  })

  test('the sign-in screen does not register host agents', async ({ page }) => {
    const calls = await fixture(page, { authenticated: false, remote: false })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: 'Sign in to Nabla', exact: true })).toBeVisible()
    expect(calls.adopts).toEqual([])
    expect(calls.executions).toEqual([])
  })

})
