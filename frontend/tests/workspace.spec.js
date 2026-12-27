// WP11(D224 · Workspace PRD §6.1 · §7) · D766 — Workspace 의 방 목록과 Create project 창, 방의 ⋯ 이 여는 칸(Project settings · Worktrees), 숨기기와 되살리기.
// 방 안에서 벌어지는 일(흐름 · 세션 칸 · 답장)은 workspace-room.spec.js, 조직과 멤버의 자리는 workspace-switcher.spec.js · workspace-room-shared.spec.js 가 잰다.
//
// 화면이 부르는 계약(`backend/projects_api.py`)을 route 한 벌로 흉내 낸다:
//   GET /api/projects · GET /api/projects/sources · POST /api/projects(어느 길이든 202 와 일, 관리형 `source: managed` 만 200 과 기록 - D747) · GET · DELETE /api/projects/jobs/<id> · GET /api/projects/github/repositories
// 폴더 고르기(`/api/folders*`)도 route 로 답해 이 기계의 디스크에 기대지 않는다. 계약에 없는 요청은 404 로 끝나고 진짜 백엔드로는 아무것도 나가지 않는다 —
// 쓰기(POST · DELETE)는 가짜가 받는다. 시험마다 새 페이지라 모듈 저장소(등록부 · 일)도 새로 시작하고, 30초 목록 폴링은 기다리지 않는다(읽기는 사용자 동작이 일으킨다).
// 새 로컬 프로젝트는 POST 직후 완료를 기다리는 읽기를 한다. 나머지 일은 0.5초 뒤에 처음 읽고 그다음 1.5초마다 읽는다.
import { test, expect } from './nablaTest.js'
import { SIGNED_IN_PERSON, accountItem, railItem, railTabNames } from './frame.js'


const HOME = 'C:\\Users\\fixture\\src'            // 폴더 고르기가 처음 여는 곳 — git 이 아니다
const REPO = `${HOME}\\nabla`                     // 그 아래의 git 레포 하나(로컬 폴더로 고르는 것)
const LOCATION_KEY = 'nabla.workspace.location'  // Add project 창이 마지막으로 고른 Location 을 기억하는 키
const NO_GH = 'GitHub CLI is not authenticated or is unavailable'
const ID = { alpha: 'aaaaaaaaaaaaaaaa', bravo: 'bbbbbbbbbbbbbbbb', charlie: 'cccccccccccccccc', fresh: 'dddddddddddddddd' }

// 등록부 기록 하나 — backend/projects.py 의 `_view` 꼴. 끝난 일에 실려 오는 `project` 도 같은 꼴이다
const project = (id, name, extra = {}) => ({
  project_id: id, project_key: `github.com/octo/${name}`, name, remote: `https://github.com/octo/${name}.git`,
  clones: [{ path: `${HOME}\\${name}`, repo_id: 'eeeeeeeeeeeeeeee' }],
  default_branch: null, hidden: false, github_status: true, autonomy: { stage: 'N1', paused: false }, ...extra,
})

// 원클릭 관리형 프로젝트의 기록(D747 - backend/projects.register_managed 의 꼴). 폴더는 Nabla 데이터 폴더 아래 요청 열쇠의 폴더다
const managedRow = (key, over = {}) => ({
  project_id: `m${key.slice(0, 15)}`, project_key: `c:\\nabla\\managed-projects\\${key}`, name: 'Untitled project', default_branch: 'main',
  clones: [{ path: `C:\\nabla\\managed-projects\\${key}`, repo_id: 'ffffffffffffffff' }], fetch: 'never', github_status: false, hidden: false,
  autonomy: { stage: 'N1', paused: false }, managed: { name_source: 'default', requested_org_id: null, assignment_pending: false }, ...over,
})
// Chat 이 돌릴 수 있는 상대 하나(`GET /api/engine/targets`) - 방의 입력칸이 고른다
const THREAD = '0d6c2a8e-1b2c-4d3e-8f4a-5b6c7d8e9f01'   // 엔진 스레드 id 의 꼴
const TARGETS = { targets: [{ id: 'codex', name: 'Codex', available: true, accountVersion: 'acct-1', providerName: 'OpenAI', accountName: 'Personal' }] }

const ON = { available: true, reason: null }
// `GET /api/projects/sources` — 네 길이 모두 켜진 서버. `create` 로 `create_github`(새 레포를 GitHub 에도 만드는 능력)를 바꾼다
const sourcesDoc = ({ create = {} } = {}) => ({
  sources: { local: ON, github: ON, url: ON, new: ON },
  create_github: { available: false, reason: NO_GH, requires_session: true, default_visibility: 'private', ...create },
})

const REPOS = [
  { repository: 'octo/api-server', description: 'API', private: true },
  { repository: 'octo/site', description: '', private: false },
]

// 일 하나 — POST 의 202 와 GET · DELETE 가 같은 꼴이다
const job = (over = {}) => ({
  job_id: 'job-1', source: 'github', path: `${HOME}\\api-server`, status: 'queued', stage: 'queued', progress: 0,
  project: null, error: null, cleanup: null, external_repository: null, ...over,
})
const RUNNING = job({ status: 'running', stage: 'cloning', progress: 40 })
const done = (record, over = {}) => job({ status: 'completed', stage: 'completed', progress: 100, project: record, ...over })

// 폴더 고르기 — 처음(홈)은 git 이 아닌 폴더 하나이고 그 아래 git 레포 `nabla` 가 있다
const listing = (path) => (path === REPO
  ? { path: REPO, parent: HOME, is_git: true, selectable: true, entries: [] }
  : { path: HOME, parent: 'C:\\Users\\fixture', is_git: false, selectable: true, entries: [{ name: 'nabla', path: REPO, is_git: true }] })

/**
 * 등록부 계약을 route 한 벌로 흉내 낸다. `state` 의 값은 요청이 들어올 때마다 읽으므로 시험이 도중에 바꿔도 된다(돌려받아 고친다):
 *   projects · listStatus — GET /api/projects 의 배열과 응답 코드(404 면 "이 판에는 등록부 라우트가 없다")
 *   sources               — GET /api/projects/sources 의 본문(null 이면 404)
 *   repos · reposDoc      — 레포 찾기가 거르는 레포들(q 로 이름 · 설명을 거른다) · 있으면 그 본문 그대로
 *   add                   — POST 의 응답 `(body) => ({ status, json })`
 *   managed               — 관리형 POST(`source: managed`)의 응답 `(body) => ({ status, json })` - 기본은 200 과 새 기록이고 그 기록을 목록에 넣는다
 *   targets · session     — `GET /api/engine/targets` 의 본문(null 이면 Chat 이 설정되지 않은 PC 다 - 방의 엔진이 `off`) · 프로젝트 세션 만들기의 응답 `(body) => ({ status, json })`
 *   counts                — 방 목록의 점이 읽는 세션 수(`GET /api/projects/session-counts`)
 *   job · stop            — GET · DELETE jobs/<id> 의 일(함수면 `(id) => 일`, 약속을 기다려도 된다 · null 이면 404)
 * `calls` 는 들어온 요청의 기록이다: posts(본문) · queries(레포 찾기 글) · stops(멈춘 일 id) · lists · sources(읽은 횟수) · log.
 */
async function stubApi(page, over = {}) {
  // 입구와 공용 저장소도 가짜로 답한다. Workspace 시험은 로그인 파일·실계정·백엔드에 기대지 않는다.
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname
    const json = path === '/api/auth/status' ? { authenticated: true, via: 'session' }
      : path === '/api/settings' ? { theme: 'light' }
        : path === '/api/chat/sessions' ? { sessions: [] }
          : path === '/api/tasks' ? { tasks: [], run_requests: 0 }
            : path === '/api/usage' ? {} : []
    return route.fulfill({ json })
  })
  // 기본 요약의 이름은 합성 값이다. 실제 설치의 신원이 시험 결과나 그림에 실리지 않게 한다.
  await page.route('**/api/tenancy?view=summary', (route) => route.fulfill({ json: {
    tenancy: 'ready', organization: { id: `org_${'a'.repeat(32)}`, name: 'Personal' },
    team_space: { id: `ws_${'b'.repeat(32)}`, name: 'Default' }, data_classes: [],
  } }))
  const state = {
    projects: [], listStatus: 200, sources: sourcesDoc(), repos: REPOS, reposDoc: null,
    add: (body) => ({ status: 202, json: job({ source: body.source, path: body.path }) }),
    managed: (body) => {
      const row = managedRow(body.request_id, { managed: { name_source: 'default', requested_org_id: body.org_id ?? null, assignment_pending: false } })
      if (!state.projects.some((p) => p.project_id === row.project_id)) state.projects.push(row)
      return { status: 200, json: { project: row } }
    },
    targets: null, session: () => ({ status: 200, json: { threadId: THREAD, projectId: '', where: 'root', replayed: false } }),
    job: () => job(), stop: null,
    worktrees: {}, worktreesStatus: 200, worktreesGate: null, patchStatus: 200, patchGate: null, chats: [], chatDocs: {}, sessionState: null,
    ...over,
  }
  const calls = { log: [], lists: 0, sources: 0, posts: [], queries: [], stops: [], patches: [], sessions: [] }
  const rooms = {}                                  // 프로젝트 id → 이 시험이 연 엔진 세션들
  const waiting = []                                // 바뀌기를 기다리는 방의 읽기들
  if (state.targets) await page.route((url) => url.pathname === '/api/engine/targets', (route) => route.fulfill({ json: state.targets }))
  // 프로젝트 화면이 읽는 대화 요약 · 대화 문서 · 세션 상태(WP22) - 계약에 없는 대화 요청은 위의 덮개가 답한다
  await page.route((url) => url.pathname === '/api/session-state', (route) => route.fulfill({
    json: state.sessionState || { sessions: {}, worktrees: {}, projects: {} } }))
  await page.route((url) => url.pathname === '/api/chat/sessions' || url.pathname.startsWith('/api/chat/sessions/'), (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/chat/sessions') return route.fulfill({ json: { sessions: state.chats } })
    const id = decodeURIComponent(url.pathname.split('/').pop())
    if (req.method() === 'GET' && state.chatDocs[id]) return route.fulfill({ json: state.chatDocs[id] })
    if (req.method() === 'GET') return route.fulfill({ status: 404, json: { detail: 'Session not found' } })
    return route.fulfill({ json: { id } })
  })
  // 마지막 Location 의 기억이 시험을 넘어 새지 않게 비운다(시험마다 새 컨텍스트지만 새로 고침해도 같다)
  await page.addInitScript((key) => { try { localStorage.removeItem(key) } catch { /* 저장소가 없어도 돈다 */ } }, LOCATION_KEY)
  await page.route((url) => url.pathname === '/api/projects' || url.pathname.startsWith('/api/projects/'), async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const method = req.method()
    const reply = (status, json) => route.fulfill({ status, json })
    const missing = () => reply(404, { detail: 'Not Found' })
    calls.log.push(`${method} ${url.pathname}`)
    if (url.pathname === '/api/projects') {
      if (method === 'GET') {
        calls.lists += 1
        // 서버처럼 숨긴 프로젝트는 `include_hidden=true` 일 때만 싣는다
        const rows = url.searchParams.get('include_hidden') === 'true' ? state.projects : state.projects.filter((p) => p.hidden !== true)
        return state.listStatus === 200 ? reply(200, rows)
          : reply(state.listStatus, { detail: state.listStatus === 404 ? 'Not Found' : state.listStatus === 403 ? 'Not available on the shared network yet' : 'The registry is down' })
      }
      if (method === 'POST') {
        const body = req.postDataJSON()
        calls.posts.push(body)
        const res = await (body && body.source === 'managed' ? state.managed(body) : state.add(body))
        return reply(res.status, res.json)
      }
    }
    if (url.pathname === '/api/projects/sources' && method === 'GET') {
      calls.sources += 1
      return state.sources ? reply(200, state.sources) : missing()
    }
    if (url.pathname === '/api/projects/github/repositories' && method === 'GET') {
      const q = url.searchParams.get('q') || ''
      calls.queries.push(q)
      if (state.reposDoc) return reply(200, state.reposDoc)
      const rows = state.repos.filter((r) => !q || `${r.repository} ${r.description}`.toLowerCase().includes(q.toLowerCase()))
      return reply(200, { available: true, reason: null, repositories: rows })
    }
    // 방의 읽기(D766) - 바뀔 때까지 기다리는 읽기라 처음만 바로 답하고, 그다음은 세션이 생길 때까지 붙든다. 만든 세션은 도는 세션으로 흐름에 선다
    if (url.pathname === '/api/projects/session-counts' && method === 'GET') return reply(200, state.counts || { state: 'off', projects: {} })
    const own = /^\/api\/projects\/([^/]+)\/(sessions|activity|room)$/.exec(url.pathname)
    const engine = state.targets ? 'ok' : 'off'
    if (own && own[2] === 'sessions' && method === 'POST') {
      const pid = decodeURIComponent(own[1])
      const body = req.postDataJSON()
      calls.sessions.push({ id: pid, body })
      const res = await state.session(body)
      if (res.status === 200) {
        const at = new Date().toISOString()
        ;(rooms[pid] ||= []).unshift({ threadId: res.json.threadId, title: body.text, status: 'running', pendingRequest: false, agentId: null, instanceId: 'codex', driver: 'codex', agentName: 'Codex', createdAt: at, lastActivityAt: at, madeBy: null, worktree: null, reply: null })
        for (const wake of waiting.splice(0)) wake()
      }
      return reply(res.status, res.json)
    }
    if (own && own[2] === 'room' && method === 'GET') {
      const pid = decodeURIComponent(own[1])
      const cursor = () => `c${(rooms[pid] || []).length}`
      while (url.searchParams.get('after') === cursor()) await new Promise((resolve) => { waiting.push(resolve) })
      return reply(200, { cursor: cursor(), engine: { state: engine, message: null, truncated: false }, sessions: rooms[pid] || [] }).catch(() => {})
    }
    if (own && method === 'GET') return reply(200, own[2] === 'sessions' ? { state: engine, message: null, rows: [], archived: [], truncated: false } : { rows: [], sessions: engine })
    const trees = /^\/api\/projects\/([^/]+)\/worktrees$/.exec(url.pathname)
    if (trees && method === 'GET') {
      if (state.worktreesGate) await state.worktreesGate
      if (state.worktreesStatus !== 200) return reply(state.worktreesStatus, { detail: "Could not access this project's worktree files" })
      const rows = state.worktrees[decodeURIComponent(trees[1])]
      return rows ? reply(200, { worktrees: rows }) : missing()
    }
    // 설정 고치기 - 서버처럼 기록에 병합해 돌려준다(목록의 다음 읽기도 그 값이다)
    const record = /^\/api\/projects\/([^/]+)$/.exec(url.pathname)
    if (record && method === 'PATCH' && !['sources', 'jobs', 'github'].includes(record[1])) {
      const changes = req.postDataJSON()
      calls.patches.push({ id: decodeURIComponent(record[1]), changes })
      if (state.patchGate) await state.patchGate
      if (state.patchStatus !== 200) return reply(state.patchStatus, { detail: 'Base ref must be a valid git ref' })
      const at = state.projects.findIndex((p) => p.project_id === decodeURIComponent(record[1]))
      if (at < 0) return reply(404, { detail: 'Project not found; use nabla projects list' })
      const row = state.projects[at]
      if (Object.keys(changes).length === 1 && typeof changes.first_prompt === 'string') {
        const title = changes.first_prompt.split(/\s+/).filter(Boolean).join(' ').slice(0, 48).trimEnd()
        if (row.managed?.name_source === 'default') state.projects[at] = { ...row, name: title, managed: { ...row.managed, name_source: 'prompt' } }
        return reply(200, state.projects[at])
      }
      state.projects[at] = { ...row, ...changes, ...(row.managed && 'name' in changes ? { managed: { ...row.managed, name_source: 'manual' } } : {}) }
      return reply(200, state.projects[at])
    }
    const one = /^\/api\/projects\/jobs\/([^/]+)$/.exec(url.pathname)
    if (one && method === 'GET') {
      const doc = typeof state.job === 'function' ? await state.job(decodeURIComponent(one[1])) : state.job
      return doc ? reply(200, doc) : missing()
    }
    if (one && method === 'DELETE') {
      calls.stops.push(decodeURIComponent(one[1]))
      const doc = typeof state.stop === 'function' ? await state.stop(decodeURIComponent(one[1])) : state.stop
      return doc ? reply(200, doc) : missing()
    }
    return missing()
  })
  await page.route((url) => url.pathname.startsWith('/api/folders'), (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'GET' && url.pathname === '/api/folders/recent') return route.fulfill({ json: { recent: [] } })
    if (req.method() === 'GET' && url.pathname === '/api/folders/projects') return route.fulfill({ json: { projects: [] } })
    if (req.method() === 'GET' && url.pathname === '/api/folders') return route.fulfill({ json: listing(url.searchParams.get('path') || '') })
    return route.fulfill({ status: 404, json: { detail: 'Not Found' } })
  })
  // 대화 상대 Del 하나 - 상대가 없으면 입력칸이 꺼져 포커스를 받지 못한다
  if (state.del) {
    await page.route((url) => url.pathname === '/api/platform-agents', (route) => route.fulfill({ json: { agents: [{ id: 'del', name: 'Del', available: true }] } }))
    await page.route((url) => url.pathname === '/api/platform-agents/del/candidates', (route) => route.fulfill({ json: { platform: 'del', candidates: [], pinned: null } }))
  }
  return { state, calls }
}

// 레일 nav 의 탭 — 아래 묶음(사용률 · 계정 · 상태 항목)과 섞이지 않게 레일의 nav 안에서만 찾는다.
// 레일 항목에는 보이는 글자가 없다 - 탭 이름은 aria-label 이고 숫자 표지(aria-hidden)는 이름이 아니다(`railTabNames`, frame.js)
const nav = (page, name) => railItem(page, name)          // 주 탭은 nav 에도 아래 묶음에도 선다(D669 - Workspace 는 계정 얼굴 바로 위)

async function openApp(page) {
  await page.goto('/')
  // 입구(AccessGate)가 앱을 그린 뒤 — 개발 서버의 첫 요청은 새 모듈을 변환하느라 느릴 수 있다
  await expect(nav(page, 'Workspace')).toBeVisible({ timeout: 20_000 })
}

async function openWorkspace(page) {
  await openApp(page)
  await nav(page, 'Workspace').click()
  await expect(page.getByTestId('workspace-tab')).toBeVisible()
}

// 방 목록의 줄과 연 방 - 둘 다 프로젝트 id 로 찾는다. 들어오면 방 하나가 저절로 열려 있으므로, 시험이 재는 방은 이름으로 고르지 않고 이 둘로 고른다
const navRow = (page, id) => page.locator(`[data-testid="workspace-nav-row"][data-project-id="${id}"]`)
const room = (page, id) => page.locator(`[data-testid="project-view"][data-project-id="${id}"]`)
const heading = (view, name) => view.getByRole('heading', { level: 1, name, exact: true })
const toast = (page) => page.getByTestId('toast')
async function openRoom(page, id) {
  await navRow(page, id).click()
  await expect(room(page, id)).toBeVisible()
  return room(page, id)
}

// 다른 길은 머리의 ⋯ 이 연다(D747 - `+` 는 창 없이 관리형 프로젝트를 만든다). 메뉴의 길은 창을 그 폼으로 연다. 여기서는 창의 Back 으로 첫 단계(네 줄)에 선다
async function openForm(page, item) {
  await page.getByTestId('workspace-nav-add-more').click()
  await page.getByRole('menuitem', { name: item, exact: true }).click()
  const dialog = page.getByTestId('add-project-dialog')
  await expect(dialog).toBeVisible()
  return dialog
}
async function openDialog(page) {
  const dialog = await openForm(page, 'Git URL…')
  const back = dialog.getByTestId('add-project-back')
  // 꺼진 길로 열린 창은 출처를 읽은 뒤 스스로 첫 단계에 선다 - 그 사이에 사라지는 Back 은 다시 본다
  await expect(async () => {
    if (await back.isVisible()) await back.click({ timeout: 1_000 })
    await expect(dialog.getByTestId('add-project-sources')).toBeVisible({ timeout: 1_000 })
  }).toPass()
  return dialog
}

// Create project 창의 첫 단계는 Chat 의 Sources 와 같은 네 줄이다(D701) - 줄을 누르면 그 길의 폼이고 머리의 Back 이 첫 단계로 돌아간다
const SOURCE_IDS = { 'New project': 'new', 'Local folder': 'local', 'Git URL': 'url', 'GitHub repository': 'github' }
const source = (dialog, title) => dialog.getByTestId(`add-project-source-${SOURCE_IDS[title]}`).getByRole('button').first()
async function pickSource(dialog, title) {
  const back = dialog.getByTestId('add-project-back')
  if (await back.count()) await back.click()
  await source(dialog, title).click()
  await expect(dialog.getByRole('heading', { name: title, exact: true })).toBeVisible()
}
// 폴더 단추의 접근 이름은 줄의 라벨과 지금 값을 함께 읽는다(`Folder Choose folder` · `Location src`)
const folderButton = (dialog) => dialog.getByRole('button', { name: /^Folder/ })
const locationButton = (dialog) => dialog.getByRole('button', { name: /^Location/ })

// `Local folder` 는 폴더 창을 곧바로 연다 - 그 창에서 레포를 고른다
async function pickProjectFolder(page) {
  const picker = page.getByTestId('folder-picker')
  await expect(picker.getByRole('heading', { name: 'Choose a project folder' })).toBeVisible()
  await picker.getByRole('button', { name: /^nabla\b/ }).click()
  await picker.getByRole('button', { name: 'Use this folder' }).click()          // 레포의 목록이 올 때까지 꺼져 있다
  await expect(picker).toHaveCount(0)
}

async function pickLocation(page, dialog) {
  await locationButton(dialog).click()
  const picker = page.getByTestId('folder-picker')
  await expect(picker.getByRole('heading', { name: 'Choose where to put it' })).toBeVisible()
  await picker.getByRole('button', { name: 'Use this folder' }).click()          // git 이 아니어도 된다
  await expect(picker).toHaveCount(0)
  await expect(locationButton(dialog)).toHaveAttribute('title', HOME)
}

// GitHub 길 — 레포 하나를 고르고 Location 을 정한다(이름은 레포 이름이 따라온다)
async function fillGithub(page, dialog) {
  await pickSource(dialog, 'GitHub repository')
  await dialog.locator('[data-repo="octo/api-server"]').click()
  await pickLocation(page, dialog)
}

// 더 볼 것은 방의 ⋯ 이 오른쪽 칸 하나에 연다(D766) - 메뉴는 body 포털이다
const projectMenu = (view) => view.getByRole('button', { name: 'More actions for this project', exact: true })
async function openPanel(view, id) {
  await projectMenu(view).click()
  await view.page().getByTestId(`project-open-${id}`).click()
  const panel = view.getByTestId(`${id}-panel`)
  await expect(panel).toBeVisible()
  return panel
}
async function openSettings(view) {
  const form = (await openPanel(view, 'settings')).getByTestId('project-settings')
  await expect(form).toBeVisible()
  return form
}
// 숨기기는 되돌릴 수 있어 묻지 않는다(D766) - 알림의 Undo 와 목록 아래의 Hidden projects 가 되살린다
async function hideProject(view) {
  await projectMenu(view).click()
  await view.page().getByRole('menuitem', { name: 'Hide project', exact: true }).click()
}

// 1
test('the rail main tabs are Chat, Agent Hub, Routines and Workspace, and Workspace opens the tab', async ({ page }) => {
  await stubApi(page)
  await openApp(page)
  expect(await railTabNames(page)).toEqual(['Chat', 'Agent Hub', 'Routines', 'Workspace'])   // Inbox · Tasks 는 D660 부터 Chat 의 엔진 사이드바의 줄이다
  const tab = nav(page, 'Workspace')
  await expect(tab).not.toHaveAttribute('aria-current', 'page')
  await tab.click()
  await expect(page.getByTestId('workspace-tab').getByRole('heading', { name: 'Workspace', exact: true })).toBeVisible()
  await expect(tab).toHaveAttribute('aria-current', 'page')
  await expect(nav(page, 'Chat')).not.toHaveAttribute('aria-current', 'page')
})

// 2
test('without the registry route Workspace says so and offers no Create project', async ({ page }) => {
  const { calls } = await stubApi(page, { listStatus: 404 })
  await openWorkspace(page)
  const tab = page.getByTestId('workspace-tab')
  await expect(tab.getByTestId('workspace-unavailable')).toHaveText("Projects aren't available on this version")
  await expect(tab.getByRole('button')).toHaveCount(0)                           // 동작 없음 - 머리의 단추도 빈 화면의 단추도 없다
  await expect(tab.getByText('Create project')).toHaveCount(0)
  expect(calls.lists).toBeGreaterThan(0)
  expect(calls.sources).toBe(0)                                                  // 열 창이 없으니 출처도 읽지 않았다
})

// 3
test('an empty registry shows No projects yet with one Create project button', async ({ page }) => {
  await stubApi(page, { projects: [] })
  await openWorkspace(page)
  const empty = page.getByTestId('workspace-empty')
  await expect(empty).toHaveText(/^\s*No projects yet\s*Create project\s*$/)               // 제목과 주 동작뿐 - 설명 문단이 없다
  await expect(page.getByTestId('workspace-tab').getByRole('button', { name: 'Create project', exact: true })).toHaveCount(1)
  await expect(empty.getByRole('button', { name: 'Create project', exact: true })).toBeVisible()
  await expect(page.getByTestId('project-view')).toHaveCount(0)
})

// 4 - 로컬 폴더도 202 와 일이다: 줄 선 일(queued)이 `Adding …` 으로 보이고, 다음 읽기에서 끝나 프로젝트 기록을 싣는다
test('Add project from a local folder sends the local body, follows the job and opens the new room', async ({ page }) => {
  const created = project(ID.fresh, 'Nabla app', { clones: [{ path: REPO, repo_id: 'eeeeeeeeeeeeeeee' }] })
  let release
  const gate = new Promise((resolve) => { release = resolve })
  const { state, calls } = await stubApi(page, {
    projects: [],
    sources: {
      sources: { local: ON, github: { available: false, reason: NO_GH }, url: { available: false, reason: null }, new: { available: false, reason: null } },
      create_github: { available: false, reason: NO_GH, requires_session: true, default_visibility: 'private' },
    },
    // 첫 일 읽기는 시험이 풀어 줄 때까지 붙든다 - 그 사이에 줄 선 일의 글을 본다. 풀리면 끝난 일(기록을 싣는다)과 새 목록이 함께 나간다
    job: async () => { await gate; state.projects.push(created); return done(created, { source: 'local', path: REPO }) },
  })
  await openWorkspace(page)
  const dialog = await openDialog(page)

  // 켜진 길은 로컬뿐 - GitHub 는 서버가 준 까닭이 줄로도 보이고, URL · Create new 는 까닭 없이 툴팁만 `Not available on this version` 이다
  // GitHub 줄은 서버가 준 까닭을 설명 줄로 보이고 끝에 `Setup Required` 가 선다(D701)
  await expect(source(dialog, 'Local folder')).toBeEnabled()
  await expect(source(dialog, 'GitHub repository')).toBeDisabled()
  await expect(source(dialog, 'GitHub repository')).toHaveAttribute('title', NO_GH)
  await expect(dialog.getByTestId('add-project-source-github')).toContainText(NO_GH)
  await expect(dialog.getByTestId('add-project-github-setup')).toHaveText('Setup Required')
  for (const name of ['Git URL', 'New project']) {
    await expect(source(dialog, name)).toBeDisabled()
    await expect(source(dialog, name)).toHaveAttribute('title', 'Not available on this version')
    await expect(dialog.getByTestId(`add-project-source-${SOURCE_IDS[name]}`)).not.toContainText('Not available on this version')
  }

  await pickSource(dialog, 'Local folder')
  await pickProjectFolder(page)
  await expect(folderButton(dialog)).toHaveAttribute('title', REPO)
  await dialog.getByLabel('Name', { exact: true }).fill('Nabla app')
  await expect(dialog.getByLabel('GitHub status')).toHaveCount(0)                // gh 를 못 쓰면 그 칸은 서지 않는다
  await dialog.getByTestId('add-project-submit').click()

  // 본문 - `source: 'local'` 과 고른 폴더 · 친 이름뿐(빈 칸은 빠진다)
  await expect.poll(() => calls.posts.length).toBe(1)
  expect(calls.posts[0]).toEqual({ source: 'local', path: REPO, name: 'Nabla app' })

  // 줄 선 일 - 창이 일 보기로 바뀌고 `Adding …` 이다(첫 읽기는 붙들려 있다)
  await expect(dialog.getByTestId('add-project-job-title')).toHaveText('Adding Nabla app')
  await expect(dialog.getByTestId('add-project-job')).toContainText('Starting')
  release()

  // 끝난 일 - 창이 닫히고 일에 실린 기록으로 그 방이 열린다. 창은 닫히며 내려갔다 - 이 PC 에는 Chat 이 없어 입력칸이 서지 않으므로 방의 제목이 포커스를 받는다
  await expect(dialog).toHaveCount(0)
  const view = room(page, ID.fresh)
  await expect(heading(view, 'Nabla app')).toBeVisible()
  await expect(heading(view, 'Nabla app')).toBeFocused()
  await expect(view.getByTestId('room-empty')).toContainText('Chat is not set up on this computer')
  await expect(view.getByTestId('room-composer')).toHaveCount(0)

  // 방 목록에 그 줄이 지금 줄로 서고 일 줄은 치워졌다
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(1)
  await expect(navRow(page, ID.fresh)).toHaveText('Nabla app')
  await expect(navRow(page, ID.fresh)).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('workspace-job')).toHaveCount(0)
  await expect(page.getByTestId('workspace-empty')).toHaveCount(0)
})

// 5
test('without the sources route only Open local folder is enabled and no reason lines show', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')], sources: null })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await expect(source(dialog, 'Local folder')).toBeEnabled()
  for (const name of ['GitHub repository', 'Git URL', 'New project']) {
    await expect(source(dialog, name)).toBeDisabled()
    await expect(source(dialog, name)).toHaveAttribute('title', 'Not available on this version')
  }
  await expect(dialog.getByTestId('add-project-github-setup')).toHaveCount(0)    // 까닭을 모르는 판이라 설정으로 보내지 않는다
  await expect(dialog.getByText('Not available on this version')).toHaveCount(0)   // 툴팁(title)뿐 - 줄로는 서지 않는다
  await expect(dialog.getByText(/ — /)).toHaveCount(0)
  await pickSource(dialog, 'Local folder')
  await expect(folderButton(dialog)).toBeVisible()                               // 로컬 길의 칸이 서 있다
  expect(calls.log).toContain('GET /api/projects/sources')
})

// 6
test('Clone from GitHub picks a repository and a Location, sends the clone body and follows the job to the new project', async ({ page }) => {
  const created = project(ID.fresh, 'api-server', { clones: [{ path: `${HOME}\\api-server`, repo_id: 'eeeeeeeeeeeeeeee' }] })
  const { state, calls } = await stubApi(page, { projects: [], job: RUNNING })
  await openWorkspace(page)
  const dialog = await openDialog(page)

  await pickSource(dialog, 'GitHub repository')
  const repos = dialog.getByTestId('add-project-repos')
  await expect(repos.getByRole('radio')).toHaveCount(2)
  await expect(repos.locator('[data-repo="octo/api-server"]')).toContainText('Private')
  await expect(repos.locator('[data-repo="octo/site"]')).not.toContainText('Private')
  // 찾기 글은 300ms 쉬고 간다 - 이름 · 설명으로 거른 레포만 남는다
  await dialog.getByLabel('Repository', { exact: true }).fill('api')
  await expect(repos.getByRole('radio')).toHaveCount(1)
  expect(calls.queries).toContain('api')
  await repos.getByRole('radio').click()
  await expect(repos.locator('[data-repo="octo/api-server"]')).toHaveAttribute('aria-checked', 'true')
  await expect(dialog.getByLabel('Name', { exact: true })).toHaveValue('api-server')       // 이름은 레포 이름이 따라온다

  await pickLocation(page, dialog)
  await expect(dialog.getByTestId('add-project-preview')).toHaveText(`${HOME}\\api-server`)
  await expect(dialog.getByLabel('GitHub status')).toBeChecked()
  const submit = dialog.getByTestId('add-project-submit')
  await expect(submit).toHaveText('Clone')
  await submit.click()

  // 본문 - 레포와 받을 자리(Location + 이름)뿐. 이름은 이미 path 의 마지막 조각이고, GitHub status 는 켜 둔 채면 싣지 않는다
  await expect.poll(() => calls.posts.length).toBe(1)
  expect(calls.posts[0]).toEqual({ source: 'github', repository: 'octo/api-server', path: `${HOME}\\api-server` })

  // 도는 일 - 창의 일 보기와 목록의 일 줄이 같은 진행을 말한다(첫 읽기가 0.5초 뒤에 온다)
  await expect(dialog.getByTestId('add-project-job-title')).toHaveText('Cloning api-server')
  await expect(dialog.getByTestId('add-project-job')).toContainText('Downloading · 40%', { timeout: 10_000 })
  await expect(page.getByTestId('workspace-job')).toContainText('Cloning api-server')
  await expect(page.getByTestId('workspace-job')).toContainText('Downloading · 40%')
  await expect(dialog.getByTestId('add-project-job-stop')).toBeEnabled()

  // 끝난 일 - 창이 닫히고 일에 실린 기록으로 프로젝트가 열린다
  state.projects.push(created)
  state.job = done(created)
  await expect(dialog).toHaveCount(0, { timeout: 10_000 })
  await expect(heading(room(page, ID.fresh), 'api-server')).toBeVisible()
  await expect(navRow(page, ID.fresh)).toHaveAttribute('aria-current', 'page')
  await expect(page.getByTestId('workspace-job')).toHaveCount(0)
})

// 7
test('a failed job shows its failure and cleanup lines in the dialog, then as a row with Dismiss in the list', async ({ page }) => {
  const failure = 'Could not clone api-server — Repository not found or access denied'
  await stubApi(page, {
    projects: [],
    job: job({ status: 'failed', stage: 'failed', progress: 40, error: 'Repository not found or access denied', cleanup: 'Job-created folder removed' }),
  })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await fillGithub(page, dialog)
  await dialog.getByTestId('add-project-submit').click()

  const view = dialog.getByTestId('add-project-job')
  await expect(dialog.getByRole('alert')).toContainText(failure, { timeout: 10_000 })
  await expect(view.getByTestId('add-project-job-cleanup').getByText('Job-created folder removed')).toBeHidden()   // 접힌 Details 안에 있다(D736)
  await expect(dialog.getByTestId('add-project-job-back')).toBeVisible()
  await expect(dialog.getByTestId('add-project-job-close')).toBeVisible()
  await expect(dialog.getByTestId('add-project-job-stop')).toHaveCount(0)

  // Close 는 창만 닫는다 - 실패한 일은 목록에 줄로 남는다
  await dialog.getByTestId('add-project-job-close').click()
  await expect(dialog).toHaveCount(0)
  const row = page.getByTestId('workspace-job')
  await expect(row).toHaveAttribute('data-state', 'failed')
  await expect(row.getByRole('alert')).toContainText(failure)
  await expect(row.getByText('Job-created folder removed')).toBeHidden()
  await row.getByRole('button', { name: 'Dismiss', exact: true }).click()
  await expect(row).toHaveCount(0)
  await expect(page.getByTestId('workspace-empty')).toBeVisible()                // 프로젝트가 없으니 빈 화면이 돌아온다
})

// 8
test('Stop asks the server to stop the job and the dialog says it stopped', async ({ page }) => {
  let release
  const gate = new Promise((resolve) => { release = resolve })
  const { calls } = await stubApi(page, {
    projects: [],
    job: RUNNING,
    // 멈추는 동안(DELETE 가 답하기 전)의 `Stopping` 을 보려고 응답을 붙든다
    stop: async () => { await gate; return job({ status: 'cancelled', stage: 'cancelled', progress: 40, cleanup: 'Job-created folder removed' }) },
  })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await fillGithub(page, dialog)
  await dialog.getByLabel('GitHub status').uncheck()                             // 사람이 끈 때만 `github_status: false` 가 실린다
  await dialog.getByTestId('add-project-submit').click()
  await expect.poll(() => calls.posts.length).toBe(1)
  expect(calls.posts[0]).toEqual({ source: 'github', repository: 'octo/api-server', path: `${HOME}\\api-server`, github_status: false })

  const view = dialog.getByTestId('add-project-job')
  await expect(view).toContainText('Downloading · 40%', { timeout: 10_000 })
  await dialog.getByTestId('add-project-job-stop').click()
  await expect(dialog.getByTestId('add-project-job-stop')).toBeDisabled()
  await expect(view).toContainText('Stopping')
  expect(calls.stops).toEqual(['job-1'])
  release()

  await expect(view).toContainText('Stopped cloning api-server')
  await expect(dialog.getByRole('alert')).toHaveCount(0)                         // 멈춤은 실패가 아니다
  await expect(view.getByTestId('add-project-job-cleanup').getByText('Job-created folder removed')).toBeHidden()   // 접힌 Details 안에 있다(D736)
  await expect(dialog.getByTestId('add-project-job-stop')).toHaveCount(0)
  await expect(dialog.getByTestId('add-project-job-back')).toBeVisible()
  await expect(dialog.getByTestId('add-project-job-close')).toBeVisible()
})

// 9
test('Clone from URL refuses credentials and enables Clone once a clean URL has a Location', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [] })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await pickSource(dialog, 'Git URL')
  const url = dialog.getByLabel('URL', { exact: true })
  const submit = dialog.getByTestId('add-project-submit')
  const problem = dialog.getByText('Remove the user name or token from the URL', { exact: true })
  await expect(submit).toHaveText('Clone')
  await expect(submit).toBeDisabled()

  await url.fill('https://user:token@github.com/octo/site.git')
  await expect(problem).toBeVisible()
  await expect(url).toHaveAttribute('aria-invalid', 'true')
  await expect(submit).toBeDisabled()

  await url.fill('https://github.com/octo/site.git')
  await expect(problem).toHaveCount(0)
  await expect(url).not.toHaveAttribute('aria-invalid', 'true')
  await expect(dialog.getByLabel('Name', { exact: true })).toHaveValue('site')          // 이름은 주소의 마지막 조각이 따라온다
  await expect(dialog.getByLabel('GitHub status')).toBeChecked()                         // github.com 주소이고 gh 로그인이 있다
  await expect(submit).toBeDisabled()                                                    // Location 이 아직 없다

  await pickLocation(page, dialog)
  await expect(dialog.getByTestId('add-project-preview')).toHaveText(`${HOME}\\site`)
  await expect(submit).toBeEnabled()

  // 자격이 든 주소로 돌아가면 Location 이 있어도 다시 막힌다
  await url.fill('https://user:token@github.com/octo/site.git')
  await expect(problem).toBeVisible()
  await expect(submit).toBeDisabled()
  expect(calls.posts).toEqual([])                                                        // 아무것도 보내지 않았다
})

// 인증 응답을 보류해도 로컬 생성과 열기가 모두 끝나야 한다. 서버가 지원한다고 답한 길만 켠다.
async function holdGithub(page) {
  let release
  const gate = new Promise((resolve) => { release = resolve })
  const pending = { available: false, reason: null }
  await page.route((url) => url.pathname === '/api/projects/sources', async (route) => {
    if (new URL(route.request().url()).searchParams.get('defer_github') === 'true') {
      return route.fulfill({ json: { github_pending: true, sources: { local: ON, new: ON, url: ON, github: pending }, create_github: pending } })
    }
    await gate
    return route.fallback()
  })
  return release
}

test('New project opens the registered project while GitHub is still checking', async ({ page }) => {
  const created = project(ID.fresh, 'tool', { github_status: false })
  const { state, calls } = await stubApi(page, { job: () => { state.projects = [created]; return done(created, { source: 'new' }) } })
  const release = await holdGithub(page)
  try {
    await openWorkspace(page)
    const dialog = await openDialog(page)
    await expect(source(dialog, 'New project')).toBeEnabled()
    await expect(source(dialog, 'GitHub repository')).toBeDisabled()
    await expect(dialog.getByTestId('add-project-github-setup')).toHaveCount(0)
    await pickSource(dialog, 'New project')
    await pickLocation(page, dialog)
    await dialog.getByLabel('Name', { exact: true }).fill('tool')
    await expect(dialog.getByLabel('Create GitHub repository')).toHaveCount(0)
    const read = page.waitForRequest((req) => new URL(req.url()).pathname === '/api/projects/jobs/job-1')
    await dialog.getByTestId('add-project-submit').click()
    expect(Number(new URL((await read).url()).searchParams.get('wait_ms'))).toBeGreaterThan(0)
    await expect(page.getByTestId('project-view').getByRole('heading', { name: 'tool', exact: true })).toBeVisible()
    expect(calls.posts).toEqual([{ source: 'new', path: HOME + '\\tool', default_branch: 'main' }])
    expect(calls.sources).toBe(0)
  } finally { release() }
})

test('the late GitHub result enables opt-in creation without resetting the local form', async ({ page }) => {
  await stubApi(page, { sources: sourcesDoc({ create: { available: true, reason: null } }) })
  const release = await holdGithub(page)
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await pickSource(dialog, 'New project')
  await dialog.getByLabel('Name', { exact: true }).fill('draft')
  release()
  await expect(dialog.getByLabel('Create GitHub repository')).not.toBeChecked()
  await expect(dialog.getByLabel('Create GitHub repository')).toBeVisible()
  await expect(dialog.getByLabel('Name', { exact: true })).toHaveValue('draft')
})

// 받을 자리를 고른 적이 없는 사람 - 서버가 준 자리가 서 있어 이름만 적으면 된다. 다른 곳을 고르는 창은 아직 없을 수 있는 그 폴더가 아니라 홈에서 연다
test('New project starts with a place to put it and asks only for a name', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [], sources: { ...sourcesDoc(), git_ready: true, location: `${HOME}\\nabla-projects` } })
  await openWorkspace(page)
  const dialog = await openForm(page, 'New project…')
  const name = dialog.getByLabel('Name', { exact: true })
  await expect(name).toBeFocused()
  await expect(locationButton(dialog)).toHaveAttribute('title', `${HOME}\\nabla-projects`)
  await name.fill('hello')
  await expect(dialog.getByTestId('add-project-preview')).toHaveText(`${HOME}\\nabla-projects\\hello`)
  await locationButton(dialog).click()
  const picker = page.getByTestId('folder-picker')
  await expect(picker.getByLabel('Folder path')).toHaveValue(HOME)
  await page.keyboard.press('Escape')
  await expect(picker).toHaveCount(0)
  await dialog.getByTestId('add-project-submit').click()
  await expect.poll(() => calls.posts).toEqual([{ source: 'new', path: `${HOME}\\nabla-projects\\hello`, default_branch: 'main' }])
})

// Git 이 없으면 어느 길도 되지 않는다 - 고르기 전에 말하고, 깔고 돌아오면 다시 읽어 길이 열린다
test('a computer without Git says so before any choice, and looks again when you come back', async ({ page }) => {
  const { state } = await stubApi(page, { projects: [], sources: { ...sourcesDoc(), git_ready: false } })
  await openWorkspace(page)
  const dialog = await openForm(page, 'Local folder…')
  const missing = dialog.getByTestId('git-missing')
  await expect(missing).toContainText("Projects need Git, which isn't installed.")
  await expect(missing.getByRole('link', { name: /^Get Git/ })).toHaveAttribute('href', 'https://git-scm.com/downloads')
  await expect(page.getByTestId('folder-picker')).toHaveCount(0)
  for (const title of Object.keys(SOURCE_IDS)) await expect(source(dialog, title)).toBeDisabled()
  await expect(dialog.getByTestId('add-project-github-setup')).toHaveCount(0)
  state.sources = { ...sourcesDoc(), git_ready: true }
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect(missing).toHaveCount(0)
  await source(dialog, 'Local folder').click()
  await expect(page.getByTestId('folder-picker')).toBeVisible()
})

// 10
test('Create new with GitHub asks for owner/name and sends the create fields', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [], sources: sourcesDoc({ create: { available: true, reason: null } }) })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await pickSource(dialog, 'New project')
  await pickLocation(page, dialog)
  await dialog.getByLabel('Name', { exact: true }).fill('tool')
  await expect(dialog.getByTestId('add-project-preview')).toHaveText(`${HOME}\\tool`)
  const submit = dialog.getByTestId('add-project-submit')
  await expect(submit).toHaveText('Create')
  await expect(submit).toBeEnabled()

  // GitHub 에도 만들기 - 켜면 `GitHub name` 과 `Private`(켠 채로)이 선다
  await expect(dialog.getByLabel('GitHub name')).toHaveCount(0)
  await dialog.getByLabel('Create GitHub repository').check()
  const ghName = dialog.getByLabel('GitHub name')
  await expect(ghName).toBeVisible()
  await expect(dialog.getByLabel('Private', { exact: true })).toBeChecked()
  const problem = dialog.getByText('Use owner/name, for example octo/my-project', { exact: true })
  await ghName.fill('octo')
  await expect(problem).toBeVisible()
  await expect(submit).toBeDisabled()
  await ghName.fill('octo/tool')
  await expect(problem).toHaveCount(0)
  await expect(submit).toBeEnabled()
  await submit.click()

  await expect.poll(() => calls.posts.length).toBe(1)
  expect(calls.posts[0]).toEqual({
    source: 'new', path: `${HOME}\\tool`, default_branch: 'main',
    create_github: true, repository: 'octo/tool', visibility: 'private',
  })
  await expect(dialog.getByTestId('add-project-job-title')).toHaveText('Creating tool')
})

// Chat 의 프로젝트 칩 · 작업 폴더 · New chat 을 재던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654)

// 12 - 방 목록의 줄 끝은 볼 일이 있는 방에만 선다(D530 · D766): 나를 기다리는 세션의 수가 먼저, 그다음이 도는 중의 호다(D786). 그 뜻은 줄의 설명으로도 읽힌다. 들어오면 가장 최근에 일이 있던 방이 열린다
test('a room counts the sessions waiting for you, or shows that one runs, and the room with the latest activity opens first', async ({ page }) => {
  const at = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString()
  await stubApi(page, {
    projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo'), project(ID.charlie, 'charlie')],
    counts: { state: 'ok', projects: {
      [ID.alpha]: { working: 2, waiting: 1, total: 5, lastActivityAt: at(30) }, [ID.bravo]: { working: 1, waiting: 0, total: 1, lastActivityAt: at(2) }, [ID.charlie]: { working: 0, waiting: 0, total: 3, lastActivityAt: at(90) } } },
  })
  await openWorkspace(page)
  await expect(page.getByTestId('workspace-nav-row')).toHaveText(['alpha1', 'bravo', 'charlie'])
  await expect(navRow(page, ID.alpha).getByTestId('workspace-nav-state')).toHaveText('1')
  await expect(navRow(page, ID.bravo).getByTestId('workspace-nav-state').locator('.running-arc')).toBeVisible()
  await expect(navRow(page, ID.alpha)).toHaveAccessibleDescription('1 waiting for you')
  await expect(navRow(page, ID.bravo)).toHaveAccessibleDescription('1 working')
  await expect(navRow(page, ID.charlie).getByTestId('workspace-nav-state')).toHaveCount(0)
  await expect(room(page, ID.bravo)).toBeVisible()
  await expect(navRow(page, ID.bravo)).toHaveAttribute('aria-current', 'page')
  await expect(heading(room(page, ID.bravo), 'bravo')).not.toBeFocused()                    // 저절로 열린 방은 포커스를 옮기지 않는다
})

// ── 아래는 위 열둘이 안 재는 설계 메모(§2.2 · §2.3 · §2.4 · §3.6)의 상태들이다 ──

// 13 - 계약의 세 물러나기 중 일 읽기의 404(첫 둘은 시험 2 · 5)
test('a job the server no longer knows ends as failed with This job is no longer known', async ({ page }) => {
  await stubApi(page, { projects: [], job: null })                                       // GET jobs/<id> 는 404
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await fillGithub(page, dialog)
  await dialog.getByTestId('add-project-submit').click()
  await expect(dialog.getByRole('alert')).toHaveText('Could not clone api-server — This job is no longer known', { timeout: 10_000 })
  await expect(dialog.getByTestId('add-project-job-back')).toBeVisible()
  await expect(dialog.getByTestId('add-project-job-stop')).toHaveCount(0)
})

// 14 - Back 은 칸을 그대로 둔 채 고르기로 돌아가고 실패한 일의 줄을 치운다
test('Back after a failed job returns to the form with the typed fields kept and drops the failed row', async ({ page }) => {
  await stubApi(page, {
    projects: [],
    job: job({ status: 'failed', stage: 'failed', error: 'Repository not found or access denied', cleanup: 'Job-created folder removed' }),
  })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await fillGithub(page, dialog)
  await dialog.getByLabel('Name', { exact: true }).fill('api-server-2')                  // 사람이 고친 이름
  await dialog.getByTestId('add-project-submit').click()
  await expect(dialog.getByRole('alert')).toContainText('Could not clone api-server-2 — Repository not found or access denied', { timeout: 10_000 })
  await expect(page.getByTestId('workspace-job')).toHaveCount(1)
  await dialog.getByTestId('add-project-job-back').click()

  await expect(dialog.getByTestId('add-project-job')).toHaveCount(0)
  await expect(dialog.getByRole('heading', { name: 'GitHub repository', exact: true })).toBeVisible()   // 고른 길의 폼 그대로다
  await expect(dialog.locator('[data-repo="octo/api-server"]')).toHaveAttribute('aria-checked', 'true')
  await expect(dialog.getByLabel('Name', { exact: true })).toHaveValue('api-server-2')
  await expect(locationButton(dialog)).toHaveAttribute('title', HOME)
  await expect(dialog.getByTestId('add-project-submit')).toBeEnabled()
  await expect(page.getByTestId('workspace-job')).toHaveCount(0)                         // 되돌아간 일은 목록에 남지 않는다
})

// 15 - 서버가 보냄을 거절하면 일이 생기지 않고 서버의 문장이 주 동작 위에 그대로 선다
test('a rejected add shows the server sentence above the buttons and keeps the form', async ({ page }) => {
  const { calls } = await stubApi(page, {
    projects: [],
    add: () => ({ status: 400, json: { detail: 'Destination must be a new or empty directory' } }),
  })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await fillGithub(page, dialog)
  await dialog.getByTestId('add-project-submit').click()
  const error = dialog.getByTestId('add-project-error')
  await expect(error).toHaveText('Destination must be a new or empty directory')
  await expect(error).toHaveAttribute('role', 'alert')
  expect(calls.posts).toHaveLength(1)
  await expect(dialog.getByTestId('add-project-job')).toHaveCount(0)                     // 일이 생기지 않았다
  await expect(page.getByTestId('workspace-job')).toHaveCount(0)
  await expect(dialog.getByTestId('add-project-submit')).toBeEnabled()
  await expect(dialog.locator('[data-repo="octo/api-server"]')).toHaveAttribute('aria-checked', 'true')
  await dialog.getByLabel('Name', { exact: true }).fill('api-server-2')                  // 칸을 고치면 오류가 걷힌다
  await expect(error).toHaveCount(0)
})

// 16 - 창을 닫는 길 셋은 아무것도 보내지 않고, Esc 는 맨 위 한 겹만 닫는다(폴더 고르기가 창 위에 있을 때)
test('Cancel, Close and Escape close the dialog without sending anything, and Escape closes only the folder picker above it', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')] })
  await openWorkspace(page)
  let dialog = await openDialog(page)
  await dialog.getByTestId('add-project-cancel').click()
  await expect(dialog).toHaveCount(0)

  dialog = await openDialog(page)
  await dialog.getByRole('button', { name: 'Close', exact: true }).click()
  await expect(dialog).toHaveCount(0)

  dialog = await openDialog(page)
  await pickSource(dialog, 'Local folder')
  const picker = page.getByTestId('folder-picker')
  await expect(picker).toBeVisible()                                                     // 폴더 창에서 시작한다
  await page.keyboard.press('Escape')
  await expect(picker).toHaveCount(0)
  await expect(dialog).toBeVisible()                                                     // 창은 그대로
  await expect(folderButton(dialog)).toBeFocused()
  await folderButton(dialog).click()                                                     // 닫은 뒤에는 칸이 다시 연다
  await expect(picker).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(picker).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  expect(calls.posts).toEqual([])
  await expect(nav(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
})

// 17 - 목록을 못 읽은 것은 "라우트가 없다" 가 아니다(404 만 그렇다) - 오류 한 줄과 Retry
test('a registry that fails to answer shows the error with Retry, and Retry reads the list again', async ({ page }) => {
  const { state } = await stubApi(page, { listStatus: 500 })
  await openWorkspace(page)
  const error = page.getByTestId('workspace-error')
  await expect(error).toContainText("Couldn't load projects")
  await expect(error.getByText('The registry is down')).toBeHidden()
  await expect(error).toHaveAttribute('role', 'alert')
  await expect(page.getByTestId('workspace-unavailable')).toHaveCount(0)
  await expect(page.getByTestId('workspace-nav-add')).toHaveCount(0)
  state.listStatus = 200
  state.projects = [project(ID.alpha, 'alpha')]
  await error.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(1)
  await expect(error).toHaveCount(0)
  await expect(page.getByTestId('workspace-nav-add')).toBeVisible()
})

// 18 - gh 를 못 쓰는 PC 에서 레포 찾기는 200 의 `available: false` 로 까닭을 준다 - 목록 자리의 한 줄이고 고를 레포가 없다
test('Clone from GitHub says why the repositories cannot be listed when the GitHub CLI is unusable', async ({ page }) => {
  await stubApi(page, { projects: [], reposDoc: { available: false, reason: NO_GH, repositories: [] } })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await pickSource(dialog, 'GitHub repository')
  await expect(dialog.getByRole('alert')).toHaveText(NO_GH)
  await expect(dialog.getByTestId('add-project-repos')).toHaveCount(0)
  await expect(dialog.getByTestId('add-project-submit')).toBeDisabled()
})

// 19 - GitHub 에 만들지 않으면 그 칸들은 본문에 없고, 쓴 기본 브랜치가 `main` 을 대신한다
test('Create new without GitHub sends only the path and the default branch, and a typed branch replaces main', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [], sources: sourcesDoc({ create: { available: true, reason: null } }) })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await pickSource(dialog, 'New project')
  await pickLocation(page, dialog)
  await dialog.getByLabel('Name', { exact: true }).fill('tool')
  await expect(dialog.getByLabel('Default branch')).toHaveAttribute('placeholder', 'main')
  await dialog.getByLabel('Default branch').fill('trunk')
  await expect(dialog.getByLabel('Create GitHub repository')).not.toBeChecked()
  await dialog.getByTestId('add-project-submit').click()
  await expect.poll(() => calls.posts.length).toBe(1)
  expect(calls.posts[0]).toEqual({ source: 'new', path: `${HOME}\\tool`, default_branch: 'trunk' })
  await expect(dialog.getByTestId('add-project-job-title')).toHaveText('Creating tool')
})

// 20 - `Private` 을 끄면 공개 레포다
test('Create new with GitHub sends visibility public when Private is turned off', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [], sources: sourcesDoc({ create: { available: true, reason: null } }) })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await pickSource(dialog, 'New project')
  await pickLocation(page, dialog)
  await dialog.getByLabel('Name', { exact: true }).fill('tool')
  await dialog.getByLabel('Create GitHub repository').check()
  await dialog.getByLabel('GitHub name').fill('octo/tool')
  await dialog.getByLabel('Private', { exact: true }).uncheck()
  await dialog.getByTestId('add-project-submit').click()
  await expect.poll(() => calls.posts.length).toBe(1)
  expect(calls.posts[0]).toEqual({
    source: 'new', path: `${HOME}\\tool`, default_branch: 'main',
    create_github: true, repository: 'octo/tool', visibility: 'public',
  })
})

// 21 - GitHub 레포 만들기는 브라우저 세션만 받는다(서버의 `needs: "session"` 403) - 판정은 서버의 것이고 화면은 로그인 덮개(`Sign in to Nabla`)를 연다
test('a session-only refusal of Create GitHub repository opens the sign-in gate', async ({ page }) => {
  const sentence = 'Creating a GitHub repository needs the browser session'
  const { calls } = await stubApi(page, {
    projects: [],
    sources: sourcesDoc({ create: { available: true, reason: null } }),
    add: () => ({ status: 403, json: { detail: sentence, needs: 'session' } }),
  })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await pickSource(dialog, 'New project')
  await pickLocation(page, dialog)
  await dialog.getByLabel('Name', { exact: true }).fill('tool')
  await dialog.getByLabel('Create GitHub repository').check()
  await dialog.getByLabel('GitHub name').fill('octo/tool')
  await dialog.getByTestId('add-project-submit').click()
  await expect(page.getByRole('heading', { name: /^Sign in (to Nabla|again)$/ })).toBeVisible()
  expect(calls.posts).toHaveLength(1)
  await expect(dialog.getByTestId('add-project-error')).toHaveText(sentence)             // 덮개 밑의 창에도 서버의 문장이 남아 있다
})

// 22 - Close 는 창만 닫는다: 일은 서버에서 계속되고, 끝나면 일 줄이 사라지며 프로젝트가 목록에 선다(보던 방을 빼앗지 않는다)
test('a job that finishes after its dialog was closed leaves the list and the new project takes its place', async ({ page }) => {
  const created = project(ID.fresh, 'api-server', { clones: [{ path: `${HOME}\\api-server`, repo_id: 'eeeeeeeeeeeeeeee' }] })
  const { state } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')], job: RUNNING })
  await openWorkspace(page)
  const dialog = await openDialog(page)
  await fillGithub(page, dialog)
  await dialog.getByTestId('add-project-submit').click()
  await expect(dialog.getByTestId('add-project-job')).toContainText('Downloading · 40%', { timeout: 10_000 })
  await dialog.getByTestId('add-project-job-close').click()
  await expect(dialog).toHaveCount(0)
  const row = page.getByTestId('workspace-job')
  await expect(row).toContainText('Cloning api-server')
  await expect(row).toContainText('Downloading · 40%')
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(1)

  state.projects.push(created)
  state.job = done(created)
  await expect(row).toHaveCount(0, { timeout: 10_000 })
  await expect(page.getByTestId('workspace-nav-row')).toHaveText(['alpha', 'api-server'])
  await expect(room(page, ID.alpha)).toBeVisible()
})

// 23 - 방의 머리와 ⋯: 멈춘 프로젝트는 `Paused`, 이 PC 에 폴더가 없으면 그렇다고 말하고 폴더의 동작과 입력칸이 없다
test('a room shows Paused, and a project without a folder here offers no folder actions and no composer', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await stubApi(page, {
    projects: [
      project(ID.alpha, 'alpha'),
      project(ID.bravo, 'bravo', { clones: [], autonomy: { stage: 'N2', paused: true } }),
    ],
    targets: TARGETS,
  })
  await openWorkspace(page)
  const bravo = await openRoom(page, ID.bravo)
  await expect(heading(bravo, 'bravo')).toBeFocused()                                    // 입력칸이 없으니 제목이 받는다
  await expect(bravo.getByText('Paused', { exact: true })).toBeVisible()
  await expect(bravo.getByTestId('room-no-folder')).toHaveText('This project has no folder on this computer.')
  await expect(bravo.getByTestId('room-composer')).toHaveCount(0)
  await projectMenu(bravo).click()
  await expect(page.getByRole('menuitem')).toHaveText(['Activity', 'Archived sessions', 'Project settings', 'Hide project'])
  await page.keyboard.press('Escape')

  const alpha = await openRoom(page, ID.alpha)
  await expect(alpha.getByText('Paused', { exact: true })).toHaveCount(0)
  await expect(alpha.getByTestId('room-composer-input')).toBeFocused()
  await projectMenu(alpha).click()
  await page.getByRole('menuitem', { name: 'Copy path', exact: true }).click()
  await expect(toast(page)).toHaveText('Path copied')
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${HOME}\\alpha`)
})

// 26 - 방의 흐름에 서는 옛 대화: 이 프로젝트의 체크아웃에서 연 대화만, 늦은 것이 아래다. 상태는 세션 상태(WP22)의 낱말이고 Chat 이 열 수 없으므로 `Answer in Chat` 이 없다.
// 옛 Nabla 대화의 줄은 그 대화의 마지막 run 을 Runs 에서 열고(불변식 5 - `runs/` 의 기록은 읽기만 한다), run 이 없는 대화는 그렇다고 한 줄로 말한다
test('a room lists its older chats, and an older chat opens its last run in Runs or says it has none', async ({ page }) => {
  await page.clock.setFixedTime(new Date(2026, 9, 30, 15, 30, 0))
  const at = (day, hour, minute) => new Date(2026, 9, day, hour, minute, 0).toISOString()
  await stubApi(page, {
    projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')],
    chats: [
      { id: 'c-old', title: 'Plan the docs', agent: 'del', workspace: `${HOME}\\alpha`, updated_at: at(29, 9, 0) },
      { id: 'c-new', title: 'Fix the retry bug', agent: 'codex', workspace: `${HOME}\\alpha\\backend`, updated_at: at(30, 14, 2) },
      { id: 'c-bravo', title: 'Elsewhere', agent: 'codex', workspace: `${HOME}\\bravo`, updated_at: at(30, 15, 0) },
      { id: 'c-none', title: 'No folder', agent: 'del', workspace: null, updated_at: at(30, 15, 10) },
    ],
    sessionState: {
      sessions: { 'chat:c-new': { state: 'Waiting', unread: true, worktree_id: 'eeeeeeeeeeeeeeee', evidence: 'approval', reason: 'awaiting_permission' } },
      worktrees: { eeeeeeeeeeeeeeee: { project_id: ID.alpha, state: 'Waiting', unread: true } },
      projects: { [ID.alpha]: { state: 'Waiting', unread: true } },
    },
    chatDocs: {
      'c-new': { id: 'c-new', agent: 'codex', workspace: `${HOME}\\alpha\\backend`, history: [], messages: [{ role: 'user', text: 'Please fix the retry bug' }] },
      'c-old': { id: 'c-old', agent: 'del', workspace: `${HOME}\\alpha`, history: [], messages: [
        { role: 'user', text: 'Plan the docs' }, { role: 'assistant', speaker: 'del', text: 'Here is the plan.', run_id: 'run-old-7' }] },
    },
  })
  // 끝에서 계정 항목의 숨은 설명(`Runs is open`)으로 Runs 가 열렸음을 잰다 - 얼굴은 누가 로그인했을 때만 서므로(D710) 입구 상태에 사람을 싣는다
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { authenticated: true, via: 'session', person: SIGNED_IN_PERSON } }))
  await openWorkspace(page)
  const view = await openRoom(page, ID.alpha)
  const rows = view.getByTestId('room-message')
  await expect(rows).toHaveCount(2)                                                      // bravo 의 대화 · 폴더 없는 대화는 이 프로젝트가 아니다
  await expect(rows.nth(0)).toContainText('Plan the docs')
  await expect(rows.nth(0)).toContainText('Del')
  await expect(rows.nth(0)).toHaveAttribute('data-state', 'idle')
  await expect(rows.nth(1)).toHaveAttribute('data-session-id', 'c-new')
  await expect(rows.nth(1)).toHaveAttribute('data-source', 'legacy')
  await expect(rows.nth(1)).toContainText('Fix the retry bug')
  await expect(rows.nth(1)).toContainText('Older chat')
  await expect(rows.nth(1)).toContainText('codex')
  await expect(rows.nth(1)).toHaveAttribute('data-state', 'waiting')                   // 승인 대기 - 볼 일이 있다
  await expect(rows.nth(1).getByTestId('room-state')).toHaveText('Waiting for you')
  await expect(view.getByTestId('room-answer')).toHaveCount(0)

  // run 이 없는 옛 대화 - 그렇다고 알리고 Workspace 에 머문다
  await rows.nth(1).getByRole('button', { name: 'Fix the retry bug' }).click()
  await expect(toast(page)).toHaveText('This chat has no run to open in Runs.')
  await expect(nav(page, 'Workspace')).toHaveAttribute('aria-current', 'page')

  // 답에 run 이 있는 옛 대화 - 그 마지막 run 을 Runs 에서 연다
  await rows.nth(0).getByRole('button', { name: 'Plan the docs' }).click()
  await expect(accountItem(page)).toHaveAccessibleDescription('Runs is open')
})

// 27 - Worktrees(방의 ⋯ 이 여는 칸): Main checkout 이 먼저, 그다음 git worktree 가 브랜치 이름 순. 상태 낱말은 Nabla 가 만든 worktree 의 롤업과 그 폴더에서 연 대화(바깥 worktree 도)에서 온다.
// 다른 탭에 갔다 와도 칸은 그대로 서 있고, 같은 것을 ⋯ 에서 다시 고르면 닫힌다
test('Worktrees lists the main checkout and the repository worktrees with their state, and stays open across tabs', async ({ page }) => {
  await stubApi(page, {
    projects: [project(ID.alpha, 'alpha')],
    worktrees: { [ID.alpha]: [
      { worktree_id: 'external_1', path: 'C:\\Users\\fixture\\wt\\zeta', branch: 'zeta', managed: false, missing: false, state: 'external' },
      { worktree_id: 'w1', path: 'C:\\Users\\fixture\\wt\\fix-retry', branch: 'fix/retry', managed: true, missing: false, state: 'active' },
      { worktree_id: 'w2', path: 'C:\\Users\\fixture\\wt\\gone', branch: 'old', managed: true, missing: true, state: 'setup_failed' },
      { worktree_id: 'external_2', path: 'C:\\Users\\fixture\\wt\\nabla-engine-7cd53ef7-daa96c85ad0b8a32', branch: 'models/new-prices', managed: false, missing: false, state: 'external' },
    ] },
    // 바깥 worktree 의 대화 - 세션 상태는 그 폴더를 경로 해시로 키 잡아(프로젝트를 모른다) 롤업으로는 그 줄에 닿지 않는다
    chats: [{ id: 'c-zeta', title: 'Try zeta', agent: 'codex', workspace: 'C:\\Users\\fixture\\wt\\zeta', updated_at: '2026-10-30T09:00:00' }],
    sessionState: {
      sessions: { 'chat:c-zeta': { state: 'Waiting', unread: false, worktree_id: 'path-hash-zeta', evidence: 'approval', reason: 'awaiting_permission' } },
      worktrees: { w1: { project_id: ID.alpha, state: 'Failed', unread: false }, 'path-hash-zeta': { project_id: null, state: 'Waiting', unread: false } },
      projects: {},
    },
  })
  await openWorkspace(page)
  const view = room(page, ID.alpha)
  const panel = await openPanel(view, 'worktrees')
  const rows = panel.getByTestId('project-worktree-row')
  await expect(rows).toHaveCount(5)
  await expect(rows.nth(0)).toHaveAttribute('data-main', 'true')
  await expect(rows.nth(0)).toContainText('alpha')
  await expect(rows.nth(0)).toContainText('Main checkout')
  await expect(rows.nth(1)).toContainText('fix/retry')
  await expect(rows.nth(1)).not.toContainText('fix-retry')                                                 // 가지가 이미 말한 폴더 이름은 곁에 서지 않는다
  await expect(rows.nth(1).getByTestId('project-worktree-state')).toHaveText('Failed')   // 세션 상태의 worktree 롤업
  await expect(rows.nth(2)).toHaveText('models/new-prices')                                                // 기계가 지은 폴더의 이름은 툴팁에만 있다
  await expect(rows.nth(2).getByText('models/new-prices')).toHaveAttribute('title', 'models/new-prices in nabla-engine-7cd53ef7-daa96c85ad0b8a32')
  await expect(rows.nth(3)).toContainText('old')
  await expect(rows.nth(3).getByText('gone', { exact: true })).toBeVisible()                               // 가지가 말하지 않은 폴더 이름은 곁에 선다
  await expect(rows.nth(3)).toContainText('Missing')
  await expect(rows.nth(3)).toContainText('Setup failed')
  await expect(rows.nth(4)).toContainText('zeta')
  await expect(rows.nth(4).getByTestId('project-worktree-state')).toHaveText('Waiting')                    // 그 폴더에서 연 대화의 상태
  await expect(rows.nth(0).getByTestId('project-worktree-state')).toHaveCount(0)
  await expect(panel.locator('.status-dot')).toHaveCount(0)                                                // 낱말이 상태를 말한다 - 점이 없다(D786)

  await expect(view.getByTestId('room-message')).toContainText('Try zeta')                                 // 바깥 worktree 의 대화도 이 방의 것이다

  await nav(page, 'Chat').click()
  await expect(panel).toBeHidden()
  await nav(page, 'Workspace').click()
  await expect(rows).toHaveCount(5)
  await projectMenu(view).click()
  await page.getByTestId('project-open-worktrees').click()
  await expect(panel).toHaveCount(0)
})

// 28 - Project settings 칸은 고친 칸만 보내고 서버의 거절은 그 문장대로다. ⋯ › Hide project 는 묻지 않고 숨기되 알림의 Undo 가 곧바로, 목록 아래 Hidden projects 의 Show 가 나중에 되살린다
test('Project settings renames the project, and Hide project comes back with Undo or with Show in Hidden projects', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')] })
  await openWorkspace(page)
  const view = await openRoom(page, ID.alpha)
  const form = await openSettings(view)
  const name = form.getByLabel('Name', { exact: true })
  await expect(name).toHaveValue('alpha')
  await expect(form.getByLabel('Default branch', { exact: true })).toHaveValue('')
  await expect(form.getByLabel('GitHub status', { exact: true })).toBeChecked()

  await name.fill('  ')
  await expect(form.getByText('Enter a name', { exact: true })).toBeVisible()
  await expect(form.getByTestId('project-settings-save')).toBeDisabled()

  state.patchStatus = 400
  await name.fill('Alpha app')
  await form.getByLabel('Default branch', { exact: true }).fill('bad..ref')
  await form.getByTestId('project-settings-save').click()
  await expect(form.getByTestId('project-settings-error')).toHaveText('Base ref must be a valid git ref')

  state.patchStatus = 200
  await form.getByLabel('Default branch', { exact: true }).fill('dev')
  await form.getByLabel('GitHub status', { exact: true }).uncheck()
  await form.getByTestId('project-settings-save').click()
  await expect(form.getByTestId('project-settings-saved')).toHaveText('Saved')
  expect(calls.patches.at(-1)).toEqual({ id: ID.alpha, changes: { name: 'Alpha app', default_branch: 'dev', github_status: false } })
  await expect(heading(view, 'Alpha app')).toBeVisible()
  await expect(navRow(page, ID.alpha)).toHaveText('Alpha app')

  // 고친 것이 없으면 요청 없이 `Saved` 다
  await name.fill('Alpha app')
  await form.getByTestId('project-settings-save').click()
  await expect(form.getByTestId('project-settings-saved')).toBeVisible()
  expect(calls.patches).toHaveLength(2)

  // 숨긴다 - 다음 방이 이어 열리고, ⋯ 는 방과 함께 내려갔으므로 목록의 지금 줄이 포커스를 받는다
  await hideProject(view)
  await expect(view).toHaveCount(0)
  expect(calls.patches.at(-1)).toEqual({ id: ID.alpha, changes: { hidden: true } })
  await expect(toast(page)).toContainText('Alpha app is hidden')
  await expect(room(page, ID.bravo)).toBeVisible()
  await expect(navRow(page, ID.bravo)).toBeFocused()
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(1)
  const hidden = page.getByTestId('workspace-hidden')
  await expect(hidden.locator('summary')).toHaveText('Hidden projects (1)')

  // 되돌린다 - 알림의 Undo
  await toast(page).getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(view).toBeVisible()
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(2)
  await expect(hidden).toHaveCount(0)
  await expect(toast(page)).toHaveCount(0)
  expect(calls.patches.at(-1)).toEqual({ id: ID.alpha, changes: { hidden: false } })

  // 다시 숨기고 목록 아래의 Show 로 되살린다
  await hideProject(view)
  await hidden.locator('summary').click()
  await hidden.getByRole('button', { name: 'Show Alpha app', exact: true }).click()
  await expect(view).toBeVisible()
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(2)
  expect(calls.patches.at(-1)).toEqual({ id: ID.alpha, changes: { hidden: false } })
  await expect(hidden).toHaveCount(0)
})

// 30 - 공유 모드의 멤버는 등록부를 못 읽는다(403) - 다시 해도 같으므로 Retry 없이 까닭 한 줄이고, Chat 의 칩도 없다
test('a member of a shared Nabla is told only the owner can open projects, with no Retry', async ({ page }) => {
  await stubApi(page, { listStatus: 403 })
  await openWorkspace(page)
  const tab = page.getByTestId('workspace-tab')
  await expect(tab.getByTestId('workspace-denied')).toHaveText('Only the owner of this computer can open projects')
  await expect(tab.getByTestId('workspace-error')).toHaveCount(0)
  await expect(tab.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(0)
  await expect(page.getByTestId('workspace-nav-add')).toHaveCount(0)
})

// Chat 의 프로젝트 칩 · 작업 폴더 · New chat 을 재던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654)

// 35 - 숨기기의 응답이 늦게 와도 그 사이 연 다른 프로젝트의 방은 그대로다(P2)
test('a hide that finishes after switching to another project leaves that project open', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')] })
  let release = () => {}
  state.patchGate = new Promise((resolve) => { release = resolve })
  await openWorkspace(page)
  await hideProject(await openRoom(page, ID.alpha))
  await expect.poll(() => calls.patches.length).toBe(1)                                   // PATCH 는 서버에서 붙잡혀 있다
  const bravo = await openRoom(page, ID.bravo)
  await projectMenu(bravo).click()
  await expect(page.getByRole('menuitem', { name: 'Hide project', exact: true })).toBeEnabled()    // 기다리는 것은 숨기는 프로젝트의 ⋯ 뿐이다(45)
  await page.keyboard.press('Escape')

  const lists = calls.lists
  release()
  await expect.poll(() => calls.lists).toBeGreaterThan(lists)                              // 숨기기가 끝나 등록부를 다시 읽었다
  await expect(navRow(page, ID.alpha)).toHaveCount(0)
  await expect(bravo).toBeVisible()
  await expect(toast(page)).toContainText('alpha is hidden')
  expect(state.projects.find((p) => p.project_id === ID.alpha).hidden).toBe(true)
})

// 36 - 바깥 worktree 의 대화를 귀속하려면 worktree 목록이 있어야 한다 - 그 읽기가 실패하면 조용히 넘기지 않고 까닭과 Retry 를 보이며, 다시 읽으면 그 대화가 흐름에 선다(P2)
test('a failed worktree read says so with Retry, and Retry brings the chats of outside worktrees', async ({ page }) => {
  const { state } = await stubApi(page, {
    projects: [project(ID.alpha, 'alpha')],
    worktrees: { [ID.alpha]: [{ worktree_id: 'external_1', path: 'C:\\Users\\fixture\\wt\\zeta', branch: 'zeta', managed: false, missing: false, state: 'external' }] },
    worktreesStatus: 500,
    chats: [{ id: 'c-zeta', title: 'Try zeta', agent: 'codex', workspace: 'C:\\Users\\fixture\\wt\\zeta', updated_at: '2026-10-30T09:00:00' }],
  })
  await openWorkspace(page)
  const view = room(page, ID.alpha)
  const problem = view.getByTestId('room-worktrees-error')
  await expect(problem).toContainText("Couldn't load worktrees")
  await expect(problem.getByText("Could not access this project's worktree files")).toBeHidden()   // 서버의 문장은 접힌 Details 안이다(D736)
  await expect(view.getByTestId('room-message')).toHaveCount(0)

  state.worktreesStatus = 200
  await problem.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(view.getByTestId('room-message')).toHaveCount(1)
  await expect(view.getByTestId('room-message')).toContainText('Try zeta')
  await expect(problem).toHaveCount(0)
})

// ── Cursor Bugbot 의 지적(504f1b56) ──

// Chat 의 프로젝트 칩 · 작업 폴더 · New chat 을 재던 시험은 Nabla 의 Chat 화면과 함께 걷었다(D654)

// 38 - 숨긴 줄 읽기가 실패하면 목록 아래에 그 까닭과 Retry 를 보인다 - 마지막 프로젝트를 숨긴 직후 그 읽기가 실패해도 Retry 로 Hidden projects 의 Show 에 닿는다.
// 조용히 넘기면 빈 화면에 다시 읽을 계기가 없어 그 프로젝트를 되살릴 길이 없다
test('a failed read of hidden projects says why with Retry, so hiding the last project never strands it', async ({ page }) => {
  const { state } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')] })
  let hiddenStatus = 200
  await page.route((url) => url.pathname === '/api/projects' && url.searchParams.get('include_hidden') === 'true', (route) => (hiddenStatus === 200
    ? route.fallback() : route.fulfill({ status: hiddenStatus, json: { detail: 'The registry is down' } })))
  await openWorkspace(page)
  const tab = page.getByTestId('workspace-tab')
  const problem = tab.getByTestId('workspace-hidden-error')
  const hidden = tab.getByTestId('workspace-hidden')
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(1)

  hiddenStatus = 500
  await hideProject(room(page, ID.alpha))
  await expect(toast(page)).toContainText('alpha is hidden')
  await expect(tab.getByTestId('workspace-empty')).toBeVisible()                         // 마지막 프로젝트였다 - 목록이 비었다
  await expect(problem).toContainText("Couldn't load hidden projects")
  await expect(hidden).toHaveCount(0)
  await expect(tab.getByTestId('workspace-error')).toHaveCount(0)                        // 목록 자체는 읽었다

  hiddenStatus = 200
  await problem.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(hidden.locator('summary')).toHaveText('Hidden projects (1)')
  await expect(problem).toHaveCount(0)
  await hidden.locator('summary').click()
  await hidden.getByRole('button', { name: 'Show alpha', exact: true }).click()
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(1)
  await expect(room(page, ID.alpha)).toBeVisible()
  expect(state.projects[0].hidden).toBe(false)
})

// 39 - 숨기기가 실패하면 그 까닭은 아직 그 방을 보고 있으면 그 방의 한 줄로, 옮겨 갔으면 알림으로 선다 - 그사이 연 다른 방에 남의 실패를 띄우지 않고, 조용히 사라지지도 않는다
test('a hide that fails says why in that room, or as a toast once the person has left it', async ({ page }) => {
  await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')] })
  // alpha 의 숨기기는 늘 실패한다. `gate` 가 서 있으면 풀 때까지 붙잡힌다
  let gate = null
  let waiting = 0
  await page.route((url) => url.pathname === `/api/projects/${ID.alpha}`, async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    if (gate) { waiting += 1; await gate }
    return route.fulfill({ status: 500, json: { detail: 'The registry is down' } })
  })
  await openWorkspace(page)
  const SENTENCE = "Couldn't hide alpha"

  // 그 방에 머물러 있으면 그 방의 한 줄이다
  const alpha = await openRoom(page, ID.alpha)
  await hideProject(alpha)
  await expect(alpha.getByTestId('project-error')).toContainText(SENTENCE)
  await expect(toast(page)).toHaveCount(0)

  // 응답을 기다리는 사이 다른 방으로 옮겼으면 그 방에는 서지 않고 알림이 말한다. 줄은 그대로 남는다
  let release = () => {}
  gate = new Promise((resolve) => { release = resolve })
  await hideProject(alpha)
  await expect.poll(() => waiting).toBe(1)
  const bravo = await openRoom(page, ID.bravo)
  release()
  await expect(toast(page)).toContainText(SENTENCE)
  await expect(bravo.getByTestId('project-error')).toHaveCount(0)
  await expect(bravo).toBeVisible()
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(2)
  await expect(alpha).toHaveCount(0)
})

// ── Codex 2차 검토(d3e40edc)의 지적 ──

test('a settings save that finishes late leaves the settings of the project opened since alone', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')] })
  let release = () => {}
  state.patchGate = new Promise((resolve) => { release = resolve })
  await openWorkspace(page)
  let form = await openSettings(await openRoom(page, ID.alpha))
  await form.getByLabel('Name', { exact: true }).fill('Alpha app')
  await form.getByTestId('project-settings-save').click()
  await expect.poll(() => calls.patches.length).toBe(1)                                   // PATCH 는 서버에서 붙잡혀 있다
  form = await openSettings(await openRoom(page, ID.bravo))
  const name = form.getByLabel('Name', { exact: true })
  await name.fill('Bravo draft')

  const lists = calls.lists
  state.patchGate = null
  release()
  await expect.poll(() => calls.lists).toBeGreaterThan(lists)                              // alpha 의 저장이 끝나 등록부를 다시 읽었다
  await page.evaluate(() => new Promise((resolve) => { setTimeout(resolve, 200) }))
  await expect(name).toHaveValue('Bravo draft')
  expect(calls.patches).toEqual([{ id: ID.alpha, changes: { name: 'Alpha app' } }])
})

// 41 - 열린 대화를 다시 고를 때 앞선 전환을 무르던 시험(프로젝트 화면 · 기록 판에서 Chat 으로 대화 열기)은 그 길과 함께 걷었다(D654)

// 42 - Project settings 는 칸을 연 때의 값과 견준 칸만 보낸다 - 열린 동안 등록부의 30초 읽기가 다른 곳에서 바꾼 이름을 실어 와도, 고치지 않은 이름을 옛 값으로 되돌려 보내지 않는다
test('saving settings sends only what was changed there, even after the registry brings a rename made elsewhere', async ({ page }) => {
  await page.clock.install()                                                             // 시간은 자연스럽게 흐르고, 30초 읽기만 앞으로 돌린다
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')] })
  await openWorkspace(page)
  const view = room(page, ID.alpha)
  const form = await openSettings(view)
  await expect(form.getByLabel('Name', { exact: true })).toHaveValue('alpha')

  // 다른 창(CLI)이 이름을 바꿨고, 칸이 열린 동안 등록부의 30초 읽기가 그 기록을 실어 온다
  state.projects[0] = { ...state.projects[0], name: 'Alpha renamed' }
  const lists = calls.lists
  await page.clock.fastForward(31_000)
  await expect.poll(() => calls.lists).toBeGreaterThan(lists)
  await expect(heading(view, 'Alpha renamed')).toBeVisible()                             // 머리는 새 이름이다

  await form.getByLabel('Default branch', { exact: true }).fill('dev')
  await form.getByTestId('project-settings-save').click()
  await expect(form.getByTestId('project-settings-saved')).toBeVisible()
  expect(calls.patches).toEqual([{ id: ID.alpha, changes: { default_branch: 'dev' } }])
  await expect(heading(view, 'Alpha renamed')).toBeVisible()
})

// ── Codex 3차 검토(f133e10f)의 지적 ──

// 43 - 저장을 기다리는 동안은 설정의 칸을 고칠 수 없다 - 그사이 고친 값을 성공한 응답이 덮어 버리던 일이 없다. 글 칸은 읽기 전용이라 Enter 로 저장한
// 칸에 포커스가 남고, 실패하면 그 자리에서 다시 고쳐 저장한다
test('the settings fields are locked while a save is pending, so no edit is dropped when the answer comes', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')] })
  const hold = () => {
    let open = () => {}
    state.patchGate = new Promise((resolve) => { open = resolve })
    return () => { state.patchGate = null; open() }
  }
  await openWorkspace(page)
  const dialog = await openSettings(room(page, ID.alpha))
  const name = dialog.getByLabel('Name', { exact: true })
  const branch = dialog.getByLabel('Default branch', { exact: true })
  const github = dialog.getByLabel('GitHub status', { exact: true })
  const locked = async () => {
    await expect(branch).not.toBeEditable()
    await expect(name).not.toBeEditable()
    await expect(github).toBeDisabled()
    await expect(branch).toBeFocused()
  }

  // 응답을 기다리는 동안 칸이 잠겨 고친 값이 들어가지 않고, 실패하면 풀려 그 자리에서 다시 고친다
  state.patchStatus = 400
  let release = hold()
  await branch.fill('dev')
  await branch.press('Enter')
  await expect.poll(() => calls.patches.length).toBe(1)
  await locked()
  await page.keyboard.type('-release')
  await expect(branch).toHaveValue('dev')
  release()
  await expect(dialog.getByTestId('project-settings-error')).toHaveText('Base ref must be a valid git ref')
  await expect(branch).toBeEditable()
  await expect(branch).toBeFocused()

  // 다시 저장한다 - 기다리는 동안 친 글은 들어가지 않고, 보낸 값이 저장된 값이다
  state.patchStatus = 200
  release = hold()
  await branch.fill('release')
  await branch.press('Enter')
  await expect.poll(() => calls.patches.length).toBe(2)
  await locked()
  await page.keyboard.type('-2')
  await expect(branch).toHaveValue('release')
  release()
  await expect(dialog.getByTestId('project-settings-saved')).toBeVisible()
  expect(calls.patches).toEqual([
    { id: ID.alpha, changes: { default_branch: 'dev' } },
    { id: ID.alpha, changes: { default_branch: 'release' } },
  ])
  expect(state.projects[0].default_branch).toBe('release')
})

// ── Codex 4차 검토(1fb998de)의 지적 ──

// 44 - 늦게 끝난 숨기기가 뒤쪽의 방을 바꿔도, 그사이 연 창(전역 Settings) 안의 포커스를 방 목록으로 빼앗지 않는다 - 빼앗으면 Tab 이 창 밖으로 나간다
test('a hide that finishes while Settings is open leaves the focus inside Settings', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')] })
  let release = () => {}
  state.patchGate = new Promise((resolve) => { release = resolve })
  await openWorkspace(page)
  const view = await openRoom(page, ID.alpha)
  await hideProject(view)
  await expect.poll(() => calls.patches.length).toBe(1)                                   // PATCH 는 서버에서 붙잡혀 있다

  await railItem(page, 'Settings').click()                                                // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  const settings = page.getByRole('dialog', { name: 'Settings', exact: true })
  await expect(settings).toBeVisible()
  const close = settings.getByRole('button', { name: 'Done', exact: true })      // D670 - 칸의 머리 단추
  await close.focus()
  await expect(close).toBeFocused()

  const lists = calls.lists
  state.patchGate = null
  release()
  await expect.poll(() => calls.lists).toBeGreaterThan(lists)                              // 숨기기가 끝나 등록부를 다시 읽었다
  await expect(view).toHaveCount(0)                                                        // 뒤쪽은 다음 방으로 옮겨 갔다
  await expect(room(page, ID.bravo)).toHaveCount(1)
  await page.evaluate(() => new Promise((resolve) => { setTimeout(resolve, 200) }))
  await expect(close).toBeFocused()
  await page.keyboard.press('Tab')
  expect(await settings.evaluate((box) => box.contains(document.activeElement))).toBe(true)   // Tab 도 창 안에서 돈다
})

// ── Codex 5차 검토(2e420465)의 지적 ──

// 45 - 숨기기를 기다리는 동안은 그 프로젝트의 설정이 잠긴다 - 그사이 고친 이름을 늦게 온 성공이 방과 함께 버렸다(Codex 5차 검토 P2). 실패하면 풀려 그 자리에서 고친다.
// 성공하면 다시 읽기를 기다리지 않고 그 줄이 걷힌다(46)
test('the settings are locked while a hide is pending, so a late hide never throws away typed settings', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')] })
  const holdPatch = () => {
    let open = () => {}
    state.patchGate = new Promise((resolve) => { open = resolve })
    return () => { state.patchGate = null; open() }
  }
  await openWorkspace(page)
  const view = await openRoom(page, ID.alpha)
  const form = await openSettings(view)
  const name = form.getByLabel('Name', { exact: true })

  // 실패하는 숨기기 - 기다리는 동안 설정의 칸이 잠기고 ⋯ 의 숨기기는 다시 눌리지 않는다. 실패하면 풀린다
  state.patchStatus = 500
  let release = holdPatch()
  await hideProject(view)
  await expect.poll(() => calls.patches.length).toBe(1)                                   // PATCH 는 서버에서 붙잡혀 있다
  await expect(name).not.toBeEditable()
  await projectMenu(view).click()
  await expect(page.getByRole('menuitem', { name: 'Hiding…', exact: true })).toBeDisabled()
  await page.keyboard.press('Escape')
  release()
  await expect(view.getByTestId('project-error')).toContainText("Couldn't hide alpha")
  await expect(name).toBeEditable()

  // 성공하는 숨기기 - 다음 방으로 옮겨 가고 그 줄이 걷힌다
  state.patchStatus = 200
  release = holdPatch()
  await hideProject(view)
  await expect.poll(() => calls.patches.length).toBe(2)
  await expect(name).not.toBeEditable()
  release()
  await expect(toast(page)).toContainText('alpha is hidden')
  await expect(view).toHaveCount(0)
  await expect(navRow(page, ID.alpha)).toHaveCount(0)
})

// ── Codex 6차 검토(0ae01fd8)의 지적 ──

// 46 - 숨기기가 성공하면 다시 읽기를 기다리지 않고 그 줄을 등록부 저장소에서 걷는다 - 뒤따른 목록 읽기가 실패하면 낡은 줄이 남아, 그 줄로 다시 연 설정을 다음 읽기가
// 닫으며 고친 칸을 버렸다. 숨기기 전에 떠난 30초 읽기가 늦게 와도 그 줄을 되살리지 않고, 목록을 다시 읽은 뒤 Show 로 되살린다
test('a hide drops its row at once, so a failed list read leaves no stale row to reopen and lose settings', async ({ page }) => {
  await page.clock.install()                                                             // 시간은 자연스럽게 흐르고, 30초 읽기만 앞으로 돌린다
  const { state } = await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo')] })
  // 목록 읽기 - `stale` 이 서 있으면 다음 보이는 목록 읽기는 요청 때의 목록을 잡아 두었다가 풀 때 그대로 답한다(숨기기 전에 떠난 읽기). `failing` 이면 숨긴 줄 읽기까지 500 이다
  let failing = false
  let stale = null
  await page.route((url) => url.pathname === '/api/projects', async (route) => {
    const req = route.request()
    if (req.method() !== 'GET') return route.fallback()
    if (failing) return route.fulfill({ status: 500, json: { detail: 'The registry is down' } })
    if (stale && !stale.caught && new URL(req.url()).searchParams.get('include_hidden') !== 'true') {
      const hold = stale
      hold.caught = state.projects.filter((p) => p.hidden !== true).map((p) => ({ ...p }))
      await hold.gate
      await route.fulfill({ json: hold.caught })
      hold.delivered = true
      return undefined
    }
    return route.fallback()
  })
  await openWorkspace(page)
  const row = (id) => navRow(page, id)
  const listError = page.getByTestId('workspace-error')
  const view = await openRoom(page, ID.alpha)

  // 30초 읽기가 숨기기 전의 목록(alpha 가 보인다)을 들고 떠나 있다
  let release = () => {}
  stale = { gate: new Promise((resolve) => { release = resolve }), caught: null, delivered: false }
  await page.clock.fastForward(31_000)
  await expect.poll(() => stale.caught && stale.caught.length).toBe(2)

  // 숨기기는 성공하고 뒤따른 목록 읽기는 실패한다 - 그 줄은 남지 않는다
  failing = true
  await hideProject(view)
  await expect(listError).toBeVisible()
  await expect(toast(page)).toContainText('alpha is hidden')
  await expect(row(ID.alpha)).toHaveCount(0)
  await expect(row(ID.bravo)).toHaveCount(1)

  // 숨기기 전에 떠난 읽기가 이제 도착해도 그 줄을 되살리지 않는다
  release()
  await expect.poll(() => stale.delivered).toBe(true)
  await page.evaluate(() => new Promise((resolve) => { setTimeout(resolve, 200) }))
  await expect(row(ID.alpha)).toHaveCount(0)
  await expect(room(page, ID.bravo)).toBeVisible()
  await expect(page.getByText('This project is no longer registered')).toHaveCount(0)    // 연 방이 목록에서 빠졌다는 판정은 돌지 않았다(돌았으면 숨긴 줄도 못 읽어 빠졌다고 했다)

  // 목록을 다시 읽으면 서버도 숨긴 채이고, 숨긴 줄의 Show 가 되살린다
  failing = false
  await listError.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(listError).toHaveCount(0)
  await expect(row(ID.alpha)).toHaveCount(0)
  const hidden = page.getByTestId('workspace-hidden')
  await hidden.locator('summary').click()
  await hidden.getByRole('button', { name: 'Show alpha', exact: true }).click()
  await expect(row(ID.alpha)).toHaveCount(1)
})

// ── Codex 7차 검토(f6cfa82c)의 지적 ──

// 47 - Save 단추나 GitHub status 칸에서 저장해도 포커스는 그 자리에 남는다 - 저장을 기다리는 동안 그 자리가 꺼지면(`disabled`) 포커스를 잃었다(Codex 7차 검토 P2).
// 기다리는 동안 두 자리는 눌러도 아무 일이 없고, 실패하면 그 자리에서 다시 저장한다
test('saving from the Save button or the GitHub status box keeps the focus there', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')] })
  const hold = () => {
    let open = () => {}
    state.patchGate = new Promise((resolve) => { open = resolve })
    return () => { state.patchGate = null; open() }
  }
  await openWorkspace(page)
  const dialog = await openSettings(room(page, ID.alpha))
  const save = dialog.getByTestId('project-settings-save')
  const github = dialog.getByLabel('GitHub status', { exact: true })

  state.patchStatus = 400
  let release = hold()
  await dialog.getByLabel('Name', { exact: true }).fill('Alpha app')
  await save.focus()
  await page.keyboard.press('Enter')
  await expect.poll(() => calls.patches.length).toBe(1)
  await expect(save).toBeFocused()
  await expect(save).toBeDisabled()
  await page.keyboard.press('Enter')
  release()
  await expect(dialog.getByTestId('project-settings-error')).toHaveText('Base ref must be a valid git ref')
  await expect(save).toBeEnabled()
  await expect(save).toBeFocused()
  expect(calls.patches).toHaveLength(1)

  // GitHub status 칸에서 - 끄고 Enter 로 저장한다. 기다리는 동안 Space 는 칸을 바꾸지 않고, 성공하면 `Saved` 다
  release = hold()
  await github.focus()
  await page.keyboard.press('Space')
  await expect(github).not.toBeChecked()
  await page.keyboard.press('Enter')
  await expect.poll(() => calls.patches.length).toBe(2)
  await expect(github).toBeFocused()
  await expect(github).toBeDisabled()
  await page.keyboard.press('Space')
  await expect(github).not.toBeChecked()
  state.patchStatus = 200
  release()
  await expect(dialog.getByTestId('project-settings-saved')).toBeVisible()
  expect(calls.patches).toEqual([
    { id: ID.alpha, changes: { name: 'Alpha app' } },
    { id: ID.alpha, changes: { name: 'Alpha app', github_status: false } },
  ])
})

// ── Codex 8차 검토(a1f7fa62)의 지적 ──

// 48 - 응답이 끊긴 숨기기 뒤에 다시 연 설정 창이 다음 읽기에도 친 이름을 지키던 시험은 그 창과 함께 걷었다(D669 - 등록부에서 빠진 프로젝트의 방은 다음 방으로 옮겨 간다)

// t2067 - 이름이 레포를 말하지 않으면(한 글자 · 한글 자판에서 친 `ㅁ` 같은 이름) 그 레포 · 폴더 이름을 줄의 툴팁이 곁들인다(D605 · D766). 경로 전체는 어디에도 그리지 않는다
test('a project whose name does not say its repository says that repository in the tooltip', async ({ page }) => {
  await stubApi(page, {
    projects: [
      project(ID.alpha, 'ㅁ', { project_key: 'c:\\users\\fixture\\src\\nabla', remote: 'origin', clones: [{ path: `${HOME}\\nabla`, repo_id: 'eeeeeeeeeeeeeeee' }] }),
      project(ID.bravo, 'api-server'),
      project(ID.charlie, 'Billing', { project_key: 'github.com/octo/billing-service' }),
      project(ID.fresh, 'Build tools', { project_key: 'code.example:2222/acme/ui' }),            // 포트가 붙은 원격 열쇠 · 낱말의 일부만 겹치는 이름
    ],
  })
  await openWorkspace(page)
  await expect(page.getByTestId('workspace-nav-row')).toHaveText(['ㅁ', 'api-server', 'Billing', 'Build tools'])
  await expect(navRow(page, ID.alpha)).toHaveAccessibleName('ㅁ')                               // 줄의 이름은 프로젝트 이름 그대로다
  await expect(navRow(page, ID.alpha)).toHaveAttribute('title', 'ㅁ · nabla')
  await expect(navRow(page, ID.alpha)).toHaveAccessibleDescription(/nabla/)                      // 화면 읽기도 출처를 듣는다
  await expect(navRow(page, ID.bravo)).toHaveAttribute('title', 'api-server')                    // 이름이 이미 레포를 말한다
  await expect(navRow(page, ID.charlie)).toHaveAttribute('title', 'Billing · octo/billing-service')
  await expect(navRow(page, ID.fresh)).toHaveAttribute('title', 'Build tools · acme/ui')
  for (const at of await page.getByTestId('workspace-nav-row').all()) expect(await at.getAttribute('title')).not.toContain(HOME)
})

test('a long name stays inside the list and the room header at every width', async ({ page }) => {
  const long = 'An extremely long project name that keeps going well past the width of the name column'
  await page.setViewportSize({ width: 390, height: 800 })
  await stubApi(page, { projects: [project(ID.alpha, long, { autonomy: { stage: 'N3', paused: true }, brief: 'A long description of what this project is for and who reads it, longer than any header' })],
    counts: { state: 'ok', projects: { [ID.alpha]: { working: 1, waiting: 0, total: 1, lastActivityAt: null } } } })
  await openWorkspace(page)
  const fits = (locator) => expect.poll(() => locator.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  // 좁은 창은 한 칸씩이다 - 목록부터 보이고, 긴 이름은 말줄임하며 도는 표지는 줄 끝에 남는다
  const row = navRow(page, ID.alpha)
  for (const width of [390, 640]) {
    await page.setViewportSize({ width, height: 800 })
    await fits(page.getByTestId('workspace-nav'))
    await expect(row.getByTestId('workspace-nav-state')).toBeInViewport({ ratio: 1 })
  }
  await expect(row).toHaveAttribute('title', new RegExp(long))
  await row.click()
  const view = room(page, ID.alpha)
  for (const width of [390, 640, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 800 })
    await fits(view)
    await expect(projectMenu(view)).toBeInViewport({ ratio: 1 })
    await expect(view.getByText('Paused', { exact: true })).toBeInViewport({ ratio: 1 })
    await expect(view.getByTestId('room-view')).toBeInViewport({ ratio: 1 })
  }
})

// t2067 둘째 조각 - 목록이 길면(6개부터) 거르기 칸이 선다. 이름 · 출처를 견주고, 맞는 것이 없으면 그렇다고 말하며, Esc · Clear filter 가 지운다
test('a long project list can be filtered by name or repository', async ({ page }) => {
  const E = 'eeeeeeeeeeeeeeee'
  const F = 'ffffffffffffffff'
  await stubApi(page, {
    projects: [
      project(ID.alpha, 'ㅁ', { project_key: 'c:\\users\\fixture\\src\\nabla', clones: [{ path: `${HOME}\\nabla`, repo_id: 'eeeeeeeeeeeeeeee' }] }),
      project(ID.bravo, 'api-server'),
      project(ID.charlie, 'Billing', { project_key: 'github.com/octo/billing-service' }),
      project(ID.fresh, 'site'),
      project(E, 'docs'),
      project(F, 'infra'),
    ],
  })
  await openWorkspace(page)
  const rows = page.getByTestId('workspace-nav-row')
  await expect(rows).toHaveCount(6)
  const filter = page.getByRole('searchbox', { name: 'Filter projects' })
  await filter.fill('nabla')                                                                     // 출처(폴더 이름)로 찾는다
  await expect(rows).toHaveCount(1)
  await expect(rows).toHaveAttribute('data-project-id', ID.alpha)
  await filter.fill('BILL')                                                                      // 대소문자 무시
  await expect(rows).toHaveCount(1)
  await expect(rows).toHaveAttribute('data-project-id', ID.charlie)
  await filter.fill('octo')                                                                      // 툴팁이 말하는 출처(Billing 의 octo/billing-service)만 - 이름이 레포를
  await expect(rows).toHaveCount(1)                                                              // 말해 출처를 곁들이지 않는 api-server · site 등은 octo 로 맞지 않는다
  await expect(rows).toHaveAttribute('data-project-id', ID.charlie)
  await filter.fill('zzz')
  await expect(rows).toHaveCount(0)
  await expect(page.getByTestId('workspace-filter-empty')).toContainText('No projects match “zzz”')
  await page.getByRole('button', { name: 'Clear filter', exact: true }).focus()                 // 키보드로 지운다 - 단추가 사라져도 초점은 거르기 칸으로
  await page.keyboard.press('Enter')
  await expect(rows).toHaveCount(6)
  await expect(filter).toHaveValue('')
  await expect(filter).toBeFocused()
  await filter.fill('site')
  await expect(rows).toHaveCount(1)
  await filter.dispatchEvent('keydown', { key: 'Escape', isComposing: true })                   // 입력기의 조합 취소는 거르는 글을 지우지 않는다
  await expect(filter).toHaveValue('site')
  await filter.press('Escape')                                                                   // Esc 가 지운다
  await expect(filter).toHaveValue('')
  await expect(rows).toHaveCount(6)
  await expect(page.getByTestId('workspace-tab')).toBeVisible()                                  // Esc 는 Workspace 를 떠나지 않는다
})

test('a short project list has no filter', async ({ page }) => {
  await stubApi(page, { projects: [project(ID.alpha, 'alpha'), project(ID.bravo, 'bravo'), project(ID.charlie, 'charlie')] })
  await openWorkspace(page)
  await expect(page.getByTestId('workspace-nav-row')).toHaveCount(3)
  await expect(page.getByTestId('workspace-filter')).toHaveCount(0)
})

// 사람 칸(D607)은 걷었다 - 조직의 사람 줄과 Members 보기가 갈음한다(D674, organizations.spec.js)

// ── D747 원클릭 관리형 프로젝트 · 프롬프트 우선 · 머리의 이름 ────────────────────────────────────────────────

// M1 - `+` 는 창 없이 `Untitled project` 를 만들고 연다. 포커스는 제목이 아니라 입력칸으로 가고, 상대 목록은 그때 처음 읽는다.
//      다른 길(새 Git 레포 · 폴더 · Git URL · GitHub)은 곁의 ⋯ 에 남는다
test('Add project makes an Untitled managed project in one click, opens it and focuses the composer', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')], targets: TARGETS })
  await openWorkspace(page)
  await page.getByTestId('workspace-nav-add').click()
  const view = page.getByTestId('project-view')
  await expect(heading(view, 'Untitled project')).toBeVisible()
  await expect(view.getByTestId('room-composer-input')).toBeFocused()
  await expect(page.getByTestId('add-project-dialog')).toHaveCount(0)
  expect(calls.posts).toEqual([{ source: 'managed', request_id: expect.stringMatching(/^[0-9a-f]{32}$/) }])
  await expect(view.getByTestId('room-agent')).toHaveAccessibleName('Agent: Codex')
  await expect(page.getByTestId('workspace-nav').getByRole('button', { name: 'Untitled project', exact: true })).toHaveAttribute('aria-current', 'page')   // 목록을 다시 읽어 줄도 선다
  await page.getByTestId('workspace-nav-add-more').click()
  await expect(page.getByRole('menuitem')).toHaveText(['New project…', 'Local folder…', 'Git URL…', 'GitHub repository…'])
  await page.getByRole('menuitem', { name: 'GitHub repository…', exact: true }).click()
  await expect(page.getByTestId('add-project-dialog').getByRole('heading', { name: 'GitHub repository', exact: true })).toBeVisible()
  expect(calls.posts).toHaveLength(1)                                            // 메뉴의 길은 만들지 않고 창만 연다
})

// M2 - 빈 화면의 화살표 메뉴도 고른 길의 폼으로 창을 열고, Back 이 네 길의 첫 단계로 간다
test('the arrow next to Create project opens the dialog at the chosen source and Back reaches the four sources', async ({ page }) => {
  const { calls } = await stubApi(page, { projects: [] })
  await openWorkspace(page)
  const more = page.getByTestId('workspace-empty-add-more')
  await expect(more).toHaveAttribute('aria-label', 'More ways to add a project')
  await more.click()
  await expect(page.getByRole('menuitem')).toHaveText(['New project…', 'Local folder…', 'Git URL…', 'GitHub repository…'])
  await page.getByRole('menuitem', { name: 'Git URL…', exact: true }).click()
  const dialog = page.getByTestId('add-project-dialog')
  await expect(dialog.getByRole('heading', { name: 'Git URL', exact: true })).toBeVisible()
  await dialog.getByTestId('add-project-back').click()
  await expect(dialog.getByTestId('add-project-sources')).toBeVisible()
  await expect(dialog.getByTestId('add-project-sources').getByRole('listitem')).toHaveCount(4)
  expect(calls.posts).toEqual([])
})

// M3 - 첫 프롬프트는 그 폴더에 엔진 세션을 열고, 방을 떠나지 않은 채 그 세션이 흐름에 선다. 기본 이름(`Untitled project`)은 그 글로 지은 제목이 된다
test('the first prompt starts a session in the room and the project takes the suggested title', async ({ page }) => {
  const { state, calls } = await stubApi(page, { projects: [project(ID.alpha, 'alpha')], targets: TARGETS })
  await openWorkspace(page)
  await page.getByTestId('workspace-nav-add').click()
  const view = page.getByTestId('project-view')
  await expect(heading(view, 'Untitled project')).toBeVisible()
  const input = view.getByTestId('room-composer-input')
  await expect(input).toBeFocused()
  await expect(view.getByTestId('room-agent')).toHaveAccessibleName('Agent: Codex')
  await input.fill('Build a landing page for the spring sale')
  await input.press('Enter')
  await expect(view.getByTestId('room-message')).toHaveCount(1)
  await expect(view.getByTestId('room-message')).toContainText('Build a landing page for the spring sale')
  await expect(view.getByTestId('room-message').getByTestId('room-state')).toHaveText('Working')
  await expect(nav(page, 'Workspace')).toHaveAttribute('aria-current', 'page')
  await expect(input).toHaveValue('')                                             // 다음 일을 이어 맡길 수 있다
  await expect(input).toBeFocused()
  const created = state.projects.find((p) => p.managed)
  expect(calls.sessions).toEqual([{ id: created.project_id, body: {
    agent: { id: 'codex', accountVersion: 'acct-1' }, where: 'root', text: 'Build a landing page for the spring sale', requestKey: expect.stringMatching(/^ws-/),
  } }])
  await expect.poll(() => calls.patches.map((p) => p.changes)).toEqual([{ first_prompt: 'Build a landing page for the spring sale' }])
  await expect(heading(view, 'Build a landing page for the spring sale')).toBeVisible()
  await expect(navRow(page, created.project_id)).toHaveText('Build a landing page for the spring sale')
})

// M4 - 머리의 이름은 누르면 그 자리에서 고친다. Esc 는 버리고 Enter 는 저장한다. 사람이 고친 이름은 첫 프롬프트가 다시 덮지 않는다(화면이 제안을 보내지 않는다).
//      저절로 열린 방도 입력칸에 닿기 전에 누구에게 맡기는지 말한다 - 상대 목록(엔진)은 방이 그려진 뒤 한 번만 읽는다
test('clicking the project name renames it in place, and a renamed project keeps its name after the first prompt', async ({ page }) => {
  const managed = managedRow('0123456789abcdef0123456789abcdef')
  const { calls } = await stubApi(page, { projects: [managed, project(ID.alpha, 'alpha')], targets: TARGETS })
  const targetReads = []
  page.on('request', (req) => { if (new URL(req.url()).pathname === '/api/engine/targets') targetReads.push(req.method()) })
  await openWorkspace(page)
  const view = room(page, managed.project_id)
  const name = view.getByTestId('project-title')
  await expect(name).toHaveText('Untitled project')
  await expect(name).toHaveAttribute('title', 'Rename project')
  await name.click()
  const field = view.getByTestId('project-title-input')
  await expect(field).toBeFocused()
  await expect(field).toHaveValue('Untitled project')
  await field.fill('Throwaway')
  await field.press('Escape')                                                     // 버린다 - 보내지 않는다
  await expect(field).toHaveCount(0)
  await expect(name).toHaveText('Untitled project')
  await expect(name).toBeFocused()
  await name.click()
  await field.fill('   ')
  await field.press('Enter')
  await expect(view.getByTestId('project-title-error')).toHaveCount(0)            // 빈 글은 바꾸지 않고 닫는다
  await expect(field).toHaveCount(0)
  expect(calls.patches).toEqual([])
  await name.click()
  await field.fill('  Spring sale site  ')
  await field.press('Enter')
  await expect(heading(view, 'Spring sale site')).toBeVisible()
  await expect(name).toBeFocused()
  expect(calls.patches.map((p) => p.changes)).toEqual([{ name: 'Spring sale site' }])

  const input = view.getByTestId('room-composer-input')
  await expect(view.getByTestId('room-agent')).toHaveAccessibleName('Agent: Codex')
  await input.fill('Write the hero copy')
  expect(targetReads).toEqual(['GET'])                                            // 1분 안의 답을 그대로 쓴다
  await input.press('Enter')
  await expect(view.getByTestId('room-message')).toContainText('Write the hero copy')
  expect(calls.sessions).toHaveLength(1)
  expect(calls.patches.map((p) => p.changes)).toEqual([{ name: 'Spring sale site' }])   // 첫 프롬프트의 제목 제안이 없다
})

// M5 - 답을 모르는 실패(503)는 그 까닭과 Retry 이고, Retry 는 같은 열쇠로 다시 보낸다(서버가 같은 프로젝트를 돌려준다). 4xx 뒤에는 새 열쇠다
test('a create that fails says why with Retry, and Retry sends the same request key', async ({ page }) => {
  let fail = 503
  const { calls } = await stubApi(page, {
    projects: [project(ID.alpha, 'alpha')],
    managed: (body) => (fail
      ? { status: fail, json: { detail: fail === 503 ? 'Could not create the managed project. Retry with the same request_id.' : 'Cannot register this managed project in the requested scope' } }
      : { status: 200, json: { project: managedRow(body.request_id) } }),
  })
  await openWorkspace(page)
  await page.getByTestId('workspace-nav-add').click()
  const notice = page.getByTestId('workspace-notice')
  await expect(notice).toContainText("Couldn't create the project")
  await expect(room(page, ID.alpha)).toBeVisible()                              // 보던 방에 머문다
  fail = 409
  await notice.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect.poll(() => calls.posts.length).toBe(2)
  expect(calls.posts[1].request_id).toBe(calls.posts[0].request_id)             // 503 뒤의 다시 보내기는 같은 열쇠다
  fail = 0
  await page.getByTestId('workspace-nav-add').click()
  await expect(heading(page.getByTestId('project-view'), 'Untitled project')).toBeVisible()
  await expect(notice).toHaveCount(0)
  expect(calls.posts).toHaveLength(3)
  expect(calls.posts[2].request_id).not.toBe(calls.posts[1].request_id)         // 409 뒤에는 새 열쇠다
})
