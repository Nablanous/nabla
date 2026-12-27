// Workspace 화면 검수용 그림(D766) - 방 · 맡은 개인 에이전트 · 세션 칸 · Tasks · 설정 · 프로젝트 더하기 · 빈 Workspace · 멤버의 방을 밝은 판 · 어두운 판으로 찍는다.
// 설명서의 `docs/assets/web-project.png` 는 `manager` 장면의 밝은 판이다.
// 켤 때만 돈다: NABLA_WORKSPACE_SCREENSHOTS=<폴더>. 서버는 없다 - `roomFixture.js` 의 가짜 서버가 `/api/*` 를 모두 지어낸다.
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { specialized } from './agentHubFixtures.js'
import { managed, manager, reportDoc, reportRow } from './managerFixture.js'
import { API, DOCS, MEMBER, ORG, THREADS, WEB, ago, message, openWorkspace, sharedDetail } from './roomFixture.js'

const folder = process.env.NABLA_WORKSPACE_SCREENSHOTS
test.skip(!folder, 'Only captures when NABLA_WORKSPACE_SCREENSHOTS names a folder')
test.use({ viewport: { width: 1440, height: 900 } })

const task = (n, title, over = {}) => ({ ref: `task:${n}`, title, status: 'running', phase: 'in_progress', created_at: ago(120), updated_at: ago(20), assignee: { name: 'Claude' }, ...over })
const ICON = `data:image/svg+xml;base64,${Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#0f9d76"/><path d="M18 40 32 18l14 22z" fill="none" stroke="#fff" stroke-width="6" stroke-linejoin="round"/></svg>').toString('base64')}`
const REPORT = reportDoc('rep_0000000000000001', { received_at: ago(2) })
const NEXT = new Date()                              // 다음 18:00 - 그림의 시각과 `Every day at 18:00 · next in …` 이 맞게
NEXT.setHours(NEXT.getHours() < 18 ? 18 : 42, 0, 0, 0)
const REVIEWER = specialized('code_reviewer', 'Code Reviewer', 'codex')
const FACES = { 'GET /api/registry/agent-pictures': () => ({ json: { [REVIEWER.id]: { icon: 'review', color: 'blue' } } }) }
const open = async (page, item) => { await page.getByTestId('project-more').click(); await page.getByTestId(`project-open-${item}`).click() }
const SCENES = {
  room: { ready: (page) => message(page, 't-fix') },
  manager: {
    over: managed({
      managers: { [WEB]: manager({ report: { last_at: REPORT.received_at, due_at: NEXT.toISOString() } }) }, docs: [REPORT], icons: { [WEB]: ICON },
      rooms: { [WEB]: { threads: THREADS().filter((row) => row.threadId !== 't-ping'), archived: [], reports: [reportRow(REPORT)] }, [API]: { threads: [] }, [DOCS]: { threads: [] } },   // 구르지 않고 다 들게 하나를 뺀다
    }),
    ready: (page) => page.locator('[data-source="report"]'), go: (page) => page.getByTestId('room-manager').click(), then: (page) => page.getByTestId('manager-panel'),
  },
  session: { ready: (page) => message(page, 't-tests'), go: (page) => message(page, 't-tests').click(), then: (page) => page.getByTestId('session-turns') },
  tasks: {
    over: { tasks: [task(1, 'Ship the login fix'), task(2, 'Write the API changelog', { status: 'done', phase: 'done' })] },
    ready: (page) => message(page, 't-fix'), go: (page) => page.getByTestId('room-view-tasks').click(), then: (page) => page.getByTestId('project-task-row').first(),
  },
  settings: { ready: (page) => message(page, 't-fix'), go: (page) => open(page, 'settings'), then: (page) => page.getByTestId('project-settings') },
  add: {
    ready: (page) => message(page, 't-fix'),
    go: async (page) => { await page.getByTestId('workspace-nav-add-more').click(); await page.getByTestId('workspace-nav-add-more-local').click() },
    then: (page) => page.getByTestId('add-project-dialog'),
  },
  empty: { over: { projects: [], rooms: {} }, ready: (page) => page.getByTestId('workspace-empty') },
  member: {
    over: {
      access: MEMBER, projectsStatus: 403, organizations: { organizations: [{ id: ORG, name: 'Acme', workspace: { id: `ws_${'a'.repeat(32)}`, name: 'Acme' }, workspace_member: true }] },
      orgProjects: { [ORG]: [{ project_id: WEB, name: 'web-app', default_branch: null }] }, shared: { 's-bill': sharedDetail('s-bill', 'Check the billing endpoints') },
    },
    ready: (page) => message(page, 's-bill'), go: (page) => message(page, 's-bill').click(), then: (page) => page.getByTestId('shared-message').last(),
  },
}

for (const theme of ['light', 'dark']) {
  for (const [name, { over = {}, ready, go = null, then = null }] of Object.entries(SCENES)) {
    test(`capture Workspace ${name} ${theme}`, async ({ page }) => {
      await openWorkspace(page, { theme, on: FACES, ...over, roster: [...(over.roster || []), REVIEWER] })
      await expect(ready(page)).toBeVisible()
      if (go) await go(page)
      if (then) await expect(then(page)).toBeVisible()
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
      await page.evaluate(() => document.fonts.ready)
      mkdirSync(folder, { recursive: true })
      await page.screenshot({ path: join(folder, `workspace-${name}-${theme}.png`), animations: 'disabled' })
    })
  }
}
