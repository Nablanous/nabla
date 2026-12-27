// 첫 로그인 화면 재디자인(D636, 리팩토링 계획 패키지 A2-50)의 그림 찍기 전용 스펙 - `NABLA_SHOT_DIR=<폴더>` 를 줄 때만 돌고 기본 실행에서는 건너뛴다.
// 상태마다 넓은 창(1440 × 900) · 휴대폰 폭(390 × 844)과 밝은 판 · 어두운 판의 네 장을 그 폴더에 PNG 로 남긴다. 서버도 Google 도 없이 `/api/*` 를 people.js 의
// page.route 로 지어내므로 실제 계정 · 메일 · 호스트 이름이 그림에 오지 않는다(호스트는 시험 브라우저 주소의 것이고 사람은 people.js 의 가짜 사람이다).
// 판은 앱처럼 브라우저의 사본(`nabla.theme`)으로 첫 그리기 전에 건다. 찍을 때 움직임은 멈춘다(`animations: 'disabled'`). 화면의 동작은 다른 스펙이 잰다 - 여기서는
// 상태마다 그 상태의 표지(제목 · 단추 · 경보)가 섰는지만 보고 찍는다.
import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { test, expect as baseExpect } from '@playwright/test'
import { SERVER, accountStatus, iso, json, loopbackTeamStatus, remoteTeamStatus, soloGoogleStatus, soloStatus, stubApi } from './people.js'

const expect = baseExpect.configure({ timeout: 20_000 })
const SHOTS = process.env.NABLA_SHOT_DIR || ''

test.use({ storageState: { cookies: [], origins: [] }, extraHTTPHeaders: {} })
test.skip(!SHOTS, 'Set NABLA_SHOT_DIR=<folder> to capture the sign-in screens')

const SIZES = { wide: { width: 1440, height: 900 }, phone: { width: 390, height: 844 } }
const THEMES = ['light', 'dark']
const NONCE = 'n'.repeat(43)
const WAITING = 'Finish signing in in your browser.'
const OFF = 'Sign-in from other devices is off on this computer.'
const ME = { id: 'usr_ada', name: 'Ada Lovelace', email: 'ada@example.com', access_role: 'editor', via: 'google', remote: true, expires: iso(60 * 24 * 6) }
const PRESENCE = { server: SERVER, people: [
  { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner', where: 'this_pc', since: iso(-95) },
  { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor', where: 'shared', since: iso(-12) },
] }
const ACME = { id: `org_${'a'.repeat(32)}`, name: 'Acme', workspace: { id: `ws_${'a'.repeat(32)}`, name: 'Acme' }, workspace_member: true }
const team = (id, name) => ({ meta: { id, name }, source: 'user', graph: null, base_version: 'v1' })
// 앱을 여는 상태(재로그인 덮개)가 앱의 첫 읽기에 답할 것 - 비어 있는 설치다
const APP = {
  'GET /api/registry/roster': json([]),
  'GET /api/registry/models': json([]),
  'POST /api/registry/roster/adopt-all': json({ added: [], skipped: [], errors: [], disabled_models: [] }),
  'GET /api/platform-agents': json({ agents: [] }),
  'GET /api/chat/sessions': json([]),
  'GET /api/projects': json([]),
  'GET /api/structures': json([]),
}

const heading = (page, name) => expect(page.getByRole('heading', { name, exact: true })).toBeVisible()
const button = (page, name) => expect(page.getByRole('button', { name, exact: true })).toBeVisible()

// 상태 - `table` 은 stubApi 의 표(함수면 상태마다 새로 짓는다), `hash` 는 주소 조각, `before` 는 이동 전의 준비, `act` 는 화면에서 한 일, `ready` 는 찍기 전의 표지
const STATES = [
  { name: '01-first-sign-in', table: { 'GET /api/auth/status': json(soloGoogleStatus()), 'POST /api/auth/bootstrap': json({ detail: 'Local browser required' }, 403) },
    ready: (page) => button(page, 'Continue with Google') },
  { name: '02-shared-address', table: { 'GET /api/auth/status': json(remoteTeamStatus()) }, ready: (page) => heading(page, 'Sign in to Nabla') },
  { name: '03-invite', hash: `#invite=niv_${'a'.repeat(43)}`, table: { 'GET /api/auth/status': json(remoteTeamStatus()) }, ready: (page) => heading(page, 'Join this Nabla') },
  { name: '04-error', hash: '#login-error=not_invited', table: { 'GET /api/auth/status': json(remoteTeamStatus()) },
    ready: (page) => expect(page.getByRole('alert')).toBeVisible() },
  { name: '05-sign-in-off', table: { 'GET /api/auth/status': json({ authenticated: false, via: null, remote: true }) }, ready: (page) => heading(page, OFF) },
  { name: '06-no-sign-in', table: { 'GET /api/auth/status': json(soloStatus()), 'POST /api/auth/bootstrap': json({ detail: 'Local browser required' }, 403) },
    ready: (page) => expect(page.getByText("Nabla can't sign you in at this address.", { exact: false })).toBeVisible() },
  { name: '07-retry', table: { 'GET /api/auth/status': json(soloStatus()), 'POST /api/auth/bootstrap': json({ detail: 'Nabla is still starting. Try again in a moment.' }, 503) },
    ready: (page) => button(page, 'Continue offline') },
  { name: '08-pro-refused', table: { 'GET /api/auth/status': json({ ...remoteTeamStatus(), refused: 'needs_pro' }) },
    ready: (page) => expect(page.getByTestId('refused-session')).toBeVisible() },
  { name: '09-desktop-waiting',
    before: (page) => page.addInitScript(() => {
      window.nabla = { desktop: { version: '0.3.0', backendVersion: '0.3.0', getStatus: async () => null, onStatus: () => () => {},
        signIn: { openBrowser: async () => ({ ok: true }) } } }
    }),
    table: { 'GET /api/auth/status': json(loopbackTeamStatus()),
      'POST /api/auth/google/start': json({ url: 'https://accounts.example.test/o/oauth2/auth', handoff: NONCE }),
      'POST /api/auth/google/handoff': json({ state: 'pending' }) },
    act: (page) => page.getByRole('button', { name: 'Continue with Google' }).click(),
    ready: (page) => expect(page.getByRole('status')).toHaveText(WAITING) },
  { name: '10-relogin',
    table: () => {
      let signedIn = false
      return { ...APP,
        'GET /api/auth/status': () => json(signedIn ? soloGoogleStatus({ authenticated: true, via: 'session' }) : soloGoogleStatus()),
        'POST /api/auth/bootstrap': () => { signedIn = true; return json({ ok: true }) },
        'POST /api/auth/logout': () => { signedIn = false; return json({ ok: true }) } }
    },
    act: async (page) => {
      await expect(page.locator('aside nav[aria-label="Main"]').getByRole('button').first()).toBeVisible()
      await page.evaluate(async () => { const { api } = await import('/src/api.js'); await api.logout() })
    },
    ready: (page) => expect(page.getByRole('dialog', { name: 'Sign in to Nabla', exact: true })).toBeVisible() },
  { name: '11-shared-lobby',
    table: { 'GET /api/auth/status': json(accountStatus({ access_role: 'editor' })), 'GET /api/auth/me': json(ME), 'GET /api/presence': json(PRESENCE),
      'GET /api/team-memory/scopes': json({ enabled: false, reason: 'Pro', workspaces: [], organizations: [] }),
      'GET /api/organizations': json({ organizations: [ACME] }),
      'GET /api/organizations/:id/projects': json({ projects: [{ project_id: 'proj_atlas', name: 'Atlas', default_branch: 'main' }, { project_id: 'proj_beacon', name: 'Beacon', default_branch: null }] }),
      'GET /api/structures': json([team('s1', 'Code review'), team('s2', 'Release notes')]) },
    ready: async (page) => {
      await expect(page.getByTestId('presence-row')).toHaveCount(2)
      await expect(page.getByTestId('shared-team-row')).toHaveCount(2)
    } },
  { name: '12-skeleton', hold: true, ready: (page) => expect(page.getByTestId('app-loading')).toBeVisible() },
]

for (const state of STATES) {
  for (const [size, viewport] of Object.entries(SIZES)) {
    for (const theme of THEMES) {
      test(`${state.name} ${size} ${theme}`, async ({ page }) => {
        await page.setViewportSize(viewport)
        await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' })
        await page.addInitScript((choice) => { try { localStorage.setItem('nabla.theme', choice) } catch { /* 막힌 저장소 - 기본 판 */ } }, theme)
        let release = () => {}
        const held = new Promise((resolve) => { release = resolve })
        const table = typeof state.table === 'function' ? state.table() : (state.table || {})
        if (state.hold) table['GET /api/auth/status'] = async () => { await held; return json(soloStatus()) }
        await stubApi(page, table)
        if (state.before) await state.before(page)
        await page.goto('/' + (state.hash || ''))
        if (state.act) await state.act(page)
        await state.ready(page)
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
        await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))))
        mkdirSync(SHOTS, { recursive: true })
        await page.screenshot({ path: path.join(SHOTS, `${state.name}-${size}-${theme}.png`), fullPage: true, animations: 'disabled' })
        release()
      })
    }
  }
}
