// 프로젝트의 사진(D813) - 방 목록과 방의 머리에 서는 그림, 그림이 없을 때의 글자, 사람이 올리고 거두는 길. 서버는 roomFixture.js 의 것이다.
// 폴더에서 아이콘을 찾는 규칙과 저장의 문은 tests/surface/test_project_pictures_api.py 가, 글자와 색은 tests/node/project-manager.test.mjs 가 잰다.
import { test, expect } from './nablaTest.js'
import { API, DOCS, MEMBER, ORG, WEB, openRoom, openWorkspace, roomRow } from './roomFixture.js'

const svg = (body, box = '0 0 32 32') => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${box}">${body}</svg>`
const dataUrl = (text) => `data:image/svg+xml;base64,${Buffer.from(text).toString('base64')}`
const ICON = dataUrl(svg('<circle cx="16" cy="16" r="16" fill="#0f9d76"/>'))
const face = (scope) => scope.getByTestId('project-face')
const upload = (page, name, mimeType, buffer) => page.getByTestId('project-picture-file').setInputFiles({ name, mimeType, buffer: Buffer.from(buffer) })
/** 저장한 그림의 한 점 `[r, g, b, a]` */
const pixel = (page, image, x, y) => page.evaluate(async ([src, at, down]) => {
  const picture = Object.assign(new Image(), { src })
  await picture.decode()
  const canvas = Object.assign(document.createElement('canvas'), { width: picture.width, height: picture.height })
  canvas.getContext('2d').drawImage(picture, 0, 0)
  return [picture.width, picture.height, ...canvas.getContext('2d').getImageData(at, down, 1, 1).data]
}, [image, x, y])

test('each project shows its own icon, or the first letter of its name', async ({ page }) => {
  await openWorkspace(page, { icons: { [DOCS]: ICON } })
  await expect(face(roomRow(page, 'docs'))).toHaveAttribute('src', ICON)
  await expect(face(roomRow(page, 'web-app'))).toHaveAttribute('data-letter', 'W')
  await expect(face(roomRow(page, 'api-server'))).toHaveAttribute('data-letter', 'A')
  await expect(page.getByTestId('workspace-nav').locator('.room-row > svg')).toHaveCount(0)              // 폴더 그림은 서지 않는다
  await expect(roomRow(page, 'web-app')).toHaveAccessibleName('web-app')                                // 그림과 글자는 장식이고, 글자는 줄의 글에도 섞이지 않는다
  await expect(roomRow(page, 'api-server')).toHaveText('api-server')
  const boxes = await page.getByTestId('workspace-nav').getByTestId('project-face').evaluateAll((all) => all.map((el) => { const { width, height, left } = el.getBoundingClientRect(); return [width, height, left] }))
  expect(new Set(boxes.map(String)).size).toBe(1)
})

test('an icon the browser cannot draw falls back to the letter', async ({ page }) => {
  await openWorkspace(page, { icons: { [API]: 'data:image/png;base64,AAAA' } })
  await expect(face(roomRow(page, 'api-server'))).toHaveAttribute('data-letter', 'A')
})

test('a click on the picture takes a new one, and the menu puts the project icon back', async ({ page }) => {
  const { state, view } = await openRoom(page, 'web-app', { icons: { [WEB]: ICON } })
  const button = view.getByTestId('project-picture')
  const chooser = page.waitForEvent('filechooser')
  await button.click()                                                                                   // 올린 것이 없으면 바로 파일을 고른다
  await (await chooser).setFiles({ name: 'photo.svg', mimeType: 'image/svg+xml', buffer: Buffer.from(svg('<rect width="64" height="32" fill="#c00000"/>', '0 0 64 32').replace('<svg', '<svg width="64" height="32"')) })
  await expect.poll(() => state.calls.pictures.length).toBe(1)
  const { pid, picture } = state.calls.pictures[0]
  expect(pid).toBe(WEB)
  expect(picture.image).toMatch(/^data:image\/webp;base64,/)
  const [width, height, red, , , alpha] = await pixel(page, picture.image, 2, 2)
  expect([width, height, alpha]).toEqual([160, 160, 255])                                                // 사진은 가운데를 채워 자른다
  expect(red).toBeGreaterThan(150)
  await expect(face(button)).toHaveAttribute('src', picture.image)
  await expect(face(roomRow(page, 'web-app'))).toHaveAttribute('src', picture.image)

  await button.click()
  await page.getByTestId('project-picture-remove').click()
  await expect(face(roomRow(page, 'web-app'))).toHaveAttribute('src', ICON)
  expect(state.calls.pictures.at(-1)).toEqual({ pid: WEB, picture: null })
})

test('a wide logo on a clear background is kept whole', async ({ page }) => {
  const { state } = await openRoom(page)
  const wide = svg('<circle cx="32" cy="8" r="8" fill="#c00000"/>', '0 0 64 16').replace('<svg', '<svg width="64" height="16"')
  await upload(page, 'logo.svg', 'image/svg+xml', wide)
  await expect.poll(() => state.calls.pictures.length).toBe(1)
  const { image } = state.calls.pictures[0].picture
  expect((await pixel(page, image, 80, 20)).at(-1)).toBe(0)                                              // 위아래는 비어 있고
  expect((await pixel(page, image, 80, 80)).at(-1)).toBe(255)                                            // 로고는 가운데 줄에 다 들어 있다
  expect((await pixel(page, image, 110, 80)).at(-1)).toBe(0)
})

test('a file that is no picture and a save that fails are said in one line, and the old picture stays', async ({ page }) => {
  const { state, view } = await openRoom(page, 'web-app', { icons: { [WEB]: ICON } })
  await upload(page, 'notes.png', 'image/png', 'not a picture')
  await expect(view.getByTestId('project-error')).toContainText("Couldn't read that picture")
  expect(state.calls.pictures).toEqual([])
  state.on[`PUT /api/projects/${WEB}/picture`] = () => ({ status: 500, json: { detail: 'Disk is full' } })
  await upload(page, 'logo.svg', 'image/svg+xml', svg('<rect width="32" height="32" fill="#c00000"/>').replace('<svg', '<svg width="32" height="32"'))
  await expect(view.getByTestId('project-error')).toContainText("Couldn't save the picture")
  await expect(face(view.getByTestId('project-picture'))).toHaveAttribute('src', ICON)
})

test('someone who only shares the project sees its letter and changes nothing', async ({ page }) => {
  const state = await openWorkspace(page, {
    access: MEMBER, projectsStatus: 403, icons: { [WEB]: ICON }, orgProjects: { [ORG]: [{ project_id: WEB, name: 'web-app', default_branch: null }] },
    organizations: { organizations: [{ id: ORG, name: 'Acme', workspace: { id: `ws_${'a'.repeat(32)}`, name: 'Acme' }, workspace_member: true }] },
  })
  const view = page.getByTestId('shared-project-view')                                                   // 방이 하나뿐이라 저절로 열린다
  await expect(face(view)).toHaveAttribute('data-letter', 'W')
  await expect(view.getByTestId('project-picture')).toHaveCount(0)
  expect(state.calls.log).not.toContain('GET /api/projects/pictures')
})
