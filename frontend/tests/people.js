// 사람 여럿 모드(LP2 · D482) 화면 시험의 공용 흉내 - 서버도 Google 도 Supabase 도 없이 `/api/*` 전부를 page.route 로 지어낸다.
// 지어 둔 줄만 답하고 나머지는 404 로 돌려주며 따로 센다(`unexpected`) - 계정 세션의 로비가 허용 밖의 API 를 부르는지 이것으로 잰다.
// 줄의 열쇠는 `METHOD /경로` 이고 경로의 `:이름` 조각은 어떤 한 조각과도 맞는다(처리기가 params 로 받는다).

import { expect } from '@playwright/test'
import { openAccountMenu } from './frame.js'

export const SERVER = { id: '3fa9c2d1', host: 'office-pc.example.ts.net', version: '0.2.0' }

export const json = (body, status = 200) => ({ status, json: body })

const matcher = (key) => {
  const [method, path] = key.split(' ')
  const names = []
  const source = path.split('/').map((part) => {
    if (!part.startsWith(':')) return part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    names.push(part.slice(1))
    return '([^/]+)'
  }).join('/')
  return { method, names, pattern: new RegExp(`^${source}$`) }
}

// 앱이 열릴 때 늘 읽는 길의 기본 답 - 시험의 표가 같은 줄을 적으면 그것이 이긴다. 첫 실행 환영 창(D512)은 이미 끝낸 사람으로 답한다(창 없이 앱을 잰다), 이 컴퓨터의 알림(D870)은 띄울 것이 없다
export const ONBOARDING_DONE = { state: 'completed', at: '2026-10-28T00:00:00Z', auto_open: false }
const DEFAULTS = { 'GET /api/onboarding': json(ONBOARDING_DONE), 'GET /api/connect/pc-home': json({ notice: null, here: true }) }

/** 모든 `/api/*` 요청을 잡는다. `table` 의 처리기는 응답 모양 `{status, json}`(또는 그것을 돌려주는 함수)이다. */
export async function stubApi(page, table = {}) {
  const calls = []
  const unexpected = []
  const api = { calls, unexpected, table: { ...DEFAULTS, ...table } }
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    const key = `${request.method()} ${pathname}`
    calls.push(key)
    for (const [line, handler] of Object.entries(api.table)) {
      const { method, names, pattern } = matcher(line)
      const hit = method === request.method() && pattern.exec(pathname)
      if (!hit) continue
      const params = Object.fromEntries(names.map((name, i) => [name, decodeURIComponent(hit[i + 1])]))
      return route.fulfill(typeof handler === 'function' ? await handler(request, params) : handler)
    }
    unexpected.push(key)
    return route.fulfill({ status: 404, json: { detail: 'Not stubbed' } })
  })
  return api
}

/** 방의 읽기(`GET /api/projects/{id}/room`, D766)의 답 - `sessions` 를 한 번 주고, 바뀔 때를 기다리는 읽기(`after`)는 붙잡아 둔다. 주인의 표에만 적는다 - 멤버가 부르면 `unexpected` 가 잡는다 */
export const quietRoom = (sessions = [], engine = {}) => (request) => (new URL(request.url()).searchParams.get('after') ? new Promise(() => {})
  : json({ cursor: 'c1', engine: { state: 'ok', message: '', truncated: false, ...engine }, sessions }))

/** 팀 방(`GET /api/organizations/{org}/projects/{id}/room`, D780)의 표 두 줄 - 방 `{messages, sessions, can_share, people}` 를 한 번 주고, 바뀔 때를 기다리는 읽기는 붙잡아 둔다. 바뀌는 방은 `roomFixture.js` 가 한다 */
export const quietTeamRoom = ({ messages = [], sessions = [], can_share = false, people = [] } = {}) => ({
  'GET /api/organizations/:id/projects/:pid/room': (request, { id }) => {
    const query = new URL(request.url()).searchParams
    const rows = typeof people === 'function' ? people(id) : people
    const cursor = `m.s.${rows.map((p) => p.id).join('-') || 'p'}`
    if (query.get('after') === cursor && Number(query.get('wait_ms')) > 0) return new Promise(() => {})
    return json({ cursor, access_version: 'v1', messages: { rows: messages, truncated: false }, sessions: { rows: sessions, can_share }, people: { presence_on: true, rows } })
  },
  'POST /api/organizations/:id/projects/:pid/presence/leave': json({ ok: true }),
})

// 상태 응답 - 한 사람 모드 · 사람 여럿 모드의 이 PC 앞(주인) · 다른 기기 · 계정 세션. 한 사람 모드에서 계정 로그인 설정을 둔 설치의 이 PC 는 `sign_in` 을 싣는다(D507).
export const soloStatus = () => ({ authenticated: false, via: null })
export const soloGoogleStatus = (extra = {}) => ({ authenticated: false, via: null, sign_in: ['google'], ...extra })
export const remoteTeamStatus = (team = {}) => ({ authenticated: false, via: null, remote: true, team: { sign_in: ['google'], token: false, ...team } })
export const loopbackTeamStatus = (team = {}) => ({ authenticated: false, via: null, team: { sign_in: ['google'], token: true, ...team } })
export const ownerStatus = () => ({
  authenticated: true, via: 'session', team: { sign_in: ['google'], token: true },
  person: { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner' }, server: SERVER,
})
export const accountStatus = (person = {}) => ({
  authenticated: true, via: 'account', remote: true, team: { sign_in: ['google'], token: false },
  person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'viewer', ...person }, server: SERVER,
})

export const iso = (minutes) => new Date(Date.now() + minutes * 60_000).toISOString()

/** 계정 팝오버를 열고 공유 구역(`account-sharing` - Sign out 아래 접지 않고 선다, D746 - 옛 접힌 `Details` 는 걷었다)이 설 때까지 기다린다 - 그 팝오버를 돌려준다.
 *  공유 구역은 사람 여럿 모드에서 로그인한 세션에만 있다 - 없는 판을 재는 시험은 `expectSharing(page, false)` 를 쓴다. */
export async function openAccountSharing(page) {
  const menu = await openAccountMenu(page)
  await expect(menu.getByTestId('account-sharing')).toBeVisible()
  return menu
}

/** 공유 표시(서버 표시 · 인원 · Who's here)는 레일의 계정 팝오버에서 Sign out 아래 선 한 구역이다(D512 · D746 - 옛 `Sharing` 레일 항목을 옮겼고 접힌 `Details` 는 걷었다). 팝오버를 열어 그 구역이 서는지 재고 닫는다. */
export async function expectSharing(page, shown) {
  const menu = await openAccountMenu(page)
  const card = menu.getByTestId('sidebar-sharing-card')
  if (shown) await expect(card).toBeVisible()
  else await expect(card).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
}

/** 앱 전체를 올리는 시험의 시작 - 개발 서버가 모듈을 처음 변환하는 동안(처음 열기 · 소스를 고친 직후) 사이드바가 늦게 뜰 수 있어 첫 확인만 넉넉히 기다린다.
 *  레일의 첫 주 탭을 기다린다 - 주인의 레일은 Chat 부터, 이 PC 에서 앱을 연 멤버의 레일은 Workspace 부터 선다(people-member-app.spec.js). */
export async function openApp(page, path = '/') {
  await page.goto(path)
  await expect(page.locator('aside nav[aria-label="Main"]').getByRole('button').first()).toBeVisible({ timeout: 20_000 })
}
