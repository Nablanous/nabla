// 설치본의 Settings(S19) — 셸의 브리지(`window.nabla.desktop`)가 있을 때만 Usage polling · Model & benchmark data 토글이 선다. 브리지가 없으면(웹) 토글이 없다 —
// 상주의 토글은 추적되는 registry/settings.json 을 쓰게 되므로 웹에는 그리지 않는다. API 키는 Settings › Connections 가 OS 키링에 두므로
// 옛 절의 키 파일 문장(`.env` 경로 · plain text · (600))은 어느 쪽에도 없다(settings-connect.spec.js 가 그 절을 잰다).
// 브리지는 desktop-update.spec.js 의 fakeBridge 꼴로 심는다(셸의 preload 처럼 페이지를 읽을 때마다 선다, D148). 설정 · 키 목록은
// route 로 가짜 응답을 준다 — 어느 인스턴스로 돌려도 그 인스턴스의 설정 파일을 건드리지 않는다.
import { test, expect } from '@playwright/test'
import { railItem } from './frame.js'

const ENV_PATH = 'C:\\Users\\someone\\AppData\\Local\\Nabla\\data\\.env'
const TOGGLE = 'Check vendor usage every minute while Nabla is open'
const ABOUT = "Reads subscription quotas with each CLI's own sign-in."
const FORCED = 'Set by this build'
const SOURCES_TOGGLE = 'Refresh model and benchmark data daily'
const SOURCES_FORCED = 'Set by this build'

async function fakeBridge(page) {
  await page.addInitScript(() => {
    const status = { status: 'idle', current: '0.3.0', offered: null, progress: null, error: null, checkedAt: null,
      failedAt: null, disabled: false }
    window.nabla = {
      desktop: {
        version: '0.3.0',
        backendVersion: '0.3.0',
        getStatus: async () => status,
        onStatus: () => () => {},
        check: async () => status,
        download: async () => status,
        quitAndInstall: async () => ({ ok: true }),
      },
    }
  })
}

// settings — GET /api/settings 의 본문(PUT 이 그 위에 얹는다) · fileModeEnforced — 키 목록 응답의 file_mode_enforced(undefined 면 칸 없음)
async function fakeApi(page, { settings = {}, fileModeEnforced } = {}) {
  const state = { settings: { ...settings }, puts: [] }
  await page.route('**/api/**', async (route) => {
    if (/^\/api\/(auth|approvals)\//.test(new URL(route.request().url()).pathname)) return route.continue()
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/settings') {
      if (req.method() === 'PUT') {
        const body = req.postDataJSON()
        state.puts.push(body)
        state.settings = { ...state.settings, ...body }
      }
      return route.fulfill({ json: state.settings })
    }
    if (path === '/api/settings/api-keys') {
      return route.fulfill({ json: { keys: [], env_path: ENV_PATH,
        ...(fileModeEnforced === undefined ? {} : { file_mode_enforced: fileModeEnforced }) } })
    }
    if (path === '/api/platform-agents/del/candidates') return route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } })
    if (path === '/api/platform-agents') return route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } })
    if (path === '/api/chat/sessions') return route.fulfill({ json: { sessions: [] } })
    if (path === '/api/runs/active') return route.fulfill({ json: { runs: [] } })
    if (path === '/api/terminals') return route.fulfill({ json: { terminals: [] } })
    return route.fulfill({ json: [] })
  })
  return state
}

async function openSettings(page) {
  await page.goto('/')
  await railItem(page, 'Settings').click()                        // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  // D670 - 사용량 폴링 · 모델 데이터 갱신은 Settings › Maintenance 의 설치본 줄이다
  await page.getByTestId('settings-nav-maintenance').click()
  const dialog = page.getByRole('dialog', { name: 'Settings' })
  await expect(dialog).toHaveAttribute('data-section', 'maintenance')
  return dialog
}

test('with the bridge, no key file is named and Usage polling reads {} as on and saves one PUT per click', async ({ page }) => {
  await fakeBridge(page)
  const api = await fakeApi(page, { settings: {}, fileModeEnforced: true })
  const dialog = await openSettings(page)
  // 키는 OS 키링에 있다 — 데이터 폴더의 .env 를 키 자리로 말하지 않는다
  await expect(dialog).not.toContainText(ENV_PATH)
  await expect(dialog).not.toContainText('Stored as plain text in')
  await expect(dialog).not.toContainText('(600)')

  const section = dialog.getByTestId('usage-poll')
  await expect(section).toContainText('Usage polling')
  await expect(section).not.toContainText(ABOUT)              // D752 - 설명은 이름 옆 ⓘ 뒤다
  await section.getByRole('button', { name: `About ${TOGGLE}` }).click()
  await expect(page.getByTestId('info-tip-card')).toContainText(ABOUT)
  await page.keyboard.press('Escape')
  await expect(section).not.toContainText(FORCED)
  const toggle = section.getByRole('switch', { name: TOGGLE })
  await expect(toggle).toBeChecked()                         // 설정에 칸이 없으면 켬이다(기본값)
  await expect(toggle).toBeEnabled()
  // Maintenance 절의 설치본 줄이다(D670 - 옛 모달에서는 Usage accounts 다음이었다)
  await expect(dialog.getByTestId('settings-section-maintenance').getByTestId('usage-poll')).toBeVisible()
  // 일일 출처 갱신(OR2)도 env 칸이 없으면 잠기지 않는다
  const sources = dialog.getByTestId('sources-refresh')
  await expect(sources).not.toContainText(SOURCES_FORCED)
  await expect(sources.getByRole('switch', { name: SOURCES_TOGGLE })).toBeEnabled()
  expect(api.puts).toEqual([])                               // 열기만 해서는 쓰지 않는다

  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await expect.poll(() => api.puts).toEqual([{ usage_poll: false }])
  await toggle.click()
  await expect(toggle).toBeChecked()
  await expect.poll(() => api.puts).toEqual([{ usage_poll: false }, { usage_poll: true }])

  const interval = section.getByTestId('usage-poll-interval')
  await expect(interval).toHaveValue('60')
  await expect(interval).toBeEnabled()
  await interval.selectOption('300')
  await expect(interval).toHaveValue('300')
  await expect.poll(() => api.puts).toEqual([{ usage_poll: false }, { usage_poll: true }, { usage_poll_interval_s: 300 }])
})

test('a build that sets NABLA_USAGE_POLL_INTERVAL locks the interval selector', async ({ page }) => {
  await fakeBridge(page)
  const api = await fakeApi(page, { settings: { usage_poll: true, usage_poll_interval_s: 60, usage_poll_interval_forced: 300 } })
  const dialog = await openSettings(page)
  const section = dialog.getByTestId('usage-poll')
  await expect(section).toContainText(FORCED)
  const interval = section.getByTestId('usage-poll-interval')
  await expect(interval).toBeDisabled()
  await expect(interval).toHaveValue('300')
  expect(api.puts).toEqual([])
})

// 시험판 · 개발 실행은 셸이 env 로 끈다 — 서버가 그 값을 usage_poll_forced 로 알리면 토글은 그 값으로 잠긴다(파일의 값은 반대로 둔다)
for (const forced of [false, true]) {
  test(`a build that sets NABLA_USAGE_POLL=${forced ? '1' : '0'} shows the toggle ${forced ? 'on' : 'off'} and locked`, async ({ page }) => {
    await fakeBridge(page)
    const api = await fakeApi(page, { settings: { usage_poll: !forced, usage_poll_forced: forced } })
    const dialog = await openSettings(page)
    const section = dialog.getByTestId('usage-poll')
    await expect(section).toContainText(FORCED)
    const toggle = section.getByRole('switch', { name: TOGGLE })
    await expect(toggle).toBeDisabled()
    if (forced) await expect(toggle).toBeChecked()
    else await expect(toggle).not.toBeChecked()
    expect(api.puts).toEqual([])
  })
}

// 일일 출처 갱신도 같은 꼴이다 — 서버가 env NABLA_SOURCES_REFRESH 를 refresh_sources_daily_forced 로 알리면 그 토글만 잠긴다(파일의 값은 반대로 둔다).
// 서버가 env 없이 싣는 null 은 잠그지 않는다
for (const forced of [false, true, null]) {
  const name = forced === null ? 'a build without NABLA_SOURCES_REFRESH (null) leaves the data refresh toggle unlocked'
    : `a build that sets NABLA_SOURCES_REFRESH=${forced ? '1' : '0'} shows the data refresh toggle ${forced ? 'on' : 'off'} and locked`
  test(name, async ({ page }) => {
    await fakeBridge(page)
    const saved = forced === null ? false : !forced
    const api = await fakeApi(page, { settings: { refresh_sources_daily: saved, refresh_sources_daily_forced: forced,
      usage_poll_forced: null } })
    const dialog = await openSettings(page)
    const section = dialog.getByTestId('sources-refresh')
    const toggle = section.getByRole('switch', { name: SOURCES_TOGGLE })
    if (forced === null) {
      await expect(section).not.toContainText(SOURCES_FORCED)
      await expect(toggle).toBeEnabled()
      await expect(toggle).not.toBeChecked()                 // 잠금이 없으면 저장된 선택(끔)을 그린다
    } else {
      await expect(section).toContainText(SOURCES_FORCED)
      await expect(toggle).toBeDisabled()
      if (forced) await expect(toggle).toBeChecked()
      else await expect(toggle).not.toBeChecked()
    }
    // 한 env 의 잠금이 다른 토글을 잠그지 않는다
    const poll = dialog.getByTestId('usage-poll')
    await expect(poll).not.toContainText(FORCED)
    await expect(poll.getByRole('switch', { name: TOGGLE })).toBeEnabled()
    expect(api.puts).toEqual([])
  })
}

for (const enforced of [true, false]) {
  test(`without the bridge there is no Usage polling toggle and no key file sentence (file_mode_enforced ${enforced})`, async ({ page }) => {
    const api = await fakeApi(page, { settings: {}, fileModeEnforced: enforced })
    const dialog = await openSettings(page)
    await expect(dialog.getByTestId('settings-section-maintenance')).toBeVisible()
    await expect(dialog).not.toContainText(ENV_PATH)
    await expect(dialog).not.toContainText('(600)')
    await expect(dialog).not.toContainText('git-ignored')
    await expect(dialog.getByTestId('usage-poll')).toHaveCount(0)
    expect(api.puts).toEqual([])
  })
}
