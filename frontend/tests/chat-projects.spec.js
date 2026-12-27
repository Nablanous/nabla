// Chat 과 Workspace 의 프로젝트는 하나다(D697) - Chat 이 청한 Create project 는 Chat 위에서 끝나 그 프로젝트의 새 대화로 이어지고, 등록부의 프로젝트는 이름과 폴더째 런타임에 간다.
// 고르기의 줄과 이름 맞추기는 런타임의 시험(nablaProjects.browser.test.tsx)이 잰다. 런타임은 가짜다(engineFixture.js - 실제 엔진 · 모델 호출 없음).
import { test, expect } from '@playwright/test'
import { stubAdoptAll } from './adoptAll.js'
import { engineViewsReady, hostValue, runtimeCalls, runtimeOpensPlace, stubEngineChat } from './engineFixture.js'
import { railItem } from './frame.js'
import { managedRow, project } from './roomFixture.js'

const HOME = 'C:\\Users\\fixture\\src'
const ON = { available: true, reason: null }
const SOURCES = { sources: { local: ON, github: ON, url: ON, new: ON }, create_github: { available: false, reason: 'off', requires_session: true, default_visibility: 'private' } }

/** 등록부 한 벌 - `state.projects` 는 읽을 때마다 본다. 만들기(POST)는 일 없이 기록을 바로 준다 */
async function openChat(page, projects) {
  const state = { projects, posts: [] }
  await stubAdoptAll(page)
  await stubEngineChat(page)
  await page.addInitScript((location) => localStorage.setItem('nabla.workspace.location', location), HOME)
  await page.route((url) => url.pathname === '/api/projects/sources', (route) => route.fulfill({ json: SOURCES }))
  await page.route((url) => url.pathname === '/api/projects', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: state.projects })
    const body = route.request().postDataJSON()
    const row = project(`new${state.posts.length}`, body.path.split('\\').at(-1))
    state.posts.push(body)
    state.projects = [...state.projects, row]
    return route.fulfill({ status: 201, json: row })
  })
  await page.goto('/')
  await engineViewsReady(page)
  return state
}

const dialogOf = (page) => page.getByTestId('add-project-dialog')
async function createNew(page, name) {
  const dialog = dialogOf(page)
  await dialog.getByLabel('Name', { exact: true }).fill(name)
  await dialog.getByTestId('add-project-submit').click()
  await expect(dialog).toHaveCount(0)
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')      // Workspace 로 보내지 않는다
}

test('Create project from Chat opens over Chat on its four ways and ends in a new chat there', async ({ page }) => {
  const state = await openChat(page, [])

  // 사이드바 · 빈 화면의 단추 - 고른 길이 없으니 네 줄에서 열리고, 다 만들면 그 프로젝트로 새 대화를 연다
  await runtimeOpensPlace(page, { place: 'workspace', action: 'create-project' })
  await expect(dialogOf(page).getByTestId('add-project-sources')).toBeVisible({ timeout: 15_000 })     // 처음 읽는 화면이다
  await expect(railItem(page, 'Chat')).toHaveAttribute('aria-current', 'page')
  // 누른 줄은 다음 단계에서 사라진다 - 초점은 창 안의 첫 칸으로 간다. 뒤의 작성창에 글이 들어가지 않는다
  await dialogOf(page).getByTestId('add-project-source-url').getByRole('button').first().click()
  await expect(dialogOf(page).getByLabel('URL', { exact: true })).toBeFocused()
  await dialogOf(page).getByTestId('add-project-back').click()
  await dialogOf(page).getByTestId('add-project-source-new').getByRole('button').first().click()
  await expect(dialogOf(page).getByLabel('Name', { exact: true })).toBeFocused()      // 받을 자리는 지난번에 고른 곳이다
  await createNew(page, 'tool')
  expect(state.posts).toEqual([{ source: 'new', path: `${HOME}\\tool`, default_branch: 'main' }])
  await expect.poll(() => runtimeCalls(page, 'openProject')).toEqual([{ projectId: 'new0', workspaceRoot: `${HOME}\\tool` }])
  expect(await runtimeCalls(page, 'projectCreated')).toEqual([])

  // 고르기의 Sources 줄 - 그 길의 폼에서 열리고, 만든 것은 기다리던 초안에 청의 번호째 답한다
  await runtimeOpensPlace(page, { place: 'workspace', action: 'create-project', source: 'new', requestId: 'project-add-1' })
  await expect(dialogOf(page).getByRole('heading', { name: 'New project', exact: true })).toBeVisible()
  await createNew(page, 'site')
  await expect.poll(() => runtimeCalls(page, 'projectCreated')).toEqual([{ projectId: 'new1', workspaceRoot: `${HOME}\\site`, requestId: 'project-add-1' }])
  expect(await runtimeCalls(page, 'openProject')).toHaveLength(1)
})

test("Chat knows Nabla's projects by the names and folders Workspace has, and reads them again when it shows", async ({ page }) => {
  const made = managedRow('574bba9400565b1890080e5cf5f586ea')
  const state = await openChat(page, [project('p1', 'web-app'), { ...project('p2', 'elsewhere'), clones: [] }, made])
  const folder = made.clones[0].path
  await expect.poll(() => hostValue(page, 'projects')).toEqual([
    { projectId: 'p1', name: 'web-app', folders: [project('p1', 'web-app').clones[0].path] },
    { projectId: made.project_id, name: 'Untitled project', folders: [folder] },      // 이 PC 에 폴더가 없는 p2 는 싣지 않는다
  ])

  state.projects = [{ ...made, name: 'Make a page for my bakery' }]
  await railItem(page, 'Routines').click()
  await railItem(page, 'Chat').click()
  await expect.poll(() => hostValue(page, 'projects')).toEqual([{ projectId: made.project_id, name: 'Make a page for my bakery', folders: [folder] }])
})
