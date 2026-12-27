// 시험을 시작하기 전에 서버를 잰다 - 준비되지 않았으면 무엇을 해야 하는지 말하고 멈춘다. 이것이 없으면 첫 시험이 30초 뒤에 까닭 없이 죽는다.
// 실패의 글은 사람이 읽는 자리라 영어다.
//
// - 두 주소(`NABLA_BASE_URL` · `NABLA_API_URL`)가 없으면 아무 요청도 보내지 않고 멈춘다. 기본 주소는 사람이 켜 둔 Nabla 다.
// - `NABLA_MOCK_E2E=1`(가짜 에이전트의 서버)과 `NABLA_E2E_REAL=1`(build-from-empty.spec.js 를 진짜 에이전트로)은 Run 을 누르고 팀을 저장한다. 사람이 쓰는
//   포트(5173 · 8000)를 가리키면 멈춘다. 둘을 함께 주어도 멈춘다 - 가짜의 시험이 진짜 에이전트를 부르게 된다.
// - `NABLA_E2E_EMPTY_ROOT=1`(first-run.spec.js 하나)은 씨앗에서 시작한 빈 데이터 폴더인지 잰다 - 로스터가 비었고 Del 이 고정되지 않았는가.
//
// `python scripts/browser_tests.py` 가 이 서버들을 띄우고 주소와 표지를 준다.
import { readFileSync, chmodSync } from 'node:fs'
import { request } from '@playwright/test'
import { AUTH_STATE, apiFetch, readToken, withApprovalAdmin } from './auth.js'

const BASE = process.env.NABLA_BASE_URL ?? 'http://localhost:5173'
const API = process.env.NABLA_API_URL ?? 'http://localhost:8000'
const EMPTY_ROOT = process.env.NABLA_E2E_EMPTY_ROOT === '1'
const MOCK_E2E = process.env.NABLA_MOCK_E2E === '1'
const REAL_E2E = process.env.NABLA_E2E_REAL === '1'
const OWN_SERVERS = '`python scripts/browser_tests.py` starts one'
const TARGETS = [
  { url: BASE, what: 'the web app' },
  { url: `${API}/health`, what: 'the API' },
]

async function probe(url) {
  const ctl = new AbortController()
  const t = setTimeout(() => ctl.abort(), 4000)
  try {
    const res = await apiFetch(url, { signal: ctl.signal })
    return res.ok ? null : `HTTP ${res.status}`
  } catch (e) {
    return e.name === 'AbortError' ? 'timed out' : e.message
  } finally {
    clearTimeout(t)
  }
}

const rosterRows = (list) => (Array.isArray(list) ? list : (list?.agents || []))

export default async function globalSetup() {
  if (!process.env.NABLA_BASE_URL || !process.env.NABLA_API_URL) {
    throw new Error(
      'The browser tests need servers of their own. In the root of the repository, run\n\n' +
      '    python scripts/browser_tests.py <name>.spec.js\n\n' +
      'It starts them on free ports with a temporary data folder. For servers you started yourself, set NABLA_BASE_URL and NABLA_API_URL.'
    )
  }
  if (MOCK_E2E && REAL_E2E) {
    throw new Error(
      'Set NABLA_MOCK_E2E=1 or NABLA_E2E_REAL=1, not both — with both, the mock specs would press Run against a real-agent instance.'
    )
  }
  if (EMPTY_ROOT) refuseResidentPorts('NABLA_E2E_EMPTY_ROOT=1', 'runs the first-run spec on a fresh instance')
  if (MOCK_E2E) refuseResidentPorts('NABLA_MOCK_E2E=1', 'presses Run and saves fixture teams on a mock instance')
  if (REAL_E2E) refuseResidentPorts('NABLA_E2E_REAL=1', 'runs a team with real agents on an isolated instance with a temporary data root')
  if (MOCK_E2E && !process.env.NABLA_ROOT) throw new Error('Mock E2E setup needs an isolated NABLA_ROOT')
  const down = []
  for (const t of TARGETS) {
    const err = await probe(t.url)
    if (err) down.push(`  ${t.what} at ${t.url}: ${err}`)
  }
  if (down.length) {
    throw new Error(`Nabla does not answer, so the browser tests cannot run.\n${down.join('\n')}`)
  }
  const auth = await request.newContext()
  try {
    const login = await auth.post(BASE + '/api/auth/login', { data: { token: readToken() } })
    if (!login.ok()) throw new Error(`Could not authenticate the browser — HTTP ${login.status()}`)
    await auth.storageState({ path: AUTH_STATE })
    if (process.platform !== 'win32') chmodSync(AUTH_STATE, 0o600)
  } finally { await auth.dispose() }
  if (MOCK_E2E && !EMPTY_ROOT) {
    // 일반 mock Run은 승인 기능을 검사하지 않는다. 승인 스펙만 정책을 바꾸고 매 시험 뒤 이 기준으로 복구한다.
    await withApprovalAdmin(async (admin) => {
      const { warning, updated_at, updated_by, ...policy } = await (await admin.get('/api/approvals/policy')).json()
      const saved = await admin.put('/api/approvals/policy', { data: { ...policy, mode: 'none' } })
      if (!saved.ok()) throw new Error(`Could not prepare the mock approval policy — HTTP ${saved.status()}`)
    })
    // 일반 mock 스펙은 환영 창(D740)을 재지 않는다. 아직 쓰지 않은 뿌리는 창을 열라고 답해서 빈 로스터를 흉내 낸 화면을 창이 가린다 - 창 스펙은 기록을 스스로 지어낸다.
    const welcomed = await apiFetch(`${API}/api/onboarding`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ state: 'completed' }),
    })
    if (!welcomed.ok) throw new Error(`Could not mark the welcome finished on the mock instance — HTTP ${welcomed.status}`)
  }
  if (EMPTY_ROOT) {
    await checkEmptyRoot()
    return
  }
  // 픽스처 팀(smoke_team · 스펙이 API 로 심는 팀)는 로스터의 `claude` 를 노드에 단다 — 없으면 엉뚱한 이유로 실패하므로 여기서 말한다.
  // 읽기만 try 안에 둔다 — 그 안의 실패만 "Could not read the roster" 로 감싸고, 없다는 판정은 그 말 그대로 낸다.
  let hasClaude
  try {
    const res = await apiFetch(`${API}/api/registry/roster`)
    hasClaude = rosterRows(await res.json()).some((a) => a.id === 'claude')
  } catch (e) {
    throw new Error(`Could not read the roster at ${API}/api/registry/roster — ${e.message}`)
  }
  if (!hasClaude) {
    throw new Error('The roster has no agent with id "claude". Register it in Agent Hub › Add agent (Found on this machine) first.')
  }
  if (MOCK_E2E) {
    await ensureSmokeTeam()
  }
}

// 빈 뿌리 · mock · 실에이전트 판은 두 URL 을 손으로 준 격리 인스턴스에서만 돈다 — 안 주면 기본값이 상주(:5173 · :8000)라, 찔러 보기
// 전에 멈춘다. 첫 실행 스펙은 Agents 를 열어 이 기계의 CLI 를 로스터에 들이고, mock 스펙은 팀을 저장하고 Run 을 누른다 — 상주의 데이터와
// 실모델에 닿으면 안 된다. 포트가 없는 URL(기본 포트)도 거절한다 — 무엇을 가리키는지 여기서 알 수 없다.
// 인자를 안 주면 빈 뿌리 판의 문구다(이 함수를 인자 없이 부르던 옛 호출과 같은 뜻).
function refuseResidentPorts(flag = 'NABLA_E2E_EMPTY_ROOT=1', what = 'runs the first-run spec on a fresh instance') {
  const given = { NABLA_BASE_URL: process.env.NABLA_BASE_URL, NABLA_API_URL: process.env.NABLA_API_URL }
  const portOf = (url) => { try { return new URL(url).port } catch { return null } }
  const bad = Object.values(given).some((url) => {
    const port = url ? portOf(url) : null
    return !port || port === '5173' || port === '8000'
  })
  if (bad) {
    throw new Error(
      `${flag} ${what}, so NABLA_BASE_URL and NABLA_API_URL must both point at that instance with an explicit port ` +
      `— not at the resident ports 5173 / 8000 (got NABLA_BASE_URL=${given.NABLA_BASE_URL ?? '(unset)'}, ` +
      `NABLA_API_URL=${given.NABLA_API_URL ?? '(unset)'}). ${OWN_SERVERS}.`
    )
  }
}

async function readJson(url, what) {
  let res
  try {
    res = await apiFetch(url)
  } catch (e) {
    throw new Error(`Could not read ${what} at ${url} — ${e.message}`)
  }
  if (!res.ok) throw new Error(`Could not read ${what} at ${url} — HTTP ${res.status}`)
  try {
    return await res.json()
  } catch (e) {
    throw new Error(`Could not read ${what} at ${url} — ${e.message}`)
  }
}

async function checkEmptyRoot() {
  // 씨앗을 깔았나 — 셸처럼 NABLA_SEED_DIR 을 주고 띄운 인스턴스만 root_state 를 말한다(D147). null 이면 설치본의 첫 실행이 아니다
  const health = await readJson(`${API}/health`, 'the API health')
  if (health?.root_state == null) {
    throw new Error(
      `NABLA_E2E_EMPTY_ROOT=1 but the API at ${API} reports no seeded data root (root_state is null) — ` +
      `start it on a fresh NABLA_ROOT with NABLA_SEED_DIR (${OWN_SERVERS})`
    )
  }
  // 로스터가 비었나 — API 와, 화면이 프록시로 닿는 API 둘 다. 화면이 다른 인스턴스(상주)에 붙어 있으면 둘째에서 잡힌다
  for (const url of [`${API}/api/registry/roster`, `${BASE}/api/registry/roster`]) {
    const rows = rosterRows(await readJson(url, 'the roster'))
    if (rows.length) {
      throw new Error(`NABLA_E2E_EMPTY_ROOT=1 but the roster at ${url} has ${rows.length} agent(s) — start a fresh data root (${OWN_SERVERS})`)
    }
  }
  // Del 이 고정되지 않았나 — 고정이 있으면 첫 메시지의 거절이 고정 실행체가 없다는 문장이 되어, 첫 시험이 기대하는 머리뿐인 400(실행체 없음)이
  // 아니다. 다시 띄우거나 다시 쓰는 뿌리는 root_state 가 null 이 아니어서(current) 로스터가 비어 있으면 위 두 검사를 지나므로 따로 본다.
  // pinned 는 platform_agents.pinned_executor 의 값이라 옛 nabla 칸에 남은 고정도 잡는다(설정의 platform_agents.del 만 보면 그 칸을 놓친다).
  // D707 부터 Del 라이선스가 없는 새 뿌리는 403(닫힘)이라 고정이 없다.
  const delRes = await apiFetch(`${API}/api/platform-agents/del/candidates`)
  if (delRes.ok) {
    const del = await delRes.json()
    if (del?.pinned != null) {
      throw new Error(
        `NABLA_E2E_EMPTY_ROOT=1 but the design assistant at ${API} is pinned (Settings › Design assistant) — ` +
        `the first-run spec expects no executor at all; start a fresh data root (${OWN_SERVERS})`
      )
    }
  } else if (delRes.status !== 403 && delRes.status !== 404) {
    throw new Error(`Could not read the design assistant candidates at ${API}/api/platform-agents/del/candidates — HTTP ${delRes.status}`)
  }
  // 모델 목록 한 번 — 새 뿌리의 첫 읽기는 인증 프로브를 기다린다. 스펙의 첫 화면이 그 시간을 먹지 않게 여기서 데운다
  await readJson(`${API}/api/registry/models`, 'the model catalog')
}

// mock 스펙(team-run·node-chat)은 저장된 `smoke_team` 를 연다. 그 팀은 사용자 데이터라(`structures/*.json` 은
// gitignore) worktree·CI·새 격리 루트에는 없다 — 2026-09-25 2차 감사에서 격리 루트 전량이 이 이유로 6건 실패했다.
// 격리 mock 인스턴스(NABLA_MOCK_E2E=1)에서만, 없을 때만 추적되는 픽스처로 만든다. 상주 인스턴스의 사용자 데이터에는 쓰지
// 않는다(상주로 돌리면 mock 스펙은 건너뛰므로 이 팀이 필요 없다).
async function ensureSmokeTeam() {
  const res = await apiFetch(`${API}/api/structures/smoke_team`)
  if (res.ok) return
  if (res.status !== 404) throw new Error(`Could not read smoke_team at ${API} — HTTP ${res.status}`)
  const fixture = JSON.parse(readFileSync(new URL('./fixtures/smoke_team.json', import.meta.url), 'utf-8'))
  const put = await apiFetch(`${API}/api/structures`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(fixture),
  })
  if (!put.ok) {
    throw new Error(`The mock instance has no "smoke_team" and saving the fixture failed — HTTP ${put.status} ${await put.text()}`)
  }
}

// 옛 mock 판은 여기서 Del 의 고정값을 API 실행체로 바꿨다. D673 부터 Del 의 모델은 고정이라 설정 길이 다른 고정값을 거절하고, D658 부터 Nabla 의 Del 턴이 없어
// 그 고정값을 읽는 길도 없다 - 그 단계는 걷었다.
