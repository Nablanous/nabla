// 본인의 다른 컴퓨터에 있는 조직(D885)을 재는 스펙의 공용 가짜 - 스펙 파일이 아니다. 이 PC(`Office PC`)와 같은 Nabla 계정의 컴퓨터들이고, 컴퓨터마다 제 세상(roomFixture.js 의 `world`)이 있다.
// 이 PC 의 백엔드가 그 컴퓨터에서 받아 온 답이 `/api/computers/<id>/api/**` 다. 진짜 서버가 다른 컴퓨터에 여는 길(backend/route_capabilities.py 의 DEVICE_ROUTES)을 그대로 읽어 그 밖의
// 부탁은 진짜처럼 거절하고 `refused` 에 남긴다(답하지 못하는 동안 온 부탁은 `missed` 에) - 화면이 열리지 않은 길을 부르면 시험이 말한다. 답의 꼴은 tests/surface/test_people_own_organizations.py 가 잰다.
import { readFileSync } from 'node:fs'
import { ACME, PAT, openWorkspace, project, serve, thread, world, ago } from './roomFixture.js'

const TABLE = /^DEVICE_ROUTES = frozenset\(\{$([\s\S]*?)^\}\)$/m.exec(readFileSync(new URL('../../backend/route_capabilities.py', import.meta.url), 'utf8'))[1]
const OPEN = [...TABLE.matchAll(/^ {4}\("([A-Z]+)", "([^"]+)"\),$/gm)].map(([, method, path]) => [method, new RegExp(`^${path.replace(/\{[^}]+\}/g, '[^/]+')}$`)])
const sleep = (ms) => new Promise((done) => setTimeout(done, ms))
const opens = (method, pathname) => OPEN.some(([allowed, path]) => allowed === method && path.test(pathname))

export const LAB = 'd'.repeat(16)
export const NIGHT = `org_${'b'.repeat(32)}`
export const STORE = 'nabla.workspace.elsewhere'
export const LAST = `nabla.workspace.place.${PAT.id}`
export const ME = 'user_1'
/** 그 컴퓨터의 조직 하나 - 그 컴퓨터의 주인에게는 `ACME` 의 칸이 모두 있지만 다른 컴퓨터에는 이름만 온다 */
export const night = (projects = [LAB], over = {}) => ({ ...ACME(projects), id: NIGHT, name: 'Night Shift', workspace: { id: `ws_${'b'.repeat(32)}`, name: 'Night Shift' }, ...over })
/** 자리 하나를 기억한 브라우저 - 앱을 다시 켠 사람이다 */
export const remembered = (deviceId = 'dev_laptop', org = { id: NIGHT, name: 'Night Shift' }, account = ME) => ({
  [STORE]: JSON.stringify({ account, computers: { [deviceId]: [org] } }), [LAST]: `own:${deviceId}/${org.id}`,
})

const DOWN = {
  offline: [503, 'computer_offline', 'That computer is off or not connected'], unreachable: [502, 'unreachable', 'Could not reach that computer'], old: [409, 'update_needed', 'Update Nabla on that computer to do this from here'],
  cut: [403, 'client_not_approved', 'Approve this computer on that computer first'],
}

/** 다른 컴퓨터 하나. `down` 은 그 컴퓨터가 지금 답하지 못하는 까닭(`offline` · `unreachable` · `old` · `cut`)이고 `connected` · `online` · `reason` 은 이 PC 가 아는 그 컴퓨터다.
 *  `approve` 가 있으면 잇기를 누를 때 그 번호의 승인을 기다린다. `mute` 이면 답하지 못하는 동안 방의 기다리는 읽기에는 거절조차 오지 않는다(길이 조용히 끊겼다) */
export function computer(id = 'dev_laptop', name = 'Laptop', over = {}) {
  const { connected = true, online = true, reason = null, down = '', approve = '', mute = false, ...rest } = over
  const state = world({
    projects: [project(LAB, 'lab-notes')], organizations: { organizations: [night()] },
    rooms: { [LAB]: { threads: [
      thread('l-fix', 'Fix the release script', { status: 'running', lastActivityAt: ago(0), createdAt: ago(12), reply: { text: 'The tag step fails before the build starts.', at: ago(8) } }),
      thread('l-notes', 'Sort the meeting notes', { lastActivityAt: ago(50), createdAt: ago(90), reply: { text: 'Sorted by week. **12 notes** had no date.', at: ago(50) } }),
    ], archived: [thread('l-old', 'Old spike on the laptop', { archived: true, lastActivityAt: ago(9 * 24 * 60) })] } },
    ...rest,
  })
  const extra = state.more
  return Object.assign(state, {
    id, name, connected, online, reason, down, approve, mute, asked: [], refused: [], missed: [],
    async more(call) {
      const { key, method, pathname, reply } = call
      for (let n = 0; n < 600 && state.mute && state.down && pathname.endsWith('/room'); n++) await sleep(50)
      if (state.down) { const [status, code, detail] = DOWN[state.down]; state.missed.push(key); await reply({ detail, code }, status); return true }
      state.asked.push(key)
      if (!opens(method, pathname)) { state.refused.push(key); await reply({ detail: 'Do this on that computer' }, 403); return true }
      if (await extra?.(call)) return true
      if (key === 'GET /api/organizations/chat') {
        await reply({ organizations: state.organizations.organizations.map(({ id, name }) => ({ id, name })), threads: [], sessions: [], threadsState: 'none' })
        return true
      }
      if (key !== 'GET /api/organizations') return false
      await reply({ organizations: state.organizations.organizations.map(({ id: org, name: title, workspace }) => ({ id: org, name: title, workspace })) })
      return true
    },
  })
}

/** 이 PC 의 세상을 열고 Workspace 로 간다. `computers` 는 같은 계정의 다른 컴퓨터들, `net.signedIn` 은 이 앱이 Nabla 에 로그인했는가다(계정 메뉴의 Sign out 이 거짓으로 바꾼다) */
export async function openWith(page, computers, over = {}, net = {}) {
  const at = { signedIn: true, user: ME, connects: [], resumes: [], ...net }
  for (const one of computers) await serve(page, one, `/api/computers/${one.id}`)
  const here = await openWorkspace(page, {
    ...over,
    async more(call) {
      const { key, method, pathname, reply } = call
      if (await over.more?.(call)) return true
      const yes = (json, status = 200) => reply(json, status).then(() => true)
      if (key === 'GET /api/connect/status') {
        return yes({ signed_in: at.signedIn, account: at.signedIn ? { user_id: at.user, email: 'pat@example.test', name: PAT.name, tier: 'free' } : null,
          this_device: { device_id: 'dev_here', name: 'Office PC', host_enabled: true, engine_environment_id: 'env-here' } })
      }
      if (key === 'POST /api/connect/auth/logout') { at.signedIn = false; return yes({ ok: true }) }
      if (key === 'GET /api/connect/devices') {
        return at.signedIn ? yes({ devices: computers.filter((c) => !c.unlisted).map((c) => ({ device_id: c.id, name: c.name, engine_environment_id: `env-${c.id}`, connected: c.connected, auto_connect: c.autoConnect === true, online: c.online, reason_code: c.reason })) }) : yes({ detail: 'Sign in first' }, 401)
      }
      const link = /^\/api\/connect\/devices\/([^/]+)\/connect$/.exec(pathname)
      if (!link || method !== 'POST') return false
      const one = computers.find((c) => c.id === link[1])
      if (call.body().requested_role === 'resume') {
        at.resumes.push(one.id)
        if (!one.autoConnect || one.approve || one.down === 'cut') return yes({ detail: 'Not approved', code: 'client_not_approved' }, 403)
      } else at.connects.push(one.id)
      if (one.approve) return yes({ status: 'approval_required', verification_code: one.approve, approval_id: 'ap_1' })
      if (!one.online) return yes({ detail: `${one.name} is offline`, code: 'host_offline' }, 503)
      Object.assign(one, { connected: true, down: one.down === 'cut' ? '' : one.down })
      return yes({ status: 'connected', proxy_origin: 'http://127.0.0.1:50999', credential: 'fixture', environment_id: `env-${one.id}`, name: one.name, expires_at: Math.floor(Date.now() / 1000) + 300 })
    },
  })
  return Object.assign(here, { net: at })
}
