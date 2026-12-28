// D474 · D699 1 — 줄 안의 로그인 카드를 **실제 백엔드**에 대고 잰다: 로그인 POST · 스트림(WS)이 Vite 프록시(`changeOrigin`)를 지나 `local_ui_verdict` 를 통과하고,
// 가짜 CLI 의 출력 · 입력 · 종료가 xterm 으로 오가며, 끝나면 세션도 프로세스도 남지 않는다. 스텁으로는 이 길을 못 잰다 — 판정이 프록시가 다시 쓴 Host · 전달 헤더에 달려 있다.
//
// 가짜 하네스: 격리 백엔드의 PATH 맨 앞에 `claude.cmd`(auth login = 코드를 읽고 샌드박스 홈의 `.claude\.credentials.json` 표지를 만든다)가 서 있다. 진짜 자격은 없고
// 사용자의 홈 · .claude* 폴더는 읽지도 쓰지도 않는다(가짜 스크립트는 홈이 샌드박스가 아니면 아무것도 쓰지 않고 끝낸다).
// 격리 백엔드는 `NABLA_MOCK=1` 이라 공식 상태 명령(`claude auth status`)이 봉인되어 있다(`usage._mock_sealed` — 이 기계의 OAuth 토큰으로 벤더를 부르지 않게). 그래서
// 서버는 자격 파일이 생긴 것만 알고 어느 계정인지는 읽지 못한다(`uniqueness_verified: false`) - 카드는 로그인됐다고 말하지 않고 기한 뒤 `Couldn't confirm sign-in` 에 선다.
// 확인된 로그인에서 카드가 접히는 것은 agent-login-terminal.spec.js 가, 공식 상태 명령 경로는 pytest(identity · auth_probe_state)가 잰다.
//
// 그런 인스턴스가 아니면 건너뛴다 — 켜는 법(상주 :8000 · :5173 은 건드리지 않는다):
//   1. 격리 루트: `git archive HEAD registry structures agents | tar -x -C <루트>`
//   2. 샌드박스 폴더 <S>: <S>\fakebin\claude.cmd(+ 로그인 스크립트)와 빈 <S>\home — 경로에 `login-e2e` 가 들어야 한다(가짜 스크립트의 안전 장치).
//      가짜 CLI 는 `tests/fixtures/login-e2e/` 의 두 파일(`claude.cmd` · `fake-claude.mjs`)을 <S>\fakebin 에 복사한 것이다(D640 - 실제 `claude auth login` 처럼 승인 페이지
//      주소 한 줄과 `Paste code here if prompted > ` 를 찍는다. 주소의 질의 값은 꾸민 것이고 브라우저는 띄우지 않는다).
//      `claude auth login` 은 창 없는 도우미 하나(명령줄에 `login-e2e-helper` 가 든 잠자는 프로세스)를 띄워 둔 채 코드를 읽고 표지를 쓰고 0 으로 끝난다 —
//      진짜 CLI 가 남길 수 있는 자손 자리다. 이 스펙은 카드가 접힌 뒤 그 도우미까지 프로세스 목록에서 사라졌는지 잰다(Windows `Get-CimInstance`).
//      띄우는 스크립트 · 셸의 명령줄에는 `login-e2e` 를 넣지 않는다(그 목록에 섞인다) — 경로는 환경 변수로 넘긴다.
//      <S>\home 에는 표지 파일 `.nabla-login-e2e-sandbox` 도 만든다(빈 **일반 파일** - 폴더 · 링크는 안 된다). <S> 는 일반 로컬 드라이브 경로여야 한다(UNC · `\\?\` 확장 경로 · 점이나 공백으로 끝나는 이름은
//      철자만으로 거절). 이 스펙은 그 표지가 있고 경로가 실제 홈 · 설정 폴더가 아니고(링크 · 8.3 짧은 이름 · 대소문자는 정식 경로와 폴더 식별자로 푼다) `.claude` 가 샌드박스 밖으로 새지 않고
//      확인에 실패하지 않을 때만 돈다 — 환경 변수 하나가 틀려서 진짜 `.credentials.json` 을 지우는 일이 없게(`login-sandbox.js` 의 `sandboxProblem`, 시험은 login-sandbox-guard.spec.js).
//   3. 백엔드: NABLA_ROOT=<루트> NABLA_DATABASE_URL= NABLA_MOCK=1 NABLA_ALLOWED_ORIGINS=http://localhost:<web> USERPROFILE=<S>\home HOME=<S>\home
//      PATH=<S>\fakebin;<venv>\Scripts;<node>;<System32>;<Windows>, `python -m uvicorn backend.main:app --port <api>` (기본 로그 레벨 — `--log-level debug` 면 로그인이 거절된다)
//      ⚠️ 셸에 이미 있는 CLAUDE_CONFIG_DIR 은 지우고 띄운다 — Nabla 는 사용자 환경 변수를 자식에 그대로 넘기므로 실제 설정 폴더를 가리킬 수 있다.
//   4. 화면: `NABLA_API_PROXY=http://localhost:<api> npm run dev -- --port <web> --strictPort`
//   5. 이 스펙: NABLA_E2E_FAKE_CLAUDE_HOME=<S>\home NABLA_ROOT=<루트> NABLA_MOCK_E2E=1 NABLA_BASE_URL=http://localhost:<web> NABLA_API_URL=http://localhost:<api>
//      npx playwright test tests/agent-login-terminal-real.spec --workers=1
import { test, expect } from './nablaTest.js'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { openConnectAgents, pickProvider } from './frame.js'
import { resetSandboxMark } from './login-sandbox.js'

const HOME = process.env.NABLA_E2E_FAKE_CLAUDE_HOME
const MARK = HOME ? resolve(HOME, '.claude', '.credentials.json') : ''

test.describe('the sign-in card against a real backend and a fake CLI', () => {
  test.skip(!HOME, 'needs an isolated backend whose PATH starts with the fake claude.cmd (see the header); set NABLA_E2E_FAKE_CLAUDE_HOME')
  test.describe.configure({ mode: 'serial' })

  // 표지 파일 하나 — 매번 로그인 전에서 시작한다. 변수가 **있는데** 샌드박스가 아니면 건너뛰지 않고 지우기 전에 던진다(`login-sandbox.js`) - 잘못된 값이 조용히 지나가면 진짜 파일이 지워질 수 있다.
  test.beforeEach(() => { resetSandboxMark(HOME) })

  /** Providers 에서 Claude 를 고른다 - 기본 공급자는 홈에 카드가 없다(D769) */
  async function openClaude(page) {
    // 카드의 `Open browser` 가 여는 주소를 센다 - 실제 창을 띄우지 않는다
    await page.addInitScript(() => { window.__opened = []; window.open = (...args) => { window.__opened.push(args); return null } })
    await page.goto('/')
    const setup = await openConnectAgents(page)
    await pickProvider(setup, 'sub-claude')
    await expectSignedOut(setup)                                             // 샌드박스 홈에 표지가 없으니 로그인 전이다
    return setup
  }
  const signInButton = (setup) => setup.getByTestId('connect-account-claude-action')
  const expectSignedOut = async (setup) => {
    await expect(signInButton(setup)).toHaveText('Sign in', { timeout: 20_000 })
    await expect(setup.getByTestId('connect-pick-sub-claude')).toContainText('Signed out')
  }
  /** Sign in 을 누르고 승인 단계까지 기다린다 - 서버가 화면에서 승인 페이지를 찾아 카드에 넘겼다(허용 목록의 claude.com) */
  async function startSignIn(setup) {
    await signInButton(setup).click()
    const card = setup.getByTestId('connect-sub-claude').getByTestId('sign-in-card')
    await expect(card).toHaveAttribute('data-stage', 'approve', { timeout: 25_000 })
    return card
  }

  const loginSessions = (page) => page.evaluate(async () => {
    const r = await fetch('/api/terminals')
    return (await r.json()).terminals.filter((t) => t.login)
  })

  // 이 PC 의 프로세스 목록에서 가짜 로그인이 띄운 것 — 명령줄에 샌드박스 이름(`login-e2e`)이 든 것과, 못 펴는 shim 을 감싼 `cmd.exe /c claude auth login`.
  // 가짜 CLI 는 끝나기 전에 창 없는 도우미(명령줄에 `login-e2e-helper`)를 남긴다 — 카드가 접힌 뒤 이 목록이 비어야 한다(남는 프로세스 0)
  const sandboxProcesses = () => {
    const script = "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*login-e2e*' -or ($_.Name -eq 'cmd.exe' -and $_.CommandLine -like '*claude auth login*') } | " +
      "Where-Object { $_.CommandLine -notlike '*Get-CimInstance*' } | ForEach-Object { \"$($_.ProcessId) $($_.Name)\" }"
    const out = execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], { encoding: 'utf8' })
    return out.split(/\r?\n/).map((s) => s.trim()).filter(Boolean)
  }

  test('cancelling half way ends the real process and leaves the provider signed out', async ({ page }) => {
    const setup = await openClaude(page)
    const card = await startSignIn(setup)
    await expect(card.getByTestId('sign-in-terminal')).toHaveAttribute('data-open', 'false')      // 터미널은 접혀 있다
    await expect(page.getByRole('dialog')).toHaveCount(0)                    // 창이 아니다
    const live = await loginSessions(page)                                   // 로컬 UI 에게는 목록에 보인다
    expect(live).toHaveLength(1)
    expect(live[0].login).toBe('claude')
    expect(live[0].agent_id).toBeNull()
    // 승인 주소(질의 값)는 목록 GET 에 없다 - WS 사건으로만 나간다. 세션 정보의 `sign_in.pages` 는 벤더 표의 호스트 · 경로뿐이다
    expect(JSON.stringify(live)).not.toContain('state=')
    expect(live[0].sign_in.kind).toBe('page')

    await card.getByTestId('sign-in-cancel').click()
    await expect(card).toHaveCount(0)
    await expect.poll(async () => (await loginSessions(page)).length, { timeout: 15_000 }).toBe(0)   // 서버가 세션을 회수했다
    await expect.poll(sandboxProcesses, { timeout: 15_000 }).toEqual([])    // CLI · cmd.exe · 도우미가 하나도 남지 않았다
    expect(existsSync(MARK)).toBe(false)                                     // 로그인은 끝나지 않았다
    await expectSignedOut(setup)
  })

  test('the card opens the sign-in page and takes the pasted code; nothing is left running, and it does not claim a sign-in this server cannot check', async ({ page }) => {
    test.setTimeout(150_000)                                                 // 카드가 확인을 기다리는 30초가 들어 있다
    const setup = await openClaude(page)
    const card = await startSignIn(setup)
    expect(sandboxProcesses().length).toBeGreaterThan(0)                    // 가짜 CLI 와 그것이 남길 도우미가 돌고 있다 - 아래 0 이 빈 측정이 아니다

    // Open browser 한 번 → 승인 페이지(가로챈 window.open) - 실제 서버의 허용 목록을 지난 주소다
    await card.getByTestId('sign-in-open').click()
    const opened = await page.evaluate(() => window.__opened)
    expect(opened).toHaveLength(1)
    const url = new URL(opened[0][0])
    expect([url.protocol, url.hostname, url.pathname]).toEqual(['https:', 'claude.com', '/cai/oauth/authorize'])
    expect(opened[0].slice(1)).toEqual(['_blank', 'noopener,noreferrer'])

    // CLI 가 붙여 넣을 코드를 기다린다 - 카드의 칸이 PTY 로 보낸다(터미널을 펼 일이 없다)
    const field = card.getByLabel('Code from the sign-in page')
    await field.fill('424242')
    await field.press('Enter')
    await expect.poll(() => existsSync(MARK), { timeout: 20_000 }).toBe(true)   // 친 글이 CLI 까지 갔다 - 가짜 CLI 는 코드를 읽은 뒤에만 표지를 쓴다

    // 끝난 세션은 곧바로 회수된다 — 서버에 로그인 세션이 남지 않고, CLI 가 남긴 도우미까지 이 PC 의 프로세스 목록에서 사라진다
    await expect.poll(async () => (await loginSessions(page)).length, { timeout: 15_000 }).toBe(0)
    await expect.poll(sandboxProcesses, { timeout: 15_000 }).toEqual([])
    // 자격 파일은 생겼지만 어느 계정인지 모른다 - `Signed in` 이라고 하지 않고, 기한이 지나면 확인하지 못했다고 말한다
    await expect(card).toHaveAttribute('data-stage', 'checking-sign-in')
    await expect(card.getByTestId('sign-in-step')).toHaveText("Couldn't confirm sign-in", { timeout: 45_000 })
    await expect(card.getByTestId('sign-in-retry')).toBeVisible()
    await card.getByTestId('sign-in-cancel').click()
    await expect(card).toHaveCount(0)
    await expect(setup.getByTestId('connect-pick-sub-claude')).toContainText('Checking sign-in')
  })
})
