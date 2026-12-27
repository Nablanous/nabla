// 폴더 피커(2026-09-04) — handoff 카드의 `Change` → FolderPicker 모달. 실모델은 부르지 않는다. 옛 입구였던 Chat 입력창의 폴더 알약은 Nabla 의 Chat 화면과
// 함께 걷었고(D654) 같은 부품을 Inbox 의 handoff 카드가 연다 - 카드의 기록 · 결정 라우트는 이 파일이 가짜로 답한다(누르지 않는다).
// 서버가 진짜 파일시스템을 읽으므로 이 레포 자체(git 저장소)와 OS 임시 폴더를 대상으로 탐색한다 —
// 어느 기계에서 돌려도 있는 폴더다. 만든 폴더는 finally 에서 지운다.
import { test, expect } from '@playwright/test'
import path from 'node:path'
import os from 'node:os'
import fs from 'node:fs'
import { openInbox } from './frame.js'

const REPO = path.resolve(process.cwd(), '..')
// 서버는 resolve 된 Windows 경로(역슬래시)를 돌려준다 — 비교는 구분자·대소문자를 눌러서
const norm = (p) => String(p).replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase()

// 기다리는 handoff 하나 - 받을 자리는 터미널이고 폴더는 아직 정하지 않았다(새 스크래치 폴더)
const HANDOFF = {
  schema: 1, id: 'hof_' + 'f'.repeat(32), requested_by: 'agent:claude', origin: { kind: 'run', run_id: 'run-folder', node: 'lead' }, target: 'claude',
  task: 'Fix the flaky upload test', task_kind: 'coding', reason: 'Someone has to watch it rerun', cwd: null, permission_mode: 'default',
  route: null, surface: 'terminal', report_back: false, state: 'pending', created_at: '2026-11-04T07:40:00Z', expires_at: '2099-01-01T00:00:00Z',
  updated_at: '2026-11-04T07:40:00Z',
}
const card = (page) => page.getByTestId('inbox-handoffs').getByTestId('handoff-card')
const folderOf = (page) => card(page).getByTestId('handoff-card-folder')

// Inbox 를 열고 카드의 `Change` 로 피커를 연다 - 카드의 승인 · 취소는 누르지 않는다
async function openPicker(page) {
  await page.route(/\/api\/agent-handoffs(?:[/?]|$)/, (route) => (route.request().method() === 'GET'
    ? route.fulfill({ json: { handoffs: [HANDOFF] } }) : route.fulfill({ status: 404, json: { detail: 'not in this fixture' } })))
  await page.goto('/')
  await openInbox(page)
  await expect(folderOf(page)).toHaveText('A new scratch folder')
  await card(page).getByTestId('handoff-card-folder-change').click()
}

test.describe('folder picker', () => {
  test('a home response arriving after path focus cannot become a prefix of the typed path', async ({ page }) => {
    const home = 'C:\\Users\\fixture'
    const target = home + '\\research'
    let homeRequests = 0
    let releaseHome
    const homeReady = new Promise((resolve) => { releaseHome = resolve })
    const requestedPaths = []
    await page.route('**/api/folders/recent', (route) => route.fulfill({ json: { recent: [] } }))
    await page.route('**/api/folders/projects', (route) => route.fulfill({ json: { projects: [] } }))
    await page.route(/\/api\/folders(?:\?.*)?$/, async (route) => {
      const requested = new URL(route.request().url()).searchParams.get('path') || ''
      requestedPaths.push(requested)
      if (!requested) {
        homeRequests++
        await homeReady
        return route.fulfill({ json: { path: home, parent: 'C:\\Users', is_git: false, selectable: false,
          entries: [{ name: 'home-child', path: home + '\\home-child', is_git: false }] } })
      }
      return route.fulfill({ json: { path: target, parent: home, is_git: true, selectable: true, entries: [] } })
    })
    await openPicker(page)
    const dlg = page.getByTestId('folder-picker')
    const pathBox = dlg.getByLabel('Folder path')
    await expect.poll(() => homeRequests).toBeGreaterThan(0)
    await pathBox.focus()
    // focus/select 와 첫 입력 사이에 초기 응답이 도착하는 순서를 고정한다.
    releaseHome()
    await expect(dlg.getByText('Projects', { exact: true })).toBeVisible()
    await expect(dlg.getByText('No projects registered yet')).toBeVisible()
    await expect(dlg.getByRole('button', { name: 'home-child', exact: true })).toBeVisible()
    await expect(pathBox).toHaveValue('')
    await pathBox.pressSequentially(target)
    await pathBox.press('Enter')
    await expect(dlg.getByRole('button', { name: 'Use this folder' })).toBeEnabled()
    expect(requestedPaths.filter(Boolean)).toEqual([target])
    await expect(pathBox).toHaveValue(target)
  })

  test('lists registered projects under Projects and picks one from the shortcut', async ({ page }) => {
    const home = 'C:\\Users\\me'
    const proj = 'C:\\Users\\me\\nabla'
    await page.route('**/api/folders/recent', (route) => route.fulfill({ json: { recent: [] } }))
    await page.route('**/api/folders/projects', (route) => route.fulfill({
      json: { projects: [{ name: 'nabla', path: proj, is_git: true, wsl: false, exists: true }] },
    }))
    await page.route(/\/api\/folders(?:\?.*)?$/, (route) => {
      const requested = new URL(route.request().url()).searchParams.get('path') || ''
      if (requested === proj) {
        return route.fulfill({ json: { path: proj, parent: home, is_git: true, selectable: true, entries: [] } })
      }
      return route.fulfill({ json: { path: home, parent: 'C:\\Users', is_git: false, selectable: false, entries: [] } })
    })
    await openPicker(page)
    const dlg = page.getByTestId('folder-picker')
    await expect(dlg.getByText('Projects', { exact: true })).toBeVisible()
    await expect(dlg.getByText('Orca projects')).toHaveCount(0)
    const shortcut = dlg.getByRole('button', { name: 'nabla', exact: true })
    await expect(shortcut).toBeVisible()
    await shortcut.click()
    await expect(dlg.getByLabel('Folder path')).toHaveValue(proj)
    await dlg.getByRole('button', { name: 'Use this folder' }).click()
    await expect(dlg).toBeHidden()
    // 고른 폴더는 카드의 Folder 줄에 경로 그대로 선다
    await expect(folderOf(page)).toHaveText(proj)
    await expect(folderOf(page)).toHaveAttribute('title', proj)
  })

  test('a computer without Git gets the way to it instead of a button that cannot work', async ({ page }) => {
    const plain = { path: 'C:\\Users\\me\\notes', parent: 'C:\\Users\\me', is_git: false, selectable: true, entries: [] }
    let gitReady = false
    await page.route('**/api/folders/recent', (route) => route.fulfill({ json: { recent: [] } }))
    await page.route('**/api/folders/projects', (route) => route.fulfill({ json: { projects: [] } }))
    await page.route(/\/api\/folders(?:\?.*)?$/, (route) => route.fulfill({ json: { ...plain, git_ready: gitReady } }))
    await openPicker(page)
    const dlg = page.getByTestId('folder-picker')
    const init = dlg.getByRole('button', { name: 'Initialize git here', exact: true })
    const link = dlg.getByRole('link', { name: /^Get Git/ })
    await expect(link).toHaveAttribute('href', 'https://git-scm.com/downloads')
    await expect(init).toHaveCount(0)
    await expect(dlg.getByRole('button', { name: 'Use this folder' })).toBeDisabled()
    gitReady = true
    await page.evaluate(() => window.dispatchEvent(new Event('focus')))
    await expect(init).toBeVisible()
    await expect(link).toHaveCount(0)
  })

  test('browse to this repo, use it, then go back to scratch', async ({ page }) => {
    await openPicker(page)
    const dlg = page.getByTestId('folder-picker')
    await expect(dlg).toBeVisible()
    await expect(dlg.getByText(/^Choose where .+ works$/)).toBeVisible()
    // 첫 목록(홈)이 화면에 반영된 뒤에 경로를 넣는다 — fill 의 전체 선택과 입력 사이에 홈 응답이 반영되면 칸 값이 바뀌며
    // 선택이 풀려 입력이 뒤에 이어 붙었다(`C:\Users\x` + 입력, 2차 감사 뒤 전량 실행에서 두 번 재현).
    await expect(dlg.getByRole('navigation', { name: 'Breadcrumb' })).toBeVisible()
    const pathBox = dlg.getByLabel('Folder path')
    await pathBox.fill(REPO)
    await pathBox.press('Enter')
    await expect(dlg.getByRole('button', { name: 'backend', exact: true })).toBeVisible({ timeout: 8000 })
    await expect(dlg.getByRole('button', { name: 'frontend', exact: true })).toBeVisible()
    const use = dlg.getByRole('button', { name: 'Use this folder' })
    await expect(use).toBeEnabled()
    await use.click()
    await expect(dlg).toBeHidden()
    // 카드의 Folder 줄이 고른 경로를 보인다(서버가 resolve 한 Windows 경로라 구분자 · 대소문자를 눌러 비교한다)
    await expect.poll(async () => norm(await folderOf(page).textContent())).toBe(norm(REPO))
    // 다시 열면 그 폴더에서 시작하고, scratch 로 되돌릴 수 있다
    await card(page).getByTestId('handoff-card-folder-change').click()
    await expect(dlg).toBeVisible()
    await expect(dlg.getByLabel('Folder path')).toHaveValue(new RegExp(path.basename(REPO) + '$'))
    await dlg.getByRole('button', { name: 'Use scratch instead' }).click()
    await expect(dlg).toBeHidden()
    await expect(folderOf(page)).toHaveText('A new scratch folder')
  })

  test('new folder is created with git and picked; a plain folder is refused; Esc closes', async ({ page }) => {
    const base = fs.mkdtempSync(path.join(os.tmpdir(), 'nabla-picker-'))
    const name = 'proj_' + Math.random().toString(36).slice(2, 8)
    try {
      await openPicker(page)
      const dlg = page.getByTestId('folder-picker')
      // 첫 목록(홈)이 화면에 반영된 뒤에 경로를 넣는다 — fill 의 전체 선택과 입력 사이에 홈 응답이 반영되면 칸 값이 바뀌며
      // 선택이 풀려 입력이 뒤에 이어 붙었다(`C:\Users\x` + 입력, 2차 감사 뒤 전량 실행에서 두 번 재현).
      await expect(dlg.getByRole('navigation', { name: 'Breadcrumb' })).toBeVisible()
      const pathBox = dlg.getByLabel('Folder path')
      await pathBox.fill(base)
      await pathBox.press('Enter')
      await expect(dlg.getByText('No subfolders here.')).toBeVisible({ timeout: 8000 })
      // 비 git 폴더는 못 고른다 — 이유가 보이고 버튼이 죽어 있다
      await expect(dlg.getByRole('button', { name: 'Use this folder' })).toBeDisabled()
      await expect(dlg.getByText('Not a git repository yet')).toBeVisible()
      await dlg.getByRole('button', { name: 'New folder' }).click()
      await dlg.getByLabel('New folder name').fill(name)
      await dlg.getByRole('button', { name: 'Create & use' }).click()
      await expect(dlg).toBeHidden({ timeout: 10000 })
      await expect.poll(async () => norm(await folderOf(page).textContent())).toBe(norm(path.join(base, name)))
      expect(fs.existsSync(path.join(base, name, '.git'))).toBe(true)
      // Esc 로 닫힌다
      await card(page).getByTestId('handoff-card-folder-change').click()
      await expect(dlg).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(dlg).toBeHidden()
    } finally {
      fs.rmSync(base, { recursive: true, force: true })
    }
  })
})
